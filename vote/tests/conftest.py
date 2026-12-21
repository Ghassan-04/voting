"""Shared fixtures. The tests talk to a REAL PostgreSQL as the restricted runtime role (votes_app) --
exactly what production does -- so a missing GRANT shows up here, not in production.

Needed (otherwise the whole suite is skipped):
    VOTES_APP_PASSWORD     password of votes_app
    VOTES_OWNER_PASSWORD   only used for test setup/cleanup (deleting the rows the tests create)
    POSTGRES_HOST / POSTGRES_PORT / POSTGRES_DB   (defaults: localhost / 5432 / votes)
The schema must already be migrated (python db/migrate.py).
"""
import os
import uuid

import fakeredis
import psycopg
import pytest

from vote_app import create_app
from vote_app.config import Config
from vote_app.events import RecordingPublisher

HOST = os.environ.get("POSTGRES_HOST", "localhost")
PORT = int(os.environ.get("POSTGRES_PORT", "5432"))
DB = os.environ.get("POSTGRES_DB", "votes")
APP_PW = os.environ.get("VOTES_APP_PASSWORD", "")
OWNER_PW = os.environ.get("VOTES_OWNER_PASSWORD", "")
GOOD_PASSWORD = "correct horse battery staple"


def pytest_collection_modifyitems(config, items):
    if APP_PW and OWNER_PW:
        return
    skip = pytest.mark.skip(reason="VOTES_APP_PASSWORD / VOTES_OWNER_PASSWORD not set (needs a migrated PostgreSQL)")
    for item in items:
        if "kafka_publisher" not in item.nodeid and "test_validators" not in item.nodeid:
            item.add_marker(skip)


def make_config(**overrides) -> Config:
    base = dict(
        postgres_host=HOST, postgres_port=PORT, postgres_db=DB, postgres_user="votes_app",
        postgres_password=APP_PW, postgres_sslmode="disable",
        secret_key="test-secret-key-test-secret-key-test-secret-key",
        session_cookie_secure=False,
        argon2_memory_kib=1024, argon2_time_cost=1,      # cheap hashing keeps the suite fast
        rate_limit_per_minute=1000, max_failed_logins=3, lockout_minutes=15,
    )
    base.update(overrides)
    return Config(**base)


@pytest.fixture(scope="session")
def owner():
    conn = psycopg.connect(host=HOST, port=PORT, dbname=DB, user="votes_owner", password=OWNER_PW, autocommit=True)
    yield conn
    conn.close()


@pytest.fixture(autouse=True)
def _cleanup(owner):
    yield
    owner.execute("DELETE FROM polls WHERE title LIKE 'T:%'")
    owner.execute("DELETE FROM users WHERE username LIKE 'tu\\_%'")


@pytest.fixture
def fake_redis():
    return fakeredis.FakeRedis(decode_responses=True)


@pytest.fixture
def events():
    return RecordingPublisher()


@pytest.fixture
def app(fake_redis, events):
    return create_app(make_config(), redis_client=fake_redis, publisher=events)


@pytest.fixture
def client(app):
    return app.test_client()


def new_name() -> str:
    return "tu_" + uuid.uuid4().hex[:10]


def csrf(client) -> str:
    return client.get("/api/me").get_json()["csrf_token"]


def signup(client, name=None, password=GOOD_PASSWORD, **extra):
    name = name or new_name()
    res = client.post("/signup", json={"username": name, "email": f"{name}@example.com", "password": password, **extra},
                      headers={"X-CSRF-Token": csrf(client)})
    return name, res


def login(client, identifier, password=GOOD_PASSWORD):
    return client.post("/login", json={"identifier": identifier, "password": password},
                       headers={"X-CSRF-Token": csrf(client)})


def post(client, url, **kw):
    """POST with the CSRF header of the client's current session."""
    return client.post(url, headers={"X-CSRF-Token": csrf(client)}, **kw)


@pytest.fixture
def user(client):
    """A logged-in normal user."""
    name, res = signup(client)
    assert res.status_code == 201
    return name


@pytest.fixture
def admin_client(app, owner):
    """A logged-in administrator (made admin by the OWNER role, like `flask create-admin` would)."""
    c = app.test_client()
    name, res = signup(c)
    assert res.status_code == 201
    owner.execute("UPDATE users SET role = 'admin' WHERE username = %s", (name,))
    c.admin_name = name
    return c


@pytest.fixture
def open_poll(owner):
    """An open poll with two options, created straight in the DB. Returns (poll_id, [option ids])."""
    pid = owner.execute("INSERT INTO polls (title, status, opened_at) VALUES ('T: open poll', 'open', now()) RETURNING id").fetchone()[0]
    opts = [owner.execute("INSERT INTO poll_options (poll_id, label, position) VALUES (%s, %s, %s) RETURNING id",
                          (pid, label, i)).fetchone()[0] for i, label in enumerate(["Tea", "Coffee"], start=1)]
    return pid, opts
