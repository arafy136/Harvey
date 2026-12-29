"""The monthly number in a first email: what it adds up to when a few customers a month go elsewhere. It is always written
as "if", with the customers and the amount behind it, because nobody outside the business knows its real loss. The numbers
per kind of business are the owner's own and can be changed on the First emails page.
"""

import json
import re

from app.services import followup_service as fu

# kind: (label, what it is recognised by, customers a month, value of one customer)
KINDS = {
    "restaurants": ("Restaurants", r"restaurant|grill|diner|pizz|sushi|food|bistro|steak|bbq", 20, 30),
    "cafes": ("Cafés and bakeries", r"caf[eé]|coffee|baker|tea ?house|dessert|donut", 40, 12),
    "garages": ("Garages and car services", r"garage|\bcar |auto|tyre|tire|mechanic|motor", 5, 200),
    "painters": ("Painters, gardeners, cleaners", r"paint|garden|landscap|clean|wash|maid|janitor|junk|lawn", 3, 350),
    "beauty": ("Salons and beauty", r"salon|beauty|barber|spa\b|massage|tattoo|nail", 8, 60),
    "dentists": ("Dentists and clinics", r"\bdent|clinic|doctor|medical|physio|chiro|\bvet", 3, 300),
    "fitness": ("Gyms and studios", r"gym|fitness|yoga|pilates|dance|martial", 5, 60),
    "lawyers": ("Lawyers and accountants", r"\blaw|attorney|solicitor|accountan|\btax\b|notary", 2, 800),
    "property": ("Estate agents and architects", r"estate|realt|architect|propert|surveyor", 1, 2500),
    "flooring": ("Flooring and builders", r"floor|build|roof|carpent|tile|contractor|construct|remodel|window install", 1, 3000),
    "plumbers": ("Plumbers, electricians, heating", r"plumb|electric|heating|hvac|locksmith", 4, 300),
    "hotels": ("Hotels and guest houses", r"hotel|guest ?house|motel|lodg|\bb&b", 5, 180),
    "schools": ("Schools and childcare", r"school|childcare|child care|nursery|tutor|academy|daycare", 2, 400),
    "photo": ("Photographers and caterers", r"photograph|cater|event|wedding", 2, 500),
    "shops": ("Shops", r"shop|store|boutique|furniture|jewel|florist|gift|cloth", 15, 45),
    "other": ("Every other business", r"$^", 4, 150),
}
START = "A rough number:"
LINE = re.compile(r"A rough number: if only [\d,]+ customers? a month (?:goes|go) elsewhere because of this, at about \S+ each, that is around \S+ missing every month\. You know your own numbers better, so we can check them together on the call\.")


def create_estimate_table(cursor):
    cursor.execute("CREATE TABLE IF NOT EXISTS email_estimate (id INTEGER PRIMARY KEY CHECK (id = 1), enabled INTEGER NOT NULL DEFAULT 1, numbers TEXT NOT NULL DEFAULT '{}')")
    cursor.execute("INSERT OR IGNORE INTO email_estimate (id) VALUES (1)")


def settings():
    row = fu._db("SELECT * FROM email_estimate WHERE id = 1", (), "one")
    own = json.loads(row["numbers"])
    return {"enabled": bool(row["enabled"]), "kinds": [{"key": k, "label": v[0], "customers": own.get(k, v[2:])[0], "value": own.get(k, v[2:])[1]} for k, v in KINDS.items()]}


def update(enabled=None, numbers=None):
    """Save, and bring every unsent draft in line. Returns the settings and how many drafts changed."""
    if numbers is not None:
        clean = {}
        for key, pair in numbers.items():
            if key not in KINDS or len(pair) != 2 or not 1 <= int(pair[0]) <= 1000 or not 1 <= int(pair[1]) <= 100_000:
                raise fu.FollowupError("Use 1 to 1,000 customers and an amount of 1 to 100,000.")
            clean[key] = [int(pair[0]), int(pair[1])]
        fu._db("UPDATE email_estimate SET numbers = ? WHERE id = 1", (json.dumps(clean),))
    if enabled is not None:
        fu._db("UPDATE email_estimate SET enabled = ? WHERE id = 1", (int(enabled),))
    return {**settings(), "changed": refresh()}


def kind_of(*texts):
    """The first text that says it decides: the trade first, then the company's own name."""
    for text in texts:
        for key, (_label, pattern, *_n) in KINDS.items():
            if text and re.search(pattern, str(text), re.I):
                return key
    return "other"


def _currency(place, address=""):
    """The money of the lead's country, from its city or the ending of its own web or email address."""
    place = str(place or "") or next((country for end, country in ((".uk", "UK"), (".ie", "Ireland"), (".ca", "Canada"), (".au", "Australia")) if str(address or "").lower().rstrip("/").endswith(end)), "")
    for sign, pattern in (("£", r"\bUK\b|United Kingdom|England|Scotland|Wales"), ("€", r"Ireland|Germany|France|Spain|Italy|Netherlands|Belgium|Austria|Portugal|Finland"), ("CA$", r"Canada"), ("A$", r"Australia")):
        if re.search(pattern, place, re.I):
            return sign
    return "$"


def sentence(lead_id, company="", address=""):
    """The sentence for this lead, or '' when the owner switched it off."""
    now = settings()
    if not now["enabled"]:
        return ""
    row = fu._db("SELECT asked FROM scored_leads WHERE lead_id = ? ORDER BY id DESC LIMIT 1", (lead_id,), "one")
    found = None if row else fu._db("SELECT trade, place FROM found_leads WHERE lead_id = ? LIMIT 1", (lead_id,), "one")        # never scored: it has no website
    asked = json.loads(row["asked"]) if row else {"niche": found["trade"], "city": found["place"]} if found else {}
    kind = next(k for k in now["kinds"] if k["key"] == kind_of(asked.get("niche"), company))
    sign, people = _currency(asked.get("city") or asked.get("country"), address), kind["customers"]
    return (f"{START} if only {people:,} customer{'s' if people != 1 else ''} a month {'go' if people != 1 else 'goes'} elsewhere because of this, at about {sign}{kind['value']:,} each, "
            f"that is around {sign}{people * kind['value']:,} missing every month. You know your own numbers better, so we can check them together on the call.")


def put(body, said):
    """The email with this sentence in place of an older one, or before the good news and the invitation."""
    bare = re.sub(r"\n{3,}", "\n\n", LINE.sub("", body))
    if not said:
        return bare
    if START in bare:                                       # the owner wrote their own version of it: leave it
        return body
    spot = next((i for i in (bare.find("\n\nThe good news is"), bare.find("\n\nI'd be happy to jump on")) if i > 0), -1)
    return body if spot < 0 else f"{bare[:spot]}\n\n{said}{bare[spot:]}"


def refresh():
    """Every draft nobody sent yet gets today's sentence. Returns how many changed."""
    changed = 0
    for row in fu._db("SELECT d.id, d.lead_id, d.body, d.to_email, l.company FROM first_emails d JOIN followup_leads l ON l.id = d.lead_id WHERE d.status = 'draft' AND l.first_sent_at IS NULL", (), "all"):
        body = put(row["body"], sentence(row["lead_id"], row["company"], row["to_email"]))
        if body != row["body"]:
            fu._db("UPDATE first_emails SET body = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ? AND status = 'draft'", (body, row["id"]))
            changed += 1
    return changed
