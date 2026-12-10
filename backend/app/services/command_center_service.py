"""Live numbers for the Mission control command center.

Every figure is counted from Harvey's own database at request time; nothing
here is estimated or invented. Empty systems return zeros.
"""

from app.db.database import get_connection


def _one(connection, sql, params=()):
    row = connection.execute(sql, params).fetchone()
    return row[0] if row and row[0] is not None else 0


def get_command_center():
    connection = get_connection()
    try:
        leads = {row["status"]: row["total"] for row in connection.execute(
            "SELECT status, COUNT(*) AS total FROM lead_signals GROUP BY status").fetchall()}
        leads_today = _one(connection, "SELECT COUNT(*) FROM lead_signals WHERE date(created_at) = date('now')")
        drafts = {row["status"]: row["total"] for row in connection.execute(
            "SELECT status, COUNT(*) AS total FROM outreach_drafts GROUP BY status").fetchall()}

        agents = [dict(row) for row in connection.execute("""
            SELECT a.id, a.name, a.title, a.status, a.brain, a.role_key,
                   (SELECT r.summary FROM agent_runs r WHERE r.agent_id = a.id ORDER BY r.id DESC LIMIT 1) AS last_summary,
                   (SELECT r.status FROM agent_runs r WHERE r.agent_id = a.id ORDER BY r.id DESC LIMIT 1) AS last_run_status,
                   (SELECT t.title FROM agent_tasks t WHERE t.assignee_agent_id = a.id AND t.status = 'in_progress'
                     ORDER BY t.id LIMIT 1) AS current_task,
                   (SELECT COUNT(*) FROM agent_tasks t WHERE t.assignee_agent_id = a.id AND t.status = 'todo') AS queued,
                   (SELECT COUNT(*) FROM agent_tasks t WHERE t.assignee_agent_id = a.id AND t.status = 'done') AS done
            FROM agents a WHERE a.archived_at IS NULL ORDER BY a.reports_to_agent_id IS NOT NULL, a.id""").fetchall()]

        tasks = {row["status"]: row["total"] for row in connection.execute(
            "SELECT status, COUNT(*) AS total FROM agent_tasks GROUP BY status").fetchall()}
        goals_active = _one(connection, "SELECT COUNT(*) FROM agent_goals WHERE status = 'active'")
        goals_achieved = _one(connection, "SELECT COUNT(*) FROM agent_goals WHERE status = 'achieved'")
        runs = {row["status"]: row["total"] for row in connection.execute("""
            SELECT status, COUNT(*) AS total FROM agent_runs
            WHERE started_at >= datetime('now', '-7 days') GROUP BY status""").fetchall()}
        hourly = {row["hour"]: row["total"] for row in connection.execute("""
            SELECT CAST((julianday('now') - julianday(started_at)) * 24 AS INTEGER) AS hour, COUNT(*) AS total
            FROM agent_runs WHERE started_at >= datetime('now', '-24 hours') GROUP BY hour""").fetchall()}
        approvals = (_one(connection, "SELECT COUNT(*) FROM agent_approvals WHERE status = 'pending'")
                     + drafts.get("pending_approval", 0))

        activity = [dict(row) for row in connection.execute("""
            SELECT event_type, message, created_at FROM agent_activity ORDER BY id DESC LIMIT 6""").fetchall()]
        mission = connection.execute("""
            SELECT id, outcome, status FROM autonomous_missions
            WHERE status NOT IN ('completed', 'cancelled') ORDER BY id DESC LIMIT 1""").fetchone()
        missions_active = _one(connection,
                               "SELECT COUNT(*) FROM autonomous_missions WHERE status NOT IN ('completed', 'cancelled')")
        folders = _one(connection, "SELECT COUNT(*) FROM desktop_folders WHERE enabled = 1")
        apps = _one(connection, "SELECT COUNT(*) FROM desktop_apps WHERE enabled = 1")
        desk_today = _one(connection, "SELECT COUNT(*) FROM desktop_actions WHERE date(created_at) = date('now')")
        companies = _one(connection, "SELECT COUNT(*) FROM companies")
        onboardings = _one(connection, "SELECT COUNT(*) FROM client_onboardings WHERE status NOT IN ('complete', 'paused')")
    finally:
        connection.close()

    finished = sum(runs.get(k, 0) for k in ("succeeded", "blocked", "waiting_approval", "failed"))
    working = sum(1 for a in agents if a["status"] == "running")
    available = sum(1 for a in agents if a["status"] in ("idle", "running"))
    total_leads = sum(leads.get(k, 0) for k in ("new", "researched", "qualified"))
    return {
        "status": {
            "agents_total": len(agents), "agents_available": available, "agents_working": working,
            "agents_paused": sum(1 for a in agents if a["status"] == "paused"),
            "agents_error": sum(1 for a in agents if a["status"] == "error"),
            "goals_active": goals_active, "missions_active": missions_active, "approvals_pending": approvals,
        },
        "agents": agents,
        "performance": {
            "runs_7d": finished + runs.get("running", 0),
            "success_rate": round(100 * runs.get("succeeded", 0) / finished) if finished else None,
            "idle_rate": round(100 * (len(agents) - working) / len(agents)) if agents else None,
            "tasks_done": tasks.get("done", 0), "tasks_open": sum(tasks.get(k, 0) for k in ("todo", "in_progress", "backlog")),
            "tasks_blocked": tasks.get("blocked", 0), "tasks_review": tasks.get("in_review", 0),
            "goals_achieved": goals_achieved,
            "runs_by_hour": [hourly.get(h, 0) for h in range(23, -1, -1)],
        },
        "leads": {
            "total": total_leads, "today": leads_today, "new": leads.get("new", 0),
            "researched": leads.get("researched", 0), "qualified": leads.get("qualified", 0),
            "drafts": sum(drafts.get(k, 0) for k in ("pending_approval", "approved")),
            "drafts_approved": drafts.get("approved", 0), "companies": companies,
        },
        "computer": {"folders": folders, "apps": apps, "actions_today": desk_today},
        "delivery": {"active_onboardings": onboardings},
        "mission": dict(mission) if mission else None,
        "activity": activity,
    }
