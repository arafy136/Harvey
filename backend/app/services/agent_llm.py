"""AI brains for agents: local Ollama or Google Gemini, JSON decisions only.

The model proposes one next action as JSON. The runtime validates it against
the agent's allowed skills before anything happens. Keys stay in the
Windows credential vault and are never returned to the browser.
"""

import json
import time
import urllib.error
import urllib.request

import keyring

from app.db.database import get_connection
from app.core import focus

OLLAMA_URL = "http://127.0.0.1:11434"
GEMINI_MODEL = "gemini-3-flash-preview"


class BrainError(RuntimeError):
    """The selected brain could not produce a decision."""


def _local_model():
    from app.services.voice_service import DEFAULT_LOCAL_MODEL, _local_voice_preferences
    connection = get_connection()
    try:
        return _local_voice_preferences(connection).get("model") or DEFAULT_LOCAL_MODEL
    except Exception:
        return DEFAULT_LOCAL_MODEL
    finally:
        connection.close()


def brain_status():
    """Cheap availability check shown on the Agents page."""
    from app.services.voice_service import _ollama_models
    from app.services import gemini_service
    reachable, models = _ollama_models()
    model = _local_model()
    if focus.is_off("ollama"):
        reachable, models = False, set()
    return {
        "local": {"available": reachable and model in models, "model": model,
                  "note": None if reachable and model in models else
                  ("Ollama is switched off for now." if focus.is_off("ollama") else "Ollama is not running." if not reachable else f"Model {model} is not installed in Ollama.")},
        "gemini": {"available": gemini_service.has_key(), "model": GEMINI_MODEL,
                   "note": None if gemini_service.has_key() else "Gemini is switched off for now (focus mode). Its key is still saved." if focus.is_off("gemini")
                   else "Add a Gemini API key on the Voice page."},
        "rules": {"available": True, "model": None, "note": None},
    }


def _parse(text):
    text = (text or "").strip()
    if text.startswith("```"):
        text = text.strip("`")
        text = text[text.find("{"):]
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        raise BrainError("The AI brain did not return a JSON decision.")
    try:
        value = json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        raise BrainError("The AI brain returned malformed JSON.") from None
    if not isinstance(value, dict):
        raise BrainError("The AI brain returned an unexpected decision.")
    return value


def _wait_for_owner(limit=120):
    """The owner's voice conversation goes first; a background agent waits (up to two minutes)."""
    from app.services import voice_commands
    waited = 0
    while voice_commands.recently_active() and waited < limit:
        time.sleep(1)
        waited += 1


def _ollama(system, messages):
    if focus.is_off("ollama"):
        raise BrainError("Ollama is switched off for now.")
    _wait_for_owner()
    body = json.dumps({
        "model": _local_model(), "stream": False, "format": "json", "think": False, "keep_alive": "30m",
        "options": {"temperature": 0.2, "num_ctx": 8192, "num_predict": 600},   # one size for every local call
        "messages": [{"role": "system", "content": system}, *messages],
    }).encode()
    request = urllib.request.Request(f"{OLLAMA_URL}/api/chat", data=body, method="POST",
                                     headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=180) as response:
            payload = json.loads(response.read(2_000_000))
    except urllib.error.HTTPError as error:
        raise BrainError(f"Local AI returned an error ({error.code}). Check the model in Ollama.") from None
    except (urllib.error.URLError, TimeoutError, OSError):
        raise BrainError("Local AI (Ollama) is not reachable or took too long.") from None
    return _parse(payload.get("message", {}).get("content"))


def _gemini(system, messages):
    from app.services import gemini_service
    try:
        key = focus.secret(gemini_service.SERVICE, gemini_service.ACCOUNT)
    except Exception:
        key = None
    if not key:
        raise BrainError("Gemini is switched off for now (focus mode). Its key is still saved." if focus.is_off("gemini")
                         else "Gemini is not configured. Add its API key on the Voice page.")
    contents = [{"role": "model" if m["role"] == "assistant" else "user", "parts": [{"text": m["content"]}]}
                for m in messages]
    body = json.dumps({
        "systemInstruction": {"parts": [{"text": system}]}, "contents": contents,
        "generationConfig": {"temperature": 0.2, "maxOutputTokens": 1500, "responseMimeType": "application/json"},
    }).encode()
    request = urllib.request.Request(
        f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent",
        data=body, method="POST", headers={"Content-Type": "application/json", "x-goog-api-key": key})
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            payload = json.loads(response.read(2_000_000))
    except urllib.error.HTTPError as error:
        reasons = {401: "Gemini rejected the API key.", 403: "Gemini rejected access for this key.",
                   404: "The Gemini model is unavailable for this account.", 429: "Gemini's usage limit was reached."}
        raise BrainError(reasons.get(error.code, f"Gemini returned an error ({error.code}).")) from None
    except (urllib.error.URLError, TimeoutError, OSError):
        raise BrainError("Could not reach Gemini.") from None
    candidates = payload.get("candidates") or []
    parts = candidates[0].get("content", {}).get("parts", []) if candidates else []
    return _parse("".join(p.get("text", "") for p in parts if not p.get("thought")))


def decide(brain, system, messages):
    if brain == "local":
        return _ollama(system, messages)
    if brain == "gemini":
        return _gemini(system, messages)
    raise BrainError("This agent uses built-in rules, not an AI brain.")


def ask_json(system, asked):
    """One question to the owner's cloud AI: Gemini, or their Codex when Gemini's small daily limit is reached. Returns a dict."""
    from app.services import lead_hunter_service as hunter
    text = json.dumps(asked, ensure_ascii=False)
    try:
        return _gemini(system, [{"role": "user", "content": text}])
    except BrainError as error:
        try:
            answer = hunter._parse_json(hunter._call_codex(f"{system}\n\nThe JSON:\n{text}", False)[0])
        except hunter.LeadHunterError as second:
            raise BrainError(f"{error} {second}") from None
    if not isinstance(answer, dict):
        raise BrainError("The AI did not return the expected result.")
    return answer
