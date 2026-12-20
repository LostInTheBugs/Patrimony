"""Tableau des anomalies — moteur (roadmap v2 n° 5, 2026.12.029).

Une seule liste, triée par gravité, de tout ce qui cloche dans les données et
dans le patrimoine. Le moteur réutilise les analyses existantes et ajoute
quelques contrôles qui n'existaient nulle part :

- **données** (src.reliability.data_health) : compte jamais valorisé,
  valorisation datée dans le futur, valorisation périmée, taux de change
  absent ou périmé, compte « auto » sans source, prix de marché périmés ;
- **valorisations figées** (nouveau) : sur un compte coté (bourse, crypto,
  métaux), les ``FROZEN_MIN_VALS`` dernières valorisations ont exactement la
  même valeur sur au moins ``FROZEN_DAYS`` jours — la source de prix ne suit
  plus, ou la valeur est recopiée à la main ;
- **variations** (src.review.monthly_review sur le mois précédent et le mois
  courant) : variation inexpliquée (solde initial manquant alors que le compte
  est déclaré ouvert avant le mois — la première valorisation d'un compte
  nouveau est son solde initial, pas une anomalie —, valeur qui n'a pas
  suivi les opérations, compte sans prix de marché qui bouge trop) et saut de
  valeur suspect sur un compte coté ; saut de plus de 50 % entre les deux
  dernières valorisations (src.reliability) ;
- **doublons** (nouveau) : opérations identiques (même compte, même jour, même
  type, même montant ; deux opérations importées avec des identifiants source
  différents ne sont pas des doublons), valorisations contradictoires le même
  jour, comptes actifs portant le même nom ;
- **cohérence** (nouveau) : valeur négative sur un actif autre qu'un compte
  courant (découvert sur un compte courant : information), opérations datées
  de plus de ``FUTURE_TX_DAYS`` jours dans le futur, compte clos dont la
  dernière valeur n'est pas nulle, crédit dont le restant dû dépasse le
  capital emprunté ;
- **prévu / réel** (src.reconcile.reconcile_flows sur 3 mois) : échéance
  prévue introuvable, règle dont le montant ne correspond plus, grosse
  dépense imprévue ;
- **frais** (src.fees.fee_analysis) : compte de placement aux frais élevés
  (pas les comptes courants, dont le solde ne sert pas d'assiette), comptes de
  placement sans frais renseignés ;
- **allocation** (src.allocation, si une cible est définie) : classe sortie
  de sa bande de tolérance.

Chaque anomalie porte une clé stable (``key``) : l'utilisateur peut la marquer
« normale » (table ``anomaly_ignores``), elle disparaît alors de la liste tant
que la clé ne change pas (une nouvelle occurrence a une nouvelle clé).

Domaine PUR : la connexion est passée en paramètre, aucune écriture, aucun
appel réseau. Un contrôle qui échoue n'empêche pas les autres : son nom est
listé dans ``errors``.
"""

import logging
from datetime import date, timedelta

from src import fx
from src.allocation import allocation as allocation_engine
from src.fees import fee_analysis
from src.household import _members
from src.reconcile import reconcile_flows
from src.reliability import data_health
from src.review import _ym_shift, monthly_review

log = logging.getLogger("patrimony.anomalies")

SEVERITIES = ("high", "medium", "low")
CATEGORIES = ("data", "variation", "duplicate", "consistency", "flow", "fee", "allocation")

FROZEN_CLASSES = ("bourse", "crypto", "metaux")
FROZEN_MIN_VALS = 3          # nombre de valorisations identiques consécutives
FROZEN_DAYS = 30             # écart minimal entre la première et la dernière
UNX_HIGH_EUR = 5000.0        # variation inexpliquée au-delà : gravité haute
DUP_WINDOW_DAYS = 730        # doublons d'opérations cherchés sur 2 ans
FUTURE_TX_DAYS = 7           # opération future tolérée (échéance programmée)
UNPLANNED_MIN_EUR = 1000.0   # dépense imprévue signalée au-delà
RECONCILE_MONTHS = 3
MAX_ITEMS_PER_CODE = 50

_SEV_RANK = {"high": 0, "medium": 1, "low": 2}


def _r2(x) -> float | None:
    return None if x is None else round(float(x), 2) + 0.0


def _eur(conn, amount: float, ccy: str, d_iso: str, override=None) -> float | None:
    if not ccy or ccy == "EUR":
        return amount
    f = fx.lookup(conn, ccy, d_iso, override)
    return amount / f["rate"] if f and f.get("rate") else None


class _Out:
    """Accumulateur d'anomalies (clé unique, plafond par code)."""

    def __init__(self):
        self.items: list[dict] = []
        self._keys: set[str] = set()
        self._per_code: dict[str, int] = {}
        self.truncated: dict[str, int] = {}

    def add(self, code: str, category: str, severity: str, key: str, *, page: str,
            account_id=None, account=None, owner=None, date_=None, amount=None,
            params: dict | None = None):
        if key in self._keys:
            return
        n = self._per_code.get(code, 0)
        if n >= MAX_ITEMS_PER_CODE:
            self.truncated[code] = self.truncated.get(code, 0) + 1
            return
        self._per_code[code] = n + 1
        self._keys.add(key)
        self.items.append({
            "key": key, "code": code, "category": category, "severity": severity,
            "page": page, "account_id": account_id, "account": account, "owner": owner,
            "date": date_, "amount": _r2(amount), "params": params or {},
        })


# ---------------------------------------------------------------- données
def _check_data(conn, owners, today, out: _Out, acc_owner: dict):
    h = data_health(conn, owners, today=today)
    for fxi in h["fx"]:
        if fxi["last_date"] is None:
            out.add("fx_missing", "data", "high", f"fx_missing:{fxi['ccy']}", page="rel",
                    params={"ccy": fxi["ccy"]})
        elif fxi["stale"]:
            out.add("fx_stale", "data", "medium", f"fx_stale:{fxi['ccy']}:{fxi['last_date']}",
                    page="rel", date_=fxi["last_date"],
                    params={"ccy": fxi["ccy"], "days": fxi["days"]})
    for a in h["accounts"]:
        base = {"account_id": a["id"], "account": a["name"], "owner": acc_owner.get(a["id"]),
                "page": "rel"}
        iss = a["issues"]
        if "no_valuation" in iss:
            out.add("no_valuation", "data", "high", f"no_valuation:{a['id']}", **base,
                    params={"cls": a["cls"]})
        if "future_date" in iss:
            out.add("future_valuation", "data", "high",
                    f"future_valuation:{a['id']}:{a['last_date']}", **base,
                    date_=a["last_date"], amount=a["value_eur"])
        if "stale" in iss:
            sev = "high" if a["days"] > 2 * a["threshold"] else "medium"
            out.add("stale", "data", sev, f"stale:{a['id']}:{a['last_date']}", **base,
                    date_=a["last_date"], amount=a["value_eur"],
                    params={"days": a["days"], "threshold": a["threshold"]})
        if "auto_empty" in iss:
            out.add("auto_empty", "data", "medium", f"auto_empty:{a['id']}", **base)
        if "price_stale" in iss and a["symbols"]:
            out.add("price_stale", "data", "medium",
                    f"price_stale:{a['id']}:{','.join(sorted(a['symbols']))}", **base,
                    params={"symbols": ", ".join(a["symbols"][:5]),
                            "n": len(a["symbols"])})
        if "jump" in iss:
            out.add("value_jump", "variation", "medium", f"value_jump:{a['id']}:{a['last_date']}",
                    **{**base, "page": "actifs"}, date_=a["last_date"], amount=a["value_eur"],
                    params={"pct": a["jump_pct"]})


# ---------------------------------------------------------------- figées
def _check_frozen(conn, accs: list, today, out: _Out):
    for a in accs:
        if a["asset_class"] not in FROZEN_CLASSES:
            continue
        vals = conn.execute(
            "SELECT val_date, value FROM valuations WHERE account_id=?"
            " ORDER BY val_date DESC, id DESC LIMIT 40", (a["id"],)).fetchall()
        if len(vals) < FROZEN_MIN_VALS or not vals[0]["value"]:
            continue
        v0 = vals[0]["value"]
        run = 1
        for r in vals[1:]:
            if abs(r["value"] - v0) > 1e-9:
                break
            run += 1
        if run < FROZEN_MIN_VALS:
            continue
        first, last = vals[run - 1]["val_date"][:10], vals[0]["val_date"][:10]
        days = (date.fromisoformat(last) - date.fromisoformat(first)).days
        if days < FROZEN_DAYS:
            continue
        out.add("frozen", "data", "medium", f"frozen:{a['id']}:{first}",
                page="actifs", account_id=a["id"], account=a["name"], owner=a["owner"],
                date_=first, amount=_eur(conn, v0, a["currency"], last, a["fx_override"]),
                params={"n": run, "days": days, "since": first})


# ---------------------------------------------------------------- variations
def _check_review(conn, owners, today, out: _Out, acc_owner: dict):
    cur = f"{today.year:04d}-{today.month:02d}"
    for ym in (_ym_shift(cur, -1), cur):
        rv = monthly_review(conn, owners, ym, today=today)
        unx = rv.get("unexplained") or {}
        for x in unx.get("accounts", []):
            amt = x["amount"]
            if x.get("reason") == "no_start":
                # première valorisation d'un compte ouvert (ou ajouté) ce
                # mois-là : c'est son solde initial, pas une anomalie — sauf
                # si la date d'ouverture déclarée est antérieure au mois
                od = conn.execute("SELECT open_date FROM accounts WHERE id=?",
                                  (x["id"],)).fetchone()
                if not od or not od["open_date"] or od["open_date"][:7] >= ym:
                    continue
            sev = "high" if abs(amt) >= UNX_HIGH_EUR else "medium"
            out.add("unexplained", "variation", sev, f"unexplained:{x['id']}:{ym}",
                    page="ev", account_id=x["id"], account=x["name"], owner=acc_owner.get(x["id"]),
                    date_=ym, amount=amt,
                    params={"reason": x.get("reason"), "ym": ym})
        for x in unx.get("suspect", []):
            out.add("market_jump", "variation", "low", f"market_jump:{x['id']}:{ym}",
                    page="ev", account_id=x["id"], account=x["name"], owner=acc_owner.get(x["id"]),
                    date_=ym, amount=x.get("amount"), params={"ym": ym, "pct": x.get("pct")})


# ---------------------------------------------------------------- doublons
def _check_duplicates(conn, owners, today, out: _Out):
    ph = ",".join("?" * len(owners))
    since = (today - timedelta(days=DUP_WINDOW_DAYS)).isoformat()
    groups = conn.execute(
        "SELECT t.account_id, substr(t.op_date,1,10) AS d, t.kind, ROUND(t.amount,2) AS amt,"
        " COUNT(*) AS n, GROUP_CONCAT(COALESCE(t.source_id,''), char(31)) AS srcs,"
        " a.name, a.owner, a.currency, a.fx_override"
        " FROM transactions t JOIN accounts a ON a.id=t.account_id"
        f" WHERE a.owner IN ({ph}) AND t.op_date >= ?"
        " GROUP BY t.account_id, substr(t.op_date,1,10), t.kind, ROUND(t.amount,2)"
        " HAVING COUNT(*) > 1 ORDER BY d DESC", [*owners, since]).fetchall()
    for g in groups:
        srcs = [s for s in (g["srcs"] or "").split("\x1f")]
        non_empty = [s for s in srcs if s]
        # opérations importées avec des identifiants différents : distinctes
        if len(non_empty) == len(srcs) and len(set(non_empty)) == len(non_empty):
            continue
        extra = (g["n"] - 1) * abs(g["amt"])
        out.add("dup_tx", "duplicate", "medium",
                f"dup_tx:{g['account_id']}:{g['d']}:{g['kind']}:{g['amt']}",
                page="ops", account_id=g["account_id"], account=g["name"], owner=g["owner"],
                date_=g["d"], amount=_eur(conn, extra, g["currency"], g["d"], g["fx_override"]),
                params={"n": g["n"], "kind": g["kind"], "unit": g["amt"],
                        "ccy": g["currency"] or "EUR"})
    vals = conn.execute(
        "SELECT v.account_id, substr(v.val_date,1,10) AS d, COUNT(*) AS n,"
        " MIN(v.value) AS lo, MAX(v.value) AS hi, a.name, a.owner, a.currency"
        " FROM valuations v JOIN accounts a ON a.id=v.account_id"
        f" WHERE a.owner IN ({ph}) AND a.active=1 AND v.val_date >= ?"
        " GROUP BY v.account_id, substr(v.val_date,1,10)"
        " HAVING COUNT(*) > 1 AND MAX(v.value) - MIN(v.value) > 0.005"
        " ORDER BY d DESC", [*owners, since]).fetchall()
    for v in vals:
        out.add("dup_val", "duplicate", "low", f"dup_val:{v['account_id']}:{v['d']}",
                page="actifs", account_id=v["account_id"], account=v["name"], owner=v["owner"],
                date_=v["d"], params={"n": v["n"], "lo": _r2(v["lo"]), "hi": _r2(v["hi"]),
                                      "ccy": v["currency"] or "EUR"})
    names = conn.execute(
        "SELECT owner, asset_class, LOWER(TRIM(name)) AS k, COUNT(*) AS n, MIN(name) AS name,"
        " GROUP_CONCAT(id) AS ids FROM accounts"
        f" WHERE owner IN ({ph}) AND active=1"
        " AND (close_date IS NULL OR close_date='' OR close_date >= ?)"
        " GROUP BY owner, asset_class, LOWER(TRIM(name)) HAVING COUNT(*) > 1",
        [*owners, today.isoformat()]).fetchall()
    for r in names:
        ids = sorted(int(i) for i in r["ids"].split(","))
        out.add("dup_account", "duplicate", "low",
                f"dup_account:{'-'.join(map(str, ids))}", page="actifs",
                account_id=ids[0], account=r["name"], owner=r["owner"],
                params={"n": r["n"], "cls": r["asset_class"]})


# ---------------------------------------------------------------- cohérence
def _check_consistency(conn, owners, accs: list, today, out: _Out):
    today_iso = today.isoformat()
    for a in accs:
        last = conn.execute(
            "SELECT val_date, value FROM valuations WHERE account_id=?"
            " ORDER BY val_date DESC, id DESC LIMIT 1", (a["id"],)).fetchone()
        if not last:
            continue
        d = last["val_date"][:10]
        closed = bool(a["close_date"]) and a["close_date"][:10] < today_iso
        base = {"page": "actifs", "account_id": a["id"], "account": a["name"],
                "owner": a["owner"], "date_": d}
        val_eur = _eur(conn, last["value"], a["currency"], d, a["fx_override"])
        if closed:
            if abs(last["value"]) > 0.005:
                out.add("closed_value", "consistency", "low",
                        f"closed_value:{a['id']}:{a['close_date'][:10]}", **base,
                        amount=val_eur, params={"closed": a["close_date"][:10]})
            continue
        if last["value"] < 0:
            if a["asset_class"] == "comptes":
                out.add("overdraft", "consistency", "low", f"overdraft:{a['id']}:{d}",
                        **base, amount=val_eur)
            else:
                out.add("negative_value", "consistency", "high",
                        f"negative_value:{a['id']}:{d}", **base, amount=val_eur,
                        params={"cls": a["asset_class"]})
    ph = ",".join("?" * len(owners))
    lim = (today + timedelta(days=FUTURE_TX_DAYS)).isoformat()
    for t in conn.execute(
            "SELECT t.id, t.account_id, substr(t.op_date,1,10) AS d, t.kind, t.amount,"
            " a.name, a.owner, a.currency, a.fx_override FROM transactions t"
            " JOIN accounts a ON a.id=t.account_id"
            f" WHERE a.owner IN ({ph}) AND substr(t.op_date,1,10) > ?"
            " ORDER BY t.op_date", [*owners, lim]).fetchall():
        out.add("future_tx", "consistency", "medium", f"future_tx:{t['id']}", page="ops",
                account_id=t["account_id"], account=t["name"], owner=t["owner"], date_=t["d"],
                amount=_eur(conn, t["amount"], t["currency"], today_iso, t["fx_override"]),
                params={"kind": t["kind"]})
    for ln in conn.execute(
            "SELECT id, owner, name, currency, principal_initial, principal_remaining FROM loans"
            f" WHERE owner IN ({ph}) AND active=1", owners).fetchall():
        pi, pr = ln["principal_initial"] or 0, ln["principal_remaining"] or 0
        if pi > 0 and pr > pi * 1.001:
            out.add("loan_over", "consistency", "medium", f"loan_over:{ln['id']}:{_r2(pr)}",
                    page="loan", account=ln["name"], owner=ln["owner"],
                    amount=_eur(conn, pr - pi, ln["currency"], today_iso),
                    params={"initial": _r2(pi), "remaining": _r2(pr),
                            "ccy": ln["currency"] or "EUR"})


# ---------------------------------------------------------------- prévu / réel
def _check_flows(conn, owners, today, out: _Out):
    rc = reconcile_flows(conn, owners, today=today, months=RECONCILE_MONTHS)
    for ln in rc["lines"]:
        ref = f"r{ln['rule_id']}" if ln["rule_id"] else f"l{ln['loan_id']}"
        base = {"page": "pvr", "account_id": ln.get("account_id"), "account": ln["account"],
                "owner": ln["owner"]}
        missing = [o for o in ln["occurrences"] if o["status"] == "missing"]
        if missing:
            last = missing[-1]
            sev = "high" if ln["type"] == "income" and len(missing) >= 2 else "medium"
            out.add("flow_missing", "flow", sev, f"flow_missing:{ref}:{last['date']}", **base,
                    date_=last["date"], amount=sum(o["planned"] for o in missing),
                    params={"label": ln["label"], "n": len(missing), "type": ln["type"]})
        if ln["suggest_amount"] is not None:
            out.add("rule_drift", "flow", "low",
                    f"rule_drift:{ref}:{ln['suggest_amount']}", **base,
                    params={"label": ln["label"], "planned": ln["amount"],
                            "observed": ln["suggest_amount"], "ccy": ln["currency"] or "EUR"})
    for u in rc["unplanned"]:
        if u["type"] == "expense" and u["amount"] >= UNPLANNED_MIN_EUR:
            out.add("unplanned_big", "flow", "low",
                    f"unplanned_big:{u['date']}:{u['account']}:{u['amount']}", page="pvr",
                    account=u["account"], owner=u["owner"], date_=u["date"], amount=u["amount"],
                    params={"note": u["note"] or ""})


# ---------------------------------------------------------------- frais
def _check_fees(conn, owners, settings, today, out: _Out):
    fa = fee_analysis(conn, owners, settings, today=today)
    for a in fa["accounts"]:
        # compte courant : la carte ou la tenue de compte rapportées à un
        # petit solde donnent un « taux » sans signification
        if a.get("level") == "high" and a["asset_class"] != "comptes":
            out.add("fee_high", "fee", "medium", f"fee_high:{a['id']}", page="fee",
                    account_id=a["id"], account=a["name"], owner=a["owner"],
                    amount=a["annual"],
                    params={"rate": a["rate_pct"], "high": fa["thresholds"]["high"]})
    n = fa["kpis"].get("no_rate_accounts") or 0
    if n:
        out.add("fee_unknown", "fee", "low", f"fee_unknown:{n}", page="fee", params={"n": n})


# ---------------------------------------------------------------- allocation
def _check_allocation(conn, owners, cfg, today, out: _Out):
    if not cfg or not cfg.get("targets"):
        return
    al = allocation_engine(conn, owners, cfg, today=today, months=0)
    for c in al["classes"]:
        if c["status"] in ("over", "under"):
            out.add("alloc_drift", "allocation", "low",
                    f"alloc_drift:{c['key']}:{c['status']}", page="al", amount=c["gap_eur"],
                    params={"cls": c["key"], "share": c["share_pct"], "target": c["target_pct"],
                            "gap": c["gap_pts"], "band": al["band"], "dir": c["status"]})


# ---------------------------------------------------------------- synthèse
def scan(conn, owners: list[str], settings: dict, alloc_cfg: dict | None = None,
         today: date | None = None, ignored: set | None = None,
         show_ignored: bool = False) -> dict:
    """Toutes les anomalies du périmètre `owners`, triées par gravité.

    `ignored` = clés marquées « normales » par l'utilisateur : retirées de la
    liste (ou gardées avec ``ignored: true`` si `show_ignored`)."""
    today = today or date.today()
    ignored = ignored or set()
    out = _Out()
    errors: list[str] = []
    if owners:
        ph = ",".join("?" * len(owners))
        accs = conn.execute(
            "SELECT id, owner, name, asset_class, currency, fx_override, close_date FROM accounts"
            f" WHERE owner IN ({ph}) AND active=1 ORDER BY id", owners).fetchall()
        acc_owner = {a["id"]: a["owner"] for a in accs}
        checks = (
            ("data", lambda: _check_data(conn, owners, today, out, acc_owner)),
            ("frozen", lambda: _check_frozen(
                conn, [a for a in accs if not a["close_date"] or a["close_date"][:10] >= today.isoformat()],
                today, out)),
            ("review", lambda: _check_review(conn, owners, today, out, acc_owner)),
            ("duplicates", lambda: _check_duplicates(conn, owners, today, out)),
            ("consistency", lambda: _check_consistency(conn, owners, accs, today, out)),
            ("flows", lambda: _check_flows(conn, owners, today, out)),
            ("fees", lambda: _check_fees(conn, owners, settings, today, out)),
            ("allocation", lambda: _check_allocation(conn, owners, alloc_cfg, today, out)),
        )
        for name, fn in checks:
            try:
                fn()
            except Exception:  # un contrôle cassé ne doit pas masquer les autres
                log.exception("anomalies: contrôle %s en échec", name)
                errors.append(name)

    items, n_ignored = [], 0
    for it in out.items:
        if it["key"] in ignored:
            n_ignored += 1
            if not show_ignored:
                continue
            it = {**it, "ignored": True}
        else:
            it = {**it, "ignored": False}
        items.append(it)
    items.sort(key=lambda x: (x["ignored"], _SEV_RANK[x["severity"]],
                              -abs(x["amount"] or 0), x["date"] or "", x["key"]))
    active = [x for x in items if not x["ignored"]]
    counts = {s: sum(1 for x in active if x["severity"] == s) for s in SEVERITIES}
    by_cat = {c: sum(1 for x in active if x["category"] == c) for c in CATEGORIES}
    return {
        "today": today.isoformat(),
        "members": _members(conn, owners) if owners else [],
        "total": len(active),
        "counts": counts,
        "categories": by_cat,
        "ignored": n_ignored,
        "items": items,
        "truncated": out.truncated,
        "errors": errors,
        "thresholds": {"frozen_vals": FROZEN_MIN_VALS, "frozen_days": FROZEN_DAYS,
                       "unx_high": UNX_HIGH_EUR, "dup_days": DUP_WINDOW_DAYS,
                       "future_days": FUTURE_TX_DAYS, "unplanned_min": UNPLANNED_MIN_EUR,
                       "reconcile_months": RECONCILE_MONTHS},
    }
