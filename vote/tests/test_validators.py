import pytest

from vote_app import validators as v
from vote_app.config import Config


def test_username_rules():
    assert v.username("  Alice_01 ") == "Alice_01"
    for bad in ("", "ab", "a b", "x" * 33, "bob;drop", None, 5):
        with pytest.raises(v.ValidationError):
            v.username(bad)


def test_password_rules():
    assert v.password("a very long passphrase")
    for bad in ("short", "x" * 129, "password123", None):
        with pytest.raises(v.ValidationError):
            v.password(bad)
    with pytest.raises(v.ValidationError):
        v.password("alice-the-user", username_value="Alice-The-User")


def test_poll_options_rules():
    assert v.poll_options("a\n b \n\nc") == ["a", "b", "c"]
    assert v.poll_options(["x", "y"]) == ["x", "y"]
    for bad in ("one", "a\nA", "\n".join("abcdefghijk")):
        with pytest.raises(v.ValidationError):
            v.poll_options(bad)


def test_positive_int():
    assert v.positive_int("5") == 5
    for bad in ("x", 0, -3, None, 2**70, 1.5):
        with pytest.raises(v.ValidationError):
            v.positive_int(bad)


def test_config_from_env(tmp_path):
    secret = tmp_path / "key"
    secret.write_text("s" * 40 + "\n")
    cfg = Config.from_env({"REDIS_HOST": "r", "REDIS_PORT": "6380", "VOTE_PORT": "9000", "SECRET_KEY_FILE": str(secret),
                           "SESSION_COOKIE_SECURE": "false", "KAFKA_BOOTSTRAP_SERVERS": "k:9092"})
    assert (cfg.redis_host, cfg.redis_port, cfg.port) == ("r", 6380, 9000)
    assert cfg.secret_key == "s" * 40 and cfg.session_cookie_secure is False and cfg.postgres_user == "votes_app"
    assert cfg.kafka_bootstrap_servers == "k:9092"
    with pytest.raises(ValueError):
        Config.from_env({"REDIS_PORT": "abc"})
