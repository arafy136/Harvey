import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app.db import database
from app.db.schema import initialize_database
from app.services import deal_service as deals, followup_service as fu


class DealTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1])
        self.original = database.DATABASE_PATH
        database.DATABASE_PATH = Path(self.temp.name) / "test.db"
        initialize_database()
        self.addCleanup(mock.patch.stopall)
        mock.patch.object(fu, "write_back").start()
        self.opened = mock.patch.object(deals, "_open").start()
        self.lead = fu._db("INSERT INTO followup_leads (email, company, name, sheet_row, state) VALUES ('sue@bakery.com', 'Sun, Bakery', 'Sue Lopez', 2, 'replied')")
        rules = deals.rules()
        rules["prices"] = [{"service": "Business website", "unit": "project", "price": 1000}, {"service": "SEO", "unit": "month", "price": 200}]
        rules.pop("id")
        deals.save_rules(rules)

    def tearDown(self):
        database.DATABASE_PATH = self.original
        self.temp.cleanup()

    def make(self, **changes):
        return deals.save_proposal({"lead_id": self.lead, "discount": 10, "items": [{"service": "Business website", "unit": "project", "price": 1000, "details": "Five pages"}, {"service": "SEO", "unit": "month", "price": 200}]} | changes)

    def test_the_money(self):
        p = self.make()
        self.assertEqual(p["totals"], {"once": 1000, "off": 100, "total": 900, "monthly": 200, "upfront": 270})
        self.assertEqual((p["company"], p["person"], p["status"]), ("Sun, Bakery", "Sue Lopez", "draft"))
        text = deals.as_text(p["id"])
        for part in ("Hi Sue,", "USD 1,000", "Total: USD 900", "Monthly: USD 200", "USD 270 (30%)"):
            self.assertIn(part, text)

    def test_the_discount_limit_counts_a_lower_price_too(self):
        site = lambda price: [{"service": "business website", "unit": "project", "price": price}]
        self.make(discount=0, items=site(900))
        for discount, price in ((11, 1000), (5, 900), (0, 800), (10, 5)):
            with self.assertRaises(fu.FollowupError):
                self.make(discount=discount, items=site(price))
        with self.assertRaises(fu.FollowupError):
            self.make(items=[{"service": "SEO", "unit": "month", "price": 100}])
        with self.assertRaises(fu.FollowupError):
            self.make(items=[{"service": "New thing", "price": 0}])

    def test_sent_then_accepted_moves_the_deal_and_starts_the_client(self):
        p = self.make()
        with self.assertRaises(fu.FollowupError):
            deals.set_status(p["id"], "accepted")
        deals.set_status(p["id"], "sent")
        stage = lambda: fu._db("SELECT stage FROM followup_leads", (), "one")["stage"]
        self.assertEqual(stage(), "proposal")
        with self.assertRaises(fu.FollowupError):
            self.make() and deals.save_proposal({"company": "x", "items": []}, p["id"])
        deals.set_status(p["id"], "accepted")
        self.assertEqual(stage(), "won")
        found = deals.clients()["clients"]
        self.assertEqual([(c["company"], c["tasks"], c["done"]) for c in found], [("Sun, Bakery", len(deals.CHECKLIST), 0)])
        self.assertEqual(len(deals.clients()["clients"]), 1)
        task = deals.client(found[0]["id"])["checklist"][0]
        deals.onboarding.update_task_status(task["id"], "completed")
        self.assertEqual(deals.update_client(found[0]["id"], status="active_delivery", due="2027-02-01")["done"], 1)

    def test_a_lead_won_on_the_board_becomes_a_client(self):
        fu.set_stage(self.lead, "won")
        self.assertEqual(deals.clients()["clients"][0]["project_name"], "Project for Sun, Bakery")

    def test_meeting_file(self):
        with self.assertRaises(fu.FollowupError):
            deals.open_calendar(self.lead)
        fu.set_meeting(self.lead, "2027-01-05 14:00:00", "Zoom; price")
        self.assertEqual(deals.meetings()["meetings"][0]["note"], "Zoom; price")
        deals.open_calendar(self.lead)
        path = self.opened.call_args.args[0]
        text = path.read_text(encoding="utf-8")
        path.unlink()
        self.assertIn("DTSTART:20270105T140000Z", text)
        self.assertIn("Sun\\, Bakery", text)

    def test_the_page_never_runs_text_from_a_lead(self):
        p = self.make(company="<script>x</script>", intro="<img src=x>")
        page = deals.as_html(p["id"])
        self.assertNotIn("<script>", page)
        self.assertNotIn("<img", page)


if __name__ == "__main__":
    unittest.main()
