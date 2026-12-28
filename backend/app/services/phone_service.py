"""Harvey on the owner's phone, through the owner's own Twilio account: a daily WhatsApp update, WhatsApp commands, and
calls that ask for a yes.

Harvey listens only on this PC, so nothing can call it. It asks Twilio for the pressed key and for new messages instead.
Only these can be approved by phone: follow-ups that wait, requests of the agents, and steps on this PC. A yes counts
only when key 1 was pressed, and only for exactly what was read out: when it changed in the meantime, nothing happens.
"""

import base64
import hashlib
import json
import logging
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

import keyring

from app.services import followup_service as fu

FollowupError = fu.FollowupError
SECRET, SANDBOX = "harvey.phone", "+14155238886"
API, STUDIO, CONTENT = "https://api.twilio.com/2010-04-01/Accounts/", "https://studio.twilio.com/v2/Flows", "https://content.twilio.com/v1/Content"
LISTEN_EVERY, SYNC_EVERY, TRIES, AGAIN_MINUTES = 20, 15, 2, 30
OPEN = ("open", "calling")
LOCK = threading.RLock()
JOB = {"running": False, "listened": 0.0, "synced": 0.0}
logger = logging.getLogger("harvey.phone")


def create_phone_tables(cursor):
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS phone_settings (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            daily_on INTEGER NOT NULL DEFAULT 1,
            daily_at TEXT NOT NULL DEFAULT '10:00',
            calls_on INTEGER NOT NULL DEFAULT 1,
            call_from INTEGER NOT NULL DEFAULT 10,          -- calls only between these hours
            call_to INTEGER NOT NULL DEFAULT 21,
            wait_minutes INTEGER NOT NULL DEFAULT 10,       -- time to answer in Harvey before it calls
            calls_a_day INTEGER NOT NULL DEFAULT 6,
            flow_sid TEXT NOT NULL DEFAULT '',
            template_sid TEXT NOT NULL DEFAULT '',
            template_state TEXT NOT NULL DEFAULT '',
            last_daily TEXT NOT NULL DEFAULT '',
            last_sid TEXT NOT NULL DEFAULT '',              -- the last WhatsApp message, until its end is known
            note TEXT NOT NULL DEFAULT ''
        )""")
    cursor.execute("INSERT OR IGNORE INTO phone_settings (id) VALUES (1)")
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS phone_asks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            kind TEXT NOT NULL,                             -- followups, agent, pc, test
            refs TEXT NOT NULL,                             -- {id: fingerprint of what the owner is asked about}
            title TEXT NOT NULL,
            say TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'open',            -- open, calling, approved, declined, later, gone
            tries INTEGER NOT NULL DEFAULT 0,
            execution TEXT NOT NULL DEFAULT '',
            next_at TEXT NOT NULL,
            how TEXT NOT NULL DEFAULT '',                   -- call, whatsapp, voice, harvey
            note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            ended_at TEXT
        )""")
    cursor.execute("CREATE TABLE IF NOT EXISTS phone_calls (id INTEGER PRIMARY KEY AUTOINCREMENT, day TEXT NOT NULL)")
    cursor.execute("CREATE TABLE IF NOT EXISTS phone_heard (sid TEXT PRIMARY KEY, at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)")


# ---------------------------------------------------------------- the connection

def _secret():
    try:
        return json.loads(keyring.get_password(SECRET, "link") or "null")
    except (keyring.errors.KeyringError, ValueError):
        return None


class _Stay(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None                                         # the token must not travel to another address


class TwilioError(FollowupError):
    def __init__(self, text, code=0):
        super().__init__(text)
        self.code = code


def _call(method, url, values=None, link=None, as_json=False):
    link = link or _secret()
    if not link:
        raise FollowupError("Connect your phone first, in the Command center.")
    headers = {"Authorization": "Basic " + base64.b64encode(f"{link['sid']}:{link['token']}".encode()).decode(), "Accept": "application/json"}
    body = None
    if values is not None and method == "GET":
        url += "?" + urllib.parse.urlencode(values)
    elif values is not None:
        body = json.dumps(values).encode() if as_json else urllib.parse.urlencode(values).encode()
        headers["Content-Type"] = "application/json" if as_json else "application/x-www-form-urlencoded"
    try:
        with urllib.request.build_opener(_Stay).open(urllib.request.Request(url, data=body, headers=headers, method=method), timeout=30) as response:
            return json.loads(response.read(3_000_000).decode("utf-8", "replace") or "{}")
    except urllib.error.HTTPError as error:
        try:
            said = json.loads(error.read(100_000).decode("utf-8", "replace"))
        except (ValueError, OSError):
            said = {}
        code = int(said.get("code") or 0)
        if error.code == 401:
            raise TwilioError("Twilio does not accept the Account SID and Auth Token. Copy both again from the Twilio Console.", code) from None
        raise TwilioError(_words(code) or f"Twilio said: {str(said.get('message') or f'error {error.code}')[:300]}", code) from None
    except OSError:
        raise FollowupError("Harvey could not reach Twilio. Check the internet connection and try again.") from None
    except ValueError:
        raise FollowupError("Twilio did not answer as expected. Try again in a few minutes.") from None


def _words(code):
    return {63016: "WhatsApp did not deliver it: free text is only allowed for 24 hours after you write to Harvey's number. Send it any message on WhatsApp, or have the daily message approved below.",
            63015: "WhatsApp did not deliver it: your phone has not joined the Twilio sandbox, or the three days are over. Send the join message again.",
            63007: "This number is not a WhatsApp sender in your Twilio account.",
            21215: "Twilio may not call your country yet. In the Twilio Console open Voice, Settings, Geo permissions and allow it.",
            13227: "Twilio may not call your country yet. In the Twilio Console open Voice, Settings, Geo permissions and allow it.",
            21219: "A Twilio trial can only call a number you have verified in the Twilio Console.",
            21210: "The call number is not one of your Twilio numbers."}.get(code, "")


def _number(value, what):
    number = re.sub(r"[\s().-]", "", str(value or "")).removeprefix("whatsapp:")
    number = "+" + number[2:] if number.startswith("00") else number
    if not re.fullmatch(r"\+[1-9]\d{7,14}", number):
        raise FollowupError(f"Write {what} with the country code, for example +92 300 1234567.")
    return number


FLOW = {"description": "Harvey asks its owner for a yes", "initial_state": "Trigger", "flags": {"allow_concurrent_calls": True}, "states": [
    {"name": "Trigger", "type": "trigger", "transitions": [{"event": "incomingMessage"}, {"event": "incomingCall"}, {"event": "incomingRequest", "next": "ring"}], "properties": {"offset": {"x": 0, "y": 0}}},
    {"name": "ring", "type": "make-outgoing-call-v2", "transitions": [{"event": "answered", "next": "ask"}, {"event": "busy"}, {"event": "noAnswer"}, {"event": "failed"}],
     "properties": {"offset": {"x": 0, "y": 200}, "from": "{{flow.channel.address}}", "to": "{{contact.channel.address}}", "timeout": 40}},
    {"name": "ask", "type": "gather-input-on-call", "transitions": [{"event": "keypress", "next": "thanks"}, {"event": "speech"}, {"event": "timeout"}],
     "properties": {"offset": {"x": 0, "y": 400}, "say": "{{flow.data.say}}", "loop": 2, "timeout": 8, "number_of_digits": 1, "stop_gather": True, "finish_on_key": "#", "gather_language": "en", "language": "en-US", "voice": "alice"}},
    {"name": "thanks", "type": "say-play", "transitions": [{"event": "audioComplete"}], "properties": {"offset": {"x": 0, "y": 600}, "say": "Thank you. Harvey has your answer. Goodbye.", "loop": 1, "language": "en-US", "voice": "alice"}}]}


def settings():
    row = dict(fu._db("SELECT * FROM phone_settings WHERE id = 1", (), "one"))
    return {**row, "daily_on": bool(row["daily_on"]), "calls_on": bool(row["calls_on"])}


def _set(**values):
    fu._db(f"UPDATE phone_settings SET {', '.join(f'{k} = ?' for k in values)} WHERE id = 1", tuple(values.values()))


def status():
    link, now = _secret(), settings()
    hide = lambda n: f"{n[:3]} ••• {n[-3:]}" if n else ""
    return {"connected": bool(link), "phone": hide(link["phone"]) if link else "", "can_call": bool(link and link["call_from"]), "can_write": bool(link and link["whatsapp_from"]),
            "sandbox": bool(link and link["whatsapp_from"] == SANDBOX), "whatsapp_from": link["whatsapp_from"] if link else "", **{k: now[k] for k in ("daily_on", "daily_at", "calls_on", "call_from", "call_to", "wait_minutes", "calls_a_day", "template_state", "last_daily", "note")},
            "calls_today": _calls_today()}


def connect(sid, token, phone, call_from="", whatsapp_from=""):
    sid, token = str(sid or "").strip(), str(token or "").strip()
    if not re.fullmatch(r"AC[0-9a-fA-F]{32}", sid) or not re.fullmatch(r"[0-9a-fA-F]{32}", token):
        raise FollowupError("Copy the Account SID (it starts with AC) and the Auth Token from the first page of the Twilio Console.")
    link = {"sid": sid, "token": token, "phone": _number(phone, "your mobile number"), "call_from": _number(call_from, "the Twilio number") if str(call_from or "").strip() else "",
            "whatsapp_from": _number(whatsapp_from, "the WhatsApp number") if str(whatsapp_from or "").strip() else ""}
    if not link["call_from"] and not link["whatsapp_from"]:
        raise FollowupError("Write the Twilio number for calls, the WhatsApp number, or both.")
    if link["phone"] in (link["call_from"], link["whatsapp_from"]):
        raise FollowupError("Your own mobile and Harvey's number must be two different numbers.")
    account = _call("GET", f"{API}{sid}.json", link=link)
    if account.get("status") != "active":
        raise FollowupError("Twilio says this account is not active.")
    flow = ""
    if link["call_from"]:
        owned = _call("GET", f"{API}{sid}/IncomingPhoneNumbers.json", {"PhoneNumber": link["call_from"]}, link).get("incoming_phone_numbers") or []
        if not any(n.get("phone_number") == link["call_from"] for n in owned):
            raise FollowupError("The call number is not in this Twilio account. Copy it from Phone Numbers, Active numbers.")
        flow = _call("POST", STUDIO, {"FriendlyName": "Harvey asks", "Status": "published", "Definition": json.dumps(FLOW)}, link).get("sid", "")
    keyring.set_password(SECRET, "link", json.dumps(link))
    _set(flow_sid=flow, template_sid="", template_state="", last_sid="", note="Twilio trial account: calls and WhatsApp are limited until you upgrade it." if account.get("type") == "Trial" else "")
    for message in _inbound(link) if link["whatsapp_from"] else []:
        fu._db("INSERT OR IGNORE INTO phone_heard (sid) VALUES (?)", (message["sid"],))      # what was written before today is not a command
    return status()


def disconnect():
    with LOCK:
        try:
            keyring.delete_password(SECRET, "link")
        except keyring.errors.PasswordDeleteError:
            pass
        fu._db("UPDATE phone_asks SET status = 'open', execution = '' WHERE status = 'calling'")
        _set(note="", last_sid="")
    return status()


def change(values):
    values = {k: v for k, v in values.items() if v is not None}
    if "daily_at" in values and not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", values["daily_at"]):
        raise FollowupError("Write the time like 10:00.")
    after = {**settings(), **values}
    if not 0 <= after["call_from"] < after["call_to"] <= 24:
        raise FollowupError("Calls must end later than they start.")
    if values:
        _set(**{k: int(v) if isinstance(v, bool) else v for k, v in values.items()})
    return status()


# ---------------------------------------------------------------- what waits for a yes

def _mark(*parts):
    return hashlib.sha256("\x1f".join(str(p) for p in parts).encode()).hexdigest()[:20]


def _followups():
    rows = fu._db("""SELECT q.id, q.to_email, q.subject, q.body, l.company, l.name FROM followup_queue q JOIN followup_leads l ON l.id = q.lead_id
                     WHERE q.status = 'waiting_approval' AND l.owner_id IS NULL ORDER BY q.id""", (), "all")
    return {str(r["id"]): (_mark(r["to_email"], r["subject"], r["body"]), r["company"] or r["name"] or r["to_email"], "") for r in rows}


def _agents():
    from app.services import agent_service
    return {str(a["id"]): (_mark(a["tool_key"], a["tool_input_json"]), f"{a['agent_name']}: {a['tool_label']}", a["reason"]) for a in agent_service.list_approvals()}


DOES = {"run_command": "Run this command", "delete": "Move to the Recycle Bin", "move_path": "Move", "write_file": "Write the file", "open_path": "Open", "open_app": "Start", "browser_click": "Click on", "browser_type": "Type on a website",
        "browser_open": "Open the website", "read_file": "Read the file", "click": "Click on the screen", "key": "Press the keys", "type": "Type", "copy": "Copy"}


def _pc():
    rows = fu._db("""SELECT s.id, s.action, s.args_json, s.risk_reason, t.prompt FROM operator_steps s JOIN operator_tasks t ON t.id = s.task_id
                     WHERE s.status = 'waiting' AND s.action != 'ask_user' AND t.status = 'waiting_approval'""", (), "all")
    out = {}
    for r in rows:
        args = json.loads(r["args_json"] or "{}")
        what = (" to " if r["action"] in ("move_path", "copy") else ", ").join(str(v)[:160] for v in args.values() if isinstance(v, (str, int, float)) and not isinstance(v, bool))
        out[str(r["id"])] = (_mark(r["action"], r["args_json"]), f"{DOES.get(r['action'], r['action'].replace('_', ' ').capitalize())}: {what}".strip(": "), f"For the task: {r['prompt'][:140]}. {r['risk_reason'] or ''}")
    return out


SOURCES = {"followups": _followups, "agent": _agents, "pc": _pc}


def _plain(text, longest=300):
    return " ".join(re.sub(r"[{}<>*_`|]", " ", str(text)).split())[:longest]


def _add(kind, items, wait):
    names = [i[1] for i in items.values()]
    if kind == "followups":
        listed = ", ".join(names[:5]) + (f" and {len(names) - 5} more" if len(names) > 5 else "")
        title, detail, yes, no = f"{len(names)} follow-up{'s' if len(names) != 1 else ''}: {listed}", "", "send " + ("them" if len(names) > 1 else "it"), "skip " + ("them" if len(names) > 1 else "it")
    else:
        title, detail, yes, no = names[0], next(iter(items.values()))[2], "allow it", "refuse it"
    lead = {"followups": "These emails wait for your yes", "agent": "An agent asks for permission", "pc": "On your computer I want to do this"}[kind]
    say = f"Hello, this is Harvey. {lead}. {_plain(title)}. {_plain(detail, 250)} Press 1 to {yes}. Press 2 to {no}. Press 3 to decide later."
    fu._db("INSERT INTO phone_asks (kind, refs, title, say, note, next_at) VALUES (?, ?, ?, ?, ?, ?)", (kind, json.dumps({k: v[0] for k, v in items.items()}), _plain(title), say, _plain(detail, 400), fu._iso(fu._now() + timedelta(minutes=wait))))


def sync():
    """Keep the list of questions equal to what really waits."""
    with LOCK:
        wait, known = settings()["wait_minutes"], {k: {} for k in SOURCES}
        have = {kind: read() for kind, read in SOURCES.items()}
        for ask in fu._db("SELECT * FROM phone_asks WHERE status IN ('open', 'calling', 'later') AND kind != 'test'", (), "all"):
            refs = json.loads(ask["refs"])
            if {k: have[ask["kind"]].get(k, ("",))[0] for k in refs} == refs:
                known[ask["kind"]].update(refs)
            elif ask["status"] != "calling":                # answered somewhere else, or changed: ask anew about what is left
                fu._db("UPDATE phone_asks SET status = 'gone', ended_at = CURRENT_TIMESTAMP WHERE id = ?", (ask["id"],))
            else:
                known[ask["kind"]].update({k: have[ask["kind"]][k][0] for k in refs if k in have[ask["kind"]]})
        for kind, items in have.items():
            new = {k: v for k, v in items.items() if k not in known[kind]}
            if not new:
                continue
            if kind == "followups":
                _add(kind, new, wait)
            else:
                for key, item in new.items():
                    _add(kind, {key: item}, wait)


def asks():
    """What waits for a yes, for the screens."""
    sync()
    return [{k: r[k] for k in ("id", "kind", "title", "note", "status", "tries", "created_at")} for r in
            fu._db("SELECT * FROM phone_asks WHERE status IN ('open', 'calling', 'later') AND kind != 'test' ORDER BY id", (), "all")]


def _owner():
    row = fu._db("SELECT id FROM users WHERE role = 'admin' ORDER BY id LIMIT 1", (), "one")
    return row["id"] if row else 1


def answer(ask_id, yes, how="harvey"):
    """The owner's yes or no to one question. Returns one sentence about what happened."""
    with LOCK:
        ask = fu._db("SELECT * FROM phone_asks WHERE id = ?", (ask_id,), "one")
        if not ask or ask["kind"] == "test" or ask["status"] not in (*OPEN, "later"):
            raise FollowupError("This question is not open any more.")
        refs, now = json.loads(ask["refs"]), SOURCES[ask["kind"]]()
        if {k: now.get(k, ("",))[0] for k in refs} != refs:
            fu._db("UPDATE phone_asks SET status = 'gone', ended_at = CURRENT_TIMESTAMP WHERE id = ?", (ask_id,))
            sync()
            raise FollowupError("Something about it has changed, so nothing was done. Look at the new question.")
        fu._db("UPDATE phone_asks SET status = ?, how = ?, ended_at = CURRENT_TIMESTAMP WHERE id = ?", ("approved" if yes else "declined", how, ask_id))
    done, problems = 0, []
    for ref in refs:
        try:
            if ask["kind"] == "followups":
                fu.approve(int(ref)) if yes else fu.skip_item(int(ref))
            elif ask["kind"] == "agent":
                from app.services import agent_service
                agent_service.decide_approval(int(ref), "approved" if yes else "rejected", None, _owner())
            else:
                from app.services import operator_agent
                operator_agent.decide(int(ref), yes)
            done += 1
        except (ValueError, OSError) as error:
            problems.append(str(error))
    said = {"followups": f"{done} follow-up{'s' if done != 1 else ''} {'approved' if yes else 'skipped'}.", "agent": "Allowed." if yes else "Refused.", "pc": "Allowed. Harvey goes on." if yes else "Refused."}[ask["kind"]] if done else "Nothing was done."
    said += f" {problems[0]}" if problems else ""
    fu._db("UPDATE phone_asks SET note = ? WHERE id = ?", (said[:400], ask_id))
    return said


# ---------------------------------------------------------------- calls

def _calls_today():
    return fu._db("SELECT COUNT(*) AS n FROM phone_calls WHERE day = ?", (datetime.now().date().isoformat(),), "one")["n"]


def _again(ask, why):
    """No answer: one more try later, then the question stays in Harvey."""
    last = ask["tries"] >= TRIES or ask["kind"] == "test"
    fu._db("UPDATE phone_asks SET status = ?, execution = '', next_at = ?, note = CASE WHEN kind = 'test' THEN ? ELSE note END WHERE id = ? AND status = 'calling'",
           ("later" if last else "open", fu._iso(fu._now() + timedelta(minutes=AGAIN_MINUTES)), why, ask["id"]))
    _set(note=why)
    if last and ask["kind"] != "test" and (_secret() or {}).get("whatsapp_from"):
        try:
            write(f"I called you but got no answer.\n{ask['title']}\nWrite: approve {ask['id']}, or: decline {ask['id']}")
        except FollowupError:
            pass


def _digits(context):
    """The key pressed at the question, from Twilio's record of the call. Anything unclear is no answer."""
    widgets = (context.get("context") or {}).get("widgets") if isinstance(context.get("context"), dict) else None
    asked = widgets.get("ask") if isinstance(widgets, dict) else None
    pressed = (asked.get("Digits") or asked.get("digits")) if isinstance(asked, dict) else None
    return str(pressed).strip() if pressed is not None else ""


def _ring(ask):
    link, now = _secret(), settings()
    with LOCK:
        if _db_status(ask["id"]) != "open" or fu._db("SELECT 1 FROM phone_asks WHERE status = 'calling'", (), "one"):
            return
        fu._db("INSERT INTO phone_calls (day) VALUES (?)", (datetime.now().date().isoformat(),))
        fu._db("UPDATE phone_asks SET status = 'calling', tries = tries + 1, execution = '', next_at = ? WHERE id = ?", (fu._iso(fu._now()), ask["id"]))
    try:
        made = _call("POST", f"{STUDIO}/{now['flow_sid']}/Executions", {"To": link["phone"], "From": link["call_from"], "Parameters": json.dumps({"say": ask["say"]})})
        fu._db("UPDATE phone_asks SET execution = ? WHERE id = ?", (made["sid"], ask["id"]))
        _set(note="")
    except (FollowupError, KeyError) as error:
        _again({**ask, "tries": ask["tries"] + 1}, str(error) if isinstance(error, FollowupError) else "Twilio did not start the call.")


def _db_status(ask_id):
    row = fu._db("SELECT status FROM phone_asks WHERE id = ?", (ask_id,), "one")
    return row["status"] if row else ""


def _hear(ask):
    """Look how a running call ended."""
    flow, old = settings()["flow_sid"], fu._now() - fu._parse(ask["next_at"]) > timedelta(minutes=5)
    if not ask["execution"]:
        if old:
            _again(ask, "Harvey stopped while it was calling.")
        return
    url = f"{STUDIO}/{flow}/Executions/{ask['execution']}"
    if _call("GET", url).get("status") != "ended":
        if old:
            _call("POST", url, {"Status": "ended"})
            _again(ask, "The call took too long.")
        return
    key = _digits(_call("GET", f"{url}/Context"))
    if ask["kind"] == "test":
        fu._db("UPDATE phone_asks SET status = 'gone', note = ? WHERE id = ?", (f"The call works. You pressed {key}." if key else "The call ended, but no key was pressed.", ask["id"]))
    elif key in ("1", "2"):
        try:
            answer(ask["id"], key == "1", "call")
        except FollowupError as error:
            _set(note=str(error))
    elif key:
        fu._db("UPDATE phone_asks SET status = 'later' WHERE id = ?", (ask["id"],))
    else:
        _again(ask, "You did not answer, or pressed no key.")


def calls():
    """One step of calling: listen to the running call, or start the next one."""
    link, now = _secret(), settings()
    running = fu._db("SELECT * FROM phone_asks WHERE status = 'calling' ORDER BY id LIMIT 1", (), "one")
    if not link or not link["call_from"] or not now["flow_sid"]:
        return
    if running:
        _hear(dict(running))
        return
    ask = fu._db("SELECT * FROM phone_asks WHERE status = 'open' AND next_at <= ? ORDER BY kind != 'test', next_at LIMIT 1", (fu._iso(fu._now()),), "one")
    if not ask:
        return
    if ask["kind"] != "test":
        quiet = ask["kind"] == "followups" and fu.paused()          # an approved follow-up could not go out now
        if quiet or not now["calls_on"] or not now["call_from"] <= datetime.now().hour < now["call_to"] or _calls_today() >= now["calls_a_day"]:
            return
    _ring(dict(ask))


def call_now(test=False):
    """The owner asked for the call: about the oldest question, or a test."""
    link = _secret()
    if not link or not link["call_from"]:
        raise FollowupError("Connect a Twilio number for calls first, in the Command center.")
    if fu._db("SELECT 1 FROM phone_asks WHERE status = 'calling'", (), "one"):
        raise FollowupError("Harvey is calling you already.")
    if test:
        fu._db("UPDATE phone_asks SET status = 'gone' WHERE kind = 'test' AND status = 'open'")
        fu._db("INSERT INTO phone_asks (kind, refs, title, say, next_at) VALUES ('test', '{}', 'Test call', 'Hello, this is Harvey. This is a test call. Please press 1.', ?)", (fu._iso(fu._now()),))
        ask = fu._db("SELECT * FROM phone_asks WHERE kind = 'test' AND status = 'open' ORDER BY id DESC LIMIT 1", (), "one")
    else:
        sync()
        ask = fu._db("SELECT * FROM phone_asks WHERE status IN ('open', 'later') AND kind != 'test' ORDER BY id LIMIT 1", (), "one")
        if not ask:
            raise FollowupError("Nothing waits for your yes right now.")
        fu._db("UPDATE phone_asks SET status = 'open' WHERE id = ?", (ask["id"],))
    _ring(dict(ask))
    return {"note": settings()["note"], "id": ask["id"]}


def test_result():
    row = fu._db("SELECT status, note FROM phone_asks WHERE kind = 'test' ORDER BY id DESC LIMIT 1", (), "one")
    return dict(row) if row else {"status": "", "note": ""}


# ---------------------------------------------------------------- WhatsApp: the daily update

def daily_facts():
    from app.services import goal_service, invoice_service, lead_finder
    brief, counts, todo = fu.daily_brief(), lead_finder.overview()["counts"], goal_service.focus()
    money = [f"{s['open']:g} {s['currency']}" for s in invoice_service.overview()["sums"] if s["open"]]
    goal, waits = brief["goal"], len(asks())
    return {"day": datetime.now().strftime("%A %d %B"), "month": f"{goal['found']} of {goal['target']} leads this month",
            "yesterday": f"{brief['yesterday_sent']} emails sent, {brief['replied_yesterday']} replies", "found": f"{counts['business'] + counts['no_website']} leads found, {counts['request']} people asking for work",
            "waiting": f"{waits} question{'s' if waits != 1 else ''} for your yes" if waits else "nothing for your yes", "money": f"{', '.join(money)} open" if money else "no open invoice",
            "first": "; ".join(f"{t['what']}: {t['who']}" for t in todo[:3]) or "nothing urgent"}


LINES = (("Month", "month"), ("Yesterday", "yesterday"), ("Found by Harvey", "found"), ("Waiting", "waiting"), ("Invoices", "money"), ("Do first", "first"))


def daily_text():
    f = daily_facts()
    return f"Harvey, {f['day']}\n\n" + "\n".join(f"*{label}:* {f[key]}" for label, key in LINES) + "\n\nWrite help to see what you can ask me here."


def write(text, link=None):
    link = link or _secret()
    if not link or not link["whatsapp_from"]:
        raise FollowupError("Connect a WhatsApp number first, in the Command center.")
    sent = _call("POST", f"{API}{link['sid']}/Messages.json", {"To": f"whatsapp:{link['phone']}", "From": f"whatsapp:{link['whatsapp_from']}", "Body": text[:1500]}, link)
    _set(last_sid=sent.get("sid", ""))
    return sent


def send_daily():
    link, now = _secret(), settings()
    if not link or not link["whatsapp_from"]:
        raise FollowupError("Connect a WhatsApp number first, in the Command center.")
    if now["template_sid"] and now["template_state"] == "approved":
        f = daily_facts()
        values = {str(i): _plain(v, 240) for i, v in enumerate([f["day"], *(f[key] for _, key in LINES)], start=1)}
        sent = _call("POST", f"{API}{link['sid']}/Messages.json", {"To": f"whatsapp:{link['phone']}", "From": f"whatsapp:{link['whatsapp_from']}", "ContentSid": now["template_sid"], "ContentVariables": json.dumps(values)}, link)
        _set(last_sid=sent.get("sid", ""))
    else:
        write(daily_text(), link)
    _set(last_daily=datetime.now().date().isoformat(), note="")


def make_template():
    """Ask WhatsApp to approve the daily message, so it may arrive on days when the owner did not write."""
    link, now = _secret(), settings()
    if not link or not link["whatsapp_from"] or link["whatsapp_from"] == SANDBOX:
        raise FollowupError("WhatsApp approves messages only for your own WhatsApp sender, not for the Twilio test number.")
    if now["template_sid"]:
        return template_state()
    body = "Harvey daily update for {{1}}.\n" + "\n".join(f"{label}: {{{{{i}}}}}." for i, (label, _) in enumerate(LINES, start=2)) + "\nWrite help to see what you can ask Harvey here on WhatsApp."
    samples = ["Monday 4 January", "12 of 100 leads this month", "15 emails sent, 2 replies", "40 leads found, 3 people asking for work", "2 questions for your yes", "500 USD open", "Answer: Sun Bakery"]
    made = _call("POST", CONTENT, {"friendly_name": "harvey_daily_update", "language": "en", "variables": {str(i): s for i, s in enumerate(samples, start=1)}, "types": {"twilio/text": {"body": body}}}, link, True)
    _call("POST", f"{CONTENT}/{made['sid']}/ApprovalRequests/whatsapp", {"name": "harvey_daily_update", "category": "UTILITY"}, link, True)
    _set(template_sid=made["sid"], template_state="pending")
    return status()


def template_state():
    now = settings()
    if now["template_sid"]:
        said = (_call("GET", f"{CONTENT}/{now['template_sid']}/ApprovalRequests").get("whatsapp") or {})
        _set(template_state=str(said.get("status") or "pending")[:30])
        if said.get("status") == "rejected":
            _set(template_sid="", note=f"WhatsApp refused the daily message: {str(said.get('rejection_reason') or 'no reason given')[:200]}")
    return status()


def _delivered():
    """Tell the owner when the last message did not arrive."""
    sid = settings()["last_sid"]
    if not sid:
        return
    said = _call("GET", f"{API}{_secret()['sid']}/Messages/{sid}.json")
    if said.get("status") in ("failed", "undelivered"):
        _set(last_sid="", note=_words(int(said.get("error_code") or 0)) or f"WhatsApp did not deliver the last message (Twilio error {said.get('error_code')}).")
    elif said.get("status") in ("sent", "delivered", "read"):
        _set(last_sid="")


# ---------------------------------------------------------------- WhatsApp: the owner writes

HELP = ("You can write:\n*update* - today's numbers\n*waiting* - what needs your yes\n*approve 12* or *decline 12*\n*call me* - I ask you by phone\n"
        "*any replies?*, *any meetings?*, *how much money is open?*\n*find dentists in Austin*\n*new goal: ...*\n*check Sun Bakery* - I read their website on your PC\n*on my pc: ...* - a task on your computer")


def _inbound(link):
    rows = _call("GET", f"{API}{link['sid']}/Messages.json", {"To": f"whatsapp:{link['whatsapp_from']}", "From": f"whatsapp:{link['phone']}", "PageSize": 20}, link).get("messages") or []
    return [m for m in rows if m.get("direction") == "inbound" and m.get("from") == f"whatsapp:{link['phone']}"]


def understand(text):
    """The answer to one WhatsApp message of the owner."""
    from app.services import command_service, voice_commands
    low = " ".join(text.lower().split()).strip(" .!")
    if low in ("help", "menu", "?", "hi", "hello", "salam", "assalam o alaikum"):
        return HELP
    if low in ("update", "status", "daily", "report"):
        return daily_text()
    said = command_service.speak(text, "whatsapp") or voice_commands.instant(text, _owner())
    return (said or {}).get("say") or "I did not understand that.\n" + HELP


def listen():
    link = _secret()
    if not link or not link["whatsapp_from"]:
        return
    for m in reversed(_inbound(link)):
        if fu._db("SELECT 1 FROM phone_heard WHERE sid = ?", (m["sid"],), "one"):
            continue
        fu._db("INSERT INTO phone_heard (sid) VALUES (?)", (m["sid"],))       # first, so a command never runs twice
        try:
            at = parsedate_to_datetime(m.get("date_sent") or m.get("date_created"))
        except (TypeError, ValueError):
            continue
        if datetime.now(timezone.utc) - at > timedelta(hours=2):
            continue                                        # Harvey was closed: an old command must not start now
        try:
            said = understand(str(m.get("body") or "")[:1000])
        except (FollowupError, ValueError) as error:
            said = str(error)
        write(said, link)
    _delivered()


# ---------------------------------------------------------------- by itself

def _daily_due():
    link, now, at = _secret(), settings(), datetime.now()
    return bool(link and link["whatsapp_from"] and now["daily_on"] and now["last_daily"] != at.date().isoformat() and now["daily_at"] <= at.strftime("%H:%M") < "23:30")


def work():
    clock = time.monotonic()
    if clock - JOB["synced"] >= SYNC_EVERY:
        JOB["synced"] = clock
        sync()
    if not _secret():
        return
    calls()
    if _daily_due():
        try:
            send_daily()
        except FollowupError as error:
            _set(last_daily=datetime.now().date().isoformat(), note=f"Today's update was not sent. {error}")
    if clock - JOB["listened"] >= LISTEN_EVERY:
        JOB["listened"] = clock
        listen()


def schedule():
    if JOB["running"]:
        return

    def run():
        try:
            work()
        except FollowupError as error:
            logger.warning("Phone: %s", error)
        except Exception:
            logger.exception("Phone work failed")
        finally:
            JOB["running"] = False
    JOB["running"] = True
    threading.Thread(target=run, daemon=True).start()
