"""Small accessors for the objects create_app() builds, plus helpers shared by every blueprint."""
import hashlib
from typing import Optional

from flask import current_app, g, jsonify, render_template, request

from .events import build_event
from .security import wants_json


def cfg():
    return current_app.config["VOTE_CONFIG"]


def db():
    return current_app.extensions["db"]


def redis_client():
    return current_app.extensions["redis"]


def queue():
    return current_app.extensions["queue"]


def publisher():
    return current_app.extensions["events"]


def payload():
    """JSON body if the client sent JSON, otherwise the HTML form."""
    if request.is_json:
        data = request.get_json(silent=True)
        return data if isinstance(data, dict) else {}
    return request.form


def emit(topic: str, event_type: str, *, actor_id: Optional[int] = None, subject_type: Optional[str] = None,
         subject_id=None, data: Optional[dict] = None, key=None) -> None:
    """Fire-and-forget activity event. The actor defaults to the logged-in user."""
    if actor_id is None and g.get("user"):
        actor_id = g.user["id"]
    c = cfg()
    topic_name = {"auth": c.kafka_topic_auth, "votes": c.kafka_topic_votes, "admin": c.kafka_topic_admin}[topic]
    event = build_event(event_type, actor_user_id=actor_id, subject_type=subject_type, subject_id=subject_id,
                        ip=request.remote_addr, data=data)
    publisher().publish(topic_name, event, key=key if key is not None else (actor_id or subject_id))


def fail(http_status: int, message: str, template: Optional[str] = None, **context):
    """Error response in the shape the client asked for (JSON for fetch()/API, HTML page for browsers)."""
    if wants_json() or template is None:
        return jsonify(error=message), http_status
    return render_template(template, error=message, status=http_status, **context), http_status


def identifier_fingerprint(identifier: str) -> str:
    """Lets monitoring group failed logins per target without storing what was typed (it may be an e-mail)."""
    return hashlib.sha256(identifier.strip().lower().encode()).hexdigest()[:16]
