"""Tests module Crypto wallets non-custodial (v2026.09.050).

Déterministes et SANS réseau : les fonctions réseau du module sont
monkeypatchées ou contournées (wallet demo / fixtures locales). Les
connexions sont en mémoire (schema_data) avec row_factory = Row.
"""

import datetime
import sqlite3

import pytest

from src import crypto
from src.schema import schema_data

TODAY = datetime.date.today()
D0 = datetime.date(2024, 1, 15)


def _conn() -> sqlite3.Connection:
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys=ON")
    schema_data(c)
    return c


def _fx(c: sqlite3.Connection, rate: float = 1.08) -> None:
    """Taux USD BCE de secours (une ligne par mois 2020→2027) — aucun appel
    réseau depuis refresh_integration."""
    d = datetime.date(2020, 1, 1)
    while d < datetime.date(2027, 1, 1):
        c.execute("INSERT OR IGNORE INTO fx_rates (ccy, rate_date, rate, source)"
                  " VALUES ('USD',?,?,'ecb')", (d.isoformat(), rate))
        d = datetime.date(d.year + (d.month == 12), d.month % 12 + 1, 1)
    # taux du jour : la conversion exige un taux récent (sinon fetch BCE)
    c.execute("INSERT OR IGNORE INTO fx_rates (ccy, rate_date, rate, source)"
              " VALUES ('USD',?,?,'ecb')", (datetime.date.today().isoformat(), rate))
    c.commit()


def _wallet(c: sqlite3.Connection, owner: str = "alice",
            label: str = "Ledger", demo: int = 0) -> int:
    cur = c.execute(
        "INSERT INTO cw_wallets (owner, label, address, chain, watch_only,"
        " demo, status, created_at) VALUES (?,?,?,?,1,?, 'ok', '2026-09-08T00:00:00Z')",
        (owner, label, "0x" + "ab" * 20, "ethereum", demo))
    return cur.lastrowid


def _tx(c: sqlite3.Connection, wid: int, owner: str, d: str, sym: str,
        amt: float, direction: str, price: float | None = None,
        chain: str = "ethereum", addr: str = "", idx: int = 0) -> None:
    c.execute(
        "INSERT INTO cw_transfers (wallet_id, owner, tx_hash, log_index, chain,"
        " block_time, token_symbol, token_name, token_addr, direction, amount,"
        " usd_price, usd_value) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (wid, owner, f"0x{abs(hash((d, sym, amt, idx))):064x}", idx, chain,
         f"{d} 12:00:00", sym, sym, addr, direction, amt,
         price or 0, round((price or 0) * amt, 2) if price else 0))


# ---------------------------------------------------------------- unitaires

def test_chain_configs_synced():
    assert set(crypto.CHAINS) == set(crypto.CHAIN_TO_LLAMA) == set(crypto.NATIVE_COIN)
    assert "hyperevm" in crypto.CHAINS and "worldchain" in crypto.CHAINS
    assert len(crypto.CHAINS) >= 21


def test_spam_none_safe_and_moon_not_beefy():
    assert crypto._is_spam("Visit https://claim.xyz") is True
    assert crypto._is_spam("USD0") is False
    assert crypto._is_spam(None) is False
    assert crypto._is_spam("") is False
    # moo + majuscule sur l'ORIGINAL (pitfall 121) : « moon »/« mo0n » ≠ Beefy
    assert crypto._token_category("mooVeloV2") == "vault"
    assert crypto._token_category("mooBIFI") == "vault"
    assert crypto._token_category("MOON") == "wallet"
    assert crypto._token_category("mo0n") == "wallet"
    assert crypto._token_category(None) == "wallet"
    assert crypto._token_category("wstETH") == "staked"
    assert crypto._token_category("wsteth") == "staked"


def test_token_tid_and_address():
    assert crypto.token_tid("eth", "ethereum", "") == "ethereum:eth"
    assert crypto.token_tid("USDC", "base", "0xABC") == "0xabc"
    assert crypto.is_evm_address("0x" + "ab" * 20)
    assert not crypto.is_evm_address("0x" + "ab" * 19)
    assert not crypto.is_evm_address("nawak")
    assert crypto._norm_addr("0xAB" + "cd" * 19) == "0xab" + "cd" * 19


def test_build_timeline_and_backward_extrapolation():
    tl = crypto._build_timeline("2024-01-30", "2024-02-02")
    assert tl == ["2024-01-30", "2024-01-31", "2024-02-01", "2024-02-02"]
    # série commençant le 31/01 : les jours avant prennent le 1er prix connu
    series = {"eth": [(crypto._day_ts_ms("2024-01-31"), 2400.0)]}
    prices = crypto._normalize_prices(tl, "eth", series, {}, {})
    assert prices == [2400.0, 2400.0, 2400.0, 2400.0]
    # série vide + prix statique
    prices2 = crypto._normalize_prices(tl, "usd0", {}, {"usd0": 1.0}, {})
    assert prices2 == [1.0, 1.0, 1.0, 1.0]


# ---------------------------------------------------------------- rebuild

def test_rebuild_basic_cost_and_value():
    c = _conn()
    wid = _wallet(c)
    _tx(c, wid, "alice", "2024-03-01", "eth", 1.0, "in", 3000.0)
    _tx(c, wid, "alice", "2024-06-01", "eth", 0.5, "out", 3200.0)
    r = crypto.rebuild_wallet_series(c, "alice", wid, None)
    assert r["ok"] and r["days"] > 100
    last = c.execute("SELECT value_usd, cost_usd FROM cw_history WHERE"
                     " wallet_id=? AND token_symbol IS NULL ORDER BY date DESC"
                     " LIMIT 1", (wid,)).fetchone()
    # solde 0,5 ETH ; coût = 3000 − 0,5×3000 (moyenne) = 1500
    assert last["cost_usd"] == 1500.0
    # valeur finale : 0,5 × dernier prix connu (série = points tx → 3200)
    assert last["value_usd"] == 1600.0
    # pas de trou : toutes les dates entre le 1er tx et aujourd'hui
    n = c.execute("SELECT COUNT(DISTINCT date) n FROM cw_history WHERE"
                  " wallet_id=? AND token_symbol IS NULL", (wid,)).fetchone()["n"]
    assert n == r["days"]


def test_rebuild_cost_avg_per_token():
    c = _conn()
    wid = _wallet(c)
    _tx(c, wid, "alice", "2024-03-01", "eth", 1.0, "in", 100.0)
    _tx(c, wid, "alice", "2024-03-02", "eth", 1.0, "in", 300.0)
    _tx(c, wid, "alice", "2024-03-03", "eth", 1.0, "out")  # sans prix : le
    # prix de VENTE n'existe pas → la série s'arrête au dernier prix d'achat
    crypto.rebuild_wallet_series(c, "alice", wid, None)
    last = c.execute("SELECT cost_usd, value_usd FROM cw_history WHERE"
                     " wallet_id=? AND token_symbol IS NULL ORDER BY date DESC"
                     " LIMIT 1", (wid,)).fetchone()
    # coût moyen 200 → sortie 1 ETH = −200 (jamais au prix de vente)
    assert last["cost_usd"] == 200.0
    # solde 1 ETH × dernier prix connu (300)
    assert last["value_usd"] == 300.0


def test_rebuild_orphan_injection():
    c = _conn()
    wid = _wallet(c)
    _tx(c, wid, "alice", "2024-03-01", "eth", 1.0, "in", 3000.0)
    scans = [{"chain": "ethereum", "symbol": "ETH", "token_addr": "",
              "usd_price": 3000.0, "usd_value": 3000.0, "name": "Ethereum"},
             {"chain": "optimism", "symbol": "usd0", "token_addr": "0xabc",
              "usd_price": 1.0, "usd_value": 100.0, "name": "Usual USD"}]
    crypto.rebuild_wallet_series(c, "alice", wid, scans)
    per = c.execute("SELECT DISTINCT token_symbol FROM cw_history WHERE"
                    " wallet_id=? AND token_symbol IS NOT NULL", (wid,)).fetchall()
    syms = {r["token_symbol"] for r in per}
    assert "usd0" in syms  # orphelin injecté (PNL neutre)
    # valeur du 1er jour = ETH 3000 + usd0 100
    first = c.execute("SELECT value_usd FROM cw_history WHERE wallet_id=?"
                      " AND token_symbol IS NULL ORDER BY date ASC LIMIT 1",
                      (wid,)).fetchone()
    assert first["value_usd"] == 3100.0


def _last(c, wid):
    return tuple(c.execute(
        "SELECT value_usd, cost_usd FROM cw_history WHERE wallet_id=? AND"
        " token_symbol IS NULL ORDER BY date DESC LIMIT 1", (wid,)).fetchone())


def test_rebuild_live_scan_key_not_double_counted():
    """2026.12.041 : le scan en direct nomme l'adresse « contract_address » —
    le jeton doit rester celui des transferts, pas un orphelin de plus."""
    c = _conn()
    wid = _wallet(c)
    _tx(c, wid, "alice", "2024-03-01", "eeth", 1.0, "in", 3100.0, addr="0x35fA16AB")
    for key in ("contract_address", "token_addr"):
        crypto.rebuild_wallet_series(c, "alice", wid, [
            {"chain": "ethereum", "symbol": "EETH", "name": "eETH", key: "0x35fa16ab",
             "balance": 1.0, "usd_price": 1500.0, "usd_value": 1500.0}])
        assert _last(c, wid) == (1500.0, 3100.0)


def test_rebuild_uses_market_series_and_held_cost_only():
    """2026.12.041 : l'historique suit le cours du marché, et le coût d'un jeton
    qui n'est plus détenu ne crée pas de perte."""
    import datetime as dt
    c = _conn()
    wid = _wallet(c)
    today = dt.datetime.now(dt.timezone.utc).date()
    d0 = today - dt.timedelta(days=100)
    for i in range(101):
        c.execute("INSERT INTO cw_price_cache (token_symbol, date, price_usd) VALUES ('eth',?,?)",
                  ((d0 + dt.timedelta(days=i)).isoformat(), 1000.0 + 10 * i))
    _tx(c, wid, "alice", d0.isoformat(), "eth", 1.0, "in", 1000.0)
    _tx(c, wid, "alice", d0.isoformat(), "usdc", 500.0, "in", 1.0, addr="0xusdc", idx=1)
    crypto.rebuild_wallet_series(c, "alice", wid, [
        {"chain": "ethereum", "symbol": "ETH", "name": "Ether", "contract_address": "",
         "balance": 1.0, "usd_price": 2050.0, "usd_value": 2050.0}])
    mid = c.execute("SELECT value_usd FROM cw_history WHERE wallet_id=? AND token_symbol IS NULL"
                    " AND date=?", (wid, (d0 + dt.timedelta(days=50)).isoformat())).fetchone()
    assert mid["value_usd"] == 1500.0
    assert _last(c, wid) == (2050.0, 1000.0)     # dernier jour = prix du scan


def test_rebuild_dedup_and_case_anchor():
    c = _conn()
    wid = _wallet(c)
    # deux jambes même tx_hash log_index différents (swap) : les DEUX comptent
    _tx(c, wid, "alice", "2024-04-01", "eth", 0.1, "out", 3000.0, addr="0x1", idx=0)
    _tx(c, wid, "alice", "2024-04-01", "usdc", 300.0, "in", 1.0, addr="0x2", idx=1)
    crypto.rebuild_wallet_series(c, "alice", wid, None)
    ntx = c.execute("SELECT COUNT(*) n FROM cw_transfers WHERE wallet_id=?",
                    (wid,)).fetchone()["n"]
    assert ntx == 2
    # idempotence : un second rebuild ne duplique pas les lignes
    crypto.rebuild_wallet_series(c, "alice", wid, None)
    n = c.execute("SELECT COUNT(*) n FROM cw_history WHERE wallet_id=? AND"
                  " date=(SELECT MAX(date) FROM cw_history WHERE wallet_id=?)",
                  (wid, wid)).fetchone()["n"]
    assert n == 2  # agrégat + per-token (eth/usdc du dernier jour)


# ---------------------------------------------------------------- intégration

def test_integration_account_and_month_grid():
    c = _conn()
    _fx(c)
    wid = _wallet(c)
    _tx(c, wid, "alice", "2024-01-15", "eth", 1.0, "in", 2400.0)
    _tx(c, wid, "alice", "2024-01-16", "eth", 0.1, "in", 2500.0)
    crypto.rebuild_wallet_series(c, "alice", wid, None)
    crypto.refresh_integration(c, "alice")
    acc = c.execute("SELECT * FROM accounts WHERE owner='alice'").fetchone()
    assert acc["asset_class"] == "crypto"
    assert acc["valuation_mode"] == "auto"
    assert acc["name"].endswith("(non-custodial)")
    assert acc["open_date"] == "2024-01-15"
    assert acc["cost_basis"] > 0
    # comptes-auto verrouillés (reconnus par le module)
    assert crypto.is_cw_account(c, acc["id"]) is True
    vals = c.execute("SELECT val_date, value FROM valuations WHERE account_id=?"
                     " AND source='cw' ORDER BY val_date", (acc["id"],)).fetchall()
    today_iso = TODAY.isoformat()
    # aucun point après aujourd'hui ; pas de point dans le mois courant
    # avant sa fin ; le point du jour existe (série du jour)
    for v in vals:
        assert v["val_date"] <= today_iso
    assert vals[-1]["val_date"] == today_iso
    assert len(vals) >= 30  # 2024-01 → mois dernier + point du jour
    # dernière valeur EUR ≈ valeur USD du dernier jour / 1.08
    last_usd = c.execute("SELECT value_usd FROM cw_history WHERE wallet_id=?"
                         " AND token_symbol IS NULL ORDER BY date DESC LIMIT 1",
                         (wid,)).fetchone()["value_usd"]
    assert abs(vals[-1]["value"] - round(last_usd / 1.08, 2)) < 0.02
    # re-passe idempotente : même nombre de valorisations
    crypto.refresh_integration(c, "alice")
    n2 = c.execute("SELECT COUNT(*) n FROM valuations WHERE account_id=?",
                   (acc["id"],)).fetchone()["n"]
    assert n2 == len(vals)


def test_wallet_lifecycle_validation_and_cascade():
    c = _conn()
    w = crypto.add_wallet(c, "alice", "Ledger", "0x" + "cd" * 20)
    assert w["address"] == "0x" + "cd" * 20
    with pytest.raises(ValueError):
        crypto.add_wallet(c, "alice", "Ledger 2", "0x" + "cd" * 19)  # invalide
    with pytest.raises(ValueError):
        crypto.add_wallet(c, "alice", "", "0x" + "cd" * 20)          # label vide
    with pytest.raises(ValueError):
        crypto.add_wallet(c, "alice", "Ledger bis", "0x" + "cd" * 20)  # doublon
    # autre owner OK
    w2 = crypto.add_wallet(c, "bob", "Metamask", "0x" + "ef" * 20)
    _tx(c, w["id"], "alice", "2024-02-01", "eth", 0.5, "in", 2000.0)
    _fx(c)
    crypto.rebuild_wallet_series(c, "alice", w["id"], None)
    crypto.refresh_integration(c, "alice")
    aid = c.execute("SELECT account_id FROM cw_wallets WHERE id=?",
                    (w["id"],)).fetchone()["account_id"]
    assert crypto.remove_wallet(c, "alice", w["id"]) is True
    # compte-auto + valuations cascadés
    assert c.execute("SELECT 1 FROM accounts WHERE id=?", (aid,)).fetchone() is None
    assert c.execute("SELECT COUNT(*) n FROM valuations WHERE account_id=?",
                     (aid,)).fetchone()["n"] == 0
    assert c.execute("SELECT 1 FROM cw_wallets WHERE id=?", (w["id"],)).fetchone() is None
    # wallet de bob intact
    assert crypto.remove_wallet(c, "alice", w2["id"]) is False  # pas au owner


def test_seed_demo_offline_and_idempotent():
    c = _conn()
    r1 = crypto.seed_demo(c, "demo")
    assert r1["seeded"] and r1["transfers"] > 40
    acc = c.execute("SELECT * FROM accounts WHERE owner='demo'").fetchone()
    assert acc["asset_class"] == "crypto" and acc["valuation_mode"] == "auto"
    assert acc["name"] == "Ledger (démo)"  # pas de double suffixe pour demo
    assert crypto.seed_demo(c, "demo")["seeded"] is False  # idempotent
    assert c.execute("SELECT COUNT(*) n FROM accounts WHERE owner='demo'"
                     ).fetchone()["n"] == 1
    assert c.execute("SELECT COUNT(*) n FROM cw_history WHERE token_symbol IS NULL"
                     ).fetchone()["n"] > 300


def test_export_import_roundtrip():
    c = _conn()
    _fx(c)
    crypto.seed_demo(c, "alice")
    payload = crypto.export_payload(c, "alice")
    assert payload["wallets"] and payload["transfers"] and payload["history"]
    c2 = _conn()
    _fx(c2)
    assert crypto.do_cw_import(c2, "alice", payload) is None
    assert crypto.do_cw_import(c2, "bob", {"wallets": [], "transfers": [],
                                           "history": [], "scans": []}) is None
    crypto.refresh_integration(c2, "alice")
    a1 = c.execute("SELECT COUNT(*) n FROM cw_history WHERE owner='alice'"
                   ).fetchone()["n"]
    a2 = c2.execute("SELECT COUNT(*) n FROM cw_history WHERE owner='alice'"
                    ).fetchone()["n"]
    assert a1 == a2
    v1 = c.execute("SELECT COUNT(*) n FROM valuations v JOIN accounts a ON"
                   " a.id=v.account_id WHERE a.owner='alice'").fetchone()["n"]
    v2 = c2.execute("SELECT COUNT(*) n FROM valuations v JOIN accounts a ON"
                    " a.id=v.account_id WHERE a.owner='alice'").fetchone()["n"]
    assert v1 == v2


def test_monthly_history_shape():
    c = _conn()
    wid = _wallet(c)
    _tx(c, wid, "alice", "2025-01-05", "eth", 1.0, "in", 3000.0)
    _tx(c, wid, "alice", "2025-06-20", "eth", 0.2, "in", 3200.0)
    crypto.rebuild_wallet_series(c, "alice", wid, None)
    pts = crypto.monthly_history(c, ["alice"])
    yms = [p["ym"] for p in pts]
    assert yms == sorted(yms) and len(pts) == len(set(yms))  # un point/mois
    assert pts[0]["ym"] == "2025-01" and pts[-1]["value_usd"] > 0
    assert crypto.monthly_history(c, ["nobody"]) == []


def test_overview_and_tokens_rows():
    c = _conn()
    crypto.seed_demo(c, "alice")
    ov = crypto.overview_rows(c, ["alice"])
    assert ov["wallet_count"] == 1
    w = ov["wallets"][0]
    assert w["value_usd"] == ov["total_usd"] > 0
    assert w["gain_usd"] == round(w["value_usd"] - w["cost_usd"], 2)
    assert ov["total_cost_usd"] > 0


# ---------------------------------------------------------------- réseau mocké

def _fake_scan_portfolio(address, fallback=None):
    """Scan déterministe (monkeypatch de crypto.scan_portfolio)."""
    return {
        "address": address, "total_usd": 3100.0,
        "tokens": [
            {"chain": "ethereum", "symbol": "ETH", "name": "Ethereum",
             "balance": 1.0, "usd_value": 3000.0, "usd_price": 3000.0,
             "contract_address": "", "category": "wallet",
             "price_unknown": False, "type": "native"},
            {"chain": "optimism", "symbol": "USDC", "name": "USD Coin",
             "balance": 100.0, "usd_value": 100.0, "usd_price": 1.0,
             "contract_address": "0x0a0b", "category": "wallet",
             "price_unknown": False, "type": "ERC-20"},
        ],
        "token_count": 2, "chain_count": 2, "chains": {"ethereum": 3000.0,
                                                       "optimism": 100.0},
        "errors": [],
    }


def test_scan_chain_parses_pages(monkeypatch):
    """_scan_chain : spam filtré, jeton malformé ignoré, native présente."""
    pages = iter([
        {"coin_balance": None},  # appel natif /addresses : rien à balancer
        {"items": [
            {"token": {"symbol": "ETH", "name": "Ethereum", "decimals": 18,
                       "exchange_rate": 3000.0},
             "value": str(10 ** 18)},
            {"token": {"symbol": "ClaimReward", "name": "x", "decimals": 18},
             "value": str(10 ** 21)},  # spam → écarté
            {"token": None},  # malformé → ignoré
        ], "next_page_params": {"x": 1}},
        {"items": [], "next_page_params": None},
    ])
    monkeypatch.setattr(crypto, "_http_json",
                        lambda *a, **k: next(pages, None))
    out = crypto._scan_chain("ethereum", "eth.blockscout.com", "0x" + "ab" * 20)
    assert [t["symbol"] for t in out["tokens"]] == ["ETH"]
    assert out["error"] is None


def test_fetch_prices_and_enrich_mocked(monkeypatch):
    c = _conn()
    wid = _wallet(c)
    _tx(c, wid, "alice", "2024-05-10", "eth", 2.0, "in")  # pas de prix
    monkeypatch.setattr(crypto, "_http_json", lambda *a, **k: {
        "coins": {"coingecko:ethereum": {"prices": [
            {"timestamp": 1715300000, "price": 2900.0}]}}})
    r = crypto.fetch_prices_and_enrich(c, "alice", wid)
    assert r["enriched"] >= 1
    assert r["unmapped"] == []
    row = c.execute("SELECT usd_price, usd_value FROM cw_transfers WHERE"
                    " wallet_id=? LIMIT 1", (wid,)).fetchone()
    assert row["usd_price"] == 2900.0
    assert row["usd_value"] == 5800.0
    # série à jour en cache → aucun appel
    now = int(crypto.time.time())
    crypto._save_price_cache(c, "eth", {now * 1000: 3000.0})
    calls = []
    monkeypatch.setattr(crypto, "_http_json",
                        lambda *a, **k: calls.append(1) or None)
    r2 = crypto.fetch_prices_and_enrich(c, "alice", wid)
    assert calls == [] and r2["enriched"] == 0
    # série arrêtée il y a 10 jours → prolongée depuis son dernier jour
    c.execute("DELETE FROM cw_price_cache")
    crypto._save_price_cache(c, "eth", {crypto._day_ts_ms("2024-05-10"): 2000.0,
                                        (now - 10 * 86400) * 1000: 2500.0})
    seen = []

    def fake_series(sym, cg, from_ts, to_ts):
        seen.append((sym, from_ts))
        return True, {now * 1000: 3100.0}
    monkeypatch.setattr(crypto, "_fetch_defillama_series", fake_series)
    crypto.fetch_prices_and_enrich(c, "alice", wid)
    last_day = crypto.datetime.datetime.fromtimestamp(
        now - 10 * 86400, crypto.datetime.timezone.utc).strftime("%Y-%m-%d")
    assert seen == [("eth", crypto._day_ts_ms(last_day) // 1000)]
    assert sorted(crypto._load_price_cache(c, "eth").values()) == [2000.0, 2500.0, 3100.0]


def test_price_series_backfilled_before_first_cached_day(monkeypatch):
    """2026.12.042 : série en cache commençant après le 1er transfert → complétée
    vers le passé, et les transferts d'avant sont réévalués."""
    c = _conn()
    wid = _wallet(c)
    _tx(c, wid, "alice", "2023-06-14", "eth", 1.0, "in", 2477.0)
    _tx(c, wid, "alice", "2024-07-11", "eth", 1.0, "in", 3105.0, idx=1)
    now = int(crypto.time.time())
    old = crypto._day_ts_ms("2024-01-21")
    crypto._save_price_cache(c, "eth", {old: 2477.0, crypto._day_ts_ms("2024-07-11"): 3105.0,
                                        now * 1000: 1500.0})
    # sans complément : 1er prix de la série, jamais le dernier prix de transaction
    crypto.rebuild_wallet_series(c, "alice", wid, None)
    day = lambda d: c.execute("SELECT value_usd FROM cw_history WHERE wallet_id=? AND date=? AND"
                              " token_symbol IS NULL", (wid, d)).fetchone()["value_usd"]
    assert day("2023-06-14") == 2477.0
    seen = []

    def fake_series(sym, cg, from_ts, to_ts):
        seen.append(to_ts)
        return True, {crypto._day_ts_ms("2023-06-14"): 1740.0}
    monkeypatch.setattr(crypto, "_NEXT_BACKFILL", {})
    monkeypatch.setattr(crypto, "_fetch_defillama_series", fake_series)
    for _ in range(2):                       # un seul essai par jour
        crypto.fetch_prices_and_enrich(c, "alice", wid)
    assert seen == [old // 1000]
    assert [r[0] for r in c.execute("SELECT usd_price FROM cw_transfers ORDER BY block_time")] \
        == [1740.0, 3105.0]
    crypto.rebuild_wallet_series(c, "alice", wid, None)
    assert day("2023-06-14") == 1740.0
    assert _last(c, wid) == (3000.0, 4845.0)


def test_refresh_wallet_full_mocked(monkeypatch):
    """Passe complète : scan → transferts → prix → rebuild → intégration."""
    c = _conn()
    _fx(c)
    wid = _wallet(c)
    _tx(c, wid, "alice", "2024-03-01", "eth", 1.0, "in", 3000.0)
    monkeypatch.setattr(crypto, "scan_portfolio", _fake_scan_portfolio)
    monkeypatch.setattr(crypto, "fetch_transfers",
                        lambda conn, owner, w: {"inserted": 0, "per_chain": {},
                                                "truncated": []})
    monkeypatch.setattr(crypto, "fetch_prices_and_enrich",
                        lambda conn, owner, wid2: {"mapped": [], "unmapped": [],
                                                   "degraded": [], "calls_ok": 0,
                                                   "calls_failed": 0,
                                                   "enriched": 0})
    monkeypatch.setattr(crypto, "fetch_native_movements",
                        lambda conn, owner, w, chains: {"inserted": 0,
                                                        "per_chain": {},
                                                        "errors": []})
    rep = crypto.refresh_wallet(c, "alice", wid)
    assert rep["ok"] is True
    assert rep["scan"]["total_usd"] == 3100.0
    # scans persistés (2 jetons) + compte-auto + valorisations EUR
    assert c.execute("SELECT COUNT(*) n FROM cw_scans WHERE wallet_id=?",
                     (wid,)).fetchone()["n"] == 2
    acc = c.execute("SELECT * FROM accounts WHERE owner='alice'").fetchone()
    assert acc is not None and acc["valuation_mode"] == "auto"
    assert c.execute("SELECT COUNT(*) n FROM valuations WHERE account_id=?",
                     (acc["id"],)).fetchone()["n"] >= 1
    # wallet démo : jamais de réseau (retour immédiat)
    c2 = _conn()
    wd = _wallet(c2, owner="demo", demo=1)
    rep2 = crypto.refresh_wallet(c2, "demo", wd)
    assert rep2["demo"] is True


def test_fetch_native_movements_legs_and_dedup(monkeypatch):
    """v052 : jambes natives (value, fee, internal) — directions, montants,
    séquences sentinelles, idempotence (2e appel = 0 insertion)."""
    c = _conn()
    wid = _wallet(c)
    addr = "0x" + "ab" * 20
    row = c.execute("SELECT * FROM cw_wallets WHERE id=?", (wid,)).fetchone()

    def fake(url, **k):
        if "internal-transactions" in url:
            if "filter=to" in url:
                return {"items": [
                    {"transaction_hash": "0x" + "c1" * 32, "index": 3,
                     "timestamp": "2024-06-03T09:00:00.000000Z",
                     "from": {"hash": "0x" + "cc" * 20},
                     "to": {"hash": addr}, "value": "700000000000000000"}],
                    "next_page_params": None}
            return {"items": [], "next_page_params": None}
        if "transactions" in url:
            return {"items": [
                # envoi externe 1.2 ETH + gaz 0.004
                {"hash": "0x" + "a1" * 32, "timestamp": "2024-06-01T10:00:00Z",
                 "from": {"hash": addr}, "to": {"hash": "0x" + "ee" * 20},
                 "value": "1200000000000000000",
                 "fee": {"value": "4000000000000000"}},
                # réception externe 0.5 ETH
                {"hash": "0x" + "a2" * 32, "timestamp": "2024-06-02T10:00:00Z",
                 "from": {"hash": "0x" + "aa" * 20}, "to": {"hash": addr},
                 "value": "500000000000000000",
                 "fee": {"value": "3000000000000000"}},
                # tx ERC-20 (value 0) → seul le gaz brûle
                {"hash": "0x" + "a3" * 32, "timestamp": "2024-06-04T10:00:00Z",
                 "from": {"hash": addr}, "to": {"hash": "0x" + "bb" * 20},
                 "value": "0", "fee": {"value": "1000000000000000"}},
                # auto-envoi : la valeur se compense, seul le gaz brûle
                {"hash": "0x" + "a4" * 32, "timestamp": "2024-06-05T10:00:00Z",
                 "from": {"hash": addr}, "to": {"hash": addr},
                 "value": "2000000000000000000",
                 "fee": {"value": "200000000000000"}},
            ], "next_page_params": None}
        return None

    monkeypatch.setattr(crypto, "_http_json", fake)
    r1 = crypto.fetch_native_movements(c, "alice", row, ["ethereum"])
    assert r1["inserted"] == 6, r1
    rows = c.execute("SELECT * FROM cw_transfers WHERE wallet_id=?", (wid,)) \
             .fetchall()
    assert len(rows) == 6
    by_seq = {r["log_index"]: r for r in rows}
    assert set(by_seq) == {1000000000, 1000000001, 1000000002,  # in/out/fee
                           2000000003}  # in internal (base 2e9 + index 3)
    s = by_seq[1000000000]
    assert s["direction"] == "in" and s["amount"] == 0.5
    assert by_seq[1000000001]["direction"] == "out"
    assert by_seq[1000000001]["amount"] == 1.2
    # ligne de frais de l'envoi t1 (0.004)
    by_tx = {r["tx_hash"]: r for r in rows}
    assert by_tx["0x" + "a1" * 32]["direction"] == "out"
    assert by_tx["0x" + "a1" * 32]["amount"] == 0.004
    assert by_tx["0x" + "a1" * 32]["log_index"] == 1000000002
    assert by_seq[2000000003]["direction"] == "in"
    assert by_seq[2000000003]["amount"] == 0.7
    for r in rows:
        assert r["token_symbol"] == "eth" and r["token_addr"] == ""
        assert r["chain"] == "ethereum"
    # 3 txs paient du gaz depuis le wallet (t1, a3, a4) → 3 lignes out
    fees = [r for r in rows if r["log_index"] == 1000000002]
    assert {r["amount"] for r in fees} == {0.004, 0.001, 0.0002}
    # idempotence
    r2 = crypto.fetch_native_movements(c, "alice", row, ["ethereum"])
    assert r2["inserted"] == 0
    assert c.execute("SELECT COUNT(*) n FROM cw_transfers WHERE wallet_id=?",
                     (wid,)).fetchone()["n"] == 6


def test_refresh_wallet_native_wiring(monkeypatch):
    """v052 : refresh complet appelle la capture native avec les chaînes du
    scan (jeton natif) et expose report['native']."""
    c = _conn()
    _fx(c)
    wid = _wallet(c)
    _tx(c, wid, "alice", "2024-03-01", "eth", 1.0, "in", 3000.0)
    seen = {}

    def fake_native(conn, owner, w, chains):
        seen["chains"] = sorted(chains)
        return {"inserted": 3, "per_chain": {"ethereum": 3}, "errors": []}

    monkeypatch.setattr(crypto, "scan_portfolio", _fake_scan_portfolio)
    monkeypatch.setattr(crypto, "fetch_transfers",
                        lambda conn, owner, w: {"inserted": 0, "per_chain": {},
                                                "truncated": []})
    monkeypatch.setattr(crypto, "fetch_native_movements", fake_native)
    monkeypatch.setattr(crypto, "fetch_prices_and_enrich",
                        lambda conn, owner, wid2: {"mapped": [], "unmapped": [],
                                                   "degraded": [], "calls_ok": 0,
                                                   "calls_failed": 0,
                                                   "enriched": 0})
    rep = crypto.refresh_wallet(c, "alice", wid)
    assert rep["ok"] is True
    assert rep["native"]["inserted"] == 3
    assert seen["chains"] == ["ethereum"]  # seul jeton natif du scan fake


def test_claim_guard_owner():
    assert crypto.refresh_claimed("zed") is True
    assert crypto.refresh_claimed("zed") is False  # déjà en cours
    crypto.refresh_release("zed")
    assert crypto.refresh_claimed("zed") is True
    crypto.refresh_release("zed")


# ------------------------------------------------------- v2026.09.053 staking

def test_scan_prices_llama_override(monkeypatch):
    """v053 : le prix courant vient de DefiLlama POUR TOUS les jetons (le
    exchange_rate Blockscout de stETH ≈ ETH/taux de part → sous-évalué) ;
    la monnaie native passe par coingecko:<id> ; fallback = exchange_rate
    quand llama n'a pas le jeton."""
    steth = "0xae7ab96520de3a18e5e111b5eaab095312d7fe84"
    usdc = "0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48"
    fam = "0x9d24364b97270961b2948734afe8d58832efd43a"

    def fake_http(url, **k):
        if "/tokens" in url:
            return {"items": [
                {"token": {"symbol": "STETH", "name": "Lido Staked Ether",
                           "decimals": 18, "exchange_rate": 1898.24,
                           "address": steth, "type": "ERC-20"},
                 "value": "2187545000000000000"},
                {"token": {"symbol": "USDC", "name": "USD Coin",
                           "decimals": 6, "exchange_rate": 1.0,
                           "address": usdc, "type": "ERC-20"},
                 "value": "500000000"},
                {"token": {"symbol": "FAM", "name": "Fam",
                           "decimals": 18, "exchange_rate": 7.0,
                           "address": fam, "type": "ERC-20"},
                 "value": "500000000000000000"},
            ], "next_page_params": None}
        return {"coin_balance": "1500000000000000000",  # 1.5 ETH natif
                "exchange_rate": 2500.0}

    def fake_llama(queries):
        qs = set(queries)
        assert "coingecko:ethereum" in qs          # native
        assert f"ethereum:{steth}" in qs and f"ethereum:{usdc}" in qs
        return {steth: {"price": 2488.44}, usdc: {"price": 0.9999},
                "ethereum": {"price": 2478.64}}

    monkeypatch.setattr(crypto, "CHAINS", {"ethereum": "eth.blockscout.com"})
    monkeypatch.setattr(crypto, "_http_json", fake_http)
    monkeypatch.setattr(crypto, "_fetch_defillama_current_prices", fake_llama)
    out = crypto.scan_portfolio("0x" + "ab" * 20)
    by = {t["symbol"]: t for t in out["tokens"]}
    assert by["STETH"]["usd_price"] == 2488.44          # marché réel (≈ ETH)
    assert by["STETH"]["usd_value"] == round(2.187545 * 2488.44, 2)
    assert by["ETH"]["usd_price"] == 2478.64            # native via llama
    assert by["ETH"]["usd_value"] == round(1.5 * 2478.64, 2)
    assert by["FAM"]["usd_price"] == 7.0                # fallback Blockscout
    assert by["FAM"]["usd_value"] == 3.5
    exp = sum(t["usd_value"] for t in out["tokens"])
    assert abs(out["total_usd"] - exp) < 0.01
    assert out["errors"] == []


def test_llama_native_key_mapping():
    assert crypto._llama_native_key("ethereum", "ETH") == "coingecko:ethereum"
    assert crypto._llama_native_key("polygon", "POL") \
        == "coingecko:polygon-ecosystem-token"
    # symbole inconnu → pas de prix llama natif (fallback exchange_rate)
    assert crypto._llama_native_key("ethereum", "???") is None


def test_refresh_owner_commits_integration(tmp_path, monkeypatch):
    """Rafraîchissement automatique (auto_loop → refresh_owner) : l'étape
    d'intégration (valorisations source='cw') doit être validée. Avant le
    correctif, la connexion était fermée sans commit : la valeur du compte
    restait figée au dernier rafraîchissement manuel."""
    db = tmp_path / "pat.db"
    c = sqlite3.connect(db)
    c.row_factory = sqlite3.Row
    schema_data(c)
    wid = _wallet(c)
    c.execute("INSERT INTO accounts (id, owner, name, asset_class, valuation_mode)"
              " VALUES (42, 'alice', 'Ledger (non-custodial)', 'crypto', 'auto')")
    c.execute("UPDATE cw_wallets SET account_id=42 WHERE id=?", (wid,))
    c.commit()
    c.close()

    def fake_refresh_wallet(conn, owner, wallet_id, full=True):
        # comme refresh_integration : écrit sans commit
        conn.execute("INSERT INTO valuations (account_id, val_date, value, source)"
                     " VALUES (42, ?, 1234.5, 'cw')", (TODAY.isoformat(),))
        return {"wallet": wallet_id, "ok": True}

    monkeypatch.setattr(crypto, "refresh_wallet", fake_refresh_wallet)
    for kw in ({}, {"wallet_id": wid}):
        assert crypto.refresh_owner(str(db), "alice", **kw)["ok"] is not False
    c = sqlite3.connect(db)
    n = c.execute("SELECT COUNT(*) FROM valuations WHERE account_id=42 AND source='cw'").fetchone()[0]
    c.close()
    assert n == 2


def test_local_date_of_utc_timestamp(monkeypatch):
    import time
    monkeypatch.setenv("TZ", "Europe/Paris")
    time.tzset()
    try:
        assert crypto.local_date_of("2026-12-20T23:30:00Z") == "2026-12-21"
        assert crypto.local_date_of("2026-07-20T21:59:00Z") == "2026-07-20"
        assert crypto.local_date_of("") == ""
        assert crypto.local_date_of(None) == ""
    finally:
        monkeypatch.undo()
        time.tzset()


def test_ensure_fx_usd_refreshes_stale_rate(monkeypatch):
    """2026.12.038 : un taux USD vieux de plusieurs semaines déclenche un
    fetch BCE (avant : n'importe quel taux suffisait → valeur EUR figée)."""
    from src import fx
    c = _conn()
    c.execute("INSERT INTO fx_rates (ccy, rate_date, rate, source)"
              " VALUES ('USD','2026-09-30',1.16,'ecb')")
    calls = []

    def fake_fetch(ua):
        calls.append(1)
        return [("USD", "2026-12-18", 1.05)]
    monkeypatch.setattr(fx, "fetch_daily", fake_fetch)
    today = datetime.date(2026, 12, 21)
    assert crypto._ensure_fx_usd(c, today) is True
    assert calls == [1]
    assert fx.lookup(c, "USD", today.isoformat())["rate"] == 1.05
    # taux de vendredi un lundi : récent, pas de nouvel appel
    assert crypto._ensure_fx_usd(c, today) is True
    assert calls == [1]


def test_ensure_fx_usd_keeps_old_rate_when_ecb_down(monkeypatch):
    from src import fx
    c = _conn()
    c.execute("INSERT INTO fx_rates (ccy, rate_date, rate, source)"
              " VALUES ('USD','2026-09-30',1.16,'ecb')")

    def boom(ua):
        raise OSError("down")
    monkeypatch.setattr(fx, "fetch_daily", boom)
    assert crypto._ensure_fx_usd(c, datetime.date(2026, 12, 21)) is True
    c2 = _conn()
    assert crypto._ensure_fx_usd(c2, datetime.date(2026, 12, 21)) is False


def test_refresh_wallet_keeps_tokens_of_failed_chains(monkeypatch):
    """2026.12.039 : une chaîne en erreur (403 Cloudflare, DNS…) n'est pas
    vide — ses jetons du scan précédent sont gardés, la valeur ne tombe pas à 0."""
    c = _conn()
    wid = _wallet(c)
    c.execute("INSERT INTO cw_scans (wallet_id, owner, scanned_at, chain, symbol, name,"
              " category, token_addr, balance, usd_price, usd_value) VALUES"
              " (?, 'alice', '2026-12-01T00:00:00Z', 'ethereum', 'USDC', 'USD Coin',"
              " 'stable', '0xa0b8', 1000, 1, 1000),"
              " (?, 'alice', '2026-12-01T00:00:00Z', 'base', 'ETH', 'Ether',"
              " 'wallet', '', 0.1, 3000, 300)", (wid, wid))
    c.execute("UPDATE cw_wallets SET last_value_usd=1300 WHERE id=?", (wid,))
    c.commit()
    seen = {}

    def fake_scan(addr, fallback=None):
        return {"address": addr, "total_usd": 0.0, "tokens": [], "token_count": 0,
                "chain_count": 0, "chains": {},
                "errors": [{"chain": "ethereum", "error": "réponse vide"}]}
    monkeypatch.setattr(crypto, "scan_portfolio", fake_scan)
    monkeypatch.setattr(crypto, "fetch_transfers", lambda *a, **k: {})
    monkeypatch.setattr(crypto, "fetch_native_movements", lambda *a, **k: {})
    monkeypatch.setattr(crypto, "fetch_prices_and_enrich", lambda *a, **k: {})
    monkeypatch.setattr(crypto, "refresh_integration", lambda *a, **k: {"ok": True})

    def fake_rebuild(conn, owner, wallet_id, items):
        seen["items"] = items
        return {}
    monkeypatch.setattr(crypto, "rebuild_wallet_series", fake_rebuild)

    rep = crypto.refresh_wallet(c, "alice", wid)
    assert rep["scan"]["kept_from_previous"] == 1
    w = c.execute("SELECT last_value_usd, scan_errors FROM cw_wallets WHERE id=?",
                  (wid,)).fetchone()
    # ethereum en erreur : USDC gardé ; base a répondu « vide » : ETH retiré
    assert w["last_value_usd"] == 1000 and w["scan_errors"] == "ethereum"
    rows = c.execute("SELECT chain, symbol FROM cw_scans WHERE wallet_id=?", (wid,)).fetchall()
    assert [(r["chain"], r["symbol"]) for r in rows] == [("ethereum", "USDC")]
    assert [t["symbol"] for t in seen["items"]] == ["USDC"]
    ov = crypto.wallets_rows(c, ["alice"])[0]
    assert ov["scan_errors"] == ["ethereum"]


def test_refresh_wallet_all_chains_failed_keeps_last_value(monkeypatch):
    c = _conn()
    wid = _wallet(c)
    c.execute("UPDATE cw_wallets SET last_value_usd=500 WHERE id=?", (wid,))
    c.commit()
    monkeypatch.setattr(crypto, "scan_portfolio", lambda a, fallback=None: {
        "address": a, "total_usd": 0.0, "tokens": [], "token_count": 0, "chain_count": 0,
        "chains": {}, "errors": [{"chain": ch, "error": "x"} for ch in crypto.CHAINS]})
    for f in ("fetch_transfers", "fetch_native_movements", "fetch_prices_and_enrich",
              "rebuild_wallet_series"):
        monkeypatch.setattr(crypto, f, lambda *a, **k: {})
    monkeypatch.setattr(crypto, "refresh_integration", lambda *a, **k: {"ok": True})
    crypto.refresh_wallet(c, "alice", wid)
    assert c.execute("SELECT last_value_usd FROM cw_wallets WHERE id=?",
                     (wid,)).fetchone()[0] == 500


def test_rpc_scan_chain_native_and_known_tokens(monkeypatch):
    """2026.12.040 : repli nœud public — natif + balanceOf des jetons connus."""
    addr = "0x" + "ab" * 20
    usdc, spam, empty = "0x" + "a0" * 20, "0x" + "c1" * 20, "0x" + "d2" * 20
    calls = []

    def fake_rpc(urls, method, params, timeout=12.0):
        calls.append((method, params[0] if method == "eth_call" else None))
        if method == "eth_getBalance":
            return hex(2 * 10 ** 17)
        to, data = params[0]["to"], params[0]["data"]
        if data == crypto._SEL_DECIMALS:
            return hex(6)
        assert data.startswith(crypto._SEL_BALANCE_OF) and data.endswith("ab" * 20)
        return hex(1500 * 10 ** 6) if to == usdc else "0x0"
    monkeypatch.setattr(crypto, "_rpc_call", fake_rpc)
    r = crypto.rpc_scan_chain("ethereum", addr, [
        {"token_addr": usdc, "token_symbol": "USDC", "token_name": "USD Coin"},
        {"token_addr": empty, "token_symbol": "DAI"},
        {"token_addr": "pas-une-adresse", "token_symbol": "X"}])
    assert r["error"] is None
    assert [(t["symbol"], t["decimals"], t["balance_raw"]) for t in r["tokens"]] == [
        ("ETH", 18, str(2 * 10 ** 17)), ("USDC", 6, str(1500 * 10 ** 6))]
    assert crypto.rpc_scan_chain("zora", addr, [])["error"]


def test_scan_portfolio_uses_fallback_for_failed_chains(monkeypatch):
    def fake_scan_chain(chain, host, address):
        if chain == "ethereum":
            return {"chain": chain, "tokens": [], "error": "réponse vide"}
        return {"chain": chain, "tokens": [], "error": None}
    monkeypatch.setattr(crypto, "_scan_chain", fake_scan_chain)
    monkeypatch.setattr(crypto, "_fetch_defillama_current_prices", lambda q: {})

    def fb(chain, address):
        return {"chain": chain, "error": None, "tokens": [{
            "name": "USD Coin", "symbol": "USDC", "decimals": 6,
            "balance_raw": str(25 * 10 ** 6), "usd_price": 1.0, "type": "ERC-20",
            "contract_address": "0x" + "a0" * 20, "category": "wallet", "chain": chain}]}
    r = crypto.scan_portfolio("0x" + "ab" * 20, fallback=fb)
    assert r["errors"] == [] and r["via_rpc"] == ["ethereum"]
    assert r["total_usd"] == 25 and r["tokens"][0]["symbol"] == "USDC"
    # sans repli : l'erreur reste
    r = crypto.scan_portfolio("0x" + "ab" * 20)
    assert r["errors"] == [{"chain": "ethereum", "error": "réponse vide"}]
