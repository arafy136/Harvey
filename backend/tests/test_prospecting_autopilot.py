"""Tests for Harvey's explainable local prospecting autopilot."""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

from app.db import database
from app.db.schema import initialize_database
from app.services.prospecting_autopilot_service import (
    configure_autopilot,
    get_autopilot_state,
    run_autopilot,
)
from app.services.prospect_service import list_companies


AUTOPILOT_FEED = """<?xml version="1.0" encoding="UTF-8"?>
<rss><channel>
  <item>
    <title>Acme Real Estate — Web development partner</title>
    <link>https://acme-real-estate.example/services</link>
    <description>United States real estate company seeking web development and AI automation support.</description>
  </item>
</channel></rss>""".encode("utf-8")

NOISE_FEED = """<?xml version="1.0" encoding="UTF-8"?>
<rss><channel>
  <item>
    <title>REAL Definition &amp; Meaning</title>
    <link>https://dictionary.example/real</link>
    <description>A dictionary definition of the word real and its use in English.</description>
  </item>
</channel></rss>""".encode("utf-8")


class ProspectingAutopilotTests(unittest.TestCase):
    """Ensure scheduled discovery remains evidence-led and local-only."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(
            prefix="harvey_autopilot_test_",
            dir=BACKEND_DIR,
        )
        self.original_database_path = database.DATABASE_PATH
        database.DATABASE_PATH = Path(self.temp_dir.name) / "harvey_test.db"
        initialize_database()

    def tearDown(self):
        database.DATABASE_PATH = self.original_database_path
        self.temp_dir.cleanup()

    def _configure(self, **overrides):
        payload = {
            "enabled": True,
            "search_query": "real estate companies",
            "industry": "Real Estate",
            "country": "United States",
            "service_focus": "web development and AI automation",
            "run_interval_hours": 24,
            "max_results": 10,
            "auto_import_enabled": True,
            "auto_import_min_score": 80,
        }
        payload.update(overrides)
        return configure_autopilot(**payload)

    @patch("app.services.prospecting_service._download_search_feed", return_value=AUTOPILOT_FEED)
    def test_autopilot_discovers_scores_and_imports_only_local_company_records(self, _download_feed):
        self._configure()

        result = run_autopilot(force=True)

        self.assertFalse(result["skipped"])
        self.assertIn("Found 1 company candidates", result["summary"])
        self.assertEqual(result["runs"][0]["status"], "completed")
        self.assertEqual(result["runs"][0]["shortlisted_count"], 1)
        self.assertEqual(result["runs"][0]["imported_count"], 1)
        self.assertEqual(list_companies()[0]["name"], "Acme Real Estate")

        connection = database.get_connection()
        try:
            decision = connection.execute("""
                SELECT decision, score, reasoning, evidence
                FROM prospecting_candidate_decisions
            """).fetchone()
        finally:
            connection.close()
        self.assertEqual(decision["decision"], "shortlist")
        self.assertGreaterEqual(decision["score"], 80)
        self.assertIn("public-result", decision["reasoning"])
        self.assertIn("public website", decision["evidence"].lower())

    def test_paused_autopilot_does_not_start_a_background_discovery_cycle(self):
        self._configure(enabled=False)

        result = run_autopilot(force=False)

        self.assertTrue(result["skipped"])
        self.assertEqual(result["reason"], "Autopilot is paused.")
        self.assertFalse(get_autopilot_state()["settings"]["enabled"])

    @patch("app.services.prospecting_service._download_search_feed", return_value=NOISE_FEED)
    def test_autopilot_rejects_partial_word_matches_before_pipeline_import(self, _download_feed):
        self._configure(auto_import_min_score=70)

        result = run_autopilot(force=True)

        self.assertEqual(result["runs"][0]["imported_count"], 0)
        self.assertEqual(list_companies(), [])
        connection = database.get_connection()
        try:
            decision = connection.execute(
                "SELECT decision, reasoning FROM prospecting_candidate_decisions"
            ).fetchone()
        finally:
            connection.close()
        self.assertEqual(decision["decision"], "needs_review")
        self.assertIn("complete target industry phrase", decision["reasoning"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
