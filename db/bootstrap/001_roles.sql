-- =============================================================================
-- DATABASE BOOTSTRAP  (run ONCE, as a PostgreSQL superuser)
--
--   psql -U postgres -d votes -v ON_ERROR_STOP=1 -f db/bootstrap/001_roles.sql
--
-- Passwords are read from the *environment* (psql \getenv), never from the
-- command line, so they do not show up in `ps` or shell history:
--   VOTES_OWNER_PASSWORD   password of the migration/owner role
--   VOTES_APP_PASSWORD     password of the application runtime role
--   VOTES_TEST_PASSWORD    OPTIONAL. password of the CI role (votes_test). Only set
--                          this in GitHub Actions; if unset, votes_test is skipped.
--
-- Safe to re-run: roles are created if missing, and passwords/settings are
-- re-applied every time (that is also how you rotate a password).
--
-- Two permanent roles, two jobs (plus an optional CI role):
--   votes_owner  PRIVILEGED. Owns the database, schema and every table. Used only
--                by db/migrate.py. The application never connects with it.
--   votes_app    RESTRICTED. What vote / worker / result connect as. It gets
--                table-by-table DML rights from db/grants/runtime_grants.sql and
--                nothing else: no DDL, no CREATE ROLE, no other databases.
--   votes_test   CI ONLY. Created only when VOTES_TEST_PASSWORD is set (GitHub
--                Actions, against a throw-away database). Same rights as votes_app,
--                with a tighter connection limit and shorter timeouts. Never create
--                it on a staging/production database.
-- =============================================================================

\set ON_ERROR_STOP on
\getenv owner_pw VOTES_OWNER_PASSWORD
\getenv app_pw   VOTES_APP_PASSWORD

-- Refuse to continue with missing or weak secrets.
SELECT (:'owner_pw' <> '' AND length(:'owner_pw') >= 16
    AND :'app_pw'   <> '' AND length(:'app_pw')   >= 16
    AND :'owner_pw' <> :'app_pw') AS secrets_ok \gset
\if :secrets_ok
\else
  \echo 'ERROR: set VOTES_OWNER_PASSWORD and VOTES_APP_PASSWORD (>= 16 chars, different from each other).'
  \quit 1
\endif

-- ---- 1. Roles ---------------------------------------------------------------
-- Created without any dangerous attribute. Explicitly NOSUPERUSER / NOCREATEDB /
-- NOCREATEROLE / NOREPLICATION / NOBYPASSRLS so the intent is visible in the file.
SELECT format('CREATE ROLE votes_owner LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 5 PASSWORD %L', :'owner_pw')
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'votes_owner') \gexec

SELECT format('CREATE ROLE votes_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 60 PASSWORD %L', :'app_pw')
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'votes_app') \gexec

-- Re-assert attributes + rotate passwords on every run (covers a role that existed before).
SELECT format('ALTER ROLE votes_owner LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 5 PASSWORD %L', :'owner_pw') \gexec
SELECT format('ALTER ROLE votes_app   LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 60 PASSWORD %L', :'app_pw') \gexec

-- The runtime role must never be able to become the owner.
REVOKE votes_owner FROM votes_app;

-- ---- 2. Ownership: owner role owns the database and the schema ---------------------
SELECT format('ALTER DATABASE %I OWNER TO votes_owner', current_database()) \gexec
ALTER SCHEMA public OWNER TO votes_owner;

-- ---- 3. Close the doors PostgreSQL leaves open by default -----------------------
-- (a) Nobody but the two roles may even connect to this database.
SELECT format('REVOKE ALL ON DATABASE %I FROM PUBLIC', current_database()) \gexec
SELECT format('GRANT CONNECT ON DATABASE %I TO votes_owner, votes_app', current_database()) \gexec
-- The app role may not create schemas or temp tables in this database.
SELECT format('REVOKE CREATE, TEMPORARY ON DATABASE %I FROM votes_app', current_database()) \gexec

-- (b) "Cannot access unrelated databases": take CONNECT away from PUBLIC on the
--     maintenance databases. Superusers are unaffected. If another application on
--     this cluster relies on PUBLIC connecting to 'postgres' or 'template1',
--     give those roles an explicit GRANT CONNECT instead.
SELECT format('REVOKE CONNECT ON DATABASE %I FROM PUBLIC', datname)
FROM pg_database WHERE datname <> current_database() AND datallowconn \gexec

-- (c) Schema 'public': nobody can create objects in it except its owner.
--     (PostgreSQL 15+ already does this; older versions did not, so be explicit.)
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT  USAGE ON SCHEMA public TO votes_app;
REVOKE CREATE ON SCHEMA public FROM votes_app;

-- (d) Objects the owner creates in the future are not world-accessible. Functions
--     default to EXECUTE for PUBLIC; tables and sequences default to nothing.
ALTER DEFAULT PRIVILEGES FOR ROLE votes_owner IN SCHEMA public REVOKE ALL ON TABLES    FROM PUBLIC;
ALTER DEFAULT PRIVILEGES FOR ROLE votes_owner IN SCHEMA public REVOKE ALL ON SEQUENCES FROM PUBLIC;
ALTER DEFAULT PRIVILEGES FOR ROLE votes_owner IN SCHEMA public REVOKE ALL ON FUNCTIONS FROM PUBLIC;

-- ---- 4. Guard rails on the runtime role's sessions ------------------------------
SELECT format('ALTER ROLE votes_app IN DATABASE %I SET statement_timeout = ''15s''', current_database()) \gexec
SELECT format('ALTER ROLE votes_app IN DATABASE %I SET idle_in_transaction_session_timeout = ''30s''', current_database()) \gexec
SELECT format('ALTER ROLE votes_app IN DATABASE %I SET lock_timeout = ''5s''', current_database()) \gexec
SELECT format('ALTER ROLE votes_app IN DATABASE %I SET search_path = public', current_database()) \gexec
-- Migrations may legitimately run longer.
SELECT format('ALTER ROLE votes_owner IN DATABASE %I SET search_path = public', current_database()) \gexec

-- ---- 5. CI role for GitHub Actions (optional) ------------------------------------
-- Only runs when VOTES_TEST_PASSWORD is set. In a normal bootstrap it is skipped
-- and no votes_test role is created.
\getenv test_pw VOTES_TEST_PASSWORD
\if :{?test_pw}
  SELECT (:'test_pw' <> '') AS want_test \gset
\else
  \set want_test false
\endif
\if :want_test
  SELECT (length(:'test_pw') >= 16
      AND :'test_pw' <> :'owner_pw'
      AND :'test_pw' <> :'app_pw') AS test_ok \gset
  \if :test_ok
  \else
    \echo 'ERROR: VOTES_TEST_PASSWORD must be >= 16 chars and different from the other two passwords.'
    \quit 1
  \endif

  SELECT format('CREATE ROLE votes_test LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 10 PASSWORD %L', :'test_pw')
  WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'votes_test') \gexec
  SELECT format('ALTER ROLE votes_test LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 10 PASSWORD %L', :'test_pw') \gexec

  -- Never able to become the owner.
  REVOKE votes_owner FROM votes_test;

  -- Same table-level rights as the runtime role, inherited from votes_app, so
  -- db/grants/runtime_grants.sql does not need a second copy. Role settings
  -- (timeouts etc.) are NOT inherited, so they are set explicitly below.
  GRANT votes_app TO votes_test;

  -- Connect, use the schema, but no CREATE / TEMP.
  SELECT format('GRANT CONNECT ON DATABASE %I TO votes_test', current_database()) \gexec
  SELECT format('REVOKE CREATE, TEMPORARY ON DATABASE %I FROM votes_test', current_database()) \gexec
  GRANT  USAGE ON SCHEMA public TO votes_test;
  REVOKE CREATE ON SCHEMA public FROM votes_test;

  -- Tight guard rails: a hung CI test fails fast instead of stalling the runner.
  SELECT format('ALTER ROLE votes_test IN DATABASE %I SET statement_timeout = ''10s''', current_database()) \gexec
  SELECT format('ALTER ROLE votes_test IN DATABASE %I SET idle_in_transaction_session_timeout = ''15s''', current_database()) \gexec
  SELECT format('ALTER ROLE votes_test IN DATABASE %I SET lock_timeout = ''5s''', current_database()) \gexec
  SELECT format('ALTER ROLE votes_test IN DATABASE %I SET search_path = public', current_database()) \gexec

  \echo 'CI role votes_test is ready.'
\else
  \echo 'VOTES_TEST_PASSWORD not set: skipping votes_test.'
\endif

\echo 'Bootstrap complete: roles votes_owner (migrations) and votes_app (runtime) are ready.'