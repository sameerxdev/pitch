"""Fixed-window rate limits stored in MongoDB (no extra infrastructure).

Each (scope, key, window) gets one counter document that expires on its own via
a TTL index. Limits are keyed by client IP, user id or phone, depending on the
endpoint (sc-83).

Client IP: request.client.host, unless that address is a trusted reverse proxy
(TRUSTED_PROXIES), in which case the right-most X-Forwarded-For entry that isn't
a trusted proxy is used. Never trust X-Forwarded-For from anyone else, or a
client could pick its own IP and dodge every limit.
"""
from __future__ import annotations

import logging
import math
from datetime import timedelta
from typing import Callable, Optional, Union

from fastapi import Depends, Request
from pymongo import ReturnDocument
from pymongo.asynchronous.database import AsyncDatabase

from app.core.config import settings
from app.core.database import get_db
from app.core.exceptions import too_many_requests
from app.core.security import utcnow

logger = logging.getLogger(__name__)


def client_ip(request: Request) -> str:
    peer = request.client.host if request.client else "unknown"
    trusted = settings.trusted_proxies_list
    if peer not in trusted:
        return peer
    forwarded = request.headers.get("x-forwarded-for", "")
    hops = [h.strip() for h in forwarded.split(",") if h.strip()]
    for hop in reversed(hops):
        if hop not in trusted:
            return hop
    return peer


async def hit(
    db: AsyncDatabase,
    scope: str,
    key: str,
    *,
    limit: int,
    window_seconds: int,
    message: str = "Too many requests. Please slow down and try again shortly.",
    code: str = "RATE_LIMITED",
) -> int:
    """Count one request; raise 429 once `limit` is exceeded within the window."""
    if not settings.RATE_LIMIT_ENABLED:
        return 0
    now = utcnow()
    bucket = math.floor(now.timestamp() / window_seconds)
    window_end = (bucket + 1) * window_seconds
    doc = await db.rate_limits.find_one_and_update(
        {"_id": f"{scope}:{key}:{window_seconds}:{bucket}"},
        {
            "$inc": {"count": 1},
            "$setOnInsert": {"expires_at": now + timedelta(seconds=window_end - now.timestamp() + 60)},
        },
        upsert=True,
        return_document=ReturnDocument.AFTER,
    )
    count = doc["count"]
    if count > limit:
        retry_after = max(1, int(window_end - now.timestamp()))
        if count == limit + 1:
            logger.warning("Rate limit reached: scope=%s key=%s limit=%d/%ds", scope, key, limit, window_seconds)
        raise too_many_requests(message, retry_after, code)
    return count


def _limit(value: Union[int, str]) -> int:
    # A str names a setting, read per request so it can be tuned via env.
    return int(getattr(settings, value)) if isinstance(value, str) else value


def limit_by_ip(scope: str, limit: Union[int, str], window_seconds: int) -> Callable:
    """Dependency: rate-limit an endpoint per client IP."""

    async def dep(request: Request, db: AsyncDatabase = Depends(get_db)) -> None:
        await hit(db, scope, client_ip(request), limit=_limit(limit), window_seconds=window_seconds)

    return dep


def limit_by_user(
    scope: str, limit: Union[int, str], window_seconds: int, user_dep: Optional[Callable] = None
) -> Callable:
    """Dependency: rate-limit an endpoint per authenticated user."""
    from app.core.dependencies import get_current_user

    async def dep(user: dict = Depends(user_dep or get_current_user), db: AsyncDatabase = Depends(get_db)) -> None:
        await hit(db, scope, str(user["_id"]), limit=_limit(limit), window_seconds=window_seconds)

    return dep
