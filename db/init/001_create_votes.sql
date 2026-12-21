-- Schema for the voting app. Safe to run more than once.
-- Written for PostgreSQL 13+.
-- In a postgres container, files in /docker-entrypoint-initdb.d run in alphabetical order
-- on first start of an empty data directory (that wiring is part of your DevOps work).

CREATE TABLE IF NOT EXISTS votes (
    id              BIGSERIAL   PRIMARY KEY,
    -- vote_id comes from the Flask app (UUID per vote). The UNIQUE constraint is what makes
    -- re-processing the same queue message harmless (worker uses ON CONFLICT DO NOTHING).
    vote_id         UUID        NOT NULL UNIQUE,
    selected_option VARCHAR(16) NOT NULL CHECK (selected_option IN ('a', 'b')),
    -- when the user voted (set by the vote service)
    cast_at         TIMESTAMPTZ NOT NULL,
    -- when the worker stored the row
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Speeds up the GROUP BY used by the result service.
CREATE INDEX IF NOT EXISTS idx_votes_selected_option ON votes (selected_option);
