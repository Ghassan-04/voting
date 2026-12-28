"""Activity events -> Kafka.

Every interesting thing that happens (sign-up, login, vote cast, admin action) becomes one small JSON
event on a Kafka topic. The worker consumes them into the `activity_log` table that the admin
dashboard reads. Events never contain passwords, tokens, e-mail addresses, or WHICH option a user chose.

Publishing is best-effort by design: a Kafka outage must never stop people from logging in or voting,
so `publish()` never raises. The trade-off is documented in docs/kafka-events.md.
"""
import json
import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from .config import Config

log = logging.getLogger("vote.events")


def build_event(event_type: str, *, actor_user_id=None, subject_type=None, subject_id=None,
                ip=None, data: Optional[dict] = None) -> dict:
    return {
        "schema_version": 1,
        "event_id": str(uuid.uuid4()),          # idempotency key for the consumer
        "type": event_type,
        "occurred_at": datetime.now(timezone.utc).isoformat(),
        "source": "vote",
        "actor_user_id": actor_user_id,
        "subject_type": subject_type,
        "subject_id": None if subject_id is None else str(subject_id),
        "ip": ip,
        "data": data or {},
    }


class NullPublisher:
    """Used when KAFKA_BOOTSTRAP_SERVERS is not set."""
    enabled = False

    def publish(self, topic: str, event: dict, key: Any = None) -> None:
        return None

    def flush(self, timeout: float = 5.0) -> None:
        return None


class RecordingPublisher(NullPublisher):
    """Test double: remembers what would have been sent."""
    enabled = True

    def __init__(self):
        self.sent: list[tuple[str, dict, Any]] = []

    def publish(self, topic, event, key=None):
        self.sent.append((topic, event, key))

    def types(self) -> list[str]:
        return [e["type"] for _, e, _ in self.sent]


class KafkaPublisher:
    enabled = True

    def __init__(self, config: Config):
        self._config = config
        self._producer = None   # created on first use, i.e. AFTER gunicorn forked the worker process

    def _get_producer(self):
        if self._producer is None:
            from confluent_kafka import Producer  # imported lazily so tests/dev without Kafka never need it

            c = self._config
            settings = {
                "bootstrap.servers": c.kafka_bootstrap_servers,
                "client.id": c.kafka_client_id,
                "security.protocol": c.kafka_security_protocol,
                "enable.idempotence": True,      # retries cannot create duplicates / reorder
                "acks": "all",
                "linger.ms": 20,                 # tiny batching window
                "message.timeout.ms": 10_000,    # give up on a message after 10 s
                "socket.timeout.ms": 5_000,
                "compression.type": "lz4",
            }
            if c.kafka_ssl_ca_location:
                settings["ssl.ca.location"] = c.kafka_ssl_ca_location   # trust the step-ca root
            if c.kafka_sasl_mechanism:
                settings.update({
                    "sasl.mechanism": c.kafka_sasl_mechanism,
                    "sasl.username": c.kafka_sasl_username,
                    "sasl.password": c.kafka_sasl_password,
                })
            self._producer = Producer(settings)
        return self._producer

    def publish(self, topic: str, event: dict, key: Any = None) -> None:
        try:
            producer = self._get_producer()
            producer.produce(
                topic,
                key=None if key is None else str(key),   # same key -> same partition -> ordered per user/poll
                value=json.dumps(event, separators=(",", ":")),
                on_delivery=self._on_delivery,
            )
            producer.poll(0)                              # serve delivery callbacks, never blocks
        except Exception:                                 # BufferError (queue full), KafkaException, ...
            log.exception("could not publish event", extra={"topic": topic, "event_type": event.get("type")})

    @staticmethod
    def _on_delivery(err, msg):
        if err is not None:
            log.error("event delivery failed", extra={"topic": msg.topic(), "error": str(err)})

    def flush(self, timeout: float = 5.0) -> None:
        if self._producer is not None:
            self._producer.flush(timeout)


def create_publisher(config: Config):
    return KafkaPublisher(config) if config.kafka_bootstrap_servers else NullPublisher()
