"""accounts — routes extraites de src/app.py a l'identique (etape 9, refactor P3e). Decorateurs @app -> @router ; corps inchanges. Helpers deplaces avec elles : _WRAPPER_ALLOW, _account_payload, _estate_meta_err, _fees_paid_eur, _latest_price, _loan_err, _pos_quote_eur, _positions_payload, _tax_country_err, _wrapper_err."""

from datetime import date
import sqlite3

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from src import crowdfund, fx
from src.config import CLASS_KEYS, CLASS_META, FX_SUPPORTED
from src.db import db
from src.models import AccountIn, PositionIn, ValIn
from src.routes.family import _latest_valuations, _txn_summary
from src.security import _audit, _guard_owned_account, _member_target, _need


router = APIRouter()


def _account_payload(row: sqlite3.Row, latest: dict | None, txn: dict | None = None,
                     conn: sqlite3.Connection | None = None) -> dict:
    p = {k: row[k] for k in row.keys()}
    cls = CLASS_META.get(row["asset_class"], {})
    p["class_emoji"] = cls.get("emoji", "📦")
    # estimation indicative immo (v2026.09.060) : surface × prix/m² de
    # référence — JAMAIS une valuation : proposée, appliquée à la main
    p["estimated"] = None
    if (row["asset_class"] == "immobilier" and p.get("area_m2")
            and p.get("price_m2")):
        p["estimated"] = round(p["area_m2"] * p["price_m2"], 2)
    p["last_value"] = latest["value"] if latest else None
    p["last_val_date"] = latest["date"] if latest else None
    cost = row["cost_basis"] or 0.0
    cost_from_tx = False
    if txn and txn["has_tx"]:
        cost = txn["cost"]
        cost_from_tx = True
    p["cost_effective"] = round(cost, 2)
    p["cost_from_tx"] = cost_from_tx
    p["txn_count"] = txn["n"] if txn else 0
    p["income_received"] = txn["income"] if txn else 0.0
    # source de la dernière valorisation + âge en jours (honnêteté des cours :
    # une valeur auto peut être ancienne si le refresh a échoué)
    if latest:
        p["last_val_source"] = latest.get("source") or None
        try:
            p["last_val_age_days"] = max(0, (date.today() - date.fromisoformat(latest["date"])).days)
        except ValueError:
            p["last_val_age_days"] = None
    else:
        p["last_val_source"] = None
        p["last_val_age_days"] = None
    # frais de gestion annuels % : cumul ≈ sur l'historique mensuel réel
    p["fees_pct"] = row["fees_pct"] if "fees_pct" in row.keys() else None
    p["fees_paid"] = _fees_paid_eur(conn, row) if (p["fees_pct"] and conn) else None
    gain = None
    if latest and cost:
        gain = round(latest["value"] - cost, 2)
    p["gain"] = gain
    p["gain_pct"] = round(gain / cost * 100, 2) if (gain is not None and cost) else None
    # multi-devises : équivalent EUR + taux utilisé (null si EUR ou taux manquant)
    ccy = row["currency"] or "EUR"
    p["currency"] = ccy
    p["fx_override"] = row["fx_override"]
    p["fx"] = None
    if latest and ccy != "EUR":
        today = date.today().isoformat()
        fxr = fx.lookup(conn, ccy, today, row["fx_override"]) if conn else None
        if fxr is None:
            p["fx"] = {"rate": None, "value_eur": None, "error": "rate_missing"}
        else:
            p["fx"] = {
                "rate": fxr["rate"],
                "date": fxr["date"],
                "source": fxr["source"],
                "value_eur": round(latest["value"] / fxr["rate"], 2),
                "stale": fx.warn(fxr, today),
            }
    # module Crédits (v2026.09.057) : crédit lié au bien (équité « valeur −
    # restant » + courbe dans la ligne Actifs) — le passif vit dans loans
    p["loan"] = None
    if conn and row["asset_class"] == "immobilier":
        loan = conn.execute(
            "SELECT id, name, currency, principal_remaining, rate_annual,"
            " monthly_payment FROM loans WHERE account_id=? AND active=1"
            " ORDER BY id LIMIT 1", (row["id"],)
        ).fetchone()
        if loan:
            p["loan"] = dict(loan)
    return p


# ---------------------------------------------------------------- routes actifs
@router.get("/api/accounts")
async def list_accounts(request: Request, member: str = ""):
    u = _need(request)
    conn = db()
    owner = _member_target(conn, u, member) if member else u["username"]
    try:
        latest = _latest_valuations(conn)
        txns = _txn_summary(conn)
        rows = conn.execute(
            "SELECT * FROM accounts WHERE owner=? ORDER BY asset_class, name", (owner,)
        ).fetchall()
        out = [_account_payload(r, latest.get(r["id"]), txns.get(r["id"]), conn) for r in rows]
        # portefeuille : composition des comptes bourse auto (v2026.09.025)
        pf_ids = [r["id"] for r in rows
                  if r["asset_class"] == "bourse" and r["valuation_mode"] == "auto"]
        for a in out:
            if a["id"] in pf_ids:
                a["positions"] = _positions_payload(conn, a["id"])
    finally:
        conn.close()
    return {"accounts": out}


# enveloppe fiscale d'un actif : elle détermine la PV nette (règles FR/LU à
# venir — v026 roadmap). Classes autorisées par enveloppe : PEA/CTO = titres
# (bourse), AV = contrats d'assurance (bourse ou épargne fonds euros).
_WRAPPER_ALLOW = {"pea": ("bourse",), "cto": ("bourse",), "av": ("bourse", "epargne")}


def _estate_meta_err(area_m2: float | None, price_m2: float | None,
                     asset_class: str) -> str | None:
    """Garde v2026.09.060 : surface / prix au m² réservés aux biens immo."""
    for v, what in ((area_m2, "Surface"), (price_m2, "Prix au m²")):
        if v is not None:
            if asset_class != "immobilier":
                return "La surface / le prix au m² est réservé aux biens immobiliers"
            try:
                if float(v) <= 0:
                    return f"{what} invalide"
            except (TypeError, ValueError):
                return f"{what} invalide"
    return None


def _wrapper_err(wrapper: str | None, asset_class: str) -> str | None:
    if wrapper is None:
        return None
    if wrapper not in _WRAPPER_ALLOW:
        return "Enveloppe fiscale invalide"
    if asset_class not in _WRAPPER_ALLOW[wrapper]:
        return "Enveloppe incompatible avec cette classe d'actif"
    return None


def _tax_country_err(tax_country: str | None) -> str | None:
    if tax_country is not None and tax_country not in ("", "fr", "lu"):
        return "Pays fiscal invalide (fr, lu ou vide)"
    return None


# Crédit lié à l'actif (v2026.09.033) : seuls les biens immobiliers portent un
# prêt — le « conteneur reste l'actif » (option ③-a validée Fred).
def _loan_err(principal: float, rate: float, monthly: float,
              asset_class: str) -> str | None:
    if principal < 0 or rate < 0 or monthly < 0:
        return "Montants du crédit invalides (négatifs)"
    if rate > 100:
        return "Taux du crédit invalide (> 100 %)"
    if (principal > 0 or rate > 0 or monthly > 0) and asset_class != "immobilier":
        return "Un crédit ne peut être lié qu'à un actif immobilier"
    return None


@router.post("/api/accounts")
async def create_account(body: AccountIn, request: Request):
    u = _need(request)
    if not body.name.strip():
        return JSONResponse({"detail": "Nom requis"}, status_code=400)
    if body.asset_class not in CLASS_KEYS:
        return JSONResponse({"detail": "Classe d'actif invalide"}, status_code=400)
    if body.asset_class == "crowdfunding":
        # classe 100 % alimentée par le module Crowdfunding (décision Fred 2026-09-08)
        return JSONResponse({"detail": "La classe Crowdfunding est gérée par le module — suivez vos projets dans la section Crowdfunding"}, status_code=400)
    mode = body.valuation_mode if body.valuation_mode in ("manual", "auto") else "manual"
    # les actifs auto sont valorisés en EUR (cours converti au refresh)
    ccy = "EUR" if mode == "auto" else (body.currency or "EUR").upper()
    if ccy not in FX_SUPPORTED:
        return JSONResponse({"detail": "Devise non supportée"}, status_code=400)
    if body.fees_pct is not None and body.fees_pct < 0:
        return JSONResponse({"detail": "Frais annuels invalides"}, status_code=400)
    werr = _wrapper_err(body.wrapper, body.asset_class)
    if werr:
        return JSONResponse({"detail": werr}, status_code=400)
    terr = _tax_country_err(body.tax_country)
    if terr:
        return JSONResponse({"detail": terr}, status_code=400)
    lerr = _loan_err(body.loan_principal, body.loan_rate, body.loan_monthly,
                    body.asset_class)
    if lerr:
        return JSONResponse({"detail": lerr}, status_code=400)
    emerr = _estate_meta_err(body.area_m2, body.price_m2, body.asset_class)
    if emerr:
        return JSONResponse({"detail": emerr}, status_code=400)
    conn = db()
    cur = conn.execute(
        "INSERT INTO accounts (owner, name, asset_class, institution, currency, fx_override, cost_basis, fees_pct, wrapper, tax_country, loan_principal, loan_rate, loan_monthly, open_date, notes, active,"
        " valuation_mode, symbol, quantity, area_m2, price_m2) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (u["username"], body.name.strip(), body.asset_class, body.institution.strip(), ccy,
         round(body.fx_override, 6) if body.fx_override else None, body.cost_basis or 0,
         round(body.fees_pct, 4) if body.fees_pct is not None else None,
         body.wrapper, body.tax_country or "",
         round(body.loan_principal, 2) if body.loan_principal else 0,
         round(body.loan_rate, 4) if body.loan_rate else 0,
         round(body.loan_monthly, 2) if body.loan_monthly else 0,
         body.open_date, body.notes.strip(), body.active,
         mode,
         body.symbol.strip().upper(), body.quantity or 0,
         round(body.area_m2, 2) if body.area_m2 is not None else None,
         round(body.price_m2, 2) if body.price_m2 is not None else None),
    )
    aid = cur.lastrowid
    # v2026.09.025 — un compte bourse auto créé avec un symbole (ancien modèle
    # 1 ligne) devient un portefeuille à 1 position : le compte reste conteneur.
    if body.asset_class == "bourse" and mode == "auto" and (body.symbol or "").strip():
        conn.execute(
            "INSERT INTO positions (account_id, symbol, label, quantity, pru) VALUES (?,?,?,?,NULL)",
            (aid, body.symbol.strip().upper(), body.name.strip(), body.quantity or 0),
        )
    if body.initial_value is not None and body.valuation_mode != "auto":
        d = body.open_date or date.today().isoformat()
        conn.execute(
            "INSERT INTO valuations (account_id, val_date, value, source) VALUES (?,?,?, 'manual')",
            (aid, d, round(body.initial_value, 2)),
        )
    # module Crédits (v2026.09.056) : un crédit saisi sur la fiche d'un bien
    # (champs legacy loan_*, conservés pour compatibilité) est matérialisé
    # dans le module Crédits — le compte ne porte plus le passif
    if body.asset_class == "immobilier" and (body.loan_principal or 0) > 0:
        d0 = body.open_date or date.today().isoformat()
        conn.execute(
            "INSERT INTO loans (owner, name, loan_type, lender, currency,"
            " principal_initial, principal_remaining, rate_annual,"
            " monthly_payment, insurance_monthly, start_date, account_id,"
            " created_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,0,?,?, datetime('now'), datetime('now'))",
            (u["username"], body.name.strip(), "immo", body.institution.strip(),
             ccy, round(body.loan_principal, 2), round(body.loan_principal, 2),
             round(body.loan_rate, 4) if body.loan_rate else 0,
             round(body.loan_monthly, 2) if body.loan_monthly else 0,
             d0, aid),
        )
    conn.commit()
    conn.close()
    _audit(u["username"], "Création d'actif", f"#{aid} {body.name.strip()}")
    return {"id": aid}


@router.put("/api/accounts/{aid}")
async def update_account(aid: int, body: AccountIn, request: Request):
    u = _need(request)
    conn = db()
    if not _guard_owned_account(conn, aid, u["username"]):
        conn.close()
        return JSONResponse({"detail": "Actif introuvable"}, status_code=404)
    if crowdfund.is_cf_account(conn, aid):
        conn.close()
        return JSONResponse({"detail": "Actif géré par le module Crowdfunding (valeur calculée)"}, status_code=400)
    mode = body.valuation_mode if body.valuation_mode in ("manual", "auto") else "manual"
    ccy = "EUR" if mode == "auto" else (body.currency or "EUR").upper()
    if ccy not in FX_SUPPORTED:
        conn.close()
        return JSONResponse({"detail": "Devise non supportée"}, status_code=400)
    werr = _wrapper_err(body.wrapper, body.asset_class)
    if werr:
        conn.close()
        return JSONResponse({"detail": werr}, status_code=400)
    terr = _tax_country_err(body.tax_country)
    if terr:
        conn.close()
        return JSONResponse({"detail": terr}, status_code=400)
    lerr = _loan_err(body.loan_principal, body.loan_rate, body.loan_monthly,
                    body.asset_class)
    if lerr:
        conn.close()
        return JSONResponse({"detail": lerr}, status_code=400)
    emerr = _estate_meta_err(body.area_m2, body.price_m2, body.asset_class)
    if emerr:
        conn.close()
        return JSONResponse({"detail": emerr}, status_code=400)
    conn.execute(
        "UPDATE accounts SET name=?, asset_class=?, institution=?, currency=?, fx_override=?, cost_basis=?, fees_pct=?, wrapper=?, tax_country=?, loan_principal=?, loan_rate=?, loan_monthly=?, open_date=?, notes=?,"
        " active=?, valuation_mode=?, symbol=?, quantity=?, updated_at=datetime('now') WHERE id=?",
        (body.name.strip(), body.asset_class, body.institution.strip(), ccy,
         round(body.fx_override, 6) if body.fx_override else None, body.cost_basis or 0,
         round(body.fees_pct, 4) if body.fees_pct is not None else None,
         body.wrapper, body.tax_country or "",
         round(body.loan_principal, 2) if body.loan_principal else 0,
         round(body.loan_rate, 4) if body.loan_rate else 0,
         round(body.loan_monthly, 2) if body.loan_monthly else 0,
         body.open_date, body.notes.strip(), body.active,
         mode,
         body.symbol.strip().upper(), body.quantity or 0, aid),
    )
    # v2026.09.060 — surface / prix au m² : mis à jour SEULEMENT si le client
    # les envoie (l'UI antérieure n'a pas ces champs → ne jamais les effacer)
    b_u = body.model_dump(exclude_unset=True)
    if "area_m2" in b_u or "price_m2" in b_u:
        conn.execute(
            "UPDATE accounts SET area_m2=?, price_m2=?, updated_at=datetime('now')"
            " WHERE id=?",
            (round(b_u["area_m2"], 2) if b_u.get("area_m2") is not None else None,
             round(b_u["price_m2"], 2) if b_u.get("price_m2") is not None else None,
             aid),
        )
    # v2026.09.025 — passage d'un compte bourse existant en auto avec symbole
    # (sans ligne déjà gérée) : on matérialise la position #1
    if body.asset_class == "bourse" and mode == "auto" and (body.symbol or "").strip():
        has_pos = conn.execute(
            "SELECT 1 FROM positions WHERE account_id=?", (aid,)
        ).fetchone()
        if not has_pos:
            conn.execute(
                "INSERT INTO positions (account_id, symbol, label, quantity, pru) VALUES (?,?,?,?,NULL)",
                (aid, body.symbol.strip().upper(), body.name.strip(), body.quantity or 0),
            )
    conn.commit()
    conn.close()
    _audit(u["username"], "Modification d'actif", f"#{aid} {body.name.strip()}")
    return {"ok": True}


@router.delete("/api/accounts/{aid}")
async def delete_account(aid: int, request: Request):
    u = _need(request)
    conn = db()
    row = conn.execute(
        "SELECT name FROM accounts WHERE id=? AND owner=?", (aid, u["username"])
    ).fetchone()
    if crowdfund.is_cf_account(conn, aid):
        conn.close()
        return JSONResponse({"detail": "Actif géré par le module Crowdfunding — retirez la plateforme dans la section Crowdfunding"}, status_code=400)
    conn.execute("DELETE FROM accounts WHERE id=? AND owner=?", (aid, u["username"]))
    conn.commit()
    conn.close()
    if row:
        _audit(u["username"], "Suppression d'actif", f"#{aid} {row['name']}")
    return {"ok": True}


def _latest_price(conn: sqlite3.Connection, symbol: str) -> dict | None:
    r = conn.execute(
        "SELECT price, currency, ts FROM prices WHERE symbol=? ORDER BY ts DESC LIMIT 1",
        (symbol,),
    ).fetchone()
    return dict(r) if r else None


def _pos_quote_eur(conn: sqlite3.Connection, symbol: str, d: str | None = None) -> dict | None:
    """Cours (cache prices) converti en EUR — jamais de réseau ici."""
    px = _latest_price(conn, symbol)
    if px is None:
        return None
    ccy = px["currency"] or "EUR"
    out = {"price": px["price"], "currency": ccy, "ts": px["ts"]}
    if ccy in ("", "EUR"):
        out["price_eur"] = px["price"]
    else:
        fxr = fx.lookup(conn, ccy, d or date.today().isoformat(), None)
        if fxr is None:
            return None
        out["price_eur"] = px["price"] / fxr["rate"]
    return out


def _positions_payload(conn: sqlite3.Connection, account_id: int) -> list[dict]:
    """Lignes d'un compte avec cours, valeur EUR, poids, PV brute (PRU) et
    dividendes enregistrés (montant = quantité ACTUELLE × montant/action)."""
    rows = conn.execute(
        "SELECT * FROM positions WHERE account_id=? ORDER BY id", (account_id,)
    ).fetchall()
    divs = conn.execute(
        "SELECT d.*, p.symbol, p.quantity FROM dividend_events d JOIN positions p ON p.id=d.position_id"
        " WHERE p.account_id=? ORDER BY d.ex_date", (account_id,)
    ).fetchall()
    by_pos: dict[int, list[dict]] = {}
    for d in divs:
        by_pos.setdefault(d["position_id"], []).append({
            "id": d["id"], "ex_date": d["ex_date"], "per_share": d["per_share"],
            "note": d["note"], "amount": round((d["quantity"] or 0) * d["per_share"], 2)
            if d["quantity"] else None, "symbol": d["symbol"],
        })
    out = []
    for r in rows:
        q = _pos_quote_eur(conn, r["symbol"]) if r["active"] else None
        line = {
            "id": r["id"], "account_id": r["account_id"], "symbol": r["symbol"], "label": r["label"],
            "quantity": r["quantity"], "pru": r["pru"], "active": bool(r["active"]),
            "price": q["price"] if q else None,
            "price_currency": q["currency"] if q else None,
            "price_ts": q["ts"] if q else None,
            "value_eur": round((r["quantity"] or 0) * q["price_eur"], 2) if q else None,
            "gain_eur": round((r["quantity"] or 0) * (q["price_eur"] - (r["pru"] or 0)), 2)
            if q and r["pru"] is not None else None,
            "gain_pct": round((q["price_eur"] / r["pru"] - 1) * 100, 2)
            if q and r["pru"] else None,
            "dividends": by_pos.get(r["id"], []),
        }
        if q and r["pru"] is not None:
            line["cost_eur"] = round((r["quantity"] or 0) * r["pru"], 2)
        out.append(line)
    vals = [l for l in out if l["value_eur"] is not None and l["active"]]
    tot = sum(l["value_eur"] for l in vals)
    for l in out:
        l["weight_pct"] = round(l["value_eur"] / tot * 100, 2) if (tot and l["value_eur"] is not None) else None
        l["portfolio_eur"] = round(tot, 2)
    return out


def _fees_paid_eur(conn: sqlite3.Connection, row: sqlite3.Row) -> dict | None:
    """Cumul ≈ des frais de gestion : taux annuel appliqué au prorata mensuel
    sur la DERNIÈRE valorisation de chaque mois (historique réel) — plusieurs
    valorisations dans un même mois (refresh auto, captures) ne comptent
    qu'une fois : une par mois, sinon le cumul serait surestimé."""
    pct = row["fees_pct"]
    if pct is None or pct <= 0:
        return None
    # une ligne par mois : dernière val_date du mois (ex-aequo même jour ->
    # MAX(id) gagne, convention du modèle financier)
    vals = conn.execute(
        "SELECT val_date, value FROM ("
        " SELECT val_date, value, ROW_NUMBER() OVER ("
        "   PARTITION BY substr(val_date,1,7) ORDER BY val_date DESC, id DESC) rn"
        " FROM valuations WHERE account_id=? AND val_date <= ?)"
        " WHERE rn = 1 ORDER BY val_date", (row["id"], date.today().isoformat())
    ).fetchall()
    if not vals:
        return None
    tot = 0.0
    for v in vals:
        tot += (v["value"] or 0) * pct / 100.0 / 12.0
    first = vals[0]["val_date"][:7]
    last = vals[-1]["val_date"][:7]
    y1, m1 = int(first[:4]), int(first[5:7])
    y2, m2 = int(last[:4]), int(last[5:7])
    months = (y2 - y1) * 12 + (m2 - m1) + 1
    return {"fees_pct": pct, "paid_eur": round(tot, 2), "months": months,
            "from_ym": first, "to_ym": last}


@router.post("/api/accounts/{aid}/positions")
async def create_position(aid: int, body: PositionIn, request: Request):
    u = _need(request)
    conn = db()
    acc = conn.execute(
        "SELECT * FROM accounts WHERE id=? AND owner=?", (aid, u["username"])
    ).fetchone()
    if acc is None:
        conn.close()
        return JSONResponse({"detail": "Actif introuvable"}, status_code=404)
    if acc["asset_class"] != "bourse" or acc["valuation_mode"] != "auto":
        conn.close()
        return JSONResponse({"detail": "Lignes réservées aux comptes bourse valorisés au cours"}, status_code=400)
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
    cur = conn.execute(
        "INSERT INTO positions (account_id, symbol, label, quantity, pru)"
        " VALUES (?,?,?,?,?)",
        (aid, sym, (body.label or "").strip()[:80],
         round(body.quantity, 6),
         round(body.pru, 6) if body.pru is not None else None),
    )
    conn.commit()
    pid = cur.lastrowid
    conn.close()
    _audit(u["username"], "Ajout de ligne portefeuille", f"#{pid} {sym}")
    return {"id": pid}


@router.post("/api/accounts/{aid}/valuation")
async def add_valuation(aid: int, body: ValIn, request: Request):
    u = _need(request)
    conn = db()
    row = conn.execute(
        "SELECT id FROM accounts WHERE id=? AND active=1 AND owner=?", (aid, u["username"])
    ).fetchone()
    if row is None:
        conn.close()
        return JSONResponse({"detail": "Actif introuvable"}, status_code=404)
    if crowdfund.is_cf_account(conn, aid):
        conn.close()
        return JSONResponse({"detail": "Valorisation gérée par le module Crowdfunding"}, status_code=400)
    d = body.val_date or date.today().isoformat()
    conn.execute(
        "INSERT INTO valuations (account_id, val_date, value, source, note) VALUES (?,?,?,?,?)",
        (aid, d, round(body.value, 2), "manual", body.note.strip()),
    )
    conn.commit()
    conn.close()
    _audit(u["username"], "Saisie de valorisation", f"#{aid} le {d}")
    return {"ok": True}
