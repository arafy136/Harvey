"""Local cPanel-mail configuration and controlled outreach delivery.

Passwords are written only to the operating-system credential vault through
``keyring``.  The SQLite database keeps safe connection metadata and delivery
audit information, never a mailbox password or token.
"""

import imaplib
import json
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import make_msgid

import keyring

from app.db.database import get_connection
from app.core import focus


KEYRING_SERVICE = "Harvey cPanel Mail"


def _required_text(value, label, maximum_length=10000):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} is required.")
    normalized = value.strip()
    if len(normalized) > maximum_length:
        raise ValueError(f"{label} is too long.")
    return normalized


def _positive_id(value, label):
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{label} must be a positive whole number.")


def _validate_host(value, label):
    host = _required_text(value, label, 255)
    if any(character in host for character in ("/", "\\", "@", " ")):
        raise ValueError(f"{label} must be a hostname, without a path or username.")
    return host


def _validate_port(value, label):
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 65535:
        raise ValueError(f"{label} must be a valid port number.")
    return value


def _credential_key(account_email):
    return _required_text(account_email, "Mailbox email", 254).lower()


def _safe_error(error):
    # Do not retain provider responses, credential hints, or raw stack traces.
    if isinstance(error, (imaplib.IMAP4.error, smtplib.SMTPAuthenticationError)):
        return "Mailbox authentication failed. Check the mailbox credentials."
    if isinstance(error, (OSError, smtplib.SMTPException)):
        return "Harvey could not connect to the mail server. Check the host and ports."
    return "Harvey could not complete the mail connection check."


def _test_cpanel_connection(configuration, password):
    context = ssl.create_default_context()
    with imaplib.IMAP4_SSL(
        configuration["imap_host"],
        configuration["imap_port"],
        ssl_context=context,
        timeout=15,
    ) as imap_client:
        imap_client.login(configuration["account_email"], password)
        imap_client.logout()

    with _open_smtp_connection(configuration, context, timeout=15) as smtp_client:
        smtp_client.login(configuration["account_email"], password)


def _open_smtp_connection(configuration, context, timeout):
    """Open cPanel SMTP using SSL on 465 or STARTTLS on other standard ports."""

    if configuration["smtp_port"] == 465:
        return smtplib.SMTP_SSL(
            configuration["smtp_host"],
            configuration["smtp_port"],
            context=context,
            timeout=timeout,
        )

    smtp_client = smtplib.SMTP(
        configuration["smtp_host"],
        configuration["smtp_port"],
        timeout=timeout,
    )
    smtp_client.ehlo()
    smtp_client.starttls(context=context)
    smtp_client.ehlo()
    return smtp_client


def _upsert_connection(connection, provider, status, account_email, configuration, error=None):
    connection.execute("""
        INSERT INTO integration_connections (
            provider, status, account_email, configuration_json, last_error,
            connected_at, updated_at
        )
        VALUES (?, ?, ?, ?, ?,
                CASE WHEN ? = 'connected' THEN CURRENT_TIMESTAMP ELSE NULL END,
                CURRENT_TIMESTAMP)
        ON CONFLICT(provider) DO UPDATE SET
            status = excluded.status,
            account_email = excluded.account_email,
            configuration_json = excluded.configuration_json,
            last_error = excluded.last_error,
            connected_at = CASE
                WHEN excluded.status = 'connected' THEN CURRENT_TIMESTAMP
                ELSE integration_connections.connected_at
            END,
            updated_at = CURRENT_TIMESTAMP
    """, (
        provider,
        status,
        account_email,
        json.dumps(configuration, sort_keys=True),
        error,
        status,
    ))


def configure_cpanel_mail(
    account_email,
    imap_host,
    imap_port,
    smtp_host,
    smtp_port,
    password,
):
    """Validate cPanel IMAP/SMTP settings and retain the password in keyring."""

    account_email = _credential_key(account_email)
    configuration = {
        "account_email": account_email,
        "imap_host": _validate_host(imap_host, "IMAP host"),
        "imap_port": _validate_port(imap_port, "IMAP port"),
        "smtp_host": _validate_host(smtp_host, "SMTP host"),
        "smtp_port": _validate_port(smtp_port, "SMTP port"),
    }
    password = _required_text(password, "Mailbox password", 10000)

    try:
        _test_cpanel_connection(configuration, password)
    except Exception as error:
        connection = get_connection()
        try:
            _upsert_connection(
                connection,
                "cpanel_mail",
                "error",
                account_email,
                configuration,
                _safe_error(error),
            )
            connection.commit()
        finally:
            connection.close()
        raise ValueError(_safe_error(error)) from None

    try:
        keyring.set_password(KEYRING_SERVICE, account_email, password)
    except Exception as error:
        raise ValueError(
            "Harvey could not save the mailbox password in the Windows credential vault."
        ) from error

    connection = get_connection()
    try:
        _upsert_connection(
            connection,
            "cpanel_mail",
            "connected",
            account_email,
            configuration,
        )
        connection.commit()
        return get_integration_statuses(connection)["cpanel_mail"]
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def mark_assistant_calendar_connected(account_email):
    """Record the calendar account available to Harvey through its assistant."""

    account_email = _credential_key(account_email)
    connection = get_connection()
    try:
        _upsert_connection(
            connection,
            "google_calendar",
            "assistant_connected",
            account_email,
            {"connection_type": "assistant_connector"},
        )
        connection.commit()
        return get_integration_statuses(connection)["google_calendar"]
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def _connection_payload(row):
    if not row:
        return {
            "status": "not_configured",
            "account_email": None,
            "last_error": None,
            "connected_at": None,
            "secret_configured": False,
        }
    return {
        "status": row["status"],
        "account_email": row["account_email"],
        "last_error": row["last_error"],
        "connected_at": row["connected_at"],
        "secret_configured": bool(
            row["provider"] == "cpanel_mail"
            and row["account_email"]
            and focus.secret(KEYRING_SERVICE, row["account_email"])
        ),
    }


def get_integration_statuses(connection=None):
    """Return safe status information without exposing connection secrets."""

    owns_connection = connection is None
    connection = connection or get_connection()
    try:
        records = {
            row["provider"]: row
            for row in connection.execute("""
                SELECT * FROM integration_connections
                WHERE provider IN ('cpanel_mail', 'google_calendar')
            """).fetchall()
        }
        return {
            "cpanel_mail": _connection_payload(records.get("cpanel_mail")),
            "google_calendar": _connection_payload(records.get("google_calendar")),
        }
    finally:
        if owns_connection:
            connection.close()


def _get_delivery_context(connection, draft_id):
    row = connection.execute("""
        SELECT
            drafts.id,
            drafts.subject,
            drafts.body,
            drafts.status AS draft_status,
            prospects.id AS prospect_id,
            prospects.email AS recipient_email,
            prospects.contact_verification,
            prospects.company_id,
            companies.status AS company_status
        FROM outreach_drafts AS drafts
        JOIN prospects ON prospects.id = drafts.prospect_id
        JOIN companies ON companies.id = prospects.company_id
        WHERE drafts.id = ?
    """, (draft_id,)).fetchone()
    if not row:
        raise ValueError("Outreach draft does not exist.")
    return dict(row)


def _ensure_delivery_is_safe(connection, draft):
    if draft["draft_status"] != "approved":
        raise ValueError("Only an approved outreach draft can be delivered.")
    if not draft["recipient_email"]:
        raise ValueError("The prospect has no recipient email address.")
    if draft["contact_verification"] != "verified":
        raise ValueError("Contact verification must remain verified before delivery.")
    if draft["company_status"] in {"inactive", "disqualified"}:
        raise ValueError("The prospect's company is not active for outreach.")

    suppressed = connection.execute("""
        SELECT id
        FROM outreach_suppressions
        WHERE status = 'active'
          AND (
                (suppression_scope = 'contact'
                 AND identifier_type = 'email'
                 AND identifier_value = ?)
                OR (suppression_scope = 'prospect' AND prospect_id = ?)
                OR (suppression_scope = 'company' AND company_id = ?)
          )
        LIMIT 1
    """, (
        draft["recipient_email"].strip().lower(),
        draft["prospect_id"],
        draft["company_id"],
    )).fetchone()
    if suppressed:
        raise ValueError("An active suppression prevents this email from being delivered.")


def _get_live_cpanel_configuration(connection):
    row = connection.execute("""
        SELECT * FROM integration_connections
        WHERE provider = 'cpanel_mail'
    """).fetchone()
    if not row or row["status"] != "connected":
        raise ValueError("Connect the cPanel mailbox before delivering approved outreach.")
    password = focus.secret(KEYRING_SERVICE, row["account_email"])
    if not password:
        raise ValueError("The secure mailbox credential is unavailable. Reconnect the cPanel mailbox.")
    return json.loads(row["configuration_json"]), password


def deliver_approved_draft(draft_id, requested_by_user_id):
    """Deliver one approved draft through cPanel SMTP and audit its outcome."""

    _positive_id(draft_id, "Outreach draft ID")
    _positive_id(requested_by_user_id, "Requesting user ID")

    connection = get_connection()
    try:
        cursor = connection.cursor()
        cursor.execute("BEGIN IMMEDIATE")
        draft = _get_delivery_context(connection, draft_id)
        _ensure_delivery_is_safe(connection, draft)
        configuration, password = _get_live_cpanel_configuration(connection)
        existing = cursor.execute("""
            SELECT * FROM outbound_email_deliveries
            WHERE outreach_draft_id = ?
        """, (draft_id,)).fetchone()
        if existing and existing["status"] == "sent":
            raise ValueError("This approved draft has already been delivered.")

        if existing:
            cursor.execute("""
                UPDATE outbound_email_deliveries
                SET status = 'sending', safe_error_message = NULL,
                    requested_by_user_id = ?, updated_at = CURRENT_TIMESTAMP
                WHERE outreach_draft_id = ?
            """, (requested_by_user_id, draft_id))
            delivery_id = existing["id"]
        else:
            cursor.execute("""
                INSERT INTO outbound_email_deliveries (
                    outreach_draft_id, recipient_email, requested_by_user_id
                )
                VALUES (?, ?, ?)
            """, (draft_id, draft["recipient_email"], requested_by_user_id))
            delivery_id = cursor.lastrowid
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()

    message = EmailMessage()
    message["From"] = configuration["account_email"]
    message["To"] = draft["recipient_email"]
    message["Subject"] = draft["subject"]
    message_id = make_msgid()
    message["Message-ID"] = message_id
    message.set_content(draft["body"])

    try:
        context = ssl.create_default_context()
        with _open_smtp_connection(configuration, context, timeout=20) as smtp_client:
            smtp_client.login(configuration["account_email"], password)
            refused = smtp_client.send_message(message)
            if refused:
                raise smtplib.SMTPRecipientsRefused(refused)
    except Exception as error:
        connection = get_connection()
        try:
            connection.execute("""
                UPDATE outbound_email_deliveries
                SET status = 'failed', safe_error_message = ?,
                    updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
            """, (_safe_error(error), delivery_id))
            connection.commit()
        finally:
            connection.close()
        raise ValueError(_safe_error(error)) from None

    connection = get_connection()
    try:
        connection.execute("""
            UPDATE outbound_email_deliveries
            SET status = 'sent', provider_message_id = ?, sent_at = CURRENT_TIMESTAMP,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
        """, (message_id, delivery_id))
        delivery = connection.execute("""
            SELECT * FROM outbound_email_deliveries WHERE id = ?
        """, (delivery_id,)).fetchone()
        connection.commit()
        return dict(delivery)
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()
