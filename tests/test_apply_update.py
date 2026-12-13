import importlib.util
import json
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

# L'applicateur tourne sur l'HÔTE Linux (systemd, runuser, module pwd) : sans objet sous
# Windows (version de bureau, postes de développement).
pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="applicateur Linux uniquement")

SCRIPT = Path(__file__).resolve().parents[1] / "deploy" / "apply-update.py"


def _app(tmp_path, tag=None):
    app = tmp_path / "app"
    (app / "deploy").mkdir(parents=True)
    shutil.copy(SCRIPT, app / "deploy" / "apply-update.py")
    subprocess.run(["git", "init", "-q"], cwd=app, check=True)
    subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q",
                    "--allow-empty", "-m", "init"], cwd=app, check=True)
    if tag:
        subprocess.run(["git", "tag", tag], cwd=app, check=True)
    (app / "data" / "updates").mkdir(parents=True)
    return app


def _run(app, request=None):
    upd = app / "data" / "updates"
    if request is not None:
        (upd / "update-request.json").write_text(json.dumps(request), encoding="utf-8")
    res = subprocess.run([sys.executable, "deploy/apply-update.py", "--dry-run"], cwd=app,
                         capture_output=True, text=True)
    status = json.loads((upd / "update-applier.json").read_text(encoding="utf-8"))
    return res, status, (upd / "update-request.json").exists()


def test_sans_demande_battement_de_coeur(tmp_path):
    res, status, _ = _run(_app(tmp_path))
    assert res.returncode == 0 and status["seen_at"] > 0


def test_version_invalide_refusee_et_retiree(tmp_path):
    res, status, demande = _run(_app(tmp_path), {"version": "v1.2.0; rm -rf /", "by": "x"})
    assert res.returncode == 1 and "refusée" in status["result"] and not demande


def test_tag_inexistant_echoue_proprement(tmp_path):
    res, status, demande = _run(_app(tmp_path), {"version": "2026.10.099", "by": "x"})
    assert res.returncode == 1 and status["result"].startswith("échec") and not demande


def test_dry_run_complet_garde_la_demande(tmp_path):
    res, status, demande = _run(_app(tmp_path, tag="2026.10.002"), {"version": "2026.10.002", "by": "x"})
    assert res.returncode == 0, res.stdout + res.stderr
    assert status["result"] == "dry-run ok" and demande      # rien n'a été appliqué
    journal = (tmp_path / "app" / "data" / "updates" / "update.log").read_text(encoding="utf-8")
    assert "sauvegarde →" in journal
    assert "git checkout --quiet 2026.10.002" in journal
    assert "docker compose -f docker-compose.yml up -d --build" in journal


def _module():
    spec = importlib.util.spec_from_file_location("apply_update", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_read_env_retire_les_guillemets(tmp_path):
    env = tmp_path / ".env"
    env.write_text('A="x y"\nB=\'z\'\nC=w\n# commentaire\n', encoding="utf-8")
    assert _module().read_env(env) == {"A": "x y", "B": "z", "C": "w"}


def test_backup_sqlite_lisible_et_rotation(tmp_path, monkeypatch):
    mod = _module()
    monkeypatch.setattr(mod, "DB", tmp_path / "app.db")
    monkeypatch.setattr(mod, "BACKUPS", tmp_path / "b")
    monkeypatch.setattr(mod, "LOG", tmp_path / "u.log")
    monkeypatch.setattr(mod, "DRY", False)
    db = sqlite3.connect(tmp_path / "app.db")
    db.execute("CREATE TABLE t (v TEXT)")
    db.execute("INSERT INTO t VALUES ('x')")
    db.commit()
    db.close()
    (tmp_path / "b").mkdir()
    for n in range(11):
        (tmp_path / "b" / f"app-20000101-00000{n}-x.db").write_bytes(b"")
    resultat = mod.backup()
    copie = sqlite3.connect(resultat)
    assert copie.execute("SELECT COUNT(*) FROM t").fetchone()[0] == 1
    copie.close()
    assert len(list((tmp_path / "b").glob("app-*.db"))) == 10


def test_espace_insuffisant_refuse_avant_tout_changement(tmp_path):
    app = _app(tmp_path, tag="2026.10.002")
    origin = tmp_path / "origin.git"          # remote local : git fetch sans réseau
    subprocess.run(["git", "clone", "--bare", "-q", str(app), str(origin)], check=True)
    subprocess.run(["git", "remote", "add", "origin", str(origin)], cwd=app, check=True)
    (app / ".env").write_text("PAT_MIN_FREE_GB=999999\n", encoding="utf-8")
    (app / "data" / "updates" / "update-request.json").write_text(
        json.dumps({"version": "2026.10.002", "by": "x"}), encoding="utf-8")
    res = subprocess.run([sys.executable, "deploy/apply-update.py"], cwd=app,
                         capture_output=True, text=True)
    status = json.loads((app / "data" / "updates" / "update-applier.json").read_text(encoding="utf-8"))
    assert res.returncode == 1
    assert status["result"].startswith("échec") and "espace disque insuffisant" in status["result"]
    journal = (app / "data" / "updates" / "update.log").read_text(encoding="utf-8")
    # aucun changement : ni checkout, ni docker (le conseil de la ligne ÉCHEC cite docker,
    # mais aucune commande docker n'est journalisée comme exécutée).
    assert "exécute : git checkout" not in journal
    assert "exécute : docker" not in journal

# ------------------------------------------------- audit 2026-12 : garde-fous et retour arrière

def test_cle_version_ordonne_les_corrections():
    mod = _module()
    assert mod.cle_version("2026.12.002") > mod.cle_version("2026.12.001-c3")
    assert mod.cle_version("2026.12.001-c1") > mod.cle_version("2026.12.001")
    assert mod.cle_version("2027.01.001") > mod.cle_version("2026.12.999")


def _app_avec_origin(tmp_path, tags, version_fichier):
    app = _app(tmp_path)
    (app / "VERSION").write_text(version_fichier + "\n", encoding="utf-8")
    subprocess.run(["git", "add", "VERSION"], cwd=app, check=True)
    subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", "v"], cwd=app, check=True)
    subprocess.run(["git", "branch", "-M", "main"], cwd=app, check=True)
    for t in tags:
        subprocess.run(["git", "tag", t], cwd=app, check=True)
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "clone", "--bare", "-q", str(app), str(origin)], check=True)
    subprocess.run(["git", "remote", "add", "origin", str(origin)], cwd=app, check=True)
    return app, origin


def _run_reel(app, version):
    (app / "data" / "updates" / "update-request.json").write_text(
        json.dumps({"version": version, "by": "x"}), encoding="utf-8")
    res = subprocess.run([sys.executable, "deploy/apply-update.py"], cwd=app, capture_output=True, text=True)
    status = json.loads((app / "data" / "updates" / "update-applier.json").read_text(encoding="utf-8"))
    journal = (app / "data" / "updates" / "update.log").read_text(encoding="utf-8")
    return res, status, journal


def test_retour_a_une_version_plus_ancienne_refuse(tmp_path):
    app, _ = _app_avec_origin(tmp_path, ["2026.12.001"], "2026.12.002")
    res, status, journal = _run_reel(app, "2026.12.001")
    assert res.returncode == 1 and "pas plus récente" in status["result"]
    assert "exécute : git checkout" not in journal and "exécute : docker" not in journal


def test_tag_hors_branche_de_release_refuse(tmp_path):
    app, origin = _app_avec_origin(tmp_path, [], "2026.12.001")
    # tag poussé depuis une branche de travail, jamais fusionnée dans main
    subprocess.run(["git", "checkout", "-q", "-b", "piege"], cwd=app, check=True)
    subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q",
                    "--allow-empty", "-m", "hors main"], cwd=app, check=True)
    subprocess.run(["git", "tag", "2026.12.009"], cwd=app, check=True)
    subprocess.run(["git", "push", "-q", str(origin), "2026.12.009"], cwd=app, check=True)
    subprocess.run(["git", "checkout", "-q", "main"], cwd=app, check=True)
    subprocess.run(["git", "tag", "-d", "2026.12.009"], cwd=app, check=True, capture_output=True)
    (app / ".env").write_text("PAT_MIN_FREE_GB=0\n", encoding="utf-8")
    res, status, journal = _run_reel(app, "2026.12.009")
    assert res.returncode == 1 and "pas publié sur origin/main" in status["result"], status
    assert "exécute : git checkout" not in journal and "exécute : docker" not in journal


def _mod_isole(tmp_path, monkeypatch, servie):
    mod = _module()
    for k, v in {"DB": tmp_path / "app.db", "LOG": tmp_path / "u.log", "ENV": tmp_path / ".env",
                 "DRY": False}.items():
        monkeypatch.setattr(mod, k, v)
    cmds = []
    monkeypatch.setattr(mod, "run", lambda cmd, as_owner=False, capture=False: cmds.append(" ".join(cmd)) or "")
    monkeypatch.setattr(mod, "sonde", lambda: (True, servie))
    monkeypatch.setattr(mod, "wait_version", lambda v: cmds.append("attend " + v))
    return mod, cmds


def test_retour_arriere_ancienne_version_encore_en_service(tmp_path, monkeypatch):
    mod, cmds = _mod_isole(tmp_path, monkeypatch, servie="2026.12.001")
    r = mod.retour_arriere("2026.12.001", str(tmp_path / "dump.db"))
    assert "restée en service" in r
    assert cmds == ["git checkout --quiet 2026.12.001"]          # ni arrêt, ni restauration


def test_retour_arriere_complet_restaure_la_base(tmp_path, monkeypatch):
    mod, cmds = _mod_isole(tmp_path, monkeypatch, servie="2026.12.002")
    dump = tmp_path / "dump.db"
    c = sqlite3.connect(dump); c.execute("CREATE TABLE t(v)"); c.execute("INSERT INTO t VALUES ('avant')"); c.commit(); c.close()
    c = sqlite3.connect(tmp_path / "app.db"); c.execute("CREATE TABLE t(v)"); c.execute("INSERT INTO t VALUES ('migrée')"); c.commit(); c.close()
    r = mod.retour_arriere("2026.12.001", str(dump))
    assert "base restaurée" in r
    assert cmds[0].endswith("stop patrimony")
    assert cmds[1] == "git checkout --quiet 2026.12.001"
    assert cmds[2].endswith("up -d --build") and cmds[3] == "attend 2026.12.001"
    c = sqlite3.connect(tmp_path / "app.db")
    assert c.execute("SELECT v FROM t").fetchall() == [("avant",)]
    c.close()


def test_retour_arriere_en_echec_ne_leve_pas(tmp_path, monkeypatch):
    mod, _ = _mod_isole(tmp_path, monkeypatch, servie="")
    def boom(cmd, as_owner=False, capture=False):
        raise RuntimeError("docker absent")
    monkeypatch.setattr(mod, "run", boom)
    r = mod.retour_arriere("2026.12.001", "/x/dump.db")
    assert "restauration manuelle" in r and "/x/dump.db" in r


def test_menage_ne_vide_plus_tout_le_cache_de_build():
    src = SCRIPT.read_text(encoding="utf-8")
    assert '"prune", "-af"' not in src and "until=168h" in src


def test_compose_plusieurs_fichiers(tmp_path, monkeypatch):
    mod = _module()
    env = tmp_path / ".env"
    env.write_text("PAT_COMPOSE_FILE=docker-compose.lan.yml:docker-compose.lan-https.yml\n", encoding="utf-8")
    monkeypatch.setattr(mod, "ENV", env)
    assert mod.compose("up", "-d") == ["docker", "compose", "-f", "docker-compose.lan.yml",
                                      "-f", "docker-compose.lan-https.yml", "up", "-d"]
    env.write_text("", encoding="utf-8")
    assert mod.compose("ps") == ["docker", "compose", "-f", "docker-compose.yml", "ps"]


class _Res:
    def __init__(self, rc, err=""):
        self.returncode, self.stderr, self.stdout = rc, err, ""


def test_as_owner_cmd_passe_par_runuser_en_root(monkeypatch):
    mod = _module()
    monkeypatch.setattr(mod.os, "geteuid", lambda: 0)
    monkeypatch.setattr(mod.pwd, "getpwuid", lambda uid: type("P", (), {"pw_name": "alice"})())
    assert mod.as_owner_cmd(["git", "status"]) == ["runuser", "-u", "alice", "--", "git", "status"]


def test_publication_erreur_git_distincte_de_tag_non_publie(monkeypatch):
    mod = _module()
    mod.DRY = False
    monkeypatch.setattr(mod.subprocess, "run",
                        lambda *a, **k: _Res(128, "fatal: detected dubious ownership in repository"))
    with pytest.raises(RuntimeError) as e:
        mod.verifier_publication("2026.12.005", {})
    assert "git merge-base en échec (code 128)" in str(e.value)
    assert "pas publié" not in str(e.value)


def test_publication_tag_hors_main_refuse(monkeypatch):
    mod = _module()
    mod.DRY = False
    monkeypatch.setattr(mod.subprocess, "run", lambda *a, **k: _Res(1))
    with pytest.raises(RuntimeError, match="pas publié sur origin/main"):
        mod.verifier_publication("2026.12.005", {})
