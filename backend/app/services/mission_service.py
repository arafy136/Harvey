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

_DISCOVERY_BLOCKER = (
    "A validated business-data source is not connected. Harvey has paused the old "
    "free public search source because it returned irrelevant results; it will not "
    "invent leads or run it again until a trustworthy source is available."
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
    supported_freelancer = freelancer_mission_request(clean_outcome) is not None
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
                    "planning" if supported_freelancer else "blocked",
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
                blocker = _DISCOVERY_BLOCKER if key == "market_researcher" and not supported_freelancer else None
                if key == "market_researcher" and not supported_freelancer:
                    status = "blocked"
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
            if not supported_freelancer:
                _record_receipt(
                    connection, mission_id, "blocked", _DISCOVERY_BLOCKER,
                    worker_id=worker_ids["market_researcher"],
                    details={"capability": "business_data_source"},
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


def _run_freelancer_mission(mission_id, spec, actor_id):
    from app.services.freelancer_ingestion import search_and_save
    from app.services.lead_engine_service import LeadEngineError
    connection = get_connection()
    try:
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute("SELECT status, created_by_user_id FROM autonomous_missions WHERE id = ?", (mission_id,)).fetchone()
        if not row:
            raise ValueError("Mission does not exist.")
        if row["status"] in {"completed", "cancelled"}:
            raise ValueError("This mission is no longer runnable.")
        worker = connection.execute("SELECT id, status FROM mission_workers WHERE mission_id=? AND worker_key='market_researcher'", (mission_id,)).fetchone()
        if worker and worker["status"] == "working":
            raise ValueError("This mission is already running.")
        worker_id = worker["id"] if worker else None
        connection.execute("UPDATE autonomous_missions SET status='active',updated_at=CURRENT_TIMESTAMP WHERE id=?", (mission_id,))
        connection.execute("UPDATE mission_workers SET status='working',blocker=NULL,updated_at=CURRENT_TIMESTAMP WHERE id=?", (worker_id,))
        _record_receipt(connection, mission_id, "search_started", "Started a read-only Freelancer search.", worker_id=worker_id, details=spec)
        connection.commit()
        owner = actor_id or row["created_by_user_id"]
    finally:
        connection.close()
    try:
        result = search_and_save(spec["query"], owner, max_matches=spec["target"])
        matched = result["saved"] + result["duplicates"]
        summary = (f"Freelancer search: {result['returned']} projects returned; {result['saved']} new leads saved and "
                   f"{result['duplicates']} already saved. {result['reference_only']} reference-only and "
                   f"{result['needs_review']} unclear listings skipped. INR listings were excluded.")
        # One batch may not meet the requested number, and downstream research is not automated.
        blocker = None if matched >= spec['target'] else f"{matched} matching opportunities found in this search; the requested target was {spec['target']}. Review the results or run another search."
        error = None
    except LeadEngineError as exc:
        result = None
        summary = "The Freelancer search could not complete."
        blocker = str(exc)
        error = blocker
    except Exception:
        result = None
        summary = "The Freelancer search could not complete."
        blocker = "Harvey could not complete the search. Please try again."
        error = blocker
    connection = get_connection()
    try:
        with connection:
            connection.execute("UPDATE mission_workers SET status=?, output_summary=?, blocker=?, updated_at=CURRENT_TIMESTAMP WHERE id=?", ("blocked" if blocker else "completed", summary, blocker, worker_id))
            connection.execute("UPDATE autonomous_missions SET status=?, updated_at=CURRENT_TIMESTAMP, completed_at=CASE WHEN ?='completed' THEN CURRENT_TIMESTAMP ELSE NULL END WHERE id=?", ("blocked" if blocker else "completed", "blocked" if blocker else "completed", mission_id))
            _record_receipt(connection, mission_id, "search_blocked" if error else "search_finished", summary + (" " + blocker if blocker else ""), worker_id=worker_id, details={"query":spec['query'], "target":spec['target'], "result":result})
        return get_mission(mission_id)
    finally:
        connection.close()


def run_mission(mission_id, actor_id=None):
    """Execute supported searches; report other capability gaps honestly."""
    mission = get_mission(mission_id)
    spec = freelancer_mission_request(mission["outcome"])
    if spec:
        return _run_freelancer_mission(mission_id, spec, actor_id)
    connection = get_connection()
    try:
        with connection:
            row = connection.execute(
                "SELECT id, status FROM autonomous_missions WHERE id = ?", (mission_id,)
            ).fetchone()
            if not row:
                raise ValueError("Mission does not exist.")
            if row["status"] in {"completed", "cancelled"}:
                raise ValueError("This mission is no longer runnable.")
            research_worker = connection.execute(
                """
                SELECT id FROM mission_workers
                WHERE mission_id = ? AND worker_key = 'market_researcher'
                """,
                (mission_id,),
            ).fetchone()
            connection.execute(
                """
                UPDATE autonomous_missions
                SET status = 'blocked', updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
                """,
                (mission_id,),
            )
            _record_receipt(
                connection,
                mission_id,
                "run_blocked",
                "Harvey checked the mission boundary and did not run an untrusted discovery source. " + _DISCOVERY_BLOCKER,
                worker_id=research_worker["id"] if research_worker else None,
                details={"capability": "business_data_source"},
            )
        return get_mission(mission_id)
    finally:
        connection.close()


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
