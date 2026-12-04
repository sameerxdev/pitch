"""Account deletion (App Store / Play Store requirement, sc-55).

Deleting an account:
- cancels the user's upcoming bookings and frees their slots (paid advances are
  marked refunded, exactly like a player cancellation);
- ends manager assignments and pending invites;
- for ground owners, deactivates their grounds — refused while those grounds
  still have upcoming bookings, so players aren't left with dead bookings;
- scrubs personal data (name, city, push token, phone) from the account and
  from the user's bookings and reviews, and revokes every session.

The phone number is released, so signing up again with it creates a new,
empty account. Booking and review records stay (owners' revenue history and
ground ratings depend on them) but no longer identify the person.
"""
from __future__ import annotations

from pymongo.asynchronous.database import AsyncDatabase

from app.core.exceptions import business_rule
from app.core.security import utcnow
from app.core.timeutils import today_pkt

UPCOMING = ["on_hold", "confirmed"]
DELETED_NAME = "Deleted user"


async def _cancel_upcoming_bookings(db: AsyncDatabase, filt: dict, reason: str) -> int:
    now = utcnow()
    cancelled = 0
    async for booking in db.bookings.find({**filt, "status": {"$in": UPCOMING}, "slot_date": {"$gte": today_pkt().isoformat()}}):
        result = await db.bookings.update_one(
            {"_id": booking["_id"], "status": {"$in": UPCOMING}},
            {"$set": {"status": "cancelled", "cancelled_at": now, "cancellation_reason": reason, "updated_at": now}},
        )
        if not result.modified_count:
            continue
        cancelled += 1
        await db.slots.update_one(
            {
                "_id": booking["slot_id"],
                "status": {"$in": ["on_hold", "booked"]},
                "active_booking_id": {"$in": [booking["_id"], None]},
            },
            {"$set": {"status": "available", "hold_expires_at": None, "active_booking_id": None}},
        )
        await db.payments.update_many(
            {"booking_id": booking["_id"], "status": "completed"},
            {"$set": {"status": "refunded", "refunded_at": now}},
        )
    return cancelled


async def delete_account(db: AsyncDatabase, user: dict) -> None:
    uid = user["_id"]
    role = user.get("role")
    now = utcnow()

    if role == "admin":
        others = await db.users.count_documents({"role": "admin", "_id": {"$ne": uid}, "deleted_at": None})
        if not others:
            raise business_rule("LAST_ADMIN", "Make another user an admin before deleting the only admin account.")

    if role == "ground_owner":
        ground_ids = [g["_id"] async for g in db.grounds.find({"owner_id": uid}, {"_id": 1})]
        if ground_ids:
            upcoming = await db.bookings.count_documents(
                {
                    "ground_id": {"$in": ground_ids},
                    "status": {"$in": UPCOMING + ["arrived"]},
                    "slot_date": {"$gte": today_pkt().isoformat()},
                }
            )
            if upcoming:
                raise business_rule(
                    "OWNER_HAS_UPCOMING_BOOKINGS",
                    "Your grounds still have upcoming bookings. Pause the grounds and wait until they've been played, "
                    "or contact support.",
                    {"upcoming_bookings": upcoming},
                )
            await db.grounds.update_many(
                {"_id": {"$in": ground_ids}},
                {"$set": {"status": "inactive", "paused_by_owner": False, "owner_deleted_at": now, "updated_at": now}},
            )
            await db.manager_assignments.update_many(
                {"ground_id": {"$in": ground_ids}, "status": {"$in": ["pending", "active"]}},
                {"$set": {"status": "removed", "is_active": False, "removed_at": now}},
            )

    await _cancel_upcoming_bookings(db, {"player_id": uid}, "Account deleted")

    # Manager assignments and invites addressed to this person.
    await db.manager_assignments.update_many(
        {"$or": [{"manager_id": uid}, {"manager_phone": user.get("phone")}], "status": {"$in": ["pending", "active"]}},
        {"$set": {"status": "removed", "is_active": False, "removed_at": now}},
    )

    # Scrub personal data; release the phone number for a fresh sign-up.
    await db.users.update_one(
        {"_id": uid},
        {
            "$set": {
                "phone": f"deleted:{uid}",
                "full_name": None,
                "city": None,
                "fcm_token": None,
                "is_verified": False,
                "deleted_at": now,
                "updated_at": now,
            }
        },
    )
    await db.bookings.update_many({"player_id": uid}, {"$set": {"player_name": DELETED_NAME, "player_phone": None}})
    await db.reviews.update_many({"player_id": uid}, {"$set": {"player_name": DELETED_NAME}})
    await db.manager_assignments.update_many({"manager_id": uid}, {"$set": {"manager_phone": ""}})
    await db.refresh_tokens.delete_many({"user_id": uid})
    await db.otp_codes.delete_many({"phone": user.get("phone")})
