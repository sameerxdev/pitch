"""sc-80: money fields reject Infinity/NaN/huge values; listings keep working."""
from __future__ import annotations

import pytest

from tests.conftest import auth
from tests.helpers import book_and_pay, data, move_booking_to_now

BAD = ["Infinity", "NaN", "-Infinity", "1e308"]


def raw(value_json: str, template: str) -> bytes:
    return template.replace("@", value_json).encode()


@pytest.mark.parametrize("bad", BAD)
async def test_ground_rate(client, factory, bad):
    owner = await factory.user("ground_owner")
    ground = await factory.ground(owner)
    r = await client.patch(
        f"/api/v1/owner/grounds/{ground['_id']}",
        content=raw(bad, '{"hourly_rate_day": @}'),
        headers={**auth(owner), "Content-Type": "application/json"},
    )
    assert r.status_code == 400, r.text


@pytest.mark.parametrize("bad", BAD)
async def test_slot_price(client, factory, bad):
    owner = await factory.user("ground_owner")
    ground = await factory.ground(owner)
    slot = await factory.slot(ground)
    r = await client.patch(
        f"/api/v1/owner/grounds/{ground['_id']}/slots/{slot['_id']}",
        content=raw(bad, '{"price": @}'),
        headers={**auth(owner), "Content-Type": "application/json"},
    )
    assert r.status_code == 400, r.text


@pytest.mark.parametrize("bad", BAD)
async def test_apply_rates(client, factory, bad):
    owner = await factory.user("ground_owner")
    ground = await factory.ground(owner)
    body = '{"from_date": "2099-01-01", "to_date": "2099-01-02", "hourly_rate_day": @, "hourly_rate_night": 100, "slots": [{"start_hour": 8, "end_hour": 9, "rate_type": "day"}]}'
    r = await client.post(
        f"/api/v1/owner/grounds/{ground['_id']}/slots/apply",
        content=raw(bad, body),
        headers={**auth(owner), "Content-Type": "application/json"},
    )
    assert r.status_code == 400, r.text


@pytest.mark.parametrize("bad", BAD + ["999999"])
async def test_amount_received(client, db, factory, bad):
    owner = await factory.user("ground_owner")
    manager = await factory.user("manager")
    player = await factory.user()
    ground = await factory.ground(owner)
    await factory.assign_manager(ground, manager)
    booking = await book_and_pay(client, auth(player), ground, await factory.slot(ground))
    await move_booking_to_now(db, booking["id"])
    data(await client.post(f"/api/v1/bookings/{booking['id']}/arrive", json={"method": "manual"}, headers=auth(manager)))
    r = await client.post(
        f"/api/v1/bookings/{booking['id']}/complete",
        content=raw(bad, '{"payment_method": "cash", "amount_received": @}'),
        headers={**auth(manager), "Content-Type": "application/json"},
    )
    assert r.status_code == 400, r.text
    # Listings still work for everyone.
    assert (await client.get("/api/v1/bookings", headers=auth(player))).status_code == 200
    assert (await client.get("/api/v1/owner/analytics?period=week", headers=auth(owner))).status_code == 200


async def test_list_query_nan(client, factory):
    player = await factory.user()
    r = await client.get("/api/v1/grounds?lat=nan&lng=74", headers=auth(player))
    assert r.status_code == 400


async def test_find_bad_numbers_script(db, factory, monkeypatch):
    from app import find_bad_numbers
    from app.core.config import settings

    owner = await factory.user("ground_owner")
    good = await factory.ground(owner)
    bad = await factory.ground(owner, hourly_rate_day=float("inf"))
    monkeypatch.setattr(settings, "MONGO_DB", db.name)
    from tests.conftest import MONGO_URI

    monkeypatch.setattr(settings, "MONGO_URI", MONGO_URI)
    assert await find_bad_numbers.main(fix=True) == 1
    assert (await db.grounds.find_one({"_id": bad["_id"]}))["hourly_rate_day"] == 0.0
    assert (await db.grounds.find_one({"_id": good["_id"]}))["hourly_rate_day"] == 3000.0
