import unittest
from datetime import date, timedelta
from unittest import mock

from app.services import away_service as away, followup_service as fu
from tests import test_followups as base

SENT = date(2026, 12, 24)
CASES = [
    ("2027-01-18", "Our Showroom is closed for the Christmas and New Year break and will reopen on Monday, 18 January 20207, with installations resuming on Tuesday, 5 January."),
    ("2027-01-13", "Please note that we will be on break and the showroom closed until 10am Jan 13th 2027.\nEmails will be monitored."),
    ("2026-12-28", "Closing early on Thursday, 12/24 at 1:00 PM and closed all day on Friday, 12/25.\nWe will resume normal business hours on Monday, 12/28."),
    ("2027-01-05", "We are closed 24/12 and back 5/1/27. Urgent? We are here 24/7 on 0410 404 007."),
    ("2027-01-04", "Closed Dec 24 - Jan 3."),
    ("2027-01-04", "Merry Christmas! We are closed for the holidays."),
    ("2026-12-28", "I am out of the office and will be back on Monday."),
    ("2026-12-31", "I am currently out of the office. I will reply when I return."),
    ("None", "Thank you for your email. We will reply within 24 hours. Open Monday to Friday 9-5."),
    ("None", "See who viewed your page. Get 5.8x more views"),
]


class BackOnTests(unittest.TestCase):
    def test_the_day_they_are_back(self):
        for want, text in CASES:
            with self.subTest(text=text[:50]):
                self.assertEqual(str(away.back_on("Automatic reply", text, SENT)), want)


class AwayTests(unittest.TestCase):
    setUp, tearDown = base.FollowupTests.setUp, base.FollowupTests.tearDown

    def holiday(self, item, back, sender=None):
        box = fu._db("SELECT id FROM followup_mailboxes LIMIT 1", (), "one")["id"]
        fu._db("""INSERT INTO inbox_messages (mailbox_id, folder, valid, uid, side, kind, subject, from_address, at, text)
                  VALUES (?, 'INBOX', '1', 900, 'them', 'auto', 'Automatic reply', ?, ?, ?)""",
               (box, sender or item["to_email"], fu._iso(fu._now()), f"We are closed and reopen on {back:%d %B %Y}."))

    def test_a_follow_up_waits_until_the_day_after_they_are_back(self):
        fu.run_cycle()
        item = fu.queue()[0]
        today = fu._now().astimezone().date()
        self.holiday(item, today + timedelta(days=10))
        fu._db("UPDATE followup_queue SET status = 'approved' WHERE id = ?", (item["id"],))
        with mock.patch.object(fu, "_in_window", return_value=True):
            fu.run_cycle()
            self.assertEqual(base.FakeSmtp.sent, [])
            with self.assertRaisesRegex(ValueError, "on holiday until"):
                fu.approve(item["id"])
            lead = next(l for l in fu.leads() if l["id"] == item["lead_id"])
            self.assertEqual((lead["state"], lead["away_until"]), ("waiting", (today + timedelta(days=10)).isoformat()))
            self.assertEqual(fu._parse(lead["next_at"]).astimezone().date(), today + timedelta(days=11))
            self.assertEqual(fu.queue()[0]["goes_out_at"][:10], (today + timedelta(days=11)).isoformat())
            now = fu._now()
            with mock.patch.object(fu, "_now", side_effect=lambda: now + timedelta(days=11)):      # back since yesterday
                fu.run_cycle()
        self.assertEqual(len(base.FakeSmtp.sent), 1)

    def test_a_pause_holds_every_follow_up_and_ends_by_itself(self):
        fu.run_cycle()
        item = fu.queue()[0]
        fu._db("UPDATE followup_queue SET status = 'approved' WHERE id = ?", (item["id"],))
        day = fu._now().astimezone().date() + timedelta(days=9)
        fu.pause(day.isoformat())
        with mock.patch.object(fu, "_in_window", return_value=True):
            fu.schedule()                                            # the pause is not over: it stays off
            fu.run_cycle()
            with self.assertRaisesRegex(ValueError, "All follow-ups are paused"):
                fu.approve(item["id"])
            self.assertEqual((base.FakeSmtp.sent, fu.settings()["enabled"]), ([], False))
            self.assertEqual(fu.queue()[0]["goes_out_at"][:10], day.isoformat())
            days = [fu._parse(l["next_at"]).astimezone().date() for l in fu.leads() if l["next_at"]]
            self.assertTrue(days and min(days) >= day)
            now = fu._now()
            with mock.patch.object(fu, "_now", side_effect=lambda: now + timedelta(days=9)):
                fu.schedule()
                self.assertEqual((fu.settings()["enabled"], fu.settings()["paused_until"]), (True, ""))
                fu.run_cycle()
        self.assertEqual(len(base.FakeSmtp.sent), 1)

    def test_a_holiday_reply_from_someone_else_holds_nothing(self):
        fu.run_cycle()
        self.holiday(fu.queue()[0], fu._now().date() + timedelta(days=10), "stranger@elsewhere.test")
        self.assertEqual(away.refresh(), 0)


if __name__ == "__main__":
    unittest.main()
