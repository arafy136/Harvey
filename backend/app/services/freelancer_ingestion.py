"""Import read-only Freelancer search results into the lead review queue."""
import json

from app.db.database import get_connection
from app.services.freelancer_search import search
from app.services.freelancer_qualification import qualify_freelancer
from app.services.lead_engine_service import _ensure_sources, _detect_services, _score_signal


def search_and_save(query, actor_id, max_matches=None):
    # Network access happens before the write transaction. A failure saves nothing.
    projects = search(query)
    connection = get_connection()
    created, duplicates, excluded, review = 0, 0, 0, 0
    try:
        connection.execute("BEGIN IMMEDIATE")
        _ensure_sources(connection)
        connection.execute("UPDATE lead_source_connections SET status='connected', last_verified_at=CURRENT_TIMESTAMP, verification_note=? WHERE source_key='freelancer'",
                           ("Read-only project search succeeded.",))
        for project in projects:
            if max_matches is not None and created + duplicates >= max_matches:
                break
            identity = qualify_freelancer(project["title"], project["description"])
            if identity["status"] != "qualified":
                if identity["status"] == "reference_only": excluded += 1
                else: review += 1
                continue
            if connection.execute("SELECT 1 FROM freelancer_lead_imports WHERE project_id=?", (project["id"],)).fetchone():
                duplicates += 1
                continue
            title = project["title"]
            brief = project["description"]
            url = project["url"]
            currency = project.get("currency")
            low, high = project.get("budget_minimum"), project.get("budget_maximum")
            budget = f"{currency or 'Unknown currency'} {low}–{high}" if low is not None and high is not None else (currency or None)
            services = _detect_services(title, brief)
            score, evidence = _score_signal("warm", title, brief, budget, url, None, services)
            cursor = connection.execute("""INSERT INTO lead_signals
                (lane, source_key, title, brief, source_url, business_name, target_website, budget_text, detected_services_json, evidence_json, intent_score, created_by_user_id)
                VALUES ('warm', 'freelancer', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (title, brief, url, identity["company_name"], identity["company_website"], budget, json.dumps(services), json.dumps(evidence), score, actor_id))
            signal_id = cursor.lastrowid
            connection.execute("INSERT INTO freelancer_lead_imports (project_id, signal_id) VALUES (?, ?)", (project["id"], signal_id))
            connection.execute("""INSERT INTO lead_signal_research
                (signal_id, research_type, finding, evidence_json, source_url, confidence_level)
                VALUES (?, 'source_listing', ?, ?, ?, 'medium')""",
                (signal_id, "Freelancer project returned by read-only search. Review listing and verify identity before outreach.",
                 json.dumps({"project_id": project["id"], "query": query, "currency": currency, "budget_minimum": low, "budget_maximum": high, "posted_at": project.get("posted_at"), "identity_screening": identity}), url))
            created += 1
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()
    return {"returned": len(projects), "saved": created, "duplicates": duplicates, "reference_only": excluded, "needs_review": review}
