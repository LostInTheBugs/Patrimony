"""Alertes — routes (2026.12.033).

GET  /api/alerts?brief=0        alertes de l'utilisateur connecté (moteur
                                src.alerts) : anomalies selon la gravité
                                réglée, échéances, écarts d'allocation ;
                                chacune marquée ``new`` si apparue depuis la
                                dernière lecture. ``brief=1`` : compteurs et 5
                                premières nouvelles seulement (cloche).
POST /api/alerts/read           tout marquer comme lu.
POST /api/alerts/dismiss {key, dismissed}
                                « C'est normal » (même table que le tableau
                                des anomalies : anomaly_ignores).
GET  /api/alerts/prefs          réglages ; PUT pour les enregistrer.
POST /api/alerts/test {…prefs}  envoie un message de test à l'adresse donnée.

Les alertes sont personnelles : périmètre = soi (et toute la famille pour
l'admin qui coche « famille ») ; la vue d'un membre n'a pas de cloche.
Erreurs : 400 + {"detail": …} en français.
"""
from datetime import date

from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from src import alerts as engine
from src.db import db
from src.security import _audit, _need

router = APIRouter()
MAX_KEY = 300
MAX_IGNORES = 2000
BRIEF_ITEMS = 5


class DismissIn(BaseModel):
    key: str
    dismissed: bool = True


def _prefs_out(conn, u) -> dict:
    p = engine.load_prefs(conn, u["username"])
    return {**p, "external": u["mode"] == "standard", "admin": u["role"] == "admin",
            "due_days_allowed": list(engine.DUE_DAYS), "formats": list(engine.FORMATS)}


@router.get("/api/alerts")
async def get_alerts(request: Request, brief: int = 0):
    u = _need(request)
    conn = db()
    try:
        prefs = engine.load_prefs(conn, u["username"])
        items, errors, owners = engine.scan_owner(conn, u, prefs, today=date.today())
        conn.commit()
        m = engine.marks(conn, u["username"])
        out = {"today": date.today().isoformat(), **engine.summarize(items),
               "read_at": m["read_at"], "errors": errors}
        if brief:
            out["items"] = [x for x in items if x["new"]][:BRIEF_ITEMS]
            out["browser"] = prefs["browser"]
        else:
            from src.household import _members
            out["items"] = items
            out["members"] = _members(conn, owners)
            out["prefs"] = _prefs_out(conn, u)
        return out
    finally:
        conn.close()


@router.post("/api/alerts/read")
async def read_alerts(request: Request):
    u = _need(request)
    conn = db()
    try:
        when = engine.mark_read(conn, u["username"])
        conn.commit()
    finally:
        conn.close()
    return {"ok": True, "read_at": when}


@router.post("/api/alerts/dismiss")
async def dismiss_alert(body: DismissIn, request: Request):
    u = _need(request)
    key = (body.key or "").strip()
    if not key or len(key) > MAX_KEY or ":" not in key:
        return JSONResponse({"detail": "Alerte invalide"}, status_code=400)
    conn = db()
    try:
        if body.dismissed:
            n = conn.execute("SELECT COUNT(*) FROM anomaly_ignores WHERE owner=?",
                             (u["username"],)).fetchone()[0]
            if n >= MAX_IGNORES:
                return JSONResponse({"detail": f"{MAX_IGNORES} alertes masquées au plus"},
                                    status_code=400)
            conn.execute("INSERT OR IGNORE INTO anomaly_ignores (owner, akey) VALUES (?,?)",
                         (u["username"], key))
        else:
            conn.execute("DELETE FROM anomaly_ignores WHERE owner=? AND akey=?",
                         (u["username"], key))
        conn.commit()
    finally:
        conn.close()
    _audit(u["username"], "Alerte masquée" if body.dismissed else "Alerte réactivée",
           key.split(":", 1)[0])
    return {"ok": True}


@router.get("/api/alerts/prefs")
async def get_prefs(request: Request):
    u = _need(request)
    conn = db()
    try:
        return _prefs_out(conn, u)
    finally:
        conn.close()


@router.put("/api/alerts/prefs")
async def put_prefs(request: Request):
    u = _need(request)
    try:
        body = await request.json()
    except ValueError:
        return JSONResponse({"detail": "JSON invalide"}, status_code=400)
    if not isinstance(body, dict):
        return JSONResponse({"detail": "JSON invalide"}, status_code=400)
    prefs, err = engine.validate_prefs(body)
    if err:
        return JSONResponse({"detail": err}, status_code=400)
    if u["mode"] != "standard":
        prefs["webhook_url"] = ""  # compte protégé : rien ne sort de l'app
    if u["role"] != "admin":
        prefs["family"] = False
    conn = db()
    try:
        old = engine.load_prefs(conn, u["username"])
        engine.save_prefs(conn, u["username"], prefs)
        if prefs["webhook_url"] != old["webhook_url"]:
            # nouvelle adresse : récapitulatif des alertes en cours au prochain
            # passage, puis seulement les nouvelles
            conn.execute("UPDATE alert_prefs SET notified_at=NULL, scanned_at=NULL WHERE owner=?",
                         (u["username"],))
        conn.commit()
        out = _prefs_out(conn, u)
    finally:
        conn.close()
    _audit(u["username"], "Réglages des alertes", "notification externe" if prefs["webhook_url"] else "")
    return out


@router.post("/api/alerts/test")
async def test_webhook(request: Request):
    u = _need(request)
    if u["mode"] != "standard":
        return JSONResponse({"detail": "Non disponible pour les comptes protégés"}, status_code=400)
    try:
        body = await request.json()
    except ValueError:
        return JSONResponse({"detail": "JSON invalide"}, status_code=400)
    prefs, err = engine.validate_prefs(body if isinstance(body, dict) else {})
    if err:
        return JSONResponse({"detail": err}, status_code=400)
    if not prefs["webhook_url"]:
        return JSONResponse({"detail": "Aucune adresse de notification"}, status_code=400)
    err = await run_in_threadpool(engine.send_test, prefs)
    if err:
        return JSONResponse({"detail": f"Envoi impossible : {err}"}, status_code=400)
    return {"ok": True}
