import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app.db import database
from app.db.schema import initialize_database
from app.services import auth_service, decision_maker_service as dm, first_email_service as first, followup_service as fu

HEADERS = ["Date", "Company", "Client Name", "Contact No", "Email", "Facebook", "Instagram", "Linkedin", "Client Website"]


def sheet_lead(row, lead_id=None, owner=None, **values):
    full = {h: "" for h in HEADERS} | values
    return {"row": row, "lead_id": lead_id, "owner_id": owner, "values": full, "state": "not_emailed",
            "emails_found": [a.lower() for a in fu.EMAIL_RE.findall(full["Email"])]}


class DecisionMakerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1])
        self.original = database.DATABASE_PATH
        database.DATABASE_PATH = Path(self.temp.name) / "test.db"
        initialize_database()
        self.secrets = {}
        mock.patch.object(dm.keyring, "get_password", side_effect=lambda s, k: self.secrets.get((s, k))).start()
        mock.patch.object(dm.keyring, "set_password", side_effect=lambda s, k, v: self.secrets.__setitem__((s, k), v)).start()
        self.addCleanup(mock.patch.stopall)
        fu.LEADS_CACHE.clear()
        fu._db("INSERT INTO followup_leads (email, name, company, sheet_row) VALUES ('info@sunbakery.com', '', 'Sun Bakery', 2)")
        self.lead_id = fu._db("SELECT id FROM followup_leads", (), "one")["id"]
        self.sheet = [sheet_lead(2, self.lead_id, Company="Sun Bakery", Email="info@sunbakery.com", **{"Client Website": "https://sunbakery.com"}),
                      sheet_lead(3, Company="No Mail Co", **{"Contact No": "555 0100"})]
        mock.patch.object(fu, "all_leads", side_effect=lambda refresh=False: {"leads": self.sheet}).start()
        self.edits = []
        mock.patch.object(fu, "edit_lead", side_effect=lambda row, values, expect: self.edits.append((row, values, expect))).start()
        self.key = f"lead:{self.lead_id}"

    def tearDown(self):
        database.DATABASE_PATH = self.original
        self.temp.cleanup()

    def put(self, *people, links=None):
        base = {"title": "", "proof": "", "sources": [], "links": {}, "emails": [], "phones": []}
        fu._db("INSERT OR REPLACE INTO decision_makers (key, owner, company, status, data) VALUES (?, 0, 'Sun Bakery', 'done', ?)",
               (self.key, json.dumps({"people": [base | p for p in people], "links": links or {}})))

    def test_search_confirms_only_what_harvey_saw(self):
        site = {"pages": [{"url": "https://sunbakery.com/about", "title": "About", "text": "Sun Bakery was started by Sue Marie Lopez."}],
                "emails": ["sue@sunbakery.com"], "email_pages": {"sue@sunbakery.com": "https://sunbakery.com/about"}, "phones": [],
                "socials": {"Facebook": "https://facebook.com/sunbakery"}}
        answer = {"people": [{"name": "Tom Berg", "title": "Manager", "sources": ["https://news.test/a"], "linkedin": "https://www.linkedin.com/in/someone-else",
                              "emails": [{"address": "tom@gmail.com", "source": "https://news.test/a"}]},
                             {"name": "Sue Lopez", "title": "Owner", "linkedin": "https://www.linkedin.com/in/sue-lopez-1", "sources": ["https://news.test/b"], "emails": []}],
                  "company": {"linkedin": "https://www.linkedin.com/company/other-firm", "instagram": "https://www.instagram.com/sunbakery/"}}
        read = mock.Mock(return_value={"url": "https://news.test/a", "title": "", "text": "Tom Berg won a race.", "emails": []})
        with mock.patch.object(dm.web_checks, "crawl_site", return_value=site), mock.patch.object(dm.web_checks, "read_page", read), \
             mock.patch.object(dm.hunter, "_call_codex", return_value=(json.dumps(answer), [], [])):
            found = dm.search({"company": "Sun Bakery", "website": "https://sunbakery.com", "phone": "", "emails": ["info@sunbakery.com"], "name": ""})
        sue, tom = found["people"]
        self.assertEqual((sue["name"], sue["proof"], sue["links"]), ("Sue Lopez", "https://sunbakery.com/about", {"linkedin": "https://www.linkedin.com/in/sue-lopez-1"}))
        self.assertEqual((sue["emails"][0]["address"], sue["emails"][0]["kind"]), ("sue@sunbakery.com", "published"))
        self.assertEqual((tom["proof"], tom["links"]), ("", {}))              # another person's page and profile
        self.assertEqual({e["address"]: e["kind"] for e in tom["emails"]}["tom@gmail.com"], "search")
        self.assertEqual({k: v["from"] for k, v in found["links"].items()}, {"facebook": "website", "instagram": "search"})
        self.assertTrue(all("linkedin" not in c.args[0] for c in read.call_args_list))

    def test_links(self):
        self.assertEqual(dm._social_link("https://www.linkedin.com/pub/dir/Sue/Lopez", "linkedin", "Sue Lopez"), "")
        self.assertEqual(dm._social_link("https://linkedin.com.evil.test/in/sue-lopez", "linkedin", "Sue Lopez"), "")
        self.assertEqual(dm._social_link("javascript:alert(1)", "facebook", "Sue Lopez"), "")

    def test_without_codex_only_the_website_is_read(self):
        down = mock.patch.object(dm.hunter, "_call_codex", side_effect=dm.hunter.CodexUnavailable("Codex is signed out."))
        page = {"pages": [{"url": "https://sunbakery.com", "title": "", "text": "Owner Sue Lopez"}], "emails": [], "email_pages": {}, "phones": [], "socials": {}}
        asked = {"company": "Sun Bakery", "website": "https://sunbakery.com", "phone": "", "emails": [], "name": ""}
        with down, mock.patch.object(dm.web_checks, "crawl_site", return_value=page), \
             mock.patch.object(dm.agent_llm, "_gemini", return_value={"people": [{"name": "Sue Lopez", "sources": []}]}):
            found = dm.search(asked)
        self.assertIn("signed out", found["note"])
        self.assertTrue(found["people"][0]["proof"])
        with down, mock.patch.object(dm.web_checks, "crawl_site", side_effect=dm.web_checks.CheckError("down")), self.assertRaises(fu.FollowupError):
            dm.search(asked)

    def test_queue_runs_stops_and_survives_a_failure(self):
        with mock.patch.object(dm.threading, "Thread"):
            self.assertEqual(dm.start(None, [self.key, self.key, "lead:999"])["started"], 1)
            self.assertEqual(dm.start(None, [self.key])["started"], 0)       # already in line
        self.assertEqual(dm.overview()["running"], 1)
        with mock.patch.object(dm, "search", side_effect=RuntimeError("x")):
            dm.RUNNING["threads"] = 1
            dm._work()
        self.assertEqual((dm.details(None, self.key)["status"], dm.RUNNING["threads"]), ("error", 0))
        with mock.patch.object(dm.threading, "Thread"):
            dm.start(None, [self.key])
        dm.RUNNING["threads"] = 0
        dm.stop(None)
        self.assertEqual(dm.overview()["running"], 0)
        fu._db("UPDATE decision_makers SET status = 'searching'")
        initialize_database()                                               # Harvey was closed in the middle
        self.assertIn("closed", dm.details(None, self.key)["error"])

    def test_use_writes_the_lead_and_turns_the_draft(self):
        draft = first.save_draft(self.lead_id, "Your website", "Hi Sun Bakery team,\n\nI looked at your website and have some ideas.")
        self.put({"name": "Sue Lopez", "links": {"linkedin": "https://www.linkedin.com/in/sue-lopez"},
                  "emails": [{"address": "sue@sunbakery.com", "kind": "published", "source": ""}, {"address": "slopez@sunbakery.com", "kind": "guess", "source": ""}],
                  "phones": [{"number": "+1 555 0177", "source": "GetProspect"}]}, links={"facebook": {"url": "https://facebook.com/sunbakery", "from": "website"}})
        with self.assertRaises(fu.FollowupError):
            dm.use_person(None, self.key, 0, "slopez@sunbakery.com")         # a guess is never saved
        with self.assertRaises(fu.FollowupError):
            dm.use_person(None, self.key, 0, "other@x.test")
        self.assertEqual(self.edits, [])
        fu._db("UPDATE followup_leads SET other_emails = '[\"sue@sunbakery.com\"]'")   # what the real edit does
        self.assertTrue(dm.use_person(None, self.key, 0, "sue@sunbakery.com", "+1 555 0177")["draft"])
        row, values, expect = self.edits[0]
        self.assertEqual((row, values["Client Name"], values["Email"], values["Contact No"], values["Linkedin"], values["Facebook"], values["Instagram"]),
                         (2, "Sue Lopez", "info@sunbakery.com / sue@sunbakery.com", "+1 555 0177", "https://www.linkedin.com/in/sue-lopez", "https://facebook.com/sunbakery", ""))
        self.assertEqual(expect["Client Name"], "")
        turned = first._get(draft)
        self.assertTrue(turned["body"].startswith("Hi Sue,\n\nI looked"))
        self.assertEqual(turned["to_email"], "sue@sunbakery.com")

    def test_a_blocked_address_is_refused(self):
        self.put({"name": "Sue Lopez", "emails": [{"address": "sue@sunbakery.com", "kind": "published", "source": ""}]})
        with mock.patch.object(fu, "_suppressed", return_value=True), self.assertRaises(fu.FollowupError):
            dm.use_person(None, self.key, 0, "sue@sunbakery.com")

    def test_a_lead_without_an_email_keeps_its_results(self):
        key = next(k for k in dm._leads() if k.startswith("new:"))
        dm.add_person(None, key, "Ann Poe", "Owner", "ann@nomail.co", "", "https://www.linkedin.com/in/ann-poe")
        with self.assertRaises(fu.FollowupError):
            dm.add_person(None, key, "Ann Poe", link="https://example.com/ann")
        fu._db("INSERT INTO followup_leads (email, company, sheet_row) VALUES ('ann@nomail.co', 'No Mail Co', 3)")
        saved = dm.use_person(None, key, 0, "ann@nomail.co")
        self.assertTrue(saved["key"].startswith("lead:"))
        self.assertEqual(dm._row(saved["key"])["used"], "Ann Poe")

    def test_staff_leads_stay_theirs(self):
        ali = auth_service.create_user("ali@nova.test", "long enough password 1", "sales", "Ali")
        fu.add_native_lead(ali.id, {"Company": "Moon Cafe", "Contact": "+1 555 0101"})
        lead_id = fu._db("SELECT id FROM followup_leads WHERE company = 'Moon Cafe'", (), "one")["id"]
        self.sheet.append({"row": None, "native": True, "lead_id": lead_id, "owner_id": ali.id, "state": "no_email", "emails_found": [],
                           "values": {"Company": "Moon Cafe", "Contact No": "+1 555 0101"}})
        key = f"lead:{lead_id}"
        self.assertEqual([l["key"] for l in dm.overview(ali.id)["leads"]], [key])
        with self.assertRaises(fu.FollowupError):
            dm.details(ali.id, self.key)
        dm.add_person(ali.id, key, "Mia Moon", email="mia@mooncafe.test", phone="+1 555 0199")
        dm.use_person(ali.id, key, 0, "mia@mooncafe.test", "+1 555 0199")
        row = fu._db("SELECT * FROM followup_leads WHERE id = ?", (lead_id,), "one")
        self.assertEqual((row["name"], row["email"], json.loads(row["details"])["phone"]), ("Mia Moon", "mia@mooncafe.test", "+1 555 0101 / +1 555 0199"))
        self.assertEqual(self.edits, [])

    def test_getprospect_asks_about_the_exact_person(self):
        self.put({"name": "Sue Lopez"})
        with self.assertRaises(fu.FollowupError):
            dm.ask_getprospect(None, self.key, 0, "email")                   # no key yet
        with mock.patch.object(dm, "_getprospect", side_effect=fu.FollowupError("refused")), self.assertRaises(fu.FollowupError):
            dm.save_key("wrong-key-123")
        self.assertFalse(dm.has_key())
        with mock.patch.object(dm, "_getprospect", return_value={"data": {"email_search": {"available": 50}}}):
            self.assertEqual(dm.save_key("right-key-123"), {"connected": True, "credits": 50})
        calls = []

        def service(people):
            def answer(path, body=None, **_):
                calls.append((path, body))
                return {"people/search": {"data": people}, "people/enrich": {"data": {"email": {"status": "valid", "address": "Sue@sunbakery.com"}}},
                        "phone/find": {"success": True, "data": {"number": "+15550177", "numbers": ["+15550177"]}}}[path]
            return mock.patch.object(dm, "_getprospect", side_effect=answer)
        with service([{"id": 1, "full_name": "Sam Lopez"}]), self.assertRaises(fu.FollowupError):
            dm.ask_getprospect(None, self.key, 0, "email")
        self.assertEqual([c[0] for c in calls], ["people/search"])           # a relative's details are never asked for
        with service([{"id": 7, "full_name": "Sue Lopez"}, {"id": 1, "full_name": "Sam Lopez"}]):
            self.assertEqual(dm.ask_getprospect(None, self.key, 0, "email")["found"], ["sue@sunbakery.com"])
            self.assertEqual(calls[-1][1]["data"], {"id": 7})
            self.assertEqual(dm.ask_getprospect(None, self.key, 0, "phone")["found"], ["+15550177"])
        person = dm.details(None, self.key)["people"][0]
        self.assertEqual((person["emails"][0]["kind"], person["phones"][0]["number"]), ("checked", "+15550177"))


if __name__ == "__main__":
    unittest.main()
