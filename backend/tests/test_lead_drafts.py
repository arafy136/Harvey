import unittest

from app.services import lead_hunter_service as hunter

SETTINGS = {"sender_name": "Ray Reid", "company_name": "The Nova Tek", "company_url": "https://thenovatek.com/",
            "portfolio": "https://behance.net/nova", "rates": "Quote about 75% of the client's budget. Shopify setups: 4-7 business days.",
            "always_include": "Mobile responsiveness and performance optimisation; 30 days of free support",
            "signature": "Ray Reid\nThe Nova Tek", "opt_out": 1, "style_sample": "Shopify Partner Collaborator ... Starter plan"}


def hunt(**extra):
    base = {"id": 1, "job_url": "https://www.freelancer.com/projects/branding/x", "client_info": "",
            "job_text": "Automotive Business Rebrand\n\nMy Grandpa started this shop. We need a primary logo, "
                        "banner designs and brand guidelines for FPS Motorworks. Send relevant portfolio examples.",
            "job": {"need": "A cohesive brand identity for FPS Motorworks", "budget": "250 - 750 USD",
                    "deliverables": ["Primary logo", "Banner designs", "Brand guidelines", "A Shopify theme setup"],
                    "what_to_send": ["Relevant portfolio examples"]},
            "company": {}, "company_name": "FPS Motorworks", "people": [{"name": "my Grandpa"}], "chosen_person": 0,
            "to_email": "", "checks": {}}
    base.update(extra)
    return base


class LeadDraftTests(unittest.TestCase):
    def test_people_names_are_checked(self):
        for bad in ("my Grandpa", "the owner", "Owner", "null", "Team 2", ""):
            self.assertFalse(hunter.looks_like_person(bad), bad)
        for good in ("Sheida", "Talal Abulshamat", "Mary-Jane O'Neil"):
            self.assertTrue(hunter.looks_like_person(good), good)

    def test_the_draft_holds_only_real_facts(self):
        subject, body = hunter.compose_draft(hunt(), SETTINGS)
        self.assertTrue(body.startswith("Greetings,"))                   # "my Grandpa" is not a name
        self.assertIn("* Primary logo", body)
        self.assertNotIn("Shopify", body)                                 # not in the post, nor from the style sample
        self.assertNotIn("Mobile responsiveness", body)                   # a web extra on a branding job
        self.assertNotIn("[", body)                                       # never a placeholder
        self.assertIn("Fixed Price: $560 USD", body)                      # about 75% of 750
        self.assertNotIn("Turnaround", body)                              # the owner's 4-7 days is for Shopify setups
        self.assertIn("* https://behance.net/nova", body)
        self.assertNotIn("won't follow up", body)                         # a platform proposal has no opt-out
        self.assertEqual(subject, "Automotive Business Rebrand for FPS Motorworks")

    def test_a_title_case_need_and_a_copied_opening(self):
        _s, body = hunter.compose_draft(hunt(job={"need": "Complete Modern Website Redesign", "deliverables": []}), SETTINGS)
        self.assertIn("requirement on Freelancer: complete modern website redesign", body)
        from unittest import mock
        h = hunt(job_text="Website redesign\n\nPlease provide a complete redesign of my website so it looks modern.")
        with mock.patch.object(hunter, "ask", return_value=({"sentence": "Please provide a complete redesign of my website."}, [], "local")):
            self.assertEqual(hunter._opening_line(h), "")
        with mock.patch.object(hunter, "ask", return_value=({"sentence": "You want a complete redesign so the website looks modern."}, [], "local")):
            self.assertTrue(hunter._opening_line(h).startswith("You want"))

    def test_screening_word_and_web_extras(self):
        text = ("Landing pages for our Shopify store\n\nStart your proposal with the word CONVERT. "
                "We need sales pages and upsell pages on Shopify.")
        subject, body = hunter.compose_draft(hunt(job_text=text, to_email="a@b.com", people=[{"name": "Talal"}],
                                                  job={"need": "landing pages for our Shopify store",
                                                       "deliverables": ["Sales pages", "Upsell pages"]}), SETTINGS)
        self.assertTrue(body.startswith("CONVERT\n\nGreetings Talal,"))
        self.assertIn("* Mobile responsiveness and performance optimisation", body)
        self.assertIn("Estimated Turnaround: 4-7 business days", body)   # a Shopify job: the rule applies
        self.assertIn("won't follow up", body)


if __name__ == "__main__":
    unittest.main()
