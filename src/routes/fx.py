"""fx — routes changes (rafraîchissement BCE, backfill historique). Extrait de src/app.py (étape 2, refactor P3c). Code déplacé à l'identique (decorators @app.post -> @router.post)."""
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from src import fx
from src.config import FX_SUPPORTED, YAHOO_UA
from src.db import db
from src.security import _audit, _need

router = APIRouter()


@router.post("/api/fx/refresh")
async def fx_refresh(request: Request):
    """Met à jour les taux de change (BCE). Appel réseau dans le threadpool
    (fetch sans connexion — les écritures restent dans le handler)."""
    u = _need(request)
    try:
        rates = await run_in_threadpool(fx.fetch_daily, YAHOO_UA)
    except Exception:
        rates = []
    if not rates:
        return JSONResponse({"detail": "BCE injoignable — réessayez plus tard"}, status_code=502)
    conn = db()
    try:
        n, day = fx.store_daily(conn, rates)
    finally:
        conn.close()
    if n == 0:
        return JSONResponse({"detail": "BCE injoignable — réessayez plus tard"}, status_code=502)
    _audit(u["username"], "Mise à jour des taux", f"{n} devises")
    return {"updated": n, "asof": day}
@router.post("/api/fx/history")
async def fx_history_backfill(request: Request):
    """Backfill idempotent des fins de mois BCE (conversions historiques
    exactes au lieu du repli 'taux le plus ancien'). ~8 Mo téléchargés une
    fois ; INSERT OR REPLACE, aucune donnée existante touchée."""
    u = _need(request)
    try:
        rates = await run_in_threadpool(fx.fetch_hist, YAHOO_UA)
    except Exception:
        rates = []
    if not rates:
        return JSONResponse({"detail": "BCE injoignable — réessayez plus tard"}, status_code=502)
    conn = db()
    try:
        months = fx.store_hist(conn, rates)
    finally:
        conn.close()
    _audit(u["username"], "Taux historiques", f"backfill {months} mois")
    return {"months": months, "currencies": FX_SUPPORTED[1:]}
