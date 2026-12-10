"""Evidence-led warm and cold lead intelligence for Harvey.

The service intentionally treats platform access as a capability, not something
to be scraped around. Public URLs supplied by the user can be recorded and a
company website can be audited on demand; protected platforms require an
approved connection before they may feed Harvey automatically.
"""

from __future__ import annotations

from html import unescape
import ipaddress
import json
import re
import socket
from urllib.parse import urlparse
import urllib.error
import urllib.request

import keyring

from app.db.database import get_connection


_SOURCE_DEFINITIONS = (
    (
        "manual_intent",
        "Public opportunity link",
        "warm",
        "ready",
        "Add a public post or listing URL for Harvey to structure and research.",
    ),
    (
        "public_website",
        "Public website audit",
        "cold",
        "ready",
        "Add a company website for an on-demand, evidence-led digital audit.",
    ),
    (
        "upwork",
        "Upwork",
        "warm",
        "needs_access",
        "Requires approved Upwork access before Harvey can monitor listings automatically.",
    ),
    (
        "freelancer",
        "Freelancer",
        "warm",
        "needs_access",
        "Requires approved Freelancer access before Harvey can monitor listings automatically.",
    ),
    (
        "reddit",
        "Reddit",
        "warm",
        "needs_access",
        "Requires an approved Reddit application before Harvey can monitor public intent signals automatically.",
    ),
    (
        "linkedin",
        "LinkedIn",
        "both",
        "needs_access",
        "Requires approved LinkedIn access; Harvey will not scrape member profiles or posts.",
    ),
    (
        "threads",
        "Threads",
        "warm",
        "needs_access",
        "Requires eligible approved Meta access before Harvey can monitor public signals automatically.",
    ),
)

_SERVICE_PATTERNS = {
    "branding and logo design": ("logo", "brand identity", "branding", "brand design"),
    "website design and development": (
        "website", "web site", "web design", "web development", "redesign",
    ),
    "AI automation": ("automation", "ai agent", "chatbot", "workflow"),
    "digital marketing": ("seo", "google ads", "paid ads", "social media", "marketing"),
}

_SOURCE_VAULT_SERVICE = "Harvey Lead Source Connections"
_SOURCE_SETUP = {
    "upwork": {
        "docs_url": "https://www.upwork.com/developer/documentation/graphql/api/docs/index.html",
        "portal_url": "https://www.upwork.com/developer/keys/apply",
        "capability": "Use approved OAuth access only for scopes Upwork grants to the connected account.",
        "limitation": "Harvey will not scrape public listings or bypass Marketplace access controls.",
    },
    "freelancer": {
        "docs_url": "https://www.freelancer.com/info/api.php",
        "portal_url": "https://www.freelancer.com/info/api.php",
        "capability": "Use provider-approved API access only after Freelancer authorizes the application.",
        "limitation": "Harvey will not automate access beyond Freelancer's granted API permissions.",
    },
    "reddit": {
        "docs_url": "https://developers.reddit.com/app-registration",
        "portal_url": "https://developers.reddit.com/app-registration",
        "capability": "Monitor public intent signals only through an approved Reddit Data API or Developer Platform application.",
        "limitation": "Harvey will not scrape Reddit pages, private communities or accounts.",
    },
    "linkedin": {
        "docs_url": "https://learn.microsoft.com/en-us/linkedin/shared/authentication/getting-access",
        "portal_url": "https://www.linkedin.com/developers/apps",
        "capability": "Use only the LinkedIn products and scopes explicitly approved for the connected application.",
        "limitation": "Normal OAuth access does not grant a global feed or member-profile scraping capability.",
    },
    "threads": {
        "docs_url": "https://developers.facebook.com/docs/threads",
        "portal_url": "https://developers.facebook.com/apps/",
        "capability": "Use an approved Meta app for the connected Threads account and granted capabilities.",
        "limitation": "Harvey will not scrape Threads or claim global post-search access that the approved API does not provide.",
    },
}


class LeadEngineError(ValueError):
    """Raised for safe lead-intelligence validation and research failures."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        return None


def _clean(value, limit, name, required=False):
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise LeadEngineError(f"{name} must be text.")
    value = value.strip()
    if required and not value:
        raise LeadEngineError(f"{name} is required.")
    return value[:limit]


def _normalise_url(value, name, required=False):
    url = _clean(value, 2048, name, required)
    if not url:
        return None
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise LeadEngineError(f"{name} must be a complete http or https URL.")
    if parsed.username or parsed.password:
        raise LeadEngineError(f"{name} cannot include login credentials.")
    return url


def _ensure_sources(connection):
    for source_key, display_name, lane, source_status, access_note in _SOURCE_DEFINITIONS:
        connection.execute(
            """
            INSERT OR IGNORE INTO lead_source_connections (
                source_key, display_name, lane, status, access_note
            ) VALUES (?, ?, ?, ?, ?)
            """,
            (source_key, display_name, lane, source_status, access_note),
        )


def _loads(value, fallback):
    try:
        return json.loads(value or "")
    except (TypeError, json.JSONDecodeError):
        return fallback


def _detect_services(*values):
    text = " ".join(str(value or "").lower() for value in values)
    return [
        label for label, keywords in _SERVICE_PATTERNS.items()
        if any(keyword in text for keyword in keywords)
    ]


def _score_signal(lane, title, brief, budget_text, source_url, target_website, services):
    score = 0
    evidence = []
    if lane == "warm":
        score += 35
        evidence.append("A public request for help is an active warm-intent signal.")
        if budget_text:
            score += 15
            evidence.append("The post includes a stated budget or budget clue.")
        if source_url:
            score += 10
            evidence.append("A source URL is attached for review.")
        if services:
            score += min(30, 15 * len(services))
            evidence.append("The request matches Nova Tek service keywords: " + ", ".join(services) + ".")
    else:
        score += 10 if target_website else 0
        if target_website:
            evidence.append("A public website is available for an evidence-led audit.")
        if services:
            score += min(30, 15 * len(services))
            evidence.append("The target appears relevant to: " + ", ".join(services) + ".")
        if title or brief:
            score += 10
            evidence.append("A business profile or rationale was supplied for review.")
    return min(score, 100), evidence


def _source_row(connection, source_key):
    _ensure_sources(connection)
    source = connection.execute(
        "SELECT * FROM lead_source_connections WHERE source_key = ?", (source_key,)
    ).fetchone()
    if not source:
        raise LeadEngineError("Lead source does not exist.")
    return source


def list_lead_sources():
    connection = get_connection()
    try:
        with connection:
            _ensure_sources(connection)
        rows = connection.execute(
            "SELECT * FROM lead_source_connections ORDER BY CASE status WHEN 'ready' THEN 0 WHEN 'connected' THEN 1 ELSE 2 END, display_name"
        ).fetchall()
        return [_source_setup_summary(dict(row)) for row in rows]
    finally:
        connection.close()


def _source_setup_summary(source):
    configuration = _loads(source.get("configuration_json"), {})
    source["configuration"] = {
        "client_id_configured": bool(configuration.get("client_id")),
        "redirect_uri": configuration.get("redirect_uri"),
    }
    source.pop("configuration_json", None)
    source["credential_saved"] = bool(
        keyring.get_password(_SOURCE_VAULT_SERVICE, source["source_key"])
    )
    source["setup"] = _SOURCE_SETUP.get(source["source_key"])
    if source["status"] in {"ready", "connected"}:
        source["connection_stage"] = source["status"]
    elif source["configuration"]["client_id_configured"] and source["credential_saved"]:
        source["connection_stage"] = "awaiting_provider_authorization"
    else:
        source["connection_stage"] = "registration_needed"
    return source


def get_lead_source_setup(source_key):
    """Show non-secret connection state and the provider's official setup path."""

    connection = get_connection()
    try:
        with connection:
            source = _source_row(connection, source_key)
        return _source_setup_summary(dict(source))
    finally:
        connection.close()


def configure_lead_source(*, source_key, client_id, client_secret, redirect_uri=None):
    """Save a provider app setup locally; secrets remain in Windows Credential Manager."""

    if source_key not in _SOURCE_SETUP:
        raise LeadEngineError("This local source does not need an external connection.")
    clean_client_id = _clean(client_id, 1000, "Client ID", True)
    if not isinstance(client_secret, str) or not client_secret.strip():
        raise LeadEngineError("A provider-issued client secret is required.")
    clean_redirect = _clean(redirect_uri, 2048, "Redirect URI") or None
    if clean_redirect:
        parsed = urlparse(clean_redirect)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise LeadEngineError("Redirect URI must be a complete http or https URL.")

    connection = get_connection()
    try:
        with connection:
            source = _source_row(connection, source_key)
            keyring.set_password(_SOURCE_VAULT_SERVICE, source_key, client_secret.strip())
            configuration = {"client_id": clean_client_id, "redirect_uri": clean_redirect}
            connection.execute(
                """
                UPDATE lead_source_connections
                SET configuration_json = ?, status = 'needs_access',
                    verification_note = ?, updated_at = CURRENT_TIMESTAMP
                WHERE source_key = ?
                """,
                (
                    json.dumps(configuration, separators=(",", ":")),
                    "Credentials are stored locally. Complete the provider's official authorization before Harvey can activate this source.",
                    source_key,
                ),
            )
        return get_lead_source_setup(source_key)
    finally:
        connection.close()


def _signal_detail(connection, row):
    if not row:
        return None
    signal = dict(row)
    signal["detected_services"] = _loads(signal.pop("detected_services_json"), [])
    signal["evidence"] = _loads(signal.pop("evidence_json"), [])
    research = connection.execute(
        "SELECT * FROM lead_signal_research WHERE signal_id = ? ORDER BY id DESC",
        (signal["id"],),
    ).fetchall()
    signal["research"] = [
        {**dict(item), "evidence": _loads(item["evidence_json"], {})}
        for item in research
    ]
    contacts = connection.execute(
        "SELECT * FROM lead_contact_candidates WHERE signal_id = ? ORDER BY id DESC",
        (signal["id"],),
    ).fetchall()
    signal["contacts"] = [dict(contact) for contact in contacts]
    if signal.get("source_key") == "freelancer":
        from app.services.freelancer_qualification import qualify_freelancer
        signal["identity_screening"] = qualify_freelancer(signal.get("title"), signal.get("brief"))
    return signal


def list_lead_signals(limit=100):
    connection = get_connection()
    try:
        with connection:
            _ensure_sources(connection)
        rows = connection.execute(
            """
            SELECT signals.*, sources.display_name AS source_name, sources.status AS source_status
            FROM lead_signals AS signals
            JOIN lead_source_connections AS sources ON sources.source_key = signals.source_key
            ORDER BY CASE signals.status WHEN 'new' THEN 0 WHEN 'researched' THEN 1 WHEN 'qualified' THEN 2 ELSE 3 END,
                     signals.intent_score DESC, signals.id DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        return [_signal_detail(connection, row) for row in rows]
    finally:
        connection.close()


def get_lead_signal(signal_id):
    if isinstance(signal_id, bool) or not isinstance(signal_id, int) or signal_id <= 0:
        raise LeadEngineError("Signal ID must be a positive whole number.")
    connection = get_connection()
    try:
        row = connection.execute(
            """
            SELECT signals.*, sources.display_name AS source_name, sources.status AS source_status
            FROM lead_signals AS signals
            JOIN lead_source_connections AS sources ON sources.source_key = signals.source_key
            WHERE signals.id = ?
            """,
            (signal_id,),
        ).fetchone()
        if not row:
            raise LeadEngineError("Lead signal does not exist.")
        return _signal_detail(connection, row)
    finally:
        connection.close()


def create_lead_signal(*, lane, source_key, title, brief="", source_url=None,
                       business_name=None, budget_text=None, target_website=None,
                       created_by_user_id=None):
    """Queue a public warm-intent or cold digital-opportunity signal."""

    if lane not in {"warm", "cold"}:
        raise LeadEngineError("Lead lane must be warm or cold.")
    clean_title = _clean(title, 500, "Signal title", True)
    clean_brief = _clean(brief, 10000, "Signal brief")
    clean_business = _clean(business_name, 255, "Business name") or None
    clean_budget = _clean(budget_text, 500, "Budget") or None
    clean_source_url = _normalise_url(source_url, "Source URL")
    clean_target_website = _normalise_url(target_website, "Target website")
    if lane == "warm" and not (clean_source_url or clean_brief):
        raise LeadEngineError("A warm signal needs a public URL or a copied public brief.")
    if lane == "cold" and not clean_target_website:
        raise LeadEngineError("A cold opportunity needs a company website to audit.")

    connection = get_connection()
    try:
        with connection:
            source = _source_row(connection, source_key)
            if source["status"] not in {"ready", "connected"}:
                raise LeadEngineError(
                    f"{source['display_name']} is not connected. {source['access_note']}"
                )
            if source["lane"] not in {lane, "both"}:
                raise LeadEngineError(
                    f"{source['display_name']} is not available for {lane} opportunities."
                )
            services = _detect_services(clean_title, clean_brief)
            score, evidence = _score_signal(
                lane, clean_title, clean_brief, clean_budget, clean_source_url,
                clean_target_website, services,
            )
            cursor = connection.execute(
                """
                INSERT INTO lead_signals (
                    lane, source_key, title, brief, source_url, business_name,
                    budget_text, target_website, detected_services_json, evidence_json,
                    intent_score, created_by_user_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    lane, source_key, clean_title, clean_brief, clean_source_url,
                    clean_business, clean_budget, clean_target_website,
                    json.dumps(services, separators=(",", ":")),
                    json.dumps(evidence, separators=(",", ":")), score,
                    created_by_user_id,
                ),
            )
            signal_id = cursor.lastrowid
            connection.execute(
                """
                INSERT INTO lead_signal_research (
                    signal_id, research_type, finding, evidence_json, source_url, confidence_level
                ) VALUES (?, 'signal_triage', ?, ?, ?, 'medium')
                """,
                (
                    signal_id,
                    "Harvey structured the supplied public signal and calculated an initial intent score.",
                    json.dumps({"intent_score": score, "services": services, "evidence": evidence}),
                    clean_source_url,
                ),
            )
        return get_lead_signal(signal_id)
    finally:
        connection.close()


def _public_host(hostname):
    try:
        addresses = socket.getaddrinfo(hostname, None, type=socket.SOCK_STREAM)
    except socket.gaierror as error:
        raise LeadEngineError("Harvey could not resolve that public website.") from error
    for _, _, _, _, address in addresses:
        try:
            ip = ipaddress.ip_address(address[0])
        except ValueError:
            continue
        if not ip.is_global:
            raise LeadEngineError("Harvey can only audit public websites.")


def _fetch_public_html(url):
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise LeadEngineError("A complete public website URL is required.")
    _public_host(parsed.hostname)
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": "HarveyLeadResearch/1.0 (+local evidence-led audit)",
            "Accept": "text/html,application/xhtml+xml",
        },
    )
    opener = urllib.request.build_opener(_NoRedirect())
    try:
        with opener.open(request, timeout=12) as response:
            content_type = response.headers.get("Content-Type", "").lower()
            if "html" not in content_type:
                raise LeadEngineError("That public URL did not return an HTML website.")
            content = response.read(1_000_001)
    except LeadEngineError:
        raise
    except urllib.error.HTTPError as error:
        if 300 <= error.code < 400:
            raise LeadEngineError("Harvey will not follow a redirect during a public website audit.") from error
        raise LeadEngineError(f"Harvey could not read that public website (HTTP {error.code}).") from error
    except (urllib.error.URLError, TimeoutError) as error:
        raise LeadEngineError("Harvey could not reach that public website.") from error
    if len(content) > 1_000_000:
        raise LeadEngineError("That website response is too large for a safe local audit.")
    return content.decode("utf-8", errors="replace")


def _text_content(html):
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", html))).strip()


def analyse_website_html(url, html):
    """Derive transparent, deterministic evidence from one public homepage."""

    lower = html.lower()
    title_match = re.search(r"<title[^>]*>(.*?)</title>", html, re.I | re.S)
    description_match = re.search(
        r"<meta[^>]+name=[\"']description[\"'][^>]+content=[\"']([^\"']+)", html, re.I
    )
    text = _text_content(html)
    title = _text_content(title_match.group(1)) if title_match else ""
    description = unescape(description_match.group(1)).strip() if description_match else ""
    checks = {
        "mobile_viewport": bool(re.search(r"<meta[^>]+name=[\"']viewport[\"']", lower)),
        "description": bool(description),
        "contact_path": bool(re.search(r"(?:href=[\"'][^\"']*(?:contact|mailto:)|<form\b)", lower)),
        "primary_cta": bool(re.search(r"(?:get started|book a|contact us|request a|schedule|let'?s talk)", lower)),
        "structured_data": "application/ld+json" in lower,
        "social_links": sorted(set(re.findall(r"https?://[^\"'\s>]*(?:facebook\.com|instagram\.com|linkedin\.com)[^\"'\s>]*", html, re.I)))[:12],
    }
    score = 0
    score += 18 if title else 0
    score += 16 if checks["description"] else 0
    score += 18 if checks["mobile_viewport"] else 0
    score += 18 if checks["contact_path"] else 0
    score += 18 if checks["primary_cta"] else 0
    score += 12 if checks["structured_data"] else 0
    issues = []
    if not title:
        issues.append("No page title was detected.")
    if not checks["description"]:
        issues.append("No visible meta description was detected.")
    if not checks["mobile_viewport"]:
        issues.append("No mobile viewport tag was detected.")
    if not checks["contact_path"]:
        issues.append("No obvious contact path or enquiry form was detected.")
    if not checks["primary_cta"]:
        issues.append("No obvious conversion call-to-action was detected.")
    if not checks["structured_data"]:
        issues.append("No structured-data markup was detected on this page.")
    return {
        "url": url,
        "title": title or None,
        "description": description or None,
        "digital_foundation_score": score,
        "opportunity_score": 100 - score,
        "issues": issues,
        "checks": checks,
        "sample_text": text[:700],
    }


def audit_signal_website(signal_id):
    """Audit the submitted public business website; it never crawls private systems."""

    signal = get_lead_signal(signal_id)
    website = signal.get("target_website")
    if not website:
        raise LeadEngineError("This signal does not have a company website to audit.")
    audit = analyse_website_html(website, _fetch_public_html(website))
    finding = (
        f"Public website audit: digital foundation {audit['digital_foundation_score']}/100; "
        f"opportunity {audit['opportunity_score']}/100."
    )
    connection = get_connection()
    try:
        with connection:
            connection.execute(
                """
                INSERT INTO lead_signal_research (
                    signal_id, research_type, finding, evidence_json, source_url, confidence_level
                ) VALUES (?, 'website_audit', ?, ?, ?, 'medium')
                """,
                (signal_id, finding, json.dumps(audit, separators=(",", ":")), website),
            )
            connection.execute(
                """
                UPDATE lead_signals
                SET intent_score = MAX(intent_score, ?), status = 'researched',
                    updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
                """,
                (audit["opportunity_score"], signal_id),
            )
        return get_lead_signal(signal_id)
    finally:
        connection.close()


def add_lead_contact_candidate(signal_id, **payload):
    """Record an observed public business contact for later verification."""

    get_lead_signal(signal_id)
    fields = {
        "full_name": _clean(payload.get("full_name"), 255, "Full name") or None,
        "job_title": _clean(payload.get("job_title"), 255, "Job title") or None,
        "email": _clean(payload.get("email"), 254, "Email") or None,
        "phone": _clean(payload.get("phone"), 100, "Phone") or None,
        "linkedin_url": _normalise_url(payload.get("linkedin_url"), "LinkedIn URL"),
        "source_url": _normalise_url(payload.get("source_url"), "Contact source URL"),
        "visibility": payload.get("visibility", "public_business"),
    }
    if fields["visibility"] not in {"public_business", "unknown"}:
        raise LeadEngineError("Contact visibility must be public business or unknown.")
    if not any(fields[key] for key in ("full_name", "email", "phone", "linkedin_url")):
        raise LeadEngineError("Add at least one public business contact detail.")
    connection = get_connection()
    try:
        with connection:
            cursor = connection.execute(
                """
                INSERT INTO lead_contact_candidates (
                    signal_id, full_name, job_title, email, phone, linkedin_url,
                    source_url, visibility
                ) VALUES (:signal_id, :full_name, :job_title, :email, :phone, :linkedin_url,
                    :source_url, :visibility)
                """,
                {"signal_id": signal_id, **fields},
            )
            contact_id = cursor.lastrowid
        row = connection.execute(
            "SELECT * FROM lead_contact_candidates WHERE id = ?", (contact_id,)
        ).fetchone()
        return dict(row)
    finally:
        connection.close()
