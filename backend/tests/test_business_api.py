"""Isolated coverage for the authenticated business-workflow API."""

import sys
import tempfile
import unittest
from pathlib import Path

from fastapi import HTTPException


BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

from app.api.business import (
    create_company_prospect,
    create_company_record,
    create_research,
    create_suppression,
    deactivate_suppression,
    list_company_records,
    score_prospect,
)
from app.core.access import Permission
from app.core.permissions import require_permission
from app.db import database
from app.db.schema import initialize_database
from app.schemas.business import (
    CompanyCreateRequest,
    LeadScoreRequest,
    ProspectCreateRequest,
    ResearchCreateRequest,
    SuppressionCreateRequest,
    SuppressionDeactivateRequest,
)
from app.services.auth_service import (
    authenticate_user,
    create_initial_admin,
    create_user,
    get_session_principal,
)


class BusinessApiTests(unittest.TestCase):
    """Exercise direct route helpers against a disposable SQLite database."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(
            prefix="harvey_business_api_test_",
            dir=BACKEND_DIR,
        )
        self.original_database_path = database.DATABASE_PATH
        database.DATABASE_PATH = Path(self.temp_dir.name) / "harvey_test.db"
        initialize_database()
        create_initial_admin("admin@example.test", "correct horse battery staple")
        create_user(
            "operator@example.test",
            "different correct horse battery staple",
        )
        self.admin = get_session_principal(authenticate_user(
            "admin@example.test", "correct horse battery staple"
        ).token)
        self.operator = get_session_principal(authenticate_user(
            "operator@example.test", "different correct horse battery staple"
        ).token)

    def tearDown(self):
        database.DATABASE_PATH = self.original_database_path
        self.temp_dir.cleanup()

    def test_operator_can_run_the_normal_business_workflow(self):
        require_permission(Permission.OPERATE_BUSINESS_DATA)(self.operator)
        company = create_company_record(
            CompanyCreateRequest(
                name="Example Company",
                industry="Software",
                country="Pakistan",
            ),
            self.operator,
        )
        prospect = create_company_prospect(
            company["id"],
            ProspectCreateRequest(
                full_name="Ayesha Example",
                email="ayesha@example.test",
                is_decision_maker=True,
            ),
            self.operator,
        )
        research = create_research(
            company["id"],
            ResearchCreateRequest(
                research_type="website",
                finding="The website has a manual workflow.",
                evidence="A review identified repeated manual hand-offs.",
                related_service="SaaS Development",
                confidence_level="medium",
                verification_status="estimated",
            ),
            self.operator,
        )
        score = score_prospect(
            prospect["id"],
            LeadScoreRequest(
                criteria={
                    "service_relevance": {
                        "assessment_status": "confirmed",
                        "score": 20,
                        "reason": "Manual workflow is a relevant software need.",
                        "evidence": "Research finding records manual hand-offs.",
                        "confidence": "medium",
                    },
                },
                evidence="Saved company research supports the assessment.",
            ),
            self.operator,
        )

        self.assertEqual(company["name"], "Example Company")
        self.assertEqual(prospect["company_id"], company["id"])
        self.assertEqual(research["company_id"], company["id"])
        self.assertEqual(score["prospect_id"], prospect["id"])
        self.assertEqual(score["qualification_status"], "needs_research")
        self.assertEqual(
            list_company_records(None, 50, self.operator)[0]["prospect_count"],
            1,
        )

    def test_only_admin_can_change_permanent_suppressions(self):
        with self.assertRaises(HTTPException) as error:
            require_permission(Permission.MANAGE_SUPPRESSIONS)(self.operator)
        self.assertEqual(error.exception.status_code, 403)

        suppression = create_suppression(
            SuppressionCreateRequest(
                identifier_type="email",
                identifier_value="blocked@example.test",
                suppression_scope="contact",
                reason="opt_out",
                source="test",
            ),
            self.admin,
        )
        result = deactivate_suppression(
            suppression["record"]["id"],
            SuppressionDeactivateRequest(
                removal_reason="Contact requested reinstatement.",
                authorization_reference="TEST-AUTH-API-001",
            ),
            self.admin,
        )

        self.assertEqual(result["audit_event"]["actor"], "admin@example.test")
        self.assertEqual(result["record"]["status"], "inactive")


if __name__ == "__main__":
    unittest.main(verbosity=2)
