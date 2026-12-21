-- =============================================================================
-- RUNTIME PRIVILEGES for votes_app.   Re-applied by db/migrate.py after every migration run.
--
-- Rule: start from zero, then grant the least that each table needs. The first
-- statements wipe whatever votes_app had, so a manual GRANT someone added in a hurry
-- is removed the next time migrations run (privilege drift cannot survive a deploy).
-- Must run as votes_owner (the owner of the tables).
-- =============================================================================

REVOKE ALL ON ALL TABLES    IN SCHEMA public FROM votes_app;
REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM votes_app;
REVOKE ALL ON ALL TABLES    IN SCHEMA public FROM PUBLIC;
REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM PUBLIC;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA public FROM PUBLIC;

-- users: no DELETE (accounts are suspended, not erased) and UPDATE is limited to the
-- columns the application legitimately changes. id, username, email, created_at are immutable to it.
GRANT SELECT, INSERT ON users TO votes_app;
GRANT UPDATE (password_hash, role, status, failed_login_count, locked_until, last_login_at, updated_at)
    ON users TO votes_app;
GRANT USAGE ON SEQUENCE users_id_seq TO votes_app;

-- polls and options: managed by admins through the vote service.
GRANT SELECT, INSERT, DELETE ON polls TO votes_app;
GRANT UPDATE (title, description, status, opened_at, closed_at, updated_at) ON polls TO votes_app;
GRANT USAGE ON SEQUENCE polls_id_seq TO votes_app;

GRANT SELECT, INSERT, DELETE ON poll_options TO votes_app;
GRANT UPDATE (label, position) ON poll_options TO votes_app;
GRANT USAGE ON SEQUENCE poll_options_id_seq TO votes_app;

-- ballots: DELETE only so a vote that could not be queued can be rolled back.
GRANT SELECT, INSERT, DELETE ON ballots TO votes_app;

-- votes: append-only for the app. The worker INSERTs, vote/result SELECT.
-- No UPDATE and no DELETE: a cast vote can never be altered through the application.
-- (Deleting a poll cascades to its votes with the table owner's rights, not votes_app's.)
GRANT SELECT, INSERT ON votes TO votes_app;
GRANT USAGE ON SEQUENCE votes_id_seq TO votes_app;

-- activity_log: append-only too, so the audit trail cannot be edited or erased by a compromised app.
GRANT SELECT, INSERT ON activity_log TO votes_app;
GRANT USAGE ON SEQUENCE activity_log_id_seq TO votes_app;

-- schema_migrations and everything else: no access at all.
