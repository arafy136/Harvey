import json
import re
from datetime import datetime, timedelta, timezone
from unittest import mock

from tests import test_followups
from tests.test_followups import FakeImap, FakeSmtp
from app.services import agent_llm, followup_service as fu, inbox_service as inbox

ME = "ar@thenovatek.com"


def mail(sender, to, subject, text, hours, mid, extra=""):
    when = (datetime.now(timezone.utc) - timedelta(hours=hours)).strftime("%a, %d %b %Y %H:%M:%S +0000")
    return (f"Date: {when}\r\nFrom: {sender}\r\nTo: {to}\r\nSubject: {subject}\r\nMessage-ID: {mid}\r\n{extra}"
            f"Content-Type: text/plain; charset=utf-8\r\n\r\n{text}\r\n").encode()


class InboxImap(FakeImap):
    unseen = set()

    def uid(self, command, *args):
        if command == "SEARCH":
            box = self.folders[self.current]
            if args[-1] == "UNSEEN":
                return "OK", [b" ".join(str(i).encode() for i, raw in enumerate(box, 1) if any(m.encode() in raw for m in self.unseen))]
            if "SINCE" in args:
                return "OK", [b" ".join(str(i).encode() for i in range(1, len(box) + 1))]
            return super().uid(command, *args)
        rows = []
        for i in args[0].split(","):
            raw = self.folders[self.current][int(i) - 1]
            rows += [(f'{i} (UID {i} BODYSTRUCTURE ("text" "plain" ("name" "brief.pdf") NIL) BODY[]<0> {{{len(raw)}}}'.encode(), raw), b")"]
        return "OK", rows


class InboxTests(test_followups.FollowupTests):
    def setUp(self):
        super().setUp()
        mock.patch.object(fu.imaplib, "IMAP4_SSL", InboxImap).start()
        self.ai = mock.patch.object(agent_llm, "_gemini", side_effect=agent_llm.BrainError("off")).start()
        mock.patch.object(fu, "write_back").start()
        FakeImap.folders = {"INBOX.Sent": [], "INBOX": [], "INBOX.spam": []}
        InboxImap.unseen = set()
        inbox.LAST.update(at=0.0, problems=[])
        inbox.JUST_SENT.clear()
        self.lead = fu._db("SELECT id FROM followup_leads WHERE email = 'new@lead.com'", (), "one")["id"]

    def sent(self, to, mid, hours=50):
        FakeImap.folders["INBOX.Sent"].append(mail(ME, to, "Your website", "Hello there", hours, mid))

    def got(self, sender, text, mid="<r1@x>", hours=5, subject="Re: Your website", extra=""):
        FakeImap.folders["INBOX"].append(mail(sender, ME, subject, text, hours, mid, extra))

    def all(self, owner=None):
        inbox.sync(force=True)
        return {c["key"]: c for c in inbox.overview(owner)["conversations"]}

    def test_sorted_by_what_they_wrote(self):
        cases = {"a": ("Sounds great, how much would it cost?", "interested"), "b": ("We are no longer interested. Sorry.", "not_interested"),
                 "c": ("The call is confirmed for Friday.", "meeting"), "d": ("Hello.", "neutral"),
                 "e": ("I have cancelled our meeting.", "neutral")}
        for name, (text, _) in cases.items():
            self.sent(f"{name}@{name}shop.com", f"<s{name}@n>")
            self.got(f"{name}@{name}shop.com", text, f"<r{name}@x>")
        self.sent("quiet@shop.com", "<s0@n>")
        self.sent("away@shop2.com", "<s1@n>")
        self.got("away@shop2.com", "I am out of the office until Monday.", "<o@x>", subject="Automatic reply: Your website", extra="Auto-Submitted: auto-replied\r\n")
        self.sent("gone@shop3.com", "<s2@n>")
        self.got("Mailer <mailer-daemon@host.com>", "Delivery failed permanently: gone@shop3.com", "<b@x>", subject="Undelivered Mail")
        self.got("news@letters.com", "Our newsletter", "<n@x>", subject="News")
        found = self.all()
        for name, (_, status) in cases.items():
            self.assertEqual(found[f"mail:{name}@{name}shop.com"]["status"], status, name)
        self.assertEqual((found["mail:quiet@shop.com"]["folder"], found["mail:news@letters.com"]["folder"]), ("sent", "other"))
        self.assertEqual((found["mail:away@shop2.com"]["status"], found["mail:gone@shop3.com"]["status"]), ("ooo", "bounced"))
        self.assertTrue(found["mail:a@ashop.com"]["needs_reply"])
        self.assertFalse(found["mail:b@bshop.com"]["needs_reply"])
        self.assertEqual(inbox.sync(force=True)["new"], 0)                # nothing is copied twice
        only = inbox.overview(None, "how much")["conversations"]
        self.assertEqual([c["address"] for c in only], ["a@ashop.com"])

    def test_ai_reads_each_reply_once(self):
        self.ai.side_effect = None
        self.ai.return_value = {"label": "not_interested"}
        self.sent("a@ashop.com", "<s@n>")
        self.got("a@ashop.com", "Things are fine at present, thanks.")
        self.assertEqual(self.all()["mail:a@ashop.com"]["status"], "not_interested")
        self.all()
        self.assertEqual(self.ai.call_count, 1)

    def test_lead_status_is_the_deal_board(self):
        self.sent("new@lead.com", "<s@n>")
        self.got("Boss <boss@lead.com>", "Let's talk")                    # a colleague at the same company
        key = f"lead:{self.lead}"
        self.assertEqual(self.all()[key]["status"], "interested")
        inbox.update(None, key, status="meeting")
        row = lambda: dict(fu._db("SELECT * FROM followup_leads WHERE id = ?", (self.lead,), "one"))
        self.assertEqual((row()["stage"], row()["state"]), ("call", "replied"))
        fu.set_stage(self.lead, "lost")
        self.assertEqual(self.all()[key]["status"], "not_interested")
        with self.assertRaises(ValueError):
            inbox.update(None, key, status="bounced")

    def test_no_status_on_a_quiet_lead_leaves_its_followups_alone(self):
        self.sent("new@lead.com", "<s@n>")
        self.all()
        before = dict(fu._db("SELECT state, stage FROM followup_leads WHERE id = ?", (self.lead,), "one"))
        inbox.update(None, f"lead:{self.lead}", status="")
        self.assertEqual(dict(fu._db("SELECT state, stage FROM followup_leads WHERE id = ?", (self.lead,), "one")), before)

    def test_unread_and_archive(self):
        self.sent("a@ashop.com", "<s@n>")
        self.got("a@ashop.com", "Tell me more")
        InboxImap.unseen = {"<r1@x>"}
        key = "mail:a@ashop.com"
        self.assertTrue(self.all()[key]["unread"])
        self.assertEqual(inbox.unread(), 1)
        opened = inbox.open_conversation(None, key)
        self.assertEqual([m["side"] for m in opened["messages"]], ["us", "them"])
        self.assertEqual(opened["messages"][1]["files"], ["brief.pdf"])
        self.assertEqual(inbox.unread(), 0)
        self.assertTrue(inbox.update(None, key, read=False)["unread"])
        InboxImap.unseen = set()                                          # read in Outlook
        self.assertFalse(self.all()[key]["unread"])
        self.assertTrue(inbox.update(None, key, archived=True)["archived"])
        self.got("a@ashop.com", "Are you there?", "<r2@x>", hours=-0.0)
        fu._db("UPDATE inbox_state SET archived_at = '2020-01-01 00:00:00'")
        self.assertFalse(self.all()[key]["archived"])                     # a newer reply brings it back

    def test_reply_goes_out_once_in_the_thread(self):
        self.sent("a@ashop.com", "<s@n>")
        self.got("Ann <a@ashop.com>", "How much?")
        key = "mail:a@ashop.com"
        self.all()
        plan = inbox.open_conversation(None, key)["reply"]
        self.assertEqual((plan["to"], plan["mailbox"], plan["subject"]), ("a@ashop.com", ME, "Re: Your website"))
        with self.assertRaisesRegex(ValueError, "wrote again"):
            inbox.reply(None, key, "Hello Ann", "<old@x>")
        self.assertEqual(FakeSmtp.sent, [])
        self.assertEqual(inbox.reply(None, key, "Hello Ann", plan["answers"])["to"], "a@ashop.com")
        message = FakeSmtp.sent[0]
        self.assertEqual((message["To"], message["In-Reply-To"]), ("a@ashop.com", "<r1@x>"))
        self.assertIn("Hello Ann", message.get_body(("plain",)).get_content())
        self.assertEqual(len(FakeImap.appended), 1)
        with self.assertRaisesRegex(ValueError, "sent a moment ago"):
            inbox.reply(None, key, "Hello Ann", plan["answers"])
        self.assertEqual(len(FakeSmtp.sent), 1)
        now = self.all()[key]
        self.assertEqual((now["status"], now["needs_reply"]), ("talking", False))

    def test_failed_reply_can_be_tried_again(self):
        self.sent("a@ashop.com", "<s@n>")
        self.got("a@ashop.com", "How much?")
        self.all()
        with mock.patch.object(FakeSmtp, "login", side_effect=OSError("down")), self.assertRaisesRegex(ValueError, "not sent"):
            inbox.reply(None, "mail:a@ashop.com", "Hello Ann", "<r1@x>")
        inbox.reply(None, "mail:a@ashop.com", "Hello Ann", "<r1@x>")
        self.assertEqual(len(FakeSmtp.sent), 1)

    def test_staff_see_only_their_own(self):
        fu._db("INSERT INTO users (id, email, password_hash, role) VALUES (77, 'staff@x.com', 'x', 'sales')")
        self.sent("a@ashop.com", "<s@n>")
        self.got("a@ashop.com", "How much?")
        self.all()
        self.assertEqual(inbox.overview(77)["conversations"], [])
        for act in (lambda: inbox.open_conversation(77, "mail:a@ashop.com"), lambda: inbox.reply(77, "mail:a@ashop.com", "Hello", "<r1@x>"),
                    lambda: inbox.update(77, "mail:a@ashop.com", archived=True)):
            with self.assertRaisesRegex(ValueError, "not found"):
                act()


for _name in [n for n in dir(test_followups.FollowupTests) if n.startswith("test_") and n not in vars(InboxTests)]:
    setattr(InboxTests, _name, None)                        # only this file's own tests run here
