import threading

import pytest

from conftest import GOOD_PASSWORD, csrf, login, make_config, new_name, post, signup
from vote_app import create_app


def test_signup_stores_an_argon2id_hash_never_the_password(client, owner):
    name, res = signup(client)
    assert res.status_code == 201
    stored = owner.execute("SELECT password_hash FROM users WHERE username = %s", (name,)).fetchone()[0]
    assert stored.startswith("$argon2id$")
    assert GOOD_PASSWORD not in stored


def test_two_users_with_the_same_password_get_different_hashes(app, owner):
    a, _ = signup(app.test_client())
    b, _ = signup(app.test_client())
    hashes = {r[0] for r in owner.execute("SELECT password_hash FROM users WHERE username IN (%s, %s)", (a, b))}
    assert len(hashes) == 2          # random per-password salt


def test_signup_always_creates_a_normal_user_even_if_role_is_posted(client, owner):
    name, res = signup(client, role="admin")
    assert res.status_code == 201
    assert res.get_json()["user"]["role"] == "user"
    assert owner.execute("SELECT role FROM users WHERE username = %s", (name,)).fetchone()[0] == "user"


@pytest.mark.parametrize("field,value", [
    ("username", "ab"), ("username", "has space"), ("username", "x" * 33),
    ("email", "not-an-email"), ("password", "short"), ("password", "password123"), ("password", "x" * 200),
])
def test_signup_validation(client, field, value):
    name = new_name()
    body = {"username": name, "email": f"{name}@example.com", "password": GOOD_PASSWORD, field: value}
    res = client.post("/signup", json=body, headers={"X-CSRF-Token": csrf(client)})
    assert res.status_code == 400


def test_duplicate_username_or_email_is_rejected_case_insensitively(app):
    name, _ = signup(app.test_client())
    other = app.test_client()
    res = other.post("/signup", json={"username": name.upper(), "email": "new@example.com", "password": GOOD_PASSWORD},
                     headers={"X-CSRF-Token": csrf(other)})
    assert res.status_code == 409
    res = other.post("/signup", json={"username": new_name(), "email": f"{name}@EXAMPLE.com", "password": GOOD_PASSWORD},
                     headers={"X-CSRF-Token": csrf(other)})
    assert res.status_code == 409


def test_login_by_username_and_by_email(app):
    name, _ = signup(app.test_client())
    for identifier in (name, f"{name}@example.com"):
        c = app.test_client()
        assert login(c, identifier).status_code == 200
        assert c.get("/api/me").get_json()["authenticated"] is True


def test_wrong_password_and_unknown_user_are_indistinguishable(app):
    name, _ = signup(app.test_client())
    wrong = login(app.test_client(), name, "wrong password!!")
    unknown = login(app.test_client(), new_name(), "wrong password!!")
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.get_json() == unknown.get_json()


def test_account_locks_after_repeated_failures_even_for_the_right_password(app, owner):
    name, _ = signup(app.test_client())
    for _ in range(3):
        assert login(app.test_client(), name, "wrong password!!").status_code == 401
    assert login(app.test_client(), name).status_code == 401           # correct password, but locked
    owner.execute("UPDATE users SET locked_until = now() - interval '1 minute' WHERE username = %s", (name,))
    assert login(app.test_client(), name).status_code == 200           # lock expired


def test_successful_login_resets_the_failure_counter(app, owner):
    name, _ = signup(app.test_client())
    login(app.test_client(), name, "wrong password!!")
    login(app.test_client(), name, "wrong password!!")
    assert login(app.test_client(), name).status_code == 200
    assert owner.execute("SELECT failed_login_count FROM users WHERE username=%s", (name,)).fetchone()[0] == 0


def test_suspended_user_cannot_log_in_and_is_kicked_out_immediately(app, owner):
    c = app.test_client()
    name, _ = signup(c)
    assert c.get("/api/me").get_json()["authenticated"] is True
    owner.execute("UPDATE users SET status='suspended' WHERE username=%s", (name,))
    assert c.get("/api/me").get_json()["authenticated"] is False       # existing session no longer works
    res = login(app.test_client(), name)
    assert res.status_code == 403 and "suspended" in res.get_json()["error"]


def test_state_changing_requests_need_a_csrf_token(client):
    name = new_name()
    body = {"username": name, "email": f"{name}@example.com", "password": GOOD_PASSWORD}
    assert client.post("/signup", json=body).status_code == 403
    assert client.post("/signup", json=body, headers={"X-CSRF-Token": "wrong"}).status_code == 403
    assert client.post("/logout").status_code in (401, 403)


def test_logout_ends_the_session(client, user):
    assert post(client, "/logout", json={}).status_code == 200
    assert client.get("/api/me").get_json()["authenticated"] is False


@pytest.mark.parametrize("target", ["//evil.example", "https://evil.example/x", "/\\evil.example"])
def test_login_does_not_redirect_to_other_sites(app, target):
    name, _ = signup(app.test_client())
    c = app.test_client()
    res = c.post("/login", data={"identifier": name, "password": GOOD_PASSWORD, "next": target, "csrf_token": csrf(c)})
    assert res.status_code == 302 and "evil" not in res.headers["Location"]


def test_login_redirects_to_a_local_next_page(app):
    name, _ = signup(app.test_client())
    c = app.test_client()
    res = c.post("/login", data={"identifier": name, "password": GOOD_PASSWORD, "next": "/polls/1", "csrf_token": csrf(c)})
    assert res.headers["Location"].endswith("/polls/1")


def test_rate_limit_blocks_bursts(fake_redis, events):
    app = create_app(make_config(rate_limit_per_minute=3), redis_client=fake_redis, publisher=events)
    c = app.test_client()
    codes = [login(c, "nobody", "wrong password!!").status_code for _ in range(5)]
    assert codes[:3] == [401, 401, 401] and codes[3:] == [429, 429]


def test_session_cookie_flags(fake_redis, events):
    app = create_app(make_config(session_cookie_secure=True), redis_client=fake_redis, publisher=events)
    res = app.test_client().get("/", base_url="https://localhost")
    cookie = res.headers["Set-Cookie"]
    assert cookie.startswith("__Host-session=")
    assert "HttpOnly" in cookie and "Secure" in cookie and "SameSite=Lax" in cookie and "Path=/" in cookie
    assert "Strict-Transport-Security" in res.headers


def test_old_hash_parameters_are_upgraded_on_login(app, owner):
    name, _ = signup(app.test_client())
    weak = app.extensions["passwords"]._hasher.__class__(time_cost=1, memory_cost=8, parallelism=1).hash(GOOD_PASSWORD)
    owner.execute("UPDATE users SET password_hash=%s WHERE username=%s", (weak, name))
    assert login(app.test_client(), name).status_code == 200
    new = owner.execute("SELECT password_hash FROM users WHERE username=%s", (name,)).fetchone()[0]
    assert new != weak and "m=1024" in new


def test_security_headers_and_health(client):
    res = client.get("/")
    assert res.headers["Content-Security-Policy"].startswith("default-src 'self'")
    assert res.headers["X-Frame-Options"] == "DENY"
    health = client.get("/health")
    assert health.status_code == 200 and health.get_json() == {"status": "ok", "redis": "up", "database": "up"}


def test_oversized_body_rejected(client):
    assert client.post("/login", data="x" * 20000, content_type="application/json",
                       headers={"X-CSRF-Token": csrf(client)}).status_code == 413


def test_app_refuses_to_start_without_a_strong_secret_key(fake_redis):
    with pytest.raises(ValueError, match="SECRET_KEY"):
        create_app(make_config(secret_key="short"), redis_client=fake_redis)


def test_create_admin_cli(app, owner):
    name = new_name()
    result = app.test_cli_runner().invoke(args=["create-admin", "--username", name, "--email", f"{name}@example.com"],
                                          input=f"{GOOD_PASSWORD}\n{GOOD_PASSWORD}\n")
    assert result.exit_code == 0, result.output
    assert owner.execute("SELECT role FROM users WHERE username=%s", (name,)).fetchone()[0] == "admin"
    again = app.test_cli_runner().invoke(args=["create-admin", "--username", name, "--email", f"{name}@example.com"],
                                         input=f"{GOOD_PASSWORD}\n{GOOD_PASSWORD}\n")
    assert again.exit_code != 0
