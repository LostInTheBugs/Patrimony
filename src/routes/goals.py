"""Objectifs patrimoniaux — routes /api/goals (SPEC-objectifs.md §3).

Suivi d'objectifs d'épargne (achat immobilier, épargne de précaution, FIRE…)
via le moteur pur src/goals.py. Conventions du module Crédits (routes/loans) :
_need (tout membre authentifié — les objectifs sont personnels), audit des
écritures après fermeture de la connexion (_audit), erreurs en JSONResponse
({"detail": …}, 400 validation / 404 introuvable), messages en français.

Hypothèses par défaut : clés fire_* résolues par _get_settings (stockées sinon
FIRE_SETTING_DEFAULTS, src/config.py) + frais mensuels src/goals.monthly_expenses.
"""

import sqlite3
from datetime import date

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from src.config import CLASS_KEYS
from src.db import db
from src.goals import KINDS, SCOPES, goal_progress, monthly_expenses
from src.models import GoalIn
from src.routes.system import _get_settings
from src.security import _audit, _need, _visible_owners

router = APIRouter()


def _goal_err(conn: sqlite3.Connection, body: GoalIn, u: sqlite3.Row) -> str | None:
    """Validation française d'un objectif — None si tout va bien.

    Nom obligatoire ≤ 80 caractères ; kind ∈ KINDS ; cible ≥ 0 et > 0 hors
    urgence/FIRE (cible calculée) ; date ISO valide ; scope ∈ SCOPES — classes
    non vides ⊂ CLASS_KEYS, comptes non vides et dans le périmètre vu ;
    apport 0..10 M ; rendement None ou −5..25 ; notes ≤ 500 ; family réservé
    admin.
    """
    if not (body.name or "").strip():
        return "Le nom de l'objectif est obligatoire."
    if len(body.name.strip()) > 80:
        return "Le nom de l'objectif ne doit pas dépasser 80 caractères."
    if body.kind not in KINDS:
        return f"Type d'objectif inconnu ({body.kind})."
    if body.target_amount < 0:
        return "Le montant cible ne peut pas être négatif."
    if body.target_amount == 0 and body.kind not in ("emergency", "fire"):
        return ("Le montant cible est obligatoire — seul l'objectif urgence "
                "(6 mois de dépenses) et l'indépendance financière acceptent une cible calculée.")
    if body.target_date:
        try:
            date.fromisoformat(body.target_date)
        except ValueError:
            return "La date cible n'est pas une date valide (AAAA-MM-JJ attendu)."
    if body.scope not in SCOPES:
        return f"Portée inconnue ({body.scope})."
    if body.scope == "classes":
        if not body.classes:
            return "La portée par classes exige au moins une classe."
        bad = [c for c in body.classes if c not in CLASS_KEYS]
        if bad:
            return "Classe(s) inconnue(s) : " + ", ".join(bad) + "."
    if body.scope == "accounts":
        if not body.account_ids:
            return "La portée par comptes exige au moins un compte."
        allowed = _visible_owners(conn, u, True, None)
        wc = ",".join("?" * len(body.account_ids))
        rows = conn.execute(
            f"SELECT id, owner FROM accounts WHERE id IN ({wc})",
            tuple(body.account_ids),
        ).fetchall()
        found = {r["id"]: r["owner"] for r in rows}
        bad = [a for a in body.account_ids
               if a not in found or found[a] not in allowed]
        if bad:
            return ("Compte(s) hors de votre périmètre : "
                    + ", ".join(str(a) for a in bad) + ".")
    if not (0 <= body.monthly_contribution <= 10_000_000):
        return "L'apport mensuel doit être compris entre 0 et 10 000 000."
    if body.return_pct is not None and not (-5 <= body.return_pct <= 25):
        return "Le rendement annuel attendu doit être compris entre −5 % et 25 %."
    if len(body.notes or "") > 500:
        return "Les notes ne doivent pas dépasser 500 caractères."
    return None


def _goals_values(body: GoalIn, u: sqlite3.Row) -> tuple:
    """Valeurs SQL communes INSERT/UPDATE (classes et ids en « a,b »).

    family n'est conservé (1) que pour un admin ; sinon enregistré à 0.
    """
    return (body.name.strip(), body.kind, float(body.target_amount),
            body.target_date, body.scope, ",".join(body.classes),
            ",".join(str(a) for a in body.account_ids),
            int(body.include_debts),
            int(body.family) if u["role"] == "admin" else 0,
            float(body.monthly_contribution), body.return_pct,
            (body.notes or "").strip())


@router.get("/api/goals")
async def list_goals(request: Request, member: str | None = None,
                     include_inactive: int = 0):
    """Objectifs du périmètre + avancement calculé (src/goals.goal_progress).

    ?member= : vue d'UN membre (admin, standard uniquement — ScopeError sinon).
    ?include_inactive=1 : ajoute les objectifs archivés. Les hypothèses par
    défaut (rendement, inflation, taux de retrait, frais mensuels) sont
    renvoyées une fois pour toute la page dans « defaults ».
    """
    u = _need(request)
    conn = db()
    try:
        listed = _visible_owners(conn, u, member=member)
        wc = ",".join("?" * len(listed))
        q = f"SELECT * FROM goals WHERE owner IN ({wc})"
        if not include_inactive:
            q += " AND active=1"
        q += " ORDER BY target_date IS NULL, target_date, id"
        goals = [dict(r) for r in conn.execute(q, tuple(listed)).fetchall()]
        owner = listed[0]
        settings = _get_settings(conn, owner)
        defaults = {
            "return_pct": settings.get("fire_return", 5.0),
            "inflation_pct": settings.get("fire_inflation", 2.0),
            "swr_pct": settings.get("fire_swr", 4.0),
            "expenses_month": monthly_expenses(conn, [owner]),
        }
        out = []
        for g in goals:
            # Périmètre des comptes de CHAQUE objectif : family=1 et vue
            # non-membre → toute la famille (admin), sinon le propriétaire.
            g_owners = (_visible_owners(conn, u, True, None)
                        if g["family"] and not member else [g["owner"]])
            out.append(goal_progress(conn, g, g_owners, settings))
        return {"goals": out, "defaults": defaults}
    finally:
        conn.close()


@router.post("/api/goals")
async def create_goal(body: GoalIn, request: Request):
    """Crée un objectif → {"id"}. Validation française (_goal_err)."""
    u = _need(request)
    conn = db()
    try:
        err = _goal_err(conn, body, u)
        if err:
            return JSONResponse({"detail": err}, status_code=400)
        cur = conn.execute(
            "INSERT INTO goals (owner, name, kind, target_amount, target_date,"
            " scope, classes, account_ids, include_debts, family,"
            " monthly_contribution, return_pct, notes)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (u["username"],) + _goals_values(body, u),
        )
        gid = cur.lastrowid
        conn.commit()
    finally:
        conn.close()
    _audit(u["username"], "Création d'objectif", f"#{gid} {body.name.strip()}")
    return {"id": gid}


@router.put("/api/goals/{gid}")
async def update_goal(gid: int, body: GoalIn, request: Request):
    """Remplace un objectif (validation complète comme à la création).

    Portée strictement propriétaire (comme les crédits) : un objectif d'un
    autre membre répond 404, indistinguable d'un objectif inexistant.
    """
    u = _need(request)
    conn = db()
    try:
        err = _goal_err(conn, body, u)
        if err:
            return JSONResponse({"detail": err}, status_code=400)
        row = conn.execute(
            "SELECT id FROM goals WHERE id=? AND owner=?", (gid, u["username"])
        ).fetchone()
        if row is None:
            return JSONResponse({"detail": "Objectif introuvable"},
                                status_code=404)
        conn.execute(
            "UPDATE goals SET name=?, kind=?, target_amount=?, target_date=?,"
            " scope=?, classes=?, account_ids=?, include_debts=?, family=?,"
            " monthly_contribution=?, return_pct=?, notes=?,"
            " updated_at=datetime('now') WHERE id=? AND owner=?",
            _goals_values(body, u) + (gid, u["username"]),
        )
        conn.commit()
    finally:
        conn.close()
    _audit(u["username"], "Modification d'objectif",
           f"#{gid} {body.name.strip()}")
    return {"ok": True}


@router.delete("/api/goals/{gid}")
async def delete_goal(gid: int, request: Request):
    """Supprime vraiment l'objectif (décision OQ3 — cf. SPEC-objectifs.md §3)."""
    u = _need(request)
    conn = db()
    try:
        row = conn.execute(
            "SELECT id FROM goals WHERE id=? AND owner=?", (gid, u["username"])
        ).fetchone()
        if row is None:
            return JSONResponse({"detail": "Objectif introuvable"},
                                status_code=404)
        conn.execute("DELETE FROM goals WHERE id=? AND owner=?",
                     (gid, u["username"]))
        conn.commit()
    finally:
        conn.close()
    _audit(u["username"], "Suppression d'objectif", f"#{gid}")
    return {"ok": True}