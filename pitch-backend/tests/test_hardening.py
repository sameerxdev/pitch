"""Security headers, docs exposure and other hardening (sc-85, sc-89)."""
from __future__ import annotations

from tests.conftest import auth


async def test_security_headers(client):
    r = await client.get("/health")
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["x-frame-options"] == "DENY"
    assert r.headers["referrer-policy"] == "no-referrer"


def test_docs_disabled_outside_development(monkeypatch):
    import importlib

    import app.main as main
    from app.core.config import settings

    monkeypatch.setattr(type(settings), "is_development", property(lambda self: False))
    try:
        reloaded = importlib.reload(main)
        assert reloaded.app.docs_url is None and reloaded.app.openapi_url is None
    finally:
        monkeypatch.undo()
        importlib.reload(main)


async def test_hidden_ground_slots_and_reviews_404(client, factory):
    owner = await factory.user("ground_owner")
    player = await factory.user()
    for status in ("pending_verification", "suspended", "inactive"):
        ground = await factory.ground(owner, status=status)
        await factory.slot(ground)
        for path in ("slots", "reviews", ""):
            r = await client.get(f"/api/v1/grounds/{ground['_id']}/{path}".rstrip("/"), headers=auth(player))
            assert r.status_code == 404, (status, path)


async def test_bad_token_message_is_generic(client):
    r = await client.get("/api/v1/users/me", headers={"Authorization": "Bearer not-a-jwt"})
    assert r.status_code == 401
    assert r.json()["error"]["message"] == "Invalid or expired token."


async def test_invalid_id_not_echoed(client, factory):
    player = await factory.user()
    r = await client.get("/api/v1/bookings/<script>", headers=auth(player))
    assert r.status_code == 400
    assert "script" not in r.text


def test_production_refuses_dev_settings():
    import pytest

    from app.core.config import Settings

    base = dict(APP_ENV="production", JWT_SECRET="a" * 40, QR_SECRET="b" * 40,
                AUTH_BYPASS_OTP=False, OTP_DEBUG=False, SMS_PROVIDER="smsgate")
    Settings(**base)  # ok
    for bad in ({"SMS_PROVIDER": "console"}, {"AUTH_BYPASS_OTP": True}, {"OTP_DEBUG": True}):
        with pytest.raises(ValueError):
            Settings(**{**base, **bad})
