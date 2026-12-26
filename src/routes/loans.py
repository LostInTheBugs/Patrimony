"""loans — routes extraites de src/app.py a l'identique (etape 10, refactor P3e). Decorateurs @app -> @router ; corps inchanges. Helpers deplaces avec elles : _loan_computed, _loan_err2, _loan_link_err."""
# Module Crédits (v2026.09.056).
# Passifs suivis par type (🏠 immo / 🚗 auto / 🛒 conso) — table `loans`,
# moteur pur src/loans.py (amortissement français calculé à la demande).
# Le restant dû est DÉCLARÉ (source de vérité) ; `recompute` propose la
# valeur théorique de l'échéancier sans jamais l'appliquer d'office.
# Les champs legacy accounts.loan_* (v033) sont migrés au boot puis
# neutralisés ; la création d'un bien avec loan_principal > 0 matérialise
# un crédit (compatibilité anciens clients).

from datetime import date
import sqlite3

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from src import fx, loans
from src.config import FX_SUPPORTED
from src.db import db
from src.models import LoanIn
from src.security import _audit, _need, _visible_owners


router = APIRouter()


def _loan_err2(p: dict) -> str | None:
    """Validation partagée d'un crédit du module (v2026.09.056)."""
    if not (p.get("name") or "").strip():
        return "Nom requis"
    if (p.get("loan_type") or "conso") not in loans.LOAN_TYPES:
        return "Type de crédit invalide"
    if (p.get("currency") or "EUR").upper() not in FX_SUPPORTED:
        return "Devise non supportée"
    for k, msg in (
        ("principal_initial", "Capital initial invalide (négatif)"),
        ("principal_remaining", "Capital restant invalide (négatif)"),
        ("rate_annual", "Taux invalide (négatif)"),
        ("monthly_payment", "Mensualité invalide (négative)"),
        ("insurance_monthly", "Assurance mensuelle invalide (négative)"),
    ):
        if (p.get(k) or 0) < 0:
            return msg
    if (p.get("rate_annual") or 0) > 100:
        return "Taux invalide (> 100 %)"
    rem, M, r = ((p.get("principal_remaining") or 0),
                 (p.get("monthly_payment") or 0), (p.get("rate_annual") or 0))
    if rem > 0 and M <= 0:
        return "Mensualité requise (capital restant > 0)"
    if rem > 0 and r > 0 and M <= rem * r / 100 / 12:
        return "La mensualité ne couvre pas les intérêts du premier mois"
    return None


def _loan_link_err(conn: sqlite3.Connection, owner: str,
                   account_id: int | None) -> str | None:
    """Le crédit ne peut être lié qu'à un bien immobilier du propriétaire."""
    if account_id is None:
        return None
    row = conn.execute(
        "SELECT asset_class FROM accounts WHERE id=? AND owner=?",
        (account_id, owner),
    ).fetchone()
    if row is None:
        return "Bien immobilier introuvable"
    if row["asset_class"] != "immobilier":
        return "Le crédit ne peut être lié qu'à un bien immobilier"
    return None


def _loan_computed(row: sqlite3.Row) -> dict | None:
    """Projections d'un crédit (fin estimée, intérêts restants, 12 prochains
    mois) — calcul unique src/loans.amortize (aucun JS dupliqué)."""
    rem, M, r = ((row["principal_remaining"] or 0), (row["monthly_payment"] or 0),
                 (row["rate_annual"] or 0))
    if not row["active"] or rem <= 0 or M <= 0:
        return None
    am = loans.amortize(rem, r, M)
    if am is None:
        return {"months_left": None, "end_date": None,
                "interests_left": None, "next_year_capital": None,
                "next_year_interests": None, "never": True}
    n = am["months_left"]
    today = date.today()
    k = today.month - 1 + n + loans.first_due_shift(row["start_date"], today)
    y, mo = today.year + k // 12, k % 12 + 1
    return {"months_left": n, "end_date": f"{y:04d}-{mo:02d}-01",
            "interests_left": am["interests_left"],
            "next_year_capital": am["next_year_capital"],
            "next_year_interests": am["next_year_interests"], "never": False}


@router.get("/api/loans")
async def list_loans(request: Request, family: int = 0, member: str = ""):
    """Crédits du propriétaire (scope famille/membre comme /api/accounts) +
    totaux en EUR par type. Le passif = restants dus DÉCLARÉS, convertis au
    taux BCE le plus récent ≤ aujourd'hui (fx_missing listé, jamais muet)."""
    u = _need(request)
    conn = db()
    try:
        owners = _visible_owners(conn, u, bool(family), member or None)
        wc = "l.owner IN (%s)" % ",".join("?" * len(owners))
        rows = conn.execute(
            "SELECT l.*, a.name AS account_name FROM loans l"
            " LEFT JOIN accounts a ON a.id=l.account_id"
            f" WHERE l.active=1 AND {wc} ORDER BY l.principal_remaining DESC",
            owners).fetchall()
        today = date.today().isoformat()
        totals = {"total_eur": 0.0,
                  "per_type": {t: 0.0 for t in loans.LOAN_TYPES}, "fx_missing": []}
        out = []
        for r in rows:
            p = {k: r[k] for k in r.keys()}
            p["computed"] = _loan_computed(r)
            fxr = fx.lookup(conn, p["currency"] or "EUR", today, None)
            if fxr is None:
                p["eur_remaining"] = None
                totals["fx_missing"].append(r["name"])
            else:
                p["eur_remaining"] = round(
                    (p["principal_remaining"] / fxr["rate"]
                     if (p["currency"] or "EUR") != "EUR" else p["principal_remaining"]), 2)
                if p["active"]:
                    totals["total_eur"] += p["eur_remaining"]
                    key = p["loan_type"] if p["loan_type"] in totals["per_type"] else "conso"
                    totals["per_type"][key] += p["eur_remaining"]
            out.append(p)
    finally:
        conn.close()
    return {"loans": out, "totals": totals}


@router.get("/api/loans/curve")
async def loans_curve(request: Request, family: int = 0, member: str = ""):
    """Courbes du capital restant dû (échéancier théorique) par prêt actif —
    charts Crédits (v2026.09.062). Devise native convertie en EUR (taux BCE
    ≤ aujourd'hui) ; un prêt sans taux de change est omis et listé."""
    u = _need(request)
    conn = db()
    try:
        owners = _visible_owners(conn, u, bool(family), member or None)
        d = loans.plan_curve(conn, owners)
        today = date.today().isoformat()
        missing = []
        kept = []
        for s in d["series"]:
            if (s["currency"] or "EUR") != "EUR":
                fxr = fx.lookup(conn, s["currency"], today, None)
                if fxr is None:
                    missing.append(s["name"])
                    continue
                s["values"] = [round(v / fxr["rate"], 2) for v in s["values"]]
            kept.append(s)
        d["series"] = kept
        d["fx_missing"] = missing
        return d
    finally:
        conn.close()


@router.post("/api/loans")
async def create_loan(body: LoanIn, request: Request):
    u = _need(request)
    lerr = _loan_err2(body.model_dump())
    if lerr:
        return JSONResponse({"detail": lerr}, status_code=400)
    conn = db()
    try:
        lerr = _loan_link_err(conn, u["username"], body.account_id)
        if lerr:
            return JSONResponse({"detail": lerr}, status_code=400)
        ccy = (body.currency or "EUR").upper()
        cur = conn.execute(
            "INSERT INTO loans (owner, name, loan_type, lender, currency,"
            " principal_initial, principal_remaining, rate_annual,"
            " monthly_payment, insurance_monthly, start_date, account_id,"
            " notes, active, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?, datetime('now'), datetime('now'))",
            (u["username"], body.name.strip(), body.loan_type, body.lender.strip(),
             ccy, round(body.principal_initial or 0, 2),
             round(body.principal_remaining or 0, 2),
             round(body.rate_annual or 0, 4),
             round(body.monthly_payment or 0, 2),
             round(body.insurance_monthly or 0, 2),
             body.start_date, body.account_id, body.notes.strip(),
             1 if body.active else 0),
        )
        lid = cur.lastrowid
        conn.commit()
    finally:
        conn.close()
    _audit(u["username"], "Création de crédit", f"#{lid} {body.name.strip()}")
    return {"id": lid}


@router.put("/api/loans/{lid}")
async def update_loan(lid: int, body: LoanIn, request: Request):
    u = _need(request)
    lerr = _loan_err2(body.model_dump())
    if lerr:
        return JSONResponse({"detail": lerr}, status_code=400)
    conn = db()
    try:
        row = conn.execute(
            "SELECT id FROM loans WHERE id=? AND owner=?", (lid, u["username"])
        ).fetchone()
        if row is None:
            return JSONResponse({"detail": "Crédit introuvable"}, status_code=404)
        lerr = _loan_link_err(conn, u["username"], body.account_id)
        if lerr:
            return JSONResponse({"detail": lerr}, status_code=400)
        ccy = (body.currency or "EUR").upper()
        conn.execute(
            "UPDATE loans SET name=?, loan_type=?, lender=?, currency=?,"
            " principal_initial=?, principal_remaining=?, rate_annual=?,"
            " monthly_payment=?, insurance_monthly=?, start_date=?,"
            " account_id=?, notes=?, active=?, updated_at=datetime('now')"
            " WHERE id=? AND owner=?",
            (body.name.strip(), body.loan_type, body.lender.strip(), ccy,
             round(body.principal_initial or 0, 2),
             round(body.principal_remaining or 0, 2),
             round(body.rate_annual or 0, 4),
             round(body.monthly_payment or 0, 2),
             round(body.insurance_monthly or 0, 2),
             body.start_date, body.account_id, body.notes.strip(),
             1 if body.active else 0, lid, u["username"]),
        )
        conn.commit()
    finally:
        conn.close()
    _audit(u["username"], "Modification de crédit", f"#{lid} {body.name.strip()}")
    return {"ok": True}


@router.delete("/api/loans/{lid}")
async def delete_loan(lid: int, request: Request):
    """Suppression douce (active=0) : un crédit migré reste traçable et un
    compte lié n'est jamais détruit. Simple et sûr (décision design)."""
    u = _need(request)
    conn = db()
    try:
        cur = conn.execute(
            "UPDATE loans SET active=0, updated_at=datetime('now')"
            " WHERE id=? AND owner=?", (lid, u["username"]))
        if cur.rowcount == 0:
            return JSONResponse({"detail": "Crédit introuvable"}, status_code=404)
        conn.commit()
    finally:
        conn.close()
    _audit(u["username"], "Suppression de crédit", f"#{lid}")
    return {"ok": True}


@router.get("/api/loans/{lid}/schedule")
async def loan_schedule(lid: int, request: Request, months: int = 480):
    """Échéancier mensuel déterministe (amortissement français) depuis le
    restant déclaré — la courbe UI (v057) consommera cette route."""
    if not (12 <= months <= 480):
        return JSONResponse({"detail": "Horizon invalide (12-480 mois)"}, status_code=400)
    u = _need(request)
    conn = db()
    try:
        row = conn.execute(
            "SELECT id, principal_remaining, rate_annual, monthly_payment, start_date"
            " FROM loans WHERE id=? AND owner=?", (lid, u["username"])
        ).fetchone()
        if row is None:
            return JSONResponse({"detail": "Crédit introuvable"}, status_code=404)
        if (row["principal_remaining"] or 0) <= 0:
            return {"months_left": 0, "rows": []}
        am = loans.amortize(row["principal_remaining"], row["rate_annual"] or 0,
                            row["monthly_payment"] or 0, months,
                            shift=loans.first_due_shift(row["start_date"], date.today()))
        if am is None:
            return JSONResponse(
                {"detail": "Mensualité trop faible — le crédit ne s'amortit jamais"},
                status_code=400)
    finally:
        conn.close()
    return {"months_left": am["months_left"], "rows": am["rows"]}


@router.post("/api/loans/{lid}/recompute")
async def loan_recompute(lid: int, request: Request):
    """Valeur théorique du restant au jour J (mensualités régulières depuis
    la date de départ) + écart vs le restant déclaré — l'utilisateur choisit
    d'appliquer ou non (jamais d'écriture ici)."""
    u = _need(request)
    conn = db()
    try:
        row = conn.execute(
            "SELECT id, principal_remaining FROM loans WHERE id=? AND owner=?",
            (lid, u["username"]),
        ).fetchone()
        if row is None:
            return JSONResponse({"detail": "Crédit introuvable"}, status_code=404)
        theo = loans.theoretical_remaining(conn, lid)
        if theo is None:
            return JSONResponse(
                {"detail": "Recalcul impossible — vérifiez la date de départ et la mensualité"},
                status_code=400)
        declared = row["principal_remaining"] or 0
    finally:
        conn.close()
    _audit(u["username"], "Recalcul de crédit", f"#{lid} théorique {theo} vs {declared}")
    return {"declared_remaining": round(declared, 2),
            "theoretical_remaining": theo,
            "delta": round(theo - declared, 2)}
