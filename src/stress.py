"""Stress tests du patrimoine — moteur (2026.12.031).

Que devient le patrimoine si les marchés chutent ou si les taux montent ?
Le moteur applique un scénario de choc instantané à la situation actuelle :

- un choc en % par classe d'actifs (bourse −40 %, crypto −70 %, immobilier
  −10 %…), appliqué à la dernière valorisation de chaque compte (mêmes
  conventions que /api/summary et l'Allocation : valeur EUR au taux du jour
  de la valorisation, compte sans taux exclu et signalé) ;
- une hausse des taux en points, répercutée sur les crédits que
  l'utilisateur coche comme « à taux variable » (la table ``loans`` ne
  connaît pas le type de taux) : nouvelle mensualité à durée restante
  inchangée, surcoût mensuel et surcoût d'intérêts jusqu'au terme. Les
  crédits à taux fixe ne bougent pas.

Il renvoie l'effet sur le patrimoine brut et net (par classe et par compte),
l'endettement (dettes / actifs), les biens financés dont le crédit dépasse la
valeur après choc, le budget mensuel (mensualités, taux d'endettement,
capacité d'épargne, d'après les revenus et dépenses de la page Événements),
les mois de dépenses couverts par les liquidités et le temps nécessaire pour
revenir au patrimoine net d'aujourd'hui (épargne financière au rendement FIRE
+ capacité d'épargne, immobilier sans revalorisation).

Domaine PUR : la connexion est passée en paramètre, aucune écriture, aucun
appel réseau. Les scénarios prédéfinis sont des ordres de grandeur inspirés
d'épisodes passés (baisse du point haut au point bas), pas des prévisions.
"""

from __future__ import annotations

import math
from datetime import date

from src import fx
from src import loans as loans_mod
from src.config import CLASS_KEYS, CLASS_META

CASH_CLASSES = ("comptes", "epargne")
SHOCK_MIN, SHOCK_MAX = -100.0, 100.0
RATE_MIN, RATE_MAX = -5.0, 10.0
MAX_RECOVERY_MONTHS = 600      # 50 ans
DEBT_RATIO_LIMIT = 35.0        # repère bancaire (HCSF en France)
TOP_ACCOUNTS = 15

# Scénarios prédéfinis : ordres de grandeur (point haut → point bas) inspirés
# d'épisodes passés. Les classes absentes ne bougent pas.
PRESETS = [
    {"key": "crash", "shocks": {"bourse": -40, "crypto": -60, "immobilier": -10,
                                "crowdfunding": -10, "metaux": 15, "divers": -10},
     "rate_pts": 0.0},
    {"key": "flash", "shocks": {"bourse": -30, "crypto": -50, "metaux": -5,
                                "crowdfunding": -5}, "rate_pts": 0.0},
    {"key": "rates", "shocks": {"bourse": -20, "crypto": -65, "immobilier": -10,
                                "crowdfunding": -10, "metaux": -5}, "rate_pts": 3.0},
    {"key": "realestate", "shocks": {"immobilier": -20, "crowdfunding": -25,
                                     "bourse": -10}, "rate_pts": 1.0},
    {"key": "crypto", "shocks": {"crypto": -75}, "rate_pts": 0.0},
]
PRESET_KEYS = [p["key"] for p in PRESETS]
DEFAULT_PRESET = "crash"


def _r2(x: float) -> float:
    return round(x, 2) + 0.0


def _r1(x: float) -> float:
    return round(x, 1) + 0.0


def _pct(a: float, b: float) -> float | None:
    return _r1(a / b * 100) if b else None


def validate(sc: dict) -> tuple[str | None, dict]:
    """Normalise un scénario {shocks:{classe:%}, rate_pts, variable:[ids]}.

    Renvoie (message d'erreur en français ou None, scénario propre)."""
    if not isinstance(sc, dict):
        return "Scénario illisible.", {}
    raw = sc.get("shocks") or {}
    if not isinstance(raw, dict):
        return "Scénario illisible.", {}
    shocks: dict[str, float] = {}
    for k, v in raw.items():
        if k not in CLASS_KEYS:
            return f"Classe inconnue : {k}.", {}
        try:
            f = float(v)
        except (TypeError, ValueError):
            return "Choc invalide.", {}
        if math.isnan(f) or not (SHOCK_MIN <= f <= SHOCK_MAX):
            return (f"Le choc sur « {CLASS_META[k]['label']} » doit être compris"
                    " entre −100 et +100 %."), {}
        if f:
            shocks[k] = f
    try:
        rate = float(sc.get("rate_pts") or 0)
    except (TypeError, ValueError):
        return "Hausse des taux invalide.", {}
    if math.isnan(rate) or not (RATE_MIN <= rate <= RATE_MAX):
        return "La variation des taux doit être comprise entre −5 et +10 points.", {}
    var = sc.get("variable") or []
    if not isinstance(var, list) or len(var) > 200:
        return "Scénario illisible.", {}
    try:
        variable = sorted({int(x) for x in var})
    except (TypeError, ValueError):
        return "Scénario illisible.", {}
    return None, {"shocks": shocks, "rate_pts": rate, "variable": variable}


def _accounts(conn, owners: list[str], today_iso: str, fx_missing: list) -> list[dict]:
    """Comptes actifs ouverts avec leur dernière valorisation (EUR)."""
    ph = ",".join("?" * len(owners))
    accs = conn.execute(
        "SELECT id, owner, name, asset_class, currency, fx_override, open_date, close_date"
        f" FROM accounts WHERE active=1 AND owner IN ({ph}) ORDER BY id", owners).fetchall()
    last: dict[int, tuple[str, float]] = {}
    for v in conn.execute(
            "SELECT v.account_id, v.val_date, v.value FROM valuations v"
            " JOIN accounts a ON a.id = v.account_id"
            f" WHERE a.active=1 AND a.owner IN ({ph}) AND substr(v.val_date,1,10) <= ?"
            " ORDER BY v.val_date, v.id", [*owners, today_iso]):
        last[v["account_id"]] = (v["val_date"][:10], float(v["value"] or 0))
    out = []
    for a in accs:
        if a["close_date"] and a["close_date"][:10] < today_iso:
            continue
        lv = last.get(a["id"])
        if lv is None or not lv[1]:
            continue
        val = lv[1]
        ccy = a["currency"] or "EUR"
        if ccy != "EUR":
            f = fx.lookup(conn, ccy, lv[0], a["fx_override"])
            if f is None or not f.get("rate"):
                fx_missing.append(a["name"])
                continue
            val = val / float(f["rate"])
        cls = a["asset_class"] if a["asset_class"] in CLASS_KEYS else "divers"
        out.append({"id": a["id"], "owner": a["owner"], "name": a["name"],
                    "asset_class": cls, "value": val})
    return out


def _loans(conn, owners: list[str], today_iso: str, fx_missing: list) -> list[dict]:
    ph = ",".join("?" * len(owners))
    out = []
    for ln in conn.execute(
            "SELECT id, owner, name, loan_type, currency, principal_remaining, rate_annual,"
            " monthly_payment, insurance_monthly, account_id FROM loans"
            f" WHERE active=1 AND owner IN ({ph}) ORDER BY id", owners):
        rem = max(0.0, float(ln["principal_remaining"] or 0))
        pay = float(ln["monthly_payment"] or 0)
        ins = float(ln["insurance_monthly"] or 0)
        if rem <= 0 and pay + ins <= 0:
            continue
        f = fx.lookup(conn, ln["currency"] or "EUR", today_iso)
        if f is None or not f.get("rate"):
            fx_missing.append(ln["name"])
            continue
        r = float(f["rate"])
        out.append({"id": ln["id"], "owner": ln["owner"], "name": ln["name"],
                    "loan_type": ln["loan_type"] if ln["loan_type"] in loans_mod.LOAN_TYPES else "conso",
                    "balance": rem / r, "rate_pct": float(ln["rate_annual"] or 0),
                    "payment": pay / r, "insurance": ins / r,
                    "account_id": ln["account_id"]})
    return out


def payment(principal: float, rate_pct: float, months: int) -> float:
    """Mensualité constante (amortissement français)."""
    if months <= 0 or principal <= 0:
        return 0.0
    r = rate_pct / 100 / 12
    if r == 0:
        return principal / months
    return principal * r / (1 - (1 + r) ** -months)


def loan_shock(ln: dict, variable: bool, rate_pts: float) -> dict:
    """Effet d'une variation des taux sur un crédit (devise EUR).

    Taux variable : le nouveau taux (borné à 0) s'applique au restant dû sur
    la durée restante actuelle ; la mensualité est recalculée. Durée restante
    inconnue (mensualité nulle ou qui ne couvre pas les intérêts) : effet non
    calculé (``months_left`` None)."""
    am = loans_mod.amortize(ln["balance"], ln["rate_pct"], ln["payment"], months=0)
    n = am["months_left"] if am else None
    out = {"id": ln["id"], "owner": ln["owner"], "name": ln["name"],
           "loan_type": ln["loan_type"], "balance": _r2(ln["balance"]),
           "variable": variable, "months_left": n,
           "rate_pct": _r2(ln["rate_pct"]), "rate_after_pct": _r2(ln["rate_pct"]),
           "payment": _r2(ln["payment"]), "insurance": _r2(ln["insurance"]),
           "payment_after": _r2(ln["payment"]), "delta_month": 0.0,
           "interest_left": _r2(am["interests_left"]) if am else None,
           "extra_interest": 0.0}
    if not variable or not rate_pts or n is None:
        return out
    new_rate = max(0.0, ln["rate_pct"] + rate_pts)
    new_pay = payment(ln["balance"], new_rate, n)
    new_interest = new_pay * n - ln["balance"]
    out.update({"rate_after_pct": _r2(new_rate), "payment_after": _r2(new_pay),
                "delta_month": _r2(new_pay - ln["payment"]),
                "extra_interest": _r2(new_interest - (am["interests_left"] if am else 0.0))})
    return out


def recovery(fin: float, prop: float, debt: float, target: float, ret_pct: float,
             saving_month: float) -> dict:
    """Mois nécessaires pour que le patrimoine net choqué retrouve ``target``.

    L'épargne financière rapporte ``ret_pct`` par an (rien quand elle est
    négative) et reçoit la capacité d'épargne ; l'immobilier ne se revalorise
    pas ; la dette reste constante (prudence : l'amortissement n'est pas
    compté). Renvoie {months, series:[net fin d'année…]}."""
    r = (1 + ret_pct / 100) ** (1 / 12) - 1 if ret_pct > -100 else 0.0
    net = fin + prop - debt
    series = [_r2(net)]
    if net >= target:
        return {"months": 0, "series": series}
    months = None
    for m in range(1, MAX_RECOVERY_MONTHS + 1):
        fin += (fin * r if fin > 0 else 0.0) + saving_month
        net = fin + prop - debt
        if months is None and net >= target:
            months = m
        if m % 12 == 0:
            # courbe annuelle : jusqu'à 2 ans après le retour, 30 ans au plus
            if m <= 360 and (months is None or m <= months + 24):
                series.append(_r2(net))
            if months is not None and m >= months + 24:
                break
    return {"months": months, "series": series}


def stress(conn, owners: list[str], settings: dict, scenario: dict,
           today: date | None = None) -> dict:
    """Applique ``scenario`` (validé) à la situation actuelle de ``owners``."""
    from src import events   # import différé : domaines découplés

    today = today or date.today()
    today_iso = today.isoformat()
    shocks: dict = scenario.get("shocks") or {}
    rate_pts = float(scenario.get("rate_pts") or 0)
    var_ids = set(scenario.get("variable") or [])
    fx_missing: list[str] = []

    accs = _accounts(conn, owners, today_iso, fx_missing)
    lns = _loans(conn, owners, today_iso, fx_missing)

    # -- actifs : par classe et par compte
    by_cls = {k: [0.0, 0.0] for k in CLASS_KEYS}
    acc_rows = []
    for a in accs:
        s = float(shocks.get(a["asset_class"], 0.0))
        after = a["value"] * (1 + s / 100)
        by_cls[a["asset_class"]][0] += a["value"]
        by_cls[a["asset_class"]][1] += after
        acc_rows.append({"id": a["id"], "owner": a["owner"], "name": a["name"],
                         "asset_class": a["asset_class"], "value": _r2(a["value"]),
                         "shock_pct": s, "value_after": _r2(after),
                         "delta": _r2(after - a["value"])})
    classes = []
    for k in CLASS_KEYS:
        b, a_ = by_cls[k]
        if not b and not shocks.get(k):
            continue
        classes.append({"key": k, "label": CLASS_META[k]["label"], "emoji": CLASS_META[k]["emoji"],
                        "color": CLASS_META[k]["color"], "shock_pct": float(shocks.get(k, 0.0)),
                        "value": _r2(b), "value_after": _r2(a_), "delta": _r2(a_ - b)})
    gross = sum(v[0] for v in by_cls.values())
    gross_after = sum(v[1] for v in by_cls.values())
    prop = by_cls["immobilier"][0]
    prop_after = by_cls["immobilier"][1]
    fin_after = gross_after - prop_after
    cash = sum(by_cls[k][0] for k in CASH_CLASSES)
    cash_after = sum(by_cls[k][1] for k in CASH_CLASSES)

    # -- crédits
    loan_rows = [loan_shock(ln, ln["id"] in var_ids, rate_pts) for ln in lns]
    debt = sum(ln["balance"] for ln in lns)
    loans_month = sum(ln["payment"] + ln["insurance"] for ln in lns if ln["balance"] > 0)
    loans_month_after = loans_month + sum(x["delta_month"] for x in loan_rows)

    # -- biens financés : le crédit dépasse-t-il la valeur après choc ?
    acc_by_id = {a["id"]: a for a in accs}
    equity = []
    for ln in lns:
        a = acc_by_id.get(ln["account_id"]) if ln["account_id"] else None
        if a is None or a["asset_class"] != "immobilier" or ln["balance"] <= 0:
            continue
        s = float(shocks.get("immobilier", 0.0))
        v_after = a["value"] * (1 + s / 100)
        equity.append({"loan": ln["name"], "account": a["name"], "value": _r2(a["value"]),
                       "value_after": _r2(v_after), "balance": _r2(ln["balance"]),
                       "ltv_pct": _pct(ln["balance"], a["value"]),
                       "ltv_after_pct": _pct(ln["balance"], v_after) if v_after > 0 else None,
                       "equity": _r2(a["value"] - ln["balance"]),
                       "equity_after": _r2(v_after - ln["balance"]),
                       "negative": v_after < ln["balance"]})

    # -- budget mensuel (mêmes revenus/dépenses que la page Événements)
    base = events.baseline(conn, owners, settings, today=today)
    income = float(base["income_month"] or 0)
    expenses = float(base["expenses_month"] or 0)
    saving = income - expenses - loans_month
    saving_after = income - expenses - loans_month_after
    outflow_after = expenses + loans_month_after
    deficit_months = None
    if saving_after < 0 and cash_after > 0:
        deficit_months = int(cash_after // -saving_after)

    net = gross - debt
    net_after = gross_after - debt
    ret_pct = float(settings.get("fire_return") or 0.0)
    rec = recovery(fin_after, prop_after, debt, net, ret_pct, max(0.0, saving_after)) \
        if net_after < net else {"months": 0, "series": [_r2(net_after)]}

    acc_rows.sort(key=lambda x: (x["delta"], -x["value"]))
    hit = [x for x in acc_rows if x["delta"] < 0]
    return {
        "today": today_iso,
        "scenario": {"shocks": shocks, "rate_pts": rate_pts, "variable": sorted(var_ids)},
        "kpis": {
            "gross": _r2(gross), "gross_after": _r2(gross_after),
            "debt": _r2(debt), "net": _r2(net), "net_after": _r2(net_after),
            "delta": _r2(net_after - net), "delta_pct": _pct(net_after - net, abs(net)) if net else None,
            "delta_gross_pct": _pct(gross_after - gross, gross),
            "debt_share_pct": _pct(debt, gross), "debt_share_after_pct": _pct(debt, gross_after),
            "cash": _r2(cash), "cash_after": _r2(cash_after),
            "fin_after": _r2(fin_after), "prop_after": _r2(prop_after),
            "loans_month": _r2(loans_month), "loans_month_after": _r2(loans_month_after),
            "delta_month": _r2(loans_month_after - loans_month),
            "extra_interest": _r2(sum(x["extra_interest"] for x in loan_rows)),
            "income_month": _r2(income), "expenses_month": _r2(expenses),
            "income_source": base["source"],
            "debt_ratio_pct": _pct(loans_month, income) if income > 0 else None,
            "debt_ratio_after_pct": _pct(loans_month_after, income) if income > 0 else None,
            "saving_month": _r2(saving), "saving_month_after": _r2(saving_after),
            "cash_months": (_r1(cash_after / outflow_after) if outflow_after > 0 else None),
            "deficit_months": deficit_months,
            "recovery_months": rec["months"],
            "negative_equity": sum(1 for e in equity if e["negative"]),
        },
        "classes": classes,
        "accounts": hit[:TOP_ACCOUNTS],
        "accounts_hit": len(hit),
        "loans": loan_rows,
        "equity": equity,
        "recovery": {"series": rec["series"], "target": _r2(net), "return_pct": _r1(ret_pct),
                     "saving_month": _r2(max(0.0, saving_after))},
        "presets": PRESETS,
        "limits": {"shock": [SHOCK_MIN, SHOCK_MAX], "rate": [RATE_MIN, RATE_MAX],
                   "debt_ratio": DEBT_RATIO_LIMIT},
        "fx_missing": sorted(set(fx_missing)),
    }
