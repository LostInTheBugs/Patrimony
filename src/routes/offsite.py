"""Paramètres → Données : sauvegarde automatique sur une autre machine (src/offsite.py).

GET    /api/offsite          réglages et état (aucun secret)
PUT    /api/offsite          {host, port, user, path, every, at, on, passphrase?}
POST   /api/offsite/test     empreinte du serveur, puis clé et écriture si approuvée
POST   /api/offsite/trust    {fingerprint} : approuve le serveur
POST   /api/offsite/run      sauvegarde immédiate
POST   /api/offsite/fetch    {passphrase} : rapporte la dernière copie, l'ouvre avec la phrase, la contrôle
DELETE /api/offsite          oublie la destination (les copies envoyées restent)

Administrateur uniquement : la copie contient les données de tous les comptes."""
from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from src import config, localbackup, offsite
from src.security import _audit, _need_main

router = APIRouter()


def _refused(u) -> JSONResponse | None:
    if u["role"] != "admin":
        return JSONResponse({"detail": "Administrateur requis"}, status_code=403)
    if not offsite.available():
        return JSONResponse({"detail": "Sauvegarde distante désactivée sur ce serveur"}, status_code=409)
    return None


async def _json(request: Request) -> dict:
    try:
        body = await request.json()
    except ValueError:
        body = None
    return body if isinstance(body, dict) else {}


async def _call(fn, *args):
    """(résultat, None) ou (None, réponse 400 lisible)."""
    try:
        return await run_in_threadpool(fn, *args), None
    except offsite.OffsiteError as e:
        return None, JSONResponse({"detail": str(e)}, status_code=400)


@router.get("/api/offsite")
async def get_offsite(request: Request):
    u = _need_main(request)
    if u["role"] != "admin":
        return JSONResponse({"detail": "Administrateur requis"}, status_code=403)
    return offsite.status()


@router.put("/api/offsite")
async def put_offsite(request: Request):
    u = _need_main(request)
    if (r := _refused(u)) is not None:
        return r
    err = await run_in_threadpool(offsite.update, await _json(request))
    if err:
        return JSONResponse({"detail": err}, status_code=400)
    _audit(u["username"], "Sauvegarde distante : réglages", offsite.load()["host"])
    return offsite.status()


@router.post("/api/offsite/test")
async def test_offsite(request: Request):
    u = _need_main(request)
    if (r := _refused(u)) is not None:
        return r
    res, err = await _call(offsite.test)
    return err or res


@router.post("/api/offsite/trust")
async def trust_offsite(request: Request):
    u = _need_main(request)
    if (r := _refused(u)) is not None:
        return r
    fp = str((await _json(request)).get("fingerprint") or "")
    _, err = await _call(offsite.trust, fp)
    if err:
        return err
    _audit(u["username"], "Sauvegarde distante : serveur approuvé", offsite.load()["host"])
    return offsite.status()


@router.post("/api/offsite/run")
async def run_offsite(request: Request):
    u = _need_main(request)
    if (r := _refused(u)) is not None:
        return r
    _, err = await _call(offsite.run, str(config.DB_PATH))
    _audit(u["username"], "Sauvegarde distante", "échec" if err else "ok")
    return err or offsite.status()


@router.post("/api/offsite/fetch")
async def fetch_offsite(request: Request):
    u = _need_main(request)
    if (r := _refused(u)) is not None:
        return r
    if request.headers.get("authorization") or not localbackup.available():
        return JSONResponse({"detail": "Administrateur requis"}, status_code=403)
    phrase = str((await _json(request)).get("passphrase") or "")

    def work():
        name, blob = offsite.fetch_latest()
        try:
            return localbackup.inspect(str(config.DB_PATH), localbackup.import_file(name, blob, phrase))
        except localbackup.BackupError as e:
            raise offsite.OffsiteError(str(e)) from e
    res, err = await _call(work)
    _audit(u["username"], "Sauvegarde distante : vérification", "échec" if err else "ok")
    return err or res


@router.delete("/api/offsite")
async def delete_offsite(request: Request):
    u = _need_main(request)
    if (r := _refused(u)) is not None:
        return r
    offsite.forget()
    _audit(u["username"], "Sauvegarde distante : supprimée")
    return offsite.status()
