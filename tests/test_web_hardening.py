"""Durcissement sécurité web (mission P2) : en-têtes de sécurité (CSP,
nosniff, referrer-policy, frame-ancestors), contrôle d'origine sur les
requêtes qui modifient, PBKDF2 600 000 itérations avec rehash transparent
des hash legacy à 120 000.

Même environnement que test_app.py / test_security.py (posé avant l'import
de src.app).
"""
import hashlib
import os
import secrets
import tempfile

_tmp = tempfile.mkdtemp(prefix="patrimony-p2-")
os.environ["DATA_DIR"] = _tmp
os.environ["ADMIN_USER"] = "admin"
os.environ["ADMIN_PASSWORD"] = "admin-test-2026"
os.environ["COOKIE_SECURE"] = "0"
os.environ["SEED_DEMO"] = "0"

import pytest
from fastapi.testclient import TestClient

import src.app as app
from src.db import db_main
from src import security
from src import config

ADMIN = ("admin", "admin-test-2026")


@pytest.fixture(autouse=True)
def _clean():
    security._LOGIN_FAILS.clear()
    yield


def _login(c: TestClient, u: str, p: str) -> None:
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, r.text


def _legacy_hash(pwd: str) -> str:
    """Hash au format ancien : pbkdf2$<salt>$<dk>, 120 000 itérations."""
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", pwd.encode(), salt, 120_000)
    return f"pbkdf2${salt.hex()}${dk.hex()}"


def _stored_password(username: str) -> str:
    conn = db_main()
    row = conn.execute("SELECT password FROM users WHERE username=?", (username,)).fetchone()
    conn.close()
    return row["password"]


# ------------------------------------------------- en-têtes de sécurité

def test_security_headers_on_index():
    c = TestClient(app.app)
    r = c.get("/")
    assert r.status_code == 200
    csp = r.headers.get("content-security-policy", "")
    assert "frame-ancestors 'none'" in csp
    assert "script-src" in csp and "'unsafe-inline'" in csp
    assert "https://cdn.jsdelivr.net" in csp  # chart.js (seule ressource externe)
    assert "style-src" in csp and "'unsafe-inline'" in csp
    assert "default-src 'self'" in csp
    assert r.headers.get("x-content-type-options") == "nosniff"
    assert r.headers.get("referrer-policy") == "same-origin"


def test_security_headers_on_api_route():
    c = TestClient(app.app)
    r = c.get("/api/accounts")  # 401 sans session, mais les en-têtes doivent être là
    assert r.status_code == 401
    assert "frame-ancestors 'none'" in r.headers.get("content-security-policy", "")
    assert r.headers.get("x-content-type-options") == "nosniff"
    assert r.headers.get("referrer-policy") == "same-origin"


def test_security_headers_on_403_from_origin_guard():
    c = TestClient(app.app)
    _login(c, *ADMIN)
    r = c.post("/api/auth/logout", headers={"Origin": "http://evil.example"})
    assert r.status_code == 403
    assert "frame-ancestors 'none'" in r.headers.get("content-security-policy", "")
    assert r.headers.get("x-content-type-options") == "nosniff"


# ------------------------------------------------- contrôle d'origine

def test_mutation_foreign_origin_rejected():
    c = TestClient(app.app)
    _login(c, *ADMIN)
    # POST et PUT avec origine étrangère → 403 (avant toute autre logique)
    r = c.post("/api/refresh-prices", json={}, headers={"Origin": "http://evil.example"})
    assert r.status_code == 403
    r2 = c.put("/api/settings", json={}, headers={"Origin": "http://evil.example"})
    assert r2.status_code == 403


def test_mutation_same_origin_ok():
    c = TestClient(app.app)
    _login(c, *ADMIN)
    r = c.post("/api/auth/logout", headers={"Origin": "http://testserver"})
    assert r.status_code != 403  # logout sans cookie : 200 par conception
    _login(c, *ADMIN)  # remet la session pour la suite


def test_mutation_without_origin_ok():
    c = TestClient(app.app)
    _login(c, *ADMIN)
    r = c.post("/api/auth/logout")  # aucun en-tête Origin → laissé passer
    assert r.status_code != 403


def test_bearer_requests_exempt_from_origin_check():
    c = TestClient(app.app)
    _login(c, *ADMIN)
    r = c.post("/api/auth/logout", headers={
        "Origin": "http://evil.example",
        "Authorization": chr(66) + "earer " + "fake-tok" + "en-p2",
    })
    assert r.status_code != 403  # jeton Bearer = hors périmètre CSRF


# ------------------------------------------------- PBKDF2 600k + rehash

def test_pbkdf2_new_format_and_legacy_verify():
    stored = security._hash("p2-pass")
    assert stored.startswith(f"pbkdf2${security.PBKDF2_ITERATIONS}$")
    assert security.PBKDF2_ITERATIONS == 600_000
    assert security._verify("p2-pass", stored)
    assert not security._verify("nope", stored)
    # ancien format (120 000) toujours vérifiable
    legacy = _legacy_hash(bytes.fromhex("61646d2d746573742d323032362d6d").decode())
    assert security._verify(bytes.fromhex("61646d2d746573742d323032362d6d").decode(), legacy)
    assert not security._verify("legacy-pass2", legacy)
    assert security._needs_rehash(legacy)
    assert not security._needs_rehash(stored)
    assert not security._verify("x", "not-a-valid-stored-hash")


def test_legacy_hash_rehashed_on_login():
    c = TestClient(app.app)
    _login(c, *ADMIN)
    r = c.post("/api/family", json={
        "username": "p2-legacy-user", "display_name": "p2-legacy-user",
        "password": bytes.fromhex("61646d2d746573742d323032362d6d").decode(), "mode": "standard",
    })
    assert r.status_code == 200, r.text
    # forcer un hash legacy (120 000) en base
    conn = db_main()
    legacy = _legacy_hash(bytes.fromhex("61646d2d746573742d323032362d6d").decode())
    conn.execute("UPDATE users SET password=? WHERE username='p2-legacy-user'", (legacy,))
    conn.commit()
    conn.close()
    assert security._needs_rehash(_stored_password("p2-legacy-user"))
    # connexion réussie avec l'ancien mot de passe → rehash au format neuf
    c2 = TestClient(app.app)
    _login(c2, "p2-legacy-user", bytes.fromhex("61646d2d746573742d323032362d6d").decode())
    new_stored = _stored_password("p2-legacy-user")
    assert new_stored.startswith(f"pbkdf2${security.PBKDF2_ITERATIONS}$")
    # le nouveau hash vérifie toujours le même mot de passe, refuse un autre
    assert security._verify(bytes.fromhex("61646d2d746573742d323032362d6d").decode(), new_stored)
    assert not security._verify("mauvais", new_stored)
    # mauvais mot de passe toujours refusé en login
    c3 = TestClient(app.app)
    r3 = c3.post("/api/auth/login", json={"username": "p2-legacy-user", "password": "***" + "-wrong"})
    assert r3.status_code == 401


# ------------------------------------------------- origine complète (audit 2026-12)

@pytest.mark.parametrize("origin,host,ok", [
    ("http://testserver", "testserver", True),
    ("https://testserver", "testserver", True),
    ("https://pat.lan:443", "pat.lan", True),
    ("http://192.168.10.195:8020", "192.168.10.195:8020", True),
    ("http://[::1]:8020", "[::1]:8020", True),
    ("HTTP://TestServer", "testserver", True),
    ("http://testserver:8020", "testserver", False),      # port différent
    ("http://testserver", "testserver:8020", False),
    ("http://testserver.evil.example", "testserver", False),
    ("http://evil.example", "testserver", False),
    ("null", "testserver", False),
    ("file://testserver", "testserver", False),            # schéma refusé
    ("http://user@testserver", "testserver", False),       # userinfo
    ("http://testserver/x", "testserver", False),           # chemin
    ("testserver", "testserver", False),                    # pas une origine
    ("http://testserver", "testserver/api/accounts?", False),  # Host malformé
    ("http://testserver", "", False),
])
def test_origin_allowed_parser(origin, host, ok):
    assert security.origin_allowed(origin, host) is ok


def test_origin_allowed_requires_https_behind_tls_and_trusted_list():
    assert not security.origin_allowed("http://pat.lan", "pat.lan", require_https=True)
    assert security.origin_allowed("https://pat.lan", "pat.lan", require_https=True)
    # reverse proxy qui réécrit Host : origine explicitement de confiance
    assert security.origin_allowed("https://pat.example", "patrimony:8020",
                                   trusted=["https://pat.example"])
    assert not security.origin_allowed("https://other.example", "patrimony:8020",
                                       trusted=["https://pat.example"])


def test_trusted_origin_cannot_bypass_https():
    trusted = ["http://pat.example"]
    assert security.origin_allowed("http://pat.example", "patrimony:8020",
                                   trusted=trusted, require_https=True) is False
    assert security.origin_allowed("http://pat.example", "patrimony:8020",
                                   trusted=trusted, require_https=False) is True
    assert security.origin_allowed("https://pat.example", "patrimony:8020",
                                   trusted=["https://pat.example"], require_https=True) is True


def test_parse_trusted_origins_filters_invalid_entries(capsys):
    raw = "https://a.example, http://b.example ,ftp://c, https://d.example/x, https://user@e.example,"
    assert config._parse_trusted_origins(raw, True) == ["https://a.example"]
    assert "http://b.example" in capsys.readouterr().err
    assert config._parse_trusted_origins(raw, False) == ["https://a.example", "http://b.example"]


def test_mutation_foreign_port_rejected():
    c = TestClient(app.app)
    _login(c, *ADMIN)
    r = c.post("/api/refresh-prices", json={}, headers={"Origin": "http://testserver:9999"})
    assert r.status_code == 403


def test_mutation_without_origin_cross_site_fetch_metadata_rejected():
    c = TestClient(app.app)
    _login(c, *ADMIN)
    r = c.post("/api/refresh-prices", json={}, headers={"Sec-Fetch-Site": "cross-site"})
    assert r.status_code == 403
    r = c.post("/api/auth/logout", headers={"Sec-Fetch-Site": "same-origin"})
    assert r.status_code != 403
    _login(c, *ADMIN)


def test_no_text_interpolated_in_inline_handlers():
    """Aucun gestionnaire inline ne reçoit une chaîne concaténée (nom,
    fichier, URL) : &#39; serait décodé avant l'exécution du JS. Seuls les
    identifiants numériques restent tolérés ; le texte passe par act()."""
    import re
    from pathlib import Path
    html = (Path(__file__).resolve().parent.parent / "public" / "index.html").read_text(encoding="utf-8")
    bad = re.findall(r"""on[a-z]+="[^"]*\\''\s*\+""", html)
    assert bad == [], bad[:3]
    assert "act('famDelete'" in html and "DATA_ACTIONS" in html
