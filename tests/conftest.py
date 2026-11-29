"""Test configuration: isolated in-memory SQLite DB, local simulated streaming, no auto-seeding.

The environment variables MUST be set before any `app` module is imported.
"""
import os

os.environ["DATABASE_URL"] = "sqlite://"      # in-memory (StaticPool) - never touches data/loadloop.db
os.environ["STREAM_PROVIDER"] = "local"
os.environ["AUTO_SEED"] = "false"
os.environ["CONDENSE_CONSUME"] = "false"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.database.database import SessionLocal, drop_all, init_db  # noqa: E402
from app.streaming.condense_adapter import reset_adapter  # noqa: E402


@pytest.fixture(autouse=True)
def _fresh_database():
    drop_all()
    init_db()
    reset_adapter()
    yield


@pytest.fixture
def db():
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture
def client():
    from app.main import app

    with TestClient(app) as c:
        yield c
