"""Rapprochement prévu / réalisé — /api/reconcile (src/reconcile.py).

Un membre dédié par cas (_new_member) pour isoler les données ; comptes,
règles, opérations et crédits créés via l'API avec des dates fixes, moteur
appelé avec today = 2026-12-20 (fenêtre 6 mois : juillet → décembre 2026).
"""
import os
import tempfile
from datetime import date

import pytest

DATA_DIR = tempfile.mkdtemp(prefix="pat-test-reconcile-")
os.environ["DATA_DIR"] = DATA_DIR
os.environ["ADMIN_USER"] = "admin"
os.environ["ADMIN_PASSWORD"] = "admin-test-2026"
os.environ["COOKIE_SECURE"] = "0"
os.environ["SEED_DEMO"] = "0"

MEMBER_PWD = "rc-" + "pwd-2026-long"
TODAY = date(2026, 12, 20)

from fastapi.testclient import TestClient  # noqa: E402
import src.app as app  # noqa: E402
from src.db import db  # noqa: E402
from src.reconcile import reconcile_flows, rule_occurrences  # noqa: E402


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


def _rule(c, acc, label, amount, next_date, kind="income", freq="monthly"):
    r = c.post("/api/income-rules", json={"account_id": acc, "label": label, "amount": amount,
                                          "kind": kind, "freq": freq, "next_date": next_date})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def _tx(c, acc, kind, amount, d, note=""):
    r = c.post("/api/transactions", json={"account_id": acc, "kind": kind, "amount": amount,
                                          "op_date": d, "note": note})
    assert r.status_code == 200, r.text


def _run(owner, months=6):
    conn = db()
    try:
        return reconcile_flows(conn, [owner], today=TODAY, months=months)
    finally:
        conn.close()


def _line(d, label):
    return next(x for x in d["lines"] if x["label"] == label)


def test_rule_occurrences_calendar():
    first, last = date(2026, 7, 1), TODAY
    # next_date futur : calendrier reconstitué à rebours, fin de mois ramenée
    assert rule_occurrences("2027-01-31", 1, first, last)[:3] == [
        date(2026, 7, 31), date(2026, 8, 31), date(2026, 9, 30)]
    # next_date passé = première échéance, rien avant
    assert rule_occurrences("2026-10-10", 1, first, last) == [
        date(2026, 10, 10), date(2026, 11, 10), date(2026, 12, 10)]
    # trimestriel ancien : on saute directement dans la fenêtre
    assert rule_occurrences("2019-02-15", 3, first, last) == [date(2026, 8, 15), date(2026, 11, 15)]
    assert rule_occurrences("2027-03-15", 12, first, last) == []
    assert rule_occurrences("pas-une-date", 1, first, last) == []


def test_matches_gaps_missing_unplanned_and_suggestion(admin_c):
    c = _new_member(admin_c, "rc_main")
    acc = _acc(c, "Courant")
    _rule(c, acc, "Salaire", 3000, "2027-01-05")
    _rule(c, acc, "Loyer", 1000, "2027-01-01", kind="expense")
    for d, v in [("2026-07-05", 3000), ("2026-08-04", 3000), ("2026-09-06", 3000),
                 ("2026-10-05", 3200), ("2026-11-05", 3200)]:      # décembre : rien
        _tx(c, acc, "income", v, d)
    for m in range(7, 13):
        _tx(c, acc, "expense", 1000, f"2026-{m:02d}-01")
    _tx(c, acc, "expense", 450, "2026-10-12", "Réparation voiture")
    _tx(c, acc, "deposit", 800, "2026-09-20")          # versement : ni prévu ni imprévu

    d = _run("rc_main")
    sal = _line(d, "Salaire")
    assert sal["counts"] == {"ok": 3, "gap": 2, "missing": 1, "pending": 0, "untracked": 0}
    assert sal["status"] == "missing"
    assert sal["suggest_amount"] == 3200
    assert sal["planned"] == 18000 and sal["actual"] == 15400 and sal["diff"] == -2600
    assert sal["realization_pct"] == 50.0
    assert sal["occurrences"][1]["actual_date"] == "2026-08-04"
    loyer = _line(d, "Loyer")
    assert loyer["status"] == "ok" and loyer["counts"]["ok"] == 6 and loyer["suggest_amount"] is None
    # tri : les postes en défaut d'abord
    assert d["lines"][0]["label"] == "Salaire"
    assert d["unplanned_count"] == 1
    assert d["unplanned"][0]["amount"] == 450 and d["unplanned"][0]["note"] == "Réparation voiture"
    k = d["kpis"]
    assert k["planned_income"] == 18000 and k["actual_income"] == 15400
    assert k["planned_out"] == 6000 and k["actual_out"] == 6450 and k["out_gap"] == 450
    assert k["net_gap"] == -3050
    assert k["missing"] == 1 and k["gaps"] == 2 and k["suggestions"] == 1
    assert k["unplanned_out"] == 450 and k["unplanned_income"] == 0
    assert d["monthly"]["labels"] == ["2026-07", "2026-08", "2026-09", "2026-10", "2026-11", "2026-12"]
    assert d["monthly"]["actual_out"][3] == 1450
    assert d["monthly"]["net_gap"][5] == -3000
    # fenêtre de 3 mois ; valeur invalide → 6
    assert _run("rc_main", months=3)["monthly"]["labels"][0] == "2026-10"
    assert _run("rc_main", months=5)["months"] == 6


def test_untracked_and_pending(admin_c):
    c = _new_member(admin_c, "rc_track")
    empty = _acc(c, "Compte sans opérations")
    acc = _acc(c, "Courant")
    _rule(c, empty, "Abonnement", 30, "2027-01-03", kind="expense")
    _rule(c, acc, "Prime", 200, "2027-01-15")
    for m in range(7, 12):
        _tx(c, acc, "income", 200, f"2026-{m:02d}-15")
    d = _run("rc_track")
    ab = _line(d, "Abonnement")
    assert ab["status"] == "untracked" and ab["counts"]["untracked"] == 6
    assert ab["expected"] == 0 and ab["realization_pct"] is None
    pr = _line(d, "Prime")
    # 15 décembre + 10 j de tolérance > 20 décembre : pas encore en retard
    assert pr["counts"]["pending"] == 1 and pr["counts"]["ok"] == 5 and pr["status"] == "ok"
    k = d["kpis"]
    assert k["planned_out"] == 0          # l'échéance non suivie n'entre pas dans le prévu
    assert k["untracked"] == 6 and k["planned_income"] == 1200


def test_loans_found_on_any_account_or_untracked(admin_c):
    c = _new_member(admin_c, "rc_loan")
    acc = _acc(c, "Courant")
    base = {"principal_initial": 20000, "principal_remaining": 15000, "rate_annual": 0,
            "monthly_payment": 480, "insurance_monthly": 20}
    r = c.post("/api/loans", json={"name": "Auto", "start_date": "2025-03-10", **base})
    assert r.status_code == 200, r.text
    r = c.post("/api/loans", json={"name": "Travaux", "start_date": "2026-09-08",
                                   **base, "monthly_payment": 280})
    assert r.status_code == 200, r.text
    for m in (7, 8, 9, 11, 12):          # octobre manquant
        _tx(c, acc, "withdrawal", 500, f"2026-{m:02d}-10")
    d = _run("rc_loan")
    auto = _line(d, "Auto")
    assert auto["type"] == "loan" and auto["amount"] == 500
    assert auto["counts"]["ok"] == 5 and auto["counts"]["missing"] == 1
    tr = _line(d, "Travaux")
    # aucune mensualité saisie : rien à conclure ; 1re échéance un mois après le début
    assert tr["occurrences"][0]["date"] == "2026-10-08"
    assert tr["status"] == "untracked"
    assert d["kpis"]["actual_out"] == 2500 and d["kpis"]["planned_out"] == 3000
    assert d["unplanned_count"] == 0     # retraits non rapprochés : ni dépense ni imprévu
    # une dépense proche en date mais d'un autre montant n'est pas prise pour la mensualité
    _tx(c, acc, "expense", 450, "2026-10-12", "Réparation")
    d = _run("rc_loan")
    assert _line(d, "Auto")["counts"]["missing"] == 1
    assert d["unplanned"][0]["note"] == "Réparation"


def test_quarterly_rule_started_in_window(admin_c):
    c = _new_member(admin_c, "rc_quarter")
    acc = _acc(c, "Courant")
    _rule(c, acc, "Dividende", 150, "2026-09-15", freq="quarterly")
    _tx(c, acc, "income", 150, "2026-09-14")
    _tx(c, acc, "income", 90, "2026-12-15")              # écart de 40 % : rapproché, en écart
    d = _run("rc_quarter")
    dv = _line(d, "Dividende")
    assert [o["date"] for o in dv["occurrences"]] == ["2026-09-15", "2026-12-15"]
    assert [o["status"] for o in dv["occurrences"]] == ["ok", "gap"]
    assert dv["suggest_amount"] is None                   # une seule échéance en écart


def test_route_scope_and_auth(admin_c):
    c = _new_member(admin_c, "rc_scope")
    acc = _acc(c, "Courant")
    _rule(c, acc, "Salaire scope", 2000, "2027-01-05")
    r = c.get("/api/reconcile?months=3")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["months"] == 3 and len(d["monthly"]["labels"]) == 3
    assert [x["label"] for x in d["lines"]] == ["Salaire scope"]
    # un autre membre ne voit rien de ce membre
    other = _new_member(admin_c, "rc_other")
    assert other.get("/api/reconcile").json()["lines"] == []
    # l'admin en vue famille voit les membres « standard »
    fam = admin_c.get("/api/reconcile?family=1").json()
    assert "rc_scope" in {m["username"] for m in fam["members"]}
    assert TestClient(app.app).get("/api/reconcile").status_code == 401
