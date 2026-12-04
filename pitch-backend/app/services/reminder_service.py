"""'Your slot starts in 1 hour' reminders (sc-60).

Runs every minute from the job loop. A confirmed booking whose slot starts
(Pakistan time) within REMINDER_LEAD_MINUTES gets one push; `reminder_sent_at`
is claimed atomically first, so a reminder is never sent twice even if two
loops overlap.
"""
from __future__ import annotations

from datetime import timedelta

from pymongo.asynchronous.database import AsyncDatabase

from app.core.config import settings
from app.core.security import utcnow
from app.core.timeutils import slot_time, today_pkt
from app.services import notification_service


async def send_booking_reminders(db: AsyncDatabase) -> int:
    if settings.REMINDER_LEAD_MINUTES <= 0:
        return 0
    now = utcnow()
    horizon = now + timedelta(minutes=settings.REMINDER_LEAD_MINUTES)
    today = today_pkt()
    dates = [today.isoformat(), (today + timedelta(days=1)).isoformat()]
    sent = 0
    cursor = db.bookings.find(
        {"status": "confirmed", "slot_date": {"$in": dates}, "reminder_sent_at": None}
    )
    async for booking in cursor:
        start = slot_time(booking["slot_date"], booking["start_hour"])
        if not (now < start <= horizon):
            continue
        claimed = await db.bookings.update_one(
            {"_id": booking["_id"], "status": "confirmed", "reminder_sent_at": None},
            {"$set": {"reminder_sent_at": now}},
        )
        if claimed.modified_count:
            # Don't hold up the job loop (hold expiry) on Expo's response time.
            notification_service.notify_in_background(notification_service.notify_booking_reminder(db, booking))
            sent += 1
    return sent
