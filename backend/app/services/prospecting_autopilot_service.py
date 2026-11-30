"""Explainable, local-only automation for Harvey's company prospecting."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import re
from threading import Lock

from app.db.database import get_connection
from app.services.prospecting_service import (
    _build_search_query,
    import_discovery_candidate,
    run_company_discovery,
)


_AUTOPILOT_LOCK = Lock()
_STOP_WORDS = {
    "and", "are", "business", "companies", "company", "custom", "for",
    "from", "into", "services", "service", "the", "that", "their", "with",
}
_COUNTRY_CONFLICT_MARKERS = {
    "united states": (
        "australia", "canada", "united kingdom", "england", "india",
        "new zealand", "singapore", "south africa", "ireland",
    ),
}


def _now():
    return datetime.now(timezone.utc)


def _settings_row(connection):
    connection.execute(
        """
        INSERT OR IGNORE INTO prospecting_autopilot_settings (singleton)
        VALUES (1)
        """
    )
    return connection.execute(
        "SELECT * FROM prospecting_autopilot_settings WHERE singleton = 1"
    ).fetchone()


def _serialise_settings(record):
    settings = dict(record)
    settings["enabled"] = bool(settings["enabled"])
    settings["auto_import_enabled"] = bool(settings["auto_import_enabled"])
    try:
        _build_search_query(
            settings["search_query"],
            settings["industry"],
            settings["country"],
            settings["city"],
            settings["company_size"],
            settings["service_focus"],
        )
        settings["mission_ready"] = True
    except ValueError:
        settings["mission_ready"] = False
    return settings


def _recent_runs(connection, limit=8):
    rows = connection.execute(
        """
        SELECT * FROM prospecting_autopilot_runs
        ORDER BY id DESC
        LIMIT ?
        """,
        (limit,),
    ).fetchall()
    return [dict(row) for row in rows]


def get_autopilot_state():
    """Return the single local mission and its recent explainable runs."""

    connection = get_connection()
    try:
        settings = _settings_row(connection)
        connection.commit()
        return {"settings": _serialise_settings(settings), "runs": _recent_runs(connection)}
    finally:
        connection.close()


def configure_autopilot(
    *,
    enabled,
    search_query,
    industry=None,
    country=None,
    city=None,
    company_size=None,
    service_focus=None,
    run_interval_hours=24,
    max_results=10,
    auto_import_enabled=False,
    auto_import_min_score=80,
):
    """Save a monitored business mission; no external search happens here."""

    if isinstance(run_interval_hours, bool) or not isinstance(run_interval_hours, int):
        raise ValueError("Run interval must be a whole number of hours.")
    if not 1 <= run_interval_hours <= 168:
        raise ValueError("Run interval must be between 1 and 168 hours.")
    if isinstance(max_results, bool) or not isinstance(max_results, int) or not 1 <= max_results <= 20:
        raise ValueError("Result limit must be between 1 and 20.")
    if isinstance(auto_import_min_score, bool) or not isinstance(auto_import_min_score, int):
        raise ValueError("Auto-import score must be a whole number.")
    if not 0 <= auto_import_min_score <= 100:
        raise ValueError("Auto-import score must be between 0 and 100.")
    if enabled:
        _build_search_query(
            search_query, industry, country, city, company_size, service_focus
        )

    clean_query = str(search_query or "").strip()[:500]
    fields = [
        (industry, 255), (country, 255), (city, 255),
        (company_size, 100), (service_focus, 255),
    ]
    clean_fields = [str(value or "").strip()[:limit] or None for value, limit in fields]
    connection = get_connection()
    try:
        with connection:
            connection.execute(
                """
                INSERT INTO prospecting_autopilot_settings (
                    singleton, enabled, search_query, industry, country, city,
                    company_size, service_focus, run_interval_hours, max_results,
                    auto_import_enabled, auto_import_min_score, last_error, updated_at
                ) VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, CURRENT_TIMESTAMP)
                ON CONFLICT(singleton) DO UPDATE SET
                    enabled = excluded.enabled,
                    search_query = excluded.search_query,
                    industry = excluded.industry,
                    country = excluded.country,
                    city = excluded.city,
                    company_size = excluded.company_size,
                    service_focus = excluded.service_focus,
                    run_interval_hours = excluded.run_interval_hours,
                    max_results = excluded.max_results,
                    auto_import_enabled = excluded.auto_import_enabled,
                    auto_import_min_score = excluded.auto_import_min_score,
                    last_error = NULL,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (
                    int(bool(enabled)), clean_query, *clean_fields,
                    run_interval_hours, max_results, int(bool(auto_import_enabled)),
                    auto_import_min_score,
                ),
            )
        return get_autopilot_state()
    finally:
        connection.close()


def _parse_sqlite_time(value):
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc)


def _is_due(settings):
    last_run = _parse_sqlite_time(settings.get("last_run_at"))
    if last_run is None:
        return True
    return _now() >= last_run + timedelta(hours=settings["run_interval_hours"])


def _words(value):
    return {
        word.lower() for word in re.findall(r"[a-zA-Z0-9]{3,}", str(value or ""))
        if word.lower() not in _STOP_WORDS
    }


def _all_terms_match(value, haystack):
    """Require every meaningful term; a lone word must not impersonate a profile."""

    terms = _words(value)
    return sorted(terms) if terms and all(term in haystack for term in terms) else []


def _has_country_conflict(settings, haystack):
    country = str(settings.get("country") or "").lower().strip()
    return any(marker in haystack for marker in _COUNTRY_CONFLICT_MARKERS.get(country, ()))


def _screen_candidate(candidate, settings):
    """Score only observable public-result evidence, never inferred contact data."""

    haystack = " ".join(
        str(candidate.get(field) or "")
        for field in ("name", "website", "source_title", "summary")
    ).lower()
    score = 20 if candidate.get("website") else 0
    evidence = ["Candidate has a public website." if candidate.get("website") else "No public website was returned."]
    matched = []
    industry_terms = _all_terms_match(settings.get("industry"), haystack)
    if settings.get("industry") and not industry_terms:
        return {
            "decision": "needs_review",
            "score": score,
            "reasoning": "Needs review because the public result does not contain the complete target industry phrase.",
            "evidence": " ".join(evidence + ["Public result does not confirm the requested industry."]),
        }
    if _has_country_conflict(settings, haystack):
        return {
            "decision": "needs_review",
            "score": score,
            "reasoning": "Needs review because the public result points to a country outside the saved target market.",
            "evidence": " ".join(evidence + ["Public result contains a conflicting country marker."]),
        }
    for label, value, points in (
        ("industry", settings.get("industry"), 30),
        ("service focus", settings.get("service_focus"), 20),
        ("target terms", settings.get("search_query"), 20),
        ("location", " ".join(filter(None, (settings.get("city"), settings.get("country")))), 15),
    ):
        hits = _all_terms_match(value, haystack)
        if hits:
            score += points
            matched.append(label)
            evidence.append(f"Public result mentions {label}: {', '.join(hits[:5])}.")

    score = min(score, 100)
    decision = "shortlist" if score >= 60 else "needs_review"
    if matched:
        reasoning = f"{decision.replace('_', ' ').title()} based on observable public-result matches for {', '.join(matched)}."
    else:
        reasoning = "Needs review because the public result does not contain enough target-profile evidence."
    return {
        "decision": decision,
        "score": score,
        "reasoning": reasoning,
        "evidence": " ".join(evidence),
    }


def _create_run():
    connection = get_connection()
    try:
        with connection:
            cursor = connection.execute(
                "INSERT INTO prospecting_autopilot_runs (status) VALUES ('running')"
            )
            return cursor.lastrowid
    finally:
        connection.close()


def _complete_run(run_id, *, status, search_id=None, result_count=0, shortlisted_count=0, imported_count=0, summary=None, safe_error_message=None):
    connection = get_connection()
    try:
        with connection:
            connection.execute(
                """
                UPDATE prospecting_autopilot_runs
                SET status = ?, search_id = ?, result_count = ?, shortlisted_count = ?,
                    imported_count = ?, summary = ?, safe_error_message = ?,
                    completed_at = CURRENT_TIMESTAMP
                WHERE id = ?
                """,
                (
                    status, search_id, result_count, shortlisted_count,
                    imported_count, summary, safe_error_message, run_id,
                ),
            )
    finally:
        connection.close()


def _save_candidate_decision(candidate_id, run_id, result):
    connection = get_connection()
    try:
        with connection:
            connection.execute(
                """
                INSERT INTO prospecting_candidate_decisions (
                    candidate_id, autopilot_run_id, decision, score, reasoning, evidence
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    candidate_id, run_id, result["decision"], result["score"],
                    result["reasoning"], result["evidence"],
                ),
            )
    finally:
        connection.close()


def _update_run_state(*, summary=None, error=None):
    connection = get_connection()
    try:
        with connection:
            connection.execute(
                """
                UPDATE prospecting_autopilot_settings
                SET last_run_at = CURRENT_TIMESTAMP, last_result_summary = ?,
                    last_error = ?, updated_at = CURRENT_TIMESTAMP
                WHERE singleton = 1
                """,
                (summary, error),
            )
    finally:
        connection.close()


def run_autopilot(*, force=False):
    """Run one company-discovery cycle, recording every automated decision."""

    if not _AUTOPILOT_LOCK.acquire(blocking=False):
        raise ValueError("Harvey is already running a prospecting cycle.")
    try:
        state = get_autopilot_state()
        settings = state["settings"]
        if not settings["mission_ready"]:
            raise ValueError("Set a complete prospecting mission before Harvey can run.")
        if not force and not settings["enabled"]:
            return {"skipped": True, "reason": "Autopilot is paused.", **state}
        if not force and not _is_due(settings):
            return {"skipped": True, "reason": "The next scheduled cycle is not due yet.", **state}

        run_id = _create_run()
        try:
            discovery = run_company_discovery(
                search_query=settings["search_query"],
                industry=settings["industry"],
                country=settings["country"],
                city=settings["city"],
                company_size=settings["company_size"],
                service_focus=settings["service_focus"],
                max_results=settings["max_results"],
            )
            shortlisted = 0
            imported = 0
            for candidate in discovery["candidates"]:
                assessment = _screen_candidate(candidate, settings)
                _save_candidate_decision(candidate["id"], run_id, assessment)
                if assessment["decision"] == "shortlist":
                    shortlisted += 1
                if settings["auto_import_enabled"] and assessment["score"] >= settings["auto_import_min_score"]:
                    import_discovery_candidate(candidate["id"])
                    imported += 1

            summary = (
                f"Found {len(discovery['candidates'])} company candidates, "
                f"shortlisted {shortlisted}, and added {imported} to the local pipeline."
            )
            _complete_run(
                run_id,
                status="completed",
                search_id=discovery["search"]["id"],
                result_count=len(discovery["candidates"]),
                shortlisted_count=shortlisted,
                imported_count=imported,
                summary=summary,
            )
            _update_run_state(summary=summary)
            return {"skipped": False, "run_id": run_id, "summary": summary, **get_autopilot_state()}
        except ValueError as error:
            message = str(error)
            _complete_run(run_id, status="failed", summary="Prospecting cycle could not complete.", safe_error_message=message)
            _update_run_state(summary="Prospecting cycle could not complete.", error=message)
            raise
        except Exception as error:
            message = "Harvey could not complete this prospecting cycle. Please try again."
            _complete_run(
                run_id,
                status="failed",
                summary="Prospecting cycle could not complete.",
                safe_error_message=message,
            )
            _update_run_state(summary="Prospecting cycle could not complete.", error=message)
            raise ValueError(message) from error
    finally:
        _AUTOPILOT_LOCK.release()


async def run_due_autopilot_loop():
    """Keep scheduled discovery alive while the local Harvey server is running."""

    while True:
        try:
            await asyncio.to_thread(run_autopilot)
        except ValueError:
            # Paused, incomplete, already-running, or temporarily unavailable
            # missions are shown in the dashboard rather than crashing Harvey.
            pass
        await asyncio.sleep(60)
