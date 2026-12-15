"""Paramètres → Automatisation (2026.12.017) : activation et fréquence des
rafraîchissements automatiques par source (wallets crypto, cours).

Base principale uniquement (db_main) : la boucle de fond ne voit pas les
coffres des comptes protégés, qui n'ont donc pas d'automatisation."""
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from src import automation
from src.db import db_main
from src.security import _need_main

router = APIRouter()


def _protected(u) -> JSONResponse | None:
    if u["mode"] == "protected":
        return JSONResponse(
            {"detail": "Automatisation indisponible pour un compte protégé"},
            status_code=409)
    return None


@router.get("/api/automation")
async def get_automation(request: Request):
    u = _need_main(request)
    if (r := _protected(u)) is not None:
        return r
    conn = db_main()
    try:
        return automation.status(conn, u["username"])
    finally:
        conn.close()


@router.put("/api/automation")
async def put_automation(request: Request):
    u = _need_main(request)
    if (r := _protected(u)) is not None:
        return r
    try:
        body = await request.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        return JSONResponse({"detail": "Corps JSON attendu"}, status_code=400)
    body = body.get("sources", body)
    if not isinstance(body, dict):
        return JSONResponse({"detail": "Corps JSON attendu"}, status_code=400)
    err = automation.validate(body)
    if err:
        return JSONResponse({"detail": err}, status_code=400)
    conn = db_main()
    try:
        automation.save_config(conn, u["username"], body)
        conn.commit()
        return automation.status(conn, u["username"])
    finally:
        conn.close()
