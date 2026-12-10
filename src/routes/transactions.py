"""transactions — opérations bancaires (liste, ajout, suppression, import CSV). Extrait de src/app.py (étape 5, refactor P3d). Code déplacé à l'identique (decorators @app -> @router) ; aucun helper local : _member_target/_audit/_need viennent de src.security, models de src.models."""
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from src import crowdfund, transfer
from src.config import KIND_LABELS, KIND_SIGN
from src.db import db
from src.models import TxCsvIn, TxIn
from src.security import _audit, _member_target, _need

router = APIRouter()


@router.post("/api/transactions/import-csv")
async def import_tx_csv(body: TxCsvIn, request: Request):
    """Importe un CSV bancaire (opérations) dans un actif appartenant à l'utilisateur.
    Colonnes d'en-tête : date + libellé + montant (ou débit/crédit).
    Montant négatif = type inversé (dépôt↔retrait, revenu↔dépense). Doublons ignorés.
    Le parsing/l'insertion vivent dans src/transfer.py."""
    u = _need(request)
    if body.default_kind not in transfer.TX_KINDS:
        return JSONResponse({"detail": "Type inconnu"}, status_code=400)
    conn = db()
    try:
        acc = conn.execute(
            "SELECT id, name FROM accounts WHERE id=? AND owner=?", (body.account_id, u["username"])
        ).fetchone()
        if acc is None:
            return JSONResponse({"detail": "Actif introuvable"}, status_code=404)
        try:
            res = transfer.import_tx_csv(conn, body.account_id, body.default_kind, body.csv_text)
        except transfer.TransferError as e:
            return JSONResponse({"detail": str(e)}, status_code=e.status)
    finally:
        conn.close()
    _audit(u["username"], "Import CSV d'opérations", f"#{body.account_id} +{res['inserted']} "
            f"({res['skipped']} doublons, {res['invalid']} invalides)")
    return {"inserted": res["inserted"], "skipped": res["skipped"],
            "invalid": res["invalid"], "errors": res["errors"]}


@router.get("/api/transactions")
async def list_transactions(request: Request, account_id: int | None = None,
                            kind: str | None = None, limit: int = 300,
                            member: str = ""):
    u = _need(request)
    limit = max(1, min(limit, 1000))
    conn = db()
    owner = _member_target(conn, u, member) if member else u["username"]
    try:
        where, args = ["a.owner=?"], [owner]
        if account_id:
            where.append("t.account_id=?")
            args.append(account_id)
        if kind and kind in KIND_LABELS:
            where.append("t.kind=?")
            args.append(kind)
        sql = ("SELECT t.*, a.name AS account_name, a.asset_class, a.institution FROM transactions t"
               " JOIN accounts a ON a.id=t.account_id")
        sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY t.op_date DESC, t.id DESC LIMIT ?"
        args.append(limit)
        rows = conn.execute(sql, args).fetchall()
        out = []
        for r in rows:
            d = {k: r[k] for k in r.keys()}
            d["signed"] = round(r["amount"] * KIND_SIGN.get(r["kind"], 1), 2)
            d["kind_label"] = KIND_LABELS.get(r["kind"], r["kind"])
            out.append(d)
    finally:
        conn.close()
    return {"transactions": out, "total": len(out)}


@router.post("/api/transactions")
async def add_transaction(body: TxIn, request: Request):
    u = _need(request)
    if body.kind not in KIND_LABELS:
        return JSONResponse({"detail": "Type d'opération invalide"}, status_code=400)
    if body.amount <= 0:
        return JSONResponse({"detail": "Montant invalide"}, status_code=400)
    conn = db()
    row = conn.execute(
        "SELECT id FROM accounts WHERE id=? AND owner=?", (body.account_id, u["username"])
    ).fetchone()
    if row is None:
        conn.close()
        return JSONResponse({"detail": "Actif introuvable"}, status_code=404)
    if crowdfund.is_cf_account(conn, body.account_id):
        conn.close()
        return JSONResponse({"detail": "Opérations gérées par le module Crowdfunding"}, status_code=400)
    cur = conn.execute(
        "INSERT INTO transactions (account_id, op_date, kind, amount, note) VALUES (?,?,?,?,?)",
        (body.account_id, body.op_date[:10], body.kind, round(body.amount, 2), body.note.strip()),
    )
    conn.commit()
    conn.close()
    _audit(u["username"], "Ajout d'opération", f"#{body.account_id} {body.op_date[:10]}")
    return {"id": cur.lastrowid}


@router.delete("/api/transactions/{tid}")
async def delete_transaction(tid: int, request: Request):
    u = _need(request)
    conn = db()
    row = conn.execute(
        "SELECT source_id FROM transactions WHERE id=? AND account_id IN"
        " (SELECT id FROM accounts WHERE owner=?)", (tid, u["username"])
    ).fetchone()
    if row is None:
        conn.close()
        return JSONResponse({"detail": "Opération introuvable"}, status_code=404)
    if (row["source_id"] or "").startswith("div:"):
        conn.close()
        return JSONResponse({"detail": "Dividende géré depuis la ligne du portefeuille"}, status_code=400)
    if (row["source_id"] or "").startswith("cf:"):
        conn.close()
        return JSONResponse({"detail": "Opération gérée par le module Crowdfunding"}, status_code=400)
    conn.execute("DELETE FROM transactions WHERE id=?", (tid,))
    conn.commit()
    conn.close()
    _audit(u["username"], "Suppression d'opération", f"#{tid}")
    return {"ok": True}
