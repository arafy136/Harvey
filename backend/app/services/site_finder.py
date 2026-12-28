"""Has this business really no website? The map often does not know it. Harvey looks at the same name on the map, in a free
list of businesses (places_book) and at the address its name suggests. A website counts only after Harvey opened it and
saw the business there: its phone number, or its name together with its city.

Facebook and Instagram pages are only noted as links from that list. Harvey does not open them. Web search pages are not
used: they gave a program made-up results (tried 2026-12-28).
"""

import re
import time
import unicodedata
import urllib.parse

from app.services import places_book, web_checks

SOCIAL = {"facebook.com": "Facebook", "instagram.com": "Instagram"}
# Pages about many businesses: never somebody's own website.
LISTINGS = re.compile(r"(?:^|\.)(?:facebook|instagram|linkedin|twitter|x|tiktok|youtube|pinterest|threads|yelp|tripadvisor|mapquest|yellowpages|foursquare|doordash|ubereats|grubhub|seamless|postmates|opentable|resy"
                      r"|restaurantji|restaurantguru|menupix|allmenus|menupages|zmenu|sirved|zomato|bbb|manta|chamberofcommerce|loc8nearme|wanderlog|google|bing|apple|waze|openstreetmap|wikipedia|reddit|nextdoor|angi"
                      r"|thumbtack|houzz|homeadvisor|birdeye|yell|superpages|dnb|zoominfo|buzzfile|bizapedia|opencorporates|indeed|glassdoor|groupon|eventbrite|booking|expedia|hotels|airbnb|amazon|etsy|ebay"
                      r"|carfax|repairpal|cylex|hotfrog|brownbook|local|patch|eater|timeout|roadtrippers|untappd|beanhunter|checkle|carwashfinder|findglocal|yably|top-rated|threebestrated|expertise|postmates|slicelife|beyondmenu|citysearch|merchantcircle|toasttab)\.", re.I)
PARKED = re.compile(r"domain (?:is |may be |name )?(?:for sale|parked)|buy this domain|this domain|parked free|website coming soon|account suspended|hugedomains|godaddy\.com/domain", re.I)
SMALL = {"the", "and", "of", "a", "an", "at", "in", "on", "by", "for", "my", "llc", "inc", "ltd", "co", "company", "corp"}
KIND = {"cafe", "coffee", "restaurant", "grill", "bar", "kitchen", "shop", "store", "house", "bakery", "pizza", "salon", "services", "service", "auto", "car", "wash", "roofing", "tile", "tire", "sushi", "food"}


def words(name):
    plain = unicodedata.normalize("NFKD", str(name or "")).encode("ascii", "ignore").decode().lower().replace("&", " and ").replace("'", "").replace("+", " ")
    return re.findall(r"[a-z0-9]+", plain)


def _core(name):
    return [w for w in words(name) if w not in SMALL]


def _digits(phone):
    return re.sub(r"\D", "", str(phone or ""))[-9:]


def name_key(name):
    """Harder Day Coffee and Harder Day Coffee Company are the same key."""
    return " ".join(_core(name))


def proof(lead, page, listed=""):
    """Why this opened page belongs to the business, or ''. `listed`: the list names this website under its "phone" or only its "name"."""
    text = f"{page['title']}\n{page['text']}"
    if PARKED.search(text[:1500]):
        return ""
    phone, digits = _digits(lead.get("phone")), re.sub(r"\D", "", " ".join([*page["phones"], text]))
    said = set(words(text))
    core = _core(lead["company"])
    named = bool(core) and all(w in said for w in core)
    if len(phone) == 9 and phone in digits and any(w in said for w in core):
        return "it shows the same phone number"
    city = words(str(lead.get("place") or "").split(",")[0])
    if named and (listed == "phone" or listed and city and all(w in said for w in city)):
        return "a business list names it, and it shows their name"
    own = [w for w in core if w not in KIND]
    if named and own and city and all(w in said for w in city) and "".join(own) in web_checks.domain_of(page["url"]).replace("-", "").replace(".", ""):
        return f"it shows their name and {' '.join(city).title()}"
    return ""


def _read(url, patient):
    """The page. A listed website gets a second try, because one dropped connection must not turn into "no website"."""
    try:
        return web_checks.read_page(url)
    except web_checks.CheckError as error:
        if not patient or re.search(r"answered 4", str(error)):
            raise
    time.sleep(2)
    return web_checks.read_page(url)


def _open(lead, url, listed=""):
    """The website's own address and the proof, or None. Also looks at the contact page, where most phone numbers are."""
    host = web_checks.domain_of(url)
    if not host or LISTINGS.search("." + host):
        return None
    try:
        home = _read(url if listed and "://" in url else f"https://{host}/", listed)
    except (web_checks.CheckError, ValueError, UnicodeError):
        return None
    if LISTINGS.search("." + web_checks.domain_of(home["url"])):
        return None
    pages, why = [home], proof(lead, home, listed)
    if not why:
        contact = next((x for x in home["links"] if web_checks.domain_of(x) == web_checks.domain_of(home["url"]) and re.search(r"contact|location|about|visit|find-us", urllib.parse.urlsplit(x).path, re.I)), "")
        if contact:
            try:
                pages.append(web_checks.read_page(contact))
                why = proof(lead, {**pages[1], "title": f"{home['title']} {pages[1]['title']}"}, listed)
            except (web_checks.CheckError, ValueError, UnicodeError):
                pass
    if not why:
        return None
    root = urllib.parse.urlsplit(home["url"])
    return {"website": home["url"].split("?")[0] if listed and len(root.path) > 1 else f"{root.scheme}://{root.netloc}/", "proof": why, "emails": [e for p in pages for e in p["emails"]], "social": {k: v for p in pages for k, v in p["socials"].items() if k.title() in SOCIAL.values()}}


def guesses(lead):
    """Addresses its name suggests, the likeliest first."""
    core, every, city = _core(lead["company"]), [w for w in words(lead["company"]) if w not in ("llc", "inc", "ltd")], "".join(words(str(lead.get("place") or "").split(",")[0]))
    end = [".co.uk", ".com"] if re.search(r"\bUK\b|Kingdom", str(lead.get("place") or "")) else [".com.au", ".com"] if "Australia" in str(lead.get("place") or "") else [".ca", ".com"] if "Canada" in str(lead.get("place") or "") else [".com"]
    names = list(dict.fromkeys(n for n in ("".join(every), "".join(core), "-".join(core), "".join(core) + city) if len(n) > 5))
    out = [n + e for n in names for e in end]
    email = str(lead.get("email") or "").lower()
    if "@" in email and not re.search(r"@(?:gmail|yahoo|hotmail|outlook|aol|icloud|live|msn|proton\w*|comcast|gmx|me)\.", email):
        out.insert(0, email.split("@")[1])
    return out[:7]


def find(lead, near=()):
    """Look for {"company", "phone", "email", "place"}. `near`: websites of businesses with the same name on the map.
    {"website", "proof", "emails", "social", "maybe", "closed"}: `maybe` is a website the list names that Harvey could not confirm."""
    out = {"website": "", "proof": "", "emails": [], "social": {}, "maybe": "", "closed": False}
    if not name_key(lead.get("company")):
        return out
    listed = places_book.look(lead)
    for kind in ("facebook", "instagram"):
        page = next((r[kind] for r in listed if r[kind]), "")
        if page:
            out["social"][kind.title()] = page
    out["emails"] = list(dict.fromkeys(r["email"] for r in listed if r["email"]))
    out["closed"] = bool(listed) and all(r["closed"] for r in listed)
    tried = set()
    for url, known in [*((r["website"], "phone" if r["phone"] and r["phone"] == _digits(lead.get("phone")) else "name") for r in listed if r["website"]), *((u, "") for u in near), *((h, "") for h in guesses(lead))]:
        host = web_checks.domain_of(url)
        if not host or host in tried or len(tried) > 9:
            continue
        tried.add(host)
        found = _open(lead, url, known)
        if found:
            return {**out, "website": found["website"], "proof": found["proof"], "emails": list(dict.fromkeys([*found["emails"], *out["emails"]])), "social": {**found["social"], **out["social"]}}
        if known and not out["maybe"] and not LISTINGS.search("." + host):
            out["maybe"] = url[:300]
    return out
