"""Tests for Harvey's outcome-driven Mission Control layer."""

import sys
import tempfile
import unittest
from pathlib import Path


BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

from app.db import database
from app.db.schema import initialize_database
from app.services.auth_service import create_initial_admin
from app.services.mission_service import (
    create_mission,
    get_mission_control,
    run_mission,
    update_operating_context,
)
from app.services.prospect_service import list_companies


class MissionControlTests(unittest.TestCase):
    """Ensure missions stay visible, evidence-led and truthful about blockers."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(
            prefix="harvey_mission_test_", dir=BACKEND_DIR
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

    def test_mission_creates_a_visible_workforce_without_a_false_blocker(self):
        mission = create_mission(
            outcome="Find US real-estate companies that need a better website.",
            success_definition="A reviewed, evidence-backed priority queue.",
            created_by_user_id=self.admin.id,
        )

        self.assertEqual(mission["status"], "planning")
        self.assertEqual(len(mission["workers"]), 7)
        self.assertEqual(mission["workers"][0]["worker_key"], "mission_planner")
        self.assertFalse(any(worker["blocker"] for worker in mission["workers"]))
        self.assertFalse(any(receipt["event_type"] == "blocked" for receipt in mission["receipts"]))
        self.assertEqual(list_companies(), [])

    def test_a_lead_mission_passes_its_own_keywords_and_count_to_scout(self):
        from unittest import mock
        from app.services import agent_service, lead_autopilot
        agent_service.ensure_builtin_team()
        mission = create_mission(outcome="find 4 branding leads on freelancer", created_by_user_id=self.admin.id)
        with mock.patch.object(lead_autopilot, "schedule", return_value=9) as schedule:
            run_mission(mission["id"], actor_id=self.admin.id)
        self.assertEqual(schedule.call_args.kwargs["keywords"], ["branding"])
        self.assertEqual(schedule.call_args.kwargs["count"], 4)

    def test_running_a_mission_hands_it_to_the_ai_team(self):
        from unittest import mock
        from app.services import agent_service, lead_autopilot
        agent_service.ensure_builtin_team()
        mission = create_mission(outcome="Find 5 Shopify clients who need a store redesign.",
                                 success_definition="Drafts ready to review.", created_by_user_id=self.admin.id)
        with mock.patch.object(lead_autopilot, "schedule", return_value=77) as schedule:
            mission = run_mission(mission["id"], actor_id=self.admin.id)
        schedule.assert_called_once()
        self.assertEqual(mission["status"], "active")
        self.assertFalse(any(w["blocker"] for w in mission["workers"]))
        receipt = mission["receipts"][0]
        self.assertEqual(receipt["event_type"], "handed_to_agents")
        self.assertIn("task #77", receipt["message"])
        goal = agent_service.list_goals()[0] if hasattr(agent_service, "list_goals") else None
        if goal:
            self.assertIn("Shopify clients", goal["title"])
            self.assertIn("Drafts ready", goal["description"])

    def test_a_non_lead_mission_does_not_start_a_search(self):
        from unittest import mock
        from app.services import agent_service, lead_autopilot
        agent_service.ensure_builtin_team()
        mission = create_mission(outcome="Review our pipeline and tell me which leads to focus on this week.",
                                 created_by_user_id=self.admin.id)
        with mock.patch.object(lead_autopilot, "schedule") as schedule:
            mission = run_mission(mission["id"], actor_id=self.admin.id)
        schedule.assert_not_called()
        self.assertEqual(mission["status"], "active")

    def test_context_is_saved_and_snapshotted_when_a_mission_starts(self):
        context = update_operating_context(
            business_name="The Nova Tek",
            services="Web design and AI automation",
            ideal_customer_profile="US service businesses with weak web conversion",
            brand_voice="Direct and useful",
            operating_constraints="Do not send outreach without approval.",
        )
        mission = create_mission(
            outcome="Build a qualified target list.", created_by_user_id=self.admin.id
        )
        control = get_mission_control()

        self.assertEqual(context["services"], "Web design and AI automation")
        self.assertEqual(mission["context_snapshot"]["services"], context["services"])
        self.assertEqual(control["mission"]["id"], mission["id"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
