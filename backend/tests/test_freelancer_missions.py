import unittest, tempfile
from pathlib import Path
from unittest.mock import patch
from app.db import database
from app.db.schema import initialize_database
from app.services.auth_service import create_initial_admin
from app.services.mission_service import create_mission, run_mission, freelancer_mission_request
from app.services.lead_engine_service import LeadEngineError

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
    @patch('app.services.freelancer_ingestion.search_and_save')
    def test_runs_and_reports_shortfall(self, search):
        search.return_value={'returned':10,'saved':2,'duplicates':1,'reference_only':3,'needs_review':4}
        mission=run_mission(self.mission['id'],actor_id=self.admin.id)
        search.assert_called_once_with('branding',self.admin.id,max_matches=10)
        self.assertEqual(mission['status'],'blocked')
        worker=next(w for w in mission['workers'] if w['worker_key']=='market_researcher')
        self.assertIn('3 matching opportunities',worker['blocker'])
        self.assertIn('2 new leads saved',worker['output_summary'])
        self.assertEqual(mission['receipts'][0]['event_type'],'search_finished')
    @patch('app.services.freelancer_ingestion.search_and_save')
    def test_target_met_does_not_claim_other_workers_ran(self, search):
        search.return_value={'returned':10,'saved':9,'duplicates':1,'reference_only':0,'needs_review':0}
        mission=run_mission(self.mission['id'],self.admin.id)
        self.assertEqual(mission['status'],'completed')
        self.assertEqual(next(w for w in mission['workers'] if w['worker_key']=='outreach_strategist')['status'],'queued')
    @patch('app.services.freelancer_ingestion.search_and_save',side_effect=LeadEngineError('Connect an authorized Freelancer account before searching.'))
    def test_failed_connection_has_truthful_blocker(self, search):
        mission=run_mission(self.mission['id'],self.admin.id)
        worker=next(w for w in mission['workers'] if w['worker_key']=='market_researcher')
        self.assertIn('Connect an authorized Freelancer',worker['blocker'])
        self.assertEqual(mission['status'],'blocked')
    def test_scope_and_invalid_target(self):
        self.assertEqual(freelancer_mission_request('find 10 branding leads on freelancer'),{'query':'branding','target':10})
        for text in ('find 100 branding leads on freelancer','find branding leads on freelancer and send emails','find 10 leads on freelancer','find branding and SEO on freelancer'):
            self.assertIsNone(freelancer_mission_request(text))
