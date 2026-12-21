"""Vote service: accounts, polls, one-vote-per-user voting, the admin dashboard.
Votes are pushed to a Redis queue; activity events are published to Kafka."""
import atexit
import logging
import time
from datetime import timedelta
from typing import Optional

import psycopg
import redis
from flask import Flask, g, jsonify, render_template, request, session
from werkzeug.middleware.proxy_fix import ProxyFix

from . import admin, auth, cli, polls, repo
from .config import Config
from .context import fail
from .db import Database
from .events import create_publisher
from .logging_config import configure_logging
from .security import Passwords, check_csrf, csrf_token
from .vote_queue import VoteQueue

log = logging.getLogger("vote")


def create_redis_client(config: Config) -> redis.Redis:
    return redis.Redis(
        host=config.redis_host,
        port=config.redis_port,
        password=config.redis_password,
        db=config.redis_db,
        socket_connect_timeout=3,
        socket_timeout=3,
        health_check_interval=30,
        decode_responses=True,
    )


def create_app(config: Optional[Config] = None, redis_client=None, database=None, publisher=None) -> Flask:
    config = config or Config.from_env()
    configure_logging(config.log_level)
    if not config.secret_key or len(config.secret_key) < 32:
        raise ValueError("SECRET_KEY (or SECRET_KEY_FILE) is required and must be at least 32 characters. "
                         "Generate one with: python -c \"import secrets; print(secrets.token_urlsafe(48))\"")

    app = Flask(__name__)
    app.config.update(
        MAX_CONTENT_LENGTH=16 * 1024,                          # forms and votes are tiny; reject anything bigger
        VOTE_CONFIG=config,
        SECRET_KEY=config.secret_key,
        SESSION_COOKIE_NAME="__Host-session" if config.session_cookie_secure else "session",
        SESSION_COOKIE_SECURE=config.session_cookie_secure,    # only sent over HTTPS
        SESSION_COOKIE_HTTPONLY=True,                          # not readable by JavaScript (blunts XSS theft)
        SESSION_COOKIE_SAMESITE="Lax",                         # not sent on cross-site POSTs (CSRF defence in depth)
        PERMANENT_SESSION_LIFETIME=timedelta(minutes=config.session_lifetime_minutes),
    )
    if config.trust_proxy_hops:
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=config.trust_proxy_hops, x_proto=config.trust_proxy_hops)

    app.extensions["redis"] = redis_client or create_redis_client(config)
    app.extensions["queue"] = VoteQueue(app.extensions["redis"], config.redis_queue_name)
    app.extensions["db"] = database or Database(config)
    app.extensions["events"] = publisher or create_publisher(config)
    app.extensions["passwords"] = Passwords(config)
    atexit.register(app.extensions["events"].flush)

    app.register_blueprint(auth.bp)
    app.register_blueprint(polls.bp)
    app.register_blueprint(admin.bp)
    cli.register(app)
    app.jinja_env.globals["csrf_token"] = csrf_token

    @app.before_request
    def _start_timer():
        g.start = time.perf_counter()

    @app.before_request
    def _load_user():
        """The cookie only says WHO; role and status are read fresh from the database on every request,
        so suspending or demoting someone takes effect on their very next click."""
        g.user = None
        user_id = session.get("uid")
        if user_id is None or request.path == "/health" or request.path.startswith("/static/"):
            return
        try:
            with app.extensions["db"].tx() as conn:
                user = repo.get_user(conn, user_id)
        except psycopg.Error:
            log.exception("could not load session user")   # DB down: treat as logged out, keep the cookie
            return
        if user is None or user["status"] != "active":
            session.clear()
            return
        g.user = user

    @app.before_request
    def _csrf():
        if request.path != "/health":
            check_csrf()

    @app.context_processor
    def _inject():
        return {"current_user": g.get("user")}

    @app.after_request
    def _log_and_secure(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["Content-Security-Policy"] = "default-src 'self'; frame-ancestors 'none'; form-action 'self'"
        response.headers["Cache-Control"] = "no-store"
        if config.session_cookie_secure:
            response.headers["Strict-Transport-Security"] = "max-age=31536000"
        if request.path != "/health":
            log.info(
                "request",
                extra={
                    "method": request.method,
                    "path": request.path,
                    "status": response.status_code,
                    "duration_ms": round((time.perf_counter() - g.start) * 1000, 2),
                    "user_id": g.user["id"] if g.get("user") else None,
                },
            )
        return response

    @app.get("/health")
    def health():
        status, code = {"status": "ok", "redis": "up", "database": "up"}, 200
        try:
            app.extensions["queue"].ping()
        except redis.RedisError:
            log.warning("health check failed: redis unreachable")
            status.update(status="unhealthy", redis="down")
            code = 503
        try:
            app.extensions["db"].ping()
        except Exception:
            log.warning("health check failed: database unreachable")
            status.update(status="unhealthy", database="down")
            code = 503
        return jsonify(status), code

    def _make_handler(code, message):
        def handler(exc):
            text = exc.description if code == 403 and getattr(exc, "description", None) else message
            return fail(code, text, "error.html")
        return handler

    for code, message in {400: "Bad request.", 403: "You do not have access to this.", 404: "Page not found.",
                          405: "Method not allowed.", 413: "Request too large."}.items():
        app.register_error_handler(code, _make_handler(code, message))

    @app.errorhandler(psycopg.Error)
    def _database_error(exc):
        log.exception("database error")
        return fail(503, "The service is temporarily unavailable. Please try again.", "error.html")

    return app
