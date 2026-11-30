
import sys
from pathlib import Path

# This is a manual live-data demonstration, not an isolated unit test.
if __name__ != "__main__":
    import unittest
    raise unittest.SkipTest("Run test_decision.py directly for the manual demo.")

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

from app.services.decision_service import (
    save_decision,
    get_decision,
    get_company_decisions
)


decision_id = save_decision(
    decision_type="lead_scoring",
    decision="Lead classified as qualified.",
    reasoning=(
        "The prospect has relevant service needs, "
        "but buying intent and project value need further validation."
    ),
    evidence=(
        "Existing research identifies a potential website "
        "optimization opportunity. No confirmed project request yet."
    ),
    weaknesses=(
        "Budget is unknown. Buying intent is unconfirmed. "
        "Research is based on an initial observation."
    ),
    recommended_action=(
        "Investigate the business further before prioritizing outreach."
    ),
    company_id=2,
    prospect_id=2,
    confidence_level="medium",
    score=65
)

print("Decision saved. ID:", decision_id)

decision = get_decision(decision_id)
print("Decision record:", decision)

history = get_company_decisions(2)
print("Company decision history:", len(history))

print("Decision intelligence test completed successfully.")
