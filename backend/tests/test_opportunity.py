
import sys
from pathlib import Path

# This is a manual live-data demonstration, not an isolated unit test.
if __name__ != "__main__":
    import unittest
    raise unittest.SkipTest("Run test_opportunity.py directly for the manual demo.")

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

from app.services.opportunity_service import analyze_company_opportunities


opportunities = analyze_company_opportunities(2)

print("Company opportunity analysis completed.")
print("Total opportunities:", len(opportunities))

for opportunity in opportunities:
    print("\n----------------------------")
    print("Company:", opportunity["company_name"])
    print("Finding:", opportunity["finding"])
    print("Suggested services:", opportunity["services"])
    print("Priority:", opportunity["priority"])
    print("Verification:", opportunity["verification_status"])
    print("Confidence:", opportunity["confidence_level"])
    print("Evidence:", opportunity["evidence"])
