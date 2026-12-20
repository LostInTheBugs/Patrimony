"""Analyse des frais — routes (2026.12.028).

GET /api/fees?family=0&member=&years=20&ret= — coût annuel des frais par compte
et par nature, frais constatés sur 12 mois et impact sur ``years`` ans
(moteur src.fees, lecture seule). Périmètre : _visible_owners (soi, l'admin et
les membres « standard » en vue famille, ou un membre consulté par l'admin).
``ret`` = rendement brut annuel % ; vide = rendement FIRE des réglages.

PUT /api/fees/accounts/{id} {fees_pct, fund_fees_pct, fixed_fees} — enregistre
les taux d'un compte du titulaire connecté (null = effacé). Erreurs : 400/404 +
{"detail": …} en français.
"""
from datetime import date

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from src import fees as engine
from src.db import db
from src.routes.system import _get_settings
from src.security import _audit, _need, _visible_owners

router = APIRouter()


class FeesIn(BaseModel):
    fees_pct: float | None = None
    fund_fees_pct: float | None = None
    fixed_fees: float | None = None


@router.get("/api/fees")
async def get_fees(request: Request, family: int = 0, member: str = "",
                   years: int = engine.DEFAULT_YEARS, ret: str = ""):
    u = _need(request)
    conn = db()
    try:
        owners = _visible_owners(conn, u, bool(family), member or None)
        settings = _get_settings(conn, owners[0] if member else u["username"])
        try:
            rp = float(ret.replace(",", ".")) if ret.strip() else None
        except ValueError:
            return JSONResponse({"detail": "Rendement invalide"}, status_code=400)
        return engine.fee_analysis(conn, owners, settings, today=date.today(), years=years,
                                   return_pct=rp,
                                   editable_owner=None if member else u["username"])
    finally:
        conn.close()


@router.put("/api/fees/accounts/{aid}")
async def put_fees(aid: int, body: FeesIn, request: Request):
    u = _need(request)
    err = engine.validate(body.fees_pct, body.fund_fees_pct, body.fixed_fees)
    if err:
        return JSONResponse({"detail": err}, status_code=400)
    conn = db()
    try:
        row = conn.execute("SELECT name FROM accounts WHERE id=? AND owner=?",
                           (aid, u["username"])).fetchone()
        if row is None:
            return JSONResponse({"detail": "Actif introuvable"}, status_code=404)
        r4 = lambda v: round(v, 4) if v is not None else None  # noqa: E731
        conn.execute(
            "UPDATE accounts SET fees_pct=?, fund_fees_pct=?, fixed_fees=?,"
            " updated_at=datetime('now') WHERE id=? AND owner=?",
            (r4(body.fees_pct), r4(body.fund_fees_pct),
             round(body.fixed_fees, 2) if body.fixed_fees is not None else None,
             aid, u["username"]))
        conn.commit()
    finally:
        conn.close()
    _audit(u["username"], "Frais du compte enregistrés", row["name"])
    return {"ok": True}
