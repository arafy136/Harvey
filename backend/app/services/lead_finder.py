"""Lead finder: Harvey brings leads by itself, from open sources that allow it.

Businesses (cold): OpenStreetMap by city and trade, and a web search with the owner's Codex. The ones with a website go
into the scoring line (lead_scoring_line), which decides who gets an email. The ones without a website wait for the owner:
they need one.
Requests (warm): people asking for this kind of work right now, on public tender services, Hacker News, We Work Remotely
and Freelancer's own API. The owner opens and answers them; Harvey never does.

LinkedIn, Facebook, Instagram, Google Maps and Upwork are not read here: they do not allow it. Everything a source returns
is untrusted text; every lead keeps the link it came from.
"""

import html
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ElementTree
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

from app.services import decision_maker_service as makers, first_email_service, followup_service as fu, lead_scoring_line as line, web_checks
from app.services import lead_hunter_service as hunter

FollowupError = fu.FollowupError
AGENT = {"User-Agent": "lead-finder/1.0"}
SEARCHES_A_RUN, EVERY_MINUTES, AGAIN_DAYS = 12, 60, 45
ORDERED = 60                        # businesses the owner's own order may check, also when the automatic search used up the day

TRADES = {                                                  # what OpenStreetMap calls them
    "builders": ("Builders and roofers", ['["craft"~"^(builder|roofer|carpenter|floorer|tiler|window_construction|insulation)$"]']),
    "plumbers": ("Plumbers, electricians, heating", ['["craft"~"^(plumber|electrician|hvac|locksmith)$"]']),
    "painters": ("Painters, gardeners, cleaners", ['["craft"~"^(painter|gardener|cleaning|handicraft|upholsterer)$"]']),
    "garages": ("Garages and car services", ['["shop"~"^(car_repair|tyres|motorcycle_repair|car_parts)$"]', '["amenity"="car_wash"]']),
    "restaurants": ("Restaurants", ['["amenity"="restaurant"]']),
    "cafes": ("Cafés and bakeries", ['["amenity"="cafe"]', '["shop"~"^(bakery|pastry|confectionery)$"]']),
    "beauty": ("Salons and beauty", ['["shop"~"^(hairdresser|beauty|massage|tattoo)$"]']),
    "dentists": ("Dentists and clinics", ['["amenity"~"^(dentist|clinic|doctors|veterinary)$"]', '["healthcare"~"^(physiotherapist|dentist|clinic)$"]']),
    "fitness": ("Gyms and studios", ['["leisure"~"^(fitness_centre|dance)$"]', '["sport"="yoga"]']),
    "lawyers": ("Lawyers and accountants", ['["office"~"^(lawyer|accountant|tax_advisor|notary)$"]']),
    "property": ("Estate agents and architects", ['["office"~"^(estate_agent|architect|property_management|surveyor)$"]']),
    "shops": ("Furniture, clothes and gift shops", ['["shop"~"^(furniture|clothes|gift|jewelry|interior_decoration|florist|boutique|shoes)$"]']),
    "hotels": ("Hotels and guest houses", ['["tourism"~"^(hotel|guest_house|motel)$"]']),
    "schools": ("Driving, language and music schools", ['["amenity"~"^(driving_school|language_school|music_school|childcare)$"]']),
    "photo": ("Photographers and caterers", ['["craft"~"^(photographer|caterer)$"]', '["shop"="photo"]']),
}
PLACES = ["Phoenix, Arizona, USA", "Austin, Texas, USA", "Denver, Colorado, USA", "Tampa, Florida, USA", "Charlotte, North Carolina, USA",
          "Portland, Oregon, USA", "Columbus, Ohio, USA", "San Diego, California, USA", "Manchester, UK", "Birmingham, UK", "Leeds, UK", "Bristol, UK",
          "Glasgow, UK", "Toronto, Canada", "Calgary, Canada", "Ottawa, Canada", "Melbourne, Australia", "Brisbane, Australia", "Perth, Australia", "Dublin, Ireland"]
SOURCES = {"map": "OpenStreetMap", "web": "Web search (Codex)", "contracts": "UK Contracts Finder", "tenders": "UK Find a Tender", "ted": "EU tenders (TED)",
           "hn": "Hacker News", "wwr": "We Work Remotely", "freelancer": "Freelancer"}
REQUEST_SOURCES = ("contracts", "tenders", "ted", "hn", "wwr", "freelancer")

# Requests are many and mostly about something else, so the title (or the notice's main code) must name this kind of work.
SERVICE = re.compile(r"\bweb ?-?(?:site|sites|design\w*|develop\w*|portal|app\w*|shop)\b|\bworld wide web|\bweb page|\binternet development|\bmobile app\w*|\bapp (?:design|develop\w*)|\bbrand(?:ing| identity| design)\b"
                     r"|\bgraphic design\w*|\blogo\b|\bsearch engine opti|\bSEO\b|\bchat ?bots?\b|\be-?commerce|\bwordpress|\bshopify|\bUX\b|\bdigital (?:design|agency)|\bsocial media (?:manag|market|agency|design)\w*"
                     r"|\bsitios? web|\bsites? (?:internet|web)|\bp[aá]gina web|\bwebseite\w*|\binternetauftritt", re.I)
CPV = re.compile(r"^(?:72413|72415|72420|72212[2-9]|79822500)")                     # websites, web hosting, internet, apps, graphic design
MAKER = re.compile(r"\b(?:web|website|front.?end|full.?stack|react|vue|wordpress|shopify|graphic|logo|motion|ui|ux|landing page|mobile|ios|android|seo|brand(?:ing| design\w*)|automation|ai agent)\b", re.I)
NOT_OURS = re.compile(r"\b(?:manufactur\w*|garment|apparel|fashion|interior|rendering|autocad|solidworks|architectur\w*|instructional|curriculum|tutorial)\b", re.I)
TOO_BIG = 250_000                                           # a tender above this is for large suppliers


PUSH_A_RUN = 60                     # businesses without a website that get a drafted first email in one go
VERIFY_A_RUN = 80                   # businesses without a website looked up in one go; one city list at most is fetched for them

LOCK = threading.Lock()
JOB = {"running": False, "step": "", "stop": False}


def create_finder_tables(cursor):
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS found_leads (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            key TEXT NOT NULL UNIQUE,
            kind TEXT NOT NULL,                 -- business | request
            source TEXT NOT NULL,
            status TEXT NOT NULL,               -- business: waiting, sent, known, no_website | request: new | both: added, hidden
            company TEXT NOT NULL DEFAULT '',
            title TEXT NOT NULL DEFAULT '',
            website TEXT NOT NULL DEFAULT '',
            email TEXT NOT NULL DEFAULT '',
            phone TEXT NOT NULL DEFAULT '',
            place TEXT NOT NULL DEFAULT '',
            trade TEXT NOT NULL DEFAULT '',
            link TEXT NOT NULL DEFAULT '',      -- where it was found
            about TEXT NOT NULL DEFAULT '',
            worth TEXT NOT NULL DEFAULT '',
            deadline TEXT NOT NULL DEFAULT '',
            posted TEXT NOT NULL DEFAULT '',
            note TEXT NOT NULL DEFAULT '',
            scored_id INTEGER,
            sent_day TEXT NOT NULL DEFAULT '',
            found_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_found_leads_status ON found_leads(kind, status)")
    have = {row[1] for row in cursor.execute("PRAGMA table_info(found_leads)")}
    for column in ("checked_at", "social", "maybe"):        # looked up on the web, their Facebook or Instagram page, a website Harvey could not confirm
        if column not in have:
            cursor.execute(f"ALTER TABLE found_leads ADD COLUMN {column} TEXT NOT NULL DEFAULT ''")
    if "lead_id" not in have:                               # its row in followup_leads, once it has a first email
        cursor.execute("ALTER TABLE found_leads ADD COLUMN lead_id INTEGER")
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS lead_finder_state (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            enabled INTEGER NOT NULL DEFAULT 0,
            daily_goal INTEGER NOT NULL DEFAULT 200,
            places TEXT NOT NULL DEFAULT '',
            trades TEXT NOT NULL DEFAULT '',
            sources TEXT NOT NULL DEFAULT '',
            last_run_at TEXT,
            last_requests_at TEXT,
            note TEXT NOT NULL DEFAULT ''
        )""")
    cursor.execute("INSERT OR IGNORE INTO lead_finder_state (id, places, trades, sources) VALUES (1, ?, ?, ?)",
                   ("\n".join(PLACES), ",".join(TRADES), ",".join(SOURCES)))
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS lead_finder_searches (
            source TEXT NOT NULL,
            place TEXT NOT NULL,
            trade TEXT NOT NULL,
            found INTEGER NOT NULL DEFAULT 0,
            at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (source, place, trade)
        )""")
    cursor.execute("CREATE TABLE IF NOT EXISTS lead_finder_places (place TEXT PRIMARY KEY, area TEXT NOT NULL, label TEXT NOT NULL DEFAULT '')")


# ---------------------------------------------------------------- settings

def settings():
    row = dict(fu._db("SELECT * FROM lead_finder_state WHERE id = 1", (), "one"))
    return {**row, "enabled": bool(row["enabled"]), "places": [p for p in row["places"].split("\n") if p],
            "trades": [t for t in row["trades"].split(",") if t in TRADES], "sources": [s for s in row["sources"].split(",") if s in SOURCES]}


def update(enabled=None, daily_goal=None, places=None, trades=None, sources=None):
    values = {}
    if places is not None:
        clean = list(dict.fromkeys(" ".join(str(p).split())[:80] for p in places))
        values["places"] = "\n".join(p for p in clean if len(p) > 1)
        if not values["places"]:
            raise FollowupError("Add at least one city.")
    if trades is not None:
        values["trades"] = ",".join(t for t in TRADES if t in trades)
        if not values["trades"]:
            raise FollowupError("Choose at least one kind of business.")
    if sources is not None:
        values["sources"] = ",".join(s for s in SOURCES if s in sources)
        if not values["sources"]:
            raise FollowupError("Choose at least one source.")
    if daily_goal is not None:
        if not 1 <= daily_goal <= 1000:
            raise FollowupError("Choose between 1 and 1000 leads a day.")
        values["daily_goal"] = daily_goal
    if enabled is not None:
        values["enabled"] = int(enabled)
        if enabled:
            values["last_run_at"] = None                    # start with the next tick
        else:
            JOB["stop"] = True
    if values:
        fu._db(f"UPDATE lead_finder_state SET {', '.join(f'{k} = ?' for k in values)} WHERE id = 1", tuple(values.values()))
    return settings()


# ---------------------------------------------------------------- asking a source

def _fetch(url, data=None, headers=None, limit=12_000_000, timeout=70):
    """One of the fixed addresses below; never an address a source gave."""
    host = urllib.parse.urlsplit(url).hostname
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=data, headers={**AGENT, **(headers or {})}), timeout=timeout) as answer:
            return answer.read(limit)
    except urllib.error.HTTPError as error:
        busy = " It is busy; Harvey tries again later." if error.code in (429, 502, 503, 504) else ""
        raise FollowupError(f"{host} answered {error.code}.{busy}") from None
    except (urllib.error.URLError, TimeoutError, OSError):
        raise FollowupError(f"{host} could not be reached.") from None


def _json(*args, **kwargs):
    try:
        return json.loads(_fetch(*args, **kwargs))
    except ValueError:
        raise FollowupError("A source gave an answer Harvey could not read.") from None


def _text(value, size=300):
    value = re.sub(r"(?i)<br\s*/?>|</?p>|</div>|</li>", "\n", html.unescape(str(value or "")))
    value = html.unescape(re.sub(r"<[^>]+>", " ", value))
    return re.sub(r"\s*\n\s*", "\n", re.sub(r"[^\S\n]+", " ", value)).strip()[:size]


def _line(value, size=300):
    return " ".join(_text(value, 4000).split())[:size]


def _web(url):
    url = str(url or "").strip().split(";")[0].strip()
    if url and "://" not in url and re.match(r"[\w-]+(\.[\w-]+)+", url):
        url = "https://" + url
    return url[:500] if re.match(r"https?://[^\s<>\"']+$", url) else ""


def _day(value):
    """A source's date as YYYY-MM-DD, or ''."""
    found = re.match(r"\d{4}-\d\d-\d\d", str(value or ""))
    return found.group() if found else ""


def _save(lead):
    """True when it is new. A business is one website (or one place on the map); a request is one notice."""
    fields = {k: lead.get(k) or "" for k in ("key", "kind", "source", "status", "company", "title", "website", "email", "phone", "place", "trade", "link", "about", "worth", "deadline", "posted")}
    from app.db.database import get_connection
    connection = get_connection()
    try:
        with connection:
            return connection.execute(f"INSERT OR IGNORE INTO found_leads ({', '.join(fields)}) VALUES ({', '.join('?' * len(fields))})", tuple(fields.values())).rowcount > 0
    finally:
        connection.close()


# ---------------------------------------------------------------- businesses

def _area(place):
    known = fu._db("SELECT area FROM lead_finder_places WHERE place = ?", (place,), "one")
    if known:
        return known["area"]
    found = _json("https://nominatim.openstreetmap.org/search?" + urllib.parse.urlencode({"q": place, "format": "jsonv2", "limit": 5, "accept-language": "en"}), timeout=25)
    time.sleep(1.1)                                         # their rule: one question a second
    spot = next((p for p in found if p.get("osm_type") == "relation" and p.get("category") == "boundary"), None) or (found[0] if found else None)
    if not spot:
        raise FollowupError(f"The map does not know '{place}'. Write it like: Austin, Texas, USA.")
    if spot["osm_type"] == "relation":
        area = f"area({3600000000 + int(spot['osm_id'])})->.a;|(area.a)"
    else:
        area = f"|(around:12000,{float(spot['lat'])},{float(spot['lon'])})"
    fu._db("INSERT OR REPLACE INTO lead_finder_places (place, area, label) VALUES (?, ?, ?)", (place, area, str(spot.get("display_name") or "")[:200]))
    return area


def search_map(place, trade):
    """Independent businesses of one trade in one city, from OpenStreetMap. Returns how many were new."""
    before, inside = _area(place).split("|")
    parts = "".join(f'nwr{f}["name"][!"brand"][!"brand:wikidata"][!"disused"]{inside};' for f in TRADES[trade][1])
    answer = _json("https://overpass-api.de/api/interpreter", urllib.parse.urlencode({"data": f"[out:json][timeout:60];{before}({parts});out tags 1500;"}).encode())
    if "error" in str(answer.get("remark") or "").lower():
        raise FollowupError("The map was too busy for that search. Harvey tries again later.")
    new = 0
    for spot in answer.get("elements") or []:
        tags = spot.get("tags") or {}
        pick = lambda *names: next((str(tags[n]).split(";")[0].strip() for n in names if tags.get(n)), "")
        website, email = _web(pick("website", "contact:website", "url")), pick("email", "contact:email").lower()
        phone, site = pick("phone", "contact:phone", "contact:mobile")[:40], line._site_of(website)
        email = email if fu.EMAIL_RE.fullmatch(email) else ""
        if not site and not (email or phone):
            continue                                        # nobody to write to
        social = _web(pick("contact:facebook", "contact:instagram")) if not site else ""
        new += _save({"key": f"site:{site}" if site else f"osm:{spot.get('type')}/{spot.get('id')}", "kind": "business", "source": "map", "status": "waiting" if site else "no_website",
                      "company": _line(tags["name"], 160), "website": website if site else social or website, "email": email, "phone": phone, "place": place, "trade": TRADES[trade][0],
                      "link": f"https://www.openstreetmap.org/{spot.get('type')}/{spot.get('id')}"})
    _searched("map", place, trade, new)
    return new


def _box(place):
    """West, south, east, north of a city."""
    found = _json("https://nominatim.openstreetmap.org/search?" + urllib.parse.urlencode({"q": place, "format": "jsonv2", "limit": 1, "accept-language": "en"}), timeout=25)
    time.sleep(1.1)
    if not found:
        raise FollowupError(f"The map does not know '{place}'.")
    south, north, west, east = map(float, found[0]["boundingbox"])
    return west, south, east, north


def verify(ids=None, step=lambda text: None, stopped=lambda: False):
    """Look on the web for a website of every business the map shows without one. Returns (looked up, websites found, problem)."""
    from app.services import places_book as book, site_finder
    only = f"id IN ({','.join(map(str, map(int, ids)))})" if ids else "checked_at = ''"
    rows = [dict(r) for r in fu._db(f"SELECT * FROM found_leads WHERE kind = 'business' AND status = 'no_website' AND {only} ORDER BY place, id LIMIT ?", (VERIFY_A_RUN,), "all")]
    problem, fetched = "", False
    for place in dict.fromkeys(r["place"] for r in rows):
        if book.ready(place) or fetched or stopped():
            continue
        fetched = True
        step(f"Reading the business list of {place}")
        try:
            book.load(place, _box(place))
        except (book.BookError, FollowupError) as error:
            problem = str(error)
    todo = [r for r in rows if book.ready(r["place"]) or ids]                # without the city's list Harvey waits, so it does not say "no website" too early
    near = {}
    for r in fu._db("SELECT company, place, website FROM found_leads WHERE kind = 'business' AND status IN ('waiting', 'sent', 'known', 'added') AND website != ''", (), "all"):
        near.setdefault((r["place"], site_finder.name_key(r["company"])), []).append(r["website"])
    step(f"Looking for the websites of {len(todo)} businesses")
    look = lambda r: None if stopped() else site_finder.find(r, near.get((r["place"], site_finder.name_key(r["company"])), []))
    found = 0
    with ThreadPoolExecutor(6) as pool:
        for row, result in zip(todo, pool.map(look, todo)):
            if result:
                found += _verified(row, result)
    return len(todo), found, problem


def _verified(row, result):
    """Write down what the look-up found. True when the business has a website after all."""
    email = row["email"] or next((e for e in result["emails"] if fu.EMAIL_RE.fullmatch(e)), "")
    social = result["social"].get("Facebook") or result["social"].get("Instagram") or row["social"] or (row["website"] if not line._site_of(row["website"]) else "")
    values = {"checked_at": fu._iso(fu._now()), "email": email, "social": social, "maybe": result["maybe"]}
    site = line._site_of(result["website"])
    if site:
        key, note = f"site:{site}", f"The map showed no website. Harvey found it: {result['proof']}."
        twin = fu._db("SELECT id, company, email, phone FROM found_leads WHERE key = ? AND id != ?", (key, row["id"]), "one")
        if twin:
            fu._db("UPDATE found_leads SET email = ?, phone = ? WHERE id = ? AND status = 'waiting'", (twin["email"] or email, twin["phone"] or row["phone"], twin["id"]))
            values |= {"status": "known", "website": result["website"], "note": f"The same business as {twin['company']}, which is already here with its website."}
        else:
            values |= {"status": "waiting", "website": result["website"], "key": key, "note": note}
    elif result["closed"]:
        values |= {"status": "hidden", "note": "The business list says it is closed for good."}
    fu._db(f"UPDATE found_leads SET {', '.join(f'{k} = ?' for k in values)} WHERE id = ? AND status = 'no_website'", (*values.values(), row["id"]))
    return bool(site)


def _gone(url):
    """True when this address does not exist any more. Anything else (blocked, slow, somebody else's page) is not sure enough."""
    hosts = {urllib.parse.urlsplit(url).hostname or "", web_checks.domain_of(url)} - {""}
    return bool(hosts) and all(web_checks.dns(host, "A") == [] for host in hosts)        # None would be: no answer now


def push(ids=None):
    """Businesses that were looked up, have no website and do have an email: into the leads sheet, with a drafted first email.
    One with a website Harvey could not confirm waits for the owner, who sends it on with `ids`. Returns (drafted, problem)."""
    only = f"id IN ({','.join(map(str, map(int, ids)))})" if ids else "note = ''"
    rows = [dict(r) for r in fu._db(f"SELECT * FROM found_leads WHERE kind = 'business' AND status = 'no_website' AND checked_at != '' AND email != '' AND {only} ORDER BY id LIMIT ?", (PUSH_A_RUN,), "all")]
    done, mark = 0, lambda row, **values: fu._db(f"UPDATE found_leads SET {', '.join(f'{k} = ?' for k in values)} WHERE id = ?", (*values.values(), row["id"]))
    for row in rows:
        if JOB["stop"] and not ids:
            break
        email, host = row["email"].lower(), row["email"].lower().split("@")[-1]
        site = row["maybe"] or ("" if host in fu.FREE_MAIL else f"https://{host}/")      # an address of its own means there may be a website too
        dead = bool(row["maybe"]) and _gone(row["maybe"])
        if site and not dead and not ids:
            if not row["maybe"]:
                mark(row, maybe=site)
            continue
        if fu._suppressed(email):
            mark(row, status="known", note="This address asked not to be contacted.")
            continue
        setup = web_checks.mail_setup(host)
        if setup["checked"] and not setup["accepts_email"]:
            mark(row, note=f"{email} cannot receive email, so no first email was written.")
            continue
        try:
            with line.SAVE:                                 # one row at a time in the sheet
                old = fu._db("SELECT id, first_sent_at FROM followup_leads WHERE email = ?", (email,), "one")
                if old and (old["first_sent_at"] or fu._db("SELECT 1 FROM first_emails WHERE lead_id = ?", (old["id"],), "one")):
                    mark(row, status="known", note="Already in your leads.")
                    continue
                kind = "instagram" if "instagram." in row["social"] else "facebook"
                lead_id = line._add({"company": row["company"], "email": email, "phone": row["phone"], **({kind: row["social"]} if row["social"] else {})}, email)
            mark(row, lead_id=lead_id)
            first_email_service.write_without_site(lead_id, row["trade"], row["place"], row["maybe"] if dead else "", row["social"])
        except FollowupError as error:
            if "already in the sheet" in str(error):
                mark(row, status="known", note="Already in your leads.")
                continue
            return done, f"First emails: {error}"           # the sheet or the internet is away: the next round goes on
        mark(row, status="added", note="In your leads, with a drafted first email.")
        done += 1
    return done, ""


def write_first(lead_id):
    """The owner looked, and wants the first email for this one."""
    row = _found(lead_id)
    if row["status"] != "no_website" or not row["email"]:
        raise FollowupError("Only a business without a website and with an email can get this email.")
    if not row["checked_at"]:
        raise FollowupError("Press Look again first, so Harvey checks the web for their website.")
    done, problem = push([lead_id])
    if not done:
        raise FollowupError(problem or _found(lead_id)["note"] or "Harvey could not write it.")
    return "The draft is under First emails."


WEB_PROMPT = """Find up to 25 independent small businesses for this search: {trade} in {place}.
Look in the public web: local directories, "best of" lists, chamber of commerce pages, news and their own websites.
Leave out franchises, chains, large companies, web or marketing agencies, and any business whose own website you did not find.
Prefer ones whose website looks old or simple. Never invent a business, address or number; leave a field empty when you did not see it.
Reply with JSON: {{"businesses": [{{"company": "", "website": "their own website", "phone": "", "email": "only if published", "source": "URL of the page where you found them"}}]}}"""


def search_web(place, trade):
    """The same question to the web, through the owner's Codex. The scoring line opens every website before it believes it."""
    answer, _sources, _queries = hunter._call_codex(WEB_PROMPT.format(trade=TRADES[trade][0], place=place), True)
    new = 0
    for item in (hunter._parse_json(answer).get("businesses") or [])[:40]:
        if not isinstance(item, dict):
            continue
        website, email = _web(item.get("website")), str(item.get("email") or "").strip().lower()
        site, company = line._site_of(website), _line(item.get("company"), 160)
        if site and company:
            new += _save({"key": f"site:{site}", "kind": "business", "source": "web", "status": "waiting", "company": company, "website": website, "phone": _line(item.get("phone"), 40),
                          "email": email if fu.EMAIL_RE.fullmatch(email) else "", "place": place, "trade": TRADES[trade][0], "link": _web(item.get("source")) or website})
    _searched("web", place, trade, new)
    return new


def _searched(source, place, trade, found):
    fu._db("INSERT OR REPLACE INTO lead_finder_searches (source, place, trade, found, at) VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)", (source, place, trade, found))


def _next_search(source, now):
    """The next city and trade not searched lately; a different city each time."""
    done = {(r["place"], r["trade"]) for r in fu._db("SELECT place, trade FROM lead_finder_searches WHERE source = ? AND at > datetime('now', ?)", (source, f"-{AGAIN_DAYS} days"), "all")}
    count = {p: sum((p, t) in done for t in now["trades"]) for p in now["places"]}
    for place in sorted(now["places"], key=lambda p: count[p]):
        shift = now["places"].index(place) % len(now["trades"])                 # neighbours start with different trades
        for trade in now["trades"][shift:] + now["trades"][:shift]:
            if (place, trade) not in done:
                return place, trade
    return None


# ---------------------------------------------------------------- requests: people asking for this work now

def _ocds(source, url, link_of):
    """The two UK tender services speak the same language (OCDS)."""
    new, today = 0, datetime.now(timezone.utc).date().isoformat()
    for _page in range(8):
        answer = _json(url)
        for release in answer.get("releases") or []:
            tender = release.get("tender") or {}
            code = str((tender.get("classification") or {}).get("id") or "")
            until = _day((tender.get("tenderPeriod") or {}).get("endDate"))
            if not (SERVICE.search(str(tender.get("title") or "")) or CPV.match(code)) or (until and until < today) or float((tender.get("value") or {}).get("amount") or 0) > TOO_BIG:
                continue
            buyer = next((p for p in release.get("parties") or [] if "buyer" in (p.get("roles") or [])), {})
            value = tender.get("value") or {}
            email = str((buyer.get("contactPoint") or {}).get("email") or "").strip().lower()
            new += _save({"key": f"{source}:{release.get('ocid')}", "kind": "request", "source": source, "status": "new", "title": _line(tender.get("title"), 200),
                          "company": _line((release.get("buyer") or {}).get("name") or buyer.get("name"), 160), "email": email if fu.EMAIL_RE.fullmatch(email) else "",
                          "place": _line((buyer.get("address") or {}).get("locality"), 60) or "United Kingdom", "link": link_of(release, tender), "about": _text(tender.get("description"), 1500),
                          "worth": f"{value.get('currency') or 'GBP'} {float(value['amount']):,.0f}" if value.get("amount") else "", "deadline": until, "posted": _day(release.get("date"))})
        following = str((answer.get("links") or {}).get("next") or "")
        if urllib.parse.urlsplit(following).hostname != urllib.parse.urlsplit(url).hostname:
            break
        url = following
    return new


def _since(days):
    return (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT00:00:00")


def find_contracts():
    notice = lambda r, t: next((_web(d.get("url")) for d in t.get("documents") or [] if "contractsfinder" in str(d.get("url"))), "") or "https://www.contractsfinder.service.gov.uk/Search"
    return _ocds("contracts", "https://www.contractsfinder.service.gov.uk/Published/Notices/OCDS/Search?" + urllib.parse.urlencode({"publishedFrom": _since(30), "stages": "tender", "limit": 100}), notice)


def find_tenders():
    return _ocds("tenders", "https://www.find-tender.service.gov.uk/api/1.0/ocdsReleasePackages?" + urllib.parse.urlencode({"updatedFrom": _since(14), "stages": "tender", "limit": 100}),
                 lambda r, t: f"https://www.find-tender.service.gov.uk/Notice/{urllib.parse.quote(str(r.get('id')))}")


def _own_words(value):
    """TED gives a text per language: English when there is one."""
    if isinstance(value, dict):
        value = value.get("eng") or next(iter(value.values()), "")
    return value[0] if isinstance(value, list) and value else value or ""


def find_ted():
    body = {"query": "classification-cpv IN (72413000 72415000 72212200 72212224 72420000 79822500) AND notice-type IN (cn-standard cn-social) "
                     "AND publication-date>=today(-21) SORT BY publication-date DESC", "limit": 100,
            "fields": ["publication-number", "notice-title", "buyer-name", "buyer-country", "deadline-receipt-tender-date-lot", "publication-date", "description-lot"]}
    new, today = 0, datetime.now(timezone.utc).date().isoformat()
    for notice in _json("https://api.ted.europa.eu/v3/notices/search", json.dumps(body).encode(), {"Content-Type": "application/json"}).get("notices") or []:
        number, dates = str(notice.get("publication-number") or ""), [_day(d) for d in notice.get("deadline-receipt-tender-date-lot") or []]
        until = max([d for d in dates if d], default="")
        title = _line(_own_words(notice.get("notice-title")), 240)
        if not re.fullmatch(r"\d+-\d{4}", number) or (until and until < today) or not SERVICE.search(title):
            continue
        new += _save({"key": f"ted:{number}", "kind": "request", "source": "ted", "status": "new", "title": title, "company": _line(_own_words(notice.get("buyer-name")), 160),
                      "place": _line(", ".join(dict.fromkeys(notice.get("buyer-country") or [])), 60), "link": f"https://ted.europa.eu/en/notice/-/detail/{number}", "about": _text(_own_words(notice.get("description-lot")), 1500),
                      "deadline": until, "posted": _day(notice.get("publication-date"))})
    return new


def find_hn():
    since = int(time.time()) - 60 * 86400
    answer = _json("https://hn.algolia.com/api/v1/search_by_date?" + urllib.parse.urlencode({"query": '"SEEKING FREELANCER"', "tags": "comment", "hitsPerPage": 100, "numericFilters": f"created_at_i>{since}"}))
    new = 0
    for post in answer.get("hits") or []:
        text = _text(post.get("comment_text"), 1500)
        if not re.match(r"\W*SEEKING (?:A )?FREELANCER", text, re.I) or not MAKER.search(text) or not str(post.get("objectID")).isdigit():
            continue
        email = next(iter(fu.EMAIL_RE.findall(text)), "").lower()
        new += _save({"key": f"hn:{post['objectID']}", "kind": "request", "source": "hn", "status": "new", "title": re.sub(r"^\W*SEEKING (?:A )?FREELANCER\W*", "", text.split("\n")[0], flags=re.I)[:200] or "Seeking a freelancer",
                      "company": _line(post.get("author"), 60), "email": email, "link": f"https://news.ycombinator.com/item?id={post['objectID']}", "about": text, "posted": _day(post.get("created_at"))})
    return new


def find_wwr():
    new = 0
    for feed in ("remote-design-jobs", "remote-front-end-programming-jobs", "remote-full-stack-programming-jobs", "remote-sales-and-marketing-jobs"):
        try:
            items = list(ElementTree.fromstring(_fetch(f"https://weworkremotely.com/categories/{feed}.rss")).iter("item"))
        except ElementTree.ParseError:
            raise FollowupError("We Work Remotely gave an answer Harvey could not read.") from None
        for item in items:
            title, link = _line(item.findtext("title"), 200), _web(item.findtext("link"))
            if (item.findtext("type") or "").strip().lower() != "contract" or not MAKER.search(title) or NOT_OURS.search(title) or not link:
                continue                                    # a contract can go to a studio; a full-time job cannot
            company, _, role = title.partition(": ")
            try:
                posted = parsedate_to_datetime(item.findtext("pubDate") or "").date().isoformat()
            except (TypeError, ValueError):
                posted = ""
            if posted and posted < _since(45)[:10]:
                continue
            new += _save({"key": f"wwr:{link}", "kind": "request", "source": "wwr", "status": "new", "title": role or title, "company": company if role else "", "link": link,
                          "place": _line(item.findtext("region"), 60), "about": _text(item.findtext("description"), 1500), "posted": posted})
    return new


def find_freelancer():
    from app.services import freelancer_search, lead_autopilot as pilot
    from app.services.lead_engine_service import LeadEngineError
    if not freelancer_search.configured():
        raise FollowupError("Freelancer is not connected.")
    rules, new = pilot.settings(), 0
    words, markets = pilot.keywords_list(rules), pilot.countries(rules)
    for word in words:
        try:
            projects = freelancer_search.search(word)
        except LeadEngineError as error:
            raise FollowupError(str(error)) from None
        for p in projects:
            top = pilot._usd(p.get("budget_maximum") or p.get("budget_minimum"), p.get("currency"))
            if not p.get("url") or (markets and (p.get("client_country") or "") not in markets) or (top is not None and top < rules["min_budget_usd"]) \
                    or not MAKER.search(named := f"{p['title']} {' '.join(p.get('skills') or [])}") or NOT_OURS.search(named) or pilot.LOW_VALUE.search(f"{p['title']} {p['description']}") or (p.get("bid_count") or 0) > rules["max_bids"]:
                continue
            posted = datetime.fromtimestamp(int(p["posted_at"]), timezone.utc).date().isoformat() if str(p.get("posted_at") or "").isdigit() else ""
            low, high = p.get("budget_minimum"), p.get("budget_maximum")
            new += _save({"key": f"freelancer:{p['id']}", "kind": "request", "source": "freelancer", "status": "new", "title": _line(p["title"], 200), "company": "", "link": p["url"],
                          "place": ", ".join(x for x in (p.get("client_city"), p.get("client_country_name")) if x)[:60], "about": _text(p["description"], 1500), "posted": posted,
                          "worth": f"{p.get('currency') or ''} {'–'.join(f'{float(x):,.0f}' for x in (low, high) if x)}".strip() if low or high else ""})
    return new


def find_requests(now, problems):
    finders = {"contracts": find_contracts, "tenders": find_tenders, "ted": find_ted, "hn": find_hn, "wwr": find_wwr, "freelancer": find_freelancer}
    new = 0
    for source in REQUEST_SOURCES:
        if source not in now["sources"] or JOB["stop"]:
            continue
        JOB["step"] = f"Reading {SOURCES[source]}"
        try:
            new += finders[source]()
        except FollowupError as error:
            problems.append(f"{SOURCES[source]}: {error}")
        except Exception as error:                          # one source with a changed format must not stop the others
            problems.append(f"{SOURCES[source]}: its answer could not be used ({type(error).__name__}).")
    fu._db("UPDATE lead_finder_state SET last_requests_at = CURRENT_TIMESTAMP WHERE id = 1")
    fu._db("UPDATE found_leads SET status = 'hidden', note = 'The deadline passed' WHERE kind = 'request' AND status = 'new' AND deadline != '' AND deadline < date('now')")
    return new


# ---------------------------------------------------------------- into the scoring line

def sent_today():
    return fu._db("SELECT COUNT(*) AS n FROM found_leads WHERE status IN ('sent', 'added') AND sent_day = ?", (datetime.now().date().isoformat(),), "one")["n"]


def feed(limit, start=True, ids=None):
    """Send up to `limit` waiting businesses into scoring. Ones Harvey already has are marked, and do not count. `ids`: only these."""
    sent, only = 0, f" AND id IN ({','.join(map(str, map(int, ids)))})" if ids is not None else ""
    while sent < limit:
        rows = fu._db(f"SELECT * FROM found_leads WHERE kind = 'business' AND status = 'waiting'{only} ORDER BY id LIMIT ?", (limit - sent,), "all")
        if not rows:
            break
        asked = [{"company": r["company"], "website": r["website"], "email": r["email"], "phone": r["phone"], "city": r["place"], "niche": r["trade"]} for r in rows]
        for row, (scored_id, why) in zip(rows, line.add_rows(line.FOUND, asked, start=start, keep_known=False)):
            fu._db("UPDATE found_leads SET status = ?, note = ?, scored_id = ?, sent_day = ? WHERE id = ?",
                   ("known" if why else "sent", why, scored_id, "" if why else datetime.now().date().isoformat(), row["id"]))
            sent += not why
    return sent


def _run(place="", trade="", auto=False):
    now, problems, found, asked = settings(), [], 0, 0
    try:
        stale = not now["last_requests_at"] or now["last_requests_at"] < (datetime.now(timezone.utc) - timedelta(hours=4)).strftime("%Y-%m-%d %H:%M:%S")
        if not place and (stale or not auto):
            asked = find_requests(now, problems)
        until = max(now["daily_goal"], 0 if auto else sent_today() + ORDERED)
        left = lambda: until - sent_today()
        waiting = lambda: fu._db("SELECT COUNT(*) AS n FROM found_leads WHERE kind = 'business' AND status = 'waiting'", (), "one")["n"]
        for source, search, most in (("map", search_map, SEARCHES_A_RUN), ("web", search_web, 1)):
            if source not in now["sources"]:
                continue
            for _ in range(1 if place else most):
                if JOB["stop"] or (not place and waiting() >= left()):
                    break
                target = (place, trade) if place else _next_search(source, now)
                if not target:
                    break
                JOB["step"] = f"{SOURCES[source]}: {TRADES[target[1]][0]} in {target[0]}"
                try:
                    found += search(*target)
                except (FollowupError, hunter.LeadHunterError) as error:
                    problems.append(f"{SOURCES[source]}: {error}")
                    if not re.search(r"does not know", str(error)):
                        break                               # busy or offline: leave it alone until the next round
                    _searched(source, *target, 0)
                time.sleep(2)
        JOB["step"] = "Sending them to scoring"
        room = max(0, left())
        sent = feed(room, start=not auto) if room else 0
        looked, has_site, problem = verify(step=lambda text: JOB.update(step=text), stopped=lambda: JOB["stop"])
        problems += [problem] if problem else []
        if has_site and left() > 0:
            sent += feed(left(), start=not auto)
        JOB["step"] = "Writing first emails for businesses without a website"
        drafted, problem = push()
        problems += [problem] if problem else []
        kept = waiting()
        note = f"{found} new businesses and {asked} new requests found; {sent} sent to scoring." + (f" {has_site} of {looked} without a website on the map do have one." if looked else "") + (f" {drafted} without a website got a drafted first email." if drafted else "") + (f" {kept} wait for tomorrow: today's limit is {now['daily_goal']}." if kept and left() <= 0 else "")
    except FollowupError as error:
        note = f"Stopped: {error}"
    except Exception as error:                              # the scheduler must live on
        note = f"The search failed ({type(error).__name__})."
    finally:
        JOB.update(running=False, step="", stop=False)
    fu._db("UPDATE lead_finder_state SET last_run_at = CURRENT_TIMESTAMP, note = ? WHERE id = 1", (" ".join([note, *dict.fromkeys(problems)])[:900],))


def start(place="", trade="", auto=False):
    """Search now, in the background: one city and trade, or whatever is next."""
    place = " ".join(str(place).split())[:80]
    if place and trade not in TRADES:
        raise FollowupError("Choose the kind of business.")
    with LOCK:
        if JOB["running"]:
            raise FollowupError("Harvey is already searching.")
        JOB.update(running=True, step="Starting", stop=False)
    threading.Thread(target=_run, args=(place, trade, auto), daemon=True).start()


def order(place="", trade=""):
    """The owner asks for leads in words. Without a trade, one not yet searched in that place. Returns what Harvey says."""
    now = settings()
    if place and not trade:
        done = {r["trade"] for r in fu._db("SELECT trade FROM lead_finder_searches WHERE place = ?", (place,), "all")}
        trade = next((t for t in now["trades"] if t not in done), (now["trades"] or list(TRADES))[0])
    start(place, trade)
    most = max(now["daily_goal"] - sent_today(), ORDERED)
    return f"On it. Searching {TRADES[trade][0].lower()} in {place}." if place else f"On it. Up to {most} businesses go to scoring now. The good ones get a drafted email under First emails."


def stop():
    JOB["stop"] = True


def schedule():
    """From the scheduler: search by itself while today's goal is not reached."""
    now = settings()
    if not now["enabled"] or JOB["running"]:
        return
    if now["last_run_at"] and now["last_run_at"] > (datetime.now(timezone.utc) - timedelta(minutes=EVERY_MINUTES)).strftime("%Y-%m-%d %H:%M:%S"):
        return
    start(auto=True)


# ---------------------------------------------------------------- the page

TABS = {"business": "kind = 'business' AND status IN ('waiting', 'sent')", "no_website": "status = 'no_website'", "request": "kind = 'request' AND status = 'new'",
        "added": "status = 'added'", "known": "status = 'known'"}


def overview(tab="request", q="", limit=150):
    now, like = settings(), f"%{q.strip()}%"
    counts = {t: fu._db(f"SELECT COUNT(*) AS n FROM found_leads WHERE {where}", (), "one")["n"] for t, where in TABS.items()}
    order = "CASE WHEN deadline = '' THEN '9' ELSE deadline END, posted DESC, id DESC" if tab == "request" else "id DESC"
    rows = [dict(r) for r in fu._db(f"""SELECT * FROM found_leads WHERE {TABS[tab]} AND (company LIKE ? OR title LIKE ? OR place LIKE ? OR trade LIKE ? OR website LIKE ?)
                                        ORDER BY {order} LIMIT ?""", (like,) * 5 + (limit,), "all")]
    scored = {r["id"]: r for r in fu._db("SELECT id, status, score, note FROM scored_leads WHERE file = ?", (line.FOUND,), "all")} if tab == "business" else {}
    needed = line.state()["pass_mark"] + 1
    for row in rows:
        result = scored.get(row["scored_id"])
        row["score"] = result["score"] if result and result["status"] == "done" else None
        row["scoring"] = result["status"] if result else ""
    passed = fu._db("SELECT COUNT(*) AS n FROM scored_leads WHERE file = ? AND status = 'done' AND score >= ?", (line.FOUND, needed), "one")["n"]
    return {"leads": rows, "counts": counts, "settings": now, "running": JOB["running"], "step": JOB["step"], "sent_today": sent_today(), "passed": passed, "needed": needed,
            "waiting": fu._db("SELECT COUNT(*) AS n FROM found_leads WHERE status = 'waiting'", (), "one")["n"],
            "trades": {k: v[0] for k, v in TRADES.items()}, "sources": SOURCES}


def look_up(lead_id):
    """The owner asks to look for one business's website again."""
    row = _found(lead_id)
    if row["status"] != "no_website":
        raise FollowupError("Only a business without a website can be looked up.")
    _looked, found, _problem = verify([lead_id])
    now = _found(lead_id)
    return now["note"] if found or now["status"] != "no_website" else "Harvey found no website that it could confirm."


def _found(lead_id):
    row = fu._db("SELECT * FROM found_leads WHERE id = ?", (lead_id,), "one")
    if not row:
        raise FollowupError("That lead is gone.")
    return dict(row)


def hide(lead_id):
    if _found(lead_id)["status"] == "added":
        raise FollowupError("This lead is already in your leads.")
    fu._db("UPDATE found_leads SET status = 'hidden' WHERE id = ?", (lead_id,))


def add(lead_id):
    """The owner takes it: a new row in the leads sheet."""
    row = _found(lead_id)
    if row["status"] == "added":
        raise FollowupError("This lead is already in your leads.")
    if row["email"] and fu._suppressed(row["email"]):
        raise FollowupError("This address asked not to be contacted.")
    host = web_checks.domain_of(row["website"])
    where = next((kind for kind in ("facebook", "instagram") if host.endswith(f"{kind}.com")), "website")
    fu.add_lead(line.sheet_values({"company": row["company"] or row["title"][:100], "email": row["email"], "phone": row["phone"], **({"facebook" if "facebook." in row["social"] else "instagram": row["social"]} if row["social"] else {}), where: row["website"]}))
    fu._db("UPDATE found_leads SET status = 'added', sent_day = '' WHERE id = ?", (lead_id,))
