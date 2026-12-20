"""Rapprochement des flux prévus et réalisés — moteur (roadmap v2 n° 3, 2026.12.027).

Compare, mois par mois, ce que le plan du foyer annonçait (règles récurrentes
de la page Revenus et mensualités des crédits) à ce qui a réellement été saisi
(opérations), et fait ressortir les écarts :

- **occurrences prévues** : chaque règle active génère ses échéances passées
  dans la fenêtre (``months`` derniers mois, mois courant inclus, jusqu'à
  aujourd'hui). ``next_date`` n'est jamais avancé automatiquement : s'il est
  passé, c'est la première échéance de la règle (rien avant) ; s'il est futur,
  le calendrier est reconstitué à rebours (le plan n'est pas historisé, c'est
  le plan *actuel* appliqué au passé). Crédits : une échéance par mois depuis
  la première (start_date + 1 mois), au jour de start_date, assurance comprise ;
- **rapprochement** : chaque échéance est associée à au plus une opération du
  même compte, du bon
  type (revenu ↔ ``income`` ; dépense ↔ ``expense`` ; crédit ↔ ``expense`` ou
  ``withdrawal``, sur tous les comptes du titulaire : loans.account_id est le
  bien financé), à ± ``DAY_TOL`` jours et à ± ``MATCH_PCT`` % du montant
  (crédits : ± ``MATCH_PCT_LOAN`` %) ;
  appariement glouton du plus proche (écart de montant, puis de date) ;
- **statuts** : ``ok`` (écart ≤ max(1 €, ``OK_PCT`` %)), ``gap`` (rapprochée,
  montant différent), ``missing`` (rien trouvé alors que le compte a des
  opérations dans la fenêtre), ``untracked`` (aucune opération saisie sur ce
  compte dans la fenêtre : on ne peut rien conclure, l'échéance n'entre pas dans
  les totaux prévus ; crédit : aucune mensualité retrouvée dans la fenêtre),
  ``pending`` (pas encore en retard : date + tolérance non
  atteinte) ;
- **imprévus** : opérations de revenu ou de dépense qui ne correspondent à
  aucune échéance ;
- **suggestions** : une règle dont les ≥ 2 dernières échéances rapprochées
  s'écartent toutes dans le même sens propose son nouveau montant (médiane des
  3 dernières, devise du compte).

Domaine PUR : la connexion est passée en paramètre, aucune écriture, aucun
appel réseau. Montants en EUR au taux du jour de l'opération (prévu : au taux
du jour de l'échéance) via src/fx.lookup ; sans taux, l'élément est exclu et
listé dans fx_missing.
"""

import calendar
from datetime import date, timedelta
from statistics import median

from src.household import _members, _rate, _step, _ym, _ym_shift

WINDOWS = (3, 6, 12)
DEFAULT_MONTHS = 6
DAY_TOL = {1: 10}          # pas mensuel : ± 10 j ; sinon DAY_TOL_LONG
DAY_TOL_LONG = 20
MATCH_PCT = 50.0           # au-delà, l'opération n'est pas la même chose
MATCH_PCT_LOAN = 5.0       # crédits : mensualité fixe, cherchée sur tous les comptes
OK_PCT = 5.0               # règles : écart accepté (au moins OK_MIN €)
OK_PCT_LOAN = 2.0          # crédits : mensualité fixe
OK_MIN = 1.0
MAX_UNPLANNED = 50


def _r2(x: float) -> float:
    return round(x, 2) + 0.0


def _add_months(d: date, k: int, day0: int) -> date:
    m = d.month - 1 + k
    y, m = d.year + m // 12, m % 12 + 1
    return date(y, m, min(day0, calendar.monthrange(y, m)[1]))


def rule_occurrences(next_date: str, step: int, first: date, last: date) -> list[date]:
    """Échéances d'une règle entre first et last (bornes incluses).

    next_date passé = première échéance (rien avant) ; futur = calendrier
    reconstitué à rebours depuis next_date."""
    try:
        d0 = date.fromisoformat((next_date or "")[:10])
    except ValueError:
        return []
    step = max(1, int(step))
    out = []
    # k minimal : on recule tant que l'échéance reste ≥ first
    gap = (d0.year - first.year) * 12 + d0.month - first.month   # mois de first à d0
    if d0 > last:
        k = -(gap // step + 1)                 # à rebours : on repart avant first
    else:
        k = max(0, (-gap) // step - 1)         # règle ancienne : on saute au début
    n = 0
    while n < 400:
        occ = _add_months(d0, k * step, d0.day)
        if occ > last:
            break
        if occ >= first:
            out.append(occ)
        k += 1
        n += 1
    return out


def _tol_ok(planned: float, pct: float) -> float:
    return max(OK_MIN, abs(planned) * pct / 100.0)


def reconcile_flows(conn, owners: list[str], today: date | None = None,
                    months: int = DEFAULT_MONTHS) -> dict:
    """Prévu vs réalisé sur les `months` derniers mois (mois courant inclus)."""
    today = today or date.today()
    months = months if months in WINDOWS else DEFAULT_MONTHS
    cur = _ym(today.year, today.month)
    labels = [_ym_shift(cur, k) for k in range(-(months - 1), 1)]
    first = date.fromisoformat(labels[0] + "-01")
    ph = ",".join("?" * len(owners))
    fx_missing: list[str] = []

    def miss(name):
        if name not in fx_missing:
            fx_missing.append(name)

    accounts = {r["id"]: r for r in conn.execute(
        "SELECT id, owner, name, currency, fx_override FROM accounts"
        f" WHERE owner IN ({ph})", owners)}

    # ------------------------------------------------------------ opérations
    # marge d'une tolérance avant la fenêtre : une échéance du 1er peut être
    # payée fin du mois précédent
    tx_from = (first - timedelta(days=DAY_TOL_LONG)).isoformat()
    txs: list[dict] = []
    tracked: set[int] = set()     # comptes avec ≥ 1 opération dans la fenêtre
    for t in conn.execute(
            "SELECT t.id, t.account_id, substr(t.op_date,1,10) AS d, t.kind, t.amount, t.note"
            f" FROM transactions t JOIN accounts a ON a.id=t.account_id WHERE a.owner IN ({ph})"
            " AND substr(t.op_date,1,10) >= ? AND substr(t.op_date,1,10) <= ?"
            " ORDER BY t.op_date, t.id", [*owners, tx_from, today.isoformat()]):
        a = accounts.get(t["account_id"])
        if a is None:
            continue
        try:
            d = date.fromisoformat(t["d"])
        except ValueError:
            continue
        if d >= first:
            tracked.add(t["account_id"])
        if t["kind"] not in ("income", "expense", "withdrawal"):
            continue
        rate = _rate(conn, a["currency"], t["d"], a["fx_override"])
        if rate is None:
            miss(a["name"])
            continue
        txs.append({"id": t["id"], "account_id": t["account_id"], "date": d, "kind": t["kind"],
                    "amount": float(t["amount"] or 0.0), "eur": float(t["amount"] or 0.0) / rate,
                    "note": t["note"] or "", "owner": a["owner"], "account": a["name"],
                    "used": False})

    # ------------------------------------------------------------ prévu
    items: list[dict] = []   # une entrée par règle / crédit
    occs: list[dict] = []    # échéances
    for r in conn.execute(
            "SELECT r.id, r.account_id, r.label, r.amount, r.freq, r.months_int, r.next_date,"
            " r.kind, r.active FROM income_rules r JOIN accounts a ON a.id=r.account_id"
            f" WHERE r.active=1 AND a.owner IN ({ph}) ORDER BY r.label, r.id", owners):
        a = accounts[r["account_id"]]
        step = _step(r["freq"], r["months_int"])
        kind = "expense" if (r["kind"] or "income") == "expense" else "income"
        it = {"type": kind, "rule_id": r["id"], "loan_id": None, "label": r["label"],
              "owner": a["owner"], "account": a["name"], "account_id": r["account_id"],
              "currency": a["currency"] or "EUR", "amount": _r2(float(r["amount"] or 0)),
              "freq": r["freq"], "months_int": r["months_int"], "next_date": r["next_date"],
              "kinds": ("income",) if kind == "income" else ("expense",),
              "accounts": {r["account_id"]}, "tracked": r["account_id"] in tracked,
              "ok_pct": OK_PCT, "match_pct": MATCH_PCT, "tol": DAY_TOL.get(step, DAY_TOL_LONG)}
        items.append(it)
        for d in rule_occurrences(r["next_date"], step, first, today):
            occs.append({"item": it, "date": d, "planned": float(r["amount"] or 0)})

    for ln in conn.execute(
            "SELECT id, owner, name, currency, monthly_payment, insurance_monthly, start_date,"
            " account_id, principal_remaining FROM loans"
            f" WHERE active=1 AND owner IN ({ph}) ORDER BY name, id", owners):
        pay = float(ln["monthly_payment"] or 0) + float(ln["insurance_monthly"] or 0)
        if pay <= 0:
            continue
        sd = None
        try:
            sd = date.fromisoformat((ln["start_date"] or "")[:10])
        except ValueError:
            pass
        # loans.account_id désigne le bien financé, pas le compte payeur : on
        # cherche la mensualité sur tous les comptes du titulaire
        accs = {aid for aid, a in accounts.items() if a["owner"] == ln["owner"]}
        it = {"type": "loan", "rule_id": None, "loan_id": ln["id"], "label": ln["name"],
              "owner": ln["owner"], "account": "", "account_id": None,
              "currency": ln["currency"] or "EUR", "amount": _r2(pay),
              "freq": "monthly", "months_int": 1, "next_date": None,
              "kinds": ("expense", "withdrawal"), "accounts": accs,
              # suivi = au moins une mensualité retrouvée dans la fenêtre (fixé
              # après l'appariement) : sinon les mensualités ne sont pas saisies
              "tracked": None, "ok_pct": OK_PCT_LOAN, "match_pct": MATCH_PCT_LOAN, "tol": DAY_TOL[1] if sd else 15}
        items.append(it)
        day0 = sd.day if sd else 1
        start = _add_months(sd, 1, day0) if sd else first
        k = 0
        while k < 400:
            occ = _add_months(first, k, day0)
            if occ > today:
                break
            if occ >= start and occ >= first:
                occs.append({"item": it, "date": occ, "planned": pay})
            k += 1

    # ------------------------------------------------------------ appariement
    pairs = []
    for i, o in enumerate(occs):
        it = o["item"]
        for j, t in enumerate(txs):
            if t["account_id"] not in it["accounts"] or t["kind"] not in it["kinds"]:
                continue
            dd = abs((t["date"] - o["date"]).days)
            if dd > it["tol"]:
                continue
            rel = abs(t["amount"] - o["planned"]) / o["planned"] * 100 if o["planned"] else 100.0
            if rel > it["match_pct"]:
                continue
            pairs.append((rel, dd, i, j))
    pairs.sort()
    match: dict[int, int] = {}
    for rel, dd, i, j in pairs:
        if i in match or txs[j]["used"]:
            continue
        match[i] = j
        txs[j]["used"] = True

    for i in match:
        if occs[i]["item"]["tracked"] is None:
            occs[i]["item"]["tracked"] = True
    for it in items:
        if it["tracked"] is None:
            it["tracked"] = False

    # ------------------------------------------------------------ statuts
    month_plan_in = {ym: 0.0 for ym in labels}
    month_plan_out = {ym: 0.0 for ym in labels}
    for i, o in enumerate(occs):
        it = o["item"]
        a_cur = it["currency"]
        rate = _rate(conn, a_cur, o["date"].isoformat(),
                     accounts[it["account_id"]]["fx_override"] if it["account_id"] in accounts else None)
        if rate is None:
            miss(it["label"])
            o["status"] = "fx"
            continue
        o["planned_eur"] = o["planned"] / rate
        j = match.get(i)
        if j is not None:
            t = txs[j]
            o["tx"] = t
            o["actual"] = t["amount"]
            o["actual_eur"] = t["eur"]
            o["status"] = "ok" if abs(t["amount"] - o["planned"]) <= _tol_ok(o["planned"], it["ok_pct"]) else "gap"
        elif o["date"] + timedelta(days=it["tol"]) > today:
            o["status"] = "pending"
        elif not it["tracked"]:
            o["status"] = "untracked"
        else:
            o["status"] = "missing"
        if o["status"] != "untracked":
            ym = o["date"].strftime("%Y-%m")
            if it["type"] == "income":
                month_plan_in[ym] += o["planned_eur"]
            else:
                month_plan_out[ym] += o["planned_eur"]

    # réalisé par mois : tous les revenus et dépenses saisis + crédits rapprochés
    month_act_in = {ym: 0.0 for ym in labels}
    month_act_out = {ym: 0.0 for ym in labels}
    month_unpl_in = {ym: 0.0 for ym in labels}
    month_unpl_out = {ym: 0.0 for ym in labels}
    unplanned: list[dict] = []
    for t in txs:
        ym = t["date"].strftime("%Y-%m")
        if ym not in month_act_in:
            continue
        if t["kind"] == "income":
            month_act_in[ym] += t["eur"]
        elif t["kind"] == "expense" or t["used"]:
            month_act_out[ym] += t["eur"]
        if t["used"] or t["kind"] == "withdrawal":
            continue
        if t["kind"] == "income":
            month_unpl_in[ym] += t["eur"]
        else:
            month_unpl_out[ym] += t["eur"]
        unplanned.append({"date": t["date"].isoformat(), "type": t["kind"], "account": t["account"],
                          "owner": t["owner"], "note": t["note"], "amount": _r2(t["eur"])})
    unplanned.sort(key=lambda x: (-x["amount"], x["date"]))

    # ------------------------------------------------------------ par poste
    by_item: dict[int, list[dict]] = {}
    for o in occs:
        by_item.setdefault(id(o["item"]), []).append(o)
    lines = []
    for it in items:
        os_ = [o for o in by_item.get(id(it), []) if o.get("status") != "fx"]
        if not os_:
            continue
        cnt = {s: 0 for s in ("ok", "gap", "missing", "pending", "untracked")}
        for o in os_:
            cnt[o["status"]] += 1
        counted = [o for o in os_ if o["status"] not in ("untracked", "pending")]
        planned = sum(o["planned_eur"] for o in counted)
        actual = sum(o.get("actual_eur", 0.0) for o in counted)
        matched = [o for o in os_ if "tx" in o]
        suggest = None
        if it["rule_id"] and len(matched) >= 2:
            last3 = matched[-3:]
            if all(o["status"] == "gap" for o in last3[-2:]):
                signs = {o["actual"] > o["planned"] for o in last3[-2:]}
                if len(signs) == 1:
                    s = _r2(median(o["actual"] for o in last3))
                    if abs(s - it["amount"]) > _tol_ok(it["amount"], it["ok_pct"]):
                        suggest = s
        exp = len(os_) - cnt["pending"] - cnt["untracked"]
        status = ("untracked" if cnt["untracked"] == len(os_) else
                  "missing" if cnt["missing"] else "gap" if cnt["gap"] else
                  "ok" if cnt["ok"] else "pending")
        lines.append({
            "type": it["type"], "rule_id": it["rule_id"], "loan_id": it["loan_id"],
            "label": it["label"], "owner": it["owner"], "account": it["account"],
            "account_id": it["account_id"], "currency": it["currency"],
            "amount": it["amount"], "freq": it["freq"], "months_int": it["months_int"],
            "next_date": it["next_date"], "status": status, "counts": cnt,
            "expected": exp, "realization_pct": round(cnt["ok"] / exp * 100, 1) if exp else None,
            "planned": _r2(planned), "actual": _r2(actual), "diff": _r2(actual - planned),
            "suggest_amount": suggest,
            "occurrences": [{
                "date": o["date"].isoformat(), "status": o["status"],
                "planned": _r2(o["planned_eur"]),
                "actual": _r2(o["actual_eur"]) if "actual_eur" in o else None,
                "actual_date": o["tx"]["date"].isoformat() if "tx" in o else None,
            } for o in os_],
        })
    sev = {"missing": 0, "gap": 1, "untracked": 3, "ok": 2, "pending": 4}
    lines.sort(key=lambda x: (sev[x["status"]], -abs(x["diff"]), x["label"]))

    # ------------------------------------------------------------ synthèse
    pin, pout = sum(month_plan_in.values()), sum(month_plan_out.values())
    ain, aout = sum(month_act_in.values()), sum(month_act_out.values())
    uin, uout = sum(month_unpl_in.values()), sum(month_unpl_out.values())
    n_ok = sum(x["counts"]["ok"] for x in lines)
    n_exp = sum(x["expected"] for x in lines)
    act_total = ain + aout
    kpis = {
        "planned_income": _r2(pin), "actual_income": _r2(ain), "income_gap": _r2(ain - pin),
        "planned_out": _r2(pout), "actual_out": _r2(aout), "out_gap": _r2(aout - pout),
        "planned_net": _r2(pin - pout), "actual_net": _r2(ain - aout),
        "net_gap": _r2((ain - aout) - (pin - pout)),
        "unplanned_income": _r2(uin), "unplanned_out": _r2(uout),
        "realization_pct": round(n_ok / n_exp * 100, 1) if n_exp else None,
        "coverage_pct": round((act_total - uin - uout) / act_total * 100, 1) if act_total > 0 else None,
        "missing": sum(x["counts"]["missing"] for x in lines),
        "gaps": sum(x["counts"]["gap"] for x in lines),
        "untracked": sum(x["counts"]["untracked"] for x in lines),
        "suggestions": sum(1 for x in lines if x["suggest_amount"] is not None),
    }
    return {
        "today": today.isoformat(), "months": months, "windows": list(WINDOWS),
        "members": _members(conn, owners), "kpis": kpis,
        "monthly": {"labels": labels,
                    "planned_income": [_r2(month_plan_in[y]) for y in labels],
                    "actual_income": [_r2(month_act_in[y]) for y in labels],
                    "planned_out": [_r2(month_plan_out[y]) for y in labels],
                    "actual_out": [_r2(month_act_out[y]) for y in labels],
                    "unplanned_income": [_r2(month_unpl_in[y]) for y in labels],
                    "unplanned_out": [_r2(month_unpl_out[y]) for y in labels],
                    "net_gap": [_r2((month_act_in[y] - month_act_out[y])
                                    - (month_plan_in[y] - month_plan_out[y])) for y in labels]},
        "lines": lines, "unplanned": unplanned[:MAX_UNPLANNED],
        "unplanned_count": len(unplanned),
        "tolerances": {"ok_pct": OK_PCT, "ok_pct_loan": OK_PCT_LOAN, "ok_min": OK_MIN,
                       "days": DAY_TOL[1], "days_long": DAY_TOL_LONG, "match_pct": MATCH_PCT,
                       "match_pct_loan": MATCH_PCT_LOAN},
        "fx_missing": fx_missing,
    }
