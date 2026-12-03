"""Security headers, docs exposure and other hardening (sc-85, sc-89)."""
from __future__ import annotations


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
