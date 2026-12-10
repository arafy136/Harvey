"""Verify desktop-owned backend lifecycle using an isolated database."""

import tempfile
import unittest
import json
import os
from unittest.mock import patch
from pathlib import Path
from urllib.request import urlopen
from urllib.request import Request
from urllib.error import HTTPError

from app.db import database
from app.services.auth_service import create_initial_admin
from app.services.browser_capture import save_capture
from scripts.harvey_desktop import start_backend


class DesktopBackendTests(unittest.TestCase):
    def test_starts_local_dashboard_and_shuts_down(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1]) as directory:
            original = database.DATABASE_PATH
            database.DATABASE_PATH = Path(directory) / "desktop_test.db"
            try:
                server, thread, listener, port = start_backend()
                try:
                    with urlopen(f"http://127.0.0.1:{port}/health", timeout=3) as response:
                        self.assertEqual(response.status, 200)
                    with urlopen(f"http://127.0.0.1:{port}/dashboard/", timeout=3) as response:
                        self.assertIn(b"Harvey", response.read())
                    with self.assertRaises(HTTPError) as denied:
                        urlopen(f"http://127.0.0.1:{port}/api/browser-capture", timeout=3)
                    self.assertEqual(denied.exception.code, 401)
                    denied.exception.close()
                    create_initial_admin("test@example.test", "desktop test password")
                    body = json.dumps({"email": "test@example.test", "password": "desktop test password"}).encode()
                    login = Request(f"http://127.0.0.1:{port}/auth/login", data=body,
                                    headers={"Content-Type": "application/json"})
                    with urlopen(login, timeout=3) as response:
                        token = json.load(response)["access_token"]
                    with patch.dict(os.environ, {"HARVEY_BROWSER_CAPTURE_DIR": directory}):
                        save_capture({"url": "https://example.com/services?key=hidden",
                                      "title": "Business", "selection": "Website services"})
                        fetch = Request(f"http://127.0.0.1:{port}/api/browser-capture",
                                        headers={"Authorization": f"Bearer {token}"})
                        with urlopen(fetch, timeout=3) as response:
                            captured = json.load(response)["capture"]
                        self.assertEqual(captured["url"], "https://example.com/services")
                        self.assertEqual(captured["selection"], "Website services")
                finally:
                    server.should_exit = True
                    thread.join(timeout=5)
                    listener.close()
                self.assertFalse(thread.is_alive())
            finally:
                database.DATABASE_PATH = original


if __name__ == "__main__":
    unittest.main()
