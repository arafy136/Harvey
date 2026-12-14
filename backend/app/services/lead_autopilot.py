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

# Markets where clients usually pay well; the owner can change the list on the Lead Hunter page.
TARGET_COUNTRIES = ("us ca gb ie au nz de fr nl be lu ch at se no dk fi is it es pt "
                    "ae sa qa kw bh om sg hk jp kr il")
DEFAULTS = {
    "enabled": 0, "every_hours": 3, "max_per_run": 3, "min_budget_usd": 100, "max_age_hours": 24,
    "keywords": "shopify, wordpress, branding, logo design, website redesign, ecommerce website",
    "target_countries": TARGET_COUNTRIES, "max_bids": 150, "min_score": 45,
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
    have = {row[1] for row in cursor.execute("PRAGMA table_info(lead_autopilot)")}
    for column, definition in (("target_countries", f"TEXT NOT NULL DEFAULT '{TARGET_COUNTRIES}'"),
                               ("max_bids", "INTEGER NOT NULL DEFAULT 150"), ("min_score", "INTEGER NOT NULL DEFAULT 45")):
        if column not in have:
            cursor.execute(f"ALTER TABLE lead_autopilot ADD COLUMN {column} {definition}")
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
    have = {row[1] for row in cursor.execute("PRAGMA table_info(lead_autopilot_seen)")}
    for column, definition in (("country", "TEXT NOT NULL DEFAULT ''"), ("bids", "INTEGER"),
                               ("keyword", "TEXT NOT NULL DEFAULT ''"), ("skills", "TEXT NOT NULL DEFAULT ''"),
                               ("reasons", "TEXT NOT NULL DEFAULT ''")):
        if column not in have:
            cursor.execute(f"ALTER TABLE lead_autopilot_seen ADD COLUMN {column} {definition}")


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


def keywords_list(current=None):
    text = (current or settings())["keywords"]
    return [k.strip() for k in re.split(r"[,\n]", text) if 2 <= len(k.strip()) <= 60][:8]


def countries(current=None):
    text = (current or settings()).get("target_countries") or ""
    return {c for c in re.split(r"[\s,]+", text.lower()) if re.fullmatch(r"[a-z]{2}", c)}


def update(values):
    allowed = {"enabled", "every_hours", "max_per_run", "min_budget_usd", "max_age_hours", "keywords",
               "target_countries", "max_bids", "min_score"}
    values = {k: v for k, v in (values or {}).items() if k in allowed and v is not None}
    limits = {"every_hours": (1, 48), "max_per_run": (1, 10), "min_budget_usd": (0, 100000), "max_age_hours": (1, 168),
              "max_bids": (5, 2000), "min_score": (0, 100)}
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
        values["keywords"] = ", ".join(keywords_list({"keywords": str(values["keywords"])[:600]}))
        if not values["keywords"]:
            raise AutopilotError("Give at least one keyword, e.g. shopify, branding.")
    if "target_countries" in values:
        codes = sorted(countries({"target_countries": str(values["target_countries"])[:400]}))
        values["target_countries"] = " ".join(codes)   # empty means every country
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


def schedule(force=False, actor_id=None, keywords=None, count=None):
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
    if open_task and not keywords:
        return open_task["id"]
    words = [w for w in (keywords or []) if isinstance(w, str) and 2 <= len(w.strip()) <= 60][:8] or keywords_list(current)
    wanted = max(1, min(10, int(count))) if count else current["max_per_run"]
    tool_input = {"keywords": words, "max": wanted} if keywords or count else {}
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
                description=("Search Freelancer for fresh projects matching: " + ", ".join(words)
                             + f". Send the best {wanted} to Lead Hunter."),
                assignee_agent_id=scout["id"], tool_key="hunt_freelancer_jobs", tool_input=tool_input,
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


def learned_weights():
    """What the owner's results taught Harvey: for each keyword, client country and skill, how often a lead it
    found got a reply or was won, compared with how often it went nowhere. Needs at least two results."""
    rows = _db("""SELECT s.keyword, s.country, s.skills, h.status, h.outcome FROM lead_autopilot_seen s
                  JOIN lead_hunts h ON h.id = s.hunt_id
                  WHERE h.outcome IN ('replied', 'won', 'lost', 'not_relevant') OR h.status IN ('replied')""", fetch="all")
    tally = {}
    for row in rows:
        good = row["outcome"] in ("replied", "won") or row["status"] == "replied"
        features = [f"keyword:{row['keyword']}", f"country:{row['country']}"] + \
                   [f"skill:{x.strip().lower()}" for x in (row["skills"] or "").split(",") if x.strip()]
        for feature in features:
            if feature.endswith(":"):
                continue
            g, n = tally.get(feature, (0, 0))
            tally[feature] = (g + (1 if good else 0), n + 1)
    weights = {}
    for feature, (good, total) in tally.items():
        if total >= 2:
            rate = (good + 1) / (total + 2)          # smoothed, so one result never swings it too far
            weights[feature] = round((rate - 0.5) * 40)
    return weights


def score_project(project, words, current, weights=None):
    """0-100 with the reasons, from what the job really says (never guessed)."""
    title = project["title"].lower()
    text = f"{title} {project['description'].lower()}"
    skills = [x.lower() for x in project.get("skills") or []]
    reasons, score = [], 0
    fit = 0
    for word in words:
        w = word.lower()
        fit += 22 if w in title else 0
        fit += min(2, text.count(w)) * 6
        fit += 8 if any(w in skill or skill in w for skill in skills) else 0
    fit = min(40, fit)
    score += fit
    reasons.append(f"fit {fit}/40")
    top = _usd(project.get("budget_maximum") or project.get("budget_minimum"), project.get("currency"))
    budget_points = 0 if top is None else min(25, int(top / 40))
    score += budget_points
    reasons.append(f"budget {budget_points}/25" + (f" (about ${int(top)})" if top else ""))
    bids = project.get("bid_count")
    if bids is None:
        competition = 7
    elif bids <= 20:
        competition = 15
    elif bids <= 60:
        competition = 11
    elif bids <= current.get("max_bids", 150):
        competition = 6
    else:
        competition = -10
    score += competition
    reasons.append(f"competition {competition}/15" + (f" ({bids} bids)" if bids is not None else ""))
    detail = 10 if len(project["description"]) > 600 else 5 if len(project["description"]) > 250 else 0
    score += detail
    reasons.append(f"brief {detail}/10")
    age = _age_hours(project.get("posted_at"))
    fresh = 10 if age is not None and age <= 6 else 6 if age is not None and age <= 24 else 2
    score += fresh
    reasons.append(f"fresh {fresh}/10")
    if weights:
        learned = sum(weights.get(f, 0) for f in [f"country:{project.get('client_country') or ''}"]
                      + [f"keyword:{w.lower()}" for w in words if w.lower() in text]
                      + [f"skill:{x}" for x in skills])
        learned = max(-20, min(20, learned))
        if learned:
            score += learned
            reasons.append(f"learned {learned:+d}")
    return max(0, min(100, score)), "; ".join(reasons)


def _matched_keyword(project, words):
    text = f"{project['title']} {project['description']}".lower()
    return next((w for w in words if w.lower() in project["title"].lower()), None) or \
        next((w for w in words if w.lower() in text), words[0] if words else "")


def hunt_freelancer_jobs(context=None, args=None):
    """Search, filter, score and send the best fresh Freelancer jobs to Lead Hunter.
    A mission may pass its own keywords and number of jobs; otherwise the autopilot settings apply."""
    from app.services import freelancer_search, lead_hunter_service as hunter
    from app.services.lead_engine_service import LeadEngineError
    current = dict(settings())
    args = args or {}
    words = [w.strip() for w in args.get("keywords") or [] if isinstance(w, str) and 2 <= len(w.strip()) <= 60][:8] \
        or keywords_list(current)
    if args.get("max"):
        current["max_per_run"] = max(1, min(10, int(args["max"])))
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
    markets = countries(current)
    weights = learned_weights()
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
            elif markets and (project.get("client_country") or "") not in markets:
                reason = (f"client in {project.get('client_country_name') or 'an unknown country'}, "
                          "outside your target markets")
            elif project.get("bid_count") is not None and project["bid_count"] > current.get("max_bids", 150) * 2:
                reason = f"{project['bid_count']} bids already: too crowded"
            project["keyword"] = word
            if reason:
                skipped.append((project, budget, 0, f"skipped: {reason}"))
                seen_ids.add(pid)
                continue
            score, why = score_project(project, words, current, weights)
            project["reasons"] = why
            candidates[pid] = (project, budget, score)
    ranked = sorted(candidates.values(), key=lambda item: item[2], reverse=True)
    sent = []
    owner = (context or {}).get("owner_user_id") or _owner_id()
    for project, budget, score in ranked:
        if len(sent) < current["max_per_run"] and score >= current.get("min_score", 45):
            job_text = f"{project['title']}\n\n{project['description']}"
            where = ", ".join(x for x in (project.get("client_city"), project.get("client_country_name")) if x)
            client = " · ".join(x for x in (f"Freelancer project · budget {budget}", f"Client in {where}" if where else "",
                                            f"{project['bid_count']} bids so far" if project.get("bid_count") is not None else "",
                                            f"Harvey score {score}/100") if x)
            try:
                hunt = hunter.create_hunt(project["url"], job_text, "", owner, client_info=client)
                sent.append((project, budget, score, hunt["id"]))
                continue
            except hunter.LeadHunterError as error:
                skipped.append((project, budget, score, f"skipped: {error}"[:200]))
                continue
        reason = ("skipped: weaker than the jobs sent" if score >= current.get("min_score", 45)
                  else f"skipped: score {score} is under {current.get('min_score', 45)}")
        skipped.append((project, budget, score, reason))
    def extra(project):
        return (project.get("client_country") or "", project.get("bid_count"), project.get("keyword") or "",
                ", ".join(project.get("skills") or [])[:400], project.get("reasons") or "")
    for project, budget, score, hunt_id in sent:
        _db("""INSERT OR REPLACE INTO lead_autopilot_seen (project_id, url, title, budget, score, decision, hunt_id,
                   country, bids, keyword, skills, reasons) VALUES (?, ?, ?, ?, ?, 'sent to Lead Hunter', ?, ?, ?, ?, ?, ?)""",
            (project["id"], project["url"], project["title"][:300], budget, score, hunt_id, *extra(project)))
    for project, budget, score, decision in skipped:
        _db("""INSERT OR IGNORE INTO lead_autopilot_seen (project_id, url, title, budget, score, decision,
                   country, bids, keyword, skills, reasons) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (project["id"], project["url"] or "", project["title"][:300], budget, score, decision, *extra(project)))
    looked = len({p["id"] for p, *_ in skipped} | {p["id"] for p, *_ in sent})
    summary = (f"Searched Freelancer for {', '.join(words)}: {looked} "
               f"new projects looked at, {len(sent)} sent to Lead Hunter"
               + (f" ({'; '.join(p['title'][:60] for p, _b, _s, _h in sent)})" if sent else "")
               + f", {len(skipped)} skipped." + (f" Problems: {'; '.join(errors)}" if errors else ""))
    _db("UPDATE lead_autopilot SET last_summary = ? WHERE id = 1", (summary[:2000],))
    return {"summary": summary, "sent": [{"title": p["title"], "url": p["url"], "hunt_id": h, "score": s}
                                         for p, _b, s, h in sent], "skipped": len(skipped), "errors": errors}
