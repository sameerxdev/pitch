"""End-to-end: hold -> pay -> QR check-in -> complete, plus the role views."""
from __future__ import annotations

from datetime import timedelta

from bson import ObjectId

from app.core.security import utcnow
from tests.conftest import auth
from tests.helpers import WEBHOOK, book_and_pay, data, error_code, move_booking_to_now


async def test_full_booking_lifecycle(client, db, factory):
    owner = await factory.user("ground_owner")
    manager = await factory.user("manager")
    player = await factory.user("player")
    ground = await factory.ground(owner)
    await factory.assign_manager(ground, manager)
    slot = await factory.slot(ground)

    booking = await book_and_pay(client, auth(player), ground, slot)
    assert booking["status"] == "confirmed"
    assert booking["qr_code"]
    assert (await db.slots.find_one({"_id": slot["_id"]}))["status"] == "booked"

    # Check-in only works around the slot start (PKT): tomorrow's slot is refused.
    r = await client.post(
        f"/api/v1/bookings/{booking['id']}/arrive",
        json={"method": "qr", "qr_token": booking["qr_code"]},
        headers=auth(manager),
    )
    assert error_code(r) == "QR_OUTSIDE_TIME_WINDOW"

    await move_booking_to_now(db, booking["id"])
    r = await client.post(
        f"/api/v1/bookings/{booking['id']}/arrive",
        json={"method": "qr", "qr_token": booking["qr_code"]},
        headers=auth(manager),
    )
    assert data(r)["status"] == "arrived"

    r = await client.post(
        f"/api/v1/bookings/{booking['id']}/complete",
        json={"payment_method": "cash", "amount_received": 3200},
        headers=auth(manager),
    )
    assert data(r)["status"] == "completed"

    # Owner and admin analytics include it; the player's list shows it.
    admin = await factory.user("admin")
    for period in ("today", "week", "month"):
        owner_stats = data(await client.get(f"/api/v1/owner/analytics?period={period}", headers=auth(owner)))
        assert owner_stats
        data(await client.get(f"/api/v1/admin/analytics?period={period}", headers=auth(admin)))
    r = await client.get("/api/v1/bookings", headers=auth(player))
    assert data(r)["items"][0]["status"] == "completed"


async def test_two_players_one_slot(client, factory):
    owner = await factory.user("ground_owner")
    a, b = await factory.user(), await factory.user()
    ground = await factory.ground(owner)
    slot = await factory.slot(ground)
    body = {"slot_id": str(slot["_id"]), "ground_id": str(ground["_id"])}

    import asyncio

    ra, rb = await asyncio.gather(
        client.post("/api/v1/bookings", json=body, headers=auth(a)),
        client.post("/api/v1/bookings", json=body, headers=auth(b)),
    )
    codes = sorted([ra.status_code, rb.status_code])
    assert codes == [200, 422]


async def test_hold_expiry_releases_slot(db, factory, client):
    from app.services.slot_service import release_expired_holds

    owner = await factory.user("ground_owner")
    player = await factory.user()
    ground = await factory.ground(owner)
    slot = await factory.slot(ground)
    r = await client.post(
        "/api/v1/bookings",
        json={"slot_id": str(slot["_id"]), "ground_id": str(ground["_id"])},
        headers=auth(player),
    )
    bid = ObjectId(data(r)["booking_id"])
    past = utcnow() - timedelta(minutes=1)
    await db.slots.update_one({"_id": slot["_id"]}, {"$set": {"hold_expires_at": past}})
    await db.bookings.update_one({"_id": bid}, {"$set": {"hold_expires_at": past}})

    assert await release_expired_holds(db) == 1
    assert (await db.slots.find_one({"_id": slot["_id"]}))["status"] == "available"
    assert (await db.bookings.find_one({"_id": bid}))["status"] == "cancelled"


async def test_late_payment_after_expiry_is_flagged_for_refund(client, db, factory):
    from app.services.slot_service import release_expired_holds

    owner = await factory.user("ground_owner")
    a, b = await factory.user(), await factory.user()
    ground = await factory.ground(owner)
    slot = await factory.slot(ground)
    body = {"slot_id": str(slot["_id"]), "ground_id": str(ground["_id"])}

    a_bid = data(await client.post("/api/v1/bookings", json=body, headers=auth(a)))["booking_id"]
    a_pid = data(
        await client.post("/api/v1/payments/initiate", json={"booking_id": a_bid, "method": "jazzcash"}, headers=auth(a))
    )["payment_id"]
    past = utcnow() - timedelta(minutes=1)
    await db.slots.update_one({"_id": slot["_id"]}, {"$set": {"hold_expires_at": past}})
    await db.bookings.update_one({"_id": ObjectId(a_bid)}, {"$set": {"hold_expires_at": past}})
    await release_expired_holds(db)

    b_booking = await book_and_pay(client, auth(b), ground, slot)
    r = await client.post(
        "/api/v1/payments/webhooks/jazzcash",
        json={"payment_id": a_pid, "status": "completed", "gateway_txn_id": "LATE"},
        headers=WEBHOOK,
    )
    assert data(r)["status"] == "completed"
    assert (await db.payments.find_one({"_id": ObjectId(a_pid)}))["requires_refund"] is True
    assert b_booking["status"] == "confirmed"
    assert (await db.bookings.find_one({"_id": ObjectId(a_bid)}))["status"] == "cancelled"


async def test_webhook_requires_secret(client, factory):
    r = await client.post(
        "/api/v1/payments/webhooks/jazzcash", json={"payment_id": str(ObjectId()), "status": "completed"}
    )
    assert r.status_code == 401
