"""backup — export/import des données (JSON en clair, JSON chiffré, export CSV). Extrait de src/app.py (étape 7, refactor P3d). Code déplacé à l'identique (decorators @app -> @router) ; aucun helper local."""
import json
from datetime import date
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

from src import transfer
from src.backup_crypto import decrypt_bytes, encrypt_bytes
from src.config import MIN_PASSWORD_LEN, VERSION
from src.db import db
from src.models import EncIn
from src.security import _audit, _need

router = APIRouter()


@router.get("/api/export")
async def export(request: Request):
    u = _need(request)
    conn = db()
    try:
        data = transfer.export_data(conn, u["username"], VERSION)
    finally:
        conn.close()
    _audit(u["username"], "Export JSON", f"{len(data['accounts'])} actifs")
    return JSONResponse(data)


@router.post("/api/export/encrypted")
async def export_encrypted(body: EncIn, request: Request):
    """Export chiffré (AES-256-GCM + PBKDF2) : le seul artefact à conserver
    hors de l'instance. Le mot de passe n'est jamais stocké."""
    u = _need(request)
    if len(body.password or "") < MIN_PASSWORD_LEN:
        return JSONResponse(
            {"detail": f"Mot de passe trop court (min. {MIN_PASSWORD_LEN} caractères)"}, status_code=400
        )
    conn = db()
    try:
        data = transfer.export_data(conn, u["username"], VERSION)
    finally:
        conn.close()
    try:
        enc = encrypt_bytes(json.dumps(data, ensure_ascii=False).encode("utf-8"), body.password)
    except Exception:
        return JSONResponse({"detail": "Chiffrement impossible"}, status_code=500)
    _audit(u["username"], "Export chiffré", f"{len(data['accounts'])} actifs")
    return {"payload": enc}


@router.post("/api/import/encrypted")
async def import_encrypted(body: EncIn, request: Request):
    """Restauration d'une sauvegarde chiffrée — remplace les données du
    propriétaire. Vérification authentifiée : mauvais mot de passe ou fichier
    altéré → 400, aucune donnée touchée."""
    u = _need(request)
    if not body.payload:
        return JSONResponse({"detail": "Fichier manquant"}, status_code=400)
    try:
        plain = decrypt_bytes(body.payload, body.password)
        data = json.loads(plain)
    except ValueError as e:
        return JSONResponse({"detail": str(e)}, status_code=400)
    except Exception:
        return JSONResponse({"detail": "Fichier illisible"}, status_code=400)
    conn = db()
    try:
        err = transfer.do_import(conn, u["username"], data)
    finally:
        conn.close()
    if err:
        return JSONResponse({"detail": err}, status_code=400)
    _audit(u["username"], "Restauration chiffrée", f"{len(data['accounts'])} actifs")
    return {"ok": True}


@router.post("/api/import")
async def import_data(request: Request):
    u = _need(request)
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"detail": "JSON invalide"}, status_code=400)
    conn = db()
    try:
        err = transfer.do_import(conn, u["username"], body)
    finally:
        conn.close()
    if err:
        return JSONResponse({"detail": err}, status_code=400)
    _audit(u["username"], "Import JSON", f"{len(body['accounts'])} actifs")
    return {"ok": True}


@router.get("/api/export/csv/{kind}")
async def export_csv(kind: str, request: Request):
    """Export CSV UTF-8 (BOM pour Excel) de ses propres données, par type.
    Le contenu localisé est produit par src/transfer.py."""
    u = _need(request)
    spec = transfer.CSV_KINDS.get(kind)
    if spec is None:
        return JSONResponse({"detail": "Type inconnu (accounts|transactions|valuations|rules)"}, status_code=404)
    fname, sql = spec
    conn = db()
    try:
        rows = conn.execute(sql, (u["username"],)).fetchall()
    finally:
        conn.close()
    body = transfer.csv_content(rows, request.headers.get("accept-language", ""))
    _audit(u["username"], f"Export CSV ({fname})", f"{len(rows)} lignes")
    return Response(
        body,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f"attachment; filename=patrimony-{kind}-{date.today().isoformat()}.csv"
        },
    )
