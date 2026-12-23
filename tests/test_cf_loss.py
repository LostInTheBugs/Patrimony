"""Perte probable sur les projets crowdfunding en retard (2026.12.047) :
ancienneté du retard, tranches, valeur saisie, totaux, réglages, isolation.

L'environnement DOIT être posé avant l'import de src.app (init_db() s'exécute
à l'import). Usernames uniques par fichier.
"""
import os
import sqlite3
import tempfile
from datetime import date

_tmp = tempfile.mkdtemp(prefix="patrimony-test-cfloss-")
os.environ["DATA_DIR"] = _tmp
os.environ["ADMIN_USER"] = "admin"
os.environ["ADMIN_PASSWORD"] = "admin-test-2026"
os.environ["COOKIE_SECURE"] = "0"
os.environ["SEED_DEMO"] = "0"
os.environ["VAULT_IDLE_MIN"] = "0"

import pytest
from fastapi.testclient import TestClient

import src.app as app
from src import cf_loss, security
from src.config import CF_LOSS_DEFAULTS
from src.db import db_main

TODAY = date(2026, 12, 23)
PWD = "member-pass-2026"


@pytest.fixture(autouse=True)
def _clean_state():
    security._LOGIN_FAILS.clear()
    conn = db_main()
    try:
        for sql in ("DELETE FROM accounts WHERE asset_class='crowdfunding'",
                    "DELETE FROM cf_projects", "DELETE FROM cf_platforms",
                    "DELETE FROM settings WHERE key LIKE 'cf_loss_%'"):
            conn.execute(sql)
        conn.commit()
    finally:
        conn.close()
    yield


def _conn():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    from src.schema import schema_data
    schema_data(conn)
    return conn


def _add(conn, name, platform="lapremierebrique", owner="u1", **kw):
    row = {"invested": 100.0, "status": "retard", "start_date": None, "duration_months": 0,
           "expected_end_date": None, "repaid_capital": 0.0, "valuation": 0.0,
           "contract_type": "", **kw}
    cols = ["owner", "platform", "name", "created_at", "updated_at", *row]
    return conn.execute(
        f"INSERT INTO cf_projects ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
        [owner, platform, name, "x", "x", *row.values()]).lastrowid


def _est(conn, owners=("u1",), **rates):
    return cf_loss.estimate(conn, list(owners), {**CF_LOSS_DEFAULTS, **rates}, TODAY)


def _by_name(res):
    return {p["name"]: p for p in res["projects"]}


def test_bands_by_length_of_delay():
    conn = _conn()
    _add(conn, "m5", start_date="2025-07-24", duration_months=12)
    _add(conn, "m6", start_date="2025-06-23", duration_months=12)    # 6 mois pile
    _add(conn, "m23", start_date="2024-01-24", duration_months=12)
    _add(conn, "m24", start_date="2023-12-23", duration_months=12)   # 24 mois pile
    p = _by_name(_est(conn))
    assert {k: v["band"] for k, v in p.items()} == {"m5": 0, "m6": 1, "m23": 2, "m24": 3}
    assert {k: v["loss"] for k, v in p.items()} == {"m5": 0, "m6": 10, "m23": 25, "m24": 50}


def test_postponed_due_date_does_not_reset_the_delay():
    conn = _conn()
    _add(conn, "reporte", start_date="2023-01-01", duration_months=12,
         expected_end_date="2027-06-30")
    x = _by_name(_est(conn))["reporte"]
    assert (x["since"], x["since_basis"], x["band"]) == ("2024-01-01", "contract", 3)


def test_undated_delay_and_royalty_use_what_is_known():
    conn = _conn()
    _add(conn, "sans date")
    _add(conn, "futur", start_date="2025-03-01", duration_months=36)
    # royalties : la durée n'est pas une échéance, seule l'échéance réelle compte
    _add(conn, "roy", platform="bricks", status="en_cours", contract_type="royalty",
         start_date="2020-01-01", duration_months=12, expected_end_date="2026-08-31")
    p = _by_name(_est(conn))
    for n in ("sans date", "futur"):
        assert (p[n]["since"], p[n]["days"], p[n]["band"]) == (None, None, 0)
    assert (p["roy"]["since"], p["roy"]["since_basis"]) == ("2026-08-31", "due")


def test_only_late_projects_with_capital_left():
    conn = _conn()
    old = {"start_date": "2020-01-01", "duration_months": 12}
    _add(conn, "a l'heure", status="en_cours", **old)   # échéance dérivée seule : pas un retard
    _add(conn, "rembourse", status="rembourse", **old)
    _add(conn, "perdu", status="perdu", **old)
    _add(conn, "solde", repaid_capital=100.0, **old)
    _add(conn, "partiel", repaid_capital=40.0, **old)
    res = _est(conn)
    assert [p["name"] for p in res["projects"]] == ["partiel"]
    assert res["projects"][0]["loss"] == 30.0           # 50 % de 60 €


def test_entered_value_replaces_the_rate_and_bricks_uses_its_share_value():
    conn = _conn()
    old = {"start_date": "2022-01-01", "duration_months": 12}
    _add(conn, "lpb", valuation=80.0, **old)
    _add(conn, "lpb haut", valuation=150.0, **old)      # jamais de perte négative
    _add(conn, "brk", platform="bricks", valuation=90.0, **old)
    conn.execute("INSERT INTO cf_platforms (owner, platform, invested_value) VALUES ('u1','bricks',90)")
    conn.execute("INSERT INTO cf_platforms (owner, platform) VALUES ('u1','lapremierebrique')")
    res = _est(conn)
    p = _by_name(res)
    assert (p["lpb"]["loss"], p["lpb"]["method"], p["lpb"]["rate_pct"]) == (20.0, "valuation", None)
    assert p["lpb haut"]["loss"] == 0.0
    assert (p["brk"]["loss"], p["brk"]["method"]) == (45.0, "rate")
    assert res["total"]["loss"] == 65.0
    assert sum(b["count"] for b in res["bands"]) == 1


def test_totals_and_cap_on_displayed_value():
    conn = _conn()
    old = {"start_date": "2022-01-01", "duration_months": 12}
    _add(conn, "lpb", **old)
    _add(conn, "brk", platform="bricks", **old)
    conn.execute("INSERT INTO cf_platforms (owner, platform, balance, deposited, invested_value)"
                 " VALUES ('u1','bricks',10,100,30)")
    conn.execute("INSERT INTO cf_platforms (owner, platform, balance, deposited)"
                 " VALUES ('u1','lapremierebrique',5,100)")
    res = _est(conn)
    pl = {x["platform"]: x for x in res["platforms"]}
    assert pl["bricks"]["loss"] == 30.0                 # plafonnée à la valeur affichée
    assert pl["lapremierebrique"]["value_after"] == 55.0
    t = res["total"]
    assert (t["value"], t["loss"], t["value_after"]) == (145.0, 80.0, 65.0)
    assert (t["gain"], t["gain_after"]) == (-55.0, -135.0)


def test_empty():
    t = _est(_conn())["total"]
    assert t["count"] == 0 and t["loss"] == 0


# ------------------------------------------------------------------ API
def _login(c, user, pwd):
    assert c.post("/api/auth/login", json={"username": user, "password": pwd}).status_code == 200


def test_api_rates_scope_and_net_worth_unchanged():
    with TestClient(app.app) as c:
        assert c.get("/api/cf/losses").status_code == 401
        _login(c, "admin", "admin-test-2026")
        c.post("/api/family", json={"username": "clmember", "display_name": "M",
                                    "password": PWD, "mode": "standard"})
        body = {"platform": "lapremierebrique", "name": "Vieux", "status": "retard",
                "invested": 100, "start_date": "2020-01-01", "duration_months": 12}
        assert c.post("/api/cf/projects", json=body).status_code == 200
        before = c.get("/api/summary").json()["total_value"]
        assert c.get("/api/cf/losses").json()["total"]["loss"] == 50.0
        assert c.put("/api/settings", json={"cf_loss_4": 80}).status_code == 200
        res = c.get("/api/cf/losses").json()
        assert res["rates"] == [0, 10, 25, 80] and res["total"]["loss"] == 80.0
        assert c.get("/api/summary").json()["total_value"] == before
        for bad in (-1, 101):
            assert c.put("/api/settings", json={"cf_loss_4": bad}).status_code == 400
        # membre : ses projets et SES taux, y compris vus par l'admin
        c.post("/api/auth/logout")
        _login(c, "clmember", PWD)
        assert c.get("/api/cf/losses").json()["total"]["count"] == 0
        c.post("/api/cf/projects", json={**body, "name": "Membre"})
        c.post("/api/auth/logout")
        _login(c, "admin", "admin-test-2026")
        assert c.get("/api/cf/losses?member=clmember").json()["total"]["loss"] == 50.0
        assert c.get("/api/cf/losses?family=1").json()["total"]["loss"] == 160.0
