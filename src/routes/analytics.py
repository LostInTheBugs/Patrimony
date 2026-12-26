from datetime import date
from fastapi import APIRouter, Request
from src import fx, loans
from src.config import CLASS_KEYS, CLASS_META
from src.db import db
from src.routes.family import _latest_valuations, _txn_summary
from src.routes.income import _freq_months
from src.security import _member_target, _need, _owner_clause, _visible_owners
import calendar
import sqlite3


router = APIRouter()

@router.get("/api/summary")
async def summary(request: Request, family: int = 0, member: str = ""):
    u = _need(request)
    conn = db()
    owners = _visible_owners(conn, u, bool(family), member or None)
    wc, args = _owner_clause(owners)
    latest = _latest_valuations(conn)
    txns = _txn_summary(conn)
    today = date.today().isoformat()
    rows = conn.execute(f"SELECT * FROM accounts WHERE active=1 AND {wc}", args).fetchall()
    by_class = {k: {"key": k, "value": 0.0, "cost": 0.0, "count": 0, "gain": None}
                for k in CLASS_KEYS}
    total_value = total_cost = 0.0
    total_gain = None
    no_cost = {"n": 0, "value": 0.0}   # sans coût connu : hors gain (pas un gain de 100 %)
    total_debt = 0.0
    asof = None
    fx_missing: list[str] = []
    fx_dates: set[str] = set()
    fx_applied = False
    for r in rows:
        lv = latest.get(r["id"])
        if lv is None or not fx.is_open(r, today):
            continue
        t = txns.get(r["id"])
        cost = t["cost"] if t else (r["cost_basis"] or 0.0)
        ccy = r["currency"] or "EUR"
        # conversion EUR : valeur et coût au dernier taux connu (comme l'historique,
        # le bilan du mois et le rapport annuel)
        fxr = fx.lookup(conn, ccy, today, r["fx_override"])
        if fxr is None:
            fx_missing.append(r["name"])  # actif non convertible → exclu des totaux EUR
            continue
        fx_applied = True
        value_eur = lv["value"] / fxr["rate"] if ccy != "EUR" else lv["value"]
        cost_eur = cost / fxr["rate"] if (cost and ccy != "EUR") else cost
        c = by_class[r["asset_class"]]
        c["value"] += value_eur
        c["count"] += 1
        if cost_eur:
            c["cost"] += cost_eur
            c["gain"] = (c["gain"] or 0.0) + value_eur - cost_eur
            total_gain = (total_gain or 0.0) + value_eur - cost_eur
        elif value_eur:
            no_cost["n"] += 1
            no_cost["value"] += value_eur
        total_value += value_eur
        total_cost += cost_eur
        if fxr.get("date"):
            fx_dates.add(fxr["date"])
        if asof is None or lv["date"] > asof:
            asof = lv["date"]
    # module Crédits (v2026.09.056) : le passif = somme des restants dus des
    # crédits actifs (table loans) — les colonnes loan_* legacy ont été
    # migrées au boot puis neutralisées (le compte immobilier ne déduit plus)
    debt = _loans_debt(conn, owners)
    total_debt = debt["total_eur"]
    conn.close()
    classes = []
    for k in CLASS_KEYS:
        c = by_class[k]
        if c["count"] == 0:
            continue
        c["gain"] = round(c["gain"], 2) if c["gain"] is not None else None
        c["gain_pct"] = round(c["gain"] / c["cost"] * 100, 2) if c["cost"] else None
        c["share_pct"] = round(c["value"] / total_value * 100, 1) if total_value else 0
        c["emoji"] = CLASS_META[k]["emoji"]
        c["color"] = CLASS_META[k]["color"]
        classes.append(c)
    gain = round(total_gain, 2) if total_gain is not None else None
    net_worth = round(total_value - total_debt, 2)
    fx_asof = min(fx_dates) if fx_dates else None
    return {
        "total_value": round(total_value, 2),
        "total_debt": round(total_debt, 2),  # passifs (crédits suivis, v2026.09.056)
        "debt": {
            "total_eur": round(debt["total_eur"], 2),
            "per_type": {k: round(v, 2) for k, v in debt["per_type"].items()},
            "part_pct": round(total_debt / total_value * 100, 2) if total_value else None,
            "fx_missing": debt["fx_missing"],
        },
        "net_worth": net_worth,  # patrimoine net = actifs − passifs
        "total_cost": round(total_cost, 2),
        "gain": gain,            # somme des gains de « Mes actifs »
        "gain_excluded": {"n": no_cost["n"], "value": round(no_cost["value"], 2)},
        "gain_pct": round(gain / total_cost * 100, 2) if gain is not None and total_cost else None,
        "asof": asof,
        "classes": classes,
        "nb_accounts": sum(c["count"] for c in by_class.values()),
        # multi-devises : taux utilisés (date du plus ancien) et actifs exclus faute de taux
        "fx_asof": fx_asof,
        "fx_missing": fx_missing,
        "fx_applied": fx_applied,
    }


def _loans_debt(conn: sqlite3.Connection, owners: list[str]) -> dict:
    """Passif agrégé des crédits actifs (EUR, taux BCE ≤ aujourd'hui) :
    {total_eur, per_type, fx_missing} — utilisé par /api/summary."""
    wc = "l.owner IN (%s)" % ",".join("?" * len(owners))
    today = date.today().isoformat()
    out = {"total_eur": 0.0,
           "per_type": {t: 0.0 for t in loans.LOAN_TYPES}, "fx_missing": []}
    rows = conn.execute(
        "SELECT l.name, l.loan_type, l.currency, l.principal_remaining FROM loans l"
        f" WHERE l.active=1 AND {wc}", owners).fetchall()
    for r in rows:
        ccy = r["currency"] or "EUR"
        fxr = fx.lookup(conn, ccy, today, None)
        if fxr is None:
            out["fx_missing"].append(r["name"])
            continue
        rem_eur = (r["principal_remaining"] / fxr["rate"] if ccy != "EUR"
                   else r["principal_remaining"])
        out["total_eur"] += rem_eur
        key = r["loan_type"] if r["loan_type"] in out["per_type"] else "conso"
        out["per_type"][key] += rem_eur
    return out


@router.get("/api/history")
async def history(request: Request, months: int = 60, family: int = 0, member: str = "",
                  ids: str = ""):
    u = _need(request)
    months = max(6, min(months, 240))
    conn = db()
    owners = _visible_owners(conn, u, bool(family), member or None)
    wc, args = _owner_clause(owners)
    # v2026.09.060 — ?ids=1,2,3 : série SOMME des comptes demandés (courbes
    # des pages dédiées) ; sans ids = agrégation par classe (comportement
    # historique strictement inchangé)
    id_set: set[int] | None = None
    if ids.strip():
        try:
            id_set = {int(x) for x in ids.split(",") if x.strip()}
        except ValueError:
            id_set = set()
    rows = conn.execute(
        f"SELECT id, name, asset_class, currency, fx_override, open_date, close_date, active"
        f" FROM accounts WHERE {wc}", args
    ).fetchall()
    vals = conn.execute(
        "SELECT v.account_id, v.val_date, v.value FROM valuations v JOIN accounts a ON a.id = v.account_id"
        f" WHERE {wc} ORDER BY v.val_date, v.id", args
    ).fetchall()
    by_acc: dict[int, list[tuple[str, float]]] = {}
    for v in vals:
        by_acc.setdefault(v["account_id"], []).append((v["val_date"][:10], v["value"]))

    today = date.today()
    y = today.year + (today.month - 1 - (months - 1)) // 12
    mo = (today.month - 1 - (months - 1)) % 12 + 1
    d = date(y, mo, 1)

    labels: list[str] = []
    series = {k: [] for k in CLASS_KEYS}
    totals: list[float] = []
    page_values = [] if id_set is not None else None
    while d <= today:
        labels.append(d.strftime("%Y-%m"))
        # mois en cours : arrêté à aujourd'hui, comme le Tableau de bord
        end_str = min(_month_end(d.year, d.month), today).isoformat()
        msum = 0.0
        page_sum = 0.0 if id_set is not None else None
        monthly = {k: 0.0 for k in CLASS_KEYS}
        for r in rows:
            if not r["active"]:
                continue
            if id_set is not None and r["id"] not in id_set:
                continue
            if r["open_date"] and r["open_date"][:10] > end_str:
                continue
            if r["close_date"] and r["close_date"][:10] < end_str:
                continue
            val = 0.0
            ccy = r["currency"] or "EUR"
            fxr = None
            for vd, vv in by_acc.get(r["id"], []):
                if vd <= end_str:
                    val = vv
                else:
                    break
            if val and ccy != "EUR":
                # taux BCE au plus proche ≤ fin de mois (sinon override manuel)
                fxr = fx.lookup(conn, ccy, end_str, r["fx_override"])
                if fxr is None:
                    val = 0.0  # actif non convertible : exclu de ce mois (approximation assumée)
                else:
                    val = val / fxr["rate"]
            # une classe peut porter PLUSIEURS comptes (ex. crowdfunding auto) :
            # la série est la SOMME par mois — jamais une valeur par compte
            monthly[r["asset_class"]] += val
            msum += val
            if page_sum is not None:
                page_sum += val
        for k in CLASS_KEYS:
            series[k].append(round(monthly[k], 2))
        totals.append(round(msum, 2))
        if page_values is not None:
            page_values.append(round(page_sum or 0.0, 2))
        d = date(d.year + d.month // 12, d.month % 12 + 1, 1)
    conn.close()
    if page_values is not None:
        return {
            "labels": labels,
            "values": page_values,
            "current": page_values[-1] if page_values else 0,
        }
    return {
        "labels": labels,
        "series": series,
        "totals": totals,
        "current": totals[-1] if totals else 0,
    }


def _snap_value(conn, r, by_acc, d_iso):
    """Valeur d'un actif à la date d_iso : dernière valorisation ≤ date (0
    si aucune), convertie en EUR — mêmes conventions que /api/history."""
    val = 0.0
    for vd, vv in by_acc.get(r["id"], []):
        if vd <= d_iso:
            val = vv
        else:
            break
    if val and (r["currency"] or "EUR") != "EUR":
        fxr = fx.lookup(conn, r["currency"], d_iso, r["fx_override"])
        val = 0.0 if fxr is None else val / fxr["rate"]
    return val


def _month_end(y: int, m: int) -> date:
    return date(y, m, calendar.monthrange(y, m)[1])


@router.get("/api/evolution")
async def evolution(request: Request, months: int = 12, family: int = 0, member: str = ""):
    """Pourquoi le patrimoine change : décomposition additive par mois
    (Flux = dépôts − retraits − dépenses, Revenus = opérations income,
    Effet marché = résidu) + snapshots annuels par classe (dernière
    valorisation de décembre, année courante incluse partielle)."""
    u = _need(request)
    months = max(3, min(months, 60))
    conn = db()
    owners = _visible_owners(conn, u, bool(family), member or None)
    wc, args = _owner_clause(owners)
    rows = conn.execute(
        f"SELECT id, name, asset_class, currency, fx_override, open_date, close_date, active"
        f" FROM accounts WHERE {wc}", args
    ).fetchall()
    by_acc: dict[int, list[tuple[str, float]]] = {}
    for v in conn.execute(
        f"SELECT v.account_id, v.val_date, v.value FROM valuations v"
        f" JOIN accounts a ON a.id = v.account_id WHERE {wc} ORDER BY v.val_date, v.id", args
    ):
        by_acc.setdefault(v["account_id"], []).append((v["val_date"][:10], v["value"]))
    sums: dict[tuple[int, str], dict[str, float]] = {}
    for t in conn.execute(
        f"SELECT t.account_id, substr(t.op_date, 1, 7) ym, t.kind, t.amount FROM transactions t"
        f" JOIN accounts a ON a.id = t.account_id WHERE {wc}", args
    ):
        d = sums.setdefault((t["account_id"], t["ym"]), {"deposit": 0.0, "withdrawal": 0.0, "income": 0.0, "expense": 0.0})
        d[t["kind"]] = d.get(t["kind"], 0.0) + t["amount"]

    today = date.today()
    cur_y, cur_m = today.year, today.month
    # --- snapshots annuels (dernière valo de décembre ; année courante partielle)
    years: list[int] = []
    annual: list[dict] = []
    first_y = min((int(v[0][:4]) for vs in by_acc.values() for v in vs), default=None)
    if first_y is not None:
        years = list(range(first_y, cur_y + 1))
        for y in years:
            end = today if y == cur_y else date(y, 12, 31)
            end_str = end.isoformat()
            by_class = {k: 0.0 for k in CLASS_KEYS}
            tot = 0.0
            for r in rows:
                if not r["active"]:
                    continue
                if r["open_date"] and r["open_date"][:10] > end_str:
                    continue
                if r["close_date"] and r["close_date"][:10] < end_str:
                    continue
                val = _snap_value(conn, r, by_acc, end_str)
                if val:
                    by_class[r["asset_class"]] = round(by_class[r["asset_class"]] + val, 2)
                    tot += val
            annual.append({"year": y, "by_class": by_class, "total": round(tot, 2)})

    # --- drivers mensuels (fenêtre glissante, mois courant inclus)
    d0 = date(cur_y, cur_m, 1)
    for _ in range(months - 1):
        d0 = date(d0.year - (d0.month == 1), 12 if d0.month == 1 else d0.month - 1, 1)
    ym_prev = (d0.year - (d0.month == 1), 12 if d0.month == 1 else d0.month - 1)
    prev_end = _month_end(*ym_prev)
    months_out: list[dict] = []
    d = d0
    while d <= today:
        end = today if (d.year, d.month) == (cur_y, cur_m) else _month_end(d.year, d.month)
        end_str, prev_str = end.isoformat(), prev_end.isoformat()
        ym = d.strftime("%Y-%m")
        classes: dict[str, dict[str, float]] = {}
        tot = {"dv": 0.0, "flux": 0.0, "revenus": 0.0, "marche": 0.0, "depenses": 0.0}
        acts = []
        for r in rows:
            if not r["active"]:
                continue
            if r["open_date"] and r["open_date"][:10] > end_str:
                continue
            if r["close_date"] and r["close_date"][:10] < end_str:
                continue
            sm = sums.get((r["id"], ym)) or {}
            dep, wd = sm.get("deposit", 0.0), sm.get("withdrawal", 0.0)
            exp, inc = sm.get("expense", 0.0), sm.get("income", 0.0)
            v0, v1 = _snap_value(conn, r, by_acc, prev_str), _snap_value(conn, r, by_acc, end_str)
            dv = round(v1 - v0, 2)
            flux = round(dep - wd - exp, 2)
            rev = round(inc, 2)
            marche = round(dv - flux - rev, 2)
            if not (dv or flux or rev):
                continue  # actif immobile ce mois : rien à expliquer
            c = classes.setdefault(r["asset_class"], {"dv": 0.0, "flux": 0.0, "revenus": 0.0, "marche": 0.0})
            for k, vv in (("dv", dv), ("flux", flux), ("revenus", rev)):
                c[k] = round(c[k] + vv, 2)
            tot["dv"] = round(tot["dv"] + dv, 2)
            tot["flux"] = round(tot["flux"] + flux, 2)
            tot["revenus"] = round(tot["revenus"] + rev, 2)
            tot["depenses"] = round(tot["depenses"] + exp, 2)
            acts.append({"id": r["id"], "name": r["name"], "cls": r["asset_class"],
                         "dv": dv, "flux": flux, "revenus": rev, "marche": marche})
        for c in classes.values():
            c["marche"] = round(c["dv"] - c["flux"] - c["revenus"], 2)
        tot["marche"] = round(tot["dv"] - tot["flux"] - tot["revenus"], 2)
        months_out.append({"ym": ym, "total": tot, "classes": classes, "acts": acts})
        prev_end = end
        d = date(d.year + d.month // 12, d.month % 12 + 1, 1)
    conn.close()
    return {"years": years, "current_year": cur_y, "annual": annual, "months": months_out}


@router.get("/api/cashflow")
async def cashflow(request: Request, months: int = 12, member: str = ""):
    """Projection de trésorerie : règles récurrentes (revenus ET dépenses)
    sur les mois à venir, solde cumulé à partir de la trésorerie réelle
    (dernière valorisation des comptes de classe « comptes »). next_date n'est
    jamais avancé automatiquement : les échéances déjà passées du mois courant
    sont dans ce solde et ne sont pas recomptées (2026.12.023)."""
    u = _need(request)
    months = max(3, min(months, 36))
    conn = db()
    owner = _member_target(conn, u, member) if member else u["username"]
    try:
        rules = conn.execute(
            "SELECT r.* FROM income_rules r JOIN accounts a ON a.id=r.account_id"
            " WHERE r.active=1 AND a.owner=? ORDER BY r.label", (owner,),
        ).fetchall()
        cash = conn.execute(
            "SELECT id, currency, fx_override, open_date, close_date FROM accounts"
            " WHERE owner=? AND asset_class='comptes' AND active=1", (owner,)).fetchall()
        # même trésorerie de départ que le Tableau de bord et les Flux du foyer
        today_iso, start = date.today().isoformat(), 0.0
        latest = _latest_valuations(conn, today_iso)
        for a in cash:
            fxr = fx.lookup(conn, a["currency"] or "EUR", today_iso, a["fx_override"])
            if a["id"] in latest and fxr and fx.is_open(a, today_iso):
                start += latest[a["id"]]["value"] / fxr["rate"]
    finally:
        conn.close()
    start = round(start, 2)
    today = date.today()
    labels = []
    for k in range(months):
        y = today.year + (today.month - 1 + k) // 12
        m = (today.month - 1 + k) % 12 + 1
        labels.append(f"{y:04d}-{m:02d}")
    last_day = lambda dt: calendar.monthrange(dt.year, dt.month)[1]
    in_m = {ym: 0.0 for ym in labels}
    out_m = {ym: 0.0 for ym in labels}
    end_ym = labels[-1]
    for r in rules:
        step = _freq_months(r["freq"], r["months_int"])
        d = date.fromisoformat(r["next_date"][:10])
        day0 = d.day
        n = 0
        while d.strftime("%Y-%m") <= end_ym and n < 400:
            ym = d.strftime("%Y-%m")
            # échéance passée (aujourd'hui compris) : déjà dans le solde de départ
            if ym in in_m and d > today:
                if (r["kind"] or "income") == "expense":
                    out_m[ym] += r["amount"]
                else:
                    in_m[ym] += r["amount"]
            y2 = d.year + (d.month - 1 + step) // 12
            m2 = (d.month - 1 + step) % 12 + 1
            d = date(y2, m2, min(day0, last_day(date(y2, m2, 1))))
            n += 1
    ins, outs, nets, bals = [], [], [], []
    bal = start
    for ym in labels:
        i, o = round(in_m[ym], 2), round(out_m[ym], 2)
        net = round(i - o, 2)
        bal = round(bal + net, 2)
        ins.append(i); outs.append(o); nets.append(net); bals.append(bal)
    return {"starting_balance": start, "labels": labels,
            "in": ins, "out": outs, "net": nets, "balance": bals}
