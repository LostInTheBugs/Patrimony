"""Rapprochement prévu / réalisé — route HTTP (2026.12.027).

GET /api/reconcile?months=6&family=0&member= — même authentification et même
périmètre que /api/household (_need + _visible_owners : soi, ou l'admin et les
membres « standard » en vue famille, ou un membre consulté par l'admin).
Moteur : src.reconcile.reconcile_flows (lecture seule, aucun appel réseau).
L'ajustement d'une règle passe par PUT /api/income-rules/{id} (titulaire seul).
"""
from datetime import date

from fastapi import APIRouter, Request

from src.db import db
from src.reconcile import DEFAULT_MONTHS, reconcile_flows
from src.security import _need, _visible_owners

router = APIRouter()


@router.get("/api/reconcile")
async def reconcile(request: Request, months: int = DEFAULT_MONTHS, family: int = 0,
                    member: str = ""):
    """Échéances prévues (règles, crédits) rapprochées des opérations saisies :
    écarts par mois et par poste, opérations imprévues, montants à ajuster."""
    u = _need(request)
    conn = db()
    try:
        owners = _visible_owners(conn, u, bool(family), member or None)
        return reconcile_flows(conn, owners, today=date.today(), months=months)
    finally:
        conn.close()
