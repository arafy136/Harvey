"""Public-web company discovery for Harvey's Prospect Finder.

This module intentionally discovers companies, not personal contact details.
Candidates are held locally for review before a user adds one to the pipeline.
"""

from __future__ import annotations

from html import unescape
import re
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlparse, urlunparse
from urllib.request import Request, urlopen
from xml.etree import ElementTree

from app.db.database import get_connection


PUBLIC_WEB_PROVIDER = "bing_rss"
MAX_RESULTS = 20
_EXCLUDED_DOMAINS = {
    "bing.com",
    "facebook.com",
    "instagram.com",
    "linkedin.com",
    "twitter.com",
    "x.com",
    "youtube.com",
    "wikipedia.org",
}
_GENERIC_TITLES = {"about", "home", "homepage", "welcome", "website"}


def _clean_text(value, limit):
    """Convert public result text into a compact local record field."""

    text = unescape(re.sub(r"<[^>]+>", " ", str(value or "")))
    return " ".join(text.split())[:limit]


def _optional_text(value, limit):
    text = _clean_text(value, limit)
    return text or None


def _normalise_site(url):
    parsed = urlparse(str(url or "").strip())
    hostname = (parsed.hostname or "").lower().strip(".")
    if parsed.scheme not in {"http", "https"} or not hostname:
        return None, None
    return urlunparse((parsed.scheme, parsed.netloc, "", "", "", "")), hostname


def _candidate_name(title, hostname):
    clean_title = _clean_text(title, 255)
    for separator in (" | ", " - ", " — ", " :: "):
        if separator in clean_title:
            clean_title = clean_title.split(separator, 1)[0].strip()
    if not clean_title or clean_title.lower() in _GENERIC_TITLES:
        clean_title = hostname.removeprefix("www.").split(".")[0].replace("-", " ")
    return clean_title[:255] or hostname[:255]


def _is_excluded_domain(hostname):
    return any(
        hostname == domain or hostname.endswith(f".{domain}")
        for domain in _EXCLUDED_DOMAINS
    )


def _build_search_query(
    search_query=None,
    industry=None,
    country=None,
    city=None,
    company_size=None,
    service_focus=None,
):
    """Build a company-focused query from a target profile."""

    parts = [
        _optional_text(search_query, 500),
        _optional_text(industry, 255),
        _optional_text(country, 255),
        _optional_text(city, 255),
        _optional_text(company_size, 100),
        _optional_text(service_focus, 255),
    ]
    populated = [part for part in parts if part]
    if not populated:
        raise ValueError("Describe the companies Harvey should look for.")
    if len(" ".join(populated)) < 3:
        raise ValueError("Provide a more specific company search target.")
    quoted_phrases = [
        f'"{part}"' if " " in part else part
        for part in populated
    ]
    # These document/reference results repeatedly impersonate companies when
    # a target contains a common word such as "real". They can never be a
    # company prospect, so exclude them at the source rather than importing
    # and cleaning them later.
    return " ".join((*quoted_phrases, "-dictionary", "-definition", "-wikipedia"))


def _download_search_feed(query):
    """Fetch public web search results without credentials or personal data."""

    url = "https://www.bing.com/search?" + urlencode({"format": "rss", "q": query})
    request = Request(
        url,
        headers={
            "Accept": "application/rss+xml, application/xml;q=0.9, */*;q=0.8",
            "User-Agent": "Harvey Prospect Finder/1.0 (+local business workspace)",
        },
    )
    try:
        with urlopen(request, timeout=12) as response:
            return response.read()
    except (HTTPError, URLError, TimeoutError, OSError) as error:
        raise ValueError(
            "Public web search is unavailable right now. Please try again shortly."
        ) from error


def _parse_search_feed(feed, max_results):
    """Turn an RSS response into deduplicated company candidates."""

    try:
        root = ElementTree.fromstring(feed)
    except ElementTree.ParseError as error:
        raise ValueError("Public web search returned an unreadable response. Please try again.") from error

    candidates = []
    seen_sites = set()
    for item in root.findall(".//item"):
        source_url = _clean_text(item.findtext("link"), 2048)
        website, hostname = _normalise_site(source_url)
        if not website or not hostname or _is_excluded_domain(hostname):
            continue
        dedupe_key = hostname.removeprefix("www.")
        if dedupe_key in seen_sites:
            continue

        source_title = _clean_text(item.findtext("title"), 500)
        summary = _clean_text(item.findtext("description"), 5000)
        candidates.append({
            "name": _candidate_name(source_title, hostname),
            "website": website,
            "source_url": source_url,
            "source_title": source_title or None,
            "summary": summary or None,
        })
        seen_sites.add(dedupe_key)
        if len(candidates) >= max_results:
            break
    return candidates


def _get_search(search_id):
    connection = get_connection()
    try:
        record = connection.execute(
            "SELECT * FROM prospecting_searches WHERE id = ?", (search_id,)
        ).fetchone()
        return dict(record) if record else None
    finally:
        connection.close()


def run_company_discovery(
    *,
    search_query=None,
    industry=None,
    country=None,
    city=None,
    company_size=None,
    service_focus=None,
    max_results=10,
    created_by_user_id=None,
):
    """Search public web results and save the candidate review queue locally."""

    if isinstance(max_results, bool) or not isinstance(max_results, int):
        raise ValueError("Result limit must be a whole number.")
    if not 1 <= max_results <= MAX_RESULTS:
        raise ValueError(f"Result limit must be between 1 and {MAX_RESULTS}.")

    query = _build_search_query(
        search_query, industry, country, city, company_size, service_focus
    )
    candidates = _parse_search_feed(_download_search_feed(query), max_results)
    clean_fields = {
        "search_query": _optional_text(search_query, 500) or query,
        "industry": _optional_text(industry, 255),
        "country": _optional_text(country, 255),
        "city": _optional_text(city, 255),
        "company_size": _optional_text(company_size, 100),
        "service_focus": _optional_text(service_focus, 255),
    }

    connection = get_connection()
    try:
        cursor = connection.cursor()
        cursor.execute(
            """
            INSERT INTO prospecting_searches (
                search_query, industry, country, city, company_size,
                service_focus, provider, result_count, created_by_user_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                clean_fields["search_query"],
                clean_fields["industry"],
                clean_fields["country"],
                clean_fields["city"],
                clean_fields["company_size"],
                clean_fields["service_focus"],
                PUBLIC_WEB_PROVIDER,
                len(candidates),
                created_by_user_id,
            ),
        )
        search_id = cursor.lastrowid
        for candidate in candidates:
            cursor.execute(
                """
                INSERT INTO prospecting_candidates (
                    search_id, name, website, source_url, source_title, summary,
                    industry, country, city
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    search_id,
                    candidate["name"],
                    candidate["website"],
                    candidate["source_url"],
                    candidate["source_title"],
                    candidate["summary"],
                    clean_fields["industry"],
                    clean_fields["country"],
                    clean_fields["city"],
                ),
            )
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()

    return {"search": _get_search(search_id), "candidates": list_discovery_candidates(search_id)}


def list_discovery_searches(limit=12):
    """Return recent, local discovery runs with their review counts."""

    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 50:
        raise ValueError("Search list limit must be between 1 and 50.")
    connection = get_connection()
    try:
        records = connection.execute(
            """
            SELECT searches.*,
                   COUNT(candidates.id) AS candidate_count,
                   SUM(CASE WHEN candidates.status = 'new' THEN 1 ELSE 0 END) AS new_candidate_count
            FROM prospecting_searches AS searches
            LEFT JOIN prospecting_candidates AS candidates
                ON candidates.search_id = searches.id
            GROUP BY searches.id
            ORDER BY searches.created_at DESC, searches.id DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        return [dict(record) for record in records]
    finally:
        connection.close()


def list_discovery_candidates(search_id):
    """Return one discovery queue, including any company already imported."""

    if not _get_search(search_id):
        raise ValueError("Prospect search does not exist.")
    connection = get_connection()
    try:
        records = connection.execute(
            """
            SELECT candidates.*, companies.name AS imported_company_name,
                   decisions.decision AS automation_decision,
                   decisions.score AS automation_score,
                   decisions.reasoning AS automation_reasoning,
                   decisions.evidence AS automation_evidence
            FROM prospecting_candidates AS candidates
            LEFT JOIN companies ON companies.id = candidates.imported_company_id
            LEFT JOIN prospecting_candidate_decisions AS decisions
                ON decisions.id = (
                    SELECT latest.id
                    FROM prospecting_candidate_decisions AS latest
                    WHERE latest.candidate_id = candidates.id
                    ORDER BY latest.id DESC
                    LIMIT 1
                )
            WHERE candidates.search_id = ?
            ORDER BY candidates.id ASC
            """,
            (search_id,),
        ).fetchall()
        return [dict(record) for record in records]
    finally:
        connection.close()


def _company_for_candidate(cursor, candidate):
    """Find a pipeline record without relying on a fuzzy third-party match."""

    if candidate["website"]:
        existing = cursor.execute(
            """
            SELECT * FROM companies
            WHERE LOWER(TRIM(website)) = LOWER(TRIM(?))
            """,
            (candidate["website"].rstrip("/"),),
        ).fetchone()
        if existing:
            return existing
    return cursor.execute(
        """
        SELECT * FROM companies
        WHERE LOWER(TRIM(name)) = LOWER(TRIM(?))
          AND LOWER(TRIM(COALESCE(country, ''))) = LOWER(TRIM(COALESCE(?, '')))
        """,
        (candidate["name"], candidate["country"]),
    ).fetchone()


def import_discovery_candidate(candidate_id):
    """Add a reviewed company candidate to the local pipeline with evidence."""

    connection = get_connection()
    try:
        cursor = connection.cursor()
        candidate = cursor.execute(
            "SELECT * FROM prospecting_candidates WHERE id = ?", (candidate_id,)
        ).fetchone()
        if not candidate:
            raise ValueError("Prospect candidate does not exist.")
        if candidate["status"] == "dismissed":
            raise ValueError("Dismissed candidates cannot be added to the pipeline.")
        if candidate["status"] == "imported" and candidate["imported_company_id"]:
            company = cursor.execute(
                "SELECT * FROM companies WHERE id = ?", (candidate["imported_company_id"],)
            ).fetchone()
            if company:
                return {
                    "company": dict(company),
                    "already_in_pipeline": True,
                    "candidate": _get_candidate_after_import(connection, candidate_id),
                }

        company = _company_for_candidate(cursor, candidate)
        already_in_pipeline = company is not None
        if company:
            company_id = company["id"]
        else:
            cursor.execute(
                """
                INSERT INTO companies (
                    name, website, industry, country, city, description, source
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    candidate["name"],
                    candidate["website"],
                    candidate["industry"],
                    candidate["country"],
                    candidate["city"],
                    candidate["summary"],
                    "Prospect Finder — public web discovery",
                ),
            )
            company_id = cursor.lastrowid

        evidence = "\n".join(
            part for part in (
                f"Search result: {candidate['source_title']}" if candidate["source_title"] else None,
                candidate["summary"],
            ) if part
        ) or "Company candidate found through public web discovery."
        cursor.execute(
            """
            INSERT INTO company_research (
                company_id, research_type, finding, evidence, source_url,
                confidence_level, verification_status
            ) VALUES (?, ?, ?, ?, ?, 'low', 'unverified')
            """,
            (
                company_id,
                "public_web_discovery",
                "Company identified by Prospect Finder public web search.",
                evidence,
                candidate["source_url"],
            ),
        )
        cursor.execute(
            """
            UPDATE prospecting_candidates
            SET status = 'imported', imported_company_id = ?, updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (company_id, candidate_id),
        )
        company = cursor.execute("SELECT * FROM companies WHERE id = ?", (company_id,)).fetchone()
        connection.commit()
        return {
            "company": dict(company),
            "already_in_pipeline": already_in_pipeline,
            "candidate": _get_candidate_after_import(connection, candidate_id),
        }
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def _get_candidate_after_import(connection, candidate_id):
    record = connection.execute(
        """
        SELECT candidates.*, companies.name AS imported_company_name
               , decisions.decision AS automation_decision
               , decisions.score AS automation_score
               , decisions.reasoning AS automation_reasoning
               , decisions.evidence AS automation_evidence
        FROM prospecting_candidates AS candidates
        LEFT JOIN companies ON companies.id = candidates.imported_company_id
        LEFT JOIN prospecting_candidate_decisions AS decisions
            ON decisions.id = (
                SELECT latest.id
                FROM prospecting_candidate_decisions AS latest
                WHERE latest.candidate_id = candidates.id
                ORDER BY latest.id DESC
                LIMIT 1
            )
        WHERE candidates.id = ?
        """,
        (candidate_id,),
    ).fetchone()
    return dict(record) if record else None


def dismiss_discovery_candidate(candidate_id):
    """Hide an unsuitable candidate without deleting the discovery audit trail."""

    connection = get_connection()
    try:
        cursor = connection.cursor()
        cursor.execute(
            """
            UPDATE prospecting_candidates
            SET status = 'dismissed', updated_at = CURRENT_TIMESTAMP
            WHERE id = ? AND status = 'new'
            """,
            (candidate_id,),
        )
        if cursor.rowcount != 1:
            candidate = cursor.execute(
                "SELECT status FROM prospecting_candidates WHERE id = ?", (candidate_id,)
            ).fetchone()
            if not candidate:
                raise ValueError("Prospect candidate does not exist.")
            raise ValueError(f"Only new candidates can be dismissed (current status: {candidate['status']}).")
        record = _get_candidate_after_import(connection, candidate_id)
        connection.commit()
        return record
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()
