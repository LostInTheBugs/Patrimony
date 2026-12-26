"""Paramètres → Données : sauvegardes automatiques gardées sur ce serveur (src/localbackup.py).

GET  /api/backups              réglages, état et liste des copies
PUT  /api/backups              {on, at}
POST /api/backups/run          sauvegarde immédiate
POST /api/backups/check        {name} : restauration d'essai, contenu comparé à la base actuelle
POST /api/backups/import       {filename, data (base64), passphrase?} : ajoute un fichier contrôlé
POST /api/backups/restore      {name} : remplace toute la base, chacun se reconnecte
GET  /api/backups/file/{name}  télécharge une copie

Administrateur connecté par navigateur uniquement (jetons d'API refusés) : une
copie contient les données de tous les comptes."""
import base64

from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse

from src import config, localbackup
from src.security import _audit, _need_main

router = APIRouter()
MAX_IMPORT = 400 * 1024 ** 2


def _refused(request: Request, u) -> JSONResponse | None:
    if u["role"] != "admin" or request.headers.get("authorization"):
        return JSONResponse({"detail": "Administrateur requis"}, status_code=403)
    if request.method != "GET" and not localbackup.available():
        return JSONResponse({"detail": "Sauvegarde automatique désactivée sur ce serveur"}, status_code=409)
    return None


async def _json(request: Request) -> dict:
    try:
        body = await request.json()
    except ValueError:
        body = None
    return body if isinstance(body, dict) else {}


@router.get("/api/backups")
async def get_backups(request: Request):
    u = _need_main(request)
    return _refused(request, u) or await run_in_threadpool(localbackup.status)


@router.put("/api/backups")
async def put_backups(request: Request):
    u = _need_main(request)
    if (r := _refused(request, u)) is not None:
        return r
    if err := localbackup.update(await _json(request)):
        return JSONResponse({"detail": err}, status_code=400)
    _audit(u["username"], "Sauvegarde automatique : réglages")
    return localbackup.status()


@router.post("/api/backups/run")
async def run_backup(request: Request):
    u = _need_main(request)
    if (r := _refused(request, u)) is not None:
        return r
    try:
        name = await run_in_threadpool(localbackup.run, str(config.DB_PATH))
    except localbackup.BackupError as e:
        return JSONResponse({"detail": str(e)}, status_code=400)
    _audit(u["username"], "Sauvegarde de la base", name)
    return localbackup.status()


def _check(name: str) -> dict:
    return localbackup.inspect(str(config.DB_PATH), name)


@router.post("/api/backups/check")
async def check_backup(request: Request):
    u = _need_main(request)
    if (r := _refused(request, u)) is not None:
        return r
    try:
        return await run_in_threadpool(_check, str((await _json(request)).get("name") or ""))
    except localbackup.BackupError as e:
        return JSONResponse({"detail": str(e)}, status_code=400)


@router.post("/api/backups/import")
async def import_backup(request: Request):
    u = _need_main(request)
    if (r := _refused(request, u)) is not None:
        return r
    if int(request.headers.get("content-length") or 0) > MAX_IMPORT:
        return JSONResponse({"detail": "Fichier trop volumineux"}, status_code=413)
    body = await _json(request)

    def work():
        try:
            data = base64.b64decode(str(body.get("data") or ""), validate=True)
        except ValueError as e:
            raise localbackup.BackupError("Fichier illisible") from e
        if not data:
            raise localbackup.BackupError("Fichier manquant")
        name = localbackup.import_file(str(body.get("filename") or ""), data, str(body.get("passphrase") or ""))
        return name, _check(name)
    try:
        name, res = await run_in_threadpool(work)
    except localbackup.BackupError as e:
        return JSONResponse({"detail": str(e)}, status_code=400)
    _audit(u["username"], "Ajout d'une sauvegarde", name)
    return res


@router.post("/api/backups/restore")
async def restore_backup(request: Request):
    u = _need_main(request)
    if (r := _refused(request, u)) is not None:
        return r
    name = str((await _json(request)).get("name") or "")
    try:
        kept = await run_in_threadpool(localbackup.restore, str(config.DB_PATH), name)
    except localbackup.BackupError as e:
        return JSONResponse({"detail": str(e)}, status_code=400)
    _audit(u["username"], "Restauration de la base", name)   # écrit dans la base restaurée
    return {"ok": True, "kept": kept}


@router.get("/api/backups/file/{name}")
async def download_backup(name: str, request: Request):
    u = _need_main(request)
    if (r := _refused(request, u)) is not None:
        return r
    if not localbackup.available():
        return JSONResponse({"detail": "Sauvegarde automatique désactivée sur ce serveur"}, status_code=409)
    try:
        path = localbackup._path(name)
    except localbackup.BackupError as e:
        return JSONResponse({"detail": str(e)}, status_code=404)
    _audit(u["username"], "Téléchargement d'une sauvegarde", name)
    return FileResponse(path, filename=name, media_type="application/octet-stream")
