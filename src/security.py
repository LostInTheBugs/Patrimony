"""security — extrait de src/app.py (étape 0, refactor P3b). Code déplacé à l'identique."""
from src import config
from src import vault
_VAULTS = vault.VAULTS
_VAULT_GUARD = vault.GUARD
from src.config import COOKIE, TTL_DAYS
from src.db import _CTX, db_main
from src.errors import ScopeError, TokenScopeDenied, VaultLocked
from fastapi.responses import FileResponse, JSONResponse
from fastapi import FastAPI, Request, Response
from datetime import date, datetime, timedelta, timezone
import hashlib
from urllib.parse import urlsplit
import secrets
import sqlite3
import threading
import time


_LOGIN_GUARD = threading.Lock()
_LOGIN_FAILS: dict[str, list[float]] = {}  # "ip|user" ou "u|user" -> échecs (monotonic)




# PBKDF2 : le nombre d'itérations est stocké DANS le hash (pbkdf2$<it>$<salt>$<dk>)
# pour rester évolutive sans casser les comptes existants.
PBKDF2_ITERATIONS = 600_000
PBKDF2_LEGACY_ITERATIONS = 120_000  # ancien format v1 : pbkdf2$<salt>$<dk> (itérations implicites)


def _hash(pwd: str, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", pwd.encode(), salt, PBKDF2_ITERATIONS)
    return f"pbkdf2${PBKDF2_ITERATIONS}${salt.hex()}${dk.hex()}"


def _parse_stored(stored: str) -> tuple[int, bytes, bytes] | None:
    """(itérations, salt, dk) ou None si format invalide/inconnu."""
    try:
        parts = stored.split("$")
        if len(parts) == 4 and parts[0] == "pbkdf2":
            return int(parts[1]), bytes.fromhex(parts[2]), bytes.fromhex(parts[3])
        if len(parts) == 3 and parts[0] == "pbkdf2":  # ancien format (120 000)
            return PBKDF2_LEGACY_ITERATIONS, bytes.fromhex(parts[1]), bytes.fromhex(parts[2])
    except Exception:
        return None
    return None


def _verify(pwd: str, stored: str) -> bool:
    parsed = _parse_stored(stored)
    if parsed is None:
        return False
    iters, salt, dk = parsed
    calc = hashlib.pbkdf2_hmac("sha256", pwd.encode(), salt, iters)
    return secrets.compare_digest(calc, dk)


def _needs_rehash(stored: str) -> bool:
    parsed = _parse_stored(stored)
    return parsed is not None and parsed[0] < PBKDF2_ITERATIONS


# Hash factice pour égaliser le temps de réponse du login quand l'utilisateur
# n'existe pas (sinon : énumération de comptes par timing).
DUMMY_STORED = _hash("patrimony-dummy-password-2026")




# ---------------------------------------------------------------- auth
def _mk_session(conn: sqlite3.Connection, username: str) -> str:
    token = secrets.token_hex(24)
    exp = (datetime.now(timezone.utc) + timedelta(days=TTL_DAYS)).isoformat()
    conn.execute("INSERT INTO sessions (token, username, expires_at) VALUES (?,?,?)", (token, username, exp))
    conn.commit()
    return token


_DEFAULT_PORTS = {"http": 80, "https": 443}


def _split_host(host: str, default_port: int) -> tuple[str, int] | None:
    """« h » / « h:p » / « [v6]:p » → (h, p). None si l'autorité est malformée
    (caractères de chemin, userinfo, port non numérique…)."""
    if not host or any(ch in host for ch in "/?#@\\ \t"):
        return None
    try:
        u = urlsplit("//" + host)
        port = u.port
    except ValueError:
        return None
    if not u.hostname:
        return None
    return u.hostname.lower(), (port if port is not None else default_port)


def origin_allowed(origin: str, host: str, *, trusted=(), require_https=False) -> bool:
    """Contrôle CSRF : l'en-tête Origin désigne-t-il ce serveur ?

    Origine complète comparée par un parseur d'URL : schéma http/https
    uniquement (https exigé quand COOKIE_SECURE=1, c.-à-d. derrière TLS),
    hôte ET port (port par défaut du schéma si absent) identiques à ceux de
    l'en-tête Host. « null », chemins, userinfo → refus. TRUSTED_ORIGINS
    permet d'ajouter des origines exactes (reverse proxy qui réécrit Host) ;
    ces origines de confiance passent elles aussi par les contrôles de
    structure et par l'exigence https quand COOKIE_SECURE=1."""
    o = (origin or "").strip().lower()
    try:
        u = urlsplit(o)
    except ValueError:
        return False
    if u.scheme not in _DEFAULT_PORTS or u.path not in ("", "/") or u.query or u.fragment:
        return False
    if require_https and u.scheme != "https":
        return False
    if o.rstrip("/") in trusted:
        return True
    default = _DEFAULT_PORTS[u.scheme]
    o_auth = _split_host(u.netloc, default)
    h_auth = _split_host((host or "").strip(), default)
    return o_auth is not None and h_auth is not None and o_auth == h_auth


def _routed_path(request: Request) -> str:
    """Chemin réellement routé, pour les décisions de portée des jetons.

    Ne JAMAIS utiliser request.url.path ici : request.url est reconstruit à
    partir de l'en-tête Host, et un Host malformé (« h/api/accounts? ») y
    injecte un faux chemin alors que le routeur exécute le vrai
    (GHSA-86qp-5c8j-p5mr / CVE-2026-48710). scope["path"] est la cible de la
    ligne de requête, celle que le routeur utilise."""
    return request.scope.get("path", "")


def _me(request: Request) -> sqlite3.Row | None:
    # Un jeton Bearer explicite PRIME sur le cookie de session : l'extension
    # envoie son jeton (portée capture/crowdfund) et Chrome peut y joindre le
    # cookie de session du même navigateur. Sans cette priorité, la requête
    # était authentifiée par le cookie, sans portée, et l'ingestion
    # Crowdfunding répondait « Jeton à portée 'crowdfund' requis ».
    # Un Bearer invalide n'a pas de repli sur le cookie (→ 401).
    auth_hdr = request.headers.get("authorization", "")
    has_bearer = auth_hdr[:7].lower() == "bearer " and bool(auth_hdr[7:].strip())
    token = request.cookies.get(COOKIE)
    if token and not has_bearer:
        conn = db_main()
        try:
            row = conn.execute(
                "SELECT u.* FROM sessions s JOIN users u ON u.username = s.username"
                " WHERE s.token=? AND s.expires_at > ?",
                (token, datetime.now(timezone.utc).isoformat()),
            ).fetchone()
        finally:
            conn.close()
        return row
    # Jeton API (extension) : Authorization: Bearer *** — hash en base,
    # jamais le jeton lui-même. Les comptes protégés ne peuvent pas en créer :
    # leur coffre exige une session interactive.
    auth = request.headers.get("authorization", "")
    if auth[:7].lower() == "bearer " and auth[7:].strip():
        h = hashlib.sha256(auth[7:].strip().encode()).hexdigest()
        conn = db_main()
        try:
            row = conn.execute(
                "SELECT u.*, t.scope AS token_scope FROM api_tokens t"
                " JOIN users u ON u.username = t.username"
                " WHERE t.token_hash = ? AND (t.expires_at IS NULL OR t.expires_at > ?)",
                (h, datetime.now(timezone.utc).isoformat()),
            ).fetchone()
            # Portée 'capture' (extension Patrimony Capture) : SEULEMENT
            # GET /api/accounts et POST /api/accounts/{id}/valuation — rien
            # d'autre (ni exports/imports, ni CRUD, ni admin famille, ni
            # /api/auth/me). Réduit le jeton de « clé du coffre-fort » à
            # « clé de la boîte aux lettres ».
            if row is not None and row["token_scope"] == "capture":
                p = _routed_path(request)
                allowed = (
                    request.method == "GET" and p == "/api/accounts"
                ) or (
                    request.method == "POST"
                    and p.startswith("/api/accounts/")
                    and p.endswith("/valuation")
                    and p[len("/api/accounts/"):-len("/valuation")].isdigit()
                )
                if not allowed:
                    raise TokenScopeDenied()
            # Portée 'crowdfund' (extension de capture Bricks/LPB) : SEULEMENT
            # l'ingestion des captures du module et la lecture du rapport.
            if row is not None and row["token_scope"] == "crowdfund":
                p = _routed_path(request)
                allowed = (
                    request.method == "POST" and p == "/api/cf/sync/ingest"
                ) or (
                    request.method == "GET" and p == "/api/cf/sync/report"
                )
                if not allowed:
                    raise TokenScopeDenied()
            if row is not None:
                conn.execute("UPDATE api_tokens SET last_used_at=datetime('now') WHERE token_hash=?", (h,))
                conn.commit()
        finally:
            conn.close()
        return row
    return None


def _need_main(request: Request) -> sqlite3.Row:
    """Garde d'authentification simple (base principale)."""
    row = _me(request)
    if row is None:
        raise PermissionError("auth")
    return row


def _need(request: Request) -> sqlite3.Row:
    """Garde d'authentification + routage du coffre pour les comptes protégés :
    une requête de données d'un compte protégé exige un coffre ouvert."""
    row = _need_main(request)
    if row["mode"] == "protected":
        token = request.cookies.get(COOKIE)
        v = _VAULTS.get(row["username"])
        if v is None or token not in v["sessions"]:
            raise VaultLocked()
        v["sessions"][token] = time.monotonic()  # activité → repousse l'auto-lock
        ctx = _CTX.get() or {}
        ctx["vault"] = v
        ctx["username"] = row["username"]
        _CTX.set(ctx)
    return row


def _member_target(conn: sqlite3.Connection, u: sqlite3.Row, member: str) -> str:
    """Valide la cible d'une consultation membre (v2026.09.043) : admin requis ;
    cible standard UNIQUEMENT — un compte protected répond 404 indistinguable
    d'un compte inexistant (garantie coffre : l'admin ne voit rien des coffres)."""
    if u["role"] != "admin":
        raise ScopeError("Administrateur requis", 403)
    row = conn.execute(
        "SELECT username FROM users WHERE username=? AND role='member' AND mode='standard'",
        (member,),
    ).fetchone()
    if row is None:
        raise ScopeError("Membre introuvable", 404)
    return row["username"]


def _visible_owners(conn: sqlite3.Connection, u: sqlite3.Row, family: bool = False,
                    member: str | None = None) -> list[str]:
    """Propriétaires dont les données sont visibles : soi-même, et si l'admin
    demande la vue famille, tous les membres 'standard' (jamais 'protected') ;
    member=... = vue d'UN membre (admin, standard uniquement)."""
    if member:
        return [_member_target(conn, u, member)]
    if family and u["role"] == "admin":
        rows = conn.execute(
            "SELECT username FROM users WHERE role='member' AND mode='standard'"
        ).fetchall()
        return [u["username"]] + [r["username"] for r in rows]
    return [u["username"]]


def _owner_clause(owners: list[str]) -> tuple[str, list]:
    return "owner IN (%s)" % ",".join("?" * len(owners)), owners


def _guard_owned_account(conn: sqlite3.Connection, aid: int, owner: str) -> bool:
    return conn.execute("SELECT id FROM accounts WHERE id=? AND owner=?", (aid, owner)).fetchone() is not None


_AUDIT_AUTH_EVENTS = {
    "Connexion", "Échec de connexion", "Déconnexion",
    "Initialisation du coffre", "Ouverture du coffre",
    "Armement de la clé de récupération", "Récupération par clé de secours",
    "Échec de récupération",
}
_audit_mode_cache: dict[str, str] = {}


def _audit_mode(username: str) -> str | None:
    """'standard'|'protected' ou None (utilisateur inexistant)."""
    cached = _audit_mode_cache.get(username)
    if cached is not None:
        return cached
    m = db_main()
    try:
        row = m.execute("SELECT mode FROM users WHERE username=?", (username,)).fetchone()
    finally:
        m.close()
    if row is None:
        return None
    _audit_mode_cache[username] = row["mode"]
    return row["mode"]


def _audit(username: str, action: str, detail: str = "") -> None:
    """Journal d'audit (base principale). Méta-données uniquement : jamais de
    montants ni de contenu financier. Règle de confidentialité (coffres) :
    un membre protégé n'émet QUE ses événements d'authentification, sans
    détail — nommer ses actifs ou refléter son rythme d'activité dans le
    journal reviendrait à fuiter la structure de données que le coffre
    protège. Ne casse jamais l'action journalisée."""
    try:
        if _audit_mode(username or "") == "protected":
            if action not in _AUDIT_AUTH_EVENTS:
                return
            detail = ""
        m = db_main()
        try:
            m.execute(
                "INSERT INTO audit_log (username, action, detail) VALUES (?,?,?)",
                (username or "?", action, (detail or "")[:200]),
            )
            m.commit()
        finally:
            m.close()
    except Exception:
        pass


def _login_ratelimited(key: str, limit: int) -> tuple[bool, int]:
    """True si la tentative est autorisée. Retourne (autorisé, secondes restantes)."""
    now = time.monotonic()
    with _LOGIN_GUARD:
        fails = [t for t in _LOGIN_FAILS.get(key, []) if now - t < config.LOGIN_WINDOW_SEC]
        _LOGIN_FAILS[key] = fails
        if len(fails) >= limit:
            return False, int(config.LOGIN_WINDOW_SEC - (now - fails[0])) + 1
        return True, 0


def _login_record_fail(key: str) -> None:
    with _LOGIN_GUARD:
        _LOGIN_FAILS.setdefault(key, []).append(time.monotonic())


def _login_clear(key: str) -> None:
    with _LOGIN_GUARD:
        _LOGIN_FAILS.pop(key, None)


def _login_ban_response(retry_in: int) -> JSONResponse:
    return JSONResponse(
        {"detail": f"Trop de tentatives. Réessayez dans {retry_in // 60 + 1} min.",
         "code": "rate_limited"},
        status_code=429,
    )
