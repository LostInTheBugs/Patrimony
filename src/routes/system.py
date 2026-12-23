"""system — réglages, version, audit. Extrait de src/app.py (étape 3, refactor P3c). Code déplacé à l'identique (decorators @app.get/put -> @router.get/put). Le helper _get_settings voyage avec le router ; src/app.py le ré-importe (5 autres routes l'utilisent)."""
import os
import sqlite3

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from src.config import (
    ALL_SETTING_DEFAULTS,
    CF_LOSS_RANGES,
    FIRE_SETTING_RANGES,
    TAX_SETTING_CHOICES,
    TAX_SETTING_RANGES,
    VERSION,
)
from src.db import db, db_main
from src.models import SettingsIn
from src.security import _need

router = APIRouter()
SETTING_RANGES = {**FIRE_SETTING_RANGES, **TAX_SETTING_RANGES, **CF_LOSS_RANGES}


def _get_settings(conn: sqlite3.Connection, username: str) -> dict:
    """Réglages résolus (stockés sinon défauts documentés) : fiscal + FIRE."""
    rows = conn.execute(
        "SELECT key, value FROM settings WHERE member=?", (username,)
    ).fetchall()
    out = dict(ALL_SETTING_DEFAULTS)
    for r in rows:
        if r["key"] in out:
            out[r["key"]] = r["value"]
    return out


@router.get("/api/settings")
async def get_settings(request: Request):
    u = _need(request)
    conn = db()
    try:
        out = _get_settings(conn, u["username"])
    finally:
        conn.close()
    return out


@router.put("/api/settings")
async def put_settings(body: SettingsIn, request: Request):
    u = _need(request)
    vals = {
        "tax_tmi_lu": body.tax_tmi_lu,
        "tax_tmi_fr": body.tax_tmi_fr,
        "tax_married": body.tax_married,
        "tax_av_150k": body.tax_av_150k,
        "tax_substantial": body.tax_substantial,
        "tax_salary": body.tax_salary,
        "tax_salary_withheld": body.tax_salary_withheld,
        "tax_salary_country": body.tax_salary_country,
        "tax_parts": body.tax_parts,
        "tax_lu_class": body.tax_lu_class,
        "tax_rent_real": body.tax_rent_real,
        "fire_return": body.fire_return,
        "fire_inflation": body.fire_inflation,
        "fire_swr": body.fire_swr,
        "fire_birthyear": body.fire_birthyear,
        "cf_loss_1": body.cf_loss_1,
        "cf_loss_2": body.cf_loss_2,
        "cf_loss_3": body.cf_loss_3,
        "cf_loss_4": body.cf_loss_4,
    }
    for key, v in vals.items():
        if v is None:
            continue
        if key in SETTING_RANGES:
            lo, hi = SETTING_RANGES[key]
            if not lo <= v <= hi:
                return JSONResponse({"detail": f"Valeur {key} invalide ({lo}-{hi})"}, status_code=400)
        elif key in ("tax_tmi_lu", "tax_tmi_fr"):
            if v < 0 or v > 100:
                return JSONResponse({"detail": "Taux marginal invalide (0-100 %)"}, status_code=400)
        elif key in TAX_SETTING_CHOICES:
            ch = TAX_SETTING_CHOICES[key]
            if v not in ch:
                return JSONResponse({"detail": f"Valeur {key} invalide ({ch[0]}-{ch[-1]})"}, status_code=400)
        elif v not in (0, 1):
            return JSONResponse({"detail": "Valeur invalide (0 ou 1)"}, status_code=400)
    conn = db()
    try:
        for key, v in vals.items():
            if v is None:
                continue
            conn.execute(
                "INSERT INTO settings (member, key, value) VALUES (?,?,?)"
                " ON CONFLICT(member, key) DO UPDATE SET value=excluded.value",
                (u["username"], key, float(v)),
            )
        conn.commit()
    finally:
        conn.close()
    return {"ok": True}


@router.get("/api/version")
async def version():
    # disclaimer optionnel de la page de login (env DISCLAIMER, lu à la
    # demande : configurable par déploiement sans redémarrage)
    return {"version": VERSION, "disclaimer": (os.environ.get("DISCLAIMER") or "").strip() or None}


@router.get("/api/audit")
async def audit_list(request: Request, limit: int = 200):
    """Journal d'audit — admin uniquement. Méta-données : jamais de montants."""
    u = _need(request)
    if u["role"] != "admin":
        return JSONResponse({"detail": "Administrateur requis"}, status_code=403)
    limit = max(10, min(limit, 1000))
    conn = db_main()
    try:
        rows = conn.execute(
            "SELECT ts, username, action, detail FROM audit_log ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
    finally:
        conn.close()
    return {"events": [dict(r) for r in rows]}
