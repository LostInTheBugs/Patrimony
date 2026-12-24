from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse
from src import vault
from src.config import COOKIE, COOKIE_SECURE, MIN_PASSWORD_LEN, TTL_DAYS
from src.db import db_main
from src.models import RecoveryArmIn, RecoveryIn, RecoveryStartIn, VaultInitIn, VaultOpenIn
from src.security import _audit, _hash, _mk_session, _need_main


router = APIRouter()

@router.post("/api/vault/init")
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


@router.post("/api/vault/open")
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


@router.post("/api/vault/recovery")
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


@router.post("/api/vault/recover/start")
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


@router.post("/api/vault/recover")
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
        conn.execute("DELETE FROM sessions WHERE username=?", (uname,))  # anciens appareils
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
