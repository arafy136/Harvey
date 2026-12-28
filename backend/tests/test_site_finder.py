"""Businesses that seem to have no website, and the monthly number in first emails. No internet: pages and the business list are stand-ins."""

from pathlib import Path
from unittest import mock

from app.services import followup_service as fu, lead_finder as finder, loss_estimate as estimate, places_book as book, site_finder, web_checks
from tests.test_lead_finder import FinderTests as _Base

CITY = "Portland, Oregon, USA"
SITES = {}


def page(url):
    host = web_checks.domain_of(url)
    if host not in SITES:
        raise web_checks.CheckError("gone")
    title, text = SITES[host]
    return {"url": f"https://{host}/", "title": title, "text": text, "emails": [], "phones": web_checks.PHONE_RE.findall(text), "socials": {}, "links": []}


class InTurn:
    def __init__(self, _workers):
        self.map = map

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


class SiteFinder(_Base):
    def setUp(self):
        super().setUp()
        SITES.clear()
        mock.patch.object(web_checks, "read_page", side_effect=page).start()
        mock.patch.object(book, "BOOK", Path(self.temp.name) / "places.db").start()
        mock.patch.object(finder, "_box", return_value=(-122.8, 45.4, -122.5, 45.6)).start()
        mock.patch.object(site_finder.time, "sleep").start()
        mock.patch.object(finder, "ThreadPoolExecutor", InTurn).start()          # this suite has no threads
        self.list = []
        mock.patch.object(book, "_rows", side_effect=lambda box: ("2026-12-16.0", self.list)).start()

    def lead(self, company, phone="+1-971-386-2165", key="osm:1"):
        finder._save({"key": key, "kind": "business", "source": "map", "status": "no_website", "company": company, "phone": phone, "place": CITY, "trade": "Cafés and bakeries"})
        return self.found(f"key = '{key}'")[0]["id"]

    def row(self, lead_id):
        return self.found(f"id = {lead_id}")[0]

    def test_a_website_from_the_list_counts_after_harvey_saw_the_phone_number_there(self):
        self.list = [("Harder Day Coffee Company", ["+19713862165"], ["https://harderdaycoffeecompany.com/"], ["hello@harderday.com"], ["https://www.facebook.com/234"], "open", 0.9)]
        SITES["harderdaycoffeecompany.com"] = ("Harder Day Coffee", "Call (971) 386-2165")
        lead = self.lead("Harder Day Coffee")
        self.assertEqual((1, 1, ""), finder.verify())
        row = self.row(lead)
        self.assertEqual(("waiting", "https://harderdaycoffeecompany.com/", "hello@harderday.com", "https://www.facebook.com/234"), (row["status"], row["website"], row["email"], row["social"]))
        self.assertIn("same phone number", row["note"])

    def test_the_same_business_twice_on_the_map_becomes_one(self):
        finder._save({"key": "site:harderday.com", "kind": "business", "source": "map", "status": "waiting", "company": "Harder Day Coffee Company", "website": "https://harderday.com", "place": CITY})
        SITES["harderday.com"] = ("Harder Day Coffee", "971-386-2165")
        lead = self.lead("Harder Day Coffee")
        finder.verify()
        self.assertEqual("known", self.row(lead)["status"])
        self.assertEqual("+1-971-386-2165", self.found("key = 'site:harderday.com'")[0]["phone"])

    def test_a_stranger_with_the_same_name_is_not_their_website(self):
        SITES["chickenking.com"] = ("Chicken King", "Best chicken in Lagos. Call 0801 234 5678")
        SITES["cafetoday.com"] = ("cafetoday.com", "This domain is for sale. Portland")
        for n, name in enumerate(("Chicken King", "Cafe Today")):
            lead = self.lead(name, key=f"osm:{n}")
            finder.verify()
            self.assertEqual(("no_website", ""), (self.row(lead)["status"], self.row(lead)["website"]))
            self.assertTrue(self.row(lead)["checked_at"])

    def test_a_listed_website_that_does_not_open_is_shown_as_maybe(self):
        self.list = [("Via Delizia", ["+19713862165"], ["http://viadelizia.com"], None, None, "open", 0.9)]
        lead = self.lead("Via Delizia")
        finder.verify()
        self.assertEqual(("no_website", "http://viadelizia.com"), (self.row(lead)["status"], self.row(lead)["maybe"]))

    def test_only_the_same_name_in_the_list_needs_the_city_on_the_page_too(self):
        self.list = [("Kure", ["+15035550000"], ["https://kurevapes.com"], None, None, "open", 0.9)]
        SITES["kurevapes.com"] = ("Kure", "Vape shops in Texas")
        lead = self.lead("Kure")
        finder.verify()
        self.assertEqual(("no_website", "https://kurevapes.com"), (self.row(lead)["status"], self.row(lead)["maybe"]))

    def test_one_dropped_connection_does_not_mean_no_website(self):
        self.list = [("Mud Coffee", ["+19713862165"], ["https://mudcoffee.net"], None, None, "open", 0.9)]
        good = {"url": "https://mudcoffee.net/", "title": "Mud Coffee", "text": "", "emails": [], "phones": [], "socials": {}, "links": []}
        lead = self.lead("Mud Coffee")
        with mock.patch.object(web_checks, "read_page", side_effect=[web_checks.CheckError("dropped"), good]):
            finder.verify()
        self.assertEqual("https://mudcoffee.net/", self.row(lead)["website"])

    def test_without_the_list_harvey_does_not_say_checked(self):
        lead = self.lead("Mud Coffee")
        with mock.patch.object(book, "_rows", side_effect=OSError("offline")):
            looked, found, problem = finder.verify()
        self.assertEqual((0, 0, ""), (looked, found, self.row(lead)["checked_at"]))
        self.assertIn("could not be read", problem)

    def test_closed_for_good_is_hidden(self):
        self.list = [("Mud Coffee", ["+19713862165"], None, None, ["https://www.facebook.com/1"], "permanently_closed", 0.9)]
        lead = self.lead("Mud Coffee")
        finder.verify()
        self.assertEqual("hidden", self.row(lead)["status"])

    def test_directories_and_social_pages_are_never_their_website(self):
        for url in ("https://www.yelp.com/biz/x", "https://facebook.com/x", "https://portland.citysearch.com/x"):
            self.assertIsNone(site_finder._open({"company": "X Cafe", "phone": "", "place": CITY}, url, True), url)

    # ------------------------------------------------------------ the monthly number

    def draft(self, body, niche="Restaurants", city="Leeds, UK", company="Sun Grill"):
        lead = fu._db("INSERT INTO followup_leads (email, company, sheet_row) VALUES (?, ?, 9)", (f"{len(self.asked)}{company}@x.com", company))
        self.asked.append("")
        fu._db("INSERT INTO scored_leads (day, file, company, asked, status, lead_id) VALUES ('2026-12-28', 'x', ?, ?, 'done', ?)", (company, f'{{"niche": "{niche}", "city": "{city}"}}', lead))
        return fu._db("INSERT INTO first_emails (lead_id, to_email, subject, body) VALUES (?, 'a@x.com', 's', ?)", (lead, body))

    def body(self, draft):
        return fu._db("SELECT body FROM first_emails WHERE id = ?", (draft,), "one")["body"]

    def test_the_number_is_an_if_and_can_be_changed_and_taken_out(self):
        text = "Greetings,\n\nFacts.\n\nThe good news is x.\n\nI'd be happy to jump on a call."
        draft = self.draft(text)
        self.assertEqual(1, estimate.update()["changed"])
        self.assertIn("if only 20 customers a month go elsewhere because of this, at about £30 each, that is around £600 missing every month", self.body(draft))
        self.assertLess(self.body(draft).index("£600"), self.body(draft).index("The good news"))
        estimate.update(numbers={"restaurants": [1, 1500]})
        self.assertIn("if only 1 customer a month goes elsewhere because of this, at about £1,500 each, that is around £1,500 missing", self.body(draft))
        self.assertEqual(1, self.body(draft).count("A rough number"))
        estimate.update(enabled=False)
        self.assertEqual(text, self.body(draft))
        for bad in ({"nothing": [1, 1]}, {"cafes": [0, 5]}, {"cafes": [5]}):
            with self.assertRaises(fu.FollowupError):
                estimate.update(numbers=bad)

    def test_the_owners_own_words_and_sent_emails_stay(self):
        own = self.draft("Hello.\n\nA rough number: about ten a week, I think.\n\nI'd be happy to jump on a call.")
        sent = self.draft("Hello.\n\nI'd be happy to jump on a call.", company="Other")
        fu._db("UPDATE first_emails SET status = 'sent' WHERE id = ?", (sent,))
        self.assertEqual(0, estimate.refresh())
        self.assertIn("ten a week", self.body(own))

    def test_kinds_and_money(self):
        for text, kind in (("Cafés and bakeries", "cafes"), ("Garages and car services", "garages"), ("Fish Window Cleaning", "painters"), ("Flooring", "flooring"), ("Flawless Skin", "other"), ("Texas Steakhouse", "restaurants"),
                           ("Dentists and clinics", "dentists"), ("Painters, gardeners, cleaners", "painters"), ("Lawyers and accountants", "lawyers"), ("Hotels and guest houses", "hotels"), ("Builders and roofers", "flooring")):
            self.assertEqual(kind, estimate.kind_of(text), text)
        self.assertEqual(["£", "£", "CA$", "$"], [estimate._currency("Leeds, UK"), estimate._currency("", "sue@bakery.co.uk"), estimate._currency("Toronto, Canada"), estimate._currency("", "a@b.com")])


for _name in [n for n in dir(_Base) if n.startswith("test_")]:         # only the setup of the other suite, not its tests again
    setattr(SiteFinder, _name, None)
del _Base
