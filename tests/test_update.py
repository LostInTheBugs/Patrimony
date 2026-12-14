"""Tests du service et des routes de mise à jour (P4a) — AUCUN accès réseau.

Mêmes conventions que tests/test_app.py : environnement posé avant l'import
de src.app, base temporaire partagée, comptes uniques par test. Le service
lit config.DATA_DIR à chaque appel : chaque test le redirige vers tmp_path.
_fetch_releases (ou urlopen pour les tests d'en-têtes) est remplacé par
monkeypatch ; aucune requête GitHub ne part.
"""
import json
import os
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

_tmp = tempfile.mkdtemp(prefix="patrimony-test-update-")
os.environ["DATA_DIR"] = _tmp
os.environ["ADMIN_USER"] = "admin"
os.environ["ADMIN_PASSWORD"] = "admin-test-2026"
os.environ["COOKIE_SECURE"] = "0"
os.environ["SEED_DEMO"] = "0"
os.environ["VAULT_IDLE_MIN"] = "0"

import pytest
from fastapi.testclient import TestClient

import src.app as app
from src import config
from src.services import updates

PWD = "member-pass-2026"
NEWER = "2099.01.001"      # toujours plus récente que la version installée (VERSION)
OLDER = "2026.09.001"      # plus ancienne


@pytest.fixture(autouse=True)
def _data_dir(tmp_path, monkeypatch):
    """Chaque test travaille sur ses propres fichiers JSON d'état."""
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    yield


def _login(client: TestClient, username: str, password: str, expected: int = 200):
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == expected, r.text
    return r


def _make_member(admin_c: TestClient, username: str, mode: str = "standard"):
    r = admin_c.post("/api/family", json={
        "username": username, "display_name": username,
        "password": PWD, "mode": mode,
    })
    assert r.status_code == 200, r.text


def _admin_client() -> TestClient:
    c = TestClient(app.app)
    _login(c, "admin", "admin-test-2026")
    return c


def _raw(version: str, **kw) -> dict:
    """Une release GitHub brute (tels qu'ils viennent de l'API)."""
    r = {"tag_name": version, "draft": False, "prerelease": False,
         "published_at": "2026-12-01T10:00:00Z",
         "html_url": f"https://github.com/LostInTheBugs/Patrimony/releases/tag/{version}",
         "body": f"Notes {version}"}
    r.update(kw)
    return r


def _fake_fetch(monkeypatch, releases, etag="W/\"test\""):
    """Remplace _fetch_releases par une réponse 200 factice (aucun réseau)."""
    monkeypatch.setattr(updates, "_fetch_releases",
                        lambda old="": (200, releases, etag))


def _state_file(name: str) -> Path:
    return Path(config.DATA_DIR) / "updates" / name


# ---------------------------------------------------------------- unitaires

def test_vtuple_ordre():
    assert updates.vtuple("2026.09.074") < updates.vtuple("2026.09.074-c1")
    assert updates.vtuple("2026.09.074-c1") < updates.vtuple("2026.10.001")
    assert updates.vtuple("2026.10.001") < updates.vtuple("2026.10.001-c2")


def test_run_check_filtre(monkeypatch):
    _fake_fetch(monkeypatch, [
        _raw("2099.12.001"),
        _raw("v1.2.0"),                                # tag non conforme
        _raw("2099.11.002", draft=True),               # brouillon
        _raw("2099.11.003", prerelease=True),          # pré-version
        _raw("2099.10.001"),
        _raw(OLDER),
    ])
    st = updates.run_check()
    assert [r["version"] for r in st["changes"]] == ["2099.12.001", "2099.10.001"]
    assert st["latest"]["version"] == "2099.12.001"
    assert st["available"] is True
    assert st["check"]["error"] == ""
    brut = json.loads(_state_file("state.json").read_text(encoding="utf-8"))
    assert [r["version"] for r in brut["releases"]] == ["2099.12.001", "2099.10.001", OLDER]
    assert brut["etag"] == "W/\"test\""


def test_etag_if_none_match(monkeypatch):
    vues = []

    class Response:
        status = 200
        headers = {"ETag": "W/\"abc\""}

        def read(self):
            return json.dumps([_raw(NEWER)]).encode("utf-8")

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def faux_urlopen(req, timeout=None):
        vues.append(req)
        if req.headers.get("If-none-match") == "W/\"abc\"":
            raise urllib.error.HTTPError(req.full_url, 304, "Not Modified", {}, None)
        return Response()

    monkeypatch.setattr(urllib.request, "urlopen", faux_urlopen)
    st = updates.run_check()
    assert st["latest"]["version"] == NEWER
    assert "if-none-match" not in {k.lower() for k in vues[0].headers}   # 1er appel sans ETag
    st2 = updates.run_check()
    assert len(vues) == 2
    assert vues[1].headers.get("If-none-match") == "W/\"abc\""          # 2e appel avec
    assert [r["version"] for r in st2["changes"]] == [NEWER]            # 304 → cache conservé
    assert st2["check"]["error"] == ""


def test_erreur_reseau_notee(monkeypatch):
    _fake_fetch(monkeypatch, [_raw(NEWER)])
    st = updates.run_check()
    assert st["latest"]["version"] == NEWER

    def panne(*a, **kw):
        raise urllib.error.URLError("réseau injoignable")

    monkeypatch.setattr(updates, "_fetch_releases", panne)
    st2 = updates.run_check()          # ne lève pas
    assert "réseau injoignable" in st2["check"]["error"]
    assert [r["version"] for r in st2["changes"]] == [NEWER]   # cache conservé


def test_limite_debit(monkeypatch):
    def faux_urlopen(req, timeout=None):
        hdrs = {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "1893456000"}
        raise urllib.error.HTTPError(req.full_url, 403, "Forbidden", hdrs, None)

    monkeypatch.setattr(urllib.request, "urlopen", faux_urlopen)
    st = updates.run_check()
    assert "limite" in st["check"]["error"]


# ---------------------------------------------------------------- routes

def test_routes_garde_admin(monkeypatch):
    anon = TestClient(app.app)
    assert anon.get("/api/update").status_code == 401

    admin_c = _admin_client()
    _make_member(admin_c, "membre-update-f")

    membre = TestClient(app.app)
    _login(membre, "membre-update-f", PWD)
    assert membre.get("/api/update").status_code == 403

    r = admin_c.get("/api/update")
    assert r.status_code == 200
    st = r.json()
    assert st["current"] == config.VERSION
    assert st["mode"] in ("server", "desktop")
    assert st["available"] is False

    _fake_fetch(monkeypatch, [_raw(NEWER)])
    assert admin_c.post("/api/update/check").status_code == 200


def test_apply_demande(monkeypatch):
    _fake_fetch(monkeypatch, [_raw(NEWER)])
    updates.run_check()
    c = _admin_client()
    r = c.post("/api/update/apply")
    assert r.status_code == 200, r.text
    st = r.json()
    assert st["request"]["version"] == NEWER
    assert st["request"]["by"] == "admin"
    req_file = _state_file("update-request.json")
    assert json.loads(req_file.read_text(encoding="utf-8"))["version"] == NEWER

    assert c.post("/api/update/apply").status_code == 409      # déjà en attente

    r3 = c.delete("/api/update/request")
    assert r3.status_code == 200
    assert r3.json()["request"] is None
    assert not req_file.exists()


def test_apply_deja_a_jour(monkeypatch):
    _fake_fetch(monkeypatch, [_raw(OLDER)])
    updates.run_check()
    c = _admin_client()
    r = c.post("/api/update/apply")
    assert r.status_code == 400
    assert "Déjà à jour" in r.json()["detail"]


def test_apply_mode_desktop(monkeypatch):
    monkeypatch.setenv("PAT_UPDATE_MODE", "desktop")
    _fake_fetch(monkeypatch, [_raw(NEWER)])
    updates.run_check()
    c = _admin_client()
    r = c.post("/api/update/apply")
    assert r.status_code == 400
    assert "bureau" in r.json()["detail"]
    assert not _state_file("update-request.json").exists()


def test_settings(monkeypatch):
    c = _admin_client()
    assert c.put("/api/update/settings", json={"check_interval_s": 123}).status_code == 400

    r = c.put("/api/update/settings", json={"check_interval_s": 3600, "auto_apply": True})
    assert r.status_code == 200, r.text
    assert r.json()["settings"] == {"check_interval_s": 3600, "auto_apply": True}

    brut = json.loads(_state_file("settings.json").read_text(encoding="utf-8"))
    assert brut["check_interval_s"] == 3600
    assert brut["auto_apply"] is True


def test_tick_auto_apply(monkeypatch):
    _fake_fetch(monkeypatch, [_raw(NEWER)])
    c = _admin_client()
    assert c.put("/api/update/settings", json={"auto_apply": True}).status_code == 200

    updates.tick()          # premier tick : pas de checked_at → vérifie puis dépose
    req_file = _state_file("update-request.json")
    assert req_file.exists()
    assert json.loads(req_file.read_text(encoding="utf-8"))["version"] == NEWER


def test_tick_sans_auto_apply(monkeypatch):
    _fake_fetch(monkeypatch, [_raw(NEWER)])
    updates.tick()
    assert not _state_file("update-request.json").exists()


def test_erreurs_traduites_en_anglais(monkeypatch):
    _fake_fetch(monkeypatch, [_raw(OLDER)])
    updates.run_check()
    c = _admin_client()
    r = c.post("/api/update/apply", headers={"Accept-Language": "en"})
    assert r.status_code == 400
    assert r.json()["detail"] == f"Already up to date ({config.VERSION})"
    r2 = c.put("/api/update/settings", json={"check_interval_s": 5},
               headers={"Accept-Language": "en"})
    assert r2.status_code == 400
    assert r2.json()["detail"] == "Invalid check interval"


def test_etat_applicateur_en_cours_et_journal():
    """L'interface suit la mise à jour : version en cours et fin du journal de l'hôte."""
    _state_file("x").parent.mkdir(parents=True, exist_ok=True)
    _state_file("update-applier.json").write_text(
        json.dumps({"seen_at": 100.0, "running": NEWER, "running_at": 99.0}), encoding="utf-8")
    lignes = [f"[2026-12-14 20:00:{i:02d}] ligne {i}" for i in range(60)]
    _state_file("update.log").write_text("\n".join(lignes) + "\n", encoding="utf-8")
    st = _admin_client().get("/api/update").json()
    assert st["applier"]["running"] == NEWER
    assert st["applier"]["running_at"] == 99.0
    assert st["log"] == lignes[-updates.LOG_TAIL_LINES:]


def test_journal_absent_ou_volumineux():
    assert updates.log_tail() == []          # crée aussi le dossier updates/
    long = ["x" * 300 + f" {i}" for i in range(200)]       # > 16 Ko : seule la fin est lue
    _state_file("update.log").write_text("\n".join(long), encoding="utf-8")
    tail = updates.log_tail()
    assert tail[-1] == long[-1]
    assert len(tail) == updates.LOG_TAIL_LINES
