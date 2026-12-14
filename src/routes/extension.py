"""Extension navigateur « Patrimony Capture » : téléchargement depuis les Paramètres.

Le zip est construit à la volée à partir du dossier extension/ livré avec
l'application, donc il correspond toujours à la version installée du serveur.
Session requise ; les jetons à portée capture/crowdfund n'y ont pas accès
(portées restreintes dans security._me)."""
import io
import json
import zipfile

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

from src import config
from src.security import _need_main

router = APIRouter()

ZIP_ROOT = "patrimony-capture"


def _manifest_version() -> str | None:
    try:
        m = json.loads((config.EXTENSION_DIR / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    v = m.get("version")
    return v if isinstance(v, str) else None


def build_zip() -> bytes:
    """Zip du dossier extension/ (fichiers réguliers seulement, liens ignorés)."""
    base = config.EXTENSION_DIR
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(base.rglob("*")):
            if f.is_symlink() or not f.is_file() or "__pycache__" in f.parts:
                continue
            z.write(f, f"{ZIP_ROOT}/{f.relative_to(base).as_posix()}")
    return buf.getvalue()


@router.get("/api/extension")
async def extension_info(request: Request):
    """Version de l'extension livrée avec ce serveur (null si absente)."""
    _need_main(request)
    v = _manifest_version()
    return {"available": v is not None, "version": v}


@router.get("/api/extension/download")
async def extension_download(request: Request):
    """Zip de l'extension, à décompresser puis charger dans chrome://extensions."""
    _need_main(request)
    v = _manifest_version()
    if v is None:
        return JSONResponse({"detail": "Extension non incluse dans cette installation"}, status_code=404)
    return Response(
        build_zip(),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{ZIP_ROOT}-{v}.zip"',
                 "Cache-Control": "no-store"},
    )
