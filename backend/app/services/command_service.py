"""The command center: what waits for the owner's yes, work on this computer, and the phone. Reached by voice, by
WhatsApp and on its page. Owner only; every order here works without an AI, except free orders for the computer.
"""

import re
from datetime import datetime, timedelta

from app.services import followup_service as fu, phone_service as phone

NUMBER = r"(?:number |no\.? |#|question )?(\d{1,6})"


def overview():
    from app.services import operator_agent as op, site_check as prospects
    tasks = [{**{k: t[k] for k in ("id", "status", "result", "created_at")}, "prompt": re.sub(r" #lead \d+$", "", t["prompt"])} for t in op.list_tasks(4)]
    return {"asks": phone.asks(), "phone": phone.status(), "pc": {"enabled": op.get_settings()["enabled"], "approval": op.get_settings()["approval_mode"], "current": op.WORKER.current, "tasks": tasks},
            "checks": prospects.recent(), "suggest": prospects.suggest()}


def _task(prompt):
    from app.services import operator_agent as op, voice_sales
    owner = phone._owner()
    checked = re.fullmatch(r"check\s+(?:out\s+)?(?:the\s+)?(?:lead\s+|website of\s+|prospect\s+)?(.+?)(?:'s website)?(?:\s+(?:on|from) (?:the|my) (?:computer|pc))?", prompt, re.I)
    if checked:
        from app.services import site_check as prospects
        lead = voice_sales._lead(checked[1])
        if lead:
            prospects.start(lead["id"], owner)
            return f"Opening the website of {lead['company'] or lead['name']} on your computer."
        return f"I found no lead called {checked[1]}."
    op.create_task(prompt, owner)
    return "Working on it on your computer."


def speak(text, how="voice"):
    """{"say", "action"} for an order of the command center, or None when it is about something else."""
    clean = " ".join(text.split()).strip(" .!?")
    low, center = clean.lower(), {"type": "open_page", "page": "command"}
    said = lambda say, action=center: {"say": say, "action": action}
    try:
        # A yes needs the number, so a word heard wrong can never approve something.
        yes = re.fullmatch(rf"(approve|allow|yes(?: to)?|decline|refuse|reject|no(?: to)?)\s+{NUMBER}", low)
        if yes:
            return said(phone.answer(int(yes[2]), yes[1].split()[0] in ("approve", "allow", "yes"), how))
        if re.fullmatch(r"(?:approve|allow|yes|decline|refuse|reject|no|haan|nahi)(?: it| them| all| everything)?", low) and (how == "whatsapp" or re.match(r"approve|allow|decline|refuse|reject", low)):
            asks = phone.asks()
            if how == "whatsapp" and len(asks) == 1 and re.fullmatch(r"yes|no|approve|decline|haan|nahi", low):
                return said(phone.answer(asks[0]["id"], low in ("yes", "approve", "haan"), how))
            return said("Say the number with it, for example: approve " + (str(asks[0]["id"]) if asks else "12") + "." if asks else "Nothing waits for your yes.")
        if re.fullmatch(r"(?:what(?:'s| is| are)? )?(?:is )?(?:waiting|pending)(?: for me| for my (?:yes|approval))?|what needs my (?:yes|approval|ok)|(?:my |show |the )*approvals?|kya wait kar raha hai", low):
            asks = phone.asks()
            if not asks:
                return said("Nothing waits for your yes.")
            return said(("\n" if how == "whatsapp" else " ").join(f"Number {a['id']}: {a['title']}." for a in asks[:4]) + (f" And {len(asks) - 4} more." if len(asks) > 4 else ""))
        if how == "voice" and re.fullmatch(r"(?:good ?bye|bye(?: bye)?|that'?s all|stop listening|(?:end|close|stop) (?:the )?(?:voice )?(?:channel|conversation)|khuda hafiz|allah hafiz)(?: harvey| zara)?", low):
            return said("Goodbye.", {"type": "end_channel"})
        if re.fullmatch(r"call me(?: now| on my phone| please)?|(?:mujhe )?call karo", low):
            note = phone.call_now()["note"]
            return said(note or "I am calling you now.")
        if re.fullmatch(r"(?:send|give)(?: me)?(?: the| my| an| today's)?(?: daily)? (?:update|report)(?: (?:on|to|by) (?:my )?(?:whatsapp|phone))?|whatsapp (?:update|report)", low):
            phone.send_daily()
            return said("The update is on its way to your WhatsApp.")
        order = re.fullmatch(r"(?:(?:on|with) (?:my|the|this) (?:computer|pc|laptop)|computer|pc)[,:]?\s+(.{3,1000})", clean, re.I) or re.fullmatch(r"(.{3,1000}?)\s+on (?:my|the|this) (?:computer|pc|laptop)", clean, re.I)
        if order:
            return said(_task(order[1]))
        if re.fullmatch(r"check\s+.{2,80}", low):
            from app.services import voice_sales
            name = re.sub(r"^check\s+(?:out\s+)?(?:the\s+)?(?:lead\s+|website of\s+|prospect\s+)?|'s website$", "", clean, flags=re.I)
            if voice_sales._lead(name):
                return said(_task(clean))
        if re.fullmatch(r"(?:open |show |go to )?(?:the |my )?(?:command cent(?:er|re)|voice cent(?:er|re))", low):
            return said("Opening the command center.")
    except (fu.FollowupError, ValueError) as error:
        return said(str(error))
    return None


def dashboard(owner=None):
    """The Dashboard's chart and lists. `owner` None is the administrator; staff get only their own chart."""
    today, own, args = datetime.now().date(), *fu._own(owner, "owner_id")
    try:
        added = fu._lead_dates() if owner is None else fu._added_dates(owner)
    except fu.FollowupError:                                # the sheet cannot be read now: the chart says so
        added = None
    sent = [fu._parse(r["first_sent_at"]).astimezone().date() for r in fu._db(f"SELECT first_sent_at FROM followup_leads WHERE first_sent_at IS NOT NULL AND {own}", args, "all")]
    days = [today - timedelta(days=n) for n in range(13, -1, -1)]
    out = {"days": [{"day": d.isoformat(), "added": added.count(d) if added is not None else None, "sent": sent.count(d)} for d in days]}
    if owner is not None:
        return out
    from app.services import goal_service
    month = today.replace(day=1)
    since = fu._iso(datetime(month.year, month.month, 1).astimezone())
    count = lambda sql: fu._db(f"SELECT COUNT(*) AS n FROM {sql}", (since,), "one")["n"]
    work = goal_service.overview()
    goals = [{"text": g["text"], "steps": len(g["steps"]), "done": sum(s["status"] == "done" for s in g["steps"])} for g in work["goals"] if g["status"] in ("planning", "working")]
    return {**out, "focus": work["focus"][:4], "asks": phone.asks(), "goals": goals[:4], "steps": [
        ["sheet-leads", "New leads", sum(d >= month for d in added) if added is not None else None], ["first-emails", "Emailed", sum(d >= month for d in sent)],
        ["inbox", "Wrote back", count("followup_leads WHERE owner_id IS NULL AND replied_at >= ?")], ["proposals", "Proposals", count("proposals WHERE status != 'draft' AND created_at >= ?")],
        ["followups", "Won", count("followup_leads WHERE owner_id IS NULL AND stage = 'won' AND stage_at >= ?")]]}
