"""Start Harvey in a dedicated Windows window with its own local backend."""

from pathlib import Path
import socket
import sys
import threading
import time

BACKEND_DIR = Path(__file__).resolve().parents[1]
PREFERRED_PORT = 8770
sys.path.insert(0, str(BACKEND_DIR))


def start_backend(timeout=20):
    """Bind a private loopback port before starting the server, avoiding port races."""
    import uvicorn
    from app.main import app

    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        # A fixed port lets a named Cloudflare tunnel point at http://localhost:8770.
        listener.bind(("127.0.0.1", PREFERRED_PORT))
    except OSError:
        listener.close()
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.bind(("127.0.0.1", 0))
    listener.listen(128)
    port = listener.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(
        app, host="127.0.0.1", port=port, log_config=None, access_log=False,
    ))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
    thread.start()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if server.started:
            return server, thread, listener, port
        if not thread.is_alive():
            break
        time.sleep(0.05)
    server.should_exit = True
    thread.join(timeout=5)
    listener.close()
    raise RuntimeError("Harvey's local backend could not start. Please check the project setup.")


def main():
    import webview
    from app.services.desktop_session import DesktopSession

    server, thread, listener, port = start_backend()
    from app.services.tunnel_service import autostart
    threading.Thread(target=autostart, args=(port,), daemon=True).start()
    try:
        bridge = DesktopSession(port)
        window = webview.create_window(
            "Harvey | The Nova Tek", f"http://127.0.0.1:{port}/dashboard/",
            width=1440, height=900, min_size=(960, 650), background_color="#f2f8fc",
            js_api=bridge,
        )
        bridge._attach_window(window)
        icon = BACKEND_DIR.parent / "frontend" / "harvey.ico"
        webview.start(gui="edgechromium", debug=False, icon=str(icon))
    finally:
        server.should_exit = True
        thread.join(timeout=5)
        listener.close()


def show_error(message):
    """A windowed launcher has no console, so make startup failures visible."""
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.user32.MessageBoxW(0, message, "Harvey could not start", 0x10)
    else:
        print(message, file=sys.stderr)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        show_error("Harvey could not start. Check that the desktop components and Microsoft WebView2 are installed, then try again.")
        raise
