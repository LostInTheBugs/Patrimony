"""R2 — route /api/reliability (SPEC-fiabilite.md §3) : 8 cas.

Un membre dédié par cas (_new_member) pour isoler les données ; comptes créés
via l'API comme tests/test_review.py. valuation_mode auto / symbol / taux FX /
prix : UPDATE ou INSERT direct via src.db.db() (commit + close). Dates
relatives à date.today().
"""
import os
import tempfile
from datetime import date, timedelta

import pytest

DATA_DIR = tempfile.mkdtemp(prefix="pat-test-reliability-")
os.environ["DATA_DIR"] = DATA_DIR
os.environ["ADMIN_USER"] = "admin"
os.environ["ADMIN_PASSWORD"] = "admin-test-2026"
os.environ["COOKIE_SECURE"] = "0"
os.environ["SEED_DEMO"] = "0"

ADMIN_PWD = os.environ["ADMIN_PASSWORD"]
MEMBER_PWD = "rel-" + "pwd-2026-long"

from fastapi.testclient import TestClient  # noqa: E402
import src.app as app  # noqa: E402
from src.db import db  # noqa: E402


def _login(c, user="admin", pwd=os.environ["ADMIN_PASSWORD"]):
    r = c.post("/api/auth/login", json={"username": user, "password": pwd})
    assert r.status_code == 200, r.text


@pytest.fixture(scope="module")
def admin_c():
    c = TestClient(app.app)
    _login(c)
    yield c


def _new_member(admin_c, username):
    r = admin_c.post("/api/family", json={"username": username,
                                          "password": MEMBER_PWD,
                                          "mode": "standard"})
    assert r.status_code == 200, r.text
    c = TestClient(app.app)
    _login(c, username, MEMBER_PWD)
    return c


def _acc(c, name, **kw):
    r = c.post("/api/accounts", json={"name": name, "asset_class": "comptes", **kw})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def _val(c, acc, value, d):
    r = c.post(f"/api/accounts/{acc}/valuation",
               json={"value": value, "val_date": d.isoformat()})
    assert r.status_code == 200, r.text


def _val_src(acc, value, d, source):
    """Valorisation avec source non-manuelle : l'API fige source='manual'."""
    conn = db()
    try:
        conn.execute(
            "INSERT INTO valuations (account_id, val_date, value, source) VALUES (?,?,?,?)",
            (acc, d.isoformat(), value, source))
        conn.commit()
    finally:
        conn.close()


def _upd(acc, **fields):
    sets = ", ".join(f"{k}=?" for k in fields)
    conn = db()
    try:
        conn.execute(f"UPDATE accounts SET {sets} WHERE id=?",
                     (*fields.values(), acc))
        conn.commit()
    finally:
        conn.close()


def _fx(ccy, d, rate):
    conn = db()
    try:
        conn.execute(
            "INSERT OR REPLACE INTO fx_rates (ccy, rate_date, rate) VALUES (?,?,?)",
            (ccy, d.isoformat(), rate))
        conn.commit()
    finally:
        conn.close()


def _price(symbol, d, price):
    conn = db()
    try:
        conn.execute(
            "INSERT OR REPLACE INTO prices (symbol, price, currency, ts) VALUES (?,?,?,?)",
            (symbol, price, "EUR", d.isoformat()))
        conn.commit()
    finally:
        conn.close()


def _del_fx(ccy):
    conn = db()
    try:
        conn.execute("DELETE FROM fx_rates WHERE ccy=?", (ccy,))
        conn.commit()
    finally:
        conn.close()


def _rel(c):
    r = c.get("/api/reliability")
    assert r.status_code == 200, r.text
    return r.json()


def _by_name(d, name):
    for a in d["accounts"]:
        if a["name"] == name:
            return a
    raise AssertionError(f"compte {name!r} absent de la réponse")


def test_1_manual_eur_frais_ok(admin_c):
    c = _new_member(admin_c, "rel201")
    acc = _acc(c, "Compte courant", asset_class="comptes")
    _val(c, acc, 1000.0, date.today() - timedelta(days=10))
    d = _rel(c)
    a = d["accounts"][0]
    assert a["name"] == "Compte courant"
    assert a["status"] == "ok"
    assert a["origin"] == "manual"
    assert a["days"] == 10
    assert a["issues"] == []
    assert d["score"] == 100.0
    assert d["counts"]["total"] == 1 and d["counts"]["ok"] == 1


def test_2_epargne_stale_warn_puis_stale(admin_c):
    c = _new_member(admin_c, "rel202")
    today = date.today()
    a60 = _acc(c, "Livret A", asset_class="epargne")
    _val(c, a60, 5000.0, today - timedelta(days=60))
    a100 = _acc(c, "LEP", asset_class="epargne")
    _val(c, a100, 3000.0, today - timedelta(days=100))
    d = _rel(c)
    w = _by_name(d, "Livret A")
    assert w["days"] == 60
    assert "stale" in w["issues"]
    assert w["status"] == "warn"          # 60 <= 2 x 45 : avertissement
    s = _by_name(d, "LEP")
    assert s["days"] == 100
    assert "stale" in s["issues"]
    assert s["status"] == "stale"         # 100 > 2 x 45 : critique


def test_3_sans_valorisation_missing_en_tete(admin_c):
    c = _new_member(admin_c, "rel203")
    _acc(c, "Compte orphelin", asset_class="comptes")
    d = _rel(c)
    assert d["counts"]["missing"] == 1
    assert len(d["accounts"]) == 1
    a = d["accounts"][0]                  # missing en tête de liste
    assert a["status"] == "missing"
    assert "no_valuation" in a["issues"]
    assert a["days"] is None and a["value"] is None
    assert d["score"] is None             # total 0 → null


def test_4_crypto_auto_prix_frais_puis_stale(admin_c):
    c = _new_member(admin_c, "rel204")
    today = date.today()
    acc = _acc(c, "BTC auto", asset_class="crypto")
    _upd(acc, valuation_mode="auto", symbol="BTC", cost_basis=5000.0)
    _val_src(acc, 8000.0, today - timedelta(days=3), "auto")
    _price("BTC", today, 80000.0)
    d = _rel(c)
    a = _by_name(d, "BTC auto")
    assert a["origin"] == "auto"
    assert a["status"] == "ok" and a["issues"] == []
    _price("BTC", today - timedelta(days=10), 79000.0)
    d2 = _rel(c)
    b = _by_name(d2, "BTC auto")
    assert "price_stale" in b["issues"]
    assert b["symbols"] == ["BTC"]
    assert b["status"] == "warn"


def test_5_bourse_auto_sans_position(admin_c):
    c = _new_member(admin_c, "rel205")
    acc = _acc(c, "PEA auto vide", asset_class="bourse")
    _upd(acc, valuation_mode="auto")
    _val(c, acc, 10000.0, date.today() - timedelta(days=2))
    d = _rel(c)
    a = _by_name(d, "PEA auto vide")
    assert "auto_empty" in a["issues"]
    assert a["status"] == "stale"


def test_6_usd_fx_missing_puis_fx_stale(admin_c):
    c = _new_member(admin_c, "rel206")
    today = date.today()
    acc = _acc(c, "Compte USD", asset_class="comptes", currency="USD")
    _val(c, acc, 1000.0, today - timedelta(days=1))
    _del_fx("USD")   # suite complete : DB partage entre modules
    d = _rel(c)
    a = _by_name(d, "Compte USD")
    assert "fx_missing" in a["issues"]
    assert a["value_eur"] is None
    assert a["status"] == "stale"         # fx_missing est critique
    _fx("USD", today - timedelta(days=20), 1.10)
    d2 = _rel(c)
    b = _by_name(d2, "Compte USD")
    assert "fx_missing" not in b["issues"]
    assert "fx_stale" in b["issues"]      # taux > 10 jours
    assert b["value_eur"] == 909.09       # 1000 / 1.10
    assert b["status"] == "warn"
    fx_usd = [e for e in d2["fx"] if e["ccy"] == "USD"]
    assert len(fx_usd) == 1 and fx_usd[0]["stale"] is True
    _del_fx("USD")   # hygiene : ne pas laisser de taux USD aux modules suivants


def test_7_saut_de_valorisation(admin_c):
    c = _new_member(admin_c, "rel207")
    today = date.today()
    acc = _acc(c, "Compte suspect", asset_class="comptes")
    _val(c, acc, 1000.0, today - timedelta(days=20))
    _val(c, acc, 3000.0, today - timedelta(days=5))
    d = _rel(c)
    a = _by_name(d, "Compte suspect")
    assert "jump" in a["issues"]
    assert a["jump_pct"] == 200.0
    assert a["status"] == "ok"            # info : statut inchangé


def test_8_isolation_membres_et_sans_session(admin_c):
    ca = _new_member(admin_c, "rel208")
    _acc(ca, "Compte de A", asset_class="comptes")
    cb = _new_member(admin_c, "rel209")
    _acc(cb, "Compte de B", asset_class="comptes")
    names = [a["name"] for a in _rel(ca)["accounts"]]
    assert "Compte de A" in names
    assert "Compte de B" not in names
    anon = TestClient(app.app)
    r = anon.get("/api/reliability")
    assert r.status_code == 401


def test_9_comptes_auto_alimentes_par_module_pas_vides(admin_c):
    """Wallet crypto (cw_wallets) et plateforme crowdfunding (cf_platforms) :
    comptes-auto sans symbole PAR CONCEPTION — pas de « source auto vide »."""
    c = _new_member(admin_c, "rel210")
    today = date.today()
    w = _acc(c, "Ledger wallet", asset_class="crypto")
    cf = _acc(c, "Bricks plateforme", asset_class="divers")   # l'API refuse la classe crowdfunding
    nu = _acc(c, "Crypto auto nue", asset_class="crypto")
    for a in (w, cf, nu):
        _upd(a, valuation_mode="auto")
    _upd(cf, asset_class="crowdfunding")
    _val_src(w, 5000.0, today, "cw")
    _val_src(cf, 3000.0, today, "cf")
    _val_src(nu, 100.0, today, "auto")
    conn = db()
    try:
        conn.execute("INSERT INTO cw_wallets (owner, label, address, account_id) VALUES (?,?,?,?)",
                     ("rel210", "Ledger", "0x" + "1" * 40, w))
        conn.execute("INSERT INTO cf_platforms (owner, platform, account_id) VALUES (?,?,?)",
                     ("rel210", "bricks", cf))
        conn.commit()
    finally:
        conn.close()
    d = _rel(c)
    assert "auto_empty" not in _by_name(d, "Ledger wallet")["issues"]
    assert "auto_empty" not in _by_name(d, "Bricks plateforme")["issues"]
    assert "auto_empty" in _by_name(d, "Crypto auto nue")["issues"]
