"""Perte probable sur les projets crowdfunding en retard — moteur (2026.12.047).

Aujourd'hui un projet en retard reste compté à 100 % de son capital restant dû.
Ce module chiffre, À CÔTÉ de cette valeur, ce qui pourrait ne pas revenir. Rien
n'est écrit : ni le patrimoine net, ni les comptes-auto, ni l'historique ne
changent.

C'est une ESTIMATION fondée sur quatre taux de perte, un par ancienneté du
retard, réglables par l'utilisateur (settings ``cf_loss_1`` à ``cf_loss_4``).
Les valeurs par défaut sont un point de départ arbitraire : aucune statistique
publique ne donne la perte moyenne selon l'ancienneté du retard.

Projets concernés : statut « retard » posé par la plateforme, ou échéance réelle
dépassée. Ancienneté = la plus longue des deux durées connues :

- depuis l'échéance initiale du contrat (début + durée) — un report annoncé par
  la plateforme ne remet donc pas le compteur à zéro ; ignorée pour un contrat
  Royalties, dont la durée n'est pas une échéance ;
- depuis l'échéance affichée par la plateforme.

Sans date exploitable (ou si les deux sont dans le futur), l'ancienneté est
inconnue et le projet reçoit le taux de la première tranche.

Montant de départ = ce que le projet pèse réellement dans la valeur affichée :

- La Première Brique : capital restant dû. Une « valeur actuelle des parts »
  saisie sur le projet remplace le taux (c'est l'avis de l'utilisateur) ;
- Bricks : valeur des parts relevée sur le site si elle est connue, sinon
  capital restant dû.

Domaine PUR : la connexion est passée en paramètre, aucune écriture, aucun
appel réseau.
"""
from datetime import date

from src import crowdfund
from src.config import CF_LOSS_KEYS

# borne haute (exclue) de chaque tranche, en mois ; None = sans limite
BANDS = ((0, 6), (6, 12), (12, 24), (24, None))


def _r2(x: float) -> float:
    return round(x, 2) + 0.0


def delay_since(p: dict, today: date) -> tuple[date | None, str | None]:
    """(date depuis laquelle le projet est en retard, "contract" | "due"), ou
    (None, None) si aucune échéance connue n'est passée."""
    candidates = []
    if p.get("contract_type") != "royalty":
        initial = crowdfund.initial_due_date(p)
        if initial is not None and initial < today:
            candidates.append((initial, "contract"))
    due = crowdfund.parse_date(p.get("expected_end_date"))
    if due is not None and due < today:
        candidates.append((due, "due"))
    return min(candidates) if candidates else (None, None)


def band_of(since: date | None, today: date) -> int:
    """Indice de tranche (0 à 3) ; retard non daté → 0."""
    if since is None:
        return 0
    band = 0
    for i, (lo, _hi) in enumerate(BANDS):
        if lo and crowdfund.add_months(since, lo) <= today:
            band = i
    return band


def estimate(conn, owners: list[str], settings: dict, today: date | None = None) -> dict:
    """Perte probable par projet, par tranche, par plateforme et au total."""
    today = today or date.today()
    rates = [float(settings[k]) for k in CF_LOSS_KEYS]
    bands = [{"from_months": lo, "to_months": hi, "rate_pct": rates[i],
              "count": 0, "base": 0.0, "loss": 0.0}
             for i, (lo, hi) in enumerate(BANDS)]
    projects = []
    by_plat: dict[str, dict] = {}
    for p in crowdfund.project_extras(conn, owners):
        if not (p["status"] == "retard" or p["is_late"]) or p["capital_due"] <= 0:
            continue
        since, basis = delay_since(p, today)
        band = band_of(since, today)
        val = p.get("valuation") or 0.0
        base, method = p["capital_due"], "rate"
        if val > 0 and p["platform"] == "bricks":
            base = val
        elif val > 0:
            method = "valuation"
        loss = _r2(max(0.0, base - val) if method == "valuation"
                   else base * rates[band] / 100.0)
        projects.append({
            "id": p["id"], "name": p["name"], "platform": p["platform"],
            "owner": p["owner"], "capital_due": p["capital_due"], "base": _r2(base),
            "since": since.isoformat() if since else None, "since_basis": basis,
            "days": (today - since).days if since else None,
            "band": band, "method": method,
            "rate_pct": rates[band] if method == "rate" else None,
            "loss": loss,
        })
        if method == "rate":
            bands[band]["count"] += 1
            bands[band]["base"] += base
            bands[band]["loss"] += loss
        bp = by_plat.setdefault(p["platform"], {"count": 0, "base": 0.0, "loss": 0.0})
        bp["count"] += 1
        bp["base"] += base
        bp["loss"] += loss
    projects.sort(key=lambda x: (-x["loss"], -(x["days"] or 0), x["id"]))
    for b in bands:
        b["base"], b["loss"] = _r2(b["base"]), _r2(b["loss"])

    ov = crowdfund.overview_rows(conn, owners)
    platforms = []
    for o in ov["platforms"]:
        bp = by_plat.get(o["platform"], {"count": 0, "base": 0.0, "loss": 0.0})
        # jamais plus que ce que la plateforme pèse dans les projets
        loss = _r2(min(bp["loss"], max(0.0, o["invested_value"])))
        platforms.append({
            "platform": o["platform"], "label": o["label"], "count": bp["count"],
            "base": _r2(bp["base"]), "loss": loss, "value": o["patrimoine"],
            "value_after": _r2(o["patrimoine"] - loss),
            "gain": o["gain"],
            "gain_after": _r2(o["gain"] - loss) if o["gain"] is not None else None,
        })
    total_loss = _r2(sum(p["loss"] for p in platforms))
    value, gain = ov["total"]["patrimoine"], ov["total"]["gain"]
    return {
        "rates": rates, "bands": bands, "projects": projects, "platforms": platforms,
        "total": {
            "count": len(projects),
            "base": _r2(sum(p["base"] for p in projects)),
            "loss": total_loss,
            "value": value, "value_after": _r2(value - total_loss),
            "gain": gain,
            "gain_after": _r2(gain - total_loss) if gain is not None else None,
        },
    }
