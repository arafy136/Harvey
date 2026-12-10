import unittest
from app.services.freelancer_qualification import qualify_freelancer

class QualificationTests(unittest.TestCase):
    def test_attributed_website(self):
        r=qualify_freelancer("SEO", "Our website is https://sunnykitchen.com and we need SEO.")
        self.assertEqual(r["status"], "qualified")
        self.assertEqual(r["company_website"], "https://sunnykitchen.com")
    def test_reference_overrides_ownership_words(self):
        r=qualify_freelancer("SEO", "Our website should look like https://competitor.com as an example.")
        self.assertEqual(r["status"], "reference_only")
    def test_reference_then_real_site(self):
        r=qualify_freelancer("Website", "Example: competitor.com\nOur website is https://sunnykitchen.com")
        self.assertEqual(r["company_website"], "https://sunnykitchen.com")
    def test_email_and_bare_url_do_not_claim_identity(self):
        for text in ("email info@sunnykitchen.com", "Website: competitor.com", "Need a logo"):
            self.assertEqual(qualify_freelancer("Job", text)["status"], "needs_review")
    def test_named_business(self):
        result=qualify_freelancer("Logo", "Our company is called Sunny Kitchen. Need a logo.")
        self.assertEqual(result["status"], "qualified")
        self.assertEqual(result["company_name"], "Sunny Kitchen")
    def test_generic_company_description_is_not_a_name(self):
        self.assertEqual(qualify_freelancer("Logo", "Our company is a restaurant in London.")["status"], "needs_review")
    def test_original_lead(self):
        result=qualify_freelancer("Growth Leader", "Maintain and manage the entire OwnerFinancing.ai website.")
        self.assertEqual(result["company_website"], "https://OwnerFinancing.ai")
