import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.db import database
from app.db.schema import initialize_database
from app.services import agent_runtime as runtime
from app.services import agent_service as svc
from app.services.agent_llm import BrainError


def fake_search(query, actor_id, max_matches=None):
    connection = database.get_connection()
    try:
        with connection:
            connection.execute("""INSERT OR IGNORE INTO lead_source_connections (source_key, display_name, lane, status)
                VALUES ('freelancer', 'Freelancer', 'warm', 'connected')""")
            connection.execute("""INSERT INTO lead_signals (lane, source_key, title, business_name, target_website, intent_score)
                VALUES ('warm', 'freelancer', ?, 'Acme Bakery', 'https://acme.example', 60)""", (f"Need {query}",))
    finally:
        connection.close()
    return {"returned": 3, "saved": 1, "duplicates": 0, "reference_only": 1, "needs_review": 1}


def fake_audit(signal_id):
    connection = database.get_connection()
    try:
        with connection:
            connection.execute("""INSERT INTO lead_signal_research (signal_id, research_type, finding)
                VALUES (?, 'website_audit', 'Public website audit: digital foundation 30/100; opportunity 80/100.')""", (signal_id,))
            connection.execute("UPDATE lead_signals SET intent_score = 80, status = 'researched' WHERE id = ?", (signal_id,))
    finally:
        connection.close()
    return {"intent_score": 80, "research": [{"research_type": "website_audit", "finding": "opportunity 80/100"}]}


class AgentWorkforceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1])
        self.original = database.DATABASE_PATH
        database.DATABASE_PATH = Path(self.temp.name) / "test.db"
        initialize_database()
        svc.ensure_builtin_team()
        self.agents = {a["builtin_key"]: a for a in svc.list_agents()}

    def tearDown(self):
        database.DATABASE_PATH = self.original
        self.temp.cleanup()

    def _drain(self, rounds=10):
        for _ in range(rounds):
            if not runtime.run_due_agents():
                return
        self.fail("Agents kept running; possible loop")

    def test_starter_team_forms_an_org_chart_once(self):
        svc.ensure_builtin_team()
        agents = svc.list_agents()
        self.assertEqual(len(agents), 5)
        chief = self.agents["chief"]["id"]
        for key in ("researcher", "qualifier", "writer", "desk"):
            self.assertEqual(self.agents[key]["reports_to_agent_id"], chief)

    def test_goal_flows_through_the_whole_team(self):
        svc.create_goal({"title": "Find 5 branding leads before Christmas"}, actor_id=None)
        with patch("app.services.freelancer_ingestion.search_and_save", side_effect=fake_search), \
             patch("app.services.lead_engine_service.audit_signal_website", side_effect=fake_audit):
            self._drain()
        tasks = svc.list_tasks()
        self.assertEqual(len(tasks), 3)
        by_title = {t["title"]: t for t in tasks}
        self.assertEqual(by_title["Find branding leads on Freelancer"]["status"], "done")
        self.assertEqual(by_title["Review and qualify the new leads"]["status"], "done")
        self.assertEqual(by_title["Draft outreach for the top qualified leads"]["status"], "in_review")
        writer_task = svc.get_task(by_title["Draft outreach for the top qualified leads"]["id"])
        self.assertTrue(any("not sent" in c["body"] for c in writer_task["comments"]))
        goal = svc.list_goals()[0]
        self.assertEqual(goal["status"], "achieved")
        self.assertTrue(svc.list_activity())

    def test_approval_gate_blocks_until_owner_approves(self):
        researcher = self.agents["researcher"]["id"]
        svc.update_agent(researcher, {"skills": ["freelancer_search", "found_leads"],   # the older search path
                                      "approval_tools": ["freelancer_search"]}, actor_id=None)
        task = svc.create_task({"title": "Find SEO leads", "assignee_agent_id": researcher}, actor_id=None)
        with patch("app.services.freelancer_ingestion.search_and_save", side_effect=fake_search) as search:
            self._drain()
            search.assert_not_called()
            self.assertEqual(svc.get_task(task["id"])["status"], "blocked")
            approvals = svc.list_approvals()
            self.assertEqual(len(approvals), 1)
            svc.decide_approval(approvals[0]["id"], "approved", "", actor_id=None)
            self._drain()
            search.assert_called_once()
        self.assertEqual(svc.get_task(task["id"])["status"], "done")

    def test_missing_skill_blocks_and_comment_hands_back(self):
        writer = self.agents["writer"]["id"]
        task = svc.create_task({"title": "Find SEO leads", "assignee_agent_id": writer}, actor_id=None)
        svc.update_task(task["id"], {"title": "Find SEO leads"}, actor_id=None)
        # A writer cannot search; rules writer has no qualified leads, so it completes honestly.
        self._drain()
        self.assertEqual(svc.get_task(task["id"])["status"], "done")
        researcher = self.agents["researcher"]["id"]
        svc.update_agent(researcher, {"skills": ["found_leads"]}, actor_id=None)
        task = svc.create_task({"title": "Find SEO leads", "assignee_agent_id": researcher}, actor_id=None)
        self._drain()
        blocked = svc.get_task(task["id"])
        self.assertEqual(blocked["status"], "blocked")
        self.assertIn("skill", blocked["blocker"])
        svc.comment_on_task(task["id"], "Try again please", actor_id=None)
        self.assertEqual(svc.get_task(task["id"])["status"], "todo")

    def test_paused_agents_do_not_run_and_budget_pauses(self):
        researcher = self.agents["researcher"]["id"]
        svc.set_agent_paused(researcher, True, actor_id=None)
        task = svc.create_task({"title": "Find SEO leads", "assignee_agent_id": researcher}, actor_id=None)
        self._drain()
        self.assertEqual(svc.get_task(task["id"])["status"], "todo")
        svc.set_agent_paused(researcher, False, actor_id=None)
        svc.update_agent(researcher, {"monthly_run_limit": 1}, actor_id=None)
        with patch("app.services.freelancer_ingestion.search_and_save", side_effect=fake_search):
            self._drain()
            svc.create_task({"title": "Find CMS leads", "assignee_agent_id": researcher}, actor_id=None)
            self._drain()
        agent = svc.get_agent(researcher)
        self.assertEqual(agent["status"], "paused")
        self.assertEqual(agent["pause_reason"], "Monthly run limit reached")

    def test_org_chart_refuses_cycles_and_unknown_skills(self):
        chief = self.agents["chief"]["id"]
        with self.assertRaises(svc.AgentError):
            svc.update_agent(chief, {"reports_to_agent_id": self.agents["writer"]["id"]}, actor_id=None)
        with self.assertRaises(svc.AgentError):
            svc.update_agent(chief, {"skills": ["run_any_command"]}, actor_id=None)

    def test_ai_brain_actions_are_validated(self):
        researcher = self.agents["researcher"]["id"]
        svc.update_agent(researcher, {"brain": "local", "skills": ["freelancer_search", "found_leads"]}, actor_id=None)
        task = svc.create_task({"title": "Find design work", "assignee_agent_id": researcher}, actor_id=None)
        decisions = iter([
            {"action": "use_tool", "tool": "mark_lead", "arguments": {"lead_id": 1, "status": "qualified", "note": "x"}},
            {"action": "use_tool", "tool": "freelancer_search", "arguments": {"query": "design", "target": 2}},
            {"action": "complete", "summary": "Saved one design lead."},
        ])
        with patch("app.services.agent_llm.decide", side_effect=lambda *a: next(decisions)), \
             patch("app.services.freelancer_ingestion.search_and_save", side_effect=fake_search) as search:
            self._drain()
        search.assert_called_once()
        done = svc.get_task(task["id"])
        self.assertEqual(done["status"], "done")
        run = done["runs"][0]
        self.assertFalse(run["steps"][0]["ok"])  # mark_lead is not one of Scout's skills

    def test_ai_brain_failure_falls_back_to_rules_for_builtin_roles(self):
        researcher = self.agents["researcher"]["id"]
        svc.update_agent(researcher, {"brain": "gemini"}, actor_id=None)
        task = svc.create_task({"title": "Find branding leads", "assignee_agent_id": researcher}, actor_id=None)
        with patch("app.services.agent_llm.decide", side_effect=BrainError("Gemini is not configured.")), \
             patch("app.services.freelancer_ingestion.search_and_save", side_effect=fake_search):
            self._drain()
        self.assertEqual(svc.get_task(task["id"])["status"], "done")

    def test_agent_keeps_going_while_ready_work_remains(self):
        researcher = self.agents["researcher"]["id"]
        svc.create_task({"title": "Find branding leads", "assignee_agent_id": researcher}, actor_id=None)
        svc.create_task({"title": "Find SEO leads", "assignee_agent_id": researcher}, actor_id=None)
        with patch("app.services.freelancer_ingestion.search_and_save", side_effect=fake_search):
            runtime.run_heartbeat(researcher, "assignment")
            self.assertIsNotNone(svc.get_agent(researcher)["wake_requested_at"])
            runtime.run_heartbeat(researcher, "assignment")
        self.assertIsNone(svc.get_agent(researcher)["wake_requested_at"])
        self.assertEqual({t["status"] for t in svc.list_tasks(agent_id=researcher)}, {"done"})

    def test_restart_recovers_interrupted_work(self):
        researcher = self.agents["researcher"]["id"]
        task = svc.create_task({"title": "Find branding leads", "assignee_agent_id": researcher}, actor_id=None)
        claimed = runtime._claim(researcher, "on_demand")
        self.assertIsNotNone(claimed)
        runtime.recover_interrupted()
        self.assertEqual(svc.get_task(task["id"])["status"], "todo")
        self.assertEqual(svc.get_agent(researcher)["status"], "idle")
        self.assertEqual(svc.list_runs()[0]["status"], "failed")

    def test_activity_history_is_immutable(self):
        connection = database.get_connection()
        try:
            with self.assertRaises(Exception):
                connection.execute("DELETE FROM agent_activity")
        finally:
            connection.close()


if __name__ == "__main__":
    unittest.main()
