"""BM2 — route /api/review (SPEC-bilan.md §3) : 8 cas + variation inexpliquée (9-14).

Dates relatives au mois précédent (M-1) pour éviter le mois partiel courant ;
un membre dédié par cas (_new_member) pour isoler les données. Modèle
d'en-tête : tests/test_evolution.py.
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


def _prev_month(d, k=1):
    """k-ième mois civil précédant d (1er du mois)."""
    y, m = d.year, d.month
    for _ in range(k):
        y, m = (y - 1, 12) if m == 1 else (y, m - 1)
    return date(y, m, 1)


def _add_month(d):
    y, m = d.year, d.month
    return date(y + m // 12, m % 12 + 1, 1)


def _month_end(d):
    """Dernier jour du mois de d."""
    return _add_month(d) - timedelta(days=1)


TODAY = date.today()
M1 = _prev_month(TODAY)          # 1er du mois M-1 (mois analysé)
M1_END = _month_end(M1)          # fin M-1
M2 = _prev_month(TODAY, 2)
M2_END = _month_end(M2)          # fin M-2 (mois précédent)
M13 = _prev_month(TODAY, 13)
M13_END = _month_end(M13)        # fin M-13 = year_ago de M-1
YM1 = M1.strftime("%Y-%m")
NEXT_MONTH = _add_month(date(TODAY.year, TODAY.month, 1)).strftime("%Y-%m")


def _review(c, ym=YM1):
    r = c.get("/api/review", params={"ym": ym})
    assert r.status_code == 200, r.text
    return r.json()


def _invariant(j):
    """somme(drivers) == net.end − net.prev (fx_missing exclus des deux côtés)."""
    assert abs(sum(j["drivers"].values())
               - (j["net"]["end"] - j["net"]["prev"])) < 0.011


def test_1_eur_deposit_market(admin_c):
    """Cas 1 — EUR : valo 1000 fin M-2, dépôt 200 + valo 1250 en M-1."""
    c = _new_member(admin_c, "rev1")
    acc = _acc(c, "Liveb1", asset_class="bourse")
    _val(c, acc, 1000, M2_END)
    _tx(c, acc, "deposit", 200, M1 + timedelta(days=5))
    _val(c, acc, 1250, M1_END)
    j = _review(c)
    assert j["ym"] == YM1 and j["partial"] is False
    assert j["drivers"]["deposits"] == pytest.approx(200)
    assert j["drivers"]["market"] == pytest.approx(50)
    assert j["net"]["prev"] == pytest.approx(1000)
    assert j["net"]["end"] == pytest.approx(1250)
    assert j["net"]["delta_m"] == pytest.approx(250)
    _invariant(j)


def test_2_withdrawal_expense(admin_c):
    """Cas 2 — retrait 100 et dépense 30 → drivers signés négatifs."""
    c = _new_member(admin_c, "rev2")
    acc = _acc(c, "Liveb2")
    _val(c, acc, 1000, M2_END)
    _tx(c, acc, "withdrawal", 100, M1 + timedelta(days=3))
    _tx(c, acc, "expense", 30, M1 + timedelta(days=4))
    _val(c, acc, 870, M1_END)
    j = _review(c)
    assert j["drivers"]["withdrawals"] == pytest.approx(-100)
    assert j["drivers"]["expenses"] == pytest.approx(-30)
    assert j["drivers"]["market"] == pytest.approx(0)
    assert j["net"]["delta_m"] == pytest.approx(-130)
    _invariant(j)


def test_3_income_not_market(admin_c):
    """Cas 3 — revenu 20 → income 20, n'entre pas dans market."""
    c = _new_member(admin_c, "rev3")
    acc = _acc(c, "Liveb3")
    _val(c, acc, 1000, M2_END)
    _tx(c, acc, "income", 20, M1 + timedelta(days=10))
    _val(c, acc, 1020, M1_END)
    j = _review(c)
    assert j["drivers"]["income"] == pytest.approx(20)
    assert j["drivers"]["market"] == pytest.approx(0)
    assert j["net"]["delta_m"] == pytest.approx(20)
    _invariant(j)


def test_4_usd_fx_effect(admin_c):
    """Cas 4 — USD, taux BCE différents fin M-2 / fin M-1, valo native
    constante → fx ≠ 0, market ≈ 0.

    Devise de test ISO « XTS » refusée par POST /api/accounts : absente de
    FX_SUPPORTED (src/fx.py : EUR/USD/CHF/GBP/JPY/CAD/AUD) — USD conservé,
    taux insérés directement dans fx_rates.
    """
    c = _new_member(admin_c, "rev4")
    acc = _acc(c, "USD4", currency="USD")
    _val(c, acc, 1000, M2_END)
    _val(c, acc, 1000, M1_END)
    conn = db()
    conn.execute("INSERT OR REPLACE INTO fx_rates (ccy, rate_date, rate)"
                 " VALUES ('USD', ?, 1.0)", (M2_END.isoformat(),))
    conn.execute("INSERT OR REPLACE INTO fx_rates (ccy, rate_date, rate)"
                 " VALUES ('USD', ?, 1.1)", (M1_END.isoformat(),))
    conn.commit()
    j = _review(c)
    assert j["fx_missing"] == []
    assert j["drivers"]["fx"] == pytest.approx(1000 / 1.1 - 1000, abs=0.05)
    assert abs(j["drivers"]["market"]) < 0.01
    assert j["net"]["delta_m"] == pytest.approx(1000 / 1.1 - 1000, abs=0.05)
    _invariant(j)


def test_5_loan_amortization(admin_c):
    """Cas 5 — prêt amortissable (start 2021-03) → drivers.debt > 0,
    net = actifs − restant dû."""
    c = _new_member(admin_c, "rev5")
    acc = _acc(c, "Actif5")
    _val(c, acc, 50000, M1_END)
    r = c.post("/api/loans", json={
        "name": "Prêt conso5", "loan_type": "conso", "lender": "Banque",
        "currency": "EUR", "principal_initial": 92000,
        "principal_remaining": 92000, "rate_annual": 2.8,
        "monthly_payment": 520, "start_date": "2021-03-01",
        "account_id": None})
    assert r.status_code == 200, r.text
    j = _review(c)
    assert j["drivers"]["debt"] > 0
    assert j["debts"]["end"] > 0
    assert j["net"]["end"] == pytest.approx(j["assets"]["end"] - j["debts"]["end"])
    assert len(j["loans"]) == 1 and j["loans"][0]["rest1"] > 0
    _invariant(j)


def test_6_txs_month_scope(admin_c):
    """Cas 6 — txs contient l'opération du mois (id, kind), pas celle
    du mois d'avant."""
    c = _new_member(admin_c, "rev6")
    acc = _acc(c, "Liveb6")
    _val(c, acc, 1000, M2_END)
    dep_id = _tx(c, acc, "deposit", 50, M2 + timedelta(days=2))
    wd_id = _tx(c, acc, "withdrawal", 30, M1 + timedelta(days=6))
    _val(c, acc, 1020, M1_END)
    j = _review(c)
    assert len(j["accounts"]) == 1
    txs = j["accounts"][0]["txs"]
    assert all(("id" in t) and ("kind" in t) for t in txs)
    ids = [t["id"] for t in txs]
    assert wd_id in ids, "l'opération du mois doit être listée"
    assert dep_id not in ids, "l'opération du mois d'avant ne doit pas l'être"
    assert next(t for t in txs if t["id"] == wd_id)["kind"] == "withdrawal"


def test_7_invalid_ym_and_isolation(admin_c):
    """Cas 7 — ym invalide / hors périmètre / futur → 400 ; membre A ne voit
    pas les comptes du membre B."""
    for bad in ("2026-13", "abc", "202601", "1999-12", NEXT_MONTH):
        r = admin_c.get("/api/review", params={"ym": bad})
        assert r.status_code == 400, (bad, r.text)
        assert r.json().get("detail")
    ca = _new_member(admin_c, "rev7a")
    cb = _new_member(admin_c, "rev7b")
    acc = _acc(ca, "Prive7a")
    _val(ca, acc, 5000, M1_END)
    jb = _review(cb)
    assert jb["accounts"] == []
    assert jb["net"]["end"] == 0.0 and jb["net"]["prev"] == 0.0
    ja = _review(ca)
    assert ja["net"]["end"] == pytest.approx(5000)


def test_8_year_ago(admin_c):
    """Cas 8 — year_ago : valeur fin M-13 utilisée pour delta_y."""
    c = _new_member(admin_c, "rev8")
    acc = _acc(c, "Liveb8")
    _val(c, acc, 900, M13_END)
    _val(c, acc, 1000, M2_END)
    _val(c, acc, 1000, M1_END)
    j = _review(c)
    assert j["year_ago_ym"] == M13.strftime("%Y-%m")
    assert j["net"]["year_ago"] == pytest.approx(900)
    assert j["net"]["delta_y"] == pytest.approx(100)
    assert j["net"]["delta_m"] == pytest.approx(0)
    _invariant(j)

# --- variation inexpliquée (cas 9-14) -------------------------------------

def test_9_non_market_residual_unexplained(admin_c):
    """Cas 9 — compte courant +800 sans opération saisie : le résidu sort de
    l'effet marché et devient « inexpliqué » (raison non_market)."""
    c = _new_member(admin_c, "rev9")
    acc = _acc(c, "Courant9")
    _val(c, acc, 1000, M2_END)
    _val(c, acc, 1800, M1_END)
    j = _review(c)
    assert j["drivers"]["market"] == pytest.approx(0)
    assert j["drivers"]["unexplained"] == pytest.approx(800)
    u = j["unexplained"]
    assert u["amount"] == pytest.approx(800)
    assert u["share_pct"] == pytest.approx(100)
    assert [(a["id"], a["reason"]) for a in u["accounts"]] == [(acc, "non_market")]
    assert j["accounts"][0]["reason"] == "non_market"
    _invariant(j)


def test_10_savings_interest_tolerated(admin_c):
    """Cas 10 — livret +25 sur 10 000 (intérêts, < 3 %) : reste en effet
    marché, rien d'inexpliqué."""
    c = _new_member(admin_c, "rev10")
    acc = _acc(c, "Livret10", asset_class="epargne")
    _val(c, acc, 10000, M2_END)
    _val(c, acc, 10025, M1_END)
    j = _review(c)
    assert j["drivers"]["market"] == pytest.approx(25)
    assert j["drivers"]["unexplained"] == 0
    assert j["unexplained"]["accounts"] == [] and j["unexplained"]["share_pct"] is None
    _invariant(j)


def test_11_no_valuation_in_month(admin_c):
    """Cas 11 — versement saisi mais valeur non mise à jour : le −500 qui
    compenserait le versement est inexpliqué (no_valuation), pas du marché."""
    c = _new_member(admin_c, "rev11")
    acc = _acc(c, "PEA11", asset_class="bourse")
    _val(c, acc, 5000, M2_END)
    _tx(c, acc, "deposit", 500, M1 + timedelta(days=4))
    j = _review(c)
    assert j["drivers"]["deposits"] == pytest.approx(500)
    assert j["drivers"]["market"] == pytest.approx(0)
    assert j["drivers"]["unexplained"] == pytest.approx(-500)
    assert j["unexplained"]["accounts"][0]["reason"] == "no_valuation"
    _invariant(j)


def test_12_no_start_value(admin_c):
    """Cas 12 — première valorisation dans le mois sans versement : solde
    initial non saisi (no_start)."""
    c = _new_member(admin_c, "rev12")
    acc = _acc(c, "CTO12", asset_class="bourse")
    _val(c, acc, 3000, M1 + timedelta(days=15))
    j = _review(c)
    assert j["drivers"]["unexplained"] == pytest.approx(3000)
    assert j["unexplained"]["accounts"][0]["reason"] == "no_start"
    _invariant(j)


def test_13_market_jump_suspect(admin_c):
    """Cas 13 — bourse −40 % sans opération : reste dans l'effet marché mais
    signalé comme suspect (jump)."""
    c = _new_member(admin_c, "rev13")
    acc = _acc(c, "PEA13", asset_class="bourse")
    _val(c, acc, 10000, M2_END)
    _val(c, acc, 6000, M1_END)
    j = _review(c)
    assert j["drivers"]["market"] == pytest.approx(-4000)
    assert j["drivers"]["unexplained"] == 0
    s = j["unexplained"]["suspect"]
    assert len(s) == 1 and s[0]["reason"] == "jump" and s[0]["pct"] == pytest.approx(-40)
    _invariant(j)


def test_14_explained_flows_not_flagged(admin_c):
    """Cas 14 — compte courant dont la variation est entièrement expliquée
    par un revenu et une dépense saisis : rien d'inexpliqué."""
    c = _new_member(admin_c, "rev14")
    acc = _acc(c, "Courant14")
    _val(c, acc, 2000, M2_END)
    _tx(c, acc, "income", 2500, M1 + timedelta(days=1))
    _tx(c, acc, "expense", 1200, M1 + timedelta(days=8))
    _val(c, acc, 3300, M1_END)
    j = _review(c)
    assert j["drivers"]["unexplained"] == 0
    assert j["unexplained"]["accounts"] == [] and j["unexplained"]["suspect"] == []
    _invariant(j)
