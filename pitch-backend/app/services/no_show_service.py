"""Close out bookings whose slot came and went without a check-in.

`no_show` is part of the booking status vocabulary but nothing produced it —
a confirmed booking the player never showed up for stayed `confirmed` forever,
which skews owner analytics and leaves the slot in `booked` indefinitely.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta

from motor.motor_asyncio import AsyncIOMotorDatabase

from app.core.security import utcnow
from app.core.timeutils import PKT, slot_time

logger = logging.getLogger(__name__)

# How long after the slot ends before a confirmed-but-unscanned booking is
# written off. Generous enough that a late manual check-in still wins.
NO_SHOW_GRACE_HOURS = 2


def _slot_end(booking: dict) -> datetime | None:
    # Slot hours are Pakistan time; end_hour of 24 means midnight of the following day.
    try:
        return slot_time(booking["slot_date"], booking["end_hour"])
    except (KeyError, TypeError, ValueError):
        return None


async def mark_missed_bookings(db: AsyncIOMotorDatabase) -> int:
    """Flip `confirmed` bookings past their slot end + grace window to `no_show`."""
    now = utcnow()
    cutoff_date = (now - timedelta(hours=NO_SHOW_GRACE_HOURS)).astimezone(PKT).date().isoformat()
    # Date-level prefilter keeps the scan small; the exact hour check follows.
    cursor = db.bookings.find({"status": "confirmed", "slot_date": {"$lte": cutoff_date}})

    marked = 0
    async for booking in cursor:
        end = _slot_end(booking)
        if end is None or now < end + timedelta(hours=NO_SHOW_GRACE_HOURS):
            continue
        result = await db.bookings.update_one(
            {"_id": booking["_id"], "status": "confirmed"},
            {"$set": {"status": "no_show", "updated_at": now}},
        )
        if result.modified_count:
            marked += 1
            # The slot is in the past, so releasing it back to `available`
            # would only make expired slots look bookable in listings.
    return marked
