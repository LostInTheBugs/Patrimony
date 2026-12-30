"""Sauvegardes automatiques gardées sur le serveur (src/localbackup.py) :
copie, restauration, rotation, calendrier, alerte, droits, noms de fichiers."""
import base64
import os
import sqlite3
import tempfile
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="patrimony-loc-")
os.environ["ADMIN_USER"] = "admin"
os.environ["ADMIN_PASSWORD"] = "admin-test-2026"
os.environ["COOKIE_SECURE"] = "0"
os.environ["SEED_DEMO"] = "0"

import pytest
from fastapi.testclient import TestClient

import src.app as app
from src import config, localbackup, vault
from src.backup_crypto import encrypt_bytes

TZ = ZoneInfo("Europe/Paris")
DAY = datetime(2026, 12, 23, 3, 1, tzinfo=TZ)


def _login(user="admin", pwd="admin-test-2026"):
    c = TestClient(app.app)
    r = c.post("/api/auth/login", json={"username": user, "password": pwd})
    assert r.status_code == 200, r.text
    return c


@pytest.fixture()
def c():
    for p in list(localbackup._auto_dir().iterdir()) + list(localbackup._root().glob("*.db")):
        p.unlink()
    return _login()


def _names(c):
    return [a["name"] for a in c.get("/api/accounts").json()["accounts"]]


def test_backup_then_restore_whole_database(c):
    c.post("/api/accounts", json={"name": "Avant", "asset_class": "epargne"})
    st = c.post("/api/backups/run").json()
    assert st["last_ok"] and not st["error"] and len(st["items"]) == 1
    name = st["items"][0]["name"]
    path = localbackup._auto_dir() / name
    if os.name == "posix":
        assert path.stat().st_mode & 0o077 == 0
    c.post("/api/accounts", json={"name": "Après", "asset_class": "epargne"})
    vault.VAULTS["fantome"] = {"conn": None, "sessions": set()}
    r = c.post("/api/backups/restore", json={"name": name})
    assert r.status_code == 200, r.text
    assert vault.VAULTS == {}
    assert c.get("/api/accounts").status_code == 401            # sessions fermées
    c2 = _login()
    assert "Avant" in _names(c2) and "Après" not in _names(c2)
    items = c2.get("/api/backups").json()["items"]
    assert sorted(x["kind"] for x in items) == ["auto", "before"]
    # et retour à l'état mis de côté
    assert c2.post("/api/backups/restore", json={"name": r.json()["kept"]}).status_code == 200
    c3 = _login()
    assert "Après" in _names(c3)
    conn = sqlite3.connect(config.DB_PATH)
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    conn.close()


def test_update_backup_listed_and_old_schema_migrated(c):
    src, name = sqlite3.connect(config.DB_PATH), "app-20261221-143200-2026.12.039.db"
    dst = sqlite3.connect(localbackup._root() / name)
    src.backup(dst)
    dst.execute("DROP TABLE alert_prefs")                      # table ajoutée par une version ultérieure
    dst.commit()
    dst.close()
    src.close()
    it = c.get("/api/backups").json()["items"]
    assert [(x["kind"], x["version"]) for x in it] == [("update", "2026.12.039")]
    assert c.post("/api/backups/restore", json={"name": name}).status_code == 200
    assert _login().get("/api/alerts").status_code == 200


def test_broken_or_unknown_copy_changes_nothing(c):
    bad = "patrimony-20261201-030000-2026.12.001.db"
    (localbackup._auto_dir() / bad).write_bytes(b"pas une base")
    before = _names(c)
    for name in (bad, "", "state.json", "../app.db", "patrimony-20261202-030000-2026.12.001.db"):
        assert c.post("/api/backups/restore", json={"name": name}).status_code == 400, name
    assert _names(c) == before                                  # session et données intactes
    for name in ("state.json", "..%2Fapp.db", "..%2F..%2Fapp.db"):
        assert c.get("/api/backups/file/" + name).status_code == 404, name


def test_download(c):
    name = c.post("/api/backups/run").json()["items"][0]["name"]
    r = c.get("/api/backups/file/" + name)
    assert r.status_code == 200 and r.content.startswith(b"SQLite format 3")
    assert name in r.headers["content-disposition"]


def test_nightly_schedule_on_by_default_retry_and_alert(c, monkeypatch):
    db = str(config.DB_PATH)
    assert localbackup.tick(db, DAY) is True
    assert localbackup.tick(db, DAY + timedelta(hours=20)) is False
    nxt = DAY + timedelta(days=1)
    with monkeypatch.context() as m:
        m.setattr(localbackup.shutil, "disk_usage", lambda p: type("U", (), {"free": 0}))
        assert localbackup.tick(db, nxt) is False
        assert "Espace disque" in localbackup.status()["error"]
    assert localbackup.tick(db, nxt + timedelta(minutes=30)) is False
    assert localbackup.tick(db, nxt + timedelta(minutes=61)) is True
    alert = lambda: [x for x in c.get("/api/alerts").json()["items"] if x["code"] == "backup_local"]
    localbackup._state(last_ok=datetime.now(TZ).timestamp())
    assert alert() == []
    localbackup._state(last_ok=datetime.now(TZ).timestamp() - 3 * 86400)
    assert alert()[0]["params"]["days"] == 3
    assert c.put("/api/backups", json={"on": 0}).json()["on"] is False
    assert alert() == [] and localbackup.tick(db, nxt + timedelta(days=5)) is False


def test_two_copies_in_the_same_second_do_not_overwrite(c):
    db = str(config.DB_PATH)
    a, b = localbackup.run(db, DAY), localbackup.run(db, DAY)
    assert a != b and len(localbackup.listing()) == 2


def test_rotation(c):
    d = localbackup._auto_dir()
    for i in range(60):
        (d / f"patrimony-{DAY - timedelta(days=i):%Y%m%d}-030000-2026.12.045.db").touch()
    for h in range(4, 12):
        (d / f"patrimony-20261223-{h:02d}0000-2026.12.045.db").touch()
        (d / f"avant-restauration-20261223-{h:02d}0000-2026.12.045.db").touch()
    localbackup._rotate()
    left = sorted(p.name for p in d.glob("*.db"))
    assert len([n for n in left if n.startswith("avant")]) == 3
    auto = [n for n in left if n.startswith("patrimony")]
    # 14 jours + 4 autres du 23 (les 5 plus récentes) + fin novembre et fin octobre
    assert len(auto) == 14 + 4 + 2


def test_admin_browser_session_only_and_validation(c, monkeypatch):
    for bad in ({"at": 24}, {"at": "3"}, {"on": 5}):
        assert c.put("/api/backups", json=bad).status_code == 400, bad
    c.post("/api/family", json={"username": "membre-loc", "password": "member-pass-2026", "mode": "standard"})
    m = _login("membre-loc", "member-pass-2026")
    assert m.get("/api/backups").status_code == 403
    for path in ("restore", "check", "import"):
        assert m.post("/api/backups/" + path, json={"name": "x"}).status_code == 403
    assert TestClient(app.app).get("/api/backups").status_code == 401
    r = c.post("/api/tokens", json={"name": "t", "scope": "full"})
    assert r.status_code == 200, r.text
    tok = r.json()["token"]
    assert TestClient(app.app).get("/api/backups", headers={"Authorization": "Bearer " + tok}).status_code == 403
    c.delete(f"/api/tokens/{r.json()['id']}")
    monkeypatch.setattr(config, "SEED_DEMO", True)
    assert c.post("/api/backups/run").status_code == 409


def _import(c, filename, data, phrase=""):
    return c.post("/api/backups/import", json={
        "filename": filename, "data": base64.b64encode(data).decode(), "passphrase": phrase})


def _leftovers():
    return [p.name for p in localbackup._auto_dir().iterdir() if p.name.startswith(".") or p.name.endswith(".part")]


def test_check_counts_the_copy_without_touching_anything(c):
    c.post("/api/accounts", json={"name": "Un", "asset_class": "epargne"})
    st = c.post("/api/backups/run").json()
    conn = sqlite3.connect(config.DB_PATH)
    n = conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0]      # tous les membres
    conn.close()
    assert st["checked"]["accounts"] == n >= 1 and st["checked"]["members"][0] == "admin"
    c.post("/api/accounts", json={"name": "Deux", "asset_class": "epargne"})
    name = st["items"][0]["name"]
    raw = (localbackup._auto_dir() / name).read_bytes()
    r = c.post("/api/backups/check", json={"name": name}).json()
    assert (r["copy"]["accounts"], r["now"]["accounts"], r["newer"]) == (n, n + 1, False)
    assert r["item"]["name"] == name
    assert (localbackup._auto_dir() / name).read_bytes() == raw and _leftovers() == []
    assert c.get("/api/accounts").status_code == 200
    assert c.post("/api/backups/check", json={"name": "../app.db"}).status_code == 400


def test_downloaded_or_encrypted_file_can_be_added_and_restored(c):
    c.post("/api/accounts", json={"name": "Dans la copie", "asset_class": "epargne"})
    name = c.post("/api/backups/run").json()["items"][0]["name"]
    data = c.get("/api/backups/file/" + name).content
    c.post("/api/accounts", json={"name": "Après la copie", "asset_class": "epargne"})
    # renommé par le navigateur : date et version d'origine retrouvées
    r = _import(c, name.replace(".db", " (1).db"), data)
    assert r.status_code == 200, r.text
    it = r.json()["item"]
    assert it["kind"] == "import" and it["name"] == name.replace("patrimony-", "importee-")
    enc = encrypt_bytes(data, "phrase de test très longue").encode("ascii")
    fn = "patrimony-20261220-030000-2026.12.030.pat.b64"
    assert "phrase" in _import(c, fn, enc).json()["detail"]
    assert "Mot de passe invalide" in _import(c, fn, enc, "mauvaise phrase").json()["detail"]
    r = _import(c, fn, enc, "phrase de test très longue")
    assert r.status_code == 200, r.text
    it = r.json()["item"]
    assert it["version"] == "2026.12.030" and it["at"].startswith("2026-12-20T03:00")
    assert c.post("/api/backups/restore", json={"name": it["name"]}).status_code == 200
    names = _names(_login())
    assert "Dans la copie" in names and "Après la copie" not in names


def test_foreign_files_are_refused_and_not_kept(c, tmp_path):
    other = tmp_path / "autre.db"
    db = sqlite3.connect(other)
    db.execute("CREATE TABLE t(x)")
    db.commit()
    db.close()
    trig = tmp_path / "piege.db"
    src, dst = sqlite3.connect(config.DB_PATH), sqlite3.connect(trig)
    src.backup(dst)
    dst.execute("CREATE TRIGGER z AFTER DELETE ON sessions BEGIN DELETE FROM users; END")
    dst.commit()
    dst.close()
    src.close()
    export = c.post("/api/export/encrypted", json={"password": "phrase export 2026"}).json()["payload"].encode()
    for data, phrase, msg in (
        (other.read_bytes(), "", "illisible"), (trig.read_bytes(), "", "illisible"),
        (b"SQLite format 3\x00" + b"x" * 5000, "", "illisible"), (b"\xff\xfe", "p", "pas une sauvegarde"),
        (b"bonjour", "p", "illisible"), (b"", "", "manquant"),
        (c.get("/api/export").content, "", "un seul compte"), (export, "phrase export 2026", "un seul compte"),
    ):
        r = _import(c, "x.db", data, phrase)
        assert r.status_code == 400 and msg in r.json()["detail"], (data[:20], r.text)
    assert localbackup.listing() == [] and _leftovers() == []


def test_copy_from_a_newer_version_waits_for_the_update(c):
    name = c.post("/api/backups/run").json()["items"][0]["name"]
    data = (localbackup._auto_dir() / name).read_bytes()
    r = _import(c, "patrimony-20991231-030000-2099.12.001.db", data).json()
    assert r["newer"] is True
    r = c.post("/api/backups/restore", json={"name": r["item"]["name"]})
    assert r.status_code == 400 and "plus récente" in r.json()["detail"]
    assert c.get("/api/accounts").status_code == 200


def test_added_files_rotate_by_date_added(c):
    name = c.post("/api/backups/run").json()["items"][0]["name"]
    data = (localbackup._auto_dir() / name).read_bytes()
    for i, day in enumerate(("20261204", "20261203", "20261202", "20261201")):
        n = localbackup.import_file(f"patrimony-{day}-030000-2026.12.030.db", data)
        os.utime(localbackup._auto_dir() / n, (1000 + i, 1000 + i))
    localbackup._rotate()
    left = [x["at"][:10] for x in localbackup.listing() if x["kind"] == "import"]
    assert left == ["2026-12-03", "2026-12-02", "2026-12-01"]      # la première ajoutée part
