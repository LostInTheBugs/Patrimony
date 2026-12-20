"""Analyse des frais — /api/fees (src/fees.py).

Un membre dédié par cas (_new_member) pour isoler les données. Dates
relatives à date.today().
"""
import os
import sqlite3
import tempfile
from datetime import date, timedelta

import pytest

DATA_DIR = tempfile.mkdtemp(prefix="pat-test-fees-")
os.environ["DATA_DIR"] = DATA_DIR
os.environ["ADMIN_USER"] = "admin"
os.environ["ADMIN_PASSWORD"] = "admin-test-2026"
os.environ["COOKIE_SECURE"] = "0"
os.environ["SEED_DEMO"] = "0"

MEMBER_PWD = "fe-" + "pwd-2026-long"

from fastapi.testclient import TestClient  # noqa: E402
import src.app as app  # noqa: E402
from src import config  # noqa: E402
from src.fees import project, validate  # noqa: E402

TODAY = date.today()


def _login(c, user="admin", pwd=os.environ["ADMIN_PASSWORD"]):
    r = c.post("/api/auth/login", json={"username": user, "password": pwd})
    assert r.status_code == 200, r.text


@pytest.fixture(scope="module")
def admin_c():
    c = TestClient(app.app)
    _login(c)
    yield c


def _new_member(admin_c, username):
    r = admin_c.post("/api/family", json={"username": username, "password": MEMBER_PWD,
                                          "mode": "standard"})
    assert r.status_code == 200, r.text
    c = TestClient(app.app)
    _login(c, username, MEMBER_PWD)
    return c


def _acc(c, name, cls, value, **kw):
    r = c.post("/api/accounts", json={"name": name, "asset_class": cls, **kw})
    assert r.status_code == 200, r.text
    aid = r.json()["id"]
    r = c.post(f"/api/accounts/{aid}/valuation",
               json={"value": value, "val_date": TODAY.isoformat()})
    assert r.status_code == 200, r.text
    return aid


def _tx(c, acc, amount, d, note="", kind="expense"):
    r = c.post("/api/transactions", json={"account_id": acc, "kind": kind, "amount": amount,
                                          "op_date": d.isoformat(), "note": note})
    assert r.status_code == 200, r.text


def _set(c, aid, **kw):
    return c.put(f"/api/fees/accounts/{aid}", json=kw)


def _get(c, q=""):
    r = c.get("/api/fees" + q)
    assert r.status_code == 200, r.text
    return r.json()


def _row(d, aid):
    return next(x for x in d["accounts"] if x["id"] == aid)


def _raw_conn():
    conn = sqlite3.connect(config.DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def test_project_compounds_fees():
    p = project(10000, 1.0, 0, 5.0, 2)
    assert p["without"][-1] == round(10000 * 1.05 ** 2, 2)
    assert p["with"][-1] == round(10000 * (1.05 * 0.99) ** 2, 2)
    # manque à gagner > frais payés (l'argent prélevé ne rapporte plus)
    assert p["without"][-1] - p["with"][-1] > p["paid"][-1]
    assert project(1000, 0, 0, 5.0, 3)["with"] == project(1000, 0, 0, 5.0, 3)["without"]


def test_validate_bounds():
    assert validate(None, None, None) is None
    assert validate(0.6, 0.2, 30) is None
    assert "gestion" in validate(-1, None, None)
    assert "supports" in validate(None, 25, None)
    assert "fixes" in validate(None, None, -5)


def test_rates_annual_cost_and_projection(admin_c):
    c = _new_member(admin_c, "fe_rates")
    av = _acc(c, "AV", "bourse", 100000)
    pea = _acc(c, "PEA", "bourse", 20000)
    _acc(c, "Courant", "comptes", 3000)
    assert _set(c, av, fees_pct=0.6, fund_fees_pct=1.0, fixed_fees=None).status_code == 200
    assert _set(c, pea, fees_pct=None, fund_fees_pct=0.2, fixed_fees=60).status_code == 200
    d = _get(c, "?years=10&ret=5")
    r = _row(d, av)
    assert r["categories"]["management"] == 600 and r["categories"]["funds"] == 1000
    assert r["annual"] == 1600 and r["rate_pct"] == 1.6 and r["level"] == "high"
    p = _row(d, pea)
    assert p["annual"] == 100 and p["level"] == "low" and p["save_if_low"] is None
    assert d["kpis"]["annual"] == 1700
    assert d["categories"]["fixed"] == 60
    # projection : l'AV seule perd ce que project() calcule
    exp = project(100000, 1.6, 0, 5.0, 10)
    assert r["shortfall"] == round(exp["without"][-1] - exp["with"][-1], 2)
    assert r["save_if_low"] > 0
    assert d["projection"]["labels"][0] == TODAY.year and len(d["projection"]["with"]) == 11
    assert d["kpis"]["shortfall"] == pytest.approx(r["shortfall"] + p["shortfall"], abs=0.05)
    # les comptes sans frais restent listés (pour saisir leurs taux)
    assert any(x["name"] == "Courant" and x["annual"] == 0 for x in d["accounts"])
    # le taux de gestion est la colonne historique fees_pct du compte
    acc = c.get(f"/api/accounts/{av}")
    if acc.status_code == 200:
        assert acc.json().get("fees_pct") == 0.6


def test_observed_fees_from_operations(admin_c):
    c = _new_member(admin_c, "fe_ops")
    cto = _acc(c, "CTO", "bourse", 10000)
    cur = _acc(c, "Courant", "comptes", 2000)
    _tx(c, cto, 4.5, TODAY - timedelta(days=10), "Courtage ordre achat")
    _tx(c, cto, 30, TODAY - timedelta(days=40), "Droits de garde")
    _tx(c, cto, 99, TODAY - timedelta(days=400), "Courtage ancien")     # hors 12 mois
    _tx(c, cur, 24, TODAY - timedelta(days=20), "Cotisation carte")
    _tx(c, cur, 80, TODAY - timedelta(days=5), "Courses")               # pas un frais
    d = _get(c)
    r = _row(d, cto)
    assert r["categories"]["trading"] == 4.5 and r["categories"]["other"] == 30
    assert r["observed_12m"] == 34.5 and r["annual"] == 34.5
    assert r["paid_to_date"] == 133.5          # constatés depuis toujours
    assert _row(d, cur)["annual"] == 24
    assert d["kpis"]["observed_12m"] == 58.5
    assert sum(d["monthly"]["trading"]) == 4.5
    assert {x["note"] for x in d["recent"]} == {"Courtage ordre achat", "Droits de garde",
                                                "Cotisation carte"}


def test_crowdfunding_and_gas_fees(admin_c):
    c = _new_member(admin_c, "fe_cf")
    conn = _raw_conn()
    try:
        cf = conn.execute("INSERT INTO accounts (owner, name, asset_class, currency)"
                          " VALUES ('fe_cf', 'Bricks', 'crowdfunding', 'EUR')").lastrowid
        conn.execute("INSERT INTO valuations (account_id, val_date, value) VALUES (?,?,?)",
                     (cf, TODAY.isoformat(), 5000))
        conn.execute("INSERT INTO cf_platforms (owner, platform, account_id) VALUES ('fe_cf','bricks',?)",
                     (cf,))
        now = TODAY.isoformat()
        for sid, typ, amt in (("1", "Frais d'achat marketplace", -12.0),
                              ("2", "Achat de bricks", -500.0),
                              ("3", "Revenus", 8.0)):
            conn.execute("INSERT INTO cf_operations (owner, platform, source_id, op_date, type,"
                         " amount, created_at) VALUES ('fe_cf','bricks',?,?,?,?,?)",
                         (sid, now, typ, amt, now))
        cw = conn.execute("INSERT INTO accounts (owner, name, asset_class, currency)"
                          " VALUES ('fe_cf', 'Ledger', 'crypto', 'EUR')").lastrowid
        wid = conn.execute("INSERT INTO cw_wallets (owner, label, address, account_id)"
                           " VALUES ('fe_cf','W','0x1',?)", (cw,)).lastrowid
        conn.execute("INSERT INTO cw_transfers (wallet_id, owner, tx_hash, log_index, chain,"
                     " block_time, direction, usd_value) VALUES (?, 'fe_cf', '0xa', ?, 'eth', ?,"
                     " 'out', 5.0)", (wid, 1_000_000_002, now + "T10:00:00"))
        conn.execute("INSERT OR REPLACE INTO fx_rates (ccy, rate_date, rate) VALUES ('USD', ?, 1.25)",
                     (now,))
        conn.commit()
    finally:
        conn.close()
    d = _get(c)
    assert _row(d, cf)["categories"]["crowdfunding"] == 12
    assert _row(d, cw)["categories"]["network"] == 4.0      # 5 USD / 1,25
    assert d["categories"]["crowdfunding"] == 12 and d["categories"]["network"] == 4.0


def test_put_guards(admin_c):
    a = _new_member(admin_c, "fe_own")
    b = _new_member(admin_c, "fe_other")
    aid = _acc(a, "AV", "bourse", 1000)
    assert _set(b, aid, fees_pct=1).status_code == 404
    r = _set(a, aid, fees_pct=30)
    assert r.status_code == 400 and "gestion" in r.json()["detail"]
    assert _set(a, aid, fees_pct=0.5).status_code == 200
    assert _set(a, aid).status_code == 200            # tout effacé
    assert _row(_get(a), aid)["fees_pct"] is None
    assert TestClient(app.app).get("/api/fees").status_code == 401
    assert a.get("/api/fees?ret=abc").status_code == 400


def test_family_member_view_and_export(admin_c):
    c = _new_member(admin_c, "fe_fam")
    aid = _acc(c, "AV fam", "bourse", 50000)
    _set(c, aid, fees_pct=0.85, fund_fees_pct=0.4, fixed_fees=12)
    fam = _get(admin_c, "?family=1")
    row = _row(fam, aid)
    assert row["owner"] == "fe_fam" and row["editable"] is False
    view = _get(admin_c, "?member=fe_fam")
    assert _row(view, aid)["editable"] is False and view["kpis"]["annual"] == 637.0
    assert _row(_get(c), aid)["editable"] is True
    # export / import : les trois taux suivent le compte
    exp = c.get("/api/export").json()
    a = next(x for x in exp["accounts"] if x["id"] == aid)
    assert a["fund_fees_pct"] == 0.4 and a["fixed_fees"] == 12
    r = c.post("/api/import", json=exp)
    assert r.status_code == 200, r.text
    assert _row(_get(c), aid)["fixed_fees"] == 12
