import hashlib
import secrets
from datetime import datetime, timedelta, timezone
from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse
from src import vault
from src.config import COOKIE, COOKIE_SECURE, LOGIN_MAX_FAILS, LOGIN_MAX_FAILS_USER, MIN_PASSWORD_LEN, TTL_DAYS
from src.db import db_main
from src.models import LoginIn, PwdIn, TokenIn
from src.security import DUMMY_STORED, _audit, _hash, _login_ban_response, _login_clear, _login_ratelimited, _login_record_fail, _me, _mk_session, _need, _need_main, _needs_rehash, _verify
from src.vault import GUARD as _VAULT_GUARD, VAULTS as _VAULTS


router = APIRouter()
# ---------------------------------------------------------------- auth routes
# Événements autorisés pour un membre PROTÉGÉ dans le journal principal :
# uniquement l'authentification (sans détail). Ses actions de données ne
# sont pas journalisées — un journal dans son coffre serait réinscriptible
# par son détenteur (mauvaise piste d'audit) et nommerait ses actifs.


@router.post("/api/auth/login")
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


@router.post("/api/auth/logout")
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


@router.get("/api/auth/me")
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


@router.get("/api/tokens")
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


@router.post("/api/tokens")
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


@router.delete("/api/tokens/{tid}")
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


@router.post("/api/auth/password")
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
    # les autres appareils se reconnectent ; la session qui fait le changement reste
    conn.execute("DELETE FROM sessions WHERE username=? AND token<>?",
                 (u["username"], request.cookies.get(COOKIE) or ""))
    conn.commit()
    conn.close()
    _audit(u["username"], "Changement de mot de passe")
    return {"ok": True}
