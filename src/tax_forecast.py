"""Fiscalité prévisionnelle — moteur (2026.12.037).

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

Hors périmètre (affichés, jamais taxés en silence) : revenus d'activité et
autres revenus des comptes courants (barème du foyer inconnu), revenus de
crypto (staking), métaux et divers, revenus logés dans un PEA ou une assurance
vie (taxés seulement au retrait), comptes sans pays fiscal.

Les taux viennent des rulesets versionnés src/tax/rules_fr.py / rules_lu.py ;
quand l'année n'a pas encore de ruleset, le plus récent est utilisé et le
résultat le signale (``ruleset_fallback``).

Domaine PUR : la connexion est passée en paramètre, aucune écriture, aucun
appel réseau.
"""

from datetime import date

from src import fx
from src.household import _members, _rule_months, _step, _ym
from src.tax import TaxInput
from src.tax import compute as tax_compute
from src.tax.rules import RULESETS, get_ruleset

COUNTRIES = ("fr", "lu")

# codes stables (le front les traduit)
W_NO_TMI_FR = "FR_NO_TMI"
W_FONCIER_REEL = "FR_FONCIER_REEL_GROSS"
W_LU_RENT_GROSS = "LU_RENT_GROSS"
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
A_NO_FUTURE_SALES = "ASSUME_NO_FUTURE_SALES"

GAIN_CLASSES = {"bourse", "crypto"}       # + tout compte PEA / AV
SHELTER_WRAPPERS = {"pea", "av"}


def _r2(x: float) -> float:
    return round(x + 0.0, 2) + 0.0


def _ruleset(country: str, year: int) -> tuple[dict, int, bool]:
    """(ruleset, année du ruleset, repli ?) — repli sur le plus récent ≤ year,
    sinon le plus ancien disponible."""
    try:
        return get_ruleset(country, year), year, False
    except KeyError:
        ys = sorted(int(k.split("-")[1]) for k in RULESETS if k.startswith(country.upper() + "-"))
        best = max([y for y in ys if y <= year] or [ys[0]])
        return get_ruleset(country, best), best, True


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


def _tax_rent(country, amount, rules, ry, st):
    if amount <= 0:
        return _empty_amounts(), [], [], []
    if country == "fr":
        if st["tmi_fr"] <= 0:
            return _empty_amounts(), [_ln("GROSS_INCOME", "gross", amount)], [W_NO_TMI_FR], []
        warns, assumps = [], []
        lines = [_ln("GROSS_INCOME", "gross", amount)]
        if amount <= rules["micro_foncier_seuil"]:
            ab = amount * rules["micro_foncier_abattement"]
            lines.append(_ln(f"FR_MICRO_FONCIER_{ry}", "allowance", -ab,
                             _r2(rules["micro_foncier_abattement"] * 100)))
            taxable = amount - ab
            assumps.append(A_MICRO_FONCIER)
        else:
            taxable = amount
            warns.append(W_FONCIER_REEL)
        ir = taxable * st["tmi_fr"]
        ps = taxable * rules["foncier_ps"]
        lines += [_ln("TAXABLE_INCOME", "taxable", taxable),
                  _ln(f"FR_FONCIER_IR_{ry}", "ir", ir, _r2(st["tmi_fr"] * 100)),
                  _ln(f"FR_FONCIER_PS_{ry}", "ps", ps, _r2(rules["foncier_ps"] * 100))]
        return _amounts(amount, taxable, ir, ps), lines, warns, assumps + ["ASSUME_TMI_FR"]
    ir = amount * st["tmi_lu"]
    fund = ir * rules["fonds_emploi_7pct"]
    cadep = amount * rules["cadep_1p4"]
    lines = [_ln("GROSS_INCOME", "gross", amount), _ln("TAXABLE_INCOME", "taxable", amount),
             _ln(f"LU_LOYERS_IR_{ry}", "ir", ir, _r2(st["tmi_lu"] * 100)),
             _ln(f"LU_FONDS_EMPLOI_{ry}", "extra", fund, _r2(rules["fonds_emploi_7pct"] * 100)),
             _ln(f"LU_CADEP_{ry}", "ps", cadep, _r2(rules["cadep_1p4"] * 100))]
    return _amounts(amount, amount, ir, cadep, fund), lines, [W_LU_RENT_GROSS], ["ASSUME_TMI_LU"]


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
                    am, lines, w, asm = _tax_rent(c, amount, r, ry, st)
                else:   # livrets réglementés FR : exonérés
                    am = _amounts(amount, 0, 0, 0)
                    lines = [_ln("GROSS_INCOME", "gross", amount), _ln("FR_LIVRET_EXO", "exempt", 0.0)]
                    w, asm = [], [A_LIVRET]
                res[key] = (am, lines, w, asm)
                accumulate(c, key, am)
            sections.append({
                "key": nature, "country": c, "ruleset": r["version"],
                "ytd": res["ytd"][0], "projected": res["projected"][0],
                "lines": res["projected"][1], "warnings": res["projected"][2],
                "assumptions": res["projected"][3], "items": items_of(b)})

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

    order = {"dividends": 0, "interest": 1, "rent": 2, "livret": 3}
    sections.sort(key=lambda s: (s["country"], order.get(s["key"], 4 if s["key"] != "av_allowance" else 5)))

    warnings = sorted(set(warn_global))
    if fallback:
        warnings.append(W_RULESET_FALLBACK)
    if fx_missing:
        warnings.append(W_FX_MISSING)
    assumptions = [A_NO_FUTURE_SALES] if projecting else []
    used = sorted({s["country"] for s in sections})
    return {
        "year": year, "today": today.isoformat(), "projecting": projecting,
        "ruleset": {c: rules[c]["version"] for c in COUNTRIES},
        "ruleset_fallback": fallback, "option": opt or "pfu",
        "default_country": default_country,
        "settings": {"tmi_fr": _r2(st["tmi_fr"] * 100), "tmi_lu": _r2(st["tmi_lu"] * 100),
                     "married": st["married"], "av_150k": st["av_150k"]},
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
