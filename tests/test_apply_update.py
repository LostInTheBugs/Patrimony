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