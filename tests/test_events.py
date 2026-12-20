"""Simulations de grands événements — src/events.py et /api/events/*.

Moteur testé avec rendement, inflation et revalorisation à 0 pour des
montants exacts ; routes testées avec un membre dédié par cas.
"""
import json
import os
import tempfile
from datetime import date

import pytest

DATA_DIR = tempfile.mkdtemp(prefix="pat-test-events-")
os.environ["DATA_DIR"] = DATA_DIR
os.environ["ADMIN_USER"] = "admin"
os.environ["ADMIN_PASSWORD"] = "admin-test-2026"
os.environ["COOKIE_SECURE"] = "0"
os.environ["SEED_DEMO"] = "0"

MEMBER_PWD = "ev-" + "pwd-2026-long"

from fastapi.testclient import TestClient  # noqa: E402
import src.app as app  # noqa: E402
from src import events as E  # noqa: E402

TODAY = date.today()
CUR = TODAY.strftime("%Y-%m")
NEXT = E._ym_shift(CUR, 1)
NEXT_D = NEXT + "-01"


def _start(**kw):
    s = {"today": TODAY.isoformat(), "fin": 100000.0, "cash": 30000.0, "prop": 0.0,
         "loans": [], "income_month": 4000.0, "expenses_month": 3000.0,
         "return_pct": 0.0, "inflation_pct": 0.0, "property_growth_pct": 0.0,
         "swr_pct": 4.0, "birthyear": 0}
    s.update(kw)
    return s


def _sim(events, start=None, horizon=10, overrides=None):
    err, evs = E.validate(events, horizon, overrides or {}, CUR)
    assert err is None, err
    return E.simulate(start or _start(), evs, horizon, overrides)


# ------------------------------------------------------------------ moteur

def test_validate_rejects_bad_input():
    def err(events, horizon=10, ov=None):
        return E.validate(events, horizon, ov or {}, CUR)[0]
    assert "type inconnu" in err([{"type": "lottery", "start": NEXT}])
    assert "passé" in err([{"type": "inheritance", "start": "2000-01", "amount": 1}])
    assert "obligatoire" in err([{"type": "property", "start": NEXT}])
    assert "Horizon" in err([], horizon=7)
    assert "droits" in err([{"type": "inheritance", "start": NEXT, "amount": 10, "tax": 20}])
    assert "allocation" in err([{"type": "job_loss", "start": NEXT, "income_loss_month": 1000,
                                 "benefits_month": 1500}])
    assert "return_pct" in err([], ov={"return_pct": 99})
    assert err([{"type": "birth", "start": CUR}]) is None   # défauts appliqués
    ok, evs = E.validate([{"type": "birth", "start": CUR}], 10, {}, CUR)
    assert evs[0]["monthly_cost"] == 500 and evs[0]["years"] == 20


def test_payment_formula():
    assert E.payment(200000, 3.5, 240) == pytest.approx(1159.92, abs=0.01)
    assert E.payment(12000, 0, 12) == 1000


def test_no_event_scenario_equals_baseline():
    d = _sim([])
    assert d["series"]["base"]["net"] == d["series"]["scen"]["net"]
    assert d["kpis"]["delta_end"] == 0
    # 1 000 €/mois d'épargne sur 10 ans, sans rendement
    assert d["kpis"]["net_end_base"] == 100000 + 1000 * 120
    assert len(d["series"]["labels"]) == 121


def test_inheritance_and_job_loss_exact_deltas():
    d = _sim([{"type": "inheritance", "start": NEXT, "amount": 50000, "tax": 5000}])
    assert d["kpis"]["delta_end"] == 45000
    assert d["kpis"]["checkpoints"][0]["delta"] == 45000      # à 1 an
    d = _sim([{"type": "job_loss", "start": NEXT, "income_loss_month": 2500,
               "benefits_month": 1500, "months": 6, "severance": 2000}])
    assert d["kpis"]["delta_end"] == -6 * 1000 + 2000
    assert d["kpis"]["flow_worst_delta"] == -1000
    assert d["events"][0]["flow_change"] == -1000


def test_property_purchase_loan_and_rent():
    d = _sim([{"type": "property", "start": NEXT, "price": 200000, "down_payment": 20000,
               "fees_pct": 0, "rate_pct": 0, "years": 15, "rent_saved_month": 1000}])
    ev = d["events"][0]
    assert ev["loan"]["amount"] == 180000 and ev["loan"]["payment"] == 1000
    assert ev["loan"]["end_ym"] == E._ym_shift(NEXT, 180)
    assert ev["flow_change"] == 0                     # mensualité = loyer économisé
    # sans taux : chaque mensualité payée par le loyer économisé enrichit de 1 000 €
    assert d["kpis"]["delta_end"] == 119 * 1000
    # achat au mois 1, 1re mensualité au mois 2
    assert d["series"]["scen"]["debt"][1] == 180000
    assert d["series"]["scen"]["debt"][12] == 180000 - 11 * 1000
    assert d["series"]["scen"]["prop"][1] == 200000
    assert ev["debt_ratio_pct"] == 25.0               # 1 000 / 4 000
    # frais de notaire : perte sèche, et alerte d'apport > liquidités
    d = _sim([{"type": "property", "start": NEXT, "price": 200000, "down_payment": 40000,
               "fees_pct": 8, "rate_pct": 0, "years": 20}])
    assert d["events"][0]["loan"]["amount"] == 176000
    assert "down_payment_cash" in d["events"][0]["warnings"]


def test_birth_delays_fire_and_shortfall_detected():
    st = _start(fin=200000, income_month=5000, expenses_month=2500, return_pct=5)
    d = _sim([{"type": "birth", "start": NEXT, "monthly_cost": 800}], start=st, horizon=30)
    k = d["kpis"]
    assert k["fire_base_ym"] and k["fire_scen_ym"]
    assert k["fire_delay_months"] > 0
    d = _sim([{"type": "job_loss", "start": NEXT, "income_loss_month": 4000, "months": 120}],
             start=_start(fin=10000))
    assert d["kpis"]["shortfall_scen_ym"] is not None
    assert d["kpis"]["shortfall_base_ym"] is None
    assert d["kpis"]["fin_min"] < 0


def test_event_effect_is_isolated_from_other_events():
    d = _sim([{"type": "birth", "start": NEXT, "monthly_cost": 600, "one_off": 1500},
              {"type": "inheritance", "start": E._ym_shift(CUR, 24), "amount": 80000}])
    birth, inh = d["events"]
    assert birth["flow_change"] == -600 and birth["one_off"] == -1500
    assert inh["flow_change"] == 0 and inh["one_off"] == 80000


def test_retirement_and_overrides():
    d = _sim([{"type": "retirement", "start": NEXT, "income_loss_month": 4000,
               "pension_month": 2000, "expense_change_month": -500}],
             overrides={"income_month": 5000})
    assert d["assumptions"]["income_month"] == 5000
    assert "income_month" in d["assumptions"]["overridden"]
    assert d["events"][0]["flow_change"] == -1500


# ------------------------------------------------------------------ API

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


def _post_sim(c, body):
    q = {k: v for k, v in body.items() if k not in ("member", "family")}
    params = {"s": json.dumps(q), **{k: v for k, v in body.items() if k in ("member", "family")}}
    r = c.get("/api/events/simulate", params=params)
    assert r.status_code == 200, r.text
    return r.json()


def test_api_baseline_from_data_and_goal_impact(admin_c):
    c = _new_member(admin_c, "ev_base")
    cc = _acc(c, "Compte", "comptes", 10000)
    _acc(c, "PEA", "bourse", 40000)
    _acc(c, "Maison", "immobilier", 300000)
    for label, amount, kind in (("Salaire", 4000, "income"), ("Vie", 2500, "expense")):
        r = c.post("/api/income-rules", json={"account_id": cc, "label": label, "amount": amount,
                                              "kind": kind, "freq": "monthly",
                                              "next_date": NEXT_D})
        assert r.status_code == 200, r.text
    r = c.post("/api/loans", json={"name": "Immo", "principal_initial": 100000,
                                   "principal_remaining": 100000, "rate_annual": 0,
                                   "monthly_payment": 1000, "start_date": NEXT_D})
    assert r.status_code == 200, r.text
    td = date(TODAY.year + 3, TODAY.month, 1).isoformat()
    r = c.post("/api/goals", json={"name": "Apport", "target_amount": 60000, "target_date": td,
                                   "scope": "classes", "classes": ["bourse", "comptes"],
                                   "monthly_contribution": 500})
    assert r.status_code == 200, r.text
    d = _post_sim(c, {"events": [{"type": "inheritance", "start": NEXT, "amount": 20000}],
                      "horizon_years": 10})
    b = d["baseline"]
    assert b["source"] == "rules"
    assert b["income_month"] == 4000 and b["expenses_month"] == 2500
    assert b["fin"] == 50000 and b["cash"] == 10000 and b["prop"] == 300000
    assert b["debt"] == 100000 and b["net"] == 250000 and b["loans_month"] == 1000
    assert d["series"]["base"]["net"][0] == 250000
    g = next(x for x in d["goals"] if x["name"] == "Apport")
    assert g["measure"] == "fin"
    assert g["delta"] > 20000            # héritage + rendement
    assert g["value_scen"] == pytest.approx(g["value_base"] + g["delta"], abs=0.02)
    # perte d'emploi longue : l'objectif passe de tenu à manqué
    d = _post_sim(c, {"events": [{"type": "job_loss", "start": NEXT, "income_loss_month": 4000,
                                  "months": 36}], "horizon_years": 5})
    g = next(x for x in d["goals"] if x["name"] == "Apport")
    assert g["delta"] < 0 and g["ok_scen"] is False


def test_api_validation_and_member_view(admin_c):
    c = _new_member(admin_c, "ev_val")
    r = c.get("/api/events/simulate",
              params={"s": json.dumps({"events": [{"type": "x", "start": NEXT}]})})
    assert r.status_code == 400 and "type inconnu" in r.json()["detail"]
    _acc(c, "Livret", "epargne", 5000)
    d = _post_sim(c, {"events": []})
    assert d["baseline"]["source"] == "none" and d["horizon_years"] == E.DEFAULT_HORIZON
    # l'admin consulte ce membre : ses données à lui
    d = _post_sim(admin_c, {"events": [], "member": "ev_val"})
    assert d["baseline"]["fin"] == 5000


def test_api_scenarios_crud_isolation_and_export(admin_c):
    c = _new_member(admin_c, "ev_crud")
    other = _new_member(admin_c, "ev_other")
    body = {"name": "Achat maison", "horizon_years": 25, "overrides": {"return_pct": 4},
            "events": [{"type": "property", "start": NEXT, "price": 250000, "label": "T4"}]}
    r = c.post("/api/events/scenarios", json=body)
    assert r.status_code == 200, r.text
    sid = r.json()["id"]
    r = c.post("/api/events/scenarios", json={**body, "name": " "})
    assert r.status_code == 400
    lst = c.get("/api/events/scenarios").json()
    sc = lst["scenarios"][0]
    assert sc["name"] == "Achat maison" and sc["horizon_years"] == 25
    assert sc["events"][0]["fees_pct"] == 8 and sc["events"][0]["label"] == "T4"
    assert "price" in lst["types"]["property"]
    assert other.get("/api/events/scenarios").json()["scenarios"] == []
    assert other.delete(f"/api/events/scenarios/{sid}").status_code == 404
    assert other.put(f"/api/events/scenarios/{sid}", json=body).status_code == 404
    r = c.put(f"/api/events/scenarios/{sid}", json={**body, "name": "Maison 2"})
    assert r.status_code == 200, r.text
    exp = c.get("/api/export").json()
    assert [s["name"] for s in exp["event_scenarios"]] == ["Maison 2"]
    # import : remplace les scénarios du propriétaire
    r = c.delete(f"/api/events/scenarios/{sid}")
    assert r.status_code == 200
    assert c.get("/api/events/scenarios").json()["scenarios"] == []
    r = c.post("/api/import", json=exp)
    assert r.status_code == 200, r.text
    assert [s["name"] for s in c.get("/api/events/scenarios").json()["scenarios"]] == ["Maison 2"]
