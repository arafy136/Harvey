import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app.db import database
from app.db.schema import initialize_database
from app.services import followup_service as fu, lead_finder as finder, lead_scoring_line as line, places_book

PLACE = [{"osm_type": "relation", "osm_id": 111257, "category": "boundary", "display_name": "Phoenix"}]
MAP = {"elements": [
    {"type": "node", "id": 1, "tags": {"name": "Sun Bakery", "website": "www.sunbakery.com", "phone": "+1 555"}},
    {"type": "node", "id": 2, "tags": {"name": "Sun Bakery 2", "website": "https://sunbakery.com/two"}},
    {"type": "way", "id": 3, "tags": {"name": "No Site Cafe", "contact:facebook": "https://facebook.com/nosite", "phone": "+1 556"}},
    {"type": "node", "id": 4, "tags": {"name": "Nothing Cafe"}},
    {"type": "node", "id": 5, "tags": {"name": "Old Lead", "website": "https://oldlead.com", "email": "old@lead.com"}},
    {"type": "node", "id": 6, "tags": {"name": "Bad <b>link</b>", "website": "javascript:alert(1)", "email": "a@badlink.com"}}]}


def release(ocid, title, end="2999-01-01T00:00:00Z", code="99999999"):
    return {"ocid": ocid, "id": ocid, "date": "2026-12-20T00:00:00Z", "buyer": {"name": "Leeds Council"}, "parties": [{"roles": ["buyer"], "contactPoint": {"email": "Buy@leeds.gov.uk"}, "address": {"locality": "Leeds"}}],
            "tender": {"title": title, "description": "x", "classification": {"id": code}, "value": {"amount": 20000, "currency": "GBP"}, "tenderPeriod": {"endDate": end}}}


class FinderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1])
        self.original = database.DATABASE_PATH
        database.DATABASE_PATH = Path(self.temp.name) / "test.db"
        initialize_database()
        self.addCleanup(mock.patch.stopall)
        fu.LEADS_CACHE.clear()
        fu._db("INSERT INTO followup_leads (email, company, sheet_row) VALUES ('old@lead.com', 'Old Lead', 2)")
        mock.patch.object(fu, "all_leads", return_value={"leads": []}).start()
        mock.patch.object(line.threading, "Thread").start()
        mock.patch.object(finder.time, "sleep").start()
        self.asked = []
        self.answers = {"nominatim": PLACE, "overpass": MAP, "contractsfinder": {"releases": []}, "find-tender": {"releases": []}, "ted.europa": {"notices": []}, "algolia": {"hits": []}}
        mock.patch.object(finder, "_fetch", side_effect=self.fetch).start()
        finder.JOB.update(running=False, step="", stop=False)
        mock.patch.object(places_book, "BOOK", Path(self.temp.name) / "places.db").start()         # no business list and no web look-up here
        mock.patch.object(places_book, "_rows", side_effect=places_book.BookError("off in tests")).start()
        mock.patch.object(finder, "_box", return_value=(0, 0, 1, 1)).start()

    def tearDown(self):
        database.DATABASE_PATH = self.original
        self.temp.cleanup()

    def fetch(self, url, *_args, **_kwargs):
        self.asked.append(url)
        if "weworkremotely" in url:
            return b"<rss><channel><item><title>Acme: Web Designer</title><type>Contract</type><link>https://weworkremotely.com/x</link></item><item><title>Acme: Web Designer</title><type>Full-Time</type><link>https://weworkremotely.com/y</link></item></channel></rss>"
        answer = next(v for k, v in self.answers.items() if k in url)
        if isinstance(answer, Exception):
            raise answer
        return json.dumps(answer).encode()

    def found(self, where="1 = 1"):
        return [dict(r) for r in fu._db(f"SELECT * FROM found_leads WHERE {where} ORDER BY id", (), "all")]

    def test_a_map_search_keeps_one_row_per_website_and_only_reachable_businesses(self):
        self.assertEqual(finder.search_map("Phoenix, Arizona, USA", "cafes"), 4)
        rows = self.found()
        self.assertEqual([(r["company"], r["status"]) for r in rows], [("Sun Bakery", "waiting"), ("No Site Cafe", "no_website"), ("Old Lead", "waiting"), ("Bad link", "no_website")])
        self.assertEqual((rows[0]["website"], rows[1]["website"], rows[3]["website"]), ("https://www.sunbakery.com", "https://facebook.com/nosite", ""))
        self.assertTrue(rows[0]["link"].startswith("https://www.openstreetmap.org/node/1"))
        self.assertEqual(finder.search_map("Phoenix, Arizona, USA", "cafes"), 0)
        self.assertEqual(sum("nominatim" in u for u in self.asked), 1)       # the city is asked once

    def test_found_businesses_go_into_scoring_once_and_known_ones_do_not_count(self):
        finder.search_map("Phoenix, Arizona, USA", "cafes")
        self.assertEqual(finder.feed(10), 1)
        self.assertEqual([(r["company"], r["status"]) for r in self.found("status IN ('sent', 'known')")], [("Sun Bakery", "sent"), ("Old Lead", "known")])
        scored = [dict(r) for r in fu._db("SELECT company, file, status FROM scored_leads", (), "all")]
        self.assertEqual(scored, [{"company": "Sun Bakery", "file": "Found by Harvey", "status": "queued"}])
        self.assertEqual((finder.feed(10), finder.sent_today()), (0, 1))

    def test_a_website_that_is_gone_is_a_low_score_not_a_problem_for_the_owner(self):
        finder.search_map("Phoenix, Arizona, USA", "cafes")
        finder.feed(1)
        row = fu._db("SELECT id FROM scored_leads", (), "one")["id"]
        line._again(row, "queued", "https://x answered 404.")
        self.assertEqual(dict(fu._db("SELECT status, score, note FROM scored_leads", (), "one")), {"status": "done", "score": 0, "note": "Its website could not be checked: https://x answered 404."})

    def test_a_run_stops_at_the_daily_limit_and_automatic_runs_do_not_restart_a_stopped_line(self):
        finder.update(daily_goal=1, sources=["map"])
        line.stop()
        finder._run(auto=True)
        self.assertEqual((finder.sent_today(), line.state()["stopped"]), (1, 1))
        searches = len(self.asked)
        finder._run(auto=True)
        self.assertEqual((finder.sent_today(), len(self.asked)), (1, searches))

    def test_the_owners_own_order_goes_past_the_daily_limit(self):
        finder.update(daily_goal=1, sources=["map"])
        finder.search_map("Phoenix, Arizona, USA", "cafes")
        finder.feed(1)
        finder._save({"key": "site:new-cafe.com", "kind": "business", "source": "map", "status": "waiting", "company": "New Cafe", "website": "https://new-cafe.com", "phone": "", "email": "",
                      "place": "Phoenix, Arizona, USA", "trade": "Cafes", "link": ""})
        waiting = len(self.found("kind = 'business' AND status = 'waiting'"))
        self.assertGreater(waiting, 0)
        finder._run(auto=True)
        self.assertEqual(waiting, len(self.found("kind = 'business' AND status = 'waiting'")))
        finder._run()
        self.assertEqual([], self.found("kind = 'business' AND status = 'waiting'"))
        self.assertGreater(finder.sent_today(), 1)

    def test_many_ways_to_ask_for_leads(self):
        from app.services import voice_sales as sales
        for text in ("find leads", "can you please find me some leads", "start searching for leads", "Harvey, find new clients", "mere liye leads dhoondo", "leads find karo",
                     "I need more leads", "find 20 leads", "find me any leads", "start lead search", "run the lead finder", "generate leads", "naye leads chahiye"):
            self.assertEqual(("", ""), sales._lead_order(text), text)
        self.assertEqual(("Austin", "dentists"), sales._lead_order("can you find dentists in Austin"))
        self.assertEqual(("Austin", ""), sales._lead_order("find leads in austin please"))
        for text in ("how many leads", "open find leads", "show me the leads", "stop lead search", "which leads replied", "find the meeting in my calendar", "add a lead", "find my invoice"):
            self.assertIsNone(sales._lead_order(text), text)

    def test_requests_only_about_our_work_and_still_open(self):
        self.answers["contractsfinder"] = {"releases": [release("a", "New website for the museum"), release("b", "Road salt"), release("c", "Website", end="2020-01-01T00:00:00Z"), release("d", "Lot 4", code="72413000")]}
        self.answers["ted.europa"] = {"notices": [{"publication-number": "12-2026", "notice-title": {"deu": "Relaunch", "eng": "Website relaunch"}, "buyer-name": {"deu": ["AIT"]}, "publication-date": "2026-12-24+01:00"}]}
        self.answers["algolia"] = {"hits": [{"objectID": "5", "comment_text": "SEEKING FREELANCER | Web designer<p>mail me@acme.com", "author": "acme", "created_at": "2026-12-01"},
                                            {"objectID": "6", "comment_text": "SEEKING WORK | Web designer", "author": "bob"}, {"objectID": "7", "comment_text": "I saw a SEEKING FREELANCER web post", "author": "z"}]}
        problems = []
        now = finder.settings()
        now["sources"] = [s for s in now["sources"] if s != "freelancer"]
        self.assertEqual(finder.find_requests(now, problems), 5)
        self.assertEqual(problems, [])
        rows = {r["key"]: r for r in self.found()}
        self.assertEqual(set(rows), {"contracts:a", "contracts:d", "ted:12-2026", "hn:5", "wwr:https://weworkremotely.com/x"})
        self.assertEqual((rows["contracts:a"]["email"], rows["contracts:a"]["worth"], rows["contracts:a"]["deadline"]), ("buy@leeds.gov.uk", "GBP 20,000", "2999-01-01"))
        self.assertEqual((rows["ted:12-2026"]["title"], rows["hn:5"]["email"]), ("Website relaunch", "me@acme.com"))

    def test_one_broken_source_does_not_stop_the_others(self):
        self.answers["contractsfinder"] = fu.FollowupError("down")
        self.answers["algolia"] = ["unexpected"]
        problems = []
        self.assertEqual(finder.find_requests({"sources": ["contracts", "hn", "wwr"]}, problems), 1)
        self.assertEqual(len(problems), 2)

    def test_the_web_search_needs_a_real_website(self):
        answer = {"businesses": [{"company": "Good Cafe", "website": "https://goodcafe.com", "source": "https://list.test"}, {"company": "Only Facebook", "website": "https://facebook.com/x"}, "text"]}
        with mock.patch.object(finder.hunter, "_call_codex", return_value=(json.dumps(answer), [], [])):
            self.assertEqual(finder.search_web("Leeds, UK", "cafes"), 1)

    def test_every_search_is_a_new_city_and_trade(self):
        finder.update(places=["A town", "B town"], trades=["cafes", "hotels"])
        seen = []
        while target := finder._next_search("map", finder.settings()):
            seen.append(target)
            finder._searched("map", *target, 0)
        self.assertEqual((len(seen), len(set(seen)), seen[0][0] != seen[1][0]), (4, 4, True))

    def test_the_owner_adds_or_hides(self):
        finder.search_map("Phoenix, Arizona, USA", "cafes")
        site, cafe = self.found()[:2]
        with mock.patch.object(line, "sheet_values", side_effect=lambda v: v), mock.patch.object(fu, "add_lead") as add:
            finder.add(cafe["id"])
            self.assertEqual(add.call_args.args[0]["facebook"], "https://facebook.com/nosite")
            with self.assertRaises(fu.FollowupError):
                finder.add(cafe["id"])
        finder.hide(site["id"])
        self.assertEqual(finder.overview("added")["counts"], {"business": 1, "no_website": 1, "request": 0, "added": 1, "known": 0})

    def test_it_only_runs_by_itself_when_switched_on(self):
        with mock.patch.object(finder, "start") as start:
            finder.schedule()
            start.assert_not_called()
            finder.update(enabled=True)
            finder.schedule()
            start.assert_called_once_with(auto=True)
            fu._db("UPDATE lead_finder_state SET last_run_at = CURRENT_TIMESTAMP")
            finder.schedule()
            start.assert_called_once()


if __name__ == "__main__":
    unittest.main()
