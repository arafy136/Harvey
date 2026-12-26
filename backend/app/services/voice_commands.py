"""Harvey's local voice command system.

Speech -> text runs on this PC (local_stt: Moonshine or Whisper on onnxruntime). The text is first matched
against instant commands (no AI, so they act at once: open a page, night mode, lead counts, research a
link, new goal...). Anything else goes to the local brain (Ollama on this PC) and the reply streams back
sentence by sentence, so the dashboard can start speaking it with the PC's own offline voice before the
whole answer is written. No API key, no cloud.
"""
import json
import re
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime

from app.core import focus
from app.db.database import get_connection
from app.services import local_stt

OLLAMA_URL = "http://127.0.0.1:11434"
# One context size for every local call (voice and agents): Ollama reloads the model whenever it changes.
NUM_CTX = 8192
# On this PC's 4-core laptop CPU the 1.5B model speaks about 14 words-pieces a second (3B: about 4),
# so it is the voice default; the bigger models stay available for slower, deeper answers.
DEFAULT_BRAIN = "qwen2.5:1.5b"
BRAINS = ("qwen2.5:1.5b", "qwen2.5:3b", "qwen3.5:4b")
WAKE_WORDS = ("harvey", "hey harvey", "ok harvey", "hi harvey", "hello harvey")
HISTORY_TURNS = 6

PAGES = {
    "dashboard": ("mission control", "dashboard", "home", "command center", "main screen"),
    "lead-hunter": ("lead hunter", "leads", "lead hunt", "hunter"),
    "accounts": ("accounts", "account", "users", "user accounts"),
    "agents": ("agents", "workforce", "ai workforce", "team", "my agents"),
    "work": ("goals", "tasks", "goals and tasks", "to do"),
    "operator": ("operator",),
    "computer": ("computer", "files", "file browser"),
}
OPEN_WORDS = r"(?:open|show|go to|goto|take me to|switch to|bring up|display|kholo|khol do|dikhao|par jao)"


class VoiceError(RuntimeError):
    pass


# The owner talking comes first: background agents wait while a conversation is going on, so the
# local brain and the CPU answer the owner at once.
_last_voice = {"at": 0.0}
FOREGROUND_SECONDS = 20


def mark_active():
    _last_voice["at"] = time.monotonic()


def recently_active():
    return time.monotonic() - _last_voice["at"] < FOREGROUND_SECONDS


def create_voice_table(cursor):
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS harvey_voice (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            stt_model TEXT NOT NULL DEFAULT 'moonshine-base',
            brain TEXT NOT NULL DEFAULT 'qwen2.5:1.5b',
            language TEXT NOT NULL DEFAULT 'auto',
            hands_free INTEGER NOT NULL DEFAULT 0,
            speak_replies INTEGER NOT NULL DEFAULT 1,
            voice_name TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""")
    cursor.execute("INSERT OR IGNORE INTO harvey_voice (id) VALUES (1)")


SETTING_KEYS = ("stt_model", "brain", "language", "hands_free", "speak_replies", "voice_name")


def settings():
    connection = get_connection()
    try:
        create_voice_table(connection.cursor())
        connection.commit()
        row = dict(connection.execute("SELECT * FROM harvey_voice WHERE id = 1").fetchone())
    finally:
        connection.close()
    row.pop("id", None)
    row["hands_free"], row["speak_replies"] = bool(row["hands_free"]), bool(row["speak_replies"])
    return row


def update_settings(values):
    values = {k: v for k, v in (values or {}).items() if k in SETTING_KEYS and v is not None}
    if "stt_model" in values and values["stt_model"] not in local_stt.KNOWN_MODELS:
        raise VoiceError("Choose one of the listed speech models.")
    if "brain" in values and values["brain"] not in BRAINS:
        raise VoiceError("Choose one of the listed local brains.")
    if "language" in values and values["language"] not in ("auto", "en", "ur", "hi"):
        raise VoiceError("Choose auto, English, Urdu or Hindi.")
    for key in ("hands_free", "speak_replies"):
        if key in values:
            values[key] = 1 if values[key] in (True, 1, "1", "true", "on") else 0
    if "voice_name" in values:
        values["voice_name"] = str(values["voice_name"])[:120]
    if values:
        connection = get_connection()
        try:
            create_voice_table(connection.cursor())
            connection.execute(f"UPDATE harvey_voice SET {', '.join(f'{k} = ?' for k in values)}, "
                               "updated_at = CURRENT_TIMESTAMP WHERE id = 1", tuple(values.values()))
            connection.commit()
        finally:
            connection.close()
    return settings()


def status():
    current = settings()
    models, reachable = _ollama_models()
    return {
        "settings": current,
        "speech_models": [{"name": name, "label": spec[3], "installed": local_stt.installed(name)}
                          for name, spec in local_stt.KNOWN_MODELS.items()],
        "brains": [{"name": name, "installed": name in models} for name in BRAINS],
        "ollama": {"reachable": reachable, "switched_off": focus.is_off("ollama")},
    }


# ---------------------------------------------------------------- instant commands

def _strip_wake(text):
    lowered = text.lower().strip()
    for word in sorted(WAKE_WORDS, key=len, reverse=True):
        if lowered.startswith(word):
            return text[len(word):].lstrip(" ,.!?-"), True
    return text, False


def _visible(page):
    pages = focus.settings().get("visible_pages") or []
    return not pages or page in pages


def _count(sql, args=()):
    connection = get_connection()
    try:
        row = connection.execute(sql, args).fetchone()
        return row[0] if row else 0
    except Exception:
        return 0
    finally:
        connection.close()


def instant(text, user_id=None):
    """Match commands that need no AI. Returns {say, action} or None."""
    clean = " ".join((text or "").split())
    low = clean.lower().strip(" .!?")
    if not low:
        return None
    if re.fullmatch(r"(?:stop|cancel|quiet|be quiet|shut up|never ?mind|chup|bas|ruko)(?: talking| it)?", low):
        return {"say": "", "action": {"type": "stop"}}
    if re.search(r"\b(?:night|dark) mode\b", low) or re.search(r"\b(?:turn|switch) (?:off|down) the lights?\b", low):
        return {"say": "Night mode.", "action": {"type": "theme", "value": "dark"}}
    if re.search(r"\b(?:light|day) mode\b", low):
        return {"say": "Light mode.", "action": {"type": "theme", "value": "light"}}
    if re.fullmatch(r"(?:what(?:'s| is) the )?time(?: is it)?(?: now)?|what time is it(?: now)?|time kya hai|kitne baje hain", low):
        return {"say": datetime.now().strftime("It's %I:%M %p.").replace(" 0", " "), "action": None}
    if re.fullmatch(r"(?:what(?:'s| is) )?(?:the )?(?:date|day)(?: today| is it today| is it)?|what day is (?:it|today)|aaj kya date hai", low):
        return {"say": datetime.now().strftime("Today is %A, %B %d."), "action": None}
    from app.services import voice_sales
    owner = voice_sales.is_owner(user_id)
    if owner:
        found = voice_sales.command(clean, _visible)
        if found:
            return found
    url = re.search(r"https?://\S+", clean)
    if url and re.search(r"\b(?:research|hunt|check|find|lead)\b", low):
        return _research(url.group(0).rstrip(".,)"), user_id)
    if re.search(r"\bhow many leads\b|\bleads? count\b|\bkitn[ae] leads?\b", low):
        total = _count("SELECT COUNT(*) FROM lead_hunts")
        ready = _count("SELECT COUNT(*) FROM lead_hunts WHERE status = 'ready'")
        busy = _count("SELECT COUNT(*) FROM lead_hunts WHERE status IN ('queued','researching')")
        say = f"You have {total} leads: {ready} ready for review" + (f" and {busy} still being researched." if busy else ".")
        return {"say": say, "action": None}
    if re.search(r"\b(?:latest|last|newest|recent) lead\b", low):
        return _latest_lead()
    if re.search(r"\b(?:agents?|workforce|team)\b.*\b(?:status|doing|up to|report)\b|\bstatus of (?:the )?(?:agents?|team)\b", low):
        return _agents_status()
    goal = re.match(r"(?:new goal|add (?:a )?goal|create (?:a )?goal|goal)[:,]?\s+(.{4,300})$", clean, re.I)
    if goal:
        return _new_goal(goal.group(1).strip(" ."), user_id)
    pages = {**PAGES, **voice_sales.PAGES} if owner and _visible("inbox") and focus.settings()["visible_pages"] else PAGES
    for page, words in sorted(pages.items(), key=lambda item: not _visible(item[0])):      # the pages in the menu first
        names = "|".join(re.escape(w) for w in sorted(words, key=len, reverse=True))
        if re.search(rf"\b{OPEN_WORDS}\s+(?:me\s+)?(?:the\s+|my\s+)?(?:{names})(?:\s+page)?\b", low) or \
                re.fullmatch(rf"(?:{names})(?: page)?", low) or re.search(rf"\b(?:{names})\s+(?:kholo|dikhao)\b", low):
            if not _visible(page):
                return {"say": f"That page is hidden in focus mode for now.", "action": None}
            label = "Mission control" if page == "dashboard" else words[0].capitalize()
            return {"say": f"Opening {label}.", "action": {"type": "open_page", "page": page}}
    return None


def _research(url, user_id):
    from app.services import lead_hunter_service as hunter
    try:
        hunt = hunter.create_hunt(url, "", "", user_id or 1)
    except hunter.LeadHunterError as error:
        return {"say": str(error), "action": {"type": "open_page", "page": "lead-hunter"}}
    return {"say": "Researching that job now. I'll have it ready in a few minutes.",
            "action": {"type": "open_page", "page": "lead-hunter", "hunt_id": hunt["id"]}}


def _latest_lead():
    connection = get_connection()
    try:
        row = connection.execute("""SELECT id, company_name, status, stage, to_email FROM lead_hunts
                                    ORDER BY id DESC LIMIT 1""").fetchone()
    except Exception:
        row = None
    finally:
        connection.close()
    if not row:
        return {"say": "There are no leads yet.", "action": {"type": "open_page", "page": "lead-hunter"}}
    name = row["company_name"] or "an unnamed business"
    say = f"The latest lead is {name}. {row['stage'] or row['status']}."
    if row["to_email"]:
        say += " It has an email address ready."
    return {"say": say, "action": {"type": "open_page", "page": "lead-hunter", "hunt_id": row["id"]}}


def _agents_status():
    connection = get_connection()
    try:
        rows = connection.execute("""SELECT name, status FROM agents WHERE archived_at IS NULL ORDER BY id""").fetchall()
        waiting = connection.execute("SELECT COUNT(*) FROM agent_approvals WHERE status = 'pending'").fetchone()[0]
    except Exception:
        rows, waiting = [], 0
    finally:
        connection.close()
    if not rows:
        return {"say": "No agents are set up yet.", "action": None}
    busy = [r["name"] for r in rows if r["status"] == "running"]
    say = f"{len(rows)} agents. " + (f"{', '.join(busy)} working now. " if busy else "All are idle. ")
    if waiting:
        say += f"{waiting} approval{'s' if waiting != 1 else ''} waiting for you."
    return {"say": say.strip(), "action": None}


def _new_goal(title, user_id):
    from app.services import agent_service
    try:
        goal = agent_service.create_goal({"title": title[:300]}, user_id or 1)
    except Exception as error:
        return {"say": f"I couldn't add that goal: {error}", "action": None}
    return {"say": f"Goal added: {goal['title']}. Harvey will plan it.", "action": {"type": "open_page", "page": "work"}}


# ---------------------------------------------------------------- local brain

def _ollama_models():
    try:
        with urllib.request.urlopen(f"{OLLAMA_URL}/api/tags", timeout=2) as response:
            return {m["name"] for m in json.loads(response.read()).get("models", [])}, True
    except Exception:
        return set(), False


def _context(owner=False):
    leads = _count("SELECT COUNT(*) FROM lead_hunts")
    ready = _count("SELECT COUNT(*) FROM lead_hunts WHERE status = 'ready'")
    goals = _count("SELECT COUNT(*) FROM agent_goals WHERE status = 'active'")
    now = datetime.now().strftime("%A %d %B %Y, %I:%M %p")
    from app.services import voice_sales
    if owner and _visible("inbox") and focus.settings()["visible_pages"]:
        facts = [voice_sales._answer(word) for word in ("leads", "replies", "meetings", "proposals", "invoices")]
        return f"Now: {now}. " + " ".join(f["say"] for f in facts if f)
    return (f"Now: {now}. Lead Hunter has {leads} leads ({ready} ready for review). "
            f"{goals} active goals for the AI agents.")


SYSTEM = """You are Harvey, the voice of The Nova Tek's business operating system, running fully on the owner's PC.
The owner runs a design and web studio (branding, Shopify and WordPress sites) and finds clients on Upwork and Freelancer.
Speak like a sharp, warm assistant: short, natural spoken sentences, no lists, no markdown, no emojis. Usually one to
three sentences. If the owner speaks Roman Urdu, you may answer in simple Roman Urdu; otherwise English.
Never invent leads, emails, numbers or actions that did not happen. If something needs a page, say which one:
Lead Hunter (research a job post), Mission control, AI workforce (agents), Goals and tasks, Accounts.
Each message starts with [Facts: ...] about Harvey right now. Mention a fact only when the owner asks about it,
and repeat it exactly; never say leads were reviewed, sent or won unless the facts say so."""


_history = []
_history_lock = threading.Lock()


def _ollama_stream(text, brain, owner=False):
    if focus.is_off("ollama"):
        raise VoiceError("The local brain (Ollama) is switched off in focus mode.")
    with _history_lock:
        history = list(_history[-HISTORY_TURNS * 2:])
    body = json.dumps({
        "model": brain, "stream": True, "think": False, "keep_alive": "30m",
        "options": {"temperature": 0.5, "num_ctx": NUM_CTX, "num_predict": 180},
        # The system prompt never changes, so Ollama reuses its cached prompt and answers sooner.
        "messages": [{"role": "system", "content": SYSTEM}, *history,
                     {"role": "user", "content": f"[Facts: {_context(owner)}]\n{text[:1000]}"}],
    }).encode()
    request = urllib.request.Request(f"{OLLAMA_URL}/api/chat", data=body, method="POST",
                                     headers={"Content-Type": "application/json"})
    try:
        response = urllib.request.urlopen(request, timeout=120)
    except urllib.error.HTTPError as error:
        raise VoiceError(f"The local brain returned an error ({error.code}). Is {brain} installed in Ollama?") from None
    except (urllib.error.URLError, TimeoutError, OSError):
        raise VoiceError("The local brain (Ollama) is not running. Start Ollama and try again.") from None
    with response:
        for line in response:
            if not line.strip():
                continue
            chunk = json.loads(line)
            piece = chunk.get("message", {}).get("content", "")
            if piece:
                yield piece
            if chunk.get("done"):
                break


SENTENCE_END = re.compile(r"(.+?[.!?])(\s+|$)", re.S)


def ask_brain(text, brain=None, owner=False):
    """Yield the reply sentence by sentence, as soon as each sentence is complete."""
    brain = brain or settings()["brain"]
    buffer, whole = "", ""
    for piece in _ollama_stream(text, brain, owner):
        buffer += piece
        whole += piece
        while True:
            match = SENTENCE_END.match(buffer)
            if not match or (not match.group(2) and len(buffer) == match.end(1)):
                break
            sentence = match.group(1).strip()
            buffer = buffer[match.end():]
            if sentence:
                yield _speakable(sentence)
    if buffer.strip():
        yield _speakable(buffer.strip())
    with _history_lock:
        _history.extend([{"role": "user", "content": text[:1000]}, {"role": "assistant", "content": whole[:2000]}])
        del _history[:-HISTORY_TURNS * 2]


def _speakable(text):
    text = re.sub(r"[*_#`>]+", "", text)
    return re.sub(r"\s+", " ", text).strip()


def warm_up():
    """Load the speech model and the local brain in the background, so the first command answers at once."""
    current = settings()
    local_stt.warm_up(current["stt_model"])

    def brain():
        if focus.is_off("ollama"):
            return
        body = json.dumps({"model": current["brain"], "keep_alive": "30m", "messages": [],
                           "options": {"num_ctx": NUM_CTX}}).encode()
        try:
            urllib.request.urlopen(urllib.request.Request(f"{OLLAMA_URL}/api/chat", data=body, method="POST",
                                                          headers={"Content-Type": "application/json"}), timeout=120).read()
        except Exception:
            pass
    threading.Thread(target=brain, name="ollama-warm-up", daemon=True).start()


# ---------------------------------------------------------------- one command, start to finish

def handle(text, user_id=None, require_wake=False, transcript_meta=None):
    """Yields events for the dashboard: transcript, action, say (one per sentence), error, done."""
    yield {"type": "transcript", "text": text, **(transcript_meta or {})}
    command, woken = _strip_wake(text)
    if woken or not require_wake:
        mark_active()
    if require_wake and not woken:
        yield {"type": "ignored", "reason": "no wake word"}
        yield {"type": "done"}
        return
    if not command.strip():
        yield {"type": "say", "text": "Yes?"}
        yield {"type": "done"}
        return
    matched = instant(command, user_id)
    if matched:
        if matched.get("action"):
            yield {"type": "action", "action": matched["action"]}
        if matched.get("say"):
            yield {"type": "say", "text": matched["say"]}
        yield {"type": "done", "instant": True}
        return
    try:
        from app.services import voice_sales
        for sentence in ask_brain(command, owner=voice_sales.is_owner(user_id)):
            mark_active()
            yield {"type": "say", "text": sentence}
    except VoiceError as error:
        yield {"type": "error", "text": str(error)}
    mark_active()
    yield {"type": "done"}
