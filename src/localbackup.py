"""localbackup — sauvegarde automatique de la base, gardée sur ce serveur.

Active d'office, sans réglage : chaque nuit, une copie complète de la base est
faite dans DATA_DIR/backups/auto/ (copie à chaud SQLite, sessions retirées,
contrôle d'intégrité). Elle protège d'une erreur de manipulation, d'un import
raté ou d'une base abîmée, PAS de la perte de la machine ou de son disque.

Gardées : les KEEP_RECENT plus récentes, la dernière de chacun des 14 derniers
jours sauvegardés et de chacun des 12 derniers mois. Les copies faites avant
chaque mise à jour (deploy/apply-update.py) sont listées et restaurables aussi.

Chaque copie est contrôlée par une restauration d'essai (`inspect`) : migrations
appliquées sur un double jetable, puis décompte de ce qu'elle contient. Un
fichier téléchargé ou venu d'une autre machine (`import_file`, chiffré ou non)
passe le même contrôle avant d'entrer dans la liste.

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
import tempfile
import threading
import time
from pathlib import Path
from zoneinfo import ZoneInfo

from src import config, offsite, vault
from src.automation import TZ_NAME, is_due, next_run
from src.backup_crypto import decrypt_bytes

log = logging.getLogger("patrimony.localbackup")

KEEP_RECENT = 5
KEEP_BEFORE = 3             # états mis de côté avant une restauration
KEEP_IMPORT = 3             # fichiers ajoutés à la main
RETRY_S = 3600
LATE_GRACE_H = 26
DEFAULT_AT = 3
AUTO_RE = re.compile(r"^patrimony-(\d{8})-(\d{6})-([0-9A-Za-z.\-]+)\.db$")
BEFORE_RE = re.compile(r"^avant-restauration-(\d{8})-(\d{6})-([0-9A-Za-z.\-]+)\.db$")
IMPORT_RE = re.compile(r"^importee-(\d{8})-(\d{6})-([0-9A-Za-z.\-]+)\.db$")
# nom d'origine d'un fichier ajouté, même renommé par le navigateur (« … (1).db »)
ORIGIN_RE = re.compile(r"(?:patrimony|avant-restauration|importee|app)-(\d{8})-(\d{6})-(\d{4}\.\d{2}\.\d{3})")
UPDATE_RE = re.compile(r"^app-(\d{8})-(\d{6})-([0-9A-Za-z.\-]+)\.db$")
KINDS = (("auto", AUTO_RE), ("before", BEFORE_RE), ("import", IMPORT_RE), ("update", UPDATE_RE))

SQLITE_MAGIC = b"SQLite format 3\x00"
JSON_EXPORT = ("Ce fichier est l'export d'un seul compte, pas une copie de toute la base : "
               "utilisez « Restaurer » ou « Restaurer chiffré »")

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
    for folder, kinds in ((_auto_dir(), ("auto", "before", "import")), (_root(), ("update",))):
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


def _need_space(size: int) -> None:
    if shutil.disk_usage(_auto_dir()).free < 3 * size + 50 * 1024 ** 2:
        raise BackupError("Espace disque insuffisant pour une sauvegarde")


def _save(db_path: str, now: _dt.datetime, prefix: str) -> str:
    _need_space(os.path.getsize(db_path))
    try:
        data = offsite.snapshot(db_path)
    except offsite.OffsiteError as e:
        raise BackupError(str(e)) from e
    return _store(data, now, prefix, config.VERSION)


def _store(data: bytes, now: _dt.datetime, prefix: str, version: str) -> str:
    folder = _auto_dir()
    # jamais par-dessus une copie existante (deux passages dans la même seconde)
    while (folder / (name := f"{prefix}-{now:%Y%m%d-%H%M%S}-{version}.db")).exists():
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
    # fichiers ajoutés : par date d'ajout (leur nom porte la date de la copie)
    added = sorted((n for n in names if IMPORT_RE.match(n)),
                   key=lambda n: (_auto_dir() / n).stat().st_mtime, reverse=True)
    gone |= set(added[KEEP_IMPORT:])
    for n in gone:
        (_auto_dir() / n).unlink(missing_ok=True)


# ------------------------------------------------------------------ contrôle
def _counts(conn: sqlite3.Connection) -> dict:
    def one(sql):
        return conn.execute(sql).fetchone()[0]
    return {
        "members": [r[0] for r in conn.execute("SELECT username FROM users ORDER BY role<>'admin', username")],
        # contenu chiffré : seul le membre peut l'ouvrir, il n'est pas décompté
        "protected": one("SELECT COUNT(*) FROM users WHERE mode='protected'"),
        "accounts": one("SELECT COUNT(*) FROM accounts"),
        "transactions": one("SELECT COUNT(*) FROM transactions"),
        "projects": one("SELECT COUNT(*) FROM cf_projects"),
        "wallets": one("SELECT COUNT(*) FROM cw_wallets"),
        "loans": one("SELECT COUNT(*) FROM loans"),
        "last_valuation": one("SELECT MAX(val_date) FROM valuations"),
    }


def _newer(version: str) -> bool:
    """Copie faite par une version plus récente que celle-ci."""
    def key(v):
        m = re.match(r"(\d{4})\.(\d{2})\.(\d{3})", v)
        return tuple(map(int, m.groups())) if m else (0, 0, 0)
    return key(version) > key(config.VERSION)


def _rehearse(path: Path) -> dict:
    """Restauration d'essai de `path` sur un double jetable, migrations
    comprises : la base en service et la copie ne sont jamais touchées."""
    from src.db import migrate
    bad = BackupError("Cette sauvegarde est illisible ou abîmée : rien n'a été modifié")
    _need_space(path.stat().st_size)
    fd, name = tempfile.mkstemp(prefix=".essai-", dir=_auto_dir())     # droits 0600
    os.close(fd)
    try:
        src = sqlite3.connect(f"file:{path}?mode=ro&immutable=1", uri=True)
        dst = sqlite3.connect(name)
        try:
            src.backup(dst)
            dst.row_factory = sqlite3.Row
            dst.execute("PRAGMA trusted_schema=OFF")
            if dst.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise bad
            # Patrimony n'en crée pas : un fichier qui en porte vient d'ailleurs
            if dst.execute("SELECT COUNT(*) FROM sqlite_master WHERE type IN ('trigger','view')").fetchone()[0]:
                raise bad
            if not dst.execute("SELECT COUNT(*) FROM users WHERE role='admin'").fetchone()[0]:
                raise bad
            migrate(dst)
            return _counts(dst)
        finally:
            dst.close()
            src.close()
    except (sqlite3.Error, TypeError, ValueError) as e:
        raise bad from e
    finally:
        for suffix in ("", "-journal", "-wal", "-shm"):
            Path(name + suffix).unlink(missing_ok=True)


def inspect(db_path: str, name: str) -> dict:
    """Restauration d'essai d'une copie de la liste, et décompte de la base
    en service pour comparer."""
    item = next((x for x in listing() if x["name"] == name), None)
    path = _path(name)
    res = _rehearse(path)
    conn = sqlite3.connect(db_path, timeout=30)
    try:
        now = _counts(conn)
    finally:
        conn.close()
    version = (item or {}).get("version", "")
    return {"item": item, "copy": res, "now": now, "newer": _newer(version)}


def import_file(filename: str, data: bytes, passphrase: str = "") -> str:
    """Ajoute à la liste un fichier de sauvegarde (base .db, ou copie chiffrée
    .pat.b64 avec sa phrase) après une restauration d'essai. Renvoie son nom."""
    if not data.startswith(SQLITE_MAGIC):
        if data.lstrip()[:1] == b"{":
            raise BackupError(JSON_EXPORT)
        if not passphrase:
            raise BackupError("Indiquez la phrase de chiffrement de cette copie")
        try:
            data = decrypt_bytes(data.decode("ascii"), passphrase)
        except UnicodeDecodeError as e:
            raise BackupError("Ce fichier n'est pas une sauvegarde de Patrimony") from e
        except ValueError as e:
            raise BackupError(str(e)) from e
        if not data.startswith(SQLITE_MAGIC):
            raise BackupError(JSON_EXPORT if data[:1] == b"{" else "Ce fichier n'est pas une sauvegarde de Patrimony")
    _need_space(len(data))
    when, version = _dt.datetime.now(ZoneInfo(TZ_NAME)), "inconnue"
    if m := ORIGIN_RE.search(filename or ""):
        try:
            when = _dt.datetime.strptime(m[1] + m[2], "%Y%m%d%H%M%S").replace(tzinfo=ZoneInfo(TZ_NAME))
            version = m[3]
        except ValueError:
            pass
    if not _LOCK.acquire(blocking=False):
        raise BackupError("Une sauvegarde est déjà en cours")
    try:
        name = _store(data, when, "importee", version)
        try:
            _rehearse(_auto_dir() / name)
        except BackupError:
            (_auto_dir() / name).unlink(missing_ok=True)
            raise
        _rotate()
        return name
    finally:
        _LOCK.release()


def run(db_path: str, now: _dt.datetime | None = None) -> str:
    """Une sauvegarde. Lève BackupError ; l'état est enregistré."""
    if not _LOCK.acquire(blocking=False):
        raise BackupError("Une sauvegarde est déjà en cours")
    try:
        now = now or _dt.datetime.now(ZoneInfo(TZ_NAME))
        _state(last_try=now.timestamp())
        try:
            name = _save(db_path, now, "patrimony")
            checked = _rehearse(_auto_dir() / name)
        except Exception as e:
            _state(error=str(e)[:400] or type(e).__name__)
            raise
        _state(last_ok=now.timestamp(), error="", checked={"name": name, **checked})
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
    if _newer(_parse(name)[1][3]):
        raise BackupError("Cette copie vient d'une version plus récente de Patrimony : mettez d'abord Patrimony à jour")
    if not _LOCK.acquire(blocking=False):
        raise BackupError("Une sauvegarde est déjà en cours")
    try:
        _rehearse(path)          # copie abîmée ou migration impossible : on s'arrête ici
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
            "checked": st.get("checked"),
            "error": st.get("error") or "", "late": late() is not None, "items": listing()}
