import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app.db import database
from app.db.schema import initialize_database
from app.services import agent_runtime, agent_service as svc
from app.services.agent_tools import run_tool


class AgentPlanningTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1])
        self.original = database.DATABASE_PATH
        database.DATABASE_PATH = Path(self.temp.name) / "test.db"
        initialize_database()
        svc.ensure_builtin_team()
        self.chief = next(a for a in svc.list_agents() if a["role_key"] == "chief")
        svc.update_agent(self.chief["id"], {"brain": "local"}, actor_id=None)
        self.by_role = {a["role_key"]: a for a in svc.list_agents()}
        self.desk = next(a for a in svc.list_agents() if a["name"] == "Desk")

    def tearDown(self):
        database.DATABASE_PATH = self.original
        self.temp.cleanup()

    def test_the_plan_is_checked_ordered_and_reported_honestly(self):
        svc.create_goal({"title": "Review our pipeline and tell me which leads to focus on"}, None)
        vera, quill = self.by_role["qualifier"]["id"], self.by_role["writer"]["id"]
        feedback = []
        decisions = iter([
            {"action": "delegate", "assignee_agent_id": self.desk["id"], "title": "Organize and prioritize leads"},
            {"action": "delegate", "assignee_agent_id": vera, "title": "Review and prioritise the leads"},
            {"action": "delegate", "assignee_agent_id": quill, "title": "Draft outreach for the top leads"},
            {"action": "complete", "summary": "Priority leads have been identified and drafts are written."},
        ])

        def decide(brain, system, messages):
            feedback.append(messages[-1]["content"])
            return next(decisions)
        with mock.patch("app.services.agent_llm.decide", side_effect=decide):
            agent_runtime.run_heartbeat(self.chief["id"], "assignment")
        self.assertIn("only works with files", feedback[1])          # Desk was refused, with the reason
        tasks = {t["title"]: t for t in svc.list_tasks()}
        self.assertNotIn("Organize and prioritize leads", tasks)
        review, draft = tasks["Review and prioritise the leads"], tasks["Draft outreach for the top leads"]
        self.assertEqual(svc.get_task(draft["id"])["depends_on_task_id"], review["id"])
        from app.db.database import get_connection
        connection = get_connection()
        text = connection.execute("SELECT summary FROM agent_runs WHERE agent_id = ? ORDER BY id DESC", (self.chief["id"],)).fetchone()[0]
        connection.close()
        self.assertTrue(text.startswith("Planned the work"))
        self.assertNotIn("identified", text)

    def test_desk_still_gets_computer_work(self):
        svc.create_goal({"title": "Make a folder for the client files"}, None)
        decisions = iter([
            {"action": "delegate", "assignee_agent_id": self.desk["id"], "title": "Create a folder for client files on the desktop"},
            {"action": "complete", "summary": "Asked Desk."},
        ])
        with mock.patch("app.services.agent_llm.decide", side_effect=lambda *a: next(decisions)):
            agent_runtime.run_heartbeat(self.chief["id"], "assignment")
        self.assertTrue(any(t["assignee_agent_id"] == self.desk["id"] for t in svc.list_tasks()))

    def test_agents_can_read_lead_hunter_leads(self):
        from app.services import lead_hunter_service as hunter
        with mock.patch.object(hunter.WORKER, "wake"):
            hunter.create_hunt("https://www.freelancer.com/projects/x/1", "Logo for a bakery\n\nWe need a logo.", "", None)
        result = run_tool("lead_hunter_leads", {"status": "all"}, {})
        self.assertEqual(result["count"], 1)
        self.assertEqual(result["leads"][0]["job"], "Logo for a bakery")
        self.assertIn("lead_hunter_leads", self.by_role["qualifier"]["skills"])

    def _ready_lead(self, title, grade, score, company=""):
        from app.services import lead_hunter_service as hunter
        with mock.patch.object(hunter.WORKER, "wake"):
            hunt = hunter.create_hunt(f"https://www.freelancer.com/projects/x/{score}", f"{title}\n\nDetails.", "", None)
        hunter._save(hunt["id"], status="ready", company_name=company,
                     checks={"qualification": {"grade": grade, "score": score, "reasons": "", "route": "email"}})
        return hunt["id"]

    def _last_summary(self, agent_id):
        from app.db.database import get_connection
        connection = get_connection()
        try:
            return connection.execute("SELECT summary FROM agent_runs WHERE agent_id = ? ORDER BY id DESC", (agent_id,)).fetchone()[0]
        finally:
            connection.close()

    def test_vera_ranks_lead_hunter_leads_by_their_grade(self):
        vera = self.by_role["qualifier"]
        svc.update_agent(vera["id"], {"brain": "local"}, actor_id=None)
        self._ready_lead("Logo for a bakery", "cold", 30)
        hot = self._ready_lead("Landing pages", "hot", 78, "TAS Digital Limited")
        svc.create_task({"title": "Review pipeline and prioritize leads", "assignee_agent_id": vera["id"]}, None)
        with mock.patch("app.services.agent_llm.decide", side_effect=AssertionError("no AI needed")):
            agent_runtime.run_heartbeat(vera["id"], "assignment")
        text = self._last_summary(vera["id"])
        self.assertTrue(text.startswith(f"Focus first: #{hot} TAS Digital Limited"), text)
        self.assertIn("1 hot, 0 warm, 1 cold", text)

    def test_an_ai_agent_must_check_data_before_reporting(self):
        quill = self.by_role["writer"]
        svc.update_agent(quill["id"], {"brain": "local"}, actor_id=None)
        svc.create_task({"title": "Tell me how many drafts are ready", "assignee_agent_id": quill["id"]}, None)
        feedback = []
        decisions = iter([{"action": "complete", "summary": "No drafts are ready."},
                          {"action": "tool", "tool": "lead_hunter_leads", "input": {"status": "ready"}},
                          {"action": "complete", "summary": "Checked: 0 drafts ready."}])

        def decide(brain, system, messages):
            feedback.append(messages[-1]["content"])
            return next(decisions)
        with mock.patch("app.services.agent_llm.decide", side_effect=decide):
            agent_runtime.run_heartbeat(quill["id"], "assignment")
        self.assertIn("have not used any tool", feedback[1])
        self.assertEqual(self._last_summary(quill["id"]), "Checked: 0 drafts ready.")


if __name__ == "__main__":
    unittest.main()
