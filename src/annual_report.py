"""Rapport annuel PDF — données + mise en page (2026.12.036).

Un document de fin d'année qui reprend, pour l'année demandée :
  1. le bilan : patrimoine net au 31/12 de l'année précédente et en fin
     d'année (ou aujourd'hui pour l'année en cours), décomposition additive de
     la variation (somme des bilans mensuels src.review.monthly_review),
     répartition par classe d'actifs, évolution mois par mois, comptes qui ont
     le plus bougé, variation inexpliquée ;
  2. les flux du foyer réalisés (src.household.household_flows ancré sur la
     fin de période) : revenus, dépenses, épargne investie, par mois et par
     membre ;
  3. les frais (src.fees.fee_analysis à la fin de période) : coût annuel aux
     taux actuels, frais constatés sur les 12 derniers mois, par nature et par
     compte, manque à gagner à long terme ;
  4. les objectifs (src.goals.goal_progress) : avancement, statut, versement
     nécessaire ;
  5. l'origine et la fiabilité des chiffres (src.reliability) : fraîcheur par
     classe, comptes à vérifier, écart de dettes avec le Tableau de bord,
     chiffres estimés et leurs limites.

Domaine PUR : la connexion est passée en paramètre, aucune écriture, aucun
appel réseau. `build_report` renvoie un dict (testable) ; `render_pdf` le met
en page avec le petit générateur src.pdf (aucune dépendance ajoutée).
Le document est en français.
"""

import math
from datetime import date

from src import fx
from src.config import CLASS_KEYS, CLASS_META
from src.fees import fee_analysis
from src.goals import goal_progress
from src.household import _members, household_flows
from src.pdf import MARGIN, PAGE_H, PAGE_W, Pdf, fit, text_width, wrap
from src.reliability import cross_check, data_health, estimates
from src.review import _snap_native, monthly_review

DRIVERS = ("deposits", "withdrawals", "expenses", "income",
           "market", "unexplained", "fx", "debt")
DRIVER_LABELS = {
    "deposits": "Versements", "withdrawals": "Retraits", "expenses": "Dépenses",
    "income": "Revenus", "market": "Effet marché", "unexplained": "Variation inexpliquée",
    "fx": "Effet change", "debt": "Dettes (capital remboursé − emprunté)",
}
MONTHS_FR = ("janvier", "février", "mars", "avril", "mai", "juin", "juillet",
             "août", "septembre", "octobre", "novembre", "décembre")
MONTHS_SHORT = ("janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.",
                "août", "sept.", "oct.", "nov.", "déc.")
GOAL_STATUS = {"reached": "Atteint", "on_track": "En bonne voie", "behind": "En retard",
               "no_date": "Sans date", "no_target": "Sans cible"}
GOAL_KIND = {"custom": "Personnalisé", "property": "Immobilier",
             "emergency": "Épargne de précaution", "fire": "Indépendance financière"}
FEE_CATS = {"management": "Gestion", "funds": "Supports (fonds)", "fixed": "Frais fixes",
            "trading": "Courtage", "other": "Autres frais constatés",
            "crowdfunding": "Crowdfunding", "network": "Frais de réseau crypto"}
UNX_REASONS = {"no_start": "solde de départ non saisi",
               "no_valuation": "valeur non mise à jour",
               "non_market": "opération manquante ?"}
ISSUES = {"no_valuation": "jamais valorisé", "future_date": "date dans le futur",
          "stale": "valeur ancienne", "fx_missing": "taux de change manquant",
          "fx_stale": "taux de change ancien", "auto_empty": "source automatique vide",
          "price_stale": "cours ancien"}
TAX_NOTICES = {
    "FR_SCALE_PENDING": "barème français des revenus 2026 pas encore promulgué à la dernière "
                        "vérification (23/12/2026)",
    "FR_2027_PROVISIONAL": "taux français 2027 provisoires",
    "LU_2027_UNCHECKED": "seuils luxembourgeois 2027 non vérifiés au journal officiel",
    "RULESET_FALLBACK": "règles de l'année pas encore disponibles, dernières connues appliquées"}
MIN_YEAR = 2000


def _r2(x: float) -> float:
    return round(x, 2) + 0.0


def _pct(v: float, ref: float) -> float | None:
    return _r2(v / abs(ref) * 100) if ref else None


def period(year: int, today: date) -> tuple[date, date, int, bool]:
    """(début, fin, nombre de mois, année en cours ?) — fin = aujourd'hui
    pour l'année en cours, sinon 31 décembre."""
    partial = year == today.year
    last_m = today.month if partial else 12
    end = today if partial else date(year, 12, 31)
    return date(year, 1, 1), end, last_m, partial


def _class_split(conn, owners: list[str], d_iso: str) -> tuple[dict, list[str]]:
    """Valeur EUR par classe d'actifs à la date `d_iso` (filtre des comptes
    identique à /api/evolution et au bilan mensuel)."""
    out = {k: 0.0 for k in CLASS_KEYS}
    missing: list[str] = []
    if not owners:
        return out, missing
    ph = ",".join("?" * len(owners))
    rows = conn.execute(
        "SELECT id, name, asset_class, currency, fx_override, open_date, close_date, active"
        f" FROM accounts WHERE owner IN ({ph})", owners).fetchall()
    by_acc: dict[int, list] = {}
    for v in conn.execute(
            "SELECT v.account_id, v.val_date, v.value FROM valuations v"
            f" JOIN accounts a ON a.id = v.account_id WHERE a.owner IN ({ph})"
            " AND substr(v.val_date, 1, 10) <= ? ORDER BY v.val_date, v.id", [*owners, d_iso]):
        by_acc.setdefault(v["account_id"], []).append((v["val_date"][:10], v["value"]))
    for r in rows:
        if not r["active"]:
            continue
        if r["open_date"] and r["open_date"][:10] > d_iso:
            continue
        if r["close_date"] and r["close_date"][:10] < d_iso:
            continue
        n = _snap_native(by_acc, r["id"], d_iso)
        if not n:
            continue
        ccy = r["currency"] or "EUR"
        if ccy != "EUR":
            f = fx.lookup(conn, ccy, d_iso, r["fx_override"])
            if f is None:
                missing.append(r["name"])
                continue
            n = n / f["rate"]
        cls = r["asset_class"] if r["asset_class"] in out else "divers"
        out[cls] += n
    return out, missing


def build_report(conn, owners: list[str], year: int, settings: dict,
                 today: date | None = None, family_owners: list[str] | None = None,
                 scope: str = "self", version: str = "") -> dict:
    """Toutes les données du rapport de l'année `year` pour le périmètre
    `owners`. `family_owners` = périmètre des objectifs « famille » (défaut
    `owners`). `scope` ∈ self | family | member (libellé du document)."""
    today = today or date.today()
    start, end, last_m, partial = period(year, today)
    end_iso = end.isoformat()
    prev_iso = date(year - 1, 12, 31).isoformat()

    # ---------------------------------------------------------------- bilan
    months = [monthly_review(conn, owners, f"{year:04d}-{m:02d}", today=today)
              for m in range(1, last_m + 1)]
    drivers = {k: 0.0 for k in DRIVERS}
    accs: dict[int, dict] = {}
    unx: dict[int, dict] = {}
    fx_missing: set[str] = set()
    monthly = []
    for i, rv in enumerate(months):
        for k in DRIVERS:
            drivers[k] += rv["drivers"][k]
        fx_missing.update(rv["fx_missing"])
        d = rv["drivers"]
        monthly.append({
            "ym": rv["ym"], "label": MONTHS_SHORT[i], "net": rv["net"]["end"],
            "delta": rv["net"]["delta_m"],
            "flows": _r2(d["deposits"] + d["withdrawals"] + d["expenses"]),
            "income": d["income"], "market": _r2(d["market"] + d["fx"]),
            "unexplained": d["unexplained"], "debt": d["debt"],
        })
        for a in rv["accounts"]:
            t = accs.setdefault(a["id"], {"id": a["id"], "name": a["name"], "cls": a["cls"],
                                          **{k: 0.0 for k in ("deposits", "withdrawals",
                                                              "expenses", "income", "market",
                                                              "unexplained", "fx")}})
            for k in ("deposits", "withdrawals", "expenses", "income",
                      "market", "unexplained", "fx"):
                t[k] += a[k]
        for u in rv["unexplained"]["accounts"]:
            t = unx.setdefault(u["id"], {"id": u["id"], "name": u["name"], "amount": 0.0,
                                         "reasons": [], "months": []})
            t["amount"] += u["amount"]
            if u["reason"] not in t["reasons"]:
                t["reasons"].append(u["reason"])
            t["months"].append(rv["ym"])
    net_start = months[0]["net"]["prev"] if months else 0.0
    net_end = months[-1]["net"]["end"] if months else 0.0
    movers = []
    for a in accs.values():
        a["net_flows"] = a["deposits"] - a["withdrawals"] - a["expenses"]
        a["perf"] = a["market"] + a["fx"]
        movers.append({k: (_r2(v) if isinstance(v, float) else v) for k, v in a.items()})
    gains = sorted([m for m in movers if m["perf"] > 0.5], key=lambda m: -m["perf"])[:6]
    losses = sorted([m for m in movers if m["perf"] < -0.5], key=lambda m: m["perf"])[:6]
    cls_start, miss0 = _class_split(conn, owners, prev_iso)
    cls_end, miss1 = _class_split(conn, owners, end_iso)
    fx_missing.update(miss0, miss1)
    classes = [{"key": k, "label": CLASS_META[k]["label"], "color": CLASS_META[k]["color"],
                "start": _r2(cls_start[k]), "end": _r2(cls_end[k]),
                "delta": _r2(cls_end[k] - cls_start[k])}
               for k in CLASS_KEYS if round(cls_start[k], 2) or round(cls_end[k], 2)]
    assets_end = sum(c["end"] for c in classes)
    for c in classes:
        c["share_pct"] = _pct(c["end"], assets_end) if assets_end > 0 else None
    unx_total = sum(u["amount"] for u in unx.values())
    moves = sum(abs(v) for v in drivers.values())

    review = {
        "net_start": _r2(net_start), "net_end": _r2(net_end),
        "delta": _r2(net_end - net_start), "delta_pct": _pct(net_end - net_start, net_start),
        "assets_start": months[0]["assets"]["prev"] if months else 0.0,
        "assets_end": months[-1]["assets"]["end"] if months else 0.0,
        "debts_start": months[0]["debts"]["prev"] if months else 0.0,
        "debts_end": months[-1]["debts"]["end"] if months else 0.0,
        "drivers": {k: _r2(v) for k, v in drivers.items()},
        "monthly": monthly, "classes": classes,
        "gains": gains, "losses": losses,
        "unexplained": {
            "amount": _r2(unx_total),
            "share_pct": _r2(abs(unx_total) / moves * 100) if moves and unx else None,
            "accounts": sorted(({**u, "amount": _r2(u["amount"])} for u in unx.values()),
                               key=lambda u: -abs(u["amount"]))[:10],
        },
    }

    # ---------------------------------------------------------------- flux
    hh = household_flows(conn, owners, today=end, months_back=last_m, months_fwd=1,
                         include_loans=True)
    past = hh["past"]
    inc, exp, inv = sum(past["income"]), sum(past["expenses"]), sum(past["invested"])
    flows = {
        "labels": [MONTHS_SHORT[int(ym[5:7]) - 1] for ym in past["labels"]],
        "income": past["income"], "expenses": past["expenses"], "invested": past["invested"],
        "income_total": _r2(inc), "expenses_total": _r2(exp), "invested_total": _r2(inv),
        "savings": _r2(inc - exp),
        "savings_rate_pct": round((inc - exp) / inc * 100, 1) if inc > 0 else None,
        "members": [{"name": m["display_name"], "income": m["actual_income"],
                     "expenses": m["actual_expenses"], "invested": m["actual_invested"]}
                    for m in hh["members"]],
    }
    fx_missing.update(hh["fx_missing"])

    # ---------------------------------------------------------------- frais
    fa = fee_analysis(conn, owners, settings, today=end)
    fees = {
        "kpis": fa["kpis"], "years": fa["years"], "return_pct": fa["return_pct"],
        "categories": [{"key": k, "label": FEE_CATS.get(k, k), "amount": v}
                       for k, v in fa["categories"].items() if v],
        "accounts": sorted([a for a in fa["accounts"] if a["annual"]],
                           key=lambda a: -a["annual"])[:12],
        "thresholds": fa["thresholds"],
    }
    fx_missing.update(fa["fx_missing"])

    # ---------------------------------------------------------------- objectifs
    fam = family_owners or owners
    goals = []
    if owners:
        ph = ",".join("?" * len(owners))
        for g in conn.execute(
                f"SELECT * FROM goals WHERE owner IN ({ph}) AND active=1"
                " ORDER BY target_date IS NULL, target_date, id", owners).fetchall():
            g = dict(g)
            g_owners = fam if g.get("family") else [g["owner"]]
            p = goal_progress(conn, g, g_owners, settings, today=end)
            goals.append({k: p[k] for k in (
                "id", "name", "kind", "target", "target_date", "current", "progress_pct",
                "remaining", "status", "months_left", "required_month",
                "monthly_contribution", "pace_month")})

    # ------------------------------------------------- origine et fiabilité
    health = data_health(conn, owners, today=end, asof=not partial)
    origin: dict[str, dict] = {}
    for a in health["accounts"]:
        c = origin.setdefault(a["cls"], {"key": a["cls"], "value": 0.0, "auto": 0, "manual": 0,
                                         "oldest": None, "todo": 0})
        c["value"] += a["value_eur"] or 0.0
        c[a["origin"]] += 1
        c["todo"] += a["status"] != "ok"
        if a["last_date"] and (c["oldest"] is None or a["last_date"] < c["oldest"]):
            c["oldest"] = a["last_date"]
    data = {
        "score": health["score"], "counts": health["counts"],
        "classes": [{**origin[k], "label": CLASS_META[k]["label"], "value": _r2(origin[k]["value"])}
                    for k in CLASS_KEYS if k in origin],
        "todo": [{"name": a["name"], "last_date": a["last_date"],
                  "issues": [i for i in a["issues"] if i in ISSUES]}
                 for a in health["accounts"] if a["status"] != "ok"],
        "declared_loans": [ln["name"] for ln in months[-1]["loans"] if ln["declared_only"]]
        if months else [],
        # chiffres du jour : sans objet pour une année close
        "cross": cross_check(conn, owners, today=today) if partial else None,
        "estimates": estimates(conn, owners, settings, today=today) if partial else [],
    }

    members = _members(conn, owners) if owners else []
    return {
        "year": year, "start": start.isoformat(), "end": end_iso, "partial": partial,
        "months": last_m, "generated": today.isoformat(), "version": version,
        "scope": scope, "members": [m["display_name"] for m in members],
        "review": review, "flows": flows, "fees": fees, "goals": goals, "data": data,
        "fx_missing": sorted(fx_missing),
    }


# ====================================================================== rendu

INK = "#1f2328"
MUTED = "#656d76"
LINE = "#d0d7de"
LIGHT = "#f6f8fa"
ACCENT = "#0969da"
POS = "#1a7f37"
NEG = "#cf222e"
WARN = "#9a6700"
FOOTER_H = 26.0


def eur(x: float | None, signed: bool = False, dec: int = 0) -> str:
    """12345.6 → « 12 346 € » (espace insécable) ; signed → « +12 346 € »."""
    if x is None:
        return "—"
    v = round(float(x), dec)
    if v == 0:
        v = 0.0
    s = f"{abs(v):,.{dec}f}".replace(",", "\xa0").replace(".", ",")
    sign = "-" if v < 0 else ("+" if signed and v > 0 else "")
    return f"{sign}{s}\xa0€"


def keur(x: float) -> str:
    """Libellé d'axe compact : 1 250 000 → « 1,3 M€ », 12 500 → « 13 k€ »."""
    a = abs(x)
    if a >= 1e6:
        s = f"{x / 1e6:.1f}".replace(".", ",") + "\xa0M€"
    elif a >= 1e3:
        s = (f"{x / 1e3:.0f}" if a >= 1e4 or x % 1000 == 0 else
             f"{x / 1e3:.1f}".replace(".", ",")) + "\xa0k€"
    else:
        s = f"{x:.0f}\xa0€"
    return s


def _nice_step(raw: float) -> float:
    """Pas d'axe « rond » (1, 2, 2,5 ou 5 × 10^n) ≥ raw."""
    e = 10 ** math.floor(math.log10(raw))
    for m in (1, 2, 2.5, 5, 10):
        if m * e >= raw:
            return m * e
    return 10 * e


def pct(x: float | None, signed: bool = False) -> str:
    if x is None:
        return "—"
    s = f"{abs(x):.1f}".replace(".", ",")
    sign = "-" if x < 0 else ("+" if signed and x > 0 else "")
    return f"{sign}{s}\xa0%"


def _date_fr(iso: str) -> str:
    y, m, d = int(iso[:4]), int(iso[5:7]), int(iso[8:10])
    return f"{'1er' if d == 1 else d} {MONTHS_FR[m - 1]} {y}"


def _col(v: float) -> str:
    return POS if v > 0.5 else (NEG if v < -0.5 else MUTED)


class Flow:
    """Mise en page en flux vertical sur un Pdf (saut de page automatique)."""

    def __init__(self, pdf: Pdf, header: str):
        self.pdf, self.header = pdf, header
        self.x0, self.x1 = MARGIN, PAGE_W - MARGIN
        self.w = self.x1 - self.x0
        self.y = 0.0
        self.new_page()

    @property
    def bottom(self) -> float:
        return PAGE_H - MARGIN - FOOTER_H

    def new_page(self) -> None:
        self.pdf.add_page()
        self.y = MARGIN
        if self.pdf.page_no > 1:
            self.pdf.text(self.x0, self.y + 8, self.header, 8, color=MUTED)
            self.pdf.line(self.x0, self.y + 13, self.x1, self.y + 13, LINE)
            self.y += 26

    def ensure(self, h: float) -> None:
        if self.y + h > self.bottom:
            self.new_page()

    def space(self, h: float) -> None:
        self.y += h

    def h1(self, s: str, sub: str = "") -> None:
        self.pdf.rect(self.x0, self.y, self.w, 4, ACCENT)
        self.y += 30
        self.pdf.text(self.x0, self.y, s, 22, True, INK)
        self.y += 8
        if sub:
            for ln in wrap(sub, self.w, 10):
                self.y += 14
                self.pdf.text(self.x0, self.y, ln, 10, color=MUTED)
        self.y += 16

    def h2(self, s: str, min_after: float = 90) -> None:
        self.ensure(28 + min_after)
        self.y += 6
        self.pdf.rect(self.x0, self.y, 3, 16, ACCENT)
        self.pdf.text(self.x0 + 10, self.y + 12.5, s, 14, True, INK)
        self.y += 26

    def h3(self, s: str, min_after: float = 50) -> None:
        self.ensure(20 + min_after)
        self.y += 4
        self.pdf.text(self.x0, self.y + 10, s, 10.5, True, INK)
        self.y += 18

    def para(self, s: str, size: float = 9, color: str = MUTED, bold: bool = False) -> None:
        for ln in wrap(s, self.w, size, bold):
            self.ensure(size * 1.45)
            self.y += size * 1.35
            self.pdf.text(self.x0, self.y, ln, size, bold, color)
        self.y += 4

    def kpis(self, tiles: list[tuple]) -> None:
        """Tuiles (libellé, valeur, sous-titre, couleur de la valeur)."""
        n = len(tiles)
        gap = 8.0
        tw = (self.w - gap * (n - 1)) / n
        h = 54.0
        self.ensure(h + 8)
        for i, (lbl, val, sub, colr) in enumerate(tiles):
            x = self.x0 + i * (tw + gap)
            self.pdf.rect(x, self.y, tw, h, LIGHT, LINE)
            self.pdf.text(x + 8, self.y + 14, fit(lbl, tw - 16, 7.5), 7.5, color=MUTED)
            size = 13.0
            while size > 8 and text_width(val, size, True) > tw - 16:
                size -= 0.5
            self.pdf.text(x + 8, self.y + 33, val, size, True, colr or INK)
            if sub:
                self.pdf.text(x + 8, self.y + 46, fit(sub, tw - 16, 7.5), 7.5, color=MUTED)
        self.y += h + 10

    def table(self, cols: list[tuple], rows: list[list], total: list | None = None,
              colors: list[list] | None = None, size: float = 8.5) -> None:
        """cols = [(en-tête, largeur relative, 'l'|'r')] ; rows = valeurs texte.
        `colors[i][j]` = couleur optionnelle d'une cellule ; `total` = ligne en gras."""
        tot_rel = sum(c[1] for c in cols)
        widths = [c[1] / tot_rel * self.w for c in cols]
        rh = size + 7.5

        def header():
            self.pdf.rect(self.x0, self.y, self.w, rh + 1, "#eaeef2")
            x = self.x0
            for (hd, _, al), w in zip(cols, widths):
                t = fit(hd, w - 8, size - 0.5, True)
                tx = x + w - 4 if al == "r" else x + 4
                self.pdf.text(tx, self.y + rh - 4.5, t, size - 0.5, True, INK,
                              "right" if al == "r" else "left")
                x += w
            self.y += rh + 1

        self.ensure(rh * 2 + 4)
        header()
        all_rows = [(r, colors[i] if colors else None, False) for i, r in enumerate(rows)]
        if total:
            all_rows.append((total, None, True))
        for i, (r, cc, bold) in enumerate(all_rows):
            if self.y + rh > self.bottom:
                self.new_page()
                header()
            if bold:
                self.pdf.line(self.x0, self.y, self.x1, self.y, MUTED, 0.8)
            elif i % 2 == 1:
                self.pdf.rect(self.x0, self.y, self.w, rh, LIGHT)
            x = self.x0
            for j, ((_, _, al), w) in enumerate(zip(cols, widths)):
                t = fit(r[j], w - 8, size, bold)
                tx = x + w - 4 if al == "r" else x + 4
                self.pdf.text(tx, self.y + rh - 4.5, t, size, bold,
                              (cc[j] if cc and cc[j] else INK), "right" if al == "r" else "left")
                x += w
            self.y += rh
        self.pdf.line(self.x0, self.y, self.x1, self.y, LINE)
        self.y += 10

    def hbars(self, items: list[tuple], label_w: float = 170, value_w: float = 78) -> None:
        """Barres horizontales signées autour de zéro : (libellé, valeur[, gras])."""
        if not items:
            return
        rh = 15.0
        self.ensure(rh * len(items) + 8)
        vmax = max(abs(it[1]) for it in items) or 1.0
        bx0 = self.x0 + label_w
        bw = self.w - label_w - value_w
        has_neg = any(it[1] < 0 for it in items)
        zero = bx0 + (bw / 2 if has_neg else 0)
        half = bw / 2 if has_neg else bw
        top = self.y
        for it in items:
            lbl, v = it[0], it[1]
            bold = len(it) > 2 and it[2]
            self.pdf.text(self.x0, self.y + 10.5, fit(lbl, label_w - 8, 8.5, bold), 8.5, bold, INK)
            ln = abs(v) / vmax * half
            if ln >= 0.3:
                c = POS if v > 0 else NEG
                if bold:
                    c = ACCENT
                self.pdf.rect(zero if v > 0 else zero - ln, self.y + 3, ln, rh - 6, c)
            self.pdf.text(self.x1, self.y + 10.5, eur(v, signed=True), 8.5, bold, _col(v), "right")
            self.y += rh
        self.pdf.line(zero, top, zero, self.y, MUTED, 0.6)
        self.y += 8

    def vbars(self, labels: list[str], series: list[tuple], height: float = 150,
              line: tuple | None = None) -> None:
        """Barres verticales groupées : series = [(nom, couleur, valeurs)].
        `line` = (nom, couleur, valeurs) tracé en courbe par-dessus."""
        n = len(labels)
        if not n:
            return
        self.ensure(height + 34)
        vals = [v for s in series for v in s[2]] + (list(line[2]) if line else [])
        lo, hi = min(0.0, min(vals)), max(0.0, max(vals))
        step = _nice_step((hi - lo) / 4 or 1.0)
        lo = math.floor(lo / step) * step
        hi = max(math.ceil(hi / step) * step, lo + step)
        ax0 = self.x0 + 50
        aw = self.x1 - ax0
        # légende
        lx = ax0
        for name, colr, _ in series + ([line] if line else []):
            self.pdf.rect(lx, self.y + 2, 8, 8, colr)
            self.pdf.text(lx + 11, self.y + 9.5, name, 8, color=INK)
            lx += 11 + text_width(name, 8) + 14
        self.y += 16
        top, h = self.y, height

        def ypos(v):
            return top + (hi - v) / (hi - lo) * h

        v = lo
        while v <= hi + step / 2:
            yy = ypos(v)
            self.pdf.line(ax0, yy, self.x1, yy, "#e6e9ed", 0.4)
            self.pdf.text(ax0 - 5, yy + 3, keur(v), 7, color=MUTED, align="right")
            v += step
        self.pdf.line(ax0, ypos(0), self.x1, ypos(0), MUTED, 0.7)
        slot = aw / n
        ns = max(len(series), 1)
        bw = min(slot * 0.75 / ns, 22)
        for i, lbl in enumerate(labels):
            cx = ax0 + slot * (i + 0.5)
            gx = cx - bw * ns / 2
            for j, (_, colr, vs) in enumerate(series):
                v = vs[i]
                y0, y1 = ypos(max(v, 0)), ypos(min(v, 0))
                self.pdf.rect(gx + j * bw + 0.5, y0, bw - 1, y1 - y0, colr)
            self.pdf.text(cx, top + h + 11, lbl, 7.5, color=MUTED, align="center")
        if line:
            pts = [(ax0 + slot * (i + 0.5), ypos(v)) for i, v in enumerate(line[2])]
            for (xa, ya), (xb, yb) in zip(pts, pts[1:]):
                self.pdf.line(xa, ya, xb, yb, line[1], 1.6)
            for xa, ya in pts:
                self.pdf.rect(xa - 2, ya - 2, 4, 4, line[1])
        self.y = top + h + 22

    def progress(self, x: float, y: float, w: float, p: float | None) -> None:
        self.pdf.rect(x, y, w, 5, "#e6e9ed")
        if p:
            self.pdf.rect(x, y, w * max(0.0, min(p, 100.0)) / 100, 5,
                          POS if p >= 100 else ACCENT)


def render_pdf(rep: dict) -> bytes:
    """Met en page le rapport (dict de build_report) → octets PDF."""
    year = rep["year"]
    title = f"Bilan patrimonial {year}"
    pdf = Pdf(title=title)
    f = Flow(pdf, f"Patrimony · {title}")
    rv, fl, fe = rep["review"], rep["flows"], rep["fees"]

    period_s = f"du {_date_fr(rep['start'])} au {_date_fr(rep['end'])}"
    if rep["partial"]:
        period_s += " (année en cours)"
    scope_s = {"family": "vue famille", "member": "membre consulté"}.get(rep["scope"], "")
    who = ", ".join(rep["members"])
    sub = f"Période {period_s}. Périmètre : {who}" + (f" ({scope_s})" if scope_s else "") + "."
    sub += f" Montants en euros. Édité le {_date_fr(rep['generated'])}"
    sub += f" par Patrimony {rep['version']}." if rep["version"] else "."
    f.h1(title, sub)

    # ---------------------------------------------------------------- 1. bilan
    f.h2("1. Bilan de l'année")
    end_lbl = "aujourd'hui" if rep["partial"] else f"au 31/12/{year}"
    f.kpis([
        (f"Patrimoine net au 31/12/{year - 1}", eur(rv["net_start"]), "", INK),
        (f"Patrimoine net {end_lbl}", eur(rv["net_end"]), "", INK),
        ("Variation sur l'année", eur(rv["delta"], True), pct(rv["delta_pct"], True),
         _col(rv["delta"])),
        ("Actifs / dettes en fin de période", eur(rv["assets_end"]),
         "dettes : " + eur(rv["debts_end"]), INK),
    ])
    f.h3("D'où vient la variation", 150)
    items = [(DRIVER_LABELS[k], rv["drivers"][k]) for k in DRIVERS
             if round(rv["drivers"][k]) or k in ("market", "deposits")]
    items.append(("Variation totale", rv["delta"], True))
    f.hbars(items)
    f.para("Versements = argent ajouté sur les comptes suivis ; retraits et dépenses le "
           "font baisser ; revenus = dividendes, intérêts, loyers encaissés ; effet marché "
           "= variation des prix ; dettes = capital remboursé (positif) ou nouvel emprunt "
           "(négatif). La somme des postes est égale à la variation du patrimoine net.")
    ux = rv["unexplained"]
    if ux["accounts"]:
        f.para(f"Variation inexpliquée : {eur(ux['amount'], True)}"
               + (f" ({pct(ux['share_pct'])} des mouvements)" if ux["share_pct"] else "")
               + ". Les données ne permettent pas de l'attribuer ; comptes à vérifier : "
               + "; ".join(f"{u['name']} {eur(u['amount'], True)} ("
                           + ", ".join(UNX_REASONS.get(r, r) for r in u["reasons"]) + ")"
                           for u in ux["accounts"][:6]) + ".", color=WARN)

    if rv["classes"]:
        f.h3("Répartition par classe d'actifs", 80)
        rows, cc = [], []
        for c in rv["classes"]:
            rows.append([c["label"], eur(c["start"]), eur(c["end"]), eur(c["delta"], True),
                         pct(c["share_pct"])])
            cc.append([None, None, None, _col(c["delta"]), None])
        t_start = sum(c["start"] for c in rv["classes"])
        t_end = sum(c["end"] for c in rv["classes"])
        f.table([("Classe", 3, "l"), (f"31/12/{year - 1}", 2, "r"),
                 ("Fin de période", 2, "r"), ("Variation", 2, "r"), ("Part", 1.2, "r")],
                rows, total=["Total des actifs", eur(t_start), eur(t_end),
                             eur(t_end - t_start, True), "100,0\xa0%"], colors=cc)

    f.h3("Patrimoine net en fin de mois", 190)
    f.vbars([m["label"] for m in rv["monthly"]],
            [("Patrimoine net", "#54aeff", [m["net"] for m in rv["monthly"]])], height=150)
    f.h3("Mois par mois", 120)
    rows, cc = [], []
    for m in rv["monthly"]:
        rows.append([MONTHS_FR[int(m["ym"][5:7]) - 1].capitalize(), eur(m["net"]),
                     eur(m["delta"], True), eur(m["flows"], True), eur(m["income"], True),
                     eur(m["market"], True), eur(m["debt"], True)])
        cc.append([None, None, _col(m["delta"]), None, None, _col(m["market"]), None])
    d = rv["drivers"]
    f.table([("Mois", 1.6, "l"), ("Net fin de mois", 2, "r"), ("Variation", 1.8, "r"),
             ("Flux nets", 1.8, "r"), ("Revenus", 1.6, "r"), ("Marché + change", 1.9, "r"),
             ("Dettes", 1.6, "r")], rows,
            total=["Année", eur(rv["net_end"]), eur(rv["delta"], True),
                   eur(d["deposits"] + d["withdrawals"] + d["expenses"], True),
                   eur(d["income"], True), eur(d["market"] + d["fx"], True),
                   eur(d["debt"], True)], colors=cc, size=8)
    f.para("Flux nets = versements − retraits − dépenses. La variation inexpliquée n'apparaît "
           "que dans la variation totale du mois.", size=8)

    if rv["gains"] or rv["losses"]:
        f.h3("Comptes qui ont le plus bougé (effet marché + change)", 80)
        rows, cc = [], []
        for m in rv["gains"] + rv["losses"]:
            rows.append([m["name"], CLASS_META.get(m["cls"], {}).get("label", m["cls"]),
                         eur(m["net_flows"], True), eur(m["income"], True),
                         eur(m["perf"], True)])
            cc.append([None, MUTED, None, None, _col(m["perf"])])
        f.table([("Compte", 3, "l"), ("Classe", 2.4, "l"), ("Flux nets", 1.7, "r"),
                 ("Revenus", 1.5, "r"), ("Marché", 1.7, "r")], rows, colors=cc)

    # ---------------------------------------------------------------- 2. flux
    f.new_page()
    f.h2("2. Flux du foyer")
    f.kpis([
        ("Revenus perçus", eur(fl["income_total"]), "", _col(fl["income_total"])),
        ("Dépenses", eur(fl["expenses_total"]), "", NEG if fl["expenses_total"] else MUTED),
        ("Revenus − dépenses", eur(fl["savings"], True),
         ("taux d'épargne : " + pct(fl["savings_rate_pct"])) if fl["savings_rate_pct"] is not None
         else "", _col(fl["savings"])),
        ("Épargne investie", eur(fl["invested_total"], True), "versements − retraits",
         _col(fl["invested_total"])),
    ])
    if any(fl["income"]) or any(fl["expenses"]) or any(fl["invested"]):
        f.vbars(fl["labels"], [("Revenus", "#4ac26b", fl["income"]),
                               ("Dépenses", "#ff8182", fl["expenses"]),
                               ("Épargne investie", "#54aeff", fl["invested"])], height=150)
        rows = [[lbl, eur(i), eur(e), eur(i - e, True), eur(v, True)]
                for lbl, i, e, v in zip(fl["labels"], fl["income"], fl["expenses"],
                                        fl["invested"])]
        cc = [[None, None, None, _col(i - e), None]
              for i, e in zip(fl["income"], fl["expenses"])]
        f.table([("Mois", 1.5, "l"), ("Revenus", 2, "r"), ("Dépenses", 2, "r"),
                 ("Revenus − dépenses", 2.2, "r"), ("Épargne investie", 2.2, "r")], rows,
                total=["Année", eur(fl["income_total"]), eur(fl["expenses_total"]),
                       eur(fl["savings"], True), eur(fl["invested_total"], True)], colors=cc)
    else:
        f.para("Aucune opération de revenu, de dépense ou de versement saisie sur la période.")
    if len(fl["members"]) > 1:
        f.h3("Par membre", 60)
        f.table([("Membre", 3, "l"), ("Revenus", 2, "r"), ("Dépenses", 2, "r"),
                 ("Épargne investie", 2, "r")],
                [[m["name"], eur(m["income"]), eur(m["expenses"]), eur(m["invested"], True)]
                 for m in fl["members"]])
    f.para("Opérations saisies (revenus, dépenses, versements et retraits), converties en euros. "
           "Les mensualités de crédit ne sont comptées que si elles sont saisies comme dépenses.",
           size=8)

    # ---------------------------------------------------------------- 3. frais
    f.h2("3. Frais", 160)
    k = fe["kpis"]
    f.kpis([
        ("Coût annuel des frais", eur(k["annual"]), f"soit {eur(k['monthly'])} / mois",
         NEG if k["annual"] else MUTED),
        ("Taux moyen des frais", pct(k["rate_pct"]),
         "sur " + eur(k["fee_value"]) + " d'encours", INK),
        ("Frais constatés (12 mois)", eur(k["observed_12m"]), "opérations saisies", INK),
        (f"Manque à gagner sur {fe['years']} ans", eur(k["shortfall"]),
         f"rendement brut {pct(fe['return_pct'])}", WARN),
    ])
    if fe["categories"]:
        f.h3("Par nature", 60)
        f.hbars([(c["label"], -c["amount"]) for c in fe["categories"]], label_w=170)
    if fe["accounts"]:
        f.h3("Par compte", 60)
        rows, cc = [], []
        for a in fe["accounts"]:
            rate = ", ".join(x for x in (
                (pct(a["fees_pct"]) + " gestion") if a["fees_pct"] else "",
                (pct(a["fund_fees_pct"]) + " supports") if a["fund_fees_pct"] else "",
                (eur(a["fixed_fees"]) + " fixes") if a["fixed_fees"] else "") if x) or "—"
            rows.append([a["name"], eur(a["value"]), rate, eur(a["observed_12m"]),
                         eur(a["annual"]), pct(a["rate_pct"])])
            lvl = a.get("level")
            cc.append([None, None, MUTED, None, None,
                       NEG if lvl == "high" else (POS if lvl == "low" else None)])
        f.table([("Compte", 2.8, "l"), ("Encours", 1.6, "r"), ("Taux saisis", 2.8, "l"),
                 ("Constatés 12 m.", 1.6, "r"), ("Coût annuel", 1.6, "r"),
                 ("Taux", 1.1, "r")], rows, colors=cc, size=8)
    else:
        f.para("Aucun frais saisi ni constaté : renseignez les taux de vos comptes dans la page "
               "Frais pour les voir ici.")
    f.para(f"Coût annuel = encours × (gestion + supports) + frais fixes + frais constatés sur "
           f"les 12 derniers mois, aux taux saisis aujourd'hui. Repères : moins de "
           f"{pct(fe['thresholds']['low'])} = frais bas, plus de {pct(fe['thresholds']['high'])}"
           f" = frais élevés. Manque à gagner = écart de valeur à {fe['years']} ans avec et "
           f"sans frais, intérêts composés compris, sans nouveaux versements.", size=8)

    # ---------------------------------------------------------------- 4. objectifs
    f.h2("4. Objectifs", 120)
    goals = rep["goals"]
    if not goals:
        f.para("Aucun objectif suivi. Créez-en dans la page Objectifs (achat immobilier, "
               "épargne de précaution, indépendance financière…).")
    for g in goals:
        f.ensure(58)
        x0, w = f.x0, f.w
        pdf.rect(x0, f.y, w, 50, None, LINE)
        pdf.text(x0 + 10, f.y + 15, fit(g["name"], w * 0.55, 10.5, True), 10.5, True, INK)
        st = GOAL_STATUS.get(g["status"], g["status"])
        stc = {"reached": POS, "on_track": POS, "behind": NEG}.get(g["status"], MUTED)
        pdf.text(x0 + w - 10, f.y + 15, st, 9, True, stc, "right")
        line2 = GOAL_KIND.get(g["kind"], g["kind"])
        if g["target_date"]:
            line2 += f" · échéance {_date_fr(g['target_date'])}"
        pdf.text(x0 + 10, f.y + 27, line2, 8, color=MUTED)
        f.progress(x0 + 10, f.y + 33, w * 0.5, g["progress_pct"])
        pdf.text(x0 + 10 + w * 0.5 + 6, f.y + 38,
                 f"{eur(g['current'])} / {eur(g['target'])}  ({pct(g['progress_pct'])})",
                 8.5, True, INK)
        right = []
        if g["required_month"] is not None and g["status"] not in ("reached",):
            right.append(f"versement nécessaire : {eur(g['required_month'])} / mois")
        if g["pace_month"] is not None:
            right.append(f"rythme observé : {eur(g['pace_month'], True)} / mois")
        if right:
            pdf.text(x0 + w - 10, f.y + 27, " · ".join(right), 8, color=MUTED, align="right")
        f.y += 58
    if goals:
        f.para("Valeurs et projections indicatives, calculées à la fin de la période avec les "
               "hypothèses de chaque objectif.", size=8)

    # ------------------------------------------------- 5. origine et fiabilité
    f.h2("5. Origine et fiabilité des chiffres", 120)
    da = rep["data"]
    n = da["counts"]
    if da["classes"]:
        f.para((f"{pct(da['score'])} de la valeur vient de comptes à jour" if da["score"] is not None
                else "Aucune valeur connue") + f" en fin de période ({n['ok']} sur {n['total']}). "
               "Chaque compte garde sa dernière valeur connue tant qu'elle n'est pas mise à jour.")
        rows, cc = [], []
        for c in da["classes"]:
            org = " + ".join(x for x in (f"{c['auto']} automatique(s)" if c["auto"] else "",
                                         f"{c['manual']} saisi(s)" if c["manual"] else "") if x)
            rows.append([c["label"], eur(c["value"]), org,
                         _date_fr(c["oldest"]) if c["oldest"] else "—",
                         str(c["todo"]) if c["todo"] else "—"])
            cc.append([None, None, MUTED, None, WARN if c["todo"] else MUTED])
        f.table([("Classe", 2.6, "l"), ("Valeur", 1.5, "r"), ("Comptes", 2.7, "l"),
                 ("Valeur la plus ancienne", 2.3, "l"), ("À vérifier", 1.1, "r")], rows, colors=cc)
    if da["todo"]:
        more = len(da["todo"]) - 8
        f.para("Comptes à vérifier : " + "; ".join(
            t["name"] + " (" + ", ".join(
                ([_date_fr(t["last_date"])] if t["last_date"] else [])
                + [ISSUES[i] for i in t["issues"]]) + ")" for t in da["todo"][:8])
            + (f"; et {more} autre(s)" if more > 0 else "") + ".", color=WARN)
    if da["declared_loans"]:
        f.para("Crédits sans échéancier calculable, comptés à leur restant dû déclaré : "
               + ", ".join(da["declared_loans"]) + ".", size=8)
    cr = da["cross"]
    if cr and abs(cr["debts"]["gap"]) >= 1:
        f.para(f"Dettes : {eur(cr['debts']['schedule'])} ici, selon l'échéancier des crédits ; "
               f"{eur(cr['debts']['declared'])} au Tableau de bord, selon le restant dû déclaré. "
               f"Le patrimoine net y est donc de {eur(cr['net']['dashboard'])}.")
    est = {e["code"]: e for e in da["estimates"]}
    f.h3("Estimations et limites", 40)
    lim = []
    if "cf_loss" in est:
        e = est["cf_loss"]
        lim.append(f"Crowdfunding : {e['count']} projet(s) en retard, comptés ici à leur valeur "
                   f"entière. Perte probable estimée à {eur(e['amount'])}, non déduite, selon des "
                   "taux de " + " / ".join(f"{r:g}".replace(".", ",") for r in e["rates"])
                   + " % (moins de 6 mois, 6 à 12, 12 à 24, plus de 24 mois de retard). "
                   + ("Ces taux de départ sont arbitraires." if e["default_rates"]
                      else "Ces taux sont vos hypothèses."))
    lim.append("Impôts : aucun impôt futur ou latent n'est déduit dans ce document."
               + (" La page Fiscalité les estime, avec des règles au statut incertain : "
                  + "; ".join(TAX_NOTICES.get(x, x) for x in est["tax"]["notices"]) + "."
                  if est.get("tax", {}).get("notices") else ""))
    if "property" in est:
        lim.append("Immobilier : valeurs saisies à la main, sans expertise ni frais de vente.")
    if "crypto_cost" in est:
        lim.append("Crypto : le coût d'achat est reconstitué à partir des transferts et des cours "
                   "du jour ; un échange entre jetons le remet au cours du jour.")
    lim.append("Objectifs et manque à gagner des frais : projections à rendement constant, "
               "pas des prévisions.")
    for x in lim:
        f.para("• " + x, size=8.5)

    # ---------------------------------------------------------------- notes
    f.h3("Notes", 30)
    notes = []
    if rep["fx_missing"]:
        notes.append("Exclus faute de taux de change : " + ", ".join(rep["fx_missing"]) + ".")
    if rep["partial"]:
        notes.append("Année en cours : les valorisations du mois courant ne sont peut-être pas "
                     "toutes saisies.")
    notes.append("Document établi à partir des données saisies dans Patrimony. Chiffres donnés de "
                 "bonne foi, sans garantie ; ceci n'est ni un conseil financier ni un conseil "
                 "fiscal.")
    for n in notes:
        f.para(n, size=8)

    # pied de page (numérotation n / total)
    total = pdf.page_no
    for i in range(total):
        yb = PAGE_H - MARGIN + 6
        pdf.line(MARGIN, yb - 12, PAGE_W - MARGIN, yb - 12, LINE, page=i)
        pdf.text(MARGIN, yb, f"Patrimony · {title}", 7.5, color=MUTED, page=i)
        pdf.text(PAGE_W - MARGIN, yb, f"Page {i + 1} / {total}", 7.5, color=MUTED,
                 align="right", page=i)
    return pdf.output()


def filename(year: int) -> str:
    return f"patrimony-bilan-{year}.pdf"

