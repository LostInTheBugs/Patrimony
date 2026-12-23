"""config — extrait de src/app.py (étape 0, refactor P3b). Code déplacé à l'identique."""
from pathlib import Path
from src import fx
import os
import re
import sys


FX_SUPPORTED = fx.SUPPORTED  # liste canonique des devises (module src/fx.py)

BASE_DIR = Path(__file__).resolve().parent.parent
PUBLIC_DIR = BASE_DIR / "public"
EXTENSION_DIR = BASE_DIR / "extension"   # extension navigateur, servie en zip (Paramètres)
DATA_DIR = Path(os.environ.get("DATA_DIR", BASE_DIR / "data"))
DB_PATH = DATA_DIR / "app.db"
PORT = int(os.environ.get("PORT", "8020"))
COOKIE_SECURE = os.environ.get("COOKIE_SECURE", "0") == "1"
SEED_DEMO = os.environ.get("SEED_DEMO", "0") == "1"
# Origines supplémentaires acceptées par le contrôle CSRF (origines complètes,
# séparées par des virgules, ex. « https://patrimony.lan,https://pat.example »).
# Vide par défaut : seule l'origine qui correspond à l'en-tête Host passe.
# https:// obligatoire quand COOKIE_SECURE=1.
def _parse_trusted_origins(raw: str, require_https: bool) -> list[str]:
    """Normalise TRUSTED_ORIGINS et écarte, avec un avertissement sur stderr,
    les entrées inutilisables : schéma autre que http/https, sans hôte, avec
    chemin, query, fragment ou userinfo, et les http:// quand require_https
    (COOKIE_SECURE=1)."""
    from urllib.parse import urlsplit
    out = []
    for entry in raw.split(","):
        o = entry.strip().rstrip("/").lower()
        if not o:
            continue
        try:
            u = urlsplit(o)
            u.port
        except ValueError:
            u = None
        if (u is None or u.scheme not in ("http", "https") or not u.hostname
                or u.path or u.query or u.fragment or "@" in u.netloc):
            print(f"TRUSTED_ORIGINS : entrée ignorée (origine invalide) : {entry.strip()!r}", file=sys.stderr)
            continue
        if require_https and u.scheme != "https":
            print(f"TRUSTED_ORIGINS : entrée ignorée (https exigé avec COOKIE_SECURE=1) : {entry.strip()!r}", file=sys.stderr)
            continue
        out.append(o)
    return out


TRUSTED_ORIGINS = _parse_trusted_origins(os.environ.get("TRUSTED_ORIGINS", ""), COOKIE_SECURE)
VERSION = (BASE_DIR / "VERSION").read_text().strip() if (BASE_DIR / "VERSION").exists() else "0.0.0"
COOKIE = "pat_session"
TTL_DAYS = 30
# Anti-force-brute du login : MAX échecs par (IP, compte) et par compte, fenêtre glissante
LOGIN_MAX_FAILS = int(os.environ.get("LOGIN_MAX_FAILS", "5"))
LOGIN_WINDOW_SEC = int(os.environ.get("LOGIN_WINDOW_SEC", "900"))
LOGIN_MAX_FAILS_USER = int(os.environ.get("LOGIN_MAX_FAILS_USER", "10"))
MIN_PASSWORD_LEN = 12
USERNAME_RE = re.compile(r"^[A-Za-z0-9._-]{3,32}$")

# ---------------------------------------------------------------- classes d'actifs
CLASSES = [
    {"key": "comptes",      "label": "Comptes courants",       "emoji": "🏦", "color": "#4f8cff"},
    {"key": "epargne",      "label": "Livrets & épargne",       "emoji": "💰", "color": "#3fb950"},
    {"key": "bourse",       "label": "Bourse & assurances-vie", "emoji": "📈", "color": "#39c5cf"},
    {"key": "immobilier",   "label": "Immobilier",              "emoji": "🏠", "color": "#f0883e"},
    {"key": "crowdfunding", "label": "Crowdfunding",            "emoji": "🧱", "color": "#e3628c"},
    {"key": "crypto",       "label": "Cryptomonnaies",          "emoji": "₿",  "color": "#f85149"},
    {"key": "metaux",       "label": "Métaux précieux",         "emoji": "🥇", "color": "#e6c26a"},
    {"key": "divers",       "label": "Divers",                  "emoji": "📦", "color": "#8b949e"},
]
CLASS_KEYS = [c["key"] for c in CLASSES]
CLASS_META = {c["key"]: c for c in CLASSES}

# ---------------------------------------------------------------- cours & indices
CRYPTO_COINGECKO = {
    "BTC": "bitcoin", "ETH": "ethereum", "SOL": "solana", "XRP": "ripple",
    "ADA": "cardano", "DOGE": "dogecoin", "DOT": "polkadot", "AVAX": "avalanche-2",
    "LINK": "chainlink", "LTC": "litecoin", "BNB": "binancecoin", "USDT": "tether",
    "USDC": "usd-coin", "TRX": "tron", "XMR": "monero", "MATIC": "matic-network",
    "NEAR": "near", "ATOM": "cosmos", "UNI": "uniswap", "APT": "aptos", "ARB": "arbitrum",
    "OP": "optimism", "INJ": "injective", "TIA": "celestia", "SEI": "sei-network",
}
CRYPTO_AUTO_CLASSES = {"crypto"}
YAHOO_UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) Patrimony/0.1"}


# ------------------------------------------------------------- sécurité web (P2)
# CSP calée sur public/index.html (inventaire chiffré 2026-12-09) :
#   - 2 <script> : 1 externe (chart.js@4.4.3 via cdn.jsdelivr.net) + 1 inline ;
#   - 203 handlers inline (179 onclick=, 22 onchange=, 2 oninput=) ;
#   - 2 blocs <style> + 499 attributs style="" ;
#   - 2 fetch() same-origin (/api/...) ; SW /sw.js same-origin ;
#   - aucun eval / new Function / toDataURL / image ou police externe.
# → 'unsafe-inline' est requis pour script-src ET style-src (dette assumée :
#   externaliser le JS inline et retirer 'unsafe-inline' le moment venu).
CSP = (
    "default-src 'self'; "
    "script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self'; "
    "font-src 'self'; "
    "connect-src 'self'; "
    "worker-src 'self'; "
    "object-src 'none'; "
    "base-uri 'self'; "
    "form-action 'self'; "
    "frame-ancestors 'none'"
)


# ---------------------------------------------------------------- settings
# Hypothèses fiscales du foyer (v2026.09.032) : stockées PAR MEMBRE dans la
# table settings (base principale pour les standard, coffre pour les
# protected — le routage de db() suffit). Valeurs en % pour les taux, 0/1
# pour les booléens ; les défauts du moteur s'appliquent si absentes.
TAX_SETTING_DEFAULTS = {
    "tax_tmi_lu": 42.8,   # taux marginal LU % — barème spéculation/participations
    "tax_tmi_fr": 0.0,    # taux marginal FR % — 0 = non renseigné (options barème refusées)
    "tax_married": 0.0,   # imposition collective (abattements doublés)
    "tax_av_150k": 1.0,   # AV FR : primes ≤ 150 k€ (strate 7,5 %)
    "tax_substantial": 0.0,  # LU : détention ≥ 10 % (demi-taux au lieu de l'exonération)
    # foyer (2026.12.046) — 0 = non renseigné / automatique
    "tax_salary": 0.0,          # salaires imposables annuels du foyer, EUR
    "tax_salary_withheld": 0.0,  # impôt déjà retenu sur ces salaires dans l'année, EUR
    "tax_salary_country": 0.0,  # 0 = auto, 1 = France, 2 = Luxembourg
    "tax_parts": 0.0,           # FR : parts de quotient familial (0 = 1, ou 2 si commune)
    "tax_lu_class": 0.0,        # LU : 0 = auto (1, ou 2 si collective), 1, 2, 3 = classe 1a
    "tax_rent_real": 0.0,       # FR : option régime réel même sous le seuil micro-foncier
}
TAX_SETTING_RANGES = {
    "tax_salary": (0.0, 100000000.0),
    "tax_salary_withheld": (0.0, 100000000.0),
    "tax_parts": (0.0, 20.0),
}
TAX_SETTING_CHOICES = {
    "tax_salary_country": (0, 1, 2),
    "tax_lu_class": (0, 1, 2, 3),
}
TAX_SETTING_KEYS = tuple(TAX_SETTING_DEFAULTS)


FIRE_SETTING_DEFAULTS = {
    "fire_return": 5.0,      # rendement nominal annuel % des investissements
    "fire_inflation": 2.0,   # inflation annuelle % (indexe épargne/dépenses/rentes)
    "fire_swr": 4.0,         # taux de retrait soutenable % (règle des 4 %)
    "fire_birthyear": 0.0,   # année de naissance (0 = inconnue — pas d'âge affiché)
}
FIRE_SETTING_RANGES = {
    "fire_return": (-5.0, 25.0),
    "fire_inflation": (0.0, 15.0),
    "fire_swr": (0.1, 25.0),
    "fire_birthyear": (1900.0, 2100.0),
}
# Perte probable des projets crowdfunding en retard (2026.12.047) : % du capital
# supposé perdu selon l'ancienneté du retard (< 6 mois, 6-12, 12-24, > 24 mois).
# Point de départ arbitraire, à ajuster par l'utilisateur (voir src/cf_loss.py).
CF_LOSS_DEFAULTS = {
    "cf_loss_1": 0.0,
    "cf_loss_2": 10.0,
    "cf_loss_3": 25.0,
    "cf_loss_4": 50.0,
}
CF_LOSS_KEYS = tuple(CF_LOSS_DEFAULTS)
CF_LOSS_RANGES = {k: (0.0, 100.0) for k in CF_LOSS_KEYS}
ALL_SETTING_DEFAULTS = {**TAX_SETTING_DEFAULTS, **FIRE_SETTING_DEFAULTS, **CF_LOSS_DEFAULTS}


# ---------------------------------------------------------------- multi-devises
# Devises manuelles supportées (taux BCE « 1 EUR = X devises »). EUR = référence.
FX_META = {
    "EUR": {"symbol": "€", "label": "Euro"},
    "USD": {"symbol": "$", "label": "US Dollar"},
    "CHF": {"symbol": "CHF", "label": "Franc suisse"},
    "GBP": {"symbol": "£", "label": "Livre sterling"},
    "JPY": {"symbol": "¥", "label": "Yen japonais"},
    "CAD": {"symbol": "C$", "label": "Dollar canadien"},
    "AUD": {"symbol": "A$", "label": "Dollar australien"},
}


# ---------------------------------------------------------------- opérations
KIND_LABELS = {
    "deposit": "Dépôt", "withdrawal": "Retrait",
    "income": "Revenu (intérêt/dividende/loyer)", "expense": "Frais / dépense",
}
KIND_SIGN = {"deposit": 1, "withdrawal": -1, "income": 1, "expense": -1}
