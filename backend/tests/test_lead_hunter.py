import json
import tempfile
import unittest
import json
import urllib.error
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from app.db import database
from app.db.schema import initialize_database
from app.services import lead_hunter_service as hunter
from app.services import web_checks
from app.services.auth_service import authenticate_user, create_initial_admin

JOB = """Graphic Designer for Law Firm Promotional Designs. McLeod Law LLP in Calgary needs event banners,
LinkedIn carousels and practice-area brochures. Please send a portfolio and your rates."""

SITE = {
    "domain": "mcleod-law.com",
    "pages": [{"url": "https://www.mcleod-law.com/professionals", "title": "Professionals | McLeod Law LLP", "text": "Tammy Rousseau Director"}],
    "emails": ["trousseau@mcleod-law.com", "ahutton@mcleod-law.com", "bcooper@mcleod-law.com", "info@mcleod-law.com"],
    "phones": ["403.225.6401"], "socials": {"LinkedIn": "https://www.linkedin.com/company/mcleod-law-llp/"},
}
DOMAIN_OK = {"domain": "mcleod-law.com", "resolves": True,
             "mail": {"checked": True, "accepts_email": True, "mx": ["x.mail.protection.outlook.com"], "provider": "Microsoft 365"},
             "registration": {"found": True, "registrar": "Network Solutions, LLC", "created": "1998-08-06"}}


def fake_ask(prompt, *, search, model=None, on_note=lambda text: None):
    if "pull out what identifies" in prompt:
        return {"company_names": ["McLeod Law LLP"], "need": "Promotional designs for a law firm",
                "deliverables": ["event banners"], "what_to_send": ["portfolio", "rates"], "key_phrases": []}, [], "gemini-pro-latest"
    if "Find the business that posted" in prompt:
        return {"company_name": "McLeod Law LLP", "website": "https://www.mcleod-law.com", "location": "Calgary, Canada",
                "confidence": "high", "facts": [{"fact": "Calgary law firm", "source": "https://www.mcleod-law.com"}]}, \
            [{"title": "mcleod-law.com", "url": "https://www.mcleod-law.com"}], "gemini-pro-latest"
    if "who decides on this kind of work" in prompt:
        return {"people": [
            {"name": "Tammy Rousseau", "title": "Director of Business Development and Marketing", "why": "Runs marketing",
             "linkedin": "https://www.linkedin.com/in/rousseautammy/", "emails": [],
             "sources": ["https://www.mcleod-law.com/professionals/tammy-rousseau"]},
            {"name": "Cristie Sutherland", "title": "COO", "why": "Approves budgets", "linkedin": None,
             "emails": [{"address": "made.up@mcleod-law.com", "source": None},
                        {"address": "cristie.s@gmail.com", "source": "https://example.org/profile"}],
             "sources": []}],
            "email_format": {"pattern": "flast", "examples": [{"name": "Ann Hutton", "email": "ahutton@mcleod-law.com"},
                                                              {"name": "Bob Cooper", "email": "bcooper@mcleod-law.com"},
                                                              {"name": "Fake Person", "email": "fperson@mcleod-law.com"}]}}, \
            [{"title": "team", "url": "https://www.mcleod-law.com/professionals"}], "gemini-pro-latest"
    if "Write a cold email" in prompt:
        return {"subject": "Promotional designs for McLeod Law", "body": "Hi Tammy,\n\nShort pitch.\n\nIf this isn't relevant, just reply and I won't follow up."}, [], "gemini-pro-latest"
    if "Write ONE friendly sentence" in prompt:
        return {"sentence": "You want promotional designs and event banners for your law firm."}, [], "local"
    raise AssertionError("unexpected prompt")


class LeadHunterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1])
        self.original = database.DATABASE_PATH
        database.DATABASE_PATH = Path(self.temp.name) / "test.db"
        initialize_database()
        mock.patch.object(hunter.WORKER, "wake").start()
        mock.patch.object(hunter, "ask", side_effect=fake_ask).start()
        hunter.update_settings(model="codex")      # these tests cover the AI-written draft; local drafts: test_lead_drafts
        mock.patch.object(web_checks, "check_domain", return_value=DOMAIN_OK).start()
        mock.patch.object(web_checks, "crawl_site", return_value=json.loads(json.dumps(SITE))).start()
        mock.patch.object(web_checks, "mail_setup", return_value=DOMAIN_OK["mail"]).start()
        mock.patch.object(web_checks, "read_page", side_effect=web_checks.CheckError("offline in tests")).start()
        mock.patch.object(web_checks, "dns", return_value=None).start()   # no real DNS in tests
        self.addCleanup(mock.patch.stopall)

    def tearDown(self):
        database.DATABASE_PATH = self.original
        self.temp.cleanup()

    def researched(self):
        hunt = hunter.create_hunt("https://www.upwork.com/jobs/x", JOB, "", 1)
        hunter.research(hunt["id"])
        return hunter.get_hunt(hunt["id"])

    def test_a_job_post_is_needed(self):
        with self.assertRaises(hunter.LeadHunterError):
            hunter.create_hunt("", "too short", "", 1)
        with self.assertRaises(hunter.LeadHunterError):
            hunter.create_hunt("javascript:alert(1)", JOB, "", 1)
        self.assertEqual(hunter.create_hunt("", "", "Riva Stays", 1)["status"], "queued")

    def test_a_pasted_whole_upwork_page_is_split_into_post_and_client(self):
        page = ("Find work\nMessages\nSaved jobs\nLaw firm banners\nPosted yesterday\nWorldwide\n" + JOB +
                "\nAbout the client\nPayment method verified\nCanada\nCalgary 3:44 PM\n0% hire rate, 1 open job\n"
                "Member since Dec 11, 2026\nJob link\nCopy link\nExplore similar jobs on Upwork")
        reader = mock.patch.object(hunter, "_open_in_harvey_chrome").start()
        hunt = hunter.create_hunt("https://www.upwork.com/jobs/~01", page, "", 1)
        self.assertTrue(hunt["job_text"].startswith("Law firm banners"))
        self.assertNotIn("Find work", hunt["job_text"])
        self.assertNotIn("Member since", hunt["job_text"])
        self.assertIn("Canada", hunt["client_info"])
        self.assertIn("Member since Dec 11, 2026", hunt["client_info"])
        self.assertNotIn("Copy link", hunt["client_info"])
        hunter.research(hunt["id"])
        self.assertEqual(hunter.get_hunt(hunt["id"])["status"], "ready")
        reader.assert_not_called()          # Harvey never opens Upwork itself

    def test_a_store_named_in_the_post_is_trusted_and_its_policy_email_offered(self):
        prompts = []

        def store_ask(prompt, *, search, model=None, on_note=lambda text: None):
            prompts.append(prompt)
            if "pull out what identifies" in prompt:
                return {"company_names": [], "brand_names": ["Home Fragrance"], "websites_mentioned": ["elixirmanuka.com"],
                        "industry": "home fragrance", "need": "Shopify setup"}, [], "codex"
            if "Find the business that posted" in prompt:
                return {"company_name": None, "website": "https://elixirmanuka.com/", "confidence": "low"}, [], "codex"
            if "who decides on this kind of work" in prompt or "Search much harder" in prompt:
                return {"people": [], "email_format": {}}, [], "codex"
            return {"subject": "Shopify setup", "body": "Hi,\n\nPitch."}, [], "codex"

        store = {"pages": [{"url": "https://elixirmanuka.com/", "title": "My Store", "text": "Manuka honey AUD 70"},
                           {"url": "https://elixirmanuka.com/policies/privacy-policy", "title": "Privacy policy",
                            "text": "please email us at owner1358@gmail.test"}],
                 "emails": ["owner1358@gmail.test"],
                 "email_pages": {"owner1358@gmail.test": "https://elixirmanuka.com/policies/privacy-policy"},
                 "phones": [], "socials": {}}
        mock.patch.object(hunter, "ask", side_effect=store_ask).start()
        mock.patch.object(web_checks, "crawl_site", return_value=store).start()
        hunt = hunter.create_hunt("", "I have an existing Australian Shopify store (elixirmanuka.com) and need setup. " * 2, "", 1)
        hunter.research(hunt["id"])
        hunt = hunter.get_hunt(hunt["id"])
        self.assertEqual(hunt["status"], "ready", hunt["error"])
        self.assertEqual(hunt["website"], "https://elixirmanuka.com/")
        self.assertEqual(hunt["checks"]["website_reason"], "named in the job post")
        inbox = hunt["checks"]["company_emails"][0]
        self.assertEqual(inbox["address"], "owner1358@gmail.test")
        self.assertIn("privacy", inbox["note"])
        self.assertEqual(hunt["to_email"], "owner1358@gmail.test")
        self.assertFalse(hunt["checks"]["no_public_contact"])
        # the brand is the store's domain, not the "Home Fragrance" collection
        self.assertNotIn("homefragrance", json.dumps(hunt["checks"].get("brand_domains", [])))

    def test_drafts_follow_the_owner_style_and_settings(self):
        hunter.update_settings(sender_name="Ray Reid", company_name="The Nova Tek", company_url="https://thenovatek.test/",
                               always_include="30 days of free support", rates="About 75% of the client's budget",
                               portfolio="https://example.test/work", opt_out=False)
        settings = hunter.get_settings()
        self.assertEqual((settings["company_name"], settings["opt_out"]), ("The Nova Tek", 0))
        hunt = {"id": 0, "people": [], "chosen_person": 0, "company": {"company_name": "Elixir Manuka"},
                "job": {"need": "Shopify setup", "budget": "$500"}, "job_text": "Shopify setup",
                "job_url": "https://www.upwork.com/jobs/~1", "to_email": "sheida1358@gmail.test"}
        self.assertEqual(hunter.greeting_name(hunt), ("Sheida", "a guess from their email address"))
        prompt = hunter._draft_prompt(hunt, settings)
        for text in ('"Greetings Sheida,"', "on Upwork", "Here's what I'd accommodate", "Fixed Price",
                     "Estimated Turnaround", "30 days of free support", "The Nova Tek", "https://thenovatek.test/"):
            self.assertIn(text, prompt)
        self.assertNotIn("If this isn't relevant", prompt)
        hunter.update_settings(opt_out=True)
        self.assertIn("If this isn't relevant", hunter._draft_prompt(hunt, hunter.get_settings()))
        # generic inboxes are never used as a name; a known person's name wins
        self.assertEqual(hunter.greeting_name({**hunt, "to_email": "info2024@shop.test"}), ("", ""))
        known = {**hunt, "people": [{"name": "Tammy Rousseau"}]}
        self.assertEqual(hunter.greeting_name(known), ("Tammy", "their name"))
        with self.assertRaises(hunter.LeadHunterError):
            hunter.update_settings(company_url="javascript:alert(1)")

    def test_client_box_stops_before_job_activity(self):
        _job, client = hunter.split_job_page("Shop setup\nPosted 2 hours ago\nText\nAbout the client\nAustralia\n"
                                             "Member since Aug 8, 2023\nActivity on this job\nProposals (50+)")
        self.assertIn("Member since Aug 8, 2023", client)
        self.assertNotIn("Proposals", client)

    def test_an_upwork_link_alone_asks_for_the_pasted_page(self):
        with self.assertRaises(hunter.LeadHunterError) as caught:
            hunter.create_hunt("https://www.upwork.com/jobs/~02", "", "", 1)
        self.assertIn("Ctrl+A", str(caught.exception))
        with self.assertRaises(hunter.LeadHunterError):
            hunter.fetch_job("https://www.upwork.com/jobs/~02")

    def test_other_job_pages_open_in_harvey_chrome_and_say_when_hidden(self):
        page = {"url": "https://jobs.example.test/1", "title": "Brand refresh - Example Jobs",
                "text": "Brand refresh\n" + JOB * 3}
        mock.patch.object(hunter, "_open_in_harvey_chrome", return_value=page).start()
        text, _client = hunter.fetch_job("https://jobs.example.test/1")
        self.assertTrue(text.startswith("Brand refresh"))
        hidden = {"url": "https://jobs.example.test/2", "title": "", "text": "Log in to view this job"}
        mock.patch.object(hunter, "_open_in_harvey_chrome", return_value=hidden).start()
        with self.assertRaises(hunter.LeadHunterError) as caught:
            hunter.fetch_job("https://jobs.example.test/2")
        self.assertIn("Ctrl+A", str(caught.exception))

    def test_freelancer_links_use_its_public_api(self):
        chrome = mock.patch.object(hunter, "_open_in_harvey_chrome").start()
        api = {"result": {"projects": [{"title": "Logo for bakery", "description": "We need a logo " * 20,
                                        "jobs": [{"name": "Logo Design"}], "budget": {"minimum": 30, "maximum": 250},
                                        "currency": {"code": "USD"}}]}}
        response = mock.MagicMock()
        response.__enter__.return_value.read.return_value = json.dumps(api).encode()
        with mock.patch.object(hunter.urllib.request, "urlopen", return_value=response) as opened:
            text, client = hunter.fetch_job("https://www.freelancer.com/projects/logo-design/Logo-for-bakery/details")
        self.assertIn("seo_urls%5B%5D=logo-design%2FLogo-for-bakery", opened.call_args[0][0].full_url)
        self.assertTrue(text.startswith("Logo for bakery"))
        self.assertIn("Skills: Logo Design", text)
        self.assertEqual(client, "")
        chrome.assert_not_called()

    def test_deep_search_for_a_brand_with_no_public_footprint(self):
        prompts = []

        def brand_ask(prompt, *, search, model=None, on_note=lambda text: None):
            prompts.append(prompt)
            on_note("Searched: test query")
            if "pull out what identifies" in prompt:
                return {"company_names": [], "brand_names": ["UNCURRENT", "Elevated State"], "industry": "premium apparel",
                        "need": "Prepare artwork for garment printing", "location_clues": []}, [], "codex"
            if "Find the business that posted" in prompt:
                return {"company_name": "UNCURRENT", "website": "https://uncurrent.com", "confidence": "low"}, [], "codex"
            if "Search much harder" in prompt:
                return {"company": {"facts": [{"fact": "No brand page", "source": ""}]}, "people": [],
                        "similar_but_different": ["Uncurated (clothing trademark)"],
                        "owner_can_check": ["Ask the client for their Instagram in the job chat"],
                        "notes": "Searched handles, trademarks and Canadian registries."}, [], "codex"
            if "who decides on this kind of work" in prompt:
                return {"people": [], "email_format": {}}, [], "codex"
            return {"subject": "Print-ready artwork for Elevated State", "body": "Hello,\n\nProposal text."}, [], "codex"

        unrelated = {"pages": [{"url": "https://uncurrent.com/", "title": "Electric current tools", "text": "Voltage meters"}],
                     "emails": ["sales@uncurrent.com"], "phones": [], "socials": {}}
        live = {"uncurrent.ca", "wearuncurrent.com"}
        pages = {"https://uncurrent.ca": {"title": "uncurrent.ca is for sale", "text": "Buy this domain today"},
                 "https://wearuncurrent.com": {"title": "UNCURRENT", "text": "UNCURRENT apparel. Elevated State collection, heavyweight t-shirt."}}
        mock.patch.object(hunter, "ask", side_effect=brand_ask).start()
        brand_site = {"pages": [{"url": "https://wearuncurrent.com/", "title": "UNCURRENT", "text": "UNCURRENT apparel"}],
                      "emails": [], "phones": [], "socials": {}}
        mock.patch.object(web_checks, "crawl_site",
                          side_effect=lambda url, **k: brand_site if "wearuncurrent" in url else unrelated).start()
        mock.patch.object(web_checks, "dns", side_effect=lambda d, r="MX": ["1.2.3.4"] if d in live else None).start()
        mock.patch.object(web_checks, "read_page", side_effect=lambda url: pages[url]).start()
        hunt = hunter.create_hunt("", "I'm the founder of UNCURRENT, an independent premium apparel brand " * 2, "", 1,
                                  client_info="Canada · Member since Dec 11, 2026")
        hunter.research(hunt["id"])
        hunt = hunter.get_hunt(hunt["id"])
        self.assertEqual(hunt["status"], "ready", hunt["error"])
        checks = hunt["checks"]
        # the AI's uncurrent.com belongs to someone else: ignored, and its inbox is not offered
        self.assertEqual(checks["unconfirmed_site"]["url"], "https://uncurrent.com/")
        self.assertNotIn("sales@uncurrent.com", json.dumps(checks.get("company_emails")))
        verdicts = {d["domain"]: d for d in checks["brand_domains"]}
        self.assertTrue(verdicts["uncurrent.ca"]["parked"])
        self.assertTrue(verdicts["wearuncurrent.com"]["match"])
        self.assertEqual(hunt["website"], "https://wearuncurrent.com/")
        # no person found: the deep search ran with Canadian registries, and the draft is a proposal
        deep = next(p for p in prompts if "Search much harder" in p)
        self.assertIn("Corporations Canada", deep)
        self.assertIn('"founder of UNCURRENT"', deep)
        self.assertEqual(checks["deep"]["owner_can_check"], ["Ask the client for their Instagram in the job chat"])
        self.assertIn("Searched: test query", json.dumps(hunt["log"]))
        self.assertIn("send on the job platform", prompts[-1])
        self.assertNotIn("If this isn't relevant", prompts[-1])

    def test_local_engine_builds_the_draft_and_grades_the_lead(self):
        hunter.update_settings(model="local", sender_name="Ray Reid", company_name="The Nova Tek")
        hunt = self.researched()
        self.assertEqual(hunt["status"], "ready", hunt["error"])
        self.assertIn("local", hunt["model_used"])
        self.assertTrue(hunt["email_body"].startswith("Greetings Tammy,"))
        self.assertIn("I'm Ray Reid from The Nova Tek", hunt["email_body"])
        self.assertNotIn("[", hunt["email_body"])
        grade = hunt["checks"]["qualification"]
        self.assertEqual(grade["route"], "email")
        self.assertIn(grade["grade"], ("hot", "warm"))

    def test_full_research_finds_person_email_and_draft(self):
        hunt = self.researched()
        self.assertEqual(hunt["status"], "ready", hunt["error"])
        self.assertEqual(hunt["company_name"], "McLeod Law LLP")
        tammy = hunt["people"][0]
        self.assertTrue(tammy["verified"])
        first = tammy["emails"][0]
        self.assertEqual((first["address"], first["kind"]), ("trousseau@mcleod-law.com", "on_website"))
        self.assertEqual(hunt["to_email"], "trousseau@mcleod-law.com")
        self.assertEqual(hunt["checks"]["verified_pattern"], {"pattern": "flast", "proofs": 2})
        self.assertIn("If this isn't relevant", hunt["email_body"])
        self.assertEqual(hunt["checks"]["company_emails"][0]["address"], "info@mcleod-law.com")

    def test_email_on_the_persons_own_page_wins(self):
        page = {"url": "https://www.mcleod-law.com/professionals/tammy-rousseau", "title": "Tammy", "text": "",
                "emails": ["trousseau@mcleod-law.com", "info@mcleod-law.com"], "phones": [], "socials": {}, "links": []}
        with mock.patch.object(web_checks, "crawl_site", return_value=dict(SITE, emails=["info@mcleod-law.com"])), \
                mock.patch.object(web_checks, "read_page", return_value=page) as opened:
            hunt = self.researched()
        opened.assert_called_once_with("https://www.mcleod-law.com/professionals/tammy-rousseau")
        first = hunt["people"][0]["emails"][0]
        self.assertEqual((first["address"], first["kind"], first["source"]),
                         ("trousseau@mcleod-law.com", "on_website", page["url"]))

    def test_unsourced_ai_emails_are_dropped_and_guesses_labelled(self):
        cristie = self.researched()["people"][1]
        addresses = {e["address"]: e["kind"] for e in cristie["emails"]}
        self.assertNotIn("made.up@mcleod-law.com", addresses)          # no source → not shown
        self.assertEqual(addresses["cristie.s@gmail.com"], "personal")
        self.assertEqual(addresses["csutherland@mcleod-law.com"], "pattern")
        self.assertFalse(cristie["verified"])
        self.assertTrue(all(k in ("personal", "pattern", "guess") for k in addresses.values()))

    def test_no_guesses_when_the_domain_takes_no_email(self):
        no_mail = dict(DOMAIN_OK, mail={"checked": True, "accepts_email": False, "mx": [], "provider": ""})
        with mock.patch.object(web_checks, "check_domain", return_value=no_mail), \
                mock.patch.object(web_checks, "mail_setup", return_value=no_mail["mail"]), \
                mock.patch.object(web_checks, "crawl_site", return_value=dict(SITE, emails=[])):
            hunt = self.researched()
        self.assertEqual(hunt["people"][0]["emails"], [])

    def test_quota_falls_back_then_explains_billing(self):
        mock.patch.stopall()
        mock.patch.object(hunter, "_key", return_value="k").start()
        self.addCleanup(mock.patch.stopall)
        free = urllib.error.HTTPError("u", 429, "quota", {}, None)
        free.read = lambda *a: b'{"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"}'
        answer = {"candidates": [{"content": {"parts": [{"text": '```json\n{"ok": 1}\n```'}]},
                                  "groundingMetadata": {"groundingChunks": [{"web": {"uri": "https://a.test", "title": "A"}}]}}]}
        with mock.patch.object(hunter, "_call_model", side_effect=[free, answer]):
            data, sources, model = hunter.ask("q", search=True, model="gemini-pro-latest")
        self.assertEqual((data, model), ({"ok": 1}, "gemini-3.1-pro-preview"))
        self.assertEqual(sources[0]["url"], "https://a.test")
        signed_out = hunter.CodexUnavailable("Codex is signed out.")
        with mock.patch.object(hunter, "_call_model", side_effect=free), \
                mock.patch.object(hunter, "_call_codex", side_effect=signed_out), \
                self.assertRaises(hunter.LeadHunterError) as caught:
            hunter.ask("q", search=False, model="gemini-pro-latest")
        self.assertIn("billing", str(caught.exception))
        self.assertIn("Codex is signed out", str(caught.exception))
        hunter._OUT_OF_QUOTA.clear()

    def test_overloaded_model_moves_to_the_next_one(self):
        mock.patch.stopall()
        mock.patch.object(hunter, "_key", return_value="k").start()
        mock.patch.object(hunter.time, "sleep").start()
        self.addCleanup(mock.patch.stopall)
        self.addCleanup(hunter._OUT_OF_QUOTA.clear)
        busy = urllib.error.HTTPError("u", 503, "busy", {}, None)
        busy.read = lambda *a: b'{"error": {"status": "UNAVAILABLE"}}'
        answer = {"candidates": [{"content": {"parts": [{"text": '{"ok": 2}'}]}}]}
        notes = []
        with mock.patch.object(hunter, "_call_model", side_effect=[busy, busy, busy, answer]):
            data, _, model = hunter.ask("q", search=False, model="gemini-flash-latest", on_note=notes.append)
        self.assertEqual((data, model), ({"ok": 2}, hunter.FALLBACK_MODELS[0]))
        self.assertIn("busy", notes[0])
        with mock.patch.object(hunter, "_call_model", side_effect=busy), \
                mock.patch.object(hunter, "_call_codex", side_effect=hunter.CodexUnavailable("limit")), \
                self.assertRaises(hunter.LeadHunterError) as caught:
            hunter.ask("q", search=False, model="gemini-pro-latest")
        self.assertIn("overloaded", str(caught.exception))

    def test_gemini_out_of_quota_hands_over_to_codex(self):
        mock.patch.stopall()
        mock.patch.object(hunter, "_key", return_value="k").start()
        self.addCleanup(mock.patch.stopall)
        self.addCleanup(hunter._OUT_OF_QUOTA.clear)
        free = urllib.error.HTTPError("u", 429, "quota", {}, None)
        free.read = lambda *a: b'{"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"}'
        codex = mock.Mock(return_value=('Here: {"site": "x"}', [{"title": "X", "url": "https://x.test"}], ["x site"]))
        with mock.patch.object(hunter, "_call_model", side_effect=free), mock.patch.object(hunter, "_call_codex", codex):
            data, sources, model = hunter.ask("q", search=True, model="gemini-pro-latest")
        self.assertEqual((data, model, sources[0]["url"]), ({"site": "x"}, "codex", "https://x.test"))
        codex.assert_called_once_with("q", True)

    def test_codex_runs_locked_down(self):
        with mock.patch.object(hunter.shutil, "which", return_value="C:/npm/codex.cmd"):
            command = hunter._codex_command(True)
        for flag in ("--ignore-user-config", "--ephemeral", "read-only", 'web_search="live"'):
            self.assertIn(flag, command)
        for feature in ("shell_tool", "unified_exec", "computer_use", "browser_use", "plugins", "apps"):
            self.assertIn(feature, command)
        events = "\n".join(json.dumps(e) for e in (
            {"type": "item.completed", "item": {"type": "web_search", "query": "uncurrent founder", "results": [
                {"url": "https://a.test/about", "title": "A"}, {"url": "javascript:x", "title": "bad"}]}},
            {"type": "item.completed", "item": {"type": "agent_message", "text": '{"ok": 3}'}}))
        done = mock.Mock(stdout=events, stderr="", returncode=0)
        with mock.patch.object(hunter.shutil, "which", return_value="codex"), \
                mock.patch.object(hunter.subprocess, "run", return_value=done):
            text, sources, queries = hunter._call_codex("q", True)
        self.assertEqual((text, sources), ('{"ok": 3}', [{"title": "A", "url": "https://a.test/about"}]))
        self.assertEqual(queries, ["uncurrent founder"])
        limit = mock.Mock(stdout=json.dumps({"type": "turn.failed", "error": {"message": "You've hit your usage limit"}}),
                          stderr="", returncode=1)
        with mock.patch.object(hunter.shutil, "which", return_value="codex"), \
                mock.patch.object(hunter.subprocess, "run", return_value=limit), \
                self.assertRaises(hunter.CodexUnavailable) as caught:
            hunter._call_codex("q", False)
        self.assertIn("usage limit", str(caught.exception))

    def test_failed_research_is_recorded_not_stuck(self):
        with mock.patch.object(hunter, "ask", side_effect=hunter.LeadHunterError("Gemini quota")):
            hunt = hunter.create_hunt("", JOB, "", 1)
            hunter.research(hunt["id"])
        state = hunter.get_hunt(hunt["id"])
        self.assertEqual((state["status"], state["error"]), ("failed", "Gemini quota"))
        self.assertEqual(hunter.rerun(hunt["id"])["status"], "queued")

    def test_choosing_a_person_and_email_rules(self):
        hunt = self.researched()
        changed = hunter.update_hunt(hunt["id"], chosen_person=1)
        self.assertEqual(changed["to_email"], "csutherland@mcleod-law.com")  # company format beats a personal inbox
        with self.assertRaises(hunter.LeadHunterError):
            hunter.update_hunt(hunt["id"], to_email="not an email")
        emailed = hunter.update_hunt(hunt["id"], status="emailed")
        self.assertTrue(emailed["emailed_at"])

    def test_suppressed_address_cannot_be_opened(self):
        hunt = self.researched()
        _h, address, link = hunter.email_payload(hunt["id"])
        self.assertTrue(link.startswith("mailto:trousseau@mcleod-law.com?subject="))
        hunter._db("""INSERT INTO outreach_suppressions (identifier_type, identifier_value, suppression_scope, reason)
                      VALUES ('email', ?, 'contact', 'opted_out')""", (address,))
        with self.assertRaises(hunter.LeadHunterError):
            hunter.email_payload(hunt["id"])

    def test_outlook_file_is_an_unsent_message(self):
        hunt = self.researched()
        hunter.update_settings(sender_email="harvey@thenovatek.com")
        with mock.patch.object(hunter, "OUTBOX", Path(self.temp.name) / "outbox"), \
                mock.patch.object(hunter.os, "startfile", create=True) as opened, mock.patch.object(hunter.os, "name", "nt"):
            hunter.open_in_mail_app(hunt["id"])
        text = (Path(self.temp.name) / "outbox" / f"lead-{hunt['id']}.eml").read_text(encoding="utf-8")
        self.assertIn("X-Unsent: 1", text)
        self.assertIn("To: trousseau@mcleod-law.com", text)
        self.assertIn("From: harvey@thenovatek.com", text)
        opened.assert_called_once()

    def test_sheet_export_keeps_phones_and_blocks_formulas(self):
        hunt = self.researched()
        hunter._save(hunt["id"], company_name="=HYPERLINK(\"http://x\")",
                     people=[dict(hunt["people"][0], phone="+61 2 9999 9999")])
        row = hunter.export("tsv").split("\t")
        self.assertEqual(row[2], "'=HYPERLINK(\"http://x\")")
        self.assertEqual(row[5], "'+61 2 9999 9999")
        self.assertEqual(row[3], "Tammy Rousseau")
        csv_text = hunter.export("csv")
        self.assertTrue(csv_text.startswith("Date,Job URL,Company,Name,Title,Phone,Email"))


class WebCheckTests(unittest.TestCase):
    def test_private_addresses_are_refused(self):
        for url in ("http://127.0.0.1:8000/", "http://localhost/", "file:///C:/Windows/win.ini"):
            with self.subTest(url=url), self.assertRaises(web_checks.CheckError):
                web_checks.read_page(url)

    def test_page_parsing(self):
        html = b"""<html><head><title>Team | Acme</title><script>var x='bad@tracker.com'</script></head><body>
            <a href="mailto:Jane.Doe@acme.com?subject=hi">Email</a> <a href="tel:+1 403 555 0100">Call</a>
            <a href="https://www.instagram.com/acme/">IG</a> <a href="https://www.facebook.com/sharer.php?u=x">share</a>
            <p>Reach sales@acme.com or logo@2x.png</p></body></html>"""
        with mock.patch.object(web_checks, "_get", return_value=("https://acme.com/team", "text/html; charset=utf-8", html)):
            page = web_checks.read_page("https://acme.com/team")
        self.assertEqual(page["title"], "Team | Acme")
        self.assertEqual(page["emails"], ["jane.doe@acme.com", "sales@acme.com"])
        self.assertEqual(page["phones"], ["+1 403 555 0100"])
        self.assertEqual(page["socials"], {"Instagram": "https://www.instagram.com/acme/"})

    def test_email_format_is_inferred_from_names_on_the_site(self):
        texts = ["Ann Hutton Partner", "Bob Cooper Associate", "Tammy Rousseau Director", "Contact our office"]
        emails = ["ahutton@m.com", "bcooper@m.com", "info@m.com"]
        found = web_checks.infer_email_format(texts, emails, "m.com")
        self.assertEqual((found["pattern"], found["proofs"]), ("flast", 2))
        self.assertIsNone(web_checks.infer_email_format(["Ann Hutton"], ["ahutton@m.com"], "m.com"))  # one proof is not enough

    def test_email_guesses_and_pattern_proof(self):
        self.assertEqual(web_checks.email_guesses("Dr. Tammy Rousseau", "m.com")[:3],
                         ["tammy.rousseau@m.com", "tammy@m.com", "trousseau@m.com"])
        self.assertIsNone(hunter._verified_pattern({"examples": [{"name": "A B", "email": "ab@m.com"}]}, [], "m.com"))
        self.assertEqual(hunter._verified_pattern({"examples": [{"name": "Ann Bee", "email": "abee@m.com"}]},
                                                  ["abee@m.com"], "m.com"), {"pattern": "flast", "proofs": 1})


class LeadHunterApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1])
        self.original = database.DATABASE_PATH
        database.DATABASE_PATH = Path(self.temp.name) / "test.db"
        initialize_database()
        create_initial_admin("admin@example.test", "test administrator password")
        self.token = authenticate_user("admin@example.test", "test administrator password").token
        mock.patch.object(hunter.WORKER, "wake").start()
        self.addCleanup(mock.patch.stopall)

    def tearDown(self):
        database.DATABASE_PATH = self.original
        self.temp.cleanup()

    def test_endpoints(self):
        from app.main import app
        client = TestClient(app)
        headers = {"Authorization": f"Bearer {self.token}"}
        self.assertEqual(client.get("/api/lead-hunter").status_code, 401)
        saved = client.put("/api/lead-hunter/settings", json={"sender_name": "Abdul", "model": "gemini-pro-latest"}, headers=headers)
        self.assertEqual(saved.json()["sender_name"], "Abdul")
        self.assertEqual(client.put("/api/lead-hunter/settings", json={"model": "gpt-4"}, headers=headers).status_code, 422)
        created = client.post("/api/lead-hunter/hunts", json={"job_url": "https://www.upwork.com/jobs/x", "job_text": JOB}, headers=headers)
        self.assertEqual(created.status_code, 201)
        overview = client.get("/api/lead-hunter", headers=headers).json()
        self.assertEqual(overview["hunts"][0]["status"], "queued")
        self.assertEqual(client.get("/api/lead-hunter/export?fmt=tsv", headers=headers).status_code, 200)
        self.assertEqual(client.delete(f"/api/lead-hunter/hunts/{created.json()['id']}", headers=headers).status_code, 200)


if __name__ == "__main__":
    unittest.main()
