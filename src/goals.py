"""Objectifs patrimoniaux suivis — moteur (O1, SPEC-objectifs.md §2).

Domaine PUR : aucune dépendance vers FastAPI ni src/app.py — la connexion est
passée en paramètre. La conversion EUR reprend src/routes/analytics.py
(/api/summary : taux à la date de la valorisation, fx_override de l'actif)
SANS l'importer (domaines découplés). Taux de change : src/fx.lookup
(« 1 EUR = X devises », valeur EUR = native / rate). Dépenses mensuelles :
même formule que la page FIRE (public/index.html : règles income_rules
kind='expense', diviseur monthly 1 / quarterly 3 / yearly 12 / mois_int).

Les hypothèses sont toujours écrites dans `assumptions` (jamais une promesse) :
scénarios prudent / base / favorable = rendement ∓ DELTA_PCT points,
capitalisation mensuelle, historique SANS les dettes.
"""

import calendar
import math
from datetime import date

from src import fx

KINDS = ("custom", "property", "emergency", "fire")
SCOPES = ("all", "classes", "accounts")
DELTA_PCT = 2.0          # scénarios prudent / favorable = rendement ∓ 2 points
EMERGENCY_MONTHS = 6     # réserve de sécurité par défaut = 6 mois de dépenses
MAX_MONTHS = 600         # horizon max des projections (50 ans)


def _month_end(y: int, m: int) -> date:
    """Dernier jour du mois (y, m) — même logique que routes/analytics."""
    return date(y, m, calendar.monthrange(y, m)[1])


def _ym_shift(ym: str, k: int) -> str:
    """ym («AAAA-MM») décalé de k mois civils (k négatif = passé)."""
    y, m = int(ym[:4]), int(ym[5:7]) + k
    return f"{y + (m - 1) // 12:04d}-{(m - 1) % 12 + 1:02d}"


def _snap_native(by_acc: dict, aid: int, d_iso: str) -> float:
    """Valeur NATIVE d'un actif à d_iso : dernière valorisation ≤ date (0 si
    aucune) — mêmes conventions que _snap_value (routes/analytics)."""
    val = 0.0
    for vd, vv in by_acc.get(aid, []):
        if vd <= d_iso:
            val = vv
        else:
            break
    return val


def _r2(x: float) -> float:
    """Arrondi sortie à 2 décimales, sans −0.0 cosmétique."""
    return round(x, 2) + 0.0


def _r1(x: float) -> float:
    """Arrondi pourcentage à 1 décimale."""
    return round(x, 1) + 0.0


def _months_between(d0: date, d1: date) -> int:
    """Mois ENTIERs entre d0 et d1 (négatif si d1 avant d0)."""
    n = (d1.year - d0.year) * 12 + (d1.month - d0.month)
    if n > 0 and d1.day < d0.day:
        n -= 1
    return n


def _csv_list(s) -> list:
    """« a, b » → ["a", "b"] (chaînes vides ignorées)."""
    return [x.strip() for x in str(s or "").split(",") if x.strip()]


def _csv_ids(s) -> list:
    """« 1, 2 » → [1, 2] (non numériques ignorés)."""
    return [int(x) for x in str(s or "").split(",") if x.strip().isdigit()]


def monthly_expenses(conn, owners: list) -> float:
    """Moyenne mensuelle des règles `income_rules` actives kind='expense' des
    comptes des owners (JOIN accounts) — même formule que la page FIRE :
    diviseur monthly 1, quarterly 3, yearly 12, sinon max(1, months_int)."""
    if not owners:
        return 0.0
    wc = ",".join("?" for _ in owners)
    rows = conn.execute(
        "SELECT ir.amount, ir.freq, ir.months_int FROM income_rules ir"
        " JOIN accounts a ON a.id = ir.account_id"
        f" WHERE ir.active=1 AND ir.kind='expense' AND a.owner IN ({wc})",
        tuple(owners),
    ).fetchall()
    total = 0.0
    for r in rows:
        freq = r["freq"]
        if freq == "monthly":
            div = 1
        elif freq == "quarterly":
            div = 3
        elif freq == "yearly":
            div = 12
        else:
            div = max(1, r["months_int"] or 1)
        total += (r["amount"] or 0.0) / div
    return _r2(total)


def goal_progress(conn, goal: dict, owners: list, settings: dict,
                  today: date | None = None) -> dict:
    """Avancement + trajectoires d'un objectif (`goal` = ligne de la table en
    dict ; `settings` = dict de _get_settings). `today` injectable (tests).
    Retour : clés « id … assumptions » de SPEC-objectifs.md §2."""
    today = today or date.today()
    today_iso = today.isoformat()
    today_ym = f"{today.year:04d}-{today.month:02d}"
    settings = settings or {}

    # 1. Cible : fixe, sinon calculée (emergency / fire) ; None si indéfinie
    target_source = "fixed"
    target = goal.get("target_amount") or 0.0
    expenses_month = None
    if target <= 0:
        kind = goal.get("kind")
        if kind in ("emergency", "fire"):
            expenses_month = monthly_expenses(conn, owners)
            if kind == "emergency":
                target = EMERGENCY_MONTHS * expenses_month
                target_source = "expenses_6m"
            else:
                swr = float(settings.get("fire_swr") or 0.0) / 100.0
                if swr > 0:
                    target = expenses_month * 12 / swr
                    target_source = "fire_rules"
        if not target or target <= 0:
            target = None
            target_source = None

    # 2. Comptes retenus : actifs des owners, filtrés par scope
    scope = goal.get("scope") or "all"
    classes_wanted = _csv_list(goal.get("classes"))
    ids_wanted = _csv_ids(goal.get("account_ids"))
    if owners:
        wc = ",".join("?" for _ in owners)
        rows = conn.execute(
            f"SELECT * FROM accounts WHERE active=1 AND owner IN ({wc})",
            tuple(owners),
        ).fetchall()
    else:
        rows = []
    selected = []
    for r in rows:
        if scope == "classes" and r["asset_class"] not in classes_wanted:
            continue
        if scope == "accounts" and r["id"] not in ids_wanted:
            continue
        if fx.is_open(r, today_iso):
            selected.append(r)

    # 3. Valeur actuelle : dernière valo ≤ today, dernier taux connu
    #    (comme /api/summary) ; pas de taux → compte exclu (fx_missing)
    fx_missing: list = []
    assets_eur = 0.0
    acc_out: list = []
    by_acc: dict = {}
    for r in selected:
        aid = r["id"]
        vals = conn.execute(
            "SELECT val_date, value FROM valuations WHERE account_id=?"
            " ORDER BY val_date", (aid,),
        ).fetchall()
        lv = None
        for v in vals:
            if v["val_date"] <= today_iso:
                lv = v
            else:
                break
        native = lv["value"] if lv else 0.0
        ccy = r["currency"] or "EUR"
        fxr = fx.lookup(conn, ccy, today_iso, r["fx_override"])
        if fxr is None:
            fx_missing.append(r["name"])
            continue
        by_acc[aid] = [(v["val_date"], v["value"]) for v in vals]
        value_eur = native / fxr["rate"]
        assets_eur += value_eur
        acc_out.append({"id": aid, "name": r["name"], "cls": r["asset_class"],
                        "value_eur": value_eur, "_ccy": ccy, "_ov": r["fx_override"]})

    # 4. Dettes (si include_debts) : scope all → crédits actifs des owners ;
    #    sinon crédits actifs liés à un compte retenu. Taux au jour ≤ today.
    debts_eur = 0.0
    if goal.get("include_debts"):
        if scope == "all":
            if owners:
                wc = ",".join("?" for _ in owners)
                loan_rows = conn.execute(
                    f"SELECT * FROM loans WHERE active=1 AND owner IN ({wc})",
                    tuple(owners),
                ).fetchall()
            else:
                loan_rows = []
        else:
            sel_ids = [r["id"] for r in selected]
            if sel_ids:
                wc = ",".join("?" for _ in sel_ids)
                loan_rows = conn.execute(
                    f"SELECT * FROM loans WHERE active=1 AND account_id IN ({wc})",
                    tuple(sel_ids),
                ).fetchall()
            else:
                loan_rows = []
        for lr in loan_rows:
            fxr = fx.lookup(conn, lr["currency"] or "EUR", today_iso, None)
            if fxr is None:
                fx_missing.append(lr["name"])
                continue
            debts_eur += (lr["principal_remaining"] or 0.0) / fxr["rate"]
    current = assets_eur - debts_eur

    # 5. Historique : 13 points (fins des 12 derniers mois civils + today),
    #    SANS les dettes. pace_month = progression mensuelle des actifs si ≥ 3 mois.
    hist_dates = [_month_end(int(ym[:4]), int(ym[5:7]))
                  for ym in (_ym_shift(today_ym, -k) for k in range(12, 0, -1))]
    hist_dates.append(today)
    history = []
    for d in hist_dates:
        d_iso = d.isoformat()
        tot = 0.0
        for a in acc_out:
            fxr = fx.lookup(conn, a["_ccy"], d_iso, a["_ov"])
            if fxr is None:
                continue
            tot += _snap_native(by_acc, a["id"], d_iso) / fxr["rate"]
        history.append({"date": d_iso, "value": _r2(tot)})
    # SPEC §2.5 : le pace part du PREMIER point historique > 0 — un compte
    # ouvert depuis moins de 12 mois ne doit pas voir son « zéro » initial
    # compter comme progression (bug révélé par test_goals cas 8, mission O2).
    v_today = history[-1]["value"]
    i0 = next((i for i, h in enumerate(history) if h["value"] > 0), 0)
    _d0 = history[i0]["date"]
    d0 = date.fromisoformat(_d0) if isinstance(_d0, str) else _d0
    v0 = history[i0]["value"]
    pace_months = (today.year - d0.year) * 12 + today.month - d0.month
    pace_month = None
    # FIX O7 (SPEC §2.5) : aucune condition de signe — un rythme négatif reste calculé.
    if pace_months >= 3 and v_today != v0:
        pace_month = (v_today - v0) / pace_months

    # 6-8. Projection, statut, pouvoir d'achat
    r_base = goal.get("return_pct")
    if r_base is None:
        r_base = float(settings.get("fire_return") or 0.0)
    else:
        r_base = float(r_base)
    infl = float(settings.get("fire_inflation") or 0.0)
    contrib = float(goal.get("monthly_contribution") or 0.0)
    td_iso = goal.get("target_date")
    months_left = None
    if td_iso:
        months_left = max(0, _months_between(today, date.fromisoformat(td_iso)))

    scenarios_out: list = []
    series_out = {"labels": [], "low": [], "base": [], "high": []}
    vat_base = None
    required_month = None
    target_today = None
    reach_base_m = 0

    if target is not None:
        def _project(pct: float):
            """Capitalisation mensuelle : cap = cap × (1 + r_m) + contribution."""
            rm = (1 + pct / 100) ** (1 / 12) - 1
            caps = [current]
            cap = current
            reach_m = 0 if current >= target else None  # déjà atteint : mois courant
            m = 0
            while m < MAX_MONTHS:
                m += 1
                cap = cap * (1 + rm) + contrib
                caps.append(cap)
                if reach_m is None and cap >= target:
                    reach_m = m
            return rm, caps, reach_m

        def _vat(caps):
            if months_left is None or months_left >= len(caps):
                return None
            return _r2(caps[months_left])

        def _scen(key, pct, caps, reach_m):
            return {"key": key,
                    "return_pct": None if pct is None else _r1(pct),
                    "reach_date": _ym_shift(today_ym, reach_m) if reach_m is not None else None,
                    "value_at_target": _vat(caps)}

        rm_base, caps_base, reach_base_m = _project(r_base)
        vat_base = _vat(caps_base)
        # FIX O2 : la coercion « or 0 » doit venir APRÈS _scen — sinon
        # reach_date = mois courant au lieu de None quand l'objectif n'est
        # jamais atteint (bug révélé par test_goals cas 3).
        scenarios_out.append(_scen("base", r_base, caps_base, reach_base_m))
        reach_base_m = reach_base_m or 0
        for key, pct in (("low", r_base - DELTA_PCT), ("high", r_base + DELTA_PCT)):
            _, caps, reach_m = _project(pct)
            scenarios_out.append(_scen(key, pct, caps, reach_m))
        caps_obs = None
        if pace_month is not None:
            caps_obs = [max(0, current + pace_month * m) for m in range(MAX_MONTHS + 1)]
            if current >= target:
                reach_obs = 0
            elif pace_month > 0:
                reach_obs = math.ceil((target - current) / pace_month)
                if reach_obs > MAX_MONTHS:
                    reach_obs = None
            else:
                reach_obs = None
            scenarios_out.append(_scen("observed", None, caps_obs, reach_obs))

        # required_month (base) : versement mensuel pour atteindre target à target_date
        if months_left:
            if rm_base == 0:
                required_month = (target - current) / months_left
            else:
                g = (1 + rm_base) ** months_left
                required_month = (target - current * g) * rm_base / (g - 1)
            required_month = max(0.0, required_month)
        if months_left is not None:
            target_today = target / (1 + infl / 100) ** (months_left / 12)

        # series : m = 0 à N, pas de 1 mois si N ≤ 120 sinon 3 mois
        n_pts = min(MAX_MONTHS, max(months_left or 0, reach_base_m, 12))
        step = 1 if n_pts <= 120 else 3
        idx = list(range(0, n_pts + 1, step))
        series_out = {"labels": [_ym_shift(today_ym, m) for m in idx]}
        for key, caps in (("low", None), ("base", caps_base), ("high", None)):
            if caps is None:
                _, caps, _ = _project(r_base - DELTA_PCT if key == "low" else r_base + DELTA_PCT)
            series_out[key] = [_r2(caps[m]) for m in idx]
        if caps_obs is not None:
            series_out["observed"] = [_r2(caps_obs[m]) for m in idx]

    if target is None:
        status = "no_target"
    elif current >= target:
        status = "reached"
    elif not td_iso:
        status = "no_date"
    elif vat_base is not None and vat_base >= target:
        status = "on_track"
    else:
        status = "behind"

    return {
        "id": goal.get("id"),
        "name": goal.get("name"),
        "kind": goal.get("kind"),
        "scope": scope,
        "classes": classes_wanted,
        "account_ids": ids_wanted,
        "include_debts": bool(goal.get("include_debts")),
        "family": bool(goal.get("family")),
        "target": _r2(target) if target is not None else None,
        "target_source": target_source,
        "target_date": td_iso,
        "target_amount": _r2(float(goal.get("target_amount") or 0)),
        "return_pct": goal.get("return_pct"),
        "monthly_contribution": _r2(contrib),
        "notes": goal.get("notes") or "",
        "current": _r2(current),
        "assets_eur": _r2(assets_eur),
        "debts_eur": _r2(debts_eur),
        "progress_pct": _r1(current / target * 100) if target else None,
        "remaining": _r2(max(target - current, 0.0)) if target is not None else None,
        "status": status,
        "months_left": months_left,
        "required_month": _r2(required_month) if required_month is not None else None,
        "accounts": sorted(
            [{"id": a["id"], "name": a["name"], "cls": a["cls"],
              "value_eur": _r2(a["value_eur"])} for a in acc_out],
            key=lambda x: -x["value_eur"]),
        "fx_missing": fx_missing,
        "history": history,
        "pace_month": _r2(pace_month) if pace_month is not None else None,
        "pace_months": pace_months,
        "scenarios": scenarios_out,
        "series": series_out,
        "assumptions": {
            "return_pct": _r1(r_base),
            "delta_pct": DELTA_PCT,
            "contribution_month": _r2(contrib),
            "inflation_pct": _r1(infl),
            "target_today": _r2(target_today) if target_today is not None else None,
            "compounding": "monthly",
            "history_without_debts": True,
            "expenses_month": _r2(expenses_month) if expenses_month is not None else None,
            "swr_pct": _r1(float(settings.get("fire_swr") or 0.0))
            if goal.get("kind") == "fire" else None,
        },
    }
