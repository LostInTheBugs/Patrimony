"""automation — rafraîchissements automatiques configurables (2026.12.017).

Une seule boucle (thread daemon) remplace l'ancienne boucle crypto
« quotidienne à 06:00 » : toutes les 5 minutes elle regarde, pour chaque
utilisateur et chaque source, si un rafraîchissement est dû selon SES
réglages (Paramètres → Automatisation), stockés dans la table `settings` :

    auto_<src>_on      1/0      activé ?
    auto_<src>_every   heures   intervalle (ALLOWED_EVERY)
    auto_<src>_at      0-23     heure de passage si intervalle ≥ 24 h
    auto_<src>_last    epoch    dernier passage automatique (interne)
    auto_quotes_market 0-3      cours : 0 = intervalle ci-dessus, 1 = à
                                l'ouverture, 2 = à la clôture, 3 = les deux
                                (Euronext, jours ouvrés — MARKET_SLOTS)

Sources :
    cw      wallets crypto non-custodial (Ledger…) → crypto.refresh_owner
    quotes  cours de bourse / actifs à symbole → markets.refresh_prices_for

Les heures sont exprimées en Europe/Paris. Les comptes protégés (coffre) ne
sont jamais touchés : la boucle ne lit que la base principale.
"""
from __future__ import annotations

import datetime as _dt
import logging
import os
import sqlite3
import time
from zoneinfo import ZoneInfo

log = logging.getLogger("patrimony.automation")

TZ_NAME = "Europe/Paris"
TICK_S = 300
ALLOWED_EVERY = (1, 2, 3, 6, 12, 24, 168)
SOURCES = ("cw", "quotes")
DEFAULTS = {
    # crypto : comportement historique (une fois par jour, 06:00)
    "cw": {"on": 1, "every": 24, "at": 6},
    # cours : après la clôture des marchés européens
    "quotes": {"on": 1, "every": 24, "at": 18},
}


# Créneaux « marché » (heure de Paris, lundi-vendredi) : un quart d'heure
# après l'ouverture (09:00) et la clôture (17:30) d'Euronext, le temps que
# les cours du jour soient publiés.
MARKET_OPEN = (9, 15)
MARKET_CLOSE = (17, 45)
MARKET_MODES = {0: (), 1: (MARKET_OPEN,), 2: (MARKET_CLOSE,),
                3: (MARKET_OPEN, MARKET_CLOSE)}
MARKET_DEFAULT = 2


def _key(src: str, k: str) -> str:
    return f"auto_{src}_{k}"


def _connect(db_path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path, timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


# ------------------------------------------------------------------ réglages

def get_config(conn: sqlite3.Connection, owner: str) -> dict:
    """{src: {on, every, at, last}} — réglages stockés sinon défauts."""
    rows = conn.execute(
        "SELECT key, value FROM settings WHERE member=? AND key LIKE 'auto\\_%' ESCAPE '\\'",
        (owner,)).fetchall()
    stored = {r["key"]: r["value"] for r in rows}
    out = {}
    for src in SOURCES:
        d = DEFAULTS[src]
        every = int(stored.get(_key(src, "every"), d["every"]))
        if every not in ALLOWED_EVERY:
            every = d["every"]
        at = int(stored.get(_key(src, "at"), d["at"]))
        if not 0 <= at <= 23:
            at = d["at"]
        out[src] = {
            "on": int(stored.get(_key(src, "on"), d["on"])) == 1,
            "every": every,
            "at": at,
            "last": stored.get(_key(src, "last")),
        }
        if src == "quotes":
            # un utilisateur qui avait déjà choisi une fréquence (2026.12.017)
            # la garde ; sinon : à la clôture
            dflt = 0 if _key(src, "every") in stored else MARKET_DEFAULT
            market = int(stored.get(_key(src, "market"), dflt))
            out[src]["market"] = market if market in MARKET_MODES else dflt
    return out


def validate(body: dict) -> str | None:
    """Erreur lisible ou None. body = {src: {on?, every?, at?}}."""
    for src, cfg in body.items():
        if src not in SOURCES:
            return f"Source inconnue : {src}"
        if not isinstance(cfg, dict):
            return f"Réglage invalide : {src}"
        if "on" in cfg and cfg["on"] not in (0, 1, True, False):
            return "Activation invalide (0 ou 1)"
        if "every" in cfg and cfg["every"] not in ALLOWED_EVERY:
            return "Fréquence invalide"
        if "at" in cfg and (not isinstance(cfg["at"], int) or isinstance(cfg["at"], bool)
                            or not 0 <= cfg["at"] <= 23):
            return "Heure invalide (0-23)"
        if "market" in cfg and (src != "quotes" or isinstance(cfg["market"], bool)
                                or cfg["market"] not in MARKET_MODES):
            return "Horaire de marché invalide"
    return None


def save_config(conn: sqlite3.Connection, owner: str, body: dict) -> None:
    for src, cfg in body.items():
        for k in ("on", "every", "at", "market"):
            if k in cfg:
                _set(conn, owner, _key(src, k), float(int(cfg[k])))


def _set(conn: sqlite3.Connection, owner: str, key: str, value: float) -> None:
    conn.execute(
        "INSERT INTO settings (member, key, value) VALUES (?,?,?)"
        " ON CONFLICT(member, key) DO UPDATE SET value=excluded.value",
        (owner, key, value))


# ------------------------------------------------------------------ calendrier

def _latest_slot(now: _dt.datetime, at: int) -> _dt.datetime:
    """Dernière occurrence de `at`:00 (heure locale) ≤ now."""
    slot = now.replace(hour=at, minute=0, second=0, microsecond=0)
    if slot > now:
        slot -= _dt.timedelta(days=1)
    return slot


def is_due(now: _dt.datetime, last: float | None, every: int, at: int) -> bool:
    """now : datetime aware (Europe/Paris) ; last : epoch du dernier passage.

    < 24 h : dû dès que l'intervalle est écoulé (tolérance d'un tick).
    ≥ 24 h : dû au premier tick après l'heure choisie, si le dernier passage
    précède ce créneau et date d'au moins (intervalle − 23 h) — un rattrapage
    tardif ne décale donc jamais l'horaire des jours suivants."""
    if last is None:
        return True
    elapsed_h = (now.timestamp() - last) / 3600
    if every < 24:
        return elapsed_h >= every - TICK_S / 3600 / 2
    slot = _latest_slot(now, at)
    return last < slot.timestamp() and elapsed_h >= every - 23


def _market_slots_before(now: _dt.datetime, mode: int, days: int = 8):
    """Créneaux marché (jours ouvrés) ≤ now, du plus récent au plus ancien."""
    out = []
    for back in range(days):
        day = now - _dt.timedelta(days=back)
        if day.weekday() >= 5:
            continue
        for h, m in sorted(MARKET_MODES[mode], reverse=True):
            slot = day.replace(hour=h, minute=m, second=0, microsecond=0)
            if slot <= now:
                out.append(slot)
    return out


def is_due_market(now: _dt.datetime, last: float | None, mode: int) -> bool:
    """Dû si le dernier passage précède le dernier créneau marché écoulé."""
    if last is None:
        return True
    slots = _market_slots_before(now, mode)
    return bool(slots) and last < slots[0].timestamp()


def next_run_market(now: _dt.datetime, last: float | None, mode: int) -> _dt.datetime:
    if is_due_market(now, last, mode):
        return now
    for ahead in range(8):
        day = now + _dt.timedelta(days=ahead)
        if day.weekday() >= 5:
            continue
        for h, m in sorted(MARKET_MODES[mode]):
            slot = day.replace(hour=h, minute=m, second=0, microsecond=0)
            if slot > now:
                return slot
    return now


def _due(now, last, cfg) -> bool:
    if cfg.get("market"):
        return is_due_market(now, last, cfg["market"])
    return is_due(now, last, cfg["every"], cfg["at"])


def _next(now, last, cfg) -> _dt.datetime:
    if cfg.get("market"):
        return next_run_market(now, last, cfg["market"])
    return next_run(now, last, cfg["every"], cfg["at"])


def next_run(now: _dt.datetime, last: float | None, every: int, at: int) -> _dt.datetime:
    """Prochain passage prévu (pour l'affichage)."""
    if is_due(now, last, every, at):
        return now
    if every < 24:
        return _dt.datetime.fromtimestamp(last + every * 3600, now.tzinfo)
    slot = _latest_slot(now, at)
    for _ in range(9):
        slot += _dt.timedelta(days=1)
        if is_due(slot, last, every, at):
            return slot
    return slot


# ------------------------------------------------------------------ sources

def owners_for(conn: sqlite3.Connection, src: str) -> list[str]:
    if src == "cw":
        q = "SELECT DISTINCT owner FROM cw_wallets WHERE demo=0"
    else:
        q = ("SELECT DISTINCT owner FROM accounts WHERE active=1"
             " AND valuation_mode='auto'"
             " AND (asset_class='bourse' OR COALESCE(symbol,'')<>'')")
    try:
        return [r["owner"] for r in conn.execute(q)]
    except sqlite3.Error:
        return []


def _fallback_last(conn: sqlite3.Connection, src: str, owner: str) -> float | None:
    """Sans passage enregistré : pour les wallets, le dernier rafraîchissement
    connu (manuel ou ancienne boucle) — évite une rafale au déploiement."""
    if src != "cw":
        return None
    r = conn.execute(
        "SELECT MAX(last_refresh) m FROM cw_wallets WHERE owner=? AND demo=0",
        (owner,)).fetchone()
    if not r or not r["m"]:
        return None
    try:
        d = _dt.datetime.fromisoformat(r["m"])
        if d.tzinfo is None:
            d = d.replace(tzinfo=_dt.timezone.utc)
        return d.timestamp()
    except ValueError:
        return None


def _run(db_path: str, src: str, owner: str) -> None:
    if src == "cw":
        from src import crypto
        crypto.refresh_owner(db_path, owner)
    else:
        from src.routes import markets
        markets.refresh_prices_for(owner)


def enabled_sources() -> tuple[str, ...]:
    srcs = []
    if os.environ.get("PAT_CRYPTO_AUTO", "1") != "0":
        srcs.append("cw")
    if os.environ.get("PAT_QUOTES_AUTO", "1") != "0":
        srcs.append("quotes")
    return tuple(srcs)


def tick(db_path: str, now: _dt.datetime | None = None,
         sources: tuple[str, ...] | None = None) -> list[tuple[str, str]]:
    """Un passage : lance ce qui est dû. Retourne [(src, owner)] exécutés."""
    now = now or _dt.datetime.now(ZoneInfo(TZ_NAME))
    sources = enabled_sources() if sources is None else sources
    done = []
    for src in sources:
        conn = _connect(db_path)
        try:
            jobs = []
            for owner in owners_for(conn, src):
                cfg = get_config(conn, owner)[src]
                if not cfg["on"]:
                    continue
                last = cfg["last"]
                if last is None:
                    last = _fallback_last(conn, src, owner)
                if _due(now, last, cfg):
                    jobs.append(owner)
        finally:
            conn.close()
        for owner in jobs:
            try:
                log.info("auto %s: rafraîchissement owner=%s", src, owner)
                _run(db_path, src, owner)
            except Exception:
                log.exception("auto %s: échec owner=%s", src, owner)
            # passage enregistré même en échec : pas de boucle serrée sur une
            # source en panne, nouvel essai à l'échéance suivante
            conn = _connect(db_path)
            try:
                _set(conn, owner, _key(src, "last"), now.timestamp())
                conn.commit()
            finally:
                conn.close()
            done.append((src, owner))
    return done


def status(conn: sqlite3.Connection, owner: str) -> dict:
    """Réglages + dernier/prochain passage pour l'API (heures ISO locales)."""
    now = _dt.datetime.now(ZoneInfo(TZ_NAME))
    cfg = get_config(conn, owner)
    active = enabled_sources()
    out = {"tz": TZ_NAME, "allowed_every": list(ALLOWED_EVERY), "sources": {}}
    for src in SOURCES:
        c = cfg[src]
        last = c["last"] if c["last"] is not None else _fallback_last(conn, src, owner)
        has_items = owner in owners_for(conn, src)
        nxt = (_next(now, last, c)
               if c["on"] and has_items and src in active else None)
        out["sources"][src] = {
            "on": c["on"], "every": c["every"], "at": c["at"],
            **({"market": c["market"]} if "market" in c else {}),
            "available": src in active,
            "has_items": has_items,
            "last_run": (_dt.datetime.fromtimestamp(last, now.tzinfo).isoformat()
                         if last else None),
            "next_run": nxt.isoformat() if nxt else None,
        }
    return out


def auto_loop(db_path: str) -> None:
    """Thread daemon : un tick toutes les 5 minutes (premier après 60 s)."""
    time.sleep(60)
    while True:
        try:
            tick(db_path)
        except Exception:
            log.exception("auto: passe en échec")
        try:  # alertes (2026.12.033) : envoi externe, au plus une fois par heure
            from src import alerts
            alerts.tick(db_path)
        except Exception:
            log.exception("alertes: passe en échec")
        try:  # sauvegarde de la base, gardée sur ce serveur
            from src import localbackup
            localbackup.tick(db_path)
        except Exception:
            log.exception("sauvegarde locale: passe en échec")
        try:  # copie chiffrée de la base sur une autre machine
            from src import offsite
            offsite.tick(db_path)
        except Exception:
            log.exception("sauvegarde distante: passe en échec")
        time.sleep(TICK_S)
