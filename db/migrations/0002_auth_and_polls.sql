-- Users, polls, options and one-ballot-per-user-per-poll.
-- Runs as votes_owner (see db/migrate.py), so everything created here is owned by it.

-- ---- users ------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS users (
    id                 BIGSERIAL    PRIMARY KEY,
    username           VARCHAR(32)  NOT NULL CHECK (username ~ '^[A-Za-z0-9_.-]{3,32}$'),
    email              VARCHAR(254) NOT NULL CHECK (position('@' in email) > 1),
    -- Argon2id PHC string ($argon2id$v=19$m=...). The plaintext password is never stored.
    password_hash      TEXT         NOT NULL,
    role               VARCHAR(16)  NOT NULL DEFAULT 'user'   CHECK (role   IN ('user', 'admin')),
    status             VARCHAR(16)  NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'suspended')),
    -- brute-force protection: reset on successful login, lock after too many failures
    failed_login_count INTEGER      NOT NULL DEFAULT 0,
    locked_until       TIMESTAMPTZ,
    last_login_at      TIMESTAMPTZ,
    created_at         TIMESTAMPTZ  NOT NULL DEFAULT now(),
    updated_at         TIMESTAMPTZ  NOT NULL DEFAULT now()
);
-- Case-insensitive uniqueness: "Alice" and "alice" are the same person.
CREATE UNIQUE INDEX IF NOT EXISTS users_username_lower_key ON users (lower(username));
CREATE UNIQUE INDEX IF NOT EXISTS users_email_lower_key    ON users (lower(email));

-- ---- polls -------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS polls (
    id          BIGSERIAL    PRIMARY KEY,
    title       VARCHAR(200) NOT NULL CHECK (length(btrim(title)) > 0),
    description VARCHAR(2000) NOT NULL DEFAULT '',
    -- draft = not visible to voters, open = accepting votes, closed = results only
    status      VARCHAR(16)  NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'open', 'closed')),
    created_by  BIGINT       REFERENCES users (id) ON DELETE SET NULL,
    created_at  TIMESTAMPTZ  NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ  NOT NULL DEFAULT now(),
    opened_at   TIMESTAMPTZ,
    closed_at   TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS idx_polls_status ON polls (status);

CREATE TABLE IF NOT EXISTS poll_options (
    id       BIGSERIAL    PRIMARY KEY,
    poll_id  BIGINT       NOT NULL REFERENCES polls (id) ON DELETE CASCADE,
    label    VARCHAR(100) NOT NULL CHECK (length(btrim(label)) > 0),
    position INTEGER      NOT NULL DEFAULT 0,
    -- lets votes reference (poll_id, option_id) so an option can only be used in ITS poll
    UNIQUE (poll_id, id)
);
CREATE INDEX IF NOT EXISTS idx_poll_options_poll ON poll_options (poll_id, position);

-- ---- ballots: the "one vote per poll per user" rule -----------------------------
-- A ballot records THAT a user voted, never WHAT they voted for (the choice lives in
-- votes, which has no user column), so the tally is not linkable to a person.
-- The primary key is what actually enforces the rule, even under concurrent requests.
CREATE TABLE IF NOT EXISTS ballots (
    poll_id    BIGINT      NOT NULL REFERENCES polls (id) ON DELETE CASCADE,
    user_id    BIGINT      NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (poll_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_ballots_user ON ballots (user_id);

-- ---- votes become poll-aware ----------------------------------------------------------
ALTER TABLE votes ADD COLUMN IF NOT EXISTS poll_id   BIGINT;
ALTER TABLE votes ADD COLUMN IF NOT EXISTS option_id BIGINT;

-- Carry the original cats-vs-dogs votes over into a real poll so no data is lost.
DO $$
DECLARE
    legacy_poll BIGINT;
BEGIN
    IF EXISTS (SELECT 1 FROM information_schema.columns
               WHERE table_schema = 'public' AND table_name = 'votes' AND column_name = 'selected_option') THEN
        INSERT INTO polls (title, description, status, opened_at)
        VALUES ('Cats or Dogs?', 'The original poll.', 'open', now())
        RETURNING id INTO legacy_poll;

        INSERT INTO poll_options (poll_id, label, position) VALUES
            (legacy_poll, 'Cats', 1),
            (legacy_poll, 'Dogs', 2);

        UPDATE votes v
           SET poll_id = legacy_poll,
               option_id = (SELECT o.id FROM poll_options o
                             WHERE o.poll_id = legacy_poll
                               AND o.label = CASE v.selected_option WHEN 'a' THEN 'Cats' ELSE 'Dogs' END)
         WHERE v.poll_id IS NULL;

        ALTER TABLE votes DROP COLUMN selected_option;   -- also drops its CHECK and index
    END IF;
END $$;

ALTER TABLE votes ALTER COLUMN poll_id   SET NOT NULL;
ALTER TABLE votes ALTER COLUMN option_id SET NOT NULL;

-- Composite FK: the option must belong to the same poll. Default NO ACTION (checked at
-- the end of the statement) so deleting a poll can cascade to its options AND votes.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'votes_poll_option_fk') THEN
        ALTER TABLE votes
            ADD CONSTRAINT votes_poll_option_fk
            FOREIGN KEY (poll_id, option_id) REFERENCES poll_options (poll_id, id);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'votes_poll_fk') THEN
        ALTER TABLE votes
            ADD CONSTRAINT votes_poll_fk
            FOREIGN KEY (poll_id) REFERENCES polls (id) ON DELETE CASCADE;
    END IF;
END $$;

-- Speeds up the per-option GROUP BY used by the result service.
CREATE INDEX IF NOT EXISTS idx_votes_poll_option ON votes (poll_id, option_id);
