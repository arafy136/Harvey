"""Secure cloud and free local intelligence for Harvey's Voice Command Center.

Only safe model/voice preferences live in SQLite.  The long-lived API key is
kept in Windows Credential Manager through ``keyring`` and is used only by the
local backend to proxy the WebRTC session offer.  It is never sent to the
browser, returned by an API route, or written to logs.
"""

import asyncio
import hashlib
import json
import re
import secrets
import urllib.error
import urllib.request
from threading import Thread

import keyring

from app.db.database import get_connection
from app.services.dashboard_service import get_dashboard_summary
from app.services.prospect_service import list_companies


VOICE_KEYRING_SERVICE = "Harvey OpenAI Voice"
VOICE_KEYRING_ACCOUNT = "realtime-api-key"
DEFAULT_MODEL = "gpt-realtime-2.1"
DEFAULT_VOICE = "marin"
ALLOWED_MODELS = {DEFAULT_MODEL}
ALLOWED_VOICES = {"marin", "cedar"}
LOCAL_OLLAMA_URL = "http://127.0.0.1:11434"
DEFAULT_LOCAL_MODEL = "qwen2.5:3b"
ALLOWED_LOCAL_MODELS = {DEFAULT_LOCAL_MODEL, "qwen3.5:4b"}
MAX_SDP_BYTES = 64 * 1024
MAX_LOCAL_MESSAGE_CHARS = 1_000
LOCAL_REPLY_TOKEN_LIMIT = 220
LOCAL_KEEP_ALIVE = "30m"
LOCAL_RESPONSE_TIMEOUT_SECONDS = 90


class VoiceServiceError(ValueError):
    """A safe, user-facing voice-service failure."""


VOICE_TOOLS = [
    {
        "type": "function",
        "name": "get_harvey_briefing",
        "description": "Read the current Harvey operating summary before giving business advice.",
        "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "type": "function",
        "name": "search_harvey_companies",
        "description": "Search the local company pipeline when the user asks about a company.",
        "parameters": {
            "type": "object",
            "properties": {"query": {"type": "string", "description": "Company name or search term."}},
            "required": ["query"],
            "additionalProperties": False,
        },
    },
    {
        "type": "function",
        "name": "open_harvey_workspace",
        "description": "Navigate Harvey to a requested workspace. Never use this to send email or create a meeting.",
        "parameters": {
            "type": "object",
            "properties": {
                "workspace": {
                    "type": "string",
                    "enum": ["dashboard", "pipeline", "outreach", "integrations", "onboarding"],
                }
            },
            "required": ["workspace"],
            "additionalProperties": False,
        },
    },
    {
        "type": "function",
        "name": "create_harvey_company",
        "description": "Create a local company record only after the user explicitly asks to create or add that named company. This does not contact anyone.",
        "parameters": {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "industry": {"type": "string"},
                "country": {"type": "string"},
            },
            "required": ["name"],
            "additionalProperties": False,
        },
    },
]


def _normalise_setting(value, allowed, label):
    if not isinstance(value, str) or value not in allowed:
        raise VoiceServiceError(f"Harvey does not support that {label}.")
    return value


def _safe_api_key(value):
    if not isinstance(value, str):
        raise VoiceServiceError("A valid API key is required.")
    normalized = value.strip()
    if len(normalized) < 20 or len(normalized) > 1000:
        raise VoiceServiceError("A valid API key is required.")
    return normalized


def configure_voice_ai(api_key, model=DEFAULT_MODEL, voice=DEFAULT_VOICE):
    """Save the API key in the credential vault and safe preferences in SQLite."""

    api_key = _safe_api_key(api_key)
    model = _normalise_setting(model, ALLOWED_MODELS, "model")
    voice = _normalise_setting(voice, ALLOWED_VOICES, "voice")

    try:
        keyring.set_password(VOICE_KEYRING_SERVICE, VOICE_KEYRING_ACCOUNT, api_key)
    except Exception as error:
        raise VoiceServiceError(
            "Harvey could not save the AI key in the Windows credential vault."
        ) from error

    connection = get_connection()
    try:
        connection.execute("""
            INSERT INTO voice_ai_configuration (singleton, model, voice, updated_at)
            VALUES (1, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(singleton) DO UPDATE SET
                model = excluded.model,
                voice = excluded.voice,
                updated_at = CURRENT_TIMESTAMP
        """, (model, voice))
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()

    return get_voice_status()


def _voice_preferences(connection):
    row = connection.execute("""
        SELECT model, voice, updated_at
        FROM voice_ai_configuration
        WHERE singleton = 1
    """).fetchone()
    if not row:
        return {
            "model": DEFAULT_MODEL,
            "voice": DEFAULT_VOICE,
            "updated_at": None,
        }
    return dict(row)


def _local_voice_preferences(connection):
    row = connection.execute("""
        SELECT model, updated_at
        FROM voice_local_configuration
        WHERE singleton = 1
    """).fetchone()
    if not row:
        return {"model": DEFAULT_LOCAL_MODEL, "updated_at": None}
    return dict(row)


def _ollama_models():
    """Check the local-only runtime without sending any data off this PC."""

    request = urllib.request.Request(f"{LOCAL_OLLAMA_URL}/api/tags", method="GET")
    try:
        with urllib.request.urlopen(request, timeout=2) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, json.JSONDecodeError):
        return False, set()
    models = {
        entry.get("name")
        for entry in payload.get("models", [])
        if isinstance(entry, dict) and isinstance(entry.get("name"), str)
    }
    return True, models


def configure_local_voice(model=DEFAULT_LOCAL_MODEL):
    """Choose the local model.  No API key, account, or secret is involved."""

    model = _normalise_setting(model, ALLOWED_LOCAL_MODELS, "local AI model")
    connection = get_connection()
    try:
        connection.execute("""
            INSERT INTO voice_local_configuration (singleton, model, updated_at)
            VALUES (1, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(singleton) DO UPDATE SET
                model = excluded.model,
                updated_at = CURRENT_TIMESTAMP
        """, (model,))
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()
    return get_voice_status()


def get_voice_status():
    """Return public-safe configuration state without exposing the API key."""

    connection = get_connection()
    try:
        preferences = _voice_preferences(connection)
        local_preferences = _local_voice_preferences(connection)
    finally:
        connection.close()

    try:
        configured = bool(
            keyring.get_password(VOICE_KEYRING_SERVICE, VOICE_KEYRING_ACCOUNT)
        )
    except Exception:
        configured = False

    local_runtime_ready, local_models = _ollama_models()
    preferred_local_model_ready = local_preferences["model"] in local_models
    fallback_local_model = next(
        (model for model in ALLOWED_LOCAL_MODELS if model in local_models),
        None,
    )
    active_local_model = (
        local_preferences["model"]
        if preferred_local_model_ready
        else fallback_local_model
    )
    local_model_ready = bool(active_local_model)
    active_provider = "local" if local_model_ready else ("openai" if configured else None)

    return {
        "configured": bool(active_provider),
        "active_provider": active_provider,
        "model": preferences["model"],
        "voice": preferences["voice"],
        "updated_at": preferences["updated_at"],
        "cloud": {
            "configured": configured,
            "model": preferences["model"],
            "voice": preferences["voice"],
        },
        "local": {
            "model": local_preferences["model"],
            "active_model": active_local_model,
            "runtime_ready": local_runtime_ready,
            "model_ready": local_model_ready,
            "preferred_model_ready": preferred_local_model_ready,
            "updated_at": local_preferences["updated_at"],
        },
    }


def _local_instructions():
    """Constrain the local model to conversational help plus safe local actions."""

    summary = get_dashboard_summary()["metrics"]
    live_context = (
        f"Harvey currently has {summary['companies']} companies, "
        f"{summary['prospects']} prospects, {summary['verified_contacts']} verified contacts, "
        f"{summary['pending_approvals']} outreach approvals pending, and "
        f"{summary['active_onboardings']} active client engagements."
    )
    return "\n".join((
        "You are Harvey, The Nova Tek's practical business-development assistant.",
        "Answer naturally, helpfully, and accurately using the supplied local context. Give useful advice or a direct answer; never merely repeat or translate the user's message.",
        "English is Harvey's default language. Reply in English for English, mixed, or uncertain input.",
        "When the user clearly writes or speaks in another language, reply helpfully in that same language. Do not force Roman Urdu or Urdu script; use the language the user actually used.",
        "Never invent pipeline facts, credentials, sent emails, calendar events, or external actions.",
        "When the user gives Harvey a business outcome, Mission Control creates a visible worker plan. Company discovery requires a validated source; never invent a lead, result, email, calendar event, or completed external action.",
        "Email sending, calendar events, and outreach never happen from this assistant. If asked, explain that Harvey will open the relevant approval workspace.",
        live_context,
    ))


def _normalise_local_reply(raw_response):
    """Accept only the tiny, allow-listed action contract from the local model."""

    fallback = "I can help with that, but I could not generate a response. Please try again."
    try:
        parsed = json.loads(raw_response)
    except (TypeError, json.JSONDecodeError):
        return {"reply": str(raw_response or fallback).strip()[:4_000] or fallback, "action": None}

    if not isinstance(parsed, dict):
        return {"reply": fallback, "action": None}
    reply = str(parsed.get("reply") or fallback).strip()[:4_000]
    action = parsed.get("action")
    if not isinstance(action, dict):
        action = None
    elif action.get("type") == "open_workspace":
        workspace = action.get("workspace")
        if workspace not in {"dashboard", "prospecting", "pipeline", "outreach", "integrations", "onboarding"}:
            action = None
        else:
            action = {"type": "open_workspace", "workspace": workspace}
    elif action.get("type") == "create_company":
        name = str(action.get("name") or "").strip()[:200]
        if len(name) < 2:
            action = None
        else:
            action = {
                "type": "create_company",
                "name": name,
                "industry": str(action.get("industry") or "").strip()[:100],
                "country": str(action.get("country") or "").strip()[:100],
            }
    elif action.get("type") == "run_prospecting_autopilot":
        action = {"type": "run_prospecting_autopilot"}
    elif action.get("type") == "create_mission":
        outcome = str(action.get("outcome") or "").strip()[:5_000]
        if len(outcome) < 3:
            action = None
        else:
            action = {
                "type": "create_mission",
                "outcome": outcome,
                "success_definition": str(action.get("success_definition") or "").strip()[:5_000] or None,
                "priority": "high" if action.get("priority") == "high" else "normal",
            }
    else:
        action = None
    return {"reply": reply, "action": action}


def _local_action_from_message(message):
    """Recognise only explicit, low-risk in-app requests without trusting model output."""

    normalized = " ".join(str(message or "").lower().split())
    workspace_terms = {
        "dashboard": ("dashboard", "overview", "home"),
        "prospecting": ("prospect finder", "prospecting", "prospects"),
        "pipeline": ("pipeline", "companies", "company"),
        "outreach": ("outreach", "email draft", "email approval"),
        "integrations": ("integrations", "integration", "mailbox", "calendar"),
        "onboarding": ("onboarding", "client delivery"),
    }
    open_terms = ("open", "show", "go to", "kholo", "khol do", "dikhao")
    if any(term in normalized for term in open_terms):
        for workspace, terms in workspace_terms.items():
            if any(term in normalized for term in terms):
                return {"type": "open_workspace", "workspace": workspace}

    if any(phrase in normalized for phrase in (
        "run prospecting autopilot",
        "run the prospecting autopilot",
        "start prospecting autopilot",
        "start the prospecting autopilot",
        "run autopilot",
        "find new prospects",
        "find company prospects",
        "prospects dhoondo",
        "companies dhoondo",
    )):
        return {"type": "run_prospecting_autopilot"}

    patterns = (
        r"(?:company|kampani)\s+(?:add|create|banao|banado|add karo)\s+(.+)",
        r"(?:add|create)\s+(?:company|kampani)\s+(.+)",
    )
    for pattern in patterns:
        matched = re.search(pattern, normalized)
        if matched:
            name = matched.group(1).strip(" .,!?")[:200]
            if len(name) >= 2:
                return {"type": "create_company", "name": name, "industry": "", "country": ""}
    return None


def _direct_pipeline_lookup(message):
    """Answer an explicit pipeline lookup immediately, without invoking AI."""

    normalized = " ".join(str(message or "").split())
    match = re.search(
        r"(?:find|search|look\s+for|show)\s+(.+?)\s+(?:in|from)\s+(?:the\s+)?(?:company\s+)?pipeline\b",
        normalized,
        flags=re.IGNORECASE,
    )
    if not match:
        return None

    query = match.group(1).strip(" .,!?:;")[:100]
    if not query:
        return None
    matches = list_companies(search_term=query, limit=5)
    if not matches:
        return {
            "reply": (
                f'I could not find "{query}" in the company pipeline. '
                "The pipeline is currently empty."
            ),
            "action": {"type": "open_workspace", "workspace": "pipeline"},
        }

    if len(matches) == 1:
        company = matches[0]
        prospects = int(company.get("prospect_count") or 0)
        return {
            "reply": (
                f'I found {company["name"]} in the company pipeline. '
                f"It currently has {prospects} recorded prospect{'s' if prospects != 1 else ''}."
            ),
            "action": {"type": "open_workspace", "workspace": "pipeline"},
        }

    names = ", ".join(company["name"] for company in matches[:5])
    return {
        "reply": f'I found {len(matches)} matching companies in the pipeline: {names}.',
        "action": {"type": "open_workspace", "workspace": "pipeline"},
    }


def _direct_prospecting_mission(message):
    """Turn a clear business-finding request into an executable Harvey mission."""

    normalized = " ".join(str(message or "").lower().split())
    discovery_terms = ("find", "discover", "search", "start finding", "look for")
    has_discovery_request = any(term in normalized for term in discovery_terms)
    business_terms = (
        "business", "businesses", "company", "companies", "client", "clients",
        "prospect", "prospects", "lead", "leads", "website", "service",
    )
    if not (has_discovery_request and any(term in normalized for term in business_terms)):
        return None

    return {
        "reply": (
              "I am creating this business-discovery mission in Mission Control. "
              "Harvey will build the workforce, keep the evidence visible, and show any source blocker honestly."
        ),
            "action": {
                "type": "create_mission",
                "outcome": message,
                "success_definition": (
                    "A reviewed, evidence-backed priority queue that matches the requested outcome."
                ),
                "priority": "high",
            },
    }


def _prepare_local_voice_request(message):
    if not isinstance(message, str) or not message.strip():
        raise VoiceServiceError("Harvey needs a message to respond to.")
    message = message.strip()
    if len(message) > MAX_LOCAL_MESSAGE_CHARS:
        raise VoiceServiceError("Please keep the message under 1000 characters.")
    status = get_voice_status()
    local = status["local"]
    if not local["runtime_ready"]:
        raise VoiceServiceError("The free local AI runtime is not available yet.")
    if not local["model_ready"]:
        raise VoiceServiceError("The free local AI model has not finished downloading yet.")
    return message, local["active_model"]


def _local_chat_request_body(message, model, *, stream):
    return json.dumps({
        "model": model,
        "stream": stream,
        "keep_alive": LOCAL_KEEP_ALIVE,
        # Harvey is conversational, not a chain-of-thought workspace.  This
        # keeps local Qwen models responsive on a CPU-only Windows laptop.
        "think": False,
        "options": {
            "temperature": 0.25,
            "num_ctx": 2048,
            "num_predict": LOCAL_REPLY_TOKEN_LIMIT,
        },
        "messages": [
            {
                "role": "system",
                "content": (
                    f"{_local_instructions()}\n"
                    "Use plain text, not Markdown. Give a complete, direct answer in under 110 words unless the user asks for detail."
                ),
            },
            {"role": "user", "content": message},
        ],
    }).encode("utf-8")


def _local_chat_request(message, model, *, stream):
    return urllib.request.Request(
        f"{LOCAL_OLLAMA_URL}/api/chat",
        data=_local_chat_request_body(message, model, stream=stream),
        method="POST",
        headers={"Content-Type": "application/json"},
    )


def _iter_local_reply_deltas(message, model):
    """Yield Ollama text fragments as they are generated on this computer."""

    request = _local_chat_request(message, model, stream=True)
    try:
        with urllib.request.urlopen(
            request, timeout=LOCAL_RESPONSE_TIMEOUT_SECONDS
        ) as response:
            for raw_line in response:
                line = raw_line.decode("utf-8").strip()
                if not line:
                    continue
                payload = json.loads(line)
                if not isinstance(payload, dict):
                    continue
                if payload.get("error"):
                    raise VoiceServiceError(
                        "Harvey's local AI could not complete that reply. Please try again."
                    )
                delta = payload.get("message", {}).get("content")
                if isinstance(delta, str) and delta:
                    yield delta
                if payload.get("done"):
                    return
    except VoiceServiceError:
        raise
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, json.JSONDecodeError) as error:
        raise VoiceServiceError(
            "Harvey's local AI could not respond. Check the local AI setup and model."
        ) from error


def _create_local_reply(message, model):
    request = _local_chat_request(message, model, stream=False)
    try:
        with urllib.request.urlopen(
            request, timeout=LOCAL_RESPONSE_TIMEOUT_SECONDS
        ) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, json.JSONDecodeError) as error:
        raise VoiceServiceError(
            "Harvey's local AI could not respond. Check the local AI setup and model."
        ) from error
    content = payload.get("message", {}).get("content") if isinstance(payload, dict) else None
    reply = str(content or "").strip()[:4_000]
    if not reply:
        reply = "I could not generate a response just now. Please try again."
    return {"reply": reply, "action": _local_action_from_message(message)}


async def create_local_voice_reply(message):
    """Generate a local, no-key conversational answer through Ollama."""

    direct_reply = _direct_pipeline_lookup(message) or _direct_prospecting_mission(message)
    if direct_reply:
        return direct_reply
    message, model = _prepare_local_voice_request(message)
    return await asyncio.to_thread(_create_local_reply, message, model)


def validate_local_voice_request(message):
    """Validate a streaming request before HTTP response headers are sent."""

    if not (_direct_pipeline_lookup(message) or _direct_prospecting_mission(message)):
        _prepare_local_voice_request(message)


async def stream_local_voice_reply(message):
    """Stream a local answer as newline-delimited JSON for immediate UI feedback."""

    direct_reply = _direct_pipeline_lookup(message) or _direct_prospecting_mission(message)
    if direct_reply:
        yield json.dumps({"type": "delta", "text": direct_reply["reply"]}) + "\n"
        yield json.dumps({"type": "done", "action": direct_reply["action"]}) + "\n"
        return

    message, model = _prepare_local_voice_request(message)
    action = _local_action_from_message(message)
    loop = asyncio.get_running_loop()
    events = asyncio.Queue()

    def emit(event):
        loop.call_soon_threadsafe(events.put_nowait, event)

    def generate():
        try:
            for delta in _iter_local_reply_deltas(message, model):
                emit({"type": "delta", "text": delta})
            emit({"type": "done", "action": action})
        except VoiceServiceError as error:
            emit({"type": "error", "message": str(error)})

    Thread(target=generate, daemon=True).start()
    while True:
        event = await events.get()
        yield json.dumps(event, separators=(",", ":")) + "\n"
        if event["type"] in {"done", "error"}:
            return


def _session_instructions():
    """Keep the prompt focused, multilingual, and strict about real actions."""

    summary = get_dashboard_summary()["metrics"]
    live_context = (
        f"Current local operating pulse: {summary['companies']} companies, "
        f"{summary['prospects']} prospects, {summary['verified_contacts']} verified contacts, "
        f"{summary['pending_approvals']} outreach approvals pending, and "
        f"{summary['active_onboardings']} active client engagements."
    )
    return "\n".join((
        "You are Harvey, The Nova Tek's trusted business-development operating assistant.",
        "Use English as Harvey's default language. When the user clearly speaks another language, reply in that same language; use English for mixed or uncertain input.",
        "Offer concise, practical suggestions grounded in the available Harvey data. Be transparent when information is unknown.",
        "For a business outcome, use Mission Control so the work plan, workers, receipts and real blockers stay visible. Company discovery needs a validated source. Keep every recommendation evidence-led and never claim discovery, import, email or meeting action without its recorded result.",
        "Use the supplied Harvey tools when they help. You may create a company only after an explicit request to add or create that named company.",
        "Never send email, contact a prospect, create a calendar event, invite attendees, disclose credentials, or claim an external action happened. Instead, explain that Harvey will open the appropriate approval workspace.",
        live_context,
    ))


def _multipart_body(fields):
    boundary = f"----HarveyRealtime{secrets.token_hex(16)}"
    chunks = []
    for name, value, content_type in fields:
        chunks.extend((
            f"--{boundary}\r\n".encode(),
            f'Content-Disposition: form-data; name="{name}"\r\n'.encode(),
            f"Content-Type: {content_type}\r\n\r\n".encode(),
            value if isinstance(value, bytes) else value.encode(),
            b"\r\n",
        ))
    chunks.append(f"--{boundary}--\r\n".encode())
    return boundary, b"".join(chunks)


def _create_realtime_call(sdp_offer, api_key, user_id, preferences):
    session = {
        "type": "realtime",
        "model": preferences["model"],
        "audio": {"output": {"voice": preferences["voice"]}},
        "instructions": _session_instructions(),
        "tools": VOICE_TOOLS,
        "tool_choice": "auto",
    }
    boundary, request_body = _multipart_body((
        ("sdp", sdp_offer, "application/sdp"),
        ("session", json.dumps(session, separators=(",", ":")), "application/json"),
    ))
    safety_identifier = hashlib.sha256(
        f"harvey-voice:{user_id}".encode("utf-8")
    ).hexdigest()
    request = urllib.request.Request(
        "https://api.openai.com/v1/realtime/calls",
        data=request_body,
        method="POST",
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            "OpenAI-Safety-Identifier": safety_identifier,
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.read().decode("utf-8")
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError) as error:
        raise VoiceServiceError(
            "Harvey could not start the AI voice session. Check the local AI setup and project access."
        ) from error


async def create_realtime_sdp_answer(sdp_offer, user_id):
    """Forward a browser WebRTC offer without ever exposing the API key."""

    if not isinstance(sdp_offer, (bytes, bytearray)) or not sdp_offer.strip():
        raise VoiceServiceError("A valid browser voice offer is required.")
    if len(sdp_offer) > MAX_SDP_BYTES:
        raise VoiceServiceError("The browser voice offer is too large.")

    status = get_voice_status()
    if not status["configured"]:
        raise VoiceServiceError("AI voice is not configured yet.")
    try:
        api_key = keyring.get_password(VOICE_KEYRING_SERVICE, VOICE_KEYRING_ACCOUNT)
    except Exception as error:
        raise VoiceServiceError("Harvey could not access the local AI credential vault.") from error
    if not api_key:
        raise VoiceServiceError("AI voice is not configured yet.")

    preferences = {"model": status["model"], "voice": status["voice"]}
    return await asyncio.to_thread(
        _create_realtime_call, bytes(sdp_offer), api_key, user_id, preferences
    )
