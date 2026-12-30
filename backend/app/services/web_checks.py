"""Facts Harvey can check itself, without an AI: DNS, domain registration (RDAP) and public web pages.

Everything here only reads public information. Page content is untrusted data: it is parsed for
emails, phones, links and text, never followed as instructions. Requests to private, loopback or
link-local addresses are refused so a crafted URL cannot reach the owner's own network.
"""

import ipaddress
import json
import re
import socket
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser

USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,24}")
GLUED_PHONE = re.compile(r"^(?:\d{3}[-.]?)?\d{3}[-.]\d{4}(?=[A-Za-z])")          # "555-0100info@..." is a phone number and an address
PHONE_RE = re.compile(r"(?:\+\d{1,3}[\s.-]?)?(?:\(\d{2,4}\)|\d{2,4})[\s.-]\d{3,4}[\s.-]\d{3,4}")
NOT_EMAIL = re.compile(r"\.(png|jpe?g|gif|webp|svg|css|js)$|@(example\.|sentry|wixpress|domain\.com|email\.com)", re.I)
PAGE_WORDS = ("team", "about", "contact", "people", "leadership", "staff", "our-firm", "firm", "professionals",
              "attorneys", "lawyers", "management", "founder", "who-we-are", "meet")
SOCIAL_HOSTS = {"facebook.com": "Facebook", "instagram.com": "Instagram", "linkedin.com": "LinkedIn",
                "x.com": "X", "twitter.com": "X", "tiktok.com": "TikTok", "youtube.com": "YouTube",
                "pinterest.com": "Pinterest", "behance.net": "Behance"}
MAIL_PROVIDERS = (("porkbun.com", "Porkbun email forwarding"), ("google.com", "Google Workspace"),
                  ("googlemail.com", "Google Workspace"), ("outlook.com", "Microsoft 365"),
                  ("zoho", "Zoho Mail"), ("secureserver.net", "GoDaddy email"), ("privateemail.com", "Namecheap email"),
                  ("registrar-servers.com", "Namecheap forwarding"), ("protonmail", "Proton Mail"),
                  ("mxroute", "MXroute"), ("titan.email", "Titan email"), ("improvmx", "ImprovMX forwarding"),
                  ("forwardemail", "Forward Email"), ("hostinger", "Hostinger email"), ("mimecast", "Mimecast"),
                  ("pphosted", "Proofpoint"))


class CheckError(Exception):
    pass


def _public_host(host):
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        raise CheckError(f"{host} does not resolve.") from None
    for info in infos:
        address = ipaddress.ip_address(info[4][0].split("%")[0])
        if address.is_private or address.is_loopback or address.is_link_local or address.is_reserved or address.is_multicast:
            raise CheckError(f"{host} points to a private address; Harvey will not open it.")


def _get(url, accept="text/html", limit=1_500_000, timeout=15):
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise CheckError("Only http and https addresses can be checked.")
    _public_host(parts.hostname)
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": accept,
                                                   "Accept-Language": "en-US,en;q=0.8"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            final = response.geturl()
            final_host = urllib.parse.urlsplit(final).hostname
            if final_host and final_host != parts.hostname:
                _public_host(final_host)
            return final, response.headers.get("Content-Type", ""), response.read(limit)
    except urllib.error.HTTPError as error:
        raise CheckError(f"{url} answered {error.code}.") from None
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise CheckError(f"{url} could not be opened ({getattr(error, 'reason', error)}).") from None


def domain_of(value):
    value = (value or "").strip().lower()
    if not value:
        return ""
    if "://" not in value:
        value = "http://" + value
    host = urllib.parse.urlsplit(value).hostname or ""
    return host[4:] if host.startswith("www.") else host


# ---------------------------------------------------------------- DNS and registration

def dns(name, record="MX"):
    """DNS over HTTPS (Google, then Cloudflare). Returns the answer data strings, or None if unknown."""
    query = urllib.parse.urlencode({"name": name, "type": record})
    for url in (f"https://dns.google/resolve?{query}", f"https://cloudflare-dns.com/dns-query?{query}"):
        request = urllib.request.Request(url, headers={"Accept": "application/dns-json", "User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                payload = json.loads(response.read(200_000))
        except Exception:
            continue
        wanted = {"A": 1, "MX": 15, "TXT": 16, "NS": 2}.get(record)
        return [a.get("data", "") for a in payload.get("Answer") or [] if wanted is None or a.get("type") == wanted]
    return None  # unknown, not "no records"


def mail_setup(domain):
    records = dns(domain, "MX")
    if records is None:
        return {"checked": False}
    hosts = sorted({re.sub(r"^\d+\s+", "", r).rstrip(".").lower() for r in records if r})
    provider = next((name for marker, name in MAIL_PROVIDERS if any(marker in h for h in hosts)), "Other" if hosts else "")
    return {"checked": True, "accepts_email": bool(hosts), "mx": hosts[:6], "provider": provider}


def registration(domain):
    """Registrar and dates from RDAP (the modern WHOIS). Owner details are usually redacted."""
    try:
        _final, _type, body = _get(f"https://rdap.org/domain/{urllib.parse.quote(domain)}",
                                   accept="application/rdap+json, application/json", limit=500_000)
        data = json.loads(body)
    except (CheckError, ValueError):
        return {"found": False}
    events = {e.get("eventAction"): (e.get("eventDate") or "")[:10] for e in data.get("events") or []}
    registrar = ""
    for entity in data.get("entities") or []:
        if "registrar" in (entity.get("roles") or []):
            for item in (entity.get("vcardArray") or [None, []])[1]:
                if item and item[0] == "fn":
                    registrar = item[3]
    return {"found": True, "registrar": registrar, "created": events.get("registration", ""),
            "updated": events.get("last changed", ""), "expires": events.get("expiration", ""),
            "nameservers": [n.get("ldhName", "").lower() for n in data.get("nameservers") or []][:4]}


# ---------------------------------------------------------------- pages

class _Page(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.text, self.links, self.title, self._skip, self._in_title = [], [], "", 0, False

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "noscript", "svg"):
            self._skip += 1
        elif tag == "title":
            self._in_title = True
        elif tag == "a":
            href = dict(attrs).get("href")
            if href:
                self.links.append(href.strip())
        if tag in ("p", "div", "li", "br", "h1", "h2", "h3", "h4", "tr", "section"):
            self.text.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript", "svg") and self._skip:
            self._skip -= 1
        elif tag == "title":
            self._in_title = False

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        elif not self._skip:
            self.text.append(data)


def read_page(url):
    final, content_type, body = _get(url)
    if "html" not in content_type and "text" not in content_type:
        raise CheckError(f"{url} is not a web page.")
    charset = re.search(r"charset=([\w-]+)", content_type)
    html = body.decode(charset.group(1) if charset else "utf-8", errors="replace")
    parser = _Page()
    parser.feed(html)
    text = re.sub(r"[ \t\r\f\v]+", " ", "".join(parser.text))
    text = re.sub(r"\n\s*\n+", "\n", text).strip()
    emails, phones, socials, links = set(), set(), {}, []
    for href in parser.links:
        lower = href.lower()
        if lower.startswith("mailto:"):
            emails.add(urllib.parse.unquote(href[7:].split("?")[0]).strip())
        elif lower.startswith("tel:"):
            phones.add(urllib.parse.unquote(href[4:]).strip())
        else:
            absolute = urllib.parse.urljoin(final, href)
            host = domain_of(absolute)
            for social_host, name in SOCIAL_HOSTS.items():
                if host == social_host or host.endswith("." + social_host):
                    path = urllib.parse.urlsplit(absolute).path.strip("/")
                    if path and not path.startswith(("sharer", "share", "intent", "dialog")):
                        socials.setdefault(name, absolute.split("?")[0])
            links.append(absolute)
    emails |= {GLUED_PHONE.sub("", e) for e in EMAIL_RE.findall(" ".join(parser.text))}      # word by word: "Email" beside "info@..." is not one address
    emails |= {e for e in map(lambda x: GLUED_PHONE.sub("", x), EMAIL_RE.findall(text)) if not any(x.lower() in e.lower() for x in emails)}
    phones |= {p.strip() for p in PHONE_RE.findall(text)}
    emails = sorted(e.strip(".").lower() for e in emails if not NOT_EMAIL.search(e))
    return {"url": final, "title": parser.title.strip()[:200], "text": text[:30_000], "emails": emails[:30],
            "phones": sorted(phones)[:12], "socials": socials, "links": links}


# Pages most sites and shop platforms keep at fixed addresses; a store's privacy policy and contact
# information usually give the owner's contact email, business name and address (Shopify fills them in).
STANDARD_PAGES = ("/policies/contact-information", "/policies/privacy-policy", "/pages/contact", "/contact",
                  "/pages/about", "/about")


def crawl_site(website, max_pages=8):
    """The homepage plus the pages most likely to name people or the owner: team, about, contact, policies."""
    site_domain = domain_of(website)
    home = read_page(website if "://" in website else "https://" + website)
    pages = [home]
    wanted = []
    for link in home["links"]:
        if domain_of(link) != site_domain:
            continue
        path = urllib.parse.urlsplit(link).path.lower()
        if any(word in path for word in PAGE_WORDS) and link.split("#")[0] not in wanted:
            wanted.append(link.split("#")[0])
    base = f"{urllib.parse.urlsplit(home['url']).scheme}://{urllib.parse.urlsplit(home['url']).netloc}"
    standard = [base + path for path in STANDARD_PAGES]
    picked = sorted(wanted, key=len)[: max(1, max_pages - 1 - 3)]
    picked += [u for u in standard if u not in picked]
    for link in picked:
        if len(pages) >= max_pages:
            break
        try:
            page = read_page(link)
        except CheckError:
            continue
        if domain_of(page["url"]) == site_domain and all(p["url"] != page["url"] for p in pages):
            pages.append(page)
    emails = sorted({e for p in pages for e in p["emails"]})
    email_pages = {}
    for p in pages:
        for e in p["emails"]:
            email_pages.setdefault(e, p["url"])
    phones = sorted({ph for p in pages for ph in p["phones"]})
    socials = {}
    for p in pages:
        for name, url in p["socials"].items():
            socials.setdefault(name, url)
    return {"pages": [{"url": p["url"], "title": p["title"], "text": p["text"][:8000]} for p in pages],
            "emails": emails, "email_pages": email_pages, "phones": phones, "socials": socials}


def check_domain(domain):
    """Does it exist, who registered it when, does it accept email, is there a website."""
    result = {"domain": domain, "resolves": bool(dns(domain, "A")), "mail": mail_setup(domain),
              "registration": registration(domain)}
    return result


# ---------------------------------------------------------------- email guesses

def name_parts(full_name):
    words = [w for w in re.split(r"[\s,]+", re.sub(r"[^A-Za-z\s,'-]", "", full_name or "")) if w]
    words = [w for w in words if w.lower().rstrip(".") not in {"mr", "mrs", "ms", "dr", "jr", "sr", "ii", "iii"}]
    if not words:
        return "", ""
    first = re.sub(r"[^a-z]", "", words[0].lower())
    last = re.sub(r"[^a-z]", "", words[-1].split("-")[0].lower()) if len(words) > 1 else ""
    return first, last


def email_guesses(full_name, domain):
    first, last = name_parts(full_name)
    if not first or not domain:
        return []
    patterns = [f"{first}"]
    if last:
        patterns = [f"{first}.{last}", f"{first}", f"{first[0]}{last}", f"{first}{last}", f"{first}{last[0]}",
                    f"{first}_{last}", f"{last}"]
    return [f"{p}@{domain}" for p in dict.fromkeys(patterns)]


NAME_PAIR = re.compile(r"\b([A-Z][a-z]{1,20})\s+(?:[A-Z]\.?\s+)?([A-Z][a-zA-Z'\-]{1,30})\b")
FORMATS = ("first.last", "flast", "firstlast", "first_last", "firstl", "first", "last")


def local_part(pattern, first, last):
    if not first or (pattern != "first" and not last):
        return ""
    return {"first.last": f"{first}.{last}", "first": first, "flast": f"{first[0]}{last}",
            "firstlast": f"{first}{last}", "firstl": f"{first}{last[:1]}", "first_last": f"{first}_{last}",
            "last": last}[pattern]


def infer_email_format(texts, emails, domain):
    """Work out a company's email format from its own pages: pair published addresses with names on the pages.

    Returns {"pattern", "proofs", "examples"} only when at least two different addresses agree."""
    names = set()
    for text in texts:
        for first, last in NAME_PAIR.findall(text or ""):
            names.add((re.sub(r"[^a-z]", "", first.lower()), re.sub(r"[^a-z]", "", last.split("-")[0].lower())))
    locals_ = {e.split("@")[0].lower(): e for e in emails if e.lower().endswith("@" + domain)}
    hits = {}
    for first, last in names:
        for pattern in FORMATS[:5]:  # "first" and "last" alone match too much by chance
            local = local_part(pattern, first, last)
            if local in locals_:
                hits.setdefault(pattern, {})[locals_[local]] = f"{first.title()} {last.title()}"
    if not hits:
        return None
    pattern, matched = max(hits.items(), key=lambda item: len(item[1]))
    total = sum(len(m) for m in hits.values())
    if len(matched) < 2 or len(matched) < 0.7 * total:
        return None
    return {"pattern": pattern, "proofs": len(matched),
            "examples": [{"name": n, "email": e} for e, n in list(matched.items())[:3]]}
