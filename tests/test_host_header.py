"""GHSA-86qp-5c8j-p5mr (CVE-2026-48710) : un en-tête Host malformé
(contenant /, ? ou #) ne doit jamais permettre à un jeton à portée limitée
d'atteindre une route hors de sa portée."""
import os
import tempfile

_tmp = tempfile.mkdtemp(prefix="patrimony-host-")
os.environ["DATA_DIR"] = _tmp
os.environ["ADMIN_USER"] = "admin"
os.environ["ADMIN_PASSWORD"] = "admin-test-2026"
os.environ["COOKIE_SECURE"] = "0"
os.environ["SEED_DEMO"] = "0"

import pytest
from fastapi.testclient import TestClient

import src.app as app

# Hôtes forgés : l'URL reconstruite par Starlette <= 1.0.0 aurait pour chemin
# un chemin AUTORISÉ alors que la route réellement exécutée est interdite.
EVIL_HOSTS_CAPTURE = [
    "testserver/api/accounts?",
    "testserver/api/accounts#",
    "testserver/api/accounts?x=",
]
EVIL_HOSTS_CF = [
    "testserver/api/cf/sync/report?",
    "testserver/api/cf/sync/report#",
]


@pytest.fixture(scope="module")
def tokens():
    c = TestClient(app.app)
    r = c.post("/api/auth/login", json={"username": "admin", "password": "admin-test-2026"})
    assert r.status_code == 200, r.text
    cap = c.post("/api/tokens", json={"name": "cap", "scope": "capture"}).json()
    cf = c.post("/api/tokens", json={"name": "cf", "scope": "crowdfund"}).json()
    yield cap["token"], cf["token"]
    # base partagée entre modules de test : ne pas laisser de jetons derrière
    for t in (cap, cf):
        c.delete("/api/tokens/" + str(t["id"]))


def _get(raw, path, host):
    c = TestClient(app.app)
    return c.get(path, headers={"Authorization": "Bearer " + raw, "Host": host})


@pytest.mark.parametrize("host", EVIL_HOSTS_CAPTURE)
def test_capture_token_malformed_host_cannot_leave_scope(tokens, host):
    r = _get(tokens[0], "/api/tokens", host)
    assert r.status_code in (400, 403), (r.status_code, r.text[:200])


@pytest.mark.parametrize("host", EVIL_HOSTS_CF)
def test_crowdfund_token_malformed_host_cannot_leave_scope(tokens, host):
    r = _get(tokens[1], "/api/accounts", host)
    assert r.status_code in (400, 403), (r.status_code, r.text[:200])


def test_capture_token_normal_host_still_works(tokens):
    assert _get(tokens[0], "/api/accounts", "testserver").status_code == 200
