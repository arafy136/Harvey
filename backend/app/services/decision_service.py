
from app.db.database import get_connection


VALID_CONFIDENCE_LEVELS = {"high", "medium", "low"}


def save_decision(
    decision_type,
    decision,
    reasoning,
    evidence,
    recommended_action,
    company_id=None,
    prospect_id=None,
    weaknesses=None,
    confidence_level="medium",
    score=None
):
    """Save a decision and its supporting intelligence."""

    if not decision_type or not decision_type.strip():
        raise ValueError("Decision type is required.")

    if not decision or not decision.strip():
        raise ValueError("Decision is required.")

    if not reasoning or not reasoning.strip():
        raise ValueError("Decision reasoning is required.")

    if not evidence or not evidence.strip():
        raise ValueError("Supporting evidence is required.")

    if not recommended_action or not recommended_action.strip():
        raise ValueError("Recommended action is required.")

    if confidence_level not in VALID_CONFIDENCE_LEVELS:
        raise ValueError("Invalid confidence level.")

    if score is not None:
        if isinstance(score, bool) or not isinstance(score, int):
            raise ValueError("Score must be an integer.")

        if not 0 <= score <= 100:
            raise ValueError("Score must be between 0 and 100.")

    connection = get_connection()

    try:
        cursor = connection.cursor()

        if company_id is not None:
            company = cursor.execute(
                "SELECT id FROM companies WHERE id = ?",
                (company_id,)
            ).fetchone()

            if not company:
                raise ValueError("Company does not exist.")

        if prospect_id is not None:
            prospect = cursor.execute(
                "SELECT id FROM prospects WHERE id = ?",
                (prospect_id,)
            ).fetchone()

            if not prospect:
                raise ValueError("Prospect does not exist.")

        if company_id is None and prospect_id is not None:
            prospect = cursor.execute(
                "SELECT company_id FROM prospects WHERE id = ?",
                (prospect_id,)
            ).fetchone()

            company_id = prospect["company_id"]

        if company_id is None and prospect_id is None:
            raise ValueError("A company or prospect ID is required.")

        cursor.execute("""
            INSERT INTO decision_records (
                company_id,
                prospect_id,
                decision_type,
                decision,
                reasoning,
                evidence,
                weaknesses,
                recommended_action,
                confidence_level,
                score
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            company_id,
            prospect_id,
            decision_type.strip(),
            decision.strip(),
            reasoning.strip(),
            evidence.strip(),
            weaknesses,
            recommended_action.strip(),
            confidence_level,
            score
        ))

        decision_id = cursor.lastrowid
        connection.commit()

        return decision_id

    except Exception:
        connection.rollback()
        raise

    finally:
        connection.close()


def get_decision(decision_id):
    """Retrieve a single decision record."""

    connection = get_connection()

    try:
        result = connection.execute("""
            SELECT *
            FROM decision_records
            WHERE id = ?
        """, (decision_id,)).fetchone()

        return dict(result) if result else None

    finally:
        connection.close()


def get_company_decisions(company_id):
    """Retrieve all decisions associated with a company."""

    connection = get_connection()

    try:
        results = connection.execute("""
            SELECT *
            FROM decision_records
            WHERE company_id = ?
            ORDER BY created_at DESC, id DESC
        """, (company_id,)).fetchall()

        return [dict(row) for row in results]

    finally:
        connection.close()


def get_prospect_decisions(prospect_id):
    """Retrieve all decisions associated with a prospect."""

    connection = get_connection()

    try:
        results = connection.execute("""
            SELECT *
            FROM decision_records
            WHERE prospect_id = ?
            ORDER BY created_at DESC, id DESC
        """, (prospect_id,)).fetchall()

        return [dict(row) for row in results]

    finally:
        connection.close()
