import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest import mock

from tests.test_followups import FakeImap, FakeSmtp, header
from tests import test_followups
from app.services import agent_llm, first_email_service as first, followup_service as fu

SIGNATURE = {"name": "Ray", "html": '<p>Ray Reid<img src="cid:sig1@harvey"></p>', "images": [("<sig1@harvey>", b"PNG", "png")]}
BODY = f"Greetings,\n\n{first.INTRO}\n\nI came across Bakery Co.\n\nWarm regards"
HOME = """<html><head><title>Rio Cleaning</title></head><body><h1>Clean homes in Rio</h1><img src=a><img src=b alt=x>
<p>Family owned and proud of every window.</p><p>Copyright 2019 Rio</p><a href="/services">Services</a><a href="/gone">Old</a></body></html>"""
INNER = "<html><head><title>Rio Cleaning</title></head><body><p>Our services</p></body></html>"


class FirstEmailTests(test_followups.FollowupTests):
    def setUp(self):
        super().setUp()
        mock.patch.object(fu, "_signature_for", return_value=SIGNATURE).start()
        self.box = fu._db("SELECT id FROM followup_mailboxes", (), "one")["id"]
        fu.set_mailbox(self.box, sender_name="Ray Reid", sender_title="Business Development Executive")
        self.lead = fu._db("SELECT id FROM followup_leads WHERE email = 'new@lead.com'", (), "one")["id"]

    def draft(self, **more):
        return first.save_draft(self.lead, "Your website", BODY, {"facts": []}, **more)

    def test_send_uses_the_mailbox_name_title_and_signature(self):
        sent = first.send(self.draft(), self.box)
        message = FakeSmtp.sent[0]
        self.assertEqual((message["To"], message["From"]), ("new@lead.com", "Ray Reid <ar@thenovatek.com>"))
        self.assertIsNone(message["In-Reply-To"])
        self.assertIn("My name is Ray Reid, and I'm a Business Development Executive at The Nova Tek",
                      message.get_body(("plain",)).get_content().replace("\n", " "))
        page = message.get_body(("html",)).get_content()
        self.assertIn("cid:sig1@harvey", page)
        self.assertIn('<a href="https://thenovatek.com/">', page)
        self.assertTrue(any(p["Content-ID"] == "<sig1@harvey>" for p in message.walk()))
        self.assertEqual(len(FakeImap.appended), 1)                      # in Sent, so Outlook shows it
        lead = dict(fu._db("SELECT * FROM followup_leads WHERE id = ?", (self.lead,), "one"))
        self.assertEqual((lead["state"], lead["sent_count"], lead["mailbox_id"]), ("waiting", 1, self.box))
        self.assertEqual(sent["mailbox"], "ar@thenovatek.com")
        self.assertEqual(fu._sent_today(self.box), 1)
        with self.assertRaisesRegex(ValueError, "already sent"):
            first.send(sent["id"], self.box)
        self.assertEqual(len(FakeSmtp.sent), 1)
        fu.run_cycle()                                                   # the follow-up clock carries on from it
        self.assertEqual(self.states()["new@lead.com"], "waiting")

    def refused(self, pattern, draft_id=None, box=None):
        with self.assertRaisesRegex(ValueError, pattern):
            first.send(draft_id or self.draft(), box or self.box)
        self.assertEqual(FakeSmtp.sent, [])

    def test_not_sent_twice_when_already_emailed_from_outlook(self):
        FakeImap.folders["INBOX.Sent"].append(header(datetime.now(timezone.utc) - timedelta(minutes=2), "Hi", "ar@thenovatek.com",
                                                     "new@lead.com", "<n1@thenovatek.com>"))
        self.refused("Already emailed from ar@thenovatek.com")
        self.assertEqual(first.drafts()[0]["status"], "emailed")

    def test_refusals(self):
        fu._signature_for.return_value = SIGNATURE
        fu._db("INSERT INTO followup_mailboxes (address, sender_name, imap_host, smtp_host) VALUES ('s@thenovatek.com', 'Sarah Thompson', 'h', 'h')")
        other = first.save_draft(self.lead, "Hello", "Greetings,\n\nI am Sarah Thompson from Nova.")
        self.refused("says Sarah Thompson", other)
        self.refused("placeholder", first.save_draft(self.lead, "Hello", "Greetings [First name], how are you today?"))
        fu._db("INSERT INTO users (id, email, password_hash, role) VALUES (77, 'staff@x.com', 'x', 'sales')")
        fu._db("INSERT INTO followup_mailboxes (address, sender_name, imap_host, smtp_host, owner_id) VALUES ('staff@x.com', 'Staff', 'h', 'h', 77)")
        theirs = fu._db("SELECT id FROM followup_mailboxes WHERE owner_id = 77", (), "one")["id"]
        self.refused("your own mailboxes", box=theirs)
        self.assertEqual(first.drafts(77), [])
        with self.assertRaisesRegex(ValueError, "not one of this lead's"):
            self.draft(to_email="stranger@else.com")

    def test_first_emails_have_no_daily_limit(self):
        with mock.patch.object(fu, "settings", return_value={**fu.settings(), "daily_cap": 0}):
            first.send(self.draft(), self.box)
        self.assertEqual(len(FakeSmtp.sent), 1)
        self.assertEqual((fu._sent_today(self.box), fu._sent_today(self.box, ("followup_queue",))), (1, 0))     # nor do they use up the follow-ups' limit

    def test_failed_send_stays_a_draft_and_can_be_retried(self):
        draft = self.draft()
        with mock.patch.object(FakeSmtp, "send_message", side_effect=OSError("cut")):
            with self.assertRaisesRegex(ValueError, "may still have gone out"):
                first.send(draft, self.box)
        row = first.drafts()[0]
        self.assertEqual(row["status"], "draft")
        self.assertTrue(row["error"])
        first.send(draft, self.box)
        self.assertEqual(len(FakeSmtp.sent), 1)

    def test_edit_keeps_the_introduction_open_for_another_mailbox(self):
        draft = self.draft()
        shown = first._render(BODY, first._box(self.box)).replace("I came across", "I found")
        first.edit_draft(draft, body=shown, mailbox_id=self.box)
        saved = first.drafts()[0]["body"]
        self.assertIn("{sender_name}, and I'm {sender_role}", saved)
        self.assertIn("I found Bakery Co", saved)

    def site(self, url, *_args, **_more):
        if url.endswith("/gone"):
            raise first.web_checks.CheckError(f"{url} answered 404.")
        return url, "text/html; charset=utf-8", (INNER if "/services" in url else HOME).encode()

    def answer(self, **more):
        def reply(_system, messages):
            facts = {f["what"]: f["number"] for f in json.loads(messages[0]["content"])["facts"]}
            return {"subject": "Rio Cleaning: your footer says 2019", "quote": "proud of every window",
                    "opening": "I came across Bakery Co while looking at cleaners. Being proud of every window shows.",
                    "blocks": [{"head": "What visitors may notice", "items": [
                        {"fact": facts["Year in the footer"], "text": "The footer still says 2019."},
                        {"fact": facts["Images without alt text"], "text": "You lose 5000 dollars a month."},
                        {"fact": facts["Homepage title"], "text": "Not a problem at all."}]}],
                    "good": "The good news is that this is quick to fix.", **more}
        return reply

    def test_the_email_is_written_only_from_the_research(self):
        with mock.patch.object(first.web_checks, "_get", side_effect=self.site), \
                mock.patch.object(agent_llm, "_gemini", side_effect=self.answer()):
            first.write_draft(self.lead, "rio.com")
        row = first.drafts()[0]
        facts = {f[0]: f[1] for f in row["research"]["facts"]}
        self.assertEqual(facts["Images without alt text"], "1 of 2 on the homepage")
        self.assertEqual(facts["Links that lead to a missing page"], "/gone")
        self.assertEqual(facts["Pages with the same title as the homepage"], "/services")
        self.assertIn("• The footer still says 2019.", row["body"])
        self.assertNotIn("5000", row["body"])                             # a number the research does not have
        self.assertNotIn("Not a problem", row["body"])                    # not about something found wrong
        self.assertIn("proud of every window", row["body"])

    def test_made_up_praise_is_left_out(self):
        with mock.patch.object(first.web_checks, "_get", side_effect=self.site), \
                mock.patch.object(agent_llm, "_gemini", side_effect=self.answer(quote="winner of ten awards")):
            first.write_draft(self.lead, "rio.com")
        self.assertIn("spent some time on your website", first.drafts()[0]["body"])

    def test_no_website_or_unreachable_means_no_draft(self):
        with self.assertRaisesRegex(ValueError, "no website"):
            first.write_draft(self.lead, "")
        with mock.patch.object(first.web_checks, "_get", side_effect=first.web_checks.CheckError("down")):
            with self.assertRaisesRegex(ValueError, "could not open"):
                first.write_draft(self.lead, "rio.com")
        self.assertEqual(first.drafts(), [])

    def test_only_the_leads_owner_may_open_or_send(self):
        from fastapi import HTTPException
        from app.api import first_emails as api
        fu._db("INSERT INTO users (id, email, password_hash, role) VALUES (77, 'staff@x.com', 'x', 'sales')")
        staff = SimpleNamespace(user=SimpleNamespace(id=77, role="sales"))
        draft = self.draft()
        with self.assertRaises(HTTPException) as caught:
            api.send(draft, api.SendIn(mailbox_id=self.box), staff)
        self.assertEqual(caught.exception.status_code, 403)
        self.assertEqual(api.overview(staff)["drafts"], [])

    def test_a_mailbox_without_a_signature_gets_one_made(self):
        fu._signature_for.return_value = None
        fu.set_mailbox(self.box, sender_name="Sarah <T>", sender_phone="+1 (346) 469-2178")
        self.assertEqual(first.mailbox_settings()[0]["signature_from"], "made")
        first.send(self.draft(), self.box)
        page = FakeSmtp.sent[0].get_body(("html",)).get_content()
        for part in ("Sarah &lt;T&gt;", "Business Development Executive", 'href="tel:+13464692178"', 'href="https://thenovatek.com/"'):
            self.assertIn(part, page)
        self.assertIn("+1 (346) 469-2178", FakeSmtp.sent[0].get_body(("plain",)).get_content())
        fu.set_mailbox(self.box, signature_html="<p>Mine</p>")
        self.assertEqual(first.mailbox_settings()[0]["signature"], "<p>Mine</p>")

    def test_settings_page_mailboxes(self):
        from app.api import followups as api
        from fastapi import HTTPException
        box = first.mailbox_settings()[0]
        self.assertEqual((box["signature_from"], box["mine"], box["sent_today"]), ("outlook", True, 0))
        self.assertIn("data:image/png;base64,", box["signature"])
        self.assertNotIn("password", " ".join(box))
        fu.set_mailbox(self.box, signature_html="<p>New</p>", enabled=False)
        box = first.mailbox_settings()[0]                                # switched off ones stay on the page
        self.assertEqual((box["signature_from"], box["signature"], box["enabled"]), ("pasted", "<p>New</p>", False))
        with mock.patch.object(fu.integration_service, "_test_cpanel_connection", side_effect=OSError("no route")):
            with self.assertRaisesRegex(ValueError, "ar@thenovatek.com"):
                fu.check_mailbox(self.box)
        self.assertEqual(first.mailbox_settings()[0]["status"], "error")
        with mock.patch.object(fu.integration_service, "_test_cpanel_connection"):
            fu.check_mailbox(self.box)
        self.assertEqual((first.mailbox_settings()[0]["status"], first.mailbox_settings()[0]["last_error"]), ("connected", ""))
        staff = SimpleNamespace(user=SimpleNamespace(id=77, role="sales"))
        self.assertEqual(api.mailboxes(staff)["mailboxes"], [])
        with self.assertRaises(HTTPException) as refused:
            api.check_mailbox(self.box, staff)
        self.assertEqual(refused.exception.status_code, 403)


# Only this file's own tests run here, not the ones it inherits its mail setup from.
for _name in [n for n in dir(test_followups.FollowupTests) if n.startswith("test_") and n not in FirstEmailTests.__dict__]:
    setattr(FirstEmailTests, _name, None)
