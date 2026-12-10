"""income — règles de revenus récurrents, calendrier et encours réalisé. Extrait de src/app.py (étape 6, refactor P3d). Code déplacé à l'identique (decorators @app -> @router) ; le helper _freq_months voyage avec income_calendar et app.py le ré-importe pour cashflow (analytics, étape 13) — même patron que _get_settings en P3c, aucun cycle."""
import calendar
from datetime import date

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from src.db import db
from src.models import RuleIn
from src.security import _audit, _member_target, _need

router = APIRouter()


def _freq_months(freq: str, months_int: int) -> int:
    return {"monthly": 1, "quarterly": 3, "yearly": 12}.get(freq, max(1, months_int or 1))


@router.get("/api/income-rules")
async def list_rules(request: Request, member: str = ""):
    u = _need(request)
    conn = db()
    try:
        owner = _member_target(conn, u, member) if member else u["username"]
        rows = conn.execute(
            "SELECT r.*, a.name AS account_name FROM income_rules r JOIN accounts a ON a.id=r.account_id"
            " WHERE a.owner=? ORDER BY r.next_date, r.label", (owner,)
        ).fetchall()
    finally:
        conn.close()
    return {"rules": [dict(r) for r in rows]}


@router.post("/api/income-rules")
async def add_rule(body: RuleIn, request: Request):
    u = _need(request)
    if body.amount <= 0 or not body.label.strip():
        return JSONResponse({"detail": "Libellé ou montant invalide"}, status_code=400)
    if body.kind not in ("income", "expense"):
        return JSONResponse({"detail": "Type de règle invalide"}, status_code=400)
    conn = db()
    row = conn.execute(
        "SELECT id FROM accounts WHERE id=? AND owner=?", (body.account_id, u["username"])
    ).fetchone()
    if row is None:
        conn.close()
        return JSONResponse({"detail": "Actif introuvable"}, status_code=404)
    cur = conn.execute(
        "INSERT INTO income_rules (account_id, label, amount, freq, months_int, next_date, active, kind)"
        " VALUES (?,?,?,?,?,?,?,?)",
        (body.account_id, body.label.strip(), round(body.amount, 2), body.freq,
         body.months_int, body.next_date[:10], body.active, body.kind),
    )
    conn.commit()
    conn.close()
    _audit(u["username"], "Ajout de règle de revenu", f"#{cur.lastrowid} {body.label.strip()}")
    return {"id": cur.lastrowid}


@router.put("/api/income-rules/{rid}")
async def update_rule(rid: int, body: RuleIn, request: Request):
    u = _need(request)
    conn = db()
    row = conn.execute(
        "SELECT r.id FROM income_rules r JOIN accounts a ON a.id=r.account_id"
        " WHERE r.id=? AND a.owner=?", (rid, u["username"])
    ).fetchone()
    if row is None:
        conn.close()
        return JSONResponse({"detail": "Règle introuvable"}, status_code=404)
    if body.kind not in ("income", "expense"):
        conn.close()
        return JSONResponse({"detail": "Type de règle invalide"}, status_code=400)
    conn.execute(
        "UPDATE income_rules SET account_id=?, label=?, amount=?, freq=?, months_int=?, next_date=?,"
        " active=?, kind=? WHERE id=?",
        (body.account_id, body.label.strip(), round(body.amount, 2), body.freq, body.months_int,
         body.next_date[:10], body.active, body.kind, rid),
    )
    conn.commit()
    conn.close()
    _audit(u["username"], "Modification de règle de revenu", f"#{rid}")
    return {"ok": True}


@router.delete("/api/income-rules/{rid}")
async def delete_rule(rid: int, request: Request):
    u = _need(request)
    conn = db()
    conn.execute(
        "DELETE FROM income_rules WHERE id=? AND account_id IN"
        " (SELECT id FROM accounts WHERE owner=?)", (rid, u["username"])
    )
    conn.commit()
    conn.close()
    _audit(u["username"], "Suppression de règle de revenu", f"#{rid}")
    return {"ok": True}


@router.get("/api/income-calendar")
async def income_calendar(request: Request, months: int = 12, member: str = ""):
    u = _need(request)
    months = max(3, min(months, 36))
    conn = db()
    try:
        owner = _member_target(conn, u, member) if member else u["username"]
        rows = conn.execute(
            "SELECT r.*, a.name AS account_name, a.asset_class FROM income_rules r"
            " JOIN accounts a ON a.id=r.account_id WHERE r.active=1 AND a.owner=? ORDER BY r.label",
            (owner,),
        ).fetchall()
    finally:
        conn.close()
    today = date.today()
    end = date(today.year + (today.month - 1 + months) // 12, (today.month - 1 + months) % 12 + 1, 1)
    out = []
    for r in rows:
        step = _freq_months(r["freq"], r["months_int"])
        d = date.fromisoformat(r["next_date"][:10])
        day0 = min(d.day, 28)

        def _adv(dt: date) -> date:
            y2 = dt.year + (dt.month - 1 + step) // 12
            m2 = (dt.month - 1 + step) % 12 + 1
            return date(y2, m2, min(day0, calendar.monthrange(y2, m2)[1]))

        if d < today:
            n = 0
            while d < today and n < 240:
                d = _adv(d)
                n += 1
        n = 0
        while d < end and n < 60:
            out.append({
                "ym": d.strftime("%Y-%m"),
                "date": d.isoformat(),
                "rule_id": r["id"],
                "label": r["label"],
                "account_id": r["account_id"],
                "account_name": r["account_name"],
                "asset_class": r["asset_class"],
                "amount": r["amount"],
                "kind": r["kind"],
            })
            d = _adv(d)
            n += 1
    out.sort(key=lambda x: (x["ym"], -x["amount"]))
    return {"calendar": out, "end_ym": end.strftime("%Y-%m")}


@router.get("/api/income-actual")
async def income_actual(request: Request, months: int = 12, member: str = ""):
    u = _need(request)
    months = max(3, min(months, 36))
    conn = db()
    try:
        owner = _member_target(conn, u, member) if member else u["username"]
        rows = conn.execute(
            "SELECT substr(t.op_date,1,7) ym, SUM(t.amount) total FROM transactions t"
            " JOIN accounts a ON a.id=t.account_id"
            " WHERE t.kind='income' AND a.owner=? GROUP BY ym ORDER BY ym DESC LIMIT ?",
            (owner, months),
        ).fetchall()
    finally:
        conn.close()
    by_ym = {r["ym"]: r["total"] for r in rows}
    today = date.today()
    labels, totals = [], []
    for k in range(months - 1, -1, -1):
        y = today.year + (today.month - 1 - k) // 12
        m = (today.month - 1 - k) % 12 + 1
        ym = f"{y:04d}-{m:02d}"
        labels.append(ym)
        totals.append(round(by_ym.get(ym, 0.0), 2))
    return {"labels": labels, "totals": totals}
