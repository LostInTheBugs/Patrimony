"""2026.12.017 — automatisation configurable (Paramètres → Automatisation) :
calendrier (is_due/next_run), boucle (tick), API /api/automation, et mise à
jour de la valorisation auto du jour lors de passages multiples."""
import os
import tempfile
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

_tmp = tempfile.mkdtemp(prefix="patrimony-auto-")
os.environ["DATA_DIR"] = _tmp
os.environ["ADMIN_USER"] = "admin"
os.environ["ADMIN_PASSWORD"] = "admin-test-2026"
os.environ["COOKIE_SECURE"] = "0"
os.environ["SEED_DEMO"] = "0"

import pytest
from fastapi.testclient import TestClient

import src.app as app
from src import automation, config
from src.db import db_main
import src.routes.markets as markets

TZ = ZoneInfo("Europe/Paris")
PWD = "member-pass-2026"


def T(y, mo, d, h, mi=0):
    return datetime(y, mo, d, h, mi, tzinfo=TZ)


def _login(c, user="admin", pwd="admin-test-2026"):
    r = c.post("/api/auth/login", json={"username": user, "password": pwd})
    assert r.status_code == 200, r.text


@pytest.fixture(scope="module")
def admin_c():
    c = TestClient(app.app)
    _login(c)
    yield c


def _new_member(admin_c, name):
    r = admin_c.post("/api/family", json={"username": name, "password": PWD, "mode": "standard"})
    assert r.status_code == 200, r.text
    c = TestClient(app.app)
    _login(c, name, PWD)
    return c


# ------------------------------------------------------------------ calendrier

def test_never_run_is_due():
    assert automation.is_due(T(2026, 12, 15, 3), None, 24, 6)
    assert automation.is_due(T(2026, 12, 15, 3), None, 1, 6)


def test_hourly_interval():
    last = T(2026, 12, 15, 10).timestamp()
    assert not automation.is_due(T(2026, 12, 15, 10, 30), last, 1, 0)
    assert automation.is_due(T(2026, 12, 15, 11, 0), last, 1, 0)
    assert not automation.is_due(T(2026, 12, 15, 15), last, 6, 0)
    assert automation.is_due(T(2026, 12, 15, 16), last, 6, 0)
    nxt = automation.next_run(T(2026, 12, 15, 12), last, 6, 0)
    assert nxt == T(2026, 12, 15, 16)


def test_daily_at_hour():
    last = T(2026, 12, 14, 6, 2).timestamp()
    assert not automation.is_due(T(2026, 12, 15, 5, 59), last, 24, 6)
    assert automation.is_due(T(2026, 12, 15, 6, 0), last, 24, 6)
    assert automation.next_run(T(2026, 12, 14, 12), last, 24, 6) == T(2026, 12, 15, 6)


def test_daily_late_catchup_does_not_shift_schedule():
    # rattrapage à 23:00 (serveur éteint à 06:00) → le lendemain à 06:00 quand même
    last = T(2026, 12, 14, 23).timestamp()
    assert not automation.is_due(T(2026, 12, 15, 5), last, 24, 6)
    assert automation.is_due(T(2026, 12, 15, 6, 5), last, 24, 6)


def test_daily_missed_slot_catches_up():
    last = T(2026, 12, 13, 6).timestamp()
    assert automation.is_due(T(2026, 12, 15, 4), last, 24, 6)  # créneau du 14 manqué


def test_weekly():
    last = T(2026, 12, 7, 6).timestamp()
    assert not automation.is_due(T(2026, 12, 13, 6, 5), last, 168, 6)
    assert automation.is_due(T(2026, 12, 14, 6, 5), last, 168, 6)
    assert automation.next_run(T(2026, 12, 9, 12), last, 168, 6) == T(2026, 12, 14, 6)


def test_validate():
    assert automation.validate({"cw": {"on": 1, "every": 6}}) is None
    assert automation.validate({"quotes": {"at": 18}}) is None
    assert automation.validate({"cw": {"every": 5}})
    assert automation.validate({"cw": {"at": 24}})
    assert automation.validate({"cw": {"at": True}})
    assert automation.validate({"cw": {"on": 2}})
    assert automation.validate({"cf": {"on": 1}})


# ------------------------------------------------------------------ API

def test_api_requires_auth():
    c = TestClient(app.app)
    assert c.get("/api/automation").status_code == 401
    assert c.put("/api/automation", json={}).status_code == 401


def test_api_defaults_and_save(admin_c):
    m = _new_member(admin_c, "auto-api")
    d = m.get("/api/automation").json()
    assert d["sources"]["cw"]["every"] == 24 and d["sources"]["cw"]["at"] == 6
    assert d["sources"]["quotes"]["on"] is True
    assert d["sources"]["quotes"]["has_items"] is False
    r = m.put("/api/automation", json={"sources": {"quotes": {"on": 0, "every": 3}}})
    assert r.status_code == 200, r.text
    q = r.json()["sources"]["quotes"]
    assert q["on"] is False and q["every"] == 3
    assert m.get("/api/automation").json()["sources"]["quotes"]["every"] == 3
    assert m.put("/api/automation", json={"quotes": {"every": 4}}).status_code == 400
    assert m.put("/api/automation", json=[1]).status_code == 400
    # isolation : les réglages d'un membre ne touchent pas l'admin
    assert admin_c.get("/api/automation").json()["sources"]["quotes"]["every"] == 24


# ------------------------------------------------------------------ boucle

def test_tick_runs_due_sources_and_respects_toggle(admin_c, monkeypatch):
    m = _new_member(admin_c, "auto-tick")
    r = m.post("/api/accounts", json={"name": "PEA auto", "asset_class": "bourse",
                                      "valuation_mode": "auto", "currency": "EUR"})
    assert r.status_code == 200, r.text
    ran = []
    monkeypatch.setattr(automation, "_run", lambda db, src, owner: ran.append((src, owner)))
    now = T(2026, 12, 15, 19)
    done = automation.tick(str(config.DB_PATH), now=now, sources=("quotes",))
    assert ("quotes", "auto-tick") in done and ("quotes", "auto-tick") in ran
    # passage enregistré → plus dû une heure plus tard (quotidien 18:00)
    ran.clear()
    automation.tick(str(config.DB_PATH), now=now + timedelta(hours=1), sources=("quotes",))
    assert ("quotes", "auto-tick") not in ran
    st = m.get("/api/automation").json()["sources"]["quotes"]
    assert st["has_items"] and st["last_run"]
    # désactivé → jamais lancé
    m.put("/api/automation", json={"quotes": {"on": 0}})
    automation.tick(str(config.DB_PATH), now=now + timedelta(days=2), sources=("quotes",))
    assert ("quotes", "auto-tick") not in ran


def test_tick_survives_failing_source(admin_c, monkeypatch):
    m = _new_member(admin_c, "auto-fail")
    m.post("/api/accounts", json={"name": "PEA ko", "asset_class": "bourse",
                                  "valuation_mode": "auto", "currency": "EUR"})
    def boom(db, src, owner):
        raise RuntimeError("réseau")
    monkeypatch.setattr(automation, "_run", boom)
    done = automation.tick(str(config.DB_PATH), now=T(2026, 12, 16, 19), sources=("quotes",))
    assert ("quotes", "auto-fail") in done


# ------------------------------------------------------------------ valorisation du jour

def test_same_day_auto_valuation_follows_latest_quote(admin_c, monkeypatch):
    m = _new_member(admin_c, "auto-sameday")
    aid = m.post("/api/accounts", json={"name": "PEA jour", "asset_class": "bourse",
                                        "valuation_mode": "auto", "currency": "EUR"}).json()["id"]
    m.post(f"/api/accounts/{aid}/positions", json={"symbol": "SYMA", "quantity": 10, "pru": 5})
    monkeypatch.setattr(markets, "_yahoo_chart", lambda *a, **k: None)
    monkeypatch.setattr(markets, "fetch_quote", lambda s, c: {"price": 10.0, "currency": "EUR"})
    markets.refresh_prices_for("auto-sameday")
    monkeypatch.setattr(markets, "fetch_quote", lambda s, c: {"price": 12.0, "currency": "EUR"})
    markets.refresh_prices_for("auto-sameday")
    today = date.today().isoformat()
    conn = db_main()
    try:
        rows = conn.execute("SELECT value, source FROM valuations WHERE account_id=? AND val_date=?",
                            (aid, today)).fetchall()
        assert len(rows) == 1 and rows[0]["value"] == pytest.approx(120.0)
        # une valeur manuelle du jour n'est jamais écrasée
        conn.execute("UPDATE valuations SET source='manual', value=99 WHERE account_id=? AND val_date=?",
                     (aid, today))
        conn.commit()
    finally:
        conn.close()
    markets.refresh_prices_for("auto-sameday")
    conn = db_main()
    try:
        v = conn.execute("SELECT value FROM valuations WHERE account_id=? AND val_date=?",
                         (aid, today)).fetchone()["value"]
    finally:
        conn.close()
    assert v == 99


# ------------------------------------------------------------------ horaires de marché (2026.12.018)

def test_market_close_weekdays():
    # mardi 15/12/2026 : clôture 17:45
    last = T(2026, 12, 14, 17, 46).timestamp()
    assert not automation.is_due_market(T(2026, 12, 15, 17, 40), last, 2)
    assert automation.is_due_market(T(2026, 12, 15, 17, 45), last, 2)
    assert automation.next_run_market(T(2026, 12, 15, 12), last, 2) == T(2026, 12, 15, 17, 45)


def test_market_open_and_both():
    last = T(2026, 12, 15, 9, 16).timestamp()
    assert not automation.is_due_market(T(2026, 12, 15, 12), last, 1)
    assert automation.is_due_market(T(2026, 12, 15, 17, 50), last, 3)
    assert not automation.is_due_market(T(2026, 12, 15, 17, 50), last, 1)
    assert automation.next_run_market(T(2026, 12, 15, 12), last, 3) == T(2026, 12, 15, 17, 45)
    assert automation.next_run_market(T(2026, 12, 15, 12), last, 1) == T(2026, 12, 16, 9, 15)


def test_market_skips_weekend():
    last = T(2026, 12, 18, 17, 46).timestamp()  # vendredi après clôture
    assert not automation.is_due_market(T(2026, 12, 19, 18), last, 2)  # samedi
    assert not automation.is_due_market(T(2026, 12, 20, 18), last, 2)  # dimanche
    assert automation.next_run_market(T(2026, 12, 19, 12), last, 3) == T(2026, 12, 21, 9, 15)
    # passage manqué vendredi → rattrapé le week-end
    assert automation.is_due_market(T(2026, 12, 19, 12), T(2026, 12, 18, 10).timestamp(), 2)


def test_market_api_and_defaults(admin_c):
    m = _new_member(admin_c, "auto-market")
    q = m.get("/api/automation").json()["sources"]["quotes"]
    assert q["market"] == 2  # défaut : à la clôture
    assert "market" not in m.get("/api/automation").json()["sources"]["cw"]
    r = m.put("/api/automation", json={"quotes": {"market": 3}})
    assert r.status_code == 200 and r.json()["sources"]["quotes"]["market"] == 3
    assert m.put("/api/automation", json={"quotes": {"market": 4}}).status_code == 400
    assert m.put("/api/automation", json={"cw": {"market": 1}}).status_code == 400
    # un choix de fréquence fait en 2026.12.017 est conservé (mode intervalle)
    m2 = _new_member(admin_c, "auto-market-legacy")
    m2.put("/api/automation", json={"quotes": {"every": 6}})
    assert m2.get("/api/automation").json()["sources"]["quotes"]["market"] == 0
