"""Low-level control of this Windows PC for the Operator.

Screen capture (mss + Pillow), mouse and keyboard (Win32 SendInput), files
(anywhere the Windows account can reach; deletes go to the Recycle Bin),
apps and PowerShell commands. Nothing here decides whether an action is
allowed: operator_risk.py classifies actions and the agent asks the owner.
"""

import ctypes
import fnmatch
import io
import os
import shutil
import subprocess
import time
from ctypes import wintypes
from pathlib import Path

MAX_SCREEN_WIDTH = 1280
MAX_READ_CHARS = 20000
MAX_OUTPUT_CHARS = 8000


class PCError(ValueError):
    """Shown to the owner and the model as is."""


def _windows():
    if os.name != "nt":
        raise PCError("Computer control is available on Windows only.")
    return ctypes.windll.user32


# ---------------------------------------------------------------- screen

def screenshot(max_width=MAX_SCREEN_WIDTH, quality=70):
    """Capture the primary screen. Returns (jpeg bytes, scale from image to screen pixels, size)."""
    _windows()
    import mss
    from PIL import Image

    with mss.mss() as grabber:
        monitor = grabber.monitors[1]
        shot = grabber.grab(monitor)
        image = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
    scale = 1.0
    if image.width > max_width:
        scale = image.width / max_width
        image = image.resize((max_width, round(image.height / scale)), Image.LANCZOS)
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=quality, optimize=True)
    return buffer.getvalue(), scale, (monitor["left"], monitor["top"], image.width, image.height)


def thumbnail(jpeg_bytes, width=420):
    from PIL import Image
    image = Image.open(io.BytesIO(jpeg_bytes))
    if image.width > width:
        image = image.resize((width, round(image.height * width / image.width)), Image.LANCZOS)
    buffer = io.BytesIO()
    image.convert("RGB").save(buffer, "JPEG", quality=60, optimize=True)
    return buffer.getvalue()


# ---------------------------------------------------------------- mouse and keyboard

INPUT_MOUSE, INPUT_KEYBOARD = 0, 1
KEYEVENTF_KEYUP, KEYEVENTF_UNICODE = 0x0002, 0x0004
MOUSE = {"left": (0x0002, 0x0004), "right": (0x0008, 0x0010), "middle": (0x0020, 0x0040)}
MOUSEEVENTF_WHEEL = 0x0800


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT), ("hi", _HARDWAREINPUT)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("union", _INPUTUNION)]


def _send(*inputs):
    array = (_INPUT * len(inputs))(*inputs)
    if _windows().SendInput(len(inputs), array, ctypes.sizeof(_INPUT)) != len(inputs):
        raise PCError("Windows blocked the input (an admin window may be in front).")


def _mouse(flags, data=0):
    return _INPUT(INPUT_MOUSE, _INPUTUNION(mi=_MOUSEINPUT(0, 0, data, flags, 0, 0)))


def _key(vk=0, scan=0, flags=0):
    return _INPUT(INPUT_KEYBOARD, _INPUTUNION(ki=_KEYBDINPUT(vk, scan, flags, 0, 0)))


def _point(x, y, scale, origin=(0, 0)):
    try:
        x, y = float(x), float(y)
    except (TypeError, ValueError):
        raise PCError("x and y must be numbers from the screenshot.") from None
    return round(origin[0] + x * scale), round(origin[1] + y * scale)


def move(x, y, scale=1.0, origin=(0, 0)):
    px, py = _point(x, y, scale, origin)
    if not _windows().SetCursorPos(px, py):
        raise PCError("The mouse could not be moved there.")
    return px, py


def click(x, y, button="left", double=False, scale=1.0, origin=(0, 0)):
    if button not in MOUSE:
        raise PCError("button must be left, right or middle.")
    move(x, y, scale, origin)
    down, up = MOUSE[button]
    for _ in range(2 if double else 1):
        _send(_mouse(down), _mouse(up))
        time.sleep(0.06)
    return f"{'Double-clicked' if double else 'Clicked'} {button} at ({x}, {y})."


def drag(x1, y1, x2, y2, scale=1.0, origin=(0, 0)):
    move(x1, y1, scale, origin)
    _send(_mouse(MOUSE["left"][0]))
    for step in range(1, 11):
        move(x1 + (float(x2) - float(x1)) * step / 10, y1 + (float(y2) - float(y1)) * step / 10, scale, origin)
        time.sleep(0.02)
    _send(_mouse(MOUSE["left"][1]))
    return f"Dragged from ({x1}, {y1}) to ({x2}, {y2})."


def scroll(x, y, amount, scale=1.0, origin=(0, 0)):
    move(x, y, scale, origin)
    clicks = max(-30, min(30, int(amount)))
    _send(_mouse(MOUSEEVENTF_WHEEL, ctypes.c_uint32(-120 * clicks).value))
    return f"Scrolled {'down' if clicks > 0 else 'up'} {abs(clicks)} at ({x}, {y})."


def type_text(text):
    if not isinstance(text, str) or not text:
        raise PCError("Give the text to type.")
    if len(text) > 5000:
        raise PCError("Type at most 5,000 characters at a time.")
    for char in text:
        if char == "\n":
            press("enter")
            continue
        code = ord(char)
        units = [code] if code < 0x10000 else [0xD800 + ((code - 0x10000) >> 10), 0xDC00 + ((code - 0x10000) & 0x3FF)]
        for unit in units:
            _send(_key(scan=unit, flags=KEYEVENTF_UNICODE), _key(scan=unit, flags=KEYEVENTF_UNICODE | KEYEVENTF_KEYUP))
        time.sleep(0.004)
    return f"Typed {len(text)} characters."


VK = {"ctrl": 0x11, "control": 0x11, "shift": 0x10, "alt": 0x12, "win": 0x5B, "windows": 0x5B, "enter": 0x0D,
      "return": 0x0D, "tab": 0x09, "esc": 0x1B, "escape": 0x1B, "backspace": 0x08, "delete": 0x2E, "del": 0x2E,
      "space": 0x20, "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27, "home": 0x24, "end": 0x23,
      "pageup": 0x21, "pagedown": 0x22, "insert": 0x2D, "capslock": 0x14, "printscreen": 0x2C,
      **{f"f{i}": 0x6F + i for i in range(1, 13)}}


def press(keys):
    """Press a key or combination such as 'enter', 'ctrl+s' or 'alt+tab'."""
    if not isinstance(keys, str) or not keys.strip():
        raise PCError("Give a key such as enter or ctrl+s.")
    codes = []
    for name in keys.lower().replace(" ", "").split("+"):
        if name in VK:
            codes.append(VK[name])
        elif len(name) == 1 and name.isalnum():
            codes.append(ord(name.upper()))
        else:
            raise PCError(f"Unknown key '{name}'.")
    _send(*[_key(vk=c) for c in codes], *[_key(vk=c, flags=KEYEVENTF_KEYUP) for c in reversed(codes)])
    return f"Pressed {keys}."


def active_window():
    user32 = _windows()
    handle = user32.GetForegroundWindow()
    length = user32.GetWindowTextLengthW(handle)
    buffer = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(handle, buffer, length + 1)
    return buffer.value


# ---------------------------------------------------------------- files

def _path(text, must_exist=True):
    if not isinstance(text, str) or not text.strip() or "\x00" in text or len(text) > 1000:
        raise PCError("Give a full path such as C:\\Users\\you\\Documents\\notes.txt.")
    path = Path(os.path.expandvars(os.path.expanduser(text.strip().strip('"'))))
    if not path.is_absolute():
        path = Path.home() / path
    if must_exist and not path.exists():
        raise PCError(f"{path} does not exist.")
    return path


def list_dir(path):
    folder = _path(path)
    if not folder.is_dir():
        raise PCError(f"{folder} is not a folder.")
    entries = []
    with os.scandir(folder) as scan:
        for item in scan:
            try:
                info = item.stat(follow_symlinks=False)
                entries.append(f"{'[dir] ' if item.is_dir(follow_symlinks=False) else ''}{item.name}"
                               f"{'' if item.is_dir(follow_symlinks=False) else f'  ({info.st_size} bytes)'}")
            except OSError:
                continue
            if len(entries) >= 300:
                entries.append("... (more not shown)")
                break
    return f"{folder}:\n" + "\n".join(sorted(entries, key=str.casefold))


def read_file(path):
    file = _path(path)
    if not file.is_file():
        raise PCError(f"{file} is not a file.")
    data = file.read_bytes()[: MAX_READ_CHARS * 4]
    for encoding in ("utf-8-sig", "utf-16", "cp1252"):
        try:
            text = data.decode(encoding)
            if "\x00" not in text:
                break
        except UnicodeDecodeError:
            continue
    else:
        raise PCError(f"{file.name} is not a text file. Open it with its app instead.")
    return text[:MAX_READ_CHARS] + ("\n... (truncated)" if len(text) > MAX_READ_CHARS else "")


def write_file(path, content, mode="create"):
    file = _path(path, must_exist=False)
    if mode not in ("create", "overwrite", "append"):
        raise PCError("mode must be create, overwrite or append.")
    if not isinstance(content, str):
        raise PCError("content must be text.")
    if mode == "create" and file.exists():
        raise PCError(f"{file} already exists. Use overwrite or append.")
    file.parent.mkdir(parents=True, exist_ok=True)
    backup = None
    if file.exists() and mode == "overwrite":
        backup = _backup(file)
    with open(file, "a" if mode == "append" else "w", encoding="utf-8", newline="") as handle:
        handle.write(content)
    return f"{'Appended to' if mode == 'append' else 'Wrote'} {file}" + (f" (previous copy saved as {backup})" if backup else "")


def _backup(file):
    folder = Path(__file__).resolve().parents[3] / "data" / "operator-backups"
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{time.strftime('%Y%m%d-%H%M%S')}-{file.name}"
    shutil.copy2(file, target)
    return target


def make_dir(path):
    folder = _path(path, must_exist=False)
    folder.mkdir(parents=True, exist_ok=True)
    return f"Folder ready: {folder}"


def copy(source, destination):
    src, dst = _path(source), _path(destination, must_exist=False)
    if dst.exists() and dst.is_dir():
        dst = dst / src.name
    if dst.exists():
        raise PCError(f"{dst} already exists.")
    (shutil.copytree if src.is_dir() else shutil.copy2)(src, dst)
    return f"Copied {src} to {dst}"


def move_path(source, destination):
    src, dst = _path(source), _path(destination, must_exist=False)
    if dst.exists() and dst.is_dir():
        dst = dst / src.name
    if dst.exists():
        raise PCError(f"{dst} already exists.")
    shutil.move(str(src), str(dst))
    return f"Moved {src} to {dst}"


class _SHFILEOPSTRUCTW(ctypes.Structure):
    _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", wintypes.LPCWSTR),
                ("pTo", wintypes.LPCWSTR), ("fFlags", ctypes.c_uint16), ("fAnyOperationsAborted", wintypes.BOOL),
                ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", wintypes.LPCWSTR)]


def recycle(path):
    """Send a file or folder to the Recycle Bin (restorable), never a permanent delete."""
    target = _path(path)
    if target == Path(target.anchor) or target == Path.home():
        raise PCError("Harvey will not delete a whole drive or your user folder.")
    operation = _SHFILEOPSTRUCTW(None, 3, str(target) + "\0", None, 0x0040 | 0x0010 | 0x0004 | 0x0400, False, None, None)
    if ctypes.windll.shell32.SHFileOperationW(ctypes.byref(operation)) or operation.fAnyOperationsAborted:
        raise PCError(f"Windows could not move {target} to the Recycle Bin.")
    return f"Moved {target} to the Recycle Bin (restore it from there if needed)."


def find(root, pattern):
    folder = _path(root)
    pattern = pattern if any(c in pattern for c in "*?[") else f"*{pattern}*"
    found, visited = [], 0
    for current, dirs, files in os.walk(folder):
        dirs[:] = [d for d in dirs if not d.startswith(".") and d.lower() not in ("node_modules", "$recycle.bin", "appdata")]
        for name in dirs + files:
            visited += 1
            if fnmatch.fnmatch(name.lower(), pattern.lower()):
                found.append(str(Path(current) / name))
        if len(found) >= 100 or visited > 60000:
            break
    return "\n".join(found[:100]) or "No matches."


def open_path(path):
    target = _path(path)
    os.startfile(str(target))  # noqa: S606 - risk is classified and approved before this runs
    return f"Opened {target}."


def open_app(name):
    if not isinstance(name, str) or not name.strip() or len(name) > 200:
        raise PCError("Give the app name, e.g. notepad, excel, chrome or calc.")
    try:
        os.startfile(name.strip())  # noqa: S606 - App Paths lookup, same as the Run dialog
    except OSError:
        raise PCError(f"Windows could not find an app called '{name}'. Try the Start menu: press win, type the name, press enter.") from None
    return f"Started {name}."


def run_command(command, timeout=90):
    if not isinstance(command, str) or not command.strip() or len(command) > 4000:
        raise PCError("Give a PowerShell command.")
    try:
        completed = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
            capture_output=True, text=True, timeout=timeout, cwd=str(Path.home()),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        raise PCError(f"The command was still running after {timeout} seconds and was stopped.") from None
    output = (completed.stdout or "") + (("\n[errors]\n" + completed.stderr) if completed.stderr.strip() else "")
    output = output.strip()[:MAX_OUTPUT_CHARS] or "(no output)"
    return f"Exit code {completed.returncode}\n{output}"
