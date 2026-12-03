"""Ground discovery, ground creation with photos, reviews with photos, upload limits."""
from __future__ import annotations

import io
import os

from app.core.config import settings
from tests.conftest import auth
from tests.helpers import book_and_pay, data, error_code, move_booking_to_now

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64

GROUND_FORM = {
    "name": "New Ground",
    "city": "Lahore",
    "area": "Gulberg",
    "address": "2 Test Road",
    "latitude": "31.5",
    "longitude": "74.3",
    "hourly_rate_day": "3000",
    "hourly_rate_night": "4000",
    "advance_percent": "20",
}


async def test_list_grounds_by_distance_and_search(client, factory):
    owner = await factory.user("ground_owner")
    player = await factory.user()
    await factory.ground(owner, name="Near")
    await factory.ground(owner, name="Hidden", status="pending_verification")
    r = await client.get("/api/v1/grounds?lat=31.5&lng=74.3", headers=auth(player))
    names = [g["name"] for g in data(r)["items"]]
    assert names == ["Near"]
    r = await client.get("/api/v1/grounds?search=near", headers=auth(player))
    assert [g["name"] for g in data(r)["items"]] == ["Near"]


async def test_create_ground_with_photo(client, factory):
    owner = await factory.user("ground_owner")
    r = await client.post(
        "/api/v1/owner/grounds",
        data=GROUND_FORM,
        files=[("photos", ("a.png", io.BytesIO(PNG), "image/png"))],
        headers=auth(owner),
    )
    ground = data(r)
    assert ground["status"] == "pending_verification"
    assert len(ground["photos"]) == 1
    name = ground["photos"][0].rsplit("/", 1)[-1]
    assert os.path.exists(os.path.join(settings.UPLOAD_DIR, "grounds", name))


async def test_fake_image_rejected(client, factory):
    owner = await factory.user("ground_owner")
    r = await client.post(
        "/api/v1/owner/grounds",
        data=GROUND_FORM,
        files=[("photos", ("a.png", io.BytesIO(b"<?php evil ?>"), "image/png"))],
        headers=auth(owner),
    )
    assert r.status_code == 400


async def test_oversized_photo_rejected(client, factory):
    owner = await factory.user("ground_owner")
    big = PNG + b"\x00" * (settings.MAX_UPLOAD_BYTES + 1)
    r = await client.post(
        "/api/v1/owner/grounds",
        data=GROUND_FORM,
        files=[("photos", ("a.png", io.BytesIO(big), "image/png"))],
        headers=auth(owner),
    )
    assert r.status_code == 413


async def test_review_after_completed_booking(client, db, factory):
    owner = await factory.user("ground_owner")
    manager = await factory.user("manager")
    player = await factory.user()
    ground = await factory.ground(owner)
    await factory.assign_manager(ground, manager)
    slot = await factory.slot(ground)
    booking = await book_and_pay(client, auth(player), ground, slot)

    # Not completed yet: no review, and no file is written.
    r = await client.post(
        "/api/v1/reviews",
        data={"booking_id": booking["id"], "overall_rating": "5"},
        files=[("photos", ("a.png", io.BytesIO(PNG), "image/png"))],
        headers=auth(player),
    )
    assert r.status_code == 422

    await move_booking_to_now(db, booking["id"])
    data(await client.post(
        f"/api/v1/bookings/{booking['id']}/arrive", json={"method": "manual"}, headers=auth(manager)
    ))
    data(await client.post(
        f"/api/v1/bookings/{booking['id']}/complete",
        json={"payment_method": "cash", "amount_received": 3200},
        headers=auth(manager),
    ))
    r = await client.post(
        "/api/v1/reviews",
        data={"booking_id": booking["id"], "overall_rating": "4", "review_text": "Good pitch"},
        files=[("photos", ("a.png", io.BytesIO(PNG), "image/png"))],
        headers=auth(player),
    )
    review = data(r)
    assert review["overall_rating"] == 4
    r = await client.get(f"/api/v1/grounds/{ground['_id']}/reviews", headers=auth(player))
    assert data(r)["items"][0]["review_text"] == "Good pitch"


async def test_invalid_rating_rejected(client, factory):
    player = await factory.user()
    r = await client.post(
        "/api/v1/reviews", data={"booking_id": "0" * 24, "overall_rating": "9"}, headers=auth(player)
    )
    assert r.status_code == 400
    assert error_code(r)
