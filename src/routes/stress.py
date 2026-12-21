"""Stress tests du patrimoine — route (2026.12.031).

GET /api/stress?s=<JSON {shocks: {classe: %}, rate_pts, variable: [ids crédits]}>&family=&member=
— GET pour rester disponible en vue membre (lecture seule). Applique un choc
instantané (baisse des marchés par classe d'actifs, hausse des taux sur les
crédits cochés « taux variable ») à la situation actuelle et renvoie l'effet
sur le patrimoine net, les crédits et le budget (moteur src.stress, lecture
seule). Sans ``s`` : scénario prédéfini par défaut (krach boursier).
Périmètre : _visible_owners (soi ; l'admin et les membres « standard » en vue
famille ; un membre consulté par l'admin). Rendement FIRE lu dans les
réglages de l'utilisateur connecté (ou du membre consulté). Erreurs : 400 +
{"detail": …} en français.
"""
import json
from datetime import date

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from src import stress as engine
from src.db import db
from src.routes.system import _get_settings
from src.security import _need, _visible_owners

router = APIRouter()


@router.get("/api/stress")
async def get_stress(request: Request, s: str = "", family: int = 0, member: str = ""):
    u = _need(request)
    if len(s) > 10_000:
        return JSONResponse({"detail": "Scénario trop volumineux."}, status_code=400)
    if s.strip():
        try:
            sc = json.loads(s)
        except ValueError:
            return JSONResponse({"detail": "Scénario illisible."}, status_code=400)
    else:
        p = next(x for x in engine.PRESETS if x["key"] == engine.DEFAULT_PRESET)
        sc = {"shocks": p["shocks"], "rate_pts": p["rate_pts"]}
    err, sc = engine.validate(sc)
    if err:
        return JSONResponse({"detail": err}, status_code=400)
    conn = db()
    try:
        owners = _visible_owners(conn, u, bool(family), member or None)
        settings = _get_settings(conn, owners[0] if member else u["username"])
        out = engine.stress(conn, owners, settings, sc, today=date.today())
        out["family"] = bool(family) and not member and u["role"] == "admin"
        return out
    finally:
        conn.close()
