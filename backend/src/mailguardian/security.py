"""Password hashing and token helpers."""

import hashlib
import secrets

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHash, VerificationError, VerifyMismatchError

_hasher = PasswordHasher()


def hash_password(password: str) -> str:
    """Hash a password with Argon2id."""
    return _hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    """Check a password against its Argon2 hash."""
    try:
        return _hasher.verify(password_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHash):
        return False


def needs_rehash(password_hash: str) -> bool:
    """Report whether the stored hash should be upgraded to current parameters."""
    return _hasher.check_needs_rehash(password_hash)


def new_session_token() -> str:
    """Generate a fresh opaque session token."""
    return secrets.token_urlsafe(32)


API_TOKEN_PREFIX = "mg_"


def new_api_token() -> str:
    """Generate a fresh long-lived API token (plaintext, shown once)."""
    return API_TOKEN_PREFIX + secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    """Hash a session or recovery token for storage."""
    return hashlib.sha256(token.encode()).hexdigest()


def generate_recovery_codes(count: int = 10) -> list[str]:
    """Generate human-friendly one-time recovery codes (ABCD-1234 style)."""
    codes = []
    for _ in range(count):
        raw = secrets.token_hex(4).upper()
        codes.append(f"{raw[:4]}-{raw[4:]}")
    return codes
