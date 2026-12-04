"""Find stored Infinity/NaN or out-of-range money values (sc-80).

Values like these were accepted before input validation was tightened and make
every response that includes them fail. Run once after deploying:

    docker compose exec api python -m app.find_bad_numbers          # report
    docker compose exec api python -m app.find_bad_numbers --fix    # also null/zero them

--fix sets each bad value to 0 and prints every document it touched; the
owner then re-enters the ground rate or slot price in the app.
"""
from __future__ import annotations

import asyncio
import math
import sys

from pymongo import AsyncMongoClient

from app.core.config import settings
from app.schemas.common import MAX_HOURLY_RATE, MAX_SLOT_PRICE

CHECKS = {
    "grounds": {"hourly_rate_day": MAX_HOURLY_RATE, "hourly_rate_night": MAX_HOURLY_RATE},
    "slots": {"price": MAX_SLOT_PRICE},
    "bookings": {
        "total_price": MAX_SLOT_PRICE,
        "advance_amount": MAX_SLOT_PRICE,
        "remainder_collected": MAX_SLOT_PRICE,
    },
}


def _bad(value, limit) -> bool:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return False
    return math.isnan(value) or math.isinf(value) or value > limit or value < 0


async def main(fix: bool) -> int:
    client = AsyncMongoClient(settings.MONGO_URI)
    db = client[settings.MONGO_DB]
    found = 0
    for coll, fields in CHECKS.items():
        query = {
            "$or": [
                {f: {"$in": [float("inf"), float("-inf"), float("nan")]}} for f in fields
            ]
            + [{f: {"$gt": limit}} for f, limit in fields.items()]
            + [{f: {"$lt": 0}} for f in fields]
        }
        async for doc in db[coll].find(query):
            bad = {f: doc.get(f) for f, limit in fields.items() if _bad(doc.get(f), limit)}
            if not bad:
                continue
            found += 1
            print(f"{coll} {doc['_id']}: {bad}")
            if fix:
                await db[coll].update_one({"_id": doc["_id"]}, {"$set": {f: 0.0 for f in bad}})
    print(f"{found} document(s) with bad values" + (" fixed." if fix and found else "."))
    await client.close()
    return found


if __name__ == "__main__":
    asyncio.run(main("--fix" in sys.argv))
