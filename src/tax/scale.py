"""Barème progressif du foyer (France, Luxembourg) — PUR, aucune I/O.

Les tranches et seuils viennent des rulesets versionnés (clés ``scale``,
``qf_cap``, ``decote_*`` en France ; ``scale``, ``class_1a_*``,
``solidarity_*`` au Luxembourg). Le revenu passé est le revenu imposable
APRÈS abattements (voir ``net_salary``).
"""

LU_CLASSES = ("1", "1a", "2")


def progressive(income: float, scale: list) -> float:
    """Impôt d'un barème par tranches [(seuil bas, taux), …]."""
    tax = 0.0
    for i, (low, rate) in enumerate(scale):
        if income <= low:
            break
        high = scale[i + 1][0] if i + 1 < len(scale) else income
        tax += (min(income, high) - low) * rate
    return tax


def net_salary(country: str, salary: float, rules: dict) -> tuple[float, float]:
    """(revenu imposable, abattement) d'un salaire imposable annuel.

    FR : déduction forfaitaire de 10 % (minimum et plafond d'UN salarié).
    LU : forfaits de frais d'obtention et de dépenses spéciales."""
    if salary <= 0:
        return 0.0, 0.0
    if country == "fr":
        ded = min(rules["salary_abat_max"], max(rules["salary_abat_min"],
                                                salary * rules["salary_abat_rate"]))
    else:
        ded = rules["salary_costs_flat"] + rules["special_expenses_flat"]
    ded = min(ded, salary)
    return salary - ded, ded


def fr_tax(income: float, rules: dict, married: bool, parts: float = 0.0) -> float:
    """Impôt sur le revenu français : quotient familial plafonné, puis décote."""
    if income <= 0:
        return 0.0
    base = 2.0 if married else 1.0
    parts = max(parts or base, base)
    tax = progressive(income / parts, rules["scale"]) * parts
    if parts > base:
        ref = progressive(income / base, rules["scale"]) * base
        tax = max(tax, ref - (parts - base) * 2 * rules["qf_cap"])
    cut = rules["decote_couple" if married else "decote_single"] - rules["decote_rate"] * tax
    return max(0.0, tax - max(0.0, cut))


def _lu_1a(income: float, rules: dict) -> float:
    """Classe 1a (art. 120bis LIR) : barème de la classe 1 sur le revenu réduit
    d'un quart de l'écart au revenu de référence, taux marginal limité à 39 %."""
    scale, ref, top = rules["scale"], rules["class_1a_ref"], rules["class_1a_max_rate"]
    # revenu à partir duquel la réduction ferait dépasser le taux limite
    low = next(lo for lo, r in scale if r * 1.25 > top)
    cap = (low + ref / 4) / 1.25
    if income <= cap:
        return progressive(max(0.0, income - (ref - income) / 4), scale)
    tail = [(cap, top)] + [(lo, r) for lo, r in scale if r > top]
    return progressive(low, scale) + progressive(income, tail)


def lu_tax(income: float, rules: dict, klass: str = "1") -> tuple[float, float]:
    """(impôt du barème, contribution au fonds pour l'emploi) — Luxembourg."""
    if income <= 0:
        return 0.0, 0.0

    def base(x):
        if klass == "2":
            return 2 * progressive(x / 2, rules["scale"])
        return _lu_1a(x, rules) if klass == "1a" else progressive(x, rules["scale"])

    limit = rules["solidarity_limit"] * (2 if klass == "2" else 1)
    tax = base(income)
    fund = tax * rules["fonds_emploi_7pct"]
    if income > limit:
        fund += (tax - base(limit)) * (rules["fonds_emploi_9pct"] - rules["fonds_emploi_7pct"])
    return tax, fund


def household_tax(country: str, income: float, rules: dict, married: bool,
                  parts: float = 0.0, klass: str = "1") -> tuple[float, float]:
    """(impôt, contribution) du foyer pour un revenu imposable."""
    if country == "fr":
        return fr_tax(income, rules, married, parts), 0.0
    return lu_tax(income, rules, klass)


def marginal_rate(country: str, income: float, rules: dict, married: bool,
                  parts: float = 0.0, klass: str = "1") -> float:
    """Taux de la tranche atteinte (hors décote, plafonnement et contribution)."""
    split = (max(parts or 0.0, 2.0 if married else 1.0) if country == "fr"
             else 2.0 if klass == "2" else 1.0)
    if country == "lu" and klass == "1a":
        a, b = _lu_1a(income, rules), _lu_1a(income + 1, rules)
        return round(b - a, 4)
    x = income / split
    return next((r for lo, r in reversed(rules["scale"]) if x > lo), 0.0)
