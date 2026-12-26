"""The skills an agent may use. Agents cannot add tools or bypass validation.

Each tool declares its arguments; the runtime validates model output against
these declarations before anything runs. Results are data for the agent, never
instructions. Owners choose per agent which skills are allowed and which need
an approval first (dashboard: Agents > Edit).
"""

import imaplib
import json
import re

from app.db.database import get_connection


class ToolError(ValueError):
    """A tool could not run; the message is safe to show in the dashboard."""


def _text(value, name, maximum, minimum=1):
    if not isinstance(value, str) or not minimum <= len(value.strip()) <= maximum:
        raise ToolError(f"{name} must be text between {minimum} and {maximum} characters.")
    return value.strip()


def _int(value, name, low, high):
    if isinstance(value, bool) or not isinstance(value, int):
        try:
            value = int(str(value).strip())
        except (TypeError, ValueError):
            raise ToolError(f"{name} must be a whole number.") from None
    if not low <= value <= high:
        raise ToolError(f"{name} must be between {low} and {high}.")
    return value


# ---------------------------------------------------------------- handlers

def _freelancer_search(args, context):
    from app.services.freelancer_ingestion import search_and_save
    from app.services.lead_engine_service import LeadEngineError
    query = _text(args.get("query"), "query", 60, 2)
    target = _int(args.get("target", 10), "target", 1, 20)
    try:
        result = search_and_save(query, context.get("owner_user_id"), max_matches=target)
    except LeadEngineError as error:
        raise ToolError(str(error)) from None
    result["summary"] = (
        f"Freelancer search for '{query}': {result['returned']} projects returned, "
        f"{result['saved']} new identified-business leads saved, {result['duplicates']} already saved, "
        f"{result['reference_only']} reference-only and {result['needs_review']} unclear listings skipped."
    )
    return result


def _found_leads(args, context):
    limit = _int(args.get("limit", 10), "limit", 1, 25)
    status = args.get("status", "open")
    if status not in ("open", "new", "researched", "qualified", "all"):
        raise ToolError("status must be open, new, researched, qualified or all.")
    where = {"open": "status != 'dismissed'", "all": "1=1"}.get(status, "status = ?")
    params = () if status in ("open", "all") else (status,)
    connection = get_connection()
    try:
        rows = connection.execute(f"""
            SELECT id, title, business_name, target_website, budget_text, intent_score,
                   status, source_key, source_url, created_at,
                   (SELECT COUNT(*) FROM lead_signal_research r
                    WHERE r.signal_id = lead_signals.id AND r.research_type = 'website_audit') AS audits
            FROM lead_signals WHERE {where}
            ORDER BY intent_score DESC, id DESC LIMIT ?""", (*params, limit)).fetchall()
    finally:
        connection.close()
    leads = [dict(row) for row in rows]
    return {"leads": leads, "count": len(leads),
            "summary": f"{len(leads)} saved leads read ({status})."}


def _website_audit(args, context):
    from app.services.lead_engine_service import LeadEngineError, audit_signal_website
    signal_id = _int(args.get("lead_id"), "lead_id", 1, 10**9)
    try:
        lead = audit_signal_website(signal_id)
    except LeadEngineError as error:
        raise ToolError(str(error)) from None
    except ValueError:
        raise ToolError("That lead does not exist.") from None
    finding = next((r.get("finding") for r in lead.get("research", []) if r.get("research_type") == "website_audit"), None)
    return {"lead_id": signal_id, "intent_score": lead.get("intent_score"),
            "summary": f"Lead #{signal_id}: {finding or 'website audited.'}"}


def _mark_lead(args, context):
    signal_id = _int(args.get("lead_id"), "lead_id", 1, 10**9)
    status = args.get("status")
    if status not in ("researched", "qualified", "dismissed"):
        raise ToolError("status must be researched, qualified or dismissed.")
    note = _text(args.get("note", ""), "note", 1000, 3)
    connection = get_connection()
    try:
        with connection:
            if not connection.execute("SELECT 1 FROM lead_signals WHERE id = ?", (signal_id,)).fetchone():
                raise ToolError("That lead does not exist.")
            connection.execute("UPDATE lead_signals SET status = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                               (status, signal_id))
            connection.execute("""INSERT INTO lead_signal_research
                (signal_id, research_type, finding, evidence_json, confidence_level)
                VALUES (?, 'agent_review', ?, ?, 'low')""",
                (signal_id, note, json.dumps({"agent_id": context.get("agent_id"), "status": status})))
    finally:
        connection.close()
    return {"lead_id": signal_id, "status": status, "summary": f"Lead #{signal_id} marked {status}: {note}"}


def _business_summary(args, context):
    from app.services.dashboard_service import get_dashboard_summary
    metrics = get_dashboard_summary()["metrics"]
    return {"metrics": metrics, "summary": "Read pipeline totals: " + ", ".join(
        f"{k.replace('_', ' ')} {v}" for k, v in metrics.items() if isinstance(v, (int, float)))}


def _search_companies(args, context):
    from app.services.prospect_service import list_companies
    query = _text(args.get("query"), "query", 100)
    records = list_companies(search_term=query, limit=5)
    fields = ("id", "name", "industry", "country", "website", "status")
    matches = [{key: row.get(key) for key in fields} for row in records]
    return {"matches": matches, "summary": f"{len(matches)} pipeline companies match '{query}'."}


def _draft_message(args, context):
    """Store a written draft for the owner to review. Nothing is sent."""
    subject = _text(args.get("subject"), "subject", 200, 3)
    body = _text(args.get("body"), "body", 5000, 20)
    return {"subject": subject, "body": body,
            "summary": f"Draft ready for review (not sent): {subject}"}


# ---------------------------------------------------------------- desktop

def _desk():
    from app.services import desktop_service
    return desktop_service


def _folder_id(value):
    desk = _desk()
    if value in (None, ""):
        raise ToolError("Say which folder (its name from computer_folders).")
    for folder in desk.list_folders(include_disabled=False):
        if str(folder["id"]) == str(value).strip() or folder["label"].casefold() == str(value).strip().casefold():
            return folder["id"]
    raise ToolError(f"No open folder called '{value}'. Use computer_folders to see what is available.")


def _desktop_call(function, *args, context, **kwargs):
    try:
        return function(*args, actor_type="agent", actor_id=context.get("agent_id"), **kwargs)
    except _desk().DesktopError as error:
        raise ToolError(str(error)) from None


def _computer_folders(args, context):
    desk = _desk()
    folders = [{"name": f["label"], "access": f["access"]} for f in desk.list_folders(include_disabled=False)]
    apps = [a["label"] for a in desk.list_apps() if a["enabled"]]
    return {"folders": folders, "apps": apps,
            "summary": f"{len(folders)} folders and {len(apps)} apps are open to Harvey."}


def _list_folder(args, context):
    return _desktop_call(_desk().list_dir, _folder_id(args.get("folder")), str(args.get("path") or ""), context=context)


def _read_file(args, context):
    result = _desktop_call(_desk().read_file, _folder_id(args.get("folder")), _text(args.get("path"), "path", 500),
                           context=context)
    if len(result["content"]) > 12000:
        result["content"] = result["content"][:12000]
        result["note"] = "Only the first 12,000 characters are shown."
    return result


def _find_files(args, context):
    return _desktop_call(_desk().find_files, _folder_id(args.get("folder")), _text(args.get("pattern"), "pattern", 100),
                         context=context)


def _write_file(args, context):
    mode = args.get("mode") or "create"
    if not isinstance(args.get("content"), str):
        raise ToolError("content must be text.")
    return _desktop_call(_desk().write_file, _folder_id(args.get("folder")), _text(args.get("path"), "path", 500),
                         args["content"], mode, context=context)


def _make_folder(args, context):
    return _desktop_call(_desk().make_folder, _folder_id(args.get("folder")), _text(args.get("path"), "path", 500),
                         context=context)


def _open_file(args, context):
    return _desktop_call(_desk().open_file, _folder_id(args.get("folder")), str(args.get("path") or ""), context=context)


def _launch_app(args, context):
    return _desktop_call(_desk().launch_app, _text(args.get("app"), "app", 60), context=context)


def _open_website(args, context):
    return _desktop_call(_desk().open_website, _text(args.get("url"), "url", 2048, 8), context=context)


TOOLS = {
    "freelancer_search": {
        "label": "Search Freelancer", "kind": "external_read",
        "description": "Search Freelancer.com (read-only, official API) for projects and save leads where the client's own business is identified. Never bids or messages.",
        "args": {"query": "service keyword, e.g. branding, SEO, CMS development, website development, design",
                 "target": "number of matching leads wanted, 1-20"},
        "required": ["query"], "handler": _freelancer_search,
    },
    "found_leads": {
        "label": "Read saved leads", "kind": "read",
        "description": "Read leads already saved in Harvey, highest score first.",
        "args": {"status": "open | new | researched | qualified | all", "limit": "1-25"},
        "required": [], "handler": _found_leads,
    },
    "website_audit": {
        "label": "Audit a lead's website", "kind": "external_read",
        "description": "Fetch the saved lead's public company website and score its digital foundation and opportunity.",
        "args": {"lead_id": "id of a saved lead that has a company website"},
        "required": ["lead_id"], "handler": _website_audit,
    },
    "mark_lead": {
        "label": "Update lead status", "kind": "write",
        "description": "Set a saved lead to researched, qualified or dismissed, with a short reason recorded as evidence.",
        "args": {"lead_id": "lead id", "status": "researched | qualified | dismissed", "note": "reason, 3-1000 characters"},
        "required": ["lead_id", "status", "note"], "handler": _mark_lead,
    },
    "business_summary": {
        "label": "Read pipeline totals", "kind": "read",
        "description": "Read Harvey's current pipeline and outreach totals.",
        "args": {}, "required": [], "handler": _business_summary,
    },
    "search_companies": {
        "label": "Search pipeline companies", "kind": "read",
        "description": "Search companies already in Harvey's pipeline (local only).",
        "args": {"query": "company name or term"}, "required": ["query"], "handler": _search_companies,
    },
    "draft_message": {
        "label": "Write a message draft", "kind": "write",
        "description": "Save a written outreach draft on the task for the owner to review. It is never sent automatically.",
        "args": {"subject": "subject line", "body": "message text"},
        "required": ["subject", "body"], "handler": _draft_message,
    },
}

def _lead_hunter_leads(args, context):
    """The leads Lead Hunter researched: business, person, email found, draft ready, client details."""
    import json as _json
    limit = _int(args.get("limit", 10), "limit", 1, 25)
    status = args.get("status", "ready")
    if status not in ("ready", "all", "emailed", "replied", "failed", "queued"):
        raise ToolError("status must be ready, all, emailed, replied, failed or queued.")
    where, params = ("1=1", ()) if status == "all" else ("status = ?", (status,))
    connection = get_connection()
    try:
        rows = connection.execute(f"""SELECT id, status, company_name, website, people_json, chosen_person, to_email,
                   email_subject, job_url, job_text, client_info, checks_json, created_at
            FROM lead_hunts WHERE {where} ORDER BY id DESC LIMIT ?""", (*params, limit)).fetchall()
    finally:
        connection.close()
    leads = []
    for r in rows:
        checks = _json.loads(r["checks_json"] or "{}") if r["checks_json"] else {}
        people = _json.loads(r["people_json"] or "[]") if r["people_json"] else []
        person = people[r["chosen_person"]] if 0 <= (r["chosen_person"] or 0) < len(people) else {}
        leads.append({
            "lead_hunter_id": r["id"], "status": r["status"], "business": r["company_name"] or None,
            "website": r["website"] or None, "person": person.get("name") or None, "person_title": person.get("title") or None,
            "email_found": bool(r["to_email"]), "draft_ready": bool(r["email_subject"]),
            "no_public_contact": bool(checks.get("no_public_contact")),
            "grade": (checks.get("qualification") or {}).get("grade"),
            "score": (checks.get("qualification") or {}).get("score"),
            "job": (r["job_text"] or "").strip().split("\n")[0][:160], "job_url": r["job_url"],
            "client": (r["client_info"] or "")[:200], "added": r["created_at"]})
    return {"leads": leads, "count": len(leads),
            "summary": f"{len(leads)} Lead Hunter leads read ({status})."}


TOOLS["lead_hunter_leads"] = {
    "label": "Read Lead Hunter leads", "kind": "read",
    "description": ("Read the leads Lead Hunter researched from job posts: business, website, decision maker, whether "
                    "an email was found and a draft is ready. Use this to review or prioritise leads."),
    "args": {"status": "ready | all | emailed | replied | failed | queued", "limit": "1-25"},
    "required": [], "handler": _lead_hunter_leads,
}


def _hunt_freelancer_jobs(args, context):
    from app.services import lead_autopilot
    try:
        keywords = args.get("keywords")
        if isinstance(keywords, str):
            keywords = [k.strip() for k in keywords.split(",")]
        if keywords is not None and not isinstance(keywords, list):
            raise ToolError("keywords must be a list of search words.")
        wanted = _int(args["max"], "max", 1, 10) if args.get("max") not in (None, "") else None
        return lead_autopilot.hunt_freelancer_jobs(context, {"keywords": keywords or [], "max": wanted})
    except lead_autopilot.AutopilotError as error:
        raise ToolError(str(error)) from None


TOOLS["hunt_freelancer_jobs"] = {
    "label": "Find jobs for Lead Hunter", "kind": "external_read",
    "description": ("Search Freelancer (read-only, official API) with the autopilot's keywords, skip old, cheap, "
                    "unpaid or already-seen projects, and send the best fresh ones to Lead Hunter for research "
                    "and a draft. Never bids or messages; Upwork is never searched."),
    "args": {"keywords": "optional list of search words, e.g. [\"shopify\", \"branding\"]; default: the autopilot's",
             "max": "optional number of jobs to send, 1-10"},
    "required": [], "handler": _hunt_freelancer_jobs,
}

def _run_followups(args, context):
    from app.services import followup_service
    try:
        try:
            return followup_service.run_cycle()
        except imaplib.IMAP4.abort:                          # the mail server hung up in the middle: ask once more
            return followup_service.run_cycle()
    except followup_service.FollowupError as error:
        raise ToolError(str(error)) from None


TOOLS["run_followups"] = {
    "label": "Follow up with leads", "kind": "write",
    "description": ("Read the owner's Google Sheet of emailed leads, check each thread in the owner's mailboxes, and "
                    "send a follow-up in the same thread where no reply came after the wait (or queue it for the "
                    "owner's approval, in approve mode). A reply, a bounce or an opt-out stops it."),
    "args": {}, "required": [], "handler": _run_followups,
}

TOOLS.update({
    "computer_folders": {
        "label": "See open folders and apps", "kind": "read", "group": "computer",
        "description": "List the folders and apps the owner has opened to Harvey on the Computer page.",
        "args": {}, "required": [], "handler": _computer_folders,
    },
    "list_folder": {
        "label": "List a folder", "kind": "read", "group": "computer",
        "description": "List files and subfolders in an open folder.",
        "args": {"folder": "folder name", "path": "subfolder path inside it, empty for the top"},
        "required": ["folder"], "handler": _list_folder,
    },
    "find_files": {
        "label": "Find files", "kind": "read", "group": "computer",
        "description": "Search an open folder (and its subfolders) for file names, e.g. 'invoice' or '*.pdf'.",
        "args": {"folder": "folder name", "pattern": "name or wildcard"},
        "required": ["folder", "pattern"], "handler": _find_files,
    },
    "read_file": {
        "label": "Read a text file", "kind": "read", "group": "computer",
        "description": "Read a text file (txt, md, csv, json, ...) in an open folder. With Gemini as brain the text goes to Google.",
        "args": {"folder": "folder name", "path": "file path inside the folder"},
        "required": ["folder", "path"], "handler": _read_file,
    },
    "write_file": {
        "label": "Create or edit a text file", "kind": "write", "group": "computer",
        "description": "Create, overwrite or append to a text document in a read-and-write folder. The previous version is kept for undo. Never deletes.",
        "args": {"folder": "folder name", "path": "file path, e.g. reports/weekly.md", "content": "text to write",
                 "mode": "create | overwrite | append"},
        "required": ["folder", "path", "content"], "handler": _write_file,
    },
    "make_folder": {
        "label": "Create a folder", "kind": "write", "group": "computer",
        "description": "Create a new subfolder inside a read-and-write folder.",
        "args": {"folder": "folder name", "path": "new subfolder path"},
        "required": ["folder", "path"], "handler": _make_folder,
    },
    "open_file": {
        "label": "Open a file or folder on screen", "kind": "write", "group": "computer",
        "description": "Open a document, image or media file with its default app, or a folder in File Explorer.",
        "args": {"folder": "folder name", "path": "file or subfolder path"},
        "required": ["folder"], "handler": _open_file,
    },
    "launch_app": {
        "label": "Launch an app", "kind": "write", "group": "computer",
        "description": "Start one of the apps on Harvey's app list (no arguments, no commands).",
        "args": {"app": "app name from the list"}, "required": ["app"], "handler": _launch_app,
    },
    "open_website": {
        "label": "Open a website", "kind": "write", "group": "computer",
        "description": "Open a public website in the default browser. Harvey cannot see or control the page.",
        "args": {"url": "https://..."}, "required": ["url"], "handler": _open_website,
    },
})

# Delegation is handled by the runtime because it needs the org chart.
DELEGATE_TOOL = {
    "label": "Delegate a task", "kind": "internal",
    "description": "Create a task for one of your direct reports.",
}

ALL_SKILLS = {**{key: {k: v for k, v in tool.items() if k != "handler"} for key, tool in TOOLS.items()},
              "delegate": DELEGATE_TOOL}


def validate_skills(values):
    if not isinstance(values, list) or any(v not in ALL_SKILLS for v in values):
        raise ToolError("Unknown skill selected.")
    return sorted(set(values))


def run_tool(key, args, context):
    """Validate and run one registered tool; returns a JSON-safe dict."""
    tool = TOOLS.get(key)
    if not tool:
        raise ToolError(f"'{key}' is not an available tool.")
    if not isinstance(args, dict):
        raise ToolError("Tool arguments must be an object.")
    unknown = set(args) - set(tool["args"])
    if unknown:
        raise ToolError(f"Unexpected arguments for {key}: {', '.join(sorted(unknown))}.")
    missing = [name for name in tool["required"] if args.get(name) in (None, "")]
    if missing:
        raise ToolError(f"Missing arguments for {key}: {', '.join(missing)}.")
    result = tool["handler"](args, context)
    json.dumps(result)  # results must be storable
    return result


SERVICE_PATTERNS = [
    (r"\bbranding\b|\bbrand identity\b|\blogo\b", "branding"),
    (r"\bcms\b|\bwordpress\b|\bshopify\b", "CMS development"),
    (r"\bseo\b", "SEO"),
    (r"\bwebsite\b|\bweb development\b|\bweb app\b", "website development"),
    (r"\bdesign(?:ing)?\b|\bgraphics?\b", "design"),
    (r"\bmarketing\b|\bsocial media\b", "social media marketing"),
    (r"\bautomation\b|\bai agent\b|\bchatbot\b", "automation"),
]


def services_in_text(text):
    """Service keywords mentioned in free text, in Nova Tek service order."""
    lowered = " ".join(str(text or "").lower().split())
    return [query for pattern, query in SERVICE_PATTERNS if re.search(pattern, lowered)]


def quantity_in_text(text, default=10):
    match = re.search(r"\b(\d{1,3})\s+(?:\w+\s+){0,3}(?:leads?|projects?|jobs?|opportunities|clients?)\b",
                      str(text or "").lower())
    return max(1, min(20, int(match.group(1)))) if match else default
