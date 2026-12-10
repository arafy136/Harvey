import tempfile
import unittest
from pathlib import Path

from app.db import database
from app.db.schema import initialize_database
from app.services.agent_service import create_goal, ensure_builtin_team
from app.services.command_center_service import get_command_center


class CommandCenterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1])
        self.original = database.DATABASE_PATH
        database.DATABASE_PATH = Path(self.temp.name) / "test.db"
        initialize_database()

    def tearDown(self):
        database.DATABASE_PATH = self.original
        self.temp.cleanup()

    def test_empty_system_reports_zeros_not_estimates(self):
        data = get_command_center()
        self.assertEqual(data["status"]["agents_total"], 0)
        self.assertIsNone(data["performance"]["success_rate"])
        self.assertIsNone(data["performance"]["idle_rate"])
        self.assertEqual(data["leads"]["total"], 0)
        self.assertEqual(len(data["performance"]["runs_by_hour"]), 24)

    def test_counts_follow_real_records(self):
        ensure_builtin_team()
        create_goal({"title": "Find 3 branding leads", "description": ""}, actor_id=None)
        data = get_command_center()
        self.assertEqual(data["status"]["agents_total"], 5)
        self.assertEqual(data["status"]["goals_active"], 1)
        self.assertEqual(data["performance"]["idle_rate"], 100)
        self.assertTrue(data["activity"])


if __name__ == "__main__":
    unittest.main()
