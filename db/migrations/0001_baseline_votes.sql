-- Baseline: the original votes table (identical to db/init/001_create_votes.sql).
-- Idempotent, so it is also safe on a database that already has the table AS LONG AS
-- that table is owned by votes_owner (see docs/database-security.md, "Upgrading").

CREATE TABLE IF NOT EXISTS votes (
    id              BIGSERIAL   PRIMARY KEY,
    vote_id         UUID        NOT NULL UNIQUE,
    selected_option VARCHAR(16) NOT NULL CHECK (selected_option IN ('a', 'b')),
    cast_at         TIMESTAMPTZ NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_votes_selected_option ON votes (selected_option);
