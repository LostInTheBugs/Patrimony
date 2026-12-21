"""family — routes extraites de src/app.py a l'identique (etape 8, refactor P3e). Decorateurs @app -> @router ; corps inchanges. Helpers deplaces avec elles : _latest_valuations, _member_totals, _txn_summary."""

import sqlite3

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from src import vault
from src.config import MIN_PASSWORD_LEN, USERNAME_RE
from src.db import db
from src.models import FamilyIn, FamilyPwdIn
from src.security import _audit, _audit_mode_cache, _hash, _need


router = APIRouter()


def _member_totals(conn: sqlite3.Connection, username: str) -> dict:
    """Total valeur + coût d'un membre (standard uniquement — jamais appelé pour protected)."""
    rows = conn.execute("SELECT id, cost_basis FROM accounts WHERE owner=? AND active=1", (username,)).fetchall()
    latest = _latest_valuations(conn)
    txns = _txn_summary(conn)
    value = cost = 0.0
    for r in rows:
        l = latest.get(r["id"])
        if l:
            value += l["value"]
        t = txns.get(r["id"])
        cost += (t["cost"] if t else (r["cost_basis"] or 0.0))
    return {"total_value": round(value, 2), "total_cost": round(cost, 2)}


@router.get("/api/family")
async def family_list(request: Request):
    u = _need(request)
    if u["role"] != "admin":
        return JSONResponse({"detail": "Administrateur requis"}, status_code=403)
    conn = db()
    rows = conn.execute(
        "SELECT username, display_name, role, mode, created_at FROM users ORDER BY created_at, username"
    ).fetchall()
    out = []
    for r in rows:
        d = {k: r[k] for k in r.keys()}
        if r["username"] == u["username"]:
            d["is_self"] = True
            d["totals"] = None
        else:
            d["is_self"] = False
            if r["mode"] == "protected":
                d["totals"] = None  # invisibles par conception
            else:
                d["totals"] = _member_totals(conn, r["username"])
        out.append(d)
    conn.close()
    return {"members": out}


@router.post("/api/family")
async def family_create(body: FamilyIn, request: Request):
    u = _need(request)
    if u["role"] != "admin":
        return JSONResponse({"detail": "Administrateur requis"}, status_code=403)
    username = body.username.strip().lower()
    if not USERNAME_RE.match(username):
        return JSONResponse({"detail": "Nom d'utilisateur invalide (3-32 : a-z 0-9 . _ -)"}, status_code=400)
    if body.mode not in ("standard", "protected"):
        return JSONResponse({"detail": "Mode invalide"}, status_code=400)
    if len(body.password) < MIN_PASSWORD_LEN:
        return JSONResponse(
            {"detail": f"Mot de passe trop court (min. {MIN_PASSWORD_LEN} caractères)"}, status_code=400
        )
    conn = db()
    if conn.execute("SELECT username FROM users WHERE username=?", (username,)).fetchone():
        conn.close()
        return JSONResponse({"detail": "Ce nom d'utilisateur existe déjà"}, status_code=400)
    conn.execute(
        "INSERT INTO users (username, password, display_name, role, mode, must_change)"
        " VALUES (?,?,?, 'member', ?, ?)",
        (username, _hash(body.password), (body.display_name.strip() or username),
         body.mode, 1 if body.mode == "protected" else 0),
    )
    conn.commit()
    conn.close()
    _audit_mode_cache.pop(username, None)  # le mode est figé à la création
    _audit(u["username"], "Création de membre", f"{username} ({body.mode})")
    return {"ok": True, "username": username}


@router.post("/api/family/{username}/reset-password")
async def family_reset_password(username: str, body: FamilyPwdIn, request: Request):
    u = _need(request)
    if u["role"] != "admin":
        return JSONResponse({"detail": "Administrateur requis"}, status_code=403)
    uname = username.strip().lower()
    if uname == u["username"]:
        return JSONResponse({"detail": "Impossible sur votre propre compte"}, status_code=400)
    conn = db()
    row = conn.execute("SELECT mode FROM users WHERE username=?", (uname,)).fetchone()
    if row is None:
        conn.close()
        return JSONResponse({"detail": "Membre introuvable"}, status_code=404)
    if row["mode"] == "protected":
        conn.close()
        return JSONResponse(
            {"detail": "Compte protégé : réinitialisation impossible par conception."}, status_code=403
        )
    if len(body.password) < MIN_PASSWORD_LEN:
        conn.close()
        return JSONResponse(
            {"detail": f"Mot de passe trop court (min. {MIN_PASSWORD_LEN} caractères)"}, status_code=400
        )
    conn.execute("UPDATE users SET password=? WHERE username=?", (_hash(body.password), uname))
    conn.execute("DELETE FROM sessions WHERE username=?", (uname,))  # déconnecte l'ancien
    conn.commit()
    conn.close()
    _audit(u["username"], "Réinitialisation du mot de passe d'un membre", uname)
    return {"ok": True}


@router.delete("/api/family/{username}")
async def family_delete(username: str, request: Request):
    u = _need(request)
    if u["role"] != "admin":
        return JSONResponse({"detail": "Administrateur requis"}, status_code=403)
    uname = username.strip().lower()
    if uname == u["username"]:
        return JSONResponse({"detail": "Impossible sur votre propre compte"}, status_code=400)
    conn = db()
    row = conn.execute("SELECT username FROM users WHERE username=?", (uname,)).fetchone()
    if row is None:
        conn.close()
        return JSONResponse({"detail": "Membre introuvable"}, status_code=404)
    # ferme un éventuel coffre ouvert (suppression = destruction des données chiffrées)
    vault.unregister(uname)
    conn.execute("DELETE FROM sessions WHERE username=?", (uname,))
    conn.execute("DELETE FROM users WHERE username=?", (uname,))  # cascade : vaults
    conn.execute("DELETE FROM cf_operations WHERE owner=?", (uname,))
    conn.execute("DELETE FROM cf_projects WHERE owner=?", (uname,))
    conn.execute("DELETE FROM cf_platforms WHERE owner=?", (uname,))
    conn.execute("DELETE FROM tco_imputations WHERE owner=?", (uname,))
    conn.execute("DELETE FROM tco_items WHERE owner=?", (uname,))
    conn.execute("DELETE FROM loc_payments WHERE owner=?", (uname,))
    conn.execute("DELETE FROM loc_contracts WHERE owner=?", (uname,))  # Locations & TCO v2026.09.058
    conn.execute("DELETE FROM goals WHERE owner=?", (uname,))  # Objectifs v2026.12.008
    conn.execute("DELETE FROM event_scenarios WHERE owner=?", (uname,))  # Événements 2026.12.026
    conn.execute("DELETE FROM anomaly_ignores WHERE owner=?", (uname,))  # Anomalies 2026.12.029
    conn.execute("DELETE FROM alert_prefs WHERE owner=?", (uname,))  # Alertes 2026.12.031
    conn.execute("DELETE FROM alert_state WHERE owner=?", (uname,))
    conn.execute("DELETE FROM loans WHERE owner=?", (uname,))  # module Crédits v2026.09.056
    conn.execute("DELETE FROM accounts WHERE owner=?", (uname,))  # cascade : valuations/transactions/règles
    conn.commit()
    conn.close()
    _audit_mode_cache.pop(uname, None)  # un recréé du même nom repart d'un mode propre
    _audit(u["username"], "Suppression de membre", uname)
    return {"ok": True}


def _latest_valuations(conn: sqlite3.Connection) -> dict[int, dict]:
    rows = conn.execute(
        "SELECT account_id, val_date, value, source FROM valuations v1 WHERE val_date ="
        " (SELECT MAX(val_date) FROM valuations v2 WHERE v2.account_id = v1.account_id)"
        " AND id = (SELECT MAX(id) FROM valuations v3 WHERE v3.account_id = v1.account_id"
        " AND v3.val_date = v1.val_date)"
    ).fetchall()
    return {r["account_id"]: {"date": r["val_date"], "value": r["value"], "source": r["source"]} for r in rows}


def _txn_summary(conn: sqlite3.Connection) -> dict[int, dict]:
    rows = conn.execute(
        "SELECT account_id,"
        "  SUM(CASE WHEN kind IN ('deposit','income') THEN amount ELSE 0 END) AS inflow,"
        "  SUM(CASE WHEN kind='withdrawal' THEN amount ELSE 0 END) AS outflow,"
        "  SUM(CASE WHEN kind='income' THEN amount ELSE 0 END) AS income,"
        "  COUNT(*) AS n"
        " FROM transactions GROUP BY account_id"
    ).fetchall()
    return {
        r["account_id"]: {
            "has_tx": True,
            "cost": round((r["inflow"] or 0) - (r["outflow"] or 0), 2),
            "income": r["income"] or 0.0,
            "n": r["n"],
        }
        for r in rows
    }
