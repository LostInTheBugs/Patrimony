"""O2 — routes /api/goals (SPEC-objectifs.md §3) : cas 1 à 8.

Un membre dédié par cas (_new_member) pour isoler les données. En-tête
splicé à l'identique depuis tests/test_review.py (modèle §4 de la spec).
Le cas 9 (cycle de vie export/import) est traité en O3.
"""

import os
import tempfile
from datetime import date, timedelta

import pytest

DATA_DIR = tempfile.mkdtemp(prefix="pat-test-review-")
os.environ["DATA_DIR"] = DATA_DIR
os.environ["ADMIN_USER"] = "admin"
os.environ["ADMIN_PASSWORD"] = "admin-test-2026"
os.environ["COOKIE_SECURE"] = "0"
os.environ["SEED_DEMO"] = "0"

ADMIN_PWD = os.environ["ADMIN_PASSWORD"]
MEMBER_PWD = "rev-" + "pwd-2026-long"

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


def _tx(c, acc, kind, amount, op_date):
    r = c.post("/api/transactions",
               json={"account_id": acc, "kind": kind, "amount": amount,
                     "op_date": op_date.isoformat()})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def _val(c, acc, value, d):
    r = c.post(f"/api/accounts/{acc}/valuation",
               json={"value": value, "val_date": d.isoformat()})
    assert r.status_code == 200, r.text

import calendar


def _shift_months(d, k):
    """d décalé de k mois civils (jour borné à la fin du mois)."""
    y, m = d.year + (d.month - 1 + k) // 12, (d.month - 1 + k) % 12 + 1
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def _goals_body(c):
    r = c.get("/api/goals")
    assert r.status_code == 200, r.text
    return r.json()


def _member_goals(c):
    return _goals_body(c)["goals"]


def _make_goal(c, name, **kw):
    r = c.post("/api/goals", json={"name": name, **kw})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def _goal_by_id(goals, gid):
    return next(g for g in goals if g["id"] == gid)


def test_01_courant_sans_date(admin_c):
    """Cas 1 : compte EUR 10 000 valorisé hier, objectif 20 000 sans date."""
    c = _new_member(admin_c, "obj-u1")
    acc = _acc(c, "Compte U1")
    _val(c, acc, 10000, date.today() - timedelta(days=1))
    gid = _make_goal(c, "Voyage U1", kind="custom", target_amount=20000)
    body = _goals_body(c)
    assert "defaults" in body
    g = _goal_by_id(body["goals"], gid)
    assert g["current"] == 10000
    assert g["progress_pct"] == 50.0
    assert g["status"] == "no_date"


def test_02_on_track_24_mois(admin_c):
    """Cas 2 : cible 20 000 dans 24 mois, contribution 500, rendement 0."""
    c = _new_member(admin_c, "obj-u2")
    acc = _acc(c, "Compte U2")
    _val(c, acc, 10000, date.today() - timedelta(days=1))
    td = _shift_months(date.today(), 24).isoformat()
    gid = _make_goal(c, "Retraite U2", kind="custom", target_amount=20000,
                     target_date=td, monthly_contribution=500, return_pct=0)
    g = _goal_by_id(_member_goals(c), gid)
    assert g["target_amount"] == 20000
    assert g["return_pct"] == 0
    assert g["status"] == "on_track"
    assert abs(g["required_month"] - 416.67) < 0.01
    base = next(s for s in g["scenarios"] if s["key"] == "base")
    assert base["value_at_target"] == 22000


def test_03_behind_sans_contribution(admin_c):
    """Cas 3 : même cas, contribution 0 → behind, required_month > 0."""
    c = _new_member(admin_c, "obj-u3")
    acc = _acc(c, "Compte U3")
    _val(c, acc, 10000, date.today() - timedelta(days=1))
    td = _shift_months(date.today(), 24).isoformat()
    gid = _make_goal(c, "Retraite U3", kind="custom", target_amount=20000,
                     target_date=td, monthly_contribution=0, return_pct=0)
    g = _goal_by_id(_member_goals(c), gid)
    assert g["status"] == "behind"
    assert g["required_month"] > 0
    base = next(s for s in g["scenarios"] if s["key"] == "base")
    assert base["reach_date"] is None


def test_04_scope_classes(admin_c):
    """Cas 4 : scope classes ["epargne"] — le compte bourse est ignoré."""
    c = _new_member(admin_c, "obj-u4")
    a_ep = _acc(c, "Livret U4", asset_class="epargne")
    a_bo = _acc(c, "Bourse U4", asset_class="bourse")
    _val(c, a_ep, 7000, date.today() - timedelta(days=1))
    _val(c, a_bo, 5000, date.today() - timedelta(days=1))
    gid = _make_goal(c, "Apport U4", kind="custom", target_amount=20000,
                     scope="classes", classes=["epargne"])
    g = _goal_by_id(_member_goals(c), gid)
    assert g["current"] == 7000
    assert [a["id"] for a in g["accounts"]] == [a_ep]


def test_05_scope_accounts_dettes(admin_c):
    """Cas 5 : scope accounts + include_debts — immo 300 000, crédit 100 000."""
    c = _new_member(admin_c, "obj-u5")
    a_im = _acc(c, "Immo U5", asset_class="immobilier")
    _val(c, a_im, 300000, date.today() - timedelta(days=1))
    r = c.post("/api/loans", json={
        "name": "Crédit U5", "loan_type": "immo",
        "principal_initial": 300000, "principal_remaining": 100000,
        "rate_annual": 2.0, "monthly_payment": 800, "account_id": a_im})
    assert r.status_code == 200, r.text
    gid = _make_goal(c, "Patrimoine net U5", kind="custom",
                     target_amount=400000, scope="accounts",
                     account_ids=[a_im], include_debts=1)
    g = _goal_by_id(_member_goals(c), gid)
    assert g["current"] == 200000
    assert g["debts_eur"] == 100000


def test_06_emergency_fire(admin_c):
    """Cas 6 : cible calculée — emergency 6 mois de dépenses, fire via swr."""
    c = _new_member(admin_c, "obj-u6")
    acc = _acc(c, "Compte U6")
    r = c.post("/api/income-rules", json={
        "account_id": acc, "label": "Dépenses U6", "amount": 1000,
        "freq": "monthly",
        "next_date": (date.today() + timedelta(days=1)).isoformat(),
        "kind": "expense"})
    assert r.status_code == 200, r.text
    gid_e = _make_goal(c, "Urgence U6", kind="emergency", target_amount=0)
    gid_f = _make_goal(c, "Fire U6", kind="fire", target_amount=0)
    gs = {g["id"]: g for g in _member_goals(c)}
    ge, gf = gs[gid_e], gs[gid_f]
    assert ge["target"] == 6000
    assert ge["target_source"] == "expenses_6m"
    assert gf["target"] == 300000
    assert gf["target_source"] == "fire_rules"


def test_07_validations(admin_c):
    """Cas 7 : validations 400/404/401."""
    c = _new_member(admin_c, "obj-u7")
    other = _new_member(admin_c, "obj-u7b")
    # nom vide → 400
    r = c.post("/api/goals", json={"name": ""})
    assert r.status_code == 400, r.text
    # scope classes vide → 400
    r = c.post("/api/goals", json={"name": "X", "scope": "classes",
                                   "classes": []})
    assert r.status_code == 400, r.text
    # account_ids d'un autre membre → 400
    acc_other = _acc(other, "Compte U7b")
    r = c.post("/api/goals", json={"name": "X", "scope": "accounts",
                                   "account_ids": [acc_other]})
    assert r.status_code == 400, r.text
    # target_date invalide → 400
    r = c.post("/api/goals", json={"name": "X", "target_date": "2026-13-01"})
    assert r.status_code == 400, r.text
    # PUT/DELETE d'un objectif d'un autre membre → 404
    gid = _make_goal(other, "Objectif U7b", target_amount=5000)
    r = c.put(f"/api/goals/{gid}", json={"name": "Pirate",
                                         "target_amount": 5000})
    assert r.status_code == 404, r.text
    r = c.delete(f"/api/goals/{gid}")
    assert r.status_code == 404, r.text
    # GET sans session → 401
    anon = TestClient(app.app)
    r = anon.get("/api/goals")
    assert r.status_code == 401, r.text


def test_07b_family_non_admin_et_tri(admin_c):
    """Cas 7b : family=1 d'un non-admin → 200 et family False ; tri date."""
    c = _new_member(admin_c, "obj-u7c")
    # family=1 par un membre non admin → 200, mais family stocké à 0 (False)
    r = c.post("/api/goals", json={"name": "Famille U7c", "target_amount": 5000,
                                   "family": 1})
    assert r.status_code == 200, r.text
    gid_fam = r.json()["id"]
    assert _goal_by_id(_member_goals(c), gid_fam)["family"] is False
    # tri : un objectif sans date créé en premier, puis un objectif daté →
    # l'objectif daté sort en premier (target_date NULL en dernier)
    gid_sans = _make_goal(c, "Sans date U7c", kind="custom", target_amount=1000)
    td = _shift_months(date.today(), 6).isoformat()
    gid_date = _make_goal(c, "Daté U7c", kind="custom", target_amount=2000,
                          target_date=td)
    ids = [g["id"] for g in _member_goals(c)]
    assert ids.index(gid_date) < ids.index(gid_sans)
    assert ids.index(gid_date) == 0


def test_08_historique_pace(admin_c):
    """Cas 8 : valos à -6 mois (8 000) et hier (10 000) → pace ≈ 333.33."""
    c = _new_member(admin_c, "obj-u8")
    acc = _acc(c, "Compte U8")
    _val(c, acc, 8000, _shift_months(date.today(), -6))
    _val(c, acc, 10000, date.today() - timedelta(days=1))
    gid = _make_goal(c, "Suivi U8", kind="custom", target_amount=20000)
    g = _goal_by_id(_member_goals(c), gid)
    assert g["pace_month"] is not None
    assert abs(g["pace_month"] - 333.33) <= 40
    assert any(s["key"] == "observed" for s in g["scenarios"])


def test_09_cycle_de_vie_export_import(admin_c):
    """Cas 9 : export → « goals » présent, suppression, import → restauré (§5)."""
    c = _new_member(admin_c, "obj-u9")
    acc = _acc(c, "Compte U9")
    _val(c, acc, 10000, date.today() - timedelta(days=1))
    gid = _make_goal(c, "Projet U9", kind="custom", target_amount=25000)
    # l'export clair contient la section « goals » avec l'objectif
    exp = c.get("/api/export").json()
    assert "goals" in exp
    assert any(g["id"] == gid for g in exp["goals"])
    # suppression réelle : l'objectif disparaît de la liste
    r = c.delete(f"/api/goals/{gid}")
    assert r.status_code in (200, 204), r.text
    assert all(g["id"] != gid for g in _member_goals(c))
    # import du fichier exporté : l'objectif est restauré à l'identique
    r = c.post("/api/import", json=exp)
    assert r.status_code == 200, r.text
    g = _goal_by_id(_member_goals(c), gid)
    assert g["name"] == "Projet U9"
    assert g["target"] == 25000


def test_10_rythme_observed_negatif(admin_c):
    """Cas 10 (mission O7) : valos à -6 mois 10 000 puis hier 8 000 →
    pace_month < 0, scénario « observed » présent avec reach_date None,
    série observed bornée à 0 (aucune valeur négative)."""
    c = _new_member(admin_c, "obj-u10")
    acc = _acc(c, "Compte U10")
    _val(c, acc, 10000, _shift_months(date.today(), -6))
    _val(c, acc, 8000, date.today() - timedelta(days=1))
    gid = _make_goal(c, "Suivi U10", kind="custom", target_amount=20000)
    g = _goal_by_id(_member_goals(c), gid)
    assert g["pace_month"] is not None and g["pace_month"] < 0
    obs = [s for s in g["scenarios"] if s["key"] == "observed"]
    assert len(obs) == 1
    assert obs[0]["reach_date"] is None
    ser = g["series"].get("observed") or []
    assert ser
    assert all(v >= 0 for v in ser)