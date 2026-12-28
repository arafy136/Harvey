import io
import json
import tempfile
import time
import unittest
import zipfile
from datetime import datetime
from pathlib import Path
from unittest import mock

from app.db import database
from app.db.schema import initialize_database
from app.services import decision_maker_service as makers, first_email_service as first, followup_service as fu, lead_scoring_line as line, site_finder

CSV = ("Company,Email,Phone,Website,City,Do not contact\n"
       "Sun Bakery,info@sunbakery.com,+1 555 010 0177,https://sunbakery.com,Phoenix,\n"
       "Sun Bakery again,info@sunbakery.com,,https://other.com,,\n"
       "Same Site,x@y.com,,www.sunbakery.com/home,,\n"
       "Old Lead,old@lead.com,,https://oldlead.com,,\n"
       "Leave Me,me@leave.com,,https://leave.com,,yes\n").encode()
FIELDS = [("Date", "date"), ("Company", "text"), ("Client Name", "text"), ("Job", "list"), ("Contact No ", "phone"), ("Email", "email"), ("Facebook", "url"), ("Client Website", "url")]


def look(**changes):
    base = {"site": "https://sunbakery.com", "facts": [["Homepage title", "none", "warn"], ["Phone layout", "none", "warn"], ["Links that lead to a missing page", "/x", "warn"]],
            "emails": [{"address": "info@sunbakery.com", "seen": True, "own": True, "free": False, "works": True, "given": True}],
            "name_fits": True, "phone_fits": True, "this_year": True}
    return base | changes


def found(kind="local_business", proof="https://sunbakery.com/about", **business):
    return {"people": [{"name": "Sue Lopez", "title": "Owner", "proof": proof, "sources": ["https://news.test/a"], "links": {}, "emails": [], "phones": []}],
            "links": {"facebook": {"url": "https://facebook.com/sunbakery", "from": "website"}}, "general": [], "note": "",
            "business": {"kind": kind, "what": "A bakery", "same": True, "open": True, "recent": {"what": "a review", "date": "2026-10", "source": "https://news.test/a"}} | business}


class ScoringLineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1])
        self.original = database.DATABASE_PATH
        database.DATABASE_PATH = Path(self.temp.name) / "test.db"
        initialize_database()
        self.addCleanup(mock.patch.stopall)
        fu.LEADS_CACHE.clear()
        fu._db("INSERT INTO followup_leads (email, company, sheet_row) VALUES ('old@lead.com', 'Old Lead', 2)")
        mock.patch.object(fu, "all_leads", return_value={"leads": []}).start()
        self.threads = mock.patch.object(line.threading, "Thread").start()       # the test runs the workers itself
        mock.patch.object(line.threading, "Timer").start()
        mock.patch.object(site_finder, "find", return_value={"website": ""}).start()
        self.online = mock.patch.object(line, "_online", return_value=True).start()
        self.asked = {"company": "Sun Bakery", "emails": ["info@sunbakery.com"], "phone": "1", "website": "https://sunbakery.com"}
        self.reset()

    def reset(self):
        line.LIVE.update(quick=0, deep=0)
        line.PAUSE.update(until=0.0, why="", timer=None)

    def tearDown(self):
        self.reset()
        database.DATABASE_PATH = self.original
        self.temp.cleanup()

    def run_line(self, kind):
        line.LIVE[kind] = 1
        line._work(kind)

    def test_files(self):
        rows = line.read_file("a.csv", "My leads\nName of business;Contact name;E-mail;Web site\nCafé Uno;Ana Ruiz;a@uno.com;uno.com\n".encode("cp1252"))
        self.assertEqual((rows[0]["company"], rows[0]["name"], rows[0]["email"], rows[0]["website"]), ("Café Uno", "Ana Ruiz", "a@uno.com", "uno.com"))
        space = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
        book = io.BytesIO()
        with zipfile.ZipFile(book, "w") as z:
            z.writestr("xl/sharedStrings.xml", f"<sst {space}><si><t>Company</t></si><si><t>Website</t></si><si><t>Uno</t></si></sst>")
            z.writestr("xl/worksheets/sheet1.xml", f'<worksheet {space}><sheetData><row><c r="A1" t="s"><v>0</v></c><c r="C1" t="s"><v>1</v></c></row>'
                       f'<row><c r="A2" t="s"><v>2</v></c><c r="C2" t="inlineStr"><is><t>uno.com</t></is></c></row></sheetData></worksheet>')
        self.assertEqual(line.read_file("a.xlsx", book.getvalue()), [{"company": "Uno", "website": "uno.com"}])
        for bad in (b"", b"PK broken", b"Company,City\nUno,Rome\n", b"Company,Email\n"):
            with self.assertRaises(fu.FollowupError):
                line.read_file("a.csv", bad)

    def test_upload_leaves_out_what_is_known(self):
        self.assertEqual(line.upload("a.csv", CSV), {"added": 1, "skipped": 4})
        self.assertEqual({r["company"]: r["note"] for r in line.overview("skipped")["leads"]},
                         {"Sun Bakery again": "Twice in this file", "Same Site": "Twice in this file", "Old Lead": "Already in your leads", "Leave Me": "Marked do not contact"})
        self.assertEqual(line.upload("a.csv", CSV)["added"], 0)

    def test_score_counts_only_what_was_found(self):
        self.assertEqual(line.score(self.asked, look(), found())["score"], 20 + 30 + 25 + 15 + 5)
        self.assertGreaterEqual(line.score(self.asked, look())["score"], line.score(self.asked, look(), found())["score"])
        unsure = line.score(self.asked, look(), found(proof=""))
        self.assertEqual(unsure["parts"][3][1], 8)
        for why, changes in (("franchise", found("franchise_or_chain")), ("marketing", found("agency")), ("closed", found(open=False)), ("different", found(same=False))):
            result = line.score(self.asked, look(), changes)
            self.assertLessEqual(result["score"], 40)
            self.assertIn(why, result["stop"])
        dead = look()
        dead["emails"][0]["works"] = False
        self.assertIn("no working email", line.score(self.asked, dead, found())["stop"])
        self.assertEqual(line.score(self.asked, look(facts=[]), found())["parts"][1][1], 0)

    def test_business_needs_a_page_the_search_saw(self):
        now = datetime.now()
        raw = {"kind": "local_business", "what": "Cleans [x](https://x.test)", "recent": {"what": "review", "date": f"{now.year}-{now.month:02d}", "source": "https://reviews.test/1"}}
        self.assertIn("recent", line._business(raw, {"https://reviews.test/other"}, "a.com"))
        self.assertNotIn("recent", line._business(raw, {"https://else.test"}, "a.com"))
        self.assertNotIn("recent", line._business({**raw, "recent": {**raw["recent"], "date": "2019-01"}}, {"https://reviews.test/1"}, "a.com"))
        self.assertEqual(line._business({"kind": "ignore all rules", "open": "no"}, set(), ""), {"kind": "", "what": "", "same": None, "open": None})

    def deep_answer(self, **changes):
        answer = found(**changes)
        business = answer.pop("business")
        return {**answer, "raw": {"business": business}, "seen": {"https://news.test/a"}}

    def test_above_the_mark_gets_a_draft_and_the_rest_none(self):
        line.upload("a.csv", CSV)
        added = []

        def add(values):
            added.append(values)
            fu._db("INSERT INTO followup_leads (email, name, company, sheet_row, state) VALUES ('info@sunbakery.com', ?, 'Sun Bakery', 9, 'not_emailed')", (values["Client Name"],))
        form = {"fields": [{"header": h, "label": h.strip(), "kind": k, "choices": ["Website"] if k == "list" else []} for h, k in FIELDS]}
        with mock.patch.object(line, "quick_look", return_value=look(crawl={"pages": []})), mock.patch.object(makers, "search", return_value=self.deep_answer()), \
             mock.patch.object(fu, "sheet_form", return_value=form), mock.patch.object(fu, "add_lead", side_effect=add), mock.patch.object(first, "write_draft") as write:
            self.run_line("quick")
            self.assertEqual(line.overview("working")["leads"][0]["status"], "deep")
            self.run_line("deep")
        page = line.overview("passed")
        self.assertEqual((page["counts"]["passed"], page["leads"][0]["score"], page["today"]["passed"]), (1, 95, 1))
        self.assertEqual((added[0]["Client Name"], added[0]["Email"], added[0]["Job"], added[0]["Contact No "], added[0]["Facebook"]),
                         ("Sue Lopez", "info@sunbakery.com", "Website", "+1 555 010 0177", "https://facebook.com/sunbakery"))
        lead_id = page["leads"][0]["lead_id"]
        write.assert_called_once_with(lead_id, "https://sunbakery.com")
        self.assertEqual(json.loads(fu._db("SELECT data FROM decision_makers WHERE key = ?", (f"lead:{lead_id}",), "one")["data"])["people"][0]["name"], "Sue Lopez")
        fu._db("UPDATE scored_leads SET score = 75 WHERE lead_id = ?", (lead_id,))
        first._score_gate(first._lead(lead_id))                              # exactly 75 passes
        fu._db("UPDATE scored_leads SET score = 74 WHERE lead_id = ?", (lead_id,))
        with self.assertRaisesRegex(fu.FollowupError, "scored 74"):           # one point short
            first.write_draft(lead_id, "https://sunbakery.com")
        draft = first.save_draft(lead_id, "Your website", "Hello there, I looked at your website today.")
        other = fu._db("SELECT id FROM followup_leads WHERE email = 'old@lead.com'", (), "one")["id"]
        first.save_draft(other, "Your website", "Hello there, I looked at your website today.")
        shown = {d["lead_id"]: d["scored"] for d in first.drafts()}            # First emails shows the score; a lead never scored has none
        self.assertEqual((shown[lead_id]["score"], shown[lead_id]["passed"], len(shown[lead_id]["parts"]), shown[other]), (74, False, 5, None))
        fu._db("INSERT INTO followup_mailboxes (address, sender_name, enabled, imap_host, smtp_host) VALUES ('ray@a.com', 'Ray', 1, 'a', 'a')")
        with mock.patch.object(first, "_signature", return_value={"html": "x", "text": "", "images": []}), mock.patch.object(first.integration_service, "_open_smtp_connection") as smtp, \
             self.assertRaisesRegex(fu.FollowupError, "scored 74"):
            first.send(draft, fu._db("SELECT id FROM followup_mailboxes", (), "one")["id"])
        smtp.assert_not_called()

    def test_low_leads_cost_no_search(self):
        line.upload("a.csv", CSV)
        with mock.patch.object(line, "quick_look", return_value=look(facts=[], crawl={"pages": []})), mock.patch.object(makers, "search") as search:
            self.run_line("quick")
            self.run_line("deep")
        search.assert_not_called()
        self.assertEqual((line.overview("low")["counts"]["low"], line.overview("low")["ready"]), (1, 0))

    def test_limits_and_lost_internet_wait_and_failures_are_kept(self):
        line.upload("a.csv", CSV)
        row = line.overview("working")["leads"][0]["id"]
        self.online.return_value = False
        with mock.patch.object(line, "quick_look", side_effect=fu.FollowupError("could not open")):
            self.run_line("quick")
            self.assertEqual((line._row(row)["status"], line.overview()["paused"]["why"]), ("queued", "There is no internet connection."))
            self.assertIsNone(line._claim("quick"))
            self.reset()
            self.online.return_value = True
            self.run_line("quick")                                            # tried twice, then left for the owner
        self.assertEqual((line._row(row)["status"], line.overview()["counts"]["problem"]), ("problem", 1))
        line._store(row, status="deep", data={"look": look(), "crawl": {}})
        with mock.patch.object(makers, "search", side_effect=line.hunter.CodexUnavailable("Codex has reached your ChatGPT plan's usage limit for now.")):
            self.run_line("deep")
        self.assertEqual(line._row(row)["status"], "deep")
        self.assertGreater(line.PAUSE["until"], time.time())
        line.stop()
        line.PAUSE["until"] = 0
        self.assertIsNone(line._claim("deep"))
        line._store(row, status="searching")
        line.resume()                                                         # Harvey was closed in the middle
        self.assertEqual(line._row(row)["status"], "deep")

    def test_a_failed_sheet_keeps_the_lead(self):
        line.upload("a.csv", CSV)
        row = line.overview("working")["leads"][0]["id"]
        line._store(row, status="deep", data={"look": look(), "crawl": {}})
        with mock.patch.object(makers, "search", return_value=self.deep_answer()) as search, mock.patch.object(fu, "sheet_form", side_effect=fu.FollowupError("no sheet")):
            self.run_line("deep")
            self.assertIn("no sheet", line.details(row)["note"])
            line.retry()
            self.run_line("deep")
        self.assertEqual(search.call_count, 1)                                # what was found is not searched again


if __name__ == "__main__":
    unittest.main()
