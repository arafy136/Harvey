"""Register Harvey's user-scoped Chrome native host on Windows."""
import json
import os
from pathlib import Path
import sys

HOST_NAME = "com.thenovatek.harvey"
EXTENSION_ID = "ffnclgibkfidnmljhkdddicgkmlgdoml"


def main():
    if sys.platform != "win32":
        raise RuntimeError("Chrome host registration currently supports Windows only.")
    import winreg

    project = Path(__file__).resolve().parents[2]
    host = project / "browser_extension" / "native_host.cmd"
    if not host.is_file():
        raise RuntimeError("Harvey browser helper is missing.")
    folder = Path(os.environ["LOCALAPPDATA"]) / "Harvey" / "browser_bridge"
    manifest = folder / "native_host.json"
    registry_path = r"Software\Google\Chrome\NativeMessagingHosts" + "\\" + HOST_NAME
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, registry_path) as key:
            existing, _ = winreg.QueryValueEx(key, None)
        if Path(existing).resolve() != manifest.resolve():
            raise RuntimeError("A different Harvey browser host is already registered; it was not replaced.")
    except FileNotFoundError:
        pass
    folder.mkdir(parents=True, exist_ok=True)
    manifest.write_text(json.dumps({
        "name": HOST_NAME, "description": "Harvey selected public page capture",
        "path": str(host), "type": "stdio",
        "allowed_origins": [f"chrome-extension://{EXTENSION_ID}/"],
    }, indent=2), encoding="utf-8")
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, registry_path) as key:
        winreg.SetValueEx(key, None, 0, winreg.REG_SZ, str(manifest))
    print("Harvey Chrome host registered for the current Windows user.")


if __name__ == "__main__":
    main()
