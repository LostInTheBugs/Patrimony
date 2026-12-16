"""Flux de trésorerie du foyer — /api/household (src/household.py).

Un membre dédié par cas (_new_member) pour isoler les données ; comptes,
règles, opérations et crédits créés via l'API. Dates relatives à date.today().
"""
import os
import tempfile
from datetime import date, timedelta

import pytest

DATA_DIR = tempfile.mkdtemp(prefix="pat-test-household-")
os.environ["DATA_DIR"] = DATA_DIR
os.environ["ADMIN_USER"] = "admin"
os.environ["ADMIN_PASSWORD"] = "admin-test-2026"
os.environ["COOKIE_SECURE"] = "0"
os.environ["SEED_DEMO"] = "0"

MEMBER_PWD = "hh-" + "pwd-2026-long"

from fastapi.testclient import TestClient  # noqa: E402
import src.app as app  # noqa: E402
from src.household import _ym_shift  # noqa: E402

TODAY = date.today()
CUR = TODAY.strftime("%Y-%m")
FIRST = TODAY.replace(day=1).isoformat()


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


def _rule(c, acc, label, amount, kind="income", freq="monthly", next_date=FIRST):
    r = c.post("/api/income-rules", json={"account_id": acc, "label": label, "amount": amount,
                                          "kind": kind, "freq": freq, "next_date": next_date})
    assert r.status_code == 200, r.text


def _tx(c, acc, kind, amount, d):
    r = c.post("/api/transactions", json={"account_id": acc, "kind": kind, "amount": amount,
                                          "op_date": d.isoformat()})
    assert r.status_code == 200, r.text


def _loan(c, **kw):
    body = {"name": "Prêt", "principal_initial": 20000, "rate_annual": 0,
            "start_date": date(TODAY.year - 1, TODAY.month, 1).isoformat(), **kw}
    r = c.post("/api/loans", json=body)
    assert r.status_code == 200, r.text


def _get(c, q=""):
    r = c.get("/api/household" + q)
    assert r.status_code == 200, r.text
    return r.json()


def test_rules_kpis_and_balance(admin_c):
    c = _new_member(admin_c, "hh_rules")
    acc = _acc(c, "Courant")
    r = c.post(f"/api/accounts/{acc}/valuation", json={"value": 5000, "val_date": TODAY.isoformat()})
    assert r.status_code == 200, r.text
    _rule(c, acc, "Salaire", 3000)
    _rule(c, acc, "Loyer", 1000, kind="expense")
    _rule(c, acc, "Taxe foncière", 1200, kind="expense", freq="yearly")
    d = _get(c)
    k = d["kpis"]
    assert d["forecast"]["labels"][0] == CUR and len(d["forecast"]["labels"]) == 12
    assert k["income_month"] == 3000
    assert k["expenses_month"] == 1100
    assert k["loans_month"] == 0
    assert k["net_month"] == 1900
    assert k["savings_rate_pct"] == 63.3
    assert k["debt_ratio_pct"] == 0.0
    assert d["forecast"]["starting_balance"] == 5000
    assert d["forecast"]["balance"][0] == 5000 + 3000 - 1000 - 1200
    assert d["forecast"]["balance"][-1] == 5000 + 12 * 1900
    assert k["negative_month"] is None
    assert [x["type"] for x in d["lines"]] == ["income", "expense", "expense"]
    assert [m["username"] for m in d["members"]] == ["hh_rules"]


def test_loans_schedule_end_and_duplicate(admin_c):
    c = _new_member(admin_c, "hh_loans")
    acc = _acc(c, "Courant")
    _rule(c, acc, "Salaire", 3000)
    _rule(c, acc, "Mensualité prêt", 1000, kind="expense")
    _loan(c, name="Auto", principal_remaining=5000, monthly_payment=1000)
    d = _get(c)
    loans = d["forecast"]["loans"]
    assert loans[0] == 0 and loans[1:6] == [1000] * 5 and loans[6] == 0
    assert d["kpis"]["loans_month"] == round(5000 / 12, 2)
    assert d["loans_end"] == [{"name": "Auto", "owner": "hh_loans",
                               "end": _ym_shift(CUR, 5), "monthly": 1000}]
    assert d["duplicates"] == [{"rule": "Mensualité prêt", "loan": "Auto", "amount": 1000}]
    assert any(x["type"] == "loan" for x in d["lines"])
    d0 = _get(c, "?loans=0")
    assert d0["kpis"]["loans_month"] == 0 and d0["include_loans"] is False
    assert not any(x["type"] == "loan" for x in d0["lines"])


def test_debt_ratio_long_loan(admin_c):
    c = _new_member(admin_c, "hh_ratio")
    acc = _acc(c, "Courant")
    _rule(c, acc, "Salaire", 4000)
    _loan(c, name="Maison", principal_remaining=100000, monthly_payment=1000, insurance_monthly=40)
    d = _get(c)
    assert d["forecast"]["loans"][1:] == [1040] * 11
    assert d["kpis"]["debt_ratio_pct"] == round(1040 * 11 / 12 / 4000 * 100, 1)
    assert d["loans_end"] == []


def test_past_actuals(admin_c):
    c = _new_member(admin_c, "hh_past")
    acc = _acc(c, "Courant")
    m2 = date.fromisoformat(_ym_shift(CUR, -2) + "-10")
    m1 = date.fromisoformat(_ym_shift(CUR, -1) + "-10")
    _tx(c, acc, "income", 200, m2)
    _tx(c, acc, "expense", 50, m2)
    _tx(c, acc, "deposit", 1000, m1)
    _tx(c, acc, "withdrawal", 300, m1)
    _tx(c, acc, "income", 999, TODAY - timedelta(days=400))   # hors fenêtre
    d = _get(c)
    p = d["past"]
    assert p["labels"][-1] == CUR and len(p["labels"]) == 12
    assert p["income"][-3] == 200 and p["expenses"][-3] == 50
    assert p["invested"][-2] == 700
    assert sum(p["income"]) == 200
    assert d["kpis"]["actual_invested_month"] == round(700 / 11, 2)
    assert d["members"][0]["actual_invested"] == 700


def test_fx_override_conversion(admin_c):
    c = _new_member(admin_c, "hh_fx")
    acc = _acc(c, "Compte USD", currency="USD", fx_override=2.0)
    _rule(c, acc, "Dividendes US", 200)
    assert _get(c)["kpis"]["income_month"] == 100


def test_family_and_member_view(admin_c):
    c = _new_member(admin_c, "hh_fam")
    acc = _acc(c, "Courant")
    _rule(c, acc, "Salaire", 2500)
    fam = _get(admin_c, "?family=1")
    names = [m["username"] for m in fam["members"]]
    assert names[0] == "admin" and "hh_fam" in names
    me = next(m for m in fam["members"] if m["username"] == "hh_fam")
    assert me["income_month"] == 2500
    solo = _get(c, "?family=1")          # un membre ne voit que lui-même
    assert [m["username"] for m in solo["members"]] == ["hh_fam"]
    view = _get(admin_c, "?member=hh_fam")
    assert [m["username"] for m in view["members"]] == ["hh_fam"]
    assert view["kpis"]["income_month"] == 2500


def test_negative_balance_month(admin_c):
    c = _new_member(admin_c, "hh_neg")
    acc = _acc(c, "Courant")
    r = c.post(f"/api/accounts/{acc}/valuation", json={"value": 500, "val_date": TODAY.isoformat()})
    assert r.status_code == 200, r.text
    _rule(c, acc, "Dépenses", 300, kind="expense")
    d = _get(c)
    assert d["kpis"]["negative_month"] == _ym_shift(CUR, 1)
    assert d["kpis"]["savings_rate_pct"] is None


def test_requires_session():
    assert TestClient(app.app).get("/api/household").status_code == 401
