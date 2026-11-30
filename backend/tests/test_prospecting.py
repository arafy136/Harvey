"""Coverage for the local, review-first Prospect Finder workflow."""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

from app.db import database
from app.db.schema import initialize_database
from app.services.prospecting_service import (
    dismiss_discovery_candidate,
    import_discovery_candidate,
    list_discovery_candidates,
    list_discovery_searches,
    run_company_discovery,
)


SAMPLE_FEED = """<?xml version=\"1.0\" encoding=\"UTF-8\"?>
<rss><channel>
  <item>
    <title>Acme Systems | Software consulting</title>
    <link>https://www.acmesystems.example/about</link>
    <description>Acme Systems helps manufacturers modernise operational software.</description>
  </item>
  <item>
    <title>Acme Systems - Contact</title>
    <link>https://www.acmesystems.example/contact</link>
    <description>Duplicate domain which should not create another candidate.</description>
  </item>
  <item>
    <title>LinkedIn profile</title>
    <link>https://www.linkedin.com/company/acme-systems/</link>
    <description>Excluded social source.</description>
  </item>
  <item>
    <title>Bright Forge — Product engineering</title>
    <link>https://brightforge.example/work</link>
    <description>Bright Forge builds digital products for B2B companies.</description>
  </item>
</channel></rss>""".encode("utf-8")


class ProspectingServiceTests(unittest.TestCase):
    """Exercise discovery without making a real public web request."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(
            prefix="harvey_prospecting_test_",
            dir=BACKEND_DIR,
        )
        self.original_database_path = database.DATABASE_PATH
        database.DATABASE_PATH = Path(self.temp_dir.name) / "harvey_test.db"
        initialize_database()

    def tearDown(self):
        database.DATABASE_PATH = self.original_database_path
        self.temp_dir.cleanup()

    @patch("app.services.prospecting_service._download_search_feed", return_value=SAMPLE_FEED)
    def test_public_company_results_are_reviewed_before_pipeline_import(self, download_feed):
        discovery = run_company_discovery(
            search_query="B2B software companies",
            industry="Software",
            country="Pakistan",
            service_focus="Web development",
            max_results=10,
        )

        self.assertEqual(download_feed.call_count, 1)
        self.assertEqual(discovery["search"]["result_count"], 2)
        self.assertEqual(len(discovery["candidates"]), 2)
        candidate = discovery["candidates"][0]
        self.assertEqual(candidate["name"], "Acme Systems")
        self.assertEqual(candidate["status"], "new")
        self.assertEqual(candidate["website"], "https://www.acmesystems.example")

        searches = list_discovery_searches()
        self.assertEqual(searches[0]["candidate_count"], 2)
        self.assertEqual(searches[0]["new_candidate_count"], 2)

        imported = import_discovery_candidate(candidate["id"])
        self.assertFalse(imported["already_in_pipeline"])
        self.assertEqual(imported["company"]["name"], "Acme Systems")
        self.assertEqual(imported["candidate"]["status"], "imported")

        repeated_import = import_discovery_candidate(candidate["id"])
        self.assertTrue(repeated_import["already_in_pipeline"])
        self.assertEqual(repeated_import["company"]["id"], imported["company"]["id"])

        candidates = list_discovery_candidates(discovery["search"]["id"])
        self.assertEqual(candidates[0]["imported_company_id"], imported["company"]["id"])

    @patch("app.services.prospecting_service._download_search_feed", return_value=SAMPLE_FEED)
    def test_candidate_can_be_dismissed_without_deleting_search_history(self, _download_feed):
        discovery = run_company_discovery(search_query="software agencies", max_results=10)
        candidate = discovery["candidates"][1]

        dismissed = dismiss_discovery_candidate(candidate["id"])
        self.assertEqual(dismissed["status"], "dismissed")
        with self.assertRaisesRegex(ValueError, "Dismissed candidates"):
            import_discovery_candidate(candidate["id"])
        self.assertEqual(len(list_discovery_searches()), 1)

    def test_discovery_requires_a_meaningful_target(self):
        with self.assertRaisesRegex(ValueError, "Describe the companies"):
            run_company_discovery(search_query="")


if __name__ == "__main__":
    unittest.main(verbosity=2)
