-- Append-only activity log, filled by the worker from Kafka and read by the admin dashboard.
CREATE TABLE IF NOT EXISTS activity_log (
    id            BIGSERIAL    PRIMARY KEY,
    -- Producer-generated UUID. UNIQUE makes Kafka redelivery harmless (ON CONFLICT DO NOTHING).
    event_id      UUID         NOT NULL UNIQUE,
    topic         VARCHAR(100) NOT NULL,
    event_type    VARCHAR(64)  NOT NULL,
    actor_user_id BIGINT,                      -- no FK on purpose: the log must outlive users
    subject_type  VARCHAR(32),
    subject_id    VARCHAR(64),
    ip            VARCHAR(45),
    data          JSONB        NOT NULL DEFAULT '{}'::jsonb,
    occurred_at   TIMESTAMPTZ  NOT NULL,
    recorded_at   TIMESTAMPTZ  NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_activity_occurred ON activity_log (occurred_at DESC);
CREATE INDEX IF NOT EXISTS idx_activity_type     ON activity_log (event_type, occurred_at DESC);
CREATE INDEX IF NOT EXISTS idx_activity_actor    ON activity_log (actor_user_id, occurred_at DESC);
