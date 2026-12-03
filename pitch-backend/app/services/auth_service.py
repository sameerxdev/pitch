from __future__ import annotations

import logging
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional

import jwt
from motor.motor_asyncio import AsyncIOMotorDatabase
from pymongo import ReturnDocument

from app.core.config import settings
from app.core.exceptions import (
    business_rule,
    forbidden,
    service_unavailable,
    unauthorized,
    validation_error,
)
from app.core.security import (
    create_access_token,
    create_refresh_token,
    decode_token,
    hash_secret,
    utcnow,
    verify_secret,
)
from app.services import sms_service
from app.utils.ids import to_oid

logger = logging.getLogger(__name__)


def _gen_otp(length: int) -> str:
    return "".join(str(secrets.randbelow(10)) for _ in range(length))


async def _enforce_otp_rate_limit(db: AsyncIOMotorDatabase, phone: str) -> None:
    """Throttle OTP sends per phone: a short resend cooldown plus an hourly cap.

    Requests are logged in `otp_requests`, which carries a TTL index on
    `expires_at` so the window trims itself.
    """
    now = utcnow()
    hour_ago = now - timedelta(hours=1)

    last = await db.otp_requests.find_one({"phone": phone}, sort=[("created_at", -1)])
    if last:
        last_at = last["created_at"]
        if last_at.tzinfo is None:
            last_at = last_at.replace(tzinfo=timezone.utc)
        elapsed = (now - last_at).total_seconds()
        if elapsed < settings.OTP_RESEND_COOLDOWN_SECONDS:
            wait = int(settings.OTP_RESEND_COOLDOWN_SECONDS - elapsed) + 1
            raise business_rule(
                "OTP_COOLDOWN",
                f"Please wait {wait}s before requesting another code.",
                {"retry_after_seconds": wait},
            )

    recent = await db.otp_requests.count_documents({"phone": phone, "created_at": {"$gte": hour_ago}})
    if recent >= settings.OTP_MAX_REQUESTS_PER_HOUR:
        raise business_rule(
            "OTP_RATE_LIMITED",
            "Too many codes requested for this number. Try again in an hour.",
            {"retry_after_seconds": 3600},
        )

    await db.otp_requests.insert_one(
        {"phone": phone, "created_at": now, "expires_at": now + timedelta(hours=1)}
    )


async def request_otp(db: AsyncIOMotorDatabase, phone: str) -> dict:
    if settings.AUTH_BYPASS_OTP:
        # OTP service disabled — verify-otp will accept any code.
        return {"expires_in": settings.OTP_TTL_SECONDS, "debug_otp": "bypass"}
    await _enforce_otp_rate_limit(db, phone)
    code = _gen_otp(settings.OTP_LENGTH)
    expires_at = utcnow() + timedelta(seconds=settings.OTP_TTL_SECONDS)
    await db.otp_codes.delete_many({"phone": phone})
    await db.otp_codes.insert_one(
        {
            "phone": phone,
            "code_hash": hash_secret(code),
            "attempts": 0,
            "expires_at": expires_at,
            "created_at": utcnow(),
        }
    )
    try:
        await sms_service.send_otp(phone, code)
    except sms_service.SmsSendError as exc:
        # Drop the code so a later verify can't match a code nobody received.
        await db.otp_codes.delete_many({"phone": phone})
        logger.error("OTP SMS send failed: %s", exc)
        raise service_unavailable(
            "SMS_SEND_FAILED", "We couldn't send the code right now. Please try again in a minute."
        )
    out: dict = {"expires_in": settings.OTP_TTL_SECONDS}
    if settings.OTP_DEBUG:
        out["debug_otp"] = code
    return out


async def _consume_otp(db: AsyncIOMotorDatabase, phone: str, otp: str) -> None:
    """Check an OTP, counting the attempt atomically *before* comparing.

    Reserving the attempt with one find_one_and_update means concurrent guesses
    can't all read `attempts=0` and slip past OTP_MAX_ATTEMPTS: only that many
    requests ever reach the comparison for a given code. A correct code is
    consumed with a conditional delete, so it can't be used twice either.
    """
    now = utcnow()
    record = await db.otp_codes.find_one_and_update(
        {"phone": phone, "attempts": {"$lt": settings.OTP_MAX_ATTEMPTS}, "expires_at": {"$gt": now}},
        {"$inc": {"attempts": 1}},
        return_document=ReturnDocument.AFTER,
    )
    if record is None:
        existing = await db.otp_codes.find_one({"phone": phone})
        if not existing:
            raise validation_error("OTP not requested or expired.")
        await db.otp_codes.delete_one({"_id": existing["_id"]})
        if existing["expires_at"].replace(tzinfo=timezone.utc) <= now:
            raise validation_error("OTP expired.")
        raise business_rule("OTP_LOCKED", "Too many attempts. Request a new OTP.")

    if not verify_secret(otp, record["code_hash"]):
        raise validation_error("Invalid OTP.", {"otp": ["incorrect"]})

    consumed = await db.otp_codes.delete_one({"_id": record["_id"]})
    if consumed.deleted_count == 0:
        # A parallel request with the same code already used it.
        raise validation_error("OTP not requested or expired.")


async def verify_otp(db: AsyncIOMotorDatabase, phone: str, otp: str) -> dict:
    if not settings.AUTH_BYPASS_OTP:
        await _consume_otp(db, phone, otp)

    user = await db.users.find_one({"phone": phone})
    if not user:
        # First-time login: default to player; promote to manager if an owner has
        # already issued an assignment against this phone number.
        role = "player"
        assignment = await db.manager_assignments.find_one({"manager_phone": phone, "is_active": True})
        if assignment:
            role = "manager"
        doc = {
            "phone": phone,
            "full_name": None,
            "role": role,
            "city": None,
            "is_verified": True,
            "fcm_token": None,
            "created_at": utcnow(),
        }
        result = await db.users.insert_one(doc)
        doc["_id"] = result.inserted_id
        # If a manager invite created a placeholder assignment, attach the manager_id now.
        if assignment:
            await db.manager_assignments.update_many(
                {"manager_phone": phone},
                {"$set": {"manager_id": result.inserted_id}},
            )
        user = doc
    else:
        # Fail the login itself rather than handing out tokens that 403 on every call.
        if user.get("is_suspended"):
            raise forbidden("This account has been suspended. Contact support.")
        # Re-evaluate manager role for existing players if they have an active assignment
        if user.get("role") == "player":
            assignment = await db.manager_assignments.find_one({"manager_id": user["_id"], "is_active": True})
            if not assignment:
                assignment = await db.manager_assignments.find_one({"manager_phone": phone, "is_active": True})
                if assignment:
                    await db.manager_assignments.update_many(
                        {"manager_phone": phone},
                        {"$set": {"manager_id": user["_id"]}},
                    )
            if assignment:
                await db.users.update_one({"_id": user["_id"]}, {"$set": {"role": "manager"}})
                user["role"] = "manager"

    tokens = await _issue_tokens(db, str(user["_id"]))
    return {"user": user, **tokens}


async def _issue_tokens(db: AsyncIOMotorDatabase, user_id: str) -> dict:
    access = create_access_token(user_id)
    refresh, refresh_expires = create_refresh_token(user_id)
    await db.refresh_tokens.insert_one(
        {
            "user_id": to_oid(user_id),
            "token_hash": hash_secret(refresh),
            "expires_at": refresh_expires,
            "created_at": utcnow(),
        }
    )
    return {"access_token": access, "refresh_token": refresh}


async def refresh_tokens(db: AsyncIOMotorDatabase, refresh_token: str) -> dict:
    try:
        payload = decode_token(refresh_token)
    except jwt.PyJWTError:
        raise unauthorized("Invalid refresh token.")
    if payload.get("type") != "refresh":
        raise unauthorized("Wrong token type.")
    user_id = payload.get("sub")
    if not user_id:
        raise unauthorized("Refresh token missing subject.")
    token_hash = hash_secret(refresh_token)
    record = await db.refresh_tokens.find_one({"token_hash": token_hash})
    if not record:
        raise unauthorized("Refresh token has been revoked.")
    # rotate
    await db.refresh_tokens.delete_one({"_id": record["_id"]})
    return await _issue_tokens(db, user_id)


async def logout(db: AsyncIOMotorDatabase, user_id: str, refresh_token: Optional[str] = None) -> None:
    if refresh_token:
        await db.refresh_tokens.delete_one({"token_hash": hash_secret(refresh_token)})
    else:
        await db.refresh_tokens.delete_many({"user_id": to_oid(user_id)})
