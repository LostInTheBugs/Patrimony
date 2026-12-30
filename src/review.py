"""Bilan mensuel « qu'est-ce qui a changé ? » — moteur (BM1, SPEC-bilan.md §1).

Décomposition additive de la variation du patrimoine NET entre la fin du mois
précédent et la fin du mois `ym` (ou `today` si ym est le mois courant, cas
partiel) : versements, retraits, dépenses, revenus, effet marché, effet change
et dettes.

Domaine PUR : aucune dépendance vers FastAPI ni src/app.py — la connexion est
passée en paramètre. La logique de snapshot et le filtre de comptes reprennent
src/routes/analytics.py (/api/evolution) SANS l'importer (domaines découplés).
Taux de change : src/fx.lookup (« 1 EUR = X devises », valeur EUR = native /
rate). Dettes : src/loans.plan_curve (capital restant dû théorique par mois).

Invariant : somme(drivers) == net.end − net.prev (les comptes et prêts en
fx_missing sont exclus des deux côtés).

Variation inexpliquée : l'effet marché est un RÉSIDU (variation − flux −
change). Quand les données ne permettent pas d'attribuer ce résidu à un
mouvement de prix, il est sorti de `market` et porté par le moteur
`unexplained` (l'invariant reste vrai) :
  - no_start      : première valorisation du compte dans le mois, sans
                    valeur au début du mois — solde initial non saisi ;
  - no_valuation  : opérations saisies dans le mois mais aucune
                    valorisation datée du mois — la valeur n'a pas suivi ;
  - non_market    : compte sans prix de marché (comptes, épargne,
                    crowdfunding) dont le résidu dépasse la tolérance
                    d'intérêts — opération manquante ou erreur de saisie.
Un résidu de marché anormalement grand sur un compte coté (`jump`) reste
dans `market` mais est signalé comme `suspect`.
"""

import calendar
from datetime import date

from src import fx, loans


# Classes sans prix de marché : le résidu ne devrait venir que d'intérêts.
# Tolérance = max(UNEXPLAINED_MIN_EUR, pct × |valeur début de mois|).
NON_MARKET_TOL_PCT = {"comptes": 0.5, "epargne": 3.0, "crowdfunding": 2.0}
UNEXPLAINED_MIN_EUR = 20.0
# Résidu de marché mensuel jugé suspect (% de la valeur début de mois).
JUMP_PCT = {"bourse": 15.0, "crypto": 40.0, "metaux": 15.0,
            "immobilier": 10.0, "divers": 25.0}
JUMP_DEFAULT_PCT = 25.0


def _classify_residual(cls: str, residual: float, v0: float, n0_known: bool,
                       valued_in_month: bool, has_flows: bool) -> tuple[str | None, str | None]:
    """(raison « inexpliquée », raison « suspecte ») pour le résidu d'un compte.

    Au plus une des deux est renseignée. `n0_known` : une valorisation existe
    au plus tard au début du mois ; `valued_in_month` : au moins une
    valorisation datée du mois."""
    if abs(residual) < UNEXPLAINED_MIN_EUR:
        return None, None
    if not n0_known and valued_in_month:
        return "no_start", None
    if has_flows and not valued_in_month:
        return "no_valuation", None
    if cls in NON_MARKET_TOL_PCT:
        tol = max(UNEXPLAINED_MIN_EUR, NON_MARKET_TOL_PCT[cls] / 100 * abs(v0))
        return ("non_market", None) if abs(residual) > tol else (None, None)
    lim = JUMP_PCT.get(cls, JUMP_DEFAULT_PCT) / 100 * abs(v0)
    if v0 and abs(residual) > lim:
        return None, "jump"
    return None, None


def _month_end(y: int, m: int) -> date:
    """Dernier jour du mois (y, m) — même logique que routes/analytics."""
    return date(y, m, calendar.monthrange(y, m)[1])


def _ym_shift(ym: str, k: int) -> str:
    """ym («AAAA-MM») décalé de k mois civils (k négatif = passé)."""
    y, m = int(ym[:4]), int(ym[5:7]) + k
    return f"{y + (m - 1) // 12:04d}-{(m - 1) % 12 + 1:02d}"


def _snap_native(by_acc: dict, aid: int, d_iso: str) -> float:
    """Valeur NATIVE d'un actif à d_iso : dernière valorisation ≤ date (0 si
    aucune) — mêmes conventions que _snap_value (routes/analytics), sans la
    conversion EUR (gérée par monthly_review, qui doit connaître les taux)."""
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


def _pct(v: float, ref: float) -> float | None:
    """v / |référence| × 100, None si référence nulle."""
    return _r2(v / abs(ref) * 100) if ref else None


def monthly_review(conn, owners: list[str], ym: str, today: date | None = None) -> dict:
    """Bilan mensuel : moteurs additifs de la variation du patrimoine net.

    `ym` = «AAAA-MM» ; `today` injectable pour les tests (défaut date.today()).
    Chaque arrêté utilise les comptes ouverts à sa date. Montants en EUR sauf mention native
    (txs[].amount, vals[].value, devise `ccy`). Dettes : `rest0`/`rest1`/
    `effect` en EUR (convertis au taux de chaque fin de mois).
    """
    today = today or date.today()
    y, m = int(ym[:4]), int(ym[5:7])
    prev_ym, year_ago_ym = _ym_shift(ym, -1), _ym_shift(ym, -12)
    partial = (y, m) == (today.year, today.month)
    end = today if partial else _month_end(y, m)
    end_iso = end.isoformat()
    prev_iso = _month_end(int(prev_ym[:4]), int(prev_ym[5:7])).isoformat()
    year_iso = _month_end(y - 1, m).isoformat()
    ym01 = f"{ym}-01"

    if not owners:
        return {"ym": ym, "prev_ym": prev_ym, "year_ago_ym": year_ago_ym,
                "end": end_iso, "partial": partial,
                "net": {"end": 0.0, "prev": 0.0, "year_ago": 0.0,
                        "delta_m": 0.0, "delta_m_pct": None,
                        "delta_y": 0.0, "delta_y_pct": None},
                "assets": {"end": 0.0, "prev": 0.0},
                "debts": {"end": 0.0, "prev": 0.0},
                "drivers": {"deposits": 0.0, "withdrawals": 0.0, "expenses": 0.0,
                            "income": 0.0, "market": 0.0, "unexplained": 0.0,
                            "fx": 0.0, "debt": 0.0},
                "drivers_pct": {k: None for k in
                                ("deposits", "withdrawals", "expenses", "income",
                                 "market", "unexplained", "fx", "debt")},
                "unexplained": {"amount": 0.0, "share_pct": None,
                                "accounts": [], "suspect": []},
                "accounts": [], "loans": [], "fx_missing": []}

    ph = ",".join("?" * len(owners))
    rows = conn.execute(
        "SELECT id, name, asset_class, currency, fx_override, open_date, close_date, active"
        f" FROM accounts WHERE owner IN ({ph})", owners).fetchall()
    by_acc: dict[int, list[tuple[str, float]]] = {}
    for v in conn.execute(
            "SELECT v.account_id, v.val_date, v.value FROM valuations v"
            f" JOIN accounts a ON a.id = v.account_id WHERE a.owner IN ({ph})"
            " ORDER BY v.val_date, v.id", owners):
        by_acc.setdefault(v["account_id"], []).append((v["val_date"][:10], v["value"]))
    tx_by_acc: dict[int, list] = {}
    for t in conn.execute(
            "SELECT t.account_id, t.id, substr(t.op_date, 1, 10) AS d, t.kind,"
            " t.amount, t.note FROM transactions t"
            f" JOIN accounts a ON a.id = t.account_id WHERE a.owner IN ({ph})"
            " AND substr(t.op_date, 1, 10) >= ? AND substr(t.op_date, 1, 10) <= ?"
            " ORDER BY t.op_date, t.id", [*owners, ym01, end_iso]):
        tx_by_acc.setdefault(t["account_id"], []).append(t)

    fx_missing: list[str] = []
    accounts_out: list[dict] = []
    loans_out: list[dict] = []
    tot = {"dep": 0.0, "wd": 0.0, "exp": 0.0, "inc": 0.0,
           "mkt": 0.0, "unx": 0.0, "fx": 0.0, "debt": 0.0}
    unx_out: list[dict] = []
    suspect_out: list[dict] = []
    assets_end = assets_prev = assets_year = 0.0
    debts_end = debts_prev = debts_year = 0.0

    # --- comptes (même filtre que /api/evolution)
    for r in rows:
        if not r["active"]:
            continue
        if r["open_date"] and r["open_date"][:10] > end_iso:
            continue
        if r["close_date"] and r["close_date"][:10] < year_iso:
            continue
        ccy = r["currency"] or "EUR"
        n0 = _snap_native(by_acc, r["id"], prev_iso) if fx.is_open(r, prev_iso) else 0.0
        n1 = _snap_native(by_acc, r["id"], end_iso) if fx.is_open(r, end_iso) else 0.0
        ny = _snap_native(by_acc, r["id"], year_iso) if fx.is_open(r, year_iso) else 0.0
        rates = {}

        def rate_at(day):
            if day not in rates:
                quote = fx.lookup(conn, ccy, day, r["fx_override"])
                rates[day] = quote["rate"] if quote else None
            return rates[day]

        rate1 = rate_at(end_iso)
        if not rate1:
            fx_missing.append(r["name"])
            continue
        v0, v1, vy = n0 / rate_at(prev_iso), n1 / rate1, ny / rate_at(year_iso)
        # Le capital initial subit le change du mois entier. Chaque flux signé
        # n'y est exposé qu'entre sa date et la fin du mois.
        fx_eff = n0 / rate1 - v0
        dep = wd = exp = inc = 0.0
        txs = []
        for t in tx_by_acc.get(r["id"], []):
            if not fx.is_open(r, t["d"]):
                continue
            k, a = t["kind"], t["amount"] or 0.0
            eur = a / rate_at(t["d"])
            fx_eff += (a / rate1 - eur) * (1 if k in ("deposit", "income") else -1)
            if k == "deposit":
                dep += eur
            elif k == "withdrawal":
                wd += eur
            elif k == "expense":
                exp += eur
            elif k == "income":
                inc += eur
            txs.append({"id": t["id"], "date": t["d"], "kind": k,
                        "amount": a, "note": t["note"] or ""})
        dv = v1 - v0
        market = dv - dep + wd + exp - inc - fx_eff
        vals = [{"date": vd, "value": vv} for vd, vv in by_acc.get(r["id"], [])
                if ym01 <= vd <= end_iso]
        hist = by_acc.get(r["id"], [])
        n0_known = any(vd <= prev_iso for vd, _ in hist)
        valued_in_month = any(prev_iso < vd <= end_iso for vd, _ in hist)
        reason, suspect = _classify_residual(
            r["asset_class"], market, v0, n0_known, valued_in_month,
            bool(txs))
        unexplained = 0.0
        if reason:
            unexplained, market = market, 0.0
            unx_out.append({"id": r["id"], "name": r["name"],
                            "cls": r["asset_class"], "reason": reason,
                            "amount": _r2(unexplained)})
        elif suspect:
            suspect_out.append({"id": r["id"], "name": r["name"],
                                "cls": r["asset_class"], "reason": suspect,
                                "amount": _r2(market),
                                "pct": _pct(market, v0)})
        assets_end += v1
        assets_prev += v0
        assets_year += vy
        tot["dep"] += dep
        tot["wd"] += wd
        tot["exp"] += exp
        tot["inc"] += inc
        tot["mkt"] += market
        tot["unx"] += unexplained
        tot["fx"] += fx_eff
        if any(round(x, 2) for x in (dv, dep, wd, exp, inc, fx_eff)):
            accounts_out.append({
                "id": r["id"], "name": r["name"], "cls": r["asset_class"], "ccy": ccy,
                "v0": _r2(v0), "v1": _r2(v1), "dv": _r2(dv),
                "deposits": _r2(dep), "withdrawals": _r2(wd),
                "expenses": _r2(exp), "income": _r2(inc),
                "fx": _r2(fx_eff), "market": _r2(market),
                "unexplained": _r2(unexplained), "reason": reason,
                "suspect": suspect,
                "txs": txs, "vals": vals,
            })

    # --- dettes : courbe théorique du restant dû (devise native → EUR)
    curve = loans.plan_curve(conn, owners)
    labels = curve["labels"]
    # crédit sans échéancier calculable (départ, montant initial ou mensualité
    # manquants) : restant dû DÉCLARÉ, constant. L'ignorer gonflait le net.
    planned = {s["id"] for s in curve["series"]}
    series = [{**s, "declared_only": False} for s in curve["series"]]
    for ln in conn.execute(
            "SELECT id, name, loan_type, currency, principal_remaining, start_date"
            f" FROM loans WHERE active=1 AND owner IN ({ph}) ORDER BY id", owners):
        if ln["id"] in planned or (ln["principal_remaining"] or 0) <= 0:
            continue
        start = (ln["start_date"] or "")[:7]
        series.append({
            "id": ln["id"], "name": ln["name"], "currency": ln["currency"] or "EUR",
            "loan_type": ln["loan_type"] if ln["loan_type"] in loans.LOAN_TYPES else "conso",
            "declared_only": True,
            "rest": {k: ln["principal_remaining"] if start <= k else 0.0
                     for k in (prev_ym, ym, year_ago_ym)}})
    ix = {k: (labels.index(k) if k in labels else None)
          for k in (prev_ym, ym, year_ago_ym)}
    for s in series:
        ccy = s["currency"]
        rest0, rest1, resty = (
            s["rest"][k] if s["declared_only"]
            else (s["values"][ix[k]] if ix[k] is not None else 0.0)
            for k in (prev_ym, ym, year_ago_ym))
        if ccy == "EUR":
            e0, e1, ey = rest0, rest1, resty
        else:
            f0 = fx.lookup(conn, ccy, prev_iso)
            f1 = fx.lookup(conn, ccy, end_iso)
            fy = fx.lookup(conn, ccy, year_iso)
            if f0 is None or f1 is None or fy is None:
                fx_missing.append(s["name"])
                continue
            e0, e1, ey = rest0 / f0["rate"], rest1 / f1["rate"], resty / fy["rate"]
        # un remboursement de capital fait MONTER le net ; un emprunt le fait baisser
        effect = -(e1 - e0)
        debts_end += e1
        debts_prev += e0
        debts_year += ey
        tot["debt"] += effect
        if rest0 or rest1:
            loans_out.append({"id": s["id"], "name": s["name"],
                              "loan_type": s["loan_type"], "ccy": ccy,
                              "rest0": _r2(e0), "rest1": _r2(e1),
                              "effect": _r2(effect), "declared_only": s["declared_only"]})

    net_end = assets_end - debts_end
    net_prev = assets_prev - debts_prev
    net_year = assets_year - debts_year
    drivers = {"deposits": tot["dep"], "withdrawals": -tot["wd"],
               "expenses": -tot["exp"], "income": tot["inc"],
               "market": tot["mkt"], "unexplained": tot["unx"],
               "fx": tot["fx"], "debt": tot["debt"]}
    moves = sum(abs(v) for v in drivers.values())
    unx_out.sort(key=lambda x: -abs(x["amount"]))
    suspect_out.sort(key=lambda x: -abs(x["amount"]))
    return {
        "ym": ym, "prev_ym": prev_ym, "year_ago_ym": year_ago_ym,
        "end": end_iso, "partial": partial,
        "net": {"end": _r2(net_end), "prev": _r2(net_prev),
                "year_ago": _r2(net_year),
                "delta_m": _r2(net_end - net_prev),
                "delta_m_pct": _pct(net_end - net_prev, net_prev),
                "delta_y": _r2(net_end - net_year),
                "delta_y_pct": _pct(net_end - net_year, net_year)},
        "assets": {"end": _r2(assets_end), "prev": _r2(assets_prev)},
        "debts": {"end": _r2(debts_end), "prev": _r2(debts_prev)},
        "drivers": {k: _r2(v) for k, v in drivers.items()},
        "drivers_pct": {k: _pct(v, net_prev) for k, v in drivers.items()},
        # part de la variation que les données ne permettent pas d'attribuer
        # (share_pct = |inexpliqué| / somme des |moteurs| × 100)
        "unexplained": {"amount": _r2(tot["unx"]),
                        "share_pct": (_r2(abs(tot["unx"]) / moves * 100)
                                      if moves and unx_out else None),
                        "accounts": unx_out, "suspect": suspect_out},
        "accounts": accounts_out,
        "loans": loans_out,
        "fx_missing": fx_missing,
    }
