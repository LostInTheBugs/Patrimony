"""Flux de trésorerie du foyer — moteur (roadmap n° 4, 2026.12.022).

Vue consolidée des flux d'argent du foyer (soi seul, ou admin + membres
« standard » en vue famille) :

- **12 derniers mois réalisés** (mois courant inclus, partiel) : revenus
  encaissés (opérations ``income``), dépenses (``expense``) et épargne investie
  nette (``deposit`` − ``withdrawal``), convertis en EUR au taux du jour de
  l'opération ;
- **12 prochains mois prévus** (mois courant inclus) : règles récurrentes de
  revenus et de dépenses (même calendrier que /api/cashflow ; les occurrences
  du mois courant déjà passées sont dans le solde, donc exclues) et, si demandé,
  les mensualités des crédits actifs (échéancier src/loans.amortize + assurance),
  avec le solde de trésorerie projeté depuis les comptes courants (classe
  « comptes ») ;
- indicateurs mensuels moyens : revenus, dépenses, crédits, capacité d'épargne,
  taux d'épargne, taux d'endettement (mensualités / revenus), répartition par
  membre et par poste, crédits qui se terminent dans les 12 mois, et règles de
  dépense qui ressemblent à une mensualité de crédit (double compte possible).

Domaine PUR : la connexion est passée en paramètre, aucune écriture, aucun
appel réseau. Taux de change : src/fx.lookup (« 1 EUR = X devises »,
EUR = natif / rate) ; sans taux, l'élément est exclu et listé dans fx_missing.
"""

import calendar
from datetime import date

from src import fx, loans

DUP_TOLERANCE = 1.0      # € : règle de dépense ≈ mensualité de crédit
_FREQ = {"monthly": 1, "quarterly": 3, "yearly": 12}


def _r2(x: float) -> float:
    return round(x, 2) + 0.0


def _ym(y: int, m: int) -> str:
    return f"{y:04d}-{m:02d}"


def _ym_shift(ym: str, k: int) -> str:
    y, m = int(ym[:4]), int(ym[5:7]) + k
    return _ym(y + (m - 1) // 12, (m - 1) % 12 + 1)


def _step(freq: str, months_int) -> int:
    return _FREQ.get(freq, max(1, int(months_int or 1)))


def _rule_months(next_date: str, step: int, first_ym: str, last_ym: str,
                 after: date | None = None) -> list[str]:
    """Mois (AAAA-MM) d'occurrence d'une règle entre first_ym et last_ym.

    Même calendrier que /api/cashflow (jour de next_date, ramené à 28 au plus
    puis au dernier jour du mois). `next_date` n'est jamais avancé
    automatiquement : une occurrence datée au plus tard `after` (aujourd'hui)
    est déjà passée, donc déjà dans le solde des comptes, et n'est pas
    comptée une seconde fois."""
    try:
        d = date.fromisoformat((next_date or "")[:10])
    except ValueError:
        return []
    day0 = min(d.day, 28)
    y, m = d.year, d.month
    out = []
    n = 0
    while _ym(y, m) <= last_ym and n < 400:
        occ = date(y, m, min(day0, calendar.monthrange(y, m)[1]))
        if _ym(y, m) >= first_ym and (after is None or occ > after):
            out.append(_ym(y, m))
        m += step
        y, m = y + (m - 1) // 12, (m - 1) % 12 + 1
        n += 1
    return out


def _rate(conn, ccy: str, d_iso: str, override=None) -> float | None:
    f = fx.lookup(conn, ccy or "EUR", d_iso, override)
    return None if f is None or not f.get("rate") else float(f["rate"])


def _members(conn, owners: list[str]) -> list[dict]:
    """Noms affichés (la table users n'existe pas dans la base d'un coffre)."""
    names = {}
    try:
        ph = ",".join("?" * len(owners))
        for r in conn.execute(
                f"SELECT username, display_name FROM users WHERE username IN ({ph})", owners):
            names[r["username"]] = r["display_name"] or ""
    except Exception:  # noqa: BLE001 — base mémoire d'un coffre protégé
        pass
    return [{"username": o, "display_name": names.get(o) or o} for o in owners]


def _months_between(a: str, b: str) -> int:
    """Nombre de mois de a à b (AAAA-MM)."""
    return (int(b[:4]) - int(a[:4])) * 12 + int(b[5:7]) - int(a[5:7])


def _loan_payments(ln, first_ym: str, last_ym: str, today: date) -> tuple[dict, str | None]:
    """{AAAA-MM: mensualité (devise du crédit)} pour les mois de la fenêtre, et
    le mois de la dernière échéance (None si jamais amorti).

    Échéancier : src/loans.amortize depuis le restant dû d'aujourd'hui. Les
    échéances tombent le jour de start_date (1re échéance un mois après) : si
    celle du mois courant n'est pas encore passée, l'échéancier commence ce
    mois-ci, sinon le mois prochain (déjà payée = déjà dans le solde des
    comptes). Sans date de début : le mois prochain. Un crédit qui ne s'amortit
    pas (in fine, mensualité ≤ intérêts) garde sa mensualité sur toute la fenêtre.
    """
    pay = float(ln["monthly_payment"] or 0)
    ins = float(ln["insurance_monthly"] or 0)
    rem = float(ln["principal_remaining"] or 0)
    if rem <= 0 or (pay + ins) <= 0:
        return {}, None
    cur = _ym(today.year, today.month)
    nxt = _ym_shift(cur, 1)
    first_pay = nxt
    if ln["start_date"]:
        try:
            sd = date.fromisoformat(ln["start_date"][:10])
            first_contract = _ym_shift(_ym(sd.year, sd.month), 1)
            first_pay = max(first_contract, cur if today.day < sd.day else nxt)
        except ValueError:
            pass
    shift = _months_between(nxt, first_pay)
    out: dict[str, float] = {}
    plan = loans.amortize(rem, float(ln["rate_annual"] or 0), pay, months=480) if pay > 0 else None
    if plan is None:
        ym = max(first_ym, first_pay)
        while ym <= last_ym:
            out[ym] = pay + ins
            ym = _ym_shift(ym, 1)
        return out, None
    for row in plan["rows"]:
        ym = _ym_shift(row["month"], shift)
        if first_ym <= ym <= last_ym:
            out[ym] = out.get(ym, 0.0) + row["interest"] + row["principal"] + ins
    end_ym = _ym_shift(nxt, plan["months_left"] - 1 + shift)
    return out, end_ym


def household_flows(conn, owners: list[str], today: date | None = None,
                    months_back: int = 12, months_fwd: int = 12,
                    include_loans: bool = True) -> dict:
    """Flux du foyer : réalisé (months_back mois) + prévu (months_fwd mois)."""
    today = today or date.today()
    today_iso = today.isoformat()
    cur = _ym(today.year, today.month)
    past = [_ym_shift(cur, k) for k in range(-(months_back - 1), 1)]
    fwd = [_ym_shift(cur, k) for k in range(0, months_fwd)]
    ph = ",".join("?" * len(owners))
    fx_missing: list[str] = []

    accounts = {r["id"]: r for r in conn.execute(
        "SELECT id, owner, name, asset_class, currency, fx_override, active"
        f" FROM accounts WHERE owner IN ({ph})", owners)}

    def miss(name):
        if name not in fx_missing:
            fx_missing.append(name)

    # ---------------------------------------------------------------- réalisé
    p_inc = {ym: 0.0 for ym in past}
    p_exp = {ym: 0.0 for ym in past}
    p_inv = {ym: 0.0 for ym in past}
    per_m_past = {o: {"income": 0.0, "expenses": 0.0, "invested": 0.0} for o in owners}
    first_day = past[0] + "-01"
    for t in conn.execute(
            "SELECT t.account_id, substr(t.op_date,1,10) AS d, t.kind, t.amount"
            f" FROM transactions t JOIN accounts a ON a.id=t.account_id WHERE a.owner IN ({ph})"
            " AND substr(t.op_date,1,10) >= ? AND substr(t.op_date,1,10) <= ?",
            [*owners, first_day, today_iso]):
        a = accounts.get(t["account_id"])
        if a is None:
            continue
        rate = _rate(conn, a["currency"], t["d"], a["fx_override"])
        if rate is None:
            miss(a["name"])
            continue
        amt = (t["amount"] or 0.0) / rate
        ym = t["d"][:7]
        if ym not in p_inc:
            continue
        pm = per_m_past[a["owner"]]
        k = t["kind"]
        if k == "income":
            p_inc[ym] += amt
            pm["income"] += amt
        elif k == "expense":
            p_exp[ym] += amt
            pm["expenses"] += amt
        elif k == "deposit":
            p_inv[ym] += amt
            pm["invested"] += amt
        elif k == "withdrawal":
            p_inv[ym] -= amt
            pm["invested"] -= amt

    # ---------------------------------------------------------------- prévu
    f_inc = {ym: 0.0 for ym in fwd}
    f_exp = {ym: 0.0 for ym in fwd}
    f_loan = {ym: 0.0 for ym in fwd}
    per_m = {o: {"income": 0.0, "expenses": 0.0, "loans": 0.0} for o in owners}
    lines: list[dict] = []
    rules = conn.execute(
        "SELECT r.id, r.account_id, r.label, r.amount, r.freq, r.months_int, r.next_date, r.kind"
        f" FROM income_rules r JOIN accounts a ON a.id=r.account_id"
        f" WHERE r.active=1 AND a.owner IN ({ph}) ORDER BY r.label", owners).fetchall()
    expense_rules = []
    for r in rules:
        a = accounts[r["account_id"]]
        rate = _rate(conn, a["currency"], today_iso, a["fx_override"])
        if rate is None:
            miss(a["name"])
            continue
        amt = (r["amount"] or 0.0) / rate
        yms = _rule_months(r["next_date"], _step(r["freq"], r["months_int"]), fwd[0], fwd[-1],
                           after=today)
        kind = "expense" if (r["kind"] or "income") == "expense" else "income"
        bucket = f_exp if kind == "expense" else f_inc
        for ym in yms:
            bucket[ym] += amt
        total = amt * len(yms)
        per_m[a["owner"]]["expenses" if kind == "expense" else "income"] += total
        if kind == "expense":
            expense_rules.append((r, amt))
        lines.append({"type": kind, "label": r["label"], "owner": a["owner"],
                      "account": a["name"], "freq": r["freq"],
                      "amount": _r2(amt), "total": _r2(total),
                      "month_avg": _r2(total / len(fwd))})

    loans_end: list[dict] = []
    duplicates: list[dict] = []
    loan_rows = conn.execute(
        "SELECT id, owner, name, currency, principal_remaining, rate_annual, monthly_payment,"
        " insurance_monthly, start_date FROM loans"
        f" WHERE active=1 AND owner IN ({ph}) ORDER BY name", owners).fetchall()
    for ln in loan_rows:
        rate = _rate(conn, ln["currency"], today_iso, None)
        if rate is None:
            miss(ln["name"])
            continue
        pays, end_ym = _loan_payments(ln, fwd[0], fwd[-1], today)
        if not pays and end_ym is None and float(ln["principal_remaining"] or 0) <= 0:
            continue
        month_eur = (float(ln["monthly_payment"] or 0) + float(ln["insurance_monthly"] or 0)) / rate
        for r, ramt in expense_rules:
            if abs(ramt - month_eur) <= DUP_TOLERANCE and _step(r["freq"], r["months_int"]) == 1:
                duplicates.append({"rule": r["label"], "loan": ln["name"], "amount": _r2(month_eur)})
        if end_ym and end_ym <= fwd[-1]:
            loans_end.append({"name": ln["name"], "owner": ln["owner"], "end": end_ym,
                              "monthly": _r2(month_eur)})
        if not include_loans:
            continue
        total = 0.0
        for ym, v in pays.items():
            f_loan[ym] += v / rate
            total += v / rate
        per_m[ln["owner"]]["loans"] += total
        lines.append({"type": "loan", "label": ln["name"], "owner": ln["owner"],
                      "account": "", "freq": "monthly", "amount": _r2(month_eur),
                      "total": _r2(total), "month_avg": _r2(total / len(fwd))})

    # trésorerie de départ : dernière valorisation ≤ aujourd'hui des comptes courants
    start = 0.0
    for aid, a in accounts.items():
        if a["asset_class"] != "comptes" or not a["active"]:
            continue
        v = conn.execute(
            "SELECT value, val_date FROM valuations WHERE account_id=? AND val_date<=?"
            " ORDER BY val_date DESC, id DESC LIMIT 1", (aid, today_iso)).fetchone()
        if v is None:
            continue
        rate = _rate(conn, a["currency"], v["val_date"][:10], a["fx_override"])
        if rate is None:
            miss(a["name"])
            continue
        start += (v["value"] or 0.0) / rate

    f_out, f_net, f_bal = [], [], []
    bal = start
    for ym in fwd:
        out = f_exp[ym] + f_loan[ym]
        net = f_inc[ym] - out
        bal += net
        f_out.append(_r2(out)); f_net.append(_r2(net)); f_bal.append(_r2(bal))

    n = len(fwd)
    inc_m = sum(f_inc.values()) / n
    exp_m = sum(f_exp.values()) / n
    loan_m = sum(f_loan.values()) / n
    net_m = inc_m - exp_m - loan_m
    done = [ym for ym in past if ym < cur] or past   # mois complets pour les moyennes
    nd = len(done)
    kpis = {
        "income_month": _r2(inc_m), "expenses_month": _r2(exp_m),
        "loans_month": _r2(loan_m), "net_month": _r2(net_m),
        "savings_rate_pct": round(net_m / inc_m * 100, 1) if inc_m > 0 else None,
        "debt_ratio_pct": round(loan_m / inc_m * 100, 1) if inc_m > 0 else None,
        "actual_income_month": _r2(sum(p_inc[y] for y in done) / nd),
        "actual_expenses_month": _r2(sum(p_exp[y] for y in done) / nd),
        "actual_invested_month": _r2(sum(p_inv[y] for y in done) / nd),
        "negative_month": next((ym for ym, b in zip(fwd, f_bal) if b < 0), None),
    }
    members = _members(conn, owners)
    for m in members:
        o = m["username"]
        pf, pp = per_m[o], per_m_past[o]
        m.update({
            "income_month": _r2(pf["income"] / n), "expenses_month": _r2(pf["expenses"] / n),
            "loans_month": _r2(pf["loans"] / n),
            "net_month": _r2((pf["income"] - pf["expenses"] - pf["loans"]) / n),
            "actual_income": _r2(pp["income"]), "actual_expenses": _r2(pp["expenses"]),
            "actual_invested": _r2(pp["invested"]),
        })
    order = {"income": 0, "expense": 1, "loan": 2}
    lines.sort(key=lambda x: (order[x["type"]], -x["month_avg"], x["label"]))
    return {
        "today": today_iso, "include_loans": bool(include_loans),
        "members": members, "kpis": kpis,
        "past": {"labels": past, "income": [_r2(p_inc[y]) for y in past],
                 "expenses": [_r2(p_exp[y]) for y in past],
                 "invested": [_r2(p_inv[y]) for y in past]},
        "forecast": {"labels": fwd, "starting_balance": _r2(start),
                     "income": [_r2(f_inc[y]) for y in fwd],
                     "expenses": [_r2(f_exp[y]) for y in fwd],
                     "loans": [_r2(f_loan[y]) for y in fwd],
                     "out": f_out, "net": f_net, "balance": f_bal},
        "lines": lines, "loans_end": loans_end, "duplicates": duplicates,
        "fx_missing": fx_missing,
    }
