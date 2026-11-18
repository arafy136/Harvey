
from app.db.database import get_connection


VALID_CONFIDENCE_LEVELS = {"high", "medium", "low"}
VALID_VERIFICATION_STATUSES = {"verified", "estimated", "unverified"}


def save_company_research(
    company_id,
    research_type,
    finding,
    evidence,
    source_url=None,
    related_service=None,
    confidence_level="medium",
    verification_status="unverified",
    estimated_impact=None
):
    """Save a research finding linked to a company."""

    if not isinstance(company_id, int) or isinstance(company_id, bool):
        raise ValueError("A valid company ID is required.")

    if not research_type or not research_type.strip():
        raise ValueError("Research type is required.")

    if not finding or not finding.strip():
        raise ValueError("Research finding is required.")

    if not evidence or not evidence.strip():
        raise ValueError("Research evidence is required.")

    if confidence_level not in VALID_CONFIDENCE_LEVELS:
        raise ValueError("Invalid confidence level.")

    if verification_status not in VALID_VERIFICATION_STATUSES:
        raise ValueError("Invalid verification status.")

    connection = get_connection()

    try:
        cursor = connection.cursor()

        company = cursor.execute(
            "SELECT id FROM companies WHERE id = ?",
            (company_id,)
        ).fetchone()

        if not company:
            raise ValueError("Company does not exist.")

        cursor.execute("""
            INSERT INTO company_research (
                company_id,
                research_type,
                finding,
                evidence,
                source_url,
                related_service,
                confidence_level,
                verification_status,
                estimated_impact
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            company_id,
            research_type.strip(),
            finding.strip(),
            evidence.strip(),
            source_url,
            related_service,
            confidence_level,
            verification_status,
            estimated_impact
        ))

        research_id = cursor.lastrowid
        connection.commit()

        return research_id

    except Exception:
        connection.rollback()
        raise

    finally:
        connection.close()


def get_company_research(company_id):
    """Retrieve all research findings for a company."""

    connection = get_connection()

    try:
        cursor = connection.cursor()

        results = cursor.execute("""
            SELECT *
            FROM company_research
            WHERE company_id = ?
            ORDER BY researched_at DESC, id DESC
        """, (company_id,)).fetchall()

        return [dict(row) for row in results]

    finally:
        connection.close()


def get_research_by_id(research_id):
    """Retrieve one research finding."""

    connection = get_connection()

    try:
        cursor = connection.cursor()

        result = cursor.execute("""
            SELECT *
            FROM company_research
            WHERE id = ?
        """, (research_id,)).fetchone()

        return dict(result) if result else None

    finally:
        connection.close()
