"""Request body size limit (pure ASGI, so it also covers multipart uploads).

Requests that declare a Content-Length over the limit are refused before any
of the body is read; chunked requests are cut off as soon as they pass it.
The reverse proxy should enforce the same limit (client_max_body_size).
"""
from __future__ import annotations

import json


class _BodyTooLarge(Exception):
    pass


def _payload(limit: int) -> bytes:
    return json.dumps(
        {
            "data": None,
            "error": {
                "code": "PAYLOAD_TOO_LARGE",
                "message": f"Request body is larger than {limit // (1024 * 1024)} MB.",
                "details": None,
            },
        }
    ).encode()


class BodySizeLimitMiddleware:
    def __init__(self, app, max_bytes: int):
        self.app = app
        self.max_bytes = max_bytes

    async def _reject(self, send) -> None:
        body = _payload(self.max_bytes)
        await send(
            {
                "type": "http.response.start",
                "status": 413,
                "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())],
            }
        )
        await send({"type": "http.response.body", "body": body})

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        for name, value in scope.get("headers", []):
            if name == b"content-length":
                try:
                    declared = int(value)
                except ValueError:
                    declared = 0
                if declared > self.max_bytes:
                    await self._reject(send)
                    return

        received = 0
        exceeded = False
        replaced = False

        async def limited_receive():
            nonlocal received, exceeded
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_bytes:
                    exceeded = True
                    raise _BodyTooLarge()
            return message

        async def guarded_send(message):
            # FastAPI turns any error while parsing a form into its own 400, so once
            # the limit has tripped, swap whatever the app answers for our 413.
            nonlocal replaced
            if exceeded:
                if not replaced and message["type"] == "http.response.start":
                    replaced = True
                    await self._reject(send)
                return
            await send(message)

        try:
            await self.app(scope, limited_receive, guarded_send)
        except _BodyTooLarge:
            if not replaced:
                replaced = True
                await self._reject(send)


class NoSniffMiddleware:
    """Adds X-Content-Type-Options: nosniff to every response (incl. /media files)."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_header(message):
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                headers.append((b"x-content-type-options", b"nosniff"))
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_with_header)
