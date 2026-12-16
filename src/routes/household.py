"""Flux de trésorerie du foyer — route HTTP (2026.12.022).

GET /api/household?family=0&member=&loans=1 — même authentification et même
périmètre que /api/reliability (_need + _visible_owners : soi, ou l'admin et les
membres « standard » en vue famille, ou un membre consulté par l'admin).
Moteur : src.household.household_flows (lecture seule, aucun appel réseau).
"""
from datetime import date

from fastapi import APIRouter, Request

from src.db import db
from src.household import household_flows
from src.security import _need, _visible_owners

router = APIRouter()


@router.get("/api/household")
async def household(request: Request, family: int = 0, member: str = "", loans: int = 1):
    """Revenus, dépenses, mensualités de crédit et capacité d'épargne du foyer :
    12 mois réalisés + 12 mois prévus, par membre et par poste."""
    u = _need(request)
    conn = db()
    try:
        owners = _visible_owners(conn, u, bool(family), member or None)
        return household_flows(conn, owners, today=date.today(), include_loans=bool(loans))
    finally:
        conn.close()
