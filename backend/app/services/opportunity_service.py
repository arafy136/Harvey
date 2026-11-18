
from app.db.database import get_connection


VALID_PRIORITIES = {"high", "medium", "low"}


def analyze_company_opportunities(company_id):
    """
    Analyze company research and identify potential
    Nova Tek service opportunities.
    """

    connection = get_connection()

    try:
        cursor = connection.cursor()

        company = cursor.execute("""
            SELECT id, name, industry, website
            FROM companies
            WHERE id = ?
        """, (company_id,)).fetchone()

        if not company:
            raise ValueError("Company does not exist.")

        research = cursor.execute("""
            SELECT *
            FROM company_research
            WHERE company_id = ?
            ORDER BY researched_at DESC
        """, (company_id,)).fetchall()

        opportunities = []

        service_keywords = {
            "Web Development": [
                "website", "mobile optimization",
                "outdated design", "slow website",
                "user experience"
            ],
            "SEO": [
                "seo", "search ranking", "organic traffic",
                "search visibility"
            ],
            "SaaS Development": [
                "automation", "manual process",
                "software platform", "workflow"
            ],
            "Mobile App Development": [
                "mobile app", "mobile application",
                "app development"
            ],
            "Web Application Development": [
                "web application", "dashboard",
                "client portal", "custom software"
            ],
            "Graphics Design": [
                "branding", "graphic design",
                "visual identity", "design assets"
            ],
            "Social Media Marketing": [
                "social media", "engagement",
                "content marketing"
            ]
        }

        for record in research:
            finding_text = (
                str(record["finding"]) + " " +
                str(record["evidence"]) + " " +
                str(record["research_type"])
            ).lower()

            matched_services = []

            for service, keywords in service_keywords.items():
                if any(keyword in finding_text for keyword in keywords):
                    matched_services.append(service)

            if record["related_service"]:
                if record["related_service"] in service_keywords:
                    if record["related_service"] not in matched_services:
                        matched_services.append(record["related_service"])

            if not matched_services:
                continue

            verification = record["verification_status"]
            confidence = record["confidence_level"]

            if verification == "verified" and confidence == "high":
                priority = "high"
            elif verification == "verified" or confidence == "medium":
                priority = "medium"
            else:
                priority = "low"

            opportunities.append({
                "research_id": record["id"],
                "company_id": company["id"],
                "company_name": company["name"],
                "finding": record["finding"],
                "evidence": record["evidence"],
                "source_url": record["source_url"],
                "services": matched_services,
                "priority": priority,
                "verification_status": verification,
                "confidence_level": confidence,
                "estimated_impact": record["estimated_impact"]
            })

        return opportunities

    finally:
        connection.close()
