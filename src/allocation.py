"""Allocation cible du patrimoine — moteur (roadmap v2 n° 1, 2026.12.025).

L'utilisateur fixe une répartition souhaitée par classe d'actifs (en % du
patrimoine brut), peut exclure des classes de la base de calcul (ex. résidence
principale, comptes courants) et choisit une tolérance en points. Le moteur
renvoie :

- la répartition actuelle par classe (EUR, mêmes conventions que /api/summary :
  dernière valorisation, taux de change du jour de la valorisation) ;
- l'écart à la cible par classe, en points et en euros (positif = surpondéré),
  avec un statut (dans la tolérance, surpondéré, sous-pondéré) ;
- la dérive globale (Σ|écart| / 2 = part du patrimoine à déplacer pour revenir
  à la cible) et le montant à arbitrer ;
- une répartition proposée d'un nouvel apport qui réduit les écarts sans rien
  vendre ;
- l'historique mensuel des parts et de la dérive, calculé avec la cible
  ACTUELLE (les cibles passées ne sont pas conservées — c'est dit dans les
  hypothèses).

Les cibles sont stockées dans la table ``settings`` (valeurs REAL par membre),
ce qui les inclut sans code supplémentaire dans l'export/import, le coffre et
la suppression d'un membre :

- vue personnelle : ``alloc_t_<classe>`` (cible %), ``alloc_x_<classe>`` (1 =
  exclue), ``alloc_band`` (tolérance, points) ;
- vue famille (admin) : mêmes clés préfixées ``alloc_f_``.

Domaine PUR : la connexion est passée en paramètre, aucune écriture ici
(l'écriture est faite par la route), aucun appel réseau.
"""

import calendar
from datetime import date

from src import fx
from src.config import CLASS_KEYS, CLASS_META

DEFAULT_BAND = 5.0       # tolérance par défaut : ± 5 points
SUM_TOLERANCE = 0.05     # la somme des cibles doit valoir 100 ± 0,05
HISTORY_MONTHS = 24


def _r2(x: float) -> float:
    return round(x, 2) + 0.0


def _r1(x: float) -> float:
    return round(x, 1) + 0.0


def prefix(family: bool) -> str:
    return "alloc_f_" if family else "alloc_"


def load_config(conn, member: str, family: bool = False) -> dict:
    """Cibles, exclusions et tolérance enregistrées pour ``member``.

    Renvoie {"targets": {classe: %}, "excluded": [classes], "band": pts,
    "configured": bool}. Une classe sans clé n'a pas de cible (0 %)."""
    p = prefix(family)
    rows = conn.execute(
        "SELECT key, value FROM settings WHERE member=? AND key LIKE ?",
        (member, p + "%")).fetchall()
    targets: dict[str, float] = {}
    excluded: list[str] = []
    band = DEFAULT_BAND
    for r in rows:
        k = r["key"][len(p):]
        if k == "band":
            band = float(r["value"])
        elif k.startswith("t_") and k[2:] in CLASS_KEYS:
            if float(r["value"]) > 0:
                targets[k[2:]] = float(r["value"])
        elif k.startswith("x_") and k[2:] in CLASS_KEYS:
            if float(r["value"]):
                excluded.append(k[2:])
    excluded = [c for c in CLASS_KEYS if c in excluded]
    return {"targets": targets, "excluded": excluded, "band": band,
            "configured": bool(targets)}


def save_config(conn, member: str, family: bool, targets: dict, excluded: list,
                band: float) -> None:
    """Remplace la configuration (aucune clé résiduelle). Ne commite pas."""
    p = prefix(family)
    conn.execute("DELETE FROM settings WHERE member=? AND (key LIKE ? OR key LIKE ? OR key=?)",
                 (member, p + "t_%", p + "x_%", p + "band"))
    rows = [(member, p + "t_" + k, float(v)) for k, v in targets.items() if v > 0]
    rows += [(member, p + "x_" + k, 1.0) for k in excluded]
    rows.append((member, p + "band", float(band)))
    conn.executemany("INSERT INTO settings (member, key, value) VALUES (?,?,?)", rows)


def validate(targets: dict, excluded: list, band: float) -> str | None:
    """Message d'erreur en français, ou None."""
    bad = [k for k in list(targets) + list(excluded) if k not in CLASS_KEYS]
    if bad:
        return "Classe(s) inconnue(s) : " + ", ".join(sorted(set(bad))) + "."
    for k, v in targets.items():
        if v is None or not (0 <= v <= 100):
            return f"La cible de « {CLASS_META[k]['label']} » doit être comprise entre 0 et 100 %."
    for k in excluded:
        if targets.get(k, 0) > 0:
            return (f"« {CLASS_META[k]['label']} » est exclue de la base : "
                    "sa cible doit rester à 0 %.")
    total = sum(v for v in targets.values() if v)
    if total and abs(total - 100) > SUM_TOLERANCE:
        return ("La somme des cibles doit faire 100 % (actuellement "
                + f"{total:.1f}".replace(".", ",") + " %).")
    if not (0.5 <= band <= 50):
        return "La tolérance doit être comprise entre 0,5 et 50 points."
    return None


def _month_end(y: int, m: int) -> str:
    return f"{y:04d}-{m:02d}-{calendar.monthrange(y, m)[1]:02d}"


def _accounts(conn, owners: list[str]):
    ph = ",".join("?" * len(owners))
    accs = conn.execute(
        "SELECT id, name, asset_class, currency, fx_override, open_date, close_date"
        f" FROM accounts WHERE active=1 AND owner IN ({ph})", owners).fetchall()
    vals = conn.execute(
        "SELECT v.account_id, v.val_date, v.value FROM valuations v"
        " JOIN accounts a ON a.id = v.account_id"
        f" WHERE a.active=1 AND a.owner IN ({ph}) ORDER BY v.val_date, v.id", owners).fetchall()
    by_acc: dict[int, list[tuple[str, float]]] = {}
    for v in vals:
        by_acc.setdefault(v["account_id"], []).append((v["val_date"][:10], float(v["value"] or 0)))
    return accs, by_acc


def _snapshot(conn, accs, by_acc, d_iso: str, fx_missing: list | None = None) -> dict:
    """Valeur EUR par classe à la date d_iso (dernière valo ≤ date, taux au jour
    de cette valorisation). Sans taux : compte exclu (listé dans fx_missing)."""
    out = {k: 0.0 for k in CLASS_KEYS}
    for a in accs:
        if a["open_date"] and a["open_date"][:10] > d_iso:
            continue
        if a["close_date"] and a["close_date"][:10] < d_iso:
            continue
        last = None
        for vd, vv in by_acc.get(a["id"], []):
            if vd <= d_iso:
                last = (vd, vv)
            else:
                break
        if last is None or not last[1]:
            continue
        ccy = a["currency"] or "EUR"
        val = last[1]
        if ccy != "EUR":
            f = fx.lookup(conn, ccy, last[0], a["fx_override"])
            if f is None or not f.get("rate"):
                if fx_missing is not None:
                    fx_missing.append(a["name"])
                continue
            val = val / float(f["rate"])
        if a["asset_class"] in out:
            out[a["asset_class"]] += val
    return out


def _shares(values: dict, excluded: set) -> tuple[float, dict]:
    base = sum(v for k, v in values.items() if k not in excluded)
    return base, {k: (values[k] / base * 100 if base else 0.0)
                  for k in CLASS_KEYS if k not in excluded}


def invest_plan(values: dict, targets: dict, excluded: set, amount: float) -> dict:
    """Répartition d'un apport ``amount`` sans vente : on comble d'abord les
    classes sous-pondérées (au prorata de leur manque vis-à-vis de la cible
    calculée sur la base + apport) ; s'il reste de l'argent, il suit la cible."""
    base = sum(v for k, v in values.items() if k not in excluded)
    new_base = base + amount
    need = {k: max(0.0, t / 100 * new_base - values.get(k, 0.0))
            for k, t in targets.items() if k not in excluded}
    s = sum(need.values())
    if s <= 0:
        alloc = {k: amount * t / 100 for k, t in targets.items() if k not in excluded}
    elif s >= amount:
        alloc = {k: amount * n / s for k, n in need.items()}
    else:
        left = amount - s
        alloc = {k: need[k] + left * targets[k] / 100 for k in need}
    after = {k: values.get(k, 0.0) + alloc.get(k, 0.0) for k in CLASS_KEYS}
    _, sh = _shares(after, excluded)
    rows = [{"key": k, "amount": _r2(alloc[k]), "share_after_pct": _r1(sh.get(k, 0.0))}
            for k in CLASS_KEYS if alloc.get(k, 0) > 0.005]
    drift_after = sum(abs(sh.get(k, 0.0) - targets.get(k, 0.0)) for k in sh) / 2
    return {"amount": _r2(amount), "rows": rows, "drift_after_pct": _r1(drift_after)}


def allocation(conn, owners: list[str], cfg: dict, today: date | None = None,
               invest: float = 0.0, months: int = HISTORY_MONTHS) -> dict:
    """Répartition actuelle, écarts à la cible, plan d'apport et historique."""
    today = today or date.today()
    today_iso = today.isoformat()
    targets: dict = cfg.get("targets") or {}
    excluded = set(cfg.get("excluded") or [])
    band = float(cfg.get("band") or DEFAULT_BAND)
    has_target = bool(targets)

    accs, by_acc = _accounts(conn, owners)
    fx_missing: list[str] = []
    values = _snapshot(conn, accs, by_acc, today_iso, fx_missing)
    total = sum(values.values())
    base, shares = _shares(values, excluded)

    classes = []
    drift = 0.0
    to_move = 0.0
    out_of_band = 0
    for k in CLASS_KEYS:
        v = values[k]
        t = targets.get(k, 0.0)
        is_x = k in excluded
        if not v and not t and not is_x:
            continue
        row = {"key": k, "label": CLASS_META[k]["label"], "emoji": CLASS_META[k]["emoji"],
               "color": CLASS_META[k]["color"], "value": _r2(v),
               "excluded": is_x, "target_pct": _r1(t) if has_target and not is_x else None,
               "share_pct": None, "gap_pts": None, "gap_eur": None, "status": "excluded"}
        if not is_x:
            sh = shares.get(k, 0.0)
            row["share_pct"] = _r1(sh)
            row["status"] = "untargeted"
            if has_target:
                gap = sh - t
                gap_eur = v - t / 100 * base
                row["gap_pts"] = _r1(gap)
                row["gap_eur"] = _r2(gap_eur)
                row["target_eur"] = _r2(t / 100 * base)
                row["status"] = "ok" if abs(gap) <= band else ("over" if gap > 0 else "under")
                if row["status"] != "ok":
                    out_of_band += 1
                drift += abs(gap)
                if gap_eur > 0:
                    to_move += gap_eur
        classes.append(row)
    drift /= 2

    # historique : fins des `months` derniers mois civils + aujourd'hui
    hist_labels, hist_shares, hist_drift = [], {k: [] for k in CLASS_KEYS}, []
    y, m = today.year, today.month
    pts = []
    for i in range(months, 0, -1):
        mm = m - i
        yy = y + (mm - 1) // 12
        mm = (mm - 1) % 12 + 1
        pts.append((f"{yy:04d}-{mm:02d}", _month_end(yy, mm)))
    pts.append((today_iso[:7], today_iso))
    for lab, d_iso in pts:
        snap = _snapshot(conn, accs, by_acc, d_iso)
        b, sh = _shares(snap, excluded)
        if not b:
            continue
        hist_labels.append(lab)
        for k in CLASS_KEYS:
            hist_shares[k].append(_r1(sh[k]) if k in sh else None)
        hist_drift.append(_r1(sum(abs(sh.get(k, 0.0) - targets.get(k, 0.0)) for k in sh) / 2)
                          if has_target else None)
    used = [k for k in CLASS_KEYS if k not in excluded
            and any((x or 0) > 0 for x in hist_shares[k]) or targets.get(k)]
    history = {"labels": hist_labels,
               "shares": {k: hist_shares[k] for k in used},
               "drift": hist_drift if has_target else []}

    plan = None
    if has_target and invest and invest > 0:
        plan = invest_plan(values, targets, excluded, float(invest))

    return {
        "asof": today_iso,
        "configured": has_target,
        "targets": {k: _r1(v) for k, v in targets.items()},
        "excluded": [k for k in CLASS_KEYS if k in excluded],
        "band": band,
        "total": _r2(total),
        "base": _r2(base),
        "classes": classes,
        "drift_pct": _r1(drift) if has_target else None,
        "to_move": _r2(to_move) if has_target else None,
        "out_of_band": out_of_band if has_target else None,
        "invest": plan,
        "history": history,
        "fx_missing": sorted(set(fx_missing)),
        "meta": {k: {"emoji": CLASS_META[k]["emoji"], "color": CLASS_META[k]["color"]}
                 for k in CLASS_KEYS},
        "assumptions": [
            "Parts calculées sur le patrimoine brut (hors dettes), classes exclues retirées de la base.",
            "Valeurs : dernière valorisation de chaque compte, convertie au taux de change du jour de cette valorisation.",
            "Historique calculé avec la cible actuelle : les cibles passées ne sont pas conservées.",
            "Apport : comble d'abord les classes sous-pondérées, sans aucune vente ; indicatif, pas un conseil financier.",
        ],
    }
