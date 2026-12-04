from __future__ import annotations

from typing import List, Optional

from fastapi import APIRouter, Depends, File, Form, UploadFile
from pymongo.asynchronous.database import AsyncDatabase
from pydantic import ValidationError

from app.core.config import settings
from app.core.database import get_db
from app.core.dependencies import get_current_user, require_player
from app.core.envelope import success
from app.core.ratelimit import limit_by_user
from app.core.exceptions import validation_error
from app.schemas.review import ReplyReviewBody, SubmitReviewBody
from app.services import review_service
from app.utils.files import delete_uploaded, save_images

router = APIRouter(prefix="/reviews", tags=["reviews"])


@router.post(
    "",
    dependencies=[Depends(limit_by_user("uploads", "UPLOADS_PER_USER_PER_HOUR", 3600))],
)
async def submit_review(
    booking_id: str = Form(...),
    overall_rating: int = Form(...),
    rating_pitch: Optional[int] = Form(default=None),
    rating_cleanliness: Optional[int] = Form(default=None),
    rating_value: Optional[int] = Form(default=None),
    rating_manager: Optional[int] = Form(default=None),
    review_text: Optional[str] = Form(default=None),
    photos: Optional[List[UploadFile]] = File(default=None),
    player=Depends(require_player),
    db: AsyncDatabase = Depends(get_db),
):
    # 1. Validate the fields (ratings 1-5, text <= 1000 chars).
    try:
        body = SubmitReviewBody(
            booking_id=booking_id,
            overall_rating=overall_rating,
            rating_pitch=rating_pitch,
            rating_cleanliness=rating_cleanliness,
            rating_value=rating_value,
            rating_manager=rating_manager,
            review_text=(review_text or "").strip() or None,
        )
    except ValidationError as exc:
        raise validation_error(
            "Invalid review.", {".".join(str(p) for p in e["loc"]): [e["msg"]] for e in exc.errors()}
        )
    # 2. Make sure this player may review this booking *before* saving any photo.
    await review_service.reviewable_booking(db, player, body.booking_id)
    # 3. Only now accept files (size-capped, real images only).
    urls = await save_images(photos or [], max_count=settings.MAX_REVIEW_PHOTOS, subdir="reviews")
    try:
        return success(await review_service.submit_review(db, player, {**body.model_dump(), "photos": urls}))
    except Exception:
        delete_uploaded(urls)
        raise


@router.post("/{review_id}/reply")
async def reply(
    review_id: str,
    body: ReplyReviewBody,
    user=Depends(get_current_user),
    db: AsyncDatabase = Depends(get_db),
):
    return success(await review_service.reply_to_review(db, user, review_id, body.reply_text))
