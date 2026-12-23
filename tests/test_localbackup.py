"""Sauvegardes automatiques gardées sur le serveur (src/localbackup.py) :
copie, restauration, rotation, calendrier, alerte, droits, noms de fichiers."""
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
    assert m.post("/api/backups/restore", json={"name": "x"}).status_code == 403
    assert TestClient(app.app).get("/api/backups").status_code == 401
    r = c.post("/api/tokens", json={"name": "t", "scope": "full"})
    assert r.status_code == 200, r.text
    tok = r.json()["token"]
    assert TestClient(app.app).get("/api/backups", headers={"Authorization": "Bearer " + tok}).status_code == 403
    c.delete(f"/api/tokens/{r.json()['id']}")
    monkeypatch.setattr(config, "SEED_DEMO", True)
    assert c.post("/api/backups/run").status_code == 409
