"""Remote access through a Cloudflare Tunnel, managed from the dashboard.

Harvey itself listens only on 127.0.0.1; cloudflared makes an outbound
connection to Cloudflare, so no port is opened on the router or firewall.
- quick: a temporary https://*.trycloudflare.com address, no account needed.
- named: the owner's own hostname, using a tunnel token from the Cloudflare
  dashboard. The token is kept in Windows Credential Manager, never in the
  database, logs or the page.
"""

import os
import re
import shutil
import subprocess
import threading
from pathlib import Path

import keyring

from app.db.database import get_connection

SERVICE, ACCOUNT = "Harvey Cloudflare Tunnel", "tunnel-token"
QUICK_URL = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")


class TunnelError(ValueError):
    pass


class _State:
    process = None
    mode = None
    url = None
    port = None
    log = []
    installing = False
    install_message = ""


STATE = _State()
LOCK = threading.Lock()


def find_cloudflared():
    candidates = [shutil.which("cloudflared"),
                  os.path.expandvars(r"%ProgramFiles(x86)%\cloudflared\cloudflared.exe"),
                  os.path.expandvars(r"%ProgramFiles%\cloudflared\cloudflared.exe"),
                  os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\WinGet\Links\cloudflared.exe")]
    links = Path(os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\WinGet\Packages"))
    if links.is_dir():
        candidates += [str(p) for p in links.glob("Cloudflare.cloudflared*/cloudflared.exe")]
    return next((c for c in candidates if c and Path(c).is_file()), None)


def _settings():
    connection = get_connection()
    try:
        return dict(connection.execute("SELECT remote_mode, remote_hostname FROM operator_settings WHERE id = 1").fetchone())
    finally:
        connection.close()


def _save(mode=None, hostname=None):
    connection = get_connection()
    try:
        with connection:
            connection.execute("""UPDATE operator_settings SET remote_mode = COALESCE(?, remote_mode),
                remote_hostname = COALESCE(?, remote_hostname), updated_at = CURRENT_TIMESTAMP WHERE id = 1""",
                               (mode, hostname))
    finally:
        connection.close()


def has_token():
    try:
        return bool(keyring.get_password(SERVICE, ACCOUNT))
    except Exception:
        return False


def save_named(token, hostname):
    token = (token or "").strip()
    hostname = (hostname or "").strip().lower().removeprefix("https://").strip("/")
    if token and (len(token) < 80 or len(token) > 4000 or not re.fullmatch(r"[A-Za-z0-9_\-=.]+", token)):
        raise TunnelError("That does not look like a Cloudflare tunnel token. Copy it from Zero Trust > Networks > Tunnels.")
    if hostname and not re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,}", hostname):
        raise TunnelError("Enter the public hostname, e.g. harvey.yourdomain.com.")
    if token:
        keyring.set_password(SERVICE, ACCOUNT, token)
    _save(hostname=hostname or None)
    return status()


def forget_named():
    stop()
    try:
        keyring.delete_password(SERVICE, ACCOUNT)
    except Exception:
        pass
    _save(mode="off")
    return status()


def install():
    """Install cloudflared with winget in the background (the owner pressed Install)."""
    if find_cloudflared():
        return status()
    winget = shutil.which("winget")
    if not winget:
        raise TunnelError("winget is not available. Install cloudflared from Cloudflare's website, then refresh.")
    if STATE.installing:
        return status()
    STATE.installing, STATE.install_message = True, "Installing cloudflared..."

    def work():
        try:
            completed = subprocess.run(
                [winget, "install", "--id", "Cloudflare.cloudflared", "-e", "--silent",
                 "--accept-source-agreements", "--accept-package-agreements"],
                capture_output=True, text=True, timeout=600, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            STATE.install_message = ("cloudflared installed." if find_cloudflared()
                                     else f"winget finished (code {completed.returncode}) but cloudflared was not found.")
        except Exception as error:
            STATE.install_message = f"Install failed: {type(error).__name__}"
        finally:
            STATE.installing = False
    threading.Thread(target=work, daemon=True).start()
    return status()


def _reader(process):
    for raw in iter(process.stderr.readline, ""):
        line = raw.strip()
        if not line:
            continue
        found = QUICK_URL.search(line)
        if found and STATE.mode == "quick":
            STATE.url = found.group(0)
        STATE.log = (STATE.log + [re.sub(r"[A-Za-z0-9_\-]{60,}", "[hidden]", line)[:300]])[-12:]
    process.stderr.close()


def start(mode, port):
    exe = find_cloudflared()
    if not exe:
        raise TunnelError("cloudflared is not installed yet. Press Install first.")
    if mode not in ("quick", "named"):
        raise TunnelError("Choose quick or named.")
    with LOCK:
        stop()
        env = dict(os.environ)
        if mode == "quick":
            args = [exe, "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{int(port)}"]
        else:
            token = keyring.get_password(SERVICE, ACCOUNT) if has_token() else None
            if not token:
                raise TunnelError("Save your Cloudflare tunnel token first.")
            env["TUNNEL_TOKEN"] = token
            args = [exe, "tunnel", "--no-autoupdate", "run"]
        STATE.process = subprocess.Popen(args, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                         stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace",
                                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        STATE.mode, STATE.port, STATE.log = mode, int(port), []
        STATE.url = f"https://{_settings()['remote_hostname']}" if mode == "named" and _settings()["remote_hostname"] else None
        threading.Thread(target=_reader, args=(STATE.process,), daemon=True).start()
    _save(mode=mode)
    return status()


def stop(remember=False):
    process = STATE.process
    if process and process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
    STATE.process, STATE.url, STATE.mode = None, None, None
    if remember:
        _save(mode="off")
    return status()


def status():
    running = bool(STATE.process and STATE.process.poll() is None)
    settings = _settings()
    return {
        "installed": bool(find_cloudflared()), "installing": STATE.installing, "install_message": STATE.install_message,
        "running": running, "mode": STATE.mode if running else None, "url": STATE.url if running else None,
        "port": STATE.port, "saved_mode": settings["remote_mode"], "hostname": settings["remote_hostname"],
        "has_token": has_token(), "log": STATE.log if running or STATE.log else [],
        "exit_code": None if running or not STATE.process else STATE.process.poll(),
    }


def autostart(port):
    """Bring remote access back after Harvey restarts, if the owner left it on."""
    try:
        mode = _settings()["remote_mode"]
        if mode in ("quick", "named") and find_cloudflared():
            start(mode, port)
    except Exception:
        pass  # remote access is optional; the local dashboard must still open
