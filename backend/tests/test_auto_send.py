import json
from datetime import datetime, timedelta
from unittest import mock

from tests.test_first_emails import BODY, FakeSmtp, FirstEmailTests as Base
from app.services import auto_send as auto, first_email_service as first, followup_service as fu, web_checks

GOOD = {"look": {"name_fits": True, "emails": [{"address": "new@lead.com", "seen": True, "own": True, "works": True}]},
        "found": {"business": {"kind": "local_business", "same": True, "open": True}},
        "result": {"parts": [["Email", 20, 25, "new@lead.com: published on their own website", ""]]}}


class AutoSendTests(Base):
    def setUp(self):
        super().setUp()
        self.mail = mock.patch.object(web_checks, "mail_setup", return_value={"checked": True, "accepts_email": True}).start()
        now = datetime.now()
        auto.update(enabled=True, mailboxes=[self.box], from_hour=now.hour, to_hour=(now.hour + 8) % 24)
        self.id = first.save_draft(self.lead, "Your website", BODY)
        self.scored(GOOD)

    def scored(self, data, score=90):
        fu._db("DELETE FROM scored_leads")
        fu._db("INSERT INTO scored_leads (day, email, status, score, data, lead_id) VALUES ('x', 'new@lead.com', 'done', ?, ?, ?)", (score, json.dumps(data), self.lead))

    def tick(self):
        fu._db("UPDATE auto_send_days SET next_at = ''")
        return auto.tick()

    def start(self):
        auto.tick()                                          # the first minute only makes the day's plan, or sends at once
        return self.tick()

    def why(self):
        return next(r["reason"] for r in auto.waiting() if r["id"] == self.id)

    def test_a_checked_lead_goes_out_once(self):
        self.start()
        self.assertEqual([m["To"] for m in FakeSmtp.sent], ["new@lead.com"])
        self.assertEqual(first._get(self.id)["status"], "sent")
        self.tick()
        self.assertEqual(len(FakeSmtp.sent), 1)
        box = auto.overview()["boxes"][0]
        self.assertEqual((box["sent"], 15 <= box["target"] <= 20), (1, True))

    def test_leads_that_wait_for_the_owner(self):
        self.assertEqual(self.why(), "")
        change = lambda **parts: {**GOOD, **parts}
        for data, score, words in ((GOOD, 60, "score is 60"),
                                   (change(look={**GOOD["look"], "name_fits": False}), 90, "company's name"),
                                   (change(look={**GOOD["look"], "emails": [{"address": "new@lead.com", "seen": False, "own": False, "works": True}]}), 90, "not on their website"),
                                   (change(look={**GOOD["look"], "emails": [{"address": "new@lead.com", "seen": True, "own": True, "works": None}]}), 90, "not confirmed"),
                                   (change(found={"business": {"kind": "franchise_or_chain", "same": True}}), 90, "independent"),
                                   (change(found={"business": {"kind": "local_business", "same": None}}), 90, "confirmed as theirs"),
                                   (change(found={"business": {"kind": "local_business", "same": True, "open": False}}), 90, "closed")):
            self.scored(data, score)
            self.assertIn(words, self.why())
            self.start()
        self.scored(GOOD)
        fu._db("UPDATE first_emails SET note = 'Look at this'")
        self.assertIn("note", self.why())
        fu._db("UPDATE first_emails SET note = ''")
        first.edit_draft(self.id, hold=True)
        self.assertIn("kept it back", self.why())
        self.start()
        self.assertEqual(FakeSmtp.sent, [])
        first.edit_draft(self.id, subject="New")             # another change leaves it held
        self.assertIn("kept it back", self.why())
        for address in ("477-5514new@lead.com", "555-444-0603new@lead.com", "emailinfo@lead.com", "careers@lead.com"):
            self.assertTrue(auto.GLUED.search(address) or auto.NOT_OWNER.search(address), address)
        self.assertFalse(auto.GLUED.search("26cafe@lead.com") or auto.GLUED.search("emailme@lead.com") or auto.NOT_OWNER.search("pressley@lead.com"))
        fu._db("DELETE FROM scored_leads")
        first.edit_draft(self.id, hold=False)
        self.assertIn("no lead score", self.why())

    def test_off_outside_the_hours_and_at_the_target(self):
        auto.update(enabled=False)
        self.assertEqual(self.start(), [])
        hour = datetime.now().hour
        auto.update(enabled=True, from_hour=(hour + 2) % 24, to_hour=(hour + 4) % 24)
        self.assertEqual(self.start(), [])
        auto.update(from_hour=hour, to_hour=(hour + 8) % 24, low=1, high=1)
        with mock.patch.object(auto, "_sent", return_value=1):
            self.assertEqual(self.start(), [])
        self.assertEqual(FakeSmtp.sent, [])

    def test_hours_past_midnight(self):
        now, day = {"from_hour": 18, "to_hour": 2}, datetime(2027, 1, 5)
        at = lambda hour: auto._window(now, day + timedelta(hours=hour))[0]
        self.assertEqual(at(1), day - timedelta(hours=6))    # still yesterday's evening
        self.assertEqual(at(2), day + timedelta(hours=18))
        self.assertEqual(at(23), day + timedelta(hours=18))

    def test_mailbox_trouble_keeps_the_lead_and_bounces_stop_the_box(self):
        with mock.patch.object(first, "_already_emailed", side_effect=first.FollowupError("ar@thenovatek.com: no internet")):
            self.start()
        self.assertEqual((self.why(), first._get(self.id)["status"]), ("", "draft"))
        self.assertIn("no internet", auto.overview()["boxes"][0]["note"])
        self.mail.return_value = {"checked": True, "accepts_email": False}
        self.tick()
        self.assertIn("problem", self.why())
        fu._db("UPDATE first_emails SET error = ''")
        self.mail.return_value = {"checked": True, "accepts_email": True}
        with mock.patch.object(auto, "_bounces", return_value=3):
            self.tick()
        self.assertIn("came back", auto.overview()["boxes"][0]["note"])
        self.assertEqual(FakeSmtp.sent, [])

    def test_settings_are_checked(self):
        for bad in ({"low": 9, "high": 3}, {"high": 500}, {"from_hour": 5, "to_hour": 5}, {"mailboxes": [999]}, {"mailboxes": []}):
            with self.assertRaises(ValueError):
                auto.update(**bad)


for name in dir(Base):                                       # only the tests above, not the ones it builds on
    if name.startswith("test_") and name not in AutoSendTests.__dict__:
        setattr(AutoSendTests, name, None)
del Base
