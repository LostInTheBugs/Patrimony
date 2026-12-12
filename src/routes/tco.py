# Module Locations & TCO (v2026.09.058).
# Suivi locatif par contrat (locataire, loyer, dépôt, début/fin) + coût total
# de possession (TCO) par fiche (bien immo / véhicule hors patrimoine). Un
# encaissement MATÉRIALISE une op income (source_id loc:enc:<id>) ; les
# dépenses imputées = lien vers une op expense existante (une op = un objet).
from datetime import date, timedelta
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from src import estate
from src.db import db
from src.models import TcoImputeIn, TcoItemIn
from src.routes.family import _latest_valuations
from src.security import _audit, _need, _visible_owners


router = APIRouter()

@router.get("/api/tco/items")
async def list_tco_items(request: Request, family: int = 0, member: str = ""):
    u = _need(request)
    conn = db()
    try:
        owners = _visible_owners(conn, u, bool(family), member or None)
        wc = "i.owner IN (%s)" % ",".join("?" * len(owners))
        rows = conn.execute(
            "SELECT i.*, a.name AS account_name, l.name AS loan_name"
            " FROM tco_items i LEFT JOIN accounts a ON a.id=i.account_id"
            " LEFT JOIN loans l ON l.id=i.loan_id"
            f" WHERE i.active=1 AND {wc} ORDER BY i.kind, i.label", owners).fetchall()
        out = []
        for r in rows:
            p = {k: r[k] for k in r.keys()}
            p["imputations_count"] = conn.execute(
                "SELECT COUNT(*) AS n FROM tco_imputations WHERE item_id=?",
                (r["id"],)).fetchone()["n"]
            out.append(p)
    finally:
        conn.close()
    return {"items": out}


@router.post("/api/tco/items")
async def create_tco_item(body: TcoItemIn, request: Request):
    u = _need(request)
    b = body.model_dump()
    conn = db()
    try:
        err = estate.item_err(conn, u["username"], b)
        if err:
            return JSONResponse({"detail": err}, status_code=400)
        cur = conn.execute(
            "INSERT INTO tco_items (owner, kind, label, account_id, loan_id,"
            " purchase_date, purchase_price, resale_value, resale_date, active, notes)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (u["username"], b["kind"], b["label"].strip(), b.get("account_id"),
             b.get("loan_id"), b.get("purchase_date"),
             round(b["purchase_price"], 2) if b.get("purchase_price") is not None else None,
             round(b["resale_value"], 2) if b.get("resale_value") is not None else None,
             b.get("resale_date"),
             1 if b["active"] else 0, b.get("notes", "").strip()),
        )
        iid = cur.lastrowid
        conn.commit()
    finally:
        conn.close()
    _audit(u["username"], "Création de fiche de coûts", f"#{iid} {b['label'].strip()}")
    return {"id": iid}


@router.put("/api/tco/items/{iid}")
async def update_tco_item(iid: int, body: TcoItemIn, request: Request):
    u = _need(request)
    b = body.model_dump()
    conn = db()
    try:
        row = conn.execute(
            "SELECT id FROM tco_items WHERE id=? AND owner=?", (iid, u["username"])
        ).fetchone()
        if row is None:
            return JSONResponse({"detail": "Fiche introuvable"}, status_code=404)
        err = estate.item_err(conn, u["username"], b, iid)
        if err:
            return JSONResponse({"detail": err}, status_code=400)
        conn.execute(
            "UPDATE tco_items SET kind=?, label=?, account_id=?, loan_id=?,"
            " purchase_date=?, purchase_price=?, active=?, notes=? WHERE id=?",
            (b["kind"], b["label"].strip(), b.get("account_id"), b.get("loan_id"),
             b.get("purchase_date"),
             round(b["purchase_price"], 2) if b.get("purchase_price") is not None else None,
             1 if b["active"] else 0, b.get("notes", "").strip(), iid),
        )
        # v2026.09.060 — valeur résiduelle (argus) : mise à jour seulement si
        # le client l'envoie (les UIs antérieures n'ont pas ces champs)
        b_u = body.model_dump(exclude_unset=True)
        if "resale_value" in b_u or "resale_date" in b_u:
            conn.execute(
                "UPDATE tco_items SET resale_value=?, resale_date=? WHERE id=?",
                (round(b_u["resale_value"], 2)
                 if b_u.get("resale_value") is not None else None,
                 b_u.get("resale_date"), iid),
            )
        conn.commit()
    finally:
        conn.close()
    _audit(u["username"], "Modification de fiche de coûts", f"#{iid}")
    return {"ok": True}


@router.delete("/api/tco/items/{iid}")
async def delete_tco_item(iid: int, request: Request):
    u = _need(request)
    conn = db()
    try:
        row = conn.execute(
            "SELECT id FROM tco_items WHERE id=? AND owner=?", (iid, u["username"])
        ).fetchone()
        if row is None:
            return JSONResponse({"detail": "Fiche introuvable"}, status_code=404)
        n = conn.execute(
            "SELECT COUNT(*) AS n FROM tco_imputations WHERE item_id=?",
            (iid,)).fetchone()["n"]
        if n:
            conn.execute("UPDATE tco_items SET active=0 WHERE id=?", (iid,))
        else:
            conn.execute("DELETE FROM tco_items WHERE id=?", (iid,))
        conn.commit()
    finally:
        conn.close()
    _audit(u["username"], "Suppression de fiche de coûts", f"#{iid}")
    return {"ok": True}


@router.get("/api/tco/overview")
async def tco_overview(request: Request, family: int = 0, member: str = ""):
    """Coûts par objet : fiches véhicules + biens immo (fiche créée ou non —
    le crédit du bien est lu via loans.account_id, les imputations via sa
    fiche). Véhicule = acquisition cash + crédit versé + imputations."""
    u = _need(request)
    conn = db()
    try:
        owners = _visible_owners(conn, u, bool(family), member or None)
        wc = "owner IN (%s)" % ",".join("?" * len(owners))
        latest = _latest_valuations(conn)
        items = conn.execute(
            "SELECT * FROM tco_items WHERE active=1 AND " + wc +
            " ORDER BY kind, label", owners).fetchall()
        accs = conn.execute(
            "SELECT * FROM accounts WHERE asset_class='immobilier' AND active=1"
            " AND " + wc + " ORDER BY name", owners).fetchall()
        out = []
        for it in items:
            p = {k: it[k] for k in it.keys()}
            acc = None
            if it["account_id"]:
                acc = next((x for x in accs if x["id"] == it["account_id"]), None)
            p["value"] = latest.get(it["account_id"], {}).get("value") if it["account_id"] else None
            p["account_name"] = acc["name"] if acc else None
            costs = estate.item_costs(conn, it)
            p["costs"] = costs
            rv = it["resale_value"] if "resale_value" in it.keys() else None
            rd = it["resale_date"] if "resale_date" in it.keys() else None
            p["resale_value"] = rv
            p["resale_date"] = rd
            rmonths, rstale = estate.resale_meta(rd)
            p["resale_months"] = rmonths
            p["resale_stale"] = rstale
            p["net_to_date"] = (round(costs["total_to_date"] - rv, 2)
                                if rv is not None and costs.get("total_to_date") is not None
                                else None)
            out.append(p)
        # biens immo sans fiche : crédit seul (coûts imputés = aucun)
        for a in accs:
            if any(o["account_id"] == a["id"] for o in items if o["kind"] == "immo"):
                continue
            ghost = {"id": -a["id"], "owner": a["owner"], "kind": "immo",
                     "label": a["name"], "account_id": a["id"], "loan_id": None,
                     "purchase_date": None, "purchase_price": None, "active": 1,
                     "notes": ""}
            costs = estate.item_costs(conn, ghost)
            out.append({
                "id": None, "kind": "immo", "label": a["name"], "owner": a["owner"],
                "account_id": a["id"], "account_name": a["name"], "loan_id": None,
                "purchase_date": None, "purchase_price": None,
                "resale_value": None, "resale_date": None,
                "resale_months": None, "resale_stale": False, "net_to_date": None,
                "notes": "",
                "value": latest.get(a["id"], {}).get("value"),
                "costs": costs,
            })
        for e in out:
            e["owner"] = e.get("owner") or u["username"]
    finally:
        conn.close()
    return {"items": out}


@router.get("/api/tco/curve")
async def tco_curve(request: Request, family: int = 0, member: str = "",
                    months: int = 120):
    """Coût total cumulé par fiche (imputations + crédit versé), mois par mois —
    charts Coûts (v2026.09.062). Mêmes entités que /api/tco/overview ; chaque
    point = estate.item_costs(asof=1er du mois) — aucune logique dupliquée."""
    if not (12 <= months <= 240):
        return JSONResponse({"detail": "Horizon invalide (12-240 mois)"},
                            status_code=400)
    u = _need(request)
    conn = db()
    try:
        owners = _visible_owners(conn, u, bool(family), member or None)
        wc = "owner IN (%s)" % ",".join("?" * len(owners))
        items = conn.execute(
            "SELECT * FROM tco_items WHERE active=1 AND " + wc +
            " ORDER BY kind, label", owners).fetchall()
        accs = conn.execute(
            "SELECT * FROM accounts WHERE asset_class='immobilier' AND active=1"
            " AND " + wc + " ORDER BY name", owners).fetchall()
        ents = []  # (key, name, kind, row)
        for it in items:
            ents.append((it["id"], it["label"], it["kind"], it))
        for a in accs:  # biens sans fiche : même ghost que l'overview
            if any(o["account_id"] == a["id"] for o in items
                   if o["kind"] == "immo"):
                continue
            ghost = {"id": -a["id"], "owner": a["owner"], "kind": "immo",
                     "label": a["name"], "account_id": a["id"], "loan_id": None,
                     "purchase_date": None, "purchase_price": None,
                     "active": 1, "notes": ""}
            ents.append((-a["id"], a["name"], "immo", ghost))
        y, mo = date.today().year, date.today().month
        labels = []
        for k in range(months - 1, -1, -1):
            yy, mm = y, mo - k
            while mm <= 0:
                mm += 12
                yy -= 1
            labels.append(f"{yy:04d}-{mm:02d}")
        series = []
        for key, name, kind, row in ents:
            values = []
            for ym in labels:
                try:
                    # fin de mois : toutes les échéances/imputations du mois
                    # comptent au point du mois (cohérent avec les KPI à date)
                    d0 = date(int(ym[:4]), int(ym[5:7]), 1)
                    d1 = (date(d0.year + (d0.month == 12), d0.month % 12 + 1, 1)
                          - timedelta(days=1))
                    c = estate.item_costs(conn, row, asof=d1)
                    values.append(c.get("total_to_date"))
                except Exception:
                    values.append(None)
            series.append({"key": str(key), "name": name, "kind": kind,
                           "values": values})
        return {"labels": labels, "series": series}
    finally:
        conn.close()


@router.get("/api/tco/imputations")
async def list_tco_imputations(request: Request, unmapped: int = 0):
    """Imputations de l'owner ; ?unmapped=1 = dépenses non encore imputées
    (assistant UI) — limité à 500 pour rester léger."""
    u = _need(request)
    conn = db()
    try:
        if unmapped:
            rows = conn.execute(
                "SELECT t.id, t.op_date, t.amount, t.note, a.name AS account_name"
                " FROM transactions t JOIN accounts a ON a.id=t.account_id"
                " WHERE t.kind='expense' AND a.owner=? AND NOT EXISTS"
                " (SELECT 1 FROM tco_imputations i WHERE i.transaction_id=t.id)"
                " ORDER BY t.op_date DESC LIMIT 500", (u["username"],)).fetchall()
            return {"unmapped": [dict(r) for r in rows]}
        rows = conn.execute(
            "SELECT i.*, t.op_date, t.amount, t.note, a.name AS account_name,"
            " it.label AS item_label FROM tco_imputations i"
            " JOIN transactions t ON t.id=i.transaction_id"
            " JOIN accounts a ON a.id=t.account_id"
            " JOIN tco_items it ON it.id=i.item_id"
            " WHERE i.owner=? ORDER BY t.op_date DESC LIMIT 500",
            (u["username"],)).fetchall()
        return {"imputations": [dict(r) for r in rows]}
    finally:
        conn.close()


@router.post("/api/tco/impute")
async def create_tco_impute(body: TcoImputeIn, request: Request):
    u = _need(request)
    conn = db()
    try:
        err = estate.impute_err(conn, u["username"], body.transaction_id,
                                body.item_id, body.category)
        if err:
            return JSONResponse({"detail": err}, status_code=400)
        conn.execute(
            "INSERT OR REPLACE INTO tco_imputations (transaction_id, owner,"
            " item_id, category) VALUES (?,?,?,?)",
            (body.transaction_id, u["username"], body.item_id, body.category),
        )
        conn.commit()
    finally:
        conn.close()
    _audit(u["username"], "Imputation de dépense", f"tx {body.transaction_id} → #{body.item_id}")
    return {"ok": True}


@router.delete("/api/tco/impute/{tid}")
async def delete_tco_impute(tid: int, request: Request):
    u = _need(request)
    conn = db()
    try:
        cur = conn.execute(
            "DELETE FROM tco_imputations WHERE transaction_id=? AND owner=?",
            (tid, u["username"]))
        conn.commit()
        if cur.rowcount == 0:
            return JSONResponse({"detail": "Imputation introuvable"}, status_code=404)
    finally:
        conn.close()
    _audit(u["username"], "Retrait d'imputation de dépense", f"tx {tid}")
    return {"ok": True}
