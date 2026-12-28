"""Configuration for the vote service, read from environment variables.

Secrets can be given directly (SECRET_KEY=...) or as a file path (SECRET_KEY_FILE=/run/secrets/...),
the same convention the worker uses for Docker secrets.
"""
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping, Optional


def _int(env: Mapping[str, str], name: str, default: int) -> int:
    raw = env.get(name)
    if raw is None or raw == "":
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ValueError(f"Environment variable {name} must be an integer, got {raw!r}") from exc


def _bool(env: Mapping[str, str], name: str, default: bool) -> bool:
    raw = env.get(name)
    if raw is None or raw == "":
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _secret(env: Mapping[str, str], name: str) -> Optional[str]:
    path = env.get(f"{name}_FILE")
    if path:
        try:
            return Path(path).read_text(encoding="utf-8").strip() or None
        except OSError as exc:
            raise ValueError(f"Cannot read {name}_FILE {path!r}: {exc}") from exc
    return env.get(name) or None


@dataclass(frozen=True)
class Config:
    # --- Redis vote queue (unchanged) ---
    redis_host: str = "localhost"
    redis_port: int = 6379
    redis_password: Optional[str] = None
    redis_db: int = 0
    redis_queue_name: str = "votes"

    # --- PostgreSQL: connect as the RESTRICTED runtime role (votes_app), never the owner ---
    postgres_host: str = "localhost"
    postgres_port: int = 5432
    postgres_db: str = "votes"
    postgres_user: str = "votes_app"
    postgres_password: Optional[str] = None
    postgres_pool_max: int = 5
    postgres_sslmode: str = "prefer"

    # --- sessions / authentication ---
    secret_key: Optional[str] = None            # required; signs the session cookie
    session_cookie_secure: bool = True          # set SESSION_COOKIE_SECURE=false only for plain-http local dev
    session_lifetime_minutes: int = 480
    max_failed_logins: int = 5
    lockout_minutes: int = 15
    rate_limit_per_minute: int = 20             # per client IP, login + signup
    trust_proxy_hops: int = 0                   # how many reverse proxies set X-Forwarded-*

    # --- Argon2id (defaults = OWASP minimum m=19 MiB, t=2, p=1; fits small containers) ---
    argon2_memory_kib: int = 19456
    argon2_time_cost: int = 2
    argon2_parallelism: int = 1

    # --- Kafka (optional: leave KAFKA_BOOTSTRAP_SERVERS empty to run without it) ---
    kafka_bootstrap_servers: Optional[str] = None
    kafka_client_id: str = "vote-service"
    kafka_security_protocol: str = "PLAINTEXT"
    kafka_sasl_mechanism: Optional[str] = None
    kafka_sasl_username: Optional[str] = None
    kafka_sasl_password: Optional[str] = None
    kafka_ssl_ca_location: Optional[str] = None
    kafka_topic_auth: str = "auth.events"
    kafka_topic_votes: str = "vote.events"
    kafka_topic_admin: str = "admin.audit"

    port: int = 8080
    log_level: str = "INFO"

    @classmethod
    def from_env(cls, env: Optional[Mapping[str, str]] = None) -> "Config":
        env = os.environ if env is None else env
        return cls(
            redis_host=env.get("REDIS_HOST", "localhost"),
            redis_port=_int(env, "REDIS_PORT", 6379),
            redis_password=_secret(env, "REDIS_PASSWORD"),
            redis_db=_int(env, "REDIS_DB", 0),
            redis_queue_name=env.get("REDIS_QUEUE_NAME", "votes"),
            postgres_host=env.get("POSTGRES_HOST", "localhost"),
            postgres_port=_int(env, "POSTGRES_PORT", 5432),
            postgres_db=env.get("POSTGRES_DB", "votes"),
            postgres_user=env.get("POSTGRES_USER", "votes_app"),
            postgres_password=_secret(env, "POSTGRES_PASSWORD"),
            postgres_pool_max=_int(env, "POSTGRES_POOL_MAX", 5),
            postgres_sslmode=env.get("POSTGRES_SSLMODE", "prefer"),
            secret_key=_secret(env, "SECRET_KEY"),
            session_cookie_secure=_bool(env, "SESSION_COOKIE_SECURE", True),
            session_lifetime_minutes=_int(env, "SESSION_LIFETIME_MINUTES", 480),
            max_failed_logins=_int(env, "MAX_FAILED_LOGINS", 5),
            lockout_minutes=_int(env, "LOCKOUT_MINUTES", 15),
            rate_limit_per_minute=_int(env, "RATE_LIMIT_PER_MINUTE", 20),
            trust_proxy_hops=_int(env, "TRUST_PROXY_HOPS", 0),
            argon2_memory_kib=_int(env, "ARGON2_MEMORY_KIB", 19456),
            argon2_time_cost=_int(env, "ARGON2_TIME_COST", 2),
            argon2_parallelism=_int(env, "ARGON2_PARALLELISM", 1),
            kafka_bootstrap_servers=env.get("KAFKA_BOOTSTRAP_SERVERS") or None,
            kafka_client_id=env.get("KAFKA_CLIENT_ID", "vote-service"),
            kafka_security_protocol=env.get("KAFKA_SECURITY_PROTOCOL", "PLAINTEXT"),
            kafka_sasl_mechanism=env.get("KAFKA_SASL_MECHANISM") or None,
            kafka_sasl_username=env.get("KAFKA_SASL_USERNAME") or None,
            kafka_sasl_password=_secret(env, "KAFKA_SASL_PASSWORD"),
            kafka_ssl_ca_location=env.get("KAFKA_SSL_CA_LOCATION") or None,
            kafka_topic_auth=env.get("KAFKA_TOPIC_AUTH", "auth.events"),
            kafka_topic_votes=env.get("KAFKA_TOPIC_VOTES", "vote.events"),
            kafka_topic_admin=env.get("KAFKA_TOPIC_ADMIN", "admin.audit"),
            port=_int(env, "VOTE_PORT", 8080),
            log_level=env.get("LOG_LEVEL", "INFO").upper(),
        )
