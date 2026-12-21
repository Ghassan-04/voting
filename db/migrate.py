#!/usr/bin/env python3
"""Database migration runner. Connects as the PRIVILEGED owner role, never as the app role.

    VOTES_OWNER_PASSWORD=... python db/migrate.py            # apply pending migrations + runtime grants
    VOTES_OWNER_PASSWORD=... python db/migrate.py --status   # list applied / pending

Settings (environment):
    POSTGRES_HOST (localhost)  POSTGRES_PORT (5432)  POSTGRES_DB (votes)
    MIGRATION_USER (votes_owner)
    VOTES_OWNER_PASSWORD  or  VOTES_OWNER_PASSWORD_FILE   (required)
    POSTGRES_SSLMODE (prefer)

Each migration runs in ONE transaction together with its bookkeeping row: it either
fully applies or leaves no trace. Applied files are checksummed; editing one after the
fact is refused (write a new migration instead). A PostgreSQL advisory lock stops two
runners from migrating at the same time.
"""
import argparse
import hashlib
import os
import sys
from pathlib import Path

import psycopg

HERE = Path(__file__).resolve().parent
MIGRATIONS_DIR = HERE / "migrations"
GRANTS_FILE = HERE / "grants" / "runtime_grants.sql"
LOCK_KEY = 7_451_001  # arbitrary constant shared by every runner


def read_secret(name: str) -> str:
    path = os.environ.get(f"{name}_FILE")
    if path:
        return Path(path).read_text(encoding="utf-8").strip()
    return os.environ.get(name, "")


def connect() -> psycopg.Connection:
    password = read_secret("VOTES_OWNER_PASSWORD")
    if not password:
        sys.exit("VOTES_OWNER_PASSWORD (or VOTES_OWNER_PASSWORD_FILE) is required")
    return psycopg.connect(
        host=os.environ.get("POSTGRES_HOST", "localhost"),
        port=int(os.environ.get("POSTGRES_PORT", "5432")),
        dbname=os.environ.get("POSTGRES_DB", "votes"),
        user=os.environ.get("MIGRATION_USER", "votes_owner"),
        password=password,
        sslmode=os.environ.get("POSTGRES_SSLMODE", "prefer"),
        autocommit=True,
        connect_timeout=10,
    )


def checksum(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def discover() -> list[tuple[str, str]]:
    files = sorted(MIGRATIONS_DIR.glob("[0-9][0-9][0-9][0-9]_*.sql"))
    return [(f.stem, f.read_text(encoding="utf-8")) for f in files]


def applied_versions(conn) -> dict[str, str]:
    conn.execute(
        """CREATE TABLE IF NOT EXISTS schema_migrations (
               version    TEXT PRIMARY KEY,
               checksum   TEXT        NOT NULL,
               applied_at TIMESTAMPTZ NOT NULL DEFAULT now())"""
    )
    return dict(conn.execute("SELECT version, checksum FROM schema_migrations").fetchall())


def run(status_only: bool) -> int:
    migrations = discover()
    with connect() as conn:
        conn.execute("SELECT pg_advisory_lock(%s)", (LOCK_KEY,))
        try:
            done = applied_versions(conn)

            for version, sql in migrations:  # tampering check first, before changing anything
                if version in done and done[version] != checksum(sql):
                    print(f"ERROR: {version} was already applied but the file has changed. "
                          "Never edit an applied migration; add a new one.", file=sys.stderr)
                    return 1

            pending = [(v, s) for v, s in migrations if v not in done]
            if status_only:
                for v, _ in migrations:
                    print(f"{'applied' if v in done else 'PENDING':8} {v}")
                return 0

            for version, sql in pending:
                print(f"applying {version} ...", flush=True)
                with conn.transaction():
                    conn.execute(sql)
                    conn.execute(
                        "INSERT INTO schema_migrations (version, checksum) VALUES (%s, %s)",
                        (version, checksum(sql)),
                    )
            print(f"{len(pending)} migration(s) applied, {len(migrations) - len(pending)} already up to date.")

            # Always re-apply the runtime grants: they are idempotent and self-correcting.
            with conn.transaction():
                conn.execute(GRANTS_FILE.read_text(encoding="utf-8"))
            print("runtime grants for votes_app re-applied.")
            return 0
        finally:
            conn.execute("SELECT pg_advisory_unlock(%s)", (LOCK_KEY,))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--status", action="store_true", help="only list applied/pending migrations")
    sys.exit(run(parser.parse_args().status))
