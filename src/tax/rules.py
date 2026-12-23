"""Registre des rulesets fiscaux versionnés (FR-2026, LU-2026, ...).

Une nouvelle année fiscale = un nouveau ruleset, jamais une édition de
l'ancien. Le moteur résout (country, year) → ruleset ; sans ruleset, il
refuse de calculer (erreur explicite, jamais de règle par défaut).
"""

from .rules_fr import FR_2026, FR_2027
from .rules_lu import LU_2026, LU_2027

RULESETS = {
    "FR-2026": FR_2026,
    "FR-2027": FR_2027,
    "LU-2026": LU_2026,
    "LU-2027": LU_2027,
}


def get_ruleset(country: str, year: int) -> dict:
    """Retourne le ruleset (country, year) ou lève KeyError si inconnu."""
    key = f"{country.upper()}-{year}"
    if key not in RULESETS:
        raise KeyError(
            f"Aucun ruleset fiscal {key} — règles versionnées uniquement "
            f"(disponibles : {', '.join(sorted(RULESETS))})"
        )
    return RULESETS[key]


def ruleset_or_latest(country: str, year: int) -> tuple[dict, int, bool]:
    """(ruleset, année du ruleset, repli ?) : repli sur le plus récent ≤ year,
    sinon le plus ancien disponible. L'appelant DOIT signaler le repli."""
    try:
        return get_ruleset(country, year), year, False
    except KeyError:
        ys = sorted(int(k.split("-")[1]) for k in RULESETS if k.startswith(country.upper() + "-"))
        best = max([y for y in ys if y <= year] or [ys[0]])
        return get_ruleset(country, best), best, True
