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

    def test_mission_creates_a_visible_workforce_and_honest_source_blocker(self):
        mission = create_mission(
            outcome="Find US real-estate companies that need a better website.",
            success_definition="A reviewed, evidence-backed priority queue.",
            created_by_user_id=self.admin.id,
        )

        self.assertEqual(mission["status"], "blocked")
        self.assertEqual(len(mission["workers"]), 7)
        self.assertEqual(mission["workers"][0]["worker_key"], "mission_planner")
        researcher = next(
            worker for worker in mission["workers"]
            if worker["worker_key"] == "market_researcher"
        )
        self.assertEqual(researcher["status"], "blocked")
        self.assertIn("validated business-data source", researcher["blocker"])
        self.assertTrue(any(receipt["event_type"] == "blocked" for receipt in mission["receipts"]))
        self.assertEqual(list_companies(), [])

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
