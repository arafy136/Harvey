"""After the reply: meetings, the owner's price rules, proposals, and the checklist of a won client.

Nothing here writes to a client. A proposal becomes a PDF or text that the owner sends; prices come only from the owner's
own price list, and a proposal that breaks the owner's rules is not saved.
"""

import html
import json
import os
import re
import subprocess
import tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from app.services import followup_service as fu, onboarding_service as onboarding

FollowupError = fu.FollowupError
UNITS = {"project": "one-time", "month": "per month", "hour": "per hour"}
SERVICES = [("Business website", "project"), ("Online shop", "project"), ("Web application", "project"), ("Mobile app", "project"), ("Logo and branding", "project"),
            ("SEO", "month"), ("Social media", "month"), ("AI voice agent or automation", "project"), ("Website care and hosting", "month")]
CHECKLIST = ["Send the welcome email with the next steps", "Upfront payment received", "Kick-off call done", "Collect logo, photos and texts", "Get access to domain and hosting (client invites us; no passwords by email)",
             "Agree the scope and the deadline in writing", "Give the project to the team", "First version shown to the client", "Changes done", "Final payment received", "Go live and hand over", "Ask for a review"]
OUT = Path.home() / "Documents" / "Harvey proposals"


def create_deal_tables(cursor):
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS price_rules (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            business TEXT NOT NULL DEFAULT 'The Nova Tek',
            contact TEXT NOT NULL DEFAULT '',
            currency TEXT NOT NULL DEFAULT 'USD',
            max_discount REAL NOT NULL DEFAULT 10,
            upfront REAL NOT NULL DEFAULT 30,
            valid_days INTEGER NOT NULL DEFAULT 14,
            terms TEXT NOT NULL DEFAULT '',
            prices TEXT NOT NULL DEFAULT '[]',
            checklist TEXT NOT NULL DEFAULT ''
        )""")
    cursor.execute("INSERT OR IGNORE INTO price_rules (id, prices, checklist) VALUES (1, ?, ?)",
                   (json.dumps([{"service": s, "unit": u, "price": 0} for s, u in SERVICES]), "\n".join(CHECKLIST)))
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS proposals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            lead_id INTEGER,
            company TEXT NOT NULL DEFAULT '',
            person TEXT NOT NULL DEFAULT '',
            title TEXT NOT NULL DEFAULT '',
            intro TEXT NOT NULL DEFAULT '',
            items TEXT NOT NULL DEFAULT '[]',
            discount REAL NOT NULL DEFAULT 0,
            upfront REAL NOT NULL DEFAULT 0,
            currency TEXT NOT NULL DEFAULT 'USD',
            valid_until TEXT NOT NULL DEFAULT '',
            terms TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'draft',      -- draft, sent, accepted, declined
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""")
    if "pay_to" not in {row[1] for row in cursor.execute("PRAGMA table_info(price_rules)")}:
        cursor.execute("ALTER TABLE price_rules ADD COLUMN pay_to TEXT NOT NULL DEFAULT ''")      # how to pay, as the owner wants it on an invoice
    if "lead_id" not in {row[1] for row in cursor.execute("PRAGMA table_info(client_onboardings)")}:
        cursor.execute("ALTER TABLE client_onboardings ADD COLUMN lead_id INTEGER")
    cursor.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_onboardings_lead ON client_onboardings(lead_id) WHERE lead_id IS NOT NULL")


def _lead(lead_id):
    row = fu._db("SELECT * FROM followup_leads WHERE id = ?", (lead_id,), "one")
    if not row:
        raise FollowupError("Lead not found.")
    return dict(row)


def leads():
    """Every lead by name, for the pickers: the ones on the deal board first."""
    rows = [dict(r) for r in fu._db("SELECT id, company, name, email, stage, state FROM followup_leads ORDER BY company COLLATE NOCASE, email", (), "all")]
    out = [{"id": r["id"], "label": " · ".join(x for x in (r["company"], r["name"], r["email"]) if x), "company": r["company"], "name": r["name"], "email": r["email"], "stage": fu.lead_stage(r)} for r in rows]
    return sorted(out, key=lambda r: not r["stage"])


# ---------------------------------------------------------------- meetings

def meetings():
    rows = fu._db("""SELECT id, company, name, email, stage, state, next_meeting_at, next_meeting_note FROM followup_leads
                     WHERE next_meeting_at IS NOT NULL AND next_meeting_at != '' ORDER BY next_meeting_at""", (), "all")
    labels = dict(fu.STAGES)
    from app.services import calendar_service as calendar
    events = calendar.events()
    kept = {r["id"]: events.get(r["id"]) for r in rows}
    known = lambda r: kept[r["id"]] if kept[r["id"]] and calendar._moment(kept[r["id"]]["start"]) == fu._parse(r["next_meeting_at"]) else None
    names = {lead["id"]: lead["label"] for lead in leads()}
    left = [{"lead_id": i, "who": names.get(i, "A lead that is gone"), "start": e["start"]} for i, e in events.items()
            if calendar._moment(e["start"]) > datetime.now(timezone.utc) and not any(r["id"] == i and known(r) for r in rows)]
    return {"calendar": calendar.status(), "left": left, "meetings": [{"event": known(r), "lead_id": r["id"], "company": r["company"], "name": r["name"], "email": r["email"], "at": r["next_meeting_at"], "note": r["next_meeting_note"] or "",
                          "stage": labels.get(fu.lead_stage(dict(r)), "")} for r in rows], "leads": leads()}


def open_calendar(lead_id):
    """The meeting as a calendar file, opened with the calendar on this PC (Outlook). The owner saves it there."""
    lead = _lead(lead_id)
    if not lead["next_meeting_at"]:
        raise FollowupError("This lead has no meeting.")
    start = fu._parse(lead["next_meeting_at"])
    stamp = lambda t: t.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    clean = lambda t: re.sub(r"([\\;,])", r"\\\1", " ".join(str(t or "").split()))
    fold = lambda t: "\r\n ".join(re.findall(r".{1,60}", t))
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Harvey//Meetings//EN", "BEGIN:VEVENT", f"UID:lead-{lead_id}-{stamp(start)}@harvey.local", f"DTSTAMP:{stamp(datetime.now(timezone.utc))}",
             f"DTSTART:{stamp(start)}", f"DTEND:{stamp(start + timedelta(minutes=30))}", fold(f"SUMMARY:Call with {clean(lead['company'] or lead['name'] or lead['email'])}"),
             fold(f"DESCRIPTION:{clean(' · '.join(x for x in (lead['name'], lead['email'], lead['next_meeting_note']) if x))}"),
             "BEGIN:VALARM", "TRIGGER:-PT15M", "ACTION:DISPLAY", "DESCRIPTION:Meeting in 15 minutes", "END:VALARM", "END:VEVENT", "END:VCALENDAR", ""]
    path = Path(tempfile.gettempdir()) / f"harvey-meeting-{lead_id}.ics"
    path.write_bytes("\r\n".join(lines).encode("utf-8"))
    _open(path)


def _open(path):
    try:
        os.startfile(str(path))
    except (OSError, AttributeError):
        raise FollowupError(f"Windows could not open the file. It is saved here: {path}") from None


# ---------------------------------------------------------------- price rules

def rules():
    row = dict(fu._db("SELECT * FROM price_rules WHERE id = 1", (), "one"))
    return {**row, "prices": json.loads(row["prices"]), "checklist": [x for x in row["checklist"].split("\n") if x]}


def _money(value, what):
    try:
        value = round(float(value), 2)
    except (TypeError, ValueError):
        raise FollowupError(f"{what} must be a number.") from None
    if not 0 <= value <= 10_000_000:
        raise FollowupError(f"{what} must be between 0 and 10,000,000.")
    return value


def _percent(value, what):
    value = _money(value, what)
    if value > 100:
        raise FollowupError(f"{what} must be between 0 and 100 percent.")
    return value


def save_rules(values):
    prices = []
    for p in values["prices"]:
        service = " ".join(str(p.get("service") or "").split())[:80]
        if service:
            prices.append({"service": service, "unit": p.get("unit") if p.get("unit") in UNITS else "project", "price": _money(p.get("price") or 0, service)})
    if len({p["service"].lower() for p in prices}) < len(prices):
        raise FollowupError("The same service is in the list twice.")
    currency = str(values["currency"]).strip().upper()
    if not re.fullmatch(r"[A-Z]{3}", currency):
        raise FollowupError("Write the currency as three letters, for example USD.")
    if not 1 <= values["valid_days"] <= 365:
        raise FollowupError("A proposal can be valid for 1 to 365 days.")
    fu._db("""UPDATE price_rules SET business = ?, contact = ?, currency = ?, max_discount = ?, upfront = ?, valid_days = ?, terms = ?, pay_to = ?, prices = ?, checklist = ? WHERE id = 1""",
           (values["business"].strip()[:80] or "The Nova Tek", values["contact"].strip()[:200], currency, _percent(values["max_discount"], "The largest discount"), _percent(values["upfront"], "The upfront payment"),
            values["valid_days"], values["terms"].strip()[:4000], str(values.get("pay_to") or "").strip()[:2000], json.dumps(prices), "\n".join(" ".join(c.split())[:200] for c in values["checklist"] if c.strip())))
    return rules()


# ---------------------------------------------------------------- proposals

def totals(items, discount, upfront):
    """The money, counted here and nowhere else. The discount and the upfront payment are about the one-time work."""
    once = round(sum(i["price"] * i["qty"] for i in items if i["unit"] != "month"), 2)
    monthly = round(sum(i["price"] * i["qty"] for i in items if i["unit"] == "month"), 2)
    off = round(once * discount / 100, 2)
    total = round(once - off, 2)
    return {"once": once, "off": off, "total": total, "monthly": monthly, "upfront": round(total * upfront / 100, 2)}


def _check(items, discount, limits):
    """A lower price than the list is a discount too: together they may not pass the owner's limit."""
    listed = {p["service"].lower(): p["price"] for p in limits["prices"] if p["price"]}
    for item in items:
        full = max(listed.get(item["service"].lower(), 0), item["price"])
        asked = item["price"] * (1 if item["unit"] == "month" else 1 - discount / 100)
        if full and asked < full * (1 - limits["max_discount"] / 100) - 0.01:
            raise FollowupError(f"{item['service']}: {asked:,.2f} is {100 - asked / full * 100:.0f}% below your price of {full:,.2f}. Your limit is {limits['max_discount']:g}%. Change the price, or the limit under Prices and rules.")


def _view(row):
    row = dict(row)
    row["items"] = json.loads(row["items"])
    return {**row, "totals": totals(row["items"], row["discount"], row["upfront"]), "expired": row["status"] == "sent" and bool(row["valid_until"]) and row["valid_until"] < date.today().isoformat()}


def proposals():
    return {"proposals": [_view(r) for r in fu._db("SELECT * FROM proposals ORDER BY id DESC LIMIT 300", (), "all")], "rules": rules(), "units": UNITS, "leads": leads()}


def proposal(proposal_id):
    row = fu._db("SELECT * FROM proposals WHERE id = ?", (proposal_id,), "one")
    if not row:
        raise FollowupError("That proposal is gone.")
    return _view(row)


def save_proposal(values, proposal_id=None):
    limits, items = rules(), []
    if proposal_id and proposal(proposal_id)["status"] != "draft":
        raise FollowupError("Only a draft can be changed. Make a copy instead.")
    lead = _lead(values["lead_id"]) if values.get("lead_id") else {}
    for raw in values["items"]:
        service = " ".join(str(raw.get("service") or "").split())[:120]
        if not service:
            continue
        qty = _money(raw.get("qty") or 1, "The quantity")
        items.append({"service": service, "details": str(raw.get("details") or "").strip()[:1500], "unit": raw.get("unit") if raw.get("unit") in UNITS else "project",
                      "price": _money(raw.get("price") or 0, service), "qty": qty})
    company = " ".join(str(values.get("company") or lead.get("company") or "").split())[:160]
    if not company:
        raise FollowupError("Write the client's name.")
    if not items:
        raise FollowupError("Add at least one service.")
    if any(not i["price"] for i in items):
        raise FollowupError("Every service needs a price. Set your prices once under Prices and rules.")
    discount, upfront = _percent(values.get("discount") or 0, "The discount"), _percent(limits["upfront"] if values.get("upfront") is None else values["upfront"], "The upfront payment")
    _check(items, discount, limits)
    until = str(values.get("valid_until") or (date.today() + timedelta(days=limits["valid_days"])).isoformat())
    try:
        date.fromisoformat(until)
    except ValueError:
        raise FollowupError("Pick a valid date.") from None
    fields = {"lead_id": lead.get("id"), "company": company, "person": str(values.get("person") or lead.get("name") or "").strip()[:120], "title": str(values.get("title") or "").strip()[:160] or f"Proposal for {company}",
              "intro": str(values.get("intro") or "").strip()[:4000], "items": json.dumps(items, ensure_ascii=False), "discount": discount, "upfront": upfront, "currency": limits["currency"], "valid_until": until, "terms": limits["terms"]}
    if proposal_id:
        fu._db(f"UPDATE proposals SET {', '.join(f'{k} = ?' for k in fields)}, updated_at = CURRENT_TIMESTAMP WHERE id = ?", (*fields.values(), proposal_id))
    else:
        proposal_id = fu._db(f"INSERT INTO proposals ({', '.join(fields)}) VALUES ({', '.join('?' * len(fields))})", tuple(fields.values()))
    return proposal(proposal_id)


def set_status(proposal_id, status, by=None):
    """What happened with it, said by the owner. The deal board follows: sent, then won."""
    item = proposal(proposal_id)
    allowed = {"draft": ("sent",), "sent": ("accepted", "declined", "draft"), "declined": ("sent",), "accepted": ("sent",)}
    if status not in allowed[item["status"]]:
        raise FollowupError(f"A proposal that is {item['status']} cannot become {status}.")
    if item["lead_id"] and status in ("sent", "accepted"):
        fu.set_stage(item["lead_id"], "won" if status == "accepted" else "proposal", by=by)
    fu._db("UPDATE proposals SET status = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?", (status, proposal_id))
    if status == "accepted" and item["lead_id"]:
        start_client(item["lead_id"], item)
    return proposal(proposal_id)


def delete_proposal(proposal_id):
    if proposal(proposal_id)["status"] != "draft":
        raise FollowupError("Only a draft can be deleted.")
    fu._db("DELETE FROM proposals WHERE id = ?", (proposal_id,))


def _amount(item, value):
    return f"{'-' if value < 0 else ''}{item['currency']} {abs(value):,.2f}".replace(".00", "")


def as_text(proposal_id):
    """The proposal as plain text, for an email."""
    p, r = proposal(proposal_id), rules()
    t, money = p["totals"], lambda v: _amount(p, v)
    lines = [f"Hi {p['person'].split()[0]}," if p["person"] else "Hi,", "", p["intro"] or f"Here is our proposal for {p['company']}.", ""]
    for i in p["items"]:
        qty = f" x {i['qty']:g}" if i["qty"] != 1 else ""
        lines.append(f"- {i['service']}{qty}: {money(i['price'] * i['qty'])}{' per month' if i['unit'] == 'month' else ''}")
        lines += [f"  {d.strip()}" for d in i["details"].split("\n") if d.strip()]
    lines.append("")
    if t["off"]:
        lines.append(f"Discount ({p['discount']:g}%): -{money(t['off'])}")
    if t["once"]:
        lines.append(f"Total: {money(t['total'])}")
    if t["monthly"]:
        lines.append(f"Monthly: {money(t['monthly'])}")
    if t["upfront"]:
        lines.append(f"To start: {money(t['upfront'])} ({p['upfront']:g}%), the rest when the work is done.")
    lines.append(f"Valid until {date.fromisoformat(p['valid_until']).strftime('%d %B %Y')}.")
    if p["terms"]:
        lines += ["", p["terms"]]
    return "\n".join([*lines, "", r["business"], *([r["contact"]] if r["contact"] else [])])


def as_html(proposal_id):
    p, r = proposal(proposal_id), rules()
    e, t, money = (lambda v: html.escape(str(v)).replace("\n", "<br>")), p["totals"], lambda v: e(_amount(p, v))
    rows = "".join(f"<tr><td><b>{e(i['service'])}</b>{'<p>' + e(i['details']) + '</p>' if i['details'] else ''}</td><td>{i['qty']:g}</td><td>{money(i['price'])}<small>{UNITS[i['unit']]}</small></td><td>{money(i['price'] * i['qty'])}</td></tr>" for i in p["items"])
    sums = [("Subtotal", money(t["once"])), (f"Discount ({p['discount']:g}%)", "-" + money(t["off"]))] if t["off"] else []
    sums += [("Total", money(t["total"]))] if t["once"] else []
    sums += [("Monthly", money(t["monthly"]))] if t["monthly"] else []
    sums += [(f"To start ({p['upfront']:g}%)", money(t["upfront"]))] if t["upfront"] else []
    return page(p["title"], f"For {e(p['company'])}{', ' + e(p['person']) if p['person'] else ''}", r["contact"], p["intro"], rows, sums,
                f"<p>Valid until {date.fromisoformat(p['valid_until']).strftime('%d %B %Y')}.</p>" + (f'<div class="terms"><b>Terms</b><br>{e(p["terms"])}</div>' if p["terms"] else ""), r["business"])


STYLE = """
@page { size: A4; margin: 20mm 18mm } * { box-sizing: border-box } body { font: 11pt/1.5 "Segoe UI", Arial, sans-serif; color: #1d1d1f; margin: 0 }
header { display: flex; justify-content: space-between; border-bottom: 2px solid #0a63c9; padding-bottom: 10px } header b { font-size: 14pt } header div:last-child { text-align: right; color: #55555a; font-size: 9.5pt }
h1 { font-size: 21pt; margin: 26px 0 2px; line-height: 1.2 } .for { color: #55555a; margin: 0 0 20px } table { width: 100%; border-collapse: collapse; margin: 22px 0 }
th { text-align: left; font-size: 9pt; color: #55555a; border-bottom: 1px solid #c9c9ce; padding: 6px 8px } td { vertical-align: top; padding: 10px 8px; border-bottom: 1px solid #e6e6ea } tr { break-inside: avoid }
td p { margin: 3px 0 0; color: #55555a; font-size: 10pt } td small { display: block; color: #55555a } th:not(:first-child), td:not(:first-child) { text-align: right; white-space: nowrap }
dl { margin: 0 0 24px auto; width: 270px; break-inside: avoid } dl div { display: flex; justify-content: space-between; padding: 4px 8px } dt, dd { margin: 0 } dl .Total { font-weight: 700; font-size: 13pt }
.terms { font-size: 10pt; color: #3a3a3e; break-inside: avoid }"""


def page(title, under, contact, intro, rows, sums, after, business):
    """One printed page: proposals and invoices look the same. `under`, `rows`, `sums` and `after` are already escaped."""
    e = lambda v: html.escape(str(v)).replace("\n", "<br>")
    return f"""<!doctype html><html lang="en"><meta charset="utf-8"><title>{e(title)}</title><style>{STYLE}</style>
<header><div><b>{e(business)}</b></div><div>{e(contact)}</div></header><h1>{e(title)}</h1><p class="for">{under}</p>
{'<p>' + e(intro) + '</p>' if intro else ''}<table><thead><tr><th>Service</th><th>Qty</th><th>Price</th><th>Amount</th></tr></thead><tbody>{rows}</tbody></table>
<dl>{''.join(f'<div class="{label.split()[0]}"><dt>{e(label)}</dt><dd>{value}</dd></div>' for label, value in sums)}</dl>
{after}</html>"""


def _edge():
    for root in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles")):
        path = Path(root or "") / "Microsoft/Edge/Application/msedge.exe"
        if root and path.exists():
            return path
    raise FollowupError("Microsoft Edge was not found, and Harvey needs it to make the PDF. Copy the text instead.")


def save_pdf(proposal_id, show=True):
    p = proposal(proposal_id)
    return print_pdf(as_html(proposal_id), f"Proposal {proposal_id} - {p['company']}", show)


def print_pdf(text, name, show=True):
    """A PDF in Documents\\Harvey proposals, opened for the owner to look at."""
    OUT.mkdir(parents=True, exist_ok=True)
    target = OUT / f"{re.sub(r'[^\w -]', '', name).strip()[:90]}.pdf"
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        source, made = Path(folder) / "page.html", Path(folder) / "page.pdf"
        source.write_text(text, encoding="utf-8")
        try:
            subprocess.run([str(_edge()), "--headless", "--disable-gpu", "--no-first-run", f"--user-data-dir={folder}/profile", "--no-pdf-header-footer", f"--print-to-pdf={made}", source.as_uri()],
                           capture_output=True, timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.TimeoutExpired):
            pass
        if not made.exists():
            raise FollowupError("The PDF could not be made. Copy the text instead.")
        try:
            target.write_bytes(made.read_bytes())
        except OSError:
            raise FollowupError("The old PDF is open. Close it and try again.") from None
    if show:
        _open(target)
    return {"path": str(target)}


# ---------------------------------------------------------------- won clients

def start_client(lead_id, item=None):
    """The project of a won lead, with the owner's checklist. Asking twice changes nothing."""
    known = fu._db("SELECT id FROM client_onboardings WHERE lead_id = ?", (lead_id,), "one")
    if known:
        return known["id"]
    lead = _lead(lead_id)
    name = lead["company"] or lead["name"] or lead["email"]
    item = item or next((_view(r) for r in fu._db("SELECT * FROM proposals WHERE lead_id = ? AND status = 'accepted' ORDER BY id DESC LIMIT 1", (lead_id,), "all")), None)
    company = fu._db("INSERT INTO companies (name, source, status) VALUES (?, 'won lead', 'client')", (name,))
    project = onboarding.create_onboarding(company, item["title"] if item else f"Project for {name}", "\n".join(i["service"] for i in item["items"]) if item else None)
    fu._db("UPDATE client_onboardings SET lead_id = ? WHERE id = ?", (lead_id, project["id"]))
    for title in rules()["checklist"]:
        onboarding.create_onboarding_task(project["id"], title)
    return project["id"]


def clients():
    for row in fu._db("SELECT id FROM followup_leads WHERE stage = 'won' AND id NOT IN (SELECT lead_id FROM client_onboardings WHERE lead_id IS NOT NULL)", (), "all"):
        start_client(row["id"])
    rows = fu._db("""SELECT o.id, o.lead_id, o.project_name, o.service_scope, o.status, o.target_completion_date AS due, o.notes, c.name AS company, l.email, l.name AS person,
                       (SELECT COUNT(*) FROM onboarding_tasks t WHERE t.onboarding_id = o.id) AS tasks, (SELECT COUNT(*) FROM onboarding_tasks t WHERE t.onboarding_id = o.id AND t.status = 'completed') AS done
                     FROM client_onboardings o JOIN companies c ON c.id = o.company_id LEFT JOIN followup_leads l ON l.id = o.lead_id ORDER BY o.status = 'complete', o.id DESC""", (), "all")
    return {"clients": [dict(r) for r in rows], "leads": leads()}


def client(project_id):
    found = next((c for c in clients()["clients"] if c["id"] == project_id), None)
    if not found:
        raise FollowupError("That project is gone.")
    tasks = fu._db("SELECT id, title, status, due_date AS due FROM onboarding_tasks WHERE onboarding_id = ? ORDER BY id", (project_id,), "all")
    return {**found, "checklist": [dict(t) for t in tasks]}


def update_client(project_id, status=None, due=None, notes=None, project_name=None):
    client(project_id)
    values = {}
    if status is not None:
        if status not in onboarding.VALID_ONBOARDING_STATUSES:
            raise FollowupError("Unknown project status.")
        values["status"] = status
    if due is not None:
        if due and not re.fullmatch(r"\d{4}-\d\d-\d\d", due):
            raise FollowupError("Pick a valid date.")
        values["target_completion_date"] = due or None
    if notes is not None:
        values["notes"] = notes.strip()[:10000] or None
    if project_name is not None:
        if not project_name.strip():
            raise FollowupError("The project needs a name.")
        values["project_name"] = project_name.strip()[:255]
    if values:
        fu._db(f"UPDATE client_onboardings SET {', '.join(f'{k} = ?' for k in values)}, updated_at = CURRENT_TIMESTAMP WHERE id = ?", (*values.values(), project_id))
    return client(project_id)
