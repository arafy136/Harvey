import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app.db import database
from app.db.schema import initialize_database
from app.services import lead_hunter_service as hunter
from app.services import local_research as local

RESULTS_PAGE = """
<div class="result results_links results_links_deep web-result">
  <div class="links_main links_deep result__body">
    <h2 class="result__title"><a rel="nofollow" class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Felixirmanuka.com%2F&amp;rut=x">Elixir <b>Manuka</b></a></h2>
    <a class="result__snippet" href="x">Raw Manuka honey from Australia &amp; more.</a>
  </div>
</div>
<div class="result results_links results_links_deep web-result">
  <div class="links_main links_deep result__body">
    <h2 class="result__title"><a rel="nofollow" class="result__a" href="https://duckduckgo.com/y.js?ad=1">An advert</a></h2>
  </div>
</div>
<div class="result results_links results_links_deep web-result">
  <div class="links_main links_deep result__body">
    <h2 class="result__title"><a rel="nofollow" class="result__a" href="https://abr.business.gov.au/ABN/View/1">ABN Lookup</a></h2>
    <a class="result__snippet" href="x">ELIXIR MANUKA PTY LTD</a>
  </div>
</div>
"""


class FakeResponse(io.BytesIO):
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class LocalResearchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1])
        self.original = database.DATABASE_PATH
        database.DATABASE_PATH = Path(self.temp.name) / "test.db"
        initialize_database()
        self.addCleanup(mock.patch.stopall)
        mock.patch.object(local.time, "sleep").start()

    def tearDown(self):
        database.DATABASE_PATH = self.original
        self.temp.cleanup()

    def test_search_results_are_read_from_the_plain_html_page(self):
        with mock.patch.object(local.urllib.request, "urlopen", return_value=FakeResponse(RESULTS_PAGE.encode())):
            results = local.web_search("elixir manuka")
        self.assertEqual([r["url"] for r in results], ["https://elixirmanuka.com/", "https://abr.business.gov.au/ABN/View/1"])
        self.assertEqual(results[0]["title"], "Elixir Manuka")
        self.assertIn("&", results[0]["snippet"])

    def test_links_the_model_invented_are_removed(self):
        def fake_model(prompt, num_predict=900, model=local.RESEARCH_MODEL):
            if "plan web searches" in prompt:
                return json.dumps({"queries": ['"elixirmanuka.com"', '"elixirmanuka.com"', "Elixir Manuka owner"]})
            return json.dumps({
                "company_name": "Elixir Manuka Pty Ltd",
                "website": "https://elixirmanuka.com",
                "registry": {"source": "https://abr.business.gov.au/ABN/View/1"},
                "people": [{"name": "Jane Smith", "linkedin": "https://www.linkedin.com/in/invented",
                            "sources": ["https://invented.example/about", "https://abr.business.gov.au/ABN/View/1"]}],
            })
        mock.patch.object(local, "_ollama_json", side_effect=fake_model).start()
        search = mock.patch.object(local, "web_search", return_value=[
            {"title": "Elixir", "url": "https://elixirmanuka.com/", "snippet": ""},
            {"title": "ABN", "url": "https://abr.business.gov.au/ABN/View/1", "snippet": "ELIXIR MANUKA, director Jane Smith"}]).start()
        mock.patch("app.services.web_checks.read_page", return_value={"url": "https://elixirmanuka.com/", "text": "Shop", "emails": []}).start()
        text, sources, queries = local.research("Find the business behind elixirmanuka.com", search=True)
        data = json.loads(text)
        self.assertEqual(search.call_count, 2)                      # the duplicate query ran once
        self.assertEqual(data["website"], "https://elixirmanuka.com")
        self.assertEqual(data["registry"]["source"], "https://abr.business.gov.au/ABN/View/1")
        self.assertEqual(data["people"][0]["linkedin"], "")          # never found: removed
        self.assertEqual(data["people"][0]["sources"], ["https://abr.business.gov.au/ABN/View/1"])
        self.assertEqual(len(sources), 2)

    def test_lead_hunter_local_engine_never_calls_a_cloud_service(self):
        hunter.update_settings(model="local")
        self.assertEqual(hunter.get_settings()["model"], "local")
        research = mock.patch.object(local, "research", return_value=('{"ok": 1}', [], [])).start()
        codex = mock.patch.object(hunter, "_call_codex").start()
        gemini = mock.patch.object(hunter, "_call_model").start()
        data, _sources, model = hunter.ask("q", search=True)
        self.assertEqual((data, model), ({"ok": 1}, "local"))
        research.assert_called_once()
        codex.assert_not_called()
        gemini.assert_not_called()
        research.side_effect = local.LocalResearchError("The local AI (Ollama) is not running or took too long.")
        with self.assertRaises(hunter.LeadHunterError):
            hunter.ask("q", search=True)
        codex.assert_not_called()

    def test_made_up_names_and_null_words_are_removed(self):
        mock.patch.object(local, "_ollama_json", return_value=json.dumps({
            "company_names": ["Parkwood", "Elixir Manuka"], "websites_mentioned": ["elixirmanuka.com"],
            "budget": "null", "people_mentioned": ["Not given"]})).start()
        text, _s, _q = local.research("I have a Shopify store (elixirmanuka.com) called Elixir Manuka.", search=False)
        data = json.loads(text)
        self.assertEqual(data["company_names"], ["Elixir Manuka"])
        self.assertEqual(data["websites_mentioned"], ["elixirmanuka.com"])
        self.assertIsNone(data["budget"])
        self.assertEqual(data["people_mentioned"], [])

    def test_a_cut_off_answer_is_closed_not_lost(self):
        self.assertEqual(local._load_json('{"subject": "Hi", "body": "Hello'), {"subject": "Hi", "body": "Hello"})
        self.assertEqual(local._load_json('x {"a": [1, {"b": 2'), {"a": [1, {"b": 2}]})
        with self.assertRaises(local.LocalResearchError):
            local._load_json("no json at all")

    def test_switched_off_ollama_stops_local_research(self):
        from app.core import focus
        focus.update(switched_off=["ollama"])
        with self.assertRaises(local.LocalResearchError):
            local._ollama_json("anything")


if __name__ == "__main__":
    unittest.main()
