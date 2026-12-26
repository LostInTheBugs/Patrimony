"""Frontières de dates (2026.12.051) : passage à la nouvelle année, minuit à
Paris contre UTC, échéances des 29-31, taux de change périmé.

Toutes les dates sont fixes : le jour courant est injecté, ou remplacé dans le
module testé, jamais lu sur l'horloge."""
import os
import re
import sqlite3
import tempfile
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="pat-test-boundary-")
os.environ["ADMIN_USER"] = "admin"
os.environ["ADMIN_PASSWORD"] = "admin-test-2026"
os.environ["COOKIE_SECURE"] = "0"
os.environ["SEED_DEMO"] = "0"

MEMBER_PWD = "yb-" + "pwd-2026-long"

from fastapi.testclient import TestClient  # noqa: E402
import src.app as app  # noqa: E402
from src import config, estate, fx, loans  # noqa: E402
from src import tax_forecast as tf  # noqa: E402
from src.annual_report import build_report  # noqa: E402
from src.household import _rule_months, household_flows  # noqa: E402
from src.review import monthly_review  # noqa: E402
from src.routes import accounts, analytics, income, markets  # noqa: E402
from src.routes import loans as loans_routes  # noqa: E402
from src.services import quotes  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


def _login(c, user="admin", pwd=os.environ["ADMIN_PASSWORD"]):
    r = c.post("/api/auth/login", json={"username": user, "password": pwd})
    assert r.status_code == 200, r.text


@pytest.fixture(scope="module")
def admin_c():
    c = TestClient(app.app)
    _login(c)
    yield c


def _member(admin_c, name):
    r = admin_c.post("/api/family", json={"username": name, "password": MEMBER_PWD,
                                          "mode": "standard"})
    assert r.status_code == 200, r.text
    c = TestClient(app.app)
    _login(c, name, MEMBER_PWD)
    return c


def _acc(c, name, cls="comptes", **kw):
    r = c.post("/api/accounts", json={"name": name, "asset_class": cls,
                                      "open_date": "2020-01-10", **kw})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def _val(c, aid, value, d):
    r = c.post(f"/api/accounts/{aid}/valuation", json={"value": value, "val_date": d})
    assert r.status_code == 200, r.text


def _tx(c, aid, kind, amount, d):
    r = c.post("/api/transactions", json={"account_id": aid, "kind": kind,
                                          "amount": amount, "op_date": d})
    assert r.status_code == 200, r.text


def _rule(c, aid, label, amount, next_date, kind="income"):
    r = c.post("/api/income-rules", json={"account_id": aid, "label": label, "amount": amount,
                                          "kind": kind, "freq": "monthly", "next_date": next_date})
    assert r.status_code == 200, r.text


def _conn():
    conn = sqlite3.connect(config.DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def _freeze(monkeypatch, day, *modules):
    """date.today() = day dans les modules donnés."""
    class Frozen(date):
        @classmethod
        def today(cls):
            return date(day.year, day.month, day.day)
    for m in modules:
        monkeypatch.setattr(m, "date", Frozen)


# ------------------------------------------------------------------ fuseau

def test_container_runs_on_paris_time():
    """Le conteneur tournait en UTC : le 1er janvier jusqu'à 1 h, l'application
    était encore l'année d'avant (et refusait l'année demandée par le navigateur)."""
    assert re.search(r"^ENV TZ=Europe/Paris$", (ROOT / "Dockerfile").read_text(encoding="utf-8"), re.M)
    # aucune requête ne demande le jour à SQLite (toujours UTC)
    for p in (ROOT / "src").rglob("*.py"):
        assert "date('now')" not in p.read_text(encoding="utf-8"), p


def test_ui_default_dates_are_local():
    """toISOString() donne le jour UTC : la veille en début de nuit."""
    html = (ROOT / "public" / "index.html").read_text(encoding="utf-8")
    assert not re.search(r"toISOString\(\)\s*\.slice", html)


# ------------------------------------------------------------------ cours

def _chart(monkeypatch, tz, days, meta=None):
    """Réponse Yahoo : une barre à minuit local de chaque jour."""
    z = ZoneInfo(tz)
    ts = [int(datetime(d.year, d.month, d.day, tzinfo=z).timestamp()) for d in days]
    body = {"chart": {"result": [{
        "timestamp": ts, "meta": {"currency": "EUR", "exchangeTimezoneName": tz} if meta is None else meta,
        "indicators": {"quote": [{"close": [100.0 + i for i in range(len(days))]}]}}]}}
    monkeypatch.setattr(quotes, "_http_json", lambda url: body)
    return quotes._yahoo_chart("X", "1y", "1mo")["points"]


@pytest.mark.parametrize("tz", ["Europe/Paris", "America/New_York", "Asia/Tokyo", "UTC"])
def test_monthly_bars_stay_in_their_month(monkeypatch, tz):
    days = [date(2026, 7, 1), date(2026, 12, 1), date(2027, 1, 1)]
    assert _chart(monkeypatch, tz, days) == [
        ("2026-07-01", 100.0), ("2026-12-01", 101.0), ("2027-01-01", 102.0)]


def test_monthly_bars_without_timezone_name(monkeypatch):
    days = [date(2027, 1, 1)]
    assert _chart(monkeypatch, "Europe/Paris", days, {"gmtoffset": 3600})[0][0] == "2027-01-01"
    assert _chart(monkeypatch, "UTC", days, {"exchangeTimezoneName": "Mars/Base"})[0][0] == "2027-01-01"


# ------------------------------------------------------------------ taux de change

def test_fx_over_new_year_uses_last_published_rate(admin_c):
    conn = _conn()
    try:
        for d, r in (("2026-12-30", 1.10), ("2026-12-31", 1.12), ("2027-01-04", 1.15)):
            conn.execute("INSERT OR REPLACE INTO fx_rates (ccy, rate_date, rate, source)"
                         " VALUES ('USD',?,?,'ecb')", (d, r))
        assert fx.lookup(conn, "USD", "2027-01-01")["rate"] == 1.12   # férié : pas de taux
        assert fx.lookup(conn, "USD", "2027-01-03")["rate"] == 1.12
        assert fx.lookup(conn, "USD", "2027-01-04")["rate"] == 1.15
        assert fx.lookup(conn, "USD", "2026-12-31")["rate"] == 1.12   # jamais un taux futur
    finally:
        conn.close()


def test_fx_is_stale():
    r = {"rate": 1.1, "date": "2026-12-31", "source": "ecb"}
    assert not fx.is_stale(r, date(2027, 1, 4))      # long week-end du Nouvel An
    assert fx.is_stale(r, date(2027, 1, 5))
    assert fx.is_stale(None, date(2027, 1, 5))
    assert not fx.is_stale({"rate": 1.2, "date": None, "source": "manual"}, date(2027, 1, 5))


@pytest.mark.parametrize("ecb_ok", [True, False])
def test_quotes_refresh_renews_stale_rate(admin_c, monkeypatch, ecb_ok):
    """Un vieux taux servait indéfiniment au rafraîchissement des cours."""
    name = "yb_fx_ok" if ecb_ok else "yb_fx_ko"
    c = _member(admin_c, name)
    for i in (1, 2):
        _acc(c, f"Or {i}", "metaux", valuation_mode="auto", symbol=f"GBPX{i}", quantity=1)
    conn = _conn()
    conn.execute("DELETE FROM fx_rates WHERE ccy='GBP'")
    conn.execute("INSERT INTO fx_rates (ccy, rate_date, rate, source) VALUES ('GBP','2026-06-01',0.5,'ecb')")
    conn.commit()
    conn.close()
    calls = []

    def daily(_ua):
        calls.append(1)
        if not ecb_ok:
            raise OSError("BCE injoignable")
        return [("GBP", "2026-12-31", 0.8)]
    _freeze(monkeypatch, date(2027, 1, 2), markets)
    monkeypatch.setattr(markets, "fetch_quote", lambda s, k: {"price": 100.0, "currency": "GBP"})
    monkeypatch.setattr(markets, "_yahoo_chart", lambda *a, **k: None)
    monkeypatch.setattr(markets.fx, "fetch_daily", daily)
    st = markets.refresh_prices_for(name)
    assert st["asof"] == "2027-01-02" and len(calls) == 1      # un seul appel pour deux actifs
    assert [x["value"] for x in st["status"]] == ([125.0] * 2 if ecb_ok else [200.0] * 2)


# ------------------------------------------------------------------ échéances du 29 au 31

def test_rule_on_the_31st_keeps_its_day():
    """Ramenée au 28, une échéance du 31 passait pour échue dès le 28."""
    f = lambda today, a, b: _rule_months("2026-08-31", 1, a, b, after=today)  # noqa: E731
    assert f(date(2026, 12, 30), "2026-12", "2027-02") == ["2026-12", "2027-01", "2027-02"]
    assert f(date(2026, 12, 31), "2026-12", "2027-02") == ["2027-01", "2027-02"]
    assert f(date(2027, 2, 27), "2027-02", "2027-03") == ["2027-02", "2027-03"]
    assert f(date(2027, 2, 28), "2027-02", "2027-03") == ["2027-03"]


def test_cashflow_and_calendar_on_new_year_eve(admin_c, monkeypatch):
    c = _member(admin_c, "yb_cash")
    a = _acc(c, "Courant")
    _val(c, a, 1000, "2026-12-29")
    _val(c, a, 50, "2026-03-01")            # ancienne valeur saisie après coup
    _rule(c, a, "Salaire", 2000, "2026-08-31")
    _freeze(monkeypatch, date(2026, 12, 30), analytics, income)
    d = c.get("/api/cashflow?months=3").json()
    assert d["starting_balance"] == 1000
    assert d["labels"] == ["2026-12", "2027-01", "2027-02"] and d["in"] == [2000, 2000, 2000]
    cal = [x["date"] for x in c.get("/api/income-calendar?months=3").json()["calendar"]]
    assert cal == ["2026-12-31", "2027-01-31", "2027-02-28"]
    _freeze(monkeypatch, date(2027, 1, 1), analytics, income)
    d = c.get("/api/cashflow?months=3").json()
    assert d["labels"][0] == "2027-01" and d["in"] == [2000, 2000, 2000]


# ------------------------------------------------------------------ crédits

@pytest.mark.parametrize("start,today,shift", [
    ("2024-03-05", date(2027, 1, 1), -1),     # échéance du 5 janvier à venir
    ("2024-03-05", date(2027, 1, 5), 0),      # passée aujourd'hui
    ("2024-03-01", date(2027, 1, 1), 0),
    ("2024-01-31", date(2027, 2, 27), -1),    # 31 → 28 février
    ("2024-01-31", date(2027, 2, 28), 0),
    ("2026-12-15", date(2026, 12, 20), 0),    # 1re échéance en janvier
    ("2027-03-10", date(2026, 12, 20), 3),    # crédit à venir : 1re échéance en avril
    (None, date(2027, 1, 1), 0),
])
def test_first_due_shift(start, today, shift):
    assert loans.first_due_shift(start, today) == shift


def _loan(c, start="2026-01-20", **kw):
    r = c.post("/api/loans", json={"name": "Prêt", "loan_type": "conso", "principal_initial": 2400,
                                   "principal_remaining": 1200, "rate_annual": 0,
                                   "monthly_payment": 100, "start_date": start, **kw})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def test_loan_year_split_waits_for_the_due_day(admin_c):
    """Le 1er janvier, l'échéance du 20 n'est pas payée : rien en 2027."""
    c = _member(admin_c, "yb_loan")
    lid = _loan(c, insurance_monthly=5)
    conn = _conn()
    try:
        b = loans.paid_breakdown(conn, lid, date(2027, 1, 19))
        assert list(b["years"]) == ["2026"] and b["months_paid"] == 11
        b = loans.paid_breakdown(conn, lid, date(2027, 1, 20))
        assert b["years"]["2027"] == {"capital": 100, "interest": 0, "insurance": 5}
    finally:
        conn.close()


def test_loan_end_is_the_same_on_every_page(admin_c, monkeypatch):
    c = _member(admin_c, "yb_end")
    lid = _loan(c, principal_remaining=300)
    today = date(2027, 1, 2)                 # échéances : 20/01, 20/02, 20/03
    _freeze(monkeypatch, today, loans_routes, loans)
    ln = c.get("/api/loans").json()["loans"][0]
    assert ln["computed"]["end_date"] == "2027-03-01"
    rows = c.get(f"/api/loans/{lid}/schedule").json()["rows"]
    assert [r["month"] for r in rows] == ["2027-01", "2027-02", "2027-03"]
    conn = _conn()
    try:
        h = household_flows(conn, ["yb_end"], today=today)
    finally:
        conn.close()
    assert h["loans_end"][0]["end"] == "2027-03" and h["forecast"]["loans"][:4] == [100, 100, 100, 0]


def test_twelve_month_costs_cover_twelve_months(admin_c, monkeypatch):
    """Une facture annuelle de décembre comptait deux fois chaque décembre."""
    c = _member(admin_c, "yb_tco")
    prop = _acc(c, "Appartement", "immobilier")
    cash = _acc(c, "Courant")
    _loan(c, start="2024-01-31", loan_type="immo", account_id=prop, principal_initial=12000,
          insurance_monthly=10)
    conn = _conn()
    try:
        item = conn.execute(
            "INSERT INTO tco_items (owner, kind, label, account_id) VALUES ('yb_tco','immo','A',?)",
            (prop,)).lastrowid
        for d in ("2025-12-10", "2026-12-10"):
            tx = conn.execute(
                "INSERT INTO transactions (account_id, op_date, kind, amount) VALUES (?,?,'expense',700)",
                (cash, d)).lastrowid
            conn.execute("INSERT INTO tco_imputations (owner, item_id, transaction_id, category)"
                         " VALUES ('yb_tco',?,?,'insurance')", (item, tx))
        conn.commit()
        row = conn.execute("SELECT * FROM tco_items WHERE id=?", (item,)).fetchone()
        for today in (date(2026, 12, 31), date(2027, 1, 1), date(2027, 2, 28), date(2028, 2, 29)):
            _freeze(monkeypatch, today, estate)
            assert estate.credit_paid_12m(conn, prop) == 120, today
        assert estate.item_costs(conn, row, asof=date(2026, 12, 31))["last12_usage"] == 700
        assert estate.item_costs(conn, row, asof=date(2027, 1, 1))["last12_usage"] == 700
    finally:
        conn.close()


# ------------------------------------------------------------------ bilan, rapport, impôt

def test_new_year_day_review_report_and_tax(admin_c, monkeypatch):
    c = _member(admin_c, "yb_year")
    cto = _acc(c, "CTO", "bourse", wrapper="cto", tax_country="fr", fees_pct=1.2)
    _val(c, cto, 10000, "2026-11-30")
    _val(c, cto, 10500, "2026-12-31")
    _val(c, cto, 10600, "2027-01-01")
    _tx(c, cto, "income", 300, "2026-12-31")
    _tx(c, cto, "income", 40, "2027-01-01")
    today = date(2027, 1, 1)
    settings = {"tax_tmi_fr": 0.0, "tax_tmi_lu": 0.0, "tax_married": 0.0, "tax_av_150k": 1.0,
                "tax_substantial": 0.0}
    conn = _conn()
    try:
        dec = monthly_review(conn, ["yb_year"], "2026-12", today=today)
        jan = monthly_review(conn, ["yb_year"], "2027-01", today=today)
        rep26 = build_report(conn, ["yb_year"], 2026, settings, today=today)
        rep27 = build_report(conn, ["yb_year"], 2027, settings, today=today)
        t26 = tf.forecast(conn, ["yb_year"], settings, today=today, year=2026)
        t27 = tf.forecast(conn, ["yb_year"], settings, today=today)
        _freeze(monkeypatch, date(2026, 12, 31), accounts)
        eve = accounts._fees_paid_eur(conn, conn.execute(
            "SELECT * FROM accounts WHERE id=?", (cto,)).fetchone())
    finally:
        conn.close()
    # décembre est complet et finit là où janvier commence
    assert dec["partial"] is False and dec["end"] == "2026-12-31"
    assert (dec["net"]["prev"], dec["net"]["end"]) == (10000, 10500)
    assert jan["partial"] is True and (jan["net"]["prev"], jan["net"]["end"]) == (10500, 10600)
    assert dec["drivers"]["income"] == 300 and jan["drivers"]["income"] == 40
    # rapport annuel : 2026 fermé, 2027 réduit à janvier
    assert rep26["partial"] is False and rep26["months"] == 12 and rep26["review"]["net_end"] == 10500
    assert rep27["partial"] is True and rep27["months"] == 1 and rep27["review"]["net_start"] == 10500
    assert rep26["flows"]["income_total"] == 300 and rep27["flows"]["income_total"] == 40
    # impôt : chaque revenu dans son année civile, 2026 sans projection
    assert t26["projecting"] is False and t27["projecting"] is True and t27["year"] == 2027
    assert t26["totals"]["ytd"]["base"] == 300 and t27["totals"]["ytd"]["base"] == 40
    assert t26["ruleset"]["fr"] == "FR-2026" and t27["ruleset"]["fr"] == "FR-2027"
    # frais cumulés : la valeur du 1er janvier n'existe pas encore le 31 décembre
    assert eve["to_ym"] == "2026-12"
