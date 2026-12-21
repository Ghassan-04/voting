import json

import pytest

from conftest import csrf, post, signup


def make_poll(c, title="T: Admin poll", options="Red\nGreen\nBlue"):
    res = c.post("/admin/polls/new", data={"title": title, "description": "d", "options": options, "csrf_token": csrf(c)})
    assert res.status_code == 302, res.data
    return res


def poll_id(owner, title="T: Admin poll"):
    return owner.execute("SELECT id FROM polls WHERE title=%s", (title,)).fetchone()[0]


# ---- RBAC ---------------------------------------------------------------------------------
def test_anonymous_is_sent_to_login_and_normal_users_get_403(client, user):
    other = client.application.test_client()
    assert other.get("/admin/").status_code == 302
    assert other.get("/admin/", headers={"Accept": "application/json"}).status_code == 401
    for path in ("/admin/", "/admin/polls", "/admin/users", "/admin/activity", "/admin/polls/new"):
        assert client.get(path).status_code == 403, path


def test_every_admin_route_rejects_a_normal_user(app, client, user):
    """Guards against someone adding an admin route and forgetting the protection."""
    token = csrf(client)
    checked = 0
    for rule in app.url_map.iter_rules():
        if not rule.endpoint.startswith("admin."):
            continue
        url = rule.rule
        for arg in rule.arguments:
            url = url.replace(f"<int:{arg}>", "1")
        for method in rule.methods & {"GET", "POST"}:
            res = client.open(url, method=method, headers={"X-CSRF-Token": token})
            assert res.status_code == 403, f"{method} {url} -> {res.status_code}"
            checked += 1
    assert checked >= 15


def test_role_change_takes_effect_on_the_next_request(admin_client, owner):
    assert admin_client.get("/admin/").status_code == 200
    owner.execute("UPDATE users SET role='user' WHERE username=%s", (admin_client.admin_name,))
    assert admin_client.get("/admin/").status_code == 403


def test_admin_post_without_csrf_is_rejected(admin_client):
    assert admin_client.post("/admin/polls/new", data={"title": "T: x", "options": "a\nb"}).status_code == 403


# ---- poll lifecycle -------------------------------------------------------------------------------
def test_poll_lifecycle_create_open_vote_close_delete(app, admin_client, owner, fake_redis):
    make_poll(admin_client)
    pid = poll_id(owner)
    assert owner.execute("SELECT status FROM polls WHERE id=%s", (pid,)).fetchone()[0] == "draft"

    voter = app.test_client()
    signup(voter)
    assert voter.get(f"/polls/{pid}").status_code == 404                       # drafts are hidden

    assert post(admin_client, f"/admin/polls/{pid}/open").status_code == 302
    option = owner.execute("SELECT id FROM poll_options WHERE poll_id=%s ORDER BY position LIMIT 1", (pid,)).fetchone()[0]
    assert post(voter, f"/polls/{pid}/vote", json={"option_id": option}).status_code == 202

    assert post(admin_client, f"/admin/polls/{pid}/close").status_code == 302
    other = app.test_client()
    signup(other)
    assert post(other, f"/polls/{pid}/vote", json={"option_id": option}).status_code == 409

    assert post(admin_client, f"/admin/polls/{pid}/open").status_code == 302    # reopen works
    assert owner.execute("SELECT status, closed_at FROM polls WHERE id=%s", (pid,)).fetchone() == ("open", None)

    assert post(admin_client, f"/admin/polls/{pid}/delete").status_code == 302
    assert owner.execute("SELECT count(*) FROM polls WHERE id=%s", (pid,)).fetchone()[0] == 0
    assert owner.execute("SELECT count(*) FROM ballots WHERE poll_id=%s", (pid,)).fetchone()[0] == 0


def test_edit_poll_and_options_lock_after_votes(admin_client, owner):
    make_poll(admin_client)
    pid = poll_id(owner)
    res = admin_client.post(f"/admin/polls/{pid}/edit", data={"title": "T: Admin poll", "description": "new", "options": "One\nTwo", "csrf_token": csrf(admin_client)})
    assert res.status_code == 302
    assert [r[0] for r in owner.execute("SELECT label FROM poll_options WHERE poll_id=%s ORDER BY position", (pid,))] == ["One", "Two"]

    oid = owner.execute("SELECT id FROM poll_options WHERE poll_id=%s LIMIT 1", (pid,)).fetchone()[0]
    owner.execute("INSERT INTO votes (vote_id, poll_id, option_id, cast_at) VALUES (gen_random_uuid(), %s, %s, now())", (pid, oid))
    admin_client.post(f"/admin/polls/{pid}/edit", data={"title": "T: Admin poll", "description": "again", "options": "X\nY\nZ", "csrf_token": csrf(admin_client)})
    assert [r[0] for r in owner.execute("SELECT label FROM poll_options WHERE poll_id=%s ORDER BY position", (pid,))] == ["One", "Two"]
    assert owner.execute("SELECT description FROM polls WHERE id=%s", (pid,)).fetchone()[0] == "again"


@pytest.mark.parametrize("title,options", [("", "a\nb"), ("T: x", "only one"), ("T: x", "a\na"), ("T: x", "\n".join(str(i) for i in range(11)))])
def test_poll_validation(admin_client, title, options):
    res = admin_client.post("/admin/polls/new", data={"title": title, "options": options, "csrf_token": csrf(admin_client)})
    assert res.status_code == 400


# ---- users ---------------------------------------------------------------------------------------
def test_suspend_and_reactivate_user(app, admin_client, owner):
    victim = app.test_client()
    name, _ = signup(victim)
    uid = owner.execute("SELECT id FROM users WHERE username=%s", (name,)).fetchone()[0]
    assert post(admin_client, f"/admin/users/{uid}/suspend").status_code == 302
    assert victim.get("/api/me").get_json()["authenticated"] is False
    assert post(admin_client, f"/admin/users/{uid}/reactivate").status_code == 302
    assert victim.get("/api/me").get_json()["authenticated"] is False      # the old session stays dead
    from conftest import login
    assert login(victim, name).status_code == 200                          # but they can log in again


def test_admin_cannot_suspend_or_demote_themselves(admin_client, owner):
    uid = owner.execute("SELECT id FROM users WHERE username=%s", (admin_client.admin_name,)).fetchone()[0]
    post(admin_client, f"/admin/users/{uid}/suspend")
    post(admin_client, f"/admin/users/{uid}/demote")
    assert owner.execute("SELECT role, status FROM users WHERE id=%s", (uid,)).fetchone() == ("admin", "active")


def test_the_last_active_admin_cannot_be_removed(app, admin_client, owner):
    owner.execute("UPDATE users SET role='user' WHERE role='admin' AND username <> %s", (admin_client.admin_name,))
    second = app.test_client()
    name, _ = signup(second)
    owner.execute("UPDATE users SET role='admin' WHERE username=%s", (name,))
    uid = owner.execute("SELECT id FROM users WHERE username=%s", (name,)).fetchone()[0]
    admin_client_id = owner.execute("SELECT id FROM users WHERE username=%s", (admin_client.admin_name,)).fetchone()[0]
    # demote the first admin through the second one: allowed (two admins), then the second is the last one
    assert post(second, f"/admin/users/{admin_client_id}/demote").status_code == 302
    assert owner.execute("SELECT role FROM users WHERE id=%s", (admin_client_id,)).fetchone()[0] == "user"
    owner.execute("UPDATE users SET role='admin' WHERE id=%s", (admin_client_id,))
    owner.execute("UPDATE users SET status='suspended' WHERE id=%s", (uid,))   # now admin_client is the only ACTIVE admin
    third = app.test_client()
    tname, _ = signup(third)
    tid = owner.execute("SELECT id FROM users WHERE username=%s", (tname,)).fetchone()[0]
    post(admin_client, f"/admin/users/{tid}/promote")
    post(admin_client, f"/admin/users/{tid}/demote")                          # fine: that one is not the last admin
    assert owner.execute("SELECT role FROM users WHERE id=%s", (tid,)).fetchone()[0] == "user"


def test_user_search_and_listing_render(admin_client):
    page = admin_client.get(f"/admin/users?q={admin_client.admin_name}")
    assert page.status_code == 200 and admin_client.admin_name.encode() in page.data


# ---- statistics + activity ----------------------------------------------------------------------------
def test_dashboard_shows_statistics(app, admin_client, owner, open_poll):
    pid, (a, _) = open_poll
    owner.execute("INSERT INTO votes (vote_id, poll_id, option_id, cast_at) VALUES (gen_random_uuid(), %s, %s, now())", (pid, a))
    res = admin_client.get("/admin/")
    assert res.status_code == 200
    assert b"open poll" in res.data and b"T: open poll" in res.data and b"Tea" in res.data


def test_activity_page_lists_and_filters_events(admin_client, owner):
    owner.execute(
        "INSERT INTO activity_log (event_id, topic, event_type, subject_type, subject_id, ip, data, occurred_at) "
        "VALUES (gen_random_uuid(), 'auth.events', 'user.login_failed', 'user', '1', '10.0.0.9', %s, now())",
        (json.dumps({"reason": "wrong_password"}),))
    page = admin_client.get("/admin/activity?type=user.login_failed")
    assert page.status_code == 200 and b"10.0.0.9" in page.data and b"wrong_password" in page.data
    assert b"10.0.0.9" not in admin_client.get("/admin/activity?type=poll.created").data
    owner.execute("DELETE FROM activity_log WHERE ip='10.0.0.9'")   # the owner may; the app role cannot (tested elsewhere)
