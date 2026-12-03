from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Optional

from bson import ObjectId
from motor.motor_asyncio import AsyncIOMotorDatabase
from pymongo.errors import DuplicateKeyError

from app.core.config import settings
from app.core.exceptions import business_rule, conflict, not_found, validation_error
from app.core.security import utcnow
from app.core.timeutils import now_pkt, today_pkt
from app.schemas.slot import ApplySlotsBody, UpdateSlotBody
from app.services.serializers import slot_to_out
from app.utils.ids import to_oid


def _parse_date(value: str) -> date:
    return datetime.strptime(value, "%Y-%m-%d").date()


async def list_slots(
    db: AsyncIOMotorDatabase,
    ground_id: str,
    *,
    date_str: Optional[str] = None,
    from_date: Optional[str] = None,
    to_date: Optional[str] = None,
    player_window: bool = False,
) -> list[dict]:
    gid = to_oid(ground_id)
    filt: dict = {"ground_id": gid}
    if date_str:
        filt["date"] = date_str
    elif from_date and to_date:
        filt["date"] = {"$gte": from_date, "$lte": to_date}
    elif from_date:
        filt["date"] = {"$gte": from_date}

    if player_window:
        today = today_pkt()
        window_end = today + timedelta(days=settings.PLAYER_MAX_BOOKING_DAYS_AHEAD)
        existing_dates = filt.get("date")
        constraint = {"$gte": today.isoformat(), "$lte": window_end.isoformat()}
        if isinstance(existing_dates, dict):
            constraint["$gte"] = max(constraint["$gte"], existing_dates.get("$gte", constraint["$gte"]))
            if "$lte" in existing_dates:
                constraint["$lte"] = min(constraint["$lte"], existing_dates["$lte"])
            filt["date"] = constraint
        elif isinstance(existing_dates, str):
            if not (constraint["$gte"] <= existing_dates <= constraint["$lte"]):
                return []
            # keep equality
        else:
            filt["date"] = constraint

    cursor = db.slots.find(filt).sort([("date", 1), ("start_hour", 1)])
    docs = [d async for d in cursor]
    if player_window:
        # Players never see today's slots that have already started (Pakistan time).
        now = now_pkt()
        today_str = now.date().isoformat()
        docs = [d for d in docs if not (d["date"] == today_str and d["start_hour"] <= now.hour)]
    return [slot_to_out(d) for d in docs]


async def update_slot(
    db: AsyncIOMotorDatabase,
    ground_id: str,
    slot_id: str,
    body: UpdateSlotBody,
) -> dict:
    slot = await db.slots.find_one({"_id": to_oid(slot_id), "ground_id": to_oid(ground_id)})
    if not slot:
        raise not_found("Slot not found.")
    update = {}
    if body.status is not None and body.status != slot.get("status"):
        if slot.get("status") == "booked":
            raise business_rule("SLOT_BOOKED", "Cannot change status of a booked slot.")
        if slot.get("status") == "on_hold":
            # A player is paying for it right now; releasing it would let a second
            # player hold (and pay for) the same slot.
            raise business_rule("SLOT_ON_HOLD", "A player is holding this slot. Try again in a few minutes.")
        update["status"] = body.status
    if body.price is not None:
        update["price"] = body.price
    if not update:
        return slot_to_out(slot)
    update["updated_at"] = utcnow()
    # Conditional on the status we read, so a hold that lands in between isn't overwritten.
    result = await db.slots.update_one({"_id": slot["_id"], "status": slot.get("status")}, {"$set": update})
    if result.matched_count == 0:
        raise conflict("SLOT_CHANGED", "This slot was just booked or held. Refresh and try again.")
    slot = await db.slots.find_one({"_id": slot["_id"]})
    return slot_to_out(slot)


async def apply_slots(
    db: AsyncIOMotorDatabase,
    ground_id: str,
    body: ApplySlotsBody,
) -> dict:
    gid = to_oid(ground_id)
    today = today_pkt()
    from_d = _parse_date(body.from_date)
    to_d = _parse_date(body.to_date)
    if to_d < from_d:
        raise validation_error("to_date must be >= from_date.")
    if from_d < today:
        raise business_rule("PAST_DATE", "from_date must be today or later.")
    span = (to_d - from_d).days + 1
    if span > 90:
        raise business_rule("RANGE_TOO_LARGE", "Maximum range span is 90 days.")
    if not body.slots:
        raise validation_error("At least one slot template is required.")

    days_affected = 0
    total_upserted = 0
    skipped: list[dict] = []
    now = utcnow()
    cur = from_d
    while cur <= to_d:
        date_str = cur.isoformat()
        days_affected += 1
        day_slots = await db.slots.find({"ground_id": gid, "date": date_str}).to_list(length=48)
        for tpl in body.slots:
            clash = next(
                (
                    s for s in day_slots
                    if s["start_hour"] != tpl.start_hour
                    and tpl.start_hour < s["end_hour"]
                    and tpl.end_hour > s["start_hour"]
                ),
                None,
            )
            if clash:
                skipped.append({
                    "date": date_str,
                    "start_hour": tpl.start_hour,
                    "end_hour": tpl.end_hour,
                    "reason": "overlap",
                    "conflict_start_hour": clash["start_hour"],
                    "conflict_end_hour": clash["end_hour"],
                })
                continue
            hours = tpl.end_hour - tpl.start_hour
            default_rate = body.hourly_rate_night if tpl.rate_type == "night" else body.hourly_rate_day
            price = tpl.price if tpl.price is not None else hours * default_rate
            existing = await db.slots.find_one(
                {"ground_id": gid, "date": date_str, "start_hour": tpl.start_hour}
            )
            if existing and existing.get("status") in ("booked", "on_hold"):
                # do not overwrite booked/on_hold; skip
                skipped.append({
                    "date": date_str,
                    "start_hour": tpl.start_hour,
                    "end_hour": tpl.end_hour,
                    "reason": existing["status"],
                    "conflict_start_hour": existing["start_hour"],
                    "conflict_end_hour": existing["end_hour"],
                })
                continue
            doc = {
                "ground_id": gid,
                "date": date_str,
                "start_hour": tpl.start_hour,
                "end_hour": tpl.end_hour,
                "rate_type": tpl.rate_type,
                "price": price,
                "updated_at": now,
            }
            # Never touch a slot that is (or just became) held or booked: the filter
            # excludes them, and an upsert colliding with one hits the unique index.
            try:
                await db.slots.update_one(
                    {
                        "ground_id": gid,
                        "date": date_str,
                        "start_hour": tpl.start_hour,
                        "status": {"$nin": ["booked", "on_hold"]},
                    },
                    {
                        "$set": doc,
                        "$setOnInsert": {"status": "available", "hold_expires_at": None, "created_at": now},
                    },
                    upsert=True,
                )
            except DuplicateKeyError:
                skipped.append({
                    "date": date_str,
                    "start_hour": tpl.start_hour,
                    "end_hour": tpl.end_hour,
                    "reason": "on_hold",
                    "conflict_start_hour": tpl.start_hour,
                    "conflict_end_hour": tpl.end_hour,
                })
                continue
            total_upserted += 1
            day_slots = [s for s in day_slots if s["start_hour"] != tpl.start_hour]
            day_slots.append({"start_hour": tpl.start_hour, "end_hour": tpl.end_hour})
        cur = cur + timedelta(days=1)
    return {
        "days_affected": days_affected,
        "slots_per_day": len(body.slots),
        "total_slots_upserted": total_upserted,
        "skipped": skipped,
    }


async def release_expired_holds(db: AsyncIOMotorDatabase) -> int:
    """Release any on_hold slots whose hold_expires_at has passed; cancel the associated bookings."""
    now = utcnow()
    expired_cancel = {"$set": {"status": "cancelled", "cancelled_at": now, "cancellation_reason": "Hold expired"}}
    expired = db.slots.find(
        {"status": "on_hold", "hold_expires_at": {"$lt": now}}
    )
    released = 0
    async for slot in expired:
        result = await db.slots.update_one(
            {"_id": slot["_id"], "status": "on_hold", "hold_expires_at": {"$lt": now}},
            {"$set": {"status": "available", "hold_expires_at": None, "active_booking_id": None}},
        )
        if result.modified_count == 0:
            continue  # paid or released concurrently
        if slot.get("active_booking_id"):
            await db.bookings.update_one({"_id": slot["active_booking_id"], "status": "on_hold"}, expired_cancel)
        else:  # holds created before active_booking_id existed
            await db.bookings.update_many({"slot_id": slot["_id"], "status": "on_hold"}, expired_cancel)
        released += 1
    # Any hold left behind without its slot (shouldn't happen, but never let a
    # stale hold stay payable forever).
    await db.bookings.update_many({"status": "on_hold", "hold_expires_at": {"$lt": now}}, expired_cancel)
    return released
