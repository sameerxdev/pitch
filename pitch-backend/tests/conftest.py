"""Shared fixtures. Tests run against a real MongoDB (each test gets its own
throwaway database), because the code relies on Mongo's atomic operators and
indexes that in-memory fakes don't reproduce faithfully.

    docker run -d --rm -p 127.0.0.1:27017:27017 mongo:7
    TEST_MONGO_URI=mongodb://localhost:27017 pytest
"""
from __future__ import annotations

import os
import tempfile
import uuid
from datetime import timedelta

# Configure the app before it is imported anywhere.
os.environ.update(
    {
        "APP_ENV": "test",
        "UPLOAD_DIR": tempfile.mkdtemp(prefix="pitch-test-uploads-"),
        "AUTH_BYPASS_OTP": "false",
        "OTP_DEBUG": "true",
        "SMS_PROVIDER": "console",
        "PAYMENT_AUTO_COMPLETE": "false",
        "PAYMENT_WEBHOOK_SECRET": "test-webhook-secret",
        "PUSH_ENABLED": "false",
        "RATE_LIMIT_ENABLED": "false",
        "OTP_RESEND_COOLDOWN_SECONDS": "0",
    }
)

import httpx  # noqa: E402
import pytest  # noqa: E402
from pymongo import AsyncMongoClient  # noqa: E402

from app.core import database  # noqa: E402
from app.core.security import create_access_token, utcnow  # noqa: E402
from app.core.timeutils import now_pkt  # noqa: E402

MONGO_URI = os.environ.get("TEST_MONGO_URI", "mongodb://localhost:27017")


# One database per test run; collections are emptied between tests. (A fresh
# database per test means thousands of index files, which exhausts mongod's
# open-file limit.)
TEST_DB = f"pitch_test_{uuid.uuid4().hex[:12]}"


@pytest.fixture
async def db():
    client = AsyncMongoClient(MONGO_URI, uuidRepresentation="standard", serverSelectionTimeoutMS=5000)
    database.mongo.client = client
    database.mongo.db = client[TEST_DB]
    await database.ensure_indexes()
    try:
        yield database.mongo.db
    finally:
        for name in await database.mongo.db.list_collection_names():
            await database.mongo.db[name].delete_many({})
        await client.close()
        database.mongo.client = None
        database.mongo.db = None


def pytest_sessionfinish(session, exitstatus):
    from pymongo import MongoClient

    try:
        with MongoClient(MONGO_URI, serverSelectionTimeoutMS=2000) as c:
            c.drop_database(TEST_DB)
    except Exception:
        pass


@pytest.fixture
async def client(db):
    from app.main import app

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


class Factory:
    """Inserts documents directly so each test sets up only what it needs."""

    def __init__(self, db):
        self.db = db
        self._phone = 3000000000

    def _next_phone(self) -> str:
        self._phone += 1
        return f"+92{self._phone}"

    async def user(self, role: str = "player", **extra) -> dict:
        doc = {
            "phone": self._next_phone(),
            "full_name": f"Test {role}",
            "role": role,
            "city": "Lahore",
            "is_verified": True,
            "fcm_token": None,
            "created_at": utcnow(),
            **extra,
        }
        doc["_id"] = (await self.db.users.insert_one(doc)).inserted_id
        return doc

    async def ground(self, owner: dict, status: str = "active", **extra) -> dict:
        doc = {
            "owner_id": owner["_id"],
            "name": "Test Ground",
            "city": "Lahore",
            "area": "DHA",
            "address": "1 Test Road",
            "latitude": 31.5,
            "longitude": 74.3,
            "location": {"type": "Point", "coordinates": [74.3, 31.5]},
            "hourly_rate_day": 3000.0,
            "hourly_rate_night": 4000.0,
            "advance_percent": 20,
            "amenities": [],
            "photos": [],
            "status": status,
            "rating_avg": 0.0,
            "rating_count": 0,
            "verified_at": utcnow() if status == "active" else None,
            "created_at": utcnow(),
            **extra,
        }
        doc["_id"] = (await self.db.grounds.insert_one(doc)).inserted_id
        return doc

    async def slot(self, ground: dict, *, days_ahead: int = 1, start_hour: int = 18, price: float = 4000.0, **extra) -> dict:
        date = (now_pkt() + timedelta(days=days_ahead)).date().isoformat()
        doc = {
            "ground_id": ground["_id"],
            "date": date,
            "start_hour": start_hour,
            "end_hour": start_hour + 1,
            "rate_type": "night",
            "price": price,
            "status": "available",
            "hold_expires_at": None,
            "created_at": utcnow(),
            **extra,
        }
        doc["_id"] = (await self.db.slots.insert_one(doc)).inserted_id
        return doc

    async def assign_manager(self, ground: dict, manager: dict) -> None:
        await self.db.manager_assignments.insert_one(
            {
                "ground_id": ground["_id"],
                "manager_id": manager["_id"],
                "manager_phone": manager["phone"],
                "is_active": True,
                "status": "active",
                "created_at": utcnow(),
            }
        )


@pytest.fixture
def factory(db) -> Factory:
    return Factory(db)


def auth(user: dict) -> dict:
    return {"Authorization": f"Bearer {create_access_token(str(user['_id']))}"}
