"""Simulations de grands événements — moteur (roadmap v2 n° 2, 2026.12.026).

« Et si… » : l'utilisateur compose un scénario d'un ou plusieurs événements
(achat immobilier, naissance, perte d'emploi, héritage, retraite, autre
événement) et compare, mois par mois, la trajectoire de son patrimoine AVEC
le scénario à la trajectoire SANS (situation actuelle prolongée).

Point de départ (``baseline``) — mêmes sources que les autres pages :

- patrimoine par classe : dernière valorisation de chaque compte actif, au
  taux de change du jour de cette valorisation (src/allocation._snapshot) ;
  « financier » = toutes les classes sauf l'immobilier, « liquidités » =
  comptes courants + livrets ;
- dettes : restant dû déclaré des crédits actifs (comme /api/summary), avec
  leur taux, leur mensualité et leur assurance, amortis mois par mois ;
- revenus et dépenses mensuels : règles récurrentes (src/household, comme
  « Flux du foyer ») ; sans règle, moyenne des 12 derniers mois réalisés ;
- hypothèses : rendement, inflation, taux de retrait et année de naissance
  des réglages FIRE ; revalorisation de l'immobilier = inflation par défaut.

Tout peut être corrigé à la main (``overrides``).

Modèle (``simulate``, PUR : aucune I/O) — pas mensuel, euros NOMINAUX :

- patrimoine financier : fin(m) = fin(m−1) × (1 + r_m) + revenus − dépenses −
  mensualités + montants ponctuels ; pas de rendement sur un solde négatif
  (un solde négatif = besoin de financement, signalé) ;
- immobilier : revalorisé chaque mois au taux immobilier ;
- dettes : amortissement à mensualité constante (crédits existants et
  nouveaux crédits du scénario) ;
- revenus, dépenses et montants des événements sont saisis en euros
  d'aujourd'hui et indexés sur l'inflation jusqu'au mois où ils tombent ; une
  mensualité de crédit reste fixe une fois le crédit souscrit ;
- indépendance financière (FIRE) : premier mois où le patrimoine financier
  couvre 12 × (dépenses − pensions) / taux de retrait ;
- patrimoine net = financier + immobilier − dettes.

Le calcul interne court toujours sur MAX_MONTHS (50 ans) pour dater le FIRE
et les objectifs lointains ; les séries renvoyées s'arrêtent à l'horizon.
"""

from datetime import date

from src import fx
from src.config import CLASS_KEYS

TYPES = ("property", "birth", "job_loss", "inheritance", "retirement", "custom")
MAX_EVENTS = 10
MAX_MONTHS = 600            # 50 ans
HORIZONS = (5, 10, 15, 20, 25, 30, 40)
DEFAULT_HORIZON = 20
CASH_CLASSES = ("comptes", "epargne")
MAX_AMOUNT = 100_000_000.0

# paramètres par type : (nom, défaut, min, max) — None = obligatoire
FIELDS = {
    "property": (("price", None, 1, MAX_AMOUNT), ("down_payment", 0, 0, MAX_AMOUNT),
                 ("fees_pct", 8.0, 0, 20), ("rate_pct", 3.5, 0, 20), ("years", 20, 1, 35),
                 ("charges_month", 0, 0, 1_000_000), ("rent_saved_month", 0, 0, 1_000_000)),
    "birth": (("one_off", 2000, 0, 1_000_000), ("monthly_cost", 500, 0, 100_000),
              ("years", 20, 1, 30), ("leave_months", 0, 0, 36),
              ("leave_income_loss_month", 0, 0, 1_000_000)),
    "job_loss": (("income_loss_month", None, 1, 1_000_000), ("months", 12, 1, 120),
                 ("benefits_month", 0, 0, 1_000_000), ("severance", 0, 0, MAX_AMOUNT)),
    "inheritance": (("amount", None, 1, MAX_AMOUNT), ("tax", 0, 0, MAX_AMOUNT)),
    "retirement": (("income_loss_month", 0, 0, 1_000_000), ("pension_month", 0, 0, 1_000_000),
                   ("expense_change_month", 0, -1_000_000, 1_000_000)),
    "custom": (("amount", 0, -MAX_AMOUNT, MAX_AMOUNT), ("monthly", 0, -1_000_000, 1_000_000),
               ("months", 0, 0, MAX_MONTHS)),
}
INHERITANCE_KINDS = ("cash", "property")
OVERRIDES = {  # nom : (min, max)
    "income_month": (0, 10_000_000), "expenses_month": (0, 10_000_000),
    "return_pct": (-5, 25), "inflation_pct": (0, 15), "property_growth_pct": (-10, 15),
    "swr_pct": (0.1, 25),
}


def _r2(x: float) -> float:
    return round(x, 2) + 0.0


def _r1(x: float) -> float:
    return round(x, 1) + 0.0


def _ym_shift(ym: str, k: int) -> str:
    y, m = int(ym[:4]), int(ym[5:7]) + k
    return f"{y + (m - 1) // 12:04d}-{(m - 1) % 12 + 1:02d}"


def _ym_diff(a: str, b: str) -> int:
    """Mois de a à b (b − a)."""
    return (int(b[:4]) - int(a[:4])) * 12 + int(b[5:7]) - int(a[5:7])


def _valid_ym(s) -> bool:
    if not isinstance(s, str) or len(s) != 7 or s[4] != "-":
        return False
    try:
        y, m = int(s[:4]), int(s[5:7])
    except ValueError:
        return False
    return 1900 <= y <= 2200 and 1 <= m <= 12


def payment(principal: float, rate_pct: float, months: int) -> float:
    """Mensualité constante (hors assurance) d'un prêt amortissable."""
    if principal <= 0 or months <= 0:
        return 0.0
    r = rate_pct / 100.0 / 12.0
    if r == 0:
        return principal / months
    return principal * r / (1 - (1 + r) ** -months)


# ------------------------------------------------------------------ validation

def validate(events: list, horizon: int, overrides: dict, today_ym: str,
             past_ok: bool = False) -> tuple[str | None, list]:
    """Contrôle et normalise le scénario. Renvoie (erreur en français, événements
    normalisés : défauts appliqués, nombres en float). past_ok : un scénario
    enregistré peut garder un événement devenu passé."""
    if horizon not in HORIZONS:
        return f"Horizon inconnu ({horizon} ans).", []
    if not isinstance(events, list):
        return "Le scénario doit être une liste d'événements.", []
    if len(events) > MAX_EVENTS:
        return f"Un scénario compte au plus {MAX_EVENTS} événements.", []
    for k, v in (overrides or {}).items():
        if k not in OVERRIDES:
            return f"Hypothèse inconnue ({k}).", []
        if v is None:
            continue
        lo, hi = OVERRIDES[k]
        try:
            fv = float(v)
        except (TypeError, ValueError):
            return f"Valeur invalide pour {k}.", []
        if not (lo <= fv <= hi):
            return f"{k} doit être compris entre {lo:g} et {hi:g}.", []
    last_ym = _ym_shift(today_ym, MAX_MONTHS)
    out = []
    for i, ev in enumerate(events, 1):
        if not isinstance(ev, dict):
            return f"Événement {i} invalide.", []
        typ = ev.get("type")
        if typ not in TYPES:
            return f"Événement {i} : type inconnu ({typ}).", []
        start = ev.get("start")
        if not _valid_ym(start):
            return f"Événement {i} : date invalide (AAAA-MM attendu).", []
        if start < today_ym and not past_ok:
            return f"Événement {i} : la date ne peut pas être dans le passé.", []
        if start > last_ym and not past_ok:
            return f"Événement {i} : date au-delà de 50 ans.", []
        label = str(ev.get("label") or "").strip()
        if len(label) > 60:
            return f"Événement {i} : libellé trop long (60 caractères au plus).", []
        norm = {"type": typ, "start": start, "label": label}
        for name, default, lo, hi in FIELDS[typ]:
            v = ev.get(name)
            if v is None or v == "":
                if default is None:
                    return f"Événement {i} : champ « {name} » obligatoire.", []
                v = default
            try:
                fv = float(v)
            except (TypeError, ValueError):
                return f"Événement {i} : valeur invalide pour « {name} ».", []
            if fv != fv or not (lo <= fv <= hi):
                return f"Événement {i} : « {name} » doit être compris entre {lo:g} et {hi:g}.", []
            norm[name] = fv
        if typ == "inheritance":
            kind = ev.get("kind") or "cash"
            if kind not in INHERITANCE_KINDS:
                return f"Événement {i} : nature d'héritage inconnue ({kind}).", []
            norm["kind"] = kind
            if norm["tax"] > norm["amount"]:
                return f"Événement {i} : les droits dépassent le montant hérité.", []
        if typ == "job_loss" and norm["benefits_month"] > norm["income_loss_month"]:
            return f"Événement {i} : l'allocation dépasse le revenu perdu.", []
        out.append(norm)
    return None, out


# ------------------------------------------------------------------ point de départ

def baseline(conn, owners: list[str], settings: dict, today: date | None = None) -> dict:
    """Situation de départ du foyer (voir docstring du module)."""
    from src import allocation, household  # import différé : domaines découplés

    today = today or date.today()
    today_iso = today.isoformat()
    fx_missing: list[str] = []
    accs, by_acc = allocation._accounts(conn, owners)
    by_cls = allocation._snapshot(conn, accs, by_acc, today_iso, fx_missing)
    prop = by_cls.get("immobilier", 0.0)
    fin = sum(v for k, v in by_cls.items() if k != "immobilier")
    cash = sum(by_cls.get(k, 0.0) for k in CASH_CLASSES)

    ph = ",".join("?" * len(owners))
    loans = []
    for ln in conn.execute(
            "SELECT name, currency, principal_remaining, rate_annual, monthly_payment,"
            f" insurance_monthly FROM loans WHERE active=1 AND owner IN ({ph})", owners):
        rem = float(ln["principal_remaining"] or 0)
        pay = float(ln["monthly_payment"] or 0)
        ins = float(ln["insurance_monthly"] or 0)
        if rem <= 0 and pay + ins <= 0:
            continue
        f = fx.lookup(conn, ln["currency"] or "EUR", today_iso)
        if f is None or not f.get("rate"):
            fx_missing.append(ln["name"])
            continue
        rate = float(f["rate"])
        loans.append({"name": ln["name"], "balance": max(0.0, rem) / rate,
                      "rate_pct": float(ln["rate_annual"] or 0), "payment": pay / rate,
                      "insurance": ins / rate})

    # revenus / dépenses : règles récurrentes actives (même diviseur que la page
    # FIRE : mensuel 1, trimestriel 3, annuel 12, sinon months_int), en EUR
    income = expenses = 0.0
    for r in conn.execute(
            "SELECT ir.amount, ir.freq, ir.months_int, ir.kind, a.name, a.currency,"
            " a.fx_override FROM income_rules ir JOIN accounts a ON a.id = ir.account_id"
            f" WHERE ir.active=1 AND a.owner IN ({ph})", owners):
        div = {"monthly": 1, "quarterly": 3, "yearly": 12}.get(r["freq"]) \
            or max(1, int(r["months_int"] or 1))
        f = fx.lookup(conn, r["currency"] or "EUR", today_iso, r["fx_override"])
        if f is None or not f.get("rate"):
            fx_missing.append(r["name"])
            continue
        v = float(r["amount"] or 0) / div / float(f["rate"])
        if r["kind"] == "expense":
            expenses += v
        else:
            income += v
    source = "rules"
    if income <= 0 and expenses <= 0:
        # sans règle : moyenne des mois complets réalisés (Flux du foyer)
        k = household.household_flows(conn, owners, today=today, include_loans=False)["kpis"]
        income, expenses = k["actual_income_month"], k["actual_expenses_month"]
        source = "actual" if (income > 0 or expenses > 0) else "none"

    infl = float(settings.get("fire_inflation") or 0.0)
    return {
        "today": today_iso,
        "fin": _r2(fin), "cash": _r2(cash), "prop": _r2(prop),
        "debt": _r2(sum(x["balance"] for x in loans)),
        "net": _r2(fin + prop - sum(x["balance"] for x in loans)),
        "loans_month": _r2(sum(x["payment"] + x["insurance"] for x in loans if x["balance"] > 0)),
        "loans": [{**x, "balance": _r2(x["balance"]), "payment": _r2(x["payment"]),
                   "insurance": _r2(x["insurance"])} for x in loans],
        "income_month": _r2(income), "expenses_month": _r2(expenses), "source": source,
        "return_pct": _r1(float(settings.get("fire_return") or 0.0)),
        "inflation_pct": _r1(infl),
        "property_growth_pct": _r1(infl),
        "swr_pct": _r1(float(settings.get("fire_swr") or 0.0)),
        "birthyear": int(settings.get("fire_birthyear") or 0),
        "fx_missing": sorted(set(fx_missing)),
    }


# ------------------------------------------------------------------ simulation

def _schedule(events: list, today_ym: str, n: int) -> dict:
    """Effets mensuels des événements (euros d'aujourd'hui, non indexés).

    Renvoie des tableaux indexés par mois 1..n : income, pension, expense, fin
    (ponctuel), prop (ponctuel), et la liste des crédits à souscrire
    [(mois, coût du bien en € d'aujourd'hui, apport, frais %, taux, années,
    index de l'événement)]."""
    z = lambda: [0.0] * (n + 1)  # noqa: E731
    s = {"income": z(), "pension": z(), "expense": z(), "fin": z(), "prop": z(), "loans": []}

    def span(key, start, months, amount):
        for m in range(start, min(n, start + months - 1) + 1):
            s[key][m] += amount

    for idx, ev in enumerate(events):
        m0 = max(1, _ym_diff(today_ym, ev["start"]))
        if m0 > n:
            continue
        t = ev["type"]
        if t == "property":
            # achat au mois m0 ; mensualités, charges et loyer économisé dès m0 + 1
            s["loans"].append((m0, ev, idx))
            span("expense", m0 + 1, n, ev["charges_month"] - ev["rent_saved_month"])
        elif t == "birth":
            s["fin"][m0] -= ev["one_off"]
            span("expense", m0, int(ev["years"] * 12), ev["monthly_cost"])
            span("income", m0, int(ev["leave_months"]), -ev["leave_income_loss_month"])
        elif t == "job_loss":
            s["fin"][m0] += ev["severance"]
            span("income", m0, int(ev["months"]), -(ev["income_loss_month"] - ev["benefits_month"]))
        elif t == "inheritance":
            net = ev["amount"] - ev["tax"]
            s["prop" if ev["kind"] == "property" else "fin"][m0] += net
        elif t == "retirement":
            span("income", m0, n, -ev["income_loss_month"])
            span("pension", m0, n, ev["pension_month"])
            span("expense", m0, n, ev["expense_change_month"])
        elif t == "custom":
            s["fin"][m0] += ev["amount"]
            months = int(ev["months"]) or n
            mon = ev["monthly"]
            span("income" if mon > 0 else "expense", m0, months, abs(mon))
    return s


def _run(start: dict, hyp: dict, sched: dict | None, n: int) -> dict:
    """Une trajectoire mensuelle (sched None = sans scénario)."""
    r_m = (1 + hyp["return_pct"] / 100) ** (1 / 12) - 1
    g_m = (1 + hyp["property_growth_pct"] / 100) ** (1 / 12) - 1
    i_m = (1 + hyp["inflation_pct"] / 100) ** (1 / 12) - 1
    swr = hyp["swr_pct"] / 100
    fin, prop = float(start["fin"]), float(start["prop"])
    loans = [{"bal": x["balance"], "r": x["rate_pct"] / 1200, "pay": x["payment"],
              "ins": x["insurance"], "ev": None} for x in start["loans"]]
    debt0 = sum(x["bal"] for x in loans)
    out = {"fin": [fin], "prop": [prop], "debt": [debt0], "net": [fin + prop - debt0],
           "flow": [None], "loan_out": [None], "income": [None], "fire_m": None,
           "new_loans": {}}
    if swr > 0 and start["expenses_month"] * 12 / swr <= fin:
        out["fire_m"] = 0
    pending = list(sched["loans"]) if sched else []
    for m in range(1, n + 1):
        idx = (1 + i_m) ** m
        d_inc = sched["income"][m] if sched else 0.0
        d_pen = sched["pension"][m] if sched else 0.0
        d_exp = sched["expense"][m] if sched else 0.0
        income = (start["income_month"] + d_inc) * idx
        pension = d_pen * idx
        expense = (start["expenses_month"] + d_exp) * idx
        one_fin = (sched["fin"][m] if sched else 0.0) * idx
        one_prop = (sched["prop"][m] if sched else 0.0) * idx
        new = []      # crédits souscrits ce mois-ci : 1re mensualité le mois suivant
        for p in [p for p in pending if p[0] == m]:
            _, ev, ei = p
            cost = ev["price"] * idx
            fees = cost * ev["fees_pct"] / 100
            dp = min(ev["down_payment"] * idx, cost + fees)
            amount = cost + fees - dp
            months = int(ev["years"] * 12)
            pay = payment(amount, ev["rate_pct"], months)
            one_fin -= dp
            one_prop += cost
            if amount > 0:
                new.append({"bal": amount, "r": ev["rate_pct"] / 1200, "pay": pay,
                            "ins": 0.0, "ev": ei})
            out["new_loans"][ei] = {"amount": _r2(amount), "payment": _r2(pay), "fees": _r2(fees),
                                    "down_payment": _r2(dp), "price": _r2(cost),
                                    "end_m": m + months}
        loan_out = 0.0
        for ln in loans:
            if ln["bal"] <= 1e-6:
                continue
            it = ln["bal"] * ln["r"]
            if ln["pay"] <= it:            # ne s'amortit pas : intérêts + assurance
                loan_out += ln["pay"] + ln["ins"]
                continue
            am = min(ln["pay"] - it, ln["bal"])
            ln["bal"] -= am
            loan_out += it + am + ln["ins"]
        loans += new
        debt = sum(max(0.0, x["bal"]) for x in loans)
        flow = income + pension - expense - loan_out
        fin = (fin * (1 + r_m) if fin > 0 else fin) + flow + one_fin
        prop = prop * (1 + g_m) + one_prop
        out["fin"].append(fin); out["prop"].append(prop); out["debt"].append(debt)
        out["net"].append(fin + prop - debt); out["flow"].append(flow)
        out["loan_out"].append(loan_out); out["income"].append(income + pension)
        if out["fire_m"] is None and swr > 0:
            need = max(0.0, expense - pension) * 12 / swr
            if fin >= need:
                out["fire_m"] = m
    return out


def simulate(start: dict, events: list, horizon_years: int, overrides: dict | None = None,
             today_ym: str | None = None) -> dict:
    """Compare la trajectoire sans scénario et avec. `start` = baseline() (ou un
    dict équivalent) ; `events` déjà validés (validate)."""
    today_ym = today_ym or start["today"][:7]
    ov = {k: v for k, v in (overrides or {}).items() if v is not None}
    hyp = {k: float(ov.get(k, start[k])) for k in
           ("return_pct", "inflation_pct", "property_growth_pct", "swr_pct")}
    st = {**start, "income_month": float(ov.get("income_month", start["income_month"])),
          "expenses_month": float(ov.get("expenses_month", start["expenses_month"]))}
    n = MAX_MONTHS
    h = horizon_years * 12
    sched = _schedule(events, today_ym, n)
    base = _run(st, hyp, None, n)
    scen = _run(st, hyp, sched, n)
    i_m = (1 + hyp["inflation_pct"] / 100) ** (1 / 12) - 1
    defl = lambda v, m: v / (1 + i_m) ** m  # noqa: E731

    def ym(m):
        return None if m is None else _ym_shift(today_ym, m)

    def first_neg(run):
        return next((m for m in range(1, h + 1) if run["fin"][m] < 0), None)

    min_m = min(range(0, h + 1), key=lambda m: scen["fin"][m])
    worst_m = min(range(1, h + 1), key=lambda m: scen["flow"][m] - base["flow"][m])
    ratio = [(scen["loan_out"][m] / scen["income"][m] * 100) if scen["income"][m] > 0 else None
             for m in range(1, h + 1)]
    max_ratio = max((x for x in ratio if x is not None), default=None)
    max_ratio_m = (ratio.index(max_ratio) + 1) if max_ratio is not None else None

    def delta_at(years):
        m = years * 12
        if m > h:
            return None
        return {"years": years, "ym": ym(m), "delta": _r2(scen["net"][m] - base["net"][m]),
                "delta_real": _r2(defl(scen["net"][m] - base["net"][m], m))}

    fire_delay = None
    if base["fire_m"] is not None and scen["fire_m"] is not None:
        fire_delay = scen["fire_m"] - base["fire_m"]
    by = int(start.get("birthyear") or 0)

    def age(m):
        if not by or m is None:
            return None
        return int(_ym_shift(today_ym, m)[:4]) - by

    kpis = {
        "net_end_base": _r2(base["net"][h]), "net_end_scen": _r2(scen["net"][h]),
        "delta_end": _r2(scen["net"][h] - base["net"][h]),
        "delta_end_real": _r2(defl(scen["net"][h] - base["net"][h], h)),
        "checkpoints": [x for x in (delta_at(1), delta_at(5), delta_at(10), delta_at(20))
                        if x is not None and x["years"] < horizon_years],
        "fin_min": _r2(scen["fin"][min_m]), "fin_min_ym": ym(min_m),
        "shortfall_base_ym": ym(first_neg(base)), "shortfall_scen_ym": ym(first_neg(scen)),
        "flow_now": _r2(base["flow"][1]),
        "flow_worst_delta": _r2(scen["flow"][worst_m] - base["flow"][worst_m]),
        "flow_worst_ym": ym(worst_m), "flow_worst_scen": _r2(scen["flow"][worst_m]),
        "debt_ratio_max_pct": _r1(max_ratio) if max_ratio is not None else None,
        "debt_ratio_max_ym": ym(max_ratio_m),
        "fire_base_ym": ym(base["fire_m"]), "fire_scen_ym": ym(scen["fire_m"]),
        "fire_base_age": age(base["fire_m"]), "fire_scen_age": age(scen["fire_m"]),
        "fire_delay_months": fire_delay,
    }

    evs = []
    for i, ev in enumerate(events):
        m0 = max(1, _ym_diff(today_ym, ev["start"]))
        row = {"index": i, "type": ev["type"], "label": ev["label"], "start": ev["start"],
               "warnings": []}
        mf = min(n, m0 + 1) if ev["type"] == "property" else m0   # 1er mois complet
        if m0 <= n:
            # effet de CET événement seul (les autres événements exclus)
            alone = _schedule([ev], today_ym, n)
            solo = _run(st, hyp, alone, mf) if ev["type"] == "property" else None
            if solo is not None:
                row["flow_change"] = _r2(solo["flow"][mf] - base["flow"][mf])
            else:
                idx = (1 + i_m) ** mf
                row["flow_change"] = _r2((alone["income"][mf] + alone["pension"][mf]
                                          - alone["expense"][mf]) * idx)
            row["one_off"] = _r2((alone["fin"][m0] + alone["prop"][m0]) * (1 + i_m) ** m0)
        nl = scen["new_loans"].get(i)
        if nl:
            nl = {**{k: v for k, v in nl.items() if k != "end_m"}, "end_ym": ym(nl["end_m"]),
                  "rate_pct": ev["rate_pct"], "years": int(ev["years"])}
            row["loan"] = nl
            inc = scen["income"][mf]
            row["debt_ratio_pct"] = _r1(scen["loan_out"][mf] / inc * 100) if inc > 0 else None
            if row["debt_ratio_pct"] is None or row["debt_ratio_pct"] > 35:
                row["warnings"].append("debt_ratio")
            if m0 <= 12 and nl["down_payment"] > start["cash"]:
                row["warnings"].append("down_payment_cash")
            if nl["down_payment"] > scen["fin"][m0 - 1]:
                row["warnings"].append("down_payment_fin")
        if m0 > h:
            row["warnings"].append("after_horizon")
        evs.append(row)

    rng = range(0, h + 1)
    series = {
        "labels": [_ym_shift(today_ym, m) for m in rng],
        "base": {k: [_r2(base[k][m]) for m in rng] for k in ("net", "fin", "prop", "debt")},
        "scen": {k: [_r2(scen[k][m]) for m in rng] for k in ("net", "fin", "prop", "debt")},
        "flow_base": [None] + [_r2(base["flow"][m]) for m in range(1, h + 1)],
        "flow_scen": [None] + [_r2(scen["flow"][m]) for m in range(1, h + 1)],
        "deflator": [round((1 + i_m) ** -m, 6) for m in rng],
    }
    return {
        "today_ym": today_ym, "horizon_years": horizon_years,
        "assumptions": {**hyp, "income_month": _r2(st["income_month"]),
                        "expenses_month": _r2(st["expenses_month"]),
                        "overridden": sorted(ov)},
        "kpis": kpis, "events": evs, "series": series,
        "_runs": {"base": base, "scen": scen},   # retiré par la route (goal_impact)
    }


# ------------------------------------------------------------------ objectifs

def goal_impact(progress: dict, sim: dict) -> dict | None:
    """Effet du scénario sur un objectif suivi (sortie de goals.goal_progress).

    Objectif FIRE : comparaison des dates d'indépendance du simulateur. Autres
    objectifs avec cible et date : valeur projetée par la page Objectifs à la
    date cible + écart (avec − sans scénario) de la mesure correspondante à
    cette date — patrimoine net (portée « tout », crédits déduits), brut
    (« tout » sans les crédits), immobilier (objectif limité à l'immobilier),
    patrimoine financier sinon. None si l'objectif ne s'y prête pas."""
    base, scen = sim["_runs"]["base"], sim["_runs"]["scen"]
    today_ym = sim["today_ym"]
    head = {"id": progress.get("id"), "name": progress.get("name"),
            "kind": progress.get("kind"), "target": progress.get("target"),
            "target_date": progress.get("target_date")}
    if progress.get("kind") == "fire":
        k = sim["kpis"]
        return {**head, "measure": "fire", "base_ym": k["fire_base_ym"],
                "scen_ym": k["fire_scen_ym"], "delay_months": k["fire_delay_months"]}
    target, td = progress.get("target"), progress.get("target_date")
    if not target or not td:
        return None
    m = _ym_diff(today_ym, td[:7])
    if m < 0:
        return None
    m = min(m, MAX_MONTHS)
    classes = set(progress.get("classes") or [])
    if progress.get("scope") == "accounts":
        classes = {a.get("cls") for a in progress.get("accounts") or []}
    if progress.get("scope") == "all":
        measure = "net" if progress.get("include_debts") else "gross"
    elif classes and classes <= {"immobilier"}:
        measure = "prop"
    elif "immobilier" in classes:
        measure = "gross"
    else:
        measure = "fin"

    def val(run):
        if measure == "gross":
            return run["fin"][m] + run["prop"][m]
        return run[measure][m]

    delta = val(scen) - val(base)
    vb = progress.get("scenarios") and next(
        (s.get("value_at_target") for s in progress["scenarios"] if s.get("key") == "base"), None)
    if progress.get("status") == "reached" and vb is None:
        vb = progress.get("current")
    vs = None if vb is None else vb + delta
    return {**head, "measure": measure, "delta": _r2(delta),
            "value_base": _r2(vb) if vb is not None else None,
            "value_scen": _r2(vs) if vs is not None else None,
            "ok_base": None if vb is None else vb >= target,
            "ok_scen": None if vs is None else vs >= target}
