"""Permissioned local system actions. The model never chooses executable code."""

import json
import os
import ipaddress
from pathlib import Path, PureWindowsPath
import stat
import subprocess
from urllib.parse import urlsplit, urlunsplit
import webbrowser

from app.db.database import get_connection

DOCUMENTS_ROOT = Path(__file__).resolve().parents[4]
_BLOCKED_PARTS = {".git", ".ssh", ".aws", ".codex", ".venv", "appdata", "backups"}
_BLOCKED_SUFFIXES = {".db", ".sqlite", ".sqlite3", ".pem", ".key", ".pfx", ".p12", ".kdbx"}
_BLOCKED_NAMES = {"credentials", "credentials.json", "passwords", "passwords.txt", "secrets", "secrets.json"}


class OSActionError(ValueError):
    pass


def _validated_folder(value):
    if not isinstance(value, str) or len(value) > 500 or "\x00" in value:
        raise OSActionError("Folder must be a short path within Documents.")
    value = value.strip().replace("\\", "/")
    candidate = PureWindowsPath(value)
    if candidate.is_absolute() or candidate.drive or any(part == ".." for part in candidate.parts):
        raise OSActionError("Choose a folder within Documents.")
    parts = [part for part in candidate.parts if part not in ("", ".")]
    if any(part.startswith(".") or part.casefold() in _BLOCKED_PARTS or
           part.casefold() in _BLOCKED_NAMES for part in parts):
        raise OSActionError("This folder is excluded from system actions.")
    root = DOCUMENTS_ROOT.resolve(strict=True)
    try:
        current = root
        for part in parts:
            current = current / part
            info = current.stat(follow_symlinks=False)
            if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
                raise ValueError
        folder = (root / Path(*parts)).resolve(strict=True)
        folder.relative_to(root)
    except (OSError, ValueError):
        raise OSActionError("Folder is unavailable or outside Documents.") from None
    if not folder.is_dir():
        raise OSActionError("Choose a folder within Documents.")
    return folder, "/".join(parts)


def _event(connection, action_id, actor, kind):
    connection.execute("INSERT INTO os_action_events (action_id, actor_id, event_type) VALUES (?, ?, ?)",
                       (action_id, actor, kind))


def _action(row):
    result = dict(row)
    result["arguments"] = json.loads(result.pop("arguments_json"))
    result["result"] = json.loads(result.pop("result_json") or "null")
    return result


def list_actions(limit=30):
    connection = get_connection()
    try:
        rows = connection.execute("SELECT * FROM os_actions ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [_action(row) for row in rows]
    finally:
        connection.close()


def request_folder_listing(relative_path, actor):
    _, clean_path = _validated_folder(relative_path)
    return _request_action("list_folder", {"relative_path": clean_path}, actor)


def _validated_url(value):
    if not isinstance(value, str) or len(value) > 2048:
        raise OSActionError("Enter a valid public website address.")
    try:
        parsed = urlsplit(value.strip())
        host = (parsed.hostname or "").lower()
        if (parsed.scheme not in {"http", "https"} or not host or parsed.username or parsed.password
                or parsed.query or parsed.fragment or "." not in host or host.replace(".", "").isdigit()
                or host.endswith((".local", ".localhost", ".internal"))):
            raise ValueError
        port = parsed.port
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            address = None
        if address is not None and not address.is_global:
            raise ValueError
        host_port = f"[{host}]" if ":" in host else host
        if port is not None:
            host_port += f":{port}"
        return urlunsplit((parsed.scheme, host_port, parsed.path, "", ""))
    except ValueError:
        raise OSActionError("Enter a public HTTP or HTTPS address without login details, query or fragment.") from None


def request_open_website(url, actor):
    return _request_action("open_website", {"url": _validated_url(url)}, actor)

def request_open_app(app_name, actor):
    if app_name not in {"notepad", "calculator"}:
        raise OSActionError("This app is not available for system actions.")
    return _request_action("open_app", {"app_name": app_name}, actor)


def _launch_app(app_name):
    if os.name != "nt" or app_name not in {"notepad", "calculator"}:
        raise OSActionError("This app is unavailable.")
    import ctypes
    system_directory = ctypes.create_unicode_buffer(32768)
    if not ctypes.windll.kernel32.GetSystemDirectoryW(system_directory, len(system_directory)):
        raise OSActionError("The Windows system folder could not be found.")
    executable = Path(system_directory.value) / {"notepad": "notepad.exe", "calculator": "calc.exe"}[app_name]
    subprocess.Popen([str(executable)], shell=False, close_fds=True)


def _request_action(kind, arguments, actor):
    connection = get_connection()
    try:
        with connection:
            cursor = connection.execute(
                "INSERT INTO os_actions (kind, arguments_json, requested_by) VALUES (?, ?, ?)",
                (kind, json.dumps(arguments), actor))
            _event(connection, cursor.lastrowid, actor, "requested")
            row = connection.execute("SELECT * FROM os_actions WHERE id = ?", (cursor.lastrowid,)).fetchone()
        return _action(row)
    finally:
        connection.close()


def _list_folder(relative_path):
    folder, _ = _validated_folder(relative_path)
    entries = []
    with os.scandir(folder) as scan:
        for entry in scan:
            name = entry.name
            low = name.casefold()
            if name.startswith(".") or low in _BLOCKED_NAMES or low in _BLOCKED_PARTS or Path(low).suffix in _BLOCKED_SUFFIXES:
                continue
            try:
                info = entry.stat(follow_symlinks=False)
                if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x406:
                    continue
                if not (stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode)):
                    continue
            except OSError:
                continue
            entries.append({"name": name, "type": "folder" if stat.S_ISDIR(info.st_mode) else "file"})
            if len(entries) >= 101:
                break
    truncated = len(entries) > 100
    return {"entries": entries[:100], "truncated": truncated}


_GRANT_KINDS = frozenset({"list_folder", "open_website", "open_app"})


def get_grants(actor):
    connection = get_connection()
    try:
        rows = connection.execute("SELECT kind, enabled FROM os_action_grants WHERE user_id=?", (actor,)).fetchall()
        saved = {row["kind"]: bool(row["enabled"]) for row in rows}
        return {kind: saved.get(kind, False) for kind in sorted(_GRANT_KINDS)}
    finally:
        connection.close()


def set_grant(actor, kind, enabled):
    if kind not in _GRANT_KINDS or not isinstance(enabled, bool):
        raise OSActionError("This permission is not available.")
    connection = get_connection()
    try:
        with connection:
            # Authorization is checked at the route and rechecked here before persistence.
            user = connection.execute("SELECT role, account_status FROM users WHERE id=?", (actor,)).fetchone()
            if not user or user["role"] != "admin" or user["account_status"] != "active":
                raise OSActionError("Only an active administrator can change system permissions.")
            connection.execute("""INSERT INTO os_action_grants(user_id,kind,enabled) VALUES (?,?,?)
                ON CONFLICT(user_id,kind) DO UPDATE SET enabled=excluded.enabled,updated_at=CURRENT_TIMESTAMP""", (actor,kind,int(enabled)))
            connection.execute("INSERT INTO os_action_grant_events(user_id,kind,event_type) VALUES (?,?,?)", (actor,kind,"granted" if enabled else "revoked"))
        return get_grants(actor)
    finally:
        connection.close()


def resolve_action(action_id, actor, approve, *, require_grant=False):
    connection = get_connection()
    try:
        connection.execute("BEGIN IMMEDIATE")
        with connection:
            now = connection.execute("SELECT datetime('now')").fetchone()[0]
            row = connection.execute("SELECT * FROM os_actions WHERE id = ?", (action_id,)).fetchone()
            if not row or row["status"] != "pending":
                raise OSActionError("This action is no longer awaiting approval.")
            if row["expires_at"] < now:
                raise OSActionError("This request expired. Create a new request.")
            if require_grant:
                # The grant belongs to this active administrator and never applies to another user.
                grant = connection.execute("""SELECT 1 FROM os_action_grants g JOIN users u ON u.id=g.user_id
                    WHERE g.user_id=? AND g.kind=? AND g.enabled=1 AND u.role='admin' AND u.account_status='active'""", (actor, row["kind"])).fetchone()
                if not grant or row["requested_by"] != actor:
                    return _action(row)
            status = "running" if approve else "denied"
            updated = connection.execute(
                "UPDATE os_actions SET status = ?, approved_by = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ? AND status = 'pending'",
                (status, actor, action_id))
            if updated.rowcount != 1:
                raise OSActionError("This action is no longer awaiting approval.")
            _event(connection, action_id, actor, "auto_approved" if require_grant else ("approved" if approve else "denied"))
        if approve:
            try:
                arguments = json.loads(row["arguments_json"])
                if row["kind"] == "list_folder":
                    result = _list_folder(arguments["relative_path"])
                elif row["kind"] == "open_website":
                    url = _validated_url(arguments["url"])
                    if not webbrowser.open(url, new=2):
                        raise OSActionError("The default browser could not be opened.")
                    result = {"message": "The website was sent to your default browser. Page loading was not verified."}
                elif row["kind"] == "open_app":
                    _launch_app(arguments["app_name"])
                    result = {"message": "The app launch was requested. The window was not inspected."}
                else:
                    raise OSActionError("This action is not available.")
                final_status = "completed"
            except (OSActionError, OSError, KeyError, ValueError):
                result = {"error": "The requested action could not be completed."}
                final_status = "failed"
            with connection:
                connection.execute(
                    "UPDATE os_actions SET status = ?, result_json = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ? AND status = 'running'",
                    (final_status, json.dumps(result, ensure_ascii=False), action_id))
                _event(connection, action_id, actor, final_status)
        return _action(connection.execute("SELECT * FROM os_actions WHERE id = ?", (action_id,)).fetchone())
    finally:
        connection.close()
