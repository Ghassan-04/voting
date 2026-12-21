# Database security: two roles, least privilege

| | `votes_owner` (migration role) | `votes_app` (application runtime role) |
|---|---|---|
| Used by | `db/migrate.py` only (a deploy-time job) | `vote`, `worker`, `result` services |
| Owns | the database, schema `public`, every table | nothing |
| Can create / alter / drop tables | yes | **no** |
| Can create roles, databases, schemas | no (not a superuser either) | **no** |
| Can connect to other databases | no | **no** |
| Row access | everything (it owns the tables) | table-by-table `SELECT/INSERT/UPDATE/DELETE`, only where needed |

Neither role is a superuser, has `CREATEROLE`, `CREATEDB`, `REPLICATION` or `BYPASSRLS`. The superuser (`postgres`) is used once, for bootstrap, and never by the application.

## Files

| File | Purpose |
|---|---|
| `db/bootstrap/001_roles.sql` | Run once as superuser. Creates both roles, moves ownership, closes default-open doors, sets session guard rails. Re-runnable (also rotates passwords). |
| `db/migrations/000N_*.sql` | Schema changes, applied in order by the owner role. |
| `db/grants/runtime_grants.sql` | The complete list of what `votes_app` may do. Re-applied after every migration run. |
| `db/migrate.py` | Migration runner (checksums, advisory lock, one transaction per migration). |
| `db/tests/test_roles.py` | 32 tests that try to break the rules against a real PostgreSQL. |

## What `votes_app` can do, table by table

| Table | Rights | Why |
|---|---|---|
| `users` | `SELECT`, `INSERT`; `UPDATE` only on `password_hash, role, status, failed_login_count, locked_until, last_login_at, updated_at` | Accounts are suspended, never deleted. `id`, `username`, `email`, `created_at` cannot be changed by the app. |
| `polls` | `SELECT`, `INSERT`, `DELETE`; `UPDATE` on `title, description, status, opened_at, closed_at, updated_at` | Admin dashboard. |
| `poll_options` | `SELECT`, `INSERT`, `DELETE`; `UPDATE` on `label, position` | Admin dashboard. |
| `ballots` | `SELECT`, `INSERT`, `DELETE` | `DELETE` only to hand a ballot back if a vote could not be queued. |
| `votes` | `SELECT`, `INSERT` | **Append-only.** A cast vote cannot be altered or removed through the app. (Deleting a poll cascades with the table owner's rights.) |
| `activity_log` | `SELECT`, `INSERT` | **Append-only** audit trail. |
| `schema_migrations` | nothing | Owner only. |

## First-time setup

```bash
# 1. As the PostgreSQL superuser, once. Passwords come from the environment, not the command line.
export VOTES_OWNER_PASSWORD='<16+ chars>'  VOTES_APP_PASSWORD='<16+ chars, different>'
psql -U postgres -d votes -v ON_ERROR_STOP=1 -f db/bootstrap/001_roles.sql

# 2. As the owner role (this is the deploy/migration step):
POSTGRES_HOST=... python db/migrate.py            # applies migrations, then re-applies runtime grants
python db/migrate.py --status

# 3. Services connect with POSTGRES_USER=votes_app and POSTGRES_PASSWORD=$VOTES_APP_PASSWORD.
# 4. First administrator (sign-up can only ever create normal users):
flask --app vote_app:create_app create-admin --username alice --email alice@example.com
```

`python db/migrate.py` needs `pip install "psycopg[binary]"`.

## Upgrading an existing database (the old `postgres` user + `db/init/001_create_votes.sql`)

1. Back up. 2. Drain the Redis `votes` queue (old-format messages are dead-lettered by the new worker). 3. Run the bootstrap (step 1 above); it makes `votes_owner` the owner of the database and schema. 4. Make the existing table belong to it: `ALTER TABLE votes OWNER TO votes_owner; ALTER SEQUENCE votes_id_seq OWNER TO votes_owner;` 5. `python db/migrate.py`. The old cats-vs-dogs votes become a real poll ("Cats or Dogs?") and keep their counts.

**Do not mount `db/init/001_create_votes.sql` any more**: it would create the table owned by the superuser, which is what this design removes. Mount `db/bootstrap/` instead (the SQL reads its two passwords from container environment variables) and run `db/migrate.py` as a one-shot job after the database is healthy.

## Other protections included

* One vote per user per poll is enforced by the **primary key of `ballots`** `(poll_id, user_id)`, so it holds even for simultaneous requests. A ballot records *that* you voted, not *what*; `votes` has no user column.
* A vote's `(poll_id, option_id)` is a composite foreign key, so an option can only be counted in its own poll.
* `votes_app` has `statement_timeout`, `lock_timeout`, `idle_in_transaction_session_timeout` and a connection limit.
* `runtime_grants.sql` starts with `REVOKE ALL`, so any manual over-grant disappears at the next migration run (tested).
* Passwords are hashed with Argon2id (parameters stored inside each hash; upgraded transparently at login).

## Known limits

* `REVOKE CONNECT ... FROM PUBLIC` on `postgres`/`template1` assumes nothing else on the cluster relies on PUBLIC access to them. Superusers are unaffected.
* All three services share the `votes_app` role. If you want to go further, split it into three login roles (`vote`: no access to `votes` UPDATE; `result`: `SELECT` only on polls/options/votes; `worker`: `INSERT` on votes and activity_log) by copying the grants file per role.
* Use TLS between services and PostgreSQL (`POSTGRES_SSLMODE=require` / `POSTGRES_SSL=true`) when they are not on the same private network.
