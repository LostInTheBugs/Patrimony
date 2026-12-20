"""Analyse des frais — moteur (roadmap v2 n° 4, 2026.12.028).

Ce que coûtent les placements, compte par compte, et ce que ces frais
représentent à long terme. Deux sources :

- les TAUX saisis sur chaque compte (colonnes de ``accounts``) :
  ``fees_pct`` (frais de gestion annuels de l'enveloppe / du contrat / du
  mandat, en % de l'encours, colonne historique), ``fund_fees_pct`` (frais
  courants des supports : TER / OCF moyen des fonds et ETF, en %) et
  ``fixed_fees`` (frais fixes annuels en euros : droits de garde, tenue de
  compte, abonnement, cotisation de carte…) ;
- les frais CONSTATÉS sur les 12 derniers mois :
  * opérations « Frais / dépense » (``transactions.kind = 'expense'``) : toutes
    celles des comptes de placement (bourse, épargne, crypto, métaux,
    crowdfunding), et sur les autres comptes (courants, immobilier, divers)
    seulement celles dont la note parle de frais (``FEE_RE``). Rangées en
    « courtage » si la note parle d'ordre / courtage / commission, sinon en
    « autres frais » ;
  * crowdfunding : opérations de plateforme dont le type contient « frais »
    ou « commission » (ex. Bricks « Frais d'achat marketplace »), rattachées au
    compte-auto de la plateforme ;
  * crypto : gaz brûlé par les transactions sortantes des wallets suivis
    (``cw_transfers`` marqués ``_EXT_FEE_SEQ``), converti d'USD en EUR.

Coût annuel d'un compte = encours × (gestion + supports) + frais fixes + frais
constatés sur 12 mois (supposés se répéter chaque année).

Impact long terme, sur ``years`` ans au rendement brut ``return_pct`` (par
défaut le rendement FIRE des réglages), sans nouveaux versements :
- sans frais : V × (1 + r)^n ;
- avec frais : chaque année W ← W × (1 + r) × (1 − p) − F, où p = taux
  proportionnel (gestion + supports) et F = frais fixes + frais constatés.
Le manque à gagner = écart entre les deux, intérêts composés compris : c'est
plus que la somme des frais payés, parce que l'argent prélevé ne rapporte plus.

Domaine PUR : la connexion est passée en paramètre, aucune écriture ici (la
route écrit les taux), aucun appel réseau.
"""

import re
from datetime import date, timedelta

from src import fx
from src.config import CLASS_KEYS, CLASS_META
from src.household import _members

DEFAULT_YEARS = 20
MAX_YEARS = 50
LOW_PCT = 0.5     # repère « frais bas » : ETF / gestion libre en ligne
HIGH_PCT = 1.5    # au-delà : frais élevés (contrats et fonds chargés)
MAX_PCT = 20.0    # bornes de saisie
MAX_FIXED = 100_000.0
WINDOW_DAYS = 365

# classes dont TOUTE dépense saisie est un frais (pas de dépense de vie dessus)
INVEST_CLASSES = {"bourse", "epargne", "crypto", "metaux", "crowdfunding"}
FEE_RE = re.compile(
    r"frais|commission|courtage|droits? de garde|tenue de compte|cotisation|abonnement"
    r"|agios|\bfees?\b|geb[üu]hr|kosten|\bttf\b", re.I)
TRADING_RE = re.compile(r"courtage|ordre|commission|brokerage|\bttf\b|transaction|trading", re.I)
CF_FEE_RE = re.compile(r"frais|commission", re.I)

CATEGORIES = ("management", "funds", "fixed", "trading", "other", "crowdfunding", "network")

_EXT_FEE_SEQ = 1_000_000_002  # = src.crypto._EXT_FEE_SEQ (gaz d'une tx sortante)


def _r2(x: float) -> float:
    return round(x, 2) + 0.0


def _r1(x: float) -> float:
    return round(x, 1) + 0.0


def validate(fees_pct, fund_fees_pct, fixed_fees) -> str | None:
    """Message d'erreur en français, ou None (None = champ effacé)."""
    for v, what in ((fees_pct, "Les frais de gestion"), (fund_fees_pct, "Les frais des supports")):
        if v is not None and not (0 <= v <= MAX_PCT):
            return f"{what} doivent être compris entre 0 et {MAX_PCT:g} % par an."
    if fixed_fees is not None and not (0 <= fixed_fees <= MAX_FIXED):
        return "Les frais fixes doivent être compris entre 0 et 100 000 € par an."
    return None


def _eur(conn, amount: float, ccy: str, d_iso: str, override=None) -> float | None:
    f = fx.lookup(conn, ccy or "EUR", d_iso, override)
    if f is None or not f.get("rate"):
        return None
    return amount / float(f["rate"])


def _level(pct: float | None) -> str | None:
    if pct is None:
        return None
    return "low" if pct <= LOW_PCT else ("medium" if pct <= HIGH_PCT else "high")


def project(value: float, pct: float, flat: float, rate: float, years: int) -> dict:
    """Projection annuelle d'un encours avec et sans frais.

    ``pct`` = frais proportionnels (% par an), ``flat`` = frais fixes (€ par
    an), ``rate`` = rendement brut (% par an). Renvoie les séries (année 0 à
    ``years``) sans frais, avec frais et frais cumulés payés."""
    r = rate / 100.0
    p = pct / 100.0
    v = w = value
    without, with_, paid = [_r2(value)], [_r2(value)], [0.0]
    cum = 0.0
    for _ in range(years):
        v *= 1 + r
        grown = w * (1 + r)
        fee = max(grown, 0.0) * p + flat
        w = grown - fee
        cum += fee
        without.append(_r2(v))
        with_.append(_r2(w))
        paid.append(_r2(cum))
    return {"without": without, "with": with_, "paid": paid}


def _observed(conn, accs: dict, owners: list[str], since: str | None, today_iso: str,
              fx_missing: list) -> list[dict]:
    """Frais constatés (opérations, crowdfunding, gaz) entre ``since`` (exclu,
    None = depuis toujours) et aujourd'hui inclus. Une ligne par frais :
    {account_id, date, category, amount (EUR), note}."""
    out = []
    ph = ",".join("?" * len(owners))
    lo = since or "0000-00-00"
    for t in conn.execute(
            "SELECT t.account_id, substr(t.op_date,1,10) AS d, t.amount, t.note"
            f" FROM transactions t JOIN accounts a ON a.id=t.account_id WHERE a.owner IN ({ph})"
            " AND t.kind='expense' AND substr(t.op_date,1,10) > ? AND substr(t.op_date,1,10) <= ?",
            [*owners, lo, today_iso]):
        a = accs.get(t["account_id"])
        if a is None:
            continue
        note = t["note"] or ""
        if a["asset_class"] not in INVEST_CLASSES and not FEE_RE.search(note):
            continue
        amt = _eur(conn, abs(float(t["amount"] or 0)), a["currency"], t["d"], a["fx_override"])
        if amt is None:
            fx_missing.append(a["name"])
            continue
        cat = "trading" if TRADING_RE.search(note) else "other"
        out.append({"account_id": a["id"], "date": t["d"], "category": cat,
                    "amount": amt, "note": note})
    # crowdfunding : frais de plateforme (sortie d'argent), compte-auto de la plateforme
    try:
        rows = conn.execute(
            "SELECT o.op_date, o.type, o.amount, o.status, p.account_id FROM cf_operations o"
            " JOIN cf_platforms p ON p.owner=o.owner AND p.platform=o.platform"
            f" WHERE o.owner IN ({ph}) AND o.amount < 0"
            " AND substr(o.op_date,1,10) > ? AND substr(o.op_date,1,10) <= ?",
            [*owners, lo, today_iso]).fetchall()
    except Exception:  # noqa: BLE001 — anciennes bases sans module crowdfunding
        rows = []
    for o in rows:
        if not CF_FEE_RE.search(o["type"] or "") or "nnul" in (o["status"] or ""):
            continue
        if o["account_id"] not in accs:
            continue
        out.append({"account_id": o["account_id"], "date": o["op_date"][:10],
                    "category": "crowdfunding", "amount": abs(float(o["amount"])),
                    "note": o["type"]})
    # crypto : gaz des transactions sortantes (valeur USD au jour de la tx)
    try:
        rows = conn.execute(
            "SELECT substr(t.block_time,1,10) AS d, t.usd_value, t.chain, w.account_id"
            " FROM cw_transfers t JOIN cw_wallets w ON w.id=t.wallet_id"
            f" WHERE w.owner IN ({ph}) AND t.log_index=? AND t.usd_value > 0"
            " AND substr(t.block_time,1,10) > ? AND substr(t.block_time,1,10) <= ?",
            [*owners, _EXT_FEE_SEQ, lo, today_iso]).fetchall()
    except Exception:  # noqa: BLE001
        rows = []
    for g in rows:
        if g["account_id"] not in accs:
            continue
        amt = _eur(conn, float(g["usd_value"]), "USD", g["d"])
        if amt is None:
            fx_missing.append(accs[g["account_id"]]["name"])
            continue
        out.append({"account_id": g["account_id"], "date": g["d"], "category": "network",
                    "amount": amt, "note": g["chain"] or ""})
    return out


def _monthly_last_values(conn, aid: int, today_iso: str) -> list:
    """Dernière valorisation de chaque mois (une par mois)."""
    return conn.execute(
        "SELECT val_date, value FROM ("
        " SELECT val_date, value, ROW_NUMBER() OVER ("
        "   PARTITION BY substr(val_date,1,7) ORDER BY val_date DESC, id DESC) rn"
        " FROM valuations WHERE account_id=? AND val_date <= ?)"
        " WHERE rn = 1 ORDER BY val_date", (aid, today_iso)).fetchall()


def fee_analysis(conn, owners: list[str], settings: dict, today: date | None = None,
                 years: int = DEFAULT_YEARS, return_pct: float | None = None,
                 editable_owner: str | None = None) -> dict:
    """Coût annuel des frais par compte et par nature, frais constatés et
    projection de leur impact sur ``years`` ans."""
    today = today or date.today()
    today_iso = today.isoformat()
    since = (today - timedelta(days=WINDOW_DAYS)).isoformat()
    years = max(1, min(int(years or DEFAULT_YEARS), MAX_YEARS))
    if return_pct is None:
        return_pct = float(settings.get("fire_return") or 0.0)
    return_pct = max(-5.0, min(float(return_pct), 25.0))

    ph = ",".join("?" * len(owners))
    rows = conn.execute(
        "SELECT id, owner, name, asset_class, institution, currency, fx_override, wrapper,"
        " fees_pct, fund_fees_pct, fixed_fees, close_date"
        f" FROM accounts WHERE active=1 AND owner IN ({ph})"
        " AND (close_date IS NULL OR close_date='' OR substr(close_date,1,10) > ?)"
        " ORDER BY name", [*owners, today_iso]).fetchall()
    accs = {a["id"]: a for a in rows}
    fx_missing: list[str] = []

    # valeur actuelle (dernière valorisation ≤ aujourd'hui, taux du jour de la valo)
    values: dict[int, float | None] = {}
    for a in rows:
        v = conn.execute(
            "SELECT val_date, value FROM valuations WHERE account_id=? AND val_date <= ?"
            " ORDER BY val_date DESC, id DESC LIMIT 1", (a["id"], today_iso)).fetchone()
        if v is None:
            values[a["id"]] = None
            continue
        e = _eur(conn, float(v["value"] or 0), a["currency"], v["val_date"][:10], a["fx_override"])
        if e is None:
            fx_missing.append(a["name"])
        values[a["id"]] = e

    observed = _observed(conn, accs, owners, since, today_iso, fx_missing)
    obs_all = _observed(conn, accs, owners, None, today_iso, [])
    obs_by: dict[int, dict] = {}
    for o in observed:
        d = obs_by.setdefault(o["account_id"], {c: 0.0 for c in CATEGORIES})
        d[o["category"]] += o["amount"]
    obs_all_by: dict[int, float] = {}
    for o in obs_all:
        obs_all_by[o["account_id"]] = obs_all_by.get(o["account_id"], 0.0) + o["amount"]

    accounts = []
    cat_tot = {c: 0.0 for c in CATEGORIES}
    class_tot: dict[str, float] = {}
    total_value = 0.0
    no_rate_invest = 0
    proj_with = [0.0] * (years + 1)
    proj_without = [0.0] * (years + 1)
    proj_paid = [0.0] * (years + 1)
    for a in rows:
        aid = a["id"]
        val = values.get(aid)
        v = max(val or 0.0, 0.0)
        total_value += v
        mg = float(a["fees_pct"] or 0)
        fd = float(a["fund_fees_pct"] or 0)
        fixed = float(a["fixed_fees"] or 0)
        ob = obs_by.get(aid, {c: 0.0 for c in CATEGORIES})
        cats = {"management": v * mg / 100, "funds": v * fd / 100, "fixed": fixed,
                "trading": ob["trading"], "other": ob["other"],
                "crowdfunding": ob["crowdfunding"], "network": ob["network"]}
        annual = sum(cats.values())
        observed_12m = sum(ob.values())
        has_rates = a["fees_pct"] is not None or a["fund_fees_pct"] is not None \
            or a["fixed_fees"] is not None
        if not has_rates and a["asset_class"] in ("bourse", "epargne") and v > 0:
            no_rate_invest += 1
        if annual <= 0 and not has_rates:
            if v > 0 or observed_12m:
                accounts.append({"id": aid, "owner": a["owner"], "name": a["name"],
                                 "asset_class": a["asset_class"], "institution": a["institution"] or "",
                                 "wrapper": a["wrapper"] or "", "value": _r2(v),
                                 "fees_pct": None, "fund_fees_pct": None, "fixed_fees": None,
                                 "categories": {c: 0.0 for c in CATEGORIES}, "annual": 0.0,
                                 "observed_12m": 0.0, "rate_pct": None, "level": None,
                                 "shortfall": 0.0, "paid_horizon": 0.0, "save_if_low": None,
                                 "paid_to_date": None, "paid_since": None,
                                 "has_rates": False,
                                 "editable": editable_owner is not None and a["owner"] == editable_owner})
            continue
        for c in CATEGORIES:
            cat_tot[c] += cats[c]
        class_tot[a["asset_class"]] = class_tot.get(a["asset_class"], 0.0) + annual
        pct = mg + fd
        flat = fixed + observed_12m
        pr = project(v, pct, flat, return_pct, years)
        for i in range(years + 1):
            proj_with[i] += pr["with"][i]
            proj_without[i] += pr["without"][i]
            proj_paid[i] += pr["paid"][i]
        shortfall = pr["without"][-1] - pr["with"][-1]
        save_low = None
        if pct > LOW_PCT and v > 0:
            low = project(v, LOW_PCT, flat, return_pct, years)
            save_low = _r2(low["with"][-1] - pr["with"][-1])
        # frais déjà payés (≈) : taux actuels appliqués chaque mois à la
        # dernière valorisation du mois, + frais constatés depuis toujours
        paid_prop, first_ym = 0.0, None
        if pct > 0:
            mv = _monthly_last_values(conn, aid, today_iso)
            for r in mv:
                e = _eur(conn, float(r["value"] or 0), a["currency"], r["val_date"][:10],
                         a["fx_override"])
                if e:
                    paid_prop += max(e, 0.0) * pct / 100 / 12
            if mv:
                first_ym = mv[0]["val_date"][:7]
        paid_to_date = paid_prop + obs_all_by.get(aid, 0.0)
        accounts.append({
            "id": aid, "owner": a["owner"], "name": a["name"], "asset_class": a["asset_class"],
            "institution": a["institution"] or "", "wrapper": a["wrapper"] or "",
            "value": _r2(v),
            "fees_pct": a["fees_pct"], "fund_fees_pct": a["fund_fees_pct"],
            "fixed_fees": a["fixed_fees"],
            "categories": {c: _r2(cats[c]) for c in CATEGORIES},
            "annual": _r2(annual), "observed_12m": _r2(observed_12m),
            "rate_pct": _r2(annual / v * 100) if v > 0 else None,
            "level": _level(annual / v * 100) if v > 0 and annual > 0 else None,
            "shortfall": _r2(shortfall), "paid_horizon": _r2(pr["paid"][-1]),
            "save_if_low": save_low,
            "paid_to_date": _r2(paid_to_date) if paid_to_date else None,
            "paid_since": first_ym,
            "has_rates": has_rates,
            "editable": editable_owner is not None and a["owner"] == editable_owner,
        })
    accounts.sort(key=lambda x: (-x["annual"], -x["value"], x["name"]))

    annual_total = sum(cat_tot.values())
    fee_value = sum(x["value"] for x in accounts if x["annual"] > 0)
    shortfall = proj_without[-1] - proj_with[-1]
    monthly = {}
    y, m = today.year, today.month
    labels = []
    for i in range(11, -1, -1):
        mm = m - i
        yy = y + (mm - 1) // 12
        mm = (mm - 1) % 12 + 1
        labels.append(f"{yy:04d}-{mm:02d}")
    for c in ("trading", "other", "crowdfunding", "network"):
        monthly[c] = [0.0] * 12
    for o in observed:
        ym = o["date"][:7]
        if ym in labels:
            monthly[o["category"]][labels.index(ym)] += o["amount"]
    recent = sorted(observed, key=lambda o: o["date"], reverse=True)[:30]

    return {
        "asof": today_iso,
        "years": years,
        "return_pct": _r1(return_pct),
        "members": _members(conn, owners),
        "kpis": {
            "annual": _r2(annual_total),
            "monthly": _r2(annual_total / 12),
            "rate_pct": _r2(annual_total / fee_value * 100) if fee_value else None,
            "rate_total_pct": _r2(annual_total / total_value * 100) if total_value else None,
            "fee_value": _r2(fee_value),
            "total_value": _r2(total_value),
            "observed_12m": _r2(sum(o["amount"] for o in observed)),
            "shortfall": _r2(shortfall),
            "shortfall_pct": _r1(shortfall / proj_without[-1] * 100) if proj_without[-1] > 0 else None,
            "paid_horizon": _r2(proj_paid[-1]),
            "paid_to_date": _r2(sum(x["paid_to_date"] or 0 for x in accounts)),
            "save_if_low": _r2(sum(x["save_if_low"] or 0 for x in accounts)),
            "no_rate_accounts": no_rate_invest,
        },
        "categories": {c: _r2(v) for c, v in cat_tot.items()},
        "classes": [{"key": k, "label": CLASS_META[k]["label"], "emoji": CLASS_META[k]["emoji"],
                     "color": CLASS_META[k]["color"], "annual": _r2(class_tot[k])}
                    for k in CLASS_KEYS if class_tot.get(k)],
        "accounts": accounts,
        "projection": {
            "labels": [today.year + i for i in range(years + 1)],
            "without": [_r2(x) for x in proj_without],
            "with": [_r2(x) for x in proj_with],
            "paid": [_r2(x) for x in proj_paid],
        },
        "monthly": {"labels": labels, **{c: [_r2(x) for x in v] for c, v in monthly.items()}},
        "recent": [{"date": o["date"], "category": o["category"], "amount": _r2(o["amount"]),
                    "note": o["note"], "account": accs[o["account_id"]]["name"],
                    "owner": accs[o["account_id"]]["owner"]} for o in recent],
        "thresholds": {"low": LOW_PCT, "high": HIGH_PCT},
        "fx_missing": sorted(set(fx_missing)),
    }
