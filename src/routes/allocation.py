"""Allocation cible du patrimoine — routes (2026.12.025).

GET /api/allocation?family=0&member=&invest=0 — répartition actuelle, écarts à
la cible, plan d'apport et historique (moteur src.allocation, lecture seule).
Périmètre : _visible_owners (soi, l'admin et les membres « standard » en vue
famille, ou un membre consulté par l'admin, qui voit alors SES cibles).

PUT /api/allocation {family, targets: {classe: %}, excluded: [classes], band} —
enregistre la cible de l'utilisateur connecté (vue personnelle, ou vue famille
pour l'admin). Erreurs : 400 + {"detail": …} en français.
"""
from datetime import date

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from src import allocation as engine
from src.db import db
from src.security import _audit, _need, _visible_owners

router = APIRouter()


class AllocationIn(BaseModel):
    family: int = 0
    targets: dict[str, float] = {}
    excluded: list[str] = []
    band: float = engine.DEFAULT_BAND


@router.get("/api/allocation")
async def get_allocation(request: Request, family: int = 0, member: str = "",
                         invest: float = 0):
    u = _need(request)
    conn = db()
    try:
        owners = _visible_owners(conn, u, bool(family), member or None)
        fam = bool(family) and not member and u["role"] == "admin"
        cfg_owner = owners[0] if member else u["username"]
        cfg = engine.load_config(conn, cfg_owner, fam)
        invest = max(0.0, min(float(invest or 0), 100_000_000.0))
        out = engine.allocation(conn, owners, cfg, today=date.today(), invest=invest)
        out["family"] = fam
        return out
    finally:
        conn.close()


@router.put("/api/allocation")
async def put_allocation(body: AllocationIn, request: Request):
    u = _need(request)
    if body.family and u["role"] != "admin":
        return JSONResponse({"detail": "La cible de la famille est réservée à l'administrateur."},
                            status_code=403)
    targets = {k: float(v) for k, v in (body.targets or {}).items() if v is not None and v != 0}
    excluded = list(dict.fromkeys(body.excluded or []))
    err = engine.validate(targets, excluded, float(body.band))
    if err:
        return JSONResponse({"detail": err}, status_code=400)
    conn = db()
    try:
        engine.save_config(conn, u["username"], bool(body.family), targets, excluded,
                           float(body.band))
        conn.commit()
    finally:
        conn.close()
    _audit(u["username"], "Allocation cible enregistrée",
           "famille" if body.family else "personnelle")
    return {"ok": True}
