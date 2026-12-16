"""Allocation cible du patrimoine — /api/allocation (src/allocation.py).

Un membre dédié par cas (_new_member) pour isoler les données. Dates
relatives à date.today().
"""
import os
import tempfile
from datetime import date

import pytest

DATA_DIR = tempfile.mkdtemp(prefix="pat-test-alloc-")
os.environ["DATA_DIR"] = DATA_DIR
os.environ["ADMIN_USER"] = "admin"
os.environ["ADMIN_PASSWORD"] = "admin-test-2026"
os.environ["COOKIE_SECURE"] = "0"
os.environ["SEED_DEMO"] = "0"

MEMBER_PWD = "al-" + "pwd-2026-long"

from fastapi.testclient import TestClient  # noqa: E402
import src.app as app  # noqa: E402
from src.allocation import invest_plan, validate  # noqa: E402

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


def _acc(c, name, cls, value, d=None, **kw):
    r = c.post("/api/accounts", json={"name": name, "asset_class": cls, **kw})
    assert r.status_code == 200, r.text
    aid = r.json()["id"]
    r = c.post(f"/api/accounts/{aid}/valuation",
               json={"value": value, "val_date": (d or TODAY).isoformat()})
    assert r.status_code == 200, r.text
    return aid


def _get(c, q=""):
    r = c.get("/api/allocation" + q)
    assert r.status_code == 200, r.text
    return r.json()


def _row(d, k):
    return next(x for x in d["classes"] if x["key"] == k)


def test_without_target_shows_current_split(admin_c):
    c = _new_member(admin_c, "al_none")
    _acc(c, "Livret", "epargne", 2500)
    _acc(c, "PEA", "bourse", 7500)
    d = _get(c)
    assert d["configured"] is False
    assert d["total"] == 10000 and d["base"] == 10000
    assert _row(d, "bourse")["share_pct"] == 75.0
    assert _row(d, "bourse")["status"] == "untargeted"
    assert d["drift_pct"] is None and d["invest"] is None
    assert d["history"]["labels"][-1] == TODAY.strftime("%Y-%m")


def test_targets_gaps_band_and_exclusion(admin_c):
    c = _new_member(admin_c, "al_gap")
    _acc(c, "Livret", "epargne", 2000)
    _acc(c, "PEA", "bourse", 6000)
    _acc(c, "Wallet", "crypto", 2000)
    _acc(c, "RP", "immobilier", 300000)
    r = c.put("/api/allocation", json={"targets": {"bourse": 70, "epargne": 20, "crypto": 10},
                                       "excluded": ["immobilier"], "band": 5})
    assert r.status_code == 200, r.text
    d = _get(c)
    assert d["configured"] is True
    assert d["total"] == 310000 and d["base"] == 10000
    imm = _row(d, "immobilier")
    assert imm["excluded"] is True and imm["share_pct"] is None and imm["status"] == "excluded"
    b, e, x = _row(d, "bourse"), _row(d, "epargne"), _row(d, "crypto")
    assert (b["share_pct"], b["gap_pts"], b["gap_eur"], b["status"]) == (60.0, -10.0, -1000.0, "under")
    assert (e["gap_pts"], e["status"]) == (0.0, "ok")
    assert (x["gap_pts"], x["gap_eur"], x["status"]) == (10.0, 1000.0, "over")
    assert d["drift_pct"] == 10.0 and d["to_move"] == 1000.0 and d["out_of_band"] == 2
    # apport de 2 000 € sur une base de 12 000 : manques bourse 8 400 − 6 000 = 2 400,
    # épargne 2 400 − 2 000 = 400, crypto aucun → 2 000 au prorata 6/7 – 1/7
    d = _get(c, "?invest=2000")
    assert d["invest"]["rows"] == [{"key": "epargne", "amount": 285.71, "share_after_pct": 19.0},
                                   {"key": "bourse", "amount": 1714.29, "share_after_pct": 64.3}]
    assert d["invest"]["drift_after_pct"] == 6.7  # (5,7 + 1 + 6,7) / 2
    # la cible d'un membre est rechargée telle quelle
    assert d["targets"] == {"bourse": 70.0, "epargne": 20.0, "crypto": 10.0}
    assert d["excluded"] == ["immobilier"]


def test_validation_errors(admin_c):
    c = _new_member(admin_c, "al_val")
    bad = [
        ({"targets": {"bourse": 60, "epargne": 30}}, "100 %"),
        ({"targets": {"bourse": 100, "immobilier": 0}, "excluded": ["bourse"]}, "exclue"),
        ({"targets": {"actions": 100}}, "inconnue"),
        ({"targets": {"bourse": 120, "epargne": -20}}, "entre 0 et 100"),
        ({"targets": {"bourse": 100}, "band": 0}, "tolérance"),
    ]
    for body, msg in bad:
        r = c.put("/api/allocation", json=body)
        assert r.status_code == 400, body
        assert msg in r.json()["detail"], r.json()
    # cible vide = réinitialisation, acceptée
    assert c.put("/api/allocation", json={"targets": {}}).status_code == 200
    # cible famille réservée à l'admin
    r = c.put("/api/allocation", json={"family": 1, "targets": {"bourse": 100}})
    assert r.status_code == 403


def test_history_uses_current_target(admin_c):
    c = _new_member(admin_c, "al_hist")
    y, m = (TODAY.year, TODAY.month - 3) if TODAY.month > 3 else (TODAY.year - 1, TODAY.month + 9)
    old = date(y, m, 1)
    a = _acc(c, "PEA", "bourse", 5000, d=old)
    _acc(c, "Livret", "epargne", 5000, d=old)
    r = c.post(f"/api/accounts/{a}/valuation", json={"value": 15000, "val_date": TODAY.isoformat()})
    assert r.status_code == 200, r.text
    c.put("/api/allocation", json={"targets": {"bourse": 50, "epargne": 50}})
    h = _get(c)["history"]
    i = h["labels"].index(old.strftime("%Y-%m"))
    assert h["shares"]["bourse"][i] == 50.0 and h["drift"][i] == 0.0
    assert h["shares"]["bourse"][-1] == 75.0 and h["drift"][-1] == 25.0
    assert len(h["labels"]) == len(h["drift"])


def test_family_and_member_views(admin_c):
    m = _new_member(admin_c, "al_fam")
    _acc(m, "PEA", "bourse", 1000)
    m.put("/api/allocation", json={"targets": {"bourse": 100}})
    r = admin_c.put("/api/allocation", json={"family": 1, "targets": {"bourse": 50, "epargne": 50}})
    assert r.status_code == 200, r.text
    fam = _get(admin_c, "?family=1")
    assert fam["family"] is True and fam["targets"] == {"bourse": 50.0, "epargne": 50.0}
    assert fam["base"] >= 1000
    # l'admin qui consulte un membre voit la cible de ce membre
    mv = _get(admin_c, "?member=al_fam")
    assert mv["targets"] == {"bourse": 100.0} and mv["base"] == 1000
    # la cible personnelle de l'admin n'est pas celle de la famille
    assert _get(admin_c)["configured"] is False


def test_engine_helpers():
    assert validate({"bourse": 99.97, "epargne": 0.03}, [], 5) is None
    p = invest_plan({"bourse": 100.0, "epargne": 100.0}, {"bourse": 50, "epargne": 50}, set(), 100)
    assert p["rows"] == [{"key": "epargne", "amount": 50.0, "share_after_pct": 50.0},
                         {"key": "bourse", "amount": 50.0, "share_after_pct": 50.0}]
    assert p["drift_after_pct"] == 0.0
