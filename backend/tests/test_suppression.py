
import sys
import sqlite3
import tempfile
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

from app.db import database
from app.db.schema import initialize_database
from app.services.suppression_service import (
    add_suppression,
    is_suppressed,
    remove_suppression,
)


def check(condition, message):
    if not condition:
        raise AssertionError(message)

    print(f"PASS: {message}")


def run_tests():
    """Run suppression tests using an isolated temporary database."""

    original_database_path = database.DATABASE_PATH

    try:
        with tempfile.TemporaryDirectory() as temp_dir:

            # Redirect Harvey's database connection to a temporary database.
            database.DATABASE_PATH = Path(temp_dir) / "harvey_test.db"

            initialize_database()

            print("\nHARVEY SUPPRESSION AUTOMATED TESTS\n")

            # Test 1: Create a suppression record.
            result = add_suppression(
                identifier_type="email",
                identifier_value="test@example.com",
                suppression_scope="contact",
                reason="opt_out",
                source="automated_test"
            )

            check(
                result["created"] is True,
                "New suppression record is created."
            )

            suppression_id = result["record"]["id"]

            check(
                result["record"]["status"] == "active",
                "New suppression starts with active status."
            )

            # Test 2: Verify active suppression blocks contact.
            result = is_suppressed(
                identifier_type="email",
                identifier_value="test@example.com"
            )

            check(
                result["suppressed"] is True,
                "Active suppression blocks outreach."
            )

            # Test 3: Deactivate suppression with audit metadata.
            removal = remove_suppression(
                suppression_id=suppression_id,
                actor="test_admin",
                removal_reason="Contact requested reinstatement.",
                authorization_reference="TEST-AUTH-001"
            )

            check(
                removal["deactivated"] is True,
                "Suppression is successfully deactivated."
            )

            check(
                removal["record"]["status"] == "inactive",
                "Suppression record is preserved with inactive status."
            )

            check(
                removal["audit_event"]["action"] == "deactivated",
                "Deactivation audit event is recorded."
            )

            check(
                removal["audit_event"]["actor"] == "test_admin",
                "Audit event records the actor."
            )

            check(
                removal["audit_event"]["reason"]
                == "Contact requested reinstatement.",
                "Audit event records the removal reason."
            )

            check(
                removal["audit_event"]["authorization_reference"]
                == "TEST-AUTH-001",
                "Audit event records the authorization reference."
            )

            # Test 4: Inactive suppression no longer blocks outreach.
            result = is_suppressed(
                identifier_type="email",
                identifier_value="test@example.com"
            )

            check(
                result["suppressed"] is False,
                "Deactivated suppression no longer blocks outreach."
            )

            # Test 5: Repeated removal must be rejected.
            try:
                remove_suppression(
                    suppression_id=suppression_id,
                    actor="test_admin",
                    removal_reason="Repeated removal attempt.",
                    authorization_reference="TEST-AUTH-002"
                )
            except ValueError:
                check(
                    True,
                    "Repeated suppression removal is rejected."
                )
            else:
                raise AssertionError(
                    "Repeated removal was unexpectedly accepted."
                )

            # Test 6: Missing authorization metadata is rejected.
            try:
                remove_suppression(
                    suppression_id=suppression_id,
                    actor="",
                    removal_reason="Test reason",
                    authorization_reference="TEST-AUTH-003"
                )
            except ValueError:
                check(
                    True,
                    "Missing actor information is rejected."
                )
            else:
                raise AssertionError(
                    "Missing actor information was accepted."
                )

            # Open one connection for rollback and audit integrity tests.
            connection = database.get_connection()

            try:
                # Test 7: Failed audit insertion must rollback deactivation.
                rollback_result = add_suppression(
                    identifier_type="email",
                    identifier_value="rollback-test@example.com",
                    suppression_scope="contact",
                    reason="manual_block",
                    source="automated_test"
                )

                rollback_id = rollback_result["record"]["id"]

                connection.execute("""
                    CREATE TRIGGER fail_suppression_audit_insert
                    BEFORE INSERT ON suppression_audit_events
                    BEGIN
                        SELECT RAISE(
                            ABORT,
                            'Simulated audit failure.'
                        );
                    END;
                """)

                # Release the database transaction before testing removal.
                connection.commit()

                try:
                    remove_suppression(
                        suppression_id=rollback_id,
                        actor="test_admin",
                        removal_reason="Rollback test.",
                        authorization_reference="TEST-ROLLBACK-001"
                    )
                except sqlite3.IntegrityError:
                    check(
                        True,
                        "Audit insertion failure is correctly raised."
                    )
                else:
                    raise AssertionError(
                        "Deactivation succeeded despite audit failure."
                    )

                rollback_record = connection.execute("""
                    SELECT status
                    FROM outreach_suppressions
                    WHERE id = ?
                """, (rollback_id,)).fetchone()

                check(
                    rollback_record["status"] == "active",
                    "Failed audit insertion rolls back suppression deactivation."
                )

                rollback_audit_count = connection.execute("""
                    SELECT COUNT(*)
                    FROM suppression_audit_events
                    WHERE suppression_id = ?
                """, (rollback_id,)).fetchone()[0]

                check(
                    rollback_audit_count == 0,
                    "Failed deactivation leaves no audit event."
                )

                connection.execute("""
                    DROP TRIGGER fail_suppression_audit_insert
                """)
                connection.commit()

                # Test 8: Audit history cannot be modified.
                try:
                    connection.execute("""
                        UPDATE suppression_audit_events
                        SET reason = 'Tampered reason'
                        WHERE suppression_id = ?
                    """, (suppression_id,))
                    connection.commit()

                except sqlite3.IntegrityError:
                    connection.rollback()
                    check(
                        True,
                        "Audit history cannot be updated."
                    )
                else:
                    raise AssertionError(
                        "Audit history update was unexpectedly allowed."
                    )

                # Test 9: Audit history cannot be deleted.
                try:
                    connection.execute("""
                        DELETE FROM suppression_audit_events
                        WHERE suppression_id = ?
                    """, (suppression_id,))
                    connection.commit()

                except sqlite3.IntegrityError:
                    connection.rollback()
                    check(
                        True,
                        "Audit history cannot be deleted."
                    )
                else:
                    raise AssertionError(
                        "Audit history deletion was unexpectedly allowed."
                    )

                # Test 10: Original suppression record still exists.
                record = connection.execute("""
                    SELECT id, status
                    FROM outreach_suppressions
                    WHERE id = ?
                """, (suppression_id,)).fetchone()

                check(
                    record is not None and record["status"] == "inactive",
                    "Original suppression record remains preserved."
                )

                audit_count = connection.execute("""
                    SELECT COUNT(*)
                    FROM suppression_audit_events
                    WHERE suppression_id = ?
                """, (suppression_id,)).fetchone()[0]

                check(
                    audit_count == 1,
                    "Exactly one deactivation audit event is preserved."
                )

            finally:
                connection.close()

            print("\nALL SUPPRESSION TESTS PASSED.")

    finally:
        # Restore the original Harvey database path.
        database.DATABASE_PATH = original_database_path


if __name__ == "__main__":
    run_tests()
