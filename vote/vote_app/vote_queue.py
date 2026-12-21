"""Publishes votes to the Redis queue.

Message format (JSON, shared contract with the worker -- see docs/architecture.md):
    {"vote_id": "<uuid4>", "poll_id": <int>, "option_id": <int>, "cast_at": "<ISO-8601 UTC timestamp>"}

The message deliberately carries NO user id: the tally cannot be linked back to a person.
"""
import json
import uuid
from datetime import datetime, timezone


class VoteQueue:
    def __init__(self, client, queue_name: str):
        self._client = client
        self._queue_name = queue_name

    def publish(self, poll_id: int, option_id: int) -> str:
        """Queue a vote and return its vote_id. Raises redis.RedisError on failure."""
        vote_id = str(uuid.uuid4())
        message = json.dumps(
            {
                "vote_id": vote_id,
                "poll_id": poll_id,
                "option_id": option_id,
                "cast_at": datetime.now(timezone.utc).isoformat(),
            }
        )
        # LPUSH here; the worker takes from the other end (RPOP/LMOVE RIGHT) => FIFO order.
        self._client.lpush(self._queue_name, message)
        return vote_id

    def ping(self) -> bool:
        return bool(self._client.ping())
