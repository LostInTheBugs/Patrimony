"""Bilan mensuel « qu'est-ce qui a changé ? » — route HTTP (BM2, SPEC-bilan.md §2).

GET /api/review?ym=AAAA-MM&family=0&member= — même authentification/périmètre
que /api/evolution (_need + _visible_owners). Moteur : src.review.monthly_review
(domaine pur, connexion passée en paramètre). ym défaut = mois courant (partiel).
"""
import re
from datetime import date

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from src.db import db
from src.reliability import debt_gap
from src.review import monthly_review
from src.security import _need, _visible_owners

router = APIRouter()

_YM_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


@router.get("/api/review")
async def review(request: Request, ym: str = "", family: int = 0, member: str = ""):
    """Variation du patrimoine NET entre la fin du mois précédent et la fin de
    `ym` : moteurs additifs (versements, retraits, dépenses, revenus, effet
    marché, effet change, dettes), détail par compte et par prêt. Invariant :
    somme(drivers) == net.end − net.prev. Montants en EUR sauf devise native
    indiquée (txs[].amount, vals[].value, `ccy`)."""
    u = _need(request)
    today = date.today()
    if not ym:
        ym = f"{today.year:04d}-{today.month:02d}"
    if not _YM_RE.match(ym):
        return JSONResponse({"detail": "Mois invalide — format attendu AAAA-MM."},
                            status_code=400)
    y, m = int(ym[:4]), int(ym[5:7])
    if (y, m) < (2000, 1):
        return JSONResponse({"detail": "Mois hors périmètre — 2000-01 au minimum."},
                            status_code=400)
    if (y, m) > (today.year, today.month):
        return JSONResponse({"detail": "Mois dans le futur — mois courant au maximum."},
                            status_code=400)
    conn = db()
    try:
        owners = _visible_owners(conn, u, bool(family), member or None)
        rv = monthly_review(conn, owners, ym, today=today)
        if rv["partial"]:   # mois en cours : écart de dettes avec le Tableau de bord
            rv["debt_gap"] = debt_gap(conn, owners, rv, today)
        return rv
    finally:
        conn.close()
