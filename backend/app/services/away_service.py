"""Holiday and out-of-office replies: read the day they are back and hold the lead's follow-ups until the day after it."""

import re
from datetime import date, datetime, timedelta

from app.services import followup_service as fu

MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()
DAYS = "monday tuesday wednesday thursday friday saturday sunday".split()
MONTH = r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?"
YEAR = r"(?:,?\s+(20\d\d)\b)?"
DAY_MONTH = re.compile(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?{MONTH}(?![a-z]){YEAR}", re.I)
MONTH_DAY = re.compile(rf"\b{MONTH}\s+(\d{{1,2}})(?:st|nd|rd|th)?\b(?!:){YEAR}", re.I)
NUMBERS = re.compile(r"(?<![\d/.-])(\d{1,2})(?:/(\d{1,2})(?:/(\d{4}|\d{2}))?|[.-](\d{1,2})[.-](\d{4}|\d{2}))(?![\d/])")
ISO_DAY = re.compile(r"\b(20\d\d)-(\d\d)-(\d\d)\b")
WEEKDAY = re.compile(rf"\b({'|'.join(DAYS)})\b", re.I)

# What makes an automatic reply one about being away, and what stands before the day they are back.
AWAY = re.compile(r"out of (?:the )?office|\b(?:on|annual|parental|maternity|sick) leave\b|vacation|holiday|\baway\b|re-?open|clos(?:ed|ure|ing)|shut ?down"
                  r"|(?:christmas|festive|summer|winter|new year'?s?|on (?:a )?)\s*break|\breturn(?:ing)?\b|\bback (?:on|in|at)\b", re.I)
RETURN = re.compile(r"\b(?:re-?open\w*|open(?:s|ing)?(?: again)?|return\w*|back|resum\w+|until|till?|through|thru)\b", re.I)
SEASON = re.compile(r"christmas|new year|festive|xmas|holiday season|in 20\d\d", re.I)
LONGEST = 150                                               # days; a day further off is about something else
UNKNOWN = 7                                                 # days to wait when they do not say when they are back


def _near(day, month, year, sent):
    """That day as a date after the email; without a year, the next one."""
    for y in [year] if year else [sent.year, sent.year + 1]:
        try:
            found = date(y, month, day)
        except ValueError:
            continue
        if sent < found <= sent + timedelta(days=LONGEST):
            return found
    return None


def _dates(text, sent):
    """[(where it stands, date)] for every day after `sent` that the text names."""
    out = []
    month = lambda word: MONTHS.index(word[:3].lower()) + 1
    year = lambda y: (int(y) + (2000 if int(y) < 100 else 0)) if y else None
    for m in DAY_MONTH.finditer(text):
        out.append((m.start(), _near(int(m[1]), month(m[2]), year(m[3]), sent)))
    for m in MONTH_DAY.finditer(text):
        out.append((m.start(), _near(int(m[2]), month(m[1]), year(m[3]), sent)))
    for m in ISO_DAY.finditer(text):
        out.append((m.start(), _near(int(m[3]), int(m[2]), int(m[1]), sent)))
    for m in NUMBERS.finditer(text):                        # 12/28 or 28/12: only one order exists, or the nearer one is meant
        a, b, y = int(m[1]), int(m[2] or m[4]), year(m[3] or m[5])
        both = [d for d in (_near(a, b, y, sent), _near(b, a, y, sent)) if d]
        out.append((m.start(), min(both, default=None)))
    return [(at, found) for at, found in out if found]


def back_on(subject, text, sent):
    """The day they are back (a date), or None when this automatic reply is not about being away."""
    whole = f"{subject}\n\n{text}"
    if not AWAY.search(whole):
        return None
    returns, others = [], []
    for part in re.split(r"(?<=[.!?])\s+(?=[A-Z])|\n\s*\n", whole):
        part = re.sub(r"\s+", " ", part)
        named = _dates(part, sent)
        for at, found in named:
            (returns if RETURN.search(part[max(0, at - 90):at]) else others).append(found)
        if not named and (word := re.search(rf"{RETURN.pattern}[^.]{{0,40}}?{WEEKDAY.pattern}", part, re.I)):
            ahead = (DAYS.index(word[1].lower()) - sent.weekday() - 1) % 7 + 1       # "back on Monday": the next one
            returns.append(sent + timedelta(days=ahead))
    if returns:
        return max(returns)
    if others and re.search(r"clos(?:ed|ure|ing)|\baway\b|leave|vacation|holiday|break|out of", whole, re.I):
        return max(others) + timedelta(days=1)              # "closed 24 December - 3 January"
    from app.services import inbox_service
    if SEASON.search(whole) and sent.month in (12, 1):
        start = date(sent.year + (sent.month == 12), 1, 2)  # no day given: the first Monday after New Year
        monday = start + timedelta(days=-start.weekday() % 7)
        return monday if monday > sent else sent + timedelta(days=UNKNOWN)
    return sent + timedelta(days=UNKNOWN) if inbox_service.OUT_OF_OFFICE.search(whole) else None


def refresh():
    """Read the automatic replies in the Inbox copy and note on each lead until when they are away. Returns how many leads changed."""
    since = fu._iso(fu._now() - timedelta(days=LONGEST))
    mails = fu._db("""SELECT i.from_address, i.subject, i.text, i.at, m.owner_id FROM inbox_messages i JOIN followup_mailboxes m ON m.id = i.mailbox_id
                      WHERE i.side = 'them' AND i.kind IN ('ooo', 'auto') AND i.at >= ? ORDER BY i.at""", (since,), "all")
    leads = [dict(r) for r in fu._db("SELECT * FROM followup_leads WHERE first_sent_at IS NOT NULL", (), "all")]
    changed = 0
    for lead in leads:
        addresses = {a.lower() for a in fu._addresses(lead)}
        domains = {a.split("@", 1)[1] for a in addresses} - fu.FREE_MAIL
        until = ""
        for mail in mails:                                  # the newest that names a day counts
            sender = mail["from_address"]
            if mail["at"] >= lead["first_sent_at"] and fu._same_owner(dict(mail), lead) and (sender in addresses or sender.split("@")[-1] in domains):
                found = back_on(mail["subject"], mail["text"], fu._parse(mail["at"]).astimezone().date())
                until = found.isoformat() if found else until
        if until != (lead["away_until"] or ""):
            fu._set_lead(lead["id"], away_until=until)
            changed += 1
    if changed:
        fu.LEADS_CACHE.clear()
    return changed


def free_from(lead):
    """When follow-ups may go again: the day after they are back. None when they are not away."""
    if not lead.get("away_until"):
        return None
    moment = datetime.combine(date.fromisoformat(lead["away_until"]) + timedelta(days=1), datetime.min.time()).astimezone()
    return moment if moment > fu._now() else None
