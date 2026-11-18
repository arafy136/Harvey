
import sys
from pathlib import Path

# Add backend directory to Python path
BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

from app.db.database import get_connection
from app.db.schema import initialize_database


def test_company_and_prospect_relationship():
    initialize_database()

    connection = get_connection()

    try:
        cursor = connection.cursor()

        # Insert a test company
        cursor.execute("""
            INSERT INTO companies (
                name,
                website,
                industry,
                country,
                city,
                source,
                description
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (
            "Harvey Test Company",
            "https://example.com",
            "Software Development",
            "United States",
            "New York",
            "Manual Test",
            "Temporary test record for database verification"
        ))

        company_id = cursor.lastrowid

        # Insert a prospect linked to that company
        cursor.execute("""
            INSERT INTO prospects (
                company_id,
                full_name,
                job_title,
                email,
                is_decision_maker,
                lead_score
            )
            VALUES (?, ?, ?, ?, ?, ?)
        """, (
            company_id,
            "John Test",
            "Business Owner",
            "john@example.com",
            1,
            85
        ))

        connection.commit()

        # Retrieve both records using their relationship
        result = cursor.execute("""
            SELECT
                companies.name AS company_name,
                prospects.full_name AS prospect_name,
                prospects.lead_score
            FROM prospects
            JOIN companies
                ON prospects.company_id = companies.id
            WHERE companies.id = ?
        """, (company_id,)).fetchone()

        print("\nDatabase relationship test passed!")
        print("Company:", result["company_name"])
        print("Prospect:", result["prospect_name"])
        print("Lead score:", result["lead_score"])

        # Remove temporary test records
        cursor.execute(
            "DELETE FROM prospects WHERE company_id = ?",
            (company_id,)
        )
        cursor.execute(
            "DELETE FROM companies WHERE id = ?",
            (company_id,)
        )

        connection.commit()
        print("Temporary test records cleaned up successfully.")

    except Exception:
        connection.rollback()
        raise

    finally:
        connection.close()


if __name__ == "__main__":
    test_company_and_prospect_relationship()
