"""localbackup — sauvegarde automatique de la base, gardée sur ce serveur.

Active d'office, sans réglage : chaque nuit, une copie complète de la base est
faite dans DATA_DIR/backups/auto/ (copie à chaud SQLite, sessions retirées,
contrôle d'intégrité). Elle protège d'une erreur de manipulation, d'un import
raté ou d'une base abîmée, PAS de la perte de la machine ou de son disque.

Gardées : les KEEP_RECENT plus récentes, la dernière de chacun des 14 derniers
jours sauvegardés et de chacun des 12 derniers mois. Les copies faites avant
chaque mise à jour (deploy/apply-update.py) sont listées et restaurables aussi.

Restaurer remplace TOUTE la base (tous les comptes) : l'état du moment est
d'abord mis de côté, les coffres ouverts sont refermés et chacun se reconnecte.
Les fichiers sont en clair, comme la base elle-même (droits 0600).
"""
from __future__ import annotations

import datetime as _dt
import json
import logging
import os
import re
import shutil
import sqlite3
import threading
import time
from pathlib import Path
from zoneinfo import ZoneInfo

from src import config, offsite, vault
from src.automation import TZ_NAME, is_due, next_run

log = logging.getLogger("patrimony.localbackup")

KEEP_RECENT = 5
KEEP_BEFORE = 3             # états mis de côté avant une restauration
RETRY_S = 3600
LATE_GRACE_H = 26
DEFAULT_AT = 3
AUTO_RE = re.compile(r"^patrimony-(\d{8})-(\d{6})-([0-9A-Za-z.\-]+)\.db$")
BEFORE_RE = re.compile(r"^avant-restauration-(\d{8})-(\d{6})-([0-9A-Za-z.\-]+)\.db$")
UPDATE_RE = re.compile(r"^app-(\d{8})-(\d{6})-([0-9A-Za-z.\-]+)\.db$")
KINDS = (("auto", AUTO_RE), ("before", BEFORE_RE), ("update", UPDATE_RE))

_LOCK = threading.Lock()


class BackupError(Exception):
    """Échec attendu, message lisible par l'utilisateur."""


def _root() -> Path:
    return Path(config.DATA_DIR) / "backups"


def _auto_dir() -> Path:
    d = _root() / "auto"
    d.mkdir(parents=True, exist_ok=True)
    os.chmod(d, 0o700)
    return d


def _state(**updates) -> dict:
    path = _auto_dir() / "state.json"
    try:
        st = json.loads(path.read_text(encoding="utf-8"))
        st = st if isinstance(st, dict) else {}
    except (OSError, ValueError):
        st = {}
    if updates:
        st.update(updates)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(st, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)
    return st


def available() -> bool:
    return not config.SEED_DEMO and os.environ.get("PAT_LOCAL_BACKUP", "1") != "0"


def _settings(st: dict) -> tuple[bool, int]:
    at = st.get("at", DEFAULT_AT)
    return bool(st.get("on", True)), at if isinstance(at, int) and 0 <= at <= 23 else DEFAULT_AT


def update(body: dict) -> str | None:
    on, at = _settings(_state())
    on, at = body.get("on", on), body.get("at", at)
    if on not in (0, 1):
        return "Activation invalide (0 ou 1)"
    if not isinstance(at, int) or isinstance(at, bool) or not 0 <= at <= 23:
        return "Heure invalide (0-23)"
    _state(on=bool(on), at=at)
    return None


# ------------------------------------------------------------------ copies
def _parse(name: str):
    for kind, rx in KINDS:
        if m := rx.match(name):
            return kind, m
    return None


def _path(name: str) -> Path:
    """Chemin d'une copie connue. Le motif exclut tout « / » : pas de sortie du dossier."""
    found = _parse(name)
    if not found:
        raise BackupError("Sauvegarde introuvable")
    path = (_root() if found[0] == "update" else _auto_dir()) / name
    if path.is_symlink() or not path.is_file():
        raise BackupError("Sauvegarde introuvable")
    return path


def listing() -> list[dict]:
    """Copies disponibles, la plus récente d'abord."""
    out = []
    for folder, kinds in ((_auto_dir(), ("auto", "before")), (_root(), ("update",))):
        for p in folder.glob("*.db"):
            found = _parse(p.name)
            if not found or found[0] not in kinds or p.is_symlink():
                continue
            kind, m = found
            try:
                # avant-màj : nom à l'heure de l'hôte (souvent UTC) → date du fichier
                when = (_dt.datetime.strptime(m[1] + m[2], "%Y%m%d%H%M%S").replace(tzinfo=ZoneInfo(TZ_NAME))
                        if kind != "update"
                        else _dt.datetime.fromtimestamp(p.stat().st_mtime, ZoneInfo(TZ_NAME)))
                out.append({"name": p.name, "kind": kind, "at": when.isoformat(),
                            "version": m[3], "size": p.stat().st_size, "_ts": when.timestamp()})
            except (OSError, ValueError):
                continue
    out.sort(key=lambda x: (x.pop("_ts"), x["name"]), reverse=True)
    return out


def _save(db_path: str, now: _dt.datetime, prefix: str) -> str:
    folder = _auto_dir()
    size = os.path.getsize(db_path)
    if shutil.disk_usage(folder).free < 3 * size + 50 * 1024 ** 2:
        raise BackupError("Espace disque insuffisant pour une sauvegarde")
    try:
        data = offsite.snapshot(db_path)
    except offsite.OffsiteError as e:
        raise BackupError(str(e)) from e
    # jamais par-dessus une copie existante (deux passages dans la même seconde)
    while (folder / (name := f"{prefix}-{now:%Y%m%d-%H%M%S}-{config.VERSION}.db")).exists():
        now += _dt.timedelta(seconds=1)
    tmp = folder / (name + ".part")
    try:
        tmp.unlink(missing_ok=True)
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, folder / name)
    except OSError as e:
        raise BackupError(f"Écriture de la sauvegarde impossible : {e}") from e
    finally:
        tmp.unlink(missing_ok=True)
    return name


def _rotate() -> None:
    names = sorted((p.name for p in _auto_dir().glob("*.db")), reverse=True)
    auto = [n for n in names if AUTO_RE.match(n)]
    gone = set(offsite.to_delete(auto, AUTO_RE)) - set(auto[:KEEP_RECENT])
    gone |= set([n for n in names if BEFORE_RE.match(n)][KEEP_BEFORE:])
    for n in gone:
        (_auto_dir() / n).unlink(missing_ok=True)


def run(db_path: str, now: _dt.datetime | None = None) -> str:
    """Une sauvegarde. Lève BackupError ; l'état est enregistré."""
    if not _LOCK.acquire(blocking=False):
        raise BackupError("Une sauvegarde est déjà en cours")
    try:
        now = now or _dt.datetime.now(ZoneInfo(TZ_NAME))
        _state(last_try=now.timestamp())
        try:
            name = _save(db_path, now, "patrimony")
        except Exception as e:
            _state(error=str(e)[:400] or type(e).__name__)
            raise
        _state(last_ok=now.timestamp(), error="")
        try:
            _rotate()
        except OSError as e:
            log.warning("sauvegarde locale : rotation en échec : %s", e)
        return name
    finally:
        _LOCK.release()


def restore(db_path: str, name: str, now: _dt.datetime | None = None) -> str:
    """Remplace la base par la copie `name`. Renvoie le nom de l'état mis de côté."""
    from src import security
    from src.db import init_db
    path = _path(name)
    if not _LOCK.acquire(blocking=False):
        raise BackupError("Une sauvegarde est déjà en cours")
    try:
        try:
            src = sqlite3.connect(f"file:{path}?mode=ro&immutable=1", uri=True)
            try:
                ok = (src.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
                      and src.execute("SELECT COUNT(*) FROM users WHERE role='admin'").fetchone()[0] > 0)
            finally:
                src.close()
        except sqlite3.Error:
            ok = False
        if not ok:
            raise BackupError("Cette sauvegarde est illisible ou abîmée : rien n'a été modifié")
        now = now or _dt.datetime.now(ZoneInfo(TZ_NAME))
        kept = _save(db_path, now, "avant-restauration")
        # Coffres ouverts : leur état est déjà enregistré après chaque requête ;
        # les refermer évite qu'ils soient réécrits par-dessus la base restaurée.
        with vault.GUARD:
            vault.VAULTS.clear()
            src = sqlite3.connect(f"file:{path}?mode=ro&immutable=1", uri=True)
            dst = sqlite3.connect(db_path, timeout=30)
            try:
                src.backup(dst)
                dst.execute("DELETE FROM sessions")
                dst.commit()
            except sqlite3.Error as e:
                raise BackupError(f"Restauration impossible : {e}") from e
            finally:
                dst.close()
                src.close()
        security._audit_mode_cache.clear()
        init_db()                             # copie d'une version plus ancienne : migrations
        _rotate()
        return kept
    finally:
        _LOCK.release()


# ------------------------------------------------------------------ boucle, alerte, état
def tick(db_path: str, now: _dt.datetime | None = None) -> bool:
    if not available():
        return False
    now = now or _dt.datetime.now(ZoneInfo(TZ_NAME))
    st = _state()
    if not st.get("since"):
        st = _state(since=now.timestamp())
    on, at = _settings(st)
    if not on or not is_due(now, st.get("last_ok"), 24, at):
        return False
    if st.get("error") and st.get("last_try") and now.timestamp() - st["last_try"] < RETRY_S - 60:
        return False
    try:
        run(db_path, now)
        return True
    except BackupError as e:
        log.warning("sauvegarde locale : %s", e)
        return False


def late(now: float | None = None) -> dict | None:
    st = _state()
    ref = st.get("last_ok") or st.get("since")
    if not available() or not _settings(st)[0] or not ref:
        return None
    now = now or time.time()
    if now - ref < (24 + LATE_GRACE_H) * 3600:
        return None
    return {"days": int((now - ref) // 86400), "ref": ref, "error": st.get("error") or ""}


def status() -> dict:
    st, tz = _state(), ZoneInfo(TZ_NAME)
    on, at = _settings(st)
    nxt = next_run(_dt.datetime.now(tz), st.get("last_ok"), 24, at).isoformat() if available() and on else None
    return {"available": available(), "on": on, "at": at, "next_run": nxt,
            "last_ok": _dt.datetime.fromtimestamp(st["last_ok"], tz).isoformat() if st.get("last_ok") else None,
            "error": st.get("error") or "", "late": late() is not None, "items": listing()}
