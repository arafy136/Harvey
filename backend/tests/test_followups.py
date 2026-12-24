import json
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path
from unittest import mock

from app.db import database
from app.db.database import get_connection
from app.db.schema import initialize_database
from app.services import agent_service, followup_service as fu


def header(date, subject, frm, to, message_id, extra=""):
    return (f"Date: {format_datetime(date)}\r\nMessage-ID: {message_id}\r\nSubject: {subject}\r\n"
            f"From: {frm}\r\nTo: {to}\r\n{extra}\r\n").encode()


class FakeImap:
    """A tiny IMAP server: folders of raw header blocks, searched by TO / FROM / TEXT like Dovecot."""
    folders = {}
    appended = []

    def __init__(self, *args, **kwargs):
        self.current = None

    def login(self, user, password):
        return "OK", []

    def logout(self):
        return "BYE", []

    def list(self):
        return "OK", [b'(\\HasNoChildren) "." "INBOX"', b'(\\HasNoChildren \\Sent) "." "INBOX.Sent"',
                      b'(\\HasNoChildren \\Junk) "." "INBOX.spam"']

    def select(self, name, readonly=False):
        self.current = name.strip('"')
        return ("OK", []) if self.current in self.folders else ("NO", [])

    def search(self, charset, *criteria):
        key, value = criteria[0], criteria[1].strip('"').lower()
        if key == "HEADER":                         # HEADER Message-ID <id>
            wanted = criteria[2].strip('"').lower()
            ids = [str(i).encode() for i, raw in enumerate(self.folders[self.current], 1)
                   if f"\nmessage-id: {wanted}\r\n" in "\n" + raw.decode().lower()]
            return "OK", [b" ".join(ids)]
        if key == "SENTON":
            from email.utils import parsedate_to_datetime
            day = datetime.strptime(criteria[1], "%d-%b-%Y").date()
            ids = [str(i).encode() for i, raw in enumerate(self.folders[self.current], 1)
                   if parsedate_to_datetime(raw.decode().split("Date: ", 1)[1].split("\r\n", 1)[0]).astimezone().date() == day]
            return "OK", [b" ".join(ids)]
        ids = []
        for index, raw in enumerate(self.folders[self.current], 1):
            text = raw.decode().lower()
            field = {"TO": "\nto:", "FROM": "\nfrom:"}.get(key)
            line = next((l for l in ("\n" + text).split("\r\n") if field and l.lstrip("\n").startswith(field.strip())), "") if field else text
            if value in (line if field else text):
                ids.append(str(index).encode())
        return "OK", [b" ".join(ids)]

    def fetch(self, ids, fields):
        rows = []
        for i in ids.split(","):
            rows.append((b"1 (BODY[HEADER] {1}", self.folders[self.current][int(i) - 1]))
            rows.append(b")")
        return "OK", rows

    def status(self, folder, items):
        box = self.folders.get(folder.strip('"'))
        if box is None:
            return "NO", []
        return "OK", [f'"{folder}" (UIDNEXT {len(box) + 1} UIDVALIDITY 7)'.encode()]

    def uid(self, command, *args):              # a message's UID is its place in the folder, from 1
        if command == "SEARCH":
            low, high = args[-1].split(":")
            last = len(self.folders[self.current])
            high = last if high == "*" else min(int(high), last)
            return "OK", [b" ".join(str(i).encode() for i in range(int(low), high + 1))]
        return self.fetch(*args)

    def append(self, folder, flags, when, message):
        FakeImap.appended.append((folder, message))
        FakeImap.folders.setdefault(folder.strip('"'), []).append(message)     # the copy lands in Sent, like Dovecot
        return "OK", []


class FakeSmtp:
    sent = []

    def __init__(self, *args, **kwargs):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def login(self, user, password):
        pass

    def send_message(self, message):
        FakeSmtp.sent.append(message)
        return {}


class FollowupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1])
        self.original = database.DATABASE_PATH
        database.DATABASE_PATH = Path(self.temp.name) / "test.db"
        initialize_database()
        agent_service.ensure_builtin_team()
        self.secrets = {}
        mock.patch.object(fu.keyring, "get_password", side_effect=lambda s, k: self.secrets.get((s, k))).start()
        mock.patch.object(fu.keyring, "set_password", side_effect=lambda s, k, v: self.secrets.__setitem__((s, k), v)).start()
        mock.patch.object(fu.keyring, "delete_password", side_effect=lambda s, k: self.secrets.pop((s, k), None)).start()
        mock.patch.object(fu.imaplib, "IMAP4_SSL", FakeImap).start()
        mock.patch.object(fu.integration_service, "_test_cpanel_connection").start()
        mock.patch.object(fu.integration_service, "_open_smtp_connection", side_effect=lambda *a, **k: FakeSmtp()).start()
        mock.patch.object(fu, "_in_window", return_value=True).start()
        mock.patch.object(fu, "_signature_for", return_value=None).start()
        mock.patch.object(fu, "_autoconfig", return_value=None).start()
        self.addCleanup(mock.patch.stopall)
        FakeImap.appended, FakeSmtp.sent = [], []
        fu.TARGET_CACHE.clear()
        fu.GOAL_CACHE.clear()
        fu.LEADS_CACHE.clear()
        fu.WATCH.update(at=0, result=None)
        now = datetime.now(timezone.utc)
        me = "Ray Reid <ar@thenovatek.com>"
        FakeImap.folders = {
            "INBOX.Sent": [
                header(now - timedelta(hours=80), "Logo ideas for Bakery Co", me, "Anna Smith <anna@bakery.co>", "<a1@thenovatek.com>"),
                header(now - timedelta(hours=10), "Website for Rio", me, "tom@rio.com", "<r1@thenovatek.com>"),
                header(now - timedelta(hours=90), "Branding for Max", "Sarah Thompson <ar@thenovatek.com>", "max@max.io", "<m1@thenovatek.com>"),
                header(now - timedelta(hours=200), "Shop for Zed", me, "zed@zed.com", "<z1@thenovatek.com>"),
                header(now - timedelta(hours=150), "Re: Shop for Zed", me, "zed@zed.com", "<z2@thenovatek.com>"),
                header(now - timedelta(hours=100), "Re: Shop for Zed", me, "zed@zed.com", "<z3@thenovatek.com>"),
                header(now - timedelta(hours=75), "Re: Shop for Zed", me, "zed@zed.com", "<z4@thenovatek.com>"),
            ],
            "INBOX": [
                header(now - timedelta(hours=50), "Re: Branding for Max", "Max <max@max.io>", "ar@thenovatek.com", "<x@max.io>"),
                header(now - timedelta(hours=70), "Automatic reply: Logo ideas", "anna@bakery.co", "ar@thenovatek.com",
                       "<ooo@bakery.co>", "Auto-Submitted: auto-replied\r\n"),
            ],
            "INBOX.spam": [],
        }
        fu.add_mailbox("ar@thenovatek.com", "pw")
        for email, name in (("anna@bakery.co", "Anna Smith"), ("tom@rio.com", ""), ("max@max.io", "Max"),
                            ("zed@zed.com", "Zed"), ("new@lead.com", "the owner")):
            fu._db("INSERT INTO followup_leads (email, name, company) VALUES (?, ?, 'Bakery Co')", (email, name))

    def tearDown(self):
        database.DATABASE_PATH = self.original
        self.temp.cleanup()

    def states(self):
        return {r["email"]: r["state"] for r in fu.leads()}

    def test_a_seasonal_wish_ends_by_itself(self):
        plain = fu.settings()["templates"]
        today = datetime.now().strftime("%Y-%m-%d")
        fu.set_wish("Happy holidays.", today)
        fu.set_wish("Happy holidays.", today)                            # twice adds it once
        fu.run_cycle(send=False)
        waiting = fu._db("SELECT * FROM followup_queue WHERE status = 'waiting_approval'", (), "all")
        self.assertTrue(waiting and all(q["body"].count("\n\nHappy holidays.\n\nBest regards,") == 1 for q in waiting))
        fu._db("UPDATE followup_settings SET wish_until = '2020-01-01'")
        fu.approve(waiting[0]["id"])                                      # approved after the last day
        self.assertEqual(fu._item(waiting[0]["id"])["status"], "sent")
        self.assertNotIn("Happy holidays", str(FakeSmtp.sent[-1]))
        self.assertEqual(fu.settings()["templates"], plain)
        self.assertFalse(fu._db("SELECT 1 FROM followup_queue WHERE body LIKE '%Happy holidays%'", (), "all"))

    def test_who_gets_a_follow_up(self):
        result = fu.run_cycle()
        self.assertEqual(self.states(), {"anna@bakery.co": "due", "tom@rio.com": "waiting", "max@max.io": "replied",
                                         "zed@zed.com": "done", "new@lead.com": "not_emailed"})
        self.assertEqual(result["waiting"], 1)                       # approve mode: nothing sent yet
        self.assertEqual(FakeSmtp.sent, [])
        item = fu.queue()[0]
        self.assertEqual((item["to_email"], item["step"], item["from_name"]), ("anna@bakery.co", 1, "Ray Reid"))
        self.assertEqual(item["subject"], "Re: Logo ideas for Bakery Co")
        self.assertTrue(item["body"].startswith("Hi Anna,"))
        self.assertTrue(item["body"].endswith("Best regards,"))       # the Outlook signature signs it, not a typed name
        self.assertNotIn("Ray Reid", item["body"])

    def test_reply_all_with_the_signature_and_the_earlier_email_quoted(self):
        now = datetime.now(timezone.utc)
        FakeImap.folders["INBOX.Sent"][0] = header(
            now - timedelta(hours=80), "Logo ideas for Bakery Co", "Ray Reid <ar@thenovatek.com>",
            "Anna Smith <anna@bakery.co>, bob@bakery.co", "<a1@thenovatek.com>",
            "Cc: Boss <boss@bakery.co>, ar@thenovatek.com\r\nContent-Type: text/html\r\n") + b"<html><body><p>Our first pitch</p></body></html>"
        signature = {"name": "Ray", "html": '<p><img src="cid:sig1@harvey"></p>', "images": [("<sig1@harvey>", b"PNG", "png")]}
        with mock.patch.object(fu, "_signature_for", return_value=signature):
            fu.run_cycle()
            item = fu.queue()[0]
            self.assertEqual((item["to_all"], item["cc_all"]), ("anna@bakery.co, bob@bakery.co", "boss@bakery.co"))
            fu.approve(item["id"])
        message = FakeSmtp.sent[0]
        self.assertEqual(message["To"], "anna@bakery.co, bob@bakery.co")
        self.assertEqual(message["Cc"], "boss@bakery.co")
        self.assertEqual(message["In-Reply-To"], "<a1@thenovatek.com>")
        page = message.get_body(("html",)).get_content()
        self.assertIn("cid:sig1@harvey", page)                       # Outlook signature, not the typed name
        self.assertLess(page.index("cid:sig1@harvey"), page.index("Our first pitch"))   # earlier email quoted below
        self.assertIn("<b>Subject:</b> Logo ideas for Bakery Co", page)
        self.assertTrue(any(p["Content-ID"] == "<sig1@harvey>" for p in message.walk()))

    def test_one_bounced_address_does_not_stop_the_lead(self):
        now = datetime.now(timezone.utc)
        FakeImap.folders["INBOX.Sent"][0] = header(
            now - timedelta(hours=80), "Logo ideas for Bakery Co", "Ray Reid <ar@thenovatek.com>",
            "Anna Smith <anna@bakery.co>", "<a1@thenovatek.com>", "Cc: boss@bakery.co\r\n")
        bounce = lambda failed, mid: header(
            now - timedelta(hours=79), f"Delivery Status Notification (Failure: {failed})",
            "Mail Delivery Subsystem <mailer-daemon@mx.example>", "ar@thenovatek.com", mid) + (
            f"Delivery to the following recipient failed permanently:\r\n    {failed}\r\n\r\n"
            "----- Original message -----\r\nTo: Anna Smith <anna@bakery.co>\r\nCc: boss@bakery.co\r\n"
            "Subject: Logo ideas for Bakery Co\r\n").encode()
        FakeImap.folders["INBOX"].append(bounce("boss@bakery.co", "<b1@mx.example>"))
        fu.run_cycle()
        self.assertEqual(self.states()["anna@bakery.co"], "due")          # Anna's copy arrived: carry on
        item = fu.queue()[0]
        self.assertEqual((item["to_all"], item["cc_all"]), ("anna@bakery.co", ""))   # the dead address is left out
        FakeImap.folders["INBOX"].append(bounce("anna@bakery.co", "<b2@mx.example>"))
        fu.run_cycle()
        lead = fu._db("SELECT * FROM followup_leads WHERE email = 'anna@bakery.co'", (), "one")
        self.assertEqual((lead["state"], lead["stop_reason"]), ("stopped", "bounce"))   # now every address bounced

    def test_new_lead_keeps_to_the_sheets_own_dropdown(self):
        sheet = {"headers": ["Date", "Company", "Job", "Email"], "rows": [], "header_row": 1,
                 "choices": {"2": {"values": ["Website", "Logo Design"], "strict": True}}}
        sent = []
        def call(payload=None):
            if payload: sent.append(payload); return {"ok": True, "row": 2}
            return sheet
        with mock.patch.object(fu, "_sheet_call", side_effect=call):
            job = next(f for f in fu.sheet_form()["fields"] if f["label"] == "Job")
            self.assertEqual((job["kind"], job["choices"], job["strict"]), ("list", ["Website", "Logo Design"], True))
            with self.assertRaises(fu.FollowupError):
                fu.add_lead({"Company": "Acme", "Job": "Plumbing"})
            self.assertEqual(sent, [])                       # nothing half-written
            fu.add_lead({"Company": "Acme", "Job": "logo design"})
        self.assertEqual(sent[0]["append"]["Job"], "Logo Design")   # the sheet's own spelling

    def test_editing_a_lead_adds_what_was_found_later(self):
        headers = ["Date", "Company", "Email", "Contact", "Harvey status"]
        rows = [["12/1/2026", "Old Co", "ann@old.co", "", "Waiting for reply"],
                ["12/2/2026", "No Mail Co", "", "", ""]]
        posted = []

        def sheet(payload=None):
            if payload is None:
                return {"sheet": "Rafay", "header_row": 1, "headers": headers, "rows": rows}
            posted.append(payload)
            return {"ok": True, "row": payload["edit"]["row"]}
        fu._db("INSERT INTO followup_leads (email, company, sheet_row, state, first_sent_at) VALUES "
               "('ann@old.co', 'Old Co', 2, 'waiting', '2026-12-01 10:00:00')")
        with mock.patch.object(fu, "_sheet_call", side_effect=sheet):
            # a second email and a phone found later: the address the follow-ups use stays first
            fu.edit_lead(2, {"Company": "Old Co", "Email": "bob@old.co / ann@old.co", "Contact": "+1 555",
                             "Harvey status": "hacked"}, {"Company": "Old Co", "Email": "ann@old.co"})
            sent = posted[-1]["edit"]
            self.assertEqual(sent["values"], {"Company": "Old Co", "Email": "bob@old.co / ann@old.co", "Contact": "'+1 555"})   # a phone, not a formula
            self.assertEqual(sent["expect"], {"Company": "Old Co", "Email": "ann@old.co"})   # the sheet checks the row first
            lead = fu._db("SELECT * FROM followup_leads WHERE email = 'ann@old.co'", (), "one")
            self.assertEqual((lead["state"], json.loads(lead["other_emails"])), ("waiting", ["bob@old.co"]))
            # the lead without an email gets one: follow-ups can start
            fu.edit_lead(3, {"Email": "cy@nomail.co"})
            self.assertEqual(fu._db("SELECT state, sheet_row FROM followup_leads WHERE email = 'cy@nomail.co'", (), "one")["sheet_row"], 3)
            with self.assertRaises(fu.FollowupError):                     # already in another row
                fu.edit_lead(3, {"Email": "ann@old.co"})
        with mock.patch.object(fu, "_sheet_call", side_effect=lambda p=None: {"changed": True} if p else
                               {"sheet": "Rafay", "header_row": 1, "headers": headers, "rows": rows}):
            with self.assertRaisesRegex(fu.FollowupError, "changed in the sheet"):
                fu.edit_lead(2, {"Company": "New name"}, {"Company": "Old Co"})

    def test_new_lead_goes_into_the_sheet_under_its_own_headings(self):
        headers = ["Date", "Company", "Client Name", "Email", "Status", "Harvey status", ""]
        rows = [["11/11/2026", "Old Co", "Ann", "ann@old.co", "With Design", "x", ""],
                ["11/12/2026", "Two Co", "Bo", "bo@two.co", "Without Design", "", ""]]
        posted = []

        def sheet(payload=None):
            if payload is None:
                return {"sheet": "Rafay", "header_row": 2, "headers": headers, "rows": rows}
            posted.append(payload)
            return {"ok": True, "row": 5}
        with mock.patch.object(fu, "_sheet_call", side_effect=sheet):
            form = fu.sheet_form()
            self.assertEqual([f["label"] for f in form["fields"]], ["Date", "Company", "Client Name", "Email", "Status"])
            status = next(f for f in form["fields"] if f["label"] == "Status")
            self.assertEqual(status["choices"], ["With Design", "Without Design"])      # pick, don't type
            result = fu.add_lead({"Company": "New Co", "Client Name": "Cy", "Email": "cy@new.co", "Status": "=HYPERLINK(1)",
                                  "Harvey status": "nope"})
            self.assertEqual(result, {"row": 5, "email": "cy@new.co", "label": "cy@new.co"})
            sent = posted[-1]["append"]
            self.assertEqual(sent["Date"], form["today"])                                   # today, as the sheet writes it
            self.assertEqual(sent["Status"], "'=HYPERLINK(1)")                              # never a formula
            self.assertNotIn("Harvey status", sent)
            lead = next(l for l in fu.leads() if l["email"] == "cy@new.co")
            self.assertEqual((lead["sheet_row"], lead["name"], lead["state"]), (5, "Cy", "not_emailed"))
            with self.assertRaises(fu.FollowupError):
                fu.add_lead({"Email": "BO@two.co"})                                         # already in the sheet
            no_mail = fu.add_lead({"Company": "No mail", "Client Name": "Eve"})              # no email yet: still goes in
            self.assertEqual((no_mail["email"], no_mail["label"]), ("", "Eve"))
            self.assertEqual(posted[-1]["append"]["Company"], "No mail")
            with self.assertRaises(fu.FollowupError):
                fu.add_lead({"Date": "12/17/2026"})                                        # nothing but the date
            with self.assertRaises(fu.FollowupError):
                fu.add_lead({"Email": "not an email"})
            fu.add_lead({"Email": "dee@three.co / Dee.Two@three.co"})                     # several emails in one cell
            lead = next(l for l in fu.leads() if l["email"] == "dee@three.co")
            self.assertIn("dee.two@three.co", lead["other_emails"])
            self.assertEqual(posted[-1]["append"]["Email"], "dee@three.co / Dee.Two@three.co")

    def test_daily_target_counts_only_new_emails(self):
        now = datetime.now().astimezone()
        me = "Ray Reid <ar@thenovatek.com>"
        FakeImap.folders["INBOX.Sent"] = [
            header(now, "Website idea for Kay", me, "kay@kay.com", "<n1@thenovatek.com>"),
            header(now, "Logo for Lu", me, "lu@lu.com", "<n2@thenovatek.com>"),
            header(now, "Re: Logo for Lu", me, "lu@lu.com", "<n3@thenovatek.com>", "In-Reply-To: <n2@thenovatek.com>\r\n"),
            header(now, "Fw: invoice", me, "acc@acc.com", "<n4@thenovatek.com>"),
            header(now, "Lunch?", me, "hr@thenovatek.com", "<n5@thenovatek.com>"),               # a colleague
            header(now - timedelta(days=1), "Yesterday's pitch", me, "y@y.com", "<n6@thenovatek.com>"),
        ]
        target = fu.today_target(refresh=True)
        self.assertEqual((target["sent"], target["target"], target["left"], target["level"]), (2, 15, 13, "red"))
        self.assertEqual([fu._target_level(n, 15) for n in (7, 8, 12, 14, 15, 20)],
                         ["red", "orange", "yellow", "yellow", "green", "green"])
        fu.update({"daily_target": 2})
        self.assertEqual(fu.today_target()["level"], "green")

    def test_an_email_sent_from_outlook_shows_up_live(self):
        fu.run_cycle(send=False)
        fu.WATCH.update(at=0, result=None)
        first = fu.watch_sent(force=True)                 # the first look only notes where Sent ends
        self.assertEqual((first["new_emails"], first["updated"]), (0, []))
        lead = lambda e: fu._db("SELECT * FROM followup_leads WHERE email = ?", (e,), "one")
        self.assertEqual(lead("new@lead.com")["state"], "not_emailed")
        now = datetime.now(timezone.utc)
        FakeImap.folders["INBOX.Sent"] += [
            header(now, "Your new website", "Ray Reid <ar@thenovatek.com>", "new@lead.com", "<n1@thenovatek.com>"),
            header(now, "Lunch?", "Ray Reid <ar@thenovatek.com>", "sarah@thenovatek.com", "<c1@thenovatek.com>"),
        ]
        fu.TARGET_CACHE.update(value={"date": datetime.now().date().isoformat(), "sent": 0, "by_mailbox": {}, "problems": []}, at=time.time())
        seen = fu.watch_sent(force=True)
        self.assertEqual(seen["new_emails"], 1)            # the note to a colleague is not a lead email
        self.assertEqual(seen["updated"], ["Bakery Co"])
        self.assertEqual(lead("new@lead.com")["state"], "waiting")   # emailed: the follow-up clock has started
        self.assertEqual(lead("new@lead.com")["sent_count"], 1)
        fresh = fu._new_emails_on(datetime.now().date())[0]
        self.assertEqual(fu.today_target()["sent"], fresh)    # counted afresh, not the stale 0
        self.assertGreater(fresh, 0)
        again = fu.watch_sent(force=True)
        self.assertEqual((again["new_emails"], again["updated"]), (0, []))   # nothing counted twice

    def test_monthly_goal_and_the_coach(self):
        from datetime import date
        headers = ["Date", "Company", "Email", "Harvey status"]
        rows = [["12/2/2026", "A", "a@a.co", ""], ["12/9/2026", "B", "", ""], ["12/17/2026", "C", "c@c.co", "x"],
                ["11/30/2026", "Old", "o@o.co", ""], ["12/10/2026", "", "", "Waiting"], ["", "No date", "", ""]]
        with mock.patch.object(fu, "_sheet_call", return_value={"headers": headers, "rows": rows}):
            fu.GOAL_CACHE.clear()
            g = fu.month_goal(refresh=True, today=date(2026, 12, 17))
        # three December leads (a row with only Harvey's own column does not count)
        self.assertEqual((g["found"], g["target"], g["left"], g["days_left"], g["today"]), (3, 100, 97, 15, 1))
        self.assertEqual(g["per_day"], 7)                                    # 97 over 15 days, rounded up
        self.assertEqual(g["level"], "red")
        self.assertEqual(g["coach"]["mood"], "far_behind")
        self.assertIn("Boss", g["coach"]["headline"])
        self.assertTrue(any("calm" in line for line in g["coach"]["lines"]))  # a calm plan, not only a scolding
        fu.update({"monthly_target": 3})
        with mock.patch.object(fu, "_sheet_call", return_value={"headers": headers, "rows": rows}):
            done = fu.month_goal(refresh=True, today=date(2026, 12, 17))
        self.assertEqual((done["level"], done["coach"]["mood"]), ("green", "done"))

    def test_approval_sends_right_away_at_any_hour(self):
        fu.run_cycle()
        item = fu.queue()[0]
        with mock.patch.object(fu, "_in_window", return_value=False):
            later = fu.approve(item["id"], now=False)               # left for the next run: waits for the hours
            self.assertEqual((later["status"], FakeSmtp.sent), ("approved", []))
            self.assertTrue(later["goes_out_at"])
            sent = fu.approve(item["id"])                            # the owner's approval: out now, night or day
        self.assertEqual(sent["status"], "sent")
        self.assertEqual(len(FakeSmtp.sent), 1)

    def test_next_send_time(self):
        current = {"send_start_hour": 9, "send_end_hour": 19}
        self.assertEqual(fu.next_send_time(current, datetime(2026, 12, 18, 23, 18)), datetime(2026, 12, 19, 9, 0))
        self.assertEqual(fu.next_send_time(current, datetime(2026, 12, 18, 7, 5)), datetime(2026, 12, 18, 9, 0))
        self.assertEqual(fu.next_send_time(current, datetime(2026, 12, 18, 12, 0)), datetime(2026, 12, 18, 12, 0))

    def test_a_reply_that_asks_for_upwork_goes_to_its_own_column(self):
        now = datetime.now(timezone.utc)
        FakeImap.folders["INBOX"][0] = header(now - timedelta(hours=50), "Re: Branding for Max", "Max <max@max.io>",
                                              "ar@thenovatek.com", "<x@max.io>", "Content-Type: text/plain\r\n") + (
            b"Thanks! We manage all applications through Upwork, please keep enquiries within the platform.\r\n\r\n"
            b"On Mon, Ray Reid wrote:\r\n> our pitch\r\n")
        fu.run_cycle()
        max_lead = fu._db("SELECT * FROM followup_leads WHERE email = 'max@max.io'", (), "one")
        self.assertEqual((max_lead["state"], fu.lead_stage(dict(max_lead))), ("replied", "elsewhere"))
        self.assertIn("elsewhere", fu.STAGE_KEYS)
        # an ordinary reply still lands in Replied
        self.assertFalse(fu.OTHER_CHANNEL.search("Sounds good, can you send a quote?"))

    def test_conversation_brief_and_summary(self):
        from unittest import mock
        now = datetime.now(timezone.utc)
        FakeImap.folders["INBOX"][0] = header(now - timedelta(hours=50), "Re: Branding for Max", "Max <max@max.io>",
                                              "ar@thenovatek.com", "<x@max.io>", "Content-Type: text/plain\r\n") + (
            b"Love it. Budget is $800, can you start Monday?\r\n\r\nOn Mon, Ray Reid wrote:\r\n> our pitch\r\n")
        fu.run_cycle()
        max_id = fu._db("SELECT id FROM followup_leads WHERE email = 'max@max.io'", (), "one")["id"]
        messages = fu.conversation(max_id)
        self.assertEqual([m["side"] for m in messages], ["us", "them"])
        self.assertEqual(messages[1]["text"], "Love it. Budget is $800, can you start Monday?")   # the quote is gone
        self.assertIn("Client (Max)", fu._thread_for_ai(messages))
        answer = {"headline": "Max wants to start Monday on an $800 budget.", "story": ["We pitched", "Max said yes"],
                  "they_want": ["Start Monday"], "we_promised": [], "open_questions": ["Confirm Monday"],
                  "next_step": "Confirm the start date.", "mood": "WARM"}
        with mock.patch.object(fu, "_summary_model", return_value="qwen-test"), \
             mock.patch.object(fu, "_ask_local", return_value=answer) as ask:
            fu._brief_job(max_id)
            self.assertEqual(ask.call_count, 1)
            brief = fu.lead_brief(max_id)
            self.assertEqual((brief["summary"]["headline"], brief["summary"]["mood"], brief["summary"]["stale"]),
                             (answer["headline"], "warm", False))
            self.assertEqual(len(brief["messages"]), 2)
            fu._brief_job(max_id)                  # nothing new: the saved summary stays, no second AI call
            self.assertEqual(ask.call_count, 1)
        with mock.patch.object(fu, "_summary_model", return_value=None):
            fu._brief_job(max_id, force=True)
        self.assertIn("can't write the summary", fu.SUMMARY_JOBS[max_id]["error"])
        fu.SUMMARY_JOBS.clear()

    def test_team_assignment_notes_meetings_and_cloud_summary(self):
        from app.services import auth_service, agent_llm
        fu.run_cycle()
        boss = auth_service.create_user("boss@nova.test", "a-long-password-1", role="admin", name="Boss")
        ali = auth_service.create_user("ali@nova.test", "a-long-password-2", role="sales", name="Ali")
        sara = auth_service.create_user("sara@nova.test", "a-long-password-3", role="sales")
        self.assertEqual([p["name"] for p in fu.team()][:1], ["Boss"])
        anna = fu._db("SELECT id FROM followup_leads WHERE email = 'anna@bakery.co'", (), "one")["id"]
        tom = fu._db("SELECT id FROM followup_leads WHERE email = 'tom@rio.com'", (), "one")["id"]
        fu.assign_lead(anna, ali.id, by=boss)
        lead = dict(fu._db("SELECT * FROM followup_leads WHERE id = ?", (anna,), "one"))
        self.assertEqual((lead["assigned_to"], fu.lead_stage(lead)), (ali.id, "replied"))   # it went on the board too
        self.assertTrue(fu.can_work(ali, anna))
        self.assertFalse(fu.can_work(sara, anna))
        self.assertFalse(fu.can_work(ali, tom))
        self.assertTrue(fu.can_work(boss, tom))
        with self.assertRaises(fu.FollowupError):
            fu.assign_lead(anna, 9999, by=boss)
        fu.log_activity(anna, ali, "comment", "Called her, she loves the logo draft")
        fu.log_activity(anna, ali, "plan", "Send 3 colour options by Friday")
        fu.set_meeting(anna, "2026-12-24 15:00:00", "Zoom review", by=ali)
        kinds = [a["kind"] for a in fu.activity(anna)]
        self.assertEqual(sorted(set(kinds)), ["assign", "comment", "meeting", "plan", "stage"])
        self.assertEqual(fu.activity(anna)[1]["author"], "Ali")
        with self.assertRaises(fu.FollowupError):
            fu.delete_activity(fu.activity(anna)[1]["id"], sara)          # not her note
        # the summary goes to the cloud AI with the emails and the team's notes; the local model is not asked
        fu._set_lead(anna, thread=json.dumps([{"key": "<a1@thenovatek.com>", "side": "us", "at": "2026-12-20 10:00:00",
                                               "subject": "Logo ideas", "from": "Ray", "from_address": "ar@thenovatek.com",
                                               "text": "Here are logo ideas"}]))
        seen = {}
        def fake_gemini(system, messages):
            seen["text"] = messages[0]["content"]
            return {"headline": "Anna likes the draft; review call booked.", "mood": "warm"}
        with mock.patch.object(agent_llm, "_gemini", side_effect=fake_gemini), \
             mock.patch.object(fu, "_ask_local") as local, \
             mock.patch.object(fu, "conversation", return_value=json.loads(lead["thread"] or "[]") or
                               [{"key": "<a1@thenovatek.com>", "side": "us", "at": "2026-12-20 10:00:00", "subject": "Logo ideas",
                                 "from": "Ray", "from_address": "ar@thenovatek.com", "text": "Here are logo ideas"}]):
            fu._brief_job(anna)
            local.assert_not_called()
        self.assertIn("Send 3 colour options by Friday", seen["text"])
        self.assertIn("Next meeting booked: 2026-12-24 15:00", seen["text"])
        brief = fu.lead_brief(anna)
        self.assertEqual((brief["summary"]["model"], brief["summary"]["stale"]), (agent_llm.GEMINI_MODEL, False))
        # Gemini off and no local model: a clear message, no crash
        with mock.patch.object(agent_llm, "_gemini", side_effect=agent_llm.BrainError("Gemini is switched off.")), \
             mock.patch.object(fu, "_summary_model", return_value=None):
            with self.assertRaises(fu.FollowupError) as caught:
                fu._ai_brief("x")
        self.assertIn("Gemini is switched off.", str(caught.exception))
        fu.SUMMARY_JOBS.clear()

    def test_staff_work_their_own_leads_and_mailbox(self):
        from datetime import date
        from app.services import auth_service
        ali = auth_service.create_user("ali@nova.test", "a-long-password-2", role="sales", name="Ali")
        now = datetime.now(timezone.utc)
        # Ali connects his own mailbox; Harvey finds the server itself, trying the next guess when one fails
        tried = []
        def connect(config, password):
            tried.append(config["imap_host"])
            if config["imap_host"] == "mail.nova.test":
                raise OSError("no such host")
        with mock.patch.object(fu.integration_service, "_test_cpanel_connection", side_effect=connect), \
             mock.patch.object(fu, "_autoconfig", return_value=("imap.nova-mail.test", 993, "smtp.nova-mail.test", 465)):
            fu.add_mailbox("ali@nova.test", "pw", sender_name="Ali", owner_id=ali.id, signature_html="<p>Ali<script>x()</script></p>")
        self.assertEqual(tried, ["mail.nova.test", "imap.nova-mail.test"])
        box = fu._db("SELECT * FROM followup_mailboxes WHERE address = 'ali@nova.test'", (), "one")
        self.assertEqual((box["owner_id"], box["imap_host"], box["signature_html"]), (ali.id, "imap.nova-mail.test", "<p>Ali</p>"))
        with self.assertRaises(fu.FollowupError):
            fu.add_mailbox("ali@nova.test", "pw")                       # someone else's mailbox
        self.assertEqual([m["address"] for m in fu.list_mailboxes(ali.id)], ["ali@nova.test"])
        # his leads live in Harvey: no sheet
        result = fu.add_native_lead(ali.id, {"Company": "Sun Bakery", "Client Name": "Sue", "Email": "sue@sun.test",
                                             "Job Type": "Website", "Website": "https://sun.test"})
        self.assertEqual(result["email"], "sue@sun.test")
        nomail = fu.add_native_lead(ali.id, {"Company": "No Mail Co", "Contact": "+1 555 0100"})
        self.assertEqual(nomail["email"], "")
        with self.assertRaises(fu.FollowupError):
            fu.add_native_lead(ali.id, {"Email": "anna@bakery.co"})       # already the owner's lead
        sue = fu._db("SELECT * FROM followup_leads WHERE email = 'sue@sun.test'", (), "one")
        self.assertEqual((sue["owner_id"], sue["source"], sue["state"]), (ali.id, "harvey", "not_emailed"))
        # Ali emails Sue from Outlook: Harvey finds it in his mailbox, not the owner's
        FakeImap.folders["INBOX.Sent"].append(header(now - timedelta(hours=30), "Website for Sun Bakery",
                                                     "Ali <ali@nova.test>", "sue@sun.test", "<s1@nova.test>"))
        fu.run_cycle()
        sue = fu._db("SELECT * FROM followup_leads WHERE email = 'sue@sun.test'", (), "one")
        self.assertEqual((sue["mailbox_id"], sue["state"]), (box["id"], "due"))
        anna = fu._db("SELECT * FROM followup_leads WHERE email = 'anna@bakery.co'", (), "one")
        self.assertNotEqual(anna["mailbox_id"], box["id"])               # the owner's lead stays in the owner's mailbox
        # each person sees their own follow-ups; the owner sees everyone's
        theirs = fu.queue(owner=ali.id)
        self.assertTrue(theirs and all(q["owner_id"] == ali.id for q in theirs))
        self.assertGreater(len(fu.queue(owner=fu.ALL)), len(theirs))
        item = theirs[0]["id"]
        self.assertEqual(fu.item_owner(item), ali.id)
        # the email found later goes in
        no_mail_id = fu._db("SELECT id FROM followup_leads WHERE company = 'No Mail Co'", (), "one")["id"]
        fu.edit_native_lead(no_mail_id, {"Email": "hi@nomail.test"})
        self.assertEqual(fu._db("SELECT email, state FROM followup_leads WHERE id = ?", (no_mail_id,), "one")["state"], "not_emailed")
        # his board and table: only his leads, under the usual columns
        board = fu.board_for(ali)
        self.assertEqual(sorted(l["values"].get("Company", "") for l in board["leads"]), ["No Mail Co", "Sun Bakery"])
        self.assertIn("Email", board["columns"])
        everyone = fu.all_leads(refresh=True)
        sun = next(l for l in everyone["leads"] if l["values"].get("Company") == "Sun Bakery")
        self.assertEqual((sun["owner_name"], sun["emails"][0]["kind"]), ("Ali", "First email"))
        # his own goal counts the leads he added; the owner's counts the sheet
        today = datetime.now().date()
        self.assertEqual(fu.month_goal(owner=ali.id, today=today)["found"], 2)
        # his board order is his own
        self.assertEqual(fu.set_board_columns(ali.id, ["won", "replied"])[:3], ["won", "replied", "elsewhere"])
        self.assertEqual(fu.board_columns(9999)[0], "replied")
        fu.set_card_order([no_mail_id, sue["id"]])
        self.assertEqual(fu._db("SELECT board_pos FROM followup_leads WHERE id = ?", (sue["id"],), "one")["board_pos"], 1.0)
        # what the owner sees about Ali
        ali_stats = next(p for p in fu.team_stats()["people"] if p["id"] == ali.id)
        self.assertEqual((ali_stats["leads_added"], ali_stats["first_emails"], ali_stats["mailboxes"]), (2, 1, ["ali@nova.test"]))
        self.assertEqual(ali_stats["recent"][0]["email"], "sue@sun.test")
        self.assertTrue(fu.can_work(ali, sue["id"]))
        self.assertFalse(fu.can_work(ali, anna["id"]))

    def test_deal_board(self):
        fu.run_cycle()
        lead = lambda e: fu._db("SELECT * FROM followup_leads WHERE email = ?", (e,), "one")
        self.assertEqual(fu.lead_stage(dict(lead("max@max.io"))), "replied")       # wrote back: first column by itself
        self.assertEqual(fu.lead_stage(dict(lead("tom@rio.com"))), "")             # still waiting: not on the board
        moved = fu.set_stage(lead("max@max.io")["id"], "call", "Call on Monday 3pm")
        self.assertEqual((moved["stage"], lead("max@max.io")["stage_note"]), ("call", "Call on Monday 3pm"))
        self.assertIn("Call booked", fu._sheet_values(dict(lead("max@max.io")))["Harvey status"])
        # answered on WhatsApp: put on the board by hand, and its follow-ups stop
        anna = lead("anna@bakery.co")["id"]
        self.assertTrue(fu.queue("waiting_approval"))
        fu.set_stage(anna, "replied")
        self.assertEqual((lead("anna@bakery.co")["state"], lead("anna@bakery.co")["stop_reason"]), ("replied", "board"))
        self.assertEqual([q for q in fu.queue("waiting_approval") if q["lead_id"] == anna], [])
        with self.assertRaises(fu.FollowupError):
            fu.set_stage(anna, "nonsense")
        # taken off the board again: it was only there by hand, so the follow-ups carry on
        fu.set_stage(anna, "")
        self.assertEqual((lead("anna@bakery.co")["state"], lead("anna@bakery.co")["stop_reason"]), ("due", ""))
        self.assertTrue([q for q in fu.queue("waiting_approval") if q["lead_id"] == anna])
        self.assertEqual(fu.lead_stage(dict(lead("anna@bakery.co"))), "")
        # a lead that really replied stays replied, just off the board
        fu.set_stage(lead("max@max.io")["id"], "")
        self.assertEqual((lead("max@max.io")["state"], fu.lead_stage(dict(lead("max@max.io")))), ("replied", ""))

    def test_never_a_new_email(self):
        fu.run_cycle()
        item = fu.queue()[0]
        FakeImap.folders["INBOX.Sent"] = [m for m in FakeImap.folders["INBOX.Sent"] if b"<a1@thenovatek.com>" not in m]
        fu._db("UPDATE followup_queue SET status = 'approved' WHERE id = ?", (item["id"],))
        with self.assertRaises(fu.FollowupError):
            fu.send_item(item["id"])
        self.assertEqual(FakeSmtp.sent, [])
        self.assertEqual(fu._item(item["id"])["status"], "failed")

    def test_approval_sends_in_the_same_thread_and_files_a_copy(self):
        fu.run_cycle()
        item = fu.approve(fu.queue()[0]["id"])
        self.assertEqual(item["status"], "sent")
        message = FakeSmtp.sent[0]
        self.assertEqual(message["In-Reply-To"], "<a1@thenovatek.com>")
        self.assertEqual(message["From"], "Ray Reid <ar@thenovatek.com>")
        self.assertEqual(FakeImap.appended[0][0], '"INBOX.Sent"')
        lead = next(l for l in fu.leads() if l["email"] == "anna@bakery.co")
        self.assertEqual((lead["state"], lead["sent_count"]), ("waiting", 2))
        fu.run_cycle()                                               # the next round does not repeat it
        self.assertEqual(len(FakeSmtp.sent), 1)

    def test_auto_mode_and_a_late_reply(self):
        fu.update({"mode": "auto"})
        now = datetime.now(timezone.utc)
        FakeImap.folders["INBOX"].append(header(now - timedelta(minutes=5), "Re: Logo ideas", "Anna <anna@bakery.co>",
                                                "ar@thenovatek.com", "<late@bakery.co>"))
        fu.run_cycle()
        self.assertEqual(FakeSmtp.sent, [])                         # the reply stops it
        self.assertEqual(self.states()["anna@bakery.co"], "replied")
        fu.run_cycle()
        self.assertEqual(FakeSmtp.sent, [])                         # a replied lead is never checked again

    def test_each_follow_up_has_its_own_wait(self):
        self.assertEqual(fu.settings()["waits"], [24, 72, 168])
        now = datetime.now(timezone.utc)
        me = "Ray Reid <ar@thenovatek.com>"
        FakeImap.folders["INBOX.Sent"] += [
            header(now - timedelta(hours=30), "Ads for Ola", me, "ola@ola.com", "<o1@thenovatek.com>"),        # 1st due (24h)
            header(now - timedelta(hours=100), "Ads for Pia", me, "pia@pia.com", "<p1@thenovatek.com>"),
            header(now - timedelta(hours=60), "Re: Ads for Pia", me, "pia@pia.com", "<p2@thenovatek.com>"),   # 2nd not yet (72h)
            header(now - timedelta(hours=300), "Ads for Qi", me, "qi@qi.com", "<q1@thenovatek.com>"),
            header(now - timedelta(hours=250), "Re: Ads for Qi", me, "qi@qi.com", "<q2@thenovatek.com>"),
            header(now - timedelta(hours=170), "Re: Ads for Qi", me, "qi@qi.com", "<q3@thenovatek.com>"),     # 3rd due (7 days)
        ]
        for address in ("ola@ola.com", "pia@pia.com", "qi@qi.com"):
            fu._db("INSERT INTO followup_leads (email) VALUES (?)", (address,))
        fu.run_cycle()
        states = self.states()
        self.assertEqual((states["ola@ola.com"], states["pia@pia.com"], states["qi@qi.com"]), ("due", "waiting", "due"))
        steps = {q["to_email"]: q["step"] for q in fu.queue()}
        self.assertEqual((steps["ola@ola.com"], steps["qi@qi.com"]), (1, 3))
        self.assertEqual(states["tom@rio.com"], "waiting")          # emailed 10 hours ago
        with self.assertRaises(fu.FollowupError):
            fu.update({"waits": [24, 0]})

    def test_auto_mode_sends(self):
        fu.update({"mode": "auto"})
        result = fu.run_cycle()
        self.assertEqual(result["sent"], 1)
        self.assertEqual(FakeSmtp.sent[0]["To"], "anna@bakery.co")

    def test_opt_out_list_and_daily_limit(self):
        connection = get_connection()
        with connection:
            connection.execute("""INSERT INTO outreach_suppressions (identifier_type, identifier_value, suppression_scope, reason)
                                  VALUES ('email', 'anna@bakery.co', 'global', 'asked')""")
        connection.close()
        fu.update({"mode": "auto"})
        fu.run_cycle()
        self.assertEqual(FakeSmtp.sent, [])
        self.assertEqual(self.states()["anna@bakery.co"], "stopped")

    def test_templates_are_checked(self):
        with self.assertRaises(fu.FollowupError):
            fu.update({"templates": ["Hi {firstname}, checking in again."]})
        fu.update({"templates": ["Hi {first_name}, any thoughts on {company}? {sender_name}"]})
        subject, body = fu.compose({"name": "my Grandpa", "company": "FPS", "from_name": "Ray", "subject": "Re: Rebrand"}, 2)
        self.assertEqual((subject, body), ("Re: Rebrand", "Hi, any thoughts on FPS? Ray"))

    def test_sheet_link_read_and_write_back(self):
        script = fu.sheet_script()
        self.assertIn("HARVEY_KEY", script)
        calls = []

        def answer(payload=None):
            calls.append(payload)
            if payload is None:                                  # the owner's sheet: names in row 2, row 1 empty
                return {"sheet": "Leads", "header_row": 2,
                        "headers": ["Date", "Company", "Client Name", "Job", "Contact No", "Email", "Status"],
                        "rows": [["", "", "", "", "", "", ""],
                                 ["12/1", "Bakery Co", "Anna Smith", "Website", "123", "anna@bakery.co / hi@bakery.co", "sent"],
                                 ["12/2", "X", "Y", "", "", "", ""]]}
            return {"ok": True}
        with self.assertRaises(fu.FollowupError):
            fu.connect_sheet("https://example.com/not-a-script")
        with mock.patch.object(fu, "_sheet_call", side_effect=answer):
            result = fu.connect_sheet("https://script.google.com/macros/s/AKfy-123/exec")
            self.assertEqual(result["columns"], {"email": "Email", "name": "Client Name", "company": "Company"})
            self.assertEqual(result["leads"], [{"row": 4, "email": "anna@bakery.co", "name": "Anna Smith", "company": "Bakery Co",
                                               "other_emails": ["hi@bakery.co"], "owner_note": "sent"}])
            fu.run_cycle()
            updates = {u["header"]: u["value"] for u in calls[-1]["updates"] if u["row"] == 4}
            self.assertEqual(calls[-1]["highlight"], [{"row": 4, "colour": ""}])     # not followed up yet: no colour
            item = fu.queue("waiting_approval")[0]
            fu.approve(item["id"])
            self.assertIn({"row": 4, "colour": fu.ROW_COLOURS["followed_up"]}, calls[-1]["highlight"] if calls[-1] else [])
            self.assertEqual(updates["Harvey status"], "Follow-up waiting for approval")
            self.assertEqual(updates["Follow-ups sent"], "0")
            writes = len([c for c in calls if c])
            fu.run_cycle()                                       # nothing changed: nothing written again
            self.assertEqual(len([c for c in calls if c]), writes, calls[-1])

    def test_sheet_errors_say_what_to_fix(self):
        import io, urllib.error
        self.secrets[(fu.SHEET_SECRET, "link")] = json.dumps({"url": "https://script.google.com/macros/s/x/exec", "key": "k"})
        for code, words in ((404, "New deployment"), (401, "Who has access: Anyone")):
            error = urllib.error.HTTPError("u", code, "no", {}, io.BytesIO(b""))
            with mock.patch.object(fu.urllib.request, "urlopen", side_effect=error):
                with self.assertRaisesRegex(fu.FollowupError, words):
                    fu.read_sheet()

        class Page:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self): return b"<html>Sign in - Google Accounts</html>"
            def geturl(self): return "https://accounts.google.com/v3/signin/identifier"
        with mock.patch.object(fu.urllib.request, "urlopen", return_value=Page()):
            with self.assertRaisesRegex(fu.FollowupError, "sign-in"):
                fu.read_sheet()

    def test_the_owners_sheet_notes_and_other_addresses(self):
        now = datetime.now(timezone.utc)
        me = "Ray Reid <ar@thenovatek.com>"
        FakeImap.folders["INBOX.Sent"] += [
            header(now - timedelta(hours=80), "Cars for Lamar", me, "lamar@emblack.com", "<l1@thenovatek.com>"),
            header(now - timedelta(hours=80), "Homes for Kim", me, "kim@kimhomes.com", "<k1@thenovatek.com>"),
            header(now - timedelta(hours=80), "Logo for Joe", me, "joe@gmail.com", "<j1@thenovatek.com>"),
        ]
        FakeImap.folders["INBOX"].append(header(now - timedelta(hours=20), "Re: Homes for Kim", "Sam <sam@kimhomes.com>",
                                                "ar@thenovatek.com", "<s@kimhomes.com>"))
        FakeImap.folders["INBOX"].append(header(now - timedelta(hours=20), "Hello", "Ann <ann@gmail.com>",
                                                "ar@thenovatek.com", "<g@gmail.com>"))
        for email, note, others in (("lamar@emblack.com", "Positive", "[]"), ("kim@kimhomes.com", "", "[]"),
                                    ("joe@gmail.com", "No Response", '["joe.b@gmail.com"]'),
                                    ("anna@bakery.co", "Not Interested", "[]")):
            fu._db("""INSERT INTO followup_leads (email, owner_note, other_emails) VALUES (?, ?, ?)
                      ON CONFLICT(email) DO UPDATE SET owner_note = excluded.owner_note""", (email, note, others))
        fu.run_cycle()
        states = self.states()
        self.assertEqual(states["lamar@emblack.com"], "stopped")      # "Positive" in the owner's sheet
        self.assertEqual(states["anna@bakery.co"], "stopped")         # "Not Interested"
        self.assertEqual(states["kim@kimhomes.com"], "replied")       # a colleague at their own domain replied
        self.assertEqual(states["joe@gmail.com"], "due")              # "No Response", and a gmail stranger is not Joe
        self.assertNotIn("anna@bakery.co", [q["to_email"] for q in fu.queue("waiting_approval")])
        fu._db("UPDATE followup_leads SET owner_note = '' WHERE email = 'lamar@emblack.com'")
        fu.run_cycle()
        self.assertEqual(self.states()["lamar@emblack.com"], "due")   # the owner cleared the note: carry on

    def test_daily_brief(self):
        fu.run_cycle()
        before = fu.daily_brief(refresh=True)["yesterday_sent"]
        yesterday = (datetime.now() - timedelta(days=1)).replace(hour=12, minute=0).astimezone()
        FakeImap.folders["INBOX.Sent"] += [header(yesterday, "Hello A", "ar@thenovatek.com", "a@x.com", "<y1@t>"),
                                           header(yesterday, "Hello B", "ar@thenovatek.com", "b@x.com", "<y2@t>")]
        brief = fu.daily_brief(refresh=True)
        self.assertEqual(brief["yesterday_sent"], before + 2)
        self.assertEqual(brief["waiting_followups"], 1)
        self.assertGreaterEqual(brief["due_today"], 1)
        FakeImap.folders["INBOX.Sent"].pop()
        self.assertEqual(fu.daily_brief()["yesterday_sent"], before + 2)  # kept for the day

    def test_the_agent_gets_the_round(self):
        fu.update({"enabled": True})
        task_id = fu.schedule()
        task = agent_service.get_task(task_id)
        self.assertEqual(task["tool_key"], "run_followups")
        self.assertIsNone(fu.schedule())                         # not due again yet
        from app.services.agent_tools import run_tool
        self.assertIn("summary", run_tool("run_followups", {}, {}))


if __name__ == "__main__":
    unittest.main()
