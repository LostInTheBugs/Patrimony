"""
Patrimony — Data Sovereignty.
Personal wealth dashboard: multi-asset-class net worth tracking, self-hosted.
Backend monolith: FastAPI + SQLite (stdlib, zero ORM). Same family as the
other LostInTheBugs finance trackers, but with a fresh, generalized data model.

Multi-user "family mode" (v2026.09.005+):
- 1 admin (the original account) + N members, each with isolated data.
- Every account row belongs to an owner (username).
- Members have a mode set at creation: 'standard' (admin may reset password,
  data is included in the admin consolidated view) or 'protected' (admin can
  NEVER reset the password, data never appears in the consolidated view;
  only account deletion is allowed). True cryptographic protection of
  'protected' spaces is Phase 2 (E2E WebCrypto blobs) — Phase 1 enforces the
  rules at application level.
"""
import sys

if sys.version_info < (3, 11):
    raise SystemExit(
        "Patrimony requiert Python 3.11+ (trouvé : "
        f"{sys.version_info[0]}.{sys.version_info[1]}."
        f"{sys.version_info[2]}) — le coffre chiffré utilise "
        "sqlite3.Connection.serialize(), absent avant Python 3.11."
    )

import calendar
import hashlib
import json
import os
import random
import re
import secrets
import sqlite3
import sys
import threading
import time
import urllib.parse
import urllib.request
from contextvars import ContextVar
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from fastapi import FastAPI, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from src.routes.fx import router as fx_router
from src.routes.positions import router as positions_router
from src.routes.pwa import router as pwa_router
from src.routes.system import _get_settings, router as system_router
from src.routes.transactions import router as transactions_router
from src.routes.income import _freq_months, router as income_router
from src.routes.backup import router as backup_router
from src.routes.family import _latest_valuations, _txn_summary, router as family_router
from src.routes.accounts import _pos_quote_eur, _positions_payload, router as accounts_router
from src.routes.loans import router as loans_router
from src.routes.loc import router as loc_router
from src.routes.simulations import router as simulations_router
from src.routes.analytics import router as analytics_router
from src.routes.tco import router as tco_router
from src.routes.cw import router as cw_router
from src.routes.markets import _inv_flows, _inv_row, _inv_totals, router as markets_router
from src.static import NoCacheStatic
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool
from src.backup_crypto import decrypt_bytes, encrypt_bytes
from src.tax import compute as tax_compute
from src.tax import TaxInput
from src import fire
from src import fx
from src import l10n
from src import mc
from src import transfer
from src import vault
from src.schema import schema_data
from src import bench
from src import crowdfund
from src import crypto
from src import estate
from src import loans
from src import sim

from src.config import ALL_SETTING_DEFAULTS, BASE_DIR, CLASSES, CLASS_KEYS, CLASS_META, COOKIE, COOKIE_SECURE, CRYPTO_AUTO_CLASSES, CRYPTO_COINGECKO, CSP, DATA_DIR, DB_PATH, FIRE_SETTING_DEFAULTS, FIRE_SETTING_RANGES, FX_META, FX_SUPPORTED, KIND_LABELS, KIND_SIGN, LOGIN_MAX_FAILS, LOGIN_MAX_FAILS_USER, LOGIN_WINDOW_SEC, MIN_PASSWORD_LEN, PORT, PUBLIC_DIR, SEED_DEMO, TAX_SETTING_DEFAULTS, TAX_SETTING_KEYS, TTL_DAYS, USERNAME_RE, VERSION, YAHOO_UA
from src.errors import ScopeError, TokenScopeDenied, VaultLocked
from src.db import _CTX, _admin_username, _seed_demo, db, db_main, init_db
from src.security import DUMMY_STORED, PBKDF2_ITERATIONS, PBKDF2_LEGACY_ITERATIONS, _AUDIT_AUTH_EVENTS, _LOGIN_FAILS, _LOGIN_GUARD, _audit, _audit_mode, _audit_mode_cache, _guard_owned_account, _hash, _login_ban_response, _login_clear, _login_ratelimited, _login_record_fail, _me, _member_target, _mk_session, _need, _need_main, _needs_rehash, _owner_clause, _parse_stored, _verify, _visible_owners
from src.models import AccountIn, CfImportIn, CfPlatformIn, CfProjectIn, CfSyncBodyIn, DividendIn, EncIn, FamilyIn, FamilyPwdIn, LoanIn, LocContractIn, LocPaymentIn, LoginIn, PositionIn, PwdIn, RecoveryArmIn, RecoveryIn, RecoveryStartIn, RuleIn, SettingsIn, TcoImputeIn, TcoItemIn, TokenIn, TxCsvIn, TxIn, ValIn, VaultInitIn, VaultOpenIn
from src.services.quotes import _coingecko_price, _http_json, _yahoo_chart, fetch_quote


# ---------------------------------------------------------------- db
# État des coffres ouverts (mono-process) : vit dans src/vault.py —
# alias ci-dessous pour les routes et les tests white-box (même objet).
_VAULTS = vault.VAULTS
_VAULT_GUARD = vault.GUARD


# ---------------------------------------------------------------- demo


def _add_months(_y: int, m: int) -> date:
    base = date.today().replace(day=1)
    y = base.year + (base.month - 1 + m) // 12
    mo = (base.month - 1 + m) % 12 + 1
    return date(y, mo, 1)


# ---------------------------------------------------------------- coffres (comptes protégés)
# Le domaine coffre (état, chiffrement, canary, flush, auto-lock, clé de
# récupération) vit dans src/vault.py — ce fichier ne garde que la couche
# HTTP : gardes d'authentification, audit et ce middleware de persistance.


async def _vault_ctx_mw(request: Request, call_next):
    """Persistance du coffre en fin de requête : le middleware résout lui-même
    la session (cookie) — sans ContextVar, car BaseHTTPMiddleware exécute le
    handler dans une sous-tâche au contexte isolé. Le routage db() vers le
    coffre, lui, est posé par _need() dans le contexte du handler.
    Limité aux chemins /api/* : les assets statiques n'ont pas d'état à gérer
    (évite 1-2 requêtes SQL + un rollback par fichier servi)."""
    if not request.url.path.startswith("/api/"):
        return await call_next(request)
    resp = await call_next(request)
    token = request.cookies.get(COOKIE)
    if token:
        conn = db_main()
        try:
            try:
                row = conn.execute(
                    "SELECT u.username FROM sessions s JOIN users u ON u.username=s.username"
                    " WHERE s.token=? AND s.expires_at>?",
                    (token, datetime.now(timezone.utc).isoformat()),
                ).fetchone()
            except Exception:
                row = None
            if row:
                with _VAULT_GUARD:
                    v = _VAULTS.get(row["username"])
                    if v is not None and token in v["sessions"]:
                        v["conn"].rollback()  # annule d'éventuels résidus non commités
                        vault.flush(row["username"], v, conn)
                        vault.gc(row["username"], v, conn)
        finally:
            conn.close()
    return resp


app = FastAPI(title="Patrimony", docs_url=None, redoc_url=None)
app.middleware("http")(_vault_ctx_mw)


@app.middleware("http")
async def _origin_guard_mw(request: Request, call_next):
    """Contrôle d'origine (CSRF) sur les requêtes qui modifient (POST/PUT/PATCH/
    DELETE) : si l'en-tête Origin est présent et ne correspond pas à l'hôte de
    la requête → 403. Origin absent → laisser passer (extensions navigateur,
    clients à jeton Bearer). Authorization: Bearer → hors périmètre (pas de
    cookie de session, donc pas de CSRF)."""
    if request.method in ("POST", "PUT", "PATCH", "DELETE"):
        origin = request.headers.get("origin")
        auth = request.headers.get("authorization", "")
        if origin and not auth.lower().startswith("bearer "):
            host = (request.headers.get("host") or "").lower()
            origin_host = origin.split("://", 1)[1].split("/", 1)[0].lower() if "://" in origin else origin.lower()
            if origin_host != host:
                return JSONResponse({"detail": "Origine non autorisée"}, status_code=403)
    return await call_next(request)


@app.middleware("http")
async def _security_headers_mw(request: Request, call_next):
    """En-têtes de sécurité sur TOUTES les réponses (API, statiques, erreurs).
    Enregistré en dernier → le plus externe de la pile, il coiffe aussi les
    403 du garde-d'origine."""
    response = await call_next(request)
    response.headers["Content-Security-Policy"] = CSP
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "same-origin"
    return response


@app.middleware("http")
async def _l10n_middleware(request: Request, call_next):
    """Localisation serveur (v2026.09.035) : le code émet toujours le FR
    (source lisible, repli par défaut) ; cette couche traduit les réponses
    JSON selon Accept-Language — messages d'erreur (detail) et disclaimer.
    Exports exclus (content-disposition) ; toute erreur de traduction
    renvoie la réponse originale intacte."""
    response = await call_next(request)
    ct = response.headers.get("content-type", "")
    if not ct.startswith("application/json") or response.headers.get("content-disposition"):
        return response
    al = request.headers.get("accept-language", "")
    chunks = []
    try:
        async for chunk in response.body_iterator:
            chunks.append(chunk)
        body = b"".join(chunks)
        if b'"detail"' in body or b'"disclaimer"' in body:
            data = json.loads(body.decode("utf-8"))
            if isinstance(data, dict):
                if isinstance(data.get("detail"), str):
                    data["detail"] = l10n.translate_detail(data["detail"], al)
                if isinstance(data.get("disclaimer"), str):
                    data["disclaimer"] = l10n.translate_disclaimer(data["disclaimer"], al)
            body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        hdrs = {k: v for k, v in response.headers.items() if k.lower() != "content-length"}
        return Response(content=body, status_code=response.status_code,
                        headers=hdrs, media_type=ct)
    except Exception:
        hdrs = {k: v for k, v in response.headers.items() if k.lower() != "content-length"}
        body = b"".join(chunks)
        return Response(content=body, status_code=response.status_code,
                        headers=hdrs, media_type=ct)


@app.exception_handler(PermissionError)
async def _perm(_req, _exc):
    return JSONResponse({"detail": "Non authentifié"}, status_code=401)


@app.exception_handler(VaultLocked)
async def _vl_h(_req, _exc):
    return JSONResponse({"detail": "Coffre verrouillé", "code": "vault_locked"}, status_code=403)


@app.exception_handler(TokenScopeDenied)
async def _ts_h(_req, _exc):
    return JSONResponse(
        {"detail": "Jeton à portée limitée — action non autorisée", "code": "scope_denied"},
        status_code=403,
    )


@app.exception_handler(ScopeError)
async def _scope_err(_req, exc):
    return JSONResponse({"detail": exc.detail}, status_code=exc.status)


# ---------------------------------------------------------------- auth routes
# Événements autorisés pour un membre PROTÉGÉ dans le journal principal :
# uniquement l'authentification (sans détail). Ses actions de données ne
# sont pas journalisées — un journal dans son coffre serait réinscriptible
# par son détenteur (mauvaise piste d'audit) et nommerait ses actifs.


@app.post("/api/auth/login")
async def login(body: LoginIn, request: Request, response: Response):
    uname = body.username.strip()
    ip = request.client.host if request.client else ""
    # Limitation par (IP, compte) ET par compte seul (l'IP peut être partagée
    # derrière un proxy — le compteur par compte reste efficace).
    per_key = f"ip|{ip}|{uname}"
    user_key = f"u|{uname}"
    ok, retry = _login_ratelimited(user_key, LOGIN_MAX_FAILS_USER)
    if not ok:
        return _login_ban_response(retry)
    ok2, retry2 = _login_ratelimited(per_key, LOGIN_MAX_FAILS)
    if not ok2:
        return _login_ban_response(retry2)
    conn = db_main()
    try:
        row = conn.execute(
            "SELECT username, password, mode, must_change FROM users WHERE username=?",
            (uname,),
        ).fetchone()
    except Exception:
        conn.close()
        raise
    if row is None:
        _verify(body.password, DUMMY_STORED)  # temps constant (anti-énumération)
        _login_record_fail(user_key)
        _login_record_fail(per_key)
        conn.close()
        _audit(uname, "Échec de connexion (compte inconnu)", ip)
        return JSONResponse({"detail": "Identifiants invalides"}, status_code=401)
    if not _verify(body.password, row["password"]):
        _login_record_fail(user_key)
        _login_record_fail(per_key)
        conn.close()
        _audit(uname, "Échec de connexion", ip)
        return JSONResponse({"detail": "Identifiants invalides"}, status_code=401)
    _login_clear(user_key)
    _login_clear(per_key)
    # Rehash transparent : les hash legacy (120 000 itérations) sont régénérés
    # au format courant (600 000) à la première connexion réussie.
    if _needs_rehash(row["password"]):
        try:
            conn.execute(
                "UPDATE users SET password=? WHERE username=?",
                (_hash(body.password), uname),
            )
            conn.commit()
        except Exception:
            pass  # best-effort : la session reste valide même sans rehash
    token = _mk_session(conn, uname)
    materials = vault.public_materials(conn, row["username"]) if row["mode"] == "protected" else None
    conn.close()
    response.set_cookie(
        COOKIE, token, max_age=TTL_DAYS * 86400, httponly=True, samesite="lax", secure=COOKIE_SECURE
    )
    _audit(uname, "Connexion", ip)
    return {
        "ok": True,
        "mode": row["mode"],
        "must_change": bool(row["must_change"]),
        "vault_init": materials is not None,
        "salt": (materials or {}).get("salt", ""),
        "wrapped": (materials or {}).get("wrapped", ""),
        "recovery_armed": bool(materials and materials["recovery_armed"]),
    }


@app.post("/api/auth/logout")
async def logout(request: Request, response: Response):
    token = request.cookies.get(COOKIE)
    uname = None
    if token:
        conn = db_main()
        uname = conn.execute("SELECT username FROM sessions WHERE token=?", (token,)).fetchone()
        if uname:
            conn.execute("DELETE FROM sessions WHERE token=?", (token,))
            conn.commit()
            with _VAULT_GUARD:
                v = _VAULTS.get(uname["username"])
                if v is not None:
                    v["sessions"].pop(token, None)
                    if not v["sessions"]:
                        vault.gc(uname["username"], v, conn)
        conn.close()
    response.delete_cookie(COOKIE)
    if token and uname:
        _audit(uname["username"], "Déconnexion")
    return {"ok": True}


@app.get("/api/auth/me")
async def me(request: Request):
    row = _me(request)
    if row is None:
        return {"auth": False}
    out = {"auth": True, "username": row["username"], "role": row["role"],
           "mode": row["mode"], "display_name": row["display_name"] or row["username"],
           "must_change": bool(row["must_change"])}
    if row["mode"] == "protected":
        conn = db_main()
        materials = vault.public_materials(conn, row["username"])
        conn.close()
        out["vault_init"] = materials is not None
        out["salt"] = (materials or {}).get("salt", "")
        out["wrapped"] = (materials or {}).get("wrapped", "")
        out["recovery_armed"] = bool(materials and materials["recovery_armed"])
    return out


@app.get("/api/tokens")
async def tokens_list(request: Request):
    u = _need(request)
    conn = db_main()
    try:
        rows = conn.execute(
            "SELECT id, name, scope, created_at, expires_at, last_used_at FROM api_tokens"
            " WHERE username=? ORDER BY id", (u["username"],)
        ).fetchall()
    finally:
        conn.close()
    return {"tokens": [dict(r) for r in rows]}


@app.post("/api/tokens")
async def tokens_create(body: TokenIn, request: Request):
    """Crée un jeton API (affiché UNE seule fois, stocké haché). Interdit aux
    comptes protégés : leur coffre exige une session interactive (défi DEK)."""
    u = _need(request)
    if u["mode"] == "protected":
        return JSONResponse({"detail": "Non disponible pour les comptes protégés"}, status_code=403)
    scope = body.scope
    if scope not in ("full", "capture", "crowdfund"):
        return JSONResponse({"detail": "Portée invalide (full|capture|crowdfund)"}, status_code=400)
    name = (body.name or "").strip()[:40] or "extension"
    if body.expires_days is not None and not (1 <= body.expires_days <= 3650):
        return JSONResponse({"detail": "Expiration invalide (1-3650 jours)"}, status_code=400)
    raw = secrets.token_urlsafe(32)
    h = hashlib.sha256(raw.encode()).hexdigest()
    exp = (
        (datetime.now(timezone.utc) + timedelta(days=body.expires_days)).isoformat()
        if body.expires_days else None
    )
    conn = db_main()
    try:
        cur = conn.execute(
            "INSERT INTO api_tokens (username, name, token_hash, scope, expires_at) VALUES (?,?,?,?,?)",
            (u["username"], name, h, scope, exp),
        )
        conn.commit()
        tid = cur.lastrowid
    finally:
        conn.close()
    _audit(u["username"], "Création de jeton API", f"{name} ({scope})")
    return {"id": tid, "name": name, "scope": scope, "token": raw, "expires_at": exp}


@app.delete("/api/tokens/{tid}")
async def tokens_delete(tid: int, request: Request):
    u = _need(request)
    conn = db_main()
    try:
        cur = conn.execute("DELETE FROM api_tokens WHERE id=? AND username=?", (tid, u["username"]))
        conn.commit()
        gone = cur.rowcount
    finally:
        conn.close()
    if not gone:
        return JSONResponse({"detail": "Jeton introuvable"}, status_code=404)
    _audit(u["username"], "Révocation de jeton API", f"#{tid}")
    return {"ok": True}


@app.post("/api/auth/password")
async def change_password(body: PwdIn, request: Request):
    u = _need_main(request)
    conn = db_main()
    row = conn.execute("SELECT password, mode FROM users WHERE username=?", (u["username"],)).fetchone()
    if row is None or not _verify(body.current, row["password"]):
        conn.close()
        return JSONResponse({"detail": "Mot de passe actuel incorrect"}, status_code=400)
    if len(body.new) < MIN_PASSWORD_LEN:
        conn.close()
        return JSONResponse(
            {"detail": f"Mot de passe trop court (min. {MIN_PASSWORD_LEN} caractères)"}, status_code=400
        )
    if row["mode"] == "protected":
        has = vault.has_vault(conn, u["username"])
        if has and (not body.wrapped or not body.salt):
            conn.close()
            return JSONResponse(
                {"detail": "Re-chiffrement du coffre requis (wrapped + salt)"}, status_code=400
            )
        if has:
            vault.rewrap(conn, u["username"], body.salt, body.wrapped)
    conn.execute(
        "UPDATE users SET password=?, must_change=0 WHERE username=?",
        (_hash(body.new), u["username"]),
    )
    conn.commit()
    conn.close()
    _audit(u["username"], "Changement de mot de passe")
    return {"ok": True}


@app.post("/api/vault/init")
async def vault_init(body: VaultInitIn, request: Request):
    u = _need_main(request)
    if u["mode"] != "protected":
        return JSONResponse({"detail": "Compte non protégé"}, status_code=400)
    token = request.cookies.get(COOKIE)
    assert token is not None  # route authentifiée par cookie (session obligatoire)
    try:
        dek = vault.b64d(body.dek)
    except Exception:
        return JSONResponse({"detail": "Clé de coffre invalide"}, status_code=400)
    if len(dek) != 32:
        return JSONResponse({"detail": "Clé de coffre invalide"}, status_code=400)
    conn = db_main()
    try:
        try:
            # base mémoire + transfert des données claires + ligne vaults +
            # ouverture pour la session (le domaine vit dans src/vault.py)
            vault.init_vault(conn, u["username"], body.salt, body.wrapped, dek, token)
        except vault.VaultError as e:
            return JSONResponse({"detail": str(e)}, status_code=400)
        # effacement des données claires (après chiffrement — reliquat purgé au boot)
        conn.execute("DELETE FROM cf_operations WHERE owner=?", (u["username"],))
        conn.execute("DELETE FROM cf_projects WHERE owner=?", (u["username"],))
        conn.execute("DELETE FROM cf_platforms WHERE owner=?", (u["username"],))
        conn.execute("DELETE FROM accounts WHERE owner=?", (u["username"],))
        conn.commit()
    finally:
        conn.close()
    _audit(u["username"], "Initialisation du coffre")
    return {"ok": True}


@app.post("/api/vault/open")
async def vault_open(body: VaultOpenIn, request: Request):
    u = _need_main(request)
    if u["mode"] != "protected":
        return JSONResponse({"detail": "Compte non protégé"}, status_code=400)
    token = request.cookies.get(COOKIE)
    assert token is not None  # route authentifiée par cookie (session obligatoire)
    try:
        dek = vault.b64d(body.dek)
    except Exception:
        return JSONResponse({"detail": "Clé de coffre invalide"}, status_code=400)
    if len(dek) != 32:
        return JSONResponse({"detail": "Clé de coffre invalide"}, status_code=400)
    conn = db_main()
    try:
        try:
            vault.open_vault(conn, u["username"], dek, token)
        except vault.VaultError as e:
            return JSONResponse({"detail": str(e)}, status_code=400)
    finally:
        conn.close()
    _audit(u["username"], "Ouverture du coffre")
    return {"ok": True}


@app.post("/api/vault/recovery")
async def vault_recovery_arm(body: RecoveryArmIn, request: Request):
    """Arme (ou remplace) la clé de récupération d'un coffre. Exige une
    session au coffre OUVERT : seul le détenteur de la DEK peut produire
    r_wrapped, et l'ancienne clé est invalidée d'un coup (UPDATE)."""
    u = _need_main(request)
    if u["mode"] != "protected":
        return JSONResponse({"detail": "Compte non protégé"}, status_code=400)
    token = request.cookies.get(COOKIE)
    assert token is not None  # route authentifiée par cookie (session obligatoire)
    conn = db_main()
    try:
        try:
            vault.arm_recovery(conn, u["username"], token,
                               body.r_salt, body.r_auth_salt, body.r_wrapped, body.r_auth)
        except vault.VaultError as e:
            return JSONResponse({"detail": str(e)}, status_code=400)
    finally:
        conn.close()
    _audit(u["username"], "Armement de la clé de récupération")
    return {"ok": True}


@app.post("/api/vault/recover/start")
async def vault_recover_start(body: RecoveryStartIn, request: Request):
    """Étape 1 du mot de passe oublié : renvoie les matériaux de la clé de
    récupération (publics — le login renvoie déjà salt+wrapped au monde).
    Réponse générique si le compte n'existe pas / n'est pas protégé / n'a
    pas de clé armée (anti-énumération)."""
    uname = body.username.strip()
    conn = db_main()
    try:
        m = vault.recovery_materials(conn, uname)
    finally:
        conn.close()
    if m is None:
        return JSONResponse({"detail": "Récupération impossible"}, status_code=400)
    return {"ok": True, "r_salt": m["r_salt"], "r_auth_salt": m["r_auth_salt"],
            "r_wrapped": m["r_wrapped"]}


@app.post("/api/vault/recover")
async def vault_recover(body: RecoveryIn, request: Request, response: Response):
    """Mot de passe oublié : preuve par la clé de récupération + nouvelle
    DEK (déchiffrée côté client) + nouveau mot de passe. Combine login,
    ouverture du coffre et changement de mot de passe — l'ancien mdp n'est
    pas requis (perdu par définition)."""
    uname = body.username.strip()
    conn = db_main()
    try:
        try:
            # preuve par la clé de récupération + DEK déchiffrée côté client :
            # toute la logique de vérification vit dans src/vault.py (VaultError
            # audit=1 → « Échec de récupération » à journaliser)
            state = vault.prepare_recover(
                conn, uname, body.proof, body.dek, body.new_password,
                body.wrapped, body.salt, MIN_PASSWORD_LEN)
        except vault.VaultError as e:
            if e.audit:
                _audit(uname, "Échec de récupération")
            return JSONResponse({"detail": str(e)}, status_code=400)
        token = _mk_session(conn, uname)
        conn.execute(
            "UPDATE users SET password=?, must_change=0 WHERE username=?",
            (_hash(body.new_password), uname))
        conn.execute(
            "UPDATE vaults SET salt=?, wrapped=?, updated_at=datetime('now') WHERE username=?",
            (body.salt, body.wrapped, uname))
        conn.commit()
    finally:
        conn.close()
    vault.register(uname, state["conn"], state["dek"], token)
    response.set_cookie(COOKIE, token, max_age=TTL_DAYS * 86400, httponly=True,
                        samesite="lax", secure=COOKIE_SECURE)
    _audit(uname, "Récupération par clé de secours")
    return {"ok": True, "must_change": False}


# ---------------------------------------------------------------- helpers métier
def _month_bounds(ym: str) -> str:
    y, m = int(ym[:4]), int(ym[5:7])
    return f"{ym}-{calendar.monthrange(y, m)[1]:02d}"


def _parse_ym(ym: str) -> date:
    return date(int(ym[:4]), int(ym[5:7]), 1)


def _fire_num(q: dict, name: str, default: float) -> float:
    v = q.get(name, default)
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


# ---------------------------------------------------------------- positions (portefeuille)
# v2026.09.025 — un compte bourse 'auto' est un CONTENEUR ; sa composition
# vit dans `positions` (symbole × quantité × PRU). Valeur du compte = Σ des
# lignes au cours du jour ; l'historique de valorisation (mensuel) reste au
# niveau du compte — rien de cassé pour les graphiques existants.


# ---------------------------------------------------------------- synthèse


# ---------------------------------------------------------------- module Crédits (v2026.09.056)
# Passifs suivis par type (🏠 immo / 🚗 auto / 🛒 conso) — table `loans`,
# moteur pur src/loans.py (amortissement français calculé à la demande).
# Le restant dû est DÉCLARÉ (source de vérité) ; `recompute` propose la
# valeur théorique de l'échéancier sans jamais l'appliquer d'office.
# Les champs legacy accounts.loan_* (v033) sont migrés au boot puis
# neutralisés ; la création d'un bien avec loan_principal > 0 matérialise
# un crédit (compatibilité anciens clients).


# ---------------------------------------------------------------- module Locations & TCO (v2026.09.058)
# Suivi locatif par contrat (locataire, loyer, dépôt, début/fin) + coût total
# de possession (TCO) par fiche (bien immo / véhicule hors patrimoine). Un
# encaissement MATÉRIALISE une op income (source_id loc:enc:<id>) ; les
# dépenses imputées = lien vers une op expense existante (une op = un objet).


# ================================================================ module Crowdfunding
# Suivi projet-par-projet des plateformes (Bricks.co, La Première Brique) —
# v2026.09.046. Métier dans src/crowdfund.py ; le patrimoine de chaque plateforme
# est matérialisé dans des comptes-auto (classe crowdfunding) par
# refresh_integration → dashboard/évolution/historique sans double saisie.


def _cf_check(body: CfProjectIn) -> str | None:
    if not body.name.strip():
        return "Nom requis"
    if body.platform not in crowdfund.CF_PLATFORMS:
        return "Plateforme inconnue"
    if body.status not in crowdfund.CF_STATUS_KEYS:
        return "Statut inconnu"
    return None


def _cf_row_to_project(conn, pid, owner: str) -> dict | None:
    row = conn.execute(
        "SELECT * FROM cf_projects WHERE id=? AND owner=?", (pid, owner)
    ).fetchone()
    if row is None:
        return None
    return crowdfund.project_computed(row)


@app.get("/api/cf/summary")
async def cf_summary(request: Request, family: int = 0, member: str = ""):
    u = _need(request)
    conn = db()
    try:
        owners = _visible_owners(conn, u, bool(family), member or None)
        return crowdfund.summary_agg(conn, owners)
    finally:
        conn.close()


@app.get("/api/cf/projects")
async def cf_list_projects(request: Request, platform: str = "", status: str = "",
                           family: int = 0, member: str = ""):
    u = _need(request)
    conn = db()
    try:
        owners = _visible_owners(conn, u, bool(family), member or None)
        return {"projects": crowdfund.project_extras(
            conn, owners, platform or None, status or None)}
    finally:
        conn.close()


@app.post("/api/cf/projects")
async def cf_create_project(body: CfProjectIn, request: Request):
    u = _need(request)
    err = _cf_check(body)
    if err:
        return JSONResponse({"detail": err}, status_code=400)
    conn = db()
    try:
        cur = conn.execute(
            """INSERT INTO cf_projects
               (owner, platform, name, city, invested, rate, duration_months,
                start_date, expected_end_date, actual_end_date, status, repaid_capital,
                interest_received, interest_net, interest_remaining,
                interest_remaining_net, real_rate, valuation, contract_type,
                reinvested_from, notes, created_at, updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (u["username"], body.platform, body.name.strip(), body.city.strip(),
             body.invested, body.rate, body.duration_months, body.start_date,
             body.expected_end_date, body.actual_end_date, body.status,
             body.repaid_capital, body.interest_received, body.interest_net,
             body.interest_remaining, body.interest_remaining_net, body.real_rate,
             body.valuation, body.contract_type, body.reinvested_from,
             body.notes.strip(), crowdfund.now_iso(), crowdfund.now_iso()),
        )
        pid = cur.lastrowid
        crowdfund.refresh_integration(conn, u["username"])
        conn.commit()
        out = _cf_row_to_project(conn, pid, u["username"])
    finally:
        conn.close()
    _audit(u["username"], "Module crowdfunding : projet créé", f"#{pid} {body.name.strip()}")
    return out or {"ok": True}


@app.put("/api/cf/projects/{pid}")
async def cf_update_project(pid: int, body: CfProjectIn, request: Request):
    u = _need(request)
    err = _cf_check(body)
    if err:
        return JSONResponse({"detail": err}, status_code=400)
    conn = db()
    try:
        row = conn.execute(
            "SELECT id FROM cf_projects WHERE id=? AND owner=?", (pid, u["username"])
        ).fetchone()
        if row is None:
            return JSONResponse({"detail": "Projet introuvable"}, status_code=404)
        conn.execute(
            """UPDATE cf_projects SET platform=?, name=?, city=?, invested=?, rate=?,
               duration_months=?, start_date=?, expected_end_date=?, actual_end_date=?,
               status=?, repaid_capital=?, interest_received=?, interest_net=?,
               interest_remaining=?, interest_remaining_net=?, real_rate=?,
               contract_type=?, valuation=?, reinvested_from=?, notes=?, updated_at=?
               WHERE id=?""",
            (body.platform, body.name.strip(), body.city.strip(), body.invested,
             body.rate, body.duration_months, body.start_date, body.expected_end_date,
             body.actual_end_date, body.status, body.repaid_capital,
             body.interest_received, body.interest_net, body.interest_remaining,
             body.interest_remaining_net, body.real_rate, body.contract_type,
             body.valuation, body.reinvested_from, body.notes.strip(),
             crowdfund.now_iso(), pid),
        )
        crowdfund.refresh_integration(conn, u["username"])
        conn.commit()
        out = _cf_row_to_project(conn, pid, u["username"])
    finally:
        conn.close()
    _audit(u["username"], "Module crowdfunding : projet modifié", f"#{pid}")
    return out or {"ok": True}


@app.delete("/api/cf/projects/{pid}")
async def cf_delete_project(pid: int, request: Request):
    u = _need(request)
    conn = db()
    try:
        # neutraliser les liens de réinvestissement, puis cascade des opérations
        conn.execute("UPDATE cf_projects SET reinvested_from=NULL WHERE reinvested_from=?", (pid,))
        cur = conn.execute(
            "DELETE FROM cf_projects WHERE id=? AND owner=?", (pid, u["username"])
        )
        if cur.rowcount == 0:
            return JSONResponse({"detail": "Projet introuvable"}, status_code=404)
        crowdfund.refresh_integration(conn, u["username"])
        conn.commit()
    finally:
        conn.close()
    _audit(u["username"], "Module crowdfunding : projet supprimé", f"#{pid}")
    return {"ok": True}


@app.get("/api/cf/operations")
async def cf_list_operations(request: Request, platform: str = "",
                             project_id: int = 0, q: str = "", type: str = "",
                             limit: int = 200, offset: int = 0,
                             family: int = 0, member: str = ""):
    u = _need(request)
    limit = max(1, min(limit, 1000))
    conn = db()
    try:
        owners = _visible_owners(conn, u, bool(family), member or None)
        wc, args = crowdfund._wc(owners)
        conds, params = ["o." + wc], list(args)
        if platform:
            conds.append("o.platform=?")
            params.append(platform)
        if project_id:
            conds.append("o.project_id=?")
            params.append(project_id)
        if type:
            conds.append("o.type LIKE ?")
            params.append(f"%{type}%")
        if q:
            conds.append("(o.type LIKE ? OR o.details LIKE ? OR COALESCE(p.name,'') LIKE ?)")
            like = f"%{q}%"
            params += [like, like, like]
        where = " WHERE " + " AND ".join(conds)
        total = conn.execute(
            f"SELECT COUNT(*) c FROM cf_operations o LEFT JOIN cf_projects p ON p.id=o.project_id{where}",
            params).fetchone()["c"]
        rows = conn.execute(
            f"""SELECT o.*, p.name AS project_name FROM cf_operations o
                LEFT JOIN cf_projects p ON p.id=o.project_id{where}
                ORDER BY o.op_date DESC, o.id DESC LIMIT ? OFFSET ?""",
            params + [limit, offset]).fetchall()
        items = []
        for r in rows:
            d = dict(r)
            try:
                d["extra"] = json.loads(d["extra"] or "{}")
            except Exception:
                d["extra"] = {}
            items.append(d)
    finally:
        conn.close()
    return {"total": total, "items": items, "limit": limit, "offset": offset}


@app.get("/api/cf/operations/stats")
async def cf_ops_stats(request: Request, family: int = 0, member: str = ""):
    u = _need(request)
    conn = db()
    try:
        owners = _visible_owners(conn, u, bool(family), member or None)
        wc, args = crowdfund._wc(owners)
        rows = conn.execute(
            f"""SELECT o.platform, o.project_id, p.name AS project_name,
                       SUM(CASE WHEN o.amount >= 0 THEN o.amount ELSE 0 END) AS inc,
                       SUM(CASE WHEN o.amount < 0 THEN -o.amount ELSE 0 END) AS out,
                       COUNT(*) AS n
                FROM cf_operations o LEFT JOIN cf_projects p ON p.id=o.project_id
                WHERE o.status IN ('Validée', 'Réussi') AND o.{wc}
                GROUP BY o.platform, o.project_id""", args).fetchall()
        by_platform: dict[str, dict] = {}
        by_project = []
        total_in = total_out = 0.0
        for r in rows:
            inc, out = r["inc"] or 0.0, r["out"] or 0.0
            total_in += inc
            total_out += out
            bp = by_platform.setdefault(r["platform"], {
                "label": crowdfund.CF_PLATFORMS.get(r["platform"], r["platform"]),
                "in": 0.0, "out": 0.0, "n": 0})
            bp["in"] += inc
            bp["out"] += out
            bp["n"] += r["n"]
            if r["project_id"]:
                by_project.append({"project_id": r["project_id"],
                                   "project_name": r["project_name"],
                                   "in": inc, "out": out, "n": r["n"]})
        by_project.sort(key=lambda x: -(x["out"] + x["in"]))
    finally:
        conn.close()
    return {"total_in": round(total_in, 2), "total_out": round(total_out, 2),
            "net": round(total_in - total_out, 2),
            "by_platform": list(by_platform.values()), "by_project": by_project}


@app.post("/api/cf/import-xlsx")
async def cf_import_xlsx(body: CfImportIn, request: Request):
    """Importe un export xlsx (Bricks.co ou La Première Brique) — body base64."""
    u = _need(request)
    import base64 as _b64
    try:
        raw = _b64.b64decode(body.b64 or "")
    except Exception:
        return JSONResponse({"detail": "Fichier illisible (base64 invalide)"}, status_code=400)
    if not raw:
        return JSONResponse({"detail": "Fichier vide"}, status_code=400)
    try:
        platform, ops = crowdfund.parse_xlsx(raw)
    except ValueError as e:
        return JSONResponse({"detail": str(e)}, status_code=400)
    conn = db()
    try:
        summary = crowdfund.import_operations(conn, u["username"], platform, ops)
        crowdfund.sync_indicators_from_ops(conn, u["username"])
        crowdfund.refresh_integration(conn, u["username"])
        conn.commit()
    finally:
        conn.close()
    _audit(u["username"], "Module crowdfunding : import xlsx", platform)
    return {"ok": True, "platform": platform,
            "platform_label": crowdfund.CF_PLATFORMS[platform], **summary}


@app.get("/api/cf/platforms")
async def cf_list_platforms(request: Request, family: int = 0, member: str = ""):
    u = _need(request)
    conn = db()
    try:
        owners = _visible_owners(conn, u, bool(family), member or None)
        wc, args = crowdfund._wc(owners)
        rows = conn.execute(f"SELECT * FROM cf_platforms WHERE {wc} ORDER BY platform", args).fetchall()
    finally:
        conn.close()
    return {"platforms": [dict(r) for r in rows]}


@app.put("/api/cf/platforms")
async def cf_update_platform(body: CfPlatformIn, request: Request):
    u = _need(request)
    if body.platform not in crowdfund.CF_PLATFORMS:
        return JSONResponse({"detail": "Plateforme inconnue"}, status_code=400)
    conn = db()
    try:
        cur = conn.execute(
            "SELECT * FROM cf_platforms WHERE owner=? AND platform=?",
            (u["username"], body.platform)).fetchone()
        vals = {
            "balance": body.balance if body.balance is not None else (cur["balance"] if cur else 0),
            "deposited": body.deposited if body.deposited is not None else (cur["deposited"] if cur else 0),
            # LPB : valeur dans les projets toujours calculée (auto)
            "invested_value": (body.invested_value if body.invested_value is not None
                               else (cur["invested_value"] if cur else 0)) if body.platform == "bricks" else 0,
        }
        conn.execute(
            """INSERT INTO cf_platforms (owner, platform, balance, deposited, invested_value, updated_at)
               VALUES (?,?,?,?,?,?) ON CONFLICT(owner, platform) DO UPDATE SET
               balance=?, deposited=?, invested_value=?, updated_at=?""",
            (u["username"], body.platform, vals["balance"], vals["deposited"],
             vals["invested_value"], crowdfund.now_iso(),
             vals["balance"], vals["deposited"], vals["invested_value"], crowdfund.now_iso()))
        crowdfund.refresh_integration(conn, u["username"])
        conn.commit()
    finally:
        conn.close()
    _audit(u["username"], "Module crowdfunding : plateforme modifiée", body.platform)
    return {"ok": True}


@app.delete("/api/cf/platforms/{platform}")
async def cf_delete_platform(platform: str, request: Request):
    u = _need(request)
    if platform not in crowdfund.CF_PLATFORMS:
        return JSONResponse({"detail": "Plateforme inconnue"}, status_code=400)
    conn = db()
    try:
        crowdfund.remove_platform(conn, u["username"], platform)
        conn.commit()
    finally:
        conn.close()
    _audit(u["username"], "Module crowdfunding : plateforme supprimée", platform)
    return {"ok": True}


@app.get("/api/cf/curve")
async def cf_curve(request: Request, family: int = 0, member: str = ""):
    """Encours de la créance (capital encore dû) par plateforme — charts
    Crowdfunding (v2026.09.062), reconstruit des cf_operations datées :
    souscription (montant < 0) → encours + ; opération positive de type
    revenu (règle du module, ne rembourse pas le capital) → sans effet ;
    toute autre opération positive d'un projet (remboursement, revente) →
    encours − (plancher 0). Les ops sans projet ni plateforme suivie sont
    ignorées. Série en EUR, cumul fin de mois."""
    u = _need(request)
    conn = db()
    try:
        owners = _visible_owners(conn, u, bool(family), member or None)
        ow = ",".join("?" * len(owners))
        pfs = conn.execute(
            "SELECT platform, account_id FROM cf_platforms"
            " WHERE owner IN (" + ow + ") AND account_id IS NOT NULL",
            owners).fetchall()
        pf2acc = {r["platform"]: r["account_id"] for r in pfs}
        if not pf2acc:
            return {"labels": [], "series": []}
        names = {}
        for r in conn.execute(
                "SELECT id, name FROM accounts WHERE id IN (%s)"
                % ",".join("?" * len(set(pf2acc.values()))),
                list(set(pf2acc.values()))).fetchall():
            names[r["id"]] = r["name"]
        ops = conn.execute(
            "SELECT platform, op_date, amount, type FROM cf_operations"
            " WHERE owner IN (" + ow + ") AND project_id IS NOT NULL"
            " AND status IN ('Validée','Réussi') ORDER BY op_date, id",
            owners).fetchall()
        run: dict[int, float] = {}
        per: dict[int, dict] = {}
        for o in ops:
            aid = pf2acc.get(o["platform"])
            if aid is None:
                continue
            amt = o["amount"] or 0.0
            delta = 0.0
            if amt < 0:
                delta = -amt
            elif amt > 0:
                typ = (o["type"] or "").lower()
                if not any(k in typ for k in ("revenu", "intérêt", "interet",
                                              "interest", "dividende")):
                    delta = -amt
            if delta:
                run[aid] = max(0.0, run.get(aid, 0.0) + delta)
                per.setdefault(aid, {})[o["op_date"][:7]] = round(run[aid], 2)
        # un mois sans mouvement de capital garde l'encours du mois précédent
        for aid, m in per.items():
            keys = sorted(m)
            if len(keys) < 2:
                continue
            cur = m[keys[0]]
            y, mo = int(keys[0][:4]), int(keys[0][5:7])
            y1, mo1 = int(keys[-1][:4]), int(keys[-1][5:7])
            while (y, mo) <= (y1, mo1):
                ym = f"{y:04d}-{mo:02d}"
                cur = m.get(ym, cur)
                if ym not in m:
                    m[ym] = cur
                mo += 1
                if mo > 12:
                    mo = 1
                    y += 1
        labels = sorted({ym for m in per.values() for ym in m})
        series = [
            {"key": str(aid), "name": names.get(aid, str(aid)),
             "values": [per.get(aid, {}).get(ym, 0.0) for ym in labels]}
            for aid in per
        ]
        return {"labels": labels, "series": series}
    finally:
        conn.close()


@app.get("/api/cf/overview")
async def cf_overview(request: Request, family: int = 0, member: str = ""):
    u = _need(request)
    conn = db()
    try:
        owners = _visible_owners(conn, u, bool(family), member or None)
        return crowdfund.overview_rows(conn, owners)
    finally:
        conn.close()


@app.post("/api/cf/refresh")
async def cf_refresh(request: Request):
    """Recadre les comptes-auto du module (après un import xlsx ou une passe
    de l'extension) : valeur actuelle + série fin-de-mois + dépôt initial."""
    u = _need(request)
    conn = db()
    try:
        crowdfund.refresh_integration(conn, u["username"])
        conn.commit()
    finally:
        conn.close()
    return {"ok": True}


@app.get("/api/cf/export")
async def cf_export(request: Request):
    """Sauvegarde JSON du module (projets + opérations + plateformes)."""
    u = _need(request)
    conn = db()
    try:
        return crowdfund.export_payload(conn, u["username"])
    finally:
        conn.close()


@app.post("/api/cf/import")
async def cf_import(request: Request):
    u = _need(request)
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"detail": "JSON invalide"}, status_code=400)
    conn = db()
    try:
        err = crowdfund.do_cf_import(conn, u["username"], body)
        if err:
            return JSONResponse({"detail": err}, status_code=400)
        crowdfund.refresh_integration(conn, u["username"])
        conn.commit()
    finally:
        conn.close()
    _audit(u["username"], "Module crowdfunding : restauration",
           f"{len(body.get('projects') or [])} projets")
    return {"ok": True}


@app.get("/api/cf/sync/report")
async def cf_sync_report(request: Request):
    """Dernier rapport de synchronisation (extension navigateur)."""
    u = _need_main(request)  # cookie OU jeton scope 'crowdfund' (filtre dans _me)
    conn = db_main()
    try:
        row = conn.execute(
            "SELECT data, created_at FROM cf_reports WHERE owner=?", (u["username"],)
        ).fetchone()
    finally:
        conn.close()
    if row is None:
        return {"ok": True, "report": None}
    try:
        data = json.loads(row["data"])
    except Exception:
        data = {}
    data["created_at"] = row["created_at"]
    return {"ok": True, "report": data}


@app.post("/api/cf/sync/ingest")
async def cf_sync_ingest(request: Request):
    """Reçoit les captures de l'extension (Bearer token scope 'crowdfund'),
    enrichit les projets et produit le rapport de conformité site vs exports."""
    u = _need_main(request)
    # jeton API scope 'crowdfund' uniquement (l'ingestion ne passe jamais par un
    # cookie de session — sqlite3.Row n'a pas de .get() → indexation par try)
    try:
        token_scope = u["token_scope"]
    except Exception:
        token_scope = None
    if token_scope != "crowdfund":
        return JSONResponse({"detail": "Jeton à portée 'crowdfund' requis"},
                            status_code=403)
    try:
        data = await request.json()
    except Exception:
        return JSONResponse({"detail": "JSON invalide"}, status_code=400)
    conn = db_main()
    try:
        try:
            res = crowdfund.run_ingest(conn, u["username"], data.get("captures") or [])
        except ValueError as e:
            return JSONResponse({"detail": str(e)}, status_code=400)
        crowdfund.refresh_integration(conn, u["username"])
        conn.commit()
    finally:
        conn.close()
    return {"ok": True, **res}


app.include_router(fx_router)
app.include_router(pwa_router)
app.include_router(system_router)
app.include_router(positions_router)
app.include_router(transactions_router)
app.include_router(income_router)
app.include_router(backup_router)
app.include_router(family_router)
app.include_router(accounts_router)
app.include_router(loans_router)
app.include_router(loc_router)
app.include_router(simulations_router)
app.include_router(analytics_router)
app.include_router(tco_router)
app.include_router(cw_router)
app.include_router(markets_router)

app.mount("/", NoCacheStatic(directory=PUBLIC_DIR, html=True), name="public")

init_db()

# module Crypto (v2026.09.050) : rafraîchissement automatique des wallets
# non-custodial — rattrapage au boot si > 24 h, puis boucle quotidienne à
# 06:00 Europe/Paris. Désactivable (PAT_CRYPTO_AUTO=0). Ne démarre JAMAIS de
# réseau dans les tests (aucun wallet en base → sommeil).
if os.environ.get("PAT_CRYPTO_AUTO", "1") != "0":
    threading.Thread(
        target=crypto.auto_loop, args=(str(DB_PATH),), daemon=True,
        name="pat-crypto-auto", kwargs={"max_age_h": float(
            os.environ.get("PAT_CRYPTO_MAX_AGE_H", "24"))},
    ).start()

