"""Focus mode: services and pages the owner has switched off for now.

The owner can pause integrations they are not using (for example Gemini, ElevenLabs, the cPanel mailbox, Google
Calendar and Ollama) and hide pages they are not working on. Nothing is deleted: saved keys stay in Windows
Credential Manager and every page still exists. Every place that loads one of these keys asks `secret()` here, so
a switched-off service cannot be used anywhere in Harvey.

The choice is stored in the `harvey_focus` table (one row). An empty value means "everything on / every page".
"""

import keyring

from app.db.database import get_connection

SERVICES = {
    # name -> the Windows Credential Manager service its key is saved under (None: no saved key)
    "gemini": "Harvey Gemini Voice",
    "elevenlabs": "Harvey ElevenLabs Voice",
    "cpanel_mail": "Harvey cPanel Mail",
    "openai_voice": "Harvey OpenAI Voice",
    "google_calendar": None,
    "ollama": None,
}
LABELS = {"gemini": "Gemini", "elevenlabs": "ElevenLabs", "cpanel_mail": "the cPanel mailbox",
          "openai_voice": "OpenAI voice", "google_calendar": "Google Calendar", "ollama": "Ollama"}


class SwitchedOff(ValueError):
    """The owner switched this service off for now."""


def create_focus_table(cursor):
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS harvey_focus (
            id INTEGER PRIMARY KEY CHECK(id = 1),
            switched_off TEXT NOT NULL DEFAULT '',
            visible_pages TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    cursor.execute("INSERT OR IGNORE INTO harvey_focus (id) VALUES (1)")


def _split(value):
    return [part.strip() for part in (value or "").split(",") if part.strip()]


def settings():
    connection = get_connection()
    try:
        row = connection.execute("SELECT switched_off, visible_pages FROM harvey_focus WHERE id = 1").fetchone()
    except Exception:      # older database without the table: nothing is switched off
        row = None
    finally:
        connection.close()
    return {"switched_off": _split(row["switched_off"]) if row else [],
            "visible_pages": _split(row["visible_pages"]) if row else []}


def update(switched_off=None, visible_pages=None):
    values, params = [], []
    if switched_off is not None:
        unknown = set(switched_off) - set(SERVICES)
        if unknown:
            raise ValueError(f"Unknown service: {', '.join(sorted(unknown))}")
        values.append("switched_off = ?")
        params.append(",".join(sorted(set(switched_off))))
    if visible_pages is not None:
        values.append("visible_pages = ?")
        params.append(",".join(dict.fromkeys(p for p in visible_pages if p)))
    if values:
        connection = get_connection()
        try:
            connection.execute(f"UPDATE harvey_focus SET {', '.join(values)}, updated_at = CURRENT_TIMESTAMP WHERE id = 1",
                               params)
            connection.commit()
        finally:
            connection.close()
    return settings()


def is_off(name):
    return name in settings()["switched_off"]


def require(name):
    if is_off(name):
        raise SwitchedOff(f"{LABELS.get(name, name)} is switched off for now.")


def secret(service, account):
    """keyring.get_password, except that a switched-off service gives nothing."""
    off = settings()["switched_off"]
    if any(SERVICES.get(name) == service for name in off):
        return None
    try:
        return keyring.get_password(service, account)
    except Exception:
        return None
