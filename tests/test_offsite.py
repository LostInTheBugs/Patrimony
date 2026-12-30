"""Copie automatique et chiffrée de la base sur une autre machine (src/offsite.py),
contre un vrai serveur SFTP local (paramiko) : envoi, relecture, restauration
avec la phrase seule, rotation, empreinte, échecs, calendrier, alerte, droits."""
import os
import socket
import sqlite3
import tempfile
import threading
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

_tmp = tempfile.mkdtemp(prefix="patrimony-off-")
os.environ["DATA_DIR"] = _tmp
os.environ["ADMIN_USER"] = "admin"
os.environ["ADMIN_PASSWORD"] = "admin-test-2026"
os.environ["COOKIE_SECURE"] = "0"
os.environ["SEED_DEMO"] = "0"

import paramiko
import pytest
from fastapi.testclient import TestClient

import src.app as app
from src import alerts, config, offsite
from src.backup_crypto import decrypt_bytes
from src.db import db_main

TZ = ZoneInfo("Europe/Paris")
PHRASE = "phrase-de-sauvegarde-tres-longue"


class _Auth(paramiko.ServerInterface):
    def __init__(self, srv):
        self.srv = srv

    def get_allowed_auths(self, username):
        return "publickey"

    def check_auth_publickey(self, username, key):
        ok = username == "bob" and key.get_base64() in self.srv.allowed
        return paramiko.AUTH_SUCCESSFUL if ok else paramiko.AUTH_FAILED

    def check_channel_request(self, kind, chanid):
        return paramiko.OPEN_SUCCEEDED


class _Handle(paramiko.SFTPHandle):
    def stat(self):
        return paramiko.SFTPAttributes.from_stat(os.fstat(self.readfile.fileno()))


class _Files(paramiko.SFTPServerInterface):
    def __init__(self, server, *a, **k):
        self.srv = server.srv
        super().__init__(server, *a, **k)

    def _p(self, path):
        return self.srv.root + self.canonicalize(path)

    def _do(self, fn, *a):
        try:
            fn(*a)
            return paramiko.SFTP_OK
        except OSError as e:
            return paramiko.SFTPServer.convert_errno(e.errno)

    def list_folder(self, path):
        return [paramiko.SFTPAttributes.from_stat(os.stat(os.path.join(self._p(path), n)), n)
                for n in os.listdir(self._p(path))]

    def stat(self, path):
        try:
            return paramiko.SFTPAttributes.from_stat(os.stat(self._p(path)))
        except OSError as e:
            return paramiko.SFTPServer.convert_errno(e.errno)

    lstat = stat

    def open(self, path, flags, attr):
        if self.srv.readonly and flags & os.O_WRONLY:
            return paramiko.SFTP_PERMISSION_DENIED
        try:
            fd = os.open(self._p(path), flags, 0o600)
        except OSError as e:
            return paramiko.SFTPServer.convert_errno(e.errno)
        h = _Handle(flags)
        h.readfile = h.writefile = os.fdopen(fd, "wb" if flags & os.O_WRONLY else "rb")
        if self.srv.corrupt and flags & os.O_WRONLY and path.endswith(".part"):
            write = h.write
            h.write = lambda off, data: write(off, data[:-1] + b"A" if off == 0 else data)
        return h

    def remove(self, path):
        return self._do(os.remove, self._p(path))

    def rename(self, a, b):
        return self._do(os.rename, self._p(a), self._p(b))

    def mkdir(self, path, attr):
        return self._do(os.mkdir, self._p(path))

    def chattr(self, path, attr):
        return paramiko.SFTP_OK


class Server:
    def __init__(self, root):
        self.root, self.allowed, self.readonly, self.corrupt = str(root), set(), False, False
        self.hostkey = paramiko.ECDSAKey.generate()
        self.sock = socket.create_server(("127.0.0.1", 0))
        self.port = self.sock.getsockname()[1]
        threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self):
        while True:
            try:
                c, _ = self.sock.accept()
            except OSError:
                return
            t = paramiko.Transport(c)
            t.add_server_key(self.hostkey)
            t.set_subsystem_handler("sftp", paramiko.SFTPServer, _Files)
            try:
                t.start_server(server=_Auth(self), event=threading.Event())
            except Exception:
                pass

    def files(self, sub="sauve/patrimony"):
        d = os.path.join(self.root, sub)
        return sorted(n for n in os.listdir(d) if n.endswith(".pat.b64")) if os.path.isdir(d) else []


@pytest.fixture()
def srv(tmp_path):
    offsite.forget()
    s = Server(tmp_path)
    yield s
    s.sock.close()
    offsite.forget()


@pytest.fixture(scope="module")
def c():
    cl = TestClient(app.app)
    r = cl.post("/api/auth/login", json={"username": "admin", "password": "admin-test-2026"})
    assert r.status_code == 200, r.text
    return cl


def _put(c, srv, **kw):
    body = {"host": "127.0.0.1", "port": srv.port, "user": "bob", "path": "sauve/patrimony",
            "passphrase": PHRASE, **kw}
    return c.put("/api/offsite", json=body)


def _ready(c, srv):
    r = _put(c, srv)
    assert r.status_code == 200, r.text
    srv.allowed.add(r.json()["authorized_line"].split(" ssh-ed25519 ")[1].split()[0])
    fp = c.post("/api/offsite/test").json()["fingerprint"]
    r = c.post("/api/offsite/trust", json={"fingerprint": fp})
    assert r.status_code == 200 and r.json()["ready"], r.text


def test_full_cycle_and_restore_with_passphrase_only(c, srv):
    c.post("/api/accounts", json={"name": "Livret témoin", "asset_class": "epargne"})
    r = _put(c, srv).json()
    assert r["configured"] and not r["ready"]
    assert r["authorized_line"].startswith('restrict,command="internal-sftp" ssh-ed25519 ')
    # serveur pas encore approuvé : rien ne part
    assert c.post("/api/offsite/run").status_code == 400 and srv.files() == []
    t = c.post("/api/offsite/test").json()
    assert not t["trusted"] and t["fingerprint"].startswith("SHA256:")
    assert c.post("/api/offsite/trust", json={"fingerprint": "SHA256:autre"}).status_code == 400
    assert c.post("/api/offsite/trust", json={"fingerprint": t["fingerprint"]}).status_code == 200
    # clé pas encore autorisée sur l'autre machine
    r = c.post("/api/offsite/test")
    assert r.status_code == 400 and "authorized_keys" in r.json()["detail"]
    _ready(c, srv)
    assert c.post("/api/offsite/test").json()["ok"]
    r = c.post("/api/offsite/run")
    assert r.status_code == 200, r.text
    st = r.json()
    assert st["count"] == 1 and st["error"] == "" and st["last_ok"] and not st["warning"]
    d = os.path.join(srv.root, "sauve/patrimony")
    assert sorted(os.listdir(d)) == sorted([offsite.README_NAME, st["name"]])
    # restauration : fichier + phrase, rien d'autre
    with open(os.path.join(d, st["name"]), encoding="ascii") as fh:
        plain = decrypt_bytes(fh.read(), PHRASE)
    assert b"Livret t" not in open(os.path.join(d, st["name"]), "rb").read()
    out = os.path.join(srv.root, "restauree.db")
    with open(out, "wb") as fh:
        fh.write(plain)
    db = sqlite3.connect(out)
    assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert db.execute("SELECT COUNT(*) FROM accounts WHERE name='Livret témoin'").fetchone()[0] == 1
    assert db.execute("SELECT COUNT(*) FROM users").fetchone()[0] >= 1
    assert db.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 0
    db.close()
    assert c.get("/api/accounts").status_code == 200      # session en service intacte


def test_latest_copy_fetched_and_checked_with_the_typed_passphrase(c, srv):
    _ready(c, srv)
    assert "Aucune copie" in c.post("/api/offsite/fetch", json={"passphrase": PHRASE}).json()["detail"]
    name = c.post("/api/offsite/run").json()["name"]
    for bad in ("", "mauvaise-phrase-longue"):
        assert c.post("/api/offsite/fetch", json={"passphrase": bad}).status_code == 400
    r = c.post("/api/offsite/fetch", json={"passphrase": PHRASE})
    assert r.status_code == 200, r.text
    r = r.json()
    assert r["item"]["kind"] == "import" and r["item"]["name"][9:24] == name[10:25]
    assert r["copy"] == r["now"] and srv.files() == [name]


def test_secrets_never_exposed_and_file_modes(c, srv):
    _ready(c, srv)
    cfg = offsite.load()
    txt = c.get("/api/offsite").text
    assert PHRASE not in txt and cfg["key"] not in txt and "PRIVATE" not in txt
    base = os.path.join(str(config.DATA_DIR), "offsite")
    assert PHRASE not in open(os.path.join(base, "config.json")).read()
    for n in ("config.json", "id_ed25519"):
        path = os.path.join(base, n)
        assert os.path.isfile(path)
        if os.name == "posix":
            assert os.stat(path).st_mode & 0o077 == 0
    # modifier l'heure sans retaper la phrase : clé et empreinte gardées
    r = c.put("/api/offsite", json={"at": 5}).json()
    assert r["at"] == 5 and r["ready"] and offsite.load()["key"] == cfg["key"]
    # changer de serveur : empreinte à approuver de nouveau
    assert not c.put("/api/offsite", json={"host": "localhost"}).json()["ready"]


def test_host_key_change_stops_sending(c, srv):
    _ready(c, srv)
    srv.hostkey = paramiko.ECDSAKey.generate()
    r = c.post("/api/offsite/run")
    assert r.status_code == 400 and "empreinte" in r.json()["detail"]
    assert srv.files() == []
    assert c.post("/api/offsite/test").json()["changed"] is True


def test_corrupted_copy_is_refused_and_old_ones_kept(c, srv):
    _ready(c, srv)
    assert c.post("/api/offsite/run").status_code == 200
    before = srv.files()
    srv.corrupt = True
    r = c.post("/api/offsite/run")
    assert r.status_code == 400 and "ne correspond pas" in r.json()["detail"]
    assert srv.files() == before
    assert not [n for n in os.listdir(os.path.join(srv.root, "sauve/patrimony")) if n.endswith(".part")]
    st = c.get("/api/offsite").json()
    assert st["error"] and st["last_ok"]
    srv.corrupt, srv.readonly = False, True
    assert "Transfert impossible" in c.post("/api/offsite/run").json()["detail"]


def test_rotation_keeps_days_and_months_and_foreign_files():
    t0 = datetime(2026, 12, 23, 3, 0)
    mk = lambda d, h="030000": f"patrimony-{d:%Y%m%d}-{h}-2026.12.041.pat.b64"
    names = [mk(t0 - timedelta(days=i)) for i in range(500)] + [mk(t0, "120000"), "photo.jpg",
                                                               "patrimony-notes.txt"]
    gone = set(offsite.to_delete(names))
    kept = [n for n in names if n not in gone]
    assert "photo.jpg" in kept and "patrimony-notes.txt" in kept
    assert mk(t0, "120000") in kept and mk(t0) in gone          # la dernière du jour
    assert all(mk(t0 - timedelta(days=i)) in kept for i in range(1, 14))
    assert mk(datetime(2026, 11, 30)) in kept and mk(datetime(2026, 1, 31)) in kept
    assert mk(datetime(2025, 12, 31)) in gone
    assert len(kept) == 2 + 14 + 11


def test_tick_schedule_retry_and_disable(c, srv):
    _ready(c, srv)
    db = str(config.DB_PATH)
    day = datetime(2026, 12, 23, 3, 1, tzinfo=TZ)
    assert offsite.tick(db, day) is True                         # première copie
    assert offsite.tick(db, day + timedelta(hours=5)) is False
    srv.readonly = True
    nxt = day + timedelta(days=1)
    assert offsite.tick(db, nxt) is False and offsite.status()["error"]
    srv.readonly = False
    assert offsite.tick(db, nxt + timedelta(minutes=30)) is False  # pas de rafale
    assert offsite.tick(db, nxt + timedelta(minutes=61)) is True
    assert offsite.status()["error"] == "" and len(srv.files()) == 2
    c.put("/api/offsite", json={"on": False})
    assert offsite.tick(db, day + timedelta(days=9)) is False


def test_late_backup_raises_an_admin_alert(c, srv):
    _ready(c, srv)
    get = lambda: [x for x in c.get("/api/alerts").json()["items"] if x["code"] == "backup_late"]
    assert get() == []
    old = datetime.now(TZ).timestamp() - 5 * 86400
    offsite._state(last_ok=old, error="Serveur injoignable")
    a = get()
    assert len(a) == 1 and a[0]["severity"] == "high" and a[0]["params"]["days"] == 5
    assert "autre machine" in alerts.format_message(a, {"lang": "fr"})[1]
    c.post("/api/alerts/dismiss", json={"key": a[0]["key"]})
    assert get() == []
    offsite._state(last_ok=old + 86400)                          # nouvelle panne
    assert len(get()) == 1


def test_validation_admin_only_and_demo(c, srv, monkeypatch):
    assert "Phrase" in _put(c, srv, passphrase="").json()["detail"]
    for bad in ({"passphrase": "courte"}, {"host": "a b"}, {"host": ""}, {"port": 0}, {"port": "22"},
                {"user": ""}, {"path": "/"}, {"every": 5}, {"at": 24}, {"host": 3}):
        assert _put(c, srv, **bad).status_code == 400, bad
    assert not c.get("/api/offsite").json()["configured"]
    r = c.post("/api/family", json={"username": "membre", "password": "member-pass-2026", "mode": "standard"})
    assert r.status_code == 200, r.text
    m = TestClient(app.app)
    m.post("/api/auth/login", json={"username": "membre", "password": "member-pass-2026"})
    assert m.get("/api/offsite").status_code == 403
    assert m.post("/api/offsite/run").status_code == 403
    assert _put(m, srv).status_code == 403
    assert TestClient(app.app).get("/api/offsite").status_code == 401
    monkeypatch.setattr(config, "SEED_DEMO", True)
    assert _put(c, srv).status_code == 409


def test_forget_erases_local_secrets_only(c, srv):
    _ready(c, srv)
    c.post("/api/offsite/run")
    old = offsite.public_key()
    assert not c.delete("/api/offsite").json()["configured"]
    assert len(srv.files()) == 1
    assert offsite.public_key() != old
    conn = db_main()
    n = conn.execute("SELECT COUNT(*) FROM audit_log WHERE action LIKE 'Sauvegarde distante%'").fetchone()[0]
    conn.close()
    assert n >= 3
