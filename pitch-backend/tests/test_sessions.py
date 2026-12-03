"""sc-84: logout revokes the session; refresh rotation is atomic with reuse detection."""
from __future__ import annotations

import asyncio

from tests.helpers import data


async def _login(client, phone="+923008880000"):
    code = data(await client.post("/api/v1/auth/request-otp", json={"phone": phone}))["debug_otp"]
    return data(await client.post("/api/v1/auth/verify-otp", json={"phone": phone, "otp": code}))


async def test_logout_revokes_refresh_and_push_token(client, db):
    login = await _login(client)
    headers = {"Authorization": f"Bearer {login['access_token']}"}
    data(await client.patch("/api/v1/users/me", json={"fcm_token": "ExponentPushToken[x]"}, headers=headers))

    r = await client.post("/api/v1/auth/logout", headers={**headers, "X-Refresh-Token": login["refresh_token"]})
    assert r.status_code == 200
    r = await client.post("/api/v1/auth/refresh", json={"refresh_token": login["refresh_token"]})
    assert r.status_code == 401
    user = await db.users.find_one({"phone": "+923008880000"})
    assert user["fcm_token"] is None


async def test_parallel_refresh_only_one_wins(client):
    login = await _login(client)
    results = await asyncio.gather(
        *[client.post("/api/v1/auth/refresh", json={"refresh_token": login["refresh_token"]}) for _ in range(10)]
    )
    assert sorted(r.status_code for r in results).count(200) == 1


async def test_reused_refresh_token_revokes_all_sessions(client, db):
    from datetime import timedelta

    from app.core.security import hash_secret, utcnow

    login = await _login(client)
    rotated = data(await client.post("/api/v1/auth/refresh", json={"refresh_token": login["refresh_token"]}))
    # Replay right away (app retrying after a lost response): refused, nothing else revoked.
    assert (await client.post("/api/v1/auth/refresh", json={"refresh_token": login["refresh_token"]})).status_code == 401
    newer = data(await client.post("/api/v1/auth/refresh", json={"refresh_token": rotated["refresh_token"]}))
    # Replay long after rotation (stolen token): every session ends.
    await db.refresh_tokens.update_one(
        {"token_hash": hash_secret(login["refresh_token"])}, {"$set": {"rotated_at": utcnow() - timedelta(hours=1)}}
    )
    assert (await client.post("/api/v1/auth/refresh", json={"refresh_token": login["refresh_token"]})).status_code == 401
    assert (await client.post("/api/v1/auth/refresh", json={"refresh_token": newer["refresh_token"]})).status_code == 401


async def test_logout_with_expired_access_token(client, db):
    login = await _login(client, "+923008880001")
    headers = {"Authorization": f"Bearer {login['access_token']}"}
    data(await client.patch("/api/v1/users/me", json={"fcm_token": "ExponentPushToken[y]"}, headers=headers))
    r = await client.post(
        "/api/v1/auth/logout",
        headers={"Authorization": "Bearer expired.or.garbage", "X-Refresh-Token": login["refresh_token"]},
    )
    assert r.status_code == 200
    assert (await client.post("/api/v1/auth/refresh", json={"refresh_token": login["refresh_token"]})).status_code == 401
    assert (await db.users.find_one({"phone": "+923008880001"}))["fcm_token"] is None


async def test_logout_without_any_credentials_is_401(client):
    assert (await client.post("/api/v1/auth/logout")).status_code == 401
