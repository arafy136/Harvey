"""Draft-only outreach workflow with explicit, auditable approval.

The service intentionally does not contain email, HTTP, CRM, or automation
code.  An approved draft is still only an approved internal record.
"""

from app.db.database import get_connection


VALID_DRAFT_STATUSES = {"draft", "pending_approval", "approved", "rejected"}


def _positive_id(value, label):
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{label} must be a positive whole number.")


def _required_text(value, label, maximum_length):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} is required.")
    normalized = value.strip()
    if len(normalized) > maximum_length:
        raise ValueError(f"{label} is too long.")
    return normalized


def _optional_text(value, label, maximum_length):
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{label} must be text.")
    normalized = value.strip()
    if len(normalized) > maximum_length:
        raise ValueError(f"{label} is too long.")
    return normalized or None


def _draft_select_clause():
    return """
        SELECT
            drafts.*,
            prospects.full_name AS prospect_name,
            prospects.email AS prospect_email,
            prospects.contact_verification,
            companies.id AS company_id,
            companies.name AS company_name,
            creator.email AS created_by_email,
            reviewer.email AS reviewed_by_email,
            (
                SELECT COUNT(*)
                FROM outreach_approval_events AS events
                WHERE events.outreach_draft_id = drafts.id
            ) AS event_count
        FROM outreach_drafts AS drafts
        JOIN prospects ON prospects.id = drafts.prospect_id
        JOIN companies ON companies.id = prospects.company_id
        JOIN users AS creator ON creator.id = drafts.created_by_user_id
        LEFT JOIN users AS reviewer ON reviewer.id = drafts.reviewed_by_user_id
    """


def _get_draft(connection, draft_id):
    draft = connection.execute(
        _draft_select_clause() + " WHERE drafts.id = ?", (draft_id,)
    ).fetchone()
    if not draft:
        raise ValueError("Outreach draft does not exist.")
    return dict(draft)


def _append_event(cursor, draft_id, action, actor_user_id, note=None):
    cursor.execute("""
        INSERT INTO outreach_approval_events (
            outreach_draft_id, action, actor_user_id, note
        )
        VALUES (?, ?, ?, ?)
    """, (draft_id, action, actor_user_id, note))


def create_outreach_draft(prospect_id, subject, body, created_by_user_id):
    """Save a message draft for a known prospect; it is not sent."""

    _positive_id(prospect_id, "Prospect ID")
    _positive_id(created_by_user_id, "Creator user ID")
    subject = _required_text(subject, "Subject", 255)
    body = _required_text(body, "Message", 20000)

    connection = get_connection()
    try:
        cursor = connection.cursor()
        prospect = cursor.execute(
            "SELECT id FROM prospects WHERE id = ?", (prospect_id,)
        ).fetchone()
        if not prospect:
            raise ValueError("Prospect does not exist.")

        creator = cursor.execute("""
            SELECT id FROM users
            WHERE id = ? AND account_status = 'active'
        """, (created_by_user_id,)).fetchone()
        if not creator:
            raise ValueError("Draft creator does not exist or is disabled.")

        cursor.execute("""
            INSERT INTO outreach_drafts (
                prospect_id, subject, body, created_by_user_id
            )
            VALUES (?, ?, ?, ?)
        """, (prospect_id, subject, body, created_by_user_id))
        draft_id = cursor.lastrowid
        _append_event(cursor, draft_id, "draft_created", created_by_user_id)
        draft = _get_draft(connection, draft_id)
        connection.commit()
        return draft
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def list_outreach_drafts(status=None, limit=100):
    """List internal drafts and approval states, newest first."""

    if status is not None and status not in VALID_DRAFT_STATUSES:
        raise ValueError("Invalid outreach draft status.")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100:
        raise ValueError("Outreach draft limit must be between 1 and 100.")

    connection = get_connection()
    try:
        query = _draft_select_clause()
        parameters = []
        if status:
            query += " WHERE drafts.status = ?"
            parameters.append(status)
        query += " ORDER BY drafts.updated_at DESC, drafts.id DESC LIMIT ?"
        parameters.append(limit)
        return [dict(row) for row in connection.execute(query, parameters).fetchall()]
    finally:
        connection.close()


def get_outreach_draft(draft_id):
    """Return an outreach draft with its immutable approval history."""

    _positive_id(draft_id, "Outreach draft ID")
    connection = get_connection()
    try:
        draft = _get_draft(connection, draft_id)
        events = connection.execute("""
            SELECT events.*, users.email AS actor_email
            FROM outreach_approval_events AS events
            JOIN users ON users.id = events.actor_user_id
            WHERE events.outreach_draft_id = ?
            ORDER BY events.id ASC
        """, (draft_id,)).fetchall()
        return {"draft": draft, "events": [dict(event) for event in events]}
    finally:
        connection.close()


def _active_suppression(cursor, prospect):
    email = (prospect["email"] or "").strip().lower()
    return cursor.execute("""
        SELECT id, reason, suppression_scope
        FROM outreach_suppressions
        WHERE status = 'active'
          AND (
                (suppression_scope = 'contact'
                 AND identifier_type = 'email'
                 AND identifier_value = ?)
                OR (suppression_scope = 'prospect' AND prospect_id = ?)
                OR (suppression_scope = 'company' AND company_id = ?)
          )
        ORDER BY id ASC
        LIMIT 1
    """, (email, prospect["id"], prospect["company_id"])).fetchone()


def submit_outreach_draft(draft_id, actor_user_id):
    """Move a draft to admin review after rechecking outreach safeguards."""

    _positive_id(draft_id, "Outreach draft ID")
    _positive_id(actor_user_id, "Actor user ID")
    connection = get_connection()
    try:
        cursor = connection.cursor()
        cursor.execute("BEGIN IMMEDIATE")
        draft = _get_draft(connection, draft_id)
        if draft["status"] not in {"draft", "rejected"}:
            raise ValueError("Only a draft or rejected outreach message can be submitted.")

        actor = cursor.execute("""
            SELECT id FROM users
            WHERE id = ? AND account_status = 'active'
        """, (actor_user_id,)).fetchone()
        if not actor:
            raise ValueError("Submitting user does not exist or is disabled.")

        prospect = cursor.execute("""
            SELECT p.id, p.company_id, p.email, p.contact_verification,
                   c.status AS company_status
            FROM prospects AS p
            JOIN companies AS c ON c.id = p.company_id
            WHERE p.id = ?
        """, (draft["prospect_id"],)).fetchone()
        if not prospect:
            raise ValueError("Prospect does not exist.")
        if not prospect["email"]:
            raise ValueError("A recipient email is required before submitting outreach.")
        if prospect["contact_verification"] != "verified":
            raise ValueError("Contact verification must be marked verified before submitting outreach.")
        if prospect["company_status"] in {"inactive", "disqualified"}:
            raise ValueError("Outreach cannot be submitted for an inactive or disqualified company.")

        suppression = _active_suppression(cursor, prospect)
        if suppression:
            raise ValueError(
                "Outreach cannot be submitted because an active suppression is recorded."
            )

        cursor.execute("""
            UPDATE outreach_drafts
            SET status = 'pending_approval',
                reviewed_by_user_id = NULL,
                review_note = NULL,
                reviewed_at = NULL,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
        """, (draft_id,))
        _append_event(cursor, draft_id, "submitted", actor_user_id)
        updated = _get_draft(connection, draft_id)
        connection.commit()
        return updated
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def review_outreach_draft(draft_id, decision, reviewer_user_id, note=None):
    """Record an administrator's approval or rejection; never send a message."""

    _positive_id(draft_id, "Outreach draft ID")
    _positive_id(reviewer_user_id, "Reviewer user ID")
    if decision not in {"approved", "rejected"}:
        raise ValueError("Outreach review decision must be approved or rejected.")
    note = _optional_text(note, "Review note", 5000)
    if decision == "rejected" and not note:
        raise ValueError("A review note is required when rejecting outreach.")

    connection = get_connection()
    try:
        cursor = connection.cursor()
        cursor.execute("BEGIN IMMEDIATE")
        draft = _get_draft(connection, draft_id)
        if draft["status"] != "pending_approval":
            raise ValueError("Only outreach awaiting approval can be reviewed.")

        reviewer = cursor.execute("""
            SELECT id FROM users
            WHERE id = ? AND account_status = 'active'
        """, (reviewer_user_id,)).fetchone()
        if not reviewer:
            raise ValueError("Reviewing user does not exist or is disabled.")

        cursor.execute("""
            UPDATE outreach_drafts
            SET status = ?,
                reviewed_by_user_id = ?,
                review_note = ?,
                reviewed_at = CURRENT_TIMESTAMP,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = ? AND status = 'pending_approval'
        """, (decision, reviewer_user_id, note, draft_id))
        if cursor.rowcount != 1:
            raise RuntimeError("Outreach review could not be recorded.")
        _append_event(cursor, draft_id, decision, reviewer_user_id, note)
        updated = _get_draft(connection, draft_id)
        connection.commit()
        return updated
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()
