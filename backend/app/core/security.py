"""Password and session-token primitives used by Harvey authentication."""

import base64
import hashlib
import hmac
import secrets


SCRYPT_N = 2**14
SCRYPT_R = 8
SCRYPT_P = 1
SALT_BYTES = 16
DERIVED_KEY_BYTES = 64
SESSION_TOKEN_BYTES = 32


def validate_password(password: str) -> None:
    """Apply a small, predictable baseline before a password is stored."""

    if not isinstance(password, str):
        raise ValueError("Password must be text.")

    if len(password) < 12:
        raise ValueError("Password must contain at least 12 characters.")

    if len(password) > 1024:
        raise ValueError("Password is too long.")


def hash_password(password: str) -> str:
    """Return a self-describing scrypt password hash with a random salt."""

    validate_password(password)
    salt = secrets.token_bytes(SALT_BYTES)
    derived_key = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=SCRYPT_N,
        r=SCRYPT_R,
        p=SCRYPT_P,
        dklen=DERIVED_KEY_BYTES,
    )
    encoded_salt = base64.urlsafe_b64encode(salt).decode("ascii")
    encoded_key = base64.urlsafe_b64encode(derived_key).decode("ascii")
    return (
        f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}$"
        f"{encoded_salt}${encoded_key}"
    )


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify a password without leaking comparison timing information."""

    if not isinstance(password, str) or not isinstance(stored_hash, str):
        return False

    try:
        algorithm, n, r, p, encoded_salt, encoded_key = stored_hash.split("$")
        if algorithm != "scrypt":
            return False

        salt = base64.urlsafe_b64decode(encoded_salt.encode("ascii"))
        expected_key = base64.urlsafe_b64decode(encoded_key.encode("ascii"))
        actual_key = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=int(n),
            r=int(r),
            p=int(p),
            dklen=len(expected_key),
        )
    except (ValueError, TypeError, UnicodeError, base64.binascii.Error):
        return False

    return hmac.compare_digest(actual_key, expected_key)


def generate_session_token() -> str:
    """Generate a bearer token with 256 bits of entropy."""

    return secrets.token_urlsafe(SESSION_TOKEN_BYTES)


def hash_session_token(token: str) -> str:
    """Hash a bearer token before placing it in persistent storage."""

    if not isinstance(token, str) or not token:
        raise ValueError("Session token is required.")

    return hashlib.sha256(token.encode("utf-8")).hexdigest()
