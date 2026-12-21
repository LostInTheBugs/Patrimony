"""Fiscalité prévisionnelle — route (2026.12.037).

GET /api/tax-forecast?year=&country=&opt=&family=0&member= — impôt estimé de
l'année civile (France / Luxembourg) sur les revenus et plus-values déjà
saisis, et projection au 31 décembre (moteur src.tax_forecast, lecture
seule). ``country`` (fr|lu|auto|none) = pays appliqué aux comptes sans pays
fiscal (auto : le plus fréquent parmi les comptes renseignés) ; ``opt=2op`` =
option globale pour le barème (France). Hypothèses du foyer : réglages
fiscaux du titulaire (ou du membre consulté). Erreurs : 400 + {"detail": …}.
"""
from datetime import date

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from src import tax_forecast as engine
from src.db import db
from src.routes.system import _get_settings
from src.security import _need, _visible_owners

router = APIRouter()


@router.get("/api/tax-forecast")
async def get_tax_forecast(request: Request, year: int = 0, country: str = "auto",
                           opt: str = "", family: int = 0, member: str = ""):
    u = _need(request)
    today = date.today()
    year = year or today.year
    if not (2000 <= year <= today.year):
        return JSONResponse({"detail": "Date invalide"}, status_code=400)
    if country not in ("auto", "none", "fr", "lu"):
        return JSONResponse({"detail": "Pays fiscal invalide (fr, lu ou vide)"}, status_code=400)
    if opt not in ("", "2op"):
        return JSONResponse({"detail": "Option invalide (2op|3cn)"}, status_code=400)
    conn = db()
    try:
        owners = _visible_owners(conn, u, bool(family), member or None)
        settings = _get_settings(conn, owners[0] if member else u["username"])
        dc = engine.guess_default_country(conn, owners) if country == "auto" else (
            "" if country == "none" else country)
        out = engine.forecast(conn, owners, settings, today=today, year=year,
                              default_country=dc, opt=opt)
        out["country_mode"] = country
        return out
    finally:
        conn.close()
