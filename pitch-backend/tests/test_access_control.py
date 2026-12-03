"""Who may see what: payments (sc-81)."""
from __future__ import annotations

from tests.conftest import auth
from tests.helpers import book_and_pay


async def test_payment_visibility(client, factory):
    owner = await factory.user("ground_owner")
    other_owner = await factory.user("ground_owner")
    manager = await factory.user("manager")
    other_manager = await factory.user("manager")
    player = await factory.user()
    other_player = await factory.user()
    admin = await factory.user("admin")
    ground = await factory.ground(owner)
    other_ground = await factory.ground(other_owner)
    await factory.assign_manager(ground, manager)
    await factory.assign_manager(other_ground, other_manager)
    booking = await book_and_pay(client, auth(player), ground, await factory.slot(ground))
    url = f"/api/v1/payments/{booking['payment_id']}"

    for user in (player, manager, owner, admin):
        assert (await client.get(url, headers=auth(user))).status_code == 200, user["role"]
    for user in (other_player, other_manager, other_owner):
        assert (await client.get(url, headers=auth(user))).status_code == 403, user["role"]
