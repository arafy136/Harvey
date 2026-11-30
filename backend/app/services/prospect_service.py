
from app.db.database import get_connection


def create_company(
    name,
    website=None,
    industry=None,
    country=None,
    city=None,
    company_size=None,
    description=None,
    source=None
):
    """Create a new company while checking for duplicates."""

    if not name or not name.strip():
        raise ValueError("Company name is required.")

    connection = get_connection()

    try:
        cursor = connection.cursor()

        # Check for duplicate company
        if website and website.strip():
            existing = cursor.execute("""
                SELECT id FROM companies
                WHERE LOWER(TRIM(website)) = LOWER(TRIM(?))
            """, (website.strip().rstrip("/"),)).fetchone()
        else:
            existing = cursor.execute("""
                SELECT id FROM companies
                WHERE LOWER(TRIM(name)) = LOWER(TRIM(?))
                AND LOWER(TRIM(COALESCE(country, ''))) =
                    LOWER(TRIM(COALESCE(?, '')))
            """, (name.strip(), country)).fetchone()

        if existing:
            raise ValueError(
                f"Company already exists. ID: {existing['id']}"
            )

        cursor.execute("""
            INSERT INTO companies (
                name, website, industry, country, city,
                company_size, description, source
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            name.strip(), website, industry, country, city,
            company_size, description, source
        ))

        company_id = cursor.lastrowid
        connection.commit()

        return company_id

    except Exception:
        connection.rollback()
        raise

    finally:
        connection.close()


def create_prospect(
    company_id,
    full_name,
    job_title=None,
    email=None,
    phone=None,
    linkedin_url=None,
    is_decision_maker=False,
    contact_verification="unverified",
):
    """Create a prospect linked to an existing company."""

    if not company_id:
        raise ValueError("Company ID is required.")

    if email and "@" not in email:
        raise ValueError("Please provide a valid email address.")

    if contact_verification not in {"verified", "estimated", "unverified"}:
        raise ValueError("Invalid contact verification status.")

    connection = get_connection()

    try:
        cursor = connection.cursor()

        # Verify that the company exists
        company = cursor.execute("""
            SELECT id FROM companies WHERE id = ?
        """, (company_id,)).fetchone()

        if not company:
            raise ValueError("Company does not exist.")

        # Check for duplicate email within the same company
        if email and email.strip():
            existing = cursor.execute("""
                SELECT id FROM prospects
                WHERE company_id = ?
                AND LOWER(TRIM(email)) = LOWER(TRIM(?))
            """, (company_id, email.strip())).fetchone()

            if existing:
                raise ValueError(
                    f"Prospect already exists. ID: {existing['id']}"
                )

        cursor.execute("""
            INSERT INTO prospects (
                company_id,
                full_name,
                job_title,
                email,
                phone,
                linkedin_url,
                is_decision_maker,
                contact_verification
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            company_id,
            full_name,
            job_title,
            email,
            phone,
            linkedin_url,
            int(is_decision_maker),
            contact_verification,
        ))

        prospect_id = cursor.lastrowid
        connection.commit()

        return prospect_id

    except Exception:
        connection.rollback()
        raise

    finally:
        connection.close()


def update_contact_verification(prospect_id, contact_verification):
    """Record the team's current confidence in a prospect contact channel."""

    if isinstance(prospect_id, bool) or not isinstance(prospect_id, int) or prospect_id <= 0:
        raise ValueError("Prospect ID must be a positive whole number.")

    if contact_verification not in {"verified", "estimated", "unverified"}:
        raise ValueError("Invalid contact verification status.")

    connection = get_connection()
    try:
        cursor = connection.cursor()
        cursor.execute("""
            UPDATE prospects
            SET contact_verification = ?, updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
        """, (contact_verification, prospect_id))
        if cursor.rowcount != 1:
            raise ValueError("Prospect does not exist.")

        prospect = cursor.execute(
            "SELECT * FROM prospects WHERE id = ?", (prospect_id,)
        ).fetchone()
        connection.commit()
        return dict(prospect)
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def get_company(company_id):
    """Retrieve a company by its ID."""

    connection = get_connection()

    try:
        company = connection.execute("""
            SELECT * FROM companies
            WHERE id = ?
        """, (company_id,)).fetchone()

        return dict(company) if company else None

    finally:
        connection.close()


def list_companies(search_term=None, limit=50):
    """List companies with their prospect count for the local dashboard."""

    if isinstance(limit, bool) or not isinstance(limit, int):
        raise ValueError("Company list limit must be a whole number.")

    if not 1 <= limit <= 100:
        raise ValueError("Company list limit must be between 1 and 100.")

    connection = get_connection()

    try:
        query = """
            SELECT
                companies.*,
                COUNT(prospects.id) AS prospect_count
            FROM companies
            LEFT JOIN prospects ON prospects.company_id = companies.id
        """
        parameters = []

        if search_term and search_term.strip():
            query += """
                WHERE (
                    LOWER(companies.name) LIKE LOWER(?)
                    OR LOWER(COALESCE(companies.industry, '')) LIKE LOWER(?)
                    OR LOWER(COALESCE(companies.country, '')) LIKE LOWER(?)
                )
            """
            term = f"%{search_term.strip()}%"
            parameters.extend([term, term, term])

        query += """
            GROUP BY companies.id
            ORDER BY companies.updated_at DESC, companies.id DESC
            LIMIT ?
        """
        parameters.append(limit)

        results = connection.execute(query, parameters).fetchall()
        return [dict(result) for result in results]

    finally:
        connection.close()


def get_company_prospects(company_id):
    """Retrieve all prospects belonging to a company."""

    connection = get_connection()

    try:
        prospects = connection.execute("""
            SELECT * FROM prospects
            WHERE company_id = ?
            ORDER BY lead_score DESC
        """, (company_id,)).fetchall()

        return [dict(prospect) for prospect in prospects]

    finally:
        connection.close()


def search_prospects(
    search_term=None,
    industry=None,
    country=None,
    min_score=None
):
    """Search prospects using company and contact information."""

    connection = get_connection()

    try:
        query = """
            SELECT
                prospects.*,
                companies.name AS company_name,
                companies.website AS company_website,
                companies.industry AS company_industry,
                companies.country AS company_country
            FROM prospects
            JOIN companies
                ON prospects.company_id = companies.id
            WHERE 1=1
        """

        parameters = []

        if search_term:
            query += """
                AND (
                    LOWER(prospects.full_name) LIKE LOWER(?)
                    OR LOWER(prospects.email) LIKE LOWER(?)
                    OR LOWER(companies.name) LIKE LOWER(?)
                )
            """
            term = f"%{search_term.strip()}%"
            parameters.extend([term, term, term])

        if industry:
            query += " AND LOWER(companies.industry) = LOWER(?)"
            parameters.append(industry.strip())

        if country:
            query += " AND LOWER(companies.country) = LOWER(?)"
            parameters.append(country.strip())

        if min_score is not None:
            query += " AND prospects.lead_score >= ?"
            parameters.append(min_score)

        query += " ORDER BY prospects.lead_score DESC"

        results = connection.execute(
            query, parameters
        ).fetchall()

        return [dict(result) for result in results]

    finally:
        connection.close()
