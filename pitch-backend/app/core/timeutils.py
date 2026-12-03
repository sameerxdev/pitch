"""Pakistan wall-clock time for slots.

Slots are stored as a `date` string plus whole `start_hour` / `end_hour`
numbers in Pakistan Standard Time (UTC+5, no daylight saving) — the times the
app shows. Anything that compares a slot with "now" must go through these
helpers rather than treating those hours as UTC.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

PKT = timezone(timedelta(hours=5))
PKT_OFFSET = "+05:00"


def now_pkt() -> datetime:
    return datetime.now(tz=PKT)


def today_pkt() -> date:
    return now_pkt().date()


def slot_time(slot_date: str, hour: int) -> datetime:
    """Aware datetime for `hour` o'clock PKT on `slot_date` (hour 24 = next midnight)."""
    day = datetime.strptime(slot_date, "%Y-%m-%d").replace(tzinfo=PKT)
    return day + timedelta(hours=int(hour))
