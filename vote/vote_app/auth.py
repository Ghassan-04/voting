"""Signup, login, logout."""
import logging
from datetime import datetime, timezone
from urllib.parse import urlparse

from flask import Blueprint, flash, g, jsonify, redirect, render_template, request, session, url_for

from . import repo, validators as v
from .context import cfg, db, emit, fail, identifier_fingerprint, payload, redis_client
from .security import csrf_token, current_passwords, login_required, rate_limited

log = logging.getLogger("vote.auth")
bp = Blueprint("auth", __name__)

GENERIC_LOGIN_ERROR = "Invalid username or password, or the account is temporarily locked."


def _safe_next(target) -> str:
    """Only ever redirect to a path on THIS site (blocks open-redirect tricks like //evil.com or https://evil.com)."""
    if isinstance(target, str) and target.startswith("/") and not target.startswith("//") and "\\" not in target:
        if not urlparse(target).netloc:
            return target
    return url_for("polls.index")


def _start_session(user: dict) -> None:
    session.clear()                       # drop anything from the anonymous session
    session["uid"] = user["id"]
    session.permanent = True              # honours PERMANENT_SESSION_LIFETIME


@bp.route("/signup", methods=["GET", "POST"])
def signup():
    if request.method == "GET":
        return render_template("signup.html")
    if rate_limited(redis_client(), "auth", cfg().rate_limit_per_minute):
        return fail(429, "Too many attempts. Please wait a minute.", "signup.html")

    data = payload()
    form = {"username": data.get("username", ""), "email": data.get("email", "")}
    try:
        username = v.username(data.get("username"))
        email = v.email(data.get("email"))
        password = v.password(data.get("password"), username_value=username, email_value=email)
    except v.ValidationError as exc:
        return fail(400, str(exc), "signup.html", form=form)

    password_hash = current_passwords().hash(password)
    with db().tx() as conn:
        user = repo.create_user(conn, username, email, password_hash)
    if user is None:
        return fail(409, "That username or e-mail address is already registered.", "signup.html", form=form)

    _start_session(user)
    emit("auth", "user.signed_up", actor_id=user["id"], subject_type="user", subject_id=user["id"])
    log.info("user signed up", extra={"user_id": user["id"]})
    if request.is_json:
        return jsonify(status="ok", user={"id": user["id"], "username": user["username"], "role": user["role"]},
                       csrf_token=csrf_token()), 201
    flash("Welcome! Your account has been created.")
    return redirect(url_for("polls.index"))


@bp.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "GET":
        return render_template("login.html", next=request.args.get("next", ""))
    c = cfg()
    if rate_limited(redis_client(), "auth", c.rate_limit_per_minute):
        return fail(429, "Too many attempts. Please wait a minute.", "login.html")

    data = payload()
    identifier = data.get("identifier") or data.get("username") or ""
    password = data.get("password")
    if not isinstance(identifier, str) or not isinstance(password, str) or not identifier.strip() or not password:
        return fail(400, "Enter your username (or e-mail) and password.", "login.html")
    identifier = identifier.strip()[:254]
    password = password[: v.MAX_PASSWORD_LEN + 1]      # never hash an attacker-sized string
    passwords = current_passwords()
    fingerprint = identifier_fingerprint(identifier)

    with db().tx() as conn:
        user = repo.get_user_for_login(conn, identifier)

    if user is None:
        passwords.verify_dummy(password)               # same cost as a real check
        emit("auth", "user.login_failed", data={"reason": "unknown_user", "identifier": fingerprint})
        return fail(401, GENERIC_LOGIN_ERROR, "login.html", next=data.get("next", ""))

    locked_until = user["locked_until"]
    if locked_until is not None and locked_until > datetime.now(timezone.utc):
        passwords.verify_dummy(password)               # a locked account is not distinguishable by timing
        emit("auth", "user.login_failed", actor_id=user["id"], subject_type="user", subject_id=user["id"],
             data={"reason": "locked", "identifier": fingerprint})
        return fail(401, GENERIC_LOGIN_ERROR, "login.html", next=data.get("next", ""))

    if not passwords.verify(user["password_hash"], password):
        with db().tx() as conn:
            locked_now = repo.record_login_failure(conn, user["id"], c.max_failed_logins, c.lockout_minutes)
        emit("auth", "user.login_failed", actor_id=user["id"], subject_type="user", subject_id=user["id"],
             data={"reason": "wrong_password", "identifier": fingerprint})
        if locked_now:
            emit("auth", "user.locked_out", actor_id=user["id"], subject_type="user", subject_id=user["id"],
                 data={"minutes": c.lockout_minutes})
            log.warning("account locked after repeated failures", extra={"user_id": user["id"]})
        return fail(401, GENERIC_LOGIN_ERROR, "login.html", next=data.get("next", ""))

    # Correct password from here on, so it is safe to say what is wrong with the account.
    if user["status"] != "active":
        emit("auth", "user.login_denied", actor_id=user["id"], subject_type="user", subject_id=user["id"],
             data={"reason": user["status"]})
        return fail(403, "This account has been suspended. Contact an administrator.", "login.html")

    upgraded = passwords.hash(password) if passwords.needs_rehash(user["password_hash"]) else None
    with db().tx() as conn:
        repo.record_login_success(conn, user["id"], upgraded)

    _start_session(user)
    emit("auth", "user.login_succeeded", actor_id=user["id"], subject_type="user", subject_id=user["id"])
    if request.is_json:
        return jsonify(status="ok", user={"id": user["id"], "username": user["username"], "role": user["role"]},
                       csrf_token=csrf_token())
    return redirect(_safe_next(data.get("next")))


@bp.post("/logout")
@login_required
def logout():
    emit("auth", "user.logged_out")
    session.clear()
    if request.is_json:
        return jsonify(status="ok")
    return redirect(url_for("polls.index"))


@bp.get("/api/me")
def me():
    user = g.get("user")
    if user is None:
        return jsonify(authenticated=False, csrf_token=csrf_token()), 200
    return jsonify(authenticated=True, csrf_token=csrf_token(),
                   user={"id": user["id"], "username": user["username"], "role": user["role"]})
