"""SQLite-backed user and session management for Harvey."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import sqlite3

from app.core.access import Role
from app.core.security import (
    generate_session_token,
    hash_password,
    hash_session_token,
    verify_password,
)
from app.db.database import get_connection


DEFAULT_SESSION_LIFETIME = timedelta(hours=12)


class AuthenticationError(ValueError):
    """Raised when supplied credentials do not identify an active session."""


@dataclass(frozen=True)
class User:
    """Safe user fields that may be returned to application code."""

    id: int
    email: str
    role: Role
    account_status: str
    created_at: str
    last_login_at: str | None
    name: str = ""


@dataclass(frozen=True)
class SessionPrincipal:
    """An authenticated user plus the current SQLite session identifier."""

    session_id: int
    user: User


@dataclass(frozen=True)
class AuthenticatedSession:
    """The only point at which the raw bearer token is returned."""

    token: str
    expires_at: str
    principal: SessionPrincipal


def _utc_timestamp(value: datetime | None = None) -> str:
    timestamp = value or datetime.now(timezone.utc)
    return timestamp.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _normalize_email(email: str) -> str:
    if not isinstance(email, str):
        raise ValueError("Email must be text.")

    normalized = email.strip().casefold()
    if len(normalized) > 254 or normalized.count("@") != 1:
        raise ValueError("A valid email address is required.")

    local_part, domain = normalized.split("@", 1)
    if not local_part or not domain or "." not in domain:
        raise ValueError("A valid email address is required.")

    if any(character.isspace() for character in normalized):
        raise ValueError("A valid email address is required.")

    return normalized


def _validate_user_id(user_id: int) -> None:
    if isinstance(user_id, bool) or not isinstance(user_id, int) or user_id <= 0:
        raise ValueError("User ID must be a positive whole number.")


def _user_from_row(row: sqlite3.Row) -> User:
    return User(
        id=row["id"],
        email=row["email"],
        role=Role(row["role"]),
        account_status=row["account_status"],
        created_at=row["created_at"],
        last_login_at=row["last_login_at"],
        name=_row_name(row),
    )


def _row_name(row) -> str:
    return (row["display_name"] or "") if "display_name" in row.keys() else ""


def _get_user_by_id(connection: sqlite3.Connection, user_id: int) -> User:
    row = connection.execute("""
        SELECT id, email, role, account_status, created_at, last_login_at, display_name
        FROM users
        WHERE id = ?
    """, (user_id,)).fetchone()
    if not row:
        raise ValueError("User does not exist.")
    return _user_from_row(row)


def create_user(email: str, password: str, role: Role | str = Role.OPERATOR, name: str = "") -> User:
    """Create an active user account.  Permission enforcement is API-layer work."""

    normalized_email = _normalize_email(email)
    try:
        normalized_role = Role(role)
    except ValueError as error:
        raise ValueError("Role must be admin, operator or sales.") from error

    password_hash = hash_password(password)
    connection = get_connection()

    try:
        cursor = connection.execute("""
            INSERT INTO users (email, password_hash, role, display_name)
            VALUES (?, ?, ?, ?)
        """, (normalized_email, password_hash, normalized_role.value, str(name or "").strip()[:80]))
        user = _get_user_by_id(connection, cursor.lastrowid)
        connection.commit()
        return user
    except sqlite3.IntegrityError as error:
        connection.rollback()
        raise ValueError("An account with that email already exists.") from error
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def create_initial_admin(email: str, password: str) -> User:
    """Create the one initial administrator, only while no accounts exist."""

    normalized_email = _normalize_email(email)
    password_hash = hash_password(password)
    connection = get_connection()

    try:
        cursor = connection.cursor()
        cursor.execute("BEGIN IMMEDIATE")
        existing_user_count = cursor.execute(
            "SELECT COUNT(*) FROM users"
        ).fetchone()[0]
        if existing_user_count:
            raise ValueError(
                "An administrator already exists; use an authenticated admin route "
                "to create additional accounts."
            )

        cursor.execute("""
            INSERT INTO users (email, password_hash, role)
            VALUES (?, ?, ?)
        """, (normalized_email, password_hash, Role.ADMIN.value))
        user = _get_user_by_id(connection, cursor.lastrowid)
        connection.commit()
        return user
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def authenticate_user(email: str, password: str, *, remember: bool = False) -> AuthenticatedSession:
    """Verify credentials and issue a new database-backed session token."""

    normalized_email = _normalize_email(email)
    if not isinstance(password, str):
        raise AuthenticationError("Invalid email or password.")

    connection = get_connection()
    try:
        row = connection.execute("""
            SELECT id, email, password_hash, role, account_status, created_at,
                   last_login_at, display_name
            FROM users
            WHERE email = ?
        """, (normalized_email,)).fetchone()

        if (
            not row
            or row["account_status"] != "active"
            or not verify_password(password, row["password_hash"])
        ):
            raise AuthenticationError("Invalid email or password.")

        token = generate_session_token()
        expires_at = _utc_timestamp(
            datetime.now(timezone.utc) + (timedelta(days=30) if remember else DEFAULT_SESSION_LIFETIME)
        )
        now = _utc_timestamp()
        connection.execute("""
            INSERT INTO user_sessions (user_id, token_hash, expires_at)
            VALUES (?, ?, ?)
        """, (row["id"], hash_session_token(token), expires_at))
        session_id = connection.execute(
            "SELECT last_insert_rowid()"
        ).fetchone()[0]
        connection.execute("""
            UPDATE users
            SET last_login_at = ?, updated_at = ?
            WHERE id = ?
        """, (now, now, row["id"]))
        connection.commit()

        user = User(
            id=row["id"],
            email=row["email"],
            role=Role(row["role"]),
            account_status=row["account_status"],
            created_at=row["created_at"],
            last_login_at=now,
            name=_row_name(row),
        )
        return AuthenticatedSession(
            token=token,
            expires_at=expires_at,
            principal=SessionPrincipal(session_id=session_id, user=user),
        )
    except AuthenticationError:
        connection.rollback()
        raise
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def get_session_principal(token: str) -> SessionPrincipal:
    """Resolve a valid, unexpired, non-revoked session token to its user."""

    token_hash = hash_session_token(token)
    connection = get_connection()
    try:
        row = connection.execute("""
            SELECT s.id AS session_id, u.id, u.email, u.role, u.account_status,
                   u.created_at, u.last_login_at, u.display_name
            FROM user_sessions AS s
            JOIN users AS u ON u.id = s.user_id
            WHERE s.token_hash = ?
              AND s.revoked_at IS NULL
              AND s.expires_at > ?
              AND u.account_status = 'active'
        """, (token_hash, _utc_timestamp())).fetchone()
        if not row:
            raise AuthenticationError("Session is invalid, expired, or revoked.")

        return SessionPrincipal(
            session_id=row["session_id"],
            user=_user_from_row(row),
        )
    finally:
        connection.close()


def revoke_session(session_id: int) -> bool:
    """Revoke one session.  Revocation preserves the audit-relevant row."""

    _validate_user_id(session_id)
    connection = get_connection()
    try:
        cursor = connection.execute("""
            UPDATE user_sessions
            SET revoked_at = ?
            WHERE id = ?
              AND revoked_at IS NULL
        """, (_utc_timestamp(), session_id))
        connection.commit()
        return cursor.rowcount == 1
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def disable_user(user_id: int) -> User:
    """Disable an account and revoke all of its active sessions atomically."""

    _validate_user_id(user_id)
    connection = get_connection()
    try:
        cursor = connection.cursor()
        cursor.execute("BEGIN IMMEDIATE")
        user = _get_user_by_id(connection, user_id)
        now = _utc_timestamp()
        cursor.execute("""
            UPDATE users
            SET account_status = 'disabled', updated_at = ?
            WHERE id = ?
        """, (now, user_id))
        cursor.execute("""
            UPDATE user_sessions
            SET revoked_at = ?
            WHERE user_id = ?
              AND revoked_at IS NULL
        """, (now, user_id))
        connection.commit()
        return User(
            id=user.id,
            email=user.email,
            role=user.role,
            account_status="disabled",
            created_at=user.created_at,
            last_login_at=user.last_login_at,
            name=user.name,
        )
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def list_users() -> list[User]:
    """Every account, admins first, then by name."""
    connection = get_connection()
    try:
        rows = connection.execute("SELECT * FROM users ORDER BY role = 'admin' DESC, account_status, display_name, email").fetchall()
        return [_user_from_row(row) for row in rows]
    finally:
        connection.close()


def update_user(user_id: int, *, name: str | None = None, password: str | None = None,
                active: bool | None = None, role: Role | str | None = None) -> User:
    """Change a staff account: its name, password, role, or switch it on again. A new password, a role
    change or switching it off signs the account out everywhere."""
    _validate_user_id(user_id)
    connection = get_connection()
    try:
        cursor = connection.cursor()
        cursor.execute("BEGIN IMMEDIATE")
        user = _get_user_by_id(connection, user_id)
        now = _utc_timestamp()
        sign_out = False
        if name is not None:
            cursor.execute("UPDATE users SET display_name = ?, updated_at = ? WHERE id = ?", (str(name).strip()[:80], now, user_id))
        if password is not None:
            cursor.execute("UPDATE users SET password_hash = ?, updated_at = ? WHERE id = ?", (hash_password(password), now, user_id))
            sign_out = True
        if role is not None:
            new_role = Role(role)
            if new_role != user.role:
                cursor.execute("UPDATE users SET role = ?, updated_at = ? WHERE id = ?", (new_role.value, now, user_id))
                sign_out = True
        if active is not None:
            cursor.execute("UPDATE users SET account_status = ?, updated_at = ? WHERE id = ?",
                           ("active" if active else "disabled", now, user_id))
            sign_out = sign_out or not active
        if sign_out:
            cursor.execute("UPDATE user_sessions SET revoked_at = ? WHERE user_id = ? AND revoked_at IS NULL", (now, user_id))
        connection.commit()
        return _get_user_by_id(connection, user_id)
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()
