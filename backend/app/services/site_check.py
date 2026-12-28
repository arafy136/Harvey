"""Checking one lead on the owner's own computer: Harvey opens its website in Harvey's Chrome, on a computer and at phone
size, and writes down what it really sees. No AI, nothing is typed, sent or submitted on the website.
"""

import json
import re
import time

from app.services import followup_service as fu, site_reader, web_checks

FollowupError = fu.FollowupError


def create_prospect_tables(cursor):
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS lead_checks (
            lead_id INTEGER PRIMARY KEY,
            data TEXT NOT NULL,
            shot BLOB,                                      -- the website at phone size
            at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""")


def _lead(lead_id):
    row = fu._db("SELECT id, company, name, email, other_emails, details, summary FROM followup_leads WHERE id = ? AND owner_id IS NULL", (lead_id,), "one")
    if not row:
        raise FollowupError("That lead is not in your list.")
    return dict(row)


def website(lead_id):
    """The lead's website: from its first email's research, its scoring, its details, or its own email address."""
    from app.services import lead_hunter_service as hunter
    lead = _lead(lead_id)
    row = fu._db("SELECT research FROM first_emails WHERE lead_id = ?", (lead_id,), "one")
    found = [str(json.loads(row["research"] or "{}").get("site") or "")] if row else []
    row = fu._db("SELECT asked FROM scored_leads WHERE lead_id = ?", (lead_id,), "one")
    found += [str(json.loads(row["asked"] or "{}").get("website") or "")] if row else []
    found += re.findall(r"(?:https?://|www\.)[^\s|,;\"'<>]+", f"{lead['details']} {lead['summary']}")
    found += [d for d in (lead["email"].split("@")[-1],) if "." in d and d not in hunter.WEBMAIL and d != fu.NO_EMAIL.strip("@")]
    for site in found:
        host = web_checks.domain_of(site) if site else ""
        if host and not any(s in host for s in web_checks.SOCIAL_HOSTS):
            return site if "://" in site else "https://" + site
    return ""


def start(lead_id, user_id):
    """Put the check in line for the computer. Returns the task."""
    from app.services import operator_agent as op
    lead, site = _lead(lead_id), website(lead_id)
    if not site:
        raise FollowupError(f"Harvey knows no website of {lead['company'] or lead['email']}. Add it to the lead first.")
    running = op._db("SELECT id FROM operator_tasks WHERE prompt LIKE ? AND status IN ('queued', 'running')", (f"%#lead {lead_id}",), "one")
    return op.get_task(running["id"]) if running else op.create_task(f"Check {lead['company'] or lead['email']} on their website #lead {lead_id}", user_id)


LOOK = """() => {
  const seen = (e) => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const images = [...document.images], nav = performance.getEntriesByType('navigation')[0] || {};
  return {
    wide: document.documentElement.scrollWidth, view: window.innerWidth,
    broken: images.filter((i) => i.complete && !i.naturalWidth && i.loading !== 'lazy' && /^https?:/.test(i.currentSrc) && !/\\.svg/i.test(i.currentSrc) && seen(i) && i.getBoundingClientRect().width > 40).length, images: images.length,
    seconds: Math.round((nav.domContentLoadedEventEnd || 0) / 100) / 10,
    call: [...document.querySelectorAll('a[href^="tel:"]')].some(seen),
    form: [...document.forms].some((f) => f.querySelector('textarea, input[type=email]')),
    book: [...document.querySelectorAll('a, button')].filter(seen).map((e) => (e.innerText || '').trim()).find((t) => /\\b(book|order|reserve|appointment|quote|schedule)\\b/i.test(t) && t.length < 40) || '',
    tiny: [...document.querySelectorAll('p, li')].filter(seen).filter((e) => parseFloat(getComputedStyle(e).fontSize) < 12).length,
    text: (document.body.innerText || '').slice(0, 6000), title: document.title.slice(0, 200), url: location.href };
}"""


def visit(page, site):
    """What the website looks like at both sizes. Returns (wide, phone, picture of the phone view)."""
    from playwright.sync_api import Error as PlaywrightError
    out = []
    for size in ({"width": 1366, "height": 850}, {"width": 390, "height": 844}):
        page.set_viewport_size(size)
        try:
            page.goto(site, wait_until="load", timeout=45000)
        except PlaywrightError as error:
            if not out and "Timeout" not in str(error):
                raise FollowupError(f"The website did not open: {str(error).splitlines()[0][:160]}") from None
        time.sleep(1.5)
        out.append(page.evaluate(LOOK))
    return out[0], out[1], page.screenshot(type="jpeg", quality=60)


def findings(wide, phone):
    """[good or bad, sentence] about what a visitor meets. Only things that were measured."""
    out = []
    add = lambda good, text: out.append(["good" if good else "bad", text])
    if phone["wide"] > phone["view"] + 20:
        add(False, "On a phone the page is wider than the screen, so visitors must drag it sideways.")
    if phone["tiny"] >= 5:
        add(False, "On a phone much of the text is very small.")
    add(phone["call"], "On a phone the number can be tapped to call." if phone["call"] else "On a phone there is no number to tap and call.")
    if wide["broken"]:
        add(False, f"{wide['broken']} of {wide['images']} pictures do not load.")
    if wide["seconds"] >= 4:
        add(False, f"The homepage took {wide['seconds']:g} seconds to open here.")
    if wide["book"]:
        add(True, f"The homepage has a button that says \"{wide['book']}\".")
    elif not wide["form"]:
        add(False, "The homepage has no form and no button to book, order or ask for a quote.")
    return out


def run(browser, task_id, lead_id):
    """The whole check, on the worker's thread. Returns a readable summary."""
    lead, site = _lead(lead_id), website(lead_id)
    company = lead["company"] or web_checks.domain_of(site)
    wide, phone, shot = browser.look_at(lambda page: visit(page, site))
    try:
        crawl = web_checks.crawl_site(site)
    except (web_checks.CheckError, ValueError):             # some websites open only in a real browser
        crawl = {"pages": [{"url": wide["url"], "title": wide["title"], "text": wide["text"]}], "emails": sorted(set(re.findall(r"[\w.+-]+@[\w-]+\.[\w.]*\w", wide["text"]))), "phones": [], "socials": {}}
    people = site_reader.people(crawl["pages"], company)
    data = {"site": wide["url"], "title": wide["title"], "found": findings(wide, phone), "people": [{"name": p["name"], "title": p["title"], "page": p["sources"][0]} for p in people],
            "emails": crawl["emails"][:5], "phones": crawl["phones"][:3], "socials": crawl["socials"], "kind": site_reader.business(crawl["pages"])["kind"], "task": task_id}
    fu._db("INSERT OR REPLACE INTO lead_checks (lead_id, data, shot, at) VALUES (?, ?, ?, CURRENT_TIMESTAMP)", (lead_id, json.dumps(data, ensure_ascii=False), shot))
    lines = [f"{company}: {data['site']}", "Runs it: " + (", ".join(f"{p['name']} ({p['title']})" for p in people) or "no name on the website")]
    lines += [f"Email: {', '.join(data['emails'])}" if data["emails"] else "No email address on the website", *[f"{'+' if good == 'good' else '-'} {text}" for good, text in data["found"]]]
    return "\n".join(lines)


def _shape(row):
    return {"lead_id": row["lead_id"], "company": row["company"] or row["email"], "at": row["at"], **json.loads(row["data"])}


def recent(limit=6):
    return [_shape(r) for r in fu._db("SELECT c.lead_id, c.data, c.at, l.company, l.email FROM lead_checks c JOIN followup_leads l ON l.id = c.lead_id ORDER BY c.at DESC LIMIT ?", (limit,), "all")]


def check_of(lead_id):
    row = fu._db("SELECT c.lead_id, c.data, c.at, l.company, l.email FROM lead_checks c JOIN followup_leads l ON l.id = c.lead_id WHERE c.lead_id = ?", (lead_id,), "one")
    return _shape(row) if row else None


def picture(lead_id):
    row = fu._db("SELECT shot FROM lead_checks WHERE lead_id = ?", (lead_id,), "one")
    if not row or not row["shot"]:
        raise FollowupError("There is no picture of this website.")
    return row["shot"]


def facts(lead_id):
    """For a drafted answer: what was seen on their website, or nothing."""
    check = check_of(lead_id) if lead_id else None
    return {"seen_on": check["at"][:10], "website": check["site"], "found": [text for _, text in check["found"]]} if check else None


def suggest(limit=5):
    """Leads worth a look first: they wrote back or have a meeting, and were not checked in the last month."""
    rows = fu._db("""SELECT id, company, name, email, replied_at, next_meeting_at FROM followup_leads
                     WHERE owner_id IS NULL AND (replied_at IS NOT NULL OR next_meeting_at > datetime('now')) AND COALESCE(stage, '') NOT IN ('won', 'lost')
                       AND id NOT IN (SELECT lead_id FROM lead_checks WHERE at > datetime('now', '-30 days'))
                     ORDER BY (next_meeting_at IS NULL OR next_meeting_at <= datetime('now')), next_meeting_at, replied_at DESC LIMIT 40""", (), "all")
    out = [{"id": r["id"], "company": r["company"] or r["name"] or r["email"], "why": "Meeting is planned" if r["next_meeting_at"] and r["next_meeting_at"] > fu._iso(fu._now()) else "Wrote back"} for r in rows if website(r["id"])]
    return out[:limit]
