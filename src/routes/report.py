"""Rapport annuel PDF — route (2026.12.036).

GET /api/report/annual?year=AAAA&family=0&member= — PDF « Bilan patrimonial »
de l'année (bilan, flux du foyer, frais, objectifs ; moteur src.annual_report,
lecture seule). Même authentification et même périmètre que /api/review
(_need + _visible_owners). year défaut = année courante (arrêtée à aujourd'hui) ;
2000 ≤ year ≤ année courante. Erreurs : 400 + {"detail": …} en français.
"""
from datetime import date

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

from src import annual_report as engine
from src.config import VERSION
from src.db import db
from src.routes.system import _get_settings
from src.security import _audit, _need, _visible_owners

router = APIRouter()


@router.get("/api/report/annual")
async def annual_report(request: Request, year: str = "", family: int = 0, member: str = ""):
    u = _need(request)
    today = date.today()
    y = today.year
    if year.strip():
        if not year.strip().isdigit():
            return JSONResponse({"detail": "Date invalide"}, status_code=400)
        y = int(year)
    if not (engine.MIN_YEAR <= y <= today.year):
        return JSONResponse({"detail": "Date invalide"}, status_code=400)
    conn = db()
    try:
        owners = _visible_owners(conn, u, bool(family), member or None)
        fam = owners if member else _visible_owners(conn, u, True, None)
        settings = _get_settings(conn, owners[0] if member else u["username"])
        scope = "member" if member else ("family" if len(owners) > 1 else "self")
        rep = engine.build_report(conn, owners, y, settings, today=today,
                                  family_owners=fam, scope=scope, version=VERSION)
    finally:
        conn.close()
    data = engine.render_pdf(rep)
    _audit(u["username"], "Rapport annuel PDF", str(y))
    return Response(data, media_type="application/pdf", headers={
        "Content-Disposition": f'attachment; filename="{engine.filename(y)}"',
        "Cache-Control": "no-store"})
