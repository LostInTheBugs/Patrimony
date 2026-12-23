"""simulations — routes extraites de src/app.py a l'identique (etape 12, refactor P3g).
Decorateurs @app -> @router ; corps inchanges. 5 routes : /api/sim/project,
/api/sim/rente, /api/fire/simulate, /api/fire/montecarlo, /api/tax-estimate.
_yahoo_chart (monte-carle) est resolu dans CE module : les tests qui le
patchent doivent viser src.routes.simulations (cf. tests/test_mc.py)."""

from datetime import date, datetime

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from src import fire, mc, sim
from src.db import db
from src.routes.family import _latest_valuations, _txn_summary
from src.routes.system import _get_settings
from src.security import _audit, _need
from src.services.quotes import _yahoo_chart
from src.tax import TaxInput
from src.tax import compute as tax_compute
from src.tax.rules import get_ruleset, ruleset_or_latest


router = APIRouter()

@router.get("/api/sim/project")
async def sim_project(request: Request,
                      principal: float = -1, pmt_month: float = 0,
                      return_pct: float = -1, inflation_pct: float = -1,
                      years: int = 20):
    """Projection classique — intérêts composés mensuels + versement constant
    (v2026.09.064, moteur pur src/sim). Défauts rendement/inflation = settings
    fire_*. Réponse en années civiles (year0 = année courante)."""
    u = _need(request)
    conn = db()
    try:
        st = _get_settings(conn, u["username"])
    finally:
        conn.close()
    r_pct = return_pct if return_pct >= 0 else st["fire_return"]
    i_pct = inflation_pct if inflation_pct >= 0 else st["fire_inflation"]
    if principal < 0 or pmt_month < 0:
        return JSONResponse({"detail": "Montants invalides (>= 0 attendus)"}, status_code=400)
    if not (-5 <= r_pct <= 25 and 0 <= i_pct <= 15):
        return JSONResponse({"detail": "Paramètres hors plage (rendement -5..25, inflation 0..15)"}, status_code=400)
    if not (1 <= years <= 60):
        return JSONResponse({"detail": "Horizon invalide (1-60 ans)"}, status_code=400)
    out = sim.project(principal, pmt_month, r_pct, i_pct, years)
    year0 = datetime.now().year
    out["labels"] = [year0 + t for t in out["labels"]]
    out["year0"] = year0
    return out


@router.get("/api/sim/rente")
async def sim_rente(request: Request,
                    principal: float = -1, mode: str = "years",
                    return_pct: float = -1, inflation_pct: float = -1,
                    years: int = 0, swr_pct: float = -1):
    """Rente mensuelle potentielle d'un capital (v2026.09.064, src/sim).
    mode = years (rente certaine : capital épuisé au terme) | life (retrait du
    taux soutenable) | perp (intérêts seuls, capital intact). Années civiles."""
    u = _need(request)
    conn = db()
    try:
        st = _get_settings(conn, u["username"])
    finally:
        conn.close()
    r_pct = return_pct if return_pct >= 0 else st["fire_return"]
    i_pct = inflation_pct if inflation_pct >= 0 else st["fire_inflation"]
    s_pct = swr_pct if swr_pct > 0 else st["fire_swr"]
    if principal < 0:
        return JSONResponse({"detail": "Montants invalides (>= 0 attendus)"}, status_code=400)
    if mode not in ("years", "life", "perp"):
        return JSONResponse({"detail": "Mode invalide (years|life|perp)"}, status_code=400)
    if not (-5 <= r_pct <= 25 and 0 <= i_pct <= 15 and 0 < s_pct <= 25):
        return JSONResponse({"detail": "Paramètres hors plage (rendement -5..25, inflation 0..15, retrait 0..25)"}, status_code=400)
    if years == 0:
        years = 25 if mode == "years" else 30
    if not (1 <= years <= 60):
        return JSONResponse({"detail": "Horizon invalide (1-60 ans)"}, status_code=400)
    out = sim.rente(principal, mode, r_pct, i_pct, years, s_pct)
    year0 = datetime.now().year
    out["labels"] = [year0 + t for t in range(len(out["capital"]))]
    out["year0"] = year0
    return out


@router.get("/api/fire/simulate")
async def fire_simulate(request: Request,
                        principal: float = -1, savings_month: float = -1,
                        expenses_month: float = -1, pension_month: float = 0,
                        return_pct: float = -1, inflation_pct: float = -1,
                        swr_pct: float = -1, max_years: int = 70):
    """Simulation FIRE déterministe (v2026.09.034) — moteur pur src/fire.
    Les défauts (return/inflation/swr) viennent des settings du membre
    (clés fire_*, réglables et persistées comme les hypothèses fiscales).
    Montants MENSUELS en entrée (×12 pour le moteur annuel). Réponse en
    années civiles à partir de l'année courante + sensibilité ±2 pts."""
    u = _need(request)
    conn = db()
    try:
        st = _get_settings(conn, u["username"])
    finally:
        conn.close()
    r_pct = return_pct if return_pct >= 0 else st["fire_return"]
    i_pct = inflation_pct if inflation_pct >= 0 else st["fire_inflation"]
    s_pct = swr_pct if swr_pct >= 0 else st["fire_swr"]
    if principal < 0 or savings_month < 0 or expenses_month < 0 or pension_month < 0:
        return JSONResponse({"detail": "Montants invalides (>= 0 attendus)"}, status_code=400)
    if not (-5 <= r_pct <= 25 and 0 <= i_pct <= 15 and 0 < s_pct <= 25):
        return JSONResponse({"detail": "Paramètres hors plage (rendement -5..25, inflation 0..15, retrait 0..25)"}, status_code=400)
    if not (0 < max_years <= 100):
        return JSONResponse({"detail": "Horizon invalide (1-100 ans)"}, status_code=400)
    out = fire.simulate(principal, savings_month * 12, expenses_month * 12,
                        pension_month * 12, r_pct, i_pct, s_pct, max_years)
    year0 = datetime.now().year
    res = {
        "year0": year0,
        "fire": None if out["fire"] is None else {
            "year": year0 + out["fire"]["t"], "t": out["fire"]["t"],
            "capital": out["fire"]["capital"],
        },
        "exhausted": out["exhausted"], "retired": out["retired"],
        "real_return_pct": out["real_return_pct"],
        "net_expenses_year0": out["net_expenses_year0"],
        "rows": [{"year": year0 + r_["t"], "t": r_["t"], "capital": r_["capital"],
                  "target": r_["target"], "retired": r_["retired"]} for r_ in out["rows"]],
        "sensitivity": [{"return_pct": s_["return_pct"],
                         "year": None if s_["fire_t"] is None else year0 + s_["fire_t"]}
                        for s_ in fire.sensitivity(principal, savings_month * 12,
                                                   expenses_month * 12, pension_month * 12,
                                                   r_pct, i_pct, s_pct, max_years=max_years)],
    }
    return res


@router.get("/api/fire/montecarlo")
async def fire_montecarlo(request: Request,
                          principal: float = -1, savings_month: float = -1,
                          expenses_month: float = -1, pension_month: float = 0,
                          return_pct: float = -1, inflation_pct: float = -1,
                          swr_pct: float = -1, max_years: int = 70,
                          n_sims: int = 2000, seed: int = -1,
                          index: str = "iwda"):
    """Monte-Carlo FIRE par bootstrap (v2026.09.042, design Fred 2026-09-07) :
    même contrat que /api/fire/simulate (montants mensuels, plages, défauts
    fire_*) mais le rendement constant est remplacé par des rendements
    annuels réels tirés d'une série mensuelle longue (défaut : ETF monde
    IWDA.L, profondeur maximale Yahoo, cache index_levels sous la clé
    réservée 'mc:<key>' — invisible du comparateur de benchmarks). Sortie :
    taux de réussite par horizon (capital jamais <= 0), capital médian à
    l'horizon final, année médiane d'épuisement."""
    u = _need(request)
    conn = db()
    try:
        st = _get_settings(conn, u["username"])
        r_pct = return_pct if return_pct >= 0 else st["fire_return"]
        i_pct = inflation_pct if inflation_pct >= 0 else st["fire_inflation"]
        s_pct = swr_pct if swr_pct >= 0 else st["fire_swr"]
        bench_row = conn.execute(
            "SELECT key, name, symbol FROM benchmarks WHERE key=?", (index,)
        ).fetchone()
    finally:
        conn.close()
    if principal < 0 or savings_month < 0 or expenses_month < 0 or pension_month < 0:
        return JSONResponse({"detail": "Montants invalides (>= 0 attendus)"}, status_code=400)
    if not (-5 <= r_pct <= 25 and 0 <= i_pct <= 15 and 0 < s_pct <= 25):
        return JSONResponse({"detail": "Paramètres hors plage (rendement -5..25, inflation 0..15, retrait 0..25)"}, status_code=400)
    if not (0 < max_years <= 100):
        return JSONResponse({"detail": "Horizon invalide (1-100 ans)"}, status_code=400)
    if not (100 <= n_sims <= 5000):
        return JSONResponse({"detail": "n_sims invalide (100-5000)"}, status_code=400)
    if bench_row is None or not (bench_row["symbol"] or ""):
        return JSONResponse({"detail": "Indice inconnu (sp500|nasdaq|iwda|stoxx|cac)"}, status_code=400)
    mkey = "mc:" + bench_row["key"]
    yahoo = bench_row["symbol"]
    today = date.today()
    # 1) série longue en cache (clé réservée mc:<key>)
    conn = db()
    try:
        rows = conn.execute(
            "SELECT ym, level FROM index_levels WHERE key=? ORDER BY ym", (mkey,)
        ).fetchall()
    finally:
        conn.close()
    levels = {r["ym"]: r["level"] for r in rows}
    # dernier point dans les 3 derniers mois ? premier point >= 15 ans en arrière ?
    ym_now = today.year * 12 + today.month
    recent = any((int(ym[:4]) * 12 + int(ym[5:7])) >= ym_now - 3 for ym in levels)
    first_ok = any(ym <= f"{today.year - 15:04d}-12" for ym in levels)
    if not levels or not recent or not first_ok:
        # fetch profond (range max = profondeur réelle de l'ETF) dans le threadpool
        chart = await run_in_threadpool(_yahoo_chart, yahoo, "max", "1mo")
        if chart and chart.get("points"):
            conn = db()
            try:
                for dstr, close in chart["points"]:
                    if len(dstr) >= 7 and close is not None:
                        conn.execute(
                            "INSERT OR REPLACE INTO index_levels (key, ym, level) VALUES (?,?,?)",
                            (mkey, dstr[:7], close),
                        )
                conn.commit()
            finally:
                conn.close()
            levels = {dstr[:7]: close for dstr, close in chart["points"] if close is not None}
    blocks = mc.make_blocks(levels)
    if len(blocks) < 5:
        return JSONResponse(
            {"detail": "Série de rendements indisponible (réseau ou profondeur) — réessayez plus tard"},
            status_code=502,
        )
    shallow = len(blocks) < 60  # < ~6 ans de fenêtres : résultats indicatifs
    seed_used = seed if seed >= 0 else None
    res = await run_in_threadpool(
        mc.simulate, principal, savings_month * 12, expenses_month * 12,
        pension_month * 12, r_pct, i_pct, s_pct, max_years, blocks,
        n_sims, seed_used,
    )
    _audit(u["username"], "Monte-Carlo FIRE", f"{n_sims} sims x {max_years} ans "
           f"({bench_row['key']}, {len(blocks)} blocs)")
    year0 = datetime.now().year
    return {
        "year0": year0,
        "index": bench_row["key"], "index_name": bench_row["name"],
        "shallow": shallow,
        "series": {"months": len(levels), "blocks": len(blocks)},
        "n_sims": res["n_sims"], "seed_used": res["seed_used"],
        "horizons": [{"year": year0 + h["t"], "t": h["t"], "success_pct": h["success_pct"]}
                     for h in res["horizons"]],
        "p50_capital_end": res["p50_capital_end"],
        "median_exhaustion_t": res["median_exhaustion_t"],
        "exhausted_pct": res["exhausted_pct"],
    }


@router.get("/api/tax-estimate")
async def tax_estimate(account_id: int, request: Request, year: int = 0,
                       opt: str = "", sub: int = -1):
    """Estimation fiscale « si liquidation aujourd'hui » d'un actif
    (v2026.09.031) : appelle le moteur PUR src/tax (règles FR/LU versionnées)
    avec le profil de l'actif — coût effectif, dernière valorisation,
    date d'ouverture, enveloppe, pays fiscal. Réponse = breakdown complet
    (lignes à ids de règles auditable, warnings/assumptions explicites).
    v2026.09.032 : les hypothèses du foyer viennent des settings du membre
    (GET/PUT /api/settings) ; opt=2op|3cn et sub=0|1 surchargent la
    simulation pour CET appel (options barème / détention substantielle LU).
    2026.12.046 : sans ``year``, l'année en cours, avec repli signalé sur les
    dernières règles connues si elle n'en a pas encore."""
    u = _need(request)
    conn = db()
    try:
        row = conn.execute(
            "SELECT * FROM accounts WHERE id=? AND owner=?",
            (account_id, u["username"]),
        ).fetchone()
        if row is None:
            return JSONResponse({"detail": "Actif introuvable"}, status_code=404)
        if not (row["tax_country"] or "").strip():
            return JSONResponse(
                {"detail": "Pays fiscal non renseigné — définissez-le dans l'actif"},
                status_code=400,
            )
        latest = _latest_valuations(conn).get(account_id)
        if latest is None:
            return JSONResponse(
                {"detail": "Aucune valorisation — impossible d'estimer"},
                status_code=400,
            )
        cost = row["cost_basis"] or 0.0
        txn = _txn_summary(conn).get(account_id)
        if txn and txn["has_tx"]:
            cost = txn["cost"]
        s = _get_settings(conn, u["username"])
        if opt not in ("", "2op", "3cn"):
            return JSONResponse({"detail": "Option invalide (2op|3cn)"}, status_code=400)
        country = (row["tax_country"] or "").strip().lower()
        fallback, wanted = False, year or date.today().year
        if not year:
            _rules, year, fallback = ruleset_or_latest(country, wanted)
        try:
            res = tax_compute(TaxInput(
                country=country,
                asset_class=row["asset_class"],
                wrapper=row["wrapper"] or "",
                open_date=row["open_date"] or "",
                acquisition_cost=round(cost, 2),
                current_value=round(latest["value"], 2),
                year=year,
                tmi_lu=s["tax_tmi_lu"] / 100.0,
                tmi_fr=s["tax_tmi_fr"] / 100.0,
                married=bool(s["tax_married"]),
                av_primes_under_150k=bool(s["tax_av_150k"]),
                substantial_holding=(bool(sub) if sub in (0, 1)
                                     else bool(s["tax_substantial"])),
                progressive=opt,
            ))
        except KeyError as exc:  # année fiscale non versionnée
            return JSONResponse({"detail": str(exc)}, status_code=400)
        out = {
            "account_id": account_id,
            "currency": row["currency"] or "EUR",
            "regime": res.regime,
            "ruleset_version": res.ruleset_version,
            "gross_gain": res.gross_gain,
            "losses_applied": res.losses_applied,
            "taxable_gain": res.taxable_gain,
            "income_tax": res.income_tax,
            "social_contributions": res.social_contributions,
            "extra_tax": res.extra_tax,
            "estimated_net_gain": res.estimated_net_gain,
            "lines": [{"id": l.id, "kind": l.kind, "amount": l.amount,
                       "pct": l.pct} for l in res.lines],
            "warnings": list(res.warnings),
            "assumptions": list(res.assumptions),
        }
        notice = get_ruleset(country, year).get("notice")
        if notice:
            out["warnings"].append(notice)
        if fallback:
            out["warnings"].append("RULESET_FALLBACK")
        if row["currency"] not in (None, "EUR"):
            # estimation en devise native : la conversion fiscale réelle des
            # opérations historiques s'opère au taux de chaque date
            out["warnings"].insert(0, "FX_DEVISE_NON_EUR")
        return out
    finally:
        conn.close()