"""Fiscalité prévisionnelle — moteur (2026.12.037, foyer et locations : 2026.12.046).

Estime l'impôt de l'année civile en cours (France / Luxembourg) sur ce qui
est déjà saisi dans Patrimony, et ce qu'il deviendrait d'ici au 31 décembre
avec les revenus déjà programmés :

- **revenus du capital** de l'année (opérations ``income`` datées de l'année,
  converties en EUR au taux du jour) selon la classe du compte :
  bourse → dividendes, épargne et crowdfunding → intérêts (plus les revenus
  importés des plateformes de crowdfunding ; pour La Première Brique, qui ne
  les isole pas, intérêts bruts déduits des retenues à la source PFNL/PS),
  immobilier → loyers ; plus les
  loyers encaissés du module Location (``loc_payments``, rattachés au bien
  loué) ;
- **plus-values réalisées** : chaque retrait (``withdrawal``) de l'année sur un
  compte bourse, crypto, PEA ou assurance vie est une cession partielle dont
  la part de gain suit la règle proportionnelle (retrait × (1 − coût / valeur
  juste avant), comme pour un rachat partiel d'assurance vie ou une cession
  d'actifs numériques). Le gain est taxé par le moteur fiscal existant
  (src/tax, « si liquidation aujourd'hui ») à la date du retrait, donc avec
  la bonne durée de détention ;
- **projection fin d'année** = réalisé + occurrences restantes des règles de
  revenus (Revenus récurrents) des comptes concernés + loyers des baux actifs
  pas encore encaissés. Les plus-values ne sont pas projetées (aucune vente
  future n'est supposée).

- **locations** : au régime réel (France) et au Luxembourg, les loyers sont
  imposés nets des charges du bien (dépenses saisies sur le bien ou imputées à
  sa fiche de coûts, règles de dépense à venir) et des intérêts d'emprunt des
  crédits liés (src/loans.year_interest), sur la période louée ;
- **salaires** : calculés seulement si le salaire imposable annuel du foyer est
  saisi (réglage ``tax_salary``) : barème, parts ou classe d'impôt. Les loyers
  du même pays s'ajoutent alors au salaire dans le barème, au lieu du taux
  marginal d'hypothèse. L'impôt « à ce jour » est la part écoulée de l'année.

Hors périmètre (affichés, jamais taxés en silence) : revenus des comptes
courants tant que le salaire imposable n'est pas saisi (le montant versé n'est
pas le montant imposable), revenus de crypto (staking), métaux et divers, revenus logés dans un PEA ou une assurance
vie (taxés seulement au retrait), comptes sans pays fiscal.

Les taux viennent des rulesets versionnés src/tax/rules_fr.py / rules_lu.py ;
quand l'année n'a pas encore de ruleset, le plus récent est utilisé et le
résultat le signale (``ruleset_fallback``).

Domaine PUR : la connexion est passée en paramètre, aucune écriture, aucun
appel réseau.
"""

from datetime import date

from src import fx, loans
from src.household import _members, _rule_months, _step, _ym
from src.tax import TaxInput
from src.tax import compute as tax_compute
from src.tax.rules import ruleset_or_latest as _ruleset
from src.tax.scale import household_tax, marginal_rate, net_salary

COUNTRIES = ("fr", "lu")

# codes stables (le front les traduit)
W_NO_TMI_FR = "FR_NO_TMI"
W_REEL_BETTER = "FR_REEL_BETTER"
W_DEFICIT = "FR_FONCIER_DEFICIT"
W_LU_LOSS = "LU_RENT_LOSS"
W_NO_COSTS = "RENT_NO_COSTS"
W_SALARY_NO_COUNTRY = "SALARY_NO_COUNTRY"
W_SALARY_OTHER_YEAR = "SALARY_OTHER_YEAR"
W_FAMILY = "HOUSEHOLD_FAMILY"
W_NO_VALUATION = "GAIN_NO_VALUATION"
W_RULESET_FALLBACK = "RULESET_FALLBACK"
W_FX_MISSING = "FX_MISSING"
A_LIVRET = "ASSUME_FR_LIVRET_EXEMPT"
A_RELIBI = "ASSUME_LU_RELIBI"
A_LU_DIV_50 = "ASSUME_LU_DIV_50"
A_PFU = "ASSUME_PFU"
A_2OP = "ASSUME_2OP"
A_MICRO_FONCIER = "ASSUME_MICRO_FONCIER"
A_PROPORTIONAL = "ASSUME_PROPORTIONAL_GAIN"
A_HOUSEHOLD = "ASSUME_HOUSEHOLD_SCALE"
A_RENT_COSTS = "ASSUME_RENT_COSTS"
A_LU_NO_AMORT = "ASSUME_LU_NO_AMORT"
A_NO_FUTURE_SALES = "ASSUME_NO_FUTURE_SALES"

GAIN_CLASSES = {"bourse", "crypto"}       # + tout compte PEA / AV
SHELTER_WRAPPERS = {"pea", "av"}


def _r2(x: float) -> float:
    return round(x + 0.0, 2) + 0.0


def _eur(conn, amount: float, ccy: str, d_iso: str, override=None) -> float | None:
    f = fx.lookup(conn, ccy or "EUR", d_iso, override)
    if f is None or not f.get("rate"):
        return None
    return amount / float(f["rate"])


def _empty_amounts() -> dict:
    return {"base": 0.0, "taxable": 0.0, "ir": 0.0, "ps": 0.0, "extra": 0.0, "total": 0.0}


def _amounts(base, taxable, ir, ps, extra=0.0) -> dict:
    return {"base": _r2(base), "taxable": _r2(taxable), "ir": _r2(ir), "ps": _r2(ps),
            "extra": _r2(extra), "total": _r2(ir + ps + extra)}


def _ln(id_: str, kind: str, amount: float, pct: float | None = None) -> dict:
    return {"id": id_, "kind": kind, "amount": _r2(amount), "pct": pct}


# ------------------------------------------------------------ calcul par nature
def _tax_dividends(country, amount, rules, ry, st, opt, couple_left):
    """Dividendes imposables de l'année. Retourne (amounts, lines, warns,
    assumps, tranche LU consommée)."""
    if amount <= 0:
        return _empty_amounts(), [], [], [], 0.0
    if country == "fr":
        if opt == "2op" and st["tmi_fr"] > 0:
            taxable = amount * (1 - rules["div_abattement_2op"])
            ir = taxable * st["tmi_fr"]
            ps = amount * rules["rcm_ps"]
            lines = [_ln("GROSS_INCOME", "gross", amount),
                     _ln(f"FR_DIV_ABAT40_{ry}", "allowance", -(amount - taxable), 40.0),
                     _ln("TAXABLE_INCOME", "taxable", taxable),
                     _ln(f"FR_DIV_BAREME_IR_{ry}", "ir", ir, _r2(st["tmi_fr"] * 100)),
                     _ln(f"FR_RCM_PS_{ry}", "ps", ps, _r2(rules["rcm_ps"] * 100))]
            return _amounts(amount, taxable, ir, ps), lines, [], [A_2OP], 0.0
        ir = amount * rules["rcm_pfu_ir"]
        ps = amount * rules["rcm_ps"]
        lines = [_ln("GROSS_INCOME", "gross", amount),
                 _ln(f"FR_RCM_PFU_IR_{ry}", "ir", ir, _r2(rules["rcm_pfu_ir"] * 100)),
                 _ln(f"FR_RCM_PS_{ry}", "ps", ps, _r2(rules["rcm_ps"] * 100))]
        return _amounts(amount, amount, ir, ps), lines, [], [A_PFU], 0.0
    # LU : exonération 50 %, puis tranche exonérée des revenus de capitaux
    half = amount * rules["div_exo_50"]
    rest = amount - half
    used = min(couple_left, rest)
    taxable = rest - used
    ir = taxable * st["tmi_lu"]
    fund = ir * rules["fonds_emploi_7pct"]
    cadep = taxable * rules["cadep_1p4"]
    lines = [_ln("GROSS_INCOME", "gross", amount),
             _ln(f"LU_DIV_EXO50_{ry}", "allowance", -half, 50.0)]
    if used:
        lines.append(_ln(f"LU_RCM_TRANCHE_EXO_{ry}", "allowance", -used))
    lines += [_ln("TAXABLE_INCOME", "taxable", taxable),
              _ln(f"LU_DIV_IR_{ry}", "ir", ir, _r2(st["tmi_lu"] * 100))]
    if fund:
        lines.append(_ln(f"LU_FONDS_EMPLOI_{ry}", "extra", fund, _r2(rules["fonds_emploi_7pct"] * 100)))
    if cadep:
        lines.append(_ln(f"LU_CADEP_{ry}", "ps", cadep, _r2(rules["cadep_1p4"] * 100)))
    return (_amounts(amount, taxable, ir, cadep, fund), lines, [],
            [A_LU_DIV_50, "ASSUME_TMI_LU"], used)


def _tax_interest(country, amount, rules, ry, st, opt):
    if amount <= 0:
        return _empty_amounts(), [], [], []
    if country == "fr":
        if opt == "2op" and st["tmi_fr"] > 0:
            ir = amount * st["tmi_fr"]
            ps = amount * rules["rcm_ps"]
            lines = [_ln("GROSS_INCOME", "gross", amount),
                     _ln(f"FR_INT_BAREME_IR_{ry}", "ir", ir, _r2(st["tmi_fr"] * 100)),
                     _ln(f"FR_RCM_PS_{ry}", "ps", ps, _r2(rules["rcm_ps"] * 100))]
            return _amounts(amount, amount, ir, ps), lines, [], [A_2OP]
        ir = amount * rules["rcm_pfu_ir"]
        ps = amount * rules["rcm_ps"]
        lines = [_ln("GROSS_INCOME", "gross", amount),
                 _ln(f"FR_RCM_PFU_IR_{ry}", "ir", ir, _r2(rules["rcm_pfu_ir"] * 100)),
                 _ln(f"FR_RCM_PS_{ry}", "ps", ps, _r2(rules["rcm_ps"] * 100))]
        return _amounts(amount, amount, ir, ps), lines, [], [A_PFU]
    ir = amount * rules["relibi"]
    lines = [_ln("GROSS_INCOME", "gross", amount),
             _ln(f"LU_RELIBI_{ry}", "ir", ir, _r2(rules["relibi"] * 100))]
    return _amounts(amount, amount, ir, 0.0), lines, [], [A_RELIBI]


def _tax_rent(country, amt, rules, ry, st, regime, house=None):
    """Impôt sur les loyers. ``amt`` = {gross, charges, interest} ; ``regime`` =
    micro | reel (FR) ; ``house(x)`` = (impôt, contribution) ajoutés au salaire
    du foyer par x € de revenu, None si le salaire n'est pas connu."""
    gross = amt["gross"]
    if gross <= 0:
        return _empty_amounts(), [], [], []
    fr = country == "fr"
    lines, warns, assumps = [_ln("GROSS_INCOME", "gross", gross)], [], []
    if fr and house is None and st["tmi_fr"] <= 0:
        return _empty_amounts(), lines, [W_NO_TMI_FR], []
    if fr and regime == "micro":
        ab = gross * rules["micro_foncier_abattement"]
        lines.append(_ln(f"FR_MICRO_FONCIER_{ry}", "allowance", -ab,
                         _r2(rules["micro_foncier_abattement"] * 100)))
        taxable = gross - ab
        assumps.append(A_MICRO_FONCIER)
    else:
        charges, interest = amt["charges"], amt["interest"]
        if charges:
            lines.append(_ln("RENT_CHARGES", "charges", -charges))
        if interest:
            lines.append(_ln("RENT_INTEREST", "interest", -interest))
        if not charges and not interest:
            warns.append(W_NO_COSTS)
        net = gross - charges - interest
        taxable = max(0.0, net)
        if net < 0:
            warns.append(W_DEFICIT if fr else W_LU_LOSS)
        assumps.append(A_RENT_COSTS)
        if not fr:
            assumps.append(A_LU_NO_AMORT)
    lines.append(_ln("TAXABLE_INCOME", "taxable", taxable))
    if house is not None:
        ir, fund = house(taxable)
        pct = None
        assumps.append(A_HOUSEHOLD)
    else:
        tmi = st["tmi_fr" if fr else "tmi_lu"]
        ir, pct = taxable * tmi, _r2(tmi * 100)
        fund = 0.0 if fr else ir * rules["fonds_emploi_7pct"]
        assumps.append("ASSUME_TMI_FR" if fr else "ASSUME_TMI_LU")
    lines.append(_ln(f"FR_FONCIER_IR_{ry}" if fr else f"LU_LOYERS_IR_{ry}", "ir", ir, pct))
    if fund:
        lines.append(_ln(f"LU_FONDS_EMPLOI_{ry}", "extra", fund))
    rate = rules["foncier_ps" if fr else "cadep_1p4"]
    ps = taxable * rate
    lines.append(_ln(f"FR_FONCIER_PS_{ry}" if fr else f"LU_CADEP_{ry}", "ps", ps, _r2(rate * 100)))
    return _amounts(gross, taxable, ir, ps, fund), lines, warns, assumps


# ------------------------------------------------------------ charges des locations
def _rent_window(leases: list, year: int) -> tuple[str, str]:
    """Mois loués de l'année : du premier bail à la fin du dernier (vacance
    entre deux baux comprise) ; toute l'année si le bien n'a pas de bail."""
    lo, hi = f"{year}-01", f"{year}-12"
    if not leases:
        return lo, hi
    start = min((c["start_date"] or lo)[:7] for c in leases)
    end = max((c["end_date"] or f"{year}-12")[:7] for c in leases)
    return max(lo, start), min(hi, end)


def _property_costs(conn, acc, leases: list, year: int, today: date, upto: str,
                    projecting: bool, fx_missing: list) -> dict:
    """Charges et intérêts déductibles d'un bien loué, en EUR :
    {charges: {ytd, future}, interest: {ytd, future}}. Une dépense égale à la
    mensualité d'un crédit du bien est un remboursement de prêt, pas une charge."""
    fr = (acc["_country"] == "fr")
    lo, hi = _rent_window(leases, year)
    out = {k: {"ytd": 0.0, "future": 0.0} for k in ("charges", "interest")}
    credits = conn.execute(
        "SELECT * FROM loans WHERE active=1 AND owner=? AND (account_id=? OR id IN"
        " (SELECT loan_id FROM tco_items WHERE account_id=? AND kind='immo' AND active=1))",
        (acc["owner"], acc["id"], acc["id"])).fetchall()
    dues = []
    for ln in credits:
        pay, ins = float(ln["monthly_payment"] or 0), float(ln["insurance_monthly"] or 0)
        dues += [pay, pay + ins] if pay else []
        for ym, (it, insurance) in loans.year_interest(ln, year, today).items():
            if not lo <= ym <= hi:
                continue
            # l'assurance emprunteur n'est déductible des loyers qu'en France
            v = _eur(conn, it + (insurance if fr else 0.0), ln["currency"],
                     min(f"{ym}-28", today.isoformat()))
            if v is None:
                fx_missing.append(ln["name"])
                break
            future = projecting and ym > _ym(today.year, today.month)
            out["interest"]["future" if future else "ytd"] += v

    def is_due(amount):
        return any(abs(amount - x) <= 1.0 for x in dues)

    for t in conn.execute(
            "SELECT DISTINCT t.id, substr(t.op_date,1,10) d, t.amount, a.currency, a.fx_override, a.name"
            " FROM transactions t JOIN accounts a ON a.id=t.account_id"
            " LEFT JOIN tco_imputations i ON i.transaction_id=t.id"
            " LEFT JOIN tco_items k ON k.id=i.item_id AND k.kind='immo'"
            " WHERE t.kind='expense' AND a.owner=? AND substr(t.op_date,1,10) BETWEEN ? AND ?"
            # une dépense imputée suit sa fiche ; sinon, le compte qui la porte
            " AND (k.account_id=? OR (i.item_id IS NULL AND t.account_id=?))",
            (acc["owner"], f"{lo}-01", min(f"{hi}-31", upto), acc["id"], acc["id"])):
        amount = float(t["amount"] or 0)
        if is_due(amount):
            continue
        v = _eur(conn, amount, t["currency"], t["d"], t["fx_override"])
        if v is None:
            fx_missing.append(t["name"])
            continue
        out["charges"]["ytd"] += v
    if projecting:
        for r in conn.execute("SELECT * FROM income_rules WHERE account_id=? AND active=1"
                              " AND kind='expense'", (acc["id"],)):
            amount = float(r["amount"] or 0)
            n = len(_rule_months(r["next_date"], _step(r["freq"], r["months_int"]),
                                 max(lo, _ym(today.year, today.month)), hi, after=today))
            if not n or is_due(amount):
                continue
            v = _eur(conn, amount * n, acc["currency"], today.isoformat(), acc["fx_override"])
            if v is not None:
                out["charges"]["future"] += v
    return out


# ------------------------------------------------------------ plus-values
def _gain_events(conn, acc, y0: str, today_iso: str) -> tuple[list, bool]:
    """Retraits de l'année d'un compte → [{date, amount, cost_part, gain}]
    (devise native). Coût courant = coût de revient (cost_basis tant qu'aucun
    versement n'est saisi) + versements et revenus − coût déjà sorti."""
    txs = conn.execute(
        "SELECT substr(op_date,1,10) d, kind, amount FROM transactions WHERE account_id=?"
        " AND substr(op_date,1,10) <= ? ORDER BY op_date, id", (acc["id"], today_iso)).fetchall()
    if not any(t["kind"] == "withdrawal" and t["d"] >= y0 for t in txs):
        return [], False
    vals = conn.execute(
        "SELECT substr(val_date,1,10) d, value FROM valuations WHERE account_id=?"
        " ORDER BY val_date, id", (acc["id"],)).fetchall()
    has_in = any(t["kind"] in ("deposit", "income") for t in txs)
    cost = 0.0 if has_in else float(acc["cost_basis"] or 0.0)
    out, missing = [], False
    for t in txs:
        amt = float(t["amount"] or 0.0)
        if t["kind"] in ("deposit", "income"):
            cost += amt
            continue
        if t["kind"] != "withdrawal" or amt <= 0:
            continue
        before = [v for v in vals if v["d"] < t["d"]]
        same = [v for v in vals if v["d"] == t["d"]]
        if before:
            value = float(before[-1]["value"])
        elif same:
            value = float(same[-1]["value"]) + amt
        else:
            value = None
        if not value or value <= 0:
            if t["d"] >= y0:
                missing = True
            continue
        ratio = max(0.0, cost) / value
        cost_part = min(amt, amt * ratio) if ratio <= 1 else amt * ratio
        cost = max(0.0, cost - cost_part)
        if t["d"] >= y0:
            out.append({"date": t["d"], "amount": amt, "cost_part": cost_part,
                        "gain": amt - cost_part})
    return out, missing


def _gain_regime(acc) -> str | None:
    w = (acc["wrapper"] or "").strip().lower()
    if w in SHELTER_WRAPPERS:
        return w
    if acc["asset_class"] == "bourse":
        return "cto"
    if acc["asset_class"] == "crypto":
        return "crypto"
    return None


# ------------------------------------------------------------ point d'entrée
def forecast(conn, owners: list[str], settings: dict, today: date | None = None,
             year: int | None = None, default_country: str = "", opt: str = "") -> dict:
    """Estimation de l'impôt de l'année ``year`` (défaut : année de ``today``).

    ``default_country`` (fr|lu|'') s'applique aux comptes sans pays fiscal ;
    ``opt='2op'`` simule l'option globale pour le barème (FR)."""
    today = today or date.today()
    year = year or today.year
    y0, y1 = f"{year}-01-01", f"{year}-12-31"
    upto = min(today, date(year, 12, 31)).isoformat()
    projecting = year == today.year
    st = {"tmi_fr": float(settings.get("tax_tmi_fr") or 0) / 100.0,
          "tmi_lu": float(settings.get("tax_tmi_lu") or 0) / 100.0,
          "married": bool(settings.get("tax_married")),
          "av_150k": bool(settings.get("tax_av_150k", 1))}
    salary = float(settings.get("tax_salary") or 0)
    parts = float(settings.get("tax_parts") or 0)
    klass = {1: "1", 2: "2", 3: "1a"}.get(int(settings.get("tax_lu_class") or 0),
                                          "2" if st["married"] else "1")
    rules, ryear, fallback = {}, {}, False
    for c in COUNTRIES:
        rules[c], ryear[c], fb = _ruleset(c, year)
        fallback = fallback or fb

    ph = ",".join("?" * len(owners))
    accs = {a["id"]: a for a in conn.execute(
        f"SELECT * FROM accounts WHERE owner IN ({ph})", owners)}
    fx_missing: list[str] = []
    no_country: dict[int, float] = {}

    def country_of(a) -> str:
        c = (a["tax_country"] or "").strip().lower()
        return c if c in COUNTRIES else default_country

    # buckets : (nature, pays) → {ytd, future, items{aid: {ytd, future}}}
    buckets: dict = {}
    sheltered: dict[int, dict] = {}
    activity_by_country: dict[str, float] = {}
    ignored = {"activity": 0.0, "crypto": 0.0, "other": 0.0, "no_country": 0.0}

    def add(nature, a, amount, future=False):
        c = country_of(a)
        if not c:
            if not future:      # seul le réalisé est listé
                no_country[a["id"]] = no_country.get(a["id"], 0.0) + amount
                ignored["no_country"] += amount
            return
        b = buckets.setdefault((nature, c), {"ytd": 0.0, "future": 0.0, "items": {}})
        it = b["items"].setdefault(a["id"], {"ytd": 0.0, "future": 0.0})
        key = "future" if future else "ytd"
        b[key] += amount
        it[key] += amount

    def classify_income(a) -> str | None:
        """Nature fiscale d'un revenu du compte, ou None (ignoré / abrité)."""
        cls = a["asset_class"]
        w = (a["wrapper"] or "").strip().lower()
        if w in SHELTER_WRAPPERS and cls != "immobilier":
            return "sheltered"
        if cls == "bourse":
            return "dividends"
        if cls == "epargne":
            return "livret" if country_of(a) == "fr" else "interest"
        if cls == "crowdfunding":
            return "interest"
        if cls == "immobilier":
            return "rent"
        if cls == "comptes":
            return "activity"
        if cls == "crypto":
            return "crypto"
        return "other"

    def route(a, amount, future=False):
        nat = classify_income(a)
        if nat == "sheltered":
            s = sheltered.setdefault(a["id"], {"ytd": 0.0, "future": 0.0})
            s["future" if future else "ytd"] += amount
        elif nat in ("activity", "crypto", "other"):
            if nat == "activity" and country_of(a):
                activity_by_country[country_of(a)] = (
                    activity_by_country.get(country_of(a), 0.0) + amount)
            if not future:
                ignored[nat] += amount
        else:
            add(nat, a, amount, future)

    # 1) revenus saisis de l'année (hors miroirs de loyers : comptés via loc)
    for t in conn.execute(
            "SELECT t.account_id, substr(t.op_date,1,10) d, t.amount, t.source_id"
            f" FROM transactions t JOIN accounts a ON a.id=t.account_id WHERE a.owner IN ({ph})"
            " AND t.kind='income' AND substr(t.op_date,1,10) BETWEEN ? AND ?",
            [*owners, y0, upto]):
        if (t["source_id"] or "").startswith("loc:enc:"):
            continue
        a = accs.get(t["account_id"])
        if a is None:
            continue
        v = _eur(conn, float(t["amount"] or 0), a["currency"], t["d"], a["fx_override"])
        if v is None:
            fx_missing.append(a["name"])
            continue
        route(a, v)

    # 2) loyers encaissés (module Location), rattachés au bien loué
    leases = conn.execute(
        "SELECT c.*, a.id AS prop_id FROM loc_contracts c JOIN accounts a ON a.id=c.account_id"
        f" WHERE c.owner IN ({ph})", owners).fetchall()
    paid_months: dict[int, set] = {}
    for p in conn.execute(
            f"SELECT contract_id, op_date, amount, month FROM loc_payments WHERE owner IN ({ph})",
            owners):
        paid_months.setdefault(p["contract_id"], set()).add(p["month"])
        if not (y0 <= (p["op_date"] or "")[:10] <= upto):
            continue
        c = next((x for x in leases if x["id"] == p["contract_id"]), None)
        if c is None or c["prop_id"] not in accs:
            continue
        add("rent", accs[c["prop_id"]], float(p["amount"] or 0))

    # 3) projection : règles de revenus + baux actifs, d'aujourd'hui à fin d'année
    if projecting:
        cur_ym, last_ym = _ym(today.year, today.month), f"{year}-12"
        for r in conn.execute(
                "SELECT r.*, a.id AS aid FROM income_rules r JOIN accounts a ON a.id=r.account_id"
                f" WHERE a.owner IN ({ph}) AND r.active=1 AND COALESCE(r.kind,'income')='income'",
                owners):
            a = accs[r["aid"]]
            n = len(_rule_months(r["next_date"], _step(r["freq"], r["months_int"]),
                                 cur_ym, last_ym, after=today))
            if not n:
                continue
            v = _eur(conn, float(r["amount"] or 0) * n, a["currency"], today.isoformat(),
                     a["fx_override"])
            if v is not None:
                route(a, v, future=True)
        for c in leases:
            if not c["active"] or c["prop_id"] not in accs:
                continue
            m = cur_ym
            while m <= last_ym:
                ok = (c["start_date"] or "")[:7] <= m and (not c["end_date"] or c["end_date"][:7] >= m)
                if ok and m not in paid_months.get(c["id"], set()):
                    add("rent", accs[c["prop_id"]], float(c["rent_monthly"] or 0), future=True)
                y, mm = int(m[:4]), int(m[5:7]) + 1
                m = _ym(y + (mm - 1) // 12, (mm - 1) % 12 + 1)

    # 4) crowdfunding : revenus importés des plateformes
    for r in conn.execute(
            "SELECT o.op_date, o.amount, p.account_id FROM cf_operations o"
            " JOIN cf_platforms p ON p.owner=o.owner AND p.platform=o.platform"
            f" WHERE o.owner IN ({ph}) AND o.status IN ('Validée','Réussi') AND o.amount > 0"
            " AND o.type LIKE '%Revenus%' AND o.type NOT LIKE '%revente%'"
            " AND substr(o.op_date,1,10) BETWEEN ? AND ?", [*owners, y0, upto]):
        a = accs.get(r["account_id"])
        if a is not None:
            add("interest", a, float(r["amount"] or 0))

    # 4b) La Première Brique : les intérêts sont fondus dans les opérations
    # « Remboursement mensualité » (capital + intérêts), sans ligne « Revenus ».
    # La plateforme retient à la source le PFNL (« Prélèvement IR », 12,8 %) et
    # les PS (« CSG/CRDS ») sur les seuls intérêts : intérêts bruts du jour =
    # PFNL / taux PFNL, ou à défaut (dispense de PFNL) CSG-CRDS / taux PS.
    lpb_days: dict[tuple, dict] = {}
    for r in conn.execute(
            "SELECT o.op_date, o.type, o.amount, p.account_id FROM cf_operations o"
            " JOIN cf_platforms p ON p.owner=o.owner AND p.platform=o.platform"
            f" WHERE o.owner IN ({ph}) AND o.platform='lapremierebrique'"
            " AND o.status IN ('Validée','Réussi') AND o.amount < 0"
            " AND (o.type LIKE 'Prélèvement IR%' OR o.type LIKE 'CSG%')"
            " AND substr(o.op_date,1,10) BETWEEN ? AND ?", [*owners, y0, upto]):
        d = lpb_days.setdefault((r["account_id"], (r["op_date"] or "")[:10]), {"ir": 0.0, "ps": 0.0})
        d["ir" if r["type"].startswith("Prélèvement IR") else "ps"] += -float(r["amount"] or 0)
    for (aid, _d), w in sorted(lpb_days.items(), key=lambda kv: (kv[0][0] or 0, kv[0][1])):
        a = accs.get(aid)
        if a is None:
            continue
        if w["ir"] > 0 and rules["fr"]["rcm_pfu_ir"]:
            gross = w["ir"] / rules["fr"]["rcm_pfu_ir"]
        elif w["ps"] > 0 and rules["fr"]["rcm_ps"]:
            gross = w["ps"] / rules["fr"]["rcm_ps"]
        else:
            continue
        add("interest", a, round(gross, 2))

    # 5) plus-values réalisées (retraits de l'année)
    gains_rows, gain_groups, warn_global = [], {}, []
    for a in accs.values():
        reg = _gain_regime(a)
        if reg is None:
            continue
        evs, missing = _gain_events(conn, a, y0, upto)
        if missing:
            warn_global.append(W_NO_VALUATION)
        if not evs:
            continue
        c = country_of(a)
        for e in evs:
            amt = _eur(conn, e["amount"], a["currency"], e["date"], a["fx_override"])
            cp = _eur(conn, e["cost_part"], a["currency"], e["date"], a["fx_override"])
            if amt is None or cp is None:
                fx_missing.append(a["name"])
                continue
            row = {"account_id": a["id"], "name": a["name"], "owner": a["owner"],
                   "asset_class": a["asset_class"], "wrapper": reg, "country": c or "",
                   "date": e["date"], "amount": _r2(amt), "cost": _r2(cp), "gain": _r2(amt - cp)}
            gains_rows.append(row)
            if not c:
                no_country[a["id"]] = no_country.get(a["id"], 0.0) + amt - cp
                continue
            gain_groups.setdefault((reg, c, a["id"]), []).append((row, a))

    sections = []
    tot = {"ytd": _empty_amounts(), "projected": _empty_amounts()}
    by_country = {c: {"ytd": _empty_amounts(), "projected": _empty_amounts()} for c in COUNTRIES}

    def accumulate(c, key, am):
        for k in ("base", "taxable", "ir", "ps", "extra", "total"):
            tot[key][k] = _r2(tot[key][k] + am[k])
            by_country[c][key][k] = _r2(by_country[c][key][k] + am[k])

    def items_of(b):
        return [{"account_id": aid, "name": accs[aid]["name"], "owner": accs[aid]["owner"],
                 "asset_class": accs[aid]["asset_class"], "ytd": _r2(v["ytd"]),
                 "future": _r2(v["future"])} for aid, v in b["items"].items()]

    # salaires du foyer : seulement si le montant imposable annuel est saisi
    salary_info, house_fn, scale_used = None, {}, set()
    if salary > 0:
        code = int(settings.get("tax_salary_country") or 0)
        sc = {1: "fr", 2: "lu"}.get(code) or (
            max(sorted(activity_by_country), key=activity_by_country.get)
            if activity_by_country else default_country)
        if not sc:
            warn_global.append(W_SALARY_NO_COUNTRY)
        else:
            r, ry = rules[sc], ryear[sc]
            hh = {"rules": r, "married": st["married"], "parts": parts, "klass": klass}
            net, ded = net_salary(sc, salary, r)
            ir, fund = household_tax(sc, net, **hh)
            st["tmi_" + sc] = marginal_rate(sc, net, **hh)

            def house(x, sc=sc, net=net, ir=ir, fund=fund, hh=hh):
                a, b = household_tax(sc, net + x, **hh)
                return a - ir, b - fund

            house_fn[sc] = house
            scale_used.add(sc)
            days = (date(year, 12, 31) - date(year, 1, 1)).days + 1
            share = today.timetuple().tm_yday / days if projecting else 1.0
            am_y = _amounts(salary * share, net * share, ir * share, 0.0, fund * share)
            am_p = _amounts(salary, net, ir, 0.0, fund)
            lines = [_ln("GROSS_INCOME", "gross", salary),
                     _ln(f"{sc.upper()}_SALARY_ALLOWANCE_{ry}", "allowance", -ded),
                     _ln("TAXABLE_INCOME", "taxable", net),
                     _ln(f"{sc.upper()}_SCALE_{ry}", "ir", ir)]
            if fund:
                lines.append(_ln(f"LU_FONDS_EMPLOI_{ry}", "extra", fund))
            accumulate(sc, "ytd", am_y)
            accumulate(sc, "projected", am_p)
            sections.append({
                "key": "salary", "country": sc, "ruleset": r["version"],
                "ytd": am_y, "projected": am_p, "lines": lines,
                "warnings": [] if projecting else [W_SALARY_OTHER_YEAR],
                "assumptions": ["ASSUME_FR_SALARY" if sc == "fr" else "ASSUME_LU_SALARY"],
                "items": []})
            withheld = float(settings.get("tax_salary_withheld") or 0)
            salary_info = {
                "country": sc, "amount": _r2(salary), "tax": am_p["total"],
                "withheld": _r2(withheld), "balance": _r2(am_p["total"] - withheld),
                "marginal": _r2(st["tmi_" + sc] * 100),
                "parts": max(parts, 2.0 if st["married"] else 1.0) if sc == "fr" else None,
                "lu_class": klass if sc == "lu" else None}
            ignored["activity"] = 0.0
            if len(owners) > 1 and not st["married"]:
                warn_global.append(W_FAMILY)

    # loyers : charges et intérêts des biens qui ont des loyers dans l'année
    rent_amounts: dict[str, dict] = {}
    rent_regime: dict[str, str] = {}
    for c in COUNTRIES:
        b = buckets.get(("rent", c))
        if not b:
            continue
        cost = {k: {"ytd": 0.0, "future": 0.0} for k in ("charges", "interest")}
        for aid, it in b["items"].items():
            pc = _property_costs(conn, {**dict(accs[aid]), "_country": c},
                                 [x for x in leases if x["prop_id"] == aid],
                                 year, today, upto, projecting, fx_missing)
            it["charges"] = pc["charges"]["ytd"] + pc["charges"]["future"]
            it["interest"] = pc["interest"]["ytd"] + pc["interest"]["future"]
            for k in cost:
                for w in ("ytd", "future"):
                    cost[k][w] += pc[k][w]
        rent_amounts[c] = {
            "ytd": {"gross": b["ytd"], **{k: v["ytd"] for k, v in cost.items()}},
            "projected": {"gross": b["ytd"] + b["future"],
                          **{k: v["ytd"] + v["future"] for k, v in cost.items()}}}
        micro = (c == "fr" and not settings.get("tax_rent_real")
                 and rent_amounts[c]["projected"]["gross"] <= rules[c]["micro_foncier_seuil"])
        rent_regime[c] = "micro" if micro else "reel"

    # revenus : dividendes d'abord (tranche LU partagée avec rien d'autre :
    # les intérêts LU sont supposés soumis à la RELIBI libératoire)
    for c in COUNTRIES:
        r, ry = rules[c], ryear[c]
        tranche = (r.get("rcm_tranche_exoneree_couple") if st["married"]
                   else r.get("rcm_tranche_exoneree")) or 0.0
        for nature in ("dividends", "interest", "rent", "livret"):
            b = buckets.get((nature, c))
            if not b:
                continue
            res = {}
            for key, amount in (("ytd", b["ytd"]), ("projected", b["ytd"] + b["future"])):
                if nature == "dividends":
                    am, lines, w, asm, _ = _tax_dividends(c, amount, r, ry, st, opt, tranche)
                elif nature == "interest":
                    am, lines, w, asm = _tax_interest(c, amount, r, ry, st, opt)
                elif nature == "rent":
                    am, lines, w, asm = _tax_rent(c, rent_amounts[c][key], r, ry, st,
                                                  rent_regime[c], house_fn.get(c))
                else:   # livrets réglementés FR : exonérés
                    am = _amounts(amount, 0, 0, 0)
                    lines = [_ln("GROSS_INCOME", "gross", amount), _ln("FR_LIVRET_EXO", "exempt", 0.0)]
                    w, asm = [], [A_LIVRET]
                res[key] = (am, lines, w, asm)
                accumulate(c, key, am)
            sec = {
                "key": nature, "country": c, "ruleset": r["version"],
                "ytd": res["ytd"][0], "projected": res["projected"][0],
                "lines": res["projected"][1], "warnings": res["projected"][2],
                "assumptions": res["projected"][3], "items": items_of(b)}
            if nature == "rent":
                pr = rent_amounts[c]["projected"]
                net = pr["gross"] - pr["charges"] - pr["interest"]
                sec["rent"] = {"regime": rent_regime[c], "gross": _r2(pr["gross"]),
                               "charges": _r2(pr["charges"]), "interest": _r2(pr["interest"]),
                               "net": _r2(net), "other_regime_total": None}
                for x in sec["items"]:
                    x["charges"] = _r2(b["items"][x["account_id"]]["charges"])
                    x["interest"] = _r2(b["items"][x["account_id"]]["interest"])
                if c == "fr" and rent_regime[c] == "reel" and net < 0:
                    # intérêts d'abord imputés sur les loyers : seul le reste des
                    # charges peut réduire le revenu global, dans la limite
                    over = max(0.0, pr["charges"] - max(0.0, pr["gross"] - pr["interest"]))
                    sec["rent"]["deficit_global"] = _r2(min(over, r["foncier_deficit_global"]))
                if (c == "fr" and W_NO_TMI_FR not in sec["warnings"]
                        and pr["gross"] <= r["micro_foncier_seuil"]):
                    other = "reel" if rent_regime[c] == "micro" else "micro"
                    alt = _tax_rent(c, pr, r, ry, st, other, house_fn.get(c))[0]
                    sec["rent"]["other_regime_total"] = alt["total"]
                    if other == "reel" and alt["total"] < sec["projected"]["total"]:
                        sec["warnings"].append(W_REEL_BETTER)
            sections.append(sec)

    # plus-values : CTO et crypto FR agrégés (compensation des pertes de
    # l'année), le reste compte par compte (durée de détention propre)
    agg: dict = {}
    for (reg, c, aid), lst in gain_groups.items():
        if c == "fr" and reg in ("cto", "crypto"):
            g = agg.setdefault((reg, c), {"amount": 0.0, "cost": 0.0, "items": []})
            for row, _a in lst:
                g["amount"] += row["amount"]
                g["cost"] += row["cost"]
                g["items"].append(row)
            continue
        a = lst[0][1]
        amount = sum(x["amount"] for x, _ in lst)
        cost = sum(x["cost"] for x, _ in lst)
        agg[(reg, c, aid)] = {"amount": amount, "cost": cost, "items": [x for x, _ in lst],
                              "open_date": a["open_date"] or "", "asset_class": a["asset_class"],
                              "asof": max(x["date"] for x, _ in lst)}
    av8_gain = 0.0
    for key, g in agg.items():
        reg, c = key[0], key[1]
        r, ry = rules[c], ryear[c]
        cls = g.get("asset_class") or ("crypto" if reg == "crypto" else "bourse")
        wrapper = reg if reg in ("pea", "av", "cto") else ""
        asof = date.fromisoformat(g.get("asof") or upto)
        tin = TaxInput(country=c, asset_class=cls, wrapper=wrapper,
                       open_date=g.get("open_date", ""), acquisition_cost=_r2(g["cost"]),
                       current_value=_r2(g["amount"]), year=ry,
                       progressive=("3cn" if reg == "crypto" else "2op") if opt == "2op" and st["tmi_fr"] > 0 and c == "fr" else "",
                       tmi_fr=st["tmi_fr"], tmi_lu=st["tmi_lu"], married=st["married"],
                       av_primes_under_150k=st["av_150k"],
                       substantial_holding=bool(settings.get("tax_substantial")), asof=asof)
        res = tax_compute(tin)
        warns, assumps = list(res.warnings), list(res.assumptions) + [A_PROPORTIONAL]
        ir, ps, extra = res.income_tax, res.social_contributions, res.extra_tax
        lines = [{"id": l.id, "kind": l.kind, "amount": l.amount, "pct": l.pct} for l in res.lines]
        exempt_305 = (reg == "crypto" and c == "fr"
                      and g["amount"] <= r.get("crypto_seuil_cession_305", 0))
        if exempt_305:
            ir = ps = extra = 0.0
            lines.append(_ln(f"FR_CRYPTO_SEUIL_305_{ry}", "exempt", 0.0))
        if (reg == "av" and c == "fr" and opt != "2op" and res.regime == "av"
                and any(l.id.startswith(("FR_AV_IR_7P5", "FR_AV_IR_12P8")) for l in res.lines)):
            av8_gain += max(0.0, res.taxable_gain or 0.0) * (
                r["av_ir_apres8_7p5"] if st["av_150k"] else r["av_ir_apres8_12p8"])
        taxable = res.taxable_gain if res.taxable_gain is not None else 0.0
        am = _amounts(res.gross_gain, 0.0 if exempt_305 else taxable, ir, ps, extra)
        accumulate(c, "ytd", am)
        accumulate(c, "projected", am)
        sections.append({
            "key": "gains_" + reg, "country": c, "ruleset": r["version"], "regime": res.regime,
            "ytd": am, "projected": am, "lines": lines, "warnings": warns,
            "assumptions": assumps, "items": g["items"]})
    # assurance vie FR ≥ 8 ans : abattement annuel 4 600 / 9 200 € (tous contrats)
    if av8_gain > 0:
        r, ry = rules["fr"], ryear["fr"]
        rate = r["av_ir_apres8_7p5"] if st["av_150k"] else r["av_ir_apres8_12p8"]
        allow = r["av_abattement_couple"] if st["married"] else r["av_abattement_celib"]
        cut = _r2(min(allow, av8_gain / rate) * rate)
        if cut:
            am = _amounts(0, 0, -cut, 0)
            accumulate("fr", "ytd", am)
            accumulate("fr", "projected", am)
            sections.append({"key": "av_allowance", "country": "fr", "ruleset": r["version"],
                             "ytd": am, "projected": am,
                             "lines": [_ln(f"FR_AV_ABATT_ANNUEL_{ry}", "allowance", -cut)],
                             "warnings": [], "assumptions": [], "items": []})

    order = {"salary": -1, "dividends": 0, "interest": 1, "rent": 2, "livret": 3}
    sections.sort(key=lambda s: (s["country"], order.get(s["key"], 4 if s["key"] != "av_allowance" else 5)))

    warnings = sorted(set(warn_global))
    if fallback:
        warnings.append(W_RULESET_FALLBACK)
    if fx_missing:
        warnings.append(W_FX_MISSING)
    assumptions = [A_NO_FUTURE_SALES] if projecting else []
    used = sorted({s["country"] for s in sections})
    for c in used:
        if rules[c].get("notice"):
            warnings.append(rules[c]["notice"])
        if c in scale_used and rules[c].get("scale_notice"):
            warnings.append(rules[c]["scale_notice"])
    return {
        "year": year, "today": today.isoformat(), "projecting": projecting,
        "ruleset": {c: rules[c]["version"] for c in COUNTRIES},
        "ruleset_fallback": fallback, "option": opt or "pfu",
        "default_country": default_country,
        "settings": {"tmi_fr": _r2(st["tmi_fr"] * 100), "tmi_lu": _r2(st["tmi_lu"] * 100),
                     "married": st["married"], "av_150k": st["av_150k"]},
        "salary": salary_info,
        "countries": used,
        "totals": tot, "by_country": by_country,
        "sections": sections,
        "gains": sorted(gains_rows, key=lambda x: x["date"]),
        "sheltered": [{"account_id": aid, "name": accs[aid]["name"], "owner": accs[aid]["owner"],
                       "wrapper": (accs[aid]["wrapper"] or "").lower(),
                       "ytd": _r2(v["ytd"]), "future": _r2(v["future"])}
                      for aid, v in sheltered.items()],
        "ignored": {k: _r2(v) for k, v in ignored.items()},
        "no_country": [{"account_id": aid, "name": accs[aid]["name"], "amount": _r2(v)}
                       for aid, v in no_country.items()],
        "warnings": warnings, "assumptions": assumptions,
        "fx_missing": sorted(set(fx_missing)),
        "members": _members(conn, owners),
    }


def guess_default_country(conn, owners: list[str]) -> str:
    """Pays fiscal le plus fréquent parmi les comptes qui en ont un ('' sinon)."""
    ph = ",".join("?" * len(owners))
    row = conn.execute(
        "SELECT lower(trim(tax_country)) c, COUNT(*) n FROM accounts"
        f" WHERE owner IN ({ph}) AND lower(trim(COALESCE(tax_country,''))) IN ('fr','lu')"
        " GROUP BY 1 ORDER BY n DESC, c LIMIT 1", owners).fetchone()
    return row["c"] if row else ""
