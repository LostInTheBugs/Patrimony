import contextvars
import sqlite3
from datetime import date, datetime, timezone

from fastapi import APIRouter, Request
from starlette.concurrency import run_in_threadpool

from src import bench, fx
from src.config import CRYPTO_AUTO_CLASSES, FX_SUPPORTED, YAHOO_UA
from src.db import db
from src.routes.accounts import _pos_quote_eur, _positions_payload
from src.routes.family import _latest_valuations, _txn_summary
from src.security import _need, _owner_clause, _visible_owners
from src.services.quotes import _yahoo_chart, fetch_quote


router = APIRouter()

# ---------------------------------------------------------------- investissements (v2026.09.054)
# Pages « 📈 Actions » (PEA/CTO) & « 🛡️ Assurance vie » — aucun changement de
# schéma : tout est lu depuis accounts/positions/dividend_events/prices/
# transactions/valuations. La VALEUR d'un compte reste sa dernière
# valorisation (source de vérité, comme le dashboard) ; les lignes titres
# sont une décomposition informative (cours = cache `prices`, jamais réseau
# au rendu).

def _inv_flows(conn: sqlite3.Connection, owners: list[str],
               wrappers: tuple[str, ...]) -> dict[int, dict]:
    """Flux par compte (deposits/income in, withdrawals out, retraits YTD)
    + dividendes enregistrés (total & YTD) — scope owners + wrappers."""
    wc, args = _owner_clause(owners)
    wl = ",".join("?" * len(wrappers))
    out: dict[int, dict] = {}
    rows = conn.execute(
        f"SELECT t.account_id AS aid,"
        " COALESCE(SUM(CASE WHEN t.kind IN ('deposit','income')"
        " THEN t.amount ELSE 0 END),0) AS inflow,"
        " COALESCE(SUM(CASE WHEN t.kind='withdrawal' THEN t.amount ELSE 0 END),0)"
        " AS outflow,"
        " COALESCE(SUM(CASE WHEN t.kind='withdrawal' AND t.op_date>=?"
        " THEN t.amount ELSE 0 END),0) AS withdrawn_ytd"
        " FROM transactions t JOIN accounts a ON a.id=t.account_id"
        f" WHERE a.active=1 AND a.wrapper IN ({wl}) AND {wc}"
        " GROUP BY t.account_id",
        [date.today().strftime("%Y-01-01"), *wrappers, *args],
    ).fetchall()
    for r in rows:
        d = dict(r)
        d["dividends_total"] = d["dividends_ytd"] = 0.0
        out[r["aid"]] = d
    dyear = date.today().strftime("%Y-01-01")
    divs = conn.execute(
        f"SELECT a.id AS aid, d.ex_date, COALESCE(p.quantity,0) AS qty, d.per_share"
        " FROM dividend_events d JOIN positions p ON p.id=d.position_id"
        " JOIN accounts a ON a.id=p.account_id"
        f" WHERE a.active=1 AND a.wrapper IN ({wl}) AND {wc}",
        [*wrappers, *args],
    ).fetchall()
    for r in divs:
        amt = round((r["qty"] or 0) * (r["per_share"] or 0), 2)
        d = out.setdefault(r["aid"], {
            "inflow": 0.0, "outflow": 0.0, "withdrawn_ytd": 0.0,
            "dividends_total": 0.0, "dividends_ytd": 0.0})
        d["dividends_total"] = round(d["dividends_total"] + amt, 2)
        if r["ex_date"] >= dyear:
            d["dividends_ytd"] = round(d["dividends_ytd"] + amt, 2)
    return out


def _inv_row(conn: sqlite3.Connection, r: sqlite3.Row,
             latest: dict, txns: dict, flows: dict, fx_missing: list,
             with_positions: bool) -> dict | None:
    """Compte converti en EUR (mêmes règles que /api/summary) + lignes."""
    lv = latest.get(r["id"])
    today = date.today().isoformat()
    if lv is None or not fx.is_open(r, today):
        return None
    t = txns.get(r["id"])
    cost = t["cost"] if t else (r["cost_basis"] or 0.0)
    ccy = r["currency"] or "EUR"
    fxr = fx.lookup(conn, ccy, today, r["fx_override"])
    if fxr is None:
        fx_missing.append(r["name"])
        return None
    value_eur = lv["value"] / fxr["rate"] if ccy != "EUR" else lv["value"]
    cost_eur = cost / fxr["rate"] if (cost and ccy != "EUR") else cost
    fl = flows.get(r["id"]) or {}
    row = {
        "id": r["id"], "name": r["name"], "institution": r["institution"] or "",
        "currency": ccy, "open_date": r["open_date"],
        "value": round(value_eur, 2),
        "cost": round(cost_eur, 2) if cost_eur else None,
        "gain": None, "gain_pct": None,
        "last_val_date": lv["date"], "last_val_source": lv["source"],
        "inflow": round(fl.get("inflow", 0.0) / fxr["rate"], 2) if ccy != "EUR"
        else round(fl.get("inflow", 0.0), 2),
        "outflow": round(fl.get("outflow", 0.0) / fxr["rate"], 2) if ccy != "EUR"
        else round(fl.get("outflow", 0.0), 2),
        "withdrawn_ytd": round(fl.get("withdrawn_ytd", 0.0) / fxr["rate"], 2)
        if ccy != "EUR" else round(fl.get("withdrawn_ytd", 0.0), 2),
        "dividends_total": round(fl.get("dividends_total", 0.0) / fxr["rate"], 2)
        if ccy != "EUR" else round(fl.get("dividends_total", 0.0), 2),
        "dividends_ytd": round(fl.get("dividends_ytd", 0.0) / fxr["rate"], 2)
        if ccy != "EUR" else round(fl.get("dividends_ytd", 0.0), 2),
    }
    if row["cost"]:
        row["gain"] = round(value_eur - row["cost"], 2)
        row["gain_pct"] = round(row["gain"] / row["cost"] * 100, 2) \
            if row["cost"] else None
    if with_positions:
        row["positions"] = _positions_payload(conn, r["id"])
    return row


def _inv_totals(accounts: list[dict]) -> dict:
    value = round(sum(a["value"] for a in accounts), 2)
    cost = round(sum(a["cost"] or 0 for a in accounts), 2)
    # un compte sans coût connu n'entre pas dans le gain (il compterait à 100 %)
    gains = [a["gain"] for a in accounts if a["gain"] is not None]
    gain = round(sum(gains), 2) if gains else None
    return {
        "value": value, "cost": cost or None,
        "gain": gain,
        "gain_pct": round(gain / cost * 100, 2) if gain is not None and cost else None,
        "dividends_total": round(sum(a["dividends_total"] for a in accounts), 2),
        "dividends_ytd": round(sum(a["dividends_ytd"] for a in accounts), 2),
        "withdrawn_ytd": round(sum(a["withdrawn_ytd"] for a in accounts), 2),
        "count": len(accounts),
    }


@router.get("/api/actions/overview")
async def actions_overview(request: Request, family: int = 0, member: str = ""):
    u = _need(request)
    conn = db()
    owners = _visible_owners(conn, u, bool(family), member or None)
    latest = _latest_valuations(conn)
    txns = _txn_summary(conn)
    flows = _inv_flows(conn, owners, ("pea", "cto"))
    fx_missing: list[str] = []
    wrappers_out = []
    for key in ("pea", "cto"):
        accs = []
        rows = conn.execute(
            "SELECT * FROM accounts WHERE active=1 AND wrapper=?"
            " AND asset_class='bourse' AND owner IN (%s)" % ",".join("?" * len(owners)),
            [key, *owners]).fetchall()
        for r in rows:
            row = _inv_row(conn, r, latest, txns, flows, fx_missing, True)
            if row:
                accs.append(row)
        accs.sort(key=lambda a: a["value"], reverse=True)
        wrappers_out.append({
            "key": key, "label": "PEA" if key == "pea" else "CTO",
            "accounts": accs, **{k: v for k, v in _inv_totals(accs).items()
                                 if k != "count"},
        })
    all_accs = [a for w in wrappers_out for a in w["accounts"]]
    net = _inv_totals(all_accs)
    conn.close()
    return {"net": net, "wrappers": wrappers_out, "fx_missing": fx_missing}


@router.get("/api/av/overview")
async def av_overview(request: Request, family: int = 0, member: str = ""):
    u = _need(request)
    conn = db()
    owners = _visible_owners(conn, u, bool(family), member or None)
    latest = _latest_valuations(conn)
    txns = _txn_summary(conn)
    flows = _inv_flows(conn, owners, ("av",))
    fx_missing: list[str] = []
    contracts = []
    rows = conn.execute(
        "SELECT * FROM accounts WHERE active=1 AND wrapper='av'"
        " AND owner IN (%s)" % ",".join("?" * len(owners)),
        [*owners]).fetchall()
    for r in rows:
        row = _inv_row(conn, r, latest, txns, flows, fx_missing, False)
        if row:
            row["kind_funds"] = "euro" if r["asset_class"] == "epargne" else "uc"
            contracts.append(row)
    contracts.sort(key=lambda a: a["value"], reverse=True)
    net = _inv_totals(contracts)
    conn.close()
    return {"net": net, "contracts": contracts, "fx_missing": fx_missing}


@router.post("/api/actions/refresh")
async def actions_refresh(request: Request):
    """Cours frais (Yahoo, une fois par symbole) pour les LIGNES TITRES des
    PEA/CTO du scope → cache `prices` (jamais de valorisation auto ici :
    la valeur du compte reste celle de sa dernière valuation)."""
    u = _need(request)
    conn = db()
    owners = _visible_owners(conn, u, False, None)
    syms = [r["symbol"] for r in conn.execute(
        "SELECT DISTINCT p.symbol FROM positions p JOIN accounts a"
        " ON a.id=p.account_id WHERE p.active=1 AND a.active=1"
        " AND a.wrapper IN ('pea','cto') AND a.owner IN (%s)"
        % ",".join("?" * len(owners)), [*owners]).fetchall()]
    updated, failed = [], []

    async def one(symbol: str) -> None:
        q = await run_in_threadpool(fetch_quote, symbol, "bourse")
        if not q or not q.get("price"):
            failed.append({"symbol": symbol, "error": "cours introuvable"})
            return
        conn.execute(
            "INSERT OR REPLACE INTO prices (symbol, price, currency, ts)"
            " VALUES (?,?,?,?)",
            (symbol, q["price"], q.get("currency", ""),
             datetime.now(timezone.utc).isoformat()))
        conn.commit()
        updated.append({"symbol": symbol, "price": q["price"],
                        "currency": q.get("currency", "")})

    for s in sorted(syms):
        await one(s)
    conn.close()
    return {"updated": updated, "failed": failed}


# ---------------------------------------------------------------- évolution


# ---------------------------------------------------------------- divers


# ---------------------------------------------------------------- valorisation auto
@router.post("/api/refresh-prices")
async def refresh_prices(request: Request):
    u = _need(request)
    # réseau hors event loop ; le contexte (coffre ouvert) suit le thread
    ctx = contextvars.copy_context()
    return await run_in_threadpool(ctx.run, refresh_prices_for, u["username"])


def refresh_prices_for(username: str) -> dict:
    """Valorisation auto (cours frais → valorisation du jour) des comptes
    `valuation_mode='auto'` d'un utilisateur. Synchrone : appelée par la route
    (threadpool) et par la boucle d'automatisation (src/automation.py)."""
    conn = db()
    today = date.today().isoformat()
    status = []
    fx_tried = False

    def fetch_sym(symbol: str, asset_class: str) -> tuple[float | None, str | None]:
        """Cours frais → cache prices → EUR. Retourne (prix EUR, erreur)."""
        nonlocal fx_tried
        conn.commit()  # aucun verrou d'écriture pendant les appels réseau
        q = fetch_quote(symbol, asset_class)
        if not q:
            return None, "cours introuvable"
        conn.execute(
            "INSERT OR REPLACE INTO prices (symbol, price, currency, ts) VALUES (?,?,?,?)",
            (symbol, q["price"], q.get("currency", ""), datetime.now(timezone.utc).isoformat()),
        )
        conn.commit()
        ccy_q = q.get("currency") or "EUR"
        if ccy_q in ("", "EUR"):
            return q["price"], None
        fxr = fx.lookup(conn, ccy_q, today, None)
        if fx.is_stale(fxr, date.fromisoformat(today)) and not fx_tried:
            # taux manquant ou périmé (avant 2026.12.051, un vieux taux servait
            # indéfiniment) : un seul appel BCE, puis dernier taux connu
            fx_tried = True
            try:
                rates = fx.fetch_daily(YAHOO_UA)
                for cc2, day, rate in rates:
                    if cc2 in FX_SUPPORTED and day <= today:
                        conn.execute(
                            "INSERT OR REPLACE INTO fx_rates (ccy, rate_date, rate, source)"
                            " VALUES (?,?,?, 'ecb')", (cc2, day, rate),
                        )
                conn.commit()
                fxr = fx.lookup(conn, ccy_q, today, None)
            except Exception:
                pass
        if fxr is None:
            return None, "taux de change indisponible (BCE)"
        return q["price"] / fxr["rate"], None

    def chart_factor(symbol: str) -> float:
        """close (devise de cotation) → EUR : même conversion que le cours du
        jour (facteur prix_eur/prix brut lus dans le cache prices)."""
        r = conn.execute(
            "SELECT price, currency FROM prices WHERE symbol=? ORDER BY ts DESC LIMIT 1",
            (symbol,),
        ).fetchone()
        if r is None or (r["currency"] or "EUR") in ("", "EUR") or not r["price"]:
            return 1.0
        px = _pos_quote_eur(conn, symbol)
        return (px["price_eur"] / r["price"]) if px else 1.0

    def insert_today(aid: int, value: float) -> None:
        if value <= 0:
            return
        dup = conn.execute(
            "SELECT id, source FROM valuations WHERE account_id=? AND val_date=?", (aid, today)
        ).fetchone()
        if dup:
            # plusieurs passages par jour (automatisation) : la valeur auto du
            # jour suit le dernier cours ; une saisie manuelle n'est jamais écrasée
            if dup["source"] == "auto":
                conn.execute("UPDATE valuations SET value=? WHERE id=?", (value, dup["id"]))
        else:
            conn.execute(
                "INSERT INTO valuations (account_id, val_date, value, source) VALUES (?,?,?, 'auto')",
                (aid, today, value),
            )

    # --- actifs auto mono-symbole (crypto…) : chemin historique ---
    rows = conn.execute(
        "SELECT id, name, asset_class, symbol, quantity, open_date FROM accounts"
        " WHERE active=1 AND valuation_mode='auto' AND symbol<>''"
        " AND asset_class<>'bourse' AND owner=?", (username,)
    ).fetchall()
    for r in rows:
        price_eur, err = fetch_sym(r["symbol"], r["asset_class"])
        if err:
            status.append({"id": r["id"], "name": r["name"], "symbol": r["symbol"], "error": err})
            continue
        assert price_eur is not None
        value = round((r["quantity"] or 0) * price_eur, 2)
        nvals = conn.execute("SELECT COUNT(*) c FROM valuations WHERE account_id=?", (r["id"],)).fetchone()["c"]
        if nvals == 0 and r["asset_class"] not in CRYPTO_AUTO_CLASSES and r["open_date"]:
            years = max(1, min(10, date.today().year - date.fromisoformat(r["open_date"][:10]).year + 1))
            chart = _yahoo_chart(r["symbol"], f"{years}y", "1mo")
            if chart:
                f = chart_factor(r["symbol"])
                for dstr, close in chart["points"]:
                    ex = conn.execute(
                        "SELECT id FROM valuations WHERE account_id=? AND val_date=?", (r["id"], dstr)
                    ).fetchone()
                    if not ex:
                        conn.execute(
                            "INSERT INTO valuations (account_id, val_date, value, source) VALUES (?,?,?, 'auto')",
                            (r["id"], dstr, round((r["quantity"] or 0) * close * f, 2)),
                        )
        insert_today(r["id"], value)
        status.append({
            "id": r["id"], "name": r["name"], "symbol": r["symbol"],
            "price": round(price_eur, 4), "currency": "EUR", "value": value,
        })

    # --- comptes bourse : portefeuille multi-lignes (positions) ---
    baccs = conn.execute(
        "SELECT a.id, a.name, a.open_date FROM accounts a"
        " WHERE a.active=1 AND a.valuation_mode='auto' AND a.asset_class='bourse' AND a.owner=?",
        (username,),
    ).fetchall()
    if baccs:
        pos_rows = conn.execute(
            "SELECT p.* FROM positions p JOIN accounts a ON a.id=p.account_id"
            " WHERE p.active=1 AND a.asset_class='bourse' AND a.valuation_mode='auto'"
            " AND a.owner=?", (username,)
        ).fetchall()
        by_acc: dict[int, list] = {}
        for p in pos_rows:
            by_acc.setdefault(p["account_id"], []).append(p)
        quotes: dict[str, tuple[float | None, str | None]] = {}
        for s in sorted({p["symbol"] for p in pos_rows}):
            quotes[s] = fetch_sym(s, "bourse")
        for acc in baccs:
            aid, name = acc["id"], acc["name"]
            poss = by_acc.get(aid, [])
            if not poss:
                status.append({"id": aid, "name": name, "error": "portefeuille vide — ajoutez une ligne"})
                continue
            missing = next((p["symbol"] for p in poss if quotes[p["symbol"]][0] is None), None)
            if missing:
                status.append({"id": aid, "name": name, "symbol": missing,
                               "error": quotes[missing][1] or "cours introuvable"})
                continue
            pos_px = {s: (quotes[s][0] or 0.0) for s in quotes}
            value = round(sum((p["quantity"] or 0) * pos_px[p["symbol"]] for p in poss), 2)
            nvals = conn.execute("SELECT COUNT(*) c FROM valuations WHERE account_id=?", (aid,)).fetchone()["c"]
            if nvals == 0 and acc["open_date"]:
                years = max(1, min(10, date.today().year - date.fromisoformat(acc["open_date"][:10]).year + 1))
                charts: dict[str, dict] = {}
                for s in sorted({p["symbol"] for p in poss}):
                    ch = _yahoo_chart(s, f"{years}y", "1mo")
                    if ch and ch.get("points"):
                        charts[s] = {d: float(c) for d, c in ch["points"]}
                need = {p["symbol"] for p in poss}
                if charts and need.issubset(charts):
                    months = sorted(set.intersection(*[set(charts[s].keys()) for s in need]))
                    fct = {s: chart_factor(s) for s in need}
                    for dstr in months:
                        if dstr < acc["open_date"][:10]:
                            continue
                        mv = round(sum((p["quantity"] or 0) * charts[p["symbol"]][dstr] * fct[p["symbol"]]
                                       for p in poss), 2)
                        ex = conn.execute(
                            "SELECT id FROM valuations WHERE account_id=? AND val_date=?", (aid, dstr)
                        ).fetchone()
                        if not ex:
                            conn.execute(
                                "INSERT INTO valuations (account_id, val_date, value, source) VALUES (?,?,?, 'auto')",
                                (aid, dstr, mv),
                            )
            insert_today(aid, value)
            status.append({
                "id": aid, "name": name, "symbol": f"{len(poss)} lignes",
                "price": None, "currency": "EUR", "value": value,
            })
    conn.commit()
    conn.close()
    return {"status": status, "asof": today}


# ---------------------------------------------------------------- benchmarks
@router.get("/api/benchmarks")
async def benchmarks(request: Request, family: int = 0, member: str = ""):
    u = _need(request)
    conn = db()
    try:
        owners = _visible_owners(conn, u, bool(family), member or None)
        latest = _latest_valuations(conn)
        today = date.today()
        start = bench.start_ym(conn, owners, today)
        need = bench.needs(conn, start, False, today)
        if need:
            charts = await run_in_threadpool(bench.fetch_charts, need, _yahoo_chart)
            bench.store_levels(conn, start, charts)
        return bench.build(conn, owners, latest, start, today)
    finally:
        conn.close()
@router.post("/api/refresh-benchmarks")
async def refresh_benchmarks(request: Request, family: int = 0, member: str = ""):
    u = _need(request)
    conn = db()
    try:
        owners = _visible_owners(conn, u, bool(family), member or None)
        today = date.today()
        start = bench.start_ym(conn, owners, today)
        need = bench.needs(conn, start, True, today)
        if need:
            charts = await run_in_threadpool(bench.fetch_charts, need, _yahoo_chart)
            bench.store_levels(conn, start, charts)
    finally:
        conn.close()
    return await benchmarks(request, family=family, member=member)
