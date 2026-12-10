"""Small, read-only tool set for Harvey's local assistant.

The model may request these tools but cannot add tools or bypass this registry.
Results are data, never instructions. No network, desktop or write access is
exposed here.
"""

from app.services.dashboard_service import get_dashboard_summary
from app.services.mission_service import list_missions
from app.services.prospect_service import list_companies


def _definition(name, description, properties=None, required=None):
    return {"type": "function", "function": {
        "name": name,
        "description": description,
        "parameters": {"type": "object", "properties": properties or {},
                       "required": required or []},
    }}


LOCAL_ASSISTANT_TOOLS = [
    _definition("business_summary", "Read current Harvey pipeline and outreach totals."),
    _definition("search_companies", "Search companies in Harvey's local pipeline, not the internet.",
                {"query": {"type": "string", "description": "Company name or search term."}}, ["query"]),
    _definition("recent_missions", "Read recent Harvey missions, their statuses and blockers."),
]


def run_read_tool(name, arguments):
    """Validate and dispatch one explicitly permitted read-only operation."""
    if not isinstance(arguments, dict):
        return {"error": "Invalid tool arguments."}
    if name == "business_summary" and not arguments:
        return {"metrics": get_dashboard_summary()["metrics"]}
    if name == "search_companies" and set(arguments) == {"query"}:
        query = arguments["query"]
        if not isinstance(query, str) or not query.strip() or len(query) > 100:
            return {"error": "A search term between 1 and 100 characters is required."}
        records = list_companies(search_term=query.strip(), limit=5)
        fields = ("id", "name", "industry", "country", "website", "status", "prospect_count")
        return {"matches": [{key: row.get(key) for key in fields} for row in records],
                "scope": "local pipeline only", "limit": 5}
    if name == "recent_missions" and not arguments:
        records = list_missions(limit=5)
        fields = ("id", "outcome", "status", "created_at", "updated_at")
        return {"missions": [
                    {**{key: row.get(key) for key in fields},
                     "recent_events": [{"type": event.get("event_type"),
                                        "message": event.get("message")}
                                       for event in row.get("receipts", [])[:3]]}
                    for row in records],
                "note": "Mission plans do not themselves discover leads or send messages."}
    return {"error": "Tool or arguments are not allowed."}
