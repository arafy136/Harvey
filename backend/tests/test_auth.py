"""Isolated tests for Harvey's local authentication foundation."""

import sqlite3
import sys
import tempfile
import unittest

from app.db.agent_schema import AGENT_TABLES
from app.db.desktop_schema import DESKTOP_TABLES
from app.db.lead_hunter_schema import LEAD_HUNTER_TABLES
from app.db.operator_schema import OPERATOR_TABLES
from pathlib import Path

from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

from app.core.access import Permission, Role, role_has_permission
from app.core.authentication import get_current_principal
from app.core.permissions import require_permission
from app.core.security import hash_password, verify_password
from app.db import database
from app.db.schema import initialize_database
from app.main import app
from app.api.auth import create_operator
from app.schemas.auth import CreateOperatorRequest
from app.services.auth_service import (
    AuthenticationError,
    authenticate_user,
    create_initial_admin,
    create_user,
    disable_user,
    get_session_principal,
    revoke_session,
)


class AuthenticationTests(unittest.TestCase):
    """Exercise auth against a temporary database, never Harvey's live data."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(
            prefix="harvey_auth_test_",
            dir=BACKEND_DIR,
        )
        self.original_database_path = database.DATABASE_PATH
        database.DATABASE_PATH = Path(self.temp_dir.name) / "harvey_test.db"
        initialize_database()

    def tearDown(self):
        database.DATABASE_PATH = self.original_database_path
        self.temp_dir.cleanup()

    def _table_names(self) -> set[str]:
        connection = database.get_connection()
        try:
            return {
                row["name"]
                for row in connection.execute("""
                    SELECT name
                    FROM sqlite_master
                    WHERE type = 'table'
                      AND name NOT LIKE 'sqlite_%'
                """).fetchall()
            }
        finally:
            connection.close()

    def test_schema_preserves_business_tables_and_adds_internal_modules(self):
        expected_business_tables = {
            "companies",
            "prospects",
            "lead_score_history",
            "company_research",
            "decision_records",
            "outreach_suppressions",
            "suppression_audit_events",
        }
        self.assertEqual(
            self._table_names(),
            expected_business_tables | {
                "users",
                "user_sessions",
                "client_onboardings",
                "onboarding_tasks",
                "outreach_drafts",
                "outreach_approval_events",
                "integration_connections",
                "outbound_email_deliveries",
                "voice_ai_configuration",
                "voice_local_configuration",
                "prospecting_searches",
                "prospecting_candidates",
                "prospecting_autopilot_settings",
                "prospecting_autopilot_runs",
                "prospecting_candidate_decisions",
                "business_operating_context",
                "autonomous_missions",
                "mission_workers",
                "mission_receipts",
                "lead_source_connections",
                "lead_signals",
                "lead_signal_research",
                "lead_contact_candidates",
                "os_actions",
                "os_action_events",
                "os_action_grants",
                "os_action_grant_events",
                "freelancer_lead_imports",
                "voice_provider_selection",
            } | set(AGENT_TABLES) | set(DESKTOP_TABLES) | set(OPERATOR_TABLES) | set(LEAD_HUNTER_TABLES) | {"harvey_focus", "harvey_voice", "lead_autopilot", "lead_autopilot_seen",
               "followup_settings", "followup_mailboxes", "followup_leads", "followup_activity", "user_prefs", "followup_queue",
             "first_emails", "inbox_messages", "inbox_state", "decision_makers",
             "scored_leads", "scoring_state", "found_leads", "lead_finder_state", "lead_finder_searches", "lead_finder_places", "price_rules", "proposals", "invoices", "payments", "card_links", "calendar_state", "calendar_events", "reply_drafts", "reply_state", "goals", "goal_steps", "phone_settings", "phone_asks", "phone_calls", "phone_heard", "lead_checks", "email_estimate", "auto_send", "auto_send_days"},
        )

    def test_password_hashes_are_salted_and_verifiable(self):
        first_hash = hash_password("correct horse battery staple")
        second_hash = hash_password("correct horse battery staple")

        self.assertNotEqual(first_hash, second_hash)
        self.assertTrue(verify_password("correct horse battery staple", first_hash))
        self.assertFalse(verify_password("wrong password", first_hash))

    def test_only_one_initial_admin_can_be_created(self):
        administrator = create_initial_admin(
            "admin@example.test", "correct horse battery staple"
        )

        self.assertEqual(administrator.role, Role.ADMIN)
        with self.assertRaisesRegex(ValueError, "already exists"):
            create_initial_admin(
                "other@example.test", "correct horse battery staple"
            )

    def test_session_token_is_not_stored_and_logout_revokes_it(self):
        create_initial_admin("admin@example.test", "correct horse battery staple")
        session = authenticate_user(
            "ADMIN@example.test", "correct horse battery staple"
        )

        principal = get_session_principal(session.token)
        self.assertEqual(principal.user.email, "admin@example.test")

        connection = database.get_connection()
        try:
            stored_token_hash = connection.execute("""
                SELECT token_hash
                FROM user_sessions
                WHERE id = ?
            """, (principal.session_id,)).fetchone()["token_hash"]
        finally:
            connection.close()

        self.assertNotEqual(stored_token_hash, session.token)
        self.assertTrue(revoke_session(principal.session_id))
        with self.assertRaises(AuthenticationError):
            get_session_principal(session.token)

    def test_disabling_user_invalidates_all_sessions(self):
        create_initial_admin("admin@example.test", "correct horse battery staple")
        operator = create_user(
            "operator@example.test", "correct horse battery staple"
        )
        session = authenticate_user(
            "operator@example.test", "correct horse battery staple"
        )

        disabled_user = disable_user(operator.id)
        self.assertEqual(disabled_user.account_status, "disabled")
        with self.assertRaises(AuthenticationError):
            get_session_principal(session.token)
        with self.assertRaises(AuthenticationError):
            authenticate_user("operator@example.test", "correct horse battery staple")

    def test_roles_use_one_central_permission_map(self):
        self.assertTrue(role_has_permission(Role.ADMIN, Permission.MANAGE_USERS))
        self.assertTrue(
            role_has_permission(Role.OPERATOR, Permission.OPERATE_BUSINESS_DATA)
        )
        self.assertFalse(
            role_has_permission(Role.OPERATOR, Permission.MANAGE_USERS)
        )
        self.assertFalse(
            role_has_permission(Role.OPERATOR, Permission.MANAGE_SUPPRESSIONS)
        )
        self.assertFalse(
            role_has_permission(Role.OPERATOR, Permission.APPROVE_OUTREACH)
        )
        self.assertFalse(
            role_has_permission(Role.OPERATOR, Permission.MANAGE_INTEGRATIONS)
        )

    def test_api_route_helpers_use_central_authorization(self):
        create_initial_admin("admin@example.test", "correct horse battery staple")
        admin_session = authenticate_user(
            "admin@example.test", "correct horse battery staple"
        )
        admin_principal = get_current_principal(
            HTTPAuthorizationCredentials(
                scheme="Bearer",
                credentials=admin_session.token,
            )
        )

        operator_response = create_operator(
            CreateOperatorRequest(
                email="operator@example.test",
                password="different correct horse battery staple",
            ),
            admin_principal,
        )
        self.assertEqual(operator_response.role, Role.OPERATOR)

        operator_session = authenticate_user(
            "operator@example.test", "different correct horse battery staple"
        )
        operator_principal = get_current_principal(
            HTTPAuthorizationCredentials(
                scheme="Bearer",
                credentials=operator_session.token,
            )
        )

        with self.assertRaises(HTTPException) as error:
            require_permission(Permission.MANAGE_USERS)(operator_principal)
        self.assertEqual(error.exception.status_code, 403)

        self.assertEqual(app.title, "Harvey")

    def test_schema_rejects_invalid_role(self):
        connection = database.get_connection()
        try:
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute("""
                    INSERT INTO users (email, password_hash, role)
                    VALUES ('invalid@example.test', 'not-a-real-hash', 'owner')
                """)
                connection.commit()
        finally:
            connection.rollback()
            connection.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
