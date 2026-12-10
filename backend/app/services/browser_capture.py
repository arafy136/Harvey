"""A bounded, explicit browser capture exchanged with the local Chrome helper."""

import ipaddress
import json
import os
from pathlib import Path
import tempfile
from urllib.parse import urlsplit, urlunsplit


BLOCKED_DOMAINS = (
    "upwork.com", "freelancer.com", "linkedin.com", "threads.net",
    "instagram.com", "facebook.com", "google.com", "googleusercontent.com", "gmail.com",
    "microsoft.com", "live.com", "office.com",
)


def capture_path():
    directory = os.environ.get("HARVEY_BROWSER_CAPTURE_DIR")
    if not directory:
        directory = str(Path(os.environ.get("LOCALAPPDATA", tempfile.gettempdir())) / "Harvey" / "browser_bridge")
    return Path(directory) / "last_capture.json"


def clean_capture(payload):
    if not isinstance(payload, dict) or set(payload) != {"url", "title", "selection"}:
        raise ValueError("Invalid page capture.")
    url, title, selection = (payload[key] for key in ("url", "title", "selection"))
    if not all(isinstance(value, str) for value in (url, title, selection)):
        raise ValueError("Invalid page capture.")
    if len(url) > 2048 or len(title) > 500 or len(selection) > 4000:
        raise ValueError("Page capture is too long.")
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower().rstrip(".")
        if parts.scheme not in ("http", "https") or not host or parts.username or parts.password:
            raise ValueError
        port = parts.port
        if any(host == blocked or host.endswith("." + blocked) for blocked in BLOCKED_DOMAINS):
            raise ValueError
        try:
            if not ipaddress.ip_address(host).is_global:
                raise ValueError
        except ValueError:
            # A syntactically valid IP that is private must remain blocked.
            try:
                ipaddress.ip_address(host)
            except ValueError:
                if "." not in host or host.endswith((".local", ".localhost", ".internal")):
                    raise ValueError
            else:
                raise ValueError
        netloc = host if port is None else f"{host}:{port}"
        if ":" in host:
            netloc = f"[{host}]" + (f":{port}" if port else "")
        safe_url = urlunsplit((parts.scheme, netloc, parts.path, "", ""))
    except ValueError:
        raise ValueError("Use a public business website; account and private pages are excluded.") from None
    return {"url": safe_url, "title": title.strip(), "selection": selection.strip()}


def save_capture(payload):
    capture = clean_capture(payload)
    target = capture_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    filename = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=target.parent, delete=False) as stream:
            filename = stream.name
            json.dump(capture, stream, ensure_ascii=False)
        os.replace(filename, target)
    finally:
        if filename and os.path.exists(filename):
            os.unlink(filename)
    return capture


def get_capture():
    try:
        with capture_path().open(encoding="utf-8") as stream:
            return clean_capture(json.load(stream))
    except (OSError, ValueError, json.JSONDecodeError):
        return None


def clear_capture():
    capture_path().unlink(missing_ok=True)
