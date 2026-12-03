"""sc-82: inviting someone as a manager needs their consent."""
from __future__ import annotations

from tests.conftest import auth
from tests.helpers import data, error_code


async def _invite(client, owner, ground, phone):
    return await client.post(
        f"/api/v1/owner/grounds/{ground['_id']}/managers", json={"phone": phone}, headers=auth(owner)
    )


async def test_invite_leaves_role_until_accepted(client, db, factory):
    owner = await factory.user("ground_owner")
    player = await factory.user()
    ground = await factory.ground(owner)

    invite = data(await _invite(client, owner, ground, player["phone"]))
    assert invite["status"] == "pending"
    assert (await db.users.find_one({"_id": player["_id"]}))["role"] == "player"
    # Still a player: player endpoints keep working.
    assert (await client.get("/api/v1/bookings", headers=auth(player))).status_code == 200

    invites = data(await client.get("/api/v1/users/me/manager-invites", headers=auth(player)))
    assert [i["id"] for i in invites] == [invite["id"]]
    accepted = data(await client.post(f"/api/v1/users/me/manager-invites/{invite['id']}/accept", headers=auth(player)))
    assert accepted["status"] == "active"
    assert (await db.users.find_one({"_id": player["_id"]}))["role"] == "manager"
    grounds = data(await client.get("/api/v1/manager/grounds", headers=auth(player)))
    assert len(grounds) == 1


async def test_decline_keeps_player(client, db, factory):
    owner = await factory.user("ground_owner")
    player = await factory.user()
    ground = await factory.ground(owner)
    invite = data(await _invite(client, owner, ground, player["phone"]))
    declined = data(await client.post(f"/api/v1/users/me/manager-invites/{invite['id']}/decline", headers=auth(player)))
    assert declined["status"] == "declined"
    assert (await db.users.find_one({"_id": player["_id"]}))["role"] == "player"
    assert data(await client.get("/api/v1/users/me/manager-invites", headers=auth(player))) == []
    # The owner can invite again later.
    assert (await _invite(client, owner, ground, player["phone"])).status_code == 200


async def test_unapproved_ground_cannot_invite(client, factory):
    owner = await factory.user("ground_owner")
    player = await factory.user()
    ground = await factory.ground(owner, status="pending_verification")
    r = await _invite(client, owner, ground, player["phone"])
    assert error_code(r) == "GROUND_NOT_VERIFIED"


async def test_new_phone_signs_up_as_player_with_pending_invite(client, db, factory):
    owner = await factory.user("ground_owner")
    ground = await factory.ground(owner)
    phone = "+923111111111"
    data(await _invite(client, owner, ground, phone))

    code = data(await client.post("/api/v1/auth/request-otp", json={"phone": phone}))["debug_otp"]
    login = data(await client.post("/api/v1/auth/verify-otp", json={"phone": phone, "otp": code}))
    assert login["user"]["role"] == "player"
    headers = {"Authorization": f"Bearer {login['access_token']}"}
    invites = data(await client.get("/api/v1/users/me/manager-invites", headers=headers))
    assert len(invites) == 1


async def test_accept_blocked_with_upcoming_bookings(client, db, factory):
    owner = await factory.user("ground_owner")
    player = await factory.user()
    ground = await factory.ground(owner)
    slot = await factory.slot(ground)
    data(await client.post(
        "/api/v1/bookings", json={"slot_id": str(slot["_id"]), "ground_id": str(ground["_id"])}, headers=auth(player)
    ))
    invite = data(await _invite(client, owner, ground, player["phone"]))
    r = await client.post(f"/api/v1/users/me/manager-invites/{invite['id']}/accept", headers=auth(player))
    assert error_code(r) == "HAS_ACTIVE_BOOKINGS"


async def test_owner_can_withdraw_pending_invite(client, factory):
    owner = await factory.user("ground_owner")
    player = await factory.user()
    ground = await factory.ground(owner)
    invite = data(await _invite(client, owner, ground, player["phone"]))
    r = await client.delete(f"/api/v1/owner/grounds/{ground['_id']}/managers/{invite['id']}", headers=auth(owner))
    assert r.status_code == 200
    assert data(await client.get("/api/v1/users/me/manager-invites", headers=auth(player))) == []


async def test_other_user_cannot_accept(client, factory):
    owner = await factory.user("ground_owner")
    player, intruder = await factory.user(), await factory.user()
    ground = await factory.ground(owner)
    invite = data(await _invite(client, owner, ground, player["phone"]))
    r = await client.post(f"/api/v1/users/me/manager-invites/{invite['id']}/accept", headers=auth(intruder))
    assert r.status_code == 404


async def test_removed_invite_cannot_be_accepted(client, db, factory, monkeypatch):
    """Accept racing a withdrawal must not resurrect the invite."""
    from bson import ObjectId

    from app.services import owner_service

    owner = await factory.user("ground_owner")
    player = await factory.user()
    ground = await factory.ground(owner)
    invite = data(await _invite(client, owner, ground, player["phone"]))
    # Land the withdrawal in the gap between the accept's read and its write
    # (the upcoming-bookings count runs there).
    import pytest
    from pymongo.asynchronous.collection import AsyncCollection

    from app.core.exceptions import AppError

    real_count = AsyncCollection.count_documents

    async def count_then_withdraw(self, *a, **kw):
        await db.manager_assignments.update_one(
            {"_id": ObjectId(invite["id"])}, {"$set": {"status": "removed", "is_active": False}}
        )
        return await real_count(self, *a, **kw)

    monkeypatch.setattr(AsyncCollection, "count_documents", count_then_withdraw)
    with pytest.raises(AppError):
        await owner_service.respond_to_invite(db, player, invite["id"], accept=True)
    monkeypatch.undo()
    a = await db.manager_assignments.find_one({"_id": ObjectId(invite["id"])})
    assert a["status"] == "removed" and a["is_active"] is False
    assert (await db.users.find_one({"_id": player["_id"]}))["role"] == "player"
