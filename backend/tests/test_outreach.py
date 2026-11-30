"""Isolated coverage for Harvey's draft-only outreach approval workflow."""

import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

from fastapi import HTTPException


BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

from app.api.outreach import create_draft, review_draft, submit_draft
from app.core.access import Permission
from app.core.permissions import require_permission
from app.db import database
from app.db.schema import initialize_database
from app.schemas.outreach import OutreachDraftCreateRequest, OutreachReviewRequest
from app.services.auth_service import (
    authenticate_user,
    create_initial_admin,
    create_user,
    get_session_principal,
)
from app.services.outreach_service import get_outreach_draft, submit_outreach_draft
from app.services.prospect_service import (
    create_company,
    create_prospect,
    update_contact_verification,
)
from app.services.suppression_service import add_suppression


class OutreachApprovalTests(unittest.TestCase):
    """Exercise approvals without any email or third-party service."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(
            prefix="harvey_outreach_test_",
            dir=BACKEND_DIR,
        )
        self.original_database_path = database.DATABASE_PATH
        database.DATABASE_PATH = Path(self.temp_dir.name) / "harvey_test.db"
        initialize_database()
        create_initial_admin("admin@example.test", "correct horse battery staple")
        create_user("operator@example.test", "different correct horse battery staple")
        self.admin = get_session_principal(authenticate_user(
            "admin@example.test", "correct horse battery staple"
        ).token)
        self.operator = get_session_principal(authenticate_user(
            "operator@example.test", "different correct horse battery staple"
        ).token)
        self.company_id = create_company("Outreach Test Company")

    def tearDown(self):
        database.DATABASE_PATH = self.original_database_path
        self.temp_dir.cleanup()

    def _create_draft_for(self, contact_verification="verified"):
        prospect_id = create_prospect(
            company_id=self.company_id,
            full_name="Ayesha Example",
            email="ayesha@example.test",
            contact_verification=contact_verification,
        )
        draft = create_draft(
            OutreachDraftCreateRequest(
                prospect_id=prospect_id,
                subject="A quick question about your workflow",
                body="Hello Ayesha, could we share one relevant observation?",
            ),
            self.operator,
        )
        return prospect_id, draft

    def test_verified_draft_requires_admin_approval_and_keeps_history(self):
        _, draft = self._create_draft_for()
        submitted = submit_draft(draft["id"], self.operator)

        self.assertEqual(draft["status"], "draft")
        self.assertEqual(submitted["status"], "pending_approval")

        with self.assertRaises(HTTPException) as error:
            require_permission(Permission.APPROVE_OUTREACH)(self.operator)
        self.assertEqual(error.exception.status_code, 403)

        approved = review_draft(
            draft["id"],
            OutreachReviewRequest(
                decision="approved",
                note="Recipient and message are appropriate for review.",
            ),
            self.admin,
        )
        detail = get_outreach_draft(draft["id"])

        self.assertEqual(approved["status"], "approved")
        self.assertEqual(approved["reviewed_by_email"], "admin@example.test")
        self.assertEqual(
            [event["action"] for event in detail["events"]],
            ["draft_created", "submitted", "approved"],
        )

        connection = database.get_connection()
        try:
            with self.assertRaises(sqlite3.DatabaseError):
                connection.execute("""
                    UPDATE outreach_approval_events
                    SET note = 'changed'
                    WHERE outreach_draft_id = ?
                """, (draft["id"],))
        finally:
            connection.rollback()
            connection.close()

    def test_unverified_or_suppressed_contact_cannot_be_submitted(self):
        prospect_id, draft = self._create_draft_for("unverified")
        with self.assertRaisesRegex(ValueError, "marked verified"):
            submit_outreach_draft(draft["id"], self.operator.user.id)

        update_contact_verification(prospect_id, "verified")
        add_suppression(
            identifier_type="email",
            identifier_value="ayesha@example.test",
            suppression_scope="contact",
            reason="opt_out",
            source="test",
        )
        with self.assertRaisesRegex(ValueError, "active suppression"):
            submit_outreach_draft(draft["id"], self.operator.user.id)


if __name__ == "__main__":
    unittest.main(verbosity=2)
