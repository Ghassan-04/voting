"""Proves the least-privilege claims against a REAL PostgreSQL (skipped if unreachable).

Prerequisites: db/bootstrap/001_roles.sql and db/migrate.py already applied.
    VOTES_OWNER_PASSWORD=... VOTES_APP_PASSWORD=... pytest db/tests -v
Optional: POSTGRES_HOST / POSTGRES_PORT / POSTGRES_DB
"""
import os
import uuid

import psycopg
import pytest
from psycopg import errors

HOST = os.environ.get("POSTGRES_HOST", "localhost")
PORT = int(os.environ.get("POSTGRES_PORT", "5432"))
DB = os.environ.get("POSTGRES_DB", "votes")
OWNER_PW = os.environ.get("VOTES_OWNER_PASSWORD", "")
APP_PW = os.environ.get("VOTES_APP_PASSWORD", "")


def _connect(user, password, dbname=DB):
    return psycopg.connect(host=HOST, port=PORT, dbname=dbname, user=user, password=password,
                           autocommit=True, connect_timeout=5)


@pytest.fixture(scope="module")
def owner():
    if not (OWNER_PW and APP_PW):
        pytest.skip("VOTES_OWNER_PASSWORD / VOTES_APP_PASSWORD not set")
    try:
        conn = _connect("votes_owner", OWNER_PW)
    except psycopg.OperationalError as exc:
        pytest.skip(f"database not reachable: {exc}")
    yield conn
    conn.close()


@pytest.fixture
def app(owner):
    conn = _connect("votes_app", APP_PW)
    yield conn
    conn.close()


@pytest.fixture
def user_and_poll(app, owner):
    """A throw-away user + open poll with two options, removed afterwards by the OWNER."""
    suffix = uuid.uuid4().hex[:8]
    uid = app.execute(
        "INSERT INTO users (username, email, password_hash) VALUES (%s, %s, 'x') RETURNING id",
        (f"t_{suffix}", f"t_{suffix}@example.com"),
    ).fetchone()[0]
    pid = app.execute("INSERT INTO polls (title, status) VALUES ('t', 'open') RETURNING id").fetchone()[0]
    oa = app.execute("INSERT INTO poll_options (poll_id, label, position) VALUES (%s,'A',1) RETURNING id", (pid,)).fetchone()[0]
    ob = app.execute("INSERT INTO poll_options (poll_id, label, position) VALUES (%s,'B',2) RETURNING id", (pid,)).fetchone()[0]
    yield uid, pid, oa, ob
    owner.execute("DELETE FROM polls WHERE id = %s", (pid,))
    owner.execute("DELETE FROM users WHERE id = %s", (uid,))


# ---- the role itself ---------------------------------------------------------------
def test_runtime_role_has_no_dangerous_attributes(owner):
    row = owner.execute(
        "SELECT rolsuper, rolcreatedb, rolcreaterole, rolreplication, rolbypassrls "
        "FROM pg_roles WHERE rolname = 'votes_app'").fetchone()
    assert row == (False, False, False, False, False)


def test_runtime_role_is_not_a_member_of_the_owner_role(app):
    with pytest.raises(errors.InsufficientPrivilege):
        app.execute("SET ROLE votes_owner")


def test_runtime_role_does_not_own_anything(owner):
    n = owner.execute(
        "SELECT count(*) FROM pg_class c JOIN pg_roles r ON r.oid = c.relowner "
        "WHERE r.rolname = 'votes_app' AND c.relnamespace = 'public'::regnamespace").fetchone()[0]
    assert n == 0


def test_owner_owns_tables_and_database(owner):
    tables = {r[0] for r in owner.execute(
        "SELECT tablename FROM pg_tables WHERE schemaname='public' AND tableowner='votes_owner'")}
    assert {"users", "polls", "poll_options", "ballots", "votes", "activity_log", "schema_migrations"} <= tables
    assert owner.execute("SELECT pg_get_userbyid(datdba) FROM pg_database WHERE datname = current_database()").fetchone()[0] == "votes_owner"


# ---- no DDL, no roles, no schemas ----------------------------------------------------
@pytest.mark.parametrize("sql", [
    "CREATE TABLE evil (id int)",
    "CREATE TEMP TABLE evil (id int)",
    "CREATE SCHEMA evil",
    "DROP TABLE votes",
    "ALTER TABLE votes ADD COLUMN x int",
    "ALTER TABLE users DISABLE TRIGGER ALL",
    "TRUNCATE votes",
    "TRUNCATE users CASCADE",
    "CREATE ROLE evil LOGIN",
    "CREATE USER evil",
    "ALTER ROLE votes_app SUPERUSER",
    "CREATE DATABASE evil",
    "CREATE INDEX evil_idx ON votes (cast_at)",
    "CREATE FUNCTION evil() RETURNS int LANGUAGE sql AS 'SELECT 1'",
    "CREATE EXTENSION IF NOT EXISTS pgcrypto",
])
def test_runtime_role_cannot_change_structure(app, sql):
    with pytest.raises((errors.InsufficientPrivilege, errors.FeatureNotSupported)):
        app.execute(sql)


def test_runtime_role_cannot_hand_out_privileges(owner, app):
    # PostgreSQL only WARNS when a non-owner issues GRANT (nothing is granted), so check the effect.
    app.execute("GRANT ALL ON votes TO PUBLIC")
    app.execute("GRANT ALL ON users TO votes_app")
    acl = owner.execute("SELECT relacl::text FROM pg_class WHERE relname = 'votes'").fetchone()[0]
    assert not any(entry.startswith("=") for entry in acl.strip("{}").split(","))  # no PUBLIC entry
    assert owner.execute("SELECT has_table_privilege('votes_app','users','DELETE')").fetchone()[0] is False


def test_runtime_role_cannot_read_migration_bookkeeping(app):
    with pytest.raises(errors.InsufficientPrivilege):
        app.execute("SELECT * FROM schema_migrations")


# ---- no access to unrelated databases ---------------------------------------------------
@pytest.mark.parametrize("other", ["postgres", "template1"])
def test_runtime_role_cannot_connect_to_other_databases(owner, other):
    with pytest.raises(psycopg.OperationalError, match="permission denied|not permitted|CONNECT"):
        _connect("votes_app", APP_PW, dbname=other)


# ---- table-by-table DML --------------------------------------------------------------------
def test_users_columns_that_may_and_may_not_be_updated(app, user_and_poll):
    uid = user_and_poll[0]
    app.execute("UPDATE users SET status = 'suspended', updated_at = now() WHERE id = %s", (uid,))
    for column in ("username", "email", "created_at", "id"):
        with pytest.raises(errors.InsufficientPrivilege):
            app.execute(f"UPDATE users SET {column} = {column} WHERE id = %s", (uid,))


def test_users_cannot_be_deleted_by_the_app(app, user_and_poll):
    with pytest.raises(errors.InsufficientPrivilege):
        app.execute("DELETE FROM users WHERE id = %s", (user_and_poll[0],))


def test_votes_are_append_only(app, user_and_poll):
    _, pid, oa, _ = user_and_poll
    vid = uuid.uuid4()
    app.execute("INSERT INTO votes (vote_id, poll_id, option_id, cast_at) VALUES (%s,%s,%s,now())", (vid, pid, oa))
    assert app.execute("SELECT count(*) FROM votes WHERE vote_id=%s", (vid,)).fetchone()[0] == 1
    with pytest.raises(errors.InsufficientPrivilege):
        app.execute("UPDATE votes SET option_id = option_id WHERE vote_id=%s", (vid,))
    with pytest.raises(errors.InsufficientPrivilege):
        app.execute("DELETE FROM votes WHERE vote_id=%s", (vid,))


def test_activity_log_is_append_only(app):
    eid = uuid.uuid4()
    app.execute("INSERT INTO activity_log (event_id, topic, event_type, occurred_at) VALUES (%s,'t','x',now())", (eid,))
    with pytest.raises(errors.InsufficientPrivilege):
        app.execute("UPDATE activity_log SET event_type='y' WHERE event_id=%s", (eid,))
    with pytest.raises(errors.InsufficientPrivilege):
        app.execute("DELETE FROM activity_log WHERE event_id=%s", (eid,))


def test_option_cannot_be_used_in_a_different_poll(app, user_and_poll):
    _, pid, _, _ = user_and_poll
    other = app.execute("INSERT INTO polls (title) VALUES ('other') RETURNING id").fetchone()[0]
    foreign = app.execute("INSERT INTO poll_options (poll_id, label) VALUES (%s,'Z') RETURNING id", (other,)).fetchone()[0]
    try:
        with pytest.raises(errors.ForeignKeyViolation):
            app.execute("INSERT INTO votes (vote_id, poll_id, option_id, cast_at) VALUES (%s,%s,%s,now())",
                        (uuid.uuid4(), pid, foreign))
    finally:
        app.execute("DELETE FROM polls WHERE id=%s", (other,))


# ---- the business rule lives in the database too -----------------------------------------------
def test_one_ballot_per_user_per_poll(app, user_and_poll):
    uid, pid, _, _ = user_and_poll
    app.execute("INSERT INTO ballots (poll_id, user_id) VALUES (%s,%s)", (pid, uid))
    with pytest.raises(errors.UniqueViolation):
        app.execute("INSERT INTO ballots (poll_id, user_id) VALUES (%s,%s)", (pid, uid))


def test_usernames_and_emails_are_unique_case_insensitively(app, user_and_poll):
    uid = user_and_poll[0]
    name, email = app.execute("SELECT username, email FROM users WHERE id=%s", (uid,)).fetchone()
    with pytest.raises(errors.UniqueViolation):
        app.execute("INSERT INTO users (username,email,password_hash) VALUES (%s,%s,'x')", (name.upper(), "other@example.com"))
    with pytest.raises(errors.UniqueViolation):
        app.execute("INSERT INTO users (username,email,password_hash) VALUES (%s,%s,'x')", ("someone_else", email.upper()))


def test_deleting_a_poll_cascades_even_though_app_cannot_delete_votes(app, user_and_poll):
    uid, pid, oa, _ = user_and_poll
    app.execute("INSERT INTO ballots (poll_id, user_id) VALUES (%s,%s)", (pid, uid))
    app.execute("INSERT INTO votes (vote_id, poll_id, option_id, cast_at) VALUES (%s,%s,%s,now())", (uuid.uuid4(), pid, oa))
    app.execute("DELETE FROM polls WHERE id=%s", (pid,))
    assert app.execute("SELECT count(*) FROM votes WHERE poll_id=%s", (pid,)).fetchone()[0] == 0
    assert app.execute("SELECT count(*) FROM poll_options WHERE poll_id=%s", (pid,)).fetchone()[0] == 0
    assert app.execute("SELECT count(*) FROM ballots WHERE poll_id=%s", (pid,)).fetchone()[0] == 0


# ---- drift repair ---------------------------------------------------------------------------------
def test_manual_over_grant_is_removed_by_the_next_migration_run(owner, app):
    owner.execute("GRANT DELETE ON votes TO votes_app")
    app.execute("SELECT 1")
    import subprocess, sys, pathlib
    env = {**os.environ, "VOTES_OWNER_PASSWORD": OWNER_PW}
    migrate = pathlib.Path(__file__).resolve().parents[1] / "migrate.py"
    subprocess.run([sys.executable, str(migrate)], env=env, check=True, capture_output=True)
    with pytest.raises(errors.InsufficientPrivilege):
        app.execute("DELETE FROM votes WHERE false")
