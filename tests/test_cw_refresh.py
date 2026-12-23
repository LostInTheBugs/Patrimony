"""Rafraîchissement manuel des wallets : l'application continue de répondre
pendant les appels réseau, pour un compte standard comme pour un coffre."""
import asyncio
import threading

import httpx
import pytest
from fastapi.testclient import TestClient

from tests.test_app import (  # noqa: F401 (fixture autouse)
    DEK, PWD, _clean_state, _login, _make_member, app, vault)
from src import crypto
from src.security import COOKIE

ADDR = "0x" + "ab" * 20


def _client(username: str, mode: str) -> TestClient:
    admin_c = TestClient(app.app)
    _login(admin_c, "admin", "admin-test-2026")
    _make_member(admin_c, username, mode=mode)
    c = TestClient(app.app)
    _login(c, username, PWD)
    assert c.post("/api/auth/password", json={"current": PWD, "new": PWD}).status_code == 200
    if mode == "protected":
        assert c.post("/api/vault/init", json={
            "salt": "c2FsdA==", "wrapped": "d3JhcHBlZA==", "dek": DEK}).status_code == 200
    return c


def _fake_refresh(started=None, go=None, seen=None):
    def fake(conn, owner, wid, full=True):
        if started is None:
            return {"wallet": wid, "ok": True}
        started.set()
        seen.append(go.wait(10))
        day = crypto.now_iso()[:10]
        conn.execute(
            "INSERT INTO cw_transfers (wallet_id, owner, tx_hash, chain, direction,"
            " token_symbol, amount) VALUES (?,?,'0x1','ethereum','in','ETH',1)", (wid, owner))
        conn.execute("INSERT INTO cw_history (wallet_id, owner, date, value_usd, cost_usd)"
                     " VALUES (?,?,?,110,55)", (wid, owner, day))
        conn.execute("INSERT OR REPLACE INTO fx_rates (ccy, rate_date, rate) VALUES ('USD',?,1.1)",
                     (day,))
        conn.execute("UPDATE cw_wallets SET last_value_usd=110, last_cost_usd=55,"
                     " last_refresh=? WHERE id=?", (crypto.now_iso(), wid))
        crypto.refresh_integration(conn, owner)
        return {"wallet": wid, "ok": True}
    return fake


@pytest.mark.parametrize("mode", ["standard", "protected"])
def test_app_answers_during_refresh(monkeypatch, mode):
    user = f"cwr-{mode[:4]}"
    c = _client(user, mode)
    monkeypatch.setattr(crypto, "refresh_wallet", _fake_refresh())
    r = c.post("/api/cw/wallets", json={"label": "Ledger", "address": ADDR})
    assert r.status_code == 200, r.text
    wid = r.json()["wallet"]

    started, go, seen = threading.Event(), threading.Event(), []
    monkeypatch.setattr(crypto, "refresh_wallet", _fake_refresh(started, go, seen))

    async def scenario():
        async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app.app), base_url="http://testserver",
                cookies={COOKIE: c.cookies[COOKIE]}, timeout=30) as ac:
            task = asyncio.create_task(ac.post("/api/cw/refresh", json={}))
            while not started.is_set():
                await asyncio.sleep(0.01)
            # lecture et écriture servies pendant le rafraîchissement
            st = await ac.get("/api/cw/refresh/status")
            add = await ac.post("/api/accounts", json={
                "name": "Livret", "asset_class": "epargne", "cost_basis": 10,
                "initial_value": 10})
            busy = await ac.post("/api/cw/refresh", json={})
            dele = await ac.delete(f"/api/cw/wallets/{wid}")
            go.set()
            return st, add, busy, dele, await task

    st, add, busy, dele, res = asyncio.run(scenario())
    assert seen == [True], "l'application était bloquée pendant le rafraîchissement"
    assert st.status_code == 200 and add.status_code == 200, add.text
    assert busy.status_code == 409 and dele.status_code == 409
    assert res.status_code == 200, res.text
    assert crypto.STATE[user]["state"] == "idle"

    if mode == "protected":  # le résultat est bien dans le coffre chiffré
        c.post("/api/auth/logout")
        assert user not in vault.VAULTS
        _login(c, user, PWD)
        assert c.post("/api/vault/open", json={"dek": DEK}).status_code == 200
    accs = {a["name"]: a for a in c.get("/api/accounts").json()["accounts"]}
    assert set(accs) == {"Livret", "Ledger (non-custodial)"}
    assert accs["Ledger (non-custodial)"]["cost_basis"] == pytest.approx(50)
    w = c.get("/api/cw/wallets").json()["wallets"][0]
    assert w["last_value_usd"] == 110


def test_vault_locked_during_refresh(monkeypatch):
    c = _client("cwr-lock", "protected")
    monkeypatch.setattr(crypto, "refresh_wallet", _fake_refresh())
    assert c.post("/api/cw/wallets", json={"label": "L", "address": ADDR}).status_code == 200

    def lock(conn, owner, wid, full=True):
        vault.unregister(owner)
        return {"ok": True}

    monkeypatch.setattr(crypto, "refresh_wallet", lock)
    r = c.post("/api/cw/refresh", json={})
    assert r.status_code == 403 and r.json()["code"] == "vault_locked"
    assert not crypto.refresh_busy("cwr-lock")


def test_refresh_error_releases(monkeypatch):
    c = _client("cwr-err", "standard")
    monkeypatch.setattr(crypto, "refresh_wallet", _fake_refresh())
    assert c.post("/api/cw/wallets", json={"label": "L", "address": ADDR}).status_code == 200

    def boom(*a, **k):
        raise RuntimeError("réseau")

    monkeypatch.setattr(crypto, "refresh_wallet", boom)
    assert c.post("/api/cw/refresh", json={}).status_code == 500
    assert not crypto.refresh_busy("cwr-err")
    assert c.post("/api/cw/refresh", json={"wallet_id": "x"}).status_code == 400
