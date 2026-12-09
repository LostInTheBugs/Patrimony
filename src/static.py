"""static — NoCacheStatic (montage des fichiers publics). Extrait de src/app.py (étape 1, refactor P3b). Code déplacé à l'identique."""
from fastapi.staticfiles import StaticFiles


class NoCacheStatic(StaticFiles):
    """Static files with mandatory revalidation (v2026.09.068).

    Sans Cache-Control, les navigateurs appliquent une fraîcheur heuristique
    et peuvent servir un vieil index.html pendant des jours après un
    déploiement (vécu : refonte mobile invisible sur téléphone). « no-cache »
    force la revalidation (304 si inchangé, 200 sinon) — la SPA single-file
    est ainsi toujours à jour.
    """

    async def get_response(self, path, scope):
        resp = await super().get_response(path, scope)
        if resp.status_code == 200:
            resp.headers["Cache-Control"] = "no-cache"
        return resp

