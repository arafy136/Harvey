"""Card links from Payment Studio, with a stand-in for the website."""

import json
from datetime import date
from unittest import mock

from app.services import card_service as cards, followup_service as fu, invoice_service as invoices
from tests import test_sales_day

Error = fu.FollowupError
CODE = "https://shop.example/wp-json/harvey-link/v1/run#" + "a" * 64


class Website:
    def __init__(self):
        self.links, self.mode, self.down, self.asked = {}, "live", False, []

    def __call__(self, payload, link=None):
        self.asked.append(payload["action"])
        if payload["action"] == "hello":
            return {"ready": True, "mode": self.mode}
        if payload["action"] == "create":
            self.links.setdefault(payload["ref"], {"url": f"https://shop.example/pay/{len(self.links)}/", "amount": round(payload["amount"] * 100), "currency": payload["currency"], "mode": self.mode, "status": "pending", "paid_at": 0})
        if self.down:
            raise Error("Harvey could not reach your website.")
        if payload["action"] == "create":
            return self.links[payload["ref"]]
        if payload["action"] == "status":
            return {"links": {r: self.links.get(r, {"status": "missing"}) for r in payload["refs"]}}
        found = self.links.get(payload["ref"], {"status": "missing"})
        if found["status"] == "pending":
            found["status"] = "canceled"
        return found

    def pay(self, status="paid"):
        list(self.links.values())[-1]["status"] = status


class Cards(test_sales_day.SalesDay):
    def setUp(self):
        super().setUp()
        self.real = cards._call
        self.site = Website()
        mock.patch.object(cards, "_call", self.site).start()
        cards.connect(CODE, "me@agency.com")
        self.item = invoices.create({"company": "Bakery", "person": "Sue Lopez", "lead_id": self.lead, "items": [{"service": "Logo", "price": 150.5}], "days": 7})["id"]

    def test_a_paid_link_marks_the_invoice_once(self):
        made = cards.make(self.item)
        self.assertEqual((made["link"]["status"], made["link"]["amount"], made["status"]), ("pending", 150.5, "draft"))
        self.assertIn(made["link"]["url"], invoices.as_text(self.item))
        self.assertIn(made["link"]["url"], invoices.as_html(self.item))
        with self.assertRaisesRegex(Error, "already"):
            cards.make(self.item)
        self.site.pay()
        self.assertEqual((cards.check(), cards.check()), (1, 0))
        fu._db("UPDATE card_links SET status = 'pending'")      # as if Harvey stopped before it wrote the end down
        cards.check()
        done = invoices.invoice(self.item)
        self.assertEqual((done["state"], [(p["amount"], p["how"]) for p in done["payments"]]), ("paid", [(150.5, "Card")]))
        self.assertNotIn("Pay by card", invoices.as_text(self.item))

    def test_a_test_payment_is_not_money(self):
        self.site.mode = "test"
        made = cards.make(self.item)
        self.assertNotIn(made["link"]["url"], invoices.as_text(self.item) + invoices.as_html(self.item))
        self.site.pay()
        cards.check()
        item = invoices.invoice(self.item)
        self.assertEqual((item["payments"], item["status"], item["link"]["status"]), ([], "draft", "paid"))
        self.site.mode = "live"
        self.assertEqual(cards.make(self.item)["link"]["mode"], "live")

    def test_no_answer_and_then_the_same_link(self):
        self.site.down = True
        with self.assertRaises(Error):
            cards.make(self.item)
        self.site.down = False
        cards.make(self.item)
        self.assertEqual(len(self.site.links), 1)

    def test_a_changed_invoice_closes_its_link(self):
        invoices.set_status(self.item, "sent")
        cards.make(self.item)
        invoices.pay(self.item, 50, date.today().isoformat())
        self.assertEqual(list(self.site.links.values())[0]["status"], "canceled")
        self.assertEqual(cards.make(self.item)["link"]["amount"], 100.5)
        self.site.pay()
        with self.assertRaisesRegex(Error, "just paid"):        # the client was faster than the owner
            invoices.pay(self.item, 100.5, date.today().isoformat())
        self.assertEqual(invoices.invoice(self.item)["paid"], 150.5)

    def test_cancelling_the_invoice_needs_the_website(self):
        invoices.set_status(self.item, "sent")
        cards.make(self.item)
        self.site.down = True
        with self.assertRaises(Error):
            invoices.set_status(self.item, "void")
        self.assertEqual(invoices.invoice(self.item)["status"], "sent")
        self.assertEqual(cards.disconnect()["left"], 1)
        self.assertEqual(invoices.set_status(self.item, "void")["status"], "void")

    def test_only_a_real_code_is_accepted(self):
        for bad in ("", "https://shop.example/", CODE.replace("https", "http"), CODE[:-1], "https://a@shop.example/harvey-link/v1/run#" + "a" * 64):
            with self.assertRaises(Error):
                cards.connect(bad, "me@agency.com")
        with self.assertRaises(Error):
            cards.connect(CODE, "nobody")
        self.assertNotIn("key", json.dumps(cards.status()))


for name in [n for n in dir(test_sales_day.SalesDay) if n.startswith("test_")]:
    setattr(Cards, name, None)                                  # those run in their own file
del name
