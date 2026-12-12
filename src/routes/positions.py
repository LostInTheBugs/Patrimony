"""positions — lignes de portefeuille et dividendes. Extrait de src/app.py (étape 4, refactor P3c). Code déplacé à l'identique (decorators @app -> @router) ; helpers _div_sync/_div_unsync/_pos_owned uniquement utilisés par ces routes, déplacés avec elles."""
# v2026.09.025 — un compte bourse 'auto' est un CONTENEUR ; sa composition
# vit dans `positions` (symbole × quantité × PRU). Valeur du compte = Σ des
# lignes au cours du jour ; l'historique de valorisation (mensuel) reste au
# niveau du compte — rien de cassé pour les graphiques existants.
import sqlite3
from datetime import date

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from src.db import db
from src.models import DividendIn, PositionIn
from src.security import _audit, _need

router = APIRouter()


def _div_source_id(pid: int, ex_date: str) -> str:
    return f"div:{pid}:{ex_date}"


def _div_sync(conn: sqlite3.Connection, pos: sqlite3.Row, ex_date: str, per_share: float, note: str = "") -> None:
    """Miroir comptable d'un dividende : une opération income liée par
    source_id (idempotent — l'événement est la source de vérité, la ligne
    d'opération est recalculée à chaque sauvegarde)."""
    amount = round((pos["quantity"] or 0) * per_share, 2)
    sid = _div_source_id(pos["id"], ex_date)
    if amount <= 0:
        conn.execute("DELETE FROM transactions WHERE source_id=?", (sid,))
        return
    ex = conn.execute("SELECT id FROM transactions WHERE source_id=?", (sid,)).fetchone()
    if ex:
        conn.execute(
            "UPDATE transactions SET amount=?, note=?, op_date=? WHERE id=?",
            (amount, f"Dividende {pos['symbol']}", ex_date, ex["id"]),
        )
    else:
        conn.execute(
            "INSERT INTO transactions (account_id, op_date, kind, amount, note, source_id)"
            " VALUES (?,?,?,?,?,?)",
            (pos["account_id"], ex_date, "income", amount, f"Dividende {pos['symbol']}", sid),
        )


def _div_unsync(conn: sqlite3.Connection, pid: int, ex_date: str) -> None:
    conn.execute("DELETE FROM transactions WHERE source_id=?", (_div_source_id(pid, ex_date),))


def _pos_owned(conn: sqlite3.Connection, pid: int, owner: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT p.*, a.asset_class, a.valuation_mode FROM positions p"
        " JOIN accounts a ON a.id=p.account_id WHERE p.id=? AND a.owner=?",
        (pid, owner),
    ).fetchone()


@router.put("/api/positions/{pid}")
async def update_position(pid: int, body: PositionIn, request: Request):
    u = _need(request)
    conn = db()
    pos = _pos_owned(conn, pid, u["username"])
    if pos is None:
        conn.close()
        return JSONResponse({"detail": "Ligne introuvable"}, status_code=404)
    sym = (body.symbol or "").strip().upper()
    if not sym or len(sym) > 24:
        conn.close()
        return JSONResponse({"detail": "Symbole invalide"}, status_code=400)
    if not body.quantity or body.quantity <= 0:
        conn.close()
        return JSONResponse({"detail": "Quantité invalide"}, status_code=400)
    if body.pru is not None and body.pru < 0:
        conn.close()
        return JSONResponse({"detail": "PRU invalide"}, status_code=400)
    conn.execute(
        "UPDATE positions SET symbol=?, label=?, quantity=?, pru=?, active=?, updated_at=datetime('now') WHERE id=?",
        (sym, (body.label or "").strip()[:80], round(body.quantity, 6),
         round(body.pru, 6) if body.pru is not None else None,
         1 if body.active else 0, pid),
    )
    # la quantité change le montant des dividendes : resynchroniser les miroirs
    for d in conn.execute("SELECT ex_date, per_share FROM dividend_events WHERE position_id=?", (pid,)):
        _div_sync(conn, conn.execute(
            "SELECT id, account_id, symbol, quantity FROM positions WHERE id=?", (pid,)).fetchone(),
            d["ex_date"], d["per_share"])
    conn.commit()
    conn.close()
    _audit(u["username"], "Modification de ligne portefeuille", f"#{pid} {sym}")
    return {"ok": True}


@router.delete("/api/positions/{pid}")
async def delete_position(pid: int, request: Request):
    u = _need(request)
    conn = db()
    pos = _pos_owned(conn, pid, u["username"])
    if pos is None:
        conn.close()
        return JSONResponse({"detail": "Ligne introuvable"}, status_code=404)
    # retire les miroirs comptables des dividendes avant la cascade
    for d in conn.execute("SELECT ex_date FROM dividend_events WHERE position_id=?", (pid,)):
        _div_unsync(conn, pid, d["ex_date"])
    conn.execute("DELETE FROM positions WHERE id=?", (pid,))
    conn.commit()
    conn.close()
    _audit(u["username"], "Suppression de ligne portefeuille", f"#{pid} {pos['symbol']}")
    return {"ok": True}


@router.post("/api/positions/{pid}/dividend")
async def upsert_dividend(pid: int, body: DividendIn, request: Request):
    u = _need(request)
    conn = db()
    pos = _pos_owned(conn, pid, u["username"])
    if pos is None:
        conn.close()
        return JSONResponse({"detail": "Ligne introuvable"}, status_code=404)
    try:
        date.fromisoformat(body.ex_date)
    except ValueError:
        conn.close()
        return JSONResponse({"detail": "Date invalide"}, status_code=400)
    if body.per_share is None or body.per_share <= 0:
        conn.close()
        return JSONResponse({"detail": "Montant par action invalide"}, status_code=400)
    conn.execute(
        "INSERT INTO dividend_events (position_id, ex_date, per_share, note) VALUES (?,?,?,?)"
        " ON CONFLICT(position_id, ex_date) DO UPDATE SET per_share=excluded.per_share,"
        " note=excluded.note",
        (pid, body.ex_date, round(body.per_share, 6), (body.note or "").strip()[:120]),
    )
    _div_sync(conn, pos, body.ex_date, body.per_share)
    conn.commit()
    conn.close()
    _audit(u["username"], "Dividende enregistré", f"#{pid} {pos['symbol']} {body.ex_date}")
    return {"ok": True}


@router.delete("/api/dividends/{did}")
async def delete_dividend(did: int, request: Request):
    u = _need(request)
    conn = db()
    row = conn.execute(
        "SELECT d.id, d.position_id, d.ex_date FROM dividend_events d"
        " JOIN positions p ON p.id=d.position_id JOIN accounts a ON a.id=p.account_id"
        " WHERE d.id=? AND a.owner=?", (did, u["username"])
    ).fetchone()
    if row is None:
        conn.close()
        return JSONResponse({"detail": "Dividende introuvable"}, status_code=404)
    _div_unsync(conn, row["position_id"], row["ex_date"])
    conn.execute("DELETE FROM dividend_events WHERE id=?", (did,))
    conn.commit()
    conn.close()
    _audit(u["username"], "Dividende supprimé", f"#{row['position_id']} {row['ex_date']}")
    return {"ok": True}
