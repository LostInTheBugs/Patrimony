"""Un même chiffre doit être identique sur toutes les pages (2026.12.053), et un
écart voulu doit être expliqué (cross_check, estimates, rapport annuel).

Jeu de données volontairement piégeux : compte en devise valorisé quand le taux
était autre, compte fermé, valorisation datée du futur, crédit dont le restant
dû déclaré s'écarte de l'échéancier, crédit sans échéancier.
"""
import os
import tempfile
from datetime import date, timedelta

import pytest

os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="pat-test-consistency-")
os.environ["ADMIN_USER"] = "admin"
os.environ["ADMIN_PASSWORD"] = "admin-test-2026"
os.environ["COOKIE_SECURE"] = "0"
os.environ["SEED_DEMO"] = "0"

from fastapi.testclient import TestClient  # noqa: E402
import src.app as app  # noqa: E402
from src import annual_report, reliability  # noqa: E402
from src.config import ALL_SETTING_DEFAULTS  # noqa: E402
from src.db import db  # noqa: E402

TODAY = date.today()
OWNER = "coherence"          # membre dédié : la base peut être partagée avec d'autres fichiers
ME = [OWNER]


def _months_ago(n):
    y, m = divmod(TODAY.year * 12 + TODAY.month - 1 - n, 12)
    return date(y, m + 1, 1).isoformat()


def _ago(n):
    return (TODAY - timedelta(days=n)).isoformat()


@pytest.fixture(scope="module")
def c():
    admin = TestClient(app.app)
    assert admin.post("/api/auth/login", json={
        "username": "admin", "password": "admin-test-2026"}).status_code == 200
    pwd = "member-pass-2026"
    assert admin.post("/api/family", json={
        "username": OWNER, "password": pwd, "mode": "standard"}).status_code == 200
    c = TestClient(app.app)
    assert c.post("/api/auth/login", json={
        "username": OWNER, "password": pwd}).status_code == 200
    conn = db()
    chf_before = [tuple(r) for r in conn.execute(
        "SELECT ccy, rate_date, rate, source FROM fx_rates WHERE ccy='CHF'")]
    # CHF : 1,00 à la valorisation (il y a 100 jours), 0,80 aujourd'hui
    conn.execute("DELETE FROM fx_rates WHERE ccy='CHF'")
    conn.executemany("INSERT INTO fx_rates (ccy, rate_date, rate) VALUES ('CHF',?,?)",
                     [(_ago(120), 1.0), (_ago(1), 0.8)])

    def acc(name, cls, vals, **kw):
        cols = {"owner": OWNER, "name": name, "asset_class": cls, "active": 1, **kw}
        aid = conn.execute(
            f"INSERT INTO accounts ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
            list(cols.values())).lastrowid
        conn.executemany("INSERT INTO valuations (account_id, val_date, value, source)"
                         " VALUES (?,?,?,'manual')", [(aid, d, v) for d, v in vals])
        return aid

    acc("Courant", "comptes", [(_ago(3), 1000.0),
                               ((TODAY + timedelta(days=1)).isoformat(), 9999.0)])
    acc("Suisse", "comptes", [(_ago(100), 800.0)], currency="CHF")
    acc("PEA", "bourse", [(_ago(2), 5000.0)], wrapper="pea", cost_basis=4000.0)
    acc("CTO fermé", "bourse", [(_ago(300), 700.0)], wrapper="cto", close_date=_ago(200))
    acc("Appartement", "immobilier", [(_ago(5), 100000.0)], tax_country="fr")

    def loan(name, **kw):
        cols = {"owner": OWNER, "name": name, "active": 1, **kw}
        conn.execute(
            f"INSERT INTO loans ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
            list(cols.values()))

    # 12 000 à 0 %, 100/mois, départ il y a 10 mois : 11 000 à l'échéancier
    loan("Travaux", principal_initial=12000, principal_remaining=10500, rate_annual=0,
         monthly_payment=100, start_date=_months_ago(10))
    loan("Famille", principal_remaining=3000)
    conn.commit()
    conn.close()
    yield c
    conn = db()
    conn.execute("DELETE FROM fx_rates WHERE ccy='CHF'")
    conn.executemany("INSERT INTO fx_rates (ccy, rate_date, rate, source) VALUES (?,?,?,?)",
                     chf_before)
    conn.commit()
    conn.close()


ASSETS = 1000 + 800 / 0.8 + 5000 + 100000      # sans le compte fermé ni la valeur future


def _get(c, url):
    r = c.get(url)
    assert r.status_code == 200, (url, r.text)
    return r.json()


def test_total_assets_identical_everywhere(c):
    conn = db()
    try:
        rep = annual_report.build_report(conn, ME, TODAY.year, dict(ALL_SETTING_DEFAULTS))
    finally:
        conn.close()
    seen = {
        "tableau de bord": _get(c, "/api/summary")["total_value"],
        "courbe": _get(c, "/api/history")["current"],
        "évolution": _get(c, "/api/evolution")["annual"][-1]["total"],
        "bilan du mois": _get(c, "/api/review")["assets"]["end"],
        "frais": _get(c, "/api/fees")["kpis"]["total_value"],
        "allocation": _get(c, "/api/allocation")["total"],
        "stress": _get(c, "/api/stress")["kpis"]["gross"],
        "rapport annuel": sum(k["end"] for k in rep["review"]["classes"]),
    }
    assert seen == {k: pytest.approx(ASSETS, abs=0.02) for k in seen}


def test_total_gain_is_the_sum_of_known_gains(c):
    s = _get(c, "/api/summary")
    assert s["gain"] == 1000.0                       # PEA seul : 5000 − 4000
    assert s["gain"] == sum(a["gain"] or 0 for a in _get(c, "/api/accounts")["accounts"])
    assert s["gain_excluded"] == {"n": 3, "value": pytest.approx(ASSETS - 5000)}
    u = _get(c, "/api/benchmarks")["user"]
    assert (u["value"], u["gain"]) == (5000.0, 1000.0)


def test_cash_and_wrapper_values(c):
    assert _get(c, "/api/cashflow")["starting_balance"] == 2000.0
    assert _get(c, "/api/household")["forecast"]["starting_balance"] == 2000.0
    assert _get(c, "/api/actions/overview")["net"]["value"] == 5000.0
    chf = next(a for a in _get(c, "/api/accounts")["accounts"] if a["name"] == "Suisse")
    assert chf["fx"]["value_eur"] == 1000.0


def test_member_total_is_converted(c):
    from src.routes.family import _member_totals
    conn = db()
    try:
        assert _member_totals(conn, OWNER)["total_value"] == pytest.approx(ASSETS)
    finally:
        conn.close()


def test_debt_gap_is_explained(c):
    s, rv = _get(c, "/api/summary"), _get(c, "/api/review")
    assert s["total_debt"] == 13500.0                    # déclarés
    assert rv["debts"]["end"] == 14000.0                 # échéancier + crédit sans échéancier
    assert {ln["name"]: ln["declared_only"] for ln in rv["loans"]} == {
        "Travaux": False, "Famille": True}
    d = _get(c, "/api/reliability?details=1")
    x = d["cross_check"]
    assert x["debts"]["gap"] == -500.0
    assert x["net"] == {"dashboard": s["net_worth"], "review": rv["net"]["end"]}
    assert rv["debt_gap"]["net_dashboard"] == s["net_worth"]
    assert round(sum(rv["drivers"].values()), 2) == rv["net"]["delta_m"]
    assert "cross_check" not in _get(c, "/api/reliability")
    prev = date.fromisoformat(_months_ago(1)).strftime("%Y-%m")
    assert "debt_gap" not in _get(c, f"/api/review?ym={prev}")


def test_estimates_and_annual_report(c):
    est = {e["code"]: e for e in _get(c, "/api/reliability?details=1")["estimates"]}
    assert {"tax", "property", "projection"} <= set(est) and "cf_loss" not in est
    assert est["tax"]["countries"] == ["fr"] and est["tax"]["notices"]
    conn = db()
    try:
        st = dict(ALL_SETTING_DEFAULTS)
        now = annual_report.build_report(conn, ME, TODAY.year, st)
        old = annual_report.build_report(conn, ME, TODAY.year - 1, st)
    finally:
        conn.close()
    assert now["data"]["cross"]["debts"]["gap"] == -500.0
    assert now["data"]["declared_loans"] == ["Famille"]
    assert "Courant" in [t["name"] for t in now["data"]["todo"]]     # date future
    # année close : ni chiffre du jour, ni valorisation postérieure
    assert old["data"]["cross"] is None and old["data"]["estimates"] == []
    for r in (now, old):
        assert annual_report.render_pdf(r).startswith(b"%PDF")


def test_past_health_ignores_later_values(c):
    conn = db()
    try:
        d = reliability.data_health(conn, ME, today=TODAY - timedelta(days=50), asof=True)
    finally:
        conn.close()
    by = {a["name"]: a for a in d["accounts"]}
    assert by["Suisse"]["days"] == 50 and by["PEA"]["status"] == "missing"


def test_default_loss_rates_flagged(c):
    conn = db()
    try:
        conn.execute("INSERT INTO cf_platforms (owner, platform, deposited, invested_value)"
                     " VALUES (?,'lapremierebrique',1000,0)", (OWNER,))
        conn.execute(
            "INSERT INTO cf_projects (owner, platform, name, invested, rate, status,"
            " start_date, duration_months, expected_end_date, created_at, updated_at)"
            " VALUES (?,'lapremierebrique','Retard',1000,10,'retard',?,12,?,?,?)",
            (OWNER, _ago(1200), _ago(800), _ago(1200), _ago(1200)))
        conn.commit()
        st = dict(ALL_SETTING_DEFAULTS)
        e = {x["code"]: x for x in reliability.estimates(conn, ME, st)}["cf_loss"]
        assert (e["amount"], e["count"], e["default_rates"]) == (500.0, 1, True)
        e = {x["code"]: x for x in reliability.estimates(conn, ME, {**st, "cf_loss_4": 60})}
        assert e["cf_loss"]["default_rates"] is False
        cf = reliability.cross_check(conn, ME)["crowdfunding"]
        assert cf["theoretical"] - cf["gain"] == pytest.approx(cf["gap"])
    finally:
        conn.rollback()
        conn.close()
