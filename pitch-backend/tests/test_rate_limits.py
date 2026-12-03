"""sc-83: rate limits and abuse controls."""
from __future__ import annotations

import pytest

from app.core.config import settings
from tests.conftest import auth
from tests.helpers import data, error_code


@pytest.fixture
def limits_on(monkeypatch):
    monkeypatch.setattr(settings, "RATE_LIMIT_ENABLED", True)
    monkeypatch.setattr(settings, "OTP_RESEND_COOLDOWN_SECONDS", 0)
    monkeypatch.setattr(settings, "OTP_MAX_REQUESTS_PER_HOUR", 100)


async def test_request_otp_per_ip(client, limits_on, monkeypatch):
    monkeypatch.setattr(settings, "OTP_REQUESTS_PER_IP", 3)
    codes = []
    for i in range(5):
        r = await client.post("/api/v1/auth/request-otp", json={"phone": f"+92300555000{i}"})
        codes.append(r.status_code)
    assert codes == [200, 200, 200, 429, 429]
    assert r.headers["Retry-After"]
    assert error_code(r) == "RATE_LIMITED"


async def test_daily_sms_cap(client, limits_on, monkeypatch):
    monkeypatch.setattr(settings, "OTP_REQUESTS_PER_IP", 100)
    monkeypatch.setattr(settings, "OTP_DAILY_SMS_CAP", 2)
    statuses = [
        (await client.post("/api/v1/auth/request-otp", json={"phone": f"+92300666000{i}"})).status_code
        for i in range(3)
    ]
    assert statuses == [200, 200, 429]


async def test_wrong_guesses_cannot_lock_out_the_owner(client, limits_on):
    """An attacker's wrong guesses (no code requested) must not block the real owner."""
    phone = "+923007770000"
    for _ in range(15):
        await client.post("/api/v1/auth/verify-otp", json={"phone": phone, "otp": "000000"})
    code = data(await client.post("/api/v1/auth/request-otp", json={"phone": phone}))["debug_otp"]
    r = await client.post("/api/v1/auth/verify-otp", json={"phone": phone, "otp": code},
                          headers={"X-Forwarded-For": "ignored"})
    assert r.status_code == 200, r.text


async def test_request_otp_per_ip_daily(client, limits_on, monkeypatch):
    monkeypatch.setattr(settings, "OTP_REQUESTS_PER_IP", 100)
    monkeypatch.setattr(settings, "OTP_REQUESTS_PER_IP_PER_DAY", 3)
    statuses = [
        (await client.post("/api/v1/auth/request-otp", json={"phone": f"+92300888000{i}"})).status_code
        for i in range(4)
    ]
    assert statuses == [200, 200, 200, 429]


async def test_forwarded_for_only_from_trusted_proxy(limits_on, monkeypatch):
    from starlette.requests import Request

    from app.core.ratelimit import client_ip

    def req(peer, xff):
        return Request({"type": "http", "client": (peer, 1), "headers": [(b"x-forwarded-for", xff.encode())]})

    monkeypatch.setattr(settings, "TRUSTED_PROXIES", "")
    assert client_ip(req("1.1.1.1", "9.9.9.9")) == "1.1.1.1"
    monkeypatch.setattr(settings, "TRUSTED_PROXIES", "10.0.0.1")
    assert client_ip(req("10.0.0.1", "6.6.6.6, 9.9.9.9")) == "9.9.9.9"
    assert client_ip(req("1.1.1.1", "9.9.9.9")) == "1.1.1.1"


async def test_active_hold_cap(client, factory, monkeypatch):
    monkeypatch.setattr(settings, "MAX_ACTIVE_HOLDS_PER_PLAYER", 2)
    owner = await factory.user("ground_owner")
    player = await factory.user()
    ground = await factory.ground(owner)
    slots = [await factory.slot(ground, start_hour=h) for h in (8, 9, 10)]
    rs = [
        await client.post(
            "/api/v1/bookings", json={"slot_id": str(s["_id"]), "ground_id": str(ground["_id"])}, headers=auth(player)
        )
        for s in slots
    ]
    assert [r.status_code for r in rs] == [200, 200, 422]
    assert error_code(rs[2]) == "TOO_MANY_HOLDS"


async def test_booking_rate_per_user(client, factory, limits_on, monkeypatch):
    monkeypatch.setattr(settings, "BOOKINGS_PER_USER_PER_HOUR", 2)
    owner = await factory.user("ground_owner")
    player = await factory.user()
    ground = await factory.ground(owner)
    slot = await factory.slot(ground)
    body = {"slot_id": str(slot["_id"]), "ground_id": str(ground["_id"])}
    statuses = [(await client.post("/api/v1/bookings", json=body, headers=auth(player))).status_code for _ in range(3)]
    assert statuses[2] == 429
