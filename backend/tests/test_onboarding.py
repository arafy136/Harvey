"""Isolated tests for Harvey's client-onboarding delivery workflow."""

import sys
import tempfile
import unittest
from pathlib import Path


BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

from app.api.onboarding import (
    create_client_onboarding,
    create_client_onboarding_task,
    get_client_onboarding,
    list_client_onboardings,
    set_client_onboarding_task_status,
)
from app.db import database
from app.db.schema import initialize_database
from app.schemas.onboarding import (
    OnboardingCreateRequest,
    OnboardingTaskCreateRequest,
    OnboardingTaskStatusRequest,
)
from app.services.auth_service import (
    authenticate_user,
    create_initial_admin,
    get_session_principal,
)
from app.services.prospect_service import create_company


class OnboardingTests(unittest.TestCase):
    """Exercise client onboarding without writing to Harvey's live database."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(
            prefix="harvey_onboarding_test_",
            dir=BACKEND_DIR,
        )
        self.original_database_path = database.DATABASE_PATH
        database.DATABASE_PATH = Path(self.temp_dir.name) / "harvey_test.db"
        initialize_database()
        create_initial_admin("admin@example.test", "correct horse battery staple")
        self.principal = get_session_principal(authenticate_user(
            "admin@example.test", "correct horse battery staple"
        ).token)

    def tearDown(self):
        database.DATABASE_PATH = self.original_database_path
        self.temp_dir.cleanup()

    def test_client_onboarding_tracks_project_and_delivery_tasks(self):
        company_id = create_company(
            name="Onboarding Test Company",
            industry="Software",
        )
        onboarding = create_client_onboarding(
            OnboardingCreateRequest(
                company_id=company_id,
                project_name="Website Modernisation",
                service_scope="Website UX and performance improvements.",
                priority="high",
            ),
            self.principal,
        )
        task = create_client_onboarding_task(
            onboarding["id"],
            OnboardingTaskCreateRequest(
                title="Collect website access",
                description="Request the current CMS and analytics access.",
                due_date="2026-12-01",
            ),
            self.principal,
        )
        completed_task = set_client_onboarding_task_status(
            task["id"],
            OnboardingTaskStatusRequest(status="completed"),
            self.principal,
        )
        detail = get_client_onboarding(onboarding["id"], self.principal)
        projects = list_client_onboardings(None, self.principal)

        self.assertEqual(onboarding["company_name"], "Onboarding Test Company")
        self.assertEqual(onboarding["owner_email"], "admin@example.test")
        self.assertEqual(completed_task["status"], "completed")
        self.assertEqual(detail["tasks"][0]["title"], "Collect website access")
        self.assertEqual(detail["tasks"][0]["status"], "completed")
        self.assertEqual(projects[0]["completed_task_count"], 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
