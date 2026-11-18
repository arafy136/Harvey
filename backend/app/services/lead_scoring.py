
import json
from app.db.database import get_connection


SCORING_WEIGHTS = {
    "service_relevance": 25,
    "actual_need": 20,
    "buying_intent": 20,
    "project_value": 15,
    "decision_maker_access": 10,
    "business_credibility": 10,
}

CATEGORY_LABELS = {
    "service_relevance": "Service relevance",
    "actual_need": "Actual business need",
    "buying_intent": "Buying intent",
    "project_value": "Project value",
    "decision_maker_access": "Decision-maker access",
    "business_credibility": "Business credibility",
}




def calculate_lead_score(criteria):
    """
    Calculate an evidence-based lead score.

    Unknown criteria are excluded from the confirmed score.
    Confirmed weak criteria can receive zero points.
    """

    if not isinstance(criteria, dict):
        raise ValueError("Criteria must be provided as a dictionary.")

    score = 0
    maximum_possible_score = 0
    breakdown = {}

    for criterion, maximum in SCORING_WEIGHTS.items():

        assessment = criteria.get(criterion)

        if assessment is None:
            assessment = {"assessment_status": "unknown"}

        if not isinstance(assessment, dict):
            raise ValueError(
                f"{criterion} must be provided as an assessment dictionary."
            )

        status = assessment.get("assessment_status")

        # Unknown information is recorded, not treated as zero.
        if status == "unknown":
            breakdown[criterion] = {
                "score": None,
                "maximum": maximum,
                "assessment_status": "unknown",
                "reason": "Information not provided.",
                "evidence": None,
                "confidence": "low"
            }
            continue

        if status not in {"confirmed", "weak"}:
            raise ValueError(
                f"{criterion} must have confirmed, weak, or unknown assessment status."
            )

        value = assessment.get("score")

        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"{criterion} score must be a number.")

        if value < 0 or value > maximum:
            raise ValueError(
                f"{criterion} score must be between 0 and {maximum}."
            )

        if value != int(value):
            raise ValueError(f"{criterion} score must be a whole number.")

        value = int(value)

        reason = assessment.get("reason")
        evidence = assessment.get("evidence")
        confidence = assessment.get("confidence", "medium")

        if not isinstance(reason, str) or not reason.strip():
            raise ValueError(f"{criterion} requires a reason.")

        if not isinstance(evidence, str) or not evidence.strip():
            raise ValueError(f"{criterion} requires supporting evidence.")

        if confidence not in {"high", "medium", "low"}:
            raise ValueError(f"{criterion} has invalid confidence.")

        if status == "weak" and value > maximum * 0.6:
            raise ValueError(
                f"{criterion}: weak assessment cannot exceed 60% of maximum."
            )

        if status == "confirmed" and value <= maximum * 0.6:
            raise ValueError(
                f"{criterion}: use weak status for scores at or below 60%."
            )

        breakdown[criterion] = {
            "score": value,
            "maximum": maximum,
            "assessment_status": status,
            "reason": reason.strip(),
            "evidence": evidence.strip(),
            "confidence": confidence
        }

        score += value
        maximum_possible_score += maximum

    evidence_coverage = round(
        (maximum_possible_score / sum(SCORING_WEIGHTS.values())) * 100
    )

    return {
        "total_score": score,
        "maximum_possible_score": maximum_possible_score,
        "possible_score": 100,
        "evidence_coverage": evidence_coverage,
        "breakdown": breakdown
    }





def get_qualification_status(score, maximum_possible_score=100):
    """
    Determine qualification status while accounting
    for unknown scoring categories.
    """

    if isinstance(score, bool) or not isinstance(score, int):
        raise ValueError("Lead score must be a whole number.")

    if isinstance(maximum_possible_score, bool) or not isinstance(
        maximum_possible_score, int
    ):
        raise ValueError("Maximum possible score must be a whole number.")

    if not 0 <= score <= maximum_possible_score <= 100:
        raise ValueError("Invalid scoring range.")

    def classify(value):
        if value >= 80:
            return "high_priority"
        elif value >= 60:
            return "qualified"
        elif value >= 40:
            return "potential"
        return "skip_monitor"

    # Unknown categories could still contribute these points.
    highest_possible_score = score + (100 - maximum_possible_score)

    lowest_status = classify(score)
    highest_status = classify(highest_possible_score)

    # If unknown information could change the classification,
    # more research is required.
    if lowest_status != highest_status:
        return "needs_research"

    return lowest_status




def build_lead_mindbox(score, status, breakdown, evidence):
    """Build an evidence-grounded lead decision mindbox."""

    strengths = []
    weaknesses = []
    unknowns = []
    research_gaps = []

    for criterion, values in breakdown.items():
        label = CATEGORY_LABELS[criterion]
        assessment_status = values["assessment_status"]

        if assessment_status == "unknown":
            unknowns.append(
                f"{label}: Information is currently unavailable."
            )
            research_gaps.append(
                f"Investigate {label.lower()} and collect supporting evidence."
            )
            continue

        points = values["score"]
        maximum = values["maximum"]
        reason = values["reason"]
        supporting_evidence = values["evidence"]
        confidence = values["confidence"]

        percentage = (points / maximum) * 100

        finding = (
            f"{label}: {points}/{maximum} points. "
            f"Reason: {reason} "
            f"Evidence: {supporting_evidence} "
            f"Confidence: {confidence}."
        )

        if assessment_status == "confirmed" and percentage >= 70:
            strengths.append(finding)

        elif assessment_status == "weak":
            weaknesses.append(finding)
            research_gaps.append(
                f"Investigate how {label.lower()} could be improved "
                "or whether new evidence changes this assessment."
            )

    if not strengths:
        strengths.append("No confirmed strong scoring areas identified.")

    if not weaknesses:
        weaknesses.append("No confirmed weak scoring areas identified.")

    if not unknowns:
        unknowns.append("No unknown scoring categories remain.")

    if status == "needs_research":
        decision = "Research required"
        recommendation = (
            "Do not finalize lead qualification yet. "
            "Investigate the missing scoring categories and reassess "
            "when sufficient evidence becomes available."
        )

    elif status == "high_priority":
        decision = "High-priority lead"
        recommendation = (
            "Prioritize personalized outreach while validating "
            "any remaining uncertainties."
        )

    elif status == "qualified":
        decision = "Qualified lead"
        recommendation = (
            "Proceed with focused research and personalized outreach. "
            "Investigate weaker scoring categories."
        )

    elif status == "potential":
        decision = "Potential lead"
        recommendation = (
            "Gather additional business and buying-intent evidence "
            "before investing significant outreach effort."
        )

    else:
        decision = "Low-priority lead"
        recommendation = (
            "Keep this prospect under monitoring. "
            "Reassess when new evidence or a relevant opportunity appears."
        )

    total_possible = sum(SCORING_WEIGHTS.values())
    confirmed_maximum = sum(
        values["maximum"]
        for values in breakdown.values()
        if values["assessment_status"] != "unknown"
    )

    evidence_coverage = round(
        (confirmed_maximum / total_possible) * 100
    )

    reasoning = (
        f"Confirmed score: {score}/{confirmed_maximum}. "
        f"Overall possible score range: "
        f"{score}-{score + (total_possible - confirmed_maximum)}/100. "
        f"Evidence coverage: {evidence_coverage}%. "
        f"Qualification status: {status}. "
        f"Strengths: {' '.join(strengths)} "
        f"Weaknesses: {' '.join(weaknesses)} "
        f"Unknowns: {' '.join(unknowns)}"
    )

    confidence = (
        "low" if evidence_coverage < 50
        else "medium" if evidence_coverage < 80
        else "high"
    )

    return {
        "decision": decision,
        "reasoning": reasoning,
        "strengths": strengths,
        "weaknesses": weaknesses,
        "unknowns": unknowns,
        "research_gaps": research_gaps,
        "recommended_action": recommendation,
        "confidence_level": confidence,
        "evidence_coverage": evidence_coverage,
        "evidence": evidence,
        "confidence_note": (
            "Confidence reflects evidence coverage only. "
            "It does not independently verify the quality or accuracy "
            "of the supplied evidence."
        )
    }




def update_lead_score(prospect_id, criteria, evidence):
    """
    Calculate and save evidence-based prospect scoring,
    scoring history, and Decision Intelligence records.
    """

    if not isinstance(evidence, str) or not evidence.strip():
        raise ValueError("Scoring evidence is required.")

    result = calculate_lead_score(criteria)

    score = result["total_score"]
    maximum_possible_score = result["maximum_possible_score"]

    status = get_qualification_status(
        score,
        maximum_possible_score
    )

    mindbox = build_lead_mindbox(
        score,
        status,
        result["breakdown"],
        evidence.strip()
    )

    connection = get_connection()

    try:
        cursor = connection.cursor()

        prospect = cursor.execute("""
            SELECT id, company_id, lead_score, qualification_status
            FROM prospects
            WHERE id = ?
        """, (prospect_id,)).fetchone()

        if not prospect:
            raise ValueError("Prospect does not exist.")

        previous_score = prospect["lead_score"]
        previous_status = prospect["qualification_status"]
        company_id = prospect["company_id"]

        # Update the prospect's current score and status.
        cursor.execute("""
            UPDATE prospects
            SET lead_score = ?,
                qualification_status = ?,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
        """, (score, status, prospect_id))

        # Preserve scoring history.
        cursor.execute("""
            INSERT INTO lead_score_history (
                prospect_id,
                previous_score,
                new_score,
                previous_status,
                new_status,
                scoring_breakdown,
                evidence
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (
            prospect_id,
            previous_score,
            score,
            previous_status,
            status,
            json.dumps(result["breakdown"]),
            evidence.strip()
        ))

        # Preserve the complete decision evidence.
        decision_evidence = {
            "original_evidence": evidence.strip(),
            "scoring_breakdown": result["breakdown"],
            "confirmed_score": score,
            "maximum_possible_score": maximum_possible_score,
            "possible_score": result["possible_score"],
            "evidence_coverage": result["evidence_coverage"],
            "strengths": mindbox["strengths"],
            "weaknesses": mindbox["weaknesses"],
            "unknowns": mindbox["unknowns"],
            "research_gaps": mindbox["research_gaps"],
            "confidence_note": mindbox["confidence_note"]
        }

        # Save the Decision Intelligence record.
        cursor.execute("""
            INSERT INTO decision_records (
                company_id,
                prospect_id,
                decision_type,
                decision,
                reasoning,
                evidence,
                weaknesses,
                recommended_action,
                confidence_level,
                score
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            company_id,
            prospect_id,
            "lead_scoring",
            mindbox["decision"],
            mindbox["reasoning"],
            json.dumps(decision_evidence),
            json.dumps({
                "weaknesses": mindbox["weaknesses"],
                "unknowns": mindbox["unknowns"],
                "research_gaps": mindbox["research_gaps"]
            }),
            mindbox["recommended_action"],
            mindbox["confidence_level"],
            score
        ))

        decision_id = cursor.lastrowid

        connection.commit()

        return {
            "prospect_id": prospect_id,
            "previous_score": previous_score,
            "total_score": score,
            "maximum_possible_score": maximum_possible_score,
            "possible_score": result["possible_score"],
            "evidence_coverage": result["evidence_coverage"],
            "previous_status": previous_status,
            "qualification_status": status,
            "breakdown": result["breakdown"],
            "evidence": evidence.strip(),
            "decision_id": decision_id,
            "mindbox": mindbox
        }

    except Exception:
        connection.rollback()
        raise

    finally:
        connection.close()
