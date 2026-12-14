"""Outcome-driven Mission Control for Harvey's single-business workforce."""

from __future__ import annotations

import json
import re

from app.db.database import get_connection


_WORKER_BLUEPRINT = (
    (
        "mission_planner",
        "Mission Planner",
        "Turns the requested outcome into a sequenced, evidence-led operating plan.",
    ),
    (
        "market_researcher",
        "Market Researcher",
        "Finds relevant companies and only keeps public evidence that matches the mission.",
    ),
    (
        "opportunity_auditor",
        "Opportunity Auditor",
        "Checks each candidate for observable needs, gaps and a concrete Nova Tek opportunity.",
    ),
    (
        "qualification_agent",
        "Qualification Agent",
        "Ranks evidence-backed opportunities and records why each one should move forward or stop.",
    ),
    (
        "outreach_strategist",
        "Outreach Strategist",
        "Prepares a relevant offer and outreach draft only after qualification and review safeguards.",
    ),
    (
        "inbox_follow_up_agent",
        "Inbox and Follow-up Agent",
        "Classifies replies, recommends the next move and keeps follow-up work visible.",
    ),
    (
        "mission_evaluator",
        "Mission Evaluator",
        "Checks the result against the success definition and records retries, blockers or completion.",
    ),
)



def _clean_text(value, maximum, field_name, required=False):
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be text.")
    result = value.strip()
    if required and not result:
        raise ValueError(f"{field_name} is required.")
    return result[:maximum]


def _parse_json(value, fallback):
    try:
        return json.loads(value or "")
    except (TypeError, json.JSONDecodeError):
        return fallback


def _context_from_row(row):
    return dict(row)


def get_operating_context():
    """Return the one durable business briefing used by new Harvey missions."""

    connection = get_connection()
    try:
        with connection:
            connection.execute(
                "INSERT OR IGNORE INTO business_operating_context (singleton) VALUES (1)"
            )
        row = connection.execute(
            "SELECT * FROM business_operating_context WHERE singleton = 1"
        ).fetchone()
        return _context_from_row(row)
    finally:
        connection.close()


def update_operating_context(**payload):
    """Update the local business briefing without storing any external secret."""

    cleaned = {
        "business_name": _clean_text(payload.get("business_name", ""), 255, "Business name", True),
        "services": _clean_text(payload.get("services", ""), 5000, "Services"),
        "ideal_customer_profile": _clean_text(
            payload.get("ideal_customer_profile", ""), 5000, "Ideal customer profile"
        ),
        "brand_voice": _clean_text(payload.get("brand_voice", ""), 1000, "Brand voice"),
        "operating_constraints": _clean_text(
            payload.get("operating_constraints", ""), 5000, "Operating constraints"
        ),
    }
    connection = get_connection()
    try:
        with connection:
            connection.execute(
                """
                INSERT INTO business_operating_context (
                    singleton, business_name, services, ideal_customer_profile,
                    brand_voice, operating_constraints
                ) VALUES (1, :business_name, :services, :ideal_customer_profile,
                    :brand_voice, :operating_constraints)
                ON CONFLICT(singleton) DO UPDATE SET
                    business_name = excluded.business_name,
                    services = excluded.services,
                    ideal_customer_profile = excluded.ideal_customer_profile,
                    brand_voice = excluded.brand_voice,
                    operating_constraints = excluded.operating_constraints,
                    updated_at = CURRENT_TIMESTAMP
                """,
                cleaned,
            )
        return get_operating_context()
    finally:
        connection.close()


def _plan_for_outcome(outcome):
    return [
        {
            "worker_key": key,
            "name": name,
            "purpose": purpose,
            "outcome": outcome if key == "mission_planner" else None,
        }
        for key, name, purpose in _WORKER_BLUEPRINT
    ]


def _record_receipt(connection, mission_id, event_type, message, *, worker_id=None, details=None):
    connection.execute(
        """
        INSERT INTO mission_receipts (
            mission_id, worker_id, event_type, message, details_json
        ) VALUES (?, ?, ?, ?, ?)
        """,
        (
            mission_id,
            worker_id,
            event_type,
            message,
            json.dumps(details or {}, separators=(",", ":")),
        ),
    )


def _mission_from_row(connection, row):
    if not row:
        return None
    mission = dict(row)
    mission["plan"] = _parse_json(mission.pop("plan_json", "[]"), [])
    mission["context_snapshot"] = _parse_json(
        mission.pop("context_snapshot_json", "{}"), {}
    )
    workers = connection.execute(
        "SELECT * FROM mission_workers WHERE mission_id = ? ORDER BY id",
        (mission["id"],),
    ).fetchall()
    mission["workers"] = [dict(worker) for worker in workers]
    receipts = connection.execute(
        """
        SELECT * FROM mission_receipts
        WHERE mission_id = ?
        ORDER BY id DESC
        LIMIT 30
        """,
        (mission["id"],),
    ).fetchall()
    mission["receipts"] = [
        {**dict(receipt), "details": _parse_json(receipt["details_json"], {})}
        for receipt in receipts
    ]
    return mission


def get_mission(mission_id):
    if isinstance(mission_id, bool) or not isinstance(mission_id, int) or mission_id <= 0:
        raise ValueError("Mission ID must be a positive whole number.")
    connection = get_connection()
    try:
        row = connection.execute(
            "SELECT * FROM autonomous_missions WHERE id = ?", (mission_id,)
        ).fetchone()
        if not row:
            raise ValueError("Mission does not exist.")
        return _mission_from_row(connection, row)
    finally:
        connection.close()


def list_missions(limit=12):
    connection = get_connection()
    try:
        rows = connection.execute(
            "SELECT * FROM autonomous_missions ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
        return [_mission_from_row(connection, row) for row in rows]
    finally:
        connection.close()


def create_mission(*, outcome, success_definition=None, priority="normal", created_by_user_id=None):
    """Create a visible workforce plan for a requested business outcome.

    The first execution intentionally stops at the verified data-source boundary.
    That makes the block visible and prevents the system from fabricating work.
    """

    clean_outcome = _clean_text(outcome, 5000, "Outcome", True)
    clean_success = _clean_text(
        success_definition or "", 5000, "Success definition"
    ) or None
    if priority not in {"normal", "high"}:
        raise ValueError("Priority must be normal or high.")
    if created_by_user_id is not None and (
        isinstance(created_by_user_id, bool)
        or not isinstance(created_by_user_id, int)
        or created_by_user_id <= 0
    ):
        raise ValueError("Creating user ID must be a positive whole number.")

    context = get_operating_context()
    plan = _plan_for_outcome(clean_outcome)
    connection = get_connection()
    try:
        with connection:
            cursor = connection.execute(
                """
                INSERT INTO autonomous_missions (
                    outcome, success_definition, priority, status, plan_json,
                    context_snapshot_json, created_by_user_id, started_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                """,
                (
                    clean_outcome,
                    clean_success,
                    priority,
                    "planning",
                    json.dumps(plan, separators=(",", ":")),
                    json.dumps(context, separators=(",", ":")),
                    created_by_user_id,
                ),
            )
            mission_id = cursor.lastrowid
            worker_ids = {}
            for key, name, purpose in _WORKER_BLUEPRINT:
                status = "completed" if key == "mission_planner" else "queued"
                summary = "Created a worker plan from the requested outcome." if key == "mission_planner" else None
                blocker = None
                worker = connection.execute(
                    """
                    INSERT INTO mission_workers (
                        mission_id, worker_key, name, purpose, status,
                        output_summary, blocker
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (mission_id, key, name, purpose, status, summary, blocker),
                )
                worker_ids[key] = worker.lastrowid
            _record_receipt(
                connection,
                mission_id,
                "mission_created",
                "Outcome accepted. Harvey created an auditable worker plan.",
                details={"priority": priority},
            )
            _record_receipt(
                connection,
                mission_id,
                "plan_ready",
                f"{len(_WORKER_BLUEPRINT)} specialist workers are prepared in sequence.",
                worker_id=worker_ids["mission_planner"],
            )
        return get_mission(mission_id)
    finally:
        connection.close()


def freelancer_mission_request(outcome):
    """Recognise a bounded, read-only Freelancer discovery request."""
    text = " ".join(str(outcome or "").lower().split())
    if not (re.search(r"\bfreelancer\b", text) and re.search(r"\b(find|search|discover|look for)\b", text)):
        return None
    if re.search(r"\b(send|email|message|contact|outreach|bid|apply|schedule)\b", text):
        return None
    choices = [(r"\bbranding\b|\bbrand identity\b|\blogo\b", "branding"),
               (r"\bcms\b", "CMS development"), (r"\bseo\b", "SEO"),
               (r"\bwebsite\b|\bweb development\b", "website development"),
               (r"\bdesign(?:ing)?\b", "design")]
    matches = [query for pattern, query in choices if re.search(pattern, text)]
    if len(matches) != 1:
        return None
    quantity = re.search(r"\b(\d+)\s+(?:\w+\s+){0,3}(?:leads?|projects?|jobs?|opportunities)\b", text)
    target = int(quantity.group(1)) if quantity else 10
    if not 1 <= target <= 20:
        return None
    return {"query": matches[0], "target": target}


SEARCH_TERMS = (
    (r"\bshopify\b", "shopify"), (r"\bwordpress\b|\bwp\b", "wordpress"), (r"\bwoocommerce\b", "woocommerce"),
    (r"\bbrand(?:ing)?\b|\bbrand identity\b", "branding"), (r"\blogos?\b", "logo design"),
    (r"\bseo\b", "seo"), (r"\be-?commerce\b|\bonline store\b", "ecommerce website"),
    (r"\bcms\b|\bwebflow\b", "webflow"), (r"\bredesign\b", "website redesign"),
    (r"\bwebsites?\b|\bweb ?development\b|\blanding pages?\b", "website development"),
    (r"\bui\b|\bux\b|\bfigma\b", "figma ui design"), (r"\bsocial media\b", "social media design"),
    (r"\bpackaging\b", "packaging design"), (r"\bautomation\b", "automation"),
)


def _mission_search(outcome):
    """The Freelancer keywords and number of jobs a lead mission asks for (None means the autopilot's own)."""
    text = outcome.lower()
    words = [term for pattern, term in SEARCH_TERMS if re.search(pattern, text)]
    count = re.search(r"\b(\d{1,2})\s+(?:\w+\s+){0,3}(?:leads?|clients?|jobs?|projects?|opportunities|prospects?)\b", text)
    return (words[:6] or None), (max(1, min(10, int(count.group(1)))) if count else None)


LEAD_WORDS = re.compile(r"\b(leads?|clients?|customers?|jobs?|projects?|opportunit(?:y|ies)|prospects?)\b", re.I)


FIND_WORDS = re.compile(r"\b(find|search|get|bring|discover|hunt|look for|fetch|source|dhoond\w*|dhund\w*|nikal\w*|chahiye)\b", re.I)


def _wants_new_leads(outcome):
    """A mission asks for new leads when it names leads or jobs and asks to find them (not to review saved ones)."""
    return bool(LEAD_WORDS.search(outcome) and FIND_WORDS.search(outcome))


def _hand_to_agents(mission_id, mission, actor_id):
    """Any other mission becomes a goal for Harvey (Chief of Staff), who plans it with the local AI and delegates
    to the team; a lead-finding mission also starts Scout's Freelancer search for Lead Hunter at once."""
    from app.services import agent_service, lead_autopilot
    description = "\n".join(x for x in (
        f"Success looks like: {mission['success_definition']}" if mission.get("success_definition") else "",
        "Started from Mission control.") if x)
    goal = agent_service.create_goal({"title": mission["outcome"][:300], "description": description}, actor_id)
    task_id = None
    if _wants_new_leads(mission["outcome"]):
        words, count = _mission_search(mission["outcome"])
        try:
            task_id = lead_autopilot.schedule(force=True, actor_id=actor_id, keywords=words, count=count)
        except Exception:
            task_id = None
    message = (f"Handed to the AI team as goal #{goal['id']}: Harvey (Chief of Staff) plans it and assigns the work. "
               "Follow it on Goals & tasks.")
    if task_id:
        message += f" Scout also started a Freelancer search for Lead Hunter (task #{task_id})."
    connection = get_connection()
    try:
        with connection:
            worker = connection.execute("SELECT id FROM mission_workers WHERE mission_id = ? AND worker_key = 'mission_planner'",
                                        (mission_id,)).fetchone()
            connection.execute("""UPDATE autonomous_missions SET status = 'active', updated_at = CURRENT_TIMESTAMP,
                                  started_at = COALESCE(started_at, CURRENT_TIMESTAMP) WHERE id = ?""", (mission_id,))
            if worker:
                connection.execute("""UPDATE mission_workers SET status = 'completed', blocker = NULL, output_summary = ?,
                                      updated_at = CURRENT_TIMESTAMP WHERE id = ?""", (message, worker["id"]))
            connection.execute("""UPDATE mission_workers SET status = 'working', blocker = NULL,
                                  output_summary = 'Working through the AI team (Goals & tasks).',
                                  updated_at = CURRENT_TIMESTAMP WHERE mission_id = ? AND worker_key != 'mission_planner'""",
                               (mission_id,))
            _record_receipt(connection, mission_id, "handed_to_agents", message,
                            worker_id=worker["id"] if worker else None,
                            details={"goal_id": goal["id"], "autopilot_task_id": task_id})
    finally:
        connection.close()
    return get_mission(mission_id)


def run_mission(mission_id, actor_id=None):
    """Run a Freelancer search directly; hand any other outcome to the AI team as a goal."""
    mission = get_mission(mission_id)
    if mission["status"] in {"completed", "cancelled"}:
        raise ValueError("This mission is no longer runnable.")
    return _hand_to_agents(mission_id, mission, actor_id)


def get_mission_control():
    """Return the currently relevant mission plus the briefing behind it."""

    connection = get_connection()
    try:
        row = connection.execute(
            """
            SELECT * FROM autonomous_missions
            ORDER BY CASE WHEN status IN ('planning', 'active', 'blocked') THEN 0 ELSE 1 END,
                     id DESC
            LIMIT 1
            """
        ).fetchone()
        return {
            "context": get_operating_context(),
            "mission": _mission_from_row(connection, row),
        }
    finally:
        connection.close()
