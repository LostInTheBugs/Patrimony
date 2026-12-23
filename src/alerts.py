"""Alertes — moteur (2026.12.033).

Prévient quand quelque chose demande l'attention, en trois familles :

- **anomalies** : les anomalies du tableau des anomalies (src.anomalies.scan),
  filtrées par gravité minimale (réglage ``anomalies`` : high, medium, low ou
  off) ; les écarts d'allocation sont une famille à part ;
- **échéances** (nouveau) dans les ``due_days`` jours à venir :
  - règle de revenu ou de dépense peu fréquente (trimestrielle, annuelle, ou
    tous les 3 mois et plus — taxe foncière, assurance, prime…) ; les règles
    mensuelles, routinières, ne sont pas signalées ;
  - fin de bail d'un contrat de location (horizon d'au moins ``LEASE_DAYS``
    jours, le temps de relouer) ;
  - remboursement prévu d'un projet de crowdfunding, et projet en retard
    (échéance réelle dépassée, ou statut « retard ») ;
  - date cible d'un objectif proche (``GOAL_DAYS`` jours) ou dépassée sans
    que l'objectif soit atteint, objectif en retard sur sa trajectoire ;
- **écarts d'allocation** : classe sortie de sa bande de tolérance
  (src.allocation, si une cible est définie), réglage ``allocation``.

Chaque alerte reprend la forme des anomalies (``key``, ``code``,
``severity``, ``page``, ``params``…) plus ``kind`` (anomaly | due |
allocation). « C'est normal » réutilise la table ``anomaly_ignores`` : une
alerte masquée l'est aussi sur le tableau des anomalies, et inversement.

Nouveauté : la table ``alert_state`` garde la première apparition de chaque
clé ; une alerte est « nouvelle » si elle est apparue après la dernière
lecture (``alert_prefs.read_at``). Une clé qui disparaît est oubliée : si la
situation revient, l'alerte redevient nouvelle.

Envoi externe (facultatif) : la boucle d'automatisation appelle ``tick``
toutes les 5 minutes ; une fois par heure et par utilisateur ayant configuré
une adresse de notification (ntfy, Gotify / JSON, Discord), les alertes
apparues depuis le dernier envoi sont envoyées en un seul message. L'app
reste locale : rien ne part si l'adresse est vide.
"""

from __future__ import annotations

import base64
import datetime as _dt
import json
import logging
import sqlite3
import urllib.error
import urllib.request
from datetime import date, timedelta

from src import anomalies as anomalies_engine
from src import fx

log = logging.getLogger("patrimony.alerts")

KINDS = ("anomaly", "due", "allocation")
SEVERITIES = ("high", "medium", "low")
ANO_LEVELS = ("off", "high", "medium", "low")
DUE_DAYS = (3, 7, 14, 30, 60)
FORMATS = ("ntfy", "json", "discord")
LANGS = ("fr", "en", "de", "lu")
DEFAULT_PREFS = {
    "anomalies": "medium",      # gravité minimale des anomalies signalées
    "due": True,                # échéances
    "due_days": 14,             # horizon des échéances (DUE_DAYS)
    "allocation": True,         # écarts d'allocation
    "family": False,            # admin : alertes de toute la famille
    "browser": False,           # notification du navigateur (onglet ouvert)
    "webhook_url": "",          # adresse de notification externe (vide = aucune)
    "webhook_format": "ntfy",   # FORMATS
    "lang": "fr",               # langue des messages envoyés
}
MAX_URL = 500
LEASE_DAYS = 90             # fin de bail : prévenir au moins 3 mois avant
GOAL_DAYS = 90              # date cible d'objectif : prévenir 3 mois avant
CF_LATE_HIGH_DAYS = 180     # projet en retard de plus de 6 mois : important
SCAN_EVERY_S = 3600         # envoi externe : au plus un passage par heure
MAX_LINES = 15              # lignes détaillées dans un message externe
HTTP_TIMEOUT_S = 10

_SEV_RANK = {"high": 0, "medium": 1, "low": 2}
_KIND_RANK = {"anomaly": 0, "due": 1, "allocation": 2}
_FREQ = {"monthly": 1, "quarterly": 3, "yearly": 12}


def _fmt(t: _dt.datetime) -> str:
    # microsecondes : une alerte apparue juste après une lecture reste nouvelle
    return t.astimezone(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def now_iso() -> str:
    return _fmt(_dt.datetime.now(_dt.timezone.utc))


def _r2(x) -> float | None:
    return None if x is None else round(float(x), 2) + 0.0


def _eur(conn, amount: float, ccy: str | None, d_iso: str, override=None) -> float | None:
    if not ccy or ccy == "EUR":
        return amount
    f = fx.lookup(conn, ccy, d_iso, override)
    return amount / f["rate"] if f and f.get("rate") else None


# ------------------------------------------------------------------ réglages
def validate_prefs(body: dict) -> tuple[dict | None, str | None]:
    """Réglages complets validés (les clés absentes gardent leur défaut)."""
    p = dict(DEFAULT_PREFS)
    for k in DEFAULT_PREFS:
        if k in body and body[k] is not None:
            p[k] = body[k]
    if p["anomalies"] not in ANO_LEVELS:
        return None, "Gravité minimale invalide"
    try:
        p["due_days"] = int(p["due_days"])
    except (TypeError, ValueError):
        return None, "Horizon des échéances invalide"
    if p["due_days"] not in DUE_DAYS:
        return None, "Horizon des échéances invalide"
    for k in ("due", "allocation", "family", "browser"):
        p[k] = bool(p[k])
    url = str(p["webhook_url"] or "").strip()
    if url and (len(url) > MAX_URL or not url.lower().startswith(("http://", "https://"))
                or any(c in url for c in " \r\n\t")):
        return None, "Adresse de notification invalide (http:// ou https://)"
    p["webhook_url"] = url
    if p["webhook_format"] not in FORMATS:
        return None, "Format de notification invalide"
    if p["lang"] not in LANGS:
        p["lang"] = "fr"
    return p, None


def load_prefs(conn, owner: str) -> dict:
    row = conn.execute("SELECT prefs FROM alert_prefs WHERE owner=?", (owner,)).fetchone()
    stored = {}
    if row:
        try:
            stored = json.loads(row["prefs"] or "{}")
        except ValueError:
            stored = {}
    p, err = validate_prefs(stored if isinstance(stored, dict) else {})
    return p if p and not err else dict(DEFAULT_PREFS)


def save_prefs(conn, owner: str, prefs: dict) -> None:
    conn.execute(
        "INSERT INTO alert_prefs (owner, prefs) VALUES (?,?)"
        " ON CONFLICT(owner) DO UPDATE SET prefs=excluded.prefs",
        (owner, json.dumps(prefs, ensure_ascii=False)))


def marks(conn, owner: str) -> dict:
    row = conn.execute("SELECT read_at, notified_at, scanned_at FROM alert_prefs WHERE owner=?",
                       (owner,)).fetchone()
    return dict(row) if row else {"read_at": None, "notified_at": None, "scanned_at": None}


def _set_mark(conn, owner: str, col: str, value: str) -> None:
    assert col in ("read_at", "notified_at", "scanned_at")
    conn.execute(
        f"INSERT INTO alert_prefs (owner, prefs, {col}) VALUES (?, '{{}}', ?)"
        f" ON CONFLICT(owner) DO UPDATE SET {col}=excluded.{col}", (owner, value))


def mark_read(conn, owner: str, when: str | None = None) -> str:
    when = when or now_iso()
    _set_mark(conn, owner, "read_at", when)
    return when


# ------------------------------------------------------------------ échéances
def _occurrences(next_date: str, step: int, start: date, end: date) -> list[date]:
    """Dates d'occurrence d'une règle dans ]start, end] : jour de next_date,
    ramené au dernier jour des mois plus courts. (src.household ramène au 28
    pour ses totaux mensuels ; ici c'est la date exacte qui compte.)"""
    try:
        d = date.fromisoformat((next_date or "")[:10])
    except ValueError:
        return []
    import calendar
    day0 = d.day
    y, m = d.year, d.month
    out, n = [], 0
    while n < 600:
        occ = date(y, m, min(day0, calendar.monthrange(y, m)[1]))
        if occ > end:
            break
        if occ > start:
            out.append(occ)
        m += step
        y, m = y + (m - 1) // 12, (m - 1) % 12 + 1
        n += 1
    return out


def _due_rules(conn, owners, today, horizon, out):
    ph = ",".join("?" * len(owners))
    end = today + timedelta(days=horizon)
    rows = conn.execute(
        "SELECT r.id, r.label, r.amount, r.freq, r.months_int, r.next_date, r.kind,"
        " a.id AS account_id, a.name AS account, a.owner, a.currency, a.fx_override"
        " FROM income_rules r JOIN accounts a ON a.id=r.account_id"
        f" WHERE a.owner IN ({ph}) AND r.active=1 AND a.active=1", owners).fetchall()
    for r in rows:
        step = _FREQ.get(r["freq"], max(1, int(r["months_int"] or 1)))
        if step < 3:
            continue  # mensuel / bimestriel : routinier, pas une échéance à rappeler
        for occ in _occurrences(r["next_date"], step, today - timedelta(days=1), end):
            days = (occ - today).days
            expense = (r["kind"] or "income") == "expense"
            sev = "medium" if expense and days <= 3 else "low"
            out.add("due_rule", "due", sev, f"due_rule:{r['id']}:{occ.isoformat()}",
                    page="rev", account_id=r["account_id"], account=r["account"],
                    owner=r["owner"], date_=occ.isoformat(),
                    amount=_eur(conn, abs(r["amount"] or 0), r["currency"], today.isoformat(),
                                r["fx_override"]),
                    params={"label": r["label"], "days": days,
                            "type": "expense" if expense else "income"})
            break  # la prochaine occurrence suffit


def _due_leases(conn, owners, today, horizon, out):
    ph = ",".join("?" * len(owners))
    end = today + timedelta(days=max(horizon, LEASE_DAYS))
    for c in conn.execute(
            "SELECT c.id, c.tenant, c.end_date, c.rent_monthly, c.owner,"
            " a.id AS account_id, a.name AS account FROM loc_contracts c"
            " JOIN accounts a ON a.id=c.account_id"
            f" WHERE c.owner IN ({ph}) AND c.active=1 AND COALESCE(c.end_date,'')<>''",
            owners).fetchall():
        try:
            d = date.fromisoformat(c["end_date"][:10])
        except ValueError:
            continue
        if not (today <= d <= end):
            continue
        days = (d - today).days
        out.add("due_lease", "due", "medium" if days <= 30 else "low",
                f"due_lease:{c['id']}:{d.isoformat()}", page="est",
                account_id=c["account_id"], account=c["account"], owner=c["owner"],
                date_=d.isoformat(), params={"tenant": c["tenant"], "days": days,
                                             "rent": c["rent_monthly"]})


def _cf_initial_delay(p: dict, today: date) -> int:
    """Jours écoulés depuis l'échéance initiale (début + durée), 0 si inconnue ou future."""
    from src.crowdfund import add_months, parse_date
    start = parse_date(p.get("start_date"))
    months = p.get("duration_months")
    if start is None or not months:
        return 0
    try:
        initial = add_months(start, int(months))
    except (TypeError, ValueError):
        return 0
    return max(0, (today - initial).days)


def _due_crowdfunding(conn, owners, today, horizon, out):
    from src.crowdfund import project_computed
    ph = ",".join("?" * len(owners))
    end = today + timedelta(days=horizon)
    for row in conn.execute(
            f"SELECT * FROM cf_projects WHERE owner IN ({ph})"
            " AND status IN ('en_cours', 'retard')", owners).fetchall():
        p = project_computed(row, today)
        due = round(max(0.0, (p.get("invested") or 0) - (p.get("repaid_capital") or 0)), 2)
        base = {"page": "crowd", "account": p["name"], "owner": p["owner"]}
        params = {"platform": p.get("platform") or "", "name": p["name"]}
        if p["status"] == "retard" or p["is_late"]:
            days = p["days_delayed"]
            shown_due = p.get("expected_end_date")
            if not days:
                # Statut « retard » posé par la plateforme : l'échéance affichée
                # est souvent déjà reportée (donc dans le futur). Le retard se
                # mesure alors depuis l'échéance initiale du contrat (début +
                # durée) ; sans elle, on ne chiffre pas le retard.
                days = _cf_initial_delay(p, today)
            ls = p.get("late_severity")
            if ls == "critique" or days > CF_LATE_HIGH_DAYS:
                sev = "high"
            elif ls == "negligeable":
                sev = "low"
            else:
                sev = "medium"
            out.add("cf_late", "due", sev, f"cf_late:{p['id']}", **base,
                    date_=shown_due, amount=due,
                    params={**params, "days": days or None})
            continue
        exp = p.get("expected_end_date")
        if not exp:
            continue
        d = date.fromisoformat(exp[:10])
        if today <= d <= end:
            out.add("due_cf", "due", "low", f"due_cf:{p['id']}:{d.isoformat()}", **base,
                    date_=d.isoformat(), amount=due,
                    params={**params, "days": (d - today).days})


def _due_goals(conn, owners, settings, today, out):
    from src.goals import goal_progress
    ph = ",".join("?" * len(owners))
    end = today + timedelta(days=GOAL_DAYS)
    for g in conn.execute(f"SELECT * FROM goals WHERE owner IN ({ph}) AND active=1",
                          owners).fetchall():
        g = dict(g)
        g_owners = owners if g.get("family") else [g["owner"]]
        pr = goal_progress(conn, g, g_owners, settings, today=today)
        st = pr["status"]
        if st in ("reached", "no_target"):
            continue
        td = pr.get("target_date")
        base = {"page": "goal", "account": g["name"], "owner": g["owner"],
                "amount": pr.get("remaining")}
        params = {"name": g["name"], "progress": pr.get("progress_pct"),
                  "required": pr.get("required_month")}
        if td:
            d = date.fromisoformat(td[:10])
            if d < today:
                out.add("goal_missed", "due", "medium", f"goal_missed:{g['id']}:{td[:10]}",
                        **base, date_=td[:10], params=params)
                continue
            if d <= end:
                out.add("goal_due", "due", "medium" if st == "behind" else "low",
                        f"goal_due:{g['id']}:{td[:10]}", **base, date_=td[:10],
                        params={**params, "days": (d - today).days, "behind": st == "behind"})
                continue
        if st == "behind":
            out.add("goal_behind", "due", "low", f"goal_behind:{g['id']}:{td or ''}", **base,
                    date_=td, params=params)


def deadlines(conn, owners: list[str], settings: dict, today: date, horizon: int) -> dict:
    """Échéances du périmètre (liste d'alertes de type « due »)."""
    out = anomalies_engine._Out()
    errors = []
    if owners:
        for name, fn in (
                ("rules", lambda: _due_rules(conn, owners, today, horizon, out)),
                ("leases", lambda: _due_leases(conn, owners, today, horizon, out)),
                ("crowdfunding", lambda: _due_crowdfunding(conn, owners, today, horizon, out)),
                ("goals", lambda: _due_goals(conn, owners, settings, today, out))):
            try:
                fn()
            except Exception:  # une source cassée ne masque pas les autres
                log.exception("alertes : échéances %s en échec", name)
                errors.append("due_" + name)
    return {"items": out.items, "errors": errors}


# ------------------------------------------------------------------ synthèse
def collect(conn, owners: list[str], settings: dict, alloc_cfg: dict | None, prefs: dict,
            today: date | None = None, ignored: set | None = None) -> dict:
    """Alertes actives du périmètre selon les réglages (sans état « nouveau »)."""
    today = today or date.today()
    ignored = ignored or set()
    items, errors = [], []
    level = prefs.get("anomalies", "medium")
    if level != "off" or prefs.get("allocation"):
        ano = anomalies_engine.scan(conn, owners, settings,
                                    alloc_cfg if prefs.get("allocation") else None,
                                    today=today, ignored=ignored)
        errors += ano.get("errors") or []
        max_rank = _SEV_RANK.get(level, -1)
        for it in ano["items"]:
            if it["category"] == "allocation":
                if prefs.get("allocation"):
                    items.append({**it, "kind": "allocation"})
            elif level != "off" and _SEV_RANK[it["severity"]] <= max_rank:
                items.append({**it, "kind": "anomaly"})
    if prefs.get("due"):
        dl = deadlines(conn, owners, settings, today, int(prefs.get("due_days") or 14))
        errors += dl["errors"]
        items += [{**it, "kind": "due", "ignored": False} for it in dl["items"]
                  if it["key"] not in ignored]
    items.sort(key=lambda x: (_SEV_RANK[x["severity"]], _KIND_RANK[x["kind"]],
                              x["date"] or "9999", -abs(x["amount"] or 0), x["key"]))
    return {"today": today.isoformat(), "items": items, "errors": errors}


def sync_state(conn, owner: str, items: list[dict], read_at: str | None,
               when: str | None = None) -> list[dict]:
    """Enregistre la première apparition des alertes, oublie celles qui ont
    disparu, et annote chaque alerte (first_seen, new)."""
    when = when or now_iso()
    known = {r["akey"]: r["first_seen"] for r in conn.execute(
        "SELECT akey, first_seen FROM alert_state WHERE owner=?", (owner,))}
    current = {it["key"] for it in items}
    fresh = [(owner, k, when) for k in current if k not in known]
    if fresh:
        conn.executemany(
            "INSERT OR IGNORE INTO alert_state (owner, akey, first_seen) VALUES (?,?,?)", fresh)
    gone = [(owner, k) for k in known if k not in current]
    if gone:
        conn.executemany("DELETE FROM alert_state WHERE owner=? AND akey=?", gone)
    out = []
    for it in items:
        fs = known.get(it["key"], when)
        out.append({**it, "first_seen": fs, "new": read_at is None or fs > read_at})
    return out


def summarize(items: list[dict]) -> dict:
    return {
        "total": len(items),
        "new": sum(1 for x in items if x.get("new")),
        "counts": {s: sum(1 for x in items if x["severity"] == s) for s in SEVERITIES},
        "kinds": {k: sum(1 for x in items if x["kind"] == k) for k in KINDS},
    }


# ------------------------------------------------------------------ messages externes
_TITLES = {
    "fr": {
        "fx_missing": "Taux de change manquant", "fx_stale": "Taux de change périmé",
        "no_valuation": "Compte jamais valorisé", "future_valuation": "Valorisation datée dans le futur",
        "stale": "Valorisation périmée", "auto_empty": "Mise à jour automatique sans source",
        "price_stale": "Cours périmés", "value_jump": "Saut de valeur", "frozen": "Valeur figée",
        "unexplained": "Variation inexpliquée", "market_jump": "Effet marché inhabituel",
        "dup_tx": "Opérations en double", "dup_val": "Valorisations contradictoires",
        "dup_account": "Comptes en double", "closed_value": "Compte clos non soldé",
        "overdraft": "Découvert", "negative_value": "Valeur négative",
        "future_tx": "Opération datée dans le futur", "loan_over": "Restant dû supérieur au capital",
        "flow_missing": "Échéance prévue introuvable", "rule_drift": "Règle à ajuster",
        "unplanned_big": "Grosse dépense imprévue", "fee_high": "Frais élevés",
        "fee_unknown": "Frais non renseignés", "alloc_drift": "Écart d'allocation",
        "due_rule": "Échéance à venir", "due_lease": "Fin de bail",
        "due_cf": "Remboursement de crowdfunding prévu", "cf_late": "Projet de crowdfunding en retard",
        "goal_due": "Date d'objectif proche", "goal_missed": "Objectif non atteint à la date prévue",
        "goal_behind": "Objectif en retard sur sa trajectoire",
        "backup_local": "Sauvegarde automatique en échec",
        "backup_late": "Sauvegarde sur l'autre machine en échec",
    },
    "en": {
        "fx_missing": "Missing exchange rate", "fx_stale": "Outdated exchange rate",
        "no_valuation": "Account never valued", "future_valuation": "Valuation dated in the future",
        "stale": "Outdated valuation", "auto_empty": "Automatic update with no source",
        "price_stale": "Outdated prices", "value_jump": "Value jump", "frozen": "Frozen value",
        "unexplained": "Unexplained change", "market_jump": "Unusual market effect",
        "dup_tx": "Duplicate operations", "dup_val": "Conflicting valuations",
        "dup_account": "Duplicate accounts", "closed_value": "Closed account not emptied",
        "overdraft": "Overdraft", "negative_value": "Negative value",
        "future_tx": "Operation dated in the future", "loan_over": "Outstanding above amount borrowed",
        "flow_missing": "Planned payment not found", "rule_drift": "Rule to adjust",
        "unplanned_big": "Large unplanned expense", "fee_high": "High fees",
        "fee_unknown": "Fees not entered", "alloc_drift": "Allocation drift",
        "due_rule": "Upcoming payment", "due_lease": "Lease ending",
        "due_cf": "Crowdfunding repayment due", "cf_late": "Crowdfunding project late",
        "goal_due": "Goal date approaching", "goal_missed": "Goal not reached by its date",
        "goal_behind": "Goal behind schedule",
        "backup_local": "Automatic backup failing",
        "backup_late": "Backup to the other machine failing",
    },
}
_TXT = {
    "fr": {"title": "Patrimony : {n} nouvelle(s) alerte(s)", "more": "… et {n} autre(s)",
           "open": "Détails dans Patrimony → Alertes.",
           "test_title": "Patrimony : test de notification",
           "test_body": "Les alertes de Patrimony arriveront ici."},
    "en": {"title": "Patrimony: {n} new alert(s)", "more": "… and {n} more",
           "open": "Details in Patrimony → Alerts.",
           "test_title": "Patrimony: test notification",
           "test_body": "Patrimony alerts will arrive here."},
}
_ICON = {"high": "🔴", "medium": "🟠", "low": "🔵"}


def _lang(prefs: dict) -> str:
    return "en" if prefs.get("lang") in ("en", "de") else "fr"


def _money(x: float, lang: str) -> str:
    s = f"{abs(x):,.0f}"
    s = s.replace(",", " " if lang == "fr" else ",")
    return ("-" if x < 0 else "") + s + " €"


def format_message(items: list[dict], prefs: dict) -> tuple[str, str, str]:
    """(titre, corps, gravité max) d'un message externe."""
    lang = _lang(prefs)
    titles, txt = _TITLES[lang], _TXT[lang]
    lines = []
    for it in items[:MAX_LINES]:
        label = titles.get(it["code"], it["code"])
        p = it.get("params") or {}
        extra = p.get("label") or p.get("tenant") or ""
        parts = [f"{_ICON[it['severity']]} {label}"]
        who = it.get("account") or ""
        if extra and extra != who:
            who = f"{who} · {extra}" if who else extra
        if who:
            parts.append(who)
        if it.get("date") and it["kind"] == "due":
            parts.append(it["date"])
        if it.get("amount") is not None:
            parts.append(_money(it["amount"], lang))
        lines.append(" — ".join(parts))
    if len(items) > MAX_LINES:
        lines.append(txt["more"].format(n=len(items) - MAX_LINES))
    lines.append(txt["open"])
    worst = min((it["severity"] for it in items), key=lambda s: _SEV_RANK[s], default="low")
    return txt["title"].format(n=len(items)), "\n".join(lines), worst


def _header(value: str) -> str:
    """En-tête HTTP sûr : ASCII tel quel, sinon mot encodé RFC 2047 (ntfy)."""
    try:
        value.encode("ascii")
        return value
    except UnicodeEncodeError:
        return "=?UTF-8?B?" + base64.b64encode(value.encode("utf-8")).decode("ascii") + "?="


def build_request(prefs: dict, title: str, body: str, severity: str,
                  items: list[dict] | None = None) -> urllib.request.Request:
    url, fmt = prefs["webhook_url"], prefs.get("webhook_format", "ntfy")
    headers = {"User-Agent": "Patrimony-alerts"}
    if fmt == "ntfy":
        data = body.encode("utf-8")
        headers.update({"Title": _header(title), "Tags": "moneybag",
                        "Priority": {"high": "4", "medium": "3"}.get(severity, "2"),
                        "Content-Type": "text/plain; charset=utf-8"})
    elif fmt == "discord":
        data = json.dumps({"content": (f"**{title}**\n{body}")[:1990]}).encode("utf-8")
        headers["Content-Type"] = "application/json"
    else:  # json — compatible Gotify (title, message, priority)
        data = json.dumps({
            "title": title, "message": body,
            "priority": {"high": 8, "medium": 5}.get(severity, 3),
            "alerts": [{k: it.get(k) for k in ("key", "kind", "code", "severity", "account",
                                                "date", "amount")} for it in (items or [])],
        }, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    return urllib.request.Request(url, data=data, headers=headers, method="POST")


def send(prefs: dict, title: str, body: str, severity: str,
         items: list[dict] | None = None) -> str | None:
    """Envoie un message ; renvoie None si accepté, sinon l'erreur lisible."""
    if not prefs.get("webhook_url"):
        return "Aucune adresse de notification"
    req = build_request(prefs, title, body, severity, items)
    try:
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT_S) as r:  # noqa: S310 (URL de l'utilisateur, http/https validé)
            if 200 <= r.status < 300:
                return None
            return f"HTTP {r.status}"
    except urllib.error.HTTPError as e:
        return f"HTTP {e.code}"
    except Exception as e:  # réseau, DNS, TLS…
        return str(getattr(e, "reason", e))[:200] or "Erreur réseau"


def send_test(prefs: dict) -> str | None:
    txt = _TXT[_lang(prefs)]
    return send(prefs, txt["test_title"], txt["test_body"], "low", [])


# ------------------------------------------------------------------ passage automatique
def _connect(db_path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _backup_alerts(owner: str, ignored: set) -> list[dict]:
    """Sauvegardes en retard, locale ou sur une autre machine (administrateur seulement)."""
    from src import localbackup, offsite
    out = []
    for code, st in (("backup_local", localbackup.late()), ("backup_late", offsite.late())):
        if st is None:
            continue
        day = _dt.datetime.fromtimestamp(st["ref"], _dt.timezone.utc).date().isoformat()
        key = f"{code}:{day}"       # une nouvelle panne redevient une nouvelle alerte
        if key not in ignored:
            out.append({"key": key, "code": code, "category": "backup", "severity": "high",
                        "kind": "anomaly", "page": "params", "account_id": None, "account": None,
                        "owner": owner, "date": day, "amount": None, "ignored": False,
                        "params": {"days": st["days"], "error": st["error"]}})
    return out


def scan_owner(conn, user: sqlite3.Row, prefs: dict, today: date | None = None,
               when: str | None = None) -> tuple[list[dict], list[str], list[str]]:
    """(alertes, contrôles en échec, périmètre) d'un utilisateur (son périmètre, + famille si réglé), état
    synchronisé. Utilisé par la route et par le passage automatique."""
    from src import allocation
    from src.routes.system import _get_settings
    from src.security import _visible_owners
    owner = user["username"]
    fam = bool(prefs.get("family")) and user["role"] == "admin"
    owners = _visible_owners(conn, user, fam, None)
    settings = _get_settings(conn, owner)
    cfg = allocation.load_config(conn, owner, fam)
    ignored = {r["akey"] for r in conn.execute(
        "SELECT akey FROM anomaly_ignores WHERE owner=?", (owner,))}
    res = collect(conn, owners, settings, cfg, prefs, today=today, ignored=ignored)
    found = res["items"]
    if user["role"] == "admin" and prefs.get("anomalies") != "off":
        found = _backup_alerts(owner, ignored) + found
    items = sync_state(conn, owner, found, marks(conn, owner)["read_at"], when)
    return items, res["errors"], owners


def tick(db_path: str, now: _dt.datetime | None = None) -> list[str]:
    """Envoi externe : pour chaque utilisateur avec une adresse configurée,
    au plus une fois par heure, envoie les alertes apparues depuis le dernier
    envoi. Retourne la liste des utilisateurs notifiés."""
    now = now or _dt.datetime.now(_dt.timezone.utc)
    when = _fmt(now)
    limit = _fmt(now - _dt.timedelta(seconds=SCAN_EVERY_S - 60))
    sent = []
    conn = _connect(db_path)
    try:
        rows = conn.execute(
            "SELECT p.owner, p.prefs, p.notified_at, p.scanned_at, u.username, u.role"
            " FROM alert_prefs p JOIN users u ON u.username=p.owner"
            " WHERE u.mode='standard'").fetchall()
    except sqlite3.Error:
        conn.close()
        return sent
    try:
        for r in rows:
            prefs = load_prefs(conn, r["owner"])
            if not prefs["webhook_url"] or (r["scanned_at"] and r["scanned_at"] > limit):
                continue
            try:
                items, _, _ = scan_owner(conn, r, prefs, when=when)
                _set_mark(conn, r["owner"], "scanned_at", when)
                conn.commit()
            except Exception:
                conn.rollback()
                log.exception("alertes : passage en échec pour %s", r["owner"])
                continue
            last = r["notified_at"]
            fresh = [x for x in items if last is None or x["first_seen"] > last]
            if not fresh:
                continue
            title, body, sev = format_message(fresh, prefs)
            err = send(prefs, title, body, sev, fresh)
            if err:
                # pas de repère mis à jour : nouvel essai au passage suivant
                log.warning("alertes : envoi en échec pour %s : %s", r["owner"], err)
                continue
            _set_mark(conn, r["owner"], "notified_at", when)
            conn.commit()
            sent.append(r["owner"])
    finally:
        conn.close()
    return sent
