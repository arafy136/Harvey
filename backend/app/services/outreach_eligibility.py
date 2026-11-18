
"""
Harvey Outreach Eligibility Engine

Separates prospect selection from permission to send outreach.
Checks permanent database suppression records before allowing outreach.
"""

from app.db.database import get_connection
from app.services.suppression_service import is_suppressed


def evaluate_outreach_eligibility(
    prospect_id,
    service_relevance_score,
    actual_need_score,
    business_suitable,
    opt_out=False,
    do_not_contact=False
):
    """Evaluate prospect suitability and contact readiness."""

    # Validate prospect ID
    if isinstance(prospect_id, bool) or not isinstance(prospect_id, int):
        raise ValueError("Prospect ID must be a whole number.")

    if prospect_id <= 0:
        raise ValueError("Prospect ID must be greater than zero.")

    # Validate scoring inputs
    if isinstance(service_relevance_score, bool) or not isinstance(
        service_relevance_score, int
    ):
        raise ValueError("Service relevance score must be a whole number.")

    if isinstance(actual_need_score, bool) or not isinstance(
        actual_need_score, int
    ):
        raise ValueError("Actual need score must be a whole number.")

    if not 0 <= service_relevance_score <= 25:
        raise ValueError("Service relevance score must be between 0 and 25.")

    if not 0 <= actual_need_score <= 20:
        raise ValueError("Actual need score must be between 0 and 20.")

    if not isinstance(business_suitable, bool):
        raise ValueError("Business suitability must be True or False.")

    if not isinstance(opt_out, bool) or not isinstance(do_not_contact, bool):
        raise ValueError("Contact restrictions must be True or False.")

    connection = get_connection()

    try:
        cursor = connection.cursor()

        # Retrieve prospect and company information
        prospect = cursor.execute("""
            SELECT
                p.id,
                p.company_id,
                p.email,
                p.contact_verification,
                c.name AS company_name,
                c.status AS company_status
            FROM prospects p
            JOIN companies c ON c.id = p.company_id
            WHERE p.id = ?
        """, (prospect_id,)).fetchone()

        if not prospect:
            raise ValueError("Prospect does not exist.")

        # Check permanent database suppression records
        # A unique placeholder allows company/prospect checks
        # even when the prospect has no email address.
        email_identifier = (
            prospect["email"]
            if prospect["email"]
            else f"__missing_email_prospect_{prospect_id}__"
        )

        suppression = is_suppressed(
            identifier_type="email",
            identifier_value=email_identifier,
            company_id=prospect["company_id"],
            prospect_id=prospect["id"]
        )

        reasons = []

        # 1. Evaluate contact restrictions first
        if opt_out or do_not_contact or suppression["suppressed"]:

            decision = "blocked"
            candidate = False
            ready_to_contact = False

            if suppression["suppressed"]:
                reasons.append(
                    f"Active database suppression: {suppression['reason']}."
                )

            if opt_out or do_not_contact:
                reasons.append(
                    "Contact restriction or opt-out is active."
                )

        # 2. Check company status
        elif prospect["company_status"] in {"inactive", "disqualified"}:

            decision = "blocked"
            candidate = False
            ready_to_contact = False

            reasons.append(
                "Company is inactive or disqualified."
            )

        # 3. Check business suitability
        elif not business_suitable:

            decision = "blocked"
            candidate = False
            ready_to_contact = False

            reasons.append(
                "Business is not suitable for the target service."
            )

        # 4. Check service relevance
        elif service_relevance_score < 10:

            decision = "research_required"
            candidate = False
            ready_to_contact = False

            reasons.append(
                "Service relevance needs further investigation."
            )

        # 5. Check actual business need
        elif actual_need_score < 5:

            decision = "research_required"
            candidate = False
            ready_to_contact = False

            reasons.append(
                "Potential business need needs further investigation."
            )

        # 6. Prospect qualifies for outreach pipeline
        else:

            candidate = True

            reasons.append(
                "Prospect is suitable for the outreach pipeline."
            )

            # Selection does not automatically authorize message sending.
            if (
                prospect["email"]
                and prospect["contact_verification"] == "verified"
            ):

                decision = "ready_to_contact"
                ready_to_contact = True

                reasons.append(
                    "Email is available and contact verification is complete."
                )

            else:

                decision = "outreach_candidate"
                ready_to_contact = False

                if not prospect["email"]:
                    reasons.append(
                        "Email is missing. Research an appropriate contact channel."
                    )

                if prospect["contact_verification"] != "verified":
                    reasons.append(
                        "Contact details are not verified. Verify before sending."
                    )

        return {
            "prospect_id": prospect_id,
            "company_name": prospect["company_name"],
            "decision": decision,
            "outreach_candidate": candidate,
            "ready_to_contact": ready_to_contact,
            "reasons": reasons,
            "service_relevance_score": service_relevance_score,
            "actual_need_score": actual_need_score,
            "business_suitable": business_suitable,
            "contact_verification": prospect["contact_verification"],
            "database_suppressed": suppression["suppressed"],
            "suppression_reason": suppression["reason"]
        }

    finally:
        connection.close()
