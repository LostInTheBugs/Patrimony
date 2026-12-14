"""Téléchargement de l'extension depuis les Paramètres (GET /api/extension[/download])."""
import io
import json
import os
import tempfile
import zipfile

DATA_DIR = tempfile.mkdtemp(prefix="pat-test-extdl-")
os.environ["DATA_DIR"] = DATA_DIR
os.environ["ADMIN_USER"] = "admin"
os.environ["ADMIN_PASSWORD"] = "admin-test-2026"
os.environ["COOKIE_SECURE"] = "0"
os.environ["SEED_DEMO"] = "0"

from fastapi.testclient import TestClient  # noqa: E402
import src.app as app  # noqa: E402
from src import config  # noqa: E402


def _client():
    c = TestClient(app.app)
    r = c.post("/api/auth/login", json={"username": "admin", "password": os.environ["ADMIN_PASSWORD"]})
    assert r.status_code == 200, r.text
    return c


def _manifest_version():
    return json.loads((config.EXTENSION_DIR / "manifest.json").read_text(encoding="utf-8"))["version"]


def test_auth_required():
    c = TestClient(app.app)
    assert c.get("/api/extension").status_code == 401
    assert c.get("/api/extension/download").status_code == 401


def test_info_gives_manifest_version():
    r = _client().get("/api/extension")
    assert r.status_code == 200
    assert r.json() == {"available": True, "version": _manifest_version()}


def test_download_zip_contains_extension():
    r = _client().get("/api/extension/download")
    assert r.status_code == 200
    assert r.headers["content-type"] == "application/zip"
    v = _manifest_version()
    assert f'filename="patrimony-capture-{v}.zip"' in r.headers["content-disposition"]
    z = zipfile.ZipFile(io.BytesIO(r.content))
    names = set(z.namelist())
    for f in ("manifest.json", "options.html", "options.js", "popup.js", "background.js", "icons/icon-128.png"):
        assert f"patrimony-capture/{f}" in names
    assert all(n.startswith("patrimony-capture/") for n in names)
    assert json.loads(z.read("patrimony-capture/manifest.json"))["version"] == v


def test_capture_token_cannot_download():
    c = _client()
    r = c.post("/api/tokens", json={"name": "cap", "scope": "capture"})
    assert r.status_code == 200, r.text
    tok = r.json()["token"]
    h = {"Authorization": "Bearer " + tok}
    try:
        assert TestClient(app.app).get("/api/extension/download", headers=h).status_code == 403
    finally:
        # la base est partagée entre modules de test : ne pas laisser de jeton derrière
        tid = r.json().get("id") or next(x["id"] for x in c.get("/api/tokens").json()["tokens"] if x["name"] == "cap")
        assert c.delete(f"/api/tokens/{tid}").status_code == 200


def test_missing_extension_dir(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "EXTENSION_DIR", tmp_path / "absent")
    c = _client()
    assert c.get("/api/extension").json() == {"available": False, "version": None}
    assert c.get("/api/extension/download").status_code == 404
