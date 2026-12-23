"""Fiscalité prévisionnelle — /api/tax-forecast (src/tax_forecast.py).

Un membre dédié par cas. Les données sont datées en 2026 et le moteur est
appelé avec une date du jour fixe (déterministe quel que soit le jour réel).
"""
import os
import sqlite3
import tempfile
from datetime import date

import pytest

DATA_DIR = tempfile.mkdtemp(prefix="pat-test-taxfc-")
os.environ["DATA_DIR"] = DATA_DIR
os.environ["ADMIN_USER"] = "admin"
os.environ["ADMIN_PASSWORD"] = "admin-test-2026"
os.environ["COOKIE_SECURE"] = "0"
os.environ["SEED_DEMO"] = "0"

MEMBER_PWD = "tf-" + "pwd-2026-long"

from fastapi.testclient import TestClient  # noqa: E402
import src.app as app  # noqa: E402
from src import config  # noqa: E402
from src import tax_forecast as tf  # noqa: E402

BASE = {"tax_tmi_fr": 0.0, "tax_tmi_lu": 42.8, "tax_married": 0.0,
        "tax_av_150k": 1.0, "tax_substantial": 0.0}


def _login(c, user="admin", pwd=os.environ["ADMIN_PASSWORD"]):
    r = c.post("/api/auth/login", json={"username": user, "password": pwd})
    assert r.status_code == 200, r.text


@pytest.fixture(scope="module")
def admin_c():
    c = TestClient(app.app)
    _login(c)
    yield c


def _member(admin_c, username):
    r = admin_c.post("/api/family", json={"username": username, "password": MEMBER_PWD,
                                          "mode": "standard"})
    assert r.status_code == 200, r.text
    c = TestClient(app.app)
    _login(c, username, MEMBER_PWD)
    return c


def _acc(c, name, cls, country="fr", wrapper=None, open_date="2020-01-10", **kw):
    r = c.post("/api/accounts", json={"name": name, "asset_class": cls, "tax_country": country,
                                      "wrapper": wrapper, "open_date": open_date, **kw})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def _val(c, aid, value, d):
    r = c.post(f"/api/accounts/{aid}/valuation", json={"value": value, "val_date": d})
    assert r.status_code == 200, r.text


def _tx(c, aid, kind, amount, d, note=""):
    r = c.post("/api/transactions", json={"account_id": aid, "kind": kind, "amount": amount,
                                          "op_date": d, "note": note})
    assert r.status_code == 200, r.text


def _run(user, today=date(2026, 6, 15), settings=None, **kw):
    conn = sqlite3.connect(config.DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        return tf.forecast(conn, [user], {**BASE, **(settings or {})}, today=today, **kw)
    finally:
        conn.close()


def _sec(d, key, country):
    return next(s for s in d["sections"] if s["key"] == key and s["country"] == country)


def test_fr_dividends_pfu_and_pea_sheltered(admin_c):
    c = _member(admin_c, "tf_div")
    cto = _acc(c, "CTO", "bourse", wrapper="cto")
    pea = _acc(c, "PEA", "bourse", wrapper="pea")
    _tx(c, cto, "income", 1000, "2026-03-10", "Dividende")
    _tx(c, cto, "income", 500, "2025-12-10", "Dividende 2025 : hors année")
    _tx(c, pea, "income", 400, "2026-04-02")
    d = _run("tf_div")
    s = _sec(d, "dividends", "fr")
    assert s["ytd"] == {"base": 1000, "taxable": 1000, "ir": 128, "ps": 186, "extra": 0, "total": 314}
    assert "ASSUME_PFU" in s["assumptions"]
    assert d["sheltered"][0]["ytd"] == 400 and d["sheltered"][0]["wrapper"] == "pea"
    assert d["totals"]["ytd"]["total"] == 314
    # option barème à 30 % : 40 % d'abattement pour l'IR, PS sur le brut
    d2 = _run("tf_div", settings={"tax_tmi_fr": 30}, opt="2op")
    s2 = _sec(d2, "dividends", "fr")
    assert s2["ytd"]["taxable"] == 600 and s2["ytd"]["ir"] == 180 and s2["ytd"]["ps"] == 186


def test_fr_cto_gains_proportional_and_losses_offset(admin_c):
    c = _member(admin_c, "tf_gain")
    a = _acc(c, "CTO gagnant", "bourse", wrapper="cto")
    _tx(c, a, "deposit", 10000, "2025-01-05")
    _val(c, a, 15000, "2026-02-01")
    _tx(c, a, "withdrawal", 3000, "2026-03-01")
    d = _run("tf_gain")
    g = d["gains"][0]
    assert g["amount"] == 3000 and g["cost"] == 2000 and g["gain"] == 1000
    s = _sec(d, "gains_cto", "fr")
    assert s["ytd"]["ir"] == 128 and s["ytd"]["ps"] == 186
    # une moins-value réalisée la même année compense
    b = _acc(c, "CTO perdant", "bourse", wrapper="cto")
    _tx(c, b, "deposit", 10000, "2025-01-05")
    _val(c, b, 8000, "2026-02-01")
    _tx(c, b, "withdrawal", 4000, "2026-04-01")
    d = _run("tf_gain")
    s = _sec(d, "gains_cto", "fr")
    assert s["ytd"]["base"] == 0 and s["ytd"]["total"] == 0
    assert len(s["items"]) == 2
    # pas de vente supposée d'ici la fin de l'année
    assert s["projected"] == s["ytd"]


def test_lu_dividends_interest_and_exempt_gains(admin_c):
    c = _member(admin_c, "tf_lu")
    b = _acc(c, "Depot LU", "bourse", country="lu")
    e = _acc(c, "Epargne LU", "epargne", country="lu")
    _tx(c, b, "income", 4000, "2026-05-02")
    _tx(c, e, "income", 1000, "2026-01-31")
    _tx(c, b, "deposit", 10000, "2024-01-05")
    _val(c, b, 20000, "2026-03-01")
    _tx(c, b, "withdrawal", 5000, "2026-03-15")
    d = _run("tf_lu")
    div = _sec(d, "dividends", "lu")
    # 4000 → 50 % exonérés → 2000 − tranche 1 500 → 500 × 42,8 %
    assert div["ytd"]["taxable"] == 500 and div["ytd"]["ir"] == 214
    assert div["ytd"]["extra"] == 14.98 and div["ytd"]["ps"] == 7
    it = _sec(d, "interest", "lu")
    assert it["ytd"]["ir"] == 200 and "ASSUME_LU_RELIBI" in it["assumptions"]
    gl = _sec(d, "gains_cto", "lu")
    assert gl["ytd"]["total"] == 0          # titres > 6 mois, < 10 % : exonérés
    assert d["by_country"]["lu"]["ytd"]["total"] == round(214 + 14.98 + 7 + 200, 2)
    # imposition collective : tranche 3 000 € → plus rien d'imposable
    d2 = _run("tf_lu", settings={"tax_married": 1})
    assert _sec(d2, "dividends", "lu")["ytd"]["total"] == 0


def test_fr_rent_micro_foncier_and_projection(admin_c):
    c = _member(admin_c, "tf_rent")
    flat = _acc(c, "Studio", "immobilier", country="fr")
    cash = _acc(c, "Courant", "comptes", country="fr")
    r = c.post("/api/loc/contracts", json={"account_id": flat, "tenant": "Locataire",
                                           "rent_monthly": 1000, "start_date": "2026-01-01"})
    assert r.status_code == 200, r.text
    cid = r.json()["id"]
    for m in range(1, 6):
        r = c.post("/api/loc/payments", json={"contract_id": cid, "op_date": f"2026-{m:02d}-03",
                                              "amount": 1000, "month": f"2026-{m:02d}",
                                              "cash_account_id": cash})
        assert r.status_code == 200, r.text
    # sans taux marginal FR : non estimé, signalé
    d = _run("tf_rent")
    s = _sec(d, "rent", "fr")
    assert s["ytd"]["total"] == 0 and "FR_NO_TMI" in s["warnings"]
    assert d["ignored"]["activity"] == 0     # le miroir du loyer n'est pas un revenu d'activité
    d = _run("tf_rent", settings={"tax_tmi_fr": 30})
    s = _sec(d, "rent", "fr")
    assert s["ytd"]["base"] == 5000 and s["ytd"]["taxable"] == 3500
    assert s["ytd"]["ir"] == 1050 and s["ytd"]["ps"] == 602
    # juin → décembre restent à encaisser : 12 000 € sur l'année
    assert s["projected"]["base"] == 12000 and s["projected"]["taxable"] == 8400
    assert s["projected"]["ir"] == 2520 and s["projected"]["ps"] == 1444.8


def test_income_rules_projected_and_missing_country(admin_c):
    c = _member(admin_c, "tf_rule")
    cf = _acc(c, "Titres", "bourse", country="")
    r = c.post("/api/income-rules", json={"account_id": cf, "label": "Coupons", "amount": 100,
                                          "kind": "income", "freq": "monthly",
                                          "next_date": "2026-07-05"})
    assert r.status_code == 200, r.text
    _tx(c, cf, "income", 50, "2026-02-05")
    d = _run("tf_rule")
    assert d["sections"] == [] and d["no_country"][0]["amount"] == 50
    d = _run("tf_rule", default_country="fr")
    s = _sec(d, "dividends", "fr")
    assert s["ytd"]["base"] == 50
    assert s["projected"]["base"] == 650            # + juillet → décembre
    assert s["projected"]["total"] == round(650 * 0.314, 2)


def test_av_allowance_and_crypto_305(admin_c):
    c = _member(admin_c, "tf_av")
    av = _acc(c, "AV", "epargne", wrapper="av", open_date="2010-05-01")
    _tx(c, av, "deposit", 50000, "2010-05-01")
    _val(c, av, 100000, "2026-01-31")
    _tx(c, av, "withdrawal", 20000, "2026-02-10")
    k = _acc(c, "Wallet", "crypto")
    _tx(c, k, "deposit", 100, "2025-01-05")
    _val(c, k, 300, "2026-01-31")
    _tx(c, k, "withdrawal", 300, "2026-02-15")
    d = _run("tf_av")
    s = _sec(d, "gains_av", "fr")
    assert s["ytd"]["base"] == 10000 and s["ytd"]["ir"] == 750 and s["ytd"]["ps"] == 1720
    ab = _sec(d, "av_allowance", "fr")
    assert ab["ytd"]["ir"] == -345                  # 4 600 € × 7,5 %
    cr = _sec(d, "gains_crypto", "fr")
    assert cr["ytd"]["base"] == 200 and cr["ytd"]["total"] == 0   # cessions ≤ 305 €
    assert d["by_country"]["fr"]["ytd"]["total"] == 750 - 345 + 1720


def test_ruleset_fallback_next_year(admin_c):
    _member(admin_c, "tf_fb")
    d = _run("tf_fb", today=date(2028, 2, 1))
    assert d["year"] == 2028 and d["ruleset_fallback"] is True
    assert "RULESET_FALLBACK" in d["warnings"] and d["ruleset"]["fr"] == "FR-2027"


def test_api_route(admin_c):
    c = _member(admin_c, "tf_api")
    a = _acc(c, "CTO", "bourse", wrapper="cto")
    _tx(c, a, "income", 100, f"{date.today().year}-01-01")
    r = c.get("/api/tax-forecast")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["year"] == date.today().year and d["default_country"] == "fr"
    assert d["totals"]["ytd"]["total"] == 31.4
    assert c.get("/api/tax-forecast?country=xx").status_code == 400
    assert c.get("/api/tax-forecast?opt=zz").status_code == 400
    assert c.get(f"/api/tax-forecast?year={date.today().year + 1}").status_code == 400
    assert c.get("/api/tax-forecast?country=none").json()["default_country"] == ""
    assert TestClient(app.app).get("/api/tax-forecast").status_code == 401


def test_crowdfunding_lpb_interest_from_withholdings(admin_c):
    """2026.12.038 : La Première Brique ne sépare pas les intérêts (fondus dans
    « Remboursement mensualité ») ; ils se déduisent des retenues PFNL / PS."""
    c = _member(admin_c, "tf_lpb")
    assert c is not None
    conn = sqlite3.connect(config.DB_PATH)
    try:
        # comptes-auto du module Crowdfunding (non créables par /api/accounts)
        ids = []
        for name in ("La Première Brique", "Bricks.co"):
            ids.append(conn.execute(
                "INSERT INTO accounts (owner, name, asset_class, tax_country, open_date,"
                " valuation_mode) VALUES ('tf_lpb',?,'crowdfunding','fr','2020-01-10','auto')",
                (name,)).lastrowid)
        lpb, brk = ids
        conn.executemany("INSERT INTO cf_platforms (owner, platform, account_id) VALUES (?,?,?)",
                         [("tf_lpb", "lapremierebrique", lpb), ("tf_lpb", "bricks", brk)])
        ops = [("lapremierebrique", "2026-03-01", "Remboursement mensualité nº3 liée au projet X", 500.0),
               ("lapremierebrique", "2026-03-01", "Prélèvement IR", -12.8),
               ("lapremierebrique", "2026-03-01", "CSG/CRDS", -18.6),
               # dispense de PFNL : seules les PS sont retenues
               ("lapremierebrique", "2026-04-01", "CSG/CRDS", -9.3),
               # année précédente et opération en échec : ignorées
               ("lapremierebrique", "2025-12-01", "Prélèvement IR", -12.8),
               ("bricks", "2026-03-05", "Revenus reversés", 20.0),
               ("bricks", "2026-03-05", "Prélèvement à la source", -6.3)]
        conn.executemany(
            "INSERT INTO cf_operations (owner, platform, op_date, type, status, amount, created_at)"
            " VALUES ('tf_lpb',?,?,?,'Réussi',?,'2026-06-01')", ops)
        conn.execute("INSERT INTO cf_operations (owner, platform, op_date, type, status, amount,"
                     " created_at) VALUES ('tf_lpb','lapremierebrique','2026-05-01',"
                     "'Prélèvement IR','Échoué',-50,'2026-06-01')")
        conn.commit()
    finally:
        conn.close()
    d = _run("tf_lpb")
    s = _sec(d, "interest", "fr")
    # 12,8 / 12,8 % = 100 ; 9,3 / 18,6 % = 50 ; Bricks 20
    assert s["ytd"]["base"] == 170
    items = {i["name"]: i["ytd"] for i in s["items"]}
    assert items == {"La Première Brique": 150, "Bricks.co": 20}


# ------------------------------------------------------------ 2026.12.046 : foyer et locations
def _flat(c, rent, country="fr", start="2026-01-01"):
    flat = _acc(c, "Appartement", "immobilier", country=country)
    r = c.post("/api/loc/contracts", json={"account_id": flat, "tenant": "Locataire",
                                           "rent_monthly": rent, "start_date": start})
    assert r.status_code == 200, r.text
    cash = _acc(c, "Encaissements", "comptes", country=country)
    for m in range(int(start[5:7]), 6):          # loyers encaissés jusqu'à mai
        p = c.post("/api/loc/payments", json={"contract_id": r.json()["id"], "amount": rent,
                                              "op_date": f"2026-{m:02d}-03",
                                              "month": f"2026-{m:02d}", "cash_account_id": cash})
        assert p.status_code == 200, p.text
    return flat


def _loan(c, flat, **kw):
    r = c.post("/api/loans", json={"name": "Prêt", "loan_type": "immo", "account_id": flat,
                                   "principal_initial": 120000, "principal_remaining": 115000,
                                   "rate_annual": 3, "monthly_payment": 1000,
                                   "insurance_monthly": 10, "start_date": "2025-12-10", **kw})
    assert r.status_code == 200, r.text


def _interest_2026():
    rest, tot = 120000.0, 0.0
    for _ in range(12):
        it = rest * 0.03 / 12
        tot, rest = tot + it, rest - (1000 - it)
    return tot


def test_fr_rent_reel_deducts_expenses_and_interest(admin_c):
    c = _member(admin_c, "tf_reel")
    flat = _flat(c, 2000)
    _loan(c, flat)
    _tx(c, flat, "expense", 1500, "2026-05-10", "Taxe foncière")
    _tx(c, flat, "expense", 1010, "2026-04-10", "Mensualité du prêt")      # pas une charge
    _tx(c, flat, "expense", 700, "2025-10-10", "Hors année")
    r = c.post("/api/income-rules", json={"account_id": flat, "label": "Copropriété", "amount": 300,
                                          "kind": "expense", "freq": "quarterly",
                                          "next_date": "2026-07-05"})
    assert r.status_code == 200, r.text
    d = _run("tf_reel", settings={"tax_tmi_fr": 30})
    s = _sec(d, "rent", "fr")
    interest = _interest_2026() + 120                    # assurance emprunteur comprise
    net = 24000 - 1500 - 600 - interest
    assert s["rent"]["regime"] == "reel" and s["rent"]["charges"] == 2100
    assert s["rent"]["interest"] == pytest.approx(interest, abs=0.02)
    assert s["projected"]["base"] == 24000
    assert s["projected"]["taxable"] == pytest.approx(net, abs=0.02)
    assert s["projected"]["ir"] == pytest.approx(net * 0.30, abs=0.02)
    assert s["projected"]["ps"] == pytest.approx(net * 0.172, abs=0.02)
    assert s["rent"]["other_regime_total"] is None        # au-dessus de 15 000 €


def test_fr_rent_micro_vs_reel_and_deficit(admin_c):
    c = _member(admin_c, "tf_micro")
    flat = _flat(c, 1000)
    _loan(c, flat)
    _tx(c, flat, "expense", 3000, "2026-03-10", "Toiture")
    d = _run("tf_micro", settings={"tax_tmi_fr": 30})
    s = _sec(d, "rent", "fr")
    assert s["rent"]["regime"] == "micro" and s["projected"]["taxable"] == 8400
    assert "FR_REEL_BETTER" in s["warnings"]
    d2 = _run("tf_micro", settings={"tax_tmi_fr": 30, "tax_rent_real": 1})
    s2 = _sec(d2, "rent", "fr")
    assert s2["projected"]["total"] == s["rent"]["other_regime_total"]
    assert s2["rent"]["other_regime_total"] == s["projected"]["total"]
    # déficit : les intérêts s'imputent d'abord, le reste des charges est plafonné
    _tx(c, flat, "expense", 30000, "2026-03-12", "Ravalement")
    s3 = _sec(_run("tf_micro", settings={"tax_tmi_fr": 30, "tax_rent_real": 1}), "rent", "fr")
    assert s3["projected"]["total"] == 0 and "FR_FONCIER_DEFICIT" in s3["warnings"]
    assert s3["rent"]["deficit_global"] == 10700


def test_rent_costs_limited_to_rented_period(admin_c):
    c = _member(admin_c, "tf_window")
    flat = _flat(c, 1000, country="lu", start="2026-07-01")
    _tx(c, flat, "expense", 400, "2026-03-10", "Avant la location")
    _tx(c, flat, "expense", 250, "2026-08-10", "Pendant la location")
    _loan(c, flat)
    s = _sec(_run("tf_window", today=date(2026, 9, 15)), "rent", "lu")
    assert s["rent"]["charges"] == 250
    full = _interest_2026()
    assert full * 0.45 < s["rent"]["interest"] < full * 0.5     # juillet → décembre, sans assurance
    assert "ASSUME_LU_NO_AMORT" in s["assumptions"]


def test_salary_only_when_entered(admin_c):
    c = _member(admin_c, "tf_sal")
    cash = _acc(c, "Courant", "comptes", country="fr")
    _tx(c, cash, "income", 2500, "2026-03-28", "Salaire")
    d = _run("tf_sal")
    assert d["salary"] is None and d["sections"] == [] and d["ignored"]["activity"] == 2500
    d = _run("tf_sal", today=date(2026, 12, 31),
             settings={"tax_salary": 40000, "tax_salary_withheld": 2000})
    s = _sec(d, "salary", "fr")
    # 40 000 − 10 % = 36 000 : 11 % de 11 855 à 30 230, 30 % au-delà
    tax = round((30230 - 11855) * 0.11 + (36000 - 30230) * 0.30, 2)
    assert s["projected"]["taxable"] == 36000 and s["projected"]["ir"] == tax
    assert s["ytd"]["ir"] == tax and d["ignored"]["activity"] == 0
    assert d["salary"]["balance"] == round(tax - 2000, 2) and d["salary"]["marginal"] == 30
    assert "FR_SCALE_PENDING" in d["warnings"]


def test_rent_stacks_on_salary(admin_c):
    c = _member(admin_c, "tf_stack")
    _flat(c, 1000)
    d = _run("tf_stack", settings={"tax_salary": 30000, "tax_salary_country": 1})
    s = _sec(d, "rent", "fr")
    # 27 000 de salaire net + 8 400 de loyers : à cheval sur les tranches 11 et 30 %
    expect = (30230 - 27000) * 0.11 + (27000 + 8400 - 30230) * 0.30
    decote = max(0, 915 - 0.4525 * (27000 - 11855) * 0.11)
    assert s["projected"]["ir"] == pytest.approx(expect + decote, abs=0.02)
    assert "ASSUME_HOUSEHOLD_SCALE" in s["assumptions"]


def test_salary_country_unknown_and_2027_notices(admin_c):
    c = _member(admin_c, "tf_notice")
    d = _run("tf_notice", settings={"tax_salary": 50000})
    assert d["salary"] is None and "SALARY_NO_COUNTRY" in d["warnings"]
    for code, notice in ((1, "FR_2027_PROVISIONAL"), (2, "LU_2027_UNCHECKED")):
        d = _run("tf_notice", today=date(2027, 2, 1),
                 settings={"tax_salary": 50000, "tax_salary_country": code})
        assert notice in d["warnings"] and d["ruleset_fallback"] is False
    assert c.put("/api/settings", json={"tax_salary": 1000, "tax_parts": 2.5}).status_code == 200
    assert c.get("/api/settings").json()["tax_parts"] == 2.5
    assert c.put("/api/settings", json={"tax_lu_class": 4}).status_code == 400
    assert c.put("/api/settings", json={"tax_salary": -1}).status_code == 400


def test_loan_interest_uses_declared_balance(admin_c):
    from src import loans
    row = {"rate_annual": 3, "monthly_payment": 1000, "insurance_monthly": 0,
           "principal_initial": 120000, "principal_remaining": 50000, "start_date": "2024-01-10"}
    got = loans.year_interest(row, 2026, date(2026, 6, 15))      # remboursé par anticipation
    assert len(got) == 12 and got["2026-07"][0] == pytest.approx(125)
    assert got["2026-06"][0] == pytest.approx((51000 / 1.0025) * 0.0025)
    row.update(monthly_payment=100, principal_remaining=120000)  # in fine
    assert [v[0] for v in loans.year_interest(row, 2026, date(2026, 6, 15)).values()] == [300] * 12
