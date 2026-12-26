import sqlite3

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from src import crypto, vault
from src.db import _CTX, db, db_main
from src.errors import VaultLocked
from src.routes.family import _latest_valuations
from src.security import _audit, _need, _visible_owners


router = APIRouter()


def _refresh_main(owner: str, wid: int | None) -> dict:
    conn = db_main()  # ouverte dans le thread qui l'utilise
    try:
        return crypto.refresh_wallets(conn, owner, wid)
    finally:
        conn.close()


async def _refresh(owner: str, wid: int | None) -> dict:
    """Rafraîchissement hors event loop : le réseau peut prendre des minutes
    et l'application doit continuer à répondre. L'appelant tient
    refresh_claimed().

    Coffre ouvert : sa connexion est partagée par toutes les requêtes du
    compte, et le middleware y annule les écritures non validées à la fin de
    chacune. Le thread travaille donc sur une copie en mémoire, reportée d'un
    bloc à la fin."""
    v = (_CTX.get() or {}).get("vault")
    if v is None:
        return await run_in_threadpool(_refresh_main, owner, wid)
    copy = sqlite3.connect(":memory:", check_same_thread=False)
    try:
        copy.row_factory = sqlite3.Row
        v["conn"].backup(copy)
        report = await run_in_threadpool(crypto.refresh_wallets, copy, owner, wid)
        if vault.VAULTS.get(owner) is not v or v["conn"] is None:
            raise VaultLocked()  # verrouillé pendant le rafraîchissement
        try:
            crypto.merge_refresh(v["conn"], copy, owner)
            v["conn"].commit()
        except Exception:
            v["conn"].rollback()
            raise
        return report
    finally:
        copy.close()

# ------------------------------------------------------------- module Crypto (v2026.09.050)


@router.get("/api/cw/wallets")
async def cw_wallets_list(request: Request, family: int = 0, member: str = ""):
    u = _need(request)
    conn = db()
    try:
        owners = _visible_owners(conn, u, bool(family), member or None)
        return {"wallets": crypto.wallets_rows(conn, owners)}
    finally:
        conn.close()


@router.post("/api/cw/wallets")
async def cw_wallets_add(request: Request):
    """Ajoute un wallet non-custodial (adresse EVM publique) puis lance son
    premier rafraîchissement complet (scan + historique)."""
    u = _need(request)
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"detail": "JSON invalide"}, status_code=400)
    label = (body.get("label") or "").strip()
    address = (body.get("address") or "").strip()
    conn = db()
    try:
        try:
            w = crypto.add_wallet(conn, u["username"], label, address)
        except ValueError as e:
            return JSONResponse({"detail": str(e)}, status_code=400)
        conn.commit()
        if not w["demo"]:
            if not crypto.refresh_claimed(u["username"]):
                return JSONResponse({"detail": "Rafraîchissement déjà en cours"},
                                    status_code=409)
            try:
                try:
                    report = await _refresh(u["username"], w["id"])
                except ValueError as e:
                    return JSONResponse({"detail": str(e)}, status_code=400)
            finally:
                crypto.refresh_release(u["username"])
        else:
            report = {"demo": True}
        wid = w["id"]
    finally:
        conn.close()
    _audit(u["username"], "Module crypto : wallet ajouté",
           f"#{wid} {label} ({address[:10]}…)")
    return {"ok": True, "wallet": wid, "refresh": report}


@router.delete("/api/cw/wallets/{wid}")
async def cw_wallets_delete(wid: int, request: Request):
    u = _need(request)
    if crypto.refresh_busy(u["username"]):
        return JSONResponse({"detail": "Rafraîchissement déjà en cours"},
                            status_code=409)
    conn = db()
    try:
        try:
            ok = crypto.remove_wallet(conn, u["username"], wid)
        except Exception as e:
            return JSONResponse({"detail": str(e)[:200]}, status_code=400)
        if not ok:
            return JSONResponse({"detail": "Wallet introuvable"}, status_code=404)
        conn.commit()
    finally:
        conn.close()
    _audit(u["username"], "Module crypto : wallet supprimé", f"#{wid}")
    return {"ok": True}


@router.post("/api/cw/refresh")
async def cw_refresh(request: Request):
    """Rafraîchit un wallet (ou tous ceux du compte) : scan → transferts →
    prix → série → intégration. La réponse arrive à la fin (le premier
    passage peut durer quelques minutes) ; 409 si déjà en cours."""
    u = _need(request)
    wid = None
    try:
        body = await request.json()
        wid = body.get("wallet_id")
    except Exception:
        pass  # corps absent = tous les wallets
    if not crypto.refresh_claimed(u["username"]):
        return JSONResponse({"detail": "Rafraîchissement déjà en cours"},
                            status_code=409)
    try:
        report = await _refresh(u["username"], int(wid) if wid else None)
    except VaultLocked:
        raise
    except ValueError as e:
        return JSONResponse({"detail": str(e)}, status_code=400)
    except Exception as e:
        return JSONResponse({"detail": str(e)[:300]}, status_code=500)
    finally:
        crypto.refresh_release(u["username"])
    _audit(u["username"], "Module crypto : rafraîchissement", f"wallet={wid or 'tous'}")
    return {"ok": True, "report": report}


@router.get("/api/cw/refresh/status")
async def cw_refresh_status(request: Request):
    u = _need(request)
    return {"owner": u["username"], **crypto.STATE.get(u["username"],
                                                       {"state": "idle"})}


@router.get("/api/cw/curve")
async def cw_curve(request: Request, family: int = 0, member: str = ""):
    """Évolution mensuelle de la valeur des wallets, par compte — charts
    Crypto (v2026.09.062, affichage en USD — devise de la page Wallets crypto ;
    le bilan EUR reste calculé à l'agrégation). Point du mois = dernier
    snapshot cw_history du mois (somme de tous les jetons du wallet). Les
    wallets sans historique ne tracent rien."""
    u = _need(request)
    conn = db()
    try:
        owners = _visible_owners(conn, u, bool(family), member or None)
        wc = "a.owner IN (%s)" % ",".join("?" * len(owners))
        wrows = conn.execute(
            "SELECT w.id, w.account_id, a.name AS account_name"
            " FROM cw_wallets w JOIN accounts a ON a.id=w.account_id"
            " WHERE " + wc, owners).fetchall()
        if not wrows:
            return {"labels": [], "series": []}
        wids = [w["id"] for w in wrows]
        wq = ",".join("?" * len(wids))
        # dernier snapshot par (wallet, mois)
        sm = conn.execute(
            "SELECT wallet_id, substr(date,1,7) ym, MAX(date) md"
            " FROM cw_history WHERE wallet_id IN (" + wq + ")"
            " GROUP BY wallet_id, substr(date,1,7)", wids).fetchall()
        pts = {(r["wallet_id"], r["ym"]): r["md"] for r in sm}
        # sommes par (wallet, date de snapshot) : la ligne globale (token NULL)
        # agrége déjà tout — sinon la somme des lignes par token
        md_dates = sorted({d for d in pts.values()})
        vals: dict[tuple, float] = {}
        glob: dict[tuple, float] = {}
        for d in md_dates:
            for r in conn.execute(
                    "SELECT wallet_id, SUM(value_usd) v FROM cw_history"
                    " WHERE date=? AND token_symbol IS NOT NULL"
                    " AND wallet_id IN (" + wq + ") GROUP BY wallet_id",
                    [d] + wids).fetchall():
                vals[(r["wallet_id"], d)] = r["v"] or 0.0
            for r in conn.execute(
                    "SELECT wallet_id, value_usd v FROM cw_history"
                    " WHERE date=? AND token_symbol IS NULL"
                    " AND wallet_id IN (" + wq + ") GROUP BY wallet_id",
                    [d] + wids).fetchall():
                glob[(r["wallet_id"], d)] = r["v"] or 0.0
        labels = sorted({ym for _, ym in pts})
        byacc: dict[int, dict] = {}
        for w in wrows:
            e = byacc.setdefault(w["account_id"], {"name": w["account_name"],
                                                   "wallets": []})
            e["wallets"].append(w["id"])
        series = []
        for aid, e in byacc.items():
            values = []
            for ym in labels:
                tot = 0.0
                ok = False
                for wid in e["wallets"]:
                    d0 = pts.get((wid, ym))
                    if not d0:
                        continue
                    v = glob.get((wid, d0))
                    if v is None:
                        v = vals.get((wid, d0))
                    if v is not None:
                        tot += v
                        ok = True
                values.append(round(tot, 2) if ok else None)
            series.append({"key": str(aid), "name": e["name"],
                           "values": values})
        return {"labels": labels, "series": series}
    finally:
        conn.close()


@router.get("/api/cw/overview")
async def cw_overview(request: Request, family: int = 0, member: str = ""):
    u = _need(request)
    conn = db()
    try:
        owners = _visible_owners(conn, u, bool(family), member or None)
        out = crypto.overview_rows(conn, owners)
        # montant en euros compté au Tableau de bord pour ces wallets (la page
        # est en dollars) : même chiffre, sans refaire la conversion
        latest = _latest_valuations(conn)
        aids = {w["account_id"] for w in out["wallets"] if w.get("account_id")}
        vals = [latest[a] for a in aids if a in latest]
        out["dashboard_eur"] = round(sum(v["value"] for v in vals), 2) if vals else None
        out["dashboard_date"] = min(v["date"] for v in vals)[:10] if vals else None
        return out
    finally:
        conn.close()


@router.get("/api/cw/tokens")
async def cw_tokens(request: Request, wallet_id: int = 0,
                    family: int = 0, member: str = ""):
    u = _need(request)
    conn = db()
    try:
        owners = _visible_owners(conn, u, bool(family), member or None)
        return {"tokens": crypto.tokens_rows(conn, owners,
                                             wallet_id or None)}
    finally:
        conn.close()


@router.get("/api/cw/history")
async def cw_history(request: Request, wallet_id: int = 0,
                     family: int = 0, member: str = ""):
    u = _need(request)
    conn = db()
    try:
        owners = _visible_owners(conn, u, bool(family), member or None)
        return {"points": crypto.monthly_history(conn, owners,
                                                 wallet_id or None)}
    finally:
        conn.close()
