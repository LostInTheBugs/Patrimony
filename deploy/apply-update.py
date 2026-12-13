#!/usr/bin/env python3
"""Patrimony — applicateur des mises à jour demandées, côté hôte.

Lancé par patrimony-update.timer (toutes les minutes). L'application elle-même
se contente de déposer une demande dans data/updates/update-request.json
({"version": "AAAA.MM.NNN[-cX]", "at": ..., "by": ...}) ; cet applicateur
l'applique sur l'hôte, dans cet ordre :

  1. valide la version demandée (format de tag) ;
  2. récupère les tags et vérifie que le tag existe ;
  3. refuse un retour à une version plus ancienne (sauf PAT_ALLOW_DOWNGRADE=1) ;
  4. vérifie l'espace disque libre ;
  5. vérifie que le tag est publié sur la branche de release (origin/main,
     ou PAT_RELEASE_BRANCH) et, si PAT_REQUIRE_SIGNED_TAG=1, sa signature ;
  6. sauvegarde la base SQLite (sauvegarde à chaud, puis rotation) ;
  7. se positionne sur le tag puis reconstruit et relance via docker compose ;
  8. attend que l'API réponde avec la nouvelle version ;
  9. ménage les images fantômes et le cache de build inutilisé (best effort).

En cas d'échec après le redémarrage, retour arrière automatique (désactivable
par PAT_AUTO_ROLLBACK=0) : si l'ancienne version répond encore, le dépôt est
simplement remis sur son tag ; sinon le conteneur est arrêté, la base restaurée
depuis la sauvegarde de l'étape 6, le dépôt remis sur l'ancien tag, puis
l'ancienne version reconstruite et attendue.

Usage : sudo python3 deploy/apply-update.py [--dry-run]
"""
import json
import os
import pwd
import re
import shutil
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent
UPD = APP_DIR / "data" / "updates"
BACKUPS = APP_DIR / "data" / "backups"
DB = APP_DIR / "data" / "app.db"
ENV = APP_DIR / ".env"
REQ = UPD / "update-request.json"
STATUS = UPD / "update-applier.json"
LOG = UPD / "update.log"

VERSION_RE = re.compile(r"^\d{4}\.\d{2}\.\d{3}(-c\d+)?$")
KEEP_BACKUPS = 10
HEALTH_TIMEOUT_S = int(os.environ.get("PAT_HEALTH_TIMEOUT_S") or 180)
MIN_FREE_GB = 1.5
DRY = "--dry-run" in sys.argv


def log(message: str) -> None:
    line = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {message}"
    with LOG.open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")
    print(line, flush=True)


def status(**updates) -> None:
    try:
        data = json.loads(STATUS.read_text(encoding="utf-8"))
        data = data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        data = {}
    data["seen_at"] = time.time()
    data.update(updates)
    tmp = STATUS.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    tmp.replace(STATUS)


def as_owner_cmd(cmd: list[str]) -> list[str]:
    """Préfixe `cmd` par runuser vers le propriétaire du dépôt quand on tourne en
    root et que le dépôt appartient à un autre compte (sinon git refuse : « dubious
    ownership », hors sudo). Sinon, `cmd` est renvoyée telle quelle."""
    if os.geteuid() == 0:
        owner = pwd.getpwuid(APP_DIR.stat().st_uid).pw_name
        if owner != "root":
            return ["runuser", "-u", owner, "--"] + cmd
    return cmd


def run(cmd: list[str], as_owner: bool = False, capture: bool = False) -> str:
    """Exécute une commande dans APP_DIR. `as_owner` : en tant que propriétaire du dépôt
    (évite l'erreur git « dubious ownership » et des fichiers .git appartenant à root)."""
    if as_owner:
        cmd = as_owner_cmd(cmd)
    log("exécute : " + " ".join(cmd))
    if DRY and not capture:
        return ""
    res = subprocess.run(cmd, cwd=APP_DIR, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"{' '.join(cmd)} — code {res.returncode} : {(res.stderr or res.stdout).strip()[-400:]}")
    return res.stdout


def read_env(path: Path) -> dict:
    """Lecture simple d'un .env (CLE=valeur ; commentaires et lignes vides ignorés)."""
    out = {}
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return out
    for line in lines:
        if "=" in line and not line.lstrip().startswith("#"):
            k, _, v = line.partition("=")
            v = v.strip()
            # Comme docker compose : KEY="valeur" ou KEY='valeur' → valeur (guillemets appariés).
            if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
                v = v[1:-1]
            out[k.strip()] = v
    return out


def espace_libre_gb() -> float:
    return shutil.disk_usage(APP_DIR).free / 1024 ** 3


def version_installee() -> str:
    """Version du code actuellement en place (fichier VERSION du dépôt)."""
    try:
        return (APP_DIR / "VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def compose(*args) -> list[str]:
    """Commande docker compose, avec le(s) fichier(s) de compose indiqué(s) dans le .env
    (PAT_COMPOSE_FILE, séparés par « : » comme COMPOSE_FILE, ex. surcouche HTTPS)."""
    fichiers = [f for f in (read_env(ENV).get("PAT_COMPOSE_FILE") or "docker-compose.yml").split(":") if f]
    cmd = ["docker", "compose"]
    for f in fichiers:
        cmd += ["-f", f]
    return cmd + list(args)


def verifier_espace(env: dict) -> None:
    """Refuse la mise à jour si le disque est trop plein (avant sauvegarde et checkout)."""
    try:
        minimum = float(env.get("PAT_MIN_FREE_GB") or MIN_FREE_GB)
    except ValueError:
        minimum = MIN_FREE_GB
    libre = espace_libre_gb()
    log(f"espace disque libre : {libre:.1f} Go (minimum {minimum:g} Go)")
    if libre < minimum:
        raise RuntimeError(f"espace disque insuffisant : {libre:.1f} Go libres, {minimum:g} Go nécessaires — "
                           "libérez de la place (docker builder prune -af ; docker image prune -f)")


def backup() -> str:
    """Sauvegarde la base SQLite : sauvegarde à chaud (src.backup(dst)), jamais de cp —
    une copie de fichier pendant une écriture peut être corrompue. Puis rotation."""
    BACKUPS.mkdir(parents=True, exist_ok=True)
    cible = BACKUPS / f"app-{time.strftime('%Y%m%d-%H%M%S')}-{version_installee() or 'inconnue'}.db"
    if DRY:
        log(f"sauvegarde → {cible}")
        return str(cible)
    if not DB.exists():
        raise RuntimeError(f"base absente : {DB}")
    src = sqlite3.connect(DB)
    try:
        dst = sqlite3.connect(cible)
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()
    log(f"sauvegarde → {cible}")
    for old in sorted(BACKUPS.glob("app-*.db"))[:-KEEP_BACKUPS]:
        old.unlink()
    return str(cible)


_PROBE = ("import json,os,urllib.request;"
          "print(json.load(urllib.request.urlopen('http://127.0.0.1:%s/api/version' % os.environ.get('PORT','8020')))['version'])")


def sonde() -> tuple[bool, str]:
    """Une interrogation de l'API du conteneur : (réponse valide, version ou erreur)."""
    res = subprocess.run(compose("exec", "-T", "patrimony", "python", "-c", _PROBE),
                         cwd=APP_DIR, capture_output=True, text=True)
    return res.returncode == 0, (res.stdout or res.stderr).strip()[-200:]


def wait_version(version: str) -> None:
    """Attend que l'API du conteneur réponde avec la version demandée."""
    if DRY:
        return
    deadline = time.time() + HEALTH_TIMEOUT_S
    last = ""
    while time.time() < deadline:
        ok, last = sonde()
        if ok and last == version:
            return
        time.sleep(5)
    raise RuntimeError(f"l'API ne répond pas en {version} après {HEALTH_TIMEOUT_S} s (dernière réponse : {last!r})")


def cle_version(v: str) -> tuple:
    """« 2026.12.002-c1 » → (2026, 12, 2, 1) : ordre des versions du projet."""
    base, _, corr = v.partition("-c")
    a, m, n = (int(x) for x in base.split("."))
    return a, m, n, int(corr or 0)


def verifier_publication(version: str, env: dict) -> None:
    """Le tag doit être publié sur la branche de release : un tag poussé ailleurs
    (branche de travail, fork) n'est jamais appliqué. Signature en option."""
    branche = env.get("PAT_RELEASE_BRANCH") or "main"
    if DRY:
        log(f"(dry-run) contrôle : {version} contenu dans origin/{branche}")
    else:
        res = subprocess.run(as_owner_cmd(["git", "merge-base", "--is-ancestor", f"refs/tags/{version}",
                                           f"refs/remotes/origin/{branche}"]),
                             cwd=APP_DIR, capture_output=True, text=True)
        if res.returncode == 1:
            raise RuntimeError(f"le tag {version} n'est pas publié sur origin/{branche} — mise à jour refusée")
        if res.returncode != 0:
            raise RuntimeError(f"git merge-base en échec (code {res.returncode}) : "
                               f"{(res.stderr or res.stdout).strip()[-300:]}")
    if env.get("PAT_REQUIRE_SIGNED_TAG") == "1":
        run(["git", "verify-tag", version], as_owner=True, capture=True)
        log(f"signature du tag {version} vérifiée")


def restaurer_base(dump: str) -> None:
    """Restaure la sauvegarde (API de sauvegarde SQLite, compatible WAL), conteneur arrêté."""
    src = sqlite3.connect(dump)
    try:
        dst = sqlite3.connect(DB)
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()
    log(f"base restaurée depuis {dump}")


def retour_arriere(avant: str, dump: str) -> str:
    """Revient sur `avant` après un échec survenu une fois le redémarrage lancé.
    Renvoie un résumé pour le statut ; ne lève jamais."""
    try:
        ok, servie = sonde()
        if ok and servie == avant:
            # La reconstruction a échoué avant de remplacer le conteneur : l'ancienne
            # version tourne toujours sur la base en service. On ne touche pas aux données.
            run(["git", "checkout", "--quiet", avant], as_owner=True)
            log(f"retour arrière : {avant} toujours en service, dépôt remis sur {avant}")
            return f"retour à {avant} ok (ancienne version restée en service)"
        run(compose("stop", "patrimony"))
        if dump:
            restaurer_base(dump)
        run(["git", "checkout", "--quiet", avant], as_owner=True)
        run(compose("up", "-d", "--build"))
        wait_version(avant)
        log(f"retour arrière : {avant} relancée")
        return f"retour à {avant} ok (base restaurée)"
    except Exception as exc:  # noqa: BLE001
        log(f"RETOUR ARRIÈRE EN ÉCHEC : {exc} — restauration manuelle nécessaire (sauvegarde : {dump})")
        return f"retour arrière en échec, restauration manuelle (sauvegarde : {dump})"


def menage_docker() -> None:
    """Après un succès : ne pas laisser grossir le disque à chaque version (best effort).
    Cache de build : seulement ce qui n'a pas servi depuis 7 jours (pas -a sur tout
    l'hôte, qui viderait aussi le cache des autres projets)."""
    for cmd in (["docker", "builder", "prune", "-f", "--filter", "until=168h"], ["docker", "image", "prune", "-f"]):
        try:
            run(cmd)
        except Exception as exc:  # noqa: BLE001 — le ménage n'invalide jamais la mise à jour
            log(f"ménage non bloquant en échec : {exc}")


def main() -> int:
    UPD.mkdir(parents=True, exist_ok=True)
    try:
        brut = REQ.read_text(encoding="utf-8")
    except OSError:
        status()
        return 0
    try:
        data = json.loads(brut)
        if not isinstance(data, dict):
            data = {}
    except ValueError:
        data = {}
    version = data.get("version")
    if not isinstance(version, str) or not VERSION_RE.match(version):
        log(f"demande illisible ou version refusée : {brut[:200]!r}")
        REQ.unlink(missing_ok=True)
        status(result="demande illisible ou version refusée", running="", at=time.time())
        return 1
    log(f"demande de mise à jour vers {version} (by={data.get('by')})")
    status(result="en cours", running=version, running_at=time.time())
    avant = version_installee()
    depot_change = False
    redemarre = False
    dump = ""
    try:
        run(["git", "fetch", "--tags", "--quiet", "origin"], as_owner=True)
        run(["git", "rev-parse", "--verify", f"refs/tags/{version}"], as_owner=True, capture=True)
        env = read_env(ENV)
        if avant and VERSION_RE.match(avant) and cle_version(version) <= cle_version(avant) \
                and env.get("PAT_ALLOW_DOWNGRADE") != "1":
            raise RuntimeError(f"{version} n'est pas plus récente que {avant} (PAT_ALLOW_DOWNGRADE=1 pour forcer)")
        verifier_espace(env)
        verifier_publication(version, env)
        dump = backup()
        run(["git", "checkout", "--quiet", version], as_owner=True)
        depot_change = True
        redemarre = True
        run(compose("up", "-d", "--build"))
        wait_version(version)
    except Exception as exc:  # noqa: BLE001 — on note l'échec ; la demande est retirée pour ne pas boucler
        log(f"ÉCHEC : {exc}")
        suite = ""
        if redemarre and avant and VERSION_RE.match(avant) and not DRY \
                and read_env(ENV).get("PAT_AUTO_ROLLBACK", "1") != "0":
            suite = " — " + retour_arriere(avant, dump)
        if depot_change and not redemarre and avant and VERSION_RE.match(avant) and not DRY:
            # Rien n'a été redémarré : le dépôt revient sur la version en service (sinon la mise à jour
            # suivante prendrait la version demandée pour la version « d'avant »).
            try:
                run(["git", "checkout", "--quiet", avant], as_owner=True)
                log(f"dépôt remis sur {avant}")
            except Exception as exc2:  # noqa: BLE001
                log(f"dépôt NON remis sur {avant} : {exc2}")
        REQ.unlink(missing_ok=True)
        status(result=(f"échec : {exc}"[:240] + suite)[:400], running="", backup=dump, at=time.time())
        return 1
    menage_docker()
    log(f"mise à jour {version} appliquée")
    if DRY:
        status(result="dry-run ok", running="")      # on garde la demande : rien n'a été appliqué
    else:
        REQ.unlink(missing_ok=True)
        status(applied=version, at=time.time(), result="ok", running="", backup=dump)
    return 0


if __name__ == "__main__":
    sys.exit(main())