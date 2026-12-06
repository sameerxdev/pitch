"""sc-60: one reminder per booking, about an hour before the slot (PKT)."""
from __future__ import annotations

from datetime import timedelta

from app.core.timeutils import now_pkt
from app.services import notification_service, reminder_service
from tests.conftest import auth
from tests.helpers import book_and_pay


async def _confirmed_booking_starting_in(client, db, factory, minutes: int):
    owner = await factory.user("ground_owner")
    player = await factory.user()
    ground = await factory.ground(owner)
    booking = await book_and_pay(client, auth(player), ground, await factory.slot(ground))
    start = now_pkt() + timedelta(minutes=minutes)
    # Slot hours are whole hours; nudge the stored start so it lands `minutes` ahead.
    from bson import ObjectId

    await db.bookings.update_one(
        {"_id": ObjectId(booking["id"])},
        {"$set": {"slot_date": start.date().isoformat(), "start_hour": start.hour}},
    )
    return booking, start


async def test_reminder_sent_once(client, db, factory, monkeypatch):
    sent = []

    async def fake_notify(db_, booking):
        sent.append(str(booking["_id"]))

    monkeypatch.setattr(notification_service, "notify_booking_reminder", fake_notify)
    now = now_pkt()
    minutes_to_next_hour = 60 - now.minute  # next whole hour is 1..60 min away
    booking, _ = await _confirmed_booking_starting_in(client, db, factory, minutes_to_next_hour)

    assert await reminder_service.send_booking_reminders(db) == 1
    assert await reminder_service.send_booking_reminders(db) == 0
    assert sent == [booking["id"]]


async def test_no_reminder_two_hours_ahead(client, db, factory, monkeypatch):
    monkeypatch.setattr(notification_service, "notify_booking_reminder", lambda *a: None)
    now = now_pkt()
    await _confirmed_booking_starting_in(client, db, factory, 60 - now.minute + 60)
    assert await reminder_service.send_booking_reminders(db) == 0
