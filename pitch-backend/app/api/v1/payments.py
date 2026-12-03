from __future__ import annotations

import hmac
from typing import Optional

from fastapi import APIRouter, Depends, Header
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.core.config import settings
from app.core.database import get_db
from app.core.dependencies import get_current_user, require_player
from app.core.envelope import success
from app.core.exceptions import AppError, unauthorized
from app.schemas.payment import InitiatePaymentBody, InitiatePaymentResponse, WebhookBody
from app.services import payment_service

router = APIRouter(prefix="/payments", tags=["payments"])


def verify_webhook(x_webhook_secret: Optional[str] = Header(default=None)) -> None:
    """Interim webhook guard: a shared secret in the X-Webhook-Secret header.

    Until the real gateways are wired (sc-50), nothing legitimate calls these
    endpoints, so with no secret configured they are refused outright. When the
    gateways land, replace this with each provider's own signature check
    (JazzCash pp_SecureHash, Easypaisa hash) over the request body.
    """
    if not settings.PAYMENT_WEBHOOK_SECRET:
        raise AppError(403, "WEBHOOKS_DISABLED", "Payment webhooks are not enabled on this server.")
    if not x_webhook_secret or not hmac.compare_digest(x_webhook_secret, settings.PAYMENT_WEBHOOK_SECRET):
        raise unauthorized("Invalid webhook credentials.")


@router.post("/initiate")
async def initiate(
    body: InitiatePaymentBody,
    player=Depends(require_player),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    result = await payment_service.initiate_payment(db, player, body.booking_id, body.method)
    return success(InitiatePaymentResponse(**result).model_dump())


@router.get("/{payment_id}")
async def status(
    payment_id: str,
    user=Depends(get_current_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    return success(await payment_service.get_payment(db, payment_id, user=user))


async def _handle_webhook(body: WebhookBody, db: AsyncIOMotorDatabase):
    if body.status == "completed":
        return success(await payment_service.mark_payment_completed(db, body.payment_id, body.gateway_txn_id))
    if body.status == "failed":
        return success(await payment_service.mark_payment_failed(db, body.payment_id))
    return success(None)


@router.post("/webhooks/jazzcash", dependencies=[Depends(verify_webhook)])
async def webhook_jazzcash(body: WebhookBody, db: AsyncIOMotorDatabase = Depends(get_db)):
    return await _handle_webhook(body, db)


@router.post("/webhooks/easypaisa", dependencies=[Depends(verify_webhook)])
async def webhook_easypaisa(body: WebhookBody, db: AsyncIOMotorDatabase = Depends(get_db)):
    return await _handle_webhook(body, db)
