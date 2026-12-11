import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from app.db import database
from app.db.database import get_connection
from app.db.schema import initialize_database
from app.services import agent_runtime, agent_service, freelancer_search
from app.services import lead_autopilot as auto
from app.services import lead_hunter_service as hunter


def project(pid, title, budget=500, currency="USD", hours_ago=2, description="We need a Shopify store redesign. " * 20):
    return {"id": pid, "title": title, "description": description, "url": f"https://www.freelancer.com/projects/x/{pid}",
            "budget_minimum": budget / 2, "budget_maximum": budget, "currency": currency,
            "posted_at": int(time.time() - hours_ago * 3600)}


class LeadAutopilotTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1])
        self.original = database.DATABASE_PATH
        database.DATABASE_PATH = Path(self.temp.name) / "test.db"
        initialize_database()
        connection = get_connection()
        with connection:
            connection.execute("INSERT INTO users (email, password_hash, role) VALUES ('o@x.test', 'x', 'admin')")
        connection.close()
        agent_service.ensure_builtin_team()
        self.addCleanup(mock.patch.stopall)
        mock.patch.object(hunter.WORKER, "wake").start()
        mock.patch.object(freelancer_search.keyring, "get_password", return_value="token").start()
        auto.update({"keywords": "shopify, branding", "min_budget_usd": 100, "max_age_hours": 24, "max_per_run": 2})

    def tearDown(self):
        database.DATABASE_PATH = self.original
        self.temp.cleanup()

    def test_only_fresh_paid_matching_jobs_reach_lead_hunter(self):
        jobs = [project(1, "Shopify store redesign", 900), project(2, "Shopify theme fixes", 50),
                project(3, "Shopify migration", 800, hours_ago=80), project(4, "Data entry for shopify", 600),
                project(5, "Branding and Shopify website", 1500), project(6, "Shopify SEO help", 300)]
        mock.patch.object(freelancer_search, "_request", return_value=jobs).start()
        result = auto.hunt_freelancer_jobs({})
        sent = {s["url"].rsplit("/", 1)[1] for s in result["sent"]}
        self.assertEqual(sent, {"1", "5"})                       # best two of the good ones
        hunts = hunter.list_hunts()
        self.assertEqual(len(hunts), 2)
        decisions = {r["project_id"]: r["decision"] for r in auto.recent()}
        self.assertIn("budget", decisions[2])
        self.assertIn("older", decisions[3])
        self.assertIn("low-value", decisions[4])
        self.assertIn("weaker", decisions[6])
        again = auto.hunt_freelancer_jobs({})                    # nothing is sent twice
        self.assertEqual(again["sent"], [])
        self.assertEqual(len(hunter.list_hunts()), 2)

    def test_no_token_means_a_clear_error(self):
        freelancer_search.keyring.get_password.return_value = None
        with self.assertRaises(auto.AutopilotError):
            auto.hunt_freelancer_jobs({})

    def test_settings_are_validated(self):
        with self.assertRaises(auto.AutopilotError):
            auto.update({"every_hours": 0})
        with self.assertRaises(auto.AutopilotError):
            auto.update({"keywords": " , "})
        self.assertEqual(auto.update({"keywords": "a b, logo design,  wordpress"})["keywords"], "a b, logo design, wordpress")

    def test_scheduler_gives_scout_the_task_and_scout_runs_it(self):
        scout = next((a for a in agent_service.list_agents() if a["role_key"] == "researcher"), None)
        if not scout:
            self.skipTest("starter team not created in this database")
        self.assertIsNone(auto.schedule())                       # off by default
        auto.update({"enabled": True})
        task_id = auto.schedule()
        self.assertTrue(task_id)
        self.assertEqual(auto.schedule(), None)                  # not due again yet
        self.assertEqual(auto.schedule(force=True), task_id)     # an open task is reused
        mock.patch.object(freelancer_search, "_request", return_value=[project(9, "Shopify store build", 700)]).start()
        agent_runtime.run_heartbeat(scout["id"], "assignment")
        task = agent_service.get_task(task_id)
        self.assertEqual(task["status"], "done")
        self.assertEqual(len(hunter.list_hunts()), 1)


if __name__ == "__main__":
    unittest.main()
