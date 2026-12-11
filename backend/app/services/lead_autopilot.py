"""Lead Autopilot: the agents find new Freelancer jobs on their own and send the best ones to Lead Hunter.

Every few hours the scheduler gives Scout (the Market Researcher) a task with the `hunt_freelancer_jobs`
skill. Scout searches Freelancer through its official API with the owner's token (read-only: it never
bids or messages), keeps only fresh projects that fit the owner's services and budget, skips anything it
has seen before, scores the rest and hands the top few to Lead Hunter, which researches the business,
the decision maker and the email, and writes the draft. Every project it looks at is recorded with the
reason it was sent or skipped.

Upwork is never searched or opened automatically: Upwork blocks automated browsers, and automating it
would put the owner's account at risk. Upwork jobs come in by pasting the page into Lead Hunter.
"""
import re
from datetime import datetime, timedelta, timezone

from app.db.database import get_connection

DEFAULTS = {
    "enabled": 0, "every_hours": 3, "max_per_run": 3, "min_budget_usd": 100, "max_age_hours": 24,
    "keywords": "shopify, wordpress, branding, logo design, website redesign, ecommerce website",
}
# Rough rates, only to compare budgets against the minimum; never shown as money.
USD_PER = {"USD": 1.0, "EUR": 1.08, "GBP": 1.27, "AUD": 0.66, "CAD": 0.73, "NZD": 0.6, "SGD": 0.74,
           "HKD": 0.13, "CHF": 1.12, "SEK": 0.095, "JPY": 0.0067}
LOW_VALUE = re.compile(r"\b(?:unpaid|free (?:work|test)|for free|equity only|(?:net )?(?:revenue|rev|profit) share|"
                       r"commission[- ]only|commission basis|referral partner|affiliate|bid fast|contest|clone of|"
                       r"copy paste|data entry|live[- ]in|caregiver)\b", re.I)


class AutopilotError(ValueError):
    pass


def create_autopilot_tables(cursor):
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS lead_autopilot (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            enabled INTEGER NOT NULL DEFAULT 0,
            every_hours INTEGER NOT NULL DEFAULT 3,
            max_per_run INTEGER NOT NULL DEFAULT 3,
            min_budget_usd INTEGER NOT NULL DEFAULT 100,
            max_age_hours INTEGER NOT NULL DEFAULT 24,
            keywords TEXT NOT NULL DEFAULT '',
            last_run_at TEXT,
            last_summary TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""")
    cursor.execute("INSERT OR IGNORE INTO lead_autopilot (id, keywords) VALUES (1, ?)", (DEFAULTS["keywords"],))
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS lead_autopilot_seen (
            project_id INTEGER PRIMARY KEY,
            url TEXT NOT NULL DEFAULT '',
            title TEXT NOT NULL DEFAULT '',
            budget TEXT NOT NULL DEFAULT '',
            score INTEGER NOT NULL DEFAULT 0,
            decision TEXT NOT NULL DEFAULT '',
            hunt_id INTEGER,
            seen_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""")


def _db(sql, args=(), fetch=None):
    connection = get_connection()
    try:
        cursor = connection.execute(sql, args)
        result = cursor.fetchone() if fetch == "one" else cursor.fetchall() if fetch == "all" else cursor.lastrowid
        connection.commit()
        return result
    finally:
        connection.close()


def settings():
    row = _db("SELECT * FROM lead_autopilot WHERE id = 1", fetch="one")
    data = dict(row) if row else dict(DEFAULTS)
    data["enabled"] = bool(data["enabled"])
    data.pop("id", None)
    return data


def keywords(current=None):
    text = (current or settings())["keywords"]
    return [k.strip() for k in re.split(r"[,\n]", text) if 2 <= len(k.strip()) <= 60][:8]


def update(values):
    allowed = {"enabled", "every_hours", "max_per_run", "min_budget_usd", "max_age_hours", "keywords"}
    values = {k: v for k, v in (values or {}).items() if k in allowed and v is not None}
    limits = {"every_hours": (1, 48), "max_per_run": (1, 10), "min_budget_usd": (0, 100000), "max_age_hours": (1, 168)}
    for key, (low, high) in limits.items():
        if key in values:
            try:
                values[key] = int(values[key])
            except (TypeError, ValueError):
                raise AutopilotError(f"{key.replace('_', ' ')} must be a whole number.") from None
            if not low <= values[key] <= high:
                raise AutopilotError(f"{key.replace('_', ' ')} must be between {low} and {high}.")
    if "enabled" in values:
        values["enabled"] = 1 if values["enabled"] in (True, 1, "1", "true", "on") else 0
    if "keywords" in values:
        values["keywords"] = ", ".join(keywords({"keywords": str(values["keywords"])[:600]}))
        if not values["keywords"]:
            raise AutopilotError("Give at least one keyword, e.g. shopify, branding.")
    if values:
        _db(f"UPDATE lead_autopilot SET {', '.join(f'{k} = ?' for k in values)}, updated_at = CURRENT_TIMESTAMP "
            "WHERE id = 1", tuple(values.values()))
    return settings()


def recent(limit=40):
    return [dict(r) for r in _db("SELECT * FROM lead_autopilot_seen ORDER BY seen_at DESC, project_id DESC LIMIT ?",
                                 (limit,), "all")]


def overview():
    from app.services import freelancer_search
    return {"settings": settings(), "recent": recent(), "freelancer_connected": freelancer_search.configured(),
            "scout": _scout() is not None}


# ---------------------------------------------------------------- scheduling

def _scout():
    row = _db("""SELECT id, skills_json FROM agents WHERE role_key = 'researcher' AND archived_at IS NULL
                 AND status != 'paused' ORDER BY id LIMIT 1""", fetch="one")
    return dict(row) if row else None


def _owner_id():
    row = _db("SELECT id FROM users WHERE role = 'admin' AND account_status = 'active' ORDER BY id LIMIT 1", fetch="one")
    return row["id"] if row else None


def _due(current):
    if not current["enabled"]:
        return False
    if not current["last_run_at"]:
        return True
    last = datetime.fromisoformat(current["last_run_at"].replace(" ", "T"))
    return datetime.now(timezone.utc).replace(tzinfo=None) - last >= timedelta(hours=current["every_hours"])


def schedule(force=False, actor_id=None):
    """Give Scout the lead-finding task when it is due (or now, when forced). Returns the task id or None."""
    import json
    current = settings()
    if not force and not _due(current):
        return None
    scout = _scout()
    if not scout:
        return None
    open_task = _db("""SELECT id FROM agent_tasks WHERE tool_key = 'hunt_freelancer_jobs'
                       AND status IN ('backlog', 'todo', 'in_progress') LIMIT 1""", fetch="one")
    _db("UPDATE lead_autopilot SET last_run_at = CURRENT_TIMESTAMP WHERE id = 1")
    if open_task:
        return open_task["id"]
    skills = json.loads(scout["skills_json"] or "[]")
    if "hunt_freelancer_jobs" not in skills:
        skills.append("hunt_freelancer_jobs")            # the autopilot needs this skill; add it once
        _db("UPDATE agents SET skills_json = ? WHERE id = ?", (json.dumps(skills), scout["id"]))
    from app.services import agent_service
    connection = get_connection()
    try:
        with connection:
            task_id = agent_service.insert_task(
                connection, title="Find new Freelancer jobs for Lead Hunter (autopilot)",
                description=("Search Freelancer for fresh projects matching: " + ", ".join(keywords(current))
                             + f". Send the best {current['max_per_run']} to Lead Hunter."),
                assignee_agent_id=scout["id"], tool_key="hunt_freelancer_jobs", tool_input={},
                created_by=f"user:{actor_id}" if actor_id else "autopilot")
            agent_service.request_wake(connection, scout["id"], "assignment")
            agent_service.record_activity(connection, "system", None, "task_created",
                                          "Lead autopilot gave Scout a Freelancer search", task_id=task_id,
                                          agent_id=scout["id"])
    finally:
        connection.close()
    return task_id


# ---------------------------------------------------------------- the skill

def _usd(amount, currency):
    try:
        return float(amount) * USD_PER[str(currency or "USD").upper()]
    except (KeyError, TypeError, ValueError):
        return None


def _age_hours(posted):
    try:
        return (datetime.now(timezone.utc) - datetime.fromtimestamp(int(posted), timezone.utc)).total_seconds() / 3600
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _score(project, words):
    title = project["title"].lower()
    text = f"{title} {project['description'].lower()}"
    score = 0
    for word in words:
        w = word.lower()
        score += 30 if w in title else 0
        score += min(3, text.count(w)) * 8
    top = _usd(project.get("budget_maximum") or project.get("budget_minimum"), project.get("currency"))
    if top:
        score += min(30, int(top / 50))
    if len(project["description"]) > 400:
        score += 10                                     # a detailed brief usually means a serious client
    return score


def hunt_freelancer_jobs(context=None):
    """Search, filter, score and send the best fresh Freelancer jobs to Lead Hunter."""
    from app.services import freelancer_search, lead_hunter_service as hunter
    from app.services.lead_engine_service import LeadEngineError
    current = settings()
    words = keywords(current)
    if not words:
        raise AutopilotError("No keywords are set for the autopilot.")
    try:
        token = freelancer_search.keyring.get_password(freelancer_search.SERVICE, freelancer_search.ACCOUNT)
    except Exception:
        token = None
    if not token:
        raise AutopilotError("Connect Freelancer (its access token) before the agents can search it.")
    seen_ids = {r["project_id"] for r in _db("SELECT project_id FROM lead_autopilot_seen", fetch="all")}
    known_urls = {r["job_url"] for r in _db("SELECT job_url FROM lead_hunts WHERE job_url != ''", fetch="all")}
    candidates, skipped, errors = {}, [], []
    for word in words:
        try:
            projects = freelancer_search._request(token, word, limit=20)
        except LeadEngineError as error:
            errors.append(f"{word}: {error}")
            continue
        for project in projects:
            pid = project["id"]
            if pid in seen_ids or pid in candidates or not project.get("url"):
                continue
            budget = f"{project.get('budget_minimum') or '?'}–{project.get('budget_maximum') or '?'} {project.get('currency') or ''}".strip()
            reason = None
            age = _age_hours(project.get("posted_at"))
            top = _usd(project.get("budget_maximum") or project.get("budget_minimum"), project.get("currency"))
            if project["url"] in known_urls:
                reason = "already in Lead Hunter"
            elif age is not None and age > current["max_age_hours"]:
                reason = f"older than {current['max_age_hours']} hours"
            elif top is not None and top < current["min_budget_usd"]:
                reason = f"budget under ${current['min_budget_usd']}"
            elif LOW_VALUE.search(f"{project['title']} {project['description']}"):
                reason = "looks like low-value or unpaid work"
            if reason:
                skipped.append((project, budget, 0, f"skipped: {reason}"))
                seen_ids.add(pid)
                continue
            candidates[pid] = (project, budget, _score(project, words))
    ranked = sorted(candidates.values(), key=lambda item: item[2], reverse=True)
    sent = []
    owner = (context or {}).get("owner_user_id") or _owner_id()
    for project, budget, score in ranked:
        if len(sent) < current["max_per_run"] and score >= 30:
            job_text = f"{project['title']}\n\n{project['description']}"
            client = f"Freelancer project · budget {budget}"
            try:
                hunt = hunter.create_hunt(project["url"], job_text, "", owner, client_info=client)
                sent.append((project, budget, score, hunt["id"]))
                continue
            except hunter.LeadHunterError as error:
                skipped.append((project, budget, score, f"skipped: {error}"[:200]))
                continue
        reason = "skipped: weaker match than the jobs sent" if score >= 30 else "skipped: does not match the services well"
        skipped.append((project, budget, score, reason))
    for project, budget, score, hunt_id in sent:
        _db("""INSERT OR REPLACE INTO lead_autopilot_seen (project_id, url, title, budget, score, decision, hunt_id)
               VALUES (?, ?, ?, ?, ?, 'sent to Lead Hunter', ?)""",
            (project["id"], project["url"], project["title"][:300], budget, score, hunt_id))
    for project, budget, score, decision in skipped:
        _db("""INSERT OR IGNORE INTO lead_autopilot_seen (project_id, url, title, budget, score, decision)
               VALUES (?, ?, ?, ?, ?, ?)""", (project["id"], project["url"] or "", project["title"][:300], budget, score, decision))
    summary = (f"Searched Freelancer for {', '.join(words)}: {len(candidates) + len(skipped) - len([s for s in skipped if 'weaker' in s[3] or 'does not match' in s[3]])} "
               f"new projects looked at, {len(sent)} sent to Lead Hunter"
               + (f" ({'; '.join(p['title'][:60] for p, _b, _s, _h in sent)})" if sent else "")
               + f", {len(skipped)} skipped." + (f" Problems: {'; '.join(errors)}" if errors else ""))
    _db("UPDATE lead_autopilot SET last_summary = ? WHERE id = 1", (summary[:2000],))
    return {"summary": summary, "sent": [{"title": p["title"], "url": p["url"], "hunt_id": h, "score": s}
                                         for p, _b, s, h in sent], "skipped": len(skipped), "errors": errors}
