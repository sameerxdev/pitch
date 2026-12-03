from __future__ import annotations

import logging
from datetime import timezone
from typing import Optional

from bson import ObjectId
from pymongo.asynchronous.database import AsyncDatabase

from app.core.config import settings
from app.core.exceptions import AppError, business_rule, forbidden, not_found
from app.core.security import utcnow
from app.services import notification_service
from app.services.booking_service import get_booking, issue_qr_token
from app.services.serializers import payment_to_out
from app.utils.ids import to_oid

logger = logging.getLogger(__name__)


async def initiate_payment(
    db: AsyncDatabase,
    player: dict,
    booking_id: str,
    method: str,
) -> dict:
    booking = await db.bookings.find_one({"_id": to_oid(booking_id)})
    if not booking:
        raise not_found("Booking not found.")
    if booking["player_id"] != player["_id"]:
        raise forbidden("Not your booking.")
    if booking.get("status") != "on_hold":
        raise business_rule("INVALID_BOOKING_STATE", "Payment can only be initiated for held bookings.")
    hold_expires = booking.get("hold_expires_at")
    if hold_expires and hold_expires.replace(tzinfo=timezone.utc) <= utcnow():
        raise business_rule("HOLD_EXPIRED", "Your hold on this slot has expired. Please pick the slot again.")

    now = utcnow()
    # One pending payment per booking: retrying (or switching method) reuses it,
    # so a player can't end up paying twice through two open payments.
    existing = await db.payments.find_one({"booking_id": booking["_id"], "status": "pending"})
    if existing:
        await db.payments.update_one(
            {"_id": existing["_id"]}, {"$set": {"method": method, "updated_at": now}}
        )
        payment_id = str(existing["_id"])
        payment_url = f"https://gateway.example.local/{method}/pay/{payment_id}"
        if settings.PAYMENT_AUTO_COMPLETE:
            await mark_payment_completed(db, payment_id, f"DEV-AUTOCOMPLETE-{payment_id[-6:]}")
        return {"payment_url": payment_url, "payment_id": payment_id}

    doc = {
        "booking_id": booking["_id"],
        "player_id": player["_id"],
        "amount": float(booking.get("advance_amount", 0)),
        "method": method,
        "status": "pending",
        "gateway_txn_id": None,
        "paid_at": None,
        "refunded_at": None,
        "requires_refund": False,
        "created_at": now,
        "updated_at": now,
    }
    result = await db.payments.insert_one(doc)
    payment_id = str(result.inserted_id)

    # In a real impl this would hit JazzCash/Easypaisa; here we return a deep link
    # that the gateway would redirect to. The mobile client polls `GET /payments/{id}`.
    payment_url = f"https://gateway.example.local/{method}/pay/{payment_id}"

    # Dev shortcut: settle the payment immediately so the polling client succeeds
    # without a real gateway webhook. Disable in production by setting
    # PAYMENT_AUTO_COMPLETE=false.
    if settings.PAYMENT_AUTO_COMPLETE:
        await mark_payment_completed(db, payment_id, f"DEV-AUTOCOMPLETE-{payment_id[-6:]}")

    return {"payment_url": payment_url, "payment_id": payment_id}


async def get_payment(db: AsyncDatabase, payment_id: str, *, user: dict) -> dict:
    payment = await db.payments.find_one({"_id": to_oid(payment_id)})
    if not payment:
        raise not_found("Payment not found.")
    if user.get("role") == "player":
        if payment["player_id"] != user["_id"]:
            raise forbidden("Not your payment.")
    else:
        # Staff see a payment only if they may see its booking (assigned
        # manager, owning owner, admin); get_booking raises otherwise.
        try:
            await get_booking(db, str(payment["booking_id"]), user=user)
        except AppError as exc:
            if exc.status_code == 404:
                raise forbidden("You can't view this payment.")
            raise
    return payment_to_out(payment)


async def mark_payment_completed(
    db: AsyncDatabase,
    payment_id: str,
    gateway_txn_id: Optional[str],
) -> dict:
    payment = await db.payments.find_one({"_id": to_oid(payment_id)})
    if not payment:
        raise not_found("Payment not found.")
    if payment.get("status") == "completed":
        return payment_to_out(payment)
    if payment.get("status") not in ("pending", "failed"):
        # e.g. already refunded — a late or replayed webhook must not revive it.
        raise business_rule("INVALID_PAYMENT_STATE", f"Payment is {payment.get('status')}.")

    now = utcnow()
    booking = await db.bookings.find_one({"_id": payment["booking_id"]})
    confirmed = False
    if booking and booking.get("status") == "on_hold":
        confirmed = await _confirm_booking(db, booking, now)

    result = await db.payments.update_one(
        {"_id": payment["_id"], "status": {"$in": ["pending", "failed"]}},
        {
            "$set": {
                "status": "completed",
                "gateway_txn_id": gateway_txn_id,
                "paid_at": now,
                "updated_at": now,
                # Money arrived for a booking we can no longer honour (hold expired,
                # cancelled, or slot gone): flag it for refund (sc-51) instead of losing it.
                "requires_refund": not confirmed,
            }
        },
    )
    if result.modified_count and not confirmed:
        logger.warning(
            "Payment %s completed but booking %s could not be confirmed (%s); flagged requires_refund",
            payment_id, payment["booking_id"], booking.get("status") if booking else "missing",
        )
    if confirmed:
        notification_service.notify_in_background(
            notification_service.notify_booking_confirmed(db, booking)
        )

    payment = await db.payments.find_one({"_id": payment["_id"]})
    return payment_to_out(payment)


async def _confirm_booking(db: AsyncDatabase, booking: dict, now) -> bool:
    """Atomically turn this booking's hold into a confirmed booking.

    The slot is claimed first, and only if it is still on hold *for this
    booking*; then the booking moves on_hold -> confirmed. If either step finds
    the state has moved on (hold expired and released, slot re-held by someone
    else, booking cancelled), nothing is confirmed and the caller flags the
    payment for refund — two players can never both end up with the slot.
    """
    claimed = await db.slots.update_one(
        {
            "_id": booking["slot_id"],
            "status": "on_hold",
            # None covers holds created before active_booking_id existed.
            "active_booking_id": {"$in": [booking["_id"], None]},
        },
        {"$set": {"status": "booked", "hold_expires_at": None, "active_booking_id": booking["_id"], "updated_at": now}},
    )
    if claimed.modified_count == 0:
        # The slot isn't held for us any more: this hold can never be honoured.
        await db.bookings.update_one(
            {"_id": booking["_id"], "status": "on_hold"},
            {"$set": {"status": "cancelled", "cancelled_at": now, "cancellation_reason": "Hold expired before payment"}},
        )
        return False

    qr_token = issue_qr_token(booking)
    confirmed = await db.bookings.update_one(
        {"_id": booking["_id"], "status": "on_hold"},
        {"$set": {"status": "confirmed", "qr_code": qr_token, "qr_token": qr_token, "hold_expires_at": None, "updated_at": now}},
    )
    if confirmed.modified_count == 0:
        # Booking was cancelled between the two steps: give the slot back.
        await db.slots.update_one(
            {"_id": booking["slot_id"], "status": "booked", "active_booking_id": booking["_id"]},
            {"$set": {"status": "available", "active_booking_id": None, "updated_at": now}},
        )
        return False
    return True


async def mark_payment_failed(db: AsyncDatabase, payment_id: str) -> dict:
    payment = await db.payments.find_one({"_id": to_oid(payment_id)})
    if not payment:
        raise not_found("Payment not found.")
    if payment.get("status") != "pending":
        # A failure notice must never overwrite a completed or refunded payment.
        return payment_to_out(payment)
    now = utcnow()
    await db.payments.update_one(
        {"_id": payment["_id"], "status": "pending"},
        {"$set": {"status": "failed", "updated_at": now}},
    )
    payment = await db.payments.find_one({"_id": payment["_id"]})
    return payment_to_out(payment)
