from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Header
from pymongo.asynchronous.database import AsyncDatabase

from app.core.database import get_db
from app.core.dependencies import get_current_user_optional
from app.core.exceptions import unauthorized
from app.core.envelope import success
from app.core.ratelimit import limit_by_ip
from app.schemas.auth import (
    RefreshBody,
    RefreshResponse,
    RequestOtpBody,
    RequestOtpResponse,
    VerifyOtpBody,
    VerifyOtpResponse,
)
from app.services import auth_service
from app.services.serializers import user_to_out

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post(
    "/request-otp",
    dependencies=[
        Depends(limit_by_ip("otp-request", "OTP_REQUESTS_PER_IP", 600)),
        # So one IP can't burn through the platform-wide daily SMS cap alone.
        Depends(limit_by_ip("otp-request-day", "OTP_REQUESTS_PER_IP_PER_DAY", 86400)),
    ],
)
async def request_otp(body: RequestOtpBody, db: AsyncDatabase = Depends(get_db)):
    result = await auth_service.request_otp(db, body.phone)
    return success(RequestOtpResponse(**result).model_dump(exclude_none=True))


@router.post("/verify-otp", dependencies=[Depends(limit_by_ip("otp-verify", "OTP_VERIFY_PER_IP", 600))])
async def verify_otp(body: VerifyOtpBody, db: AsyncDatabase = Depends(get_db)):
    result = await auth_service.verify_otp(db, body.phone, body.otp)
    payload = VerifyOtpResponse(
        access_token=result["access_token"],
        refresh_token=result["refresh_token"],
        user=user_to_out(result["user"]),
    )
    return success(payload.model_dump())


@router.post("/refresh", dependencies=[Depends(limit_by_ip("token-refresh", 60, 600))])
async def refresh(body: RefreshBody, db: AsyncDatabase = Depends(get_db)):
    result = await auth_service.refresh_tokens(db, body.refresh_token)
    return success(RefreshResponse(**result).model_dump())


@router.post("/logout")
async def logout(
    db: AsyncDatabase = Depends(get_db),
    user=Depends(get_current_user_optional),
    x_refresh_token: Optional[str] = Header(default=None, alias="X-Refresh-Token"),
):
    # Works with an expired access token too: the refresh token alone proves
    # which session to end, so logging out after a long idle still revokes it.
    if user is not None:
        await auth_service.logout(db, str(user["_id"]), x_refresh_token)
    elif x_refresh_token:
        await auth_service.logout_with_refresh_token(db, x_refresh_token)
    else:
        raise unauthorized()
    return success(None)
