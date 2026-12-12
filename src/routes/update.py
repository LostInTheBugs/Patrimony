"""update — routes des mises à jour (P4a). Admin uniquement.

L'application ne s'applique JAMAIS elle-même : POST /api/update/apply dépose
une demande (update-request.json) que l'applicateur de l'hôte exécutera (P4b).
En mode bureau, il n'y a rien à appliquer : notification seule.
"""
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from src.security import _need
from src.services import updates

router = APIRouter()


class UpdateSettingsIn(BaseModel):
    """Corps de PUT /api/update/settings — None = ne pas changer."""
    check_interval_s: int | None = None
    auto_apply: bool | None = None


@router.get("/api/update")
async def get_update(request: Request):
    """État complet : version installée, mode, dernière release, changements,
    demande en attente, résultat de l'applicateur, réglages."""
    u = _need(request)
    if u["role"] != "admin":
        return JSONResponse({"detail": "Administrateur requis"}, status_code=403)
    return updates.state()


@router.post("/api/update/check")
async def check_now(request: Request):
    """« Vérifier maintenant » : interroge les releases GitHub tout de suite."""
    u = _need(request)
    if u["role"] != "admin":
        return JSONResponse({"detail": "Administrateur requis"}, status_code=403)
    return await run_in_threadpool(updates.run_check)


@router.post("/api/update/apply")
async def apply_update(request: Request):
    """Dépose la demande de mise à jour vers la dernière release (l'hôte applique)."""
    u = _need(request)
    if u["role"] != "admin":
        return JSONResponse({"detail": "Administrateur requis"}, status_code=403)
    st = updates.state()
    if st["mode"] != "server":
        return JSONResponse(
            {"detail": "Version de bureau : téléchargez la nouvelle version depuis la page de la release"},
            status_code=400)
    if not st["available"]:
        return JSONResponse({"detail": f"Déjà à jour ({st['current']})"}, status_code=400)
    if st["request"]:
        return JSONResponse({"detail": "Une demande de mise à jour est déjà en attente"},
                            status_code=409)
    updates.write_request(st["latest"]["version"], u["username"])
    return updates.state()


@router.delete("/api/update/request")
async def cancel_update_request(request: Request):
    """Annule une demande de mise à jour en attente."""
    u = _need(request)
    if u["role"] != "admin":
        return JSONResponse({"detail": "Administrateur requis"}, status_code=403)
    updates.cancel_request()
    return updates.state()


@router.put("/api/update/settings")
async def put_update_settings(request: Request, body: UpdateSettingsIn):
    """Règlages : intervalle de vérification et application automatique."""
    u = _need(request)
    if u["role"] != "admin":
        return JSONResponse({"detail": "Administrateur requis"}, status_code=403)
    try:
        updates.write_settings(body.model_dump(exclude_none=True))
    except ValueError as exc:
        return JSONResponse({"detail": str(exc)}, status_code=400)
    return updates.state()
