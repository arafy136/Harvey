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


def project(pid, title, budget=500, currency="USD", hours_ago=2, description="We need a Shopify store redesign. " * 20,
            country="us", bids=12, skills=("Shopify", "Website Design")):
    return {"id": pid, "title": title, "description": description, "url": f"https://www.freelancer.com/projects/x/{pid}",
            "budget_minimum": budget / 2, "budget_maximum": budget, "currency": currency,
            "posted_at": int(time.time() - hours_ago * 3600), "client_country": country,
            "client_country_name": {"us": "United States", "ph": "Philippines"}.get(country, country), "client_city": None,
            "bid_count": bids, "skills": list(skills)}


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

    def test_a_mission_task_uses_its_own_keywords_and_count(self):
        scout = next(a for a in agent_service.list_agents() if a["role_key"] == "researcher")
        task_id = auto.schedule(force=True, keywords=["logo design"], count=1)
        task = agent_service.get_task(task_id)
        self.assertEqual(task["tool_input"], {"keywords": ["logo design"], "max": 1})
        search = mock.patch.object(freelancer_search, "_request", return_value=[
            project(21, "Logo design for a bakery", 400), project(22, "Logo design for a gym", 300)]).start()
        agent_runtime.run_heartbeat(scout["id"], "assignment")
        self.assertEqual([c.args[1] for c in search.call_args_list], ["logo design"])
        self.assertEqual(len(hunter.list_hunts()), 1)

    def test_scout_with_a_local_brain_finds_jobs_without_asking_the_ai(self):
        scout = next(a for a in agent_service.list_agents() if a["role_key"] == "researcher")
        agent_service.update_agent(scout["id"], {"brain": "local"}, actor_id=None)
        task = agent_service.create_task({"title": "Find 1 recent branding lead", "assignee_agent_id": scout["id"]}, None)
        search = mock.patch.object(freelancer_search, "_request", return_value=[project(31, "Branding for a cafe", 600)]).start()
        with mock.patch("app.services.agent_llm.decide") as decide:
            agent_runtime.run_heartbeat(scout["id"], "assignment")
        decide.assert_not_called()
        self.assertEqual([c.args[1] for c in search.call_args_list], ["branding"])
        self.assertEqual(agent_service.get_task(task["id"])["status"], "done")
        self.assertEqual(len(hunter.list_hunts()), 1)

    def test_markets_competition_and_reasons(self):
        jobs = [project(41, "Shopify store build", 900, country="ph"), project(42, "Shopify store build", 900, bids=500),
                project(43, "Shopify store build", 900, country=None), project(44, "Shopify store build", 900, bids=8)]
        mock.patch.object(freelancer_search, "_request", return_value=jobs).start()
        result = auto.hunt_freelancer_jobs({})
        self.assertEqual([s["url"].rsplit("/", 1)[1] for s in result["sent"]], ["44"])
        seen = {r["project_id"]: r for r in auto.recent()}
        self.assertIn("Philippines", seen[41]["decision"])
        self.assertIn("too crowded", seen[42]["decision"])
        self.assertIn("unknown country", seen[43]["decision"])
        self.assertIn("competition 15/15", seen[44]["reasons"])
        self.assertEqual(seen[44]["country"], "us")
        auto.update({"target_countries": ""})                      # empty list: every country is fine
        self.assertEqual(auto.countries(), set())

    def test_outcomes_teach_the_score(self):
        connection = get_connection()
        with connection:
            for n, outcome in enumerate(("won", "replied", "won", "lost")):
                hid = connection.execute("INSERT INTO lead_hunts (job_text, status, outcome) VALUES ('x', 'ready', ?)", (outcome,)).lastrowid
                connection.execute("""INSERT INTO lead_autopilot_seen (project_id, hunt_id, keyword, country, skills, decision)
                                      VALUES (?, ?, 'shopify', 'us', 'Shopify', 'sent to Lead Hunter')""", (900 + n, hid))
        connection.close()
        weights = auto.learned_weights()
        self.assertGreater(weights["keyword:shopify"], 0)
        plain = auto.score_project(project(50, "Shopify store build", 900), ["shopify"], auto.settings())[0]
        taught = auto.score_project(project(50, "Shopify store build", 900), ["shopify"], auto.settings(), weights)
        self.assertGreater(taught[0], plain)
        self.assertIn("learned", taught[1])

    def test_revenue_summary(self):
        hunt = hunter.create_hunt("https://www.freelancer.com/projects/x/77", "Logo for a cafe\n\nWe need a logo.", "", None)
        with self.assertRaises(hunter.LeadHunterError):
            hunter.set_outcome(hunt["id"], "won")                   # a win needs its value
        hunter.set_outcome(hunt["id"], "won", 450, "aud")
        summary = hunter.revenue_summary()
        self.assertEqual(summary["won"], 1)
        self.assertEqual(summary["revenue"], {"AUD": 450.0})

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
