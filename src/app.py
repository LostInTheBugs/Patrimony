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

import json
import os
import threading
from datetime import datetime, timezone

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from src.routes.fx import router as fx_router
from src.routes.positions import router as positions_router
from src.routes.pwa import router as pwa_router
from src.routes.system import router as system_router
from src.routes.transactions import router as transactions_router
from src.routes.income import router as income_router
from src.routes.backup import router as backup_router
from src.routes.family import router as family_router
from src.routes.accounts import router as accounts_router
from src.routes.loans import router as loans_router
from src.routes.loc import router as loc_router
from src.routes.simulations import router as simulations_router
from src.routes.analytics import router as analytics_router
from src.routes.tco import router as tco_router
from src.routes.cw import router as cw_router
from src.routes.markets import router as markets_router
from src.routes.vault import router as vault_router
from src.routes.auth import router as auth_router
from src.routes.crowdfund import router as crowdfund_router
from src.routes.update import router as update_router
from src.services import updates
from src.static import NoCacheStatic
from src import crypto
from src import l10n
from src import vault
from src.config import COOKIE, CSP, DB_PATH, PUBLIC_DIR
from src.errors import ScopeError, TokenScopeDenied, VaultLocked
from src.db import db_main, init_db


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
                with vault.GUARD:
                    v = vault.VAULTS.get(row["username"])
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
app.include_router(vault_router)
app.include_router(auth_router)
app.include_router(crowdfund_router)
app.include_router(update_router)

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

# Mises à jour (P4a) : vérification périodique des releases GitHub (lecture
# anonyme) et dépôt d'une demande que l'applicateur de l'hôte exécutera (P4b).
# Le premier passage est différé (jitter 30–120 s) : le démarrage n'attend
# jamais le réseau. PAT_UPDATE_CHECK=0 désactive (tests).
if os.environ.get("PAT_UPDATE_CHECK", "1") != "0":
    threading.Thread(target=updates.update_loop, daemon=True,
                     name="pat-update-check").start()

