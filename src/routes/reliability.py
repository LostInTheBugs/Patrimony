"""Fiabilité des données — route HTTP (R2, SPEC-fiabilite.md §2).

GET /api/reliability?family=0&member= — même authentification/périmètre que
/api/review (_need + _visible_owners, `conn` fermée dans finally). Moteur :
src.reliability.data_health (domaine pur, connexion passée en paramètre).
Lecture seule : aucune écriture en base, aucun appel réseau.
"""
from datetime import date

from fastapi import APIRouter, Request
from src.db import db
from src.reliability import cross_check, data_health, estimates
from src.routes.system import _get_settings
from src.security import _need, _visible_owners

router = APIRouter()


@router.get("/api/reliability")
async def reliability(request: Request, family: int = 0, member: str = "", details: int = 0):
    """Fraîcheur des données par compte : statut (ok/warn/stale/missing),
    origine (auto/manuel), dernière valorisation, devises et taux périmés,
    symboles de prix absents/vieux et sauts de valorisation suspects.
    `score` = % de valeur EUR sur des comptes à jour. `details=1` ajoute les chiffres
    voisins qui diffèrent d'une page à l'autre (`cross_check`) et les
    chiffres estimés avec leurs limites (`estimates`)."""
    u = _need(request)
    today = date.today()
    conn = db()
    try:
        owners = _visible_owners(conn, u, bool(family), member or None)
        out = data_health(conn, owners, today=today)
        if details:
            st = _get_settings(conn, owners[0] if member else u["username"])
            out["cross_check"] = cross_check(conn, owners, today=today)
            out["estimates"] = estimates(conn, owners, st, today=today)
        return out
    finally:
        conn.close()
