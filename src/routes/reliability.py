"""Fiabilité des données — route HTTP (R2, SPEC-fiabilite.md §2).

GET /api/reliability?family=0&member= — même authentification/périmètre que
/api/review (_need + _visible_owners, `conn` fermée dans finally). Moteur :
src.reliability.data_health (domaine pur, connexion passée en paramètre).
Lecture seule : aucune écriture en base, aucun appel réseau.
"""
from datetime import date

from fastapi import APIRouter, Request
from src.db import db
from src.reliability import data_health
from src.security import _need, _visible_owners

router = APIRouter()


@router.get("/api/reliability")
async def reliability(request: Request, family: int = 0, member: str = ""):
    """Fraîcheur des données par compte : statut (ok/warn/stale/missing),
    origine (auto/manuel), dernière valorisation, devises et taux périmés,
    symboles de prix absents/vieux et sauts de valorisation suspects.
    `score` = % de valeur EUR sur des comptes à jour."""
    u = _need(request)
    today = date.today()
    conn = db()
    try:
        owners = _visible_owners(conn, u, bool(family), member or None)
        return data_health(conn, owners, today=today)
    finally:
        conn.close()
