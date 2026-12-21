"""Input validation. Every function returns a clean value or raises ValidationError(message)."""
import re

USERNAME_RE = re.compile(r"^[A-Za-z0-9_.-]{3,32}$")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
# Tiny deny-list: the passwords attackers try first. Length matters far more than composition rules.
COMMON_PASSWORDS = {
    "password", "password1", "password123", "1234567890", "12345678910", "qwertyuiop",
    "iloveyou123", "admin12345", "letmein1234", "welcome1234", "changeme123",
}
MAX_PASSWORD_LEN = 128  # also bounds the CPU/memory an attacker can make Argon2 spend per request


class ValidationError(ValueError):
    pass


def username(value) -> str:
    value = (value or "").strip() if isinstance(value, str) else ""
    if not USERNAME_RE.match(value):
        raise ValidationError("Username must be 3-32 characters: letters, digits, dot, dash or underscore.")
    return value


def email(value) -> str:
    value = (value or "").strip() if isinstance(value, str) else ""
    if len(value) > 254 or not EMAIL_RE.match(value):
        raise ValidationError("Enter a valid e-mail address.")
    return value


def password(value, *, username_value: str = "", email_value: str = "") -> str:
    if not isinstance(value, str):
        raise ValidationError("Password is required.")
    if len(value) < 10:
        raise ValidationError("Password must be at least 10 characters.")
    if len(value) > MAX_PASSWORD_LEN:
        raise ValidationError(f"Password must be at most {MAX_PASSWORD_LEN} characters.")
    lowered = value.lower()
    if lowered in COMMON_PASSWORDS:
        raise ValidationError("That password is too common.")
    if username_value and lowered == username_value.lower():
        raise ValidationError("Password must not be the same as your username.")
    if email_value and lowered == email_value.lower():
        raise ValidationError("Password must not be the same as your e-mail address.")
    return value


def poll_title(value) -> str:
    value = (value or "").strip() if isinstance(value, str) else ""
    if not 1 <= len(value) <= 200:
        raise ValidationError("Title is required (max 200 characters).")
    return value


def poll_description(value) -> str:
    value = (value or "").strip() if isinstance(value, str) else ""
    if len(value) > 2000:
        raise ValidationError("Description must be at most 2000 characters.")
    return value


def poll_options(value) -> list[str]:
    """Accepts a textarea (one option per line) or a list of strings."""
    lines = value.splitlines() if isinstance(value, str) else list(value or [])
    labels = [l.strip() for l in lines if isinstance(l, str) and l.strip()]
    if not 2 <= len(labels) <= 10:
        raise ValidationError("Provide between 2 and 10 options, one per line.")
    if any(len(l) > 100 for l in labels):
        raise ValidationError("Each option must be at most 100 characters.")
    if len({l.lower() for l in labels}) != len(labels):
        raise ValidationError("Options must be different from each other.")
    return labels


def positive_int(value, what: str = "id") -> int:
    if isinstance(value, (bool, float)):
        raise ValidationError(f"{what} must be a whole number.")
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise ValidationError(f"{what} must be a whole number.") from None
    if number < 1 or number > 2**62:
        raise ValidationError(f"{what} is out of range.")
    return number
