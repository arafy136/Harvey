
"""
Harvey Suppression Service

Manages persistent outreach restrictions.

Safety rules:
- Existing suppression records are never overwritten.
- Repeated suppression requests do not modify existing records.
- Suppression removal requires authorization details.
- Suppression records are deactivated, never hard-deleted.
- Every deactivation creates an immutable audit event.
"""

from app.db.database import get_connection


ALLOWED_TYPES = {"email", "phone", "other"}
ALLOWED_SCOPES = {"contact", "prospect", "company"}

ALLOWED_REASONS = {
    "opt_out",
    "complaint",
    "invalid_contact",
    "manual_block"
}


def _validate_positive_id(value, field_name):
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or value <= 0
    ):
        raise ValueError(
            f"{field_name} must be a positive whole number."
        )


def _validate_required_text(value, field_name):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} is required.")


def add_suppression(
    identifier_type,
    identifier_value,
    suppression_scope,
    reason,
    company_id=None,
    prospect_id=None,
    source=None
):
    """Create a suppression record without overwriting existing records."""

    if identifier_type not in ALLOWED_TYPES:
        raise ValueError("Invalid identifier type.")

    _validate_required_text(identifier_value, "Identifier value")

    if suppression_scope not in ALLOWED_SCOPES:
        raise ValueError("Invalid suppression scope.")

    if reason not in ALLOWED_REASONS:
        raise ValueError("Invalid suppression reason.")

    if source is not None:
        _validate_required_text(source, "Source")

    if company_id is not None:
        _validate_positive_id(company_id, "Company ID")

    if prospect_id is not None:
        _validate_positive_id(prospect_id, "Prospect ID")

    if suppression_scope == "prospect" and prospect_id is None:
        raise ValueError(
            "Prospect ID is required for prospect-level suppression."
        )

    if suppression_scope == "company" and company_id is None:
        raise ValueError(
            "Company ID is required for company-level suppression."
        )

    identifier_value = identifier_value.strip().lower()

    connection = get_connection()

    try:
        cursor = connection.cursor()

        cursor.execute("""
            INSERT OR IGNORE INTO outreach_suppressions (
                identifier_type,
                identifier_value,
                suppression_scope,
                company_id,
                prospect_id,
                reason,
                source,
                status
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, 'active')
        """, (
            identifier_type,
            identifier_value,
            suppression_scope,
            company_id,
            prospect_id,
            reason,
            source.strip() if source else None
        ))

        created = cursor.rowcount == 1

        record = cursor.execute("""
            SELECT *
            FROM outreach_suppressions
            WHERE identifier_type = ?
              AND identifier_value = ?
              AND suppression_scope = ?
        """, (
            identifier_type,
            identifier_value,
            suppression_scope
        )).fetchone()

        if not record:
            raise RuntimeError(
                "Suppression record could not be retrieved."
            )

        connection.commit()

        return {
            "created": created,
            "record": dict(record)
        }

    except Exception:
        connection.rollback()
        raise

    finally:
        connection.close()


def is_suppressed(
    identifier_type,
    identifier_value,
    company_id=None,
    prospect_id=None
):
    """Check active contact, prospect, and company restrictions."""

    if identifier_type not in ALLOWED_TYPES:
        raise ValueError("Invalid identifier type.")

    _validate_required_text(identifier_value, "Identifier value")

    if company_id is not None:
        _validate_positive_id(company_id, "Company ID")

    if prospect_id is not None:
        _validate_positive_id(prospect_id, "Prospect ID")

    identifier_value = identifier_value.strip().lower()

    connection = get_connection()

    try:
        cursor = connection.cursor()

        records = cursor.execute("""
            SELECT *
            FROM outreach_suppressions
            WHERE status = 'active'
              AND (
                    (
                        suppression_scope = 'contact'
                        AND identifier_type = ?
                        AND identifier_value = ?
                    )
                    OR (
                        suppression_scope = 'prospect'
                        AND prospect_id = ?
                    )
                    OR (
                        suppression_scope = 'company'
                        AND company_id = ?
                    )
              )
            ORDER BY id ASC
        """, (
            identifier_type,
            identifier_value,
            prospect_id,
            company_id
        )).fetchall()

        if records:
            record = records[0]

            return {
                "suppressed": True,
                "reason": record["reason"],
                "scope": record["suppression_scope"],
                "record_id": record["id"],
                "matching_records": [
                    dict(item) for item in records
                ]
            }

        return {
            "suppressed": False,
            "reason": None,
            "scope": None,
            "record_id": None,
            "matching_records": []
        }

    finally:
        connection.close()


def remove_suppression(
    suppression_id,
    actor,
    removal_reason,
    authorization_reference
):
    """
    Deactivate an active suppression and create an audit event.

    Authorization metadata is required, but actual permission
    verification must be enforced by Harvey's authorization layer.
    """

    _validate_positive_id(suppression_id, "Suppression ID")
    _validate_required_text(actor, "Actor")
    _validate_required_text(removal_reason, "Removal reason")
    _validate_required_text(
        authorization_reference,
        "Authorization reference"
    )

    connection = get_connection()

    try:
        cursor = connection.cursor()

        # Acquire a write lock before checking and changing status.
        cursor.execute("BEGIN IMMEDIATE")

        existing = cursor.execute("""
            SELECT *
            FROM outreach_suppressions
            WHERE id = ?
        """, (suppression_id,)).fetchone()

        if not existing:
            raise ValueError("Suppression record does not exist.")

        if existing["status"] != "active":
            raise ValueError(
                "Suppression record is not active. "
                "Removal has already occurred or the status is invalid."
            )

        cursor.execute("""
            UPDATE outreach_suppressions
            SET status = 'inactive',
                updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
              AND status = 'active'
        """, (suppression_id,))

        if cursor.rowcount != 1:
            raise RuntimeError(
                "Suppression status could not be updated."
            )

        cursor.execute("""
            INSERT INTO suppression_audit_events (
                suppression_id,
                action,
                actor,
                reason,
                authorization_reference
            )
            VALUES (?, 'deactivated', ?, ?, ?)
        """, (
            suppression_id,
            actor.strip(),
            removal_reason.strip(),
            authorization_reference.strip()
        ))

        audit_id = cursor.lastrowid

        updated_record = cursor.execute("""
            SELECT *
            FROM outreach_suppressions
            WHERE id = ?
        """, (suppression_id,)).fetchone()

        audit_event = cursor.execute("""
            SELECT *
            FROM suppression_audit_events
            WHERE id = ?
        """, (audit_id,)).fetchone()

        if not updated_record or not audit_event:
            raise RuntimeError(
                "Suppression removal audit verification failed."
            )

        connection.commit()

        return {
            "deactivated": True,
            "record": dict(updated_record),
            "audit_event": dict(audit_event)
        }

    except Exception:
        connection.rollback()
        raise

    finally:
        connection.close()
