
import sys
from pathlib import Path

# This is a manual live-data demonstration, not an isolated unit test.
if __name__ != "__main__":
    import unittest
    raise unittest.SkipTest("Run test_research.py directly for the manual demo.")

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

from app.services.research_service import (
    save_company_research,
    get_company_research,
    get_research_by_id
)


# Use the existing test company (ID: 2)
research_id = save_company_research(
    company_id=2,
    research_type="website",
    finding="Website may need better mobile optimization.",
    evidence="Initial test observation. No live website audit performed.",
    source_url="https://harvey-test.example",
    related_service="Web Development",
    confidence_level="low",
    verification_status="estimated",
    estimated_impact="Potential improvement in mobile user experience."
)

print("Research saved. ID:", research_id)

research = get_research_by_id(research_id)
print("Single research record:", research)

all_research = get_company_research(2)
print("Total research records:", len(all_research))

print("Research test completed successfully.")
