"""sc-55 / sc-89: deleting an account."""
from __future__ import annotations

from app.core.security import utcnow
from tests.conftest import auth
from tests.helpers import book_and_pay, data, error_code


async def _login(client, phone):
    code = data(await client.post("/api/v1/auth/request-otp", json={"phone": phone}))["debug_otp"]
    return data(await client.post("/api/v1/auth/verify-otp", json={"phone": phone, "otp": code}))


async def test_player_delete_cancels_bookings_and_frees_phone(client, db, factory):
    owner = await factory.user("ground_owner")
    ground = await factory.ground(owner)
    slot = await factory.slot(ground)
    login = await _login(client, "+923009990000")
    headers = {"Authorization": f"Bearer {login['access_token']}"}
    data(await client.patch("/api/v1/users/me", json={"full_name": "Ali", "city": "Lahore"}, headers=headers))
    booking = await book_and_pay(client, headers, ground, slot)

    assert (await client.delete("/api/v1/users/me", headers=headers)).status_code == 200

    # Session gone, booking cancelled, slot free again, advance marked refunded.
    assert (await client.get("/api/v1/users/me", headers=headers)).status_code == 401
    assert (await client.post("/api/v1/auth/refresh", json={"refresh_token": login["refresh_token"]})).status_code == 401
    b = await db.bookings.find_one({"_id": __import__("bson").ObjectId(booking["id"])})
    assert b["status"] == "cancelled" and b["player_phone"] is None and b["player_name"] == "Deleted user"
    assert (await db.slots.find_one({"_id": slot["_id"]}))["status"] == "available"
    assert (await db.payments.find_one({"booking_id": b["_id"]}))["status"] == "refunded"

    # Same phone signs up fresh.
    again = await _login(client, "+923009990000")
    assert again["user"]["id"] != login["user"]["id"]
    assert again["user"]["full_name"] is None


async def test_legacy_deleted_account_login_starts_fresh(client, db, factory):
    old = await factory.user(phone="+923009990001", deleted_at=utcnow())
    login = await _login(client, "+923009990001")
    assert login["user"]["id"] != str(old["_id"])


async def test_owner_with_upcoming_bookings_cannot_delete(client, factory):
    owner = await factory.user("ground_owner")
    player = await factory.user()
    ground = await factory.ground(owner)
    await book_and_pay(client, auth(player), ground, await factory.slot(ground))
    r = await client.delete("/api/v1/users/me", headers=auth(owner))
    assert error_code(r) == "OWNER_HAS_UPCOMING_BOOKINGS"


async def test_owner_delete_deactivates_grounds(client, db, factory):
    owner = await factory.user("ground_owner")
    ground = await factory.ground(owner)
    assert (await client.delete("/api/v1/users/me", headers=auth(owner))).status_code == 200
    assert (await db.grounds.find_one({"_id": ground["_id"]}))["status"] == "inactive"


async def test_last_admin_cannot_delete(client, factory):
    admin = await factory.user("admin")
    assert error_code(await client.delete("/api/v1/users/me", headers=auth(admin))) == "LAST_ADMIN"
