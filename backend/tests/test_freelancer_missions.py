import unittest, tempfile
from pathlib import Path
from unittest.mock import patch
from app.db import database
from app.db.schema import initialize_database
from app.services.auth_service import create_initial_admin
from app.services.mission_service import create_mission, run_mission, freelancer_mission_request

class FreelancerMissionTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.old=database.DATABASE_PATH
        database.DATABASE_PATH=Path(self.tmp.name)/'mission.db'
        initialize_database()
        self.admin=create_initial_admin('admin@example.test','example password for testing')
        self.mission=create_mission(outcome='find 10 branding leads on freelancer',created_by_user_id=self.admin.id)
    def tearDown(self):
        database.DATABASE_PATH=self.old
        self.tmp.cleanup()
    def test_freelancer_mission_gives_scout_the_search_with_its_keyword_and_count(self):
        from app.services import agent_service
        agent_service.ensure_builtin_team()
        mission=run_mission(self.mission['id'],actor_id=self.admin.id)
        self.assertEqual(mission['status'],'active')
        self.assertEqual(mission['receipts'][0]['event_type'],'handed_to_agents')
        task=next(t for t in agent_service.list_tasks() if t['tool_key']=='hunt_freelancer_jobs')
        self.assertEqual(task['tool_input'],{'keywords':['branding'],'max':10})
        self.assertTrue(any(g['title'].startswith('find 10 branding') for g in agent_service.list_goals()))

    def test_failed_connection_has_truthful_blocker(self):
        from app.services import agent_runtime, agent_service, freelancer_search
        agent_service.ensure_builtin_team()
        run_mission(self.mission['id'],self.admin.id)
        task=next(t for t in agent_service.list_tasks() if t['tool_key']=='hunt_freelancer_jobs')
        with patch.object(freelancer_search.keyring,'get_password',return_value=None):
            agent_runtime.run_heartbeat(task['assignee_agent_id'],'assignment')
        task=agent_service.get_task(task['id'])
        self.assertEqual(task['status'],'blocked')
        self.assertIn('Connect Freelancer',str(task.get('blocker') or task['runs'][0].get('summary')))

    def test_scope_and_invalid_target(self):
        self.assertEqual(freelancer_mission_request('find 10 branding leads on freelancer'),{'query':'branding','target':10})
        for text in ('find 100 branding leads on freelancer','find branding leads on freelancer and send emails','find 10 leads on freelancer','find branding and SEO on freelancer'):
            self.assertIsNone(freelancer_mission_request(text))
