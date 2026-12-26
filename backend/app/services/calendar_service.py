"""The owner's Google Calendar: free times, booking and Google Meet links.

Same way as the leads sheet: the owner pastes a small script into their own Google account and gives Harvey its link, so
there is no password and no Google key here. The link and its private key stay in keyring. An event is made only when the
owner presses Book, and Google emails the client an invitation only when the owner ticks that box.
"""

import json
import re
import secrets
import urllib.error
import urllib.request
import uuid
from datetime import date, datetime, time as clock, timedelta, timezone

import keyring

from app.core import focus
from app.services import followup_service as fu

FollowupError = fu.FollowupError
SECRET = "harvey.calendar"
LENGTHS = (15, 30, 45, 60)


def create_calendar_tables(cursor):
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS calendar_state (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            from_hour INTEGER NOT NULL DEFAULT 10,
            to_hour INTEGER NOT NULL DEFAULT 22,
            days TEXT NOT NULL DEFAULT '0,1,2,3,4',     -- Monday is 0
            account TEXT NOT NULL DEFAULT ''
        )""")
    cursor.execute("INSERT OR IGNORE INTO calendar_state (id) VALUES (1)")
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS calendar_events (
            lead_id INTEGER PRIMARY KEY,
            event_id TEXT NOT NULL,
            start TEXT NOT NULL,
            minutes INTEGER NOT NULL DEFAULT 30,
            meet TEXT NOT NULL DEFAULT '',
            link TEXT NOT NULL DEFAULT '',
            invited INTEGER NOT NULL DEFAULT 0,
            booked INTEGER NOT NULL DEFAULT 0           -- 0: asked, but Google has not confirmed it
        )""")


# ---------------------------------------------------------------- the link to Google

def _secret():
    try:
        return json.loads(keyring.get_password(SECRET, "link") or "null")
    except Exception:
        return None


def status():
    row = dict(fu._db("SELECT * FROM calendar_state WHERE id = 1", (), "one"))
    return {"connected": bool(_secret()), "account": row["account"], "from_hour": row["from_hour"], "to_hour": row["to_hour"], "days": [int(d) for d in row["days"].split(",") if d]}


def set_hours(from_hour, to_hour, days):
    if not 0 <= from_hour < to_hour <= 24:
        raise FollowupError("The last hour must be after the first.")
    days = sorted({d for d in days if d in range(7)})
    if not days:
        raise FollowupError("Choose at least one day.")
    fu._db("UPDATE calendar_state SET from_hour = ?, to_hour = ?, days = ?", (from_hour, to_hour, ",".join(map(str, days))))
    return status()


def script():
    key = keyring.get_password(SECRET, "pending") or secrets.token_urlsafe(24)
    keyring.set_password(SECRET, "pending", key)
    return SCRIPT.replace("__KEY__", key)


def connect(url):
    url = str(url or "").strip()
    if not re.fullmatch(r"https://script\.google\.com/macros/s/[\w-]+/exec", url):
        raise FollowupError("Paste the Web app link from Deploy. It starts with https://script.google.com/macros/s/ and ends with /exec.")
    key = keyring.get_password(SECRET, "pending") or (_secret() or {}).get("key")
    if not key:
        raise FollowupError("Copy Harvey's calendar script first, then paste its link.")
    account = str(_call({"action": "hello"}, {"url": url, "key": key}).get("account") or "")[:120]
    keyring.set_password(SECRET, "link", json.dumps({"url": url, "key": key}))
    fu._db("UPDATE calendar_state SET account = ?", (account,))
    focus.update(switched_off=[s for s in focus.settings()["switched_off"] if s != "google_calendar"])
    return status()


def disconnect():
    """Harvey forgets the link. The events stay in Google Calendar."""
    if _secret():
        keyring.delete_password(SECRET, "link")
    fu._db("UPDATE calendar_state SET account = ''")
    return status()


def _call(payload, link=None):
    link = link or _secret()
    if not link:
        raise FollowupError("Connect Google Calendar first.")
    request = urllib.request.Request(link["url"], data=json.dumps({"key": link["key"], **payload}).encode(), headers={**fu.SHEET_HEADERS, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            body = response.read(2_000_000).decode("utf-8", "replace")
    except urllib.error.HTTPError as error:
        raise FollowupError(fu.SHEET_HTTP_HELP.get(error.code, f"Google answered with error {error.code}. Deploy the calendar script again and paste the new link.")) from None
    except OSError:
        raise FollowupError("Harvey could not reach Google Calendar. Check the internet connection and try again.") from None
    try:
        answer = json.loads(body)
    except ValueError:
        raise FollowupError("The calendar script did not answer as expected. Check that you allowed it, that 'Who has access' is Anyone, and that the Calendar service is added.") from None
    if not isinstance(answer, dict) or answer.get("error"):
        said = str(answer.get("error") if isinstance(answer, dict) else "")[:200]
        if "Calendar is not defined" in said:
            said = "the Calendar service is not added yet. In the script press + next to Services, choose Google Calendar API, press Add, then deploy a new version."
        raise FollowupError(f"Google Calendar said: {said or 'an unknown answer'}")
    return answer


# ---------------------------------------------------------------- free times

_stamp = lambda moment: moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
_moment = lambda text: datetime.fromisoformat(str(text).replace("Z", "+00:00")).astimezone(timezone.utc)


def _busy(start, end, but=None):
    """Everything in the way: Google Calendar, and the meetings Harvey knows. `but`: a lead whose own meeting does not count."""
    mine = fu._db("SELECT * FROM calendar_events WHERE lead_id = ?", (but,), "one") if but else None
    answer = _call({"action": "busy", "from": _stamp(start), "to": _stamp(end), "but": mine["event_id"] if mine else ""})
    out = [(_moment(b["start"]), _moment(b["end"])) for b in answer.get("busy") or []]
    for r in fu._db("SELECT id, next_meeting_at FROM followup_leads WHERE next_meeting_at IS NOT NULL AND next_meeting_at != ''", (), "all"):
        if r["id"] != but:
            at = fu._parse(r["next_meeting_at"])
            out.append((at, at + timedelta(minutes=30)))
    return out


def free(first, days=1, minutes=30, lead_id=None):
    """Free start times (UTC) from the local day `first`, inside the owner's hours for calls."""
    if minutes not in LENGTHS:
        raise FollowupError("Choose 15, 30, 45 or 60 minutes.")
    now, hours, out = datetime.now(timezone.utc) + timedelta(minutes=30), status(), []
    open_, close = [], []
    for n in range(days):
        day = first + timedelta(days=n)
        if day.weekday() in hours["days"]:
            midnight = datetime.combine(day, clock(0))
            open_.append((midnight + timedelta(hours=hours["from_hour"])).astimezone(timezone.utc))
            close.append((midnight + timedelta(hours=hours["to_hour"])).astimezone(timezone.utc))
    if not open_:
        return []
    busy, length = _busy(open_[0], close[-1], lead_id), timedelta(minutes=minutes)
    for start, end in zip(open_, close):
        at = start
        while at + length <= end:
            if at > now and all(at >= b or at + length <= a for a, b in busy):
                out.append(at)
            at += timedelta(minutes=30)
    return [_stamp(t) for t in out]


OFFER = {"at": None, "times": []}


def offer():
    """Three free times on different days as words, for a drafted reply. Empty when the calendar is not connected."""
    if not _secret():
        return []
    now = datetime.now()
    if OFFER["at"] and now - OFFER["at"] < timedelta(minutes=10):
        return OFFER["times"]
    try:
        times = [_moment(t).astimezone() for t in free(date.today() + timedelta(days=1), 7)]
    except FollowupError:
        return []
    days = {}
    for t in times:
        days.setdefault(t.date(), []).append(t)
    picks = [slots[len(slots) // 2] for slots in list(days.values())[:3]]
    zone = lambda t: "UTC" + t.strftime("%z")[:3] + (":" + t.strftime("%z")[3:] if t.strftime("%z")[3:] != "00" else "")
    OFFER.update(at=now, times=[f"{t.strftime('%A %d %B, %I:%M %p')} ({zone(t)})" for t in picks])
    return OFFER["times"]


# ---------------------------------------------------------------- booking

def book(lead_id, at, minutes=30, invite=False, note="", by=None):
    """Put the call in Google Calendar with a Meet link. Booking the same lead again moves the event it already has."""
    lead = fu._db("SELECT * FROM followup_leads WHERE id = ?", (lead_id,), "one")
    if not lead:
        raise FollowupError("Lead not found.")
    if minutes not in LENGTHS:
        raise FollowupError("Choose 15, 30, 45 or 60 minutes.")
    try:
        start = _moment(at)
    except ValueError:
        raise FollowupError("Pick a date and time.") from None
    end = start + timedelta(minutes=minutes)
    if start < datetime.now(timezone.utc):
        raise FollowupError("That time has passed.")
    if invite and fu._suppressed(lead["email"]):
        raise FollowupError("This address asked not to be contacted, so Harvey will not invite it.")
    if any(start < b and end > a for a, b in _busy(start, end, lead_id)):
        raise FollowupError("You are not free at that time any more. Choose another one.")
    known = fu._db("SELECT * FROM calendar_events WHERE lead_id = ?", (lead_id,), "one")
    event = known["event_id"] if known else "hv" + uuid.uuid4().hex             # kept first, so a second try cannot make a second event
    invite = bool(invite or (known and known["invited"]))                       # someone who was invited hears about a move too
    fu._db("INSERT OR REPLACE INTO calendar_events (lead_id, event_id, start, minutes, meet, link, invited, booked) VALUES (?, ?, ?, ?, ?, ?, ?, 0)",
           (lead_id, event, _stamp(start), minutes, known["meet"] if known else "", known["link"] if known else "", int(invite)))
    from app.services import deal_service
    answer = _call({"action": "book", "id": event, "title": f"Call: {lead['company'] or lead['name'] or lead['email']} and {deal_service.rules()['business']}", "start": _stamp(start), "end": _stamp(end),
                    "guest": lead["email"] if invite else "", "notes": str(note or "").strip()[:300] if not invite else ""})
    link = lambda name, host: answer.get(name) if str(answer.get(name) or "").startswith(host) else ""
    fu._db("UPDATE calendar_events SET meet = ?, link = ?, booked = 1 WHERE lead_id = ?", (link("meet", "https://meet.google.com/"), link("link", "https://www.google.com/calendar/") or link("link", "https://calendar.google.com/"), lead_id))
    fu.set_meeting(lead_id, fu._iso(start), note, by=by)
    OFFER["at"] = None
    return events()[lead_id]


def cancel(lead_id):
    """Take the event out of Google Calendar. An invited client gets Google's cancellation."""
    known = fu._db("SELECT * FROM calendar_events WHERE lead_id = ?", (lead_id,), "one")
    if known:
        _call({"action": "cancel", "id": known["event_id"], "tell": bool(known["invited"])})
        fu._db("DELETE FROM calendar_events WHERE lead_id = ?", (lead_id,))
        OFFER["at"] = None


def events():
    return {r["lead_id"]: {**dict(r), "invited": bool(r["invited"]), "booked": bool(r["booked"])} for r in fu._db("SELECT * FROM calendar_events", (), "all")}


SCRIPT = r"""// Harvey calendar: lets Harvey see when you are busy, and add, move or cancel only the calls you book in Harvey.
// It never reads what your other events are about. Needs the "Google Calendar API" under Services.
const HARVEY_KEY = "__KEY__";

function doPost(e) {
  try {
    const body = JSON.parse(e.postData.contents);
    if (body.key !== HARVEY_KEY) return reply({ error: "wrong key" });
    if (body.action === "hello") return reply({ account: Calendar.Calendars.get("primary").id });
    if (body.action === "busy") return reply({ busy: busy(body.from, body.to, body.but) });
    if (body.id && !/^hv[0-9a-f]{32}$/.test(body.id)) return reply({ error: "not an event of Harvey" });
    if (body.action === "book") return reply(book(body));
    if (body.action === "cancel") return reply(cancel(body));
    return reply({ error: "unknown action" });
  } catch (err) {
    return reply({ error: String(err.message || err) });
  }
}

function busy(from, to, but) {
  const out = [];
  let page = null;
  do {
    const list = Calendar.Events.list("primary", { timeMin: from, timeMax: to, singleEvents: true, maxResults: 250, pageToken: page,
      fields: "nextPageToken,items(id,status,transparency,start,end,attendees(self,responseStatus))" });
    (list.items || []).forEach(function (event) {
      const me = (event.attendees || []).filter(function (a) { return a.self; })[0];
      if (event.id === but || event.status === "cancelled" || event.transparency === "transparent" || (me && me.responseStatus === "declined")) return;
      const day = function (d) { return new Date(d + "T00:00:00").toISOString(); };
      out.push({ start: event.start.dateTime ? new Date(event.start.dateTime).toISOString() : day(event.start.date),
                 end: event.end.dateTime ? new Date(event.end.dateTime).toISOString() : day(event.end.date) });
    });
    page = list.nextPageToken;
  } while (page);
  return out;
}

function book(body) {
  const event = { summary: body.title, start: { dateTime: body.start }, end: { dateTime: body.end }, status: "confirmed" };
  if (body.notes) event.description = body.notes;
  if (body.guest) event.attendees = [{ email: body.guest }];
  const how = { conferenceDataVersion: 1, sendUpdates: body.guest ? "all" : "none" };
  let old = null;
  try { old = Calendar.Events.get("primary", body.id); } catch (err) { old = null; }
  if (!old || !old.conferenceData) event.conferenceData = { createRequest: { requestId: body.id + Date.now(), conferenceSolutionKey: { type: "hangoutsMeet" } } };
  let made;
  if (old) made = Calendar.Events.patch(event, "primary", body.id, how);
  else { event.id = body.id; made = Calendar.Events.insert(event, "primary", how); }
  for (let i = 0; i < 4 && !made.hangoutLink; i++) { Utilities.sleep(700); made = Calendar.Events.get("primary", body.id); }
  return { ok: true, meet: made.hangoutLink || "", link: made.htmlLink || "" };
}

function cancel(body) {
  try {
    Calendar.Events.remove("primary", body.id, { sendUpdates: body.tell ? "all" : "none" });
  } catch (err) {
    if (!/not found|deleted|410|404/i.test(String(err.message || err))) throw err;
  }
  return { ok: true };
}

function reply(data) {
  return ContentService.createTextOutput(JSON.stringify(data)).setMimeType(ContentService.MimeType.JSON);
}
"""
