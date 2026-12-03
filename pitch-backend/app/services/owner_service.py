from __future__ import annotations

from datetime import datetime
from typing import List, Optional

from bson import ObjectId
from pymongo.asynchronous.database import AsyncDatabase

from app.core.exceptions import business_rule, conflict, not_found
from app.core.security import utcnow
from app.services import notification_service
from app.services.analytics_period import PKT_OFFSET, resolve_period
from app.services.serializers import assignment_to_out
from app.utils.ids import to_oid


def _trend(current: float, previous: float) -> float:
    if previous == 0:
        return 100.0 if current > 0 else 0.0
    return round(((current - previous) / previous) * 100.0, 2)


async def _aggregate_metrics(
    db: AsyncDatabase,
    ground_ids: List[ObjectId],
    start: datetime,
    end: datetime,
) -> dict:
    if not ground_ids:
        return {"bookings_count": 0, "estimated_revenue": 0.0, "collected_revenue": 0.0}
    match = {
        "ground_id": {"$in": ground_ids},
        "created_at": {"$gte": start, "$lt": end},
        "status": {"$nin": ["cancelled"]},
    }
    pipeline = [
        {"$match": match},
        {
            "$group": {
                "_id": None,
                "bookings_count": {"$sum": 1},
                "estimated_revenue": {"$sum": "$total_price"},
                "collected_revenue": {
                    "$sum": {"$add": [{"$ifNull": ["$advance_amount", 0]}, {"$ifNull": ["$remainder_collected", 0]}]}
                },
            }
        },
    ]
    async for d in await db.bookings.aggregate(pipeline):
        return {
            "bookings_count": int(d.get("bookings_count", 0)),
            "estimated_revenue": float(d.get("estimated_revenue", 0)),
            "collected_revenue": float(d.get("collected_revenue", 0)),
        }
    return {"bookings_count": 0, "estimated_revenue": 0.0, "collected_revenue": 0.0}


async def get_analytics(
    db: AsyncDatabase,
    owner_id: ObjectId,
    *,
    period: str,
    anchor: Optional[str] = None,
    ground_id: Optional[str] = None,
) -> dict:
    grounds = await db.grounds.find({"owner_id": owner_id}).to_list(length=200)
    all_ids = [g["_id"] for g in grounds]
    filtered_ids = all_ids
    if ground_id:
        gid = to_oid(ground_id)
        if gid not in all_ids:
            from app.core.exceptions import forbidden

            raise forbidden("You do not own this ground.")
        filtered_ids = [gid]

    window = resolve_period(period, anchor)
    cur_start, cur_end = window.start, window.end
    prev_start, prev_end = window.previous_start, window.previous_end
    days = window.days
    cur = await _aggregate_metrics(db, filtered_ids, cur_start, cur_end)
    prev = await _aggregate_metrics(db, filtered_ids, prev_start, prev_end)

    period_metrics = {
        "bookings_count": cur["bookings_count"],
        "bookings_trend_percent": _trend(cur["bookings_count"], prev["bookings_count"]),
        "estimated_revenue": cur["estimated_revenue"],
        "estimated_revenue_trend_percent": _trend(cur["estimated_revenue"], prev["estimated_revenue"]),
        "collected_revenue": cur["collected_revenue"],
        "collected_revenue_trend_percent": _trend(cur["collected_revenue"], prev["collected_revenue"]),
    }

    # Daily volume
    daily: dict[str, int] = {d: 0 for d in days}
    if filtered_ids:
        pipeline = [
            {
                "$match": {
                    "ground_id": {"$in": filtered_ids},
                    "created_at": {"$gte": cur_start, "$lt": cur_end},
                    "status": {"$nin": ["cancelled"]},
                }
            },
            {
                "$group": {
                    "_id": {
                        "$dateToString": {"format": "%Y-%m-%d", "date": "$created_at", "timezone": PKT_OFFSET}
                    },
                    "count": {"$sum": 1},
                }
            },
        ]
        async for d in await db.bookings.aggregate(pipeline):
            daily[d["_id"]] = int(d.get("count", 0))
    daily_volume = [{"date": d, "count": c} for d, c in daily.items()]

    per_ground = []
    target_grounds = [g for g in grounds if (g["_id"] in filtered_ids)]
    for g in target_grounds:
        g_cur = await _aggregate_metrics(db, [g["_id"]], cur_start, cur_end)
        g_prev = await _aggregate_metrics(db, [g["_id"]], prev_start, prev_end)
        per_ground.append(
            {
                "ground_id": str(g["_id"]),
                "ground_name": g.get("name", ""),
                "metrics": {
                    "bookings_count": g_cur["bookings_count"],
                    "bookings_trend_percent": _trend(g_cur["bookings_count"], g_prev["bookings_count"]),
                    "estimated_revenue": g_cur["estimated_revenue"],
                    "estimated_revenue_trend_percent": _trend(g_cur["estimated_revenue"], g_prev["estimated_revenue"]),
                    "collected_revenue": g_cur["collected_revenue"],
                    "collected_revenue_trend_percent": _trend(g_cur["collected_revenue"], g_prev["collected_revenue"]),
                },
            }
        )
    return {"period": period_metrics, "daily_volume": daily_volume, "per_ground": per_ground}


async def list_assignments(db: AsyncDatabase, ground_id: str) -> List[dict]:
    gid = to_oid(ground_id)
    ground = await db.grounds.find_one({"_id": gid})
    if not ground:
        raise not_found("Ground not found.")
    cursor = db.manager_assignments.find({"ground_id": gid})
    out = []
    async for a in cursor:
        manager = await db.users.find_one({"_id": a.get("manager_id")}) if a.get("manager_id") else None
        out.append(assignment_to_out(a, ground, manager))
    return out


# Manager assignments are invites the invited person must accept (sc-82):
#   status "pending"  -> is_active False; nothing changes for the invitee yet
#   status "active"   -> is_active True; the user has the manager role
#   status "declined" / "removed" -> is_active False
# Assignments created before invites existed are given a status at startup
# (database.backfill_assignment_status).
_OPEN_INVITE = {"$or": [{"is_active": True}, {"status": "pending"}]}


async def assign_manager(db: AsyncDatabase, ground_id: str, phone: str) -> dict:
    gid = to_oid(ground_id)
    ground = await db.grounds.find_one({"_id": gid})
    if not ground:
        raise not_found("Ground not found.")
    if ground.get("status") != "active" or not ground.get("verified_at"):
        raise business_rule(
            "GROUND_NOT_VERIFIED", "Managers can be invited once the ground has been approved."
        )

    manager_user = await db.users.find_one({"phone": phone, "deleted_at": None})
    manager_id: Optional[ObjectId] = manager_user["_id"] if manager_user else None
    if manager_user and manager_user.get("role") in ("ground_owner", "admin"):
        raise business_rule("CANNOT_INVITE_ROLE", "This number belongs to an owner or admin account.")

    # One open (pending or active) assignment per person per ground.
    existing_filter: list[dict] = [{"manager_phone": phone}]
    if manager_id:
        existing_filter.append({"manager_id": manager_id})
    existing = await db.manager_assignments.find_one(
        {"ground_id": gid, "$and": [{"$or": existing_filter}, _OPEN_INVITE]}
    )
    if existing:
        raise conflict("MANAGER_ALREADY_ASSIGNED", "This person is already invited to or managing this ground.")

    now = utcnow()
    doc = {
        "ground_id": gid,
        "manager_id": manager_id,
        "manager_phone": phone,
        "status": "pending",
        "is_active": False,
        "assigned_at": now,
        "created_at": now,
    }
    result = await db.manager_assignments.insert_one(doc)
    doc["_id"] = result.inserted_id
    if manager_id:
        notification_service.notify_in_background(
            notification_service.notify_manager_invited(db, manager_id, ground.get("name", "a ground"))
        )
    return assignment_to_out(doc, ground, manager_user)


def _invites_for(user: dict) -> dict:
    """Pending invites addressed to this user, by account or by phone."""
    return {"status": "pending", "$or": [{"manager_id": user["_id"]}, {"manager_phone": user["phone"]}]}


async def list_my_invites(db: AsyncDatabase, user: dict) -> List[dict]:
    out = []
    async for a in db.manager_assignments.find(_invites_for(user)).sort("created_at", -1):
        ground = await db.grounds.find_one({"_id": a["ground_id"]})
        if ground:
            out.append(assignment_to_out(a, ground, user))
    return out


async def respond_to_invite(db: AsyncDatabase, user: dict, invite_id: str, accept: bool) -> dict:
    invite = await db.manager_assignments.find_one({"_id": to_oid(invite_id), **_invites_for(user)})
    if not invite:
        raise not_found("Invite not found or no longer pending.")
    ground = await db.grounds.find_one({"_id": invite["ground_id"]})
    now = utcnow()

    if not accept:
        result = await db.manager_assignments.update_one(
            {"_id": invite["_id"], "status": "pending"},
            {"$set": {"status": "declined", "is_active": False, "manager_id": user["_id"], "responded_at": now}},
        )
        if result.matched_count == 0:
            raise conflict("INVITE_CHANGED", "This invite just changed. Refresh and try again.")
        invite = await db.manager_assignments.find_one({"_id": invite["_id"]})
        return assignment_to_out(invite, ground, user)

    if user.get("role") not in ("player", "manager"):
        raise business_rule("CANNOT_INVITE_ROLE", "Owner and admin accounts can't become managers.")
    if not ground or ground.get("status") != "active":
        raise business_rule("GROUND_INACTIVE", "This ground isn't active any more.")
    if user.get("role") == "player":
        # Becoming a manager ends player access on this number, so don't strand
        # bookings the player still has to play or pay for.
        upcoming = await db.bookings.count_documents(
            {"player_id": user["_id"], "status": {"$in": ["on_hold", "confirmed", "arrived"]}}
        )
        if upcoming:
            raise business_rule(
                "HAS_ACTIVE_BOOKINGS",
                "Finish or cancel your upcoming bookings before becoming a manager.",
                {"active_bookings": upcoming},
            )

    result = await db.manager_assignments.update_one(
        {"_id": invite["_id"], "status": "pending"},
        {"$set": {"status": "active", "is_active": True, "manager_id": user["_id"], "responded_at": now}},
    )
    if result.matched_count == 0:
        raise conflict("INVITE_CHANGED", "This invite just changed. Refresh and try again.")
    if user.get("role") == "player":
        await db.users.update_one({"_id": user["_id"], "role": "player"}, {"$set": {"role": "manager", "updated_at": now}})
    invite = await db.manager_assignments.find_one({"_id": invite["_id"]})
    user = await db.users.find_one({"_id": user["_id"]})
    return assignment_to_out(invite, ground, user)


async def remove_manager(db: AsyncDatabase, ground_id: str, manager_id: str) -> None:
    """Deactivate an assignment.

    `manager_id` accepts either a user id or the assignment's own id — invites
    sent to a phone that hasn't signed up yet have no user id to reference.
    """
    gid = to_oid(ground_id)
    oid = to_oid(manager_id)
    removed = {"$set": {"is_active": False, "status": "removed", "removed_at": utcnow()}}
    result = await db.manager_assignments.update_many({"ground_id": gid, "manager_id": oid, **_OPEN_INVITE}, removed)
    if result.modified_count == 0:
        # Fall back to treating the id as the assignment's own _id.
        result = await db.manager_assignments.update_one({"_id": oid, "ground_id": gid, **_OPEN_INVITE}, removed)
        if result.modified_count == 0:
            raise not_found("Manager assignment not found.")
        assignment = await db.manager_assignments.find_one({"_id": oid})
        oid = assignment.get("manager_id") if assignment else None
        if oid is None:
            return  # Pending invite — no user account to demote.

    # If the manager has no other active assignments, demote back to player.
    other = await db.manager_assignments.find_one({"manager_id": oid, "is_active": True})
    if not other:
        await db.users.update_one({"_id": oid, "role": "manager"}, {"$set": {"role": "player"}})
