from __future__ import annotations

from app.core.timeutils import now_pkt

WEBHOOK = {"X-Webhook-Secret": "test-webhook-secret"}


def data(resp):
    body = resp.json()
    assert resp.status_code < 400, (resp.status_code, body)
    return body["data"]


def error_code(resp):
    return resp.json()["error"]["code"]


async def book_and_pay(client, auth_headers, ground, slot) -> dict:
    """Hold a slot, pay the advance through the webhook, return the confirmed booking."""
    r = await client.post(
        "/api/v1/bookings",
        json={"slot_id": str(slot["_id"]), "ground_id": str(ground["_id"])},
        headers=auth_headers,
    )
    booking_id = data(r)["booking_id"]
    r = await client.post(
        "/api/v1/payments/initiate", json={"booking_id": booking_id, "method": "jazzcash"}, headers=auth_headers
    )
    payment_id = data(r)["payment_id"]
    r = await client.post(
        "/api/v1/payments/webhooks/jazzcash",
        json={"payment_id": payment_id, "status": "completed", "gateway_txn_id": "T1"},
        headers=WEBHOOK,
    )
    assert data(r)["status"] == "completed"
    r = await client.get(f"/api/v1/bookings/{booking_id}", headers=auth_headers)
    booking = data(r)
    booking["payment_id"] = payment_id
    return booking


async def move_booking_to_now(db, booking_id) -> None:
    """Pretend time has passed: the booking's slot starts at the nearest hour (PKT),
    so check-in is inside the +/-30 minute window."""
    from datetime import timedelta

    from bson import ObjectId

    start = (now_pkt() + timedelta(minutes=30)).replace(minute=0, second=0, microsecond=0)
    await db.bookings.update_one(
        {"_id": ObjectId(booking_id)},
        {"$set": {"slot_date": start.date().isoformat(), "start_hour": start.hour, "end_hour": start.hour + 1}},
    )
