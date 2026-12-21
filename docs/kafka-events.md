# Kafka: activity events

## What goes through Kafka, and what deliberately does not

| Path | Technology | Why |
|---|---|---|
| Cast vote → tally | **Redis list** (unchanged) | The reliable-queue pattern (processing list, ack after store, dead-letter list) already works and is tested. Replacing it would add risk and no feature. |
| Activity / audit events | **Kafka** | Several independent facts (auth, votes, admin actions) that more than one consumer may want, and that benefit from retention and replay. |

```
vote service ──produce──▶ auth.events    ─┐
                          vote.events    ─┼──▶ worker (consumer group "activity-writer") ──▶ activity_log ──▶ admin dashboard
                          admin.audit    ─┘
```

| Service | Role |
|---|---|
| `vote` | **Producer.** Publishes events from request handlers. |
| `worker` | **Consumer.** Writes events into `activity_log`. Has a second hosted service next to the Redis vote loop. |
| `result` | Not involved. It only needs vote counts, which already arrive via PostgreSQL. |

Kafka is **optional**: with `KAFKA_BOOTSTRAP_SERVERS` empty, `vote` uses a no-op publisher and the worker does not start a consumer. The dashboard's activity page then simply stays empty.

## Topics and events

| Topic | Events (`type`) |
|---|---|
| `auth.events` | `user.signed_up`, `user.login_succeeded`, `user.login_failed` (reason: `unknown_user`/`wrong_password`/`locked`), `user.locked_out`, `user.login_denied` (suspended), `user.logged_out` |
| `vote.events` | `vote.cast` |
| `admin.audit` | `poll.created`, `poll.updated`, `poll.opened`, `poll.closed`, `poll.deleted`, `user.suspended`, `user.reactivated`, `user.role_changed` |

Envelope (JSON, `schema_version` 1): `event_id` (UUID, the idempotency key), `type`, `occurred_at` (UTC ISO-8601), `source`, `actor_user_id`, `subject_type`, `subject_id`, `ip`, `data`.
Message **key**: the actor's id (or the subject id), so one user's events stay ordered within a partition.

**Never in an event:** passwords, e-mail addresses (failed logins carry a short hash of the typed identifier instead), the option someone voted for, or the `vote_id`. Either of the last two would let anyone who can read the stream link a person to their choice.

## Delivery guarantees (be aware of these)

* **Consumer side: at-least-once, effectively once.** Offsets are committed only after the row is stored; `activity_log.event_id` is `UNIQUE` with `ON CONFLICT DO NOTHING`, so redelivery is harmless. Database outages are retried with backoff; an unparseable or DB-rejected message is logged with its payload and skipped so it cannot block the topic.
* **Producer side: best effort, on purpose.** Producer settings are `acks=all`, idempotence on, 10 s message timeout, but `publish()` never raises: a Kafka outage must not stop people logging in or voting. If the broker is unreachable for longer than the timeout, those events are lost (an error is logged). If you need guaranteed audit capture, the next step is a transactional outbox table written in the same DB transaction as the action.
* The audit trail is append-only for the application role (`INSERT`/`SELECT` only).

## Configuration

`vote`: `KAFKA_BOOTSTRAP_SERVERS`, `KAFKA_CLIENT_ID`, `KAFKA_SECURITY_PROTOCOL`, `KAFKA_SASL_MECHANISM`, `KAFKA_SASL_USERNAME`, `KAFKA_SASL_PASSWORD[_FILE]`, `KAFKA_TOPIC_AUTH`, `KAFKA_TOPIC_VOTES`, `KAFKA_TOPIC_ADMIN`.
`worker`: `KAFKA_BOOTSTRAP_SERVERS`, `KAFKA_GROUP_ID` (default `activity-writer`), `KAFKA_TOPICS` (comma list), `KAFKA_SECURITY_PROTOCOL`, `KAFKA_SASL_*`.

Create the topics explicitly in production (broker auto-create is a dev convenience), e.g. 3 partitions each, `retention.ms` of 30 days for `auth.events`/`vote.events` and longer for `admin.audit`.

## Wiring it up (your part: nothing here changes compose or Dockerfiles)

A single-node development broker (KRaft, no ZooKeeper) to add to a compose file:

```yaml
  kafka:
    image: apache/kafka:3.8.0
    environment:
      KAFKA_NODE_ID: 1
      KAFKA_PROCESS_ROLES: broker,controller
      KAFKA_LISTENERS: PLAINTEXT://:9092,CONTROLLER://:9093
      KAFKA_ADVERTISED_LISTENERS: PLAINTEXT://kafka:9092
      KAFKA_CONTROLLER_LISTENER_NAMES: CONTROLLER
      KAFKA_LISTENER_SECURITY_PROTOCOL_MAP: CONTROLLER:PLAINTEXT,PLAINTEXT:PLAINTEXT
      KAFKA_CONTROLLER_QUORUM_VOTERS: 1@kafka:9093
      KAFKA_OFFSETS_TOPIC_REPLICATION_FACTOR: 1
      KAFKA_TRANSACTION_STATE_LOG_REPLICATION_FACTOR: 1
      KAFKA_TRANSACTION_STATE_LOG_MIN_ISR: 1
```

then set `KAFKA_BOOTSTRAP_SERVERS=kafka:9092` on `vote` and `worker`.

* The Python wheels for `confluent-kafka`, `argon2-cffi` and `psycopg[binary]` bundle their native libraries on glibc images (`python:*-slim`).
* The worker uses `Confluent.Kafka`, which bundles `librdkafka`. If the worker image is Alpine and the consumer fails with a `librdkafka` load error, add `apk add librdkafka` (or use a Debian-based runtime image).
