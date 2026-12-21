"""Rapport annuel PDF — /api/report/annual (src/annual_report.py, src/pdf.py).

Un membre dédié par cas (_new_member) pour isoler les données. L'année testée
est l'année PRÉCÉDENTE (complète) : les dates ne dépendent pas du jour du run.
Le PDF est vérifié sans dépendance : en-tête, table xref, flux décompressés.
"""
import os
import re
import tempfile
import zlib
from datetime import date

import pytest

DATA_DIR = tempfile.mkdtemp(prefix="pat-test-annual-")
os.environ["DATA_DIR"] = DATA_DIR
os.environ["ADMIN_USER"] = "admin"
os.environ["ADMIN_PASSWORD"] = "admin-test-2026"
os.environ["COOKIE_SECURE"] = "0"
os.environ["SEED_DEMO"] = "0"

MEMBER_PWD = "ar-" + "pwd-2026-long"

from fastapi.testclient import TestClient  # noqa: E402
import src.app as app  # noqa: E402
from src import annual_report as ar  # noqa: E402
from src.db import db  # noqa: E402
from src.pdf import Pdf, text_width, to_cp1252, wrap  # noqa: E402

TODAY = date.today()
Y = TODAY.year - 1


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


def _acc(c, name, cls, vals, **kw):
    r = c.post("/api/accounts", json={"name": name, "asset_class": cls,
                                      "open_date": f"{Y - 2}-01-01", **kw})
    assert r.status_code == 200, r.text
    aid = r.json()["id"]
    for d, v in vals:
        r = c.post(f"/api/accounts/{aid}/valuation", json={"value": v, "val_date": d})
        assert r.status_code == 200, r.text
    return aid


def _tx(c, acc, kind, amount, d, note=""):
    r = c.post("/api/transactions", json={"account_id": acc, "kind": kind, "amount": amount,
                                          "op_date": d, "note": note})
    assert r.status_code == 200, r.text


def _pdf_text(data: bytes) -> str:
    """Texte des opérateurs Tj de tous les flux (décompressés)."""
    out = []
    for m in re.finditer(rb"stream\n(.*?)\nendstream", data, re.S):
        raw = zlib.decompress(m.group(1))
        for s in re.findall(rb"\(((?:\\.|[^\\)])*)\) Tj", raw):
            s = re.sub(rb"\\(.)", rb"\1", s)
            out.append(s.decode("cp1252"))
    return "\n".join(out)


def _check_structure(data: bytes) -> int:
    """Vérifie en-tête, xref (offsets exacts) et fin ; renvoie le nombre de pages."""
    assert data.startswith(b"%PDF-1.4")
    assert data.rstrip().endswith(b"%%EOF")
    xref = int(re.search(rb"startxref\n(\d+)\n%%EOF", data).group(1))
    assert data[xref:xref + 4] == b"xref"
    n = int(re.search(rb"xref\n0 (\d+)\n", data[xref:]).group(1))
    entries = re.findall(rb"(\d{10}) 00000 n ", data[xref:])
    assert len(entries) == n - 1
    for k, off in enumerate(entries, start=1):
        assert data[int(off):].startswith(f"{k} 0 obj".encode())
    return int(re.search(rb"/Type /Pages /Kids \[[^\]]*\] /Count (\d+)", data).group(1))


@pytest.fixture(scope="module")
def member(admin_c):
    c = _new_member(admin_c, "annuel")
    liv = _acc(c, "Livret Bleu", "epargne",
               [(f"{Y - 1}-12-31", 10000), (f"{Y}-06-30", 10600), (f"{Y}-12-31", 11000)])
    pea = _acc(c, "PEA Test", "bourse",
               [(f"{Y - 1}-12-31", 20000), (f"{Y}-03-31", 21500), (f"{Y}-12-31", 23000)])
    cc = _acc(c, "Compte Joint", "comptes",
              [(f"{Y - 1}-12-31", 2000), (f"{Y}-12-31", 2000)])
    _tx(c, liv, "deposit", 500, f"{Y}-06-10")
    _tx(c, pea, "deposit", 1000, f"{Y}-03-15")
    _tx(c, cc, "income", 3000, f"{Y}-02-25", "Salaire")
    _tx(c, cc, "expense", 1200, f"{Y}-05-05", "Courses")
    r = c.put(f"/api/fees/accounts/{pea}", json={"fees_pct": 0.5, "fund_fees_pct": 0.2,
                                                 "fixed_fees": 30})
    assert r.status_code == 200, r.text
    r = c.post("/api/goals", json={"name": "Apport maison", "kind": "property",
                                   "target_amount": 50000,
                                   "target_date": f"{TODAY.year + 3}-12-31"})
    assert r.status_code == 200, r.text
    return {"c": c, "liv": liv, "pea": pea, "cc": cc}


def _report(year=Y, owners=("annuel",)):
    conn = db()
    try:
        from src.routes.system import _get_settings
        return ar.build_report(conn, list(owners), year, _get_settings(conn, owners[0]),
                               today=TODAY)
    finally:
        conn.close()


def test_bilan_invariant(member):
    rep = _report()
    rv = rep["review"]
    assert rep["months"] == 12 and not rep["partial"]
    assert rep["start"] == f"{Y}-01-01" and rep["end"] == f"{Y}-12-31"
    assert rv["net_start"] == 32000.0
    assert rv["net_end"] == 36000.0
    assert rv["delta"] == 4000.0
    # somme des moteurs = variation du net (invariant du bilan mensuel)
    assert round(sum(rv["drivers"].values()), 2) == 4000.0
    assert rv["drivers"]["deposits"] == 1500.0
    assert rv["drivers"]["income"] == 3000.0
    assert rv["drivers"]["expenses"] == -1200.0
    assert len(rv["monthly"]) == 12
    assert rv["monthly"][-1]["net"] == 36000.0
    assert round(sum(m["delta"] for m in rv["monthly"]), 2) == 4000.0
    cls = {c["key"]: c for c in rv["classes"]}
    assert cls["bourse"]["start"] == 20000.0 and cls["bourse"]["end"] == 23000.0
    assert round(sum(c["share_pct"] for c in rv["classes"]), 0) == 100


def test_flux_frais_objectifs(member):
    rep = _report()
    fl = rep["flows"]
    assert fl["income_total"] == 3000.0
    assert fl["expenses_total"] == 1200.0
    assert fl["savings"] == 1800.0
    assert fl["savings_rate_pct"] == 60.0
    assert fl["invested_total"] == 1500.0
    assert len(fl["labels"]) == 12
    fe = rep["fees"]
    pea = next(a for a in fe["accounts"] if a["id"] == member["pea"])
    # encours au 31/12 × 0,7 % + 30 € de frais fixes
    assert pea["annual"] == round(23000 * 0.007 + 30, 2)
    assert fe["kpis"]["annual"] >= pea["annual"]
    assert [g["name"] for g in rep["goals"]] == ["Apport maison"]
    g = rep["goals"][0]
    assert g["target"] == 50000.0 and g["current"] > 0


def test_route_pdf(member):
    r = member["c"].get(f"/api/report/annual?year={Y}")
    assert r.status_code == 200, r.text
    assert r.headers["content-type"] == "application/pdf"
    assert f'filename="patrimony-bilan-{Y}.pdf"' in r.headers["content-disposition"]
    assert r.headers.get("cache-control") == "no-store"
    pages = _check_structure(r.content)
    assert pages >= 3
    txt = _pdf_text(r.content)
    for s in (f"Bilan patrimonial {Y}", "1. Bilan de l'année", "2. Flux du foyer",
              "3. Frais", "4. Objectifs", "Livret Bleu", "PEA Test", "Apport maison",
              "36\xa0000\xa0€", f"Page {pages} / {pages}"):
        assert s in txt, s


def test_route_annee_courante_et_erreurs(member):
    c = member["c"]
    r = c.get("/api/report/annual")
    assert r.status_code == 200, r.text
    assert f"patrimony-bilan-{TODAY.year}.pdf" in r.headers["content-disposition"]
    assert "(année en cours)" in _pdf_text(r.content)
    for bad in (str(TODAY.year + 1), "1999", "abc", "2020-01"):
        r = c.get(f"/api/report/annual?year={bad}")
        assert r.status_code == 400, bad
        assert r.json()["detail"]


def test_perimetre(admin_c, member):
    # non authentifié
    assert TestClient(app.app).get("/api/report/annual").status_code == 401
    # l'admin consulte le membre : les données du membre sont dans le PDF
    r = admin_c.get(f"/api/report/annual?year={Y}&member=annuel")
    assert r.status_code == 200, r.text
    assert "Livret Bleu" in _pdf_text(r.content)
    # vue personnelle de l'admin : rien du membre
    r = admin_c.get(f"/api/report/annual?year={Y}")
    assert r.status_code == 200
    assert "Livret Bleu" not in _pdf_text(r.content)
    # un membre ne peut pas consulter un autre membre
    r = member["c"].get(f"/api/report/annual?year={Y}&member=admin")
    assert r.status_code == 403


def test_rapport_vide():
    rep = _report(owners=("personne",))
    assert rep["review"]["net_end"] == 0.0 and rep["goals"] == []
    data = ar.render_pdf(rep)
    _check_structure(data)
    assert "Aucun objectif suivi" in _pdf_text(data)


def test_pdf_primitives():
    assert to_cp1252("−12 € 📈 é") == b"-12 \x80  \xe9"
    assert text_width("ab", 10) > text_width("a", 10) > 0
    assert all(text_width(ln, 9) <= 100 for ln in wrap("mot " * 60, 100, 9))
    assert ar.eur(-1234.6) == "-1\xa0235\xa0€"
    assert ar.eur(1234, signed=True) == "+1\xa0234\xa0€"
    assert ar.pct(12.345, True) == "+12,3\xa0%"
    assert ar._nice_step(23000) == 25000 and ar._nice_step(0.7) == 1
    p = Pdf("t")
    p.add_page()
    p.text(10, 10, "(parenthèses) \\ ok")
    data = p.output()
    _check_structure(data)
    assert "(parenthèses) \\ ok" in _pdf_text(data)
