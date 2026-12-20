"""Tableau des anomalies — routes (2026.12.029).

GET /api/anomalies?family=0&member=&ignored=0 — toutes les anomalies du
périmètre (moteur src.anomalies, lecture seule) : données périmées ou figées,
variations inexpliquées, doublons, incohérences, écarts prévu / réel, frais
élevés, allocation hors bande. Périmètre : _visible_owners (soi ; l'admin et
les membres « standard » en vue famille ; un membre consulté par l'admin).
Les anomalies marquées normales sont celles de l'utilisateur connecté (ou du
membre consulté) ; ``ignored=1`` les renvoie aussi, avec ``ignored: true``.

POST /api/anomalies/ignore {key, ignored} — marque une anomalie comme normale
(ignored=true) ou la fait revenir (false), pour l'utilisateur connecté.
Erreurs : 400 + {"detail": …} en français.
"""
from datetime import date

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from src import allocation
from src import anomalies as engine
from src.db import db
from src.routes.system import _get_settings
from src.security import _audit, _need, _visible_owners

router = APIRouter()
MAX_KEY = 300
MAX_IGNORES = 2000


class IgnoreIn(BaseModel):
    key: str
    ignored: bool = True


@router.get("/api/anomalies")
async def get_anomalies(request: Request, family: int = 0, member: str = "", ignored: int = 0):
    u = _need(request)
    conn = db()
    try:
        owners = _visible_owners(conn, u, bool(family), member or None)
        who = owners[0] if member else u["username"]
        fam = bool(family) and not member and u["role"] == "admin"
        settings = _get_settings(conn, who)
        cfg = allocation.load_config(conn, who, fam)
        keys = {r["akey"] for r in conn.execute(
            "SELECT akey FROM anomaly_ignores WHERE owner=?", (who,))}
        out = engine.scan(conn, owners, settings, cfg, today=date.today(), ignored=keys,
                          show_ignored=bool(ignored))
        out["editable"] = not member
        return out
    finally:
        conn.close()


@router.post("/api/anomalies/ignore")
async def ignore_anomaly(body: IgnoreIn, request: Request):
    u = _need(request)
    key = (body.key or "").strip()
    if not key or len(key) > MAX_KEY or ":" not in key:
        return JSONResponse({"detail": "Anomalie invalide"}, status_code=400)
    conn = db()
    try:
        if body.ignored:
            n = conn.execute("SELECT COUNT(*) FROM anomaly_ignores WHERE owner=?",
                             (u["username"],)).fetchone()[0]
            if n >= MAX_IGNORES:
                return JSONResponse({"detail": f"{MAX_IGNORES} anomalies ignorées au plus"},
                                    status_code=400)
            conn.execute("INSERT OR IGNORE INTO anomaly_ignores (owner, akey) VALUES (?,?)",
                         (u["username"], key))
        else:
            conn.execute("DELETE FROM anomaly_ignores WHERE owner=? AND akey=?",
                         (u["username"], key))
        conn.commit()
    finally:
        conn.close()
    _audit(u["username"], "Anomalie marquée normale" if body.ignored else "Anomalie réactivée",
           key.split(":", 1)[0])
    return {"ok": True}
