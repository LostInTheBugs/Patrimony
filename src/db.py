"""db — extrait de src/app.py (étape 0, refactor P3b). Code déplacé à l'identique."""
from src import config
from src.config import SEED_DEMO
from contextvars import ContextVar
from src import crowdfund
from src import crypto
from datetime import date, datetime, timedelta, timezone
from src import estate
from src import loans
import os
import random
from src.schema import schema_data
import secrets
import sqlite3
import sys


_CTX: ContextVar = ContextVar("pat_vault_ctx", default=None)
def db() -> sqlite3.Connection:
    """Connexion ROUTÉE : si la requête HTTP en cours concerne un compte
    protégé dont le coffre est ouvert, renvoie la base mémoire du coffre ;
    sinon la base principale."""
    ctx = _CTX.get()
    v = ctx.get("vault") if ctx else None
    if v is not None:
        return v["conn"]
    conn = sqlite3.connect(config.DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def db_main() -> sqlite3.Connection:
    """Connexion à la base principale (auth, admin, coffres) — jamais routée."""
    conn = sqlite3.connect(config.DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _admin_username() -> str:
    return os.environ.get("ADMIN_USER", "admin").strip() or "admin"




def init_db() -> None:
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = db_main()
    # v2026.09.041 — WAL (write-ahead logging), persistant dans le fichier :
    # robustesse crash (pas de .db tronqué) + lectures non bloquées pendant
    # une écriture ; busy_timeout : contention = attente au lieu d'erreur.
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    migrate(conn)
    conn.close()
    if SEED_DEMO:
        _seed_demo()


def migrate(conn: sqlite3.Connection) -> None:
    """Schéma et migrations idempotentes sur `conn` : la base en service au
    démarrage, ou une copie d'essai pour contrôler une sauvegarde."""
    from src.security import _hash  # import différé : évite le cycle db↔security
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS users (
            username TEXT PRIMARY KEY,
            password TEXT NOT NULL,
            display_name TEXT DEFAULT '',
            role TEXT DEFAULT 'member',
            mode TEXT DEFAULT 'standard',
            must_change INTEGER DEFAULT 0,
            created_at TEXT DEFAULT (datetime('now'))
        );
        CREATE TABLE IF NOT EXISTS sessions (
            token TEXT PRIMARY KEY,
            username TEXT NOT NULL,
            expires_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS api_tokens (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL,
            name TEXT NOT NULL,
            token_hash TEXT NOT NULL,
            scope TEXT DEFAULT 'full',
            created_at TEXT DEFAULT (datetime('now')),
            expires_at TEXT,
            last_used_at TEXT
        );
        CREATE TABLE IF NOT EXISTS audit_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts TEXT NOT NULL DEFAULT (datetime('now')),
            username TEXT NOT NULL,
            action TEXT NOT NULL,
            detail TEXT DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS idx_audit_ts ON audit_log(ts);
        CREATE TABLE IF NOT EXISTS vaults (
            username TEXT PRIMARY KEY REFERENCES users(username) ON DELETE CASCADE,
            salt TEXT NOT NULL,
            wrapped TEXT NOT NULL,
            blob TEXT DEFAULT '',
            canary TEXT DEFAULT '',
            r_salt TEXT DEFAULT '',
            r_auth_salt TEXT DEFAULT '',
            r_wrapped TEXT DEFAULT '',
            r_auth TEXT DEFAULT '',
            updated_at TEXT DEFAULT (datetime('now'))
        );
        """
    )
    schema_data(conn)
    # migrations idempotentes (bases antérieures à v2026.09.010)
    for col, ddl in (
        ("display_name", "ALTER TABLE users ADD COLUMN display_name TEXT DEFAULT ''"),
        ("role", "ALTER TABLE users ADD COLUMN role TEXT DEFAULT 'member'"),
        ("mode", "ALTER TABLE users ADD COLUMN mode TEXT DEFAULT 'standard'"),
        ("must_change", "ALTER TABLE users ADD COLUMN must_change INTEGER DEFAULT 0"),
        ("created_at", "ALTER TABLE users ADD COLUMN created_at TEXT DEFAULT ''"),
    ):
        try:
            conn.execute(ddl)
        except sqlite3.OperationalError:
            pass  # colonne déjà présente
    try:
        conn.execute("ALTER TABLE vaults ADD COLUMN canary TEXT DEFAULT ''")
    except sqlite3.OperationalError:
        pass  # colonne déjà présente (v2026.09.011)
    for col, ddl in (
        ("r_salt", "ALTER TABLE vaults ADD COLUMN r_salt TEXT DEFAULT ''"),
        ("r_auth_salt", "ALTER TABLE vaults ADD COLUMN r_auth_salt TEXT DEFAULT ''"),
        ("r_wrapped", "ALTER TABLE vaults ADD COLUMN r_wrapped TEXT DEFAULT ''"),
        ("r_auth", "ALTER TABLE vaults ADD COLUMN r_auth TEXT DEFAULT ''"),
    ):
        try:
            conn.execute(ddl)
        except sqlite3.OperationalError:
            pass  # colonne déjà présente (v2026.09.030 — clé de récupération)
    try:
        conn.execute("ALTER TABLE api_tokens ADD COLUMN scope TEXT DEFAULT 'full'")
    except sqlite3.OperationalError:
        pass  # colonne déjà présente (v2026.09.024)
    admin = _admin_username()
    # migration mono-utilisateur → famille : l'utilisateur existant devient l'admin
    conn.execute(
        "UPDATE users SET role='admin', mode='standard', display_name=COALESCE(NULLIF(display_name,''), username)"
        " WHERE username=? AND role='member'",
        (admin,),
    )
    n = conn.execute("SELECT COUNT(*) c FROM users WHERE role='admin'").fetchone()["c"]
    if n == 0:
        # aucun admin : promouvoir le 1er utilisateur existant, sinon en créer un
        first = conn.execute("SELECT username FROM users ORDER BY created_at LIMIT 1").fetchone()
        if first:
            conn.execute(
                "UPDATE users SET role='admin', mode='standard', display_name=username WHERE username=?",
                (first["username"],),
            )
        else:
            pwd = os.environ.get("ADMIN_PASSWORD")
            if pwd == "change-me":
                print(
                    "ERROR: ADMIN_PASSWORD must be set to a value other than 'change-me' "
                    "before first use (ADMIN_PASSWORD=<your-password>). Refusing to start.",
                    file=sys.stderr,
                )
                sys.exit(1)
            if pwd is None:
                # Desktop mode : génération d'un mot de passe aléatoire affiché à l'utilisateur.
                # Sauvegardé dans data/admin_password.txt pour les lancements suivants.
                pwd = secrets.token_urlsafe(18)
                pw_path = config.DATA_DIR / "admin_password.txt"
                if not pw_path.exists():
                    pw_path.write_text(pwd, encoding="utf-8")
                    print(
                        f"\nPatrimony — admin password (first launch):\n  {pwd}\n"
                        "Save this or change it in Settings. It will not be asked again.\n",
                        flush=True,
                    )
                else:
                    pwd = pw_path.read_text(encoding="utf-8").strip()
            conn.execute(
                "INSERT INTO users (username, password, display_name, role, mode) VALUES (?,?,?, 'admin', 'standard')",
                (admin, _hash(pwd), admin),
            )
    # backfill owner des comptes orphelins (mono-utilisateur d'origine)
    conn.execute("UPDATE accounts SET owner=? WHERE owner=''", (admin,))
    # backfill created_at des users migrés
    conn.execute("UPDATE users SET created_at=datetime('now') WHERE created_at=''")
    # v2026.09.010 : un compte protégé sans coffre doit changer son mot de passe
    # initial (choisi par l'admin) avant toute utilisation — l'admin ne doit
    # jamais pouvoir déchiffrer le coffre.
    conn.execute(
        "UPDATE users SET must_change=1 WHERE mode='protected' AND must_change=0"
        " AND NOT EXISTS (SELECT 1 FROM vaults v WHERE v.username=users.username)"
    )
    # purge des données claires orphelines (comptes protégés déjà dotés d'un
    # coffre — reliquat d'une migration interrompue entre la copie et l'effacement)
    conn.execute(
        "DELETE FROM cf_operations WHERE owner IN"
        " (SELECT v.username FROM vaults v JOIN users u ON u.username=v.username WHERE u.mode='protected')"
    )
    conn.execute(
        "DELETE FROM cf_projects WHERE owner IN"
        " (SELECT v.username FROM vaults v JOIN users u ON u.username=v.username WHERE u.mode='protected')"
    )
    conn.execute(
        "DELETE FROM cf_platforms WHERE owner IN"
        " (SELECT v.username FROM vaults v JOIN users u ON u.username=v.username WHERE u.mode='protected')"
    )
    # module Crypto (v2026.09.050) : même purge pour les clairs orphelins
    conn.execute(
        "DELETE FROM cw_scans WHERE owner IN"
        " (SELECT v.username FROM vaults v JOIN users u ON u.username=v.username WHERE u.mode='protected')"
    )
    conn.execute(
        "DELETE FROM cw_history WHERE owner IN"
        " (SELECT v.username FROM vaults v JOIN users u ON u.username=v.username WHERE u.mode='protected')"
    )
    conn.execute(
        "DELETE FROM cw_transfers WHERE owner IN"
        " (SELECT v.username FROM vaults v JOIN users u ON u.username=v.username WHERE u.mode='protected')"
    )
    conn.execute(
        "DELETE FROM cw_wallets WHERE owner IN"
        " (SELECT v.username FROM vaults v JOIN users u ON u.username=v.username WHERE u.mode='protected')"
    )
    conn.execute(
        "DELETE FROM accounts WHERE owner IN"
        " (SELECT v.username FROM vaults v JOIN users u ON u.username=v.username WHERE u.mode='protected')"
    )
    # module Crédits (v2026.09.056) : même purge pour les clairs orphelins
    conn.execute(
        "DELETE FROM loans WHERE owner IN"
        " (SELECT v.username FROM vaults v JOIN users u ON u.username=v.username WHERE u.mode='protected')"
    )
    # module Locations & TCO (v2026.09.058) : même purge (imputations → txs,
    # fiches → comptes/crédits, encaissements → contrats/txs, contrats → biens)
    for tbl in ("tco_imputations", "tco_items", "loc_payments", "loc_contracts", "goals",
                "event_scenarios", "anomaly_ignores", "alert_prefs", "alert_state"):
        conn.execute(
            f"DELETE FROM {tbl} WHERE owner IN"
            " (SELECT v.username FROM vaults v JOIN users u ON u.username=v.username"
            " WHERE u.mode='protected')"
        )
    # journal d'audit : rétention 90 jours (purge au boot)
    conn.execute("DELETE FROM audit_log WHERE ts < datetime('now', '-90 days')")
    # v2026.09.025 : un compte bourse auto « 1 symbole » (modèle historique)
    # devient un portefeuille à 1 ligne — rien n'est perdu, l'actif reste le
    # conteneur. Idempotent : jamais de doublon si des lignes existent déjà.
    # (gardé pour les bases très anciennes sans valuation_mode)
    acc_cols = {r["name"] for r in conn.execute("PRAGMA table_info(accounts)")}
    if {"valuation_mode", "symbol", "quantity"} <= acc_cols:
        conn.execute(
            "INSERT INTO positions (account_id, symbol, label, quantity, active)"
            " SELECT id, symbol, name, quantity, 1 FROM accounts"
            " WHERE asset_class='bourse' AND valuation_mode='auto' AND symbol<>''"
            " AND NOT EXISTS (SELECT 1 FROM positions p WHERE p.account_id=accounts.id)"
        )
    # module Crédits (v2026.09.056) : les crédits liés legacy (accounts.loan_*,
    # immo v033) migrent vers la table loans puis sont neutralisés (idempotent)
    _ = loans.migrate_legacy(conn)
    conn.commit()


def _seed_demo() -> None:
    """Jeu de données de DÉMO (jamais sur la prod réelle) : un actif par classe,
    valorisations mensuelles 2021-2026 reconstruites en interpolation + bruit."""
    conn = db()
    if conn.execute("SELECT COUNT(*) c FROM accounts").fetchone()["c"] > 0:
        conn.close()
        return
    owner = _admin_username()
    rnd = random.Random(20260904)
    demos = [
        ("Compte courant",          "comptes",      "Crédit Mutuel",  "2023-09", 8500,  1200, 4100, 0.02),
        ("Livret A",                "epargne",      "Crédit Mutuel",  "2023-01", 15000, 10000, 15800, 0.002),
        ("PEA (ETF MSCI World)",    "bourse",       "Boursorama",     "2022-06", 20000, 15000, 26500, 0.03),
        ("CTO (Boursorama)",        "bourse",       "Boursorama",     "2021-01", 12000, 9000, 15800, 0.04),
        ("AV (Linxea Avenir)",      "epargne",      "Linxea",         "2018-06", 25000, 18000, 30500, 0.002),
        ("Appartement locatif",     "immobilier",   "—",              "2021-03", 145000, 150000, 172000, 0.001),
        # (la classe crowdfunding est alimentée par le module → cf. seed_demo)
        ("Bitcoin + Ethereum",      "crypto",       "Binance",        "2021-01", 3000,  3000, 6400, 0.05),
        ("Pièces d'or (Napoléon)",  "metaux",       "Comptoir",       "2020-05", 5000,  5000, 8200, 0.01),
        ("Montre & objets",         "divers",       "—",              "2023-06", 800,   800, 950, 0.004),
    ]
    today = date.today()
    for name, cls, inst, open_ym, cost, v0, v1, noise in demos:
        cur = conn.execute(
            "INSERT INTO accounts (owner, name, asset_class, institution, cost_basis, open_date, valuation_mode)"
            " VALUES (?,?,?,?,?,?, 'manual')",
            (owner, name, cls, inst, cost, open_ym + "-01"),
        )
        aid = cur.lastrowid
        if name == "Appartement locatif":
            # crédit du bien (démo v2026.09.056) : le passif vit dans le module
            # Crédits (table loans liée au compte) — équité = valeur − restant
            conn.execute(
                "INSERT INTO loans (owner, name, loan_type, lender, currency,"
                " principal_initial, principal_remaining, rate_annual,"
                " monthly_payment, start_date, account_id)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (owner, "Prêt Appartement locatif", "immo", "", "EUR",
                 92000, 92000, 2.8, 520, open_ym + "-01", aid),
            )
            # estimation indicative (v2026.09.060) : 65 m² × 2 800 €/m²
            conn.execute(
                "UPDATE accounts SET area_m2=?, price_m2=? WHERE id=?",
                (65, 2800, aid),
            )
        oy, om = int(open_ym[:4]), int(open_ym[5:7])
        start = date(oy, om, 1)
        months = (today.year - start.year) * 12 + (today.month - start.month) + 1
        for k in range(months):
            y = start.year + (start.month - 1 + k) // 12
            mo = (start.month - 1 + k) % 12 + 1
            d = date(y, mo, 1)
            if d > today:
                break
            t = k / max(1, months - 1)
            val = v0 + (v1 - v0) * t
            val *= 1 + rnd.uniform(-noise, noise)
            conn.execute(
                "INSERT INTO valuations (account_id, val_date, value, source) VALUES (?,?,?, 'demo')",
                (aid, d.isoformat(), round(val, 2)),
            )
    # v2026.09.054 : wrappers fiscaux (PEA/CTO/AV) + lignes titres démo
    for nm, wr in (("PEA (ETF MSCI World)", "pea"), ("CTO (Boursorama)", "cto"),
                   ("AV (Linxea Avenir)", "av")):
        conn.execute("UPDATE accounts SET wrapper=? WHERE name=? AND owner=?",
                     (wr, nm, owner))
    cto = conn.execute(
        "SELECT id FROM accounts WHERE name='CTO (Boursorama)' AND owner=?",
        (owner,)).fetchone()
    if cto:
        ts = datetime.now(timezone.utc).isoformat()
        pa = conn.execute(
            "INSERT INTO positions (account_id, symbol, label, quantity, pru)"
            " VALUES (?,?,?,?,?)",
            (cto["id"], "AI.PA", "Air Liquide", 12, 141.5))
        pb = conn.execute(
            "INSERT INTO positions (account_id, symbol, label, quantity, pru)"
            " VALUES (?,?,?,?,?)",
            (cto["id"], "IWDA.AS", "iShares Core MSCI World UCITS ETF", 38, 118.4))
        # dates dans l'année en cours, jamais dans le futur (démo « depuis janvier »)
        jan1 = date(date.today().year, 1, 1)
        for pid, sym, ps, exd in (
                (pa.lastrowid, "AI.PA", 3.2, max(jan1, date.today() - timedelta(days=200)).isoformat()),
                (pb.lastrowid, "IWDA.AS", 0.35, max(jan1, date.today() - timedelta(days=280)).isoformat())):
            conn.execute(
                "INSERT INTO dividend_events (position_id, ex_date, per_share)"
                " VALUES (?,?,?)", (pid, exd, ps))
        for sym, px in (("AI.PA", 168.4), ("IWDA.AS", 135.2)):
            conn.execute(
                "INSERT OR REPLACE INTO prices (symbol, price, currency, ts)"
                " VALUES (?,?,?,?)", (sym, px, "", ts))
    # module Crowdfunding (démo) : plateformes + projets fictifs → comptes-auto
    crowdfund.seed_demo(conn, owner)
    # module Crypto (démo) : wallet fictif synthétique (hors-ligne) → compte-auto
    crypto.seed_demo(conn, owner)
    # module Locations & TCO (démo v2026.09.058) : contrat de location du bien
    # + encaissements mensuels historiques (SANS op matérialisée : import
    # initial — la matérialisation income est couverte par les tests), fiche
    # TCO du bien, véhicule financé + dépenses imputées
    accs = {r["name"]: r["id"] for r in conn.execute(
        "SELECT name, id FROM accounts WHERE owner=?", (owner,)).fetchall()}
    apt = accs.get("Appartement locatif")
    ccur = accs.get("Compte courant")
    if apt:
        loan = conn.execute(
            "SELECT id FROM loans WHERE owner=? AND account_id=?", (owner, apt)).fetchone()
        conn.execute(
            "INSERT INTO tco_items (owner, kind, label, account_id, loan_id)"
            " VALUES (?,?,?,?,?)",
            (owner, "immo", "Appartement locatif", apt,
             loan["id"] if loan else None))
        conn.execute(
            "INSERT INTO loc_contracts (owner, account_id, tenant, rent_monthly,"
            " deposit, start_date, active) VALUES (?,?,?,?,?,?,1)",
            (owner, apt, "M. Weber", 1250, 2500, "2021-04-01"))
        cid = conn.execute("SELECT last_insert_rowid() AS id").fetchone()["id"]
        # encaissements du 3 de chaque mois, de 2021-04 au mois courant si le
        # 3 est déjà passé (sinon mois précédent — jamais de loyer futur)
        ym = "2021-04"
        cur = f"{date.today().year:04d}-{date.today().month:02d}"
        last_ym = cur if date.today().day >= 4 else estate._ym_add(cur, -1)
        while ym <= last_ym:
            conn.execute(
                "INSERT INTO loc_payments (owner, contract_id, op_date, amount,"
                " month, notes) VALUES (?,?,?,?,?,?)",
                (owner, cid, ym + "-03", 1250, ym, ""))
            ym = estate._ym_add(ym, 1)
    # véhicule financé : crédit auto (table loans, sans bien lié) + fiche TCO
    if ccur:
        tl = conn.execute(
            "INSERT INTO loans (owner, name, loan_type, lender, currency,"
            " principal_initial, principal_remaining, rate_annual,"
            " monthly_payment, insurance_monthly, start_date, account_id)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (owner, "Prêt Tesla", "auto", "ING", "EUR", 30000, 30000, 3.9,
             884, 0, "2024-03-01", None)).lastrowid
        conn.execute(
            "INSERT INTO tco_items (owner, kind, label, account_id, loan_id,"
            " purchase_date, purchase_price, resale_value, resale_date, notes)"
            " VALUES (?,?,?,?,?,?,?,?,?,?)",
            (owner, "vehicle", "Tesla Model 3", None, tl, "2024-02-15",
             39990, 28000, "2025-06-30",
             "Achetée 39 990 € — apport 9 990 € + crédit 30 000 €"))
        # estimation argus 28 000 € au 2025-06-30 (> 12 mois au 2026-09 :
        # le badge « à réactualiser » est visible en démo)
        # dépenses imputées (ops expense sur le compte courant — sans impact
        # sur le coût/gain, le modèle ne compte que deposit/income/withdrawal)
        for d, note, amount, item_kind, cat in (
            ("2025-03-10", "Assurance auto Tesla", 480, "vehicle", "insurance"),
            ("2025-09-20", "Entretien Tesla (révision)", 210, "vehicle", "maintenance"),
            ("2026-01-15", "Carburant Tesla", 140, "vehicle", "fuel"),
            ("2025-10-15", "Taxe foncière Appartement", 720, "immo", "tax"),
            ("2026-06-10", "Assurance habitation Appartement (PNO)", 180,
             "immo", "insurance"),
        ):
            tid = conn.execute(
                "INSERT INTO transactions (account_id, op_date, kind, amount,"
                " note) VALUES (?,?,?,?,?)",
                (ccur, d, "expense", amount, note)).lastrowid
            item = conn.execute(
                "SELECT id FROM tco_items WHERE owner=? AND kind=? LIMIT 1",
                (owner, item_kind)).fetchone()
            if item:
                conn.execute(
                    "INSERT INTO tco_imputations (transaction_id, owner, item_id,"
                    " category) VALUES (?,?,?,?)",
                    (tid, owner, item["id"], cat))
    conn.commit()
    conn.close()
