"""Authentication helpers: Argon2id hashing, CSRF protection, rate limiting, access decorators."""
import hmac
import logging
import secrets
from functools import wraps

import redis
from argon2 import PasswordHasher
from argon2 import Type
from argon2.exceptions import InvalidHashError, VerificationError
from flask import abort, current_app, g, jsonify, redirect, request, session, url_for

from .config import Config

log = logging.getLogger("vote.security")


# ---------------------------------------------------------------- password hashing
class Passwords:
    """Argon2id with a per-password random salt (argon2-cffi does that for us).
    The parameters are stored INSIDE each hash, so changing them later never locks anyone out:
    old hashes still verify, and `needs_rehash` lets us upgrade them at the next login."""

    def __init__(self, config: Config):
        self._hasher = PasswordHasher(
            time_cost=config.argon2_time_cost,
            memory_cost=config.argon2_memory_kib,
            parallelism=config.argon2_parallelism,
            type=Type.ID,
        )
        # Verified against when the account does not exist, so "unknown user" and "wrong password"
        # take the same time and cannot be told apart by measuring the response.
        self._dummy = self._hasher.hash(secrets.token_urlsafe(16))

    def hash(self, password: str) -> str:
        return self._hasher.hash(password)

    def verify(self, stored_hash: str, password: str) -> bool:
        try:
            return self._hasher.verify(stored_hash, password)
        except (VerificationError, InvalidHashError):
            return False

    def verify_dummy(self, password: str) -> None:
        self.verify(self._dummy, password)

    def needs_rehash(self, stored_hash: str) -> bool:
        try:
            return self._hasher.check_needs_rehash(stored_hash)
        except InvalidHashError:
            return True


# ---------------------------------------------------------------- CSRF
CSRF_SESSION_KEY = "csrf"


def csrf_token() -> str:
    token = session.get(CSRF_SESSION_KEY)
    if not token:
        token = secrets.token_urlsafe(32)
        session[CSRF_SESSION_KEY] = token
    return token


def check_csrf() -> None:
    """Every state-changing request must echo the session's token (header for fetch(), field for forms)."""
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return
    expected = session.get(CSRF_SESSION_KEY, "")
    supplied = request.headers.get("X-CSRF-Token") or request.form.get("csrf_token") or ""
    if not expected or not hmac.compare_digest(expected, supplied):
        abort(403, description="Invalid or missing CSRF token. Reload the page and try again.")


# ---------------------------------------------------------------- rate limiting (Redis)
def rate_limited(redis_client, bucket: str, limit: int, window_seconds: int = 60) -> bool:
    """Fixed-window counter per client. Fails OPEN if Redis is down: the per-account lockout still protects logins."""
    key = f"rl:{bucket}:{request.remote_addr}"
    try:
        count = redis_client.incr(key)
        if count == 1:
            redis_client.expire(key, window_seconds)
        return count > limit
    except redis.RedisError:
        log.warning("rate limiter unavailable (redis down); allowing request")
        return False


# ---------------------------------------------------------------- access control (RBAC)
def wants_json() -> bool:
    return request.is_json or request.accept_mimetypes.best == "application/json" or request.path.startswith("/api/")


def login_required(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        if g.get("user") is None:
            if wants_json():
                return jsonify(error="Please log in first."), 401
            return redirect(url_for("auth.login", next=request.path))
        return view(*args, **kwargs)
    return wrapper


def admin_required(view):
    """Role is read from the database on every request (g.user), never trusted from the cookie,
    so demoting or suspending an admin takes effect immediately."""
    @wraps(view)
    def wrapper(*args, **kwargs):
        user = g.get("user")
        if user is None:
            if wants_json():
                return jsonify(error="Please log in first."), 401
            return redirect(url_for("auth.login", next=request.path))
        if user["role"] != "admin":
            abort(403, description="Administrator access required.")
        return view(*args, **kwargs)
    return wrapper


def current_passwords() -> Passwords:
    return current_app.extensions["passwords"]
