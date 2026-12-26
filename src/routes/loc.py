"""loc — routes extraites de src/app.py a l'identique (etape 11, refactor P3f-bis).
Decorateurs @app -> @router ; corps inchanges. Helper deplace avec elles :
_loc_account_summary."""
# Module Locations & TCO (v2026.09.058).
# Suivi locatif par contrat (locataire, loyer, dépôt, début/fin) + coût total
# de possession (TCO) par fiche (bien immo / véhicule hors patrimoine). Un
# encaissement MATÉRIALISE une op income (source_id loc:enc:<id>) ; les
# dépenses imputées = lien vers une op expense existante (une op = un objet).

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from src import estate, fx
from src.db import db
from src.models import LocContractIn, LocPaymentIn
from src.routes.family import _latest_valuations
from src.security import _audit, _need, _visible_owners


router = APIRouter()

def _loc_account_summary(conn, latest: dict | None, acc_row) -> dict:
    """Payload léger d'un bien immo pour l'overview Locations (valeur +
    devise gérées comme /api/accounts, sans tout le payload de compte)."""
    p = {k: acc_row[k] for k in acc_row.keys()}
    p["last_value"] = latest["value"] if latest else None
    p["last_val_date"] = latest["date"] if latest else None
    # estimation indicative immo (v2026.09.060) — proposée, jamais appliquée
    p["estimated"] = None
    if p.get("area_m2") and p.get("price_m2"):
        p["estimated"] = round(p["area_m2"] * p["price_m2"], 2)
    if latest and (acc_row["currency"] or "EUR") != "EUR":
        fxr = fx.lookup(conn, acc_row["currency"], date.today().isoformat(), acc_row["fx_override"])
        p["value_eur"] = round(latest["value"] / fxr["rate"], 2) if fxr else None
    else:
        p["value_eur"] = latest["value"] if latest else None
    return p


@router.get("/api/loc/overview")
async def loc_overview(request: Request, family: int = 0, member: str = ""):
    """Par bien immobilier : contrat actif, loyers attendus/perçus (12 m et
    total), occupation, coûts 12 m et rendements brut/net/net-financier."""
    u = _need(request)
    conn = db()
    try:
        owners = _visible_owners(conn, u, bool(family), member or None)
        wc = "a.owner IN (%s)" % ",".join("?" * len(owners))
        accs = conn.execute(
            "SELECT * FROM accounts a WHERE a.asset_class='immobilier'"
            f" AND a.active=1 AND {wc} ORDER BY a.name", owners).fetchall()
        latest = _latest_valuations(conn)
        out = []
        for a in accs:
            o = a["owner"]
            pay = estate.contract_payload  # noqa
            entry = _loc_account_summary(conn, latest.get(a["id"]), a)
            entry["owner"] = o
            entry["contracts"] = [
                {k: c[k] for k in c.keys()} | {"account_name": a["name"]}
                for c in conn.execute(
                    "SELECT * FROM loc_contracts WHERE owner=? AND account_id=?"
                    " ORDER BY start_date DESC", (o, a["id"])).fetchall()
            ]
            first = min((c["start_date"][:7] for c in entry["contracts"]), default=None)
            today = estate._today_ym()
            f12 = estate._ym_add(today, -11)
            exp12 = est_exp = {}
            per12 = est_per = {}
            if first:
                exp12 = estate.expected_by_month(conn, o, a["id"], f12, today)
                est_exp = estate.expected_by_month(conn, o, a["id"], first, today)
                per12 = estate.perceived_by_month(conn, o, a["id"], f12, today)
                est_per = estate.perceived_by_month(conn, o, a["id"], first, today)
            entry["expected_12m"] = round(sum(exp12.values()), 2)
            entry["expected_total"] = round(sum(est_exp.values()), 2)
            entry["perceived_12m"] = round(sum(per12.values()), 2)
            entry["perceived_total"] = round(sum(est_per.values()), 2)
            entry["occupancy"] = estate.occupancy(conn, o, a["id"])
            entry["costs_12m"] = estate._imputed_window(conn, o, a["id"],
                                                        estate._ym_add(today, -11))
            entry["credit_12m"] = estate.credit_paid_12m(conn, a["id"])
            val = entry.get("value_eur")
            if val:
                entry["yield_brut"] = round(entry["perceived_12m"] / val * 100, 2)
                entry["yield_net"] = round(
                    (entry["perceived_12m"] - entry["costs_12m"]) / val * 100, 2)
                entry["yield_net_fin"] = round(
                    (entry["perceived_12m"] - entry["costs_12m"]
                     - entry["credit_12m"]) / val * 100, 2)
            else:
                entry["yield_brut"] = entry["yield_net"] = entry["yield_net_fin"] = None
            # encaissements récents (détail 12 derniers mois pour l'UI)
            entry["payments_12m"] = [
                {k: p[k] for k in p.keys()} for p in conn.execute(
                    "SELECT p.*, c.tenant FROM loc_payments p"
                    " JOIN loc_contracts c ON c.id=p.contract_id"
                    " WHERE c.owner=? AND c.account_id=? AND p.month>=?"
                    " ORDER BY p.month DESC LIMIT 400", (o, a["id"], f12)).fetchall()
            ]
            out.append(entry)
    finally:
        conn.close()
    return {"properties": out}


@router.get("/api/loc/contracts")
async def list_loc_contracts(request: Request, family: int = 0, member: str = ""):
    u = _need(request)
    conn = db()
    try:
        owners = _visible_owners(conn, u, bool(family), member or None)
        wc = "c.owner IN (%s)" % ",".join("?" * len(owners))
        rows = conn.execute(
            "SELECT c.*, a.name AS account_name FROM loc_contracts c"
            " JOIN accounts a ON a.id=c.account_id"
            f" WHERE {wc} ORDER BY c.start_date DESC", owners).fetchall()
        out = [estate.contract_payload(r, conn) for r in rows]
    finally:
        conn.close()
    return {"contracts": out}


@router.post("/api/loc/contracts")
async def create_loc_contract(body: LocContractIn, request: Request):
    u = _need(request)
    b = body.model_dump()
    conn = db()
    try:
        err = estate.contract_err(conn, u["username"], b)
        if err:
            return JSONResponse({"detail": err}, status_code=400)
        cur = conn.execute(
            "INSERT INTO loc_contracts (owner, account_id, tenant, rent_monthly,"
            " deposit, start_date, end_date, active, notes)"
            " VALUES (?,?,?,?,?,?,?,?,?)",
            (u["username"], b["account_id"], b["tenant"].strip(),
             round(b["rent_monthly"], 2), round(b["deposit"] or 0, 2),
             b["start_date"], b.get("end_date"), 1 if b["active"] else 0,
             b.get("notes", "").strip()),
        )
        cid = cur.lastrowid
        conn.commit()
    finally:
        conn.close()
    _audit(u["username"], "Création de contrat de location", f"#{cid} {b['tenant'].strip()}")
    return {"id": cid}


@router.put("/api/loc/contracts/{cid}")
async def update_loc_contract(cid: int, body: LocContractIn, request: Request):
    u = _need(request)
    b = body.model_dump()
    conn = db()
    try:
        row = conn.execute(
            "SELECT id FROM loc_contracts WHERE id=? AND owner=?", (cid, u["username"])
        ).fetchone()
        if row is None:
            return JSONResponse({"detail": "Contrat introuvable"}, status_code=404)
        err = estate.contract_err(conn, u["username"], b, cid)
        if err:
            return JSONResponse({"detail": err}, status_code=400)
        conn.execute(
            "UPDATE loc_contracts SET account_id=?, tenant=?, rent_monthly=?,"
            " deposit=?, start_date=?, end_date=?, active=?, notes=? WHERE id=?",
            (b["account_id"], b["tenant"].strip(), round(b["rent_monthly"], 2),
             round(b["deposit"] or 0, 2), b["start_date"], b.get("end_date"),
             1 if b["active"] else 0, b.get("notes", "").strip(), cid),
        )
        conn.commit()
    finally:
        conn.close()
    _audit(u["username"], "Modification de contrat de location", f"#{cid}")
    return {"ok": True}


@router.delete("/api/loc/contracts/{cid}")
async def delete_loc_contract(cid: int, request: Request):
    u = _need(request)
    conn = db()
    try:
        row = conn.execute(
            "SELECT id FROM loc_contracts WHERE id=? AND owner=?", (cid, u["username"])
        ).fetchone()
        if row is None:
            return JSONResponse({"detail": "Contrat introuvable"}, status_code=404)
        n = conn.execute("SELECT COUNT(*) AS n FROM loc_payments WHERE contract_id=?",
                         (cid,)).fetchone()["n"]
        if n:
            conn.execute("UPDATE loc_contracts SET active=0 WHERE id=?", (cid,))
        else:
            conn.execute("DELETE FROM loc_contracts WHERE id=?", (cid,))
        conn.commit()
    finally:
        conn.close()
    _audit(u["username"], "Suppression de contrat de location", f"#{cid}")
    return {"ok": True}


@router.get("/api/loc/payments")
async def list_loc_payments(request: Request, contract_id: int = 0, year: str = ""):
    u = _need(request)
    conn = db()
    try:
        c = conn.execute(
            "SELECT owner FROM loc_contracts WHERE id=?", (contract_id,)).fetchone()
        if c is None or c["owner"] != u["username"]:
            return JSONResponse({"detail": "Contrat introuvable"}, status_code=404)
        rows = estate.payments_for(conn, contract_id, year or None)
        out = []
        for r in rows:
            p = {k: r[k] for k in r.keys()}
            if p["transaction_id"]:
                tx = conn.execute(
                    "SELECT kind FROM transactions WHERE id=?",
                    (p["transaction_id"],)).fetchone()
                p["tx_ok"] = bool(tx)
            else:
                p["tx_ok"] = False
            out.append(p)
    finally:
        conn.close()
    return {"payments": out}


@router.post("/api/loc/payments")
async def create_loc_payment(body: LocPaymentIn, request: Request):
    u = _need(request)
    b = body.model_dump()
    conn = db()
    try:
        err = estate.pay_err(conn, u["username"], b)
        if err:
            return JSONResponse({"detail": err}, status_code=400)
        c = conn.execute(
            "SELECT c.id, c.tenant, a.name AS acc_name FROM loc_contracts c"
            " JOIN accounts a ON a.id=c.account_id WHERE c.id=?",
            (b["contract_id"],)).fetchone()
        cur = conn.execute(
            "INSERT INTO loc_payments (owner, contract_id, op_date, amount,"
            " month, notes) VALUES (?,?,?,?,?,?)",
            (u["username"], b["contract_id"], b["op_date"], round(b["amount"], 2),
             b["month"], b.get("notes", "").strip()),
        )
        pid = cur.lastrowid
        # matérialisation : l'encaissement EST une op income sur le compte choisi
        note = f"Loyer {b['month']} — {c['acc_name']} ({c['tenant']})"
        tcur = conn.execute(
            "INSERT INTO transactions (account_id, op_date, kind, amount, note,"
            " source_id) VALUES (?,?,?,?,?,?)",
            (b["cash_account_id"], b["op_date"], "income", round(b["amount"], 2),
             note, f"loc:enc:{pid}"),
        )
        conn.execute("UPDATE loc_payments SET transaction_id=? WHERE id=?",
                     (tcur.lastrowid, pid))
        conn.commit()
    finally:
        conn.close()
    _audit(u["username"], "Encaissement de loyer", f"#{pid} {b['month']} {b['amount']} €")
    return {"id": pid}


@router.delete("/api/loc/payments/{pid}")
async def delete_loc_payment(pid: int, request: Request):
    u = _need(request)
    conn = db()
    try:
        row = conn.execute(
            "SELECT id, transaction_id FROM loc_payments WHERE id=? AND owner=?",
            (pid, u["username"])).fetchone()
        if row is None:
            return JSONResponse({"detail": "Encaissement introuvable"}, status_code=404)
        if row["transaction_id"]:
            conn.execute(
                "DELETE FROM transactions WHERE id=? AND source_id=?",
                (row["transaction_id"], f"loc:enc:{pid}"),
            )
        conn.execute("DELETE FROM loc_payments WHERE id=?", (pid,))
        conn.commit()
    finally:
        conn.close()
    _audit(u["username"], "Suppression d'encaissement de loyer", f"#{pid}")
    return {"ok": True}
