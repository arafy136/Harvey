"""First emails that go out by themselves: a set number a day from each mailbox the owner chose, spread over the hours they
set. Only leads that pass every check below are taken, best score first; all others wait for the owner's own click.
first_email_service.send() makes its own checks again (do-not-contact list, Sent folders, signature) for each one.
"""

import asyncio
import json
import logging
import random
import re
import threading
from datetime import datetime, timedelta

from app.services import first_email_service as first, followup_service as fu, web_checks

FollowupError = fu.FollowupError
LOCK = threading.Lock()
MIN_GAP, MAX_GAP = 3, 45                                    # minutes between two emails of one mailbox
MAX_BOUNCES, MAX_FAILS = 3, 3
GLUED = re.compile(r"^(?:\d{3}[-.]?)?\d{3}[-.]\d{4}|^(?:e-?mail|phone|tel)(?=(?:info|hello|hi|contact|sales|admin|office)@)", re.I)
NOT_OWNER = re.compile(r"^(?:careers?|jobs?|hr|hiring|recruit\w*|compliance|privacy|legal|billing|accounts?|payroll|press|media|events?|donat\w*|volunteer\w*|no-?reply|webmaster|abuse|postmaster)@", re.I)


def create_auto_send_tables(cursor):
    cursor.execute("""CREATE TABLE IF NOT EXISTS auto_send (id INTEGER PRIMARY KEY CHECK (id = 1), enabled INTEGER NOT NULL DEFAULT 0,
        mailboxes TEXT NOT NULL DEFAULT '[]', low INTEGER NOT NULL DEFAULT 15, high INTEGER NOT NULL DEFAULT 20,
        from_hour INTEGER NOT NULL DEFAULT 18, to_hour INTEGER NOT NULL DEFAULT 2)""")
    cursor.execute("INSERT OR IGNORE INTO auto_send (id) VALUES (1)")
    cursor.execute("""CREATE TABLE IF NOT EXISTS auto_send_days (day TEXT NOT NULL, mailbox_id INTEGER NOT NULL, target INTEGER NOT NULL,
        next_at TEXT NOT NULL, fails INTEGER NOT NULL DEFAULT 0, note TEXT NOT NULL DEFAULT '', PRIMARY KEY (day, mailbox_id))""")


# ---------------------------------------------------------------- settings and hours

def settings():
    row = dict(fu._db("SELECT * FROM auto_send WHERE id = 1", (), "one"))
    return {**row, "enabled": bool(row["enabled"]), "mailboxes": json.loads(row["mailboxes"])}


def update(enabled=None, mailboxes=None, low=None, high=None, from_hour=None, to_hour=None):
    now = settings()
    new = {k: now[k] if v is None else v for k, v in {"enabled": enabled, "mailboxes": mailboxes, "low": low, "high": high, "from_hour": from_hour, "to_hour": to_hour}.items()}
    if not 1 <= new["low"] <= new["high"] <= 50:
        raise FollowupError("Use 1 to 50 emails a day, with the smaller number first.")
    if not all(0 <= new[k] <= 23 for k in ("from_hour", "to_hour")) or new["from_hour"] == new["to_hour"]:
        raise FollowupError("Choose two different hours.")
    own = {b["id"] for b in fu._mailbox_rows(None)}
    new["mailboxes"] = list(dict.fromkeys(int(m) for m in new["mailboxes"]))
    if not set(new["mailboxes"]) <= own:
        raise FollowupError("Choose from your own mailboxes.")
    if new["enabled"] and not new["mailboxes"]:
        raise FollowupError("Choose at least one mailbox.")
    fu._db("UPDATE auto_send SET enabled = ?, mailboxes = ?, low = ?, high = ?, from_hour = ?, to_hour = ? WHERE id = 1",
           (int(new["enabled"]), json.dumps(new["mailboxes"]), new["low"], new["high"], new["from_hour"], new["to_hour"]))
    if (new["low"], new["high"]) != (now["low"], now["high"]):
        for row in fu._db("SELECT day, mailbox_id, target FROM auto_send_days WHERE day >= ?", (_window(new)[0].date().isoformat(),), "all"):
            fu._db("UPDATE auto_send_days SET target = ? WHERE day = ? AND mailbox_id = ?", (min(max(row["target"], new["low"]), new["high"]), row["day"], row["mailbox_id"]))
    return settings()


def _window(now, clock=None):
    """(start, end) of the sending hours that are on, or else the next ones. They may run past midnight, on this PC's clock."""
    clock = clock or datetime.now()
    hours = (now["to_hour"] - now["from_hour"]) % 24
    start = clock.replace(hour=now["from_hour"], minute=0, second=0, microsecond=0) - timedelta(days=1)
    while start + timedelta(hours=hours) <= clock:
        start += timedelta(days=1)
    return start, start + timedelta(hours=hours)


def _utc(local):
    return fu._iso(local.astimezone())


def _sent(box_id, end):
    """First emails this mailbox sent in the day that ends with these hours, the owner's own clicks included."""
    return fu._db("SELECT COUNT(*) AS n FROM first_emails WHERE mailbox_id = ? AND status = 'sent' AND sent_at >= ?",
                  (box_id, _utc(end - timedelta(hours=24))), "one")["n"]


# ---------------------------------------------------------------- who may be emailed without the owner looking

def _reason(row, scored, mark, emailed_hosts):
    """Why this draft waits for the owner, or '' when every check is good."""
    address, host = row["to_email"], row["to_email"].split("@")[-1]
    if row["error"]:
        return "the last try had a problem"
    if row["hold"]:
        return "you kept it back"
    if row["note"]:
        return "it has a note for you to check"
    if GLUED.search(address):
        return "the address looks misread"
    if NOT_OWNER.search(address):
        return "the address belongs to a department, not to the owner"
    if not scored:
        return "it has no lead score"
    if scored["score"] <= mark:
        return f"its score is {scored['score']}"
    data = json.loads(scored["data"] or "{}")
    look, business = data.get("look") or {}, (data.get("found") or {}).get("business") or {}
    mail = next((e for e in look.get("emails", []) if e["address"] == address), None)
    points = next((p[1] for p in (data.get("result") or {}).get("parts", []) if p[0] == "Email" and str(p[3]).startswith(address + ":")), 0)
    if points < 25 and not (mail and (mail["seen"] or mail["own"])):       # 25: the decision maker's own confirmed address
        return "the address is not on their website"
    if mail and not mail["works"]:
        return "the address was not confirmed to receive email"
    if not look.get("name_fits"):
        return "the website does not show the company's name"
    if business.get("kind") not in ("local_business", "online_shop"):
        return "it is not a clear independent business"
    if business.get("same") is not True:
        return "the website was not confirmed as theirs"
    if business.get("open") is False:
        return "it may be closed"
    if host not in fu.FREE_MAIL and host in emailed_hosts:
        return "someone at this company was already emailed"
    return ""


def waiting():
    """The owner's unsent drafts, best score first, each with the reason it is not sent by itself ('' = it will be)."""
    from app.services import lead_scoring_line
    mark, scores = lead_scoring_line.state()["pass_mark"], {}
    for s in fu._db("SELECT lead_id, email, score, data FROM scored_leads WHERE status = 'done' ORDER BY id", (), "all"):
        scores[s["lead_id"]] = scores[s["email"]] = s
    hosts = {a.split("@")[-1] for r in fu._db("SELECT email, other_emails FROM followup_leads WHERE first_sent_at IS NOT NULL", (), "all") for a in fu._addresses(dict(r))}
    out = []
    for row in fu._db("""SELECT d.id, d.lead_id, d.to_email, d.error, d.hold, d.note, l.company FROM first_emails d JOIN followup_leads l ON l.id = d.lead_id
                         WHERE d.status = 'draft' AND l.owner_id IS NULL AND l.first_sent_at IS NULL AND l.state NOT IN ('stopped', 'replied')""", (), "all"):
        scored = scores.get(row["lead_id"]) or scores.get(row["to_email"])
        out.append({**dict(row), "score": scored["score"] if scored else 0, "reason": _reason(row, scored, mark, hosts)})
    return sorted(out, key=lambda r: (-r["score"], r["id"]))


# ---------------------------------------------------------------- sending

def _bounces(box_id):
    return fu._db("SELECT COUNT(*) AS n FROM followup_leads WHERE mailbox_id = ? AND stop_reason = 'bounce' AND first_sent_at >= ?",
                  (box_id, fu._iso(fu._now() - timedelta(days=7))), "one")["n"]


def tick():
    """Called every minute: at most one email from each mailbox, when its turn has come. Returns the drafts sent."""
    now = settings()
    clock = datetime.now()
    start, end = _window(now, clock)
    if not now["enabled"] or clock < start or not LOCK.acquire(blocking=False):
        return []
    try:
        sent = []
        for box in [dict(b) for b in fu._mailbox_rows(None) if b["id"] in now["mailboxes"]]:
            done = _turn(box, now, start, end)
            if done:
                sent.append(done)
        return sent
    finally:
        LOCK.release()


def _turn(box, now, start, end):
    day = start.date().isoformat()
    fu._db("INSERT OR IGNORE INTO auto_send_days (day, mailbox_id, target, next_at) VALUES (?, ?, ?, ?)",
           (day, box["id"], random.randint(now["low"], now["high"]), fu._iso(fu._now() + timedelta(seconds=random.randint(0, 240)))))
    plan = fu._db("SELECT * FROM auto_send_days WHERE day = ? AND mailbox_id = ?", (day, box["id"]), "one")
    count = _sent(box["id"], end)

    def later(minutes, note="", fails=plan["fails"]):
        fu._db("UPDATE auto_send_days SET next_at = ?, note = ?, fails = ? WHERE day = ? AND mailbox_id = ?",
               (fu._iso(fu._now() + timedelta(minutes=minutes)), note[:300], fails, day, box["id"]))
    if count >= plan["target"] or plan["fails"] >= MAX_FAILS or plan["next_at"] > fu._iso(fu._now()):
        return None
    if _bounces(box["id"]) >= MAX_BOUNCES:
        return later(60, f"Stopped: {MAX_BOUNCES} or more emails came back in the last 7 days. More now could harm this mailbox.")
    lead = next((r for r in waiting() if not r["reason"]), None)
    if not lead:
        return later(30, "No checked lead is left. New ones come with the next search.")

    def set_aside(text):
        fu._db("UPDATE first_emails SET error = ? WHERE id = ? AND status = 'draft' AND error = ''", (text[:400], lead["id"]))
    setup = web_checks.mail_setup(lead["to_email"].split("@")[1])
    if setup["checked"] and not setup["accepts_email"]:
        return set_aside(f"{lead['to_email']} cannot receive email.")
    try:
        first.send(lead["id"], box["id"])
    except FollowupError as error:
        text = str(error)
        if text.startswith(box["address"]):                  # the mailbox or the internet, not the lead: it keeps its place
            fu._db("UPDATE first_emails SET error = '' WHERE id = ? AND error = ?", (lead["id"], text[:400]))
            return later(30, text)
        set_aside(text)
        if text.startswith("Sending to "):
            stop = plan["fails"] + 1 >= MAX_FAILS
            return later(30, ("Stopped for today after several failures. " if stop else "") + text, plan["fails"] + 1)
        return None                                          # only this lead: the next one goes in a minute
    left = plan["target"] - count - 1
    minutes = (end - datetime.now()).total_seconds() / 60 / max(left, 1)
    later(min(max(minutes * random.uniform(.6, 1), MIN_GAP), MAX_GAP), "", 0)
    return lead["id"]


def overview():
    """The panel on the First emails page."""
    now = settings()
    clock = datetime.now()
    start, end = _window(now, clock)
    plans = {p["mailbox_id"]: p for p in fu._db("SELECT * FROM auto_send_days WHERE day = ?", (start.date().isoformat(),), "all")}
    rows = waiting()
    boxes = [{"id": b["id"], "address": b["address"], "name": b["sender_name"], "on": b["id"] in now["mailboxes"], "sent": _sent(b["id"], end),
              "target": plans[b["id"]]["target"] if b["id"] in plans else None, "next_at": plans[b["id"]]["next_at"] if b["id"] in plans else None,
              "note": plans[b["id"]]["note"] if b["id"] in plans else ""} for b in fu._mailbox_rows(None)]
    return {**now, "boxes": boxes, "open_now": clock >= start, "ready": sum(not r["reason"] for r in rows), "held": sum(bool(r["reason"]) for r in rows),
            "reasons": {r["id"]: r["reason"] for r in rows}}


async def run_loop():
    while True:
        try:
            await asyncio.to_thread(tick)
        except asyncio.CancelledError:
            raise
        except Exception:
            logging.getLogger(__name__).exception("Automatic first emails failed")
        await asyncio.sleep(60)
