"""Read-only operational summary for Harvey's command-centre dashboard."""

from app.db.database import get_connection


def _count(connection, query, parameters=()):
    return connection.execute(query, parameters).fetchone()[0]


def get_dashboard_summary():
    """Return the team's live pipeline, outreach, and delivery pulse."""

    connection = get_connection()
    try:
        company_count = _count(connection, "SELECT COUNT(*) FROM companies")
        prospect_count = _count(connection, "SELECT COUNT(*) FROM prospects")
        verified_contacts = _count(connection, """
            SELECT COUNT(*)
            FROM prospects
            WHERE email IS NOT NULL
              AND TRIM(email) != ''
              AND contact_verification = 'verified'
        """)
        pending_approvals = _count(connection, """
            SELECT COUNT(*) FROM outreach_drafts
            WHERE status = 'pending_approval'
        """)
        approved_drafts = _count(connection, """
            SELECT COUNT(*) FROM outreach_drafts
            WHERE status = 'approved'
        """)
        active_onboardings = _count(connection, """
            SELECT COUNT(*) FROM client_onboardings
            WHERE status NOT IN ('complete', 'paused')
        """)
        blocked_tasks = _count(connection, """
            SELECT COUNT(*) FROM onboarding_tasks
            WHERE status = 'blocked'
        """)

        pipeline_rows = connection.execute("""
            SELECT qualification_status, COUNT(*) AS total
            FROM prospects
            GROUP BY qualification_status
        """).fetchall()
        pipeline_counts = {row["qualification_status"]: row["total"] for row in pipeline_rows}
        pipeline = [
            {
                "key": "new",
                "label": "New leads",
                "count": pipeline_counts.get("new", 0),
                "tone": "blue",
            },
            {
                "key": "needs_research",
                "label": "Need research",
                "count": pipeline_counts.get("needs_research", 0),
                "tone": "amber",
            },
            {
                "key": "qualified",
                "label": "Qualified",
                "count": pipeline_counts.get("qualified", 0),
                "tone": "green",
            },
        ]

        recent_companies = connection.execute("""
            SELECT companies.id, companies.name, companies.industry,
                   companies.country, COUNT(prospects.id) AS prospect_count
            FROM companies
            LEFT JOIN prospects ON prospects.company_id = companies.id
            GROUP BY companies.id
            ORDER BY companies.updated_at DESC, companies.id DESC
            LIMIT 4
        """).fetchall()

        actions = []
        if not company_count:
            actions.append({
                "page": "pipeline",
                "title": "Add your first company",
                "detail": "Start the pipeline with a company record.",
                "priority": "primary",
            })
        elif not prospect_count:
            actions.append({
                "page": "pipeline",
                "title": "Add a decision-maker",
                "detail": "Open a company and capture the right contact.",
                "priority": "primary",
            })
        if prospect_count > verified_contacts:
            actions.append({
                "page": "pipeline",
                "title": "Verify contact details",
                "detail": f"{prospect_count - verified_contacts} contact(s) still need verification.",
                "priority": "attention",
            })
        if pending_approvals:
            actions.append({
                "page": "outreach",
                "title": "Review outreach drafts",
                "detail": f"{pending_approvals} draft(s) await administrator approval.",
                "priority": "attention",
            })
        if blocked_tasks:
            actions.append({
                "page": "onboarding",
                "title": "Unblock delivery work",
                "detail": f"{blocked_tasks} delivery task(s) are marked blocked.",
                "priority": "attention",
            })
        if not actions:
            actions.append({
                "page": "pipeline",
                "title": "Review your active pipeline",
                "detail": "Keep research and lead decisions evidence-led.",
                "priority": "primary",
            })

        return {
            "metrics": {
                "companies": company_count,
                "prospects": prospect_count,
                "verified_contacts": verified_contacts,
                "pending_approvals": pending_approvals,
                "approved_drafts": approved_drafts,
                "active_onboardings": active_onboardings,
                "blocked_tasks": blocked_tasks,
            },
            "pipeline": pipeline,
            "actions": actions[:4],
            "recent_companies": [dict(company) for company in recent_companies],
        }
    finally:
        connection.close()
