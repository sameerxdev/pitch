"""Regression cases from the bug stories (sc-45, sc-46, sc-47, sc-75) plus jobs."""
from __future__ import annotations

import asyncio
from datetime import timedelta

from bson import ObjectId

from app.core.timeutils import now_pkt
from app.services import sms_service
from tests.conftest import auth
from tests.helpers import book_and_pay, data, error_code


async def _set_start(db, booking_id, start):
    await db.bookings.update_one(
        {"_id": ObjectId(booking_id)},
        {"$set": {"slot_date": start.date().isoformat(), "start_hour": start.hour, "end_hour": start.hour + 1}},
    )


async def _staffed_booking(client, factory):
    owner = await factory.user("ground_owner")
    manager = await factory.user("manager")
    player = await factory.user()
    ground = await factory.ground(owner)
    await factory.assign_manager(ground, manager)
    booking = await book_and_pay(client, auth(player), ground, await factory.slot(ground))
    return booking, manager, player


# sc-45: check-in window uses Pakistan time
async def test_checkin_window_is_pakistan_time(client, db, factory):
    booking, manager, _ = await _staffed_booking(client, factory)
    hour_start = now_pkt().replace(minute=0, second=0, microsecond=0)
    minutes_in = (now_pkt() - hour_start).total_seconds() / 60
    await _set_start(db, booking["id"], hour_start)
    r = await client.post(f"/api/v1/bookings/{booking['id']}/arrive", json={"method": "manual"}, headers=auth(manager))
    if minutes_in <= 30:
        assert data(r)["status"] == "arrived"
    else:
        assert error_code(r) == "QR_OUTSIDE_TIME_WINDOW"
        # 5 hours off (the old UTC bug) is refused either way; the next hour is fine.
        await _set_start(db, booking["id"], hour_start + timedelta(hours=1))
        assert data(await client.post(
            f"/api/v1/bookings/{booking['id']}/arrive", json={"method": "manual"}, headers=auth(manager)
        ))["status"] == "arrived"


async def test_checkin_five_hours_off_refused(client, db, factory):
    booking, manager, _ = await _staffed_booking(client, factory)
    await _set_start(db, booking["id"], now_pkt() + timedelta(hours=5))
    r = await client.post(f"/api/v1/bookings/{booking['id']}/arrive", json={"method": "manual"}, headers=auth(manager))
    assert error_code(r) == "QR_OUTSIDE_TIME_WINDOW"


# sc-46: no cancelling once the slot has started, or after a no-show
async def test_cannot_cancel_started_booking(client, db, factory):
    booking, _, player = await _staffed_booking(client, factory)
    await _set_start(db, booking["id"], now_pkt() - timedelta(hours=1))
    r = await client.delete(f"/api/v1/bookings/{booking['id']}", headers=auth(player))
    assert error_code(r) == "CANCEL_NOT_ALLOWED"


async def test_cannot_cancel_no_show(client, db, factory):
    booking, _, player = await _staffed_booking(client, factory)
    await db.bookings.update_one({"_id": ObjectId(booking["id"])}, {"$set": {"status": "no_show"}})
    r = await client.delete(f"/api/v1/bookings/{booking['id']}", headers=auth(player))
    assert error_code(r) == "CANCEL_NOT_ALLOWED"


async def test_cancel_before_start_frees_slot_and_refunds(client, db, factory):
    booking, _, player = await _staffed_booking(client, factory)
    assert data(await client.delete(f"/api/v1/bookings/{booking['id']}", headers=auth(player)))["status"] == "cancelled"
    b = await db.bookings.find_one({"_id": ObjectId(booking["id"])})
    assert (await db.slots.find_one({"_id": b["slot_id"]}))["status"] == "available"
    assert (await db.payments.find_one({"booking_id": b["_id"]}))["status"] == "refunded"


# sc-47: started slots are neither listed nor bookable
async def test_started_slots_hidden_and_unbookable(client, factory):
    owner = await factory.user("ground_owner")
    player = await factory.user()
    ground = await factory.ground(owner)
    hour = now_pkt().hour
    started = await factory.slot(ground, days_ahead=0, start_hour=hour)
    listed = data(await client.get(f"/api/v1/grounds/{ground['_id']}/slots", headers=auth(player)))
    assert str(started["_id"]) not in [s["id"] for s in listed]
    r = await client.post(
        "/api/v1/bookings", json={"slot_id": str(started["_id"]), "ground_id": str(ground["_id"])}, headers=auth(player)
    )
    assert error_code(r) == "BOOKING_WINDOW_EXCEEDED"


# no-show job
async def test_no_show_job(client, db, factory):
    from app.services.no_show_service import mark_missed_bookings

    booking, _, _ = await _staffed_booking(client, factory)
    await _set_start(db, booking["id"], now_pkt() - timedelta(hours=5))
    assert await mark_missed_bookings(db) == 1
    assert (await db.bookings.find_one({"_id": ObjectId(booking["id"])}))["status"] == "no_show"


# OTP: SMS failure, lockout, concurrent guesses (sc-75)
async def test_sms_failure_returns_503_and_drops_code(client, db, monkeypatch):
    async def boom(phone, code):
        raise sms_service.SmsSendError("phone offline")

    monkeypatch.setattr(sms_service, "send_otp", boom)
    r = await client.post("/api/v1/auth/request-otp", json={"phone": "+923004440000"})
    assert r.status_code == 503 and error_code(r) == "SMS_SEND_FAILED"
    assert await db.otp_codes.count_documents({"phone": "+923004440000"}) == 0


async def test_otp_locks_after_max_attempts(client):
    phone = "+923004440001"
    code = data(await client.post("/api/v1/auth/request-otp", json={"phone": phone}))["debug_otp"]
    wrong = "000000" if code != "000000" else "111111"
    for _ in range(3):
        await client.post("/api/v1/auth/verify-otp", json={"phone": phone, "otp": wrong})
    r = await client.post("/api/v1/auth/verify-otp", json={"phone": phone, "otp": code})
    assert r.status_code in (400, 422)


async def test_concurrent_guesses_capped(client, db):
    phone = "+923004440002"
    code = data(await client.post("/api/v1/auth/request-otp", json={"phone": phone}))["debug_otp"]
    guesses = [f"{i:06d}" for i in range(60) if f"{i:06d}" != code]
    results = await asyncio.gather(
        *[client.post("/api/v1/auth/verify-otp", json={"phone": phone, "otp": g}) for g in guesses]
    )
    incorrect = [r for r in results if r.json()["error"].get("details") == {"otp": ["incorrect"]}]
    assert len(incorrect) <= 3
