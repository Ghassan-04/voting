import json
import threading

import redis

from conftest import GOOD_PASSWORD, csrf, login, post, signup
from vote_app import create_app
from conftest import make_config


def vote(client, poll_id, option_id):
    return post(client, f"/polls/{poll_id}/vote", json={"option_id": option_id})


def test_anonymous_cannot_vote(client, open_poll, fake_redis):
    pid, (a, _) = open_poll
    assert vote(client, pid, a).status_code == 401
    assert fake_redis.llen("votes") == 0


def test_vote_is_queued_without_any_user_identity(client, user, open_poll, fake_redis, owner):
    pid, (a, _) = open_poll
    res = vote(client, pid, a)
    assert res.status_code == 202
    (raw,) = fake_redis.lrange("votes", 0, -1)
    msg = json.loads(raw)
    assert msg["poll_id"] == pid and msg["option_id"] == a and msg["vote_id"] == res.get_json()["vote_id"]
    assert set(msg) == {"vote_id", "poll_id", "option_id", "cast_at"}      # no user id: ballots stay secret
    assert owner.execute("SELECT count(*) FROM ballots WHERE poll_id=%s", (pid,)).fetchone()[0] == 1


def test_a_user_can_vote_only_once_per_poll(client, user, open_poll, fake_redis):
    pid, (a, b) = open_poll
    assert vote(client, pid, a).status_code == 202
    again = vote(client, pid, b)
    assert again.status_code == 409 and "already voted" in again.get_json()["error"]
    assert fake_redis.llen("votes") == 1


def test_simultaneous_double_click_counts_exactly_once(app, open_poll, fake_redis):
    pid, (a, b) = open_poll
    seed_client = app.test_client()
    name, _ = signup(seed_client)
    codes, barrier = [], threading.Barrier(8)

    def attempt(option):
        c = app.test_client()
        login(c, name)
        token = csrf(c)
        barrier.wait()
        codes.append(c.post(f"/polls/{pid}/vote", json={"option_id": option}, headers={"X-CSRF-Token": token}).status_code)

    threads = [threading.Thread(target=attempt, args=(a if i % 2 else b,)) for i in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(codes) == [202] + [409] * 7
    assert fake_redis.llen("votes") == 1


def test_different_users_each_get_one_vote(app, open_poll, fake_redis):
    pid, (a, b) = open_poll
    for option in (a, a, b):
        c = app.test_client()
        signup(c)
        assert vote(c, pid, option).status_code == 202
    assert fake_redis.llen("votes") == 3


def test_same_user_can_vote_in_different_polls(client, user, open_poll, owner, fake_redis):
    pid, (a, _) = open_poll
    p2 = owner.execute("INSERT INTO polls (title, status) VALUES ('T: second', 'open') RETURNING id").fetchone()[0]
    o2 = owner.execute("INSERT INTO poll_options (poll_id, label) VALUES (%s, 'X') RETURNING id", (p2,)).fetchone()[0]
    assert vote(client, pid, a).status_code == 202
    assert vote(client, p2, o2).status_code == 202


def test_closed_and_draft_polls_reject_votes(client, user, open_poll, owner):
    pid, (a, _) = open_poll
    owner.execute("UPDATE polls SET status='closed' WHERE id=%s", (pid,))
    assert vote(client, pid, a).status_code == 409
    owner.execute("UPDATE polls SET status='draft' WHERE id=%s", (pid,))
    assert vote(client, pid, a).status_code == 404


def test_option_from_another_poll_or_garbage_is_rejected(client, user, open_poll, owner, fake_redis):
    pid, _ = open_poll
    other = owner.execute("INSERT INTO polls (title, status) VALUES ('T: other', 'open') RETURNING id").fetchone()[0]
    foreign = owner.execute("INSERT INTO poll_options (poll_id, label) VALUES (%s, 'Z') RETURNING id", (other,)).fetchone()[0]
    assert vote(client, pid, foreign).status_code == 400
    for bad in ("abc", None, -1, 0, 1.5, [1], {"a": 1}):
        assert post(client, f"/polls/{pid}/vote", json={"option_id": bad}).status_code == 400
    assert vote(client, 99999999, 1).status_code == 404
    assert fake_redis.llen("votes") == 0


def test_suspended_user_cannot_vote(client, user, open_poll, owner):
    pid, (a, _) = open_poll
    owner.execute("UPDATE users SET status='suspended' WHERE username=%s", (user,))
    assert vote(client, pid, a).status_code == 401


def test_redis_outage_gives_503_and_gives_the_ballot_back(fake_redis, events, open_poll, owner):
    class BrokenRedis:
        def lpush(self, *a, **k):
            raise redis.ConnectionError("down")

        def ping(self):
            raise redis.ConnectionError("down")

        incr = lambda self, *a: 1
        expire = lambda self, *a: True

    pid, (a, _) = open_poll
    app = create_app(make_config(), redis_client=BrokenRedis(), publisher=events)
    c = app.test_client()
    signup(c)
    assert vote(c, pid, a).status_code == 503
    assert owner.execute("SELECT count(*) FROM ballots WHERE poll_id=%s", (pid,)).fetchone()[0] == 0   # user may retry
    assert c.get("/health").status_code == 503


def test_results_are_hidden_until_you_have_voted(client, user, open_poll, owner):
    pid, (a, _) = open_poll
    assert b"Results" not in client.get(f"/polls/{pid}").data
    vote(client, pid, a)
    owner.execute("INSERT INTO votes (vote_id, poll_id, option_id, cast_at) VALUES (gen_random_uuid(), %s, %s, now())", (pid, a))
    page = client.get(f"/polls/{pid}").data
    assert b"Results" in page and b"Tea" in page


def test_draft_polls_are_invisible_to_normal_users(client, user, owner):
    pid = owner.execute("INSERT INTO polls (title, status) VALUES ('T: hidden draft', 'draft') RETURNING id").fetchone()[0]
    assert client.get(f"/polls/{pid}").status_code == 404
    assert b"hidden draft" not in client.get("/").data


def test_poll_titles_are_html_escaped(client, user, owner):
    pid = owner.execute("INSERT INTO polls (title, status) VALUES ('T: <script>alert(1)</script>', 'open') RETURNING id").fetchone()[0]
    page = client.get("/").data
    assert b"<script>alert(1)</script>" not in page and b"&lt;script&gt;" in page


def test_poll_json_is_public_but_hides_drafts(client, open_poll, owner):
    pid, (a, b) = open_poll
    body = client.get(f"/api/polls/{pid}").get_json()
    assert body["status"] == "open" and [o["id"] for o in body["options"]] == [a, b]
    owner.execute("UPDATE polls SET status='draft' WHERE id=%s", (pid,))
    assert client.get(f"/api/polls/{pid}").status_code == 404
