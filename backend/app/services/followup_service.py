"""Follow-up agent: reads the owner's Google Sheet of emailed leads, finds each first email in the owner's
own mailboxes (IMAP), and sends a short follow-up in the same thread when no reply has come after the wait
(by default: 24 hours after the first email, 72 hours after follow-up 1, 7 days after follow-up 2). A reply, a bounce or an opt-out stops it.

Passwords and the sheet link stay in keyring. In "approve" mode every follow-up waits for the owner's click.
"""

import email
import hashlib
import email.header
import email.policy
import email.utils
import html as html_lib
import os
import imaplib
import json
import re
import secrets
import smtplib
import ssl
import logging
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from email.message import EmailMessage
from email.utils import formataddr, getaddresses, make_msgid, parsedate_to_datetime

import keyring

from app.core import focus
from app.db.database import get_connection
from app.services import integration_service

MAILBOX_SECRET = "harvey.followups.mailbox"
SHEET_SECRET = "harvey.followups.sheet"
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+'-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
HARVEY_COLUMNS = ("Harvey status", "Follow-ups sent", "Last email", "Next follow-up")
PLACEHOLDERS = {"first_name", "name", "company", "sender_name", "subject"}
AUTO_REPLY = re.compile(r"^(automatic reply|auto(matic)?[- ]?reply|out of (the )?office|ooo\b|autoreply|away from)", re.I)
BOUNCE_FROM = re.compile(r"mailer-daemon|postmaster|mail delivery", re.I)
# The owner's own words in their sheet that mean "this lead has answered or is closed": no more follow-ups.
OWNER_STOP = re.compile(r"\b(not interested|interested|positive|negative|replied|responded|answered|won|lost|closed|hired|"
                        r"booked|meeting|call (?:booked|scheduled|done)|converted|deal|signed|paid|do not|don'?t|"
                        r"unsubscribed?|no thanks|stop|declined|rejected|spam|wrong (?:email|person)|bounced?)\b", re.I)
NOTE_COLUMNS = re.compile(r"follow|response|reply|replied|outcome|result|status|remark|note|feedback", re.I)
FREE_MAIL = {"gmail.com", "googlemail.com", "yahoo.com", "hotmail.com", "outlook.com", "live.com", "msn.com", "icloud.com",
             "me.com", "aol.com", "proton.me", "protonmail.com", "gmx.com", "mail.com", "yandex.com", "zoho.com"}

DEFAULT_TEMPLATES = [
    "Hi {first_name},\n\nJust following up on my previous email in case it got buried. "
    "Would it help if I shared a few ideas or examples for {company}?\n\nBest regards,",
    "Hi {first_name},\n\nI know things get busy, so I wanted to check in once more. If now isn't the right time, "
    "no problem at all. Just let me know and I'll close the loop.\n\nBest regards,",
    "Hi {first_name},\n\nI haven't heard back, so I'll assume the timing isn't right and won't follow up again. "
    "If anything changes, just reply to this email and I'll be glad to help.\n\nBest regards,",
]
DEFAULT_WAITS = "24,72,168"
DEFAULT_MONTHLY = 100                   # new leads in the sheet a month
DEFAULT_TARGET = 15                     # new-lead emails a day (follow-ups do not count)
DEFAULTS = {"enabled": 0, "mode": "approve", "wait_hours": 72, "max_followups": 3, "daily_cap": 30,
            "send_start_hour": 9, "send_end_hour": 19, "every_minutes": 30, "sheet_tab": "",
            "templates": json.dumps(DEFAULT_TEMPLATES)}


class FollowupError(ValueError):
    pass


# ---------------------------------------------------------------- storage

def create_followup_tables(cursor):
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS followup_settings (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            enabled INTEGER NOT NULL DEFAULT 0,
            mode TEXT NOT NULL DEFAULT 'approve',
            wait_hours INTEGER NOT NULL DEFAULT 72,
            max_followups INTEGER NOT NULL DEFAULT 3,
            daily_cap INTEGER NOT NULL DEFAULT 30,
            send_start_hour INTEGER NOT NULL DEFAULT 9,
            send_end_hour INTEGER NOT NULL DEFAULT 19,
            every_minutes INTEGER NOT NULL DEFAULT 30,
            sheet_tab TEXT NOT NULL DEFAULT '',
            templates TEXT NOT NULL DEFAULT '[]',
            last_run_at TEXT,
            last_summary TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""")
    cursor.execute("INSERT OR IGNORE INTO followup_settings (id, templates) VALUES (1, ?)", (DEFAULTS["templates"],))
    have = {row[1] for row in cursor.execute("PRAGMA table_info(followup_settings)")}
    if "waits" not in have:
        cursor.execute(f"ALTER TABLE followup_settings ADD COLUMN waits TEXT NOT NULL DEFAULT '{DEFAULT_WAITS}'")
    for column in ("daily_date", "daily_json", "wish_line", "wish_until", "paused_until"):
        if column not in have:
            cursor.execute(f"ALTER TABLE followup_settings ADD COLUMN {column} TEXT NOT NULL DEFAULT ''")
    if "monthly_target" not in have:
        cursor.execute(f"ALTER TABLE followup_settings ADD COLUMN monthly_target INTEGER NOT NULL DEFAULT {DEFAULT_MONTHLY}")
    if "daily_target" not in have:
        cursor.execute(f"ALTER TABLE followup_settings ADD COLUMN daily_target INTEGER NOT NULL DEFAULT {DEFAULT_TARGET}")
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS followup_mailboxes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            address TEXT NOT NULL UNIQUE,
            sender_name TEXT NOT NULL DEFAULT '',
            imap_host TEXT NOT NULL,
            imap_port INTEGER NOT NULL DEFAULT 993,
            smtp_host TEXT NOT NULL,
            smtp_port INTEGER NOT NULL DEFAULT 465,
            enabled INTEGER NOT NULL DEFAULT 1,
            status TEXT NOT NULL DEFAULT 'connected',
            last_error TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""")
    box_columns = {row[1] for row in cursor.execute("PRAGMA table_info(followup_mailboxes)")}
    for column in ("sent_seen", "signature_html", "sender_title", "sender_phone"):
        if column not in box_columns:
            cursor.execute(f"ALTER TABLE followup_mailboxes ADD COLUMN {column} TEXT NOT NULL DEFAULT ''")
    if "owner_id" not in box_columns:                       # NULL: the owner's (admin's) own mailbox
        cursor.execute("ALTER TABLE followup_mailboxes ADD COLUMN owner_id INTEGER")
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS followup_leads (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            email TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL DEFAULT '',
            company TEXT NOT NULL DEFAULT '',
            sheet_row INTEGER,
            mailbox_id INTEGER,
            from_name TEXT NOT NULL DEFAULT '',
            subject TEXT NOT NULL DEFAULT '',
            first_message_id TEXT NOT NULL DEFAULT '',
            last_message_id TEXT NOT NULL DEFAULT '',
            first_sent_at TEXT,
            last_sent_at TEXT,
            sent_count INTEGER NOT NULL DEFAULT 0,
            replied_at TEXT,
            state TEXT NOT NULL DEFAULT 'new',
            sheet_written TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""")
    have = {row[1] for row in cursor.execute("PRAGMA table_info(followup_leads)")}
    for column in ("other_emails", "owner_note", "stop_reason", "stage", "stage_note", "summary", "summary_key", "thread",
                   "next_meeting_note", "away_until"):        # away_until: the day they are back from holiday, from their automatic reply
        if column not in have:
            cursor.execute(f"ALTER TABLE followup_leads ADD COLUMN {column} TEXT NOT NULL DEFAULT ''")
    for column in ("stage_at", "thread_at", "next_meeting_at"):
        if column not in have:
            cursor.execute(f"ALTER TABLE followup_leads ADD COLUMN {column} TEXT")
    if "assigned_to" not in have:
        cursor.execute("ALTER TABLE followup_leads ADD COLUMN assigned_to INTEGER")
    if "owner_id" not in have:                              # NULL: the owner's (admin's) sheet lead
        cursor.execute("ALTER TABLE followup_leads ADD COLUMN owner_id INTEGER")
    if "source" not in have:                                # 'sheet' or 'harvey' (added in Harvey, no sheet)
        cursor.execute("ALTER TABLE followup_leads ADD COLUMN source TEXT NOT NULL DEFAULT 'sheet'")
    if "details" not in have:
        cursor.execute("ALTER TABLE followup_leads ADD COLUMN details TEXT NOT NULL DEFAULT ''")
    if "added_at" not in have:
        cursor.execute("ALTER TABLE followup_leads ADD COLUMN added_at TEXT")
    if "board_pos" not in have:
        cursor.execute("ALTER TABLE followup_leads ADD COLUMN board_pos REAL")
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS user_prefs (
            user_id INTEGER NOT NULL,
            key TEXT NOT NULL,
            value TEXT NOT NULL DEFAULT '',
            PRIMARY KEY (user_id, key)
        )""")
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS followup_activity (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            lead_id INTEGER NOT NULL,
            user_id INTEGER,
            author TEXT NOT NULL DEFAULT '',
            kind TEXT NOT NULL DEFAULT 'comment',
            text TEXT NOT NULL DEFAULT '',
            at TEXT NOT NULL
        )""")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_followup_activity_lead ON followup_activity(lead_id, at)")
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS followup_queue (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            lead_id INTEGER NOT NULL,
            step INTEGER NOT NULL,
            mailbox_id INTEGER NOT NULL,
            to_email TEXT NOT NULL,
            from_name TEXT NOT NULL DEFAULT '',
            subject TEXT NOT NULL,
            body TEXT NOT NULL,
            in_reply_to TEXT NOT NULL DEFAULT '',
            references_hdr TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'waiting_approval',
            error TEXT NOT NULL DEFAULT '',
            message_id TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            sent_at TEXT,
            UNIQUE (lead_id, step)
        )""")
    have = {row[1] for row in cursor.execute("PRAGMA table_info(followup_queue)")}
    for column in ("to_all", "cc_all"):
        if column not in have:
            cursor.execute(f"ALTER TABLE followup_queue ADD COLUMN {column} TEXT NOT NULL DEFAULT ''")
    # The owner's Outlook signature signs every follow-up now, so a typed-in name would sign it twice.
    row = cursor.execute("SELECT templates FROM followup_settings WHERE id = 1").fetchone()
    if row and "{sender_name}" in (row[0] or ""):
        cursor.execute("UPDATE followup_settings SET templates = ? WHERE id = 1", (_unsign(row[0]),))
    for item_id, body, name in cursor.execute(
            "SELECT id, body, from_name FROM followup_queue WHERE status IN ('waiting_approval', 'approved')").fetchall():
        if name and body.rstrip().endswith("\n" + name):
            cursor.execute("UPDATE followup_queue SET body = ? WHERE id = ?", (body.rstrip()[:-len(name)].rstrip(), item_id))


def _unsign(text):
    """Templates JSON without the '{sender_name}' sign-off line."""
    return re.sub(r"(\\n)*\{sender_name\}", "", text)


def _db(sql, args=(), fetch=None):
    connection = get_connection()
    try:
        cursor = connection.execute(sql, args)
        result = cursor.fetchone() if fetch == "one" else cursor.fetchall() if fetch == "all" else cursor.lastrowid
        connection.commit()
        return result
    finally:
        connection.close()


def _now():
    return datetime.now(timezone.utc)


def _iso(moment):
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S") if moment else None


def _parse(text):
    return datetime.strptime(text, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc) if text else None


# ---------------------------------------------------------------- whose work: the owner (admin) and the staff

ALL = "all"                       # every person's work (what an admin's lists show)
NO_EMAIL = "@no-email.harvey"     # stands in for a lead added before its email was found


def is_admin(user):
    return user is None or str(getattr(user.role, "value", user.role)) == "admin"


def mine(user):
    """Whose own work this person does: None is the owner's (admin's) workspace, else the staff member's id."""
    return None if is_admin(user) else user.id


def view_of(user):
    """What this person's lists show: an admin sees everyone's, staff only their own."""
    return ALL if is_admin(user) else user.id


def _own(owner, column="owner_id"):
    if owner == ALL:
        return "1 = 1", ()
    if owner is None:
        return f"{column} IS NULL", ()
    return f"{column} = ?", (owner,)


def _same_owner(a, b):
    return (a.get("owner_id") or None) == (b.get("owner_id") or None)


# ---------------------------------------------------------------- settings

def settings():
    row = dict(_db("SELECT * FROM followup_settings WHERE id = 1", fetch="one"))
    row.pop("id", None)
    row["enabled"] = bool(row["enabled"])
    try:
        row["templates"] = json.loads(row["templates"]) or list(DEFAULT_TEMPLATES)
    except ValueError:
        row["templates"] = list(DEFAULT_TEMPLATES)
    row["sheet_connected"] = bool(_sheet_secret())
    row["waits"] = _waits(row.get("waits"))
    row["max_followups"] = len(row["waits"])
    return row


def set_wish(line, until):
    """Put a seasonal line in every follow-up text, above the closing, through the day `until` (YYYY-MM-DD)."""
    line = " ".join(str(line or "").split())
    until = datetime.strptime(until, "%Y-%m-%d").strftime("%Y-%m-%d")
    if not line:
        raise FollowupError("Write the line to add.")

    def put(text):
        if line in text:
            return text
        head, closing = text.rsplit("\n\n", 1) if "\n\n" in text else (text, "")
        return "\n\n".join(x for x in (head, line, closing) if x)
    _db("UPDATE followup_settings SET templates = ?, wish_line = ?, wish_until = ? WHERE id = 1",
        (json.dumps([_check_template(put(t)) for t in settings()["templates"]]), line, until))


def end_wish():
    """After its last day, take the seasonal line out of the texts and of every follow-up not sent yet."""
    row = _db("SELECT wish_line, wish_until, templates FROM followup_settings WHERE id = 1", (), "one")
    line = row["wish_line"]
    if not line or datetime.now().strftime("%Y-%m-%d") <= row["wish_until"]:
        return
    without = lambda text: text.replace(f"\n\n{line}", "")
    templates = json.dumps([without(t) for t in json.loads(row["templates"] or "[]")])
    for item in _db("SELECT id, body FROM followup_queue WHERE status IN ('waiting_approval', 'approved')", (), "all"):
        if line in item["body"]:
            _db("UPDATE followup_queue SET body = ? WHERE id = ?", (without(item["body"]), item["id"]))
    _db("UPDATE followup_settings SET templates = ?, wish_line = '', wish_until = '' WHERE id = 1", (templates,))


def pause(until):
    """Hold every follow-up until the day `until` (YYYY-MM-DD). That morning they start again by themselves."""
    until = datetime.strptime(until, "%Y-%m-%d").strftime("%Y-%m-%d")
    _db("UPDATE followup_settings SET enabled = 0, paused_until = ? WHERE id = 1", (until,))


def paused():
    """The moment the pause ends, or None when nothing is paused."""
    until = _db("SELECT paused_until FROM followup_settings WHERE id = 1", (), "one")["paused_until"]
    moment = datetime.strptime(until, "%Y-%m-%d").astimezone() if until else None
    return moment if moment and moment > _now() else None


def end_pause():
    """On its day the pause is over: the agent is on again."""
    if not paused():
        _db("UPDATE followup_settings SET enabled = 1, paused_until = '' WHERE id = 1 AND paused_until != ''")


def _waits(text):
    try:
        hours = [int(x) for x in str(text or DEFAULT_WAITS).replace(" ", "").split(",") if x]
    except ValueError:
        hours = []
    return hours or [int(x) for x in DEFAULT_WAITS.split(",")]


def wait_for(current, step):
    """Hours to wait before follow-up number `step`, counted from the email before it."""
    waits = current["waits"]
    return waits[min(step, len(waits)) - 1]


def _check_template(text):
    text = str(text or "").strip()
    if not 10 <= len(text) <= 3000:
        raise FollowupError("Each follow-up text must be 10-3000 characters.")
    unknown = set(re.findall(r"{(\w*)}", text)) - PLACEHOLDERS
    if unknown:
        raise FollowupError("Unknown placeholder {" + sorted(unknown)[0] + "}. Use {first_name}, {name}, {company}, "
                            "{sender_name} or {subject}.")
    return text


def update(values):
    current = settings()
    changes = {}
    numbers = {"wait_hours": (12, 720), "max_followups": (1, 5), "daily_cap": (1, 200), "send_start_hour": (0, 23),
               "send_end_hour": (1, 24), "every_minutes": (10, 720),
               "daily_target": (1, 500), "monthly_target": (1, 5000)}
    for key, (low, high) in numbers.items():
        if values.get(key) is not None:
            number = int(values[key])
            if not low <= number <= high:
                raise FollowupError(f"{key.replace('_', ' ').capitalize()} must be between {low} and {high}.")
            changes[key] = number
    if values.get("waits") is not None:
        hours = [int(h) for h in values["waits"]]
        if not 1 <= len(hours) <= 5 or any(not 1 <= h <= 1440 for h in hours):
            raise FollowupError("Give 1-5 follow-ups, each waiting 1-1440 hours.")
        changes["waits"] = ",".join(str(h) for h in hours)
    if values.get("mode") is not None:
        if values["mode"] not in ("approve", "auto"):
            raise FollowupError("Mode is approve or auto.")
        changes["mode"] = values["mode"]
    if values.get("enabled") is not None:
        changes["enabled"] = 1 if values["enabled"] else 0
        changes["paused_until"] = ""                                  # the owner's own switch ends a pause
    if values.get("sheet_tab") is not None:
        changes["sheet_tab"] = str(values["sheet_tab"]).strip()[:100]
    if values.get("templates") is not None:
        templates = [_check_template(t) for t in values["templates"]]
        if not templates:
            raise FollowupError("Add at least one follow-up text.")
        changes["templates"] = json.dumps(templates)
    start = changes.get("send_start_hour", current["send_start_hour"])
    end = changes.get("send_end_hour", current["send_end_hour"])
    if start >= end:
        raise FollowupError("The sending window must start before it ends.")
    if changes:
        sets = ", ".join(f"{k} = ?" for k in changes)
        _db(f"UPDATE followup_settings SET {sets}, updated_at = CURRENT_TIMESTAMP WHERE id = 1", tuple(changes.values()))
    return settings()


# ---------------------------------------------------------------- mailboxes

COMPANY_SITE = "https://thenovatek.com/"


def _mailbox_config(row):
    return {"account_email": row["address"], "imap_host": row["imap_host"], "imap_port": row["imap_port"],
            "smtp_host": row["smtp_host"], "smtp_port": row["smtp_port"]}


def list_mailboxes(owner=ALL):
    where, args = _own(owner, "m.owner_id")
    rows = [dict(r) for r in _db(f"""SELECT m.*, u.display_name AS owner_name, u.email AS owner_email
                                     FROM followup_mailboxes m LEFT JOIN users u ON u.id = m.owner_id
                                     WHERE {where} ORDER BY m.owner_id IS NOT NULL, m.id""", args, "all")]
    for row in rows:
        row["has_signature"] = bool(row.get("signature_html"))
        row.pop("signature_html", None)
    return rows


def _mailbox_rows(owner=ALL):
    where, args = _own(owner)
    return [dict(r) for r in _db(f"SELECT * FROM followup_mailboxes WHERE enabled = 1 AND {where} ORDER BY id", args, "all")]


# Where the big mail services keep IMAP and SMTP. Anything else is looked up (Thunderbird's list of providers,
# then the domain's own autoconfig file), and cPanel's usual mail.<domain> is tried last.
KNOWN_MAIL = {
    "gmail.com": ("imap.gmail.com", 993, "smtp.gmail.com", 465), "googlemail.com": ("imap.gmail.com", 993, "smtp.gmail.com", 465),
    "yahoo.com": ("imap.mail.yahoo.com", 993, "smtp.mail.yahoo.com", 465),
    "zoho.com": ("imap.zoho.com", 993, "smtp.zoho.com", 465), "icloud.com": ("imap.mail.me.com", 993, "smtp.mail.me.com", 587),
    "outlook.com": ("outlook.office365.com", 993, "smtp-mail.outlook.com", 587),
    "hotmail.com": ("outlook.office365.com", 993, "smtp-mail.outlook.com", 587),
    "live.com": ("outlook.office365.com", 993, "smtp-mail.outlook.com", 587),
}
MAIL_HELP = {
    "imap.gmail.com": "Gmail needs an app password: Google Account → Security → 2-Step Verification → App passwords.",
    "outlook.office365.com": "Microsoft (Outlook.com / Microsoft 365) mailboxes no longer accept a plain password over IMAP; "
                             "Harvey can't connect those yet. A company (cPanel) mailbox works.",
    "imap.mail.yahoo.com": "Yahoo needs an app password from Account security.",
}


def _autoconfig(domain):
    """Ask the public mail-settings lists for this domain's IMAP and SMTP servers."""
    urls = [f"https://autoconfig.thunderbird.net/v1.1/{urllib.parse.quote(domain)}",
            f"https://autoconfig.{domain}/mail/config-v1.1.xml"]
    for url in urls:
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "HarveyMailSetup/1.0"}), timeout=6) as r:
                text = r.read(200_000).decode("utf-8", "replace")
        except Exception:
            continue
        servers = {}
        for kind in ("incomingServer", "outgoingServer"):
            for block in re.findall(rf'<{kind}\s+type="(imap|smtp)">(.*?)</{kind}>', text, re.S):
                host = re.search(r"<hostname>([^<]+)</hostname>", block[1])
                port = re.search(r"<port>(\d+)</port>", block[1])
                if host and port and block[0] not in servers:
                    servers[block[0]] = (host.group(1).replace("%EMAILDOMAIN%", domain).strip(), int(port.group(1)))
        if "imap" in servers and "smtp" in servers:
            return (servers["imap"][0], servers["imap"][1], servers["smtp"][0], servers["smtp"][1])
    return None


def mail_candidates(address):
    """The server settings worth trying for this address, best guess first. The public lists are asked only
    when the usual cPanel names don't work."""
    domain = address.split("@", 1)[1].lower()
    if domain in KNOWN_MAIL:
        yield KNOWN_MAIL[domain]
        return
    tried = [(f"mail.{domain}", 993, f"mail.{domain}", 465)]
    yield tried[0]
    looked = _autoconfig(domain)
    for option in ([looked] if looked else []) + [(domain, 993, domain, 465), (f"mail.{domain}", 993, f"mail.{domain}", 587)]:
        if option not in tried:
            tried.append(option)
            yield option


def add_mailbox(address, password, sender_name="", imap_host="", imap_port=993, smtp_host="", smtp_port=465,
                owner_id=None, signature_html=None, sender_title=None, sender_phone=None):
    """Connect a mailbox. Without server names Harvey finds them itself (the way Outlook's own setup does) and
    keeps the first that lets it sign in to both IMAP and SMTP."""
    address = str(address or "").strip().lower()
    if not EMAIL_RE.fullmatch(address):
        raise FollowupError("Enter the mailbox's full email address.")
    if not password:
        raise FollowupError("Enter the mailbox password.")
    taken = _db("SELECT owner_id FROM followup_mailboxes WHERE address = ?", (address,), "one")
    if taken and (taken["owner_id"] or None) != (owner_id or None):
        raise FollowupError("Someone else on the team has already connected this mailbox.")
    if imap_host or smtp_host:
        domain = address.split("@", 1)[1]
        candidates = [(imap_host or f"mail.{domain}", imap_port, smtp_host or imap_host or f"mail.{domain}", smtp_port)]
    else:
        candidates = mail_candidates(address)
    problem, config = "", None
    for i_host, i_port, s_host, s_port in candidates:
        try:
            trial = {"account_email": address,
                     "imap_host": integration_service._validate_host(i_host, "IMAP host"),
                     "smtp_host": integration_service._validate_host(s_host, "SMTP host"),
                     "imap_port": integration_service._validate_port(i_port, "IMAP port"),
                     "smtp_port": integration_service._validate_port(s_port, "SMTP port")}
            integration_service._test_cpanel_connection(trial, password)
            config = trial
            break
        except Exception as error:
            text = integration_service._safe_error(error) if not isinstance(error, ValueError) else str(error)
            hint = MAIL_HELP.get(i_host, "")
            if not problem or re.search(r"auth|login|password|credential", text, re.I):
                problem = f"{text} {hint}".strip()
    if not config:
        raise FollowupError(problem or "Harvey could not reach this mailbox. Check the address and password.")
    keyring.set_password(MAILBOX_SECRET, address, password)
    _db("""INSERT INTO followup_mailboxes (address, sender_name, imap_host, imap_port, smtp_host, smtp_port, owner_id)
           VALUES (?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(address) DO UPDATE SET sender_name = excluded.sender_name, imap_host = excluded.imap_host,
             imap_port = excluded.imap_port, smtp_host = excluded.smtp_host, smtp_port = excluded.smtp_port,
             enabled = 1, status = 'connected', last_error = ''""",
        (address, str(sender_name or "").strip()[:80], config["imap_host"], config["imap_port"], config["smtp_host"],
         config["smtp_port"], owner_id))
    if signature_html is not None:
        _db("UPDATE followup_mailboxes SET signature_html = ? WHERE address = ?", (_clean_signature(signature_html), address))
    if sender_title is not None:
        _db("UPDATE followup_mailboxes SET sender_title = ? WHERE address = ?", (" ".join(str(sender_title).split())[:80], address))
    if sender_phone is not None:
        _db("UPDATE followup_mailboxes SET sender_phone = ? WHERE address = ?", (" ".join(str(sender_phone).split())[:40], address))
    return list_mailboxes(owner_id if owner_id else ALL)


def _clean_signature(html):
    """A pasted signature: scripts and event handlers out, kept short."""
    html = str(html or "").strip()[:20000]
    html = re.sub(r"(?is)<(script|style|iframe|object)[^>]*>.*?</\1>", "", html)
    html = re.sub(r"(?i)\son\w+\s*=\s*(\"[^\"]*\"|'[^']*'|[^\s>]+)", "", html)
    if html and not re.search(r"<[a-z][^>]*>", html, re.I):
        html = "<br>".join(html_lib.escape(line) for line in html.splitlines())
    return html


def mailbox_owner(mailbox_id):
    row = _db("SELECT owner_id FROM followup_mailboxes WHERE id = ?", (mailbox_id,), "one")
    if not row:
        raise FollowupError("Mailbox not found.")
    return row["owner_id"]


def set_mailbox(mailbox_id, enabled=None, sender_name=None, signature_html=None, sender_title=None, sender_phone=None):
    if not _db("SELECT 1 FROM followup_mailboxes WHERE id = ?", (mailbox_id,), "one"):
        raise FollowupError("Mailbox not found.")
    if signature_html is not None:
        _db("UPDATE followup_mailboxes SET signature_html = ? WHERE id = ?", (_clean_signature(signature_html), mailbox_id))
    if enabled is not None:
        _db("UPDATE followup_mailboxes SET enabled = ? WHERE id = ?", (1 if enabled else 0, mailbox_id))
    if sender_title is not None:
        _db("UPDATE followup_mailboxes SET sender_title = ? WHERE id = ?", (" ".join(str(sender_title).split())[:80], mailbox_id))
    if sender_phone is not None:
        _db("UPDATE followup_mailboxes SET sender_phone = ? WHERE id = ?", (" ".join(str(sender_phone).split())[:40], mailbox_id))
    if sender_name is not None:
        _db("UPDATE followup_mailboxes SET sender_name = ? WHERE id = ?", (str(sender_name).strip()[:80], mailbox_id))
    return list_mailboxes()


def check_mailbox(mailbox_id):
    """Sign in to reading and sending with the saved password, and note how it went. Sends nothing."""
    row = _db("SELECT * FROM followup_mailboxes WHERE id = ?", (mailbox_id,), "one")
    if not row:
        raise FollowupError("Mailbox not found.")
    row, problem = dict(row), ""
    try:
        integration_service._test_cpanel_connection(_mailbox_config(row), _password(row))
    except FollowupError as error:
        problem = str(error)
    except Exception as error:
        problem = f"{integration_service._safe_error(error)} {MAIL_HELP.get(row['imap_host'], '')}".strip()
    _db("UPDATE followup_mailboxes SET status = ?, last_error = ? WHERE id = ?",
        ("error" if problem else "connected", problem, mailbox_id))
    if problem:
        raise FollowupError(f"{row['address']}: {problem}")


def _password(row):
    password = keyring.get_password(MAILBOX_SECRET, row["address"])
    if not password:
        raise FollowupError(f"The password for {row['address']} is missing. Add the mailbox again.")
    return password


def _open_imap(row):
    client = imaplib.IMAP4_SSL(row["imap_host"], row["imap_port"], ssl_context=ssl.create_default_context(), timeout=30)
    client.login(row["address"], _password(row))
    return client


def _folders(client):
    """(sent folders, inbox-like folders) on this server, by flag or by the usual names."""
    status, lines = client.list()
    sent, inbox = [], ["INBOX"]
    for line in lines or []:
        text = line.decode("utf-8", "replace") if isinstance(line, bytes) else str(line)
        match = re.match(r'\((?P<flags>[^)]*)\)\s+(?:"[^"]*"|NIL)\s+(?P<name>.+)$', text)
        if not match:
            continue
        name = match.group("name").strip().strip('"')
        flags, plain = match.group("flags").lower(), name.lower().rsplit(".", 1)[-1].rsplit("/", 1)[-1]
        if "\\noselect" in flags:
            continue
        if "\\sent" in flags or plain in ("sent", "sent items", "sent messages", "sent mail"):
            sent.append(name)
        elif "\\junk" in flags or plain in ("junk", "spam", "junk email", "junk e-mail"):
            inbox.append(name)
    return list(dict.fromkeys(sent)), list(dict.fromkeys(inbox))


def _quote(name):
    return '"' + name.replace("\\", "\\\\").replace('"', '\\"') + '"'


FIELDS = "(BODY.PEEK[HEADER.FIELDS (DATE MESSAGE-ID SUBJECT FROM TO CC REFERENCES AUTO-SUBMITTED X-AUTOREPLY)])"


def _search(client, folder, criteria):
    """Header dicts of the messages in folder matching an IMAP search (newest last)."""
    status, _ = client.select(_quote(folder), readonly=True)
    if status != "OK":
        return []
    status, data = client.search(None, *criteria)
    ids = (data[0] or b"").split() if status == "OK" else []
    found = []
    for chunk in range(0, len(ids[-60:]), 30):
        part = b",".join(ids[-60:][chunk:chunk + 30])
        status, rows = client.fetch(part.decode(), FIELDS)
        for row in rows or []:
            if isinstance(row, tuple):
                headers = email.message_from_bytes(row[1])
                try:
                    when = parsedate_to_datetime(headers.get("Date"))
                    when = when if when.tzinfo else when.replace(tzinfo=timezone.utc)
                except (TypeError, ValueError, IndexError):
                    continue
                found.append({"date": when.astimezone(timezone.utc), "message_id": (headers.get("Message-ID") or "").strip(),
                              "subject": str(email.header.make_header(email.header.decode_header(headers.get("Subject") or ""))),
                              "from": getaddresses([headers.get("From") or ""]),
                              "to": [a.lower() for _, a in getaddresses([headers.get("To") or "", headers.get("Cc") or ""])],
                              "to_only": [a.lower() for _, a in getaddresses([headers.get("To") or ""]) if a],
                              "cc": [a.lower() for _, a in getaddresses([headers.get("Cc") or ""]) if a],
                              "references": (headers.get("References") or "").split(),
                              "auto": bool(headers.get("Auto-Submitted", "no").lower() not in ("no", "")
                                           or headers.get("X-Autoreply"))})
    return sorted(found, key=lambda m: m["date"])


def _addresses(lead):
    try:
        others = json.loads(lead.get("other_emails") or "[]")
    except ValueError:
        others = []
    return list(dict.fromkeys([lead["email"], *others]))


def _thread(row, client, address, addresses=None):
    """What this mailbox shows for one lead: our messages to them, their replies, bounces.
    A lead may have several addresses; a reply from any of them, or from their own company domain, counts."""
    addresses = addresses or [address]
    sent_folders, inbox_folders = _folders(client)
    ours = []
    for folder in sent_folders:
        for one in addresses:
            ours += [m for m in _search(client, folder, ["TO", _quote(one)]) if one in m["to"]]
    if not ours:
        return None
    ours = sorted({m["message_id"] or str(m["date"]): m for m in ours}.values(), key=lambda m: m["date"])
    first = ours[0]["date"]
    since = (first - timedelta(days=1)).strftime("%d-%b-%Y")
    replies, bounced, seen_bounces = [], set(), set()
    senders = list(addresses) + sorted({a.split("@", 1)[1] for a in addresses} - FREE_MAIL)
    for folder in inbox_folders:
        for who in senders:
            for m in _search(client, folder, ["FROM", _quote(who), "SINCE", since]):
                if m["date"] > first and not m["auto"] and not AUTO_REPLY.match(m["subject"]):
                    replies.append({**m, "folder": folder})
        for one in addresses:
            for m in _search(client, folder, ["TEXT", _quote(one), "SINCE", since]):
                sender = " ".join(f"{n} {a}" for n, a in m["from"])
                key = m["message_id"] or f"{m['date']}{m['subject']}"
                if m["date"] > first and BOUNCE_FROM.search(sender) and key not in seen_bounces:
                    seen_bounces.add(key)
                    bounced |= _failed_recipients(client, folder, m, addresses)
    if replies:                                   # what the first reply says decides its board column
        earliest = min(replies, key=lambda m: m["date"])
        earliest["text"] = _reply_text(client, earliest["folder"], earliest["message_id"])
    bounced -= {str(row["address"]).lower()}                       # the report may name our own mailbox too
    emailed = {a for m in ours for a in m["to"] if a in {x.lower() for x in addresses}}
    return {"mailbox_id": row["id"], "ours": ours, "replies": replies, "bounced_addresses": sorted(bounced),
            "bounced": bool(emailed) and emailed <= bounced}


def _failed_recipients(client, folder, bounce, addresses):
    """Which of the lead's addresses a bounce says failed. A bounce quotes the whole original email, so an
    address counts only where the report itself names it (the subject, Final-Recipient, or the text before
    the quoted email). If the report names none of them, every address is taken as failed, as before."""
    wanted = {a.lower() for a in addresses}
    text = bounce["subject"]
    try:
        status, data = client.search(None, "HEADER", "Message-ID", _quote(bounce["message_id"])) if bounce["message_id"] else ("NO", [])
        ids = (data[0] or b"").split() if status == "OK" else []
        if ids:
            status, rows = client.fetch(ids[-1].decode(), "(BODY.PEEK[]<0.40000>)")
            raw = b"".join(r[1] for r in rows or [] if isinstance(r, tuple)).decode("utf-8", "replace")
            text += "\n" + "\n".join(re.findall(r"(?im)^(?:final|original)-recipient:.*$", raw))
            raw = raw.replace("\r\n", "\n")
            body = raw.split("\n\n", 1)[1] if "\n\n" in raw else ""             # past the bounce's own headers
            report = re.split(r"(?im)^content-type:\s*(?:message/rfc822|text/rfc822-headers)|^-+\s*original message", body)[0]
            text += "\n" + re.split(r"(?im)^(?:to|cc|from|subject|date|message-id):\s", report)[0]
    except Exception:
        pass
    found = {a.lower() for a in EMAIL_RE.findall(text) if not BOUNCE_FROM.search(a)}
    return found or wanted


# ---------------------------------------------------------------- Google Sheet (Apps Script web app)

def _sheet_secret():
    raw = keyring.get_password(SHEET_SECRET, "link")
    try:
        return json.loads(raw) if raw else None
    except ValueError:
        return None


def sheet_script():
    """The Apps Script the owner pastes into their sheet, with a new private key (kept until the link is saved)."""
    pending = keyring.get_password(SHEET_SECRET, "pending_key") or secrets.token_urlsafe(24)
    keyring.set_password(SHEET_SECRET, "pending_key", pending)
    return APPS_SCRIPT.replace("__HARVEY_KEY__", pending)


def connect_sheet(url):
    url = str(url or "").strip()
    if not re.fullmatch(r"https://script\.google\.com/macros/s/[\w-]+/exec", url):
        raise FollowupError("Paste the Web app URL from Deploy (it starts with https://script.google.com/macros/s/ and ends with /exec).")
    key = keyring.get_password(SHEET_SECRET, "pending_key") or (_sheet_secret() or {}).get("key")
    if not key:
        raise FollowupError("Make the script first, then paste its link.")
    keyring.set_password(SHEET_SECRET, "link", json.dumps({"url": url, "key": key}))
    try:
        result = read_sheet()
    except FollowupError:
        keyring.delete_password(SHEET_SECRET, "link")
        raise
    return result


SHEET_HTTP_HELP = {
    404: ("Google has no Web app at this link. In Apps Script use Deploy → New deployment (type: Web app) and "
          "paste the Web app URL it shows, ending in /exec. A link from an old or deleted deployment does not work."),
    401: ("The Web app is not open to Harvey. In Apps Script: Deploy → Manage deployments → Edit → "
          "Who has access: Anyone (not 'Anyone with Google account') → Deploy."),
    403: ("Google refused access. Check Deploy → Manage deployments: Execute as Me, Who has access Anyone. "
          "If Google asked you to authorise the script, open the link once in your browser and allow it."),
}


SHEET_HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) HarveyFollowups/1.0",
                 "Accept": "application/json,text/plain,*/*"}


def _sheet_call(payload=None):
    secret = _sheet_secret()
    if not secret:
        raise FollowupError("Connect your Google Sheet first.")
    tab = settings_tab()
    try:
        if payload is None:
            query = urllib.parse.urlencode({"key": secret["key"], "tab": tab})
            request = urllib.request.Request(f"{secret['url']}?{query}", headers=SHEET_HEADERS)
        else:
            data = json.dumps({"key": secret["key"], "tab": tab, **payload}).encode()
            request = urllib.request.Request(secret["url"], data=data,
                                             headers={**SHEET_HEADERS, "Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=90) as response:
            body = response.read().decode("utf-8", "replace")
            final_url = response.geturl()
    except urllib.error.HTTPError as error:
        raise FollowupError(SHEET_HTTP_HELP.get(error.code, f"Google answered with error {error.code}. Deploy the "
                                                             "script again as a Web app and paste the new link.")) from None
    except TimeoutError:
        raise FollowupError("The sheet's script took too long to answer. Try again in a minute.") from None
    except OSError as error:
        raise FollowupError(f"Harvey could not reach Google ({type(error).__name__}). Check the internet "
                            "connection and try again.") from None
    try:
        result = json.loads(body)
    except ValueError:
        if "accounts.google.com" in final_url or "ServiceLogin" in body or "signin" in final_url:
            raise FollowupError("Google asked for a sign-in, so the Web app is not open to Harvey. In Apps Script: "
                                "Deploy → Manage deployments → Edit → Who has access: Anyone → Deploy.") from None
        if "doGet" in body or "doPost" in body:
            raise FollowupError("The deployment does not have Harvey's script. Paste the script, press Save, then "
                                "Deploy → New deployment and paste the new link.") from None
        said = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", body)).strip()
        hint = re.search(r"((?:Exception|Error|TypeError|ReferenceError)[^.]{0,200})", said)
        raise FollowupError("The sheet's script did not answer as expected" +
                            (f": {hint.group(1)}" if hint else ". Deploy it again as a Web app.")) from None
    if result.get("error"):
        raise FollowupError(f"The sheet said: {result['error']}")
    return result


def settings_tab():
    row = _db("SELECT sheet_tab FROM followup_settings WHERE id = 1", fetch="one")
    return row["sheet_tab"] if row else ""


def _columns(headers):
    low = [str(h).strip().lower() for h in headers]

    def find(*words, avoid=()):
        for word in words:
            for index, header in enumerate(low):
                if word in header and not any(a in header for a in avoid) and headers[index] not in HARVEY_COLUMNS:
                    return index
        return None
    return {"email": find("email", "e-mail", "mail"),
            "name": find("client name", "contact name", "full name", "first name", "person", "name", "contact",
                         avoid=("company", "business", "brand", "contact no", "phone", "number", "website")),
            "company": find("company", "business", "brand", "organisation", "organization")}


def read_sheet():
    result = _sheet_call()
    headers = result.get("headers") or []
    columns = _columns(headers)
    if columns["email"] is None:
        raise FollowupError("Harvey could not find an Email column in the sheet's first row.")
    leads = []
    first_row = int(result.get("header_row") or 1) + 1           # the sheet row of rows[0]
    note_columns = [i for i, h in enumerate(headers) if NOTE_COLUMNS.search(str(h)) and h not in HARVEY_COLUMNS
                    and i not in columns.values()]
    for index, row in enumerate(result.get("rows") or []):
        found = [a.lower() for a in EMAIL_RE.findall(str(row[columns["email"]]) if columns["email"] < len(row) else "")]
        if not found:
            continue
        cell = lambda key: str(row[columns[key]]).strip() if columns[key] is not None and columns[key] < len(row) else ""
        notes = [str(row[i]).strip() for i in note_columns if i < len(row) and str(row[i]).strip()]
        leads.append({"row": index + first_row, "email": found[0], "name": cell("name"), "company": cell("company"),
                      "other_emails": list(dict.fromkeys(found[1:]))[:5], "owner_note": " · ".join(notes)[:200]})
    return {"sheet": result.get("sheet", ""), "headers": headers,
            "columns": {k: (headers[v] if v is not None else None) for k, v in columns.items()},
            "rows": len(result.get("rows") or []), "leads": leads}


# ---------------------------------------------------------------- the cycle

def _first_name(lead):
    from app.services.lead_hunter_service import looks_like_person
    name = (lead.get("name") or "").strip()
    return name.split()[0].capitalize() if name and looks_like_person(name) else ""


def compose(lead, step, current=None):
    current = current or settings()
    templates = current["templates"]
    text = templates[min(step, len(templates)) - 1]
    first = _first_name(lead)
    values = {"first_name": first, "name": lead.get("name") or "", "company": lead.get("company") or "your project",
              "sender_name": lead.get("from_name") or "", "subject": lead.get("subject") or ""}
    body = text.format_map(values)
    body = re.sub(r"^(Hi|Hello|Dear|Hey) ,", r"\1,", body)            # no name: "Hi,"
    body = re.sub(r"\n{3,}", "\n\n", body).strip()
    subject = lead.get("subject") or "Following up"
    if not re.match(r"(re|aw|sv):", subject, re.I):
        subject = f"Re: {subject}"
    return subject, body


def _suppressed(address):
    return _db("""SELECT 1 FROM outreach_suppressions WHERE status = 'active' AND identifier_type = 'email'
                  AND lower(identifier_value) = ?""", (address.lower(),), "one") is not None


# ---------------------------------------------------------------- new leads typed into Harvey go into the sheet

LINK_COLUMNS = re.compile(r"post|facebook|instagram|linkedin|website|url|link", re.I)
FREE_TEXT_COLUMNS = re.compile(r"e-?mail|contact|phone|number|name|company|date|note", re.I)


def sheet_form():
    """The sheet's own headings for a new lead (Harvey's columns left out), with the values already used in
    short-choice columns such as Status, so the owner can pick instead of typing."""
    result = _sheet_call()
    headers = [h for h in (result.get("headers") or [])]
    rows = result.get("rows") or []
    fields = []
    for index, header in enumerate(headers):
        label = str(header).strip()
        if not label or label in HARVEY_COLUMNS:
            continue
        kind = ("email" if re.search(r"e-?mail", label, re.I) else "date" if re.fullmatch(r"date", label, re.I)
                else "phone" if re.search(r"contact|phone|mobile|whats ?app|cell", label, re.I)
                else "url" if LINK_COLUMNS.search(label) else "text")
        own_list = (result.get("choices") or {}).get(str(index)) or {}
        choices = []
        if own_list.get("values"):
            fields.append({"header": header, "label": label, "kind": "list", "choices": own_list["values"],
                           "strict": bool(own_list.get("strict"))})
            continue
        if kind == "text" and not FREE_TEXT_COLUMNS.search(label):
            seen = [str(r[index]).strip() for r in rows if index < len(r) and str(r[index]).strip()]
            distinct = list(dict.fromkeys(seen))
            if 0 < len(distinct) <= 12:
                choices = distinct
        fields.append({"header": header, "label": label, "kind": kind, "choices": choices, "strict": False})
    if not any(f["kind"] == "email" for f in fields):
        raise FollowupError("Harvey could not find an Email column in the sheet.")
    return {"sheet": result.get("sheet", ""), "fields": fields,
            "today": datetime.now().strftime("%m/%d/%Y")}


HARVEY_JOB_TYPES = ["Website", "Shopify / E-commerce", "Branding", "Logo Design", "Graphic Design", "SEO",
                    "Social Media Marketing (SMM)", "Paid Ads (PPC)", "UI/UX Design", "App Development",
                    "Video Editing", "Content Writing", "Email Marketing", "Maintenance & Support"]


def extend_sheet_list(header, values):
    """Add choices to one column's own drop-down in the sheet (what is there already stays)."""
    return _sheet_call({"extend_list": {"header": header, "values": list(values)}})


def fill_row(row, values):
    """Write values into the empty cells of one existing sheet row (never over the owner's text)."""
    return _sheet_call({"fill": {"row": int(row), "values": dict(values)}})


def _clean_values(form, values, keep_empty=False):
    """The owner's typed values, only for the sheet's own columns: one line each, never a formula, and a
    drop-down column only takes its own list's values (any letter case, written in the sheet's spelling)."""
    by_header = {f["header"]: f for f in form["fields"]}
    clean = {}
    for header, value in (values or {}).items():
        if header not in by_header:
            continue
        text = re.sub(r"\s+", " ", str(value or "")).strip()[:500]
        if text[:1] in ("=", "+", "-", "@") and not EMAIL_RE.fullmatch(text):
            text = "'" + text                    # never a formula in the owner's sheet
        if text or keep_empty:
            clean[header] = text
    for f in form["fields"]:
        value = clean.get(f["header"])
        if value and f.get("strict"):
            match = next((c for c in f["choices"] if c.lower() == value.lower()), None)
            if match is None:
                raise FollowupError(f"{f['label']}: '{value}' is not in your sheet's list ({', '.join(f['choices'])}).")
            clean[f["header"]] = match
    return clean


def _emails_in(form, clean):
    email_header = next(f["header"] for f in form["fields"] if f["kind"] == "email")
    typed = clean.get(email_header, "")
    found = list(dict.fromkeys(a.lower() for a in EMAIL_RE.findall(typed)))
    if typed and not found:
        raise FollowupError(f"'{typed[:60]}' does not look like an email address.")
    return email_header, found


def _name_company(clean):
    name = next((v for h, v in clean.items() if re.search(r"client name|^name$|contact name", str(h).strip(), re.I)), "")
    company = next((v for h, v in clean.items() if re.search(r"company|business", str(h), re.I)), "")
    return name, company


def edit_lead(row, values, expect=None):
    """Change one lead row already in the sheet: details found later (a second email, a phone, the website)
    or a correction. Only the sheet's own columns change; Harvey's four columns stay Harvey's.

    `expect` is the row as the page showed it. If the sheet's row no longer holds that lead (rows were
    sorted, added or removed in the sheet meanwhile), nothing is written and the owner is asked to read again.
    """
    row = int(row)
    form = sheet_form()
    clean = _clean_values(form, values, keep_empty=True)
    if not clean:
        raise FollowupError("Nothing to change.")
    dates = {f["header"] for f in form["fields"] if f["kind"] == "date"}
    email_header, found = _emails_in(form, clean)
    if found:
        taken = {}
        for lead in read_sheet()["leads"]:
            for address in [lead["email"], *lead.get("other_emails", [])]:
                taken.setdefault(address, lead["row"])
        already = [a for a in found if taken.get(a, row) != row]
        if already:
            raise FollowupError(f"{already[0]} is already in the sheet (row {taken[already[0]]}).")
    shown = {f["header"] for f in form["fields"]}
    expect = {h: str(v or "") for h, v in (expect or {}).items() if h in shown}
    result = _sheet_call({"edit": {"row": row, "values": clean, "expect": expect}})
    if result.get("changed"):
        raise FollowupError("That row changed in the sheet since Harvey read it. Press 'Read sheet again' and edit it once more.")
    if int(result.get("row") or 0) != row:
        raise FollowupError("The sheet's script is older than this feature. Update it (Follow-ups → Google Sheet) and try again.")
    old = _db("SELECT * FROM followup_leads WHERE sheet_row = ? ORDER BY id", (row,), "all")
    if found:
        current = next((dict(l) for l in old if l["email"] in found), None)
        if current:                               # the address the follow-ups use stays first
            found = [current["email"], *[a for a in found if a != current["email"]]]
        name, company = _name_company(clean)
        _upsert_sheet_leads([{"email": found[0], "name": name, "company": company, "row": row,
                              "other_emails": found[1:5], "owner_note": (current or {}).get("owner_note") or ""}])
        _db("UPDATE followup_leads SET state = 'not_emailed' WHERE email = ? AND state = 'new'", (found[0],))
    for lead in old:                              # an address taken out of the row, never written to: forget it
        if lead["email"] not in found and lead["state"] in ("new", "not_emailed") and not lead["first_sent_at"]:
            _db("DELETE FROM followup_leads WHERE id = ?", (lead["id"],))
    GOAL_CACHE.clear()
    LEADS_CACHE.clear()
    name, company = _name_company(clean)
    label = company or name or (found[0] if found else "") or next((v for h, v in clean.items() if v and h not in dates), f"row {row}")
    return {"row": row, "email": found[0] if found else "", "label": label[:80]}


def add_lead(values):
    """Add one lead as a new row at the bottom of the sheet, under the sheet's own headings."""
    form = sheet_form()
    clean = _clean_values(form, values)
    # The email is often not found yet: any one detail is enough (the date Harvey fills in does not count).
    dates = {f["header"] for f in form["fields"] if f["kind"] == "date"}
    if not any(h not in dates for h in clean):
        raise FollowupError("Fill in at least one detail: a name, company, phone, link or email.")
    email_header = next(f["header"] for f in form["fields"] if f["kind"] == "email")
    typed = clean.get(email_header, "")
    found = [a.lower() for a in EMAIL_RE.findall(typed)]
    if typed and not found:
        raise FollowupError(f"'{typed[:60]}' does not look like an email address.")
    if found:
        taken = set()
        for lead in read_sheet()["leads"]:
            taken.update([lead["email"], *lead.get("other_emails", [])])
        already = [a for a in found if a in taken]
        if already:
            raise FollowupError(f"{already[0]} is already in the sheet.")
    for f in form["fields"]:
        if f["kind"] == "date" and f["header"] not in clean:
            clean[f["header"]] = form["today"]
    result = _sheet_call({"append": clean})
    row = int(result.get("row") or 0)
    if not row:
        raise FollowupError("The sheet did not add the row. Update the sheet's script (Follow-ups → Google Sheet).")
    name = next((v for h, v in clean.items() if re.search(r"client name|^name$|contact name", str(h).strip(), re.I)), "")
    company = next((v for h, v in clean.items() if re.search(r"company|business", str(h), re.I)), "")
    if found:                                    # follow-ups need an email; without one the lead just waits in the sheet
        _upsert_sheet_leads([{"email": found[0], "name": name, "company": company, "row": row,
                              "other_emails": found[1:5], "owner_note": ""}])
        _db("UPDATE followup_leads SET state = 'not_emailed' WHERE email = ? AND state = 'new'", (found[0],))
    GOAL_CACHE.clear()
    LEADS_CACHE.clear()
    label = found[0] if found else (name or company or next(v for h, v in clean.items() if h not in dates))
    return {"row": row, "email": found[0] if found else "", "label": label[:80]}


def _upsert_sheet_leads(sheet_leads):
    for lead in sheet_leads:
        _db("""INSERT INTO followup_leads (email, name, company, sheet_row, other_emails, owner_note)
               VALUES (?, ?, ?, ?, ?, ?)
               ON CONFLICT(email) DO UPDATE SET name = excluded.name, company = excluded.company,
                 sheet_row = excluded.sheet_row, other_emails = excluded.other_emails, owner_note = excluded.owner_note""",
            (lead["email"], lead["name"][:120], lead["company"][:160], lead["row"],
             json.dumps(lead.get("other_emails") or []), lead.get("owner_note") or ""))


def _sent_today(mailbox_id, tables=("followup_queue", "first_emails")):
    """Emails Harvey sent from this mailbox in the last 24 hours: follow-ups and first emails together, or only one of them."""
    since = _iso(_now() - timedelta(hours=24))
    return sum(_db(f"SELECT COUNT(*) AS n FROM {table} WHERE mailbox_id = ? AND status = 'sent' AND sent_at >= ?",
                   (mailbox_id, since), "one")["n"] for table in tables)


def _in_window(current):
    hour = datetime.now().hour                         # the owner's own clock
    return current["send_start_hour"] <= hour < current["send_end_hour"]


def run_cycle(send=True):
    """Sync the sheet and mailboxes, queue follow-ups that are due, and send approved ones. Returns a summary."""
    end_wish()
    current = settings()
    notes, counts = [], {"replied": 0, "due": 0, "sent": 0, "waiting": 0, "not_emailed": 0, "done": 0}
    if current["sheet_connected"]:
        try:
            _upsert_sheet_leads(read_sheet()["leads"])
        except FollowupError as error:
            notes.append(str(error))
    boxes = _mailbox_rows(ALL)
    if not boxes:
        raise FollowupError("Add at least one mailbox for follow-ups.")
    from app.services import away_service, inbox_service
    inbox_service.sync()                                              # holiday replies first: they hold a follow-up back
    away_service.refresh()
    leads = [dict(r) for r in _db("""SELECT * FROM followup_leads WHERE state NOT IN ('replied', 'done')
                                     AND NOT (state = 'stopped' AND stop_reason IN ('owner', 'bounce', 'reply'))
                                     AND email NOT LIKE ?""", (f"%{NO_EMAIL}",), "all")]
    threads = {lead["id"]: [] for lead in leads}
    for box in boxes:
        try:
            client = _open_imap(box)
        except Exception as error:
            message = integration_service._safe_error(error) if not isinstance(error, FollowupError) else str(error)
            _db("UPDATE followup_mailboxes SET status = 'error', last_error = ? WHERE id = ?", (message, box["id"]))
            notes.append(f"{box['address']}: {message}")
            continue
        try:
            for lead in [one for one in leads if _same_owner(one, box)]:   # each person's leads in their own mailboxes
                found = _thread(box, client, lead["email"], _addresses(lead))
                if found:
                    threads[lead["id"]].append(found)
            _db("UPDATE followup_mailboxes SET status = 'connected', last_error = '' WHERE id = ?", (box["id"],))
        finally:
            try:
                client.logout()
            except Exception:
                pass
    for lead in leads:
        _decide(lead, threads[lead["id"]], current, counts)
    if send:
        for item in _db("SELECT id FROM followup_queue WHERE status = 'approved' ORDER BY id", fetch="all"):
            try:
                if send_item(item["id"], current, quiet=True):
                    counts["sent"] += 1
            except FollowupError as error:
                notes.append(str(error))
    try:
        write_back()
    except FollowupError as error:
        notes.append(str(error))
    counts["waiting"] = _db("SELECT COUNT(*) AS n FROM followup_queue WHERE status = 'waiting_approval'", fetch="one")["n"]
    summary = (f"Checked {len(leads)} leads in {len(boxes)} mailbox(es): {counts['replied']} replied, "
               f"{counts['due']} follow-up(s) due, {counts['sent']} sent, {counts['waiting']} waiting for your approval, "
               f"{counts['not_emailed']} not emailed yet, {counts['done']} finished.")
    if notes:
        summary += " Problems: " + " ".join(dict.fromkeys(notes))
    _db("UPDATE followup_settings SET last_run_at = CURRENT_TIMESTAMP, last_summary = ? WHERE id = 1", (summary[:2000],))
    return {"summary": summary, **counts}


def _not_before(lead):
    """The day after they are back from holiday, when they are away; else None."""
    from app.services import away_service
    return away_service.free_from(lead)


def _held(lead):
    """When a follow-up to them may go at the earliest, because everything is paused or they are on holiday; else None."""
    return max((m for m in (paused(), _not_before(lead)) if m), default=None)


def _decide(lead, found, current, counts):
    lead_id = lead["id"]
    if any(_suppressed(a) for a in _addresses(lead)):
        _set_lead(lead_id, state="stopped", stop_reason="opt-out")
        _cancel(lead_id)
        return
    note = lead.get("owner_note") or ""
    if OWNER_STOP.search(note):
        _set_lead(lead_id, state="stopped", stop_reason=f"sheet: {note[:80]}")
        _cancel(lead_id, f"You marked it '{note[:60]}' in the sheet")
        return
    if lead["state"] == "stopped" and (lead.get("stop_reason") or "").startswith(("sheet:", "opt-out")):
        _set_lead(lead_id, state="new", stop_reason="")             # the owner cleared the note: carry on
    if not found:
        _set_lead(lead_id, state="not_emailed")
        counts["not_emailed"] += 1
        return
    thread = max(found, key=lambda t: t["ours"][-1]["date"])          # the mailbox that wrote to them last
    ours, first, last = thread["ours"], thread["ours"][0], thread["ours"][-1]
    sender = (first["from"][0][0] if first["from"] else "") or \
        (_db("SELECT sender_name FROM followup_mailboxes WHERE id = ?", (thread["mailbox_id"],), "one") or {"sender_name": ""})["sender_name"]
    harvey_sent = _db("SELECT COUNT(*) AS n FROM followup_queue WHERE lead_id = ? AND status = 'sent'", (lead_id,), "one")["n"]
    sent_count = max(len(ours), 1 + harvey_sent)
    values = {"mailbox_id": thread["mailbox_id"], "from_name": sender, "subject": re.sub(r"^\s*(re|fw|fwd):\s*", "", first["subject"], flags=re.I),
              "first_message_id": first["message_id"], "last_message_id": last["message_id"],
              "first_sent_at": _iso(first["date"]), "last_sent_at": _iso(last["date"]), "sent_count": sent_count}
    replies = [r for f in found for r in f["replies"]]
    if replies:
        earliest = min(replies, key=lambda r: r["date"])
        if not (lead.get("stage") or "") and OTHER_CHANNEL.search(earliest.get("text") or ""):
            values["stage"] = "elsewhere"          # "please reach us on Upwork": a reply, but not a conversation here
            values["stage_at"] = _iso(_now())
        _set_lead(lead_id, state="replied", replied_at=_iso(earliest["date"]), **values)
        _cancel(lead_id)
        counts["replied"] += 1
        return
    if any(f["bounced"] for f in found):                              # every address it went to bounced
        _set_lead(lead_id, state="stopped", stop_reason="bounce", **values)
        _cancel(lead_id)
        return
    dead = {a for f in found for a in f.get("bounced_addresses") or []}   # some did: leave those out of follow-ups
    step = sent_count                                                   # first email = 1, so the next follow-up is #sent_count
    if step > current["max_followups"]:
        _set_lead(lead_id, state="done", **values)
        counts["done"] += 1
        return
    due_at = last["date"] + timedelta(hours=wait_for(current, step))
    if _now() < max(due_at, _held(lead) or due_at):
        _set_lead(lead_id, state="waiting", **values)
        return
    _set_lead(lead_id, state="due", **values)
    counts["due"] += 1
    if _db("SELECT 1 FROM followup_queue WHERE lead_id = ? AND step = ?", (lead_id, step), "one"):
        return
    full = {**lead, **values}
    subject, body = compose(full, step, current)
    if not last["message_id"]:
        return                                   # nothing to reply to: a follow-up never goes out as a new email
    references = " ".join(dict.fromkeys([m for m in [first["message_id"], *last["references"], last["message_id"]] if m]))
    own = _db("SELECT address FROM followup_mailboxes WHERE id = ?", (thread["mailbox_id"],), "one")["address"].lower()
    to_all, cc_all = _reply_all(last, own, lead["email"])
    to_all, cc_all = [a for a in to_all if a not in dead], [a for a in cc_all if a not in dead]
    if not to_all:                                       # the To address bounced: a working Cc address moves up
        to_all, cc_all = cc_all[:1], cc_all[1:]
    if not to_all:
        return
    _db("""INSERT INTO followup_queue (lead_id, step, mailbox_id, to_email, from_name, subject, body, in_reply_to,
                                       references_hdr, status, to_all, cc_all) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (lead_id, step, thread["mailbox_id"], lead["email"] if lead["email"].lower() in to_all + cc_all else to_all[0], sender, subject, body, last["message_id"], references[-1900:],
         "approved" if current["mode"] == "auto" else "waiting_approval", ", ".join(to_all), ", ".join(cc_all)))


def _reply_all(message, own, lead_email):
    """Reply all to one of our own sent emails: everyone it went To stays in To, everyone in Cc stays in Cc."""
    to_all = [a for a in dict.fromkeys(message.get("to_only") or []) if a != own] or [lead_email.lower()]
    cc_all = [a for a in dict.fromkeys(message.get("cc") or []) if a != own and a not in to_all]
    return to_all, cc_all


def _set_lead(lead_id, **values):
    sets = ", ".join(f"{k} = ?" for k in values)
    _db(f"UPDATE followup_leads SET {sets}, updated_at = CURRENT_TIMESTAMP WHERE id = ?", (*values.values(), lead_id))


def _cancel(lead_id, why="They replied or asked to stop"):
    _db("""UPDATE followup_queue SET status = 'skipped', error = ?
           WHERE lead_id = ? AND status IN ('waiting_approval', 'approved')""", (why, lead_id))


# ---------------------------------------------------------------- the queue

def queue(status=None, limit=200, owner=ALL):
    where, args = _own(owner, "l.owner_id")
    sql = f"""SELECT q.*, l.name, l.company, l.state AS lead_state, l.owner_id, l.away_until, m.address AS mailbox
             FROM followup_queue q JOIN followup_leads l ON l.id = q.lead_id
             LEFT JOIN followup_mailboxes m ON m.id = q.mailbox_id WHERE {where}"""
    if status:
        sql += " AND q.status = ?"
        args = (*args, status)
    items = [dict(r) for r in _db(sql + " ORDER BY q.id DESC LIMIT ?", (*args, limit), "all")]
    if any(i["status"] == "approved" for i in items):
        at = next_send_time().strftime("%Y-%m-%dT%H:%M:%S")       # local time, when the next send happens
        for i in items:
            if i["status"] == "approved":
                i["goes_out_at"] = at
    for i in items:
        back = _not_before(i)
        i["away_until"] = i["away_until"] if back else ""
        held = _held(i)
        if held and i["status"] == "approved":
            i["goes_out_at"] = next_send_time(now=held.replace(tzinfo=None)).strftime("%Y-%m-%dT%H:%M:%S")
    return items


def leads(limit=500, owner=ALL):
    where, args = _own(owner, "l.owner_id")
    rows = [dict(r) for r in _db(f"""SELECT l.*, m.address AS mailbox FROM followup_leads l
                                    LEFT JOIN followup_mailboxes m ON m.id = l.mailbox_id WHERE {where}
                                    ORDER BY COALESCE(l.last_sent_at, l.updated_at) DESC LIMIT ?""", (*args, limit), "all")]
    current = settings()
    for row in rows:
        last = _parse(row["last_sent_at"])
        step = max(1, row["sent_count"] or 1)
        back = _not_before(row)
        row["away_until"] = row["away_until"] if back else ""
        row["next_at"] = _iso(max(last + timedelta(hours=wait_for(current, step)), _held(row) or last)) \
            if last and row["state"] in ("waiting", "due") else None
        if row["email"].endswith(NO_EMAIL):                 # a Harvey lead still without an address
            row.update(email="", state="no_email")
    return rows


def item_owner(item_id):
    row = _db("""SELECT l.owner_id FROM followup_queue q JOIN followup_leads l ON l.id = q.lead_id WHERE q.id = ?""",
              (item_id,), "one")
    if not row:
        raise FollowupError("That follow-up is gone.")
    return row["owner_id"]


def edit_item(item_id, subject=None, body=None):
    item = _item(item_id)
    if item["status"] not in ("waiting_approval", "approved"):
        raise FollowupError("Only a follow-up that has not been sent can be changed.")
    if body is not None:
        body = str(body).strip()
        if not 5 <= len(body) <= 8000:
            raise FollowupError("The follow-up text must be 5-8000 characters.")
        _db("UPDATE followup_queue SET body = ? WHERE id = ?", (body, item_id))
    if subject is not None:
        subject = " ".join(str(subject).split())[:200]
        if not subject:
            raise FollowupError("The subject cannot be empty.")
        _db("UPDATE followup_queue SET subject = ? WHERE id = ?", (subject, item_id))
    return _item(item_id)


def skip_item(item_id):
    item = _item(item_id)
    if item["status"] == "sent":
        raise FollowupError("This follow-up was already sent.")
    _db("UPDATE followup_queue SET status = 'skipped', error = 'Skipped by the owner' WHERE id = ?", (item_id,))
    return _item(item_id)


# The deal board: a lead that replies lands in the first column; the owner moves it on from there.
STAGES = [
    ("replied", "Replied"),
    ("elsewhere", "Upwork / other channel"),     # they replied, but want to be reached on Upwork or another platform
    ("talking", "In conversation"),
    ("call", "Call booked"),
    ("proposal", "Proposal sent"),
    ("negotiation", "Negotiation"),
    ("won", "Won"),
    ("lost", "Lost / not a fit"),
]
STAGE_KEYS = [key for key, _ in STAGES]
# A reply that asks to keep talking on Upwork (or another platform) instead of by email.
OTHER_CHANNEL = re.compile(r"\b(?:upwork|fiverr|freelancer\.com|peopleperhour|toptal|guru\.com|contra"
                           r"|(?:within|through|via|on) (?:the|our) (?:platform|portal|job (?:post|listing))"
                           r"|apply (?:on|through|via) (?:the|our) )", re.I)


def _message_text(client, folder, message_id, limit=6000):
    """The plain text of one email, without the older emails it quotes."""
    if not message_id:
        return ""
    try:
        if client.select(_quote(folder), readonly=True)[0] != "OK":
            return ""
        status, data = client.search(None, "HEADER", "Message-ID", _quote(message_id))
        ids = (data[0] or b"").split() if status == "OK" else []
        if not ids:
            return ""
        status, rows = client.fetch(ids[-1].decode(), "(BODY.PEEK[]<0.80000>)")
        return _plain_text(b"".join(r[1] for r in rows or [] if isinstance(r, tuple)), limit)
    except Exception:
        return ""


def _plain_text(raw, limit=6000):
    """What one raw email says: its text, without the older emails it quotes."""
    try:
        message = email.message_from_bytes(raw, policy=email.policy.default)
        part = message.get_body(("plain", "html"))
        text = part.get_content() if part else ""
        if part and part.get_content_type() == "text/html":
            text = re.sub(r"(?is)<(style|script)[^>]*>.*?</\1>", " ", text)
            text = re.sub(r"(?i)<br\s*/?>|</p>|</div>", "\n", text)
            text = re.sub(r"<[^>]+>", " ", text)
        text = html_lib.unescape(text).replace("\r\n", "\n")
        text = re.split(r"(?im)^\s*(?:on .{5,120} wrote:|from:\s|-{2,}\s*original message|_{8,})", text)[0]
        text = "\n".join(line for line in text.split("\n") if not line.lstrip().startswith(">"))
        text = re.sub(r"[ \t\u00a0]+", " ", text)
        return re.sub(r"\n\s*\n+", "\n\n", text).strip()[:limit]
    except Exception:
        return ""


def _reply_text(client, folder, message_id, limit=6000):
    """The text of one reply, for sorting it on the board."""
    return _message_text(client, folder, message_id, limit)


def lead_stage(lead):
    """The board column of a lead: the one the owner chose, else Replied once they wrote back, else none."""
    stage = (lead.get("stage") or "").strip()
    if stage in STAGE_KEYS:
        return stage
    if stage == "off":                            # the owner took it off the board
        return ""
    return "replied" if lead.get("state") == "replied" else ""


def set_stage(lead_id, stage, note=None, by=None):
    """Move a lead on the board. Putting a lead that never replied by email on the board (they answered on
    the phone or WhatsApp) counts as a reply: its follow-ups stop. An empty stage takes it off the board."""
    lead = _db("SELECT * FROM followup_leads WHERE id = ?", (lead_id,), "one")
    if not lead:
        raise FollowupError("Lead not found.")
    lead = dict(lead)
    stage = (stage or "").strip()
    if stage and stage not in STAGE_KEYS:
        raise FollowupError("Unknown board column.")
    values = {"stage": stage, "stage_at": _iso(_now())}
    if note is not None:
        values["stage_note"] = str(note).strip()[:500]
    if not stage:
        if lead.get("stop_reason") == "board":    # put on the board by hand: undo that, follow-ups carry on
            values.update(stage="", stage_note="", state="new", replied_at=None, stop_reason="")
            _db("""UPDATE followup_queue SET status = 'waiting_approval', error = ''
                   WHERE lead_id = ? AND status = 'skipped' AND error = 'Moved to the deal board'""", (lead_id,))
        else:
            values["stage"] = "off"               # a real reply: it stays replied, just not on the board
    elif lead["state"] != "replied":
        values.update(state="replied", replied_at=lead.get("replied_at") or _iso(_now()), stop_reason="board")
        _cancel(lead_id, "Moved to the deal board")
    _set_lead(lead_id, **values)
    if stage != (lead.get("stage") or "") and values.get("stage") != "off":
        label = dict(STAGES).get(stage, "")
        _db("INSERT INTO followup_activity (lead_id, user_id, author, kind, text, at) VALUES (?, ?, ?, 'stage', ?, ?)",
            (lead_id, getattr(by, "id", None), _author(by), f"Moved to {label}" if label else "Taken off the board", _iso(_now())))
    if values.get("state") == "new":
        try:
            _recheck(lead_id)                     # back to where its emails say it is (waiting, due…)
        except Exception:
            pass                                  # the next round puts it right
    LEADS_CACHE.clear()
    try:
        write_back()                              # the sheet's Harvey status shows the board column too
    except FollowupError:
        pass
    return {**lead, **values, "stage": lead_stage({**lead, **values})}


def _recheck(lead_id):
    """Look one lead up again in every mailbox and set its state from what the threads show."""
    lead = dict(_db("SELECT * FROM followup_leads WHERE id = ?", (lead_id,), "one"))
    boxes = [m for m in _mailbox_rows(ALL) if _same_owner(m, lead)]
    clients = {}
    try:
        for box in boxes:
            try:
                clients[box["id"]] = _open_imap(box)
            except Exception:
                continue
        found = [t for t in (_thread(box, clients[box["id"]], lead["email"], _addresses(lead))
                             for box in boxes if box["id"] in clients) if t]
        _decide(lead, found, settings(), {"replied": 0, "due": 0, "sent": 0, "waiting": 0, "not_emailed": 0, "done": 0})
    finally:
        for client in clients.values():
            try:
                client.logout()
            except Exception:
                pass


def conversation(lead_id):
    """Every email between us and one lead, oldest first: what we sent from any mailbox and what they wrote.
    Reads the mailboxes (slow: half a minute); lead_brief() keeps a saved copy."""
    lead = _db("SELECT * FROM followup_leads WHERE id = ?", (lead_id,), "one")
    if not lead:
        raise FollowupError("Lead not found.")
    lead = dict(lead)
    addresses = _addresses(lead)
    wanted = {a.lower() for a in addresses}
    senders = list(addresses) + sorted({a.split("@", 1)[1] for a in addresses} - FREE_MAIL)
    found = {}
    for box in [m for m in _mailbox_rows(ALL) if _same_owner(m, lead)]:
        try:
            client = _open_imap(box)
        except Exception:
            continue
        try:
            sent_folders, inbox_folders = _folders(client)
            ours = []
            for folder in sent_folders:
                for one in addresses:
                    ours += [(folder, m) for m in _search(client, folder, ["TO", _quote(one)]) if one.lower() in m["to"]]
            if not ours:
                continue
            since = (min(m["date"] for _, m in ours) - timedelta(days=1)).strftime("%d-%b-%Y")
            theirs = []
            for folder in inbox_folders:
                for who in senders:
                    theirs += [(folder, m) for m in _search(client, folder, ["FROM", _quote(who), "SINCE", since])
                               if not m["auto"] and not AUTO_REPLY.match(m["subject"])]
            for side, items in (("us", ours), ("them", theirs)):
                for folder, m in items:
                    key = m["message_id"] or f"{m['date']}{m['subject']}"
                    if key in found:
                        continue
                    sender = m["from"][0] if m["from"] else ("", "")
                    found[key] = {"key": key, "side": side, "at": _iso(m["date"]), "subject": m["subject"],
                                  "from": sender[0] or sender[1], "from_address": sender[1],
                                  "to": [a for a in m["to"] if side == "them" or a in wanted] or m["to"],
                                  "mailbox": box["address"], "_folder": folder, "_box": box["id"]}
            for item in sorted((v for v in found.values() if v["_box"] == box["id"]), key=lambda v: v["at"])[-30:]:
                item["text"] = _message_text(client, item["_folder"], item["key"] if "@" in item["key"] else "", 4000)
        finally:
            try:
                client.logout()
            except Exception:
                pass
    messages = sorted(found.values(), key=lambda v: v["at"])[-30:]
    for item in messages:
        item.pop("_folder", None)
        item.pop("_box", None)
        item.setdefault("text", "")
    return messages


SUMMARY_PROMPT = """You read the email thread between Ray (from The Nova Tek, a design and web agency) and one client,
plus the sales team's own notes, plans and meetings about this lead (calls, WhatsApp chats and plans that are not in email).
Write a short brief so whoever works this lead instantly knows where the deal stands. Use ONLY facts stated in the emails
and the notes. Never invent names, prices, dates or promises. If something is not there, leave it out.
Reply with JSON only:
{"headline": "one sentence: where the deal stands right now",
 "story": ["3 to 6 short points, oldest first: what happened in the conversation"],
 "they_want": ["what the client asked for or needs: scope, budget, timeline, style, as stated"],
 "we_promised": ["what Ray offered, sent or promised"],
 "open_questions": ["questions or requests still waiting for an answer, and who owes it"],
 "next_step": "the single most useful thing Ray should do next",
 "mood": "warm | neutral | cooling | cold"}"""


def _summary_key(messages, notes=()):
    parts = [m["key"] for m in messages] + [f"n{n['id']}" for n in notes]
    return hashlib.sha1("|".join(parts).encode()).hexdigest()[:16] if messages else ""


def _notes_for_ai(lead_id):
    return [n for n in activity(lead_id) if n["kind"] in ("comment", "plan", "meeting")][:25]


def _cached_summary(lead, messages, notes=()):
    try:
        saved = json.loads(lead.get("summary") or "null")
    except ValueError:
        saved = None
    if not saved:
        return None
    return {**saved, "stale": lead.get("summary_key") != _summary_key(messages, notes)}


def _summary_model():
    """The local model for summaries: the bigger qwen when installed, else the one Harvey's voice uses."""
    from app.services import agent_llm
    from app.services.voice_service import _ollama_models
    reachable, models = _ollama_models()
    if not reachable or focus.is_off("ollama"):
        return None
    for name in ("qwen3.5:4b", agent_llm._local_model()):
        if name in models:
            return name
    return None


def _ask_local(model, system, text):
    from app.services import agent_llm
    agent_llm._wait_for_owner()                   # the owner's voice chat goes first
    body = json.dumps({"model": model, "stream": False, "format": "json", "think": False, "keep_alive": "30m",
                       "options": {"temperature": 0.1, "num_ctx": 12288, "num_predict": 900},
                       "messages": [{"role": "system", "content": system}, {"role": "user", "content": text}]}).encode()
    request = urllib.request.Request(f"{agent_llm.OLLAMA_URL}/api/chat", data=body, method="POST",
                                     headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=420) as response:
        payload = json.loads(response.read(2_000_000))
    return agent_llm._parse(payload.get("message", {}).get("content"))


def _thread_for_ai(messages, budget=16000, notes=(), lead=None):
    parts = []
    for m in messages:
        who = "Ray (us)" if m["side"] == "us" else f"Client ({m['from'] or m['from_address']})"
        parts.append(f"--- {m['at'][:16]} UTC · {who}\nSubject: {m['subject']}\n{(m.get('text') or '(no text)')[:1800]}")
    text = "\n\n".join(parts)[-budget:]
    extra = []
    if lead and lead.get("next_meeting_at"):
        extra.append(f"Next meeting booked: {lead['next_meeting_at'][:16]} UTC {lead.get('next_meeting_note') or ''}".strip())
    for n in reversed(list(notes)):
        extra.append(f"- {n['at'][:16]} UTC · {n['author']} ({ACTIVITY_KINDS.get(n['kind'], n['kind'])}): {n['text'][:600]}")
    if extra:
        text += "\n\n=== The team's notes (not emails) ===\n" + "\n".join(extra)[:5000]
    return text


def _clean_summary(value):
    def items(key):
        raw = value.get(key) or []
        raw = raw if isinstance(raw, list) else [raw]
        return [str(x).strip()[:300] for x in raw if str(x).strip()][:6]
    mood = str(value.get("mood") or "").strip().lower()
    return {"headline": str(value.get("headline") or "").strip()[:300], "story": items("story"),
            "they_want": items("they_want"), "we_promised": items("we_promised"),
            "open_questions": items("open_questions"), "next_step": str(value.get("next_step") or "").strip()[:300],
            "mood": mood if mood in ("warm", "neutral", "cooling", "cold") else "neutral"}


SUMMARY_JOBS = {}                                 # lead id -> {"step": "emails" | "ai", "error": ""}
SUMMARY_LOCK = threading.Lock()                   # one local-AI summary at a time
THREAD_FRESH = timedelta(minutes=3)


def _ai_brief(text):
    """Ask the cloud AI (Gemini, so it works when Harvey runs on a server); the local Ollama model only
    stands in on this PC while Gemini is switched off."""
    from app.services import agent_llm
    try:
        return agent_llm._gemini(SUMMARY_PROMPT, [{"role": "user", "content": text}]), agent_llm.GEMINI_MODEL
    except agent_llm.BrainError as error:
        cloud_problem = str(error)
    model = _summary_model()
    if not model:
        raise FollowupError(f"Harvey can't write the summary: {cloud_problem} The emails and notes are below.")
    with SUMMARY_LOCK:
        try:
            return _ask_local(model, SUMMARY_PROMPT, text), model
        except Exception:
            raise FollowupError(f"{cloud_problem} The local stand-in AI could not read the thread either. Try again in a minute.") from None


def _write_summary(lead_id, messages):
    lead = dict(_db("SELECT * FROM followup_leads WHERE id = ?", (lead_id,), "one"))
    notes = _notes_for_ai(lead_id)
    raw, model = _ai_brief(_thread_for_ai(messages, notes=notes, lead=lead))
    result = _clean_summary(raw)
    if not result["headline"]:
        raise FollowupError("The AI gave an empty summary. Try again.")
    result.update(written_at=_iso(_now()), model=model, emails=len(messages), notes=len(notes))
    _set_lead(lead_id, summary=json.dumps(result), summary_key=_summary_key(messages, notes))
    return result


def _brief_job(lead_id, force=False):
    SUMMARY_JOBS[lead_id] = {"step": "emails", "error": ""}
    try:
        messages = conversation(lead_id)
        _set_lead(lead_id, thread=json.dumps(messages), thread_at=_iso(_now()))
        lead = dict(_db("SELECT * FROM followup_leads WHERE id = ?", (lead_id,), "one"))
        if not messages:
            raise FollowupError("No emails with this lead were found in the mailboxes.")
        if force or not lead.get("summary") or lead.get("summary_key") != _summary_key(messages, _notes_for_ai(lead_id)):
            SUMMARY_JOBS[lead_id] = {"step": "ai", "error": ""}
            _write_summary(lead_id, messages)
        SUMMARY_JOBS.pop(lead_id, None)
    except Exception as error:
        SUMMARY_JOBS[lead_id] = {"step": "", "error": str(error) if isinstance(error, FollowupError)
                                 else "Harvey could not read the mailboxes just now."}


def _start_brief(lead_id, force=False):
    job = SUMMARY_JOBS.get(lead_id)
    if job and job.get("step"):
        return
    threading.Thread(target=_brief_job, args=(lead_id, force), daemon=True, name=f"brief-{lead_id}").start()


def lead_brief(lead_id, refresh=False):
    """The saved conversation and its summary, right away. Reads the mailboxes again in the background when the
    saved copy is a few minutes old, and has the local AI rewrite the summary when a new email came in."""
    lead = _db("SELECT * FROM followup_leads WHERE id = ?", (lead_id,), "one")
    if not lead:
        raise FollowupError("Lead not found.")
    lead = dict(lead)
    try:
        messages = json.loads(lead.get("thread") or "[]")
    except ValueError:
        messages = []
    read_at = _parse(lead.get("thread_at"))
    if refresh or not read_at or _now() - read_at > THREAD_FRESH:
        _start_brief(lead_id, force=refresh)
    notes = _notes_for_ai(lead_id)
    if not (refresh or not read_at or _now() - read_at > THREAD_FRESH) and messages \
            and lead.get("summary_key") != _summary_key(messages, notes) and not SUMMARY_JOBS.get(lead_id):
        _start_brief(lead_id)
    return {"lead_id": lead_id, "company": lead.get("company") or "", "client": lead.get("client") or "",
            "email": lead["email"], "messages": messages, "read_at": lead.get("thread_at"),
            "summary": _cached_summary(lead, messages, notes), "job": SUMMARY_JOBS.get(lead_id),
            "activity": activity(lead_id), "assigned_to": lead.get("assigned_to"),
            "next_meeting_at": lead.get("next_meeting_at") or "", "next_meeting_note": lead.get("next_meeting_note") or "",
            "stage": lead_stage(lead), "team": team()}


WARMING = threading.Lock()


def warm_board_briefs(limit=1):
    """Keep summaries ready for the deals that are moving, so a click shows them at once."""
    if not WARMING.acquire(blocking=False):
        return
    try:
        _warm(limit)
    finally:
        WARMING.release()


def _warm(limit):
    rows = _db("""SELECT id, thread_at FROM followup_leads WHERE stage IN ('replied', 'talking', 'call', 'proposal', 'negotiation')
                  OR (state = 'replied' AND stage = '') ORDER BY COALESCE(thread_at, '') LIMIT 20""", (), "all")
    started = 0
    for row in rows:
        read_at = _parse(row["thread_at"])
        if (not read_at or _now() - read_at > timedelta(minutes=20)) and not SUMMARY_JOBS.get(row["id"]):
            _brief_job(row["id"])
            started += 1
            if started >= limit:
                break


# ---------------------------------------------------------------- team: who works a lead, notes, meetings

ACTIVITY_KINDS = {"comment": "Comment", "plan": "Plan", "meeting": "Meeting", "stage": "Moved", "assign": "Assigned"}


def team():
    """The people leads can be given to: active sales and operator accounts, and the admins."""
    rows = _db("""SELECT id, email, role, display_name FROM users WHERE account_status = 'active'
                  ORDER BY role = 'admin' DESC, display_name, email""", (), "all")
    return [{"id": r["id"], "name": r["display_name"] or r["email"].split("@")[0], "email": r["email"], "role": r["role"]}
            for r in rows]


def _author(user):
    return (getattr(user, "name", "") or getattr(user, "email", "").split("@")[0] or "Harvey") if user else "Harvey"


def can_work(user, lead_id):
    """An admin works every lead; anyone else only the leads given to them."""
    if user is None or str(getattr(user.role, "value", user.role)) == "admin":
        return True
    row = _db("SELECT assigned_to, owner_id FROM followup_leads WHERE id = ?", (lead_id,), "one")
    return bool(row) and user.id in (row["assigned_to"], row["owner_id"])


def log_activity(lead_id, user, kind, text):
    kind = kind if kind in ACTIVITY_KINDS else "comment"
    text = str(text or "").strip()[:2000]
    if not text:
        raise FollowupError("Write something first.")
    _db("INSERT INTO followup_activity (lead_id, user_id, author, kind, text, at) VALUES (?, ?, ?, ?, ?, ?)",
        (lead_id, getattr(user, "id", None), _author(user), kind, text, _iso(_now())))
    LEADS_CACHE.clear()


def activity(lead_id):
    return [dict(r) for r in _db("SELECT id, user_id, author, kind, text, at FROM followup_activity WHERE lead_id = ? ORDER BY at DESC, id DESC",
                                 (lead_id,), "all")]


def delete_activity(activity_id, user):
    row = _db("SELECT * FROM followup_activity WHERE id = ?", (activity_id,), "one")
    if not row:
        raise FollowupError("That note is already gone.")
    if str(getattr(user.role, "value", user.role)) != "admin" and row["user_id"] != user.id:
        raise FollowupError("You can delete only your own notes.")
    _db("DELETE FROM followup_activity WHERE id = ?", (activity_id,))
    LEADS_CACHE.clear()


def assign_lead(lead_id, user_id, by=None):
    """Give a lead to a team member (None takes it back). It also goes on the board if it isn't there."""
    lead = _db("SELECT * FROM followup_leads WHERE id = ?", (lead_id,), "one")
    if not lead:
        raise FollowupError("Lead not found.")
    person = None
    if user_id:
        person = next((p for p in team() if p["id"] == int(user_id)), None)
        if not person:
            raise FollowupError("That team member was not found or is switched off.")
    _set_lead(lead_id, assigned_to=person["id"] if person else None)
    _db("INSERT INTO followup_activity (lead_id, user_id, author, kind, text, at) VALUES (?, ?, ?, 'assign', ?, ?)",
        (lead_id, getattr(by, "id", None), _author(by), f"Given to {person['name']}" if person else "Taken back (nobody works it now)", _iso(_now())))
    LEADS_CACHE.clear()
    if person and not lead_stage(dict(lead)):
        return set_stage(lead_id, "talking" if lead["state"] == "replied" else "replied")
    return dict(_db("SELECT * FROM followup_leads WHERE id = ?", (lead_id,), "one"))


def set_meeting(lead_id, at, note="", by=None):
    """The next meeting or call with this lead (UTC "YYYY-MM-DD HH:MM:SS"); an empty time clears it."""
    if at:
        try:
            when = _parse(at)
        except ValueError:
            raise FollowupError("Pick a date and time for the meeting.") from None
        _set_lead(lead_id, next_meeting_at=_iso(when), next_meeting_note=str(note or "").strip()[:300])
        text = f"Next meeting {when.strftime('%Y-%m-%d %H:%M')} UTC" + (f": {note.strip()}" if (note or "").strip() else "")
    else:
        _set_lead(lead_id, next_meeting_at=None, next_meeting_note="")
        text = "Meeting cleared"
    _db("INSERT INTO followup_activity (lead_id, user_id, author, kind, text, at) VALUES (?, ?, ?, 'meeting', ?, ?)",
        (lead_id, getattr(by, "id", None), _author(by), text, _iso(_now())))
    LEADS_CACHE.clear()
    return dict(_db("SELECT * FROM followup_leads WHERE id = ?", (lead_id,), "one"))


def board_for(user):
    """The board as one person sees it: an admin sees every lead, anyone else only the leads given to them."""
    data = all_leads()
    if str(getattr(user.role, "value", user.role)) == "admin":
        return data
    mine = [lead for lead in data["leads"] if lead["lead_id"] and user.id in (lead["assigned_to"], lead.get("owner_id"))]
    columns = [c for c in data["columns"] if any(c in lead["values"] for lead in mine)] or \
        list(_native_columns(data["columns"]).values())
    return {**data, "leads": mine, "columns": columns, "sheet": ""}


# ---------------------------------------------------------------- leads added in Harvey (no Google Sheet)

NATIVE_FIELDS = [
    # key, label, kind, the sheet columns it lines up with
    ("company", "Company", "text", r"company|business"),
    ("client", "Client Name", "text", r"client name|^name$|contact name"),
    ("email", "Email", "email", r"e-?mail"),
    ("phone", "Contact", "phone", r"^(?!.*name).*(contact|phone|mobile|whats ?app|cell)"),
    ("job_type", "Job Type", "list", r"^job( ?type)?$"),
    ("website", "Website", "url", r"web ?site"),
    ("job_post", "Job Post", "url", r"job ?post|post link"),
    ("notes", "Notes", "text", r"note|remark"),
]


def _native_columns(columns):
    """Which column each Harvey-lead field shows under: the sheet's own heading when there is one."""
    mapping = {}
    for key, label, _kind, pattern in NATIVE_FIELDS:
        mapping[key] = next((c for c in columns if re.search(pattern, str(c).strip(), re.I)), label)
    return mapping


def native_form():
    """The new-lead form for leads kept in Harvey: the same shape as the sheet's form."""
    fields = [{"header": label, "label": label, "kind": kind,
               "choices": HARVEY_JOB_TYPES if key == "job_type" else [], "strict": False}
              for key, label, kind, _ in NATIVE_FIELDS]
    return {"sheet": "", "native": True, "fields": fields, "today": datetime.now().strftime("%m/%d/%Y")}


def _native_clean(values):
    by_label = {label: key for key, label, *_ in NATIVE_FIELDS}
    clean = {}
    for label, value in (values or {}).items():
        key = by_label.get(label)
        if key:
            clean[key] = re.sub(r"\s+", " ", str(value or "")).strip()[:500]
    typed = clean.get("email", "")
    found = list(dict.fromkeys(a.lower() for a in EMAIL_RE.findall(typed)))
    if typed and not found:
        raise FollowupError(f"'{typed[:60]}' does not look like an email address.")
    return clean, found


def _email_taken(addresses, but=None):
    for address in addresses:
        row = _db("""SELECT l.id, l.owner_id, u.display_name, u.email AS user_email FROM followup_leads l
                     LEFT JOIN users u ON u.id = l.owner_id WHERE (l.email = ? OR l.other_emails LIKE ?) AND l.id != ?""",
                  (address, f'%"{address}"%', but or 0), "one")
        if row:
            who = row["display_name"] or (row["user_email"] or "").split("@")[0] if row["owner_id"] else "the owner's sheet"
            raise FollowupError(f"{address} is already a lead ({who}).")


def add_native_lead(owner_id, values):
    """A staff member's new lead, kept in Harvey: no Google Sheet involved."""
    clean, found = _native_clean(values)
    if not any(v for k, v in clean.items()):
        raise FollowupError("Fill in at least one detail: a name, company, phone, link or email.")
    _email_taken(found)
    email = found[0] if found else f"{secrets.token_hex(6)}{NO_EMAIL}"
    _db("""INSERT INTO followup_leads (email, name, company, other_emails, owner_id, source, details, added_at, state)
           VALUES (?, ?, ?, ?, ?, 'harvey', ?, ?, ?)""",
        (email, clean.get("client", "")[:120], clean.get("company", "")[:160], json.dumps(found[1:5]), owner_id,
         json.dumps(clean), _iso(_now()), "not_emailed" if found else "new"))
    LEADS_CACHE.clear()
    GOAL_CACHE.clear()
    label = found[0] if found else (clean.get("company") or clean.get("client") or next(v for v in clean.values() if v))
    return {"row": None, "email": found[0] if found else "", "label": label[:80]}


def edit_native_lead(lead_id, values):
    lead = _db("SELECT * FROM followup_leads WHERE id = ? AND source = 'harvey'", (lead_id,), "one")
    if not lead:
        raise FollowupError("Lead not found.")
    lead = dict(lead)
    clean, found = _native_clean(values)
    try:
        details = json.loads(lead.get("details") or "{}")
    except ValueError:
        details = {}
    details.update(clean)
    _email_taken(found, but=lead_id)
    changes = {"details": json.dumps(details), "name": details.get("client", "")[:120], "company": details.get("company", "")[:160]}
    if "email" in clean:
        if found and lead["email"].endswith(NO_EMAIL):
            changes.update(email=found[0], other_emails=json.dumps(found[1:5]), state="not_emailed")
        elif found:
            keep = [lead["email"]] if not lead["email"].endswith(NO_EMAIL) else []
            changes["other_emails"] = json.dumps([a for a in found if a not in keep][:5])
            if lead["email"] not in found and not lead["first_sent_at"]:
                changes.update(email=found[0], other_emails=json.dumps(found[1:5]))
    _set_lead(lead_id, **changes)
    LEADS_CACHE.clear()
    return {"row": None, "email": found[0] if found else "", "label": (details.get("company") or details.get("client") or "Lead")[:80],
            "changed_cells": len(clean)}


def lead_owner(lead_id):
    row = _db("SELECT owner_id, assigned_to FROM followup_leads WHERE id = ?", (lead_id,), "one")
    if not row:
        raise FollowupError("Lead not found.")
    return dict(row)


# ---------------------------------------------------------------- the board's order, each person's own

def board_columns(user_id):
    row = _db("SELECT value FROM user_prefs WHERE user_id = ? AND key = 'board_columns'", (user_id,), "one")
    try:
        saved = json.loads(row["value"]) if row else []
    except ValueError:
        saved = []
    keys = [k for k in saved if k in STAGE_KEYS]
    return keys + [k for k in STAGE_KEYS if k not in keys]


def set_board_columns(user_id, keys):
    keys = [k for k in dict.fromkeys(keys or []) if k in STAGE_KEYS]
    _db("""INSERT INTO user_prefs (user_id, key, value) VALUES (?, 'board_columns', ?)
           ON CONFLICT(user_id, key) DO UPDATE SET value = excluded.value""", (user_id, json.dumps(keys)))
    return board_columns(user_id)


def set_card_order(lead_ids):
    """The cards of one column, top to bottom."""
    for position, lead_id in enumerate(lead_ids):
        _set_lead(int(lead_id), board_pos=float(position))
    LEADS_CACHE.clear()


# ---------------------------------------------------------------- what each person did (for the owner)

def team_stats(today=None):
    today = today or datetime.now().date()
    month_start = datetime.combine(today.replace(day=1), datetime.min.time()).astimezone()
    since = _iso(month_start)
    out = []
    for person in team():
        owner = None if person["role"] == "admin" else person["id"]
        where, args = _own(owner, "l.owner_id")
        mine_or_given = f"({where} OR l.assigned_to = ?)"
        given = (*args, person["id"])
        if owner is None:
            try:
                added = sum(1 for d in _lead_dates() if d.year == today.year and d.month == today.month)
            except FollowupError:
                added = 0
        else:
            added = sum(1 for d in _added_dates(owner) if d.year == today.year and d.month == today.month)
        one = lambda sql, extra=(): _db(sql, extra, "one")["n"]
        first_emails = one(f"SELECT COUNT(*) AS n FROM followup_leads l WHERE {where} AND first_sent_at >= ?", (*args, since))
        followups_sent = one(f"""SELECT COUNT(*) AS n FROM followup_queue q JOIN followup_leads l ON l.id = q.lead_id
                                 WHERE {where} AND q.status = 'sent' AND q.sent_at >= ?""", (*args, since))
        replies = one(f"SELECT COUNT(*) AS n FROM followup_leads l WHERE {mine_or_given} AND replied_at >= ?", (*given, since))
        board = [dict(r) for r in _db(f"SELECT * FROM followup_leads l WHERE {mine_or_given} AND stage NOT IN ('', 'off')", given, "all")]
        meetings = one(f"SELECT COUNT(*) AS n FROM followup_leads l WHERE {mine_or_given} AND next_meeting_at >= ?", (*given, _iso(_now())))
        recent = [dict(r) for r in _db(f"""SELECT l.id, l.name, l.company, l.email, l.first_sent_at, l.sent_count, l.state, m.address AS mailbox
                                           FROM followup_leads l LEFT JOIN followup_mailboxes m ON m.id = l.mailbox_id
                                           WHERE {where} AND l.first_sent_at IS NOT NULL ORDER BY l.first_sent_at DESC LIMIT 8""", args, "all")]
        out.append({**person, "leads_added": added, "first_emails": first_emails, "followups_sent": followups_sent,
                    "replies": replies, "on_board": sum(1 for b in board if b["stage"] not in ("won", "lost")),
                    "won": sum(1 for b in board if b["stage"] == "won"), "meetings": meetings,
                    "mailboxes": [m["address"] for m in list_mailboxes(owner)], "recent": recent,
                    "target_today": (TARGET_CACHE.get("value" if owner is None else f"value:{owner}") or {}).get("sent")})
    return {"month": today.strftime("%B %Y"), "people": out}


def stop_lead(lead_id):
    _set_lead(lead_id, state="stopped", stop_reason="owner")
    _cancel(lead_id, "Stopped by the owner")


def next_send_time(current=None, now=None):
    """When an approved follow-up goes out: now inside the sending hours, else the next start of them."""
    current = current or settings()
    now = now or datetime.now()
    start = now.replace(hour=current["send_start_hour"], minute=0, second=0, microsecond=0)
    if current["send_start_hour"] <= now.hour < current["send_end_hour"]:
        return now
    return start if now < start else start + timedelta(days=1)


def approve(item_id, now=True):
    """The owner's approval sends it right away, at any hour (the sending hours only pace automatic mode);
    the daily limit still holds. `now=False` leaves it for the next run inside the sending hours."""
    item = _item(item_id)
    if item["status"] == "sent":
        raise FollowupError("This follow-up was already sent.")
    _db("UPDATE followup_queue SET status = 'approved', error = '' WHERE id = ?", (item_id,))
    if send_item(item_id, quiet=not now, any_hour=now):
        try:
            write_back()
        except FollowupError:
            pass
    item = _item(item_id)
    if item["status"] == "approved":
        item["goes_out_at"] = next_send_time().strftime("%Y-%m-%dT%H:%M:%S")
    return item


def _item(item_id):
    row = _db("SELECT * FROM followup_queue WHERE id = ?", (item_id,), "one")
    if not row:
        raise FollowupError("Follow-up not found.")
    return dict(row)


def _still_quiet(box, item):
    """Check the inbox again right before sending: a reply that came in since the last run stops the follow-up."""
    client = _open_imap(box)
    try:
        lead = _db("SELECT first_sent_at FROM followup_leads WHERE id = ?", (item["lead_id"],), "one")
        first = _parse(lead["first_sent_at"]) if lead else None
        _sent, inboxes = _folders(client)
        since = ((first or _now()) - timedelta(days=1)).strftime("%d-%b-%Y")
        lead_row = _db("SELECT * FROM followup_leads WHERE id = ?", (item["lead_id"],), "one")
        addresses = _addresses(dict(lead_row)) if lead_row else [item["to_email"]]
        senders = addresses + sorted({a.split("@", 1)[1] for a in addresses} - FREE_MAIL)
        for folder in inboxes:
            for who in senders:
                for m in _search(client, folder, ["FROM", _quote(who), "SINCE", since]):
                    if (not first or m["date"] > first) and not m["auto"] and not AUTO_REPLY.match(m["subject"]):
                        return False
        return True
    finally:
        try:
            client.logout()
        except Exception:
            pass


def send_item(item_id, current=None, quiet=False, any_hour=False):
    """Send one approved follow-up in its thread, then file it in the mailbox's Sent folder. True when sent."""
    end_wish()
    current = current or settings()
    item = _item(item_id)
    if item["status"] != "approved":
        raise FollowupError("Approve the follow-up first.")
    if _suppressed(item["to_email"]):
        _db("UPDATE followup_queue SET status = 'skipped', error = 'On the do-not-contact list' WHERE id = ?", (item_id,))
        return False
    lead = dict(_db("SELECT away_until FROM followup_leads WHERE id = ?", (item["lead_id"],), "one") or {})
    back = _not_before(lead)
    stop = paused()
    if back or stop:
        if quiet:
            return False
        if stop:
            raise FollowupError(f"All follow-ups are paused. They start again by themselves on {stop:%d %b %Y}.")
        raise FollowupError(f"They are on holiday until {datetime.fromisoformat(lead['away_until']):%d %b %Y}. This follow-up goes out by itself from {back:%d %b}.")
    if not any_hour and not _in_window(current):
        if quiet:
            return False
        raise FollowupError(f"Follow-ups go out between {current['send_start_hour']}:00 and {current['send_end_hour']}:00.")
    box = _db("SELECT * FROM followup_mailboxes WHERE id = ?", (item["mailbox_id"],), "one")
    if not box or not box["enabled"]:
        raise FollowupError("The mailbox for this follow-up is switched off.")
    box = dict(box)
    if _sent_today(box["id"], ("followup_queue",)) >= current["daily_cap"]:      # first emails have no limit and must not use this one up
        if quiet:
            return False
        raise FollowupError(f"{box['address']} has reached today's limit of {current['daily_cap']} follow-ups.")
    try:
        if not _still_quiet(box, item):
            _db("UPDATE followup_queue SET status = 'skipped', error = 'They replied' WHERE id = ?", (item_id,))
            _set_lead(item["lead_id"], state="replied", replied_at=_iso(_now()), stop_reason="reply")
            return False
    except FollowupError:
        raise
    except Exception as error:
        raise FollowupError(f"{box['address']}: {integration_service._safe_error(error)}") from None

    if not item["in_reply_to"]:
        _db("UPDATE followup_queue SET status = 'failed', error = ? WHERE id = ?",
            ("No earlier email to reply to, so it was not sent as a new email", item_id))
        raise FollowupError("This follow-up has no earlier email to reply to, so Harvey did not send it.")
    try:
        original = _fetch_original(box, item["in_reply_to"])
    except Exception as error:
        raise FollowupError(f"{box['address']}: {integration_service._safe_error(error)}") from None
    if original is None:
        _db("UPDATE followup_queue SET status = 'failed', error = ? WHERE id = ?",
            ("The earlier email is no longer in Sent, so there is nothing to reply to", item_id))
        raise FollowupError(f"The earlier email to {item['to_email']} is not in {box['address']}'s Sent folder, "
                            "so Harvey did not send the follow-up as a new email.")
    to_all = [a.strip() for a in (item.get("to_all") or "").split(",") if a.strip()] or [item["to_email"]]
    cc_all = [a.strip() for a in (item.get("cc_all") or "").split(",") if a.strip()]
    to_all = [a for a in to_all if not _suppressed(a)] or [item["to_email"]]
    cc_all = [a for a in cc_all if not _suppressed(a)]
    message = _reply_message(box, item, original, to_all, cc_all)
    message_id = message["Message-ID"]
    try:
        with integration_service._open_smtp_connection(_mailbox_config(box), ssl.create_default_context(), timeout=30) as smtp:
            smtp.login(box["address"], _password(box))
            refused = smtp.send_message(message)
            if refused:
                raise smtplib.SMTPRecipientsRefused(refused)
    except FollowupError:
        raise
    except Exception as error:
        safe = integration_service._safe_error(error)
        _db("UPDATE followup_queue SET status = 'failed', error = ? WHERE id = ?", (safe, item_id))
        raise FollowupError(f"Sending to {item['to_email']} failed: {safe}") from None
    _db("""UPDATE followup_queue SET status = 'sent', message_id = ?, sent_at = ?, error = '', to_all = ?, cc_all = ?
           WHERE id = ?""", (message_id, _iso(_now()), ", ".join(to_all), ", ".join(cc_all), item_id))
    _db("""UPDATE followup_leads SET last_message_id = ?, last_sent_at = ?, sent_count = sent_count + 1,
           state = 'waiting', updated_at = CURRENT_TIMESTAMP WHERE id = ?""", (message_id, _iso(_now()), item["lead_id"]))
    _file_in_sent(box, message)
    if not quiet:
        try:
            write_back()                          # the sheet shows it at once (the agent's round does this itself)
        except FollowupError:
            pass
    return True


def _fetch_original(box, message_id):
    """The full email we are replying to, from the mailbox's Sent folder (None when it is gone)."""
    client = _open_imap(box)
    try:
        sent, inboxes = _folders(client)
        for folder in sent + inboxes:
            status, _ = client.select(_quote(folder), readonly=True)
            if status != "OK":
                continue
            status, data = client.search(None, "HEADER", "Message-ID", _quote(message_id))
            ids = (data[0] or b"").split() if status == "OK" else []
            if not ids:
                continue
            status, rows = client.fetch(ids[-1].decode(), "(BODY.PEEK[])")
            for row in rows or []:
                if isinstance(row, tuple):
                    return email.message_from_bytes(row[1], policy=email.policy.default)
        return None
    finally:
        try:
            client.logout()
        except Exception:
            pass


SIGNATURE_GUID = r"Software\Microsoft\Office\16.0\Outlook\Profiles"
MAIL_ACCOUNT_KEY = "9375CFF0413111d3B88A00104B2A6676"


def _reg_text(value):
    if isinstance(value, bytes):
        return value.decode("utf-16-le", "ignore").split("\x00", 1)[0]
    return str(value or "")


def _outlook_signature_names(new_email=False):
    """{mailbox address: signature name} from Outlook's own account settings (the reply signature first,
    or the new-email one when `new_email`)."""
    try:
        import winreg
    except ImportError:
        return {}
    found = {}
    try:
        profiles = winreg.OpenKey(winreg.HKEY_CURRENT_USER, SIGNATURE_GUID)
    except OSError:
        return {}
    for p in range(winreg.QueryInfoKey(profiles)[0]):
        try:
            accounts = winreg.OpenKey(profiles, winreg.EnumKey(profiles, p) + "\\" + MAIL_ACCOUNT_KEY)
        except OSError:
            continue
        for a in range(winreg.QueryInfoKey(accounts)[0]):
            try:
                key = winreg.OpenKey(accounts, winreg.EnumKey(accounts, a))
            except OSError:
                continue
            values = {}
            for v in range(winreg.QueryInfoKey(key)[1]):
                name, value, _kind = winreg.EnumValue(key, v)
                values[name] = _reg_text(value)
            address = (values.get("Email") or values.get("SMTP Email Address") or "").strip().lower()
            reply, new = values.get("Reply-Forward Signature") or "", values.get("New Signature") or ""
            signature = (new or reply) if new_email else (reply or new)
            if address and signature:
                found[address] = signature
    return found


def _signature_folder():
    return Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Signatures"


def signature_of(box, new_email=False):
    """The signature an email from this mailbox ends with: the one pasted in Harvey, else Outlook's on this PC, else a
    plain one made from the mailbox's name, title, phone and the company website. None only without a name."""
    box = dict(box)
    if box.get("signature_html"):
        return {"name": "pasted", "html": box["signature_html"], "images": []}
    found = _signature_for(box["address"], new_email=True) if new_email else _signature_for(box["address"])
    name, title, phone = (" ".join(str(box.get(k) or "").split()) for k in ("sender_name", "sender_title", "sender_phone"))
    if found or not name:
        return found
    safe, site = html_lib.escape, COMPANY_SITE.split("//", 1)[1].strip("/")
    lines = [f'<b style="font-size:12.0pt">{safe(name)}</b>', safe(title),
             f'<a href="tel:{re.sub(r"[^0-9+]", "", phone)}">{safe(phone)}</a>' if phone else "", f'<a href="{COMPANY_SITE}">{site}</a>']
    return {"name": "made", "images": [], "text": "\n".join(v for v in (name, title, phone, site) if v),
            "html": "".join(f'<p class="MsoNormal" style="margin:0in">{line}</p>' for line in lines if line)}


def _signature_for(address, new_email=False):
    """The owner's Outlook signature for this mailbox: {"html", "images": [(cid, bytes, type)], "name"} or None."""
    name = _outlook_signature_names(new_email).get(address.lower())
    folder = _signature_folder()
    if not name:                                 # no Outlook setting: a signature file named after the address
        name = next((f.stem for f in folder.glob("*.htm") if address.lower() in f.stem.lower()), "")
    page = folder / f"{name}.htm"
    if not name or not page.is_file():
        return None
    raw = page.read_bytes()
    charset = re.search(rb'charset=["\']?([\w-]+)', raw[:4000])
    text = raw.decode(charset.group(1).decode() if charset else "windows-1252", "replace")
    body = re.search(r"<body[^>]*>(.*)</body>", text, re.S | re.I)
    body = body.group(1) if body else text
    body = re.sub(r"<!--\[if gte vml 1\]>.*?<!\[endif\]-->", "", body, flags=re.S | re.I)   # Word's drawing copy
    body = re.sub(r"<!\[if !vml\]>|<!\[endif\]>", "", body, flags=re.I)
    images = []

    def inline(match):
        src = urllib.parse.unquote(match.group(2))
        path = (folder / src).resolve()
        if folder.resolve() not in path.parents or not path.is_file():
            return match.group(0)
        cid = make_msgid(domain="signature.harvey")
        kind = {"png": "png", "jpg": "jpeg", "jpeg": "jpeg", "gif": "gif"}.get(path.suffix.lower().lstrip("."), "png")
        images.append((cid, path.read_bytes(), kind))
        return f'{match.group(1)}"cid:{cid[1:-1]}"'
    body = re.sub(r'(<img[^>]*?\ssrc=)"([^"]+)"', inline, body, flags=re.I)
    if not re.sub(r"<[^>]+>|&nbsp;|\s", "", body) and not images:
        return None
    return {"name": name, "html": body.strip(), "images": images}


def _outlook_date(value):
    try:
        moment = parsedate_to_datetime(value).astimezone()
    except (TypeError, ValueError):
        return value or ""
    return moment.strftime("%A, %B %d, %Y %I:%M %p").replace(" 0", " ")


def _plain_to_html(text):
    paragraphs = [p for p in re.split(r"\n\s*\n", text.strip()) if p.strip()]
    return "".join(f'<p class="MsoNormal">{html_lib.escape(p).replace(chr(10), "<br>")}</p><p class="MsoNormal">&nbsp;</p>'
                   for p in paragraphs)


def _reply_message(box, item, original, to_all, cc_all):
    """An Outlook-style Reply All: our words, the owner's Outlook signature, then the earlier email quoted below."""
    message = EmailMessage()
    message["From"] = formataddr((item["from_name"], box["address"])) if item["from_name"] else box["address"]
    message["To"] = ", ".join(to_all)
    if cc_all:
        message["Cc"] = ", ".join(cc_all)
    message["Subject"] = item["subject"]
    message["Date"] = email.utils.formatdate(localtime=True)
    message["Message-ID"] = make_msgid(domain=box["address"].split("@", 1)[1])
    message["In-Reply-To"] = item["in_reply_to"]
    message["References"] = item["references_hdr"] or item["in_reply_to"]

    signature = signature_of(box)
    old_html_part = original.get_body(("html",))
    old_text_part = original.get_body(("plain",))
    old_html = old_html_part.get_content() if old_html_part else ""
    old_text = old_text_part.get_content() if old_text_part else ""
    if not old_html:
        old_html = f"<div>{html_lib.escape(old_text).replace(chr(10), '<br>')}</div>"
    styles = "".join(re.findall(r"<style[^>]*>.*?</style>", old_html, re.S | re.I))
    old_body = re.search(r"<body[^>]*>(.*)</body>", old_html, re.S | re.I)
    old_body = old_body.group(1) if old_body else old_html

    def who(header):
        return html_lib.escape(", ".join(formataddr(pair) if pair[0] else pair[1] for pair in getaddresses([header or ""])))
    quoted_head = (f"<b>From:</b> {who(original['From'])}<br><b>Sent:</b> {html_lib.escape(_outlook_date(original['Date']))}<br>"
                   f"<b>To:</b> {who(original['To'])}<br>" + (f"<b>Cc:</b> {who(original['Cc'])}<br>" if original["Cc"] else "") +
                   f"<b>Subject:</b> {html_lib.escape(str(original['Subject'] or ''))}")
    sign_html = signature["html"] if signature else (
        f'<p class="MsoNormal">{html_lib.escape(item["from_name"])}</p>' if item["from_name"] else "")
    page = (f'<html><head><meta http-equiv="Content-Type" content="text/html; charset=utf-8">'
            f'<style>p.MsoNormal, li.MsoNormal, div.MsoNormal {{margin:0in; font-size:11.0pt; font-family:"Calibri",sans-serif;}}'
            f' body {{font-size:11.0pt; font-family:"Calibri",sans-serif;}}</style>{styles}</head>'
            f'<body lang="EN-US"><div class="WordSection1">{_plain_to_html(item["body"])}{sign_html}'
            f'<div style="border:none;border-top:solid #E1E1E1 1.0pt;padding:3.0pt 0in 0in 0in">'
            f'<p class="MsoNormal">{quoted_head}</p></div><p class="MsoNormal">&nbsp;</p>{old_body}</div></body></html>')

    plain_quote = "\n".join("> " + line for line in old_text.splitlines()) if old_text else ""
    plain = (item["body"].strip() + ("\n\n" + item["from_name"] if not signature and item["from_name"] else "") +
             ("\n\n" + signature["text"] if signature and signature.get("text") else "") +
             f"\n\n-----Original Message-----\nFrom: {original['From']}\nSent: {_outlook_date(original['Date'])}\n"
             f"To: {original['To']}\nSubject: {original['Subject']}\n\n{plain_quote}")
    message.set_content(plain)
    message.add_alternative(page, subtype="html")
    html_part = message.get_payload()[1]
    for cid, data, kind in (signature or {}).get("images", []):
        html_part.add_related(data, "image", kind, cid=cid, disposition="inline")
    used = set(re.findall(r"cid:([^\"'\s>)]+)", old_html))
    for part in original.walk():                 # the earlier email's own pictures (its signature), not its attachments
        cid = (part["Content-ID"] or "").strip("<> ")
        if cid and cid in used and part.get_content_maintype() == "image":
            html_part.add_related(part.get_payload(decode=True), "image", part.get_content_subtype(),
                                  cid=f"<{cid}>", disposition="inline", filename=part.get_filename())
    return message


def _file_in_sent(box, message):
    """Put a copy in the mailbox's Sent folder so Outlook shows it in the thread (SMTP alone does not)."""
    try:
        client = _open_imap(box)
        try:
            sent, _inboxes = _folders(client)
            if sent:
                client.append(_quote(sent[0]), "\\Seen", imaplib.Time2Internaldate(time.time()),
                              message.as_bytes(policy=email.policy.SMTP))      # IMAP wants CRLF line ends
        finally:
            client.logout()
    except Exception:
        pass                                    # the email itself went out; a missing copy is not a failure


# ---------------------------------------------------------------- sheet write-back

def _sheet_values(lead):
    state = lead["state"]
    followups = max(0, (lead["sent_count"] or 0) - 1)
    waiting = _db("SELECT 1 FROM followup_queue WHERE lead_id = ? AND status = 'waiting_approval'", (lead["id"],), "one")
    wait = wait_for(settings(), max(1, lead["sent_count"] or 1))
    last = _parse(lead["last_sent_at"])
    reason = lead.get("stop_reason") or ""
    stopped = ("Stopped: you marked it in the sheet" if reason.startswith("sheet:") else
               "Stopped: email bounced" if reason == "bounce" else "Stopped: asked not to be contacted"
               if reason == "opt-out" else "Stopped by you")
    status = {"replied": "Replied", "done": "No reply after follow-ups", "stopped": stopped,
              "not_emailed": "Not emailed yet", "waiting": "Waiting for reply", "due": "Follow-up due",
              "new": "Checking"}.get(state, state)
    stage = lead_stage(lead)
    if state == "replied" and stage and stage != "replied":
        status = f"Replied · {dict(STAGES)[stage]}"                 # where the deal stands on the board
    if waiting:
        status = "Follow-up waiting for approval"
    local = lambda moment: moment.astimezone().strftime("%m/%d/%Y %H:%M") if moment else ""
    return {"Harvey status": status, "Follow-ups sent": str(followups), "Last email": local(last),
            "Next follow-up": local(last + timedelta(hours=wait)) if last and state in ("waiting", "due") else ""}


ROW_COLOURS = {"followed_up": "#d9ead3", "replied": "#cfe2f3"}       # light green, light blue


def _row_colour(lead):
    if lead["state"] == "replied":
        return ROW_COLOURS["replied"]
    if (lead["sent_count"] or 0) > 1 or _db("SELECT 1 FROM followup_queue WHERE lead_id = ? AND status = 'sent'",
                                             (lead["id"],), "one"):
        return ROW_COLOURS["followed_up"]
    return ""


def write_back():
    if not _sheet_secret():
        return 0
    updates, colours, changed = [], [], []
    for row in _db("SELECT * FROM followup_leads WHERE sheet_row IS NOT NULL", fetch="all"):
        lead = dict(row)
        values = _sheet_values(lead)
        colour = _row_colour(lead)
        written = json.dumps({**values, "_colour": colour}, sort_keys=True)
        if written == lead["sheet_written"]:
            continue
        updates += [{"row": lead["sheet_row"], "header": header, "value": value} for header, value in values.items()]
        colours.append({"row": lead["sheet_row"], "colour": colour})
        changed.append((written, lead["id"]))
    if updates:
        for start in range(0, len(updates), 400):
            _sheet_call({"updates": updates[start:start + 400],
                         "highlight": colours if start == 0 else [], "palette": list(ROW_COLOURS.values())})
        for written, lead_id in changed:
            _db("UPDATE followup_leads SET sheet_written = ? WHERE id = ?", (written, lead_id))
    return len(changed)


# ---------------------------------------------------------------- the daily brief

def _sent_on(day, owner=None):
    """How many emails left this person's mailboxes on this local day (all of them, not only Harvey's)."""
    total, per_box, problems = 0, {}, []
    stamp = day.strftime("%d-%b-%Y")
    for box in _mailbox_rows(owner):
        try:
            client = _open_imap(box)
        except Exception as error:
            problems.append(f"{box['address']}: {error if isinstance(error, FollowupError) else integration_service._safe_error(error)}")
            continue
        try:
            sent, _inboxes = _folders(client)
            count = 0
            for folder in sent:
                status, _ = client.select(_quote(folder), readonly=True)
                if status == "OK":
                    status, data = client.search(None, "SENTON", stamp)
                    count += len((data[0] or b"").split()) if status == "OK" else 0
            per_box[box["address"]] = count
            total += count
        finally:
            try:
                client.logout()
            except Exception:
                pass
    return total, per_box, problems


TARGET_CACHE = {}


def _target_level(sent, target):
    """red while far off, orange getting there, yellow nearly there, green done."""
    share = sent / target if target else 1
    return "green" if share >= 1 else "yellow" if share >= 0.8 else "orange" if share >= 0.5 else "red"


def _new_emails_on(day, owner=None):
    """First emails to new people that left this person's mailboxes on this local day: not replies, not forwards,
    not follow-ups, and not only to our own colleagues."""
    total, per_box, problems = 0, {}, []
    stamp = day.strftime("%d-%b-%Y")
    boxes = _mailbox_rows(owner)
    own_domains = {m["address"].split("@", 1)[1].lower() for m in _mailbox_rows(ALL)}
    fields = "(BODY.PEEK[HEADER.FIELDS (DATE SUBJECT TO CC IN-REPLY-TO)])"
    for box in boxes:
        try:
            client = _open_imap(box)
        except Exception as error:
            problems.append(f"{box['address']}: {error if isinstance(error, FollowupError) else integration_service._safe_error(error)}")
            continue
        count = 0
        try:
            sent, _inboxes = _folders(client)
            for folder in sent:
                status, _ = client.select(_quote(folder), readonly=True)
                if status != "OK":
                    continue
                status, data = client.search(None, "SENTON", stamp)
                ids = (data[0] or b"").split() if status == "OK" else []
                for chunk in range(0, len(ids), 50):
                    status, rows = client.fetch(b",".join(ids[chunk:chunk + 50]).decode(), fields)
                    for row in rows or []:
                        if not isinstance(row, tuple):
                            continue
                        headers = email.message_from_bytes(row[1])
                        subject = str(email.header.make_header(email.header.decode_header(headers.get("Subject") or "")))
                        if headers.get("In-Reply-To") or re.match(r"\s*(re|fw|fwd|aw|sv)\s*:", subject, re.I):
                            continue
                        people = [a.lower() for _, a in getaddresses([headers.get("To") or "", headers.get("Cc") or ""]) if "@" in a]
                        if any(a.split("@", 1)[1] not in own_domains for a in people):
                            count += 1
        except Exception as error:
            problems.append(f"{box['address']}: {integration_service._safe_error(error)}")
        finally:
            try:
                client.logout()
            except Exception:
                pass
        per_box[box["address"]] = count
        total += count
    return total, per_box, problems


def today_target(refresh=False, owner=None):
    """Today's new-lead emails against the daily target (follow-ups are not counted). Checked at most every 5 minutes.
    Each person has their own count, from their own mailboxes."""
    target = int(settings().get("daily_target") or DEFAULT_TARGET)
    today = datetime.now().date()
    key, at_key = ("value", "at") if owner is None else (f"value:{owner}", f"at:{owner}")
    cached = TARGET_CACHE.get(key)
    if refresh or not cached or cached["date"] != today.isoformat() or time.time() - TARGET_CACHE.get(at_key, 0) > 300:
        sent, per_box, problems = _new_emails_on(today, owner)
        cached = {"date": today.isoformat(), "sent": sent, "by_mailbox": per_box, "problems": problems}
        TARGET_CACHE[key], TARGET_CACHE[at_key] = cached, time.time()
    sent = cached["sent"]
    return {**cached, "target": target, "left": max(target - sent, 0), "level": _target_level(sent, target)}


# ---------------------------------------------------------------- the monthly lead goal and Harvey's daily coaching

DATE_FORMATS = ("%m/%d/%Y", "%m/%d/%y", "%Y-%m-%d", "%d-%b-%Y", "%d %b %Y", "%b %d, %Y")


def _sheet_date(text):
    text = str(text or "").strip()
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def _lead_dates(refresh=False):
    """The date of every lead row in the sheet (rows with a date and at least one other detail)."""
    if not refresh and GOAL_CACHE.get("dates") is not None and time.time() - GOAL_CACHE.get("at", 0) < 300:
        return GOAL_CACHE["dates"]
    result = _sheet_call()
    headers = [str(h).strip() for h in result.get("headers") or []]
    date_col = next((i for i, h in enumerate(headers) if re.fullmatch(r"date|date added|added", h, re.I)), None)
    if date_col is None:
        raise FollowupError("Harvey could not find a Date column in the sheet.")
    own = {i for i, h in enumerate(headers) if h and h not in HARVEY_COLUMNS and i != date_col}
    dates = []
    for row in result.get("rows") or []:
        when = _sheet_date(row[date_col]) if date_col < len(row) else None
        if when and any(i < len(row) and str(row[i]).strip() for i in own):
            dates.append(when)
    GOAL_CACHE.update(dates=dates, at=time.time())
    return dates


LEADS_CACHE = {}
GOAL_CACHE = {}
WATCH = {"at": 0.0, "result": None}
WATCH_LOCK = threading.Lock()
WATCH_FIELDS = "(UID BODY.PEEK[HEADER.FIELDS (DATE SUBJECT TO CC IN-REPLY-TO)])"


def _is_new_email(headers, own_domains):
    """A first email to someone outside the company: not a reply, a forward or a note to colleagues."""
    subject = str(email.header.make_header(email.header.decode_header(headers.get("Subject") or "")))
    if headers.get("In-Reply-To") or re.match(r"\s*(re|fw|fwd|aw|sv)\s*:", subject, re.I):
        return False
    people = [a.lower() for _, a in getaddresses([headers.get("To") or "", headers.get("Cc") or ""]) if "@" in a]
    return any(a.split("@", 1)[1] not in own_domains for a in people)


def watch_sent(force=False):
    """Live sync: look only at what is new in each mailbox's Sent folders since the last look.

    An email the owner sends from Outlook (or any synced app) is seen within a minute: the lead it went to is
    updated (emailed, waiting for a reply, follow-up clock started) and today's target counts it. The first
    look only notes where each folder ends, so nothing old is counted twice. Runs at most every 40 seconds.
    """
    if not force and WATCH["result"] is not None and time.time() - WATCH["at"] < 40:
        return WATCH["result"]
    if not WATCH_LOCK.acquire(blocking=False):
        return WATCH["result"] or {"new_emails": 0, "updated": [], "problems": []}
    clients = {}
    try:
        boxes = _mailbox_rows(ALL)
        own_domains = {m["address"].split("@", 1)[1].lower() for m in boxes}
        by_address = {}                                     # (whose, address) -> lead: each person's own leads
        for lead in _db("SELECT * FROM followup_leads", fetch="all"):
            lead = dict(lead)
            for address in _addresses(lead):
                by_address.setdefault((lead.get("owner_id") or None, address.lower()), lead)
        new_emails, touched, problems = 0, {}, []
        for box in boxes:
            try:
                client = _open_imap(box)
            except Exception as error:
                problems.append(f"{box['address']}: {error if isinstance(error, FollowupError) else integration_service._safe_error(error)}")
                continue
            clients[box["id"]] = client
            row = _db("SELECT sent_seen FROM followup_mailboxes WHERE id = ?", (box["id"],), "one")
            try:
                seen = json.loads((row["sent_seen"] if row else "") or "{}")
            except ValueError:
                seen = {}
            try:
                sent_folders, _inbox = _folders(client)
                for folder in sent_folders:
                    status, data = client.status(_quote(folder), "(UIDNEXT UIDVALIDITY)")
                    text = b" ".join(d for d in data or [] if isinstance(d, bytes)).decode("utf-8", "replace")
                    nxt, valid = re.search(r"UIDNEXT (\d+)", text), re.search(r"UIDVALIDITY (\d+)", text)
                    if status != "OK" or not nxt or not valid:
                        continue
                    now = {"next": int(nxt.group(1)), "valid": int(valid.group(1))}
                    old = seen.get(folder)
                    seen[folder] = now
                    if not old or old.get("valid") != now["valid"] or now["next"] <= old.get("next", 0):
                        continue                                      # first look, or nothing new
                    if client.select(_quote(folder), readonly=True)[0] != "OK":
                        continue
                    status, data = client.uid("SEARCH", None, "UID", f"{old['next']}:{now['next'] - 1}")
                    uids = [u for u in ((data[0] or b"").split() if status == "OK" else []) if int(u) >= old["next"]]
                    for chunk in range(0, len(uids), 50):
                        status, rows = client.uid("FETCH", b",".join(uids[chunk:chunk + 50]).decode(), WATCH_FIELDS)
                        for item in rows or []:
                            if not isinstance(item, tuple):
                                continue
                            headers = email.message_from_bytes(item[1])
                            if _is_new_email(headers, own_domains):
                                new_emails += 1
                            for _, address in getaddresses([headers.get("To") or "", headers.get("Cc") or ""]):
                                lead = by_address.get((box.get("owner_id") or None, address.lower()))
                                if lead:
                                    touched[lead["id"]] = lead
            except Exception as error:
                problems.append(f"{box['address']}: {integration_service._safe_error(error)}")
            _db("UPDATE followup_mailboxes SET sent_seen = ? WHERE id = ?", (json.dumps(seen), box["id"]))
        updated = []
        if touched:
            current, counts = settings(), {"replied": 0, "due": 0, "sent": 0, "waiting": 0, "not_emailed": 0, "done": 0}
            for lead in touched.values():
                found = [t for t in (_thread(box, clients[box["id"]], lead["email"], _addresses(lead))
                                     for box in boxes if box["id"] in clients and _same_owner(box, lead)) if t]
                _decide(lead, found, current, counts)
                updated.append(lead.get("company") or lead.get("name") or lead["email"])
            LEADS_CACHE.clear()
            try:
                write_back()
            except FollowupError as error:
                problems.append(str(error))
        if new_emails:
            TARGET_CACHE.clear()                     # counted afresh, so nothing is counted twice
        result = {"new_emails": new_emails, "updated": updated, "problems": problems, "checked_at": _iso(_now())}
        WATCH.update(at=time.time(), result=result)
        return result
    finally:
        for client in clients.values():
            try:
                client.logout()
            except Exception:
                pass
        WATCH_LOCK.release()


async def run_live_watch(interval_seconds=45):
    """Keep the live Sent-folder check running in the background, whether or not Harvey's window is open
    (a minimised window may stop asking). Quiet when no mailbox is connected."""
    import asyncio
    rounds = 0
    while True:
        try:
            if _mailbox_rows(ALL):
                await asyncio.to_thread(watch_sent)
                if rounds % 3 == 0:                  # every couple of minutes: new replies into the Inbox
                    from app.services import inbox_service
                    await asyncio.to_thread(inbox_service.sync)
                rounds += 1
                if rounds % 4 == 0:                  # every few minutes: one deal's summary kept fresh
                    asyncio.get_running_loop().run_in_executor(None, warm_board_briefs)
        except asyncio.CancelledError:
            raise
        except Exception:
            logging.getLogger(__name__).exception("Live Sent-folder check failed")
        await asyncio.sleep(interval_seconds)


def all_leads(refresh=False):
    """Every lead row of the sheet, newest first, each with what Harvey knows of its emails.

    The sheet's own columns come back as they are (Harvey's four columns are left out); `emails` lists
    the first email found in the mailboxes and every follow-up Harvey sent, so the page can show who
    was written to on any day.
    """
    if not refresh and LEADS_CACHE.get("data") and time.time() - LEADS_CACHE.get("at", 0) < 120:
        return LEADS_CACHE["data"]
    result = _sheet_call() if _sheet_secret() else {"headers": [], "rows": [], "sheet": ""}
    headers = [str(h).strip() for h in result.get("headers") or []]
    first_row = int(result.get("header_row") or 1) + 1
    shown = [i for i, h in enumerate(headers) if h and h not in HARVEY_COLUMNS]
    date_col = next((i for i, h in enumerate(headers) if re.fullmatch(r"date|date added|added", h, re.I)), None)
    columns = _columns(headers)
    known = {row["email"]: row for row in leads(limit=5000)}
    sent = {}
    for item in _db("""SELECT q.lead_id, q.step, q.sent_at, q.subject, m.address AS mailbox FROM followup_queue q
                       LEFT JOIN followup_mailboxes m ON m.id = q.mailbox_id
                       WHERE q.status = 'sent' AND q.sent_at IS NOT NULL ORDER BY q.sent_at""", (), "all"):
        sent.setdefault(item["lead_id"], []).append(
            {"at": item["sent_at"], "kind": f"Follow-up {item['step']}", "mailbox": item["mailbox"] or ""})
    counts = {r["lead_id"]: r["n"] for r in _db(
        "SELECT lead_id, COUNT(*) AS n FROM followup_activity WHERE kind IN ('comment', 'plan') GROUP BY lead_id", (), "all")}
    out = []
    for index, row in enumerate(result.get("rows") or []):
        cell = lambda i: str(row[i]).strip() if i is not None and i < len(row) else ""
        if not any(cell(i) for i in shown if i != date_col):
            continue                                        # an empty row, or only Harvey's own columns
        when = _sheet_date(cell(date_col)) if date_col is not None else None
        found = list(dict.fromkeys(a.lower() for a in EMAIL_RE.findall(cell(columns["email"]))))
        lead = next((known[e] for e in found if e in known), None)
        emails = []
        if lead and lead.get("first_sent_at"):
            emails.append({"at": lead["first_sent_at"], "kind": "First email", "mailbox": lead.get("mailbox") or ""})
        if lead:
            emails += sent.get(lead["id"], [])
        out.append({
            "row": index + first_row,
            "date": when.isoformat() if when else "",
            "values": {headers[i]: cell(i) for i in shown},
            "emails_found": found,
            "lead_id": lead["id"] if lead else None,
            "state": lead["state"] if lead else ("no_email" if not found else "not_checked"),
            "sent_count": lead["sent_count"] if lead else 0,
            "replied_at": lead.get("replied_at") if lead else None,
            "next_at": lead.get("next_at") if lead else None,
            "away_until": (lead.get("away_until") or "") if lead else "",
            "mailbox": (lead.get("mailbox") or "") if lead else "",
            "subject": (lead.get("subject") or "") if lead else "",
            "stop_reason": (lead.get("stop_reason") or "") if lead else "",
            "stage": lead_stage(lead) if lead else "",
            "stage_at": (lead.get("stage_at") or "") if lead else "",
            "stage_note": (lead.get("stage_note") or "") if lead else "",
            "assigned_to": lead.get("assigned_to") if lead else None,
            "next_meeting_at": (lead.get("next_meeting_at") or "") if lead else "",
            "next_meeting_note": (lead.get("next_meeting_note") or "") if lead else "",
            "comments": counts.get(lead["id"], 0) if lead else 0,
            "emails": emails,
        })
    names = {p["id"]: p["name"] for p in team()}
    columns_out = [headers[i] for i in shown]
    native_to = _native_columns(columns_out)
    for extra in native_to.values():
        if extra not in columns_out:
            columns_out.append(extra)
    for lead in _db("SELECT * FROM followup_leads WHERE source = 'harvey'", (), "all"):
        lead = dict(lead)
        try:
            details = json.loads(lead.get("details") or "{}")
        except ValueError:
            details = {}
        added = _parse(lead.get("added_at"))
        found = [a for a in _addresses(lead) if not a.endswith(NO_EMAIL)]
        emails = [{"at": lead["first_sent_at"], "kind": "First email", "mailbox": lead.get("mailbox") or ""}] if lead.get("first_sent_at") else []
        emails += sent.get(lead["id"], [])
        mailbox = _db("SELECT address FROM followup_mailboxes WHERE id = ?", (lead["mailbox_id"],), "one") if lead.get("mailbox_id") else None
        out.append({
            "row": None, "native": True,
            "date": added.astimezone().date().isoformat() if added else "",
            "values": {native_to[k]: v for k, v in details.items() if k in native_to and v},
            "emails_found": found, "lead_id": lead["id"],
            "state": lead["state"] if found else "no_email",
            "sent_count": lead["sent_count"], "replied_at": lead.get("replied_at"), "next_at": None,
            "mailbox": mailbox["address"] if mailbox else "", "subject": lead.get("subject") or "",
            "stop_reason": lead.get("stop_reason") or "", "stage": lead_stage(lead),
            "stage_at": lead.get("stage_at") or "", "stage_note": lead.get("stage_note") or "",
            "assigned_to": lead.get("assigned_to"), "next_meeting_at": lead.get("next_meeting_at") or "",
            "next_meeting_note": lead.get("next_meeting_note") or "", "comments": counts.get(lead["id"], 0),
            "emails": emails})
    for item in out:
        lead = next((known[e] for e in item["emails_found"] if e in known), None) if not item.get("native") else None
        row = _db("SELECT owner_id, board_pos FROM followup_leads WHERE id = ?", (item["lead_id"],), "one") if item["lead_id"] else None
        item["owner_id"] = row["owner_id"] if row else None
        item["board_pos"] = row["board_pos"] if row else None
        item["owner_name"] = names.get(item["owner_id"]) if item["owner_id"] else ""
    out.sort(key=lambda r: (r["date"], r["row"] or 0), reverse=True)
    data = {"sheet": result.get("sheet", ""), "columns": columns_out,
            "stages": [{"key": k, "label": label} for k, label in STAGES],
            "team": team(),
            "date_column": headers[date_col] if date_col is not None else None, "leads": out,
            "read_at": _iso(_now())}
    LEADS_CACHE.update(data=data, at=time.time())
    return data


def _added_dates(owner):
    """The local day each lead this staff member added in Harvey was added."""
    rows = _db("SELECT added_at FROM followup_leads WHERE owner_id = ? AND source = 'harvey' AND added_at IS NOT NULL",
               (owner,), "all")
    return [_parse(r["added_at"]).astimezone().date() for r in rows]


def month_goal(refresh=False, today=None, owner=None):
    """Leads added this month against the monthly target, with the pace needed to make it: the sheet's rows for
    the owner (admin), the leads a staff member added in Harvey for them."""
    import calendar
    import math
    today = today or datetime.now().date()
    target = int(settings().get("monthly_target") or DEFAULT_MONTHLY)
    problem = ""
    try:
        dates = _lead_dates(refresh) if owner is None else _added_dates(owner)
    except FollowupError as error:
        dates, problem = [], str(error)
    month = [d for d in dates if d.year == today.year and d.month == today.month]
    found = len(month)
    days_in_month = calendar.monthrange(today.year, today.month)[1]
    days_left = days_in_month - today.day + 1                     # today still counts
    left = max(target - found, 0)
    per_day = math.ceil(left / days_left) if left else 0
    expected = target * (today.day - 1) / days_in_month           # where an even pace would be this morning
    gap = round(expected - found)
    days_worked = max(today.day, 1)
    pace = found / days_worked
    projected = round(pace * days_in_month)
    week = [d for d in month if (today - d).days < 7]
    goal = {"month": today.strftime("%B %Y"), "month_name": today.strftime("%B"), "target": target, "found": found,
            "left": left, "days_in_month": days_in_month, "days_left": days_left, "per_day": per_day,
            "expected_by_now": round(expected), "gap": gap, "pace": round(pace, 1), "projected": projected,
            "today": sum(1 for d in month if d == today),
            "yesterday": sum(1 for d in month if d == today - timedelta(days=1)),
            "last_7_days": len(week), "best_day": max([month.count(d) for d in set(month)] or [0]),
            "share": round(min(found / target, 1) * 100) if target else 100, "problem": problem}
    goal["level"] = _target_level(found, target) if found >= target else (
        "green" if gap <= 0 else "yellow" if gap <= target * .08 else "orange" if gap <= target * .2 else "red")
    goal["coach"] = coach(goal, today)
    return goal


def coach(goal, today=None):
    """Harvey talks to the owner like a best friend who roasts him: sarcastic, a little insulting, never cruel,
    then a calm plan. The wording changes every day; the numbers always come from the sheet."""
    import math
    import random
    today = today or datetime.now().date()
    g = goal
    pick = random.Random(f"{today.isoformat()}-{g['found']}-{g['today']}").choice
    month, n, t, left, days, per_day = g["month_name"], g["found"], g["target"], g["left"], g["days_left"], g["per_day"]
    if n >= t:
        mood = "done"
        headline = pick([f"Boss, {t} done! {month} ka target jeb mein. Kisne socha tha tum se ho jayega? Main ne to nahi. 🏆",
                         f"{n}/{t}. Wah Boss, aaj pehli dafa tum pe fakhr ho raha hai. Aadat mat banana. 🎉",
                         f"Target cross! Boss, screenshot le lo, aisa din tumhari life mein roz nahi aata. 😎"])
        tease = pick(["Ab yeh mat sochna ke aaram ka waqt hai. Tumhara aaram dekh ke hi to main darta hoon. 😏",
                      "Leads aa gayin, mubarak. Ab paisa bhi aana chahiye, warna yeh sirf ek mehngi Excel sheet hai.",
                      "Itna khush mat ho, client ne abhi 'yes' nahi bola. Leads trophy nahi hoti, Boss."])
        plan = "Ab focus: in leads ko reply tak le jao. Har roz follow-ups check karo aur jo reply kare usse call book karo."
    elif g["gap"] <= 0:
        mood = "ahead"
        headline = pick([f"Boss, hum pace se aage hain: {n}/{t}. Mujhe khud yaqeen nahi ho raha. 💪",
                         f"{n} leads aur {days} din baaki. Boss, kisi ne tumhara account hack kar liya kya? Itna achha kaam? 🤨",
                         f"Aage chal rahe ho, Boss. Chalo, ek dafa ke liye roast cancel. Sirf ek dafa."])
        tease = pick(["Zyada hawa mein mat urna, ek slow din aur tum wapas apni purani aukaat pe. 😉",
                      "Achha chal raha hai, lekin main tumhe jaanta hoon. Kal 'thoda tired hoon' wala din aane wala hai. Mat aane dena.",
                      "Pace achhi hai. Ab isko maintain karna, warna agle hafte main phir se taane maarunga. 😏"])
        plan = f"Plan: roz kam se kam {max(per_day, 1)} leads. Aaj ka quota pehle 2 ghante mein khatam karo, phir follow-ups."
    else:
        behind = g["gap"]
        far = g["level"] in ("red", "orange")
        mood = "far_behind" if far else "behind"
        if far:
            headline = pick([f"Boss, {n}/{t}. {days} din bache hain aur tum {behind} leads peeche ho. Yeh target hai ya tumhara mazaak? 🙃",
                             f"Boss, {month} aadha guzar gaya aur tum {n} pe atke ho. Itni speed se to main bhi so ke leads nikaal loon. 😴",
                             f"{left} leads baaki, sirf {days} din. Boss, target {t} tha, {t // 10} nahi. Ginti aati hai na? 😑",
                             f"Boss, {n} leads? Yeh target nahi, tumhari attendance lag rahi hai. Tum aaye, baithe, chale gaye. 🙄"])
            scold = pick([f"Is pace ({g['pace']}/din) pe month {g['projected']} pe khatam hoga, {t} pe nahi. Calculator bhi tum pe hans raha hai. 🧮",
                          f"Pichle 7 din mein {g['last_7_days']} leads. Boss, itni to meri ammi WhatsApp groups se nikaal leti hain. 😤",
                          "Sheet khol ke dekho: khaali din zyada, leads kam. Excuses ka column hota to tum topper hote.",
                          f"Target ke liye roz {per_day} chahiye aur tum {g['pace']} pe ho. Yeh 'hustle' nahi, yeh picnic hai. 🧺"])
        else:
            headline = pick([f"Boss, {n}/{t}. Sirf {behind} leads peeche ho. Itna sa farq bhi tum se cover nahi hota? 😏",
                             f"{n} leads, {days} din. Boss, door nahi ho, bas apni susti se door raho."])
            scold = pick(["Kal ka din dekh ke laga tum chhutti pe the. Aaj chhutti cancel. 😒",
                          f"Pace {g['pace']}/din, chahiye {per_day}/din. Farq chhota hai, lekin tumhari tarah roz bada hota ja raha hai."])
        if g["today"] == 0:
            tease = pick(["Aaj abhi tak ek bhi lead nahi. Sheet itni akeli hai ke usne mujhe 'hi' bhej diya. 😏",
                          "Aaj ka score: 0. Boss, zero bhi tumhe dekh ke sharma raha hai. ⏳",
                          "Upwork khula hai, sheet khuli hai, sirf tumhari aankhein band hain. Uth jao. 😄",
                          "Aaj 0 leads. Instagram pe kitni reels dekhi? Wahi number leads mein chahiye tha. 📱"])
        elif g["today"] >= per_day:
            tease = pick([f"Aaj {g['today']} ho gayin, aaj ka quota poora. Dekha? Jab dimaag lagate ho to ho jaata hai. Roz kyun nahi? 🤷",
                          f"Aaj {g['today']}/{per_day}. Theek hai, aaj maaf kiya. Pichle dinon ka hisaab abhi baaki hai. 😏",
                          f"Aaj ka kaam ho gaya, {g['today']} leads. Ab chai pe mat baith jaana, ek do extra nikaal lo to pichla gap bhare."])
        else:
            tease = pick([f"Aaj {g['today']} aayi hain. Taali bajaun? Chahiye {per_day} thi. Abhi khush hone ka haq nahi. 👏",
                          f"Aaj ki {g['today']} dekh li. Cute. Ab baqi {max(per_day - g['today'], 0)} bhi le aao, phir baat karenge.",
                          f"{g['today']} leads aur tum aise relax kar rahe ho jaise target hit ho gaya. Wapas kaam pe. 😑"])
        plan = (f"Chalo, roast khatam, ab calm ho ke plan pe chalo: roz {per_day} leads x {days} din = {per_day * days}, "
                f"jo {left} ke liye kaafi hai. Har 2 ghante mein {max(1, math.ceil(per_day / 4))} lead: "
                "pehle Upwork ki fresh posts, phir LinkedIn. Ek ek karke, ho jayega. Main saath hoon.")
        return {"mood": mood, "headline": headline, "lines": [scold, tease, plan]}
    return {"mood": mood, "headline": headline, "lines": [tease, plan]}


DAILY_CACHE = {}


def daily_brief(refresh=False, owner=None):
    """Yesterday's emails, today's follow-ups and what waits for this person. Mailbox counts are kept for the day.
    owner None is the owner (admin): their mailboxes, everyone's follow-ups waiting for a decision."""
    if owner is not None:
        return _staff_daily(refresh, owner)
    today = datetime.now().date()
    row = _db("SELECT daily_date, daily_json FROM followup_settings WHERE id = 1", fetch="one")
    cached = None
    if row and row["daily_date"] == today.isoformat() and not refresh:
        try:
            cached = json.loads(row["daily_json"])
        except ValueError:
            cached = None
    if cached is None:
        total, per_box, problems = _sent_on(today - timedelta(days=1))
        cached = {"yesterday_sent": total, "yesterday_by_mailbox": per_box, "problems": problems}
        _db("UPDATE followup_settings SET daily_date = ?, daily_json = ? WHERE id = 1", (today.isoformat(), json.dumps(cached)))
    start_local = datetime.combine(today, datetime.min.time()).astimezone()
    end_local = start_local + timedelta(days=1)
    yesterday_followups = _db("SELECT COUNT(*) AS n FROM followup_queue WHERE status = 'sent' AND sent_at >= ? AND sent_at < ?",
                              (_iso(start_local - timedelta(days=1)), _iso(start_local)), "one")["n"]
    due_today = [l for l in leads() if l["state"] in ("waiting", "due") and l["next_at"] and _parse(l["next_at"]) < end_local]
    waiting_followups = _db("SELECT COUNT(*) AS n FROM followup_queue WHERE status = 'waiting_approval'", fetch="one")["n"]
    approved_waiting = _db("SELECT COUNT(*) AS n FROM followup_queue WHERE status = 'approved'", fetch="one")["n"]
    try:
        waiting_agents = _db("SELECT COUNT(*) AS n FROM agent_approvals WHERE status = 'pending'", fetch="one")["n"]
    except Exception:
        waiting_agents = 0
    replied_yesterday = _db("SELECT COUNT(*) AS n FROM followup_leads WHERE replied_at >= ? AND replied_at < ?",
                            (_iso(start_local - timedelta(days=1)), _iso(start_local)), "one")["n"]
    return {"date": today.isoformat(), **cached, "yesterday_followups": yesterday_followups,
            "replied_yesterday": replied_yesterday, "due_today": len(due_today),
            "due_today_names": [l["name"] or l["company"] or l["email"] for l in due_today][:12],
            "waiting_followups": waiting_followups, "waiting_agents": waiting_agents,
            "waiting_total": waiting_followups + waiting_agents, "approved_waiting": approved_waiting,
            "agent_on": settings()["enabled"], "paused_until": settings()["paused_until"], "target": today_target(refresh=refresh), "goal": month_goal(refresh=refresh)}


def _staff_daily(refresh, owner):
    today = datetime.now().date()
    cached = DAILY_CACHE.get(owner)
    if refresh or not cached or cached.get("date") != today.isoformat():
        total, per_box, problems = _sent_on(today - timedelta(days=1), owner)
        cached = {"date": today.isoformat(), "yesterday_sent": total, "yesterday_by_mailbox": per_box, "problems": problems}
        DAILY_CACHE[owner] = cached
    start_local = datetime.combine(today, datetime.min.time()).astimezone()
    end_local = start_local + timedelta(days=1)
    span = (_iso(start_local - timedelta(days=1)), _iso(start_local))
    yesterday_followups = _db("""SELECT COUNT(*) AS n FROM followup_queue q JOIN followup_leads l ON l.id = q.lead_id
                                 WHERE l.owner_id = ? AND q.status = 'sent' AND q.sent_at >= ? AND q.sent_at < ?""",
                              (owner, *span), "one")["n"]
    due_today = [l for l in leads(owner=owner) if l["state"] in ("waiting", "due") and l["next_at"] and _parse(l["next_at"]) < end_local]
    waiting = _db("""SELECT COUNT(*) AS n FROM followup_queue q JOIN followup_leads l ON l.id = q.lead_id
                     WHERE l.owner_id = ? AND q.status = 'waiting_approval'""", (owner,), "one")["n"]
    approved = _db("""SELECT COUNT(*) AS n FROM followup_queue q JOIN followup_leads l ON l.id = q.lead_id
                      WHERE l.owner_id = ? AND q.status = 'approved'""", (owner,), "one")["n"]
    replied = _db("SELECT COUNT(*) AS n FROM followup_leads WHERE (owner_id = ? OR assigned_to = ?) AND replied_at >= ? AND replied_at < ?",
                  (owner, owner, *span), "one")["n"]
    return {**cached, "yesterday_followups": yesterday_followups, "replied_yesterday": replied,
            "due_today": len(due_today), "due_today_names": [l["name"] or l["company"] or l["email"] for l in due_today][:12],
            "waiting_followups": waiting, "waiting_agents": 0, "waiting_total": waiting, "approved_waiting": approved,
            "agent_on": settings()["enabled"], "paused_until": settings()["paused_until"], "target": today_target(refresh=refresh, owner=owner),
            "goal": month_goal(refresh=refresh, owner=owner)}


# ---------------------------------------------------------------- the agent

def _due(current):
    if not current["enabled"] and not current["paused_until"]:         # paused: replies are still read, nothing is sent
        return False
    last = _parse(current["last_run_at"])
    return not last or _now() - last >= timedelta(minutes=current["every_minutes"])


def schedule(force=False, actor_id=None):
    """Give Quill (the outreach writer) the follow-up round when it is due. Returns the task id or None."""
    end_pause()
    current = settings()
    if not force and not _due(current):
        return None
    writer = _db("SELECT id, skills_json FROM agents WHERE role_key = 'writer' AND archived_at IS NULL ORDER BY id LIMIT 1",
                 fetch="one")
    if not writer:
        return None
    _db("UPDATE followup_settings SET last_run_at = CURRENT_TIMESTAMP WHERE id = 1")
    open_task = _db("""SELECT id FROM agent_tasks WHERE tool_key = 'run_followups'
                       AND status IN ('backlog', 'todo', 'in_progress') LIMIT 1""", fetch="one")
    if open_task:
        return open_task["id"]
    skills = json.loads(writer["skills_json"] or "[]")
    if "run_followups" not in skills:
        skills.append("run_followups")
        _db("UPDATE agents SET skills_json = ? WHERE id = ?", (json.dumps(skills), writer["id"]))
    from app.services import agent_service
    connection = get_connection()
    try:
        with connection:
            task_id = agent_service.insert_task(
                connection, title="Follow up with leads who have not replied",
                description=("Read the Google Sheet, check each lead's thread in the owner's mailboxes and send "
                             "(or queue for approval) a follow-up where no reply came after the wait."),
                assignee_agent_id=writer["id"], tool_key="run_followups", tool_input={},
                created_by=f"user:{actor_id}" if actor_id else "followups")
            agent_service.request_wake(connection, writer["id"], "assignment")
            agent_service.record_activity(connection, "system", None, "task_created",
                                          "Follow-ups: Quill checks who needs a follow-up", task_id=task_id,
                                          agent_id=writer["id"])
    finally:
        connection.close()
    return task_id


APPS_SCRIPT = r"""// Harvey follow-ups: lets Harvey read this sheet and fill in its own columns
// ("Harvey status", "Follow-ups sent", "Last email", "Next follow-up"). Your other columns are never changed.
const HARVEY_KEY = "__HARVEY_KEY__";

function doGet(e) {
  if (e.parameter.key !== HARVEY_KEY) return reply({ error: "wrong key" });
  const sheet = pick(e.parameter.tab);
  const values = sheet.getDataRange().getDisplayValues();
  const top = headerRow(values);
  const headers = values[top - 1] || [];
  return reply({ sheet: sheet.getName(), header_row: top, headers: headers, rows: values.slice(top),
                 choices: listChoices(sheet, Math.max(sheet.getLastRow(), top) + 1, headers.length) });
}

// The sheet's own drop-downs (data validation lists) for one row, by column: {index: {values, strict}}.
function listChoices(sheet, row, width) {
  const out = {};
  if (!width) return out;
  let rules = sheet.getRange(row, 1, 1, width).getDataValidations()[0];
  if (!rules.some(function (r) { return r; }) && row - 1 > 1) rules = sheet.getRange(row - 1, 1, 1, width).getDataValidations()[0];
  rules.forEach(function (rule, i) {
    if (!rule) return;
    const type = rule.getCriteriaType();
    const args = rule.getCriteriaValues();
    let list = null;
    if (type == SpreadsheetApp.DataValidationCriteria.VALUE_IN_LIST) list = args[0];
    else if (type == SpreadsheetApp.DataValidationCriteria.VALUE_IN_RANGE) {
      list = [].concat.apply([], args[0].getDisplayValues()).filter(String);
    }
    if (list) out[i] = { values: list.map(String), strict: !rule.getAllowInvalid() };
  });
  return out;
}

// Write one row, cell by cell checked against the sheet's own drop-downs first; on any error nothing stays.
function writeRow(sheet, at, headers, values, onlyEmpty) {
  const choices = listChoices(sheet, at, headers.length);
  for (let i = 0; i < headers.length; i++) {
    const v = values[i];
    const c = choices[i];
    if (v && c && c.strict && c.values.indexOf(v) < 0) {
      return { error: headers[i] + ': "' + v + '" is not in the sheet\'s list (' + c.values.join(", ") + ")" };
    }
  }
  const range = sheet.getRange(at, 1, 1, headers.length);
  const before = range.getValues()[0];
  const next = before.map(function (old, i) { return values[i] && (!onlyEmpty || old === "") ? values[i] : old; });
  try {
    range.setValues([next]);
  } catch (err) {
    range.setValues([before]);
    return { error: String(err.message || err) };
  }
  return null;
}

// The row with the column names: the first of the top 10 rows that has an Email column (row 1 if none).
function headerRow(values) {
  for (let i = 0; i < Math.min(values.length, 10); i++) {
    if (values[i].some(function (cell) { return /e-?mail/i.test(cell); })) return i + 1;
  }
  return 1;
}

function doPost(e) {
  const body = JSON.parse(e.postData.contents);
  if (body.key !== HARVEY_KEY) return reply({ error: "wrong key" });
  const sheet = pick(body.tab);
  const width = Math.max(sheet.getLastColumn(), 1);
  const top = headerRow(sheet.getRange(1, 1, Math.min(Math.max(sheet.getLastRow(), 1), 10), width).getDisplayValues());
  const headers = sheet.getRange(top, 1, 1, width).getDisplayValues()[0];
  const allowed = ["Harvey status", "Follow-ups sent", "Last email", "Next follow-up"];
  let written = 0;
  // A new lead typed into Harvey: one row at the bottom, each value under its own heading.
  // Add choices to one column's own drop-down list; the values already there stay, in their order.
  if (body.extend_list) {
    const column = headers.indexOf(body.extend_list.header) + 1;
    if (column === 0) return reply({ error: "no such column" });
    const probe = sheet.getRange(Math.max(sheet.getLastRow(), top) + 1, column).getDataValidation() ||
                  sheet.getRange(Math.max(sheet.getLastRow(), top + 1), column).getDataValidation();
    if (!probe || probe.getCriteriaType() != SpreadsheetApp.DataValidationCriteria.VALUE_IN_LIST) return reply({ error: "that column has no list" });
    const now = probe.getCriteriaValues()[0].map(String);
    const lower = now.map(function (v) { return v.toLowerCase(); });
    const added = (body.extend_list.values || []).map(String).filter(function (v) { return v && lower.indexOf(v.toLowerCase()) < 0; });
    if (!added.length) return reply({ ok: true, values: now });
    const rule = probe.copy().requireValueInList(now.concat(added), probe.getCriteriaValues()[1] !== false).build();
    sheet.getRange(top + 1, column, sheet.getMaxRows() - top, 1).setDataValidation(rule);
    return reply({ ok: true, values: now.concat(added) });
  }
  // Edit one lead row: only the cells whose text changed are written (the owner's formats and dates stay),
  // and only if the row still holds the lead Harvey showed (rows may have moved in the sheet meanwhile).
  if (body.edit) {
    const at = Number(body.edit.row);
    if (!(at > top) || at > sheet.getLastRow()) return reply({ error: "bad row" });
    const range = sheet.getRange(at, 1, 1, headers.length);
    const shown = range.getDisplayValues()[0];
    const expect = body.edit.expect || {};
    for (const h in expect) {
      const i = headers.indexOf(h);
      if (i >= 0 && String(shown[i]).trim() !== String(expect[h]).trim()) return reply({ changed: true, header: h });
    }
    const given = body.edit.values || {};
    const choices = listChoices(sheet, at, headers.length);
    const before = range.getValues()[0];
    let changed = 0;
    const next = before.map(function (old, i) {
      const h = headers[i];
      if (!h || allowed.indexOf(h) >= 0 || !Object.prototype.hasOwnProperty.call(given, h)) return old;
      const v = String(given[h]);
      if (v.trim() === String(shown[i]).trim()) return old;
      changed++;
      return v;
    });
    for (let i = 0; i < headers.length; i++) {
      const v = next[i], c = choices[i];
      if (next[i] !== before[i] && v !== "" && c && c.strict && c.values.indexOf(String(v)) < 0) {
        return reply({ error: headers[i] + ': "' + v + '" is not in the sheet\'s list (' + c.values.join(", ") + ")" });
      }
    }
    if (changed) {
      try {
        range.setValues([next]);
      } catch (err) {
        range.setValues([before]);
        return reply({ error: String(err.message || err) });
      }
    }
    return reply({ ok: true, row: at, changed_cells: changed });
  }
  if (body.append || body.fill) {
    const given = body.append || body.fill.values || {};
    const row = headers.map(function (h) { return Object.prototype.hasOwnProperty.call(given, h) ? String(given[h]) : ""; });
    if (!row.some(String)) return reply({ error: "nothing to add" });
    const at = body.append ? Math.max(sheet.getLastRow(), top) + 1 : Number(body.fill.row);
    if (!(at > top)) return reply({ error: "bad row" });
    const failed = writeRow(sheet, at, headers, row, !body.append);
    if (failed) return reply(failed);
    return reply({ ok: true, row: at });
  }
  (body.updates || []).forEach(function (u) {
    if (allowed.indexOf(u.header) < 0 || !(u.row > top)) return;
    let column = headers.indexOf(u.header) + 1;
    if (column === 0) {
      column = sheet.getLastColumn() + 1;
      sheet.getRange(top, column).setValue(u.header);
      headers[column - 1] = u.header;
    }
    sheet.getRange(u.row, column).setValue(u.value);
    written++;
  });
  // Colour the rows Harvey followed up (green) or that replied (blue). Only white cells, or cells Harvey coloured
  // before, change: the owner's own colours stay.
  const palette = (body.palette || []).map(function (c) { return c.toLowerCase(); });
  const last = Math.max(headers.filter(String).length ? headers.length : 1, 1);
  (body.highlight || []).forEach(function (h) {
    if (!(h.row > top)) return;
    const range = sheet.getRange(h.row, 1, 1, last);
    const now = range.getBackgrounds()[0];
    const next = now.map(function (c) {
      const lower = String(c).toLowerCase();
      if (lower === "#ffffff" || lower === "white" || palette.indexOf(lower) >= 0) return h.colour || "#ffffff";
      return c;
    });
    range.setBackgrounds([next]);
  });
  return reply({ ok: true, written: written });
}

function pick(tab) {
  const book = SpreadsheetApp.getActiveSpreadsheet();
  return (tab && book.getSheetByName(tab)) || book.getSheets()[0];
}

function reply(data) {
  return ContentService.createTextOutput(JSON.stringify(data)).setMimeType(ContentService.MimeType.JSON);
}
"""
