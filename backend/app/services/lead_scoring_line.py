"""Lead scoring: the owner uploads a file of companies (500 and more a day); Harvey researches each one, scores it 0-100 and
prepares a first email only for those that reach the pass mark (75 or more).

1. Quick check, for every lead, without any AI: its website, the website's problems, and whether its email can receive mail.
2. Deep search (Codex, on the owner's ChatGPT plan), only for leads that can still get above the mark: who owns it, what kind
   of business it is, and whether it is active.
3. The score is counted here, from what was found. The AI never gives a score.
Above the mark: the lead goes into the owner's sheet with a drafted first email. Sending stays the owner's click.
"""

import csv
import io
import json
import re
import socket
import threading
import time
import urllib.parse
import xml.etree.ElementTree as ElementTree
import zipfile
from datetime import datetime

from app.services import decision_maker_service as makers, first_email_service as first, followup_service as fu, web_checks
from app.services import lead_hunter_service as hunter

FollowupError = fu.FollowupError
QUICK_WORKERS, DEEP_WORKERS = 12, 4
MAX_ROWS, MAX_BYTES = 5000, 10_000_000
FOUND = "Found by Harvey"                                   # the file name of leads that lead_finder brought
WORKING = ("queued", "checking", "deep", "searching", "saving")

LOCK, SAVE = threading.Lock(), threading.Lock()
LIVE = {"quick": 0, "deep": 0}
PAUSE = {"until": 0.0, "why": "", "timer": None}

FIELDS = {"company": r"^(company|business)( ?name)?$|^company|^name of business|^organi[sz]ation|^business",
          "name": r"contact ?(name|person)|client ?name|^owner|^full ?name$|^name$|decision", "role": r"^(role|title|job ?title|position)$",
          "email": r"e-?mail", "phone": r"^(?!.*name).*(phone|mobile|contact ?no|whats ?app|^contact$|cell)",
          "website": r"web ?site|^domain$|^url$|^web$", "niche": r"niche|industry|category", "city": r"^city$|^location$|^town$",
          "state": r"^state$|^region$|^province$", "country": r"^country$", "linkedin": r"linked ?in", "facebook": r"facebook",
          "instagram": r"instagram", "block": r"do ?not ?contact"}


def create_scoring_tables(cursor):
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS scored_leads (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            day TEXT NOT NULL,
            file TEXT NOT NULL DEFAULT '',
            company TEXT NOT NULL DEFAULT '',
            email TEXT NOT NULL DEFAULT '',
            domain TEXT NOT NULL DEFAULT '',
            asked TEXT NOT NULL DEFAULT '{}',
            status TEXT NOT NULL DEFAULT 'queued',
            step TEXT NOT NULL DEFAULT '',
            note TEXT NOT NULL DEFAULT '',
            score INTEGER NOT NULL DEFAULT 0,
            tries INTEGER NOT NULL DEFAULT 0,
            data TEXT NOT NULL DEFAULT '{}',
            lead_id INTEGER,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_scored_leads_status ON scored_leads(status, score)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_scored_leads_email ON scored_leads(email)")
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS scoring_state (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            stopped INTEGER NOT NULL DEFAULT 0,
            pass_mark INTEGER NOT NULL DEFAULT 74,  -- a score above this passes: 74 means 75 or more
            daily_goal INTEGER NOT NULL DEFAULT 500
        )""")
    cursor.execute("INSERT OR IGNORE INTO scoring_state (id) VALUES (1)")


def state():
    return dict(fu._db("SELECT * FROM scoring_state WHERE id = 1", (), "one"))


# ---------------------------------------------------------------- the uploaded file

def _xlsx(data):
    space = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    try:
        book = zipfile.ZipFile(io.BytesIO(data))
        if sum(i.file_size for i in book.infolist()) > 120_000_000:
            raise FollowupError("That Excel file is too large.")
        names = book.namelist()
        shared = []
        if "xl/sharedStrings.xml" in names:
            shared = ["".join(t.text or "" for t in s.iter(space + "t")) for s in ElementTree.fromstring(book.read("xl/sharedStrings.xml"))]
        sheets = sorted((n for n in names if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n)), key=lambda n: int(re.search(r"\d+", n).group()))
        rows = []
        for row in ElementTree.fromstring(book.read(sheets[0])).iter(space + "row"):
            cells = {}
            for place, cell in enumerate(row.iter(space + "c")):
                letters = re.match(r"[A-Z]+", cell.get("r") or "")
                at = place
                if letters:
                    at = 0
                    for letter in letters.group():
                        at = at * 26 + ord(letter) - 64
                    at -= 1
                value = cell.find(space + "v")
                text = value.text if value is not None and value.text else "".join(t.text or "" for t in cell.iter(space + "t"))
                cells[at] = shared[int(text)] if cell.get("t") == "s" and text else text
            if cells and max(cells) < 500:
                rows.append([cells.get(i, "") for i in range(max(cells) + 1)])
        return rows
    except (zipfile.BadZipFile, ElementTree.ParseError, IndexError, KeyError, ValueError) as error:
        if isinstance(error, FollowupError):
            raise
        raise FollowupError("Harvey could not read that Excel file. Save it as CSV and try again.") from None


def read_file(name, data):
    """The companies in a CSV or Excel file, by their own headings."""
    if len(data) > MAX_BYTES:
        raise FollowupError("That file is too large (10 MB at most).")
    if data[:2] == b"PK":
        rows = _xlsx(data)
    elif str(name).lower().endswith(".xls"):
        raise FollowupError("This is the old Excel format. Save it as .xlsx or CSV and try again.")
    else:
        for code in ("utf-8-sig", "cp1252", "latin-1"):
            try:
                text = data.decode("utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else code)
                break
            except UnicodeDecodeError:
                continue
        lines = text.splitlines()
        head = "\n".join(lines[:5])                         # a title line may have no separators
        try:
            rows = list(csv.reader(io.StringIO(text, newline=""), delimiter=max(",;\t|", key=head.count)))
        except csv.Error:
            raise FollowupError("Harvey could not read that CSV file.") from None
    rows = [[" ".join(str(c or "").split())[:500] for c in row] for row in rows if any(str(c or "").strip() for c in row)]
    if not rows:
        raise FollowupError("That file is empty.")
    columns, best = {}, -1
    for index, row in enumerate(rows[:10]):                  # a title may stand above the headings
        found = {}
        for key, pattern in FIELDS.items():
            at = next((i for i, c in enumerate(row) if i not in found.values() and re.search(pattern, c, re.I)), None)
            if at is not None:
                found[key] = at
        if len(found) > len(columns):
            columns, best = found, index
    if "company" not in columns and "name" in columns:
        columns["company"] = columns.pop("name")
    if "company" not in columns or not {"email", "website"} & set(columns):
        raise FollowupError("Harvey needs a heading for the company, and one for its website or email. Check the first row of the file.")
    out = [{k: (row[i] if i < len(row) else "") for k, i in columns.items()} for row in rows[best + 1:]]
    out = [r for r in out if r["company"] or r.get("website")]
    if len(out) > MAX_ROWS:
        raise FollowupError(f"That file has {len(out)} leads. Upload {MAX_ROWS} at most at a time.")
    if not out:
        raise FollowupError("The file has headings but no leads under them.")
    return out


def _site_of(url):
    """The company's own domain, or '' for a social page or a link that is not a website."""
    domain = web_checks.domain_of(url)
    return "" if "." not in domain or any(domain == s or domain.endswith("." + s) for s in web_checks.SOCIAL_HOSTS) else domain


def upload(name, data):
    """Put a file's leads in line. Ones Harvey already has are left out and shown with the reason."""
    results = add_rows(name, read_file(name, data))
    skipped = sum(bool(why) for _id, why in results)
    return {"added": len(results) - skipped, "skipped": skipped}


def add_rows(name, rows, start=True, keep_known=True):
    """Put companies in line; returns [(id, why it was left out)] in the same order. `start` also continues a stopped line;
    without `keep_known`, ones left out are not listed under Left out."""
    emails, sites = {}, {}
    for lead in fu.all_leads()["leads"]:
        for address in lead["emails_found"]:
            emails[address] = "Already in your leads"
        site = _site_of(makers._field(lead["values"], "website")[1])
        if site:
            sites[site] = "Already in your leads"
    for row in fu._db("SELECT email, other_emails FROM followup_leads", (), "all"):
        for address in [row["email"], *json.loads(row["other_emails"] or "[]")]:
            emails[address] = "Already in your leads"
    for row in fu._db("SELECT email, domain, day FROM scored_leads WHERE status != 'skipped'", (), "all"):
        for known, value in ((emails, row["email"]), (sites, row["domain"])):
            if value:
                known.setdefault(value, f"Already uploaded on {row['day']}")
    day, results = datetime.now().date().isoformat(), []
    from app.db.database import get_connection
    connection = get_connection()
    try:
        with connection:
            for row in rows:
                found = [a.lower() for a in fu.EMAIL_RE.findall(row.get("email", ""))]
                site = _site_of(row.get("website", ""))
                why = next((emails[a] for a in found if a in emails), "") or sites.get(site, "")
                if re.fullmatch(r"y|yes|true|1|x|do not contact", row.get("block", "").strip(), re.I) or any(fu._suppressed(a) for a in found):
                    why = "Marked do not contact"
                row["emails"] = found[:4]
                row_id = None
                if keep_known or not why:
                    row_id = connection.execute("INSERT INTO scored_leads (day, file, company, email, domain, asked, status, note) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                                                (day, str(name)[:120], row["company"][:160] or site, found[0] if found else "", site,
                                                 json.dumps(row, ensure_ascii=False), "skipped" if why else "queued", why)).lastrowid
                results.append((row_id, why))
                if not why:
                    for address in found:
                        emails[address] = "Twice in this file"
                    if site:
                        sites[site] = "Twice in this file"
    finally:
        connection.close()
    if start:
        fu._db("UPDATE scoring_state SET stopped = 0")
    wake()
    return results


# ---------------------------------------------------------------- the score

EMAIL_MAX, NEED_MAX, FIT_MAX, PERSON_MAX, PHONE_MAX = 25, 30, 25, 15, 5
NEED = {"Homepage title": 8, "Homepage description": 6, "Main heading (H1)": 4, "Images without alt text": 3, "Phone on the homepage": 5,
        "Preview image for shared links": 3, "Structured business data": 4, "Phone layout": 10, "Year in the footer": 4,
        "Pages without a description": 4, "Pages without a main heading": 3, "Pages with the same title as the homepage": 5,
        "Links that lead to a missing page": 8, "Website address": 8, "Secure connection": 8}
FREE_SITES = re.compile(r"\.(?:wixsite|weebly|squarespace|wordpress|blogspot|ueniweb|jobbersites|godaddysites|webflow|business|square|myshopify|netlify|webnode|jimdosite|strikingly|yolasite)\.(?:com|io|site|app|page)$", re.I)
KINDS = {"local_business": "Independent local business", "online_shop": "Independent online shop", "nonprofit_or_public": "Nonprofit or public body",
         "large_company": "Large company", "franchise_or_chain": "Franchise or chain", "agency": "Web or marketing agency", "other": "Other kind of business"}
STOPS = {"franchise_or_chain": "It is part of a franchise or chain, so the head office decides about its website.",
         "agency": "It sells web or marketing services itself."}


def _name_fits(company, text, domain):
    words = [w for w in makers._plain(company).split() if len(w) > 1 and w not in makers.NOISE]
    if not words:
        return True
    plain, joined = f" {makers._plain(text)} ", re.sub(r"[^a-z0-9]", "", domain.lower())
    return sum(f" {w}" in plain or w in joined for w in words) * 2 >= len(words)


def _digits(text):
    return re.sub(r"\D", "", str(text or ""))[-9:]


def quick_look(asked):
    """What Harvey can check itself: {"site", "emails", "facts", ...}. A website that cannot be read raises."""
    website = asked["website"]
    research = first.research_site(website)
    crawled = web_checks.crawl_site(website)
    text = "\n".join(p["text"] for p in crawled["pages"])
    site, facts = _site_of(research["site"]), research["facts"]
    if FREE_SITES.search(site):
        facts.append(["Website address", f"{site} is a free website builder address, not their own", "warn"])
    if research["site"].startswith("http://"):
        facts.append(["Secure connection", "the website opens without https", "warn"])
    on_site = [e for e in crawled["emails"] if fu.EMAIL_RE.fullmatch(e)]
    own = [e for e in on_site if e.split("@")[1] in web_checks.domain_of(site) or e.split("@")[1] in fu.FREE_MAIL]
    addresses, mail = [], {}
    for address in dict.fromkeys([*asked.get("emails", []), *own[:3]]):
        host = address.split("@")[1]
        if host not in mail:
            setup = web_checks.mail_setup(host)
            mail[host] = setup["accepts_email"] if setup["checked"] else None
        addresses.append({"address": address, "seen": address in on_site, "own": host == site or site.endswith("." + host),
                          "free": host in fu.FREE_MAIL, "works": mail[host], "given": address in asked.get("emails", [])})
    phones = {_digits(p) for p in crawled["phones"]} | {_digits(p) for p in web_checks.PHONE_RE.findall(text)}
    phone = _digits(asked.get("phone"))
    this_year = str(datetime.now().year)
    return {"site": research["site"], "facts": facts, "emails": addresses, "name_fits": _name_fits(asked["company"], text + " " + " ".join(p["title"] for p in crawled["pages"]), site),
            "phone_fits": bool(len(phone) >= 7 and phone in phones), "this_year": this_year in text, "crawl": crawled}


def _email_points(e):
    if e["works"] is False:
        return 0, "its mail server does not accept email"
    if e["seen"]:
        return 20, "published on their own website"
    if e["own"]:
        return 17, "on their own domain, but not shown on the website"
    if e["free"]:
        return 12, "a free mailbox that their website does not show"
    return 4, "belongs to another domain, not to this company"


def score(asked, look, found=None):
    """{"score", "parts": [[label, points, of, why, link]], "stop", "email"}. Without `found`: the best it could still reach."""
    best_case, stop, parts = found is None, "", []
    mails = sorted(((*_email_points(e), e) for e in look["emails"]), key=lambda m: -m[0])
    people = (found or {}).get("people") or []
    sure = next((p for p in people if p["proof"]), None)
    direct = next((e for e in (sure or {}).get("emails", []) if e["kind"] in ("published", "known", "checked")
                   and not makers._general(e["address"])), None)
    points, why, mail = mails[0] if mails else (0, "no email address found", None)
    if direct and next((e for e in look["emails"] if e["address"] == direct["address"]), {}).get("works") is not False:
        points, why, mail = EMAIL_MAX, f"{sure['name']}'s own address", {"address": direct["address"]}
    if not points:
        stop = f"There is no working email address: {why}."
    elif best_case:
        points = min(points + 5, EMAIL_MAX) if points >= 20 else EMAIL_MAX
    parts.append(["Email", points, EMAIL_MAX, f"{mail['address']}: {why}" if mail else why, ""])

    bad = [f for f in look["facts"] if f[2] == "warn"]
    need = min(round(sum(NEED.get(f[0], 2) for f in bad) * 1.5), NEED_MAX)      # four or five real problems are plenty to write about
    parts.append(["Website needs work", need, NEED_MAX, ", ".join(f[0].lower() for f in bad) or "nothing to improve was found", look["site"]])

    business = (found or {}).get("business") or {}
    kind, recent = business.get("kind"), business.get("recent") or {}
    fit, reasons = 0, []
    if look["name_fits"]:
        fit += 8
    reasons.append("the website shows this company's name" if look["name_fits"] else "the website does not show this company's name")
    if best_case:
        fit += 17
    else:
        good = kind in ("local_business", "online_shop")
        fit += 9 if good else 3 if kind in ("nonprofit_or_public", "other") else 0
        reasons.append(KINDS.get(kind, "kind of business not found").lower())
        if recent:
            fit += 8
            reasons.append(f"active: {recent['what']} ({recent['date']})")
        elif look["this_year"]:
            fit += 4
            reasons.append(f"the website mentions {datetime.now().year}")
        else:
            reasons.append("no sign of recent activity found")
        if kind in STOPS:
            stop = stop or STOPS[kind]
        elif business.get("open") is False:
            stop = stop or "It looks permanently closed."
        elif business.get("same") is False:
            stop = stop or "The website belongs to a different business."
    parts.append(["Right kind of business", fit, FIT_MAX, "; ".join(reasons), recent.get("source", "")])

    if best_case:
        parts.append(["Decision maker", PERSON_MAX, PERSON_MAX, "", ""])
    elif sure:
        parts.append(["Decision maker", PERSON_MAX, PERSON_MAX, f"{sure['name']}{', ' + sure['title'] if sure['title'] else ''}: confirmed on a page Harvey read", sure["proof"]])
    elif people or asked.get("name"):
        who = people[0]["name"] if people else asked["name"]
        parts.append(["Decision maker", 8, PERSON_MAX, f"{who}: named, but Harvey could not confirm it", (people[0]["sources"] or [""])[0] if people else ""])
    else:
        parts.append(["Decision maker", 0, PERSON_MAX, "nobody found by name", ""])
    parts.append(["Phone", PHONE_MAX if look["phone_fits"] else 0, PHONE_MAX,
                  "the number you have is on their website" if look["phone_fits"] else "the number you have is not on their website" if asked.get("phone") else "no number to compare", ""])
    total = sum(p[1] for p in parts)
    return {"score": min(total, 40) if stop else total, "parts": parts, "stop": stop, "email": mail["address"] if mail and points else ""}


QUESTION = """

Also judge the business itself. Add this key to the same JSON object:
"business": {"same": true or false (is the website really this business's own),
 "kind": "local_business" (independent, any trade; also when its owner runs several branches) or "online_shop" (independent)
   or "franchise_or_chain" (this outlet belongs to a brand whose head office decides) or "large_company" (over about 200 people)
   or "agency" (sells websites, design or marketing) or "nonprofit_or_public" or "other",
 "open": true, false (permanently closed) or null when you cannot tell,
 "what": "one plain sentence: what they do and where",
 "recent": {"what": "the newest customer review, post, job ad or news about them, in a few words", "date": "YYYY-MM", "source": "URL of the page or search result that shows it"} or null}"""


def _business(raw, seen, site):
    """The AI's answer about the business, with only what can be backed by a page the search really saw."""
    raw = raw if isinstance(raw, dict) else {}
    out = {"kind": raw.get("kind") if raw.get("kind") in KINDS else "", "what": " ".join(re.sub(r"\[[^\]]*\]\([^)]*\)", "", str(raw.get("what") or "")).split())[:300],
           "same": raw.get("same") if isinstance(raw.get("same"), bool) else None, "open": raw.get("open") if isinstance(raw.get("open"), bool) else None}
    recent = raw.get("recent") if isinstance(raw.get("recent"), dict) else {}
    date = re.fullmatch(r"(20\d\d)-(\d\d)(?:-\d\d)?", str(recent.get("date") or ""))
    source, now = str(recent.get("source") or ""), datetime.now()
    if date and source.startswith(("http://", "https://")) and recent.get("what"):
        months = (now.year - int(date.group(1))) * 12 + now.month - int(date.group(2))
        known = {web_checks.domain_of(u) for u in seen} | {site}
        if 0 <= months <= 12 and web_checks.domain_of(source) in known:
            out["recent"] = {"what": " ".join(str(recent["what"]).split())[:160], "date": date.group(0)[:7], "source": source}
    return out


# ---------------------------------------------------------------- the line

def _store(row_id, /, **values):
    sets = ", ".join(f"{k} = ?" for k in values)
    fu._db(f"UPDATE scored_leads SET {sets}, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
           (*[json.dumps(v, ensure_ascii=False) if isinstance(v, dict) else v for v in values.values()], row_id))


def _row(lead_id):
    row = fu._db("SELECT * FROM scored_leads WHERE id = ?", (lead_id,), "one")
    if not row:
        raise FollowupError("That lead is gone.")
    row = dict(row)
    row["asked"], row["data"] = json.loads(row["asked"]), json.loads(row["data"])
    return row


def _halted():
    return time.time() < PAUSE["until"] or bool(state()["stopped"])


def _claim(kind):
    """The next lead for this kind of worker; None ends the worker."""
    waiting, busy = ("queued", "checking") if kind == "quick" else ("deep", "searching")
    with LOCK:
        row = None if _halted() else fu._db(f"SELECT id FROM scored_leads WHERE status = ? ORDER BY {'id' if kind == 'quick' else 'score DESC, id'} LIMIT 1",
                                            (waiting,), "one")
        if not row:
            LIVE[kind] -= 1
            return None
        _store(row["id"], status=busy, step="Starting")
        return row["id"]


def wake():
    """Start as many workers as there is work for."""
    if _halted():
        return
    with LOCK:
        for kind, status, most in (("quick", "queued", QUICK_WORKERS), ("deep", "deep", DEEP_WORKERS)):
            left = fu._db("SELECT COUNT(*) AS n FROM scored_leads WHERE status = ?", (status,), "one")["n"]
            while LIVE[kind] < most and left > 0:
                LIVE[kind] += 1
                left -= 1
                threading.Thread(target=_work, args=(kind,), daemon=True).start()


def resume():
    """When Harvey starts: leads it was in the middle of go back in line."""
    fu._db("UPDATE scored_leads SET status = CASE status WHEN 'checking' THEN 'queued' ELSE 'deep' END, step = '' WHERE status IN ('checking', 'searching', 'saving')")
    wake()


def _pause(minutes, why):
    with LOCK:
        PAUSE.update(until=time.time() + minutes * 60, why=why)
        if PAUSE["timer"]:
            PAUSE["timer"].cancel()
        PAUSE["timer"] = threading.Timer(minutes * 60 + 1, wake)
        PAUSE["timer"].daemon = True
        PAUSE["timer"].start()


def _online():
    for host in ("www.google.com", "www.cloudflare.com"):
        try:
            socket.create_connection((host, 443), timeout=6).close()
            return True
        except OSError:
            continue
    return False


def _work(kind):
    job, back = (_quick, "queued") if kind == "quick" else (_deep, "deep")
    while (lead_id := _claim(kind)) is not None:
        try:
            job(_row(lead_id))
        except hunter.CodexUnavailable as error:
            text = str(error)
            if re.search(r"limit|signed out|not installed|could not start", text):
                _store(lead_id, status=back, step="")
                _pause(20, text)
            else:
                _again(lead_id, back, text)
        except Exception as error:                          # one lead must not stop the line
            if not _online():
                _store(lead_id, status=back, step="")
                _pause(3, "There is no internet connection.")
                continue
            known = isinstance(error, (FollowupError, web_checks.CheckError, hunter.LeadHunterError))
            _again(lead_id, back, str(error) if known else f"The check failed ({type(error).__name__}).")


def _again(lead_id, back, why):
    """Try once more, then leave it for the owner under Problems."""
    row = _row(lead_id)
    tries = row["tries"] + (2 if re.search(r"answered 4\d\d|CERTIFICATE", why) else 1)      # asking such a website again changes nothing
    if tries >= 2 and row["file"] == FOUND and back == "queued":     # the map lists many websites that are gone: nothing for the owner to solve
        _store(lead_id, status="done", score=0, tries=tries, step="", note=f"Its website could not be checked: {why}"[:400])
        return
    _store(lead_id, status=back if tries < 2 else "problem", tries=tries, step="", note=why[:400])


def _quick(row):
    asked = {**row["asked"], "company": row["company"]}
    if not _site_of(asked.get("website", "")):
        from app.services import site_finder
        _store(row["id"], step="Looking for their website")
        found = site_finder.find({"company": row["company"], "phone": asked.get("phone"), "email": (asked.get("emails") or [""])[0], "place": asked.get("city")})
        if not found["website"]:
            _store(row["id"], status="done", score=0, step="", note="Harvey found no website of theirs, so there is nothing to check or write about.")
            return
        asked["website"] = found["website"]
        _store(row["id"], asked=json.dumps({**row["asked"], "website": found["website"]}, ensure_ascii=False), domain=_site_of(found["website"]))
    _store(row["id"], step="Checking the website and email")
    look = quick_look(asked)
    crawl = look.pop("crawl")
    result = score(asked, look)
    data = {"look": look, "result": result, "crawl": {**crawl, "pages": [{**p, "text": p["text"][:2500]} for p in crawl["pages"]]}}
    if result["stop"] or result["score"] <= state()["pass_mark"]:
        data.pop("crawl")
        data["result"] = score(asked, look, {})             # what it really has, without points it might have got
        data["result"]["stop"] = result["stop"]
        _store(row["id"], status="done", step="", score=data["result"]["score"], data=data,
               note=result["stop"] or f"Even with the best search result it could reach only {result['score']}, so Harvey did not search further.")
        return
    _store(row["id"], status="deep", step="", score=result["score"], data=data)
    wake()


def _deep(row):
    asked, data = {**row["asked"], "company": row["company"]}, row["data"]
    look = data["look"]
    if "found" not in data:
        found = makers.search({**{k: asked.get(k) or ([] if k == "emails" else "") for k in ("company", "website", "phone", "emails", "name")}, "found_on_map": row["file"] == FOUND},
                              lambda text: _store(row["id"], step=text), extra=QUESTION, site=data.get("crawl"))
        found["business"] = _business(found.pop("raw").get("business"), found.pop("seen"), _site_of(look["site"]))
        data["found"] = found
        data.pop("crawl", None)
    for person in data["found"]["people"]:                  # an address the search added must also be able to receive mail
        for e in person["emails"]:
            if e["kind"] == "published" and e["address"] not in [x["address"] for x in look["emails"]]:
                setup = web_checks.mail_setup(e["address"].split("@")[1])
                look["emails"].append({"address": e["address"], "seen": True, "own": False, "free": False, "given": False,
                                       "works": setup["accepts_email"] if setup["checked"] else None})
    data["result"] = result = score(asked, look, data["found"])
    passed = not result["stop"] and result["score"] > state()["pass_mark"]
    _store(row["id"], score=result["score"], data=data, status="saving" if passed else "done", step="Adding it to your leads" if passed else "", note=result["stop"])
    if passed:
        promote(row["id"])


def promote(row_id):
    """A lead above the mark: into the owner's sheet, its research into Decision makers, and a drafted first email."""
    row = _row(row_id)
    result, found, asked = row["data"]["result"], row["data"]["found"], row["asked"]
    if result["stop"] or result["score"] <= state()["pass_mark"]:
        raise FollowupError(f"Its score is {result['score']}. Only leads with {state()['pass_mark'] + 1} or more are emailed.")
    lead_id, note = row["lead_id"], ""
    with SAVE:                                              # one row at a time in the sheet
        try:
            if not lead_id:
                sure = next((p for p in found["people"] if p["proof"]), None)
                emails = list(dict.fromkeys([result["email"], *[e["address"] for e in row["data"]["look"]["emails"] if e["works"] is not False and (e["seen"] or e["own"])]]))[:3]
                link = lambda kind: asked.get(kind) or (found["links"].get(kind) or {}).get("url", "")
                values = {"company": row["company"], "name": sure["name"] if sure else asked.get("name", ""), "email": " / ".join(emails),
                          "phone": asked.get("phone", ""), "website": row["data"]["look"]["site"], **{k: link(k) for k in makers.SOCIAL}}
                lead_id = _add(values, emails[0])
                _store(row_id, lead_id=lead_id)
                fu._db("INSERT OR IGNORE INTO decision_makers (key, owner, company, asked, status, data, used) VALUES (?, 0, ?, ?, 'done', ?, ?)",
                       (f"lead:{lead_id}", row["company"], json.dumps(asked, ensure_ascii=False),
                        json.dumps({k: found[k] for k in ("people", "links", "general", "note")}, ensure_ascii=False), sure["name"] if sure else ""))
        except FollowupError as error:
            _store(row_id, status="problem", step="", note=f"It passed, but it is not in your sheet yet: {error}"[:400])
            return
    _store(row_id, step="Writing the first email")
    try:
        if not fu._db("SELECT 1 FROM first_emails WHERE lead_id = ?", (lead_id,), "one"):
            first.write_draft(lead_id, row["data"]["look"]["site"])
    except (FollowupError, web_checks.CheckError) as error:
        note = f"In your leads, but its email is not written yet: {error}"[:400]
    _store(row_id, status="done", step="", note=note)


def sheet_values(values):
    """{"company", "email", ...} under the sheet's own headings."""
    form = fu.sheet_form()
    by_kind = {}
    for what, value in values.items():
        header = next((f["header"] for f in form["fields"] if re.search(makers.COLUMNS[what], f["label"], re.I)), None)
        if header and value:
            by_kind[header] = value
    job = next((f for f in form["fields"] if re.fullmatch(r"job( ?type)?", f["label"], re.I)), None)
    if job and "Website" in job["choices"]:
        by_kind[job["header"]] = "Website"
    return by_kind


def _add(values, email):
    by_kind = sheet_values(values)
    known = fu._db("SELECT id FROM followup_leads WHERE email = ?", (email,), "one")
    if known:
        return known["id"]                                  # the row was added, but Harvey closed before it noted that
    fu.add_lead(by_kind)
    return fu._db("SELECT id FROM followup_leads WHERE email = ?", (email,), "one")["id"]


def scores(leads):
    """{lead_id: {"score", "passed", "parts"}} for [(lead_id, addresses)]; the newest score counts, as in refuse_low. Unscored leads are left out."""
    by_lead, by_email = {}, {}
    for row in fu._db("SELECT id, lead_id, email, score FROM scored_leads WHERE status = 'done' ORDER BY id", (), "all"):
        by_lead[row["lead_id"]] = by_email[row["email"]] = row
    mark, out = state()["pass_mark"], {}
    for lead_id, addresses in leads:
        rows = [r for r in (by_lead.get(lead_id), *(by_email.get(a) for a in addresses)) if r]
        if rows:
            row = max(rows, key=lambda r: r["id"])
            parts = (_row(row["id"])["data"].get("result") or {}).get("parts") or []
            out[lead_id] = {"score": row["score"], "passed": row["score"] > mark, "parts": [p[:4] for p in parts]}
    return out


def refuse_low(lead_id, addresses):
    """First emails ask this before writing or sending: a scored lead must be above the mark. Unscored leads are the owner's own."""
    marks = ",".join("?" * len(addresses))
    row = fu._db(f"SELECT score FROM scored_leads WHERE status = 'done' AND (lead_id = ? OR email IN ({marks})) ORDER BY id DESC LIMIT 1", (lead_id, *addresses), "one")
    mark = state()["pass_mark"]
    if row and row["score"] <= mark:
        raise FollowupError(f"This lead scored {row['score']}. Only leads with {mark + 1} or more are emailed.")


# ---------------------------------------------------------------- the page

def _where(tab, mark):
    return {"passed": f"s.status = 'done' AND s.score > {int(mark)}", "low": f"s.status = 'done' AND s.score <= {int(mark)}",
            "working": f"s.status IN {WORKING}", "problem": "s.status = 'problem'", "skipped": "s.status = 'skipped'"}[tab]


def overview(tab="passed", q="", limit=200):
    now = state()
    mark, like = now["pass_mark"], f"%{q.strip()}%"
    today = datetime.now().date().isoformat()
    counts = {t: fu._db(f"SELECT COUNT(*) AS n FROM scored_leads s WHERE {_where(t, mark)}", (), "one")["n"] for t in ("passed", "low", "working", "problem", "skipped")}
    rows = fu._db(f"""SELECT s.id, s.company, s.email, s.domain, s.day, s.status, s.step, s.note, s.score, s.lead_id, d.id AS draft_id, d.status AS draft
                      FROM scored_leads s LEFT JOIN first_emails d ON d.lead_id = s.lead_id
                      WHERE {_where(tab, mark)} AND (s.company LIKE ? OR s.email LIKE ? OR s.domain LIKE ?)
                      ORDER BY CASE s.status WHEN 'saving' THEN 0 WHEN 'searching' THEN 1 WHEN 'checking' THEN 2 ELSE 3 END, s.score DESC, s.id LIMIT ?""",
                  (like, like, like, limit), "all")
    day = dict(fu._db(f"""SELECT COUNT(*) AS given, COALESCE(SUM(status = 'done'), 0) AS scored, COALESCE(SUM({_where('passed', mark).replace('s.', '')}), 0) AS passed
                          FROM scored_leads WHERE day = ? AND status != 'skipped'""", (today,), "one"))
    ready = fu._db("SELECT COUNT(*) AS n FROM scored_leads s JOIN first_emails d ON d.lead_id = s.lead_id WHERE d.status = 'draft'", (), "one")["n"]
    paused = PAUSE["until"] - time.time()
    return {"leads": [dict(r) for r in rows], "counts": counts, "today": {**day, "goal": now["daily_goal"]}, "ready": ready, "needed": mark + 1,
            "stopped": bool(now["stopped"]), "paused": {"why": PAUSE["why"], "minutes": max(1, round(paused / 60))} if paused > 0 and counts["working"] else None}


def details(row_id):
    row = _row(row_id)
    data = row.pop("data")
    look, found, asked = data.get("look") or {}, data.get("found") or {}, row.pop("asked")
    draft = fu._db("SELECT id, status FROM first_emails WHERE lead_id = ?", (row["lead_id"],), "one") if row["lead_id"] else None
    return {**row, "site": look.get("site") or "", "phone": asked.get("phone", ""), "place": ", ".join(x for x in (asked.get("city"), asked.get("state")) if x),
            "niche": asked.get("niche", ""), "parts": (data.get("result") or {}).get("parts") or [] if row["status"] in ("done", "saving", "problem") else [],
            "facts": [f for f in look.get("facts") or [] if f[2] == "warn"], "what": (found.get("business") or {}).get("what", ""),
            "links": {k: v["url"] for k, v in (found.get("links") or {}).items()}, "searched": bool(found),
            "draft_id": draft["id"] if draft else None, "draft": draft["status"] if draft else "", "needed": state()["pass_mark"] + 1}


def stop():
    fu._db("UPDATE scoring_state SET stopped = 1")


def go_on():
    fu._db("UPDATE scoring_state SET stopped = 0")
    PAUSE.update(until=0.0, why="")
    wake()


def retry(ids=None):
    """Problems go back in line; one that already passed is only added again."""
    rows = fu._db("SELECT id FROM scored_leads WHERE status = 'problem'", (), "all")
    wanted = [r["id"] for r in rows if ids is None or r["id"] in ids]
    for row_id in wanted:
        data = _row(row_id)["data"]
        _store(row_id, status="deep" if "found" in data or "crawl" in data else "queued", tries=0, note="", step="")
    go_on()
    return {"started": len(wanted)}


def write_missing(row_id):
    """Write the first email of a lead that passed but has none yet."""
    row = _row(row_id)
    if not row["lead_id"]:
        raise FollowupError("This lead is not in your sheet yet.")
    draft_id = first.write_draft(row["lead_id"], row["data"]["look"]["site"])
    _store(row_id, note="")
    return {"id": draft_id}
