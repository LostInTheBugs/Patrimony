import json
from datetime import date
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from src import cf_loss, crowdfund
from src.db import db, db_main
from src.routes.system import _get_settings
from src.models import CfImportIn, CfPlatformIn, CfProjectIn
from src.security import _audit, _need, _need_main, _visible_owners


router = APIRouter()
# ================================================================ module Crowdfunding
# Suivi projet-par-projet des plateformes (Bricks.co, La Première Brique) —
# v2026.09.046. Métier dans src/crowdfund.py ; le patrimoine de chaque plateforme
# est matérialisé dans des comptes-auto (classe crowdfunding) par
# refresh_integration → dashboard/évolution/historique sans double saisie.


def _cf_check(body: CfProjectIn) -> str | None:
    if not body.name.strip():
        return "Nom requis"
    if body.platform not in crowdfund.CF_PLATFORMS:
        return "Plateforme inconnue"
    if body.status not in crowdfund.CF_STATUS_KEYS:
        return "Statut inconnu"
    return None


def _cf_row_to_project(conn, pid, owner: str) -> dict | None:
    row = conn.execute(
        "SELECT * FROM cf_projects WHERE id=? AND owner=?", (pid, owner)
    ).fetchone()
    if row is None:
        return None
    return crowdfund.project_computed(row)


@router.get("/api/cf/summary")
async def cf_summary(request: Request, family: int = 0, member: str = ""):
    u = _need(request)
    conn = db()
    try:
        owners = _visible_owners(conn, u, bool(family), member or None)
        return crowdfund.summary_agg(conn, owners)
    finally:
        conn.close()


@router.get("/api/cf/projects")
async def cf_list_projects(request: Request, platform: str = "", status: str = "",
                           family: int = 0, member: str = ""):
    u = _need(request)
    conn = db()
    try:
        owners = _visible_owners(conn, u, bool(family), member or None)
        return {"projects": crowdfund.project_extras(
            conn, owners, platform or None, status or None)}
    finally:
        conn.close()


@router.post("/api/cf/projects")
async def cf_create_project(body: CfProjectIn, request: Request):
    u = _need(request)
    err = _cf_check(body)
    if err:
        return JSONResponse({"detail": err}, status_code=400)
    conn = db()
    try:
        cur = conn.execute(
            """INSERT INTO cf_projects
               (owner, platform, name, city, invested, rate, duration_months,
                start_date, expected_end_date, actual_end_date, status, repaid_capital,
                interest_received, interest_net, interest_remaining,
                interest_remaining_net, real_rate, valuation, contract_type,
                reinvested_from, notes, created_at, updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (u["username"], body.platform, body.name.strip(), body.city.strip(),
             body.invested, body.rate, body.duration_months, body.start_date,
             body.expected_end_date,
             crowdfund.end_date_for(body.status, body.actual_end_date), body.status,
             body.repaid_capital, body.interest_received, body.interest_net,
             body.interest_remaining, body.interest_remaining_net, body.real_rate,
             body.valuation, body.contract_type, body.reinvested_from,
             body.notes.strip(), crowdfund.now_iso(), crowdfund.now_iso()),
        )
        pid = cur.lastrowid
        crowdfund.mark_data(conn, u["username"], body.platform)
        crowdfund.refresh_integration(conn, u["username"])
        conn.commit()
        out = _cf_row_to_project(conn, pid, u["username"])
    finally:
        conn.close()
    _audit(u["username"], "Module crowdfunding : projet créé", f"#{pid} {body.name.strip()}")
    return out or {"ok": True}


@router.put("/api/cf/projects/{pid}")
async def cf_update_project(pid: int, body: CfProjectIn, request: Request):
    u = _need(request)
    err = _cf_check(body)
    if err:
        return JSONResponse({"detail": err}, status_code=400)
    conn = db()
    try:
        row = conn.execute(
            "SELECT id, status, actual_end_date, updated_at FROM cf_projects WHERE id=? AND owner=?",
            (pid, u["username"])).fetchone()
        if row is None:
            return JSONResponse({"detail": "Projet introuvable"}, status_code=404)
        conn.execute(
            """UPDATE cf_projects SET platform=?, name=?, city=?, invested=?, rate=?,
               duration_months=?, start_date=?, expected_end_date=?, actual_end_date=?,
               status=?, repaid_capital=?, interest_received=?, interest_net=?,
               interest_remaining=?, interest_remaining_net=?, real_rate=?,
               contract_type=?, valuation=?, reinvested_from=?, notes=?, updated_at=?
               WHERE id=?""",
            (body.platform, body.name.strip(), body.city.strip(), body.invested,
             body.rate, body.duration_months, body.start_date, body.expected_end_date,
             crowdfund.end_date_for(body.status, body.actual_end_date, row),
             body.status, body.repaid_capital,
             body.interest_received, body.interest_net, body.interest_remaining,
             body.interest_remaining_net, body.real_rate, body.contract_type,
             body.valuation, body.reinvested_from, body.notes.strip(),
             crowdfund.now_iso(), pid),
        )
        crowdfund.mark_data(conn, u["username"], body.platform)
        crowdfund.refresh_integration(conn, u["username"])
        conn.commit()
        out = _cf_row_to_project(conn, pid, u["username"])
    finally:
        conn.close()
    _audit(u["username"], "Module crowdfunding : projet modifié", f"#{pid}")
    return out or {"ok": True}


@router.delete("/api/cf/projects/{pid}")
async def cf_delete_project(pid: int, request: Request):
    u = _need(request)
    conn = db()
    try:
        # neutraliser les liens de réinvestissement, puis cascade des opérations
        conn.execute("UPDATE cf_projects SET reinvested_from=NULL WHERE reinvested_from=?", (pid,))
        cur = conn.execute(
            "DELETE FROM cf_projects WHERE id=? AND owner=?", (pid, u["username"])
        )
        if cur.rowcount == 0:
            return JSONResponse({"detail": "Projet introuvable"}, status_code=404)
        crowdfund.refresh_integration(conn, u["username"])
        conn.commit()
    finally:
        conn.close()
    _audit(u["username"], "Module crowdfunding : projet supprimé", f"#{pid}")
    return {"ok": True}


@router.get("/api/cf/operations")
async def cf_list_operations(request: Request, platform: str = "",
                             project_id: int = 0, q: str = "", type: str = "",
                             limit: int = 200, offset: int = 0,
                             family: int = 0, member: str = ""):
    u = _need(request)
    limit = max(1, min(limit, 1000))
    conn = db()
    try:
        owners = _visible_owners(conn, u, bool(family), member or None)
        wc, args = crowdfund._wc(owners)
        conds, params = ["o." + wc], list(args)
        if platform:
            conds.append("o.platform=?")
            params.append(platform)
        if project_id:
            conds.append("o.project_id=?")
            params.append(project_id)
        if type:
            conds.append("o.type LIKE ?")
            params.append(f"%{type}%")
        if q:
            conds.append("(o.type LIKE ? OR o.details LIKE ? OR COALESCE(p.name,'') LIKE ?)")
            like = f"%{q}%"
            params += [like, like, like]
        where = " WHERE " + " AND ".join(conds)
        total = conn.execute(
            f"SELECT COUNT(*) c FROM cf_operations o LEFT JOIN cf_projects p ON p.id=o.project_id{where}",
            params).fetchone()["c"]
        rows = conn.execute(
            f"""SELECT o.*, p.name AS project_name FROM cf_operations o
                LEFT JOIN cf_projects p ON p.id=o.project_id{where}
                ORDER BY o.op_date DESC, o.id DESC LIMIT ? OFFSET ?""",
            params + [limit, offset]).fetchall()
        items = []
        for r in rows:
            d = dict(r)
            try:
                d["extra"] = json.loads(d["extra"] or "{}")
            except Exception:
                d["extra"] = {}
            items.append(d)
    finally:
        conn.close()
    return {"total": total, "items": items, "limit": limit, "offset": offset}


@router.get("/api/cf/operations/stats")
async def cf_ops_stats(request: Request, family: int = 0, member: str = ""):
    u = _need(request)
    conn = db()
    try:
        owners = _visible_owners(conn, u, bool(family), member or None)
        wc, args = crowdfund._wc(owners)
        rows = conn.execute(
            f"""SELECT o.platform, o.project_id, p.name AS project_name,
                       SUM(CASE WHEN o.amount >= 0 THEN o.amount ELSE 0 END) AS inc,
                       SUM(CASE WHEN o.amount < 0 THEN -o.amount ELSE 0 END) AS out,
                       COUNT(*) AS n
                FROM cf_operations o LEFT JOIN cf_projects p ON p.id=o.project_id
                WHERE o.status IN ('Validée', 'Réussi') AND o.{wc}
                GROUP BY o.platform, o.project_id""", args).fetchall()
        by_platform: dict[str, dict] = {}
        by_project = []
        total_in = total_out = 0.0
        for r in rows:
            inc, out = r["inc"] or 0.0, r["out"] or 0.0
            total_in += inc
            total_out += out
            bp = by_platform.setdefault(r["platform"], {
                "label": crowdfund.CF_PLATFORMS.get(r["platform"], r["platform"]),
                "in": 0.0, "out": 0.0, "n": 0})
            bp["in"] += inc
            bp["out"] += out
            bp["n"] += r["n"]
            if r["project_id"]:
                by_project.append({"project_id": r["project_id"],
                                   "project_name": r["project_name"],
                                   "in": inc, "out": out, "n": r["n"]})
        by_project.sort(key=lambda x: -(x["out"] + x["in"]))
    finally:
        conn.close()
    return {"total_in": round(total_in, 2), "total_out": round(total_out, 2),
            "net": round(total_in - total_out, 2),
            "by_platform": list(by_platform.values()), "by_project": by_project}


@router.post("/api/cf/import-xlsx")
async def cf_import_xlsx(body: CfImportIn, request: Request):
    """Importe un export xlsx (Bricks.co ou La Première Brique) — body base64."""
    u = _need(request)
    import base64 as _b64
    try:
        raw = _b64.b64decode(body.b64 or "")
    except Exception:
        return JSONResponse({"detail": "Fichier illisible (base64 invalide)"}, status_code=400)
    if not raw:
        return JSONResponse({"detail": "Fichier vide"}, status_code=400)
    try:
        platform, ops = crowdfund.parse_xlsx(raw)
    except ValueError as e:
        return JSONResponse({"detail": str(e)}, status_code=400)
    conn = db()
    try:
        summary = crowdfund.import_operations(conn, u["username"], platform, ops)
        crowdfund.sync_indicators_from_ops(conn, u["username"])
        crowdfund.mark_data(conn, u["username"], platform)
        crowdfund.refresh_integration(conn, u["username"])
        conn.commit()
    finally:
        conn.close()
    _audit(u["username"], "Module crowdfunding : import xlsx", platform)
    return {"ok": True, "platform": platform,
            "platform_label": crowdfund.CF_PLATFORMS[platform], **summary}


@router.get("/api/cf/platforms")
async def cf_list_platforms(request: Request, family: int = 0, member: str = ""):
    u = _need(request)
    conn = db()
    try:
        owners = _visible_owners(conn, u, bool(family), member or None)
        wc, args = crowdfund._wc(owners)
        rows = conn.execute(f"SELECT * FROM cf_platforms WHERE {wc} ORDER BY platform", args).fetchall()
    finally:
        conn.close()
    return {"platforms": [dict(r) for r in rows]}


@router.put("/api/cf/platforms")
async def cf_update_platform(body: CfPlatformIn, request: Request):
    u = _need(request)
    if body.platform not in crowdfund.CF_PLATFORMS:
        return JSONResponse({"detail": "Plateforme inconnue"}, status_code=400)
    conn = db()
    try:
        cur = conn.execute(
            "SELECT * FROM cf_platforms WHERE owner=? AND platform=?",
            (u["username"], body.platform)).fetchone()
        vals = {
            "balance": body.balance if body.balance is not None else (cur["balance"] if cur else 0),
            "deposited": body.deposited if body.deposited is not None else (cur["deposited"] if cur else 0),
            # LPB : valeur dans les projets toujours calculée (auto)
            "invested_value": (body.invested_value if body.invested_value is not None
                               else (cur["invested_value"] if cur else 0)) if body.platform == "bricks" else 0,
        }
        conn.execute(
            """INSERT INTO cf_platforms (owner, platform, balance, deposited, invested_value, updated_at)
               VALUES (?,?,?,?,?,?) ON CONFLICT(owner, platform) DO UPDATE SET
               balance=?, deposited=?, invested_value=?, updated_at=?""",
            (u["username"], body.platform, vals["balance"], vals["deposited"],
             vals["invested_value"], crowdfund.now_iso(),
             vals["balance"], vals["deposited"], vals["invested_value"], crowdfund.now_iso()))
        crowdfund.mark_data(conn, u["username"], body.platform)
        crowdfund.refresh_integration(conn, u["username"])
        conn.commit()
    finally:
        conn.close()
    _audit(u["username"], "Module crowdfunding : plateforme modifiée", body.platform)
    return {"ok": True}


@router.delete("/api/cf/platforms/{platform}")
async def cf_delete_platform(platform: str, request: Request):
    u = _need(request)
    if platform not in crowdfund.CF_PLATFORMS:
        return JSONResponse({"detail": "Plateforme inconnue"}, status_code=400)
    conn = db()
    try:
        crowdfund.remove_platform(conn, u["username"], platform)
        conn.commit()
    finally:
        conn.close()
    _audit(u["username"], "Module crowdfunding : plateforme supprimée", platform)
    return {"ok": True}


@router.get("/api/cf/curve")
async def cf_curve(request: Request, family: int = 0, member: str = ""):
    """Encours de la créance (capital encore dû) par plateforme — charts
    Crowdfunding (v2026.09.062), reconstruit des cf_operations datées :
    souscription (montant < 0) → encours + ; opération positive de type
    revenu (règle du module, ne rembourse pas le capital) → sans effet ;
    toute autre opération positive d'un projet (remboursement, revente) →
    encours − (plancher 0). Les ops sans projet ni plateforme suivie sont
    ignorées. Série en EUR, cumul fin de mois."""
    u = _need(request)
    conn = db()
    try:
        owners = _visible_owners(conn, u, bool(family), member or None)
        ow = ",".join("?" * len(owners))
        pfs = conn.execute(
            "SELECT platform, account_id FROM cf_platforms"
            " WHERE owner IN (" + ow + ") AND account_id IS NOT NULL",
            owners).fetchall()
        pf2acc = {r["platform"]: r["account_id"] for r in pfs}
        prows = conn.execute(
            "SELECT id, platform, status, actual_end_date, updated_at"
            " FROM cf_projects WHERE owner IN (" + ow + ")", owners).fetchall()
        pid_pf = {r["id"]: r["platform"] for r in prows}
        # projet perdu : plus rien à recevoir à partir du mois de la perte
        lost = {r["id"]: crowdfund.loss_date(r, date.today()).isoformat()
                for r in prows if r["status"] == "perdu"}
        if not pf2acc:
            return {"labels": [], "series": []}
        names = {}
        for r in conn.execute(
                "SELECT id, name FROM accounts WHERE id IN (%s)"
                % ",".join("?" * len(set(pf2acc.values()))),
                list(set(pf2acc.values()))).fetchall():
            names[r["id"]] = r["name"]
        ops = conn.execute(
            "SELECT platform, op_date, amount, type, project_id FROM cf_operations"
            " WHERE owner IN (" + ow + ") AND project_id IS NOT NULL"
            " AND status IN ('Validée','Réussi') ORDER BY op_date, id",
            owners).fetchall()
        with_ops = {o["project_id"] for o in ops}
        ops = sorted(
            [dict(o) for o in ops]
            + [{"platform": pid_pf[pid], "op_date": d, "project_id": pid, "lost": True}
               for pid, d in lost.items() if pid in with_ops],
            key=lambda o: o["op_date"])
        # encours suivi PAR PROJET (plancher 0 par projet) : la plus-value d'une
        # revente ne doit pas « manger » le capital des autres projets
        proj: dict[int, float] = {}
        per: dict[int, dict] = {}
        for o in ops:
            aid = pf2acc.get(o["platform"])
            if aid is None:
                continue
            pid = o["project_id"]
            delta = (-proj.get(pid, 0.0) if o.get("lost")
                     else crowdfund.encours_delta(o["platform"], o["type"],
                                                  o["amount"] or 0.0))
            if not delta:
                continue
            proj[pid] = max(0.0, proj.get(pid, 0.0) + delta)
            per.setdefault(aid, {})[o["op_date"][:7]] = None
            # total de la plateforme = somme de ses projets à cette date
            per[aid][o["op_date"][:7]] = round(sum(
                v for k, v in proj.items() if pid_pf.get(k) == o["platform"]), 2)
        # grille commune jusqu'au mois courant : un mois sans mouvement de
        # capital garde l'encours du mois précédent (avant 2026.12.020, une
        # plateforme sans opération récente retombait à 0 sur les derniers mois)
        if not per:
            return {"labels": [], "series": []}
        first = min(min(m) for m in per.values())
        last = max(max(max(m) for m in per.values()),
                   date.today().strftime("%Y-%m"))
        labels = []
        y, mo = int(first[:4]), int(first[5:7])
        while f"{y:04d}-{mo:02d}" <= last:
            labels.append(f"{y:04d}-{mo:02d}")
            mo += 1
            if mo > 12:
                mo = 1
                y += 1
        series = []
        for aid, m in per.items():
            vals, cur = [], 0.0
            for ym in labels:
                cur = m.get(ym, cur)
                vals.append(cur)
            series.append({"key": str(aid), "name": names.get(aid, str(aid)),
                           "values": vals})
        return {"labels": labels, "series": series}
    finally:
        conn.close()


@router.get("/api/cf/overview")
async def cf_overview(request: Request, family: int = 0, member: str = ""):
    u = _need(request)
    conn = db()
    try:
        owners = _visible_owners(conn, u, bool(family), member or None)
        return crowdfund.overview_rows(conn, owners)
    finally:
        conn.close()


@router.get("/api/cf/losses")
async def cf_losses(request: Request, family: int = 0, member: str = ""):
    """Perte probable sur les projets en retard (2026.12.047) — estimation en
    lecture seule selon les taux du compte (settings cf_loss_1..4), ceux du
    membre en vue membre. Ne modifie jamais le patrimoine."""
    u = _need(request)
    conn = db()
    try:
        owners = _visible_owners(conn, u, bool(family), member or None)
        st = _get_settings(conn, owners[0] if member else u["username"])
        return cf_loss.estimate(conn, owners, st)
    finally:
        conn.close()


@router.post("/api/cf/refresh")
async def cf_refresh(request: Request):
    """Recadre les comptes-auto du module (après un import xlsx ou une passe
    de l'extension) : valeur actuelle + série fin-de-mois + dépôt initial."""
    u = _need(request)
    conn = db()
    try:
        crowdfund.refresh_integration(conn, u["username"])
        conn.commit()
    finally:
        conn.close()
    return {"ok": True}


@router.get("/api/cf/export")
async def cf_export(request: Request):
    """Sauvegarde JSON du module (projets + opérations + plateformes)."""
    u = _need(request)
    conn = db()
    try:
        return crowdfund.export_payload(conn, u["username"])
    finally:
        conn.close()


@router.post("/api/cf/import")
async def cf_import(request: Request):
    u = _need(request)
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"detail": "JSON invalide"}, status_code=400)
    conn = db()
    try:
        err = crowdfund.do_cf_import(conn, u["username"], body)
        if err:
            return JSONResponse({"detail": err}, status_code=400)
        crowdfund.refresh_integration(conn, u["username"])
        conn.commit()
    finally:
        conn.close()
    _audit(u["username"], "Module crowdfunding : restauration",
           f"{len(body.get('projects') or [])} projets")
    return {"ok": True}


@router.get("/api/cf/sync/report")
async def cf_sync_report(request: Request):
    """Dernier rapport de synchronisation (extension navigateur)."""
    u = _need_main(request)  # cookie OU jeton scope 'crowdfund' (filtre dans _me)
    conn = db_main()
    try:
        row = conn.execute(
            "SELECT data, created_at FROM cf_reports WHERE owner=?", (u["username"],)
        ).fetchone()
    finally:
        conn.close()
    if row is None:
        return {"ok": True, "report": None}
    try:
        data = json.loads(row["data"])
    except Exception:
        data = {}
    data["created_at"] = row["created_at"]
    return {"ok": True, "report": data}


@router.post("/api/cf/sync/ingest")
async def cf_sync_ingest(request: Request):
    """Reçoit les captures de l'extension (Bearer token scope 'crowdfund'),
    enrichit les projets et produit le rapport de conformité site vs exports."""
    u = _need_main(request)
    # jeton API scope 'crowdfund' uniquement (l'ingestion ne passe jamais par un
    # cookie de session — sqlite3.Row n'a pas de .get() → indexation par try)
    try:
        token_scope = u["token_scope"]
    except Exception:
        token_scope = None
    if token_scope != "crowdfund":
        return JSONResponse({"detail": "Jeton à portée 'crowdfund' requis"},
                            status_code=403)
    try:
        data = await request.json()
    except Exception:
        return JSONResponse({"detail": "JSON invalide"}, status_code=400)
    conn = db_main()
    try:
        try:
            res = crowdfund.run_ingest(conn, u["username"], data.get("captures") or [])
        except ValueError as e:
            return JSONResponse({"detail": str(e)}, status_code=400)
        crowdfund.refresh_integration(conn, u["username"])
        conn.commit()
    finally:
        conn.close()
    return {"ok": True, **res}
