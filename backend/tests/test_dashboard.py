"""Isolated coverage for the read-only Harvey operations dashboard."""

import sys
import tempfile
import unittest
from pathlib import Path


BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

from app.db import database
from app.db.schema import initialize_database
from app.services.auth_service import create_initial_admin
from app.services.dashboard_service import get_dashboard_summary
from app.services.onboarding_service import create_onboarding, create_onboarding_task, update_task_status
from app.services.outreach_service import create_outreach_draft, submit_outreach_draft
from app.services.prospect_service import create_company, create_prospect


class DashboardSummaryTests(unittest.TestCase):
    """Ensure the command centre reflects actual stored work, not mock data."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(
            prefix="harvey_dashboard_test_",
            dir=BACKEND_DIR,
        )
        self.original_database_path = database.DATABASE_PATH
        database.DATABASE_PATH = Path(self.temp_dir.name) / "harvey_test.db"
        initialize_database()
        self.admin = create_initial_admin(
            "admin@example.test", "correct horse battery staple"
        )

    def tearDown(self):
        database.DATABASE_PATH = self.original_database_path
        self.temp_dir.cleanup()

    def test_summary_reports_pipeline_outreach_and_delivery_work(self):
        company_id = create_company("Dashboard Test Company", industry="Software")
        prospect_id = create_prospect(
            company_id=company_id,
            full_name="Ayesha Dashboard",
            email="ayesha@example.test",
            contact_verification="verified",
        )
        draft = create_outreach_draft(
            prospect_id,
            "A relevant workflow observation",
            "Hello Ayesha, we noticed one opportunity worth discussing.",
            self.admin.id,
        )
        submit_outreach_draft(draft["id"], self.admin.id)
        onboarding = create_onboarding(
            company_id,
            "Dashboard delivery project",
            owner_user_id=self.admin.id,
        )
        task = create_onboarding_task(
            onboarding["id"], "Confirm project access", assignee_user_id=self.admin.id
        )
        update_task_status(task["id"], "blocked")

        summary = get_dashboard_summary()

        self.assertEqual(summary["metrics"]["companies"], 1)
        self.assertEqual(summary["metrics"]["prospects"], 1)
        self.assertEqual(summary["metrics"]["verified_contacts"], 1)
        self.assertEqual(summary["metrics"]["pending_approvals"], 1)
        self.assertEqual(summary["metrics"]["active_onboardings"], 1)
        self.assertEqual(summary["metrics"]["blocked_tasks"], 1)
        self.assertEqual(summary["recent_companies"][0]["name"], "Dashboard Test Company")
        self.assertIn(
            "Review outreach drafts",
            [action["title"] for action in summary["actions"]],
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
