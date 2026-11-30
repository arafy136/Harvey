"""Isolated tests for cPanel mail configuration and approved delivery."""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch


BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

from app.db import database
from app.db.schema import initialize_database
from app.services.auth_service import create_initial_admin
from app.services.integration_service import (
    configure_cpanel_mail,
    deliver_approved_draft,
    get_integration_statuses,
    mark_assistant_calendar_connected,
)
from app.services.outreach_service import (
    create_outreach_draft,
    review_outreach_draft,
    submit_outreach_draft,
)
from app.services.prospect_service import create_company, create_prospect


class IntegrationTests(unittest.TestCase):
    """Exercise secret-safe mail behavior without reaching external servers."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(
            prefix="harvey_integrations_test_",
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

    @patch("app.services.integration_service.keyring.get_password", return_value="mailbox-password")
    @patch("app.services.integration_service.keyring.set_password")
    @patch("app.services.integration_service._test_cpanel_connection")
    def test_mail_configuration_stores_no_password_in_sqlite(
        self,
        connection_test,
        set_password,
        _get_password,
    ):
        configured = configure_cpanel_mail(
            account_email="ar@thenovatek.test",
            imap_host="mail.thenovatek.test",
            imap_port=993,
            smtp_host="mail.thenovatek.test",
            smtp_port=465,
            password="mailbox-password",
        )

        connection_test.assert_called_once()
        set_password.assert_called_once_with(
            "Harvey cPanel Mail", "ar@thenovatek.test", "mailbox-password"
        )
        self.assertEqual(configured["status"], "connected")
        self.assertTrue(configured["secret_configured"])

        connection = database.get_connection()
        try:
            stored = connection.execute("""
                SELECT configuration_json
                FROM integration_connections
                WHERE provider = 'cpanel_mail'
            """).fetchone()["configuration_json"]
        finally:
            connection.close()
        self.assertNotIn("mailbox-password", stored)

    @patch("app.services.integration_service.keyring.get_password", return_value="mailbox-password")
    @patch("app.services.integration_service.keyring.set_password")
    @patch("app.services.integration_service._test_cpanel_connection")
    @patch("app.services.integration_service._open_smtp_connection")
    def test_only_approved_verified_draft_is_delivered(
        self,
        open_smtp,
        _connection_test,
        _set_password,
        _get_password,
    ):
        configure_cpanel_mail(
            account_email="ar@thenovatek.test",
            imap_host="mail.thenovatek.test",
            imap_port=993,
            smtp_host="mail.thenovatek.test",
            smtp_port=465,
            password="mailbox-password",
        )
        company_id = create_company("Integration Test Company")
        prospect_id = create_prospect(
            company_id=company_id,
            full_name="Ayesha Integration",
            email="ayesha@example.test",
            contact_verification="verified",
        )
        draft = create_outreach_draft(
            prospect_id,
            "A relevant conversation",
            "Hello Ayesha, could we share an observation?",
            self.admin.id,
        )
        submit_outreach_draft(draft["id"], self.admin.id)
        review_outreach_draft(
            draft["id"], "approved", self.admin.id, "Approved for delivery."
        )

        smtp_client = MagicMock()
        smtp_client.send_message.return_value = {}
        open_smtp.return_value.__enter__.return_value = smtp_client
        delivery = deliver_approved_draft(draft["id"], self.admin.id)

        self.assertEqual(delivery["status"], "sent")
        self.assertEqual(delivery["recipient_email"], "ayesha@example.test")
        smtp_client.login.assert_called_once_with(
            "ar@thenovatek.test", "mailbox-password"
        )
        smtp_client.send_message.assert_called_once()

    def test_assistant_calendar_link_has_no_secret_data(self):
        calendar = mark_assistant_calendar_connected("arafy136@gmail.com")
        statuses = get_integration_statuses()

        self.assertEqual(calendar["status"], "assistant_connected")
        self.assertEqual(calendar["account_email"], "arafy136@gmail.com")
        self.assertFalse(calendar["secret_configured"])
        self.assertEqual(statuses["google_calendar"]["status"], "assistant_connected")


if __name__ == "__main__":
    unittest.main(verbosity=2)
