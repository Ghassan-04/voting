"""What goes to Kafka: the right events, nothing sensitive, and Kafka trouble never breaks the site."""
import json

import pytest

from conftest import GOOD_PASSWORD, csrf, login, make_config, post, signup
from vote_app import create_app
from vote_app.config import Config
from vote_app.events import KafkaPublisher, NullPublisher, build_event, create_publisher


def test_signup_login_vote_and_logout_emit_events(app, events, open_poll):
    pid, (a, _) = open_poll
    c = app.test_client()
    name, _ = signup(c)
    post(c, f"/polls/{pid}/vote", json={"option_id": a})
    post(c, "/logout", json={})
    login(c, name, "wrong password!!")
    assert events.types() == ["user.signed_up", "vote.cast", "user.logged_out", "user.login_failed"]
    topics = [t for t, _, _ in events.sent]
    assert topics == ["auth.events", "vote.events", "auth.events", "auth.events"]


def test_events_never_contain_secrets_or_the_chosen_option(app, events, open_poll):
    pid, (a, _) = open_poll
    c = app.test_client()
    name, _ = signup(c)
    login(c, name, "wrong password!!")
    post(c, f"/polls/{pid}/vote", json={"option_id": a})
    blob = json.dumps([e for _, e, _ in events.sent])
    assert GOOD_PASSWORD not in blob and "wrong password" not in blob
    assert f"{name}@example.com" not in blob                       # no e-mail addresses
    vote_event = next(e for _, e, _ in events.sent if e["type"] == "vote.cast")
    assert vote_event["subject_id"] == str(pid)
    assert "option" not in json.dumps(vote_event) and "vote_id" not in vote_event["data"]


def test_admin_actions_are_audited(app, admin_client, events, owner):
    admin_client.post("/admin/polls/new", data={"title": "T: audited", "options": "a\nb", "csrf_token": csrf(admin_client)})
    pid = owner.execute("SELECT id FROM polls WHERE title='T: audited'").fetchone()[0]
    post(admin_client, f"/admin/polls/{pid}/open")
    post(admin_client, f"/admin/polls/{pid}/close")
    post(admin_client, f"/admin/polls/{pid}/delete")
    admin_events = [(t, e) for t, e, _ in events.sent if t == "admin.audit"]
    assert [e["type"] for _, e in admin_events] == ["poll.created", "poll.opened", "poll.closed", "poll.deleted"]
    assert all(e["actor_user_id"] for _, e in admin_events)


def test_lockout_is_reported(app, events):
    name, _ = signup(app.test_client())
    for _ in range(3):
        login(app.test_client(), name, "wrong password!!")
    assert "user.locked_out" in events.types()


def test_event_envelope():
    e = build_event("x.y", actor_user_id=5, subject_type="poll", subject_id=9, ip="1.2.3.4", data={"k": 1})
    assert e["schema_version"] == 1 and e["type"] == "x.y" and e["subject_id"] == "9" and e["source"] == "vote"
    assert len(e["event_id"]) == 36 and e["occurred_at"].endswith("+00:00")


def test_no_kafka_configured_means_null_publisher():
    assert isinstance(create_publisher(Config()), NullPublisher)
    assert isinstance(create_publisher(Config(kafka_bootstrap_servers="kafka:9092")), KafkaPublisher)


class ExplodingProducer:
    def produce(self, *a, **k):
        raise BufferError("local queue full")

    def poll(self, *a):
        pass

    def flush(self, *a):
        pass


def test_kafka_publisher_swallows_errors_so_the_site_keeps_working():
    pub = KafkaPublisher(Config(kafka_bootstrap_servers="kafka:9092"))
    pub._producer = ExplodingProducer()
    pub.publish("auth.events", build_event("user.login_succeeded"), key=1)      # must not raise


def test_kafka_publisher_uses_reliable_producer_settings(monkeypatch):
    captured = {}

    class Fake:
        def __init__(self, settings):
            captured.update(settings)

    import confluent_kafka
    monkeypatch.setattr(confluent_kafka, "Producer", Fake)
    KafkaPublisher(Config(kafka_bootstrap_servers="kafka:9092", kafka_sasl_mechanism="PLAIN",
                          kafka_sasl_username="u", kafka_sasl_password="p"))._get_producer()
    assert captured["bootstrap.servers"] == "kafka:9092"
    assert captured["acks"] == "all" and captured["enable.idempotence"] is True
    assert captured["sasl.username"] == "u"


def test_login_works_when_kafka_is_broken(fake_redis):
    pub = KafkaPublisher(Config(kafka_bootstrap_servers="kafka:9092"))
    pub._producer = ExplodingProducer()
    app = create_app(make_config(), redis_client=fake_redis, publisher=pub)
    c = app.test_client()
    name, res = signup(c)
    assert res.status_code == 201 and login(app.test_client(), name).status_code == 200
