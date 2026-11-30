
import sys
from pathlib import Path

# This is a manual live-data demonstration, not an isolated unit test.
if __name__ != "__main__":
    import unittest
    raise unittest.SkipTest("Run test_lead_mindbox.py directly for the manual demo.")

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

from app.services.lead_scoring import update_lead_score
from app.services.decision_service import get_prospect_decisions


result = update_lead_score(
    prospect_id=2,
    criteria={
        "service_relevance": {
            "score": 20,
            "assessment_status": "confirmed",
            "reason": "The business has a website that may benefit from optimization.",
            "evidence": "Initial website research identified potential optimization needs.",
            "confidence": "medium"
        },
        "actual_need": {
            "score": 15,
            "assessment_status": "confirmed",
            "reason": "A potential website improvement need has been identified.",
            "evidence": "Initial research indicates possible website optimization opportunities.",
            "confidence": "medium"
        },
        "buying_intent": {
            "assessment_status": "unknown"
        },
        "project_value": {
            "assessment_status": "unknown"
        },
        "decision_maker_access": {
            "assessment_status": "unknown"
        },
        "business_credibility": {
            "assessment_status": "unknown"
        }
    },
    evidence=(
        "Test evidence: potential website optimization need identified. "
        "Buying intent and budget are not confirmed. "
        "Decision-maker access and business credibility require verification."
    )
)

print("\nLEAD SCORE")
print("Confirmed score:", result["total_score"])
print("Maximum confirmed points:", result["maximum_possible_score"])
print("Possible score:", result["possible_score"])
print("Evidence coverage:", result["evidence_coverage"], "%")
print("Qualification status:", result["qualification_status"])

print("\nSCORING BREAKDOWN")

for category, values in result["breakdown"].items():
    print(f"\n{category}:")
    print("Score:", values["score"])
    print("Maximum:", values["maximum"])
    print("Assessment:", values["assessment_status"])

    if values["assessment_status"] != "unknown":
        print("Reason:", values["reason"])
        print("Evidence:", values["evidence"])
        print("Confidence:", values["confidence"])

print("\nHARVEY'S MIND BOX")

for key, value in result["mindbox"].items():
    print(f"\n{key}: {value}")

print("\nSAVED DECISION ID:", result["decision_id"])

history = get_prospect_decisions(2)
print("Total prospect decisions:", len(history))

print("\nLEAD MINDBOX TEST COMPLETED.")
