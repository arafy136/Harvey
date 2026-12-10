import tempfile, unittest
from pathlib import Path
from unittest.mock import patch
from app.db import database
from app.db.schema import initialize_database
from app.services.auth_service import create_initial_admin
from app.services.freelancer_ingestion import search_and_save
from app.services.lead_engine_service import list_lead_signals, LeadEngineError

class IngestionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.old = database.DATABASE_PATH
        database.DATABASE_PATH = Path(self.temp.name) / 'test.db'
        initialize_database()
        self.actor = create_initial_admin('lead@example.test', 'test password for leads').id
    def tearDown(self):
        database.DATABASE_PATH = self.old
        self.temp.cleanup()
    @patch('app.services.freelancer_ingestion.search')
    def test_results_saved_with_source_and_deduplicated(self, search):
        search.return_value = [{'id': 101, 'title': 'Branding for restaurant', 'description': 'Our company is called Sunny Kitchen. Need a logo.', 'url': 'https://www.freelancer.com/projects/logo/example', 'currency':'USD', 'budget_minimum': 50, 'budget_maximum': 100, 'posted_at': 123}]
        self.assertEqual(search_and_save('branding', self.actor), {'returned': 1, 'saved': 1, 'duplicates': 0, 'reference_only': 0, 'needs_review': 0})
        self.assertEqual(search_and_save('branding', self.actor)['duplicates'], 1)
        results = list_lead_signals()
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]['source_key'], 'freelancer')
        self.assertEqual(results[0]['research'][0]['evidence']['project_id'], 101)
        self.assertEqual(results[0]['source_url'], search.return_value[0]['url'])
    @patch('app.services.freelancer_ingestion.search')
    def test_skips_reference_and_unclear_projects(self, search):
        search.return_value = [
            {'id': 1, 'title': 'Design', 'description': 'Example: competitor.com', 'url': None},
            {'id': 2, 'title': 'SEO', 'description': 'Need SEO help', 'url': None},
        ]
        result = search_and_save('design', self.actor)
        self.assertEqual(result['saved'], 0)
        self.assertEqual(result['reference_only'], 1)
        self.assertEqual(result['needs_review'], 1)
        self.assertEqual(list_lead_signals(), [])
    @patch('app.services.freelancer_ingestion.search', side_effect=LeadEngineError('connection failed'))
    def test_failed_search_saves_nothing(self, search):
        with self.assertRaisesRegex(LeadEngineError, 'connection failed'):
            search_and_save('branding', self.actor)
        self.assertEqual(list_lead_signals(), [])
    @patch('app.services.freelancer_ingestion.search')
    def test_invalid_result_rolls_back_the_whole_batch(self, search):
        search.return_value = [{'id': 1, 'title': 'First', 'description': 'Our website is https://sunnykitchen.com and we need design.', 'url': None}, {'id': 2}]
        with self.assertRaises(KeyError): search_and_save('branding', self.actor)
        self.assertEqual(list_lead_signals(), [])

if __name__ == '__main__': unittest.main()
