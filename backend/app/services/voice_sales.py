"""Voice commands for the sales pages: leads, answers, meetings, proposals, invoices and goals. Owner only.

They act at once and need no AI. Nothing is sent, booked or paid by voice: a spoken meeting or proposal is filled in on
its page, and the owner presses the button there.
"""

import difflib
import re
from datetime import datetime, timedelta

from app.services import followup_service as fu

PAGES = {
    "home": ("dashboard", "home", "main screen"), "lead-finder": ("find leads", "lead finder", "found leads"), "lead-scoring": ("lead scoring", "scoring", "scores"),
    "decision-makers": ("decision makers", "decision maker"), "first-emails": ("first emails", "first email", "drafts", "email drafts"), "inbox": ("inbox", "replies", "mail", "emails"),
    "followups": ("follow ups", "follow-ups", "followups", "follow up", "deal board", "board"), "sheet-leads": ("leads", "my leads", "lead list", "all leads"),
    "meetings": ("meetings", "meeting", "calendar"), "proposals": ("proposals", "proposal", "prices"), "invoices": ("invoices", "invoice", "payments", "money"), "clients": ("clients", "client", "customers"),
    "goals": ("goals", "goal", "my goals"), "settings": ("settings", "setting"),
}
DAYS = "monday tuesday wednesday thursday friday saturday sunday".split()
NUMBERS = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve".split())} | {"ek": 1, "do": 2, "teen": 3, "char": 4, "panch": 5, "paanch": 5, "chay": 6, "saat": 7, "aath": 8, "nau": 9, "das": 10}
some = lambda n, one, many=None: f"{n} {one if n == 1 else many or one + 's'}"


def is_owner(user_id):
    row = fu._db("SELECT role FROM users WHERE id = ?", (user_id,), "one") if user_id else None
    return bool(row and row["role"] == "admin")


def _open(page, say, **fill):
    return {"say": say, "action": {"type": "open_page", "page": page, **({"fill": fill} if fill else {})}}


def _lead(name):
    """The lead whose company or person sounds most like the spoken name; None when nothing is close."""
    name = re.sub(r"[^\w ]", "", name.lower()).strip()
    best, found = 0, None
    for r in fu._db("SELECT id, company, name FROM followup_leads WHERE owner_id IS NULL", (), "all"):
        for label in (r["company"], r["name"], (r["name"] or "").split(" ")[0]):
            text = re.sub(r"[^\w ]", "", (label or "").lower()).strip()
            if text and name:
                score = difflib.SequenceMatcher(None, name, text).ratio() + (0.25 if len(name) > 3 and re.search(rf"\b{re.escape(name)}\b", text) else 0)
                if score > best:
                    best, found = score, r
    return dict(found) if best >= 0.72 else None


def when(text, now=None):
    """The local date and time in a spoken sentence, or None. An hour without am or pm is taken as working time (9 to 8)."""
    now, low = now or datetime.now(), text.lower().replace("a.m.", "am").replace("p.m.", "pm").replace("a.m", "am").replace("p.m", "pm")
    day = None
    if re.search(r"\btoday\b|\baaj\b|\btonight\b", low):
        day = now.date()
    elif re.search(r"\bday after tomorrow\b|\bparson\b|\bparso\b", low):
        day = now.date() + timedelta(days=2)
    elif re.search(r"\btomorrow\b|\bkal\b", low):
        day = now.date() + timedelta(days=1)
    else:
        named = re.search(rf"\b({'|'.join(DAYS)})\b", low)
        if named:
            day = now.date() + timedelta(days=(DAYS.index(named.group(1)) - now.weekday() - 1) % 7 + 1)
    words = "|".join(NUMBERS)
    clock = re.search(rf"\b(?:at\s+)?(\d{{1,2}}|{words})(?:[:. ](\d\d))?\s*(am|pm|baje|o'?clock)\b", low) or re.search(rf"\bat\s+(\d{{1,2}}|{words})(?:[:. ](\d\d))?\b()", low)
    if not day or not clock:
        return None
    hour, minute = int(NUMBERS.get(clock.group(1), clock.group(1)) if not clock.group(1).isdigit() else clock.group(1)), int(clock.group(2) or 0)
    if hour > 23 or minute > 59:
        return None
    if clock.group(3) == "pm" and hour < 12:
        hour += 12
    elif clock.group(3) == "am" and hour == 12:
        hour = 0
    elif clock.group(3) not in ("am", "pm") and hour < 9:
        hour += 12
    return datetime(day.year, day.month, day.day, hour, minute)


WHEN_WORDS = rf"\b(?:today|tomorrow|day after tomorrow|tonight|aaj|kal|parson?|on|at|next|{'|'.join(DAYS)})\b"


FIND = r"(?:find|finding|search|searching|look|looking|hunt|hunting|get|getting|bring|generate|generating|dhoond\w*|dhund\w*|lao|la do|chahiye\w*|need|want|nikal\w*|talash)"
WHO = r"(?:leads?|clients?|customers?|prospects?|business(?:es)?)"


def _lead_order(clean):
    """(place, trade) when the owner orders a search for leads, both may be empty; None for anything else."""
    text = re.sub(r"^(?:(?:hey|ok|okay|please|harvey|now|abhi|can you|could you|will you|would you|i want you to|i need you to|go(?: and)?|start|begin|try to)[\s,]+)+", "", clean.strip(" .!?"), flags=re.I)
    low = text.lower()
    if re.search(r"\b(?:how|which|who|did|do i|have you|kitn\w*|kaun\w*|repl\w*|status|score[sd]?|scoring|stop|roko|band|don'?t|mat|open|show|goal|page|add|import|edit|delete)\b", low) or re.search(r"https?://", low):
        return None
    where = re.match(rf"{FIND}\b\s*(?:for\s+)?(?:me\s+)?(?:some\s+|any\s+|new\s+|more\s+|\d+\s+)*(.+?)\s+in\s+(.+)$", text, re.I)
    if where:
        from app.services import goal_service
        steps = goal_service._by_words(f"find {where[1]} leads")
        trades = steps[0].get("trades") if steps else []
        place = re.sub(r"\s+(?:for me|please|now|today)$", "", where[2].strip(), flags=re.I).title()
        if trades or re.search(rf"\b{WHO}\b", where[1], re.I):
            return place, trades[0] if trades else ""
        return None
    if re.search(rf"\b{FIND}\b.*\b{WHO}\b|\b{WHO}\b.*\b(?:dhoond\w*|dhund\w*|lao|la do|chahiye\w*|find|search|nikal\w*|talash)\b|^(?:run |the )*lead (?:search|finder|finding|generation)\b", low):
        return None if re.fullmatch(r"(?:the )?find leads page", low) else ("", "")
    return None


def command(clean, visible):
    """Returns {say, action} or None when this is not about sales. `visible(page)` says if a page is in the menu."""
    low = clean.lower().strip(" .!?")
    if visible("command"):
        from app.services import command_service
        found = command_service.speak(clean)
        if found:
            return found
    asks = re.search(r"\b(?:how many|how much|any|what|which|who|do i have|kitn[aeiy]\w*|koi|kya|kaun\w*|is there|are there)\b", low)

    goal = re.match(r"(?:new goal|add (?:a )?goal|create (?:a )?goal|goal)[:,]?\s+(.{4,400})$", clean, re.I)
    if goal and visible("goals"):
        from app.services import goal_service
        try:
            goal_service.add(goal.group(1).strip(" ."))
        except ValueError as error:
            return _open("goals", str(error))
        return _open("goals", "Goal added. Harvey is making the plan.")

    meet = re.search(r"\b(?:book|plan|schedule|set(?: up)?|arrange)\s+(?:a |an |the )?(?:meeting|call)\s+(?:with|for)\s+(.+)$", low) or re.search(r"^(.+?)\s+(?:ke|kay|k)\s+(?:saath|sath)\s+(.*(?:meeting|call).*)$", low)
    if meet:
        name = re.split(WHEN_WORDS, meet.group(1))[0]
        lead, at = _lead(name), when(low)
        if not lead:
            return _open("meetings", f"I found no lead called {name.strip() or 'that'}. Choose it on the page.")
        said = f" on {at.strftime('%A %d %B at %I:%M %p').replace(' 0', ' ')}" if at else ""
        return _open("meetings", f"{lead['company'] or lead['name']}{said}. " + ("Check it and press the button." if at else "Now pick the time."), lead_id=lead["id"], at=at.strftime("%Y-%m-%dT%H:%M") if at else "")
    offer = re.search(r"\b(?:make|write|create|new|start)\s+(?:a |an |the |new )*proposal\s+for\s+(.+)$", low)
    if offer:
        lead = _lead(offer.group(1))
        return _open("proposals", f"A new proposal for {lead['company'] or lead['name']}. Choose the services." if lead else f"I found no lead called {offer.group(1)}. Choose it on the page.", lead_id=lead["id"] if lead else 0)

    if re.search(r"\b(?:what should i do|what'?s next|what to do|my day|brief(?:ing)?|priorit\w+|kya kar(?:na|un|oon)\w*|aaj ka kaam)\b", low):
        from app.services import goal_service
        todo = goal_service.focus()
        if not todo:
            return {"say": "Nothing is waiting for you right now.", "action": None}
        lines = [f"{t['what']}: {t['who']}, {t['why'][0].lower() + t['why'][1:]}." for t in todo[:3]]
        return _open("goals", f"{some(len(todo), 'thing')} to do. First, " + " Then, ".join(lines)) if visible("goals") else {"say": " ".join(lines), "action": None}

    from app.services import lead_finder as finder
    if visible("lead-finder"):
        wish = _lead_order(clean)
        if wish is not None:
            try:
                return _open("lead-finder", finder.order(*wish))
            except ValueError as error:
                return _open("lead-finder", str(error))
    if re.search(r"\b(?:stop|pause|roko|band)\b.*\bscoring\b", low):
        from app.services import lead_scoring_line as line
        line.stop()
        return _open("lead-scoring", "Lead scoring is stopped.")
    if re.search(r"\b(?:start|continue|resume|chalao|shuru)\b.*\bscoring\b|\bscoring\s+(?:chalao|shuru)", low):
        from app.services import lead_scoring_line as line
        line.go_on()
        return _open("lead-scoring", "Lead scoring goes on.")

    if asks:
        answer = _answer(low)
        if answer and visible(answer["action"]["page"]):
            return answer
    return None


def _answer(low):
    if re.search(r"\b(?:repl(?:y|ies)|answers?|jawab|inbox|emails? waiting)\b", low):
        from app.services import inbox_service as inbox
        waiting = [c for c in inbox._conversations(None) if c["needs_reply"] and not c["archived"] and c["status"] not in inbox.AUTOMATIC]
        if not waiting:
            return _open("inbox", "No reply is waiting for you.")
        return _open("inbox", f"{some(len(waiting), 'reply', 'replies')} waiting for your answer. The newest is from {waiting[0]['company'] or waiting[0]['name']}.")
    if re.search(r"\bmeetings?\b|\bcalls?\b", low):
        now = fu._iso(fu._now())
        rows = fu._db("SELECT company, name, email, next_meeting_at FROM followup_leads WHERE next_meeting_at > ? ORDER BY next_meeting_at", (now,), "all")
        if not rows:
            return _open("meetings", "No meeting is planned.")
        at = fu._parse(rows[0]["next_meeting_at"]).astimezone()
        return _open("meetings", f"{some(len(rows), 'meeting')} planned. The next is with {rows[0]['company'] or rows[0]['name'] or rows[0]['email']} on {at.strftime('%A %d %B at %I:%M %p').replace(' 0', ' ')}.")
    if re.search(r"\binvoices?\b|\bmoney\b|\bpayments?\b|\bpais[ae]\b|\bowe[sd]?\b", low):
        from app.services import deal_service as deals, invoice_service as invoices
        sums = [s for s in invoices.overview()["sums"] if s["open"]]
        if not sums:
            return _open("invoices", "No invoice is open.")
        return _open("invoices", " ".join(f"{deals._amount(s, s['open'])} is open" + (f", {deals._amount(s, s['late'])} of it is late." if s["late"] else ".") for s in sums))
    if re.search(r"\bproposals?\b", low):
        n = fu._db("SELECT COUNT(*) AS n FROM proposals WHERE status = 'sent'", (), "one")["n"]
        return _open("proposals", f"{some(n, 'proposal')} waiting for an answer." if n else "No proposal is waiting for an answer.")
    if re.search(r"\bclients?\b", low):
        n = fu._db("SELECT COUNT(*) AS n FROM client_onboardings WHERE status != 'complete'", (), "one")["n"]
        return _open("clients", f"{some(n, 'client project')} in work.")
    if re.search(r"\bdrafts?\b|\bfirst emails?\b", low):
        n = fu._db("SELECT COUNT(*) AS n FROM first_emails WHERE status = 'draft'", (), "one")["n"]
        return _open("first-emails", f"{some(n, 'first email')} ready to read and send.")
    if re.search(r"\bfollow.?ups?\b", low):
        n = fu._db("SELECT COUNT(*) AS n FROM followup_queue WHERE status IN ('waiting_approval', 'approved')", (), "one")["n"]
        until = fu.paused()
        return _open("followups", f"{some(n, 'follow-up')} in line." + (f" They are paused until {datetime.fromisoformat(str(until)[:10]).strftime('%d %B').lstrip('0')}." if until else ""))
    if re.search(r"\bleads?\b", low):
        from app.services import lead_finder as finder, lead_scoring_line as line
        today, mark = datetime.now().date().isoformat(), line.state()["pass_mark"]
        row = fu._db("SELECT COUNT(*) AS n, COALESCE(SUM(status = 'done' AND score > ?), 0) AS good FROM scored_leads WHERE day = ? AND status != 'skipped'", (mark, today), "one")
        total = fu._db("SELECT COUNT(*) AS n FROM followup_leads WHERE owner_id IS NULL", (), "one")["n"]
        return _open("lead-scoring", f"You have {some(total, 'lead')}. Today {row['n']} went to scoring and {row['good']} passed.")
    return None
