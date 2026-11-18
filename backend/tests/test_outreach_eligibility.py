
import sys
from pathlib import Path
from uuid import uuid4

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

from app.db.database import get_connection
from app.services.suppression_service import add_suppression
from app.services.outreach_eligibility import evaluate_outreach_eligibility


def run_tests():
    """Run isolated outreach eligibility tests."""

    connection = get_connection()
    test_email = f"harvey-test-{uuid4().hex}@example.test"
    company_name = f"Harvey Test Company {uuid4().hex}"

    company_id = None
    prospect_id = None

    suppression_identifiers = []

    try:
        cursor = connection.cursor()

        # Create temporary test company
        cursor.execute("""
            INSERT INTO companies (name, status)
            VALUES (?, 'new')
        """, (company_name,))

        company_id = cursor.lastrowid

        # Create temporary prospect with verified email
        cursor.execute("""
            INSERT INTO prospects (
                company_id,
                full_name,
                email,
                contact_verification
            )
            VALUES (?, 'Harvey Test Prospect', ?, 'verified')
        """, (company_id, test_email))

        prospect_id = cursor.lastrowid
        connection.commit()

    finally:
        connection.close()

    def check(condition, message):
        if not condition:
            raise AssertionError(message)

        print(f"PASS: {message}")

    try:
        print("\nHARVEY OUTREACH ELIGIBILITY AUTOMATED TESTS\n")

        # Test 1: Normal eligible prospect
        result = evaluate_outreach_eligibility(
            prospect_id=prospect_id,
            service_relevance_score=20,
            actual_need_score=15,
            business_suitable=True
        )

        check(
            result["decision"] == "ready_to_contact",
            "Normal verified prospect is ready to contact."
        )

        check(
            result["database_suppressed"] is False,
            "Normal prospect has no database suppression."
        )

        # Test 2: Contact-level suppression
        add_suppression(
            identifier_type="email",
            identifier_value=test_email,
            suppression_scope="contact",
            reason="opt_out",
            source="automated_test"
        )

        suppression_identifiers.append(("email", test_email, "contact"))

        result = evaluate_outreach_eligibility(
            prospect_id=prospect_id,
            service_relevance_score=20,
            actual_need_score=15,
            business_suitable=True
        )

        check(
            result["decision"] == "blocked",
            "Contact-level opt-out blocks outreach."
        )

        # Test 3: Prospect-level suppression
        prospect_identifier = f"test-prospect-{prospect_id}"

        add_suppression(
            identifier_type="other",
            identifier_value=prospect_identifier,
            suppression_scope="prospect",
            reason="opt_out",
            prospect_id=prospect_id,
            source="automated_test"
        )

        suppression_identifiers.append(
            ("other", prospect_identifier, "prospect")
        )

        result = evaluate_outreach_eligibility(
            prospect_id=prospect_id,
            service_relevance_score=20,
            actual_need_score=15,
            business_suitable=True,
            opt_out=False
        )

        check(
            result["database_suppressed"] is True,
            "Prospect-level database suppression is detected."
        )

        check(
            result["ready_to_contact"] is False,
            "Prospect-level opt-out blocks contact despite opt_out=False."
        )

        # Test 4: Company-level suppression
        company_identifier = f"test-company-{company_id}"

        add_suppression(
            identifier_type="other",
            identifier_value=company_identifier,
            suppression_scope="company",
            reason="manual_block",
            company_id=company_id,
            source="automated_test"
        )

        suppression_identifiers.append(
            ("other", company_identifier, "company")
        )

        result = evaluate_outreach_eligibility(
            prospect_id=prospect_id,
            service_relevance_score=20,
            actual_need_score=15,
            business_suitable=True
        )

        check(
            result["decision"] == "blocked",
            "Company-level suppression blocks outreach."
        )

        # Test 5: Invalid scoring input
        try:
            evaluate_outreach_eligibility(
                prospect_id=prospect_id,
                service_relevance_score=30,
                actual_need_score=15,
                business_suitable=True
            )
        except ValueError:
            print("PASS: Invalid scoring input is rejected.")
        else:
            raise AssertionError("Invalid scoring input was accepted.")

        print("\nALL OUTREACH ELIGIBILITY TESTS PASSED.")

    finally:
        # Remove only temporary test data and its suppression records.
        connection = get_connection()

        try:
            cursor = connection.cursor()

            for identifier_type, identifier_value, scope in suppression_identifiers:
                cursor.execute("""
                    DELETE FROM outreach_suppressions
                    WHERE identifier_type = ?
                      AND identifier_value = ?
                      AND suppression_scope = ?
                """, (identifier_type, identifier_value, scope))

            if prospect_id is not None:
                cursor.execute(
                    "DELETE FROM prospects WHERE id = ?",
                    (prospect_id,)
                )

            if company_id is not None:
                cursor.execute(
                    "DELETE FROM companies WHERE id = ?",
                    (company_id,)
                )

            connection.commit()

        except Exception:
            connection.rollback()
            raise

        finally:
            connection.close()


if __name__ == "__main__":
    run_tests()
