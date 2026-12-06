from __future__ import annotations

import re
from typing import Generic, List, TypeVar

from pydantic import BaseModel, ConfigDict, Field, field_validator

# Upper bounds for money input (PKR). JSON allows Infinity/NaN, which pydantic
# would otherwise accept and which then break every response that contains them.
MAX_HOURLY_RATE = 100_000
MAX_SLOT_PRICE = 2_500_000  # a 24-hour slot at the maximum hourly rate


class StrictNumbersModel(BaseModel):
    """Base for request bodies: rejects inf/nan in every float field."""

    model_config = ConfigDict(allow_inf_nan=False)

T = TypeVar("T")

PHONE_REGEX = re.compile(r"^\+923\d{9}$")
DATE_REGEX = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def validate_phone(value: str) -> str:
    if not PHONE_REGEX.match(value):
        raise ValueError("Phone must be E.164 PK format: +923XXXXXXXXX")
    return value


class Pagination(BaseModel):
    limit: int = Field(20, ge=1, le=100)
    offset: int = Field(0, ge=0)


class PaginatedResponse(BaseModel, Generic[T]):
    items: List[T]
    total: int
    limit: int
    offset: int


class ApplySlotsResult(BaseModel):
    days_affected: int
    slots_per_day: int
    total_slots_upserted: int


class PhoneBody(BaseModel):
    phone: str

    @field_validator("phone")
    @classmethod
    def _v_phone(cls, v: str) -> str:
        return validate_phone(v)
