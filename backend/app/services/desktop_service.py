"""Harvey's desktop layer: files, folders and apps the owner has opened up.

Safety model
- Harvey sees only folders the owner added on the Computer page. Each folder
  is read-only or read-and-write. Everything else on the PC is invisible.
- Paths are resolved and checked on every call: no "..", no links or
  junctions, no hidden or secret-looking files, no system folders.
- Writes never delete. Before a file is changed its previous content is
  saved so the owner can restore it from the dashboard.
- Apps run only from the owner's list, with no arguments or shell. Files open
  with their default app only for document types, never scripts or programs.
- Every action (by the owner or an agent) is written to an append-only log.
"""

import fnmatch
import json
import os
import stat
import subprocess
import webbrowser
from pathlib import Path, PureWindowsPath

from app.db.database import get_connection
from app.services.os_action_service import (
    _BLOCKED_NAMES, _BLOCKED_PARTS, _BLOCKED_SUFFIXES, OSActionError, _validated_url,
)

MAX_READ_BYTES = 256 * 1024
MAX_WRITE_CHARS = 500_000
MAX_VERSION_BYTES = 2 * 1024 * 1024
TEXT_SUFFIXES = {".txt", ".md", ".csv", ".json", ".html", ".htm", ".css", ".xml", ".yaml", ".yml", ".log",
                 ".ini", ".toml", ".py", ".js", ".ts", ".tsx", ".jsx", ".sql", ".rtf", ".tsv", ".svg"}
OPENABLE_SUFFIXES = {".txt", ".md", ".csv", ".pdf", ".docx", ".doc", ".xlsx", ".xls", ".pptx", ".ppt", ".odt",
                     ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg", ".mp4", ".mp3", ".wav",
                     ".json", ".html", ".htm", ".rtf", ".zip"}
EXECUTABLE_SUFFIXES = {".exe", ".bat", ".cmd", ".com", ".ps1", ".psm1", ".vbs", ".vbe", ".js", ".jse", ".wsf",
                       ".wsh", ".msi", ".msp", ".scr", ".lnk", ".url", ".reg", ".dll", ".hta", ".cpl", ".jar",
                       ".appref-ms", ".sys", ".inf", ".pif", ".application", ".gadget", ".msc"}
WRITABLE_SUFFIXES = TEXT_SUFFIXES - {".js", ".py", ".ts", ".tsx", ".jsx", ".html", ".htm", ".svg"}
REPARSE_POINT, HIDDEN, SYSTEM = 0x400, 0x2, 0x4


class DesktopError(ValueError):
    """Shown to the owner (and to agents) as is."""


# ---------------------------------------------------------------- audit

def _log(actor_type, actor_id, kind, target, status, message=""):
    connection = get_connection()
    try:
        with connection:
            connection.execute("""INSERT INTO desktop_actions (actor_type, actor_id, kind, target, status, message)
                VALUES (?, ?, ?, ?, ?, ?)""", (actor_type, actor_id, kind, str(target)[:1000], status, message[:1000]))
    finally:
        connection.close()


def _audited(kind):
    """Record success, refusal or failure of every desktop operation."""
    def wrap(function):
        wants_actor = "_actor" in function.__code__.co_varnames[:function.__code__.co_argcount + function.__code__.co_kwonlyargcount]

        def inner(*args, actor_type="user", actor_id=None, **kwargs):
            if wants_actor:
                kwargs["_actor"] = (actor_type, actor_id)
            target = " ".join(str(a) for a in args)[:300] or str(kwargs.get("url", ""))
            try:
                result = function(*args, **kwargs)
            except DesktopError as error:
                _log(actor_type, actor_id, kind, target, "refused", str(error))
                raise
            except OSError as error:
                _log(actor_type, actor_id, kind, target, "failed", error.strerror or type(error).__name__)
                raise DesktopError("Windows could not complete that operation.") from None
            _log(actor_type, actor_id, kind, result.get("target", target), "completed", result.get("summary", ""))
            return result
        inner.__name__ = function.__name__
        inner.__doc__ = function.__doc__
        return inner
    return wrap


def list_desktop_actions(limit=60):
    connection = get_connection()
    try:
        return [dict(r) for r in connection.execute(
            "SELECT * FROM desktop_actions ORDER BY id DESC LIMIT ?", (limit,)).fetchall()]
    finally:
        connection.close()


# ---------------------------------------------------------------- folders

def _forbidden_roots():
    home = Path.home()
    roots = [Path(os.environ.get("SystemRoot", r"C:\Windows")), Path(os.environ.get("ProgramFiles", r"C:\Program Files")),
             Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")),
             Path(os.environ.get("ProgramData", r"C:\ProgramData")), home / "AppData"]
    return [r.resolve() for r in roots if str(r)]


def _is_link_or_hidden(path, allow_hidden=False):
    info = path.stat(follow_symlinks=False)
    attributes = getattr(info, "st_file_attributes", 0)
    if stat.S_ISLNK(info.st_mode) or attributes & REPARSE_POINT:
        return True
    return not allow_hidden and bool(attributes & (HIDDEN | SYSTEM))


def _blocked_name(name):
    low = name.casefold()
    return (name.startswith(".") or low in _BLOCKED_NAMES or low in _BLOCKED_PARTS
            or Path(low).suffix in _BLOCKED_SUFFIXES or "secret" in low or "password" in low)


def validate_root(path_text):
    if not isinstance(path_text, str) or not path_text.strip() or len(path_text) > 500 or "\x00" in path_text:
        raise DesktopError("Enter the full path of a folder, e.g. C:\\Users\\you\\Documents\\Clients.")
    candidate = PureWindowsPath(path_text.strip().strip('"'))
    if not candidate.is_absolute():
        raise DesktopError("Enter the full folder path, starting with the drive letter.")
    try:
        path = Path(candidate).resolve(strict=True)
    except OSError:
        raise DesktopError("That folder does not exist.") from None
    if not path.is_dir():
        raise DesktopError("That path is a file, not a folder.")
    if path == Path(path.anchor) or path == Path.home().resolve():
        raise DesktopError("Choose a specific folder, not a whole drive or your entire user folder.")
    for root in _forbidden_roots():
        if path == root or root in path.parents:
            raise DesktopError("System and application folders cannot be opened to Harvey.")
    if any(_blocked_name(part) for part in path.parts[1:]):
        raise DesktopError("This folder looks private (hidden, secrets or credentials) and cannot be added.")
    current = Path(path.anchor)
    for part in path.parts[1:]:
        current = current / part
        if _is_link_or_hidden(current, allow_hidden=True):
            raise DesktopError("Folders reached through links or junctions cannot be added.")
    return path


def list_folders(include_disabled=True):
    connection = get_connection()
    try:
        rows = connection.execute("SELECT * FROM desktop_folders " +
                                  ("" if include_disabled else "WHERE enabled = 1 ") + "ORDER BY label").fetchall()
        folders = []
        for row in rows:
            folder = dict(row)
            folder["enabled"] = bool(folder["enabled"])
            folder["available"] = Path(folder["path"]).is_dir()
            folders.append(folder)
        return folders
    finally:
        connection.close()


@_audited("folder_added")
def add_folder(path_text, label="", access="read"):
    if access not in ("read", "read_write"):
        raise DesktopError("Access must be read or read_write.")
    path = validate_root(path_text)
    label = (label or "").strip()[:80] or path.name
    connection = get_connection()
    try:
        with connection:
            existing = [Path(r["path"]) for r in connection.execute("SELECT path FROM desktop_folders").fetchall()]
            for other in existing:
                if other == path:
                    raise DesktopError("This folder is already added.")
                if other in path.parents or path in other.parents:
                    raise DesktopError(f"This folder overlaps with one already added ({other}). Edit that one instead.")
            folder_id = connection.execute("INSERT INTO desktop_folders (label, path, access) VALUES (?, ?, ?)",
                                           (label, str(path), access)).lastrowid
    finally:
        connection.close()
    return {"id": folder_id, "label": label, "path": str(path), "access": access, "target": str(path),
            "summary": f"Opened '{label}' to Harvey ({'read and write' if access == 'read_write' else 'read only'})."}


@_audited("folder_changed")
def update_folder(folder_id, access=None, enabled=None, label=None):
    connection = get_connection()
    try:
        with connection:
            row = connection.execute("SELECT * FROM desktop_folders WHERE id = ?", (folder_id,)).fetchone()
            if not row:
                raise DesktopError("That folder is not in Harvey's list.")
            if access is not None and access not in ("read", "read_write"):
                raise DesktopError("Access must be read or read_write.")
            connection.execute("""UPDATE desktop_folders SET access = COALESCE(?, access),
                enabled = COALESCE(?, enabled), label = COALESCE(?, label), updated_at = CURRENT_TIMESTAMP
                WHERE id = ?""", (access, None if enabled is None else int(bool(enabled)),
                                  (label or "").strip()[:80] or None, folder_id))
    finally:
        connection.close()
    return {"target": row["path"], "summary": f"Changed access for '{row['label']}'."}


@_audited("folder_removed")
def remove_folder(folder_id):
    connection = get_connection()
    try:
        with connection:
            row = connection.execute("SELECT * FROM desktop_folders WHERE id = ?", (folder_id,)).fetchone()
            if not row:
                raise DesktopError("That folder is not in Harvey's list.")
            connection.execute("DELETE FROM desktop_folders WHERE id = ?", (folder_id,))
    finally:
        connection.close()
    return {"target": row["path"], "summary": f"Closed '{row['label']}' to Harvey. Its files were not touched."}


def _folder(folder_id, need_write=False):
    connection = get_connection()
    try:
        row = connection.execute("SELECT * FROM desktop_folders WHERE id = ?", (folder_id,)).fetchone()
    finally:
        connection.close()
    if not row or not row["enabled"]:
        raise DesktopError("That folder is not open to Harvey. Add or enable it on the Computer page.")
    if need_write and row["access"] != "read_write":
        raise DesktopError(f"'{row['label']}' is read-only for Harvey. Change it to read and write on the Computer page.")
    root = Path(row["path"])
    if not root.is_dir():
        raise DesktopError(f"'{row['label']}' is not available on this computer right now.")
    return dict(row), root.resolve(strict=True)


def _resolve(root, relative_path, *, must_exist=True):
    """Map a relative path into the root, refusing anything that escapes it."""
    if not isinstance(relative_path, str) or len(relative_path) > 500 or "\x00" in relative_path:
        raise DesktopError("Use a short path inside the folder.")
    text = relative_path.strip().replace("\\", "/").strip("/")
    pure = PureWindowsPath(text)
    if pure.is_absolute() or pure.drive or any(part == ".." for part in pure.parts) or ":" in text:
        raise DesktopError("Use a path inside the folder, without drive letters or '..'.")
    parts = [p for p in pure.parts if p not in ("", ".")]
    if any(_blocked_name(part) for part in parts):
        raise DesktopError("Hidden, secret and database files are not available to Harvey.")
    if not must_exist and parts:
        name = parts[-1]
        stem = name.split(".")[0].upper()
        if (any(c in name for c in '<>:"|?*') or name.endswith((" ", ".")) or len(name) > 150
                or stem in {"CON", "PRN", "AUX", "NUL", *{f"COM{i}" for i in range(10)}, *{f"LPT{i}" for i in range(10)}}):
            raise DesktopError("That name is not allowed on Windows.")
    current = root
    for index, part in enumerate(parts):
        current = current / part
        if os.path.lexists(current):
            if _is_link_or_hidden(current):
                raise DesktopError("Links, junctions and hidden items are not available to Harvey.")
        elif must_exist or index < len(parts) - 1:
            raise DesktopError("That file or folder does not exist.")
    target = (root / Path(*parts)) if parts else root
    resolved = target.resolve(strict=must_exist) if must_exist else target.parent.resolve(strict=True) / target.name
    if resolved != root and root not in resolved.parents:
        raise DesktopError("That path is outside the folder.")
    return resolved, "/".join(parts)


# ---------------------------------------------------------------- files

def _entry(path, root):
    info = path.stat(follow_symlinks=False)
    return {"name": path.name, "path": path.relative_to(root).as_posix(),
            "type": "folder" if stat.S_ISDIR(info.st_mode) else "file",
            "size": info.st_size if stat.S_ISREG(info.st_mode) else None,
            "modified": int(info.st_mtime)}


@_audited("list")
def list_dir(folder_id, relative_path=""):
    folder, root = _folder(folder_id)
    path, clean = _resolve(root, relative_path)
    if not path.is_dir():
        raise DesktopError("That is a file, not a folder.")
    entries = []
    with os.scandir(path) as scan:
        for item in scan:
            if _blocked_name(item.name):
                continue
            candidate = Path(item.path)
            try:
                if _is_link_or_hidden(candidate):
                    continue
                entry = _entry(candidate, root)
            except OSError:
                continue
            entries.append(entry)
            if len(entries) >= 500:
                break
    entries.sort(key=lambda e: (e["type"] != "folder", e["name"].casefold()))
    return {"folder": {"id": folder["id"], "label": folder["label"], "access": folder["access"]},
            "path": clean, "entries": entries, "truncated": len(entries) >= 500,
            "target": f"{folder['label']}/{clean}", "summary": f"Listed {len(entries)} items in {folder['label']}/{clean}"}


def _decode(data):
    for encoding in ("utf-8-sig", "utf-16") if data[:2] in (b"\xff\xfe", b"\xfe\xff") else ("utf-8-sig", "cp1252"):
        try:
            text = data.decode(encoding)
            if "\x00" in text:
                continue
            return text
        except UnicodeDecodeError:
            continue
    return None


@_audited("read")
def read_file(folder_id, relative_path):
    folder, root = _folder(folder_id)
    path, clean = _resolve(root, relative_path)
    if not path.is_file():
        raise DesktopError("That is not a file.")
    if path.suffix.lower() not in TEXT_SUFFIXES:
        raise DesktopError(f"Harvey can read text files only ({path.suffix or 'no extension'} is not supported yet). "
                           "You can open it with its app instead.")
    size = path.stat().st_size
    with open(path, "rb") as handle:
        data = handle.read(MAX_READ_BYTES + 1)
    text = _decode(data[:MAX_READ_BYTES])
    if text is None:
        raise DesktopError("This file is not readable text.")
    return {"path": clean, "content": text, "size": size, "truncated": size > MAX_READ_BYTES,
            "writable": folder["access"] == "read_write" and path.suffix.lower() in WRITABLE_SUFFIXES,
            "target": f"{folder['label']}/{clean}", "summary": f"Read {folder['label']}/{clean} ({size} bytes)"}


def _save_version(connection, folder_id, clean, path, actor_type, actor_id):
    existed = path.exists()
    content = None
    if existed:
        if path.stat().st_size > MAX_VERSION_BYTES:
            raise DesktopError("This file is too large for Harvey to change safely (2 MB limit).")
        content = path.read_bytes()
    connection.execute("""INSERT INTO desktop_file_versions (folder_id, relative_path, content, existed, actor_type, actor_id)
        VALUES (?, ?, ?, ?, ?, ?)""", (folder_id, clean, content, int(existed), actor_type, actor_id))


@_audited("write")
def write_file(folder_id, relative_path, content, mode="create", *, _actor=("user", None)):
    if mode not in ("create", "overwrite", "append"):
        raise DesktopError("Mode must be create, overwrite or append.")
    if not isinstance(content, str) or len(content) > MAX_WRITE_CHARS:
        raise DesktopError("Content must be text up to 500,000 characters.")
    folder, root = _folder(folder_id, need_write=True)
    path, clean = _resolve(root, relative_path, must_exist=False)
    if not clean:
        raise DesktopError("Give a file name.")
    suffix = path.suffix.lower()
    if suffix in EXECUTABLE_SUFFIXES or suffix not in WRITABLE_SUFFIXES:
        raise DesktopError(f"Harvey can only write text documents ({', '.join(sorted(WRITABLE_SUFFIXES))}).")
    if not path.parent.is_dir():
        raise DesktopError("The parent folder does not exist. Create it first.")
    if path.exists() and not path.is_file():
        raise DesktopError("A folder with that name already exists.")
    if mode == "create" and path.exists():
        raise DesktopError("A file with that name already exists. Choose overwrite or append.")
    if mode in ("overwrite", "append") and not path.exists():
        mode = "create"
    connection = get_connection()
    try:
        with connection:
            _save_version(connection, folder["id"], clean, path, *_actor)
            if mode == "append":
                with open(path, "a", encoding="utf-8", newline="") as handle:
                    handle.write(content)
            else:
                temporary = path.with_name(f"~harvey-{os.getpid()}-{path.name}")
                temporary.write_text(content, encoding="utf-8", newline="")
                os.replace(temporary, path)
    finally:
        connection.close()
    verb = {"create": "Created", "overwrite": "Updated", "append": "Appended to"}[mode]
    return {"path": clean, "mode": mode, "target": f"{folder['label']}/{clean}",
            "summary": f"{verb} {folder['label']}/{clean} ({len(content)} characters). The previous version was saved."}


@_audited("make_folder")
def make_folder(folder_id, relative_path):
    folder, root = _folder(folder_id, need_write=True)
    path, clean = _resolve(root, relative_path, must_exist=False)
    if not clean:
        raise DesktopError("Give a folder name.")
    if path.exists():
        raise DesktopError("That already exists.")
    if not path.parent.is_dir():
        raise DesktopError("The parent folder does not exist.")
    path.mkdir()
    return {"path": clean, "target": f"{folder['label']}/{clean}", "summary": f"Created folder {folder['label']}/{clean}"}


@_audited("find")
def find_files(folder_id, pattern, relative_path=""):
    if not isinstance(pattern, str) or not pattern.strip() or len(pattern) > 100:
        raise DesktopError("Give a name or pattern to search for, e.g. invoice or *.pdf.")
    pattern = pattern.strip()
    glob = pattern if any(c in pattern for c in "*?[") else f"*{pattern}*"
    folder, root = _folder(folder_id)
    start, _ = _resolve(root, relative_path)
    matches, visited, stack = [], 0, [(start, 0)]
    while stack and len(matches) < 100 and visited < 8000:
        current, depth = stack.pop()
        try:
            with os.scandir(current) as scan:
                for item in scan:
                    visited += 1
                    if _blocked_name(item.name):
                        continue
                    candidate = Path(item.path)
                    try:
                        if _is_link_or_hidden(candidate):
                            continue
                    except OSError:
                        continue
                    if fnmatch.fnmatch(item.name.casefold(), glob.casefold()):
                        matches.append(_entry(candidate, root))
                    if item.is_dir(follow_symlinks=False) and depth < 8:
                        stack.append((candidate, depth + 1))
        except OSError:
            continue
    return {"pattern": pattern, "matches": matches, "complete": not stack,
            "target": f"{folder['label']}: {pattern}", "summary": f"Found {len(matches)} matches for '{pattern}' in {folder['label']}"}


def list_versions(folder_id, relative_path):
    connection = get_connection()
    try:
        rows = connection.execute("""SELECT id, existed, length(content) AS size, actor_type, actor_id, created_at
            FROM desktop_file_versions WHERE folder_id = ? AND relative_path = ? ORDER BY id DESC LIMIT 20""",
                                  (folder_id, relative_path.strip("/"))).fetchall()
        return [dict(r) for r in rows]
    finally:
        connection.close()


@_audited("restore")
def restore_version(version_id, *, _actor=("user", None)):
    connection = get_connection()
    try:
        row = connection.execute("SELECT * FROM desktop_file_versions WHERE id = ?", (version_id,)).fetchone()
    finally:
        connection.close()
    if not row:
        raise DesktopError("That saved version does not exist.")
    folder, root = _folder(row["folder_id"], need_write=True)
    path, clean = _resolve(root, row["relative_path"], must_exist=False)
    connection = get_connection()
    try:
        with connection:
            _save_version(connection, folder["id"], clean, path, *_actor)
            if row["existed"]:
                temporary = path.with_name(f"~harvey-{os.getpid()}-{path.name}")
                temporary.write_bytes(row["content"] or b"")
                os.replace(temporary, path)
            elif path.exists():
                # The file did not exist before Harvey created it: keep it, but empty it is not
                # what the owner wants either, so refuse and explain instead of deleting.
                raise DesktopError("Before this change the file did not exist. Harvey does not delete files; "
                                   "delete it yourself in File Explorer if you no longer want it.")
    finally:
        connection.close()
    return {"target": f"{folder['label']}/{clean}", "summary": f"Restored {folder['label']}/{clean} to the version from {row['created_at']} UTC."}


@_audited("open_file")
def open_file(folder_id, relative_path):
    folder, root = _folder(folder_id)
    path, clean = _resolve(root, relative_path)
    if path.is_dir():
        subprocess.Popen([str(Path(os.environ.get("SystemRoot", r"C:\Windows")) / "explorer.exe"), str(path)],
                         shell=False, close_fds=True)
        return {"target": f"{folder['label']}/{clean}", "summary": f"Opened {folder['label']}/{clean or ''} in File Explorer."}
    suffix = path.suffix.lower()
    if suffix in EXECUTABLE_SUFFIXES or suffix not in OPENABLE_SUFFIXES:
        raise DesktopError(f"Harvey only opens documents, images and media ({suffix or 'no extension'} is not allowed).")
    if os.name != "nt":
        raise DesktopError("Opening files is available on Windows only.")
    os.startfile(str(path))  # noqa: S606 - document types only, validated above
    return {"target": f"{folder['label']}/{clean}", "summary": f"Opened {folder['label']}/{clean} with its default app."}


# ---------------------------------------------------------------- apps

def _system_app(name):
    import ctypes
    buffer = ctypes.create_unicode_buffer(32768)
    if not ctypes.windll.kernel32.GetSystemDirectoryW(buffer, len(buffer)):
        return None
    return Path(buffer.value) / name


def ensure_builtin_apps():
    if os.name != "nt":
        return
    connection = get_connection()
    try:
        with connection:
            if connection.execute("SELECT 1 FROM desktop_apps WHERE builtin = 1").fetchone():
                return
            for label, exe in (("Notepad", "notepad.exe"), ("Calculator", "calc.exe"), ("Paint", "mspaint.exe")):
                path = _system_app(exe)
                if path and path.exists():
                    connection.execute("INSERT OR IGNORE INTO desktop_apps (label, path, builtin) VALUES (?, ?, 1)",
                                       (label, str(path)))
    finally:
        connection.close()


def list_apps():
    ensure_builtin_apps()
    connection = get_connection()
    try:
        apps = [dict(r) for r in connection.execute("SELECT * FROM desktop_apps ORDER BY label").fetchall()]
        for app in apps:
            app["enabled"] = bool(app["enabled"])
            app["available"] = Path(app["path"]).is_file()
        return apps
    finally:
        connection.close()


@_audited("app_added")
def add_app(path_text, label=""):
    if not isinstance(path_text, str) or not path_text.strip() or len(path_text) > 500:
        raise DesktopError("Enter the full path of the program (.exe).")
    candidate = PureWindowsPath(path_text.strip().strip('"'))
    if not candidate.is_absolute() or candidate.suffix.lower() != ".exe":
        raise DesktopError("Choose a program file ending in .exe, with its full path.")
    try:
        path = Path(candidate).resolve(strict=True)
    except OSError:
        raise DesktopError("That program does not exist.") from None
    if not path.is_file():
        raise DesktopError("That program does not exist.")
    blocked = {"cmd.exe", "powershell.exe", "pwsh.exe", "wscript.exe", "cscript.exe", "mshta.exe", "regedit.exe",
               "reg.exe", "rundll32.exe", "regsvr32.exe", "bash.exe", "wsl.exe", "msiexec.exe", "schtasks.exe",
               "certutil.exe", "bitsadmin.exe", "net.exe", "sc.exe", "taskkill.exe", "format.com", "diskpart.exe"}
    if path.name.casefold() in blocked:
        raise DesktopError("Shells and system administration tools cannot be added; they could run any command.")
    label = (label or "").strip()[:60] or path.stem
    connection = get_connection()
    try:
        with connection:
            if connection.execute("SELECT 1 FROM desktop_apps WHERE path = ?", (str(path),)).fetchone():
                raise DesktopError("This app is already in the list.")
            app_id = connection.execute("INSERT INTO desktop_apps (label, path) VALUES (?, ?)", (label, str(path))).lastrowid
    finally:
        connection.close()
    return {"id": app_id, "label": label, "target": str(path), "summary": f"Added {label} to Harvey's apps."}


@_audited("app_changed")
def update_app(app_id, enabled):
    connection = get_connection()
    try:
        with connection:
            row = connection.execute("SELECT * FROM desktop_apps WHERE id = ?", (app_id,)).fetchone()
            if not row:
                raise DesktopError("That app is not in Harvey's list.")
            connection.execute("UPDATE desktop_apps SET enabled = ? WHERE id = ?", (int(bool(enabled)), app_id))
    finally:
        connection.close()
    return {"target": row["label"], "summary": f"{'Enabled' if enabled else 'Disabled'} {row['label']}."}


@_audited("app_removed")
def remove_app(app_id):
    connection = get_connection()
    try:
        with connection:
            row = connection.execute("SELECT * FROM desktop_apps WHERE id = ?", (app_id,)).fetchone()
            if not row:
                raise DesktopError("That app is not in Harvey's list.")
            connection.execute("DELETE FROM desktop_apps WHERE id = ?", (app_id,))
    finally:
        connection.close()
    return {"target": row["label"], "summary": f"Removed {row['label']} from Harvey's apps."}


def _find_app(app_ref):
    connection = get_connection()
    try:
        if isinstance(app_ref, int) or str(app_ref).isdigit():
            row = connection.execute("SELECT * FROM desktop_apps WHERE id = ?", (int(app_ref),)).fetchone()
        else:
            row = connection.execute("SELECT * FROM desktop_apps WHERE lower(label) = lower(?)",
                                     (str(app_ref).strip(),)).fetchone()
        return row
    finally:
        connection.close()


@_audited("launch_app")
def launch_app(app_ref):
    row = _find_app(app_ref)
    if not row:
        raise DesktopError("That app is not in Harvey's list. Add it on the Computer page.")
    if not row["enabled"]:
        raise DesktopError(f"{row['label']} is disabled on the Computer page.")
    path = Path(row["path"])
    if not path.is_file():
        raise DesktopError(f"{row['label']} is not installed at the saved location.")
    if os.name != "nt":
        raise DesktopError("Launching apps is available on Windows only.")
    subprocess.Popen([str(path)], shell=False, close_fds=True, cwd=str(path.parent))
    return {"target": row["label"], "summary": f"Launched {row['label']}. Harvey did not inspect its window."}


@_audited("open_website")
def open_website(url):
    try:
        clean = _validated_url(url)
    except OSActionError as error:
        raise DesktopError(str(error)) from None
    if not webbrowser.open(clean, new=2):
        raise DesktopError("The default browser could not be opened.")
    return {"target": clean, "summary": f"Opened {clean} in your default browser. Page loading was not verified."}


def computer_overview():
    return {"folders": list_folders(), "apps": list_apps(), "actions": list_desktop_actions(60),
            "limits": {"read_kb": MAX_READ_BYTES // 1024, "writable": sorted(WRITABLE_SUFFIXES),
                       "openable": sorted(OPENABLE_SUFFIXES)}}
