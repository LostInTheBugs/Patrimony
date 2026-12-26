"""Moteur de fiabilité des données (R1, SPEC-fiabilite.md §1).

Répond à « quelles données sont périmées, manquantes, saisies à la main ou
mises à jour automatiquement ? » pour les comptes actifs d'une liste de
proprio : dernière valorisation, seuil de péremption par classe d'actif et
par origine (manual/auto), taux de change manquants ou périmés, prix
manquants ou périmés, sauts de valeur suspects.

Domaine PUR : aucune dépendance vers FastAPI ni src/app.py — la connexion
est passée en paramètre (row_factory sqlite3.Row côté appelant). Lecture
seule : aucune écriture en base, aucun appel réseau — les taux sont lus
dans fx_rates via src/fx.lookup (« 1 EUR = X devises », valeur EUR =
native / rate).
"""

import sqlite3
from datetime import date, datetime

from src import cf_loss, crowdfund, fx
from src.config import CF_LOSS_DEFAULTS, CF_LOSS_KEYS
from src.review import monthly_review
from src.tax.rules import ruleset_or_latest

# Seuil de péremption (jours) de la saisie manuelle, par classe d'actif.
STALE_DAYS = {"comptes": 45, "epargne": 45, "bourse": 45, "immobilier": 400,
              "crowdfunding": 45, "crypto": 30, "metaux": 120, "divers": 200}
STALE_DAYS_AUTO = 7          # comptes valuation_mode='auto' ou dernière source cw/cf/auto
STALE_DEFAULT = 90           # classe inconnue
FX_STALE_DAYS = fx.STALE_DAYS
PRICE_STALE_DAYS = 7
JUMP_PCT = 50                # écart dernière/avant-dernière valo, en %
AUTO_SOURCES = {"auto", "cw", "cf"}

# Classes pour lesquelles le coût d'acquisition n'est pas attendu :
# pas d'issue `no_cost_basis`.
_NO_COST_BASIS_EXEMPT = ("comptes", "epargne", "crowdfunding")

_SEVERITY = {"missing": 3, "stale": 2, "warn": 1, "ok": 0}


def _parse_date(s) -> date | None:
    """Date ISO ou datetime ISO → date (comparaison sur [:10]), None sinon."""
    if not s:
        return None
    try:
        return date.fromisoformat(str(s)[:10])
    except ValueError:
        return None


def _module_fed(conn, aid: int) -> bool:
    """Le compte est-il alimenté par le module Crypto (wallet) ou Crowdfunding ?"""
    for table in ("cw_wallets", "cf_platforms"):
        try:
            if conn.execute(f"SELECT 1 FROM {table} WHERE account_id=? LIMIT 1", (aid,)).fetchone():
                return True
        except sqlite3.OperationalError:   # table absente (base ancienne)
            pass
    return False


def _cf_data_date(conn, aid: int) -> date | None:
    """Date locale des dernières données reçues (capture, import ou saisie) si le
    compte est une plateforme crowdfunding, None sinon. Sa valorisation, elle,
    est toujours datée du dernier recalcul, commun à toutes les plateformes."""
    try:
        r = conn.execute(
            "SELECT data_at FROM cf_platforms WHERE account_id=?", (aid,)).fetchone()
        if r is None or not r["data_at"]:
            return None
        return datetime.fromisoformat(r["data_at"]).astimezone().date()
    except (sqlite3.OperationalError, ValueError):   # base ancienne, date illisible
        return None


def data_health(conn, owners: list[str], today: date | None = None,
                asof: bool = False) -> dict:
    """Tableau de fiabilité des comptes actifs de `owners` (SPEC §1).

    `today` défaut date.today(). Retourne un dict : `today`, `score`
    (part EUR des comptes « ok », 1 décimale, null si aucune valeur
    connue), `counts`, `by_origin`, `oldest`, `fx` (une entrée par devise
    ≠ EUR sans override — `stale` vrai même sans aucun taux) et `accounts`
    trié par severity desc, puis days desc (None en premier), puis name.

    `asof` : état des données à la date `today` PASSÉE (rapport d'une année
    close) — valorisations et taux postérieurs ignorés, cours non contrôlés
    (seul le dernier est conservé).
    """
    today = today or date.today()
    today_iso = today.isoformat()

    rows = []
    if owners:
        ph = ",".join("?" * len(owners))
        rows = conn.execute(
            "SELECT id, name, asset_class, currency, fx_override, valuation_mode,"
            " symbol, cost_basis, open_date, close_date, wrapper FROM accounts"
            f" WHERE owner IN ({ph}) AND active=1"
            " AND (close_date IS NULL OR close_date = '' OR close_date >= ?)",
            [*owners, today_iso],
        ).fetchall()

    # Taux de change : calculés une fois par devise ≠ EUR sans override.
    fx_info: dict[str, dict] = {}
    for a in rows:
        ccy = a["currency"] or "EUR"
        if ccy == "EUR" or a["fx_override"]:
            continue
        if ccy not in fx_info:
            r = conn.execute(
                "SELECT MAX(rate_date) AS d FROM fx_rates WHERE ccy=? AND rate_date<=?",
                (ccy, today_iso)
            ).fetchone()
            last_fx = _parse_date(r["d"] if r else None)
            days_fx = (today - last_fx).days if last_fx else None
            fx_info[ccy] = {
                "ccy": ccy,
                "last_date": last_fx.isoformat() if last_fx else None,
                "days": days_fx,
                "stale": last_fx is None or days_fx > FX_STALE_DAYS,
            }

    out: list[tuple[int, dict]] = []
    for a in rows:
        aid = a["id"]
        cls = a["asset_class"]
        ccy = a["currency"] or "EUR"
        mode = a["valuation_mode"] or "manual"
        symbol = a["symbol"] or ""

        vals = conn.execute(
            "SELECT val_date, value, source FROM valuations"
            " WHERE account_id=? AND substr(val_date,1,10) <= ?"
            " ORDER BY val_date DESC, id DESC LIMIT 2",
            (aid, today_iso if asof else "9999-12-31"),
        ).fetchall()
        n_vals = conn.execute(
            "SELECT COUNT(*) AS n FROM valuations WHERE account_id=?", (aid,)
        ).fetchone()["n"]

        last_d = _parse_date(vals[0]["val_date"]) if vals else None
        last_source = vals[0]["source"] if vals else None
        value = vals[0]["value"] if vals else None
        cf_d = _cf_data_date(conn, aid) if vals and not asof else None
        if cf_d:
            last_d = cf_d
        days = (today - last_d).days if last_d else None

        origin = "auto" if (mode == "auto" or last_source in AUTO_SOURCES) else "manual"
        # plateforme crowdfunding : calculée par le module, mais ses données ne
        # bougent que lorsqu'on relance une capture → seuil de la classe
        threshold = (STALE_DAYS_AUTO if origin == "auto" and not cf_d
                     else STALE_DAYS.get(cls, STALE_DEFAULT))

        # Valeur en EUR : EUR → value ; sinon value / rate (None si pas de taux).
        value_eur = None
        if value is not None:
            if ccy == "EUR":
                value_eur = value
            else:
                rate = fx.lookup(conn, ccy, today_iso, a["fx_override"])
                if rate:
                    value_eur = value / rate["rate"]

        issues: list[str] = []
        critical = warn = False

        if not vals:
            issues.append("no_valuation")          # critique
            critical = True
        if last_d and last_d > today:
            issues.append("future_date")           # critique
            critical = True
        if days is not None and days > threshold:
            issues.append("stale")                 # critique si days > 2× seuil
            if days > 2 * threshold:
                critical = True
            else:
                warn = True
        if ccy != "EUR" and not a["fx_override"]:
            info = fx_info.get(ccy)
            if info["last_date"] is None:
                issues.append("fx_missing")        # critique
                critical = True
            elif info["stale"]:
                issues.append("fx_stale")          # avertissement
                warn = True
        if mode == "auto":
            if cls == "bourse":
                n_pos = conn.execute(
                    "SELECT COUNT(*) AS n FROM positions"
                    " WHERE account_id=? AND active=1", (aid,)
                ).fetchone()["n"]
                empty = n_pos == 0
            else:
                # Comptes-auto alimentés par un module (wallet crypto
                # cw_wallets, plateforme crowdfunding cf_platforms) : pas de
                # symbole par conception, la source est le module lui-même.
                empty = not symbol and not _module_fed(conn, aid)
            if empty:
                issues.append("auto_empty")        # critique
                critical = True
        symbols: list[str] = []
        if origin == "auto" and not asof:
            to_check = [symbol] if symbol else []
            for p in conn.execute(
                "SELECT symbol FROM positions WHERE account_id=? AND active=1"
                " AND symbol <> ''", (aid,)
            ):
                if p["symbol"] not in to_check:
                    to_check.append(p["symbol"])
            for sym in to_check:
                pr = conn.execute(
                    "SELECT ts FROM prices WHERE symbol=?", (sym,)
                ).fetchone()
                pts = _parse_date(pr["ts"]) if pr else None
                if pts is None or (today - pts).days > PRICE_STALE_DAYS:
                    symbols.append(sym)
            if symbols:
                issues.append("price_stale")       # avertissement
                warn = True
        jump_pct = None
        if len(vals) == 2 and vals[1]["value"]:
            pct = abs(value / vals[1]["value"] - 1) * 100
            if pct > JUMP_PCT:
                issues.append("jump")              # info
                jump_pct = round(pct, 1)
        if cls not in _NO_COST_BASIS_EXEMPT and not a["cost_basis"]:
            issues.append("no_cost_basis")         # info

        if "no_valuation" in issues:
            status = "missing"
        elif critical:
            status = "stale"
        elif warn:
            status = "warn"
        else:
            status = "ok"

        out.append((_SEVERITY[status], {
            "id": aid, "name": a["name"], "cls": cls, "ccy": ccy,
            "wrapper": a["wrapper"] or "", "origin": origin, "mode": mode,
            "last_date": last_d.isoformat() if last_d else None,
            "last_source": last_source, "days": days, "threshold": threshold,
            "n_vals": n_vals,
            "value": round(value, 2) if value is not None else None,
            "value_eur": round(value_eur, 2) if value_eur is not None else None,
            "status": status, "issues": issues, "symbols": symbols,
            "jump_pct": jump_pct,
        }))

    # Tri : severity desc, puis days desc (None en premier), puis name.
    out.sort(key=lambda r: (-r[0], r[1]["days"] is not None,
                            -(r[1]["days"] or 0), r[1]["name"]))
    accounts_out = [d for _, d in out]

    counts = {"total": len(accounts_out), "ok": 0, "warn": 0, "stale": 0,
              "missing": 0}
    for d in accounts_out:
        counts[d["status"]] += 1

    by_origin = {"auto": {"n": 0, "value_eur": 0.0},
                 "manual": {"n": 0, "value_eur": 0.0}}
    total_eur = ok_eur = 0.0
    for d in accounts_out:
        grp = by_origin[d["origin"]]
        grp["n"] += 1
        if d["value_eur"] is not None:
            grp["value_eur"] += d["value_eur"]
            total_eur += d["value_eur"]
            if d["status"] == "ok":
                ok_eur += d["value_eur"]
    for grp in by_origin.values():
        grp["value_eur"] = round(grp["value_eur"], 2)

    oldest = None
    dated = [d for d in accounts_out if d["days"] is not None]
    if dated:
        o = max(dated, key=lambda d: d["days"])
        oldest = {"id": o["id"], "name": o["name"], "days": o["days"]}

    return {
        "today": today_iso,
        "score": round(ok_eur / total_eur * 100, 1) if total_eur else None,
        "counts": counts,
        "by_origin": by_origin,
        "oldest": oldest,
        "fx": [fx_info[c] for c in sorted(fx_info)],
        "accounts": accounts_out,
    }


def debt_gap(conn, owners: list[str], rv: dict, today: date) -> dict:
    """Restant dû DÉCLARÉ (Tableau de bord, Crédits) contre restant dû de
    l'ÉCHÉANCIER (bilan du mois en cours `rv`, rapport annuel), en EUR."""
    planned = {ln["id"]: ln for ln in rv["loans"]}
    rows, declared = [], 0.0
    if owners:
        ph = ",".join("?" * len(owners))
        for ln in conn.execute(
                "SELECT id, name, currency, principal_remaining FROM loans"
                f" WHERE active=1 AND owner IN ({ph}) ORDER BY name", owners):
            rate = fx.lookup(conn, ln["currency"] or "EUR", today.isoformat())
            if rate is None:               # exclu des deux côtés
                continue
            rest = float(ln["principal_remaining"] or 0) / rate["rate"]
            plan = planned.get(ln["id"], {"rest1": 0.0, "declared_only": False})
            declared += rest
            rows.append({"name": ln["name"], "declared": round(rest, 2),
                         "schedule": plan["rest1"], "gap": round(rest - plan["rest1"], 2),
                         "no_schedule": plan["declared_only"]})
    return {"declared": round(declared, 2), "schedule": rv["debts"]["end"],
            "gap": round(declared - rv["debts"]["end"], 2), "loans": rows,
            "net_dashboard": round(rv["assets"]["end"] - declared, 2)}


def cross_check(conn, owners: list[str], today: date | None = None) -> dict:
    """Chiffres voisins qui diffèrent d'une page à l'autre, avec leur écart :
    dettes et patrimoine net (`debt_gap`) ; crowdfunding, gain réel (valeur des
    plateformes − dépôts) contre gain théorique des projets (perçu + intérêts
    courus − pertes)."""
    today = today or date.today()
    rv = monthly_review(conn, owners, today.isoformat()[:7], today=today)
    debts = debt_gap(conn, owners, rv, today)
    out = {"debts": debts, "crowdfunding": None,
           "net": {"dashboard": debts["net_dashboard"], "review": rv["net"]["end"]}}
    ov = crowdfund.overview_rows(conn, owners) if owners else {"platforms": []}
    if ov["platforms"] and ov["total"]["gain"] is not None:
        s = crowdfund.summary_agg(conn, owners)
        out["crowdfunding"] = {
            "gain": ov["total"]["gain"], "theoretical": s["net"],
            "accrued": s["accrued_interest"],
            "gap": round(s["net"] - ov["total"]["gain"], 2)}
    return out


def estimates(conn, owners: list[str], settings: dict, today: date | None = None) -> list[dict]:
    """Chiffres de l'application qui sont des ESTIMATIONS pour ces comptes, avec
    ce qui limite leur portée (codes traduits par l'interface et le PDF)."""
    today = today or date.today()
    if not owners:
        return []
    settings = {**CF_LOSS_DEFAULTS, **settings}
    out = []
    ls = cf_loss.estimate(conn, owners, settings, today=today)
    if ls["total"]["count"]:
        out.append({"code": "cf_loss", "amount": ls["total"]["loss"],
                    "count": ls["total"]["count"], "rates": ls["rates"],
                    "default_rates": all(float(settings[k]) == float(CF_LOSS_DEFAULTS[k])
                                         for k in CF_LOSS_KEYS)})
    ph = ",".join("?" * len(owners))
    accs = conn.execute(
        "SELECT asset_class, tax_country, open_date, close_date FROM accounts"
        f" WHERE active=1 AND owner IN ({ph})", owners).fetchall()
    accs = [a for a in accs if fx.is_open(a, today.isoformat())]
    notices: list[str] = []
    countries = sorted({(a["tax_country"] or "").lower() for a in accs} & {"fr", "lu"})
    for c in countries:
        rules, _year, fallback = ruleset_or_latest(c, today.year)
        notices += [n for n in (rules.get("notice"), rules.get("scale_notice"),
                                "RULESET_FALLBACK" if fallback else None)
                    if n and n not in notices]
    out.append({"code": "tax", "countries": countries, "notices": notices})
    if any(a["asset_class"] == "immobilier" for a in accs):
        out.append({"code": "property"})
    if conn.execute(f"SELECT 1 FROM cw_wallets WHERE owner IN ({ph}) LIMIT 1",
                    owners).fetchone():
        out.append({"code": "crypto_cost"})
    out.append({"code": "projection"})
    return out
