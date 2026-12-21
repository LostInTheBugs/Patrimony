"""Stress tests du patrimoine — /api/stress (src/stress.py).

Un membre dédié par cas (_new_member) pour isoler les données. Dates
relatives à date.today().
"""
import json
import os
import tempfile
from datetime import date

import pytest

DATA_DIR = tempfile.mkdtemp(prefix="pat-test-stress-")
os.environ["DATA_DIR"] = DATA_DIR
os.environ["ADMIN_USER"] = "admin"
os.environ["ADMIN_PASSWORD"] = "admin-test-2026"
os.environ["COOKIE_SECURE"] = "0"
os.environ["SEED_DEMO"] = "0"

MEMBER_PWD = "st-" + "pwd-2026-long"

from fastapi.testclient import TestClient  # noqa: E402
import src.app as app  # noqa: E402
from src.stress import payment, recovery, validate  # noqa: E402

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


def _acc(c, name, cls, value):
    r = c.post("/api/accounts", json={"name": name, "asset_class": cls})
    assert r.status_code == 200, r.text
    aid = r.json()["id"]
    r = c.post(f"/api/accounts/{aid}/valuation",
               json={"value": value, "val_date": TODAY.isoformat()})
    assert r.status_code == 200, r.text
    return aid


def _loan(c, name, remaining, rate, pay, **kw):
    r = c.post("/api/loans", json={"name": name, "loan_type": kw.pop("loan_type", "immo"),
                                   "principal_initial": kw.pop("initial", remaining),
                                   "principal_remaining": remaining, "rate_annual": rate,
                                   "monthly_payment": pay, **kw})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def _get(c, sc=None, q=""):
    url = "/api/stress" + ("?s=" + json.dumps(sc) if sc is not None else "?") + q
    r = c.get(url)
    assert r.status_code == 200, r.text
    return r.json()


def test_validation():
    assert validate({"shocks": {"bourse": -40}, "rate_pts": 2})[0] is None
    assert validate({"shocks": {"inconnue": -10}})[0]
    assert validate({"shocks": {"bourse": -150}})[0]
    assert validate({"rate_pts": 20})[0]
    assert validate({"variable": ["x"]})[0]
    err, sc = validate({"shocks": {"bourse": 0, "crypto": "-50"}, "variable": [3, 3, 1]})
    assert err is None and sc["shocks"] == {"crypto": -50.0} and sc["variable"] == [1, 3]


def test_payment_formula():
    # 200 000 € à 3 % sur 240 mois : 1 109,20 € (formule standard)
    assert round(payment(200_000, 3.0, 240), 2) == 1109.2
    assert payment(12_000, 0.0, 12) == 1000.0


def test_market_shock_on_classes_and_net(admin_c):
    c = _new_member(admin_c, "st-market")
    _acc(c, "PEA", "bourse", 100_000)
    _acc(c, "Livret A", "epargne", 20_000)
    _acc(c, "Wallet", "crypto", 10_000)
    _loan(c, "Auto", 15_000, 4.0, 400, loan_type="auto")
    d = _get(c, {"shocks": {"bourse": -40, "crypto": -60}})
    k = d["kpis"]
    assert k["gross"] == 130_000 and k["gross_after"] == 130_000 - 40_000 - 6_000
    assert k["debt"] == 15_000
    assert k["net"] == 115_000 and k["net_after"] == 69_000
    assert k["delta"] == -46_000
    assert k["delta_pct"] == round(-46_000 / 115_000 * 100, 1)
    assert k["cash_after"] == 20_000          # livret non choqué
    by = {x["key"]: x for x in d["classes"]}
    assert by["bourse"]["delta"] == -40_000 and by["epargne"]["delta"] == 0
    # comptes les plus touchés d'abord, comptes non touchés absents
    assert [a["name"] for a in d["accounts"]] == ["PEA", "Wallet"]
    # sans hausse des taux, la mensualité ne bouge pas
    assert k["delta_month"] == 0 and d["loans"][0]["payment_after"] == 400
    # temps de retour : fini (rendement FIRE par défaut 5 %)
    assert k["recovery_months"] and k["recovery_months"] > 0
    assert d["recovery"]["target"] == 115_000


def test_default_scenario_is_crash_preset(admin_c):
    c = _new_member(admin_c, "st-default")
    _acc(c, "CTO", "bourse", 50_000)
    d = _get(c)
    assert d["scenario"]["shocks"]["bourse"] == -40
    assert d["kpis"]["net_after"] == 30_000
    assert {p["key"] for p in d["presets"]} >= {"crash", "rates", "crypto"}


def test_rate_rise_only_on_variable_loans(admin_c):
    c = _new_member(admin_c, "st-rates")
    _acc(c, "Compte", "comptes", 30_000)
    var_id = _loan(c, "Immo variable", 200_000, 3.0, 1109.2)
    fix_id = _loan(c, "Immo fixe", 100_000, 2.0, 1000)
    d = _get(c, {"rate_pts": 2, "variable": [var_id]})
    by = {x["id"]: x for x in d["loans"]}
    v, f = by[var_id], by[fix_id]
    assert v["variable"] and v["rate_after_pct"] == 5.0
    n = v["months_left"]
    assert 239 <= n <= 240
    assert v["payment_after"] == round(payment(200_000, 5.0, n), 2)
    assert v["delta_month"] > 200 and v["extra_interest"] > 50_000
    assert not f["variable"] and f["payment_after"] == 1000 and f["delta_month"] == 0
    k = d["kpis"]
    assert k["delta_month"] == v["delta_month"]
    assert k["loans_month_after"] == round(1109.2 + 1000 + v["delta_month"], 2)
    # le patrimoine net ne bouge pas (pas de choc sur les actifs)
    assert k["net_after"] == k["net"]
    assert k["recovery_months"] == 0


def test_budget_debt_ratio_and_deficit(admin_c):
    c = _new_member(admin_c, "st-budget")
    acc = _acc(c, "Courant", "comptes", 6_000)
    lid = _loan(c, "Immo", 150_000, 2.0, 900)
    r = c.post("/api/income-rules", json={"account_id": acc, "label": "Salaire", "amount": 2_500,
                                          "next_date": TODAY.isoformat(), "kind": "income"})
    assert r.status_code == 200, r.text
    r = c.post("/api/income-rules", json={"account_id": acc, "label": "Vie", "amount": 1_500,
                                          "next_date": TODAY.isoformat(), "kind": "expense"})
    assert r.status_code == 200, r.text
    d = _get(c, {"rate_pts": 4, "variable": [lid]})
    k = d["kpis"]
    assert k["income_month"] == 2_500 and k["expenses_month"] == 1_500
    assert k["debt_ratio_pct"] == 36.0
    assert k["debt_ratio_after_pct"] > k["debt_ratio_pct"]
    assert k["saving_month"] == 100
    assert k["saving_month_after"] < 0
    assert k["deficit_months"] == int(6_000 // -k["saving_month_after"])
    assert k["cash_months"] == round(6_000 / (1_500 + k["loans_month_after"]), 1)


def test_negative_equity_on_financed_property(admin_c):
    c = _new_member(admin_c, "st-equity")
    flat = _acc(c, "Appartement", "immobilier", 200_000)
    _loan(c, "Crédit appart", 180_000, 1.5, 900, account_id=flat)
    d = _get(c, {"shocks": {"immobilier": -20}})
    e = d["equity"][0]
    assert e["account"] == "Appartement" and e["value_after"] == 160_000
    assert e["equity"] == 20_000 and e["equity_after"] == -20_000 and e["negative"]
    assert e["ltv_after_pct"] == 112.5
    assert d["kpis"]["negative_equity"] == 1


def test_recovery_helper():
    # 100 → 60 net, 1 000 €/mois sans rendement : 40 mois
    assert recovery(60_000, 0, 0, 100_000, 0.0, 1_000)["months"] == 40
    # sans épargne ni rendement : jamais
    assert recovery(60_000, 0, 0, 100_000, 0.0, 0)["months"] is None
    assert recovery(100_000, 0, 0, 100_000, 5.0, 0)["months"] == 0


def test_errors_and_scope(admin_c):
    c = _new_member(admin_c, "st-errors")
    assert c.get("/api/stress?s={").status_code == 400
    r = c.get("/api/stress?s=" + json.dumps({"shocks": {"bourse": -200}}))
    assert r.status_code == 400 and "−100" in r.json()["detail"]
    # le compte d'un autre membre n'apparaît pas
    _acc(c, "Perso", "bourse", 1_000)
    other = _new_member(admin_c, "st-other")
    assert _get(other, {"shocks": {"bourse": -10}})["kpis"]["gross"] == 0
    # vue famille de l'admin : inclut les membres standard
    fam = _get(admin_c, {"shocks": {"bourse": -10}}, "&family=1")
    assert fam["family"] and fam["kpis"]["gross"] >= 1_000
    assert TestClient(app.app).get("/api/stress").status_code == 401
