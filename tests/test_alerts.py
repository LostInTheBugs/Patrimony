"""Alertes — /api/alerts (src/alerts.py).

Un membre dédié par cas. Comptes et valorisations via l'API ; règles,
contrats de location, projets de crowdfunding par INSERT direct. L'envoi
externe est testé avec un faux urlopen (aucun appel réseau).
"""
import datetime as _dt
import json
import os
import tempfile
from datetime import date, timedelta

import pytest

DATA_DIR = tempfile.mkdtemp(prefix="pat-test-alerts-")
os.environ["DATA_DIR"] = DATA_DIR
os.environ["ADMIN_USER"] = "admin"
os.environ["ADMIN_PASSWORD"] = "admin-test-2026"
os.environ["COOKIE_SECURE"] = "0"
os.environ["SEED_DEMO"] = "0"

MEMBER_PWD = "alr-" + "pwd-2026-long"

from fastapi.testclient import TestClient  # noqa: E402
import src.app as app  # noqa: E402
from src import alerts, config  # noqa: E402
from src.db import db  # noqa: E402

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


def _acc(c, name, cls="comptes", **kw):
    r = c.post("/api/accounts", json={"name": name, "asset_class": cls, **kw})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def _val(c, acc, value, d):
    r = c.post(f"/api/accounts/{acc}/valuation", json={"value": value, "val_date": d.isoformat()})
    assert r.status_code == 200, r.text


def _sql(q, args=()):
    conn = db()
    try:
        conn.execute(q, args)
        conn.commit()
    finally:
        conn.close()


def _get(c, q=""):
    r = c.get("/api/alerts" + q)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["errors"] == [], d["errors"]
    return d


def _item(d, code):
    return next(x for x in d["items"] if x["code"] == code)


def _put_prefs(c, **kw):
    r = c.get("/api/alerts/prefs")
    assert r.status_code == 200, r.text
    p = {k: v for k, v in r.json().items() if k in alerts.DEFAULT_PREFS}
    r = c.put("/api/alerts/prefs", json={**p, **kw})
    assert r.status_code == 200, r.text
    return r.json()


def test_empty_member_and_default_prefs(admin_c):
    c = _new_member(admin_c, "alr01")
    d = _get(c)
    assert d["total"] == 0 and d["new"] == 0 and d["items"] == []
    p = d["prefs"]
    assert p["anomalies"] == "medium" and p["due"] is True and p["due_days"] == 14
    assert p["allocation"] is True and p["webhook_url"] == "" and p["external"] is True


def test_anomalies_filtered_by_severity_and_new_flag(admin_c):
    c = _new_member(admin_c, "alr02")
    never = _acc(c, "Jamais valorisé")                     # no_valuation : high
    od = _acc(c, "Courant à découvert")
    _val(c, od, -50.0, TODAY - timedelta(days=1))          # overdraft : low
    d = _get(c)
    codes = {x["code"] for x in d["items"]}
    assert "no_valuation" in codes and "overdraft" not in codes   # défaut : medium et plus
    it = _item(d, "no_valuation")
    assert it["kind"] == "anomaly" and it["account_id"] == never and it["new"] is True
    assert d["new"] == d["total"] >= 1
    # lu → plus rien de nouveau ; la même alerte garde sa première apparition
    r = c.post("/api/alerts/read")
    assert r.status_code == 200
    d2 = _get(c)
    assert d2["new"] == 0 and _item(d2, "no_valuation")["first_seen"] == it["first_seen"]
    b = _get(c, "?brief=1")
    assert b["items"] == [] and b["total"] == d2["total"] and "prefs" not in b
    # toutes gravités : le découvert apparaît, et il est nouveau
    _put_prefs(c, anomalies="low")
    d3 = _get(c)
    ov = _item(d3, "overdraft")
    assert ov["new"] is True and d3["new"] == 1
    _put_prefs(c, anomalies="off", due=False, allocation=False)
    assert _get(c)["total"] == 0


def test_deadlines(admin_c):
    c = _new_member(admin_c, "alr03")
    cur = _acc(c, "Courant")
    _val(c, cur, 3000.0, TODAY - timedelta(days=1))
    # règle annuelle dans 5 jours : échéance ; règle mensuelle : routinière
    _sql("INSERT INTO income_rules (account_id, label, amount, freq, next_date, kind)"
         " VALUES (?,?,?,?,?,?)", (cur, "Taxe foncière", 1200, "yearly",
                                   (TODAY + timedelta(days=5)).isoformat(), "expense"))
    _sql("INSERT INTO income_rules (account_id, label, amount, freq, next_date, kind)"
         " VALUES (?,?,?,?,?,?)", (cur, "Loyer", 900, "monthly",
                                   (TODAY + timedelta(days=3)).isoformat(), "expense"))
    # règle annuelle dont next_date n'a pas été avancé (il y a un an) :
    # prochaine occurrence dans 2 jours
    in2 = TODAY + timedelta(days=2)
    start = in2 if (in2.month, in2.day) == (2, 29) else in2.replace(year=in2.year - 1)
    _sql("INSERT INTO income_rules (account_id, label, amount, freq, next_date, kind)"
         " VALUES (?,?,?,?,?,?)", (cur, "Assurance", 400, "yearly", start.isoformat(), "expense"))
    flat = _acc(c, "Appartement", "immobilier")
    _val(c, flat, 200000.0, TODAY - timedelta(days=1))
    _sql("INSERT INTO loc_contracts (owner, account_id, tenant, rent_monthly, start_date, end_date)"
         " VALUES (?,?,?,?,?,?)", ("alr03", flat, "M. Martin", 850,
                                   (TODAY - timedelta(days=900)).isoformat(),
                                   (TODAY + timedelta(days=60)).isoformat()))
    now = _dt.datetime.now().isoformat()
    _sql("INSERT INTO cf_projects (owner, platform, name, invested, rate, start_date,"
         " expected_end_date, status, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
         ("alr03", "bricks", "Résidence Lyon", 1000, 10,
          (TODAY - timedelta(days=700)).isoformat(), (TODAY + timedelta(days=10)).isoformat(),
          "en_cours", now, now))
    _sql("INSERT INTO cf_projects (owner, platform, name, invested, rate, start_date,"
         " expected_end_date, status, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
         ("alr03", "bricks", "Hôtel Nice", 2000, 9,
          (TODAY - timedelta(days=900)).isoformat(), (TODAY - timedelta(days=200)).isoformat(),
          "en_cours", now, now))
    r = c.post("/api/goals", json={"name": "Apport", "target_amount": 500000,
                                   "target_date": (TODAY + timedelta(days=40)).isoformat()})
    assert r.status_code == 200, r.text
    d = _get(c)
    due = [x for x in d["items"] if x["kind"] == "due"]
    by = {}
    for x in due:
        by.setdefault(x["code"], []).append(x)
    labels = {x["params"]["label"] for x in by["due_rule"]}
    assert labels == {"Taxe foncière", "Assurance"}            # pas le loyer mensuel
    tf = next(x for x in by["due_rule"] if x["params"]["label"] == "Taxe foncière")
    assert tf["params"]["days"] == 5 and tf["amount"] == 1200 and tf["page"] == "rev"
    ass = next(x for x in by["due_rule"] if x["params"]["label"] == "Assurance")
    assert ass["params"]["days"] == 2 and ass["severity"] == "medium"
    assert by["due_lease"][0]["params"]["tenant"] == "M. Martin"   # 60 j < 90 j
    assert by["due_cf"][0]["account"] == "Résidence Lyon"
    late = by["cf_late"][0]
    assert late["account"] == "Hôtel Nice" and late["severity"] == "high"
    assert late["params"]["days"] == 200
    g = by["goal_due"][0]
    assert g["severity"] == "medium" and g["params"]["behind"] is True
    # horizon 3 jours : la taxe foncière (5 j) et le crowdfunding (10 j) sortent
    _put_prefs(c, due_days=3)
    codes = [x["params"].get("label") for x in _get(c)["items"] if x["code"] == "due_rule"]
    assert codes == ["Assurance"]
    assert not [x for x in _get(c)["items"] if x["code"] == "due_cf"]


def test_allocation_drift_and_dismiss(admin_c):
    c = _new_member(admin_c, "alr04")
    cur = _acc(c, "Courant")
    _val(c, cur, 9000.0, TODAY - timedelta(days=1))
    pea = _acc(c, "PEA", "bourse", cost_basis=1000)
    _val(c, pea, 1000.0, TODAY - timedelta(days=1))
    r = c.put("/api/allocation", json={"targets": {"comptes": 50, "bourse": 50}, "band": 5})
    assert r.status_code == 200, r.text
    _put_prefs(c, anomalies="off")
    d = _get(c)
    al = [x for x in d["items"] if x["kind"] == "allocation"]
    assert {x["params"]["dir"] for x in al} == {"over", "under"}
    assert d["kinds"]["allocation"] == 2
    key = al[0]["key"]
    r = c.post("/api/alerts/dismiss", json={"key": key, "dismissed": True})
    assert r.status_code == 200, r.text
    assert key not in {x["key"] for x in _get(c)["items"]}
    # partagé avec le tableau des anomalies
    ano = c.get("/api/anomalies?ignored=1").json()
    assert next(x for x in ano["items"] if x["key"] == key)["ignored"] is True
    r = c.post("/api/alerts/dismiss", json={"key": key, "dismissed": False})
    assert key in {x["key"] for x in _get(c)["items"]}
    assert c.post("/api/alerts/dismiss", json={"key": "nokey"}).status_code == 400
    _put_prefs(c, allocation=False)
    assert _get(c)["kinds"]["allocation"] == 0


def test_prefs_validation_and_export(admin_c):
    c = _new_member(admin_c, "alr05")
    bad = [{"anomalies": "x"}, {"due_days": 5}, {"webhook_url": "ftp://x"},
           {"webhook_url": "https://a b"}, {"webhook_format": "smtp"}]
    for b in bad:
        assert c.put("/api/alerts/prefs", json=b).status_code == 400, b
    p = _put_prefs(c, webhook_url="https://ntfy.example/topic", webhook_format="json",
                   family=True, lang="en")
    assert p["webhook_url"] == "https://ntfy.example/topic" and p["family"] is False  # pas admin
    ex = c.get("/api/export").json()
    assert ex["alert_prefs"]["webhook_format"] == "json"
    _put_prefs(c, webhook_url="")
    r = c.post("/api/import", json=ex)
    assert r.status_code == 200, r.text
    assert c.get("/api/alerts/prefs").json()["webhook_url"] == "https://ntfy.example/topic"


class _Resp:
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_webhook_tick_sends_new_alerts_once(admin_c, monkeypatch):
    c = _new_member(admin_c, "alr06")
    _acc(c, "Jamais valorisé")
    sent = []

    def fake_urlopen(req, timeout=None):
        sent.append(req)
        return _Resp()

    monkeypatch.setattr(alerts.urllib.request, "urlopen", fake_urlopen)
    _put_prefs(c, webhook_url="https://ntfy.example/patrimony", webhook_format="ntfy")
    now = _dt.datetime.now(_dt.timezone.utc)
    notified = alerts.tick(str(config.DB_PATH), now=now)
    assert "alr06" in notified
    mine = [r for r in sent if r.full_url == "https://ntfy.example/patrimony"]
    assert len(mine) == 1
    body = mine[0].data.decode("utf-8")
    assert "Compte jamais valorisé" in body and "Jamais valorisé" in body
    assert mine[0].get_header("Title") == "Patrimony : 1 nouvelle(s) alerte(s)"
    assert alerts._header("Écart").startswith("=?UTF-8?B?")
    assert mine[0].get_header("Priority") == "4"
    # passage suivant dans l'heure : rien ; une heure plus tard sans nouveauté : rien
    assert "alr06" not in alerts.tick(str(config.DB_PATH), now=now + _dt.timedelta(minutes=5))
    assert "alr06" not in alerts.tick(str(config.DB_PATH), now=now + _dt.timedelta(hours=2))
    # une nouvelle alerte : envoyée seule
    _acc(c, "Autre compte vide")
    assert "alr06" in alerts.tick(str(config.DB_PATH), now=now + _dt.timedelta(hours=4))
    last = [r for r in sent if r.full_url == "https://ntfy.example/patrimony"][-1]
    txt = last.data.decode("utf-8")
    assert "Autre compte vide" in txt and "Jamais valorisé" not in txt


def test_webhook_formats_and_test_endpoint(admin_c, monkeypatch):
    c = _new_member(admin_c, "alr07")
    items = [{"key": "k:1", "kind": "due", "code": "due_rule", "severity": "medium",
              "account": "Courant", "date": "2026-12-30", "amount": 1200.0,
              "params": {"label": "Taxe foncière"}}]
    p = dict(alerts.DEFAULT_PREFS, webhook_url="https://example.invalid/hook")
    title, body, sev = alerts.format_message(items, p)
    assert "1" in title and "Taxe foncière" in body and "1 200 €" in body and sev == "medium"
    j = json.loads(alerts.build_request({**p, "webhook_format": "json"}, title, body, sev,
                                        items).data)
    assert j["priority"] == 5 and j["alerts"][0]["code"] == "due_rule"
    dc = json.loads(alerts.build_request({**p, "webhook_format": "discord"}, title, body,
                                         sev).data)
    assert dc["content"].startswith("**")
    calls = []
    monkeypatch.setattr(alerts.urllib.request, "urlopen",
                        lambda req, timeout=None: calls.append(req) or _Resp())
    r = c.post("/api/alerts/test", json={"webhook_url": "https://example.invalid/hook",
                                         "webhook_format": "discord"})
    assert r.status_code == 200, r.text
    assert calls and calls[0].full_url == "https://example.invalid/hook"
    assert c.post("/api/alerts/test", json={"webhook_url": ""}).status_code == 400

    def boom(req, timeout=None):
        raise alerts.urllib.error.URLError("refused")

    monkeypatch.setattr(alerts.urllib.request, "urlopen", boom)
    r = c.post("/api/alerts/test", json={"webhook_url": "https://example.invalid/hook"})
    assert r.status_code == 400 and "refused" in r.json()["detail"]


def test_family_pref_for_admin(admin_c):
    c = _new_member(admin_c, "alr08")
    _acc(c, "Compte du membre")
    p = _put_prefs(admin_c, family=True)
    assert p["family"] is True
    d = _get(admin_c)
    assert any(x["owner"] == "alr08" for x in d["items"])
    _put_prefs(admin_c, family=False)
    assert not any(x["owner"] == "alr08" for x in _get(admin_c)["items"])


def test_cf_late_then_dated_project_does_not_break_source(admin_c):
    """2026.12.041 : un projet en retard suivi d'un projet daté en cours
    interrompait le contrôle crowdfunding (les suivants étaient perdus)."""
    c = _new_member(admin_c, "alr_cfo")
    now = _dt.datetime.now().isoformat()
    for name, due, st in (("Retard 1", TODAY + timedelta(days=200), "retard"),
                          ("Bientôt", TODAY + timedelta(days=5), "en_cours"),
                          ("Retard 2", None, "retard")):
        _sql("INSERT INTO cf_projects (owner, platform, name, invested, rate, duration_months,"
             " start_date, expected_end_date, status, created_at, updated_at)"
             " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
             ("alr_cfo", "bricks", name, 100, 10, 12, (TODAY - timedelta(days=500)).isoformat(),
              due and due.isoformat(), st, now, now))
    d = _get(c)
    assert d["errors"] == []
    assert {x["account"] for x in d["items"] if x["code"] == "cf_late"} == {"Retard 1", "Retard 2"}
    assert [x["account"] for x in d["items"] if x["code"] == "due_cf"] == ["Bientôt"]


def test_cf_late_status_measured_from_initial_due_date(admin_c):
    """2026.12.038 : statut « retard » de la plateforme avec échéance reportée
    dans le futur → retard compté depuis l'échéance initiale (début + durée),
    plus jamais « en retard de 0 jours »."""
    c = _new_member(admin_c, "alr_cfl")
    now = _dt.datetime.now().isoformat()
    q = ("INSERT INTO cf_projects (owner, platform, name, invested, rate, duration_months,"
         " start_date, expected_end_date, status, created_at, updated_at)"
         " VALUES (?,?,?,?,?,?,?,?,?,?,?)")
    start = TODAY - timedelta(days=1000)
    _sql(q, ("alr_cfl", "lapremierebrique", "Reporté", 1000, 10, 24, start.isoformat(),
             (TODAY + timedelta(days=200)).isoformat(), "retard", now, now))
    # statut retard sans durée connue : retard non chiffré
    _sql(q, ("alr_cfl", "lapremierebrique", "Sans durée", 1000, 10, 0,
             (TODAY - timedelta(days=100)).isoformat(),
             (TODAY + timedelta(days=90)).isoformat(), "retard", now, now))
    d = _get(c)
    late = {x["account"]: x for x in d["items"] if x["code"] == "cf_late"}
    from src.crowdfund import add_months
    exp_days = (TODAY - add_months(start, 24)).days
    assert late["Reporté"]["params"]["days"] == exp_days
    assert late["Reporté"]["severity"] == "high"              # > 180 jours
    assert late["Reporté"]["date"] == (TODAY + timedelta(days=200)).isoformat()
    assert late["Sans durée"]["params"]["days"] is None
