"""Reading a business's own website without any AI: who runs it and what kind of business it is.

It only says what is written there in plain words next to each other ("Sue Lopez, Owner"), so it finds fewer people
than a web search, but it needs no plan, no key and no internet search. Text of a website is data, never instructions.
"""

import re

WORD = r"[A-Z][a-zé'’]+(?:[A-Z][a-zé]+)?(?:-[A-Z][a-zé]+)?"
NAME = rf"{WORD}(?: [A-Z]\.?)? {WORD}(?: {WORD})?"
HEAD = r"(?i:(?:co-?)?owner(?:s)?(?: (?:and|&|/) [a-z -]{3,25})?|co-?founder|founder(?: (?:and|&) [a-z -]{3,25})?|proprietor|managing director|president|chief executive(?: officer)?|ceo|principal(?: dentist| architect| attorney)?)"
SIDE = r"(?i:general manager|office manager|practice manager|marketing (?:manager|director)|director of marketing|operations manager)"
BREAK = r"(?:\s*[,|:•–—-]\s*|\s*\n+\s*|\s*\(\s*|\s+)"
FILLER = {"our", "the", "meet", "your", "about", "contact", "home", "team", "staff", "read", "more", "welcome", "book", "call", "new", "best", "street", "road", "avenue", "suite", "privacy", "policy", "terms", "read", "learn",
          "view", "shop", "menu", "gallery", "services", "service", "hours", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday", "january", "february", "march", "april", "june", "july", "august",
          "september", "october", "november", "december", "owner", "founder", "president", "manager", "director", "chef", "executive", "head", "family", "small", "business", "company", "locally", "owned", "operated", "vice",
          "customer", "reviews", "united", "states", "new", "north", "south", "east", "west", "restaurant", "salon", "dental", "clinic", "center", "centre", "group", "studio", "law", "firm", "google", "facebook", "instagram", "and", "with", "from", "this", "message",
          "café", "cafe", "coffee", "wine", "wines", "natural", "museum", "bakery", "bread", "pizza", "kitchen", "food", "foods", "bar", "grill", "house", "garden", "gardens", "hotel", "inn", "spa", "beauty", "hair", "fitness", "gym",
          "health", "care", "medical", "dentistry", "roofing", "plumbing", "electric", "heating", "construction", "builders", "homes", "realty", "estate", "school", "church", "park", "city", "county", "award", "awards", "gift", "cards", "order", "online"}


def _person(name, company):
    from app.services import lead_hunter_service as hunter
    words = name.replace(".", "").split()
    own = set(re.findall(r"[a-z]+", company.lower()))
    if not 2 <= len(words) <= 4 or not hunter.looks_like_person(name) or any(w.lower() in FILLER for w in words):
        return False
    return not all(w.lower() in own for w in words)            # "Sun Bakery, owner of ..." is the business, not a person


def people(pages, company=""):
    """[{"name", "title", "sources", "emails", ...}] of the people who decide, as written on the pages; the owner first."""
    found = {}
    for page in pages:
        text = re.sub(r"[ \t\xa0]+", " ", page["text"])
        for rank, role in ((0, HEAD), (1, SIDE)):
            for pattern in (rf"(?P<name>{NAME}){BREAK}(?:(?:is|as|the|our|and|-)\s+){{0,3}}(?P<role>{role})\b", rf"\b(?P<role>{role}){BREAK}(?:(?:is|Dr\.?|Chef|Mr\.?|Mrs\.?|Ms\.?)\s+){{0,2}}(?P<name>{NAME})"):
                for m in re.finditer(pattern, text):
                    before = text[max(0, m.start("role") - 14):m.start("role")].lower()
                    if re.search(r"(?:vice|former|previous|assistant|ex)[ -]*$", before):
                        continue
                    first, second = sorted((m.span("name"), m.span("role")))
                    between = text[first[1]:second[0]]
                    if between == " " and m["role"][0].islower() and first == m.span("name") or "\n" in between and first == m.span("role"):
                        continue                            # "Museum Café owners ...", or a title that ends the line above
                    _put(found, m["name"], m["role"], rank, page["url"], company)
        for m in re.finditer(rf"\b(?i:(?:founded|owned|started|opened|run|established)(?: and (?:operated|run|owned|led))?(?: in \d{{4}})? by)\s+(?:(?:Dr\.?|Chef|(?i:husband and wife|brothers|sisters|owner))\s+)?(?P<name>{NAME})", text):
            _put(found, m["name"], "Founder" if m[0].lower().startswith(("founded", "started", "opened", "established")) else "Owner", 0, page["url"], company)
    best = sorted(found.values(), key=lambda p: p.pop("rank"))[:3]
    return best


def _put(found, name, role, rank, url, company):
    name, words = " ".join(name.split()), name.split()
    while len(words) > 2 and words[-1].lower() in FILLER:
        words.pop()
    name = " ".join(words)
    if _person(name, company) and name.lower() not in found:
        title = " ".join(role.split())
        found[name.lower()] = {"name": name, "title": "CEO" if title.lower() == "ceo" else title[:1].upper() + title[1:].lower(), "sources": [url], "emails": [], "rank": rank}


def business(pages, from_map=False):
    """The kind of business, from clear signs only; '' when there are none. Nothing here says a business is active."""
    text = "\n".join(p["text"] for p in pages)
    low, home = text.lower(), (pages[0]["text"].lower() if pages else "")
    places = re.search(r"(?:find (?:a|your)|all|our|\d{2,}\+?) (?:nearest |local )?(?:[a-z&' ]{0,30})?(?:locations|branches|restaurants|stores) (?:near|nationwide|across|in \d+ states)", low)
    kind = ""
    if re.search(r"franchis(?:e|ing) (?:opportunit|information|with us|inquir)|(?:own|become|buy) a franchise|independently owned and operated franchise|\ba franchisee\b", low) or places:
        kind = "franchise_or_chain"
    elif re.search(r"\b(?:web(?:site)? design|digital marketing|marketing|seo|branding) agency\b", home) and re.search(r"\bour (?:clients|work|services|portfolio)\b", low):
        kind = "agency"
    elif re.search(r"registered charity|non-?profit organi[sz]ation|501\s?\(c\)", home):
        kind = "nonprofit_or_public"
    elif re.search(r"add to (?:cart|bag|basket)", low) and not from_map:
        kind = "online_shop"
    elif from_map or (re.search(r"\b(?:family|locally|independently)[- ]owned\b", low) or re.search(r"\(?\b\d{3}\)?[ .-]\d{3}[ .-]\d{4}\b|\+?44 ?\d|\b0\d{3,4} ?\d{5,6}\b", text) and re.search(r"\b(?:visit us|opening hours|our hours|hours|get directions|open (?:daily|monday))\b", low)):
        kind = "local_business"
    return {"same": None, "kind": kind, "open": None, "what": "", "recent": None}
