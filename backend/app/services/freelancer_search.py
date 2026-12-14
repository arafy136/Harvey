"""Read-only search through Freelancer's official API.

Only an explicitly supplied OAuth access token is used. The service exposes no
bid, message, profile, or write operation.
"""
import json
import re
import urllib.error
import urllib.parse
import urllib.request

import keyring
from app.services.lead_engine_service import LeadEngineError

SERVICE = "Harvey Freelancer Search"
ACCOUNT = "oauth-access-token"
ENDPOINT = "https://www.freelancer.com/api/projects/0.1/projects/active/"


# Projects priced in these currencies are almost always low-budget work; they are skipped.
LOW_VALUE_CURRENCIES = {"INR", "PKR", "BDT", "NGN", "PHP", "EGP", "LKR", "NPR", "IDR", "VND", "KES", "GHS"}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        return None


def _request(token, query, limit=10):
    if not isinstance(query, str) or not 2 <= len(query.strip()) <= 200:
        raise LeadEngineError("Enter a search between 2 and 200 characters.")
    if not isinstance(token, str) or not token.strip() or len(token) > 4000:
        raise LeadEngineError("An authorized Freelancer access token is required.")
    params = urllib.parse.urlencode({"query": query.strip(), "limit": min(max(limit, 1), 20), "offset": 0, "full_description": "true",
                                     "job_details": "true", "owner_info": "true"})
    req = urllib.request.Request(ENDPOINT + "?" + params, headers={"Freelancer-OAuth-V1": token.strip(), "Accept": "application/json", "User-Agent": "Harvey lead search"}, method="GET")
    try:
        with urllib.request.build_opener(NoRedirect()).open(req, timeout=20) as response:
            data = json.loads(response.read(2_000_000))
    except urllib.error.HTTPError as error:
        if error.code in (401, 403):
            raise LeadEngineError("Freelancer did not authorize project search for this access token.") from None
        if error.code == 429:
            raise LeadEngineError("Freelancer search limit reached. Try again later.") from None
        raise LeadEngineError("Freelancer could not complete the search. Please try again.") from None
    except (urllib.error.URLError, TimeoutError, ValueError):
        raise LeadEngineError("Could not reach Freelancer or read its response.") from None
    result = data.get("result") if isinstance(data, dict) else None
    projects = result.get("projects") if isinstance(result, dict) else None
    if not isinstance(projects, list):
        raise LeadEngineError("Freelancer returned an unexpected response; no leads were imported.")
    output = []
    for item in projects[:20]:
        if not isinstance(item, dict):
            continue
        project_id = item.get("id")
        title = item.get("title")
        if isinstance(project_id, bool) or not isinstance(project_id, int) or project_id <= 0 or not isinstance(title, str) or not title.strip():
            continue
        seo = item.get("seo_url")
        safe_path = seo.strip("/") if isinstance(seo, str) and re.fullmatch(r"[A-Za-z0-9_/-]+", seo) else None
        url = f"https://www.freelancer.com/projects/{safe_path}" if safe_path else None
        budget = item.get("budget") if isinstance(item.get("budget"), dict) else {}
        currency = item.get("currency") if isinstance(item.get("currency"), dict) else {}
        currency_code = currency.get("code")
        if isinstance(currency_code, str) and currency_code.strip().upper() in LOW_VALUE_CURRENCIES:
            continue
        owner = item.get("owner_info") if isinstance(item.get("owner_info"), dict) else {}
        country = owner.get("country") if isinstance(owner.get("country"), dict) else {}
        bids = item.get("bid_stats") if isinstance(item.get("bid_stats"), dict) else {}
        output.append({"id": project_id, "title": title.strip()[:500], "description": str(item.get("description") or "")[:10000], "url": url, "budget_minimum": budget.get("minimum"), "budget_maximum": budget.get("maximum"), "currency": currency.get("code"), "posted_at": item.get("time_submitted"),
                       "client_country": (country.get("code") or "").lower() or None, "client_country_name": country.get("name"),
                       "client_city": owner.get("city") if isinstance(owner.get("city"), str) else None,
                       "bid_count": bids.get("bid_count") if isinstance(bids.get("bid_count"), int) else None,
                       "skills": [j.get("name") for j in item.get("jobs") or [] if isinstance(j, dict) and isinstance(j.get("name"), str)][:15]})
    return output


def connect(token):
    _request(token, "website", limit=1)
    try:
        keyring.set_password(SERVICE, ACCOUNT, token.strip())
    except Exception:
        raise LeadEngineError("Could not save Freelancer access in Windows Credential Manager.") from None


def search(query):
    try:
        token = keyring.get_password(SERVICE, ACCOUNT)
    except Exception:
        token = None
    if not token:
        raise LeadEngineError("Connect an authorized Freelancer account before searching.")
    return _request(token, query)


def configured():
    try:
        return bool(keyring.get_password(SERVICE, ACCOUNT))
    except Exception:
        return False
