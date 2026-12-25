"""offsite — copie automatique et chiffrée de la base vers une autre machine (SFTP).

Les sauvegardes faites avant chaque mise à jour restent sur le serveur : elles
ne protègent pas d'une panne de disque ou de la perte de la machine. Ce module
envoie à heure fixe une copie complète de la base (comptes, historique,
utilisateurs, coffres) vers un serveur SSH choisi par l'administrateur.

Un passage :
  1. copie à chaud de la base (API de sauvegarde SQLite), sessions retirées,
     contrôle d'intégrité ;
  2. chiffrement AES-256-GCM (même enveloppe que scripts/backup.py) ;
  3. envoi sous un nom provisoire, RELECTURE depuis la destination,
     déchiffrement et comparaison avec l'original, puis renommage ;
  4. rotation : la dernière copie de chacun des KEEP_DAYS derniers jours
     sauvegardés et de chacun des KEEP_MONTHS derniers mois.

Secrets (DATA_DIR/offsite/, droits 0600) : la clé SSH est générée ici et ne
sert qu'à cet envoi ; la phrase de chiffrement n'est jamais stockée, seulement
la clé dérivée et son sel. La phrase reste indispensable pour restaurer.
L'empreinte du serveur est approuvée une fois : si elle change, l'envoi
s'arrête. Rien ne part tant que la destination n'est pas approuvée.
"""
from __future__ import annotations

import base64
import datetime as _dt
import hashlib
import json
import logging
import os
import re
import socket
import sqlite3
import stat
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from zoneinfo import ZoneInfo

from src import config
from src.automation import TZ_NAME, is_due, next_run
from src.backup_crypto import decrypt_bytes, derive_key, encrypt_with_key

log = logging.getLogger("patrimony.offsite")

EVERY = (24, 168)
KEEP_DAYS = 14
KEEP_MONTHS = 12
RETRY_S = 3600              # après un échec : nouvel essai une heure plus tard
LATE_GRACE_H = 26           # alerte si la dernière copie réussie dépasse fréquence + marge
TIMEOUT_S = 20
MIN_PASSPHRASE = 12
NAME_RE = re.compile(r"^patrimony-(\d{8})-(\d{6})-[0-9A-Za-z.\-]+\.pat\.b64$")
HOST_RE = re.compile(r"^[A-Za-z0-9._:\-]{1,253}$")
USER_RE = re.compile(r"^[A-Za-z0-9._@\\\-]{1,64}$")
DEFAULTS = {"on": True, "host": "", "port": 22, "user": "", "path": "patrimony-sauvegardes",
            "every": 24, "at": 3}
README_NAME = "RESTAURER.txt"
README_TEXT = """Sauvegardes chiffrées de Patrimony
==================================

Chaque fichier patrimony-<date>-<heure>-<version>.pat.b64 contient la base
complète. Il faut la phrase de chiffrement choisie dans Patrimony : sans elle,
ces fichiers sont illisibles.

Restaurer dans Patrimony (le plus simple) :

  1. Installez Patrimony sur la nouvelle machine, dans la même version ou une
     plus récente, puis connectez-vous en administrateur.
  2. Paramètres > Données > « Restaurer pas à pas » > « J'ai un fichier de
     sauvegarde ».
  3. Choisissez le fichier .pat.b64 le plus récent et tapez la phrase.

Reconnectez-vous ensuite avec les mots de passe de la date de la copie. Cette
copie automatique est à configurer de nouveau : sa clé SSH n'est pas dans la base.

Sans passer par l'application (Python 3.11 ou plus récent et git) :

  git clone https://github.com/LostInTheBugs/patrimony.git
  cd patrimony
  python3 -m venv venv
  venv/bin/pip install -r requirements.txt
  venv/bin/python scripts/backup.py decrypt <fichier>.pat.b64 app.db

Puis arrêter Patrimony, supprimer data/app.db-wal et data/app.db-shm s'ils
existent, remplacer data/app.db par ce fichier app.db et relancer Patrimony.
"""

_RUN_LOCK = threading.Lock()
_FILE_LOCK = threading.RLock()


class OffsiteError(Exception):
    """Échec attendu, message lisible par l'utilisateur."""


# ------------------------------------------------------------------ fichiers
def _dir() -> Path:
    d = Path(config.DATA_DIR) / "offsite"
    d.mkdir(parents=True, exist_ok=True)
    os.chmod(d, 0o700)
    return d


def _read(name: str) -> dict:
    try:
        data = json.loads((_dir() / name).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(name: str, content: str) -> None:
    path = _dir() / name
    tmp = path.with_name(path.name + ".tmp")
    tmp.unlink(missing_ok=True)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(content)
    os.replace(tmp, path)


def load() -> dict:
    return {**DEFAULTS, **_read("config.json")}


def _save(cfg: dict) -> None:
    _write("config.json", json.dumps(cfg, ensure_ascii=False))


def _state(**updates) -> dict:
    with _FILE_LOCK:
        st = _read("state.json")
        if updates:
            st.update(updates)
            _write("state.json", json.dumps(st, ensure_ascii=False))
        return st


def _private_key_pem() -> str:
    """Clé SSH dédiée, générée au premier besoin."""
    from cryptography.hazmat.primitives import serialization as ser
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    path = _dir() / "id_ed25519"
    with _FILE_LOCK:
        if not path.exists():
            _write("id_ed25519", Ed25519PrivateKey.generate().private_bytes(
                ser.Encoding.PEM, ser.PrivateFormat.OpenSSH, ser.NoEncryption()).decode("ascii"))
        return path.read_text(encoding="ascii")


def public_key() -> str:
    from cryptography.hazmat.primitives import serialization as ser
    key = ser.load_ssh_private_key(_private_key_pem().encode("ascii"), password=None)
    pub = key.public_key().public_bytes(ser.Encoding.OpenSSH, ser.PublicFormat.OpenSSH)
    return pub.decode("ascii") + " patrimony-sauvegarde"


def authorized_line() -> str:
    """Ligne à ajouter à authorized_keys : transfert de fichiers seulement,
    ni shell ni redirection de port."""
    return 'restrict,command="internal-sftp" ' + public_key()


# ------------------------------------------------------------------ réglages
def _int(value, lo: int, hi: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and lo <= value <= hi


def update(body: dict) -> str | None:
    """Enregistre les réglages. Renvoie une erreur lisible ou None."""
    with _FILE_LOCK:
        old = load()
        cfg = {**old, **{k: body[k] for k in DEFAULTS if k in body}}
        for k in ("host", "user", "path"):
            if not isinstance(cfg[k], str):
                return "Réglage invalide"
            cfg[k] = cfg[k].strip()
        if not HOST_RE.match(cfg["host"]):
            return "Adresse du serveur invalide"
        if not USER_RE.match(cfg["user"]):
            return "Utilisateur SSH invalide"
        if not _int(cfg["port"], 1, 65535):
            return "Port invalide (1-65535)"
        cfg["path"] = cfg["path"].rstrip("/")
        if not cfg["path"] or len(cfg["path"]) > 300 or any(ord(c) < 32 for c in cfg["path"]):
            return "Dossier de destination invalide"
        if cfg["every"] not in EVERY or isinstance(cfg["every"], bool):
            return "Fréquence invalide"
        if not _int(cfg["at"], 0, 23):
            return "Heure invalide (0-23)"
        cfg["on"] = bool(cfg["on"])
        phrase = body.get("passphrase")
        if phrase:
            if not isinstance(phrase, str) or len(phrase) < MIN_PASSPHRASE:
                return f"Phrase de chiffrement trop courte (min. {MIN_PASSPHRASE} caractères)"
            salt = os.urandom(16)
            cfg["salt"] = base64.b64encode(salt).decode("ascii")
            cfg["key"] = base64.b64encode(derive_key(phrase, salt)).decode("ascii")
        if not cfg.get("key"):
            return "Phrase de chiffrement requise"
        if (cfg["host"], cfg["port"]) != (old["host"], old["port"]):
            cfg.pop("hostkey", None)          # autre serveur : empreinte à approuver de nouveau
        cfg.setdefault("since", time.time())
        _save(cfg)
        _state(last_try=None)                 # nouveaux réglages : ne pas attendre l'heure de reprise
        return None


def forget() -> None:
    """Oublie la destination, la clé SSH et la clé de chiffrement. Les copies
    déjà envoyées restent sur l'autre machine."""
    with _FILE_LOCK:
        for name in ("config.json", "state.json", "id_ed25519"):
            (_dir() / name).unlink(missing_ok=True)


def configured(cfg: dict) -> bool:
    return bool(cfg.get("host") and cfg.get("key"))


def ready(cfg: dict) -> bool:
    return configured(cfg) and bool(cfg.get("hostkey"))


# ------------------------------------------------------------------ SSH
def _fingerprint(key) -> str:
    return "SHA256:" + base64.b64encode(hashlib.sha256(key.asbytes()).digest()).decode("ascii").rstrip("=")


@contextmanager
def _transport(cfg: dict, pinned: dict | None = None):
    """Connexion SSH chiffrée, avant authentification. `pinned` : la clé du
    serveur doit être celle-là."""
    import paramiko
    try:
        sock = socket.create_connection((cfg["host"], cfg["port"]), timeout=TIMEOUT_S)
    except OSError as e:
        raise OffsiteError(f"Serveur injoignable ({cfg['host']}:{cfg['port']}) : {e}") from e
    tr = paramiko.Transport(sock)
    try:
        tr.banner_timeout = tr.auth_timeout = TIMEOUT_S
        if pinned:
            opts = tr.get_security_options()
            family = pinned["type"]
            same = [k for k in opts.key_types if k == family or (family == "ssh-rsa" and k.startswith("rsa-"))]
            if same:
                opts.key_types = same         # redemander le type de clé approuvé
        try:
            tr.start_client(timeout=TIMEOUT_S)
        except Exception as e:
            raise OffsiteError(f"Connexion SSH refusée : {e}") from e
        key = tr.get_remote_server_key()
        if pinned and key.get_base64() != pinned["key"]:
            raise OffsiteError("L'empreinte du serveur a changé : envoi arrêté. "
                               "Testez la connexion pour vérifier puis approuver la nouvelle.")
        yield tr
    finally:
        tr.close()


@contextmanager
def _sftp(cfg: dict):
    import io

    import paramiko
    with _transport(cfg, cfg["hostkey"]) as tr:
        try:
            tr.auth_publickey(cfg["user"], paramiko.Ed25519Key.from_private_key(io.StringIO(_private_key_pem())))
        except paramiko.SSHException as e:
            raise OffsiteError("Clé refusée par le serveur : ajoutez la clé publique affichée "
                               f"au fichier authorized_keys de {cfg['user']}") from e
        try:
            sftp = paramiko.SFTPClient.from_transport(tr)
            sftp.get_channel().settimeout(60)
        except Exception as e:
            raise OffsiteError(f"SFTP indisponible sur le serveur : {e}") from e
        yield sftp


def _enter_folder(sftp, path: str) -> None:
    """Crée le dossier (et ses parents) si besoin, puis s'y place."""
    current = "/" if path.startswith("/") else ""
    for part in [p for p in path.split("/") if p]:
        current += part
        try:
            if not stat.S_ISDIR(sftp.stat(current).st_mode):
                raise OffsiteError(f"{current} existe mais n'est pas un dossier")
        except FileNotFoundError:
            sftp.mkdir(current, 0o700)
        current += "/"
    sftp.chdir(path)


@contextmanager
def _friendly():
    """Erreurs de transfert (droits, disque plein, coupure) → OffsiteError."""
    import paramiko
    try:
        yield
    except (OSError, EOFError, paramiko.SSHException) as e:
        raise OffsiteError(f"Transfert impossible : {e or type(e).__name__}") from e


def test() -> dict:
    """Empreinte du serveur ; si elle est déjà approuvée, vérifie aussi la clé
    et l'écriture dans le dossier."""
    cfg = load()
    if not configured(cfg):
        raise OffsiteError("Destination non configurée")
    with _transport(cfg) as tr:
        key = tr.get_remote_server_key()
        fp, b64 = _fingerprint(key), key.get_base64()
    if (cfg.get("hostkey") or {}).get("key") != b64:
        return {"ok": False, "trusted": False, "fingerprint": fp,
                "changed": bool(cfg.get("hostkey"))}
    with _friendly(), _sftp(cfg) as sftp:
        _enter_folder(sftp, cfg["path"])
        probe = ".patrimony-test"
        with sftp.open(probe, "wb") as fh:
            fh.write(b"ok")
        sftp.remove(probe)
    return {"ok": True, "trusted": True, "fingerprint": fp}


def trust(fingerprint: str) -> None:
    """Approuve l'empreinte montrée à l'utilisateur (relue sur le serveur)."""
    cfg = load()
    if not configured(cfg):
        raise OffsiteError("Destination non configurée")
    with _transport(cfg) as tr:
        key = tr.get_remote_server_key()
        fp, pinned = _fingerprint(key), {"type": key.get_name(), "key": key.get_base64()}
    if fp != fingerprint:
        raise OffsiteError("L'empreinte du serveur ne correspond pas à celle affichée")
    with _FILE_LOCK:
        cur = load()
        if (cur["host"], cur["port"]) != (cfg["host"], cfg["port"]):
            raise OffsiteError("La destination a changé entre-temps : relancez le test")
        cur["hostkey"] = {**pinned, "fingerprint": fp}
        _save(cur)


# ------------------------------------------------------------------ sauvegarde
def snapshot(db_path: str) -> bytes:
    """Copie cohérente de la base en un seul fichier, sans les sessions."""
    fd, name = tempfile.mkstemp(prefix="snapshot-", suffix=".db", dir=_dir())   # droits 0600
    os.close(fd)
    tmp = Path(name)
    try:
        src = sqlite3.connect(db_path, timeout=30)
        dst = sqlite3.connect(tmp)
        try:
            src.backup(dst)
            dst.execute("PRAGMA journal_mode=DELETE")
            dst.execute("DELETE FROM sessions")
            dst.commit()
            dst.execute("VACUUM")
            if dst.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise OffsiteError("La base contient des erreurs (contrôle d'intégrité SQLite)")
        finally:
            dst.close()
            src.close()
        return tmp.read_bytes()
    except sqlite3.Error as e:
        raise OffsiteError(f"Copie de la base impossible : {e}") from e
    finally:
        for suffix in ("", "-journal", "-wal", "-shm"):
            Path(str(tmp) + suffix).unlink(missing_ok=True)


def to_delete(names: list[str], pattern: re.Pattern = NAME_RE) -> list[str]:
    """Copies à supprimer. Seuls les noms produits par ce module sont touchés."""
    ours = sorted((n for n in names if pattern.match(n)), reverse=True)
    keep, days, months = set(), set(), set()
    for n in ours:
        day = pattern.match(n).group(1)
        if day not in days and len(days) < KEEP_DAYS:
            days.add(day)
            keep.add(n)
        if day[:6] not in months and len(months) < KEEP_MONTHS:
            months.add(day[:6])
            keep.add(n)
    return [n for n in ours if n not in keep]


def _send(cfg: dict, db_path: str, now: _dt.datetime) -> dict:
    plain = snapshot(db_path)
    key = base64.b64decode(cfg["key"])
    blob = encrypt_with_key(plain, key, base64.b64decode(cfg["salt"])).encode("ascii")
    name = f"patrimony-{now:%Y%m%d-%H%M%S}-{config.VERSION}.pat.b64"
    with _friendly(), _sftp(cfg) as sftp:
        _enter_folder(sftp, cfg["path"])
        part = name + ".part"
        try:
            with sftp.open(part, "wb") as fh:
                fh.set_pipelined(True)
                fh.write(blob)
            sftp.chmod(part, 0o600)
            with sftp.open(part, "rb") as fh:
                fh.prefetch(len(blob))
                back = fh.read()
            try:
                same = decrypt_bytes(back.decode("ascii"), None, key=key) == plain
            except ValueError:
                same = False
            if not same:
                raise OffsiteError("La copie relue sur l'autre machine ne correspond pas à l'original")
            sftp.rename(part, name)
        except Exception:
            try:
                sftp.remove(part)
            except Exception:  # noqa: BLE001 — l'erreur d'origine prime
                pass
            raise
        warning = ""
        try:  # la copie est faite : un échec de rangement ne l'annule pas
            for old in to_delete(sftp.listdir(".")):
                sftp.remove(old)
            with sftp.open(README_NAME, "wb") as fh:
                fh.write(README_TEXT.encode("utf-8"))
            count = sum(1 for n in sftp.listdir(".") if NAME_RE.match(n))
        except Exception as e:  # noqa: BLE001
            log.warning("offsite : rotation en échec : %s", e)
            warning, count = f"Rotation des anciennes copies impossible : {e}", None
    return {"name": name, "size": len(blob), "count": count, "warning": warning}


def run(db_path: str, now: _dt.datetime | None = None) -> dict:
    """Une sauvegarde complète. Lève OffsiteError ; l'état est enregistré."""
    cfg = load()
    if not ready(cfg):
        raise OffsiteError("Destination non configurée ou non approuvée")
    if not _RUN_LOCK.acquire(blocking=False):
        raise OffsiteError("Une sauvegarde est déjà en cours")
    try:
        now = now or _dt.datetime.now(ZoneInfo(TZ_NAME))
        _state(last_try=now.timestamp())
        try:
            res = _send(cfg, db_path, now)
        except Exception as e:
            _state(error=str(e)[:400] or type(e).__name__, error_at=now.timestamp())
            raise
        _state(last_ok=now.timestamp(), error="", error_at=None, **res)
        log.info("offsite : %s envoyé (%d octets)", res["name"], res["size"])
        return res
    finally:
        _RUN_LOCK.release()


def fetch_latest() -> tuple[str, bytes]:
    """Dernière copie présente sur l'autre machine, telle quelle (chiffrée)."""
    cfg = load()
    if not ready(cfg):
        raise OffsiteError("Destination non configurée ou non approuvée")
    with _friendly(), _sftp(cfg) as sftp:
        _enter_folder(sftp, cfg["path"])
        names = sorted(n for n in sftp.listdir(".") if NAME_RE.match(n))
        if not names:
            raise OffsiteError("Aucune copie sur l'autre machine")
        with sftp.open(names[-1], "rb") as fh:
            fh.prefetch(fh.stat().st_size)
            return names[-1], fh.read()


def available() -> bool:
    """Jamais sur la démo publique (compte connu de tous)."""
    return not config.SEED_DEMO and os.environ.get("PAT_OFFSITE", "1") != "0"


def tick(db_path: str, now: _dt.datetime | None = None) -> bool:
    """Appelé par la boucle d'automatisation : sauvegarde si c'est l'heure."""
    cfg = load()
    if not available() or not cfg["on"] or not ready(cfg):
        return False
    now = now or _dt.datetime.now(ZoneInfo(TZ_NAME))
    st = _state()
    if not is_due(now, st.get("last_ok"), cfg["every"], cfg["at"]):
        return False
    if st.get("last_try") and st.get("error") and now.timestamp() - st["last_try"] < RETRY_S - 60:
        return False
    try:
        run(db_path, now)
        return True
    except OffsiteError as e:
        log.warning("offsite : %s", e)
        return False


def late(now: float | None = None) -> dict | None:
    """Copie en retard (pour les alertes) : {days, last_ok, error} ou None."""
    cfg = load()
    if not available() or not configured(cfg) or not cfg["on"]:
        return None
    now = now or time.time()
    st = _state()
    ref = st.get("last_ok") or cfg.get("since") or now
    if now - ref < (cfg["every"] + LATE_GRACE_H) * 3600:
        return None
    return {"days": int((now - ref) // 86400), "ref": ref, "last_ok": st.get("last_ok"),
            "error": st.get("error") or ""}


def status() -> dict:
    """Réglages et état pour l'interface : aucun secret."""
    cfg, st = load(), _state()
    tz = ZoneInfo(TZ_NAME)

    def iso(ts):
        return _dt.datetime.fromtimestamp(ts, tz).isoformat() if ts else None

    nxt = None
    if available() and cfg["on"] and ready(cfg):
        now = _dt.datetime.now(tz)
        nxt = next_run(now, st.get("last_ok"), cfg["every"], cfg["at"])
        if st.get("error") and st.get("last_try"):
            nxt = max(nxt, _dt.datetime.fromtimestamp(st["last_try"] + RETRY_S, tz))
        nxt = nxt.isoformat()
    return {
        **{k: cfg[k] for k in DEFAULTS}, "available": available(),
        "configured": configured(cfg), "ready": ready(cfg),
        "fingerprint": (cfg.get("hostkey") or {}).get("fingerprint"),
        "authorized_line": authorized_line() if configured(cfg) else None,
        "running": _RUN_LOCK.locked(), "last_ok": iso(st.get("last_ok")), "next_run": nxt,
        "error": st.get("error") or "", "error_at": iso(st.get("error_at")),
        "name": st.get("name"), "size": st.get("size"), "count": st.get("count"),
        "warning": st.get("warning") or "", "late": late() is not None,
        "keep_days": KEEP_DAYS, "keep_months": KEEP_MONTHS,
    }
