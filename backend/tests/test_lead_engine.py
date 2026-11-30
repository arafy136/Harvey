"""Tests for warm-intent and cold-opportunity lead intelligence."""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

from app.db import database
from app.db.schema import initialize_database
from app.services.auth_service import create_initial_admin
from app.services.lead_engine_service import (
    LeadEngineError,
    add_lead_contact_candidate,
    audit_signal_website,
    configure_lead_source,
    create_lead_signal,
    list_lead_sources,
)


WEAK_WEBSITE = """
<html><head><title>Siberian Hot and Grills</title></head>
<body><h1>Great food</h1><p>Welcome to our restaurant.</p></body></html>
"""


class LeadEngineTests(unittest.TestCase):
    """The lead engine must preserve evidence and avoid pretending source access."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(
            prefix="harvey_lead_engine_test_", dir=BACKEND_DIR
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

    def test_manual_warm_signal_extracts_service_intent_and_budget_evidence(self):
        signal = create_lead_signal(
            lane="warm",
            source_key="manual_intent",
            title="Restaurant needs a logo and brand identity",
            brief="Siberian Hot and Grills needs a new logo for its restaurant brand.",
            source_url="https://example.com/public-listing",
            business_name="Siberian Hot and Grills",
            budget_text="$500 to $1,000",
            created_by_user_id=self.admin.id,
        )

        self.assertEqual(signal["lane"], "warm")
        self.assertIn("branding and logo design", signal["detected_services"])
        self.assertGreaterEqual(signal["intent_score"], 60)
        self.assertEqual(signal["research"][0]["research_type"], "signal_triage")

    def test_protected_platform_requires_approved_connection(self):
        with self.assertRaisesRegex(LeadEngineError, "not connected"):
            create_lead_signal(
                lane="warm",
                source_key="upwork",
                title="Needs a logo",
                brief="Public job details copied for review.",
                created_by_user_id=self.admin.id,
            )
        source_status = {source["source_key"]: source["status"] for source in list_lead_sources()}
        self.assertEqual(source_status["upwork"], "needs_access")

    @patch("app.services.lead_engine_service._fetch_public_html", return_value=WEAK_WEBSITE)
    def test_cold_website_audit_records_observable_digital_gaps(self, _fetch_public_html):
        signal = create_lead_signal(
            lane="cold",
            source_key="public_website",
            title="Siberian Hot and Grills website opportunity",
            business_name="Siberian Hot and Grills",
            target_website="https://siberian-hot-grills.example",
            created_by_user_id=self.admin.id,
        )

        audited = audit_signal_website(signal["id"])
        audit = next(
            research["evidence"] for research in audited["research"]
            if research["research_type"] == "website_audit"
        )
        self.assertEqual(audited["status"], "researched")
        self.assertFalse(audit["checks"]["mobile_viewport"])
        self.assertIn("No mobile viewport tag was detected.", audit["issues"])

    def test_contact_queue_accepts_only_observed_public_business_contact_details(self):
        signal = create_lead_signal(
            lane="warm",
            source_key="manual_intent",
            title="Website redesign request",
            brief="A business has asked publicly for a website refresh.",
            created_by_user_id=self.admin.id,
        )
        contact = add_lead_contact_candidate(
            signal["id"],
            full_name="Sam Owner",
            job_title="Founder",
            email="hello@siberian-hot-grills.example",
            source_url="https://siberian-hot-grills.example/contact",
            visibility="public_business",
        )

        self.assertEqual(contact["verification_status"], "unverified")
        self.assertEqual(contact["visibility"], "public_business")

    @patch("app.services.lead_engine_service.keyring.set_password")
    @patch("app.services.lead_engine_service.keyring.get_password", return_value="vault-secret")
    def test_provider_setup_keeps_secret_out_of_sqlite(self, _get_password, set_password):
        setup = configure_lead_source(
            source_key="upwork",
            client_id="upwork-client-id",
            client_secret="provider-issued-secret",
            redirect_uri="http://127.0.0.1:8000/callback",
        )

        self.assertTrue(setup["configuration"]["client_id_configured"])
        self.assertTrue(setup["credential_saved"])
        self.assertEqual(setup["connection_stage"], "awaiting_provider_authorization")
        set_password.assert_called_once()
        connection = database.get_connection()
        try:
            stored = connection.execute(
                "SELECT configuration_json FROM lead_source_connections WHERE source_key = 'upwork'"
            ).fetchone()["configuration_json"]
        finally:
            connection.close()
        self.assertIn("upwork-client-id", stored)
        self.assertNotIn("provider-issued-secret", stored)


if __name__ == "__main__":
    unittest.main(verbosity=2)
