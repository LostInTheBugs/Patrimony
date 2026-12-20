"""Simulations de grands événements — routes (2026.12.026).

GET /api/events/simulate?s=<JSON {events, overrides, horizon_years}>&family=&member=
— GET pour rester disponible en vue membre (lecture seule) — compare la trajectoire du patrimoine avec et sans le scénario (moteur
src.events, lecture seule). Périmètre : _visible_owners (soi ; l'admin et les
membres « standard » en vue famille ; un membre consulté par l'admin).
Hypothèses FIRE lues dans les réglages de l'utilisateur connecté (ou du
membre consulté). Les objectifs actifs du périmètre sont évalués
(src.events.goal_impact).

GET/POST /api/events/scenarios, PUT/DELETE /api/events/scenarios/{id} —
scénarios enregistrés de l'utilisateur connecté (table event_scenarios,
payload JSON). Erreurs : 400/404 + {"detail": …} en français.
"""
import json
from datetime import date

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from src import events as engine
from src.db import db
from src.goals import goal_progress
from src.routes.system import _get_settings
from src.security import _audit, _need, _visible_owners

router = APIRouter()
MAX_SCENARIOS = 50


class ScenarioIn(BaseModel):
    name: str
    events: list[dict] = []
    overrides: dict = {}
    horizon_years: int = engine.DEFAULT_HORIZON


def _bad(msg: str, code: int = 400) -> JSONResponse:
    return JSONResponse({"detail": msg}, status_code=code)


def _today_ym() -> str:
    t = date.today()
    return f"{t.year:04d}-{t.month:02d}"


@router.get("/api/events/simulate")
async def simulate(request: Request, s: str = "{}", family: int = 0, member: str = ""):
    u = _need(request)
    if len(s) > 20_000:
        return _bad("Scénario trop volumineux.")
    try:
        sc = json.loads(s or "{}")
        if not isinstance(sc, dict):
            raise ValueError
        horizon = int(sc.get("horizon_years") or engine.DEFAULT_HORIZON)
        overrides = sc.get("overrides") or {}
        if not isinstance(overrides, dict):
            raise ValueError
    except (ValueError, TypeError):
        return _bad("Scénario illisible.")
    err, evs = engine.validate(sc.get("events") or [], horizon, overrides, _today_ym())
    if err:
        return _bad(err)
    conn = db()
    try:
        owners = _visible_owners(conn, u, bool(family), member or None)
        settings = _get_settings(conn, owners[0] if member else u["username"])
        start = engine.baseline(conn, owners, settings, today=date.today())
        out = engine.simulate(start, evs, horizon, overrides)
        # objectifs actifs : mêmes objectifs et mêmes périmètres que GET /api/goals
        fam = bool(family) and not member and u["role"] == "admin"
        listed = _visible_owners(conn, u, member=member or None)
        ph = ",".join("?" * len(listed))
        q = f"SELECT * FROM goals WHERE active=1 AND owner IN ({ph})"
        goals = []
        for g in conn.execute(q + " ORDER BY target_date IS NULL, target_date, id", listed):
            g = dict(g)
            g_owners = (_visible_owners(conn, u, True, None)
                        if g["family"] and not member else [g["owner"]])
            imp = engine.goal_impact(goal_progress(conn, g, g_owners, settings), out)
            if imp is not None:
                goals.append(imp)
        out.pop("_runs", None)
        out["goals"] = goals
        out["baseline"] = start
        out["family"] = fam
        return out
    finally:
        conn.close()


def _payload(body: ScenarioIn) -> tuple[str | None, str]:
    name = (body.name or "").strip()
    if not name:
        return "Le nom du scénario est obligatoire.", ""
    if len(name) > 80:
        return "Le nom du scénario ne doit pas dépasser 80 caractères.", ""
    err, evs = engine.validate(body.events, body.horizon_years, body.overrides,
                               _today_ym(), past_ok=True)
    if err:
        return err, ""
    ov = {k: float(v) for k, v in (body.overrides or {}).items() if v is not None}
    return None, json.dumps({"events": evs, "overrides": ov,
                             "horizon_years": body.horizon_years}, ensure_ascii=False)


def _row(r) -> dict:
    try:
        p = json.loads(r["payload"] or "{}")
    except ValueError:
        p = {}
    return {"id": r["id"], "name": r["name"], "events": p.get("events") or [],
            "overrides": p.get("overrides") or {},
            "horizon_years": p.get("horizon_years") or engine.DEFAULT_HORIZON,
            "created_at": r["created_at"], "updated_at": r["updated_at"]}


@router.get("/api/events/scenarios")
async def list_scenarios(request: Request):
    u = _need(request)
    conn = db()
    try:
        rows = conn.execute("SELECT * FROM event_scenarios WHERE owner=? ORDER BY name, id",
                            (u["username"],)).fetchall()
        return {"scenarios": [_row(r) for r in rows],
                "types": {t: [f[0] for f in engine.FIELDS[t]] for t in engine.TYPES},
                "horizons": list(engine.HORIZONS), "max_events": engine.MAX_EVENTS}
    finally:
        conn.close()


@router.post("/api/events/scenarios")
async def create_scenario(body: ScenarioIn, request: Request):
    u = _need(request)
    err, payload = _payload(body)
    if err:
        return _bad(err)
    conn = db()
    try:
        n = conn.execute("SELECT COUNT(*) FROM event_scenarios WHERE owner=?",
                         (u["username"],)).fetchone()[0]
        if n >= MAX_SCENARIOS:
            return _bad(f"Vous avez déjà {MAX_SCENARIOS} scénarios enregistrés.")
        cur = conn.execute("INSERT INTO event_scenarios (owner, name, payload) VALUES (?,?,?)",
                           (u["username"], body.name.strip(), payload))
        conn.commit()
        sid = cur.lastrowid
    finally:
        conn.close()
    _audit(u["username"], "Scénario d'événements créé", body.name.strip())
    return {"ok": True, "id": sid}


@router.put("/api/events/scenarios/{sid}")
async def update_scenario(sid: int, body: ScenarioIn, request: Request):
    u = _need(request)
    err, payload = _payload(body)
    if err:
        return _bad(err)
    conn = db()
    try:
        cur = conn.execute(
            "UPDATE event_scenarios SET name=?, payload=?, updated_at=datetime('now')"
            " WHERE id=? AND owner=?", (body.name.strip(), payload, sid, u["username"]))
        conn.commit()
        if not cur.rowcount:
            return _bad("Scénario introuvable.", 404)
    finally:
        conn.close()
    _audit(u["username"], "Scénario d'événements modifié", body.name.strip())
    return {"ok": True}


@router.delete("/api/events/scenarios/{sid}")
async def delete_scenario(sid: int, request: Request):
    u = _need(request)
    conn = db()
    try:
        r = conn.execute("SELECT name FROM event_scenarios WHERE id=? AND owner=?",
                         (sid, u["username"])).fetchone()
        if r is None:
            return _bad("Scénario introuvable.", 404)
        conn.execute("DELETE FROM event_scenarios WHERE id=?", (sid,))
        conn.commit()
    finally:
        conn.close()
    _audit(u["username"], "Scénario d'événements supprimé", r["name"])
    return {"ok": True}
