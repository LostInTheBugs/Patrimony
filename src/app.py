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
from src.routes.review import router as review_router
from src.routes.reliability import router as reliability_router
from src.routes.goals import router as goals_router
from src.routes.household import router as household_router
from src.routes.reconcile import router as reconcile_router
from src.routes.fees import router as fees_router
from src.routes.anomalies import router as anomalies_router
from src.routes.alerts import router as alerts_router
from src.routes.report import router as report_router
from src.routes.allocation import router as allocation_router
from src.routes.events import router as events_router
from src.routes.stress import router as stress_router
from src.routes.tax_forecast import router as tax_forecast_router
from src.routes.tco import router as tco_router
from src.routes.cw import router as cw_router
from src.routes.markets import router as markets_router
from src.routes.vault import router as vault_router
from src.routes.auth import router as auth_router
from src.routes.crowdfund import router as crowdfund_router
from src.routes.update import router as update_router
from src.routes.extension import router as extension_router
from src.routes.automation import router as automation_router
from src.routes.offsite import router as offsite_router
from src.routes.localbackup import router as localbackup_router
from src.services import updates
from src.static import NoCacheStatic
from src import config
from src import automation
from src import crypto
from src import security
from src import l10n
from src import vault
from src.config import COOKIE, CSP, DB_PATH, PUBLIC_DIR
from src.errors import ScopeError, TokenScopeDenied, VaultLocked
from src.db import db_main, init_db


# ---------------------------------------------------------------- coffres (comptes protégés)
# Le domaine coffre (état, chiffrement, canary, flush, auto-lock, clé de
# récupération) vit dans src/vault.py, les gardes d'authentification et
# l'audit dans src/security.py ; ce fichier ne garde que ce middleware.


async def _vault_ctx_mw(request: Request, call_next):
    """Persistance du coffre en fin de requête : le middleware résout lui-même
    la session (cookie) — sans ContextVar, car BaseHTTPMiddleware exécute le
    handler dans une sous-tâche au contexte isolé. Le routage db() vers le
    coffre, lui, est posé par _need() dans le contexte du handler.
    Limité aux chemins /api/* : les assets statiques n'ont pas d'état à gérer
    (évite 1-2 requêtes SQL + un rollback par fichier servi)."""
    if not request.scope.get("path", "").startswith("/api/"):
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
    DELETE). Authorization: Bearer → hors périmètre (pas de cookie de session,
    donc pas de CSRF). Sinon :
    - Origin présent : origine complète (schéma, hôte, port) comparée à
      l'en-tête Host via security.origin_allowed, ou listée dans
      TRUSTED_ORIGINS ; sinon 403.
    - Origin absent : tout navigateur récent envoie Sec-Fetch-Site ; une
      valeur autre que same-origin/none (requête venue d'un autre site) → 403.
      Sans aucun des deux (curl, scripts, vieux navigateurs) → laissé passer,
      SameSite=Lax couvrant le cas navigateur."""
    if request.method in ("POST", "PUT", "PATCH", "DELETE"):
        auth = request.headers.get("authorization", "")
        if not auth.lower().startswith("bearer "):
            origin = request.headers.get("origin")
            if origin is not None:
                ok = security.origin_allowed(
                    origin, request.headers.get("host") or "",
                    trusted=config.TRUSTED_ORIGINS, require_https=config.COOKIE_SECURE,
                )
            else:
                ok = request.headers.get("sec-fetch-site", "same-origin").lower() in ("same-origin", "none")
            if not ok:
                return JSONResponse({"detail": "Origine non autorisée"}, status_code=403)
    return await call_next(request)


@app.middleware("http")
async def _security_headers_mw(request: Request, call_next):
    """En-têtes de sécurité sur TOUTES les réponses (API, statiques, erreurs).
    2e couche en partant de l'extérieur : seul _l10n_middleware, enregistré
    après lui, l'enveloppe. Il coiffe donc aussi les 403 du garde-d'origine."""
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


# ---------------------------------------------------------------- routers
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
app.include_router(review_router)
app.include_router(reliability_router)
app.include_router(goals_router)
app.include_router(household_router)
app.include_router(reconcile_router)
app.include_router(fees_router)
app.include_router(anomalies_router)
app.include_router(alerts_router)
app.include_router(report_router)
app.include_router(allocation_router)
app.include_router(events_router)
app.include_router(stress_router)
app.include_router(tax_forecast_router)
app.include_router(tco_router)
app.include_router(cw_router)
app.include_router(markets_router)
app.include_router(vault_router)
app.include_router(auth_router)
app.include_router(crowdfund_router)
app.include_router(update_router)
app.include_router(extension_router)
app.include_router(automation_router)
app.include_router(offsite_router)
app.include_router(localbackup_router)

app.mount("/", NoCacheStatic(directory=PUBLIC_DIR, html=True), name="public")

init_db()

# Rafraîchissements automatiques (2026.12.017) : wallets crypto et cours,
# activation et fréquence réglables par utilisateur (Paramètres →
# Automatisation). Remplace la boucle crypto quotidienne de la 2026.09.050.
# PAT_AUTO=0 coupe tout (tests) ; PAT_CRYPTO_AUTO=0 / PAT_QUOTES_AUTO=0
# coupent une source.
if os.environ.get("PAT_AUTO", "1") != "0":
    threading.Thread(
        target=automation.auto_loop, args=(str(DB_PATH),), daemon=True,
        name="pat-auto",
    ).start()

# Mises à jour (P4a) : vérification périodique des releases GitHub (lecture
# anonyme) et dépôt d'une demande que l'applicateur de l'hôte exécutera (P4b).
# Le premier passage est différé (jitter 30–120 s) : le démarrage n'attend
# jamais le réseau. PAT_UPDATE_CHECK=0 désactive (tests).
if os.environ.get("PAT_UPDATE_CHECK", "1") != "0":
    threading.Thread(target=updates.update_loop, daemon=True,
                     name="pat-update-check").start()

