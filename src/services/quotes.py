"""quotes — extrait de src/app.py (étape 0, refactor P3b). Code déplacé à l'identique."""
from src.config import CRYPTO_AUTO_CLASSES, CRYPTO_COINGECKO, YAHOO_UA
from datetime import datetime, timedelta, timezone
import json
import urllib.request
from zoneinfo import ZoneInfo


def _http_json(url: str, timeout: int = 12) -> dict:
    req = urllib.request.Request(url, headers=YAHOO_UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def _exchange_tz(meta: dict):
    """Fuseau de la place de cotation. Yahoo horodate une barre mensuelle à
    minuit LOCAL du 1er : lue en UTC, une barre de Paris (31/12 à 23:00 UTC)
    basculait sur le mois, et en janvier sur l'année, d'avant (2026.12.051)."""
    try:
        return ZoneInfo(meta["exchangeTimezoneName"])
    except Exception:  # absent ou inconnu : décalage courant de la place
        try:
            return timezone(timedelta(seconds=int(meta.get("gmtoffset") or 0)))
        except (TypeError, ValueError):
            return timezone.utc


def _yahoo_chart(symbol: str, rng: str = "1d", interval: str = "1d") -> dict | None:
    """Dernier cours (range=1d) ou série mensuelle (interval=1mo) via Yahoo chart API."""
    try:
        url = (
            f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(symbol)}"
            f"?range={rng}&interval={interval}"
        )
        d = _http_json(url)
        res = d.get("chart", {}).get("result") or []
        if not res:
            return None
        r0 = res[0]
        ts = r0.get("timestamp") or []
        q = r0.get("indicators", {}).get("quote") or [{}]
        closes = q[0].get("close") or []
        adj = (r0.get("indicators", {}).get("adjclose") or [{}])[0].get("adjclose")
        cur = (r0.get("meta") or {}).get("currency", "")
        tz = _exchange_tz(r0.get("meta") or {})
        points = []
        for i, t in enumerate(ts):
            v = (adj[i] if adj and i < len(adj) and adj[i] is not None else closes[i])
            if v is not None:
                points.append((datetime.fromtimestamp(t, tz=tz).date().isoformat(), round(float(v), 4)))
        if not points:
            return None
        return {"price": points[-1][1], "currency": cur, "points": points}
    except Exception:
        return None


def _coingecko_price(symbol: str) -> dict | None:
    cid = CRYPTO_COINGECKO.get(symbol.upper())
    if not cid:
        return None
    try:
        d = _http_json(f"https://api.coingecko.com/api/v3/simple/price?ids={cid}&vs_currencies=eur")
        p = (d.get(cid) or {}).get("eur")
        if p is None:
            return None
        return {"price": round(float(p), 4), "currency": "EUR"}
    except Exception:
        return None


def fetch_quote(symbol: str, asset_class: str) -> dict | None:
    sym = (symbol or "").strip()
    if not sym:
        return None
    if asset_class in CRYPTO_AUTO_CLASSES:
        q = _coingecko_price(sym)
        if q:
            return q
        return _yahoo_chart(sym + "-EUR", "1d", "1d")
    return _yahoo_chart(sym, "1d", "1d")
