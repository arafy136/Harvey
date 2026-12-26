"""Drafted answers, Google Calendar, invoices, the score check, goals and the sales voice commands."""

import json
import shutil
import subprocess
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from app.db import database
from app.db.schema import initialize_database
from app.services import (agent_llm, calendar_service as calendar, deal_service as deals, followup_service as fu, goal_service as goals, inbox_service as inbox,
                          invoice_service as invoices, lead_finder as finder, reply_writer as writer, score_check, voice_commands as voice, voice_sales)

Error = fu.FollowupError
ago = lambda hours: fu._iso(fu._now() - timedelta(hours=hours))


class SalesDay(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1])
        self.original = database.DATABASE_PATH
        database.DATABASE_PATH = Path(self.temp.name) / "test.db"
        initialize_database()
        self.addCleanup(mock.patch.stopall)
        mock.patch.object(fu, "write_back").start()
        self.keys = {}
        mock.patch.multiple(calendar.keyring, get_password=lambda s, a: self.keys.get((s, a)), set_password=lambda s, a, v: self.keys.__setitem__((s, a), v), delete_password=lambda s, a: self.keys.pop((s, a))).start()
        self.ai = mock.patch.object(agent_llm, "ask_json", side_effect=agent_llm.BrainError("off")).start()
        self.box = fu._db("INSERT INTO followup_mailboxes (address, sender_name, imap_host, smtp_host) VALUES ('me@agency.com', 'Me', 'x', 'x')")
        self.lead = self.add_lead("sue@bakery.com", "Sun Bakery", "Sue Lopez")
        calendar.OFFER.update(at=None, times=[])
        writer.JOB.update(running=False, seen=None, at=0.0, until=0.0)
        finder.JOB.update(running=False, step="", stop=False)

    def tearDown(self):
        database.DATABASE_PATH = self.original
        self.temp.cleanup()

    def add_lead(self, email, company, name="", **more):
        fields = {"email": email, "company": company, "name": name, "state": "waiting", "first_sent_at": ago(400), **more}
        return fu._db(f"INSERT INTO followup_leads ({', '.join(fields)}) VALUES ({', '.join('?' * len(fields))})", tuple(fields.values()))

    def mail(self, side, text, hours, who="sue@bakery.com"):
        uid = fu._db("SELECT COUNT(*) AS n FROM inbox_messages", (), "one")["n"] + 1
        ends = ("me@agency.com", [who]) if side == "us" else (who, ["me@agency.com"])
        fu._db("""INSERT INTO inbox_messages (mailbox_id, folder, valid, uid, side, message_id, subject, from_name, from_address, to_json, at, text)
                  VALUES (?, 'x', '1', ?, ?, ?, 'Your website', '', ?, ?, ?, ?)""", (self.box, uid, side, f"<{uid}@x>", ends[0], json.dumps(ends[1]), ago(hours), text))
        return f"<{uid}@x>"

    def talk(self, text="Sounds good. How much is a website?"):
        self.mail("us", "Hello", 50)
        return self.mail("them", text, 5)

    def prices(self, **more):
        rules = deals.rules()
        rules["prices"] = [{"service": "Business website", "unit": "project", "price": 1000}, {"service": "SEO", "unit": "month", "price": 200}]
        rules.pop("id")
        deals.save_rules(rules | more)

    # ------------------------------------------------------------ drafted answers

    def test_a_draft_uses_only_what_harvey_knows(self):
        self.talk()
        self.prices()
        key = f"lead:{self.lead}"
        self.ai.side_effect = [{"reply": "Hi Sue, a website is USD 750 and we built https://fake.com for others."}, {"reply": "Hi Sue,\n\nA business website is USD 1,000. Could we have a 15 minute call? [add: two times]", "missing": ["Two times"]}]
        made = writer.write(None, key)
        self.assertIn("1,000", made["text"])
        self.assertEqual(made["missing"], ["Two times"])
        self.assertIn("750", self.ai.call_args.args[0])         # the second try was told what was wrong
        self.assertNotIn("discount", str(self.ai.call_args.args[1]).lower())
        self.assertTrue(inbox.overview()["conversations"][0]["draft"])
        opened = inbox.open_conversation(None, key)["reply"]
        self.assertEqual(opened["draft"]["text"], made["text"])
        with self.assertRaisesRegex(Error, "add"):
            inbox.reply(None, key, made["text"], opened["answers"])
        self.mail("them", "One more question.", 1)              # a newer email makes the draft old
        self.assertIsNone(inbox.open_conversation(None, key)["reply"]["draft"])

    def test_a_draft_with_invented_facts_is_not_kept(self):
        self.talk()
        for bad in ("It costs USD 5,000 in all.", "You get 20% off this week, a discount for you.", "Write to boss@other.com please."):
            self.ai.side_effect = None
            self.ai.return_value = {"reply": f"Hi Sue, thanks for writing. {bad}"}
            with self.assertRaises(Error):
                writer.write(None, f"lead:{self.lead}")
        self.assertEqual(writer.ready(), {})

    def test_new_replies_get_a_draft_once(self):
        self.talk()
        self.ai.side_effect = None
        self.ai.return_value = {"reply": "Hi Sue,\n\nThank you for your answer. What time suits you for a call?"}
        self.assertEqual((writer.run(), writer.run()), (1, 0))
        self.assertEqual(self.ai.call_count, 1)
        writer.automatic(False)
        with mock.patch.object(writer.threading, "Thread") as thread:
            writer.schedule()
        thread.assert_not_called()

    def test_without_an_ai_the_drafts_wait(self):
        self.talk()
        self.assertEqual(writer.run(), 0)
        self.assertEqual(len(writer.waiting()), 1)
        self.assertGreater(writer.JOB["until"], 0)

    # ------------------------------------------------------------ calendar

    def google(self, busy=()):
        self.keys[(calendar.SECRET, "link")] = json.dumps({"url": "x", "key": "k"})
        self.asked = []

        def call(payload, link=None):
            self.asked.append(payload)
            return {"busy": [{"start": a, "end": b} for a, b in busy], "ok": True, "meet": "https://meet.google.com/abc", "link": "https://evil.com"}
        mock.patch.object(calendar, "_call", call).start()

    def test_free_times_leave_out_what_is_taken(self):
        day = date.today() + timedelta(days=3)
        calendar.set_hours(10, 14, range(7))
        local = lambda h, m=0: datetime(day.year, day.month, day.day, h, m).astimezone(timezone.utc)
        self.google([(local(11).isoformat(), local(12, 15).isoformat())])
        other = self.add_lead("bob@shop.com", "Bob Shop")
        fu.set_meeting(other, fu._iso(local(13)))
        self.assertEqual([calendar._moment(t) for t in calendar.free(day)], [local(10), local(10, 30), local(12, 30), local(13, 30)])
        self.assertEqual([calendar._moment(t) for t in calendar.free(day, 1, 60)], [local(10)])

    def test_booking_moving_and_cancelling_one_event(self):
        self.google()
        at = (datetime.now(timezone.utc) + timedelta(days=2)).replace(microsecond=0, second=0, minute=0)
        booked = calendar.book(self.lead, at.isoformat(), 30, note="private note")
        self.assertEqual((booked["meet"], booked["link"], booked["invited"]), ("https://meet.google.com/abc", "", False))
        first = self.asked[-1]
        self.assertEqual((first["guest"], first["notes"]), ("", "private note"))
        moved = calendar.book(self.lead, (at + timedelta(hours=2)).isoformat(), 30, invite=True, note="private note")
        self.assertEqual((self.asked[-1]["id"], self.asked[-1]["guest"], self.asked[-1]["notes"]), (first["id"], "sue@bakery.com", ""))
        self.assertTrue(moved["booked"])
        page = deals.meetings()
        self.assertEqual((page["meetings"][0]["event"]["meet"], page["left"]), ("https://meet.google.com/abc", []))
        fu.set_meeting(self.lead, "")                          # cancelled on another page: the event is still in Google
        self.assertEqual(len(deals.meetings()["left"]), 1)
        calendar.cancel(self.lead)
        self.assertEqual((self.asked[-1]["action"], self.asked[-1]["tell"], calendar.events()), ("cancel", True, {}))

    def test_a_taken_time_is_refused(self):
        at = datetime.now(timezone.utc) + timedelta(days=2)
        self.google([((at - timedelta(minutes=10)).isoformat(), (at + timedelta(minutes=10)).isoformat())])
        with self.assertRaisesRegex(Error, "not free"):
            calendar.book(self.lead, at.isoformat())
        with self.assertRaisesRegex(Error, "passed"):
            calendar.book(self.lead, ago(3).replace(" ", "T") + "Z")

    @unittest.skipUnless(shutil.which("node"), "Node is not installed")
    def test_the_google_script_itself(self):
        fake = """
const store = {}; let calls = [];
const Calendar = { Calendars: { get: () => ({ id: "me@gmail.com" }) }, Events: {
  get: (c, id) => { if (!store[id]) throw new Error("Not Found"); return store[id]; },
  insert: (e, c, how) => { calls.push(["insert", how.sendUpdates]); return store[e.id] = { ...e, hangoutLink: "https://meet.google.com/x", conferenceData: {} }; },
  patch: (e, c, id, how) => { calls.push(["patch", how.sendUpdates, !!e.conferenceData]); return Object.assign(store[id], e); },
  remove: (c, id, how) => { calls.push(["remove", how.sendUpdates]); if (!store[id]) throw new Error("Resource has been deleted"); delete store[id]; },
  list: () => ({ items: [{ id: "a", start: { dateTime: "2027-01-05T10:00:00+05:00" }, end: { dateTime: "2027-01-05T11:00:00+05:00" } }, { id: "b", transparency: "transparent", start: {}, end: {} }, { id: "mine", start: {}, end: {} }] }) } };
const Utilities = { sleep: () => {} }, ContentService = { MimeType: {}, createTextOutput: (t) => ({ setMimeType: () => t }) };
"""
        run = """
const ask = (body) => JSON.parse(doPost({ postData: { contents: JSON.stringify({ key: "__KEY__", ...body }) } }));
const id = "hv" + "a".repeat(32), call = { action: "book", id, title: "T", start: "s", end: "e", guest: "" };
console.log(JSON.stringify([ask({ key: "no" }), ask({ action: "hello" }), ask({ action: "busy", from: "", to: "", but: "mine" }), ask(call), ask({ ...call, guest: "a@b.c" }), ask({ ...call, id: "someoneelse" }), ask({ action: "cancel", id, tell: true }), ask({ action: "cancel", id, tell: false }), calls]));
"""
        path = Path(self.temp.name) / "s.js"
        path.write_text(fake + calendar.SCRIPT + run, encoding="utf-8")
        out = json.loads(subprocess.run(["node", str(path)], capture_output=True, text=True, check=True).stdout)
        self.assertEqual(out[0], {"error": "wrong key"})
        self.assertEqual(out[1], {"account": "me@gmail.com"})
        self.assertEqual(out[2], {"busy": [{"start": "2027-01-05T05:00:00.000Z", "end": "2027-01-05T06:00:00.000Z"}]})
        self.assertEqual(out[3]["meet"], "https://meet.google.com/x")
        self.assertEqual(out[5], {"error": "not an event of Harvey"})
        self.assertEqual(out[6:8], [{"ok": True}, {"ok": True}])
        self.assertEqual(out[8], [["insert", "none"], ["patch", "all", False], ["remove", "all"], ["remove", "none"]])

    # ------------------------------------------------------------ invoices

    def won(self):
        self.prices(pay_to="Bank: test account")
        p = deals.save_proposal({"lead_id": self.lead, "title": "New website", "discount": 10, "items": [{"service": "Business website", "unit": "project", "price": 1000}, {"service": "SEO", "unit": "month", "price": 200}]})
        deals.set_status(p["id"], "sent")
        return deals.set_status(p["id"], "accepted")

    def test_upfront_then_the_rest(self):
        p, today = self.won(), date.today().isoformat()
        self.assertEqual([(x[0][:5], x[2]) for x in invoices.overview()["ready"][0]["parts"]], [("upfro", 270), ("full", 900), ("month", 200)])
        i = invoices.from_proposal(p["id"], "upfront")
        with self.assertRaises(Error):
            invoices.from_proposal(p["id"], "upfront")
        with self.assertRaises(Error):
            invoices.pay(i["id"], 270, today)                   # not sent yet
        invoices.set_status(i["id"], "sent")
        with self.assertRaises(Error):
            invoices.pay(i["id"], 271, today)
        with self.assertRaises(Error):
            invoices.pay(i["id"], 10, (date.today() + timedelta(days=2)).isoformat())
        self.assertEqual(invoices.pay(i["id"], 100, today, "Wise")["state"], "part")
        self.assertEqual(invoices.pay(i["id"], 170, today)["state"], "paid")
        steps = lambda: {t["title"]: t["status"] for t in fu._db("SELECT title, status FROM onboarding_tasks", (), "all")}
        self.assertEqual((steps()["Upfront payment received"], steps()["Final payment received"]), ("completed", "todo"))
        rest = invoices.from_proposal(p["id"], "rest")
        self.assertEqual(rest["total"], 630)
        invoices.set_status(rest["id"], "sent")
        invoices.pay(rest["id"], 630, today)
        self.assertEqual(steps()["Final payment received"], "completed")
        self.assertEqual(invoices.overview()["sums"], [{"currency": "USD", "open": 0, "late": 0, "month": 900}])

    def test_the_whole_invoice_adds_up_and_a_late_one_is_a_reminder(self):
        i = invoices.from_proposal(self.won()["id"], "full")
        self.assertEqual(sum(x["price"] * x["qty"] for x in i["items"]), i["total"])
        page = invoices.as_html(i["id"])
        for part in (i["number"], "Bank: test account", "-USD 100", "USD 900"):
            self.assertIn(part, page)
        invoices.set_status(i["id"], "sent")
        fu._db("UPDATE invoices SET due = '2026-01-01'")
        self.assertEqual(invoices.invoice(i["id"])["state"], "late")
        self.assertIn("reminder", invoices.as_text(i["id"]))
        self.assertIn("Late invoice", [t["what"] for t in goals.focus()])
        with self.assertRaises(Error):
            invoices.delete(i["id"])
        invoices.set_status(i["id"], "void")
        self.assertEqual(invoices.overview()["ready"][0]["parts"][0][0], "upfront")

    def test_a_number_is_never_used_twice(self):
        make = lambda: invoices.create({"company": "X", "items": [{"service": "Logo", "price": 50}], "days": 7})
        first = make()
        invoices.delete(first["id"])
        self.assertNotEqual(make()["number"], first["number"])

    # ------------------------------------------------------------ does the score work

    def test_the_check_waits_for_enough_leads_and_then_compares(self):
        self.assertIn("Too early", score_check.check()["verdict"])
        for n in range(100):
            high, replied = n < 50, n < 15 or n == 60
            lead = self.add_lead(f"a{n}@b{n}.com", f"C{n}", state="replied" if replied else "waiting")
            fu._db("INSERT INTO scored_leads (day, email, company, status, score, lead_id, data) VALUES ('x', ?, ?, 'done', ?, ?, ?)", (f"a{n}@b{n}.com", f"C{n}", 90 if high else 77, lead, json.dumps({"result": {"parts": [["Email", 20 if replied else 10, 20, "", ""]]}})))
        fresh = self.add_lead("new@new.com", "New", first_sent_at=ago(5))
        found = score_check.check()
        self.assertIn("It works", found["verdict"])
        rows = {g["key"]: (g["emailed"], g["replied"]) for g in found["groups"]}
        self.assertEqual((rows["high"], rows["pass"], rows["none"], found["resting"]), ((50, 15), (50, 1), (1, 0), 1))
        self.assertEqual(found["parts"], [{"name": "Email", "replied": 100, "silent": 50}])
        self.assertTrue(fresh)

    # ------------------------------------------------------------ goals

    def business(self, n, status="waiting"):
        return fu._db("INSERT INTO found_leads (key, kind, source, status, company, website, place, trade) VALUES (?, 'business', 'map', ?, ?, ?, 'Austin, Texas, USA', 'Restaurants')", (f"site:r{n}.com", status, f"R{n}", f"https://r{n}.com"))

    def test_a_goal_searches_checks_and_ends_when_it_is_reached(self):
        self.ai.side_effect = None
        self.ai.return_value = {"steps": [{"kind": "find_leads", "count": 2, "trades": ["restaurants", "nonsense"], "places": ["Austin, Texas, USA"]}, {"kind": "send_emails"}, {"kind": "focus_list"}], "cannot": "Harvey does not send them."}
        search = mock.patch.object(finder, "search_map", side_effect=lambda place, trade: [self.business(n) for n in range(3)] and 3).start()

        def score(name, rows, start=True, keep_known=True):
            return [(fu._db("INSERT INTO scored_leads (day, file, company, status) VALUES ('x', ?, ?, 'queued')", (name, r["company"])), "") for r in rows]
        mock.patch.object(finder.line, "add_rows", side_effect=score).start()
        g = goals.add("Find 2 restaurants in Austin and email them")["id"]
        goals.advance(g)
        self.assertEqual([(s["kind"], s["want"]) for s in goals.view(g)["steps"]], [("find_leads", 2), ("focus_list", 0)])
        goals.advance(g)
        search.assert_called_once_with("Austin, Texas, USA", "restaurants")
        goals.advance(g)
        self.assertIn("Sent 3", goals.view(g)["steps"][0]["note"])
        goals.advance(g)
        self.assertIn("Checking 3", goals.view(g)["steps"][0]["note"])
        fu._db("UPDATE scored_leads SET status = 'done', updated_at = datetime('now', '+1 minute'), score = CASE company WHEN 'R0' THEN 40 ELSE 80 END")
        goals.advance(g)
        goals.advance(g)
        done = goals.view(g)
        self.assertEqual((done["status"], done["steps"][0]["have"], done["note"]), ("done", 2, "Harvey does not send them."))

    def test_a_goal_moves_on_when_the_automatic_search_used_its_limit(self):
        self.business(1)
        g = goals.add("Find 5 restaurants in Austin, Texas, USA")["id"]
        goals.advance(g)
        fed = mock.patch.object(finder, "feed", return_value=1).start()
        limit = finder.settings()["daily_goal"]
        with mock.patch.object(finder, "sent_today", return_value=limit):
            goals.advance(g)
        self.assertEqual(fed.call_count, 1)
        with mock.patch.object(finder, "sent_today", return_value=limit + goals.EXTRA):
            goals.advance(g)
        self.assertEqual(fed.call_count, 1)
        self.assertIn("tomorrow", goals.view(g)["steps"][0]["note"])

    def test_a_goal_that_cannot_go_on_says_so(self):
        mock.patch.object(finder, "search_map", return_value=0).start()
        mock.patch.object(finder, "search_web", return_value=0).start()
        g = goals.add("Find 5 restaurants in Austin")["id"]     # no AI: planned by its words
        for _ in range(4):
            goals.advance(g)
        self.assertEqual((goals.view(g)["status"], goals.view(g)["steps"][0]["status"]), ("stuck", "stuck"))
        self.assertIn("Found 0 of 5", goals.view(g)["steps"][0]["note"])
        odd = goals.add("Paint my house blue please")["id"]
        goals.advance(odd)
        self.assertEqual(goals.view(odd)["status"], "stuck")

    def test_plans_by_words(self):
        kinds = lambda text: [s["kind"] for s in goals._by_words(text)]
        self.assertEqual(kinds("Find 10 restaurants in New York without a website"), ["find_no_website"])
        self.assertEqual(kinds("find me the recent branding leads from freelancer jobs"), ["find_requests"])
        self.assertEqual(kinds("Review our pipeline and tell me which leads to focus on this week"), ["focus_list"])
        self.assertEqual(goals._by_words("Find 25 dentists in Leeds")[0], {"kind": "find_leads", "count": 25, "trades": ["dentists"], "places": ["Leeds"]})

    # ------------------------------------------------------------ voice

    def owner(self):
        from app.core import focus
        focus.update(visible_pages=["home", *voice_sales.PAGES])
        return fu._db("INSERT INTO users (email, display_name, password_hash, role) VALUES ('o@o.com', 'O', 'x', 'admin')")

    def test_the_owner_can_ask_by_voice_and_staff_cannot(self):
        me = self.owner()
        self.talk()
        say = lambda text, who=me: voice.instant(text, who)
        self.assertIn("1 reply waiting", say("How many replies do I have?")["say"])
        self.assertIn("No meeting", say("any meetings today")["say"])
        self.assertEqual(say("open my leads")["action"], {"type": "open_page", "page": "sheet-leads"})
        self.assertEqual(say("invoices kholo")["action"]["page"], "invoices")
        self.assertIn("thing", say("what should I do today")["say"])
        with mock.patch.object(finder, "start") as start:
            self.assertEqual(say("find dentists in Leeds")["action"]["page"], "lead-finder")
            start.assert_called_once_with("Leeds", "dentists")
        self.assertEqual(say("new goal: find ten dentists in Leeds")["action"]["page"], "goals")
        self.assertIsNone(voice.instant("how many replies do I have", 999))
        self.assertNotIn("reply", voice._context(False))
        self.assertIsNone(say("tell me a joke"))

    def test_a_spoken_meeting_is_only_filled_in(self):
        me = self.owner()
        found = voice.instant("book a meeting with sun bakery tomorrow at 3 pm", me)
        tomorrow = (date.today() + timedelta(days=1)).isoformat()
        self.assertEqual(found["action"]["fill"], {"lead_id": self.lead, "at": f"{tomorrow}T15:00"})
        self.assertFalse(deals.meetings()["meetings"])
        self.assertEqual(voice.instant("make a proposal for sue lopez", me)["action"]["fill"], {"lead_id": self.lead})
        self.assertIn("no lead", voice.instant("book a call with qwertz tomorrow at 3 pm", me)["say"])
        now = datetime(2026, 12, 26, 12)                       # a Saturday
        self.assertEqual(voice_sales.when("monday at 10 am", now), datetime(2026, 12, 28, 10))
        self.assertEqual(voice_sales.when("kal teen baje", now), datetime(2026, 12, 27, 15))
        self.assertIsNone(voice_sales.when("sometime tomorrow", now))


if __name__ == "__main__":
    unittest.main()
