"""Tableau des anomalies — /api/anomalies (src/anomalies.py).

Un membre dédié par cas pour isoler les données. Comptes, valorisations et
opérations via l'API ; ce que l'API ne permet pas (source_id, valorisations
multiples le même jour, crédits, règles) par INSERT direct via src.db.db().
Dates relatives à date.today().
"""
import os
import tempfile
from datetime import date, timedelta

import pytest

DATA_DIR = tempfile.mkdtemp(prefix="pat-test-anomalies-")
os.environ["DATA_DIR"] = DATA_DIR
os.environ["ADMIN_USER"] = "admin"
os.environ["ADMIN_PASSWORD"] = "admin-test-2026"
os.environ["COOKIE_SECURE"] = "0"
os.environ["SEED_DEMO"] = "0"

MEMBER_PWD = "ano-" + "pwd-2026-long"

from fastapi.testclient import TestClient  # noqa: E402
import src.app as app  # noqa: E402
from src.db import db  # noqa: E402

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


def _acc(c, name, cls="comptes", **kw):
    r = c.post("/api/accounts", json={"name": name, "asset_class": cls, **kw})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def _val(c, acc, value, d):
    r = c.post(f"/api/accounts/{acc}/valuation", json={"value": value, "val_date": d.isoformat()})
    assert r.status_code == 200, r.text


def _tx(c, acc, amount, d, kind="expense", note=""):
    r = c.post("/api/transactions", json={"account_id": acc, "kind": kind, "amount": amount,
                                          "op_date": d.isoformat(), "note": note})
    assert r.status_code == 200, r.text


def _sql(q, args=()):
    conn = db()
    try:
        conn.execute(q, args)
        conn.commit()
    finally:
        conn.close()


def _get(c, q=""):
    r = c.get("/api/anomalies" + q)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["errors"] == [], d["errors"]
    return d


def _codes(d, aid=None):
    return [x["code"] for x in d["items"] if aid is None or x["account_id"] == aid]


def _item(d, code, aid=None):
    return next(x for x in d["items"] if x["code"] == code
                and (aid is None or x["account_id"] == aid))


def test_empty_member_has_no_anomaly(admin_c):
    c = _new_member(admin_c, "ano01")
    d = _get(c)
    assert d["total"] == 0 and d["items"] == []
    assert d["counts"] == {"high": 0, "medium": 0, "low": 0}
    assert d["editable"] is True


def test_clean_account_has_no_anomaly(admin_c):
    c = _new_member(admin_c, "ano02")
    acc = _acc(c, "Courant")
    _val(c, acc, 1500.0, TODAY - timedelta(days=3))
    assert _get(c)["items"] == []


def test_data_freshness_and_negative_values(admin_c):
    c = _new_member(admin_c, "ano03")
    never = _acc(c, "Jamais valorisé")
    old = _acc(c, "Vieux livret", "epargne")
    _val(c, old, 2000.0, TODAY - timedelta(days=200))
    neg = _acc(c, "Livret négatif", "epargne")
    _val(c, neg, -500.0, TODAY - timedelta(days=2))
    od = _acc(c, "Courant à découvert")
    _val(c, od, -120.0, TODAY - timedelta(days=2))
    d = _get(c)
    assert _item(d, "no_valuation", never)["severity"] == "high"
    st = _item(d, "stale", old)
    assert st["severity"] == "high" and st["params"]["days"] == 200
    assert _item(d, "negative_value", neg)["severity"] == "high"
    assert _item(d, "overdraft", od)["severity"] == "low"
    assert "negative_value" not in _codes(d, od)
    # tri : hautes d'abord
    sev = [x["severity"] for x in d["items"]]
    assert sev == sorted(sev, key=["high", "medium", "low"].index)
    assert d["counts"]["high"] == 3 and d["categories"]["data"] >= 2


def test_frozen_valuation_on_listed_account(admin_c):
    c = _new_member(admin_c, "ano04")
    frozen = _acc(c, "PEA figé", "bourse", cost_basis=1000)
    for k in (60, 30, 2):
        _val(c, frozen, 12345.0, TODAY - timedelta(days=k))
    moving = _acc(c, "PEA vivant", "bourse", cost_basis=1000)
    for k, v in ((60, 12345.0), (30, 12345.0), (2, 12500.0)):
        _val(c, moving, v, TODAY - timedelta(days=k))
    livret = _acc(c, "Livret stable", "epargne")
    for k in (60, 30, 2):
        _val(c, livret, 5000.0, TODAY - timedelta(days=k))
    d = _get(c)
    f = _item(d, "frozen", frozen)
    assert f["params"]["n"] == 3 and f["params"]["days"] == 58 and f["severity"] == "medium"
    assert "frozen" not in _codes(d, moving)
    assert "frozen" not in _codes(d, livret)   # épargne : valeur stable normale


def test_duplicates(admin_c):
    c = _new_member(admin_c, "ano05")
    acc = _acc(c, "Courant")
    _val(c, acc, 1000.0, TODAY - timedelta(days=1))
    d1 = TODAY - timedelta(days=20)
    _tx(c, acc, 49.9, d1)
    _tx(c, acc, 49.9, d1)
    _tx(c, acc, 49.9, d1, kind="income")          # autre type : pas un doublon
    d2 = TODAY - timedelta(days=10)
    for sid in ("bank-1", "bank-2"):               # importées, ids distincts : distinctes
        _sql("INSERT INTO transactions (account_id, op_date, kind, amount, source_id)"
             " VALUES (?,?,?,?,?)", (acc, d2.isoformat(), "expense", 12.0, sid))
    v_day = TODAY - timedelta(days=5)
    _sql("INSERT INTO valuations (account_id, val_date, value) VALUES (?,?,?)",
         (acc, v_day.isoformat(), 900.0))
    _sql("INSERT INTO valuations (account_id, val_date, value) VALUES (?,?,?)",
         (acc, v_day.isoformat(), 950.0))
    twin = _acc(c, "  courant ")
    _val(c, twin, 10.0, TODAY - timedelta(days=1))
    d = _get(c)
    dups = [x for x in d["items"] if x["code"] == "dup_tx"]
    assert len(dups) == 1
    assert dups[0]["date"] == d1.isoformat() and dups[0]["params"]["n"] == 2
    assert dups[0]["amount"] == 49.9 and dups[0]["page"] == "ops"
    dv = _item(d, "dup_val", acc)
    assert dv["params"]["lo"] == 900.0 and dv["params"]["hi"] == 950.0
    da = _item(d, "dup_account")
    assert da["params"]["n"] == 2 and da["key"] == f"dup_account:{acc}-{twin}"


def test_consistency_future_tx_closed_and_loan(admin_c):
    c = _new_member(admin_c, "ano06")
    acc = _acc(c, "Courant")
    _val(c, acc, 1000.0, TODAY - timedelta(days=1))
    _tx(c, acc, 80.0, TODAY + timedelta(days=60))
    _tx(c, acc, 80.0, TODAY + timedelta(days=3))   # dans la tolérance
    closed = _acc(c, "Ancien livret", "epargne")
    _val(c, closed, 300.0, TODAY - timedelta(days=100))
    _sql("UPDATE accounts SET close_date=? WHERE id=?",
         ((TODAY - timedelta(days=30)).isoformat(), closed))
    _sql("INSERT INTO loans (owner, name, principal_initial, principal_remaining,"
         " monthly_payment, start_date) VALUES (?,?,?,?,?,?)",
         ("ano06", "Prêt auto", 10000, 12000, 300, (TODAY - timedelta(days=90)).isoformat()))
    d = _get(c)
    fut = [x for x in d["items"] if x["code"] == "future_tx"]
    assert len(fut) == 1 and fut[0]["date"] == (TODAY + timedelta(days=60)).isoformat()
    cv = _item(d, "closed_value", closed)
    assert cv["severity"] == "low" and cv["amount"] == 300.0
    assert "stale" not in _codes(d, closed)        # un compte clos n'est plus suivi
    lo = _item(d, "loan_over")
    assert lo["params"]["remaining"] == 12000 and lo["amount"] == 2000.0


def test_unexplained_variation_from_monthly_review(admin_c):
    c = _new_member(admin_c, "ano07")
    acc = _acc(c, "Livret", "epargne")
    first = TODAY.replace(day=1)
    prev_end = first - timedelta(days=1)                 # fin du mois précédent
    two_end = prev_end.replace(day=1) - timedelta(days=1)  # fin du mois d'avant
    _val(c, acc, 1000.0, two_end)
    _val(c, acc, 9000.0, prev_end)                       # +8000 sans opération
    d = _get(c)
    u = _item(d, "unexplained", acc)
    ym = f"{prev_end.year:04d}-{prev_end.month:02d}"
    assert u["date"] == ym and u["params"]["reason"] == "non_market"
    assert u["amount"] == 8000.0 and u["severity"] == "high" and u["page"] == "ev"
    assert u["owner"] == "ano07"
    # première valorisation ce mois-ci : solde initial d'un compte nouveau…
    new = _acc(c, "Nouveau livret", "epargne")
    _val(c, new, 4000.0, TODAY)
    # … mais anomalie si le compte est déclaré ouvert bien avant
    late = _acc(c, "Livret oublié", "epargne", open_date=(TODAY - timedelta(days=400)).isoformat())
    _val(c, late, 4000.0, TODAY)
    d = _get(c)
    assert "unexplained" not in _codes(d, new)
    assert _item(d, "unexplained", late)["params"]["reason"] == "no_start"


def test_flows_fees_and_allocation(admin_c):
    c = _new_member(admin_c, "ano08")
    cur = _acc(c, "Courant")
    _val(c, cur, 3000.0, TODAY - timedelta(days=1))
    _tx(c, cur, 30.0, TODAY - timedelta(days=40))          # le compte est suivi
    _sql("INSERT INTO income_rules (account_id, label, amount, freq, next_date, kind)"
         " VALUES (?,?,?,?,?,?)", (cur, "Salaire", 2500, "monthly",
                                   (TODAY + timedelta(days=10)).isoformat(), "income"))
    pea = _acc(c, "Contrat chargé", "bourse", cost_basis=10000)
    _val(c, pea, 20000.0, TODAY - timedelta(days=1))
    r = c.put(f"/api/fees/accounts/{pea}", json={"fees_pct": 2.5})
    assert r.status_code == 200, r.text
    r = c.put("/api/allocation", json={"targets": {"comptes": 50, "bourse": 50}, "band": 5})
    assert r.status_code == 200, r.text
    d = _get(c)
    fm = _item(d, "flow_missing")
    assert fm["params"]["label"] == "Salaire" and fm["params"]["n"] >= 2
    assert fm["severity"] == "high" and fm["page"] == "pvr"
    fh = _item(d, "fee_high", pea)
    assert fh["params"]["rate"] >= 2.5 and fh["page"] == "fee"
    al = [x for x in d["items"] if x["code"] == "alloc_drift"]
    assert {x["params"]["dir"] for x in al} == {"over", "under"}


def test_ignore_and_restore(admin_c):
    c = _new_member(admin_c, "ano09")
    never = _acc(c, "Jamais valorisé")
    d = _get(c)
    key = _item(d, "no_valuation", never)["key"]
    r = c.post("/api/anomalies/ignore", json={"key": key, "ignored": True})
    assert r.status_code == 200, r.text
    d = _get(c)
    assert d["total"] == 0 and d["ignored"] == 1 and d["items"] == []
    d = _get(c, "?ignored=1")
    assert d["items"][0]["key"] == key and d["items"][0]["ignored"] is True
    assert d["total"] == 0
    # l'export emporte les anomalies ignorées
    ex = c.get("/api/export").json()
    assert [x["akey"] for x in ex["anomaly_ignores"]] == [key]
    r = c.post("/api/anomalies/ignore", json={"key": key, "ignored": False})
    assert r.status_code == 200
    assert _get(c)["total"] == 1
    assert c.post("/api/anomalies/ignore", json={"key": ""}).status_code == 400
    assert c.post("/api/anomalies/ignore", json={"key": "x" * 400}).status_code == 400


def test_family_view_and_member_view(admin_c):
    c = _new_member(admin_c, "ano10")
    _acc(c, "Compte du membre")                           # jamais valorisé
    d = _get(admin_c, "?family=1")
    mine = [x for x in d["items"] if x["owner"] == "ano10"]
    assert mine and mine[0]["code"] == "no_valuation"
    d = _get(admin_c, "?member=ano10")
    assert {x["owner"] for x in d["items"]} == {"ano10"}
    assert d["editable"] is False
    assert c.get("/api/anomalies?member=admin").status_code in (403, 404)
