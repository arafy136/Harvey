"""Plain orders for the computer that need no AI: open an app, a folder or a website, search, find a file, read a page.

`steps("open chrome and then open my downloads folder")` gives the actions in order, or [] when a part is not plain;
then the whole order goes to the AI that looks at the screen.
"""

import re
import urllib.parse
from pathlib import Path

APPS = {"notepad": "notepad", "calculator": "calc", "calc": "calc", "chrome": "chrome", "google chrome": "chrome", "edge": "msedge", "excel": "excel", "word": "winword", "powerpoint": "powerpnt", "outlook": "outlook",
        "paint": "mspaint", "file explorer": "explorer", "explorer": "explorer", "files": "explorer", "settings": "ms-settings:", "windows settings": "ms-settings:"}
FOLDERS = {"downloads": "Downloads", "documents": "Documents", "desktop": "Desktop", "pictures": "Pictures", "videos": "Videos", "music": "Music"}
SITE = r"(?:https?://)?(?:www\.)?[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,12}(?:/\S*)?"


def _one(part):
    part = re.sub(r"^(?:please|zara|harvey,?)\s+", "", " ".join(part.split()).strip(" .!"), flags=re.I)
    opened = re.fullmatch(r"(?:open|start|launch|show(?: me)?|go to|visit)\s+(?:the\s+|my\s+)?(.+?)(?:\s+(?:app|folder|website|site))?", part, re.I) or re.fullmatch(r"(.+?)\s+(?:kholo|khol do|open karo|chalao)", part, re.I)
    if opened:
        what = opened[1].strip().lower()
        if what in APPS:
            return "open_app", {"name": APPS[what]}
        if what in FOLDERS:
            return "open_path", {"path": str(Path.home() / FOLDERS[what])}
        if re.fullmatch(SITE, what, re.I):
            return "browser_open", {"url": opened[1].strip()}
    asked = re.fullmatch(r"(?:search|google)\s+(?:(?:on\s+)?(?:google|the web|the internet)\s+)?(?:for\s+)?(.{2,200})", part, re.I)
    if asked:
        maps = re.fullmatch(r"(?:google\s+)?maps?\s+(?:for\s+)?(.+)", asked[1], re.I)
        return "browser_open", {"url": f"https://www.google.com/maps/search/{urllib.parse.quote(maps[1])}" if maps else "https://www.google.com/search?" + urllib.parse.urlencode({"q": asked[1]})}
    asked = re.fullmatch(r"find\s+(?:the\s+|my\s+|a\s+)?files?\s+(?:called\s+|named\s+)?(.{2,120})", part, re.I)
    if asked:
        return "find", {"root": str(Path.home()), "pattern": asked[1].strip("\"' ")}
    if re.fullmatch(r"(?:read|tell me what is on)\s+(?:the|this|that)\s+(?:web)?page", part, re.I):
        return "browser_read", {}
    return None


def steps(prompt):
    lead = re.search(r"#lead (\d+)$", prompt)
    if lead:
        return [("check_prospect", {"lead_id": int(lead[1])})]
    parts = [p for p in re.split(r"\s*(?:,?\s+(?:and\s+then|then|phir)\s+|\n+)\s*", prompt.strip()) if p.strip()]
    plan = [_one(p) for p in parts]
    return plan if plan and all(plan) else []
