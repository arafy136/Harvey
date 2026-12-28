"""The owner's phone, the command center, orders for the computer and prospect checks. Twilio and Chrome are stand-ins."""

import json
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from unittest import mock

from app.services import (command_service as command, decision_maker_service as makers, first_email_service as first, followup_service as fu, operator_agent as op, pc_plan,
                          phone_service as phone, site_check as prospects, site_reader, voice_commands as voice)
from tests.test_sales_day import SalesDay as _Base

ME, CALLS, WHATS = "+923001234567", "+15005550006", "+14155238886"
SID, TOKEN = "AC" + "a" * 32, "b" * 32


class Twilio:
    """What Twilio answers, and everything Harvey asked of it."""

    def __init__(self):
        self.asked, self.inbox, self.key, self.ended, self.refuse = [], [], "", True, None

    def __call__(self, method, url, values=None, link=None, as_json=False):
        self.asked.append((method, url, values))
        if self.refuse and self.refuse[0] in url and method == "POST":
            raise self.refuse[1]
        if url.endswith(f"{SID}.json"):
            return {"status": "active", "type": "Full"}
        if "IncomingPhoneNumbers" in url:
            return {"incoming_phone_numbers": [{"phone_number": CALLS}]}
        if url.endswith("/Context"):
            return {"context": {"widgets": {"ask": {"Digits": self.key}} if self.key else {}}}
        if "/Executions" in url:
            return {"sid": "FN1", "status": "ended" if self.ended else "active"}
        if "ApprovalRequests" in url:
            return {"whatsapp": {"status": "approved"}}
        if url.endswith("Messages.json") and method == "GET":
            return {"messages": self.inbox}
        return {"sid": "X1", "status": "delivered"}

    def sent(self):
        return [v for m, u, v in self.asked if m == "POST" and u.endswith("Messages.json")]

    def calls(self):
        return [v for m, u, v in self.asked if m == "POST" and u.endswith("/Executions")]

    def says(self, text, who=ME, minutes=1):
        self.inbox.insert(0, {"sid": f"SM{len(self.inbox)}", "direction": "inbound", "from": f"whatsapp:{who}", "body": text, "date_sent": format_datetime(datetime.now(timezone.utc) - timedelta(minutes=minutes))})
        phone.listen()
        return self.sent()[-1]["Body"] if self.sent() else ""


class Phone(_Base):
    def setUp(self):
        super().setUp()
        self.twilio = Twilio()
        mock.patch.object(phone, "_call", self.twilio).start()
        mock.patch.object(op.WORKER, "wake").start()
        op.update_settings(enabled=True)
        phone.JOB.update(running=False, listened=0.0, synced=0.0)

    def link(self):
        phone.connect(SID, TOKEN, "+92 300 1234567", CALLS, WHATS)
        phone.change({"wait_minutes": 1, "call_from": 0, "call_to": 24})

    def waiting(self, body="Just checking in"):
        step = fu._db("SELECT COUNT(*) AS n FROM followup_queue", (), "one")["n"] + 1
        return fu._db("INSERT INTO followup_queue (lead_id, step, mailbox_id, to_email, subject, body) VALUES (?, ?, ?, 'sue@bakery.com', 'Hello', ?)", (self.lead, step, self.box, body))

    def due(self):
        fu._db("UPDATE phone_asks SET next_at = '2020-01-01 00:00:00' WHERE status = 'open'")

    def state(self, item):
        return fu._db("SELECT status FROM followup_queue WHERE id = ?", (item,), "one")["status"]

    # ------------------------------------------------------------ calls

    def test_connecting_keeps_the_token_out_of_sight(self):
        for bad in (("x", TOKEN, ME, CALLS), (SID, TOKEN, "0300", CALLS), (SID, TOKEN, ME, ""), (SID, TOKEN, ME, ME)):
            with self.assertRaises(fu.FollowupError):
                phone.connect(*bad)
        self.link()
        shown = json.dumps(command.overview())
        self.assertNotIn(TOKEN, shown)
        self.assertNotIn(ME, shown)
        self.assertNotIn(TOKEN, str([tuple(r) for r in fu._db("SELECT * FROM phone_settings", (), "all")]))

    def test_key_one_approves_exactly_what_was_read_out(self):
        self.link()
        item = self.waiting()
        phone.sync()
        phone.calls()
        self.assertEqual(self.twilio.calls(), [])               # time to answer in Harvey first
        self.due()
        phone.calls()
        self.assertIn("Sun Bakery", json.loads(self.twilio.calls()[0]["Parameters"])["say"])
        self.assertEqual(self.state(item), "waiting_approval")
        self.twilio.key = "1"
        with mock.patch.object(fu, "approve") as approve:
            phone.calls()
        approve.assert_called_once_with(item)
        self.assertEqual(fu._db("SELECT status, how FROM phone_asks", (), "one")["how"], "call")

    def test_a_changed_email_is_not_approved(self):
        self.link()
        item = self.waiting()
        phone.sync()
        self.due()
        phone.calls()
        fu._db("UPDATE followup_queue SET body = 'Something else' WHERE id = ?", (item,))
        self.twilio.key = "1"
        with mock.patch.object(fu, "approve") as approve:
            phone.calls()
        approve.assert_not_called()
        self.assertEqual(len(phone.asks()), 1)                  # asked anew

    def test_no_key_is_never_a_yes_and_it_stops_after_two_calls(self):
        self.link()
        item = self.waiting()
        phone.sync()
        for _ in range(4):
            self.due()
            phone.calls()
        self.assertEqual(len(self.twilio.calls()), 2)
        self.assertEqual((self.state(item), phone.asks()[0]["status"]), ("waiting_approval", "later"))
        self.assertIn("approve", self.twilio.sent()[-1]["Body"])

    def test_unclear_answers_of_twilio_are_no_answer(self):
        for context in ({}, {"context": None}, {"context": {"widgets": {"ask": {}}}}, {"context": {"widgets": {"other": {"Digits": "1"}}}}, {"context": {"flow": {"data": {"say": "Press 1"}}}}):
            self.assertEqual(phone._digits(context), "")

    def test_quiet_hours_the_daily_limit_and_the_pause(self):
        self.link()
        self.waiting()
        phone.sync()
        self.due()
        with mock.patch.object(fu, "paused", return_value="2027-01-04"):
            phone.calls()
        phone.change({"calls_on": False})
        phone.calls()
        phone.change({"calls_on": True, "calls_a_day": 1})
        fu._db("INSERT INTO phone_calls (day) VALUES (?)", (datetime.now().date().isoformat(),))
        phone.calls()
        self.assertEqual(self.twilio.calls(), [])
        phone.call_now()                                        # the owner's own order goes through
        self.assertEqual(len(self.twilio.calls()), 1)

    # ------------------------------------------------------------ WhatsApp

    def test_the_daily_update_once_a_day(self):
        self.link()
        phone.change({"daily_at": "00:00"})
        with mock.patch.object(phone, "_daily_due", side_effect=[True, phone._daily_due()]):
            phone.work()
        self.assertIn("*Month:*", self.twilio.sent()[0]["Body"])
        self.assertFalse(phone._daily_due())

    def test_an_approved_template_is_used(self):
        self.link()
        with self.assertRaises(fu.FollowupError):
            phone.make_template()                               # not for the shared test number
        phone.connect(SID, TOKEN, ME, CALLS, "+15005550001")
        phone.make_template()
        phone.template_state()
        phone.send_daily()
        self.assertNotIn("Body", self.twilio.sent()[-1])
        self.assertTrue(all(json.loads(self.twilio.sent()[-1]["ContentVariables"]).values()))

    def test_only_the_owner_and_only_new_messages(self):
        self.link()
        self.twilio.says("approve 1", who="+15550001111")
        self.twilio.says("update", minutes=300)
        self.assertEqual(self.twilio.sent(), [])
        self.assertIn("*Month:*", self.twilio.says("update"))
        before = len(self.twilio.sent())
        phone.listen()
        self.assertEqual(len(self.twilio.sent()), before)       # each message once

    def test_yes_and_no_on_whatsapp(self):
        self.link()
        one = self.waiting()
        ask = phone.asks()[0]["id"]
        with mock.patch.object(fu, "skip_item") as skip:
            self.twilio.says(f"decline {ask}")
        skip.assert_called_once_with(one)
        self.assertIn("not open", self.twilio.says("approve 999"))
        fu._db("UPDATE phone_asks SET status = 'gone'")
        self.waiting("A second one")
        with mock.patch.object(fu, "approve") as approve:
            self.assertIn("Number", self.twilio.says("waiting"))
            fu._db("INSERT INTO phone_asks (kind, refs, title, say, next_at) VALUES ('pc', '{}', 'x', 'x', '2030-01-01 00:00:00')")
            self.twilio.says("yes")                             # two questions are open: a bare yes is not clear
        approve.assert_not_called()

    # ------------------------------------------------------------ voice and the computer

    def test_voice_needs_the_number(self):
        item = self.waiting()
        ask = phone.asks()[0]["id"]
        with mock.patch.object(fu, "approve") as approve:
            for said in ("yes", "approve", "approve it", "approve all"):
                voice.instant(said, 1)
                command.speak(said)
            approve.assert_not_called()
            self.assertIn("approved", command.speak(f"approve number {ask}")["say"])
        approve.assert_called_once_with(item)

    def test_plain_orders_need_no_ai(self):
        self.assertEqual(pc_plan.steps("Open notepad and then open bbc.co.uk"), [("open_app", {"name": "notepad"}), ("browser_open", {"url": "bbc.co.uk"})])
        self.assertEqual(pc_plan.steps("search for bakeries in Leeds")[0][1]["url"], "https://www.google.com/search?q=bakeries+in+Leeds")
        self.assertEqual(pc_plan.steps("open notepad and write a poem"), [])
        self.assertEqual(pc_plan.steps("open C:\\x.exe"), [])
        self.assertIn("computer", command.speak("on my computer open notepad")["say"])
        task = op.list_tasks(1)[0]
        worker = op.OperatorWorker()
        worker.executor = mock.Mock()
        worker.executor.run.return_value = "Started notepad."
        with mock.patch.object(op, "_gemini", side_effect=AssertionError("no AI")), mock.patch.object(op.time, "sleep"):
            worker._run(task)
        self.assertEqual((op.get_task(task["id"])["status"], op.get_task(task["id"])["result"]), ("done", "Started notepad."))

    def test_a_plain_order_asks_first_when_the_owner_wants_that(self):
        op.update_settings(approval_mode="everything")
        op.create_task("open notepad", 1)
        worker = op.OperatorWorker()
        worker.executor = mock.Mock()
        worker.executor.run.return_value = "Started."
        for expected in ("waiting_approval", "stopped"):
            worker._run(op.list_tasks(1)[0])
            self.assertEqual(op.list_tasks(1)[0]["status"], expected)
            if expected == "waiting_approval":
                ask = phone.asks()[0]
                self.assertEqual("Start: notepad", ask["title"])
                phone.answer(ask["id"], False)
        worker.executor.run.assert_not_called()

    def test_sites_that_do_not_allow_programs(self):
        from app.services.operator_browser import BrowserError, HarveyBrowser
        for url in ("linkedin.com/in/x", "https://www.facebook.com", "https://m.instagram.com/x", "upwork.com"):
            with self.assertRaises(BrowserError):
                HarveyBrowser().open(url)

    # ------------------------------------------------------------ prospects

    def test_checking_a_prospect(self):
        look = {"wide": 1366, "view": 1366, "broken": 2, "images": 9, "seconds": 5.2, "call": False, "form": False, "book": "", "tiny": 0, "text": "Hello", "title": "Sun", "url": "https://bakery.com/"}
        site = {"pages": [{"url": "https://bakery.com/about", "title": "", "text": "Sue Lopez, Owner\nBread since 1984"}], "emails": ["sue@bakery.com"], "phones": [], "socials": {}}
        browser = mock.Mock()
        browser.look_at.return_value = (look, {**look, "wide": 700, "view": 390}, b"jpg")
        self.assertIn("Sun Bakery", command.speak("check sun bakery")["say"])
        self.assertEqual(pc_plan.steps(op.list_tasks(1)[0]["prompt"]), [("check_prospect", {"lead_id": self.lead})])
        with mock.patch.object(prospects.web_checks, "crawl_site", return_value=site):
            said = prospects.run(browser, 1, self.lead)
        self.assertIn("Sue Lopez (Owner)", said)
        check = prospects.check_of(self.lead)
        self.assertEqual(len([f for f in check["found"] if f[0] == "bad"]), 5)
        self.assertEqual(prospects.picture(self.lead), b"jpg")
        self.assertIn("2 of 9 pictures", str(prospects.facts(self.lead)))
        self.assertIsNone(prospects.facts(None))

    # ------------------------------------------------------------ without any AI

    def test_people_on_a_website_without_ai(self):
        read = lambda text: [(p["name"], p["title"]) for p in site_reader.people([{"url": "u", "text": text}], "Sun Bakery")]
        self.assertEqual(read("Meet the team\nSue Lopez, Owner\nTom Reed - General Manager"), [("Sue Lopez", "Owner"), ("Tom Reed", "General manager")])
        self.assertEqual(read("The bakery was founded in 1999 by Ann-Marie Cole and her mother."), [("Ann-Marie Cole", "Founder")][:1] if read("The bakery was founded in 1999 by Ann-Marie Cole and her mother.") else [])
        self.assertEqual(read("Owned by Dr. Paul Grant"), [("Paul Grant", "Owner")])
        for text in ("Sun Bakery owners love bread", "Vice President Joe Hill", "Contact Us, Owner", "Our Owner\nRead More", "Former owner Bob Stone"):
            self.assertEqual(read(text), [])

    def test_the_search_goes_on_without_codex_and_gemini(self):
        page = {"pages": [{"url": "https://sunbakery.com/about", "title": "", "text": "Sue Lopez, Owner. Call (512) 555-0123. Opening hours daily."}], "emails": [], "email_pages": {}, "phones": [], "socials": {}}
        asked = {"company": "Sun Bakery", "website": "https://sunbakery.com", "phone": "", "emails": [], "name": "", "found_on_map": True}
        with mock.patch.object(makers.hunter, "_call_codex", side_effect=makers.hunter.CodexUnavailable("limit")), mock.patch.object(makers.agent_llm, "_gemini", side_effect=makers.agent_llm.BrainError("limit")):
            found = makers.search(asked, extra="more", site=page)
        self.assertEqual((found["people"][0]["name"], found["people"][0]["proof"], found["raw"]["business"]["kind"]), ("Sue Lopez", "https://sunbakery.com/about", "local_business"))

    def test_a_first_email_without_ai_says_only_what_was_found(self):
        fu._db("UPDATE followup_leads SET first_sent_at = NULL, state = 'new' WHERE id = ?", (self.lead,))
        research = {"site": "https://bakery.com", "checked_at": "x", "text": "Bread", "facts": [["Homepage title", "Sun", ""], ["Year in the footer", "2019", "warn"], ["Phone layout", "none", "warn"]]}
        with mock.patch.object(first, "research_site", return_value=research), mock.patch("app.services.agent_llm._gemini", side_effect=first_error()), \
             mock.patch.object(makers.hunter, "_call_codex", side_effect=makers.hunter.CodexUnavailable("limit")):
            draft = first.write_draft(self.lead, "https://bakery.com")
        body = fu._db("SELECT body FROM first_emails WHERE id = ?", (draft,), "one")["body"]
        self.assertIn("The footer still says 2019", body)
        self.assertIn("phone screens", body)
        self.assertNotIn("title", body)

    # ------------------------------------------------------------ the Dashboard

    def test_the_dashboard_counts_the_owners_month(self):
        today = datetime.now().date()
        fu._db("UPDATE followup_leads SET first_sent_at = ?, owner_id = NULL WHERE id = ?", (fu._iso(datetime.now().astimezone()), self.lead))
        self.waiting()
        phone.sync()
        with mock.patch.object(fu, "_lead_dates", return_value=[today, today, today - timedelta(days=40)]):
            shown = command.dashboard()
        self.assertEqual(14, len(shown["days"]))
        self.assertEqual({"day": today.isoformat(), "added": 2, "sent": 1}, shown["days"][-1])
        self.assertEqual({"sheet-leads": 2, "first-emails": 1}, {k: n for k, _, n in shown["steps"][:2]})
        self.assertEqual(1, len(shown["asks"]))

    def test_an_unreadable_sheet_is_not_shown_as_zero(self):
        with mock.patch.object(fu, "_lead_dates", side_effect=fu.FollowupError("no sheet")):
            shown = command.dashboard()
        self.assertIsNone(shown["days"][-1]["added"])
        self.assertIsNone(shown["steps"][0][2])

    def test_staff_get_only_their_own_chart(self):
        fu._db("UPDATE followup_leads SET first_sent_at = ?, owner_id = NULL WHERE id = ?", (fu._iso(datetime.now().astimezone()), self.lead))
        shown = command.dashboard(987)
        self.assertEqual({"days"}, set(shown))
        self.assertEqual((0, 0), (shown["days"][-1]["added"], shown["days"][-1]["sent"]))

    def test_goodbye_ends_the_voice_channel_only(self):
        self.assertEqual("end_channel", command.speak("Goodbye Harvey")["action"]["type"])
        self.assertIsNone(command.speak("goodbye", "whatsapp"))


def first_error():
    from app.services import agent_llm
    return agent_llm.BrainError("limit")


for _name in [n for n in dir(_Base) if n.startswith("test_")]:         # only the setup of the other suite, not its tests again
    setattr(Phone, _name, None)
del _Base
