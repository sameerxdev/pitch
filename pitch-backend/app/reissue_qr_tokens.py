"""Re-sign gate QR tokens for bookings that can still be checked in.

QR tokens are now signed with QR_SECRET and carry an expiry. Tokens issued
before that change (signed with JWT_SECRET, no expiry) no longer verify, so run
this once after deploying it:

    docker compose exec api python -m app.reissue_qr_tokens

It updates `qr_token` / `qr_code` on every `confirmed` booking; the app shows
the new code the next time the booking is loaded. Safe to re-run.
"""
from __future__ import annotations

import asyncio

from motor.motor_asyncio import AsyncIOMotorClient

from app.core.config import settings
from app.services.booking_service import issue_qr_token


async def main() -> None:
    client = AsyncIOMotorClient(settings.MONGO_URI)
    db = client[settings.MONGO_DB]
    updated = 0
    async for booking in db.bookings.find({"status": "confirmed"}):
        token = issue_qr_token(booking)
        await db.bookings.update_one({"_id": booking["_id"]}, {"$set": {"qr_token": token, "qr_code": token}})
        updated += 1
    print(f"Re-issued QR tokens for {updated} confirmed booking(s).")
    client.close()


if __name__ == "__main__":
    asyncio.run(main())
