"""Run the local Harvey server and open its dashboard once it is ready."""

from pathlib import Path
import sys
from threading import Thread
import time
from urllib.error import URLError
from urllib.request import urlopen
import webbrowser


BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

import uvicorn

from app.main import app


HOST = "127.0.0.1"
PORT = 8000
DASHBOARD_URL = f"http://{HOST}:{PORT}/dashboard/"


def open_dashboard_when_ready() -> None:
    """Wait for the API before opening the browser; do not guess a delay."""

    health_url = f"http://{HOST}:{PORT}/health"

    for _ in range(100):
        try:
            with urlopen(health_url, timeout=0.5) as response:
                if response.status == 200:
                    webbrowser.open(DASHBOARD_URL)
                    return
        except URLError:
            time.sleep(0.1)

    print(
        "Harvey did not become ready automatically. "
        f"After resolving the server message above, open {DASHBOARD_URL}"
    )


def main() -> None:
    """Start the local API in the visible launcher window."""

    print(f"Starting Harvey at {DASHBOARD_URL}")
    print("Keep this window open while you use the dashboard.")
    Thread(target=open_dashboard_when_ready, daemon=True).start()
    uvicorn.run(app, host=HOST, port=PORT)


if __name__ == "__main__":
    main()
