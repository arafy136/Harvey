"""Goals: the owner says in plain words what they want, and Harvey works on it until it is reached or cannot go further.

A goal becomes a few steps from a fixed list. Every step is measured in Harvey's own data, so "done" is counted, never
claimed by an AI. No step sends an email, bids, books or pays: what needs the owner's hand is where a goal ends.
"""

import json
import logging
import re
import threading
import time
from datetime import timedelta

from app.services import agent_llm, first_email_service as first, followup_service as fu, inbox_service as inbox
from app.services import lead_finder as finder, lead_hunter_service as hunter, lead_scoring_line as line, reply_writer

FollowupError = fu.FollowupError
LONGEST_DAYS, EVERY = 14, 45
EXTRA = 60                          # businesses a day a goal may check on top of the automatic search, which uses its whole limit by itself
STEPS = {"find_leads": "Find businesses that pass the score", "find_no_website": "Find businesses without a website", "find_requests": "Look for people asking for this work",
         "write_emails": "Write the first emails", "draft_replies": "Write answers to new replies", "focus_list": "Make a list of what to do first"}
JOB = {"running": False, "at": 0.0}
LOCK = threading.Lock()
logger = logging.getLogger("harvey.goals")


def create_goal_tables(cursor):
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS goals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            text TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'planning',    -- planning, working, done, stuck, stopped
            note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            ended_at TEXT
        )""")
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS goal_steps (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            goal_id INTEGER NOT NULL REFERENCES goals(id) ON DELETE CASCADE,
            kind TEXT NOT NULL,
            args TEXT NOT NULL DEFAULT '{}',
            status TEXT NOT NULL DEFAULT 'waiting',     -- waiting, working, done, stuck
            have INTEGER NOT NULL DEFAULT 0,
            want INTEGER NOT NULL DEFAULT 0,
            note TEXT NOT NULL DEFAULT '',
            started_at TEXT
        )""")


# ---------------------------------------------------------------- from words to steps

PLANNER = """You turn a wish of the owner of a small web and design agency into steps for their sales program. The wish may be in English, Urdu or Roman Urdu.
Reply with JSON: {"steps": [{"kind": "...", "count": number, "trades": [...], "places": [...]}], "cannot": "one plain sentence about the part these steps cannot do, or empty"}
Use only these kinds, in the order they must happen, at most 5:
- find_leads: find businesses whose website needs work and check them. count = how many good ones (default 10)
- find_no_website: find businesses that have no website. count = how many (default 20)
- find_requests: look on tender services, job boards and Freelancer for people asking for web or design work now
- write_emails: write first emails for the good leads that have none yet (nothing is sent)
- draft_replies: write answers to clients' replies that wait (nothing is sent)
- focus_list: a list of which leads and tasks to do first
"trades" may only have keys from the given list; leave it empty for all kinds of business. "places" are cities written like "Austin, Texas, USA", at most 8:
for a region, name real cities in it; leave it empty when no place was given.
find_leads already writes the first emails. Not possible: sending, bidding, logging in, reading Upwork, LinkedIn, Facebook, Instagram or Google Maps. Never promise results."""

COUNT = re.compile(r"\b(\d{1,3})\b(?!\s*(?:%|days?|hours?|weeks?|din|\+))")


def _by_words(text):
    """The plan without an AI: enough for the usual wishes."""
    low, steps = text.lower(), []
    trades = [k for k, (label, _) in finder.TRADES.items() if any(re.search(rf"\b{re.escape(w[:-1] if w.endswith('s') else w)}", low) for w in [k, *re.findall(r"[a-zé]{5,}", label.lower())] if w not in ("services", "studios", "houses", "agents", "shops"))]
    place = re.search(r"\b(?:in|near|from)\s+((?:[A-Z][\w.'-]+[ ,]*){1,5})", text)
    places = [place.group(1).strip(" ,.")] if place and not re.search(r"freelancer|upwork|google|linkedin", place.group(1), re.I) else []
    count = int(COUNT.search(low).group(1)) if COUNT.search(low) else 0
    if re.search(r"(?:without|no|don'?t have (?:a|any)|baghair|bina)\s+(?:a\s+)?website", low):
        steps.append({"kind": "find_no_website", "count": count, "trades": trades, "places": places})
    elif re.search(r"\b(?:freelancer|tenders?|jobs?|projects?|requests?)\b", low):
        steps.append({"kind": "find_requests"})
    elif re.search(r"\b(?:find|search|get|bring|dhoond\w*|dhund\w*|chahiye)\b", low) and re.search(r"\b(?:leads?|clients?|business\w*|customers?|prospects?)\b", low) or trades:
        steps.append({"kind": "find_leads", "count": count, "trades": trades, "places": places})
    if re.search(r"\brepl(?:y|ies)|\banswer|\bjawab", low):
        steps.append({"kind": "draft_replies"})
    if re.search(r"\b(?:write|draft)\b.*\bemails?\b", low):
        steps.append({"kind": "write_emails"})
    if re.search(r"\b(?:review|focus|priorit\w+|today|this week|what (?:should|to)|kya kar)", low):
        steps.append({"kind": "focus_list"})
    return steps


def _clean(raw):
    out = []
    for s in raw if isinstance(raw, list) else []:
        if not isinstance(s, dict) or s.get("kind") not in STEPS or any(s["kind"] == o["kind"] for o in out):
            continue
        texts = lambda name: [" ".join(str(v).split())[:80] for v in s.get(name) or [] if str(v).strip()] if isinstance(s.get(name), list) else []
        try:
            count = int(s.get("count") or 0)
        except (TypeError, ValueError):
            count = 0
        default = {"find_leads": 10, "find_no_website": 20}.get(s["kind"], 0)
        out.append({"kind": s["kind"], "want": min(max(count, 0) or default, 100) if default else 0,
                    "args": {"trades": [t for t in texts("trades") if t in finder.TRADES], "places": texts("places")[:8]} if default else {}})
    return out[:5]


def plan(goal_id):
    goal, note = _goal(goal_id), ""
    try:
        answer = agent_llm.ask_json(PLANNER, {"wish": goal["text"], "trades": {k: v[0] for k, v in finder.TRADES.items()}})
        steps, note = _clean(answer.get("steps")), " ".join(str(answer.get("cannot") or "").split())[:300]
    except agent_llm.BrainError:
        steps = []
    steps = steps or _clean(_by_words(goal["text"]))
    if _goal(goal_id)["status"] != "planning":
        return
    if not steps:
        _end(goal_id, "stuck", note or "Harvey does not know how to do this. Say what to find, how many, and where. For example: Find 10 restaurants in Austin whose website needs work.")
        return
    for s in steps:
        fu._db("INSERT INTO goal_steps (goal_id, kind, args, want) VALUES (?, ?, ?, ?)", (goal_id, s["kind"], json.dumps(s["args"], ensure_ascii=False), s["want"]))
    fu._db("UPDATE goals SET status = 'working', note = ? WHERE id = ?", (note, goal_id))


# ---------------------------------------------------------------- the work: each function does one bit and says (finished, have, note)

def _filter(args):
    """The found leads a step is about: SQL and values."""
    trades, places = args["trades"] or finder.settings()["trades"], args["places"] or finder.settings()["places"]
    return f"f.kind = 'business' AND f.trade IN ({','.join('?' * len(trades))}) AND f.place IN ({','.join('?' * len(places))})", [finder.TRADES[t][0] for t in trades] + places, trades, places


def _search_on(step, args, trades, places):
    """One more city and trade for this step. Returns a note, or None when everything was searched."""
    tried = args.setdefault("tried", [])
    for source, search in (("map", finder.search_map), ("web", finder.search_web)):
        if source == "web" and step["kind"] == "find_no_website":
            continue                                        # that search only returns businesses with a website
        for place in places:
            for trade in trades:
                if [source, place, trade] in tried:
                    continue
                try:
                    new = search(place, trade)
                except (FollowupError, hunter.LeadHunterError) as error:
                    if "does not know" not in str(error):
                        args["failed"] = args.get("failed", 0) + 1
                        if args["failed"] >= 20:
                            return None
                        return f"{finder.SOURCES[source]} did not answer: {error} Harvey tries again."
                    new = 0
                tried.append([source, place, trade])
                args["failed"] = 0
                return f"Searched {finder.TRADES[trade][0].lower()} in {place}: {new} new."
    return None


def _find_leads(step, args):
    where, values, trades, places = _filter(args)
    good = fu._db(f"""SELECT COUNT(DISTINCT s.id) AS n FROM found_leads f JOIN scored_leads s ON s.id = f.scored_id LEFT JOIN first_emails d ON d.lead_id = s.lead_id
                      WHERE {where} AND s.status = 'done' AND s.score > ? AND (s.updated_at >= ? OR d.status = 'draft')""", (*values, line.state()["pass_mark"], step["started_at"]), "one")["n"]
    if good >= step["want"]:
        return "done", good, f"{good} passed. They are in your leads, with a drafted email under First emails."
    busy = fu._db(f"SELECT COUNT(*) AS n FROM found_leads f JOIN scored_leads s ON s.id = f.scored_id WHERE {where} AND s.status IN {line.WORKING}", values, "one")["n"]
    if busy:
        if line.state()["stopped"]:
            return "working", good, f"{busy} wait, because lead scoring is stopped. Press Continue on the Lead scoring page."
        return "working", good, f"Checking {busy} businesses."
    ready = fu._db(f"SELECT f.id FROM found_leads f WHERE {where} AND f.status = 'waiting' ORDER BY f.id LIMIT ?", (*values, min(60, (step["want"] - good) * 8)), "all")
    if ready:
        room = finder.settings()["daily_goal"] + EXTRA - finder.sent_today()
        if room <= 0:
            return "working", good, "Today's limit of businesses to check is reached. Harvey goes on tomorrow."
        sent = finder.feed(min(room, len(ready)), start=False, ids=[r["id"] for r in ready])
        return "working", good, f"Sent {sent} businesses to scoring."
    note = _search_on(step, args, trades, places)
    if note:
        return "working", good, note
    return "done" if good else "stuck", good, f"Found {good} of {step['want']}. Everything in these cities was searched; add more cities to go on."


def _find_no_website(step, args):
    where, values, trades, places = _filter(args)
    have = lambda: fu._db(f"SELECT COUNT(*) AS n FROM found_leads f WHERE {where} AND f.status = 'no_website'", values, "one")["n"]
    note = _search_on(step, args, trades, places) if have() < step["want"] else None
    n = have()
    if n >= step["want"]:
        return "done", n, f"{n} businesses without a website, with their phone or email. See Find leads, Without a website."
    if note:
        return "working", n, note
    return "done" if n else "stuck", n, f"Found {n} of {step['want']}. Everything in these cities was searched; add more cities to go on."


def _find_requests(step, args):
    problems = []
    new = finder.find_requests(finder.settings(), problems)
    finder.JOB["step"] = ""
    n = fu._db("SELECT COUNT(*) AS n FROM found_leads WHERE kind = 'request' AND status = 'new'", (), "one")["n"]
    return "done", n, f"{new} new, {n} open in all. See Find leads, Asking for work now." + (f" Not reached: {'; '.join(problems)[:200]}" if problems else "")


def _write_emails(step, args):
    tried = args.setdefault("tried", [])
    left = [x for x in first.without_draft() if x["lead_id"] not in tried and x["website"] and (not x["scored"] or x["scored"]["passed"])]
    if not left or len(tried) >= 40:
        have = step["have"]
        return "done", have, f"{have} written. Read them under First emails and press Send." + (f" {len(tried) - have} could not be written." if len(tried) > have else "")
    tried.append(left[0]["lead_id"])
    try:
        first.write_draft(left[0]["lead_id"], left[0]["website"])
    except ValueError as error:
        return "working", step["have"], f"{left[0]['company'] or left[0]['email']}: {error}"[:300]
    return "working", step["have"] + 1, f"Wrote to {left[0]['company'] or left[0]['email']}. {len(left) - 1} left."


def _draft_replies(step, args):
    left = len(reply_writer.waiting())
    if left and args.get("rounds", 0) < 10:
        args["rounds"] = args.get("rounds", 0) + 1
        done = reply_writer.run()
        if done or len(reply_writer.waiting()) < left:
            return "working", step["have"] + done, f"{step['have'] + done} answers written."
        return "working", step["have"], "The AI is not available right now. Harvey tries again."
    n = sum(1 for c in inbox._conversations(None) if c["needs_reply"] and reply_writer.ready().get(c["key"]) == c["_genuine"]["key"])
    return "stuck" if left else "done", step["have"], f"{n} answers are ready in the Inbox. Read them and press Send." if n else "No reply is waiting for a written answer."


def focus():
    """What to do first, from Harvey's own data: [{"what", "who", "why", "page"}], the most urgent first."""
    from app.services import deal_service as deals, invoice_service as invoices
    out, now = [], fu._now()
    put = lambda what, who, why, page: out.append({"what": what, "who": who, "why": why, "page": page})
    for m in deals.meetings()["meetings"]:
        at = fu._parse(m["at"])
        if now - timedelta(minutes=30) < at < now + timedelta(days=2):
            put("Meeting", m["company"] or m["name"] or m["email"], at.astimezone().strftime("%A %I:%M %p"), "meetings")
    rank = {"meeting": 0, "interested": 1, "elsewhere": 2, "talking": 3, "proposal": 3}
    since = fu._iso(now - timedelta(days=30))
    waiting = [c for c in inbox._conversations(None) if c["needs_reply"] and not c["archived"] and c["status"] not in inbox.AUTOMATIC and c["at"] >= since]
    for c in sorted(waiting, key=lambda c: (rank.get(c["status"], 4), c["at"])):
        days = (now - fu._parse(c["_genuine"]["at"][:19])).days
        put("Answer", c["company"] or c["name"], f"{dict(inbox.STATUSES).get(c['status'], 'New reply')}, wrote {'today' if not days else 'yesterday' if days == 1 else f'{days} days ago'}", "inbox")
    for i in invoices.overview()["invoices"]:
        if i["state"] == "late":
            put("Late invoice", i["company"], f"{deals._amount(i, i['open'])} was due on {invoices._day(i['due'])}", "invoices")
    for p in deals.proposals()["proposals"]:
        if p["status"] == "sent" and p["updated_at"] < fu._iso(now - timedelta(days=3)):
            put("Ask about the proposal", p["company"], f"{p['title']}: no answer for {(now - fu._parse(p['updated_at'])).days} days", "proposals")
    drafts = fu._db("""SELECT l.company, l.email, MAX(s.score) AS score FROM first_emails d JOIN followup_leads l ON l.id = d.lead_id LEFT JOIN scored_leads s ON s.lead_id = d.lead_id AND s.status = 'done'
                       WHERE d.status = 'draft' AND l.owner_id IS NULL GROUP BY d.id ORDER BY score DESC LIMIT 5""", (), "all")
    for d in drafts:
        put("Send the first email", d["company"] or d["email"], f"Score {d['score']}" if d["score"] is not None else "Drafted", "first-emails")
    return out


def _focus_list(step, args):
    args["list"] = focus()[:25]
    return "done", len(args["list"]), "The most urgent first." if args["list"] else "Nothing is waiting for you."


WORK = {"find_leads": _find_leads, "find_no_website": _find_no_website, "find_requests": _find_requests, "write_emails": _write_emails, "draft_replies": _draft_replies, "focus_list": _focus_list}


# ---------------------------------------------------------------- moving on

def _goal(goal_id):
    row = fu._db("SELECT * FROM goals WHERE id = ?", (goal_id,), "one")
    if not row:
        raise FollowupError("That goal is gone.")
    return dict(row)


def _steps(goal_id):
    return [{**dict(r), "args": json.loads(r["args"])} for r in fu._db("SELECT * FROM goal_steps WHERE goal_id = ? ORDER BY id", (goal_id,), "all")]


def _end(goal_id, status, note):
    fu._db("UPDATE goals SET status = ?, note = ?, ended_at = CURRENT_TIMESTAMP WHERE id = ?", (status, note, goal_id))


def advance(goal_id):
    """One bit of work on one goal."""
    goal = _goal(goal_id)
    if goal["status"] == "planning":
        plan(goal_id)
        return
    if goal["status"] != "working":
        return
    steps = _steps(goal_id)
    step = next((s for s in steps if s["status"] in ("waiting", "working")), None)
    if step and goal["created_at"] < fu._iso(fu._now() - timedelta(days=LONGEST_DAYS)):
        _end(goal_id, "stuck", f"Stopped after {LONGEST_DAYS} days at: {STEPS[step['kind']].lower()}.")
        return
    if step:
        if not step["started_at"]:
            step["started_at"] = fu._iso(fu._now())
            fu._db("UPDATE goal_steps SET status = 'working', started_at = ? WHERE id = ?", (step["started_at"], step["id"]))
        try:
            status, have, note = WORK[step["kind"]](step, step["args"])
        except ValueError as error:
            status, have, note = "stuck", step["have"], str(error)
        fu._db("UPDATE goal_steps SET status = ?, have = ?, note = ?, args = ? WHERE id = ?", (status, have, note[:500], json.dumps(step["args"], ensure_ascii=False), step["id"]))
        steps = _steps(goal_id)
    if all(s["status"] in ("done", "stuck") for s in steps) and _goal(goal_id)["status"] == "working":
        short = [s for s in steps if s["status"] == "stuck" or s["have"] < s["want"]]
        _end(goal_id, "stuck" if short else "done", goal["note"])


def schedule():
    now = time.monotonic()
    if JOB["running"] or now - JOB["at"] < EVERY or finder.JOB["running"]:
        return
    todo = fu._db("SELECT id FROM goals WHERE status IN ('planning', 'working') ORDER BY id", (), "all")
    if not todo:
        return

    def work():
        try:
            for goal in todo[:3]:
                advance(goal["id"])
        except Exception:
            logger.exception("A goal could not go on")
        finally:
            JOB["running"] = False
    with LOCK:
        if JOB["running"]:
            return
        JOB.update(running=True, at=now)
    threading.Thread(target=work, daemon=True).start()


# ---------------------------------------------------------------- the page

def add(text):
    text = " ".join(str(text or "").split())[:400]
    if len(text) < 5:
        raise FollowupError("Write what you want in one sentence.")
    if fu._db("SELECT COUNT(*) AS n FROM goals WHERE status IN ('planning', 'working')", (), "one")["n"] >= 5:
        raise FollowupError("Five goals are running already. Stop one first.")
    goal_id = fu._db("INSERT INTO goals (text) VALUES (?)", (text,))
    JOB["at"] = 0.0                                         # start at the next tick
    return view(goal_id)


def view(goal_id):
    return {**_goal(goal_id), "steps": [{**{k: s[k] for k in ("id", "kind", "status", "have", "want", "note")}, "label": STEPS[s["kind"]], "places": s["args"].get("places") or [],
                                         "trades": [finder.TRADES[t][0] for t in s["args"].get("trades") or [] if t in finder.TRADES], "list": s["args"].get("list") or []} for s in _steps(goal_id)]}


def stop(goal_id):
    if _goal(goal_id)["status"] in ("planning", "working"):
        _end(goal_id, "stopped", "You stopped it.")
    return view(goal_id)


def remove(goal_id):
    if _goal(goal_id)["status"] in ("planning", "working"):
        raise FollowupError("Stop it first.")
    fu._db("DELETE FROM goal_steps WHERE goal_id = ?", (goal_id,))
    fu._db("DELETE FROM goals WHERE id = ?", (goal_id,))


def overview():
    goals = [view(r["id"]) for r in fu._db("SELECT id FROM goals ORDER BY status IN ('planning', 'working') DESC, id DESC LIMIT 50", (), "all")]
    mine = {g["text"].lower() for g in goals}
    old = [r["outcome"] for r in fu._db("SELECT DISTINCT outcome FROM autonomous_missions WHERE status = 'blocked' ORDER BY id DESC LIMIT 12", (), "all")]
    return {"goals": goals, "focus": focus()[:12], "old": [o for o in old if " ".join(o.split())[:400].lower() not in mine]}
