"""Exercise approval enforcement, scope, audit history and concurrency."""
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from app.db import database
from app.db.schema import initialize_database
from app.services.auth_service import create_initial_admin, create_user, authenticate_user
from app.services import os_action_service as service
from scripts.harvey_desktop import start_backend


class OSActionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1])
        self.root = Path(self.temp.name)
        self.old_database = database.DATABASE_PATH
        database.DATABASE_PATH = self.root / "test.db"
        self.root_patch = patch.object(service, "DOCUMENTS_ROOT", self.root)
        self.root_patch.start()
        initialize_database()
        self.admin = create_initial_admin("admin@example.test", "test administrator password")
        self.operator = create_user("operator@example.test", "test operator password")
        (self.root / "Harvey").mkdir()
        (self.root / "Harvey" / "readme.txt").write_text("public test")
        (self.root / "Harvey" / ".env").write_text("do not reveal")
        (self.root / "Harvey" / "secrets.json").write_text("do not reveal")
        (self.root / "Harvey" / "database.db").write_text("do not reveal")

    def tearDown(self):
        self.root_patch.stop()
        database.DATABASE_PATH = self.old_database
        self.temp.cleanup()

    def test_approval_required_and_event_history_is_immutable(self):
        action = service.request_folder_listing("Harvey", self.operator.id)
        self.assertEqual(action["status"], "pending")
        self.assertIsNone(action["result"])
        result = service.resolve_action(action["id"], self.admin.id, True)
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["approved_by"], self.admin.id)
        self.assertEqual([item["name"] for item in result["result"]["entries"]], ["readme.txt"])
        with self.assertRaises(service.OSActionError):
            service.resolve_action(action["id"], self.admin.id, True)
        connection = database.get_connection()
        try:
            events = connection.execute("SELECT event_type FROM os_action_events ORDER BY id").fetchall()
            self.assertEqual([row[0] for row in events], ["requested", "approved", "completed"])
            with self.assertRaises(Exception):
                connection.execute("DELETE FROM os_action_events")
        finally:
            connection.close()

    def test_path_escape_sensitive_and_expired_requests_are_blocked(self):
        for path in ("../", "C:/Windows", ".ssh", "Harvey/.git", "Harvey/../.."):
            with self.subTest(path=path), self.assertRaises(service.OSActionError):
                service.request_folder_listing(path, self.admin.id)
        action = service.request_folder_listing("Harvey", self.admin.id)
        connection = database.get_connection()
        with connection:
            connection.execute("UPDATE os_actions SET expires_at = '2000-01-01 00:00:00' WHERE id = ?", (action["id"],))
        connection.close()
        with self.assertRaises(service.OSActionError):
            service.resolve_action(action["id"], self.admin.id, True)

    def test_denial_never_executes(self):
        action = service.request_folder_listing("Harvey", self.admin.id)
        with patch.object(service, "_list_folder") as operation:
            denied = service.resolve_action(action["id"], self.admin.id, False)
        self.assertEqual(denied["status"], "denied")
        operation.assert_not_called()

    def test_open_website_waits_for_approval_and_reports_only_dispatch(self):
        with patch.object(service.webbrowser, "open", return_value=True) as browser:
            action = service.request_open_website("https://example.com/services", self.admin.id)
            browser.assert_not_called()
            result = service.resolve_action(action["id"], self.admin.id, True)
            browser.assert_called_once_with("https://example.com/services", new=2)
        self.assertEqual(result["status"], "completed")
        self.assertIn("not verified", result["result"]["message"])
        for url in ("file:///etc/passwd", "http://127.0.0.1:8000/",
                    "https://user:password@example.com/", "https://example.com/?token=secret"):
            with self.subTest(url=url), self.assertRaises(service.OSActionError):
                service.request_open_website(url, self.admin.id)

    def test_open_app_is_whitelisted_and_runs_only_after_approval(self):
        with patch.object(service, "_launch_app") as launch:
            action = service.request_open_app("notepad", self.operator.id)
            launch.assert_not_called()
            completed = service.resolve_action(action["id"], self.admin.id, True)
            launch.assert_called_once_with("notepad")
        self.assertEqual(completed["status"], "completed")
        self.assertIn("not inspected", completed["result"]["message"])
        with self.assertRaises(service.OSActionError):
            service.request_open_app("powershell.exe", self.admin.id)

    @unittest.skipUnless(__import__("os").name == "nt", "Windows application launcher")
    def test_launcher_has_no_shell_or_arguments(self):
        with patch.object(service.subprocess, "Popen") as process:
            service._launch_app("calculator")
        args, kwargs = process.call_args
        self.assertEqual(len(args[0]), 1)
        self.assertEqual(Path(args[0][0]).name.lower(), "calc.exe")
        self.assertFalse(kwargs["shell"])

    def test_two_approvals_execute_at_most_once(self):
        action = service.request_folder_listing("Harvey", self.admin.id)
        barrier = threading.Barrier(2)
        outcomes = []
        def approve():
            barrier.wait()
            try:
                outcomes.append(service.resolve_action(action["id"], self.admin.id, True)["status"])
            except service.OSActionError:
                outcomes.append("rejected")
        threads = [threading.Thread(target=approve) for _ in range(2)]
        for thread in threads: thread.start()
        for thread in threads: thread.join()
        self.assertCountEqual(outcomes, ["completed", "rejected"])

    def test_operator_cannot_approve_via_http(self):
        admin_token = authenticate_user("admin@example.test", "test administrator password").token
        operator_token = authenticate_user("operator@example.test", "test operator password").token
        server, thread, listener, port = start_backend()
        try:
            base = f"http://127.0.0.1:{port}/api/os-actions"
            proposal = Request(base, data=json.dumps({"relative_path": "Harvey"}).encode(),
                               headers={"Authorization": f"Bearer {operator_token}", "Content-Type": "application/json"})
            with urlopen(proposal, timeout=5) as response: action = json.load(response)
            attempt = Request(f"{base}/{action['id']}/approve", data=b"", method="POST",
                              headers={"Authorization": f"Bearer {operator_token}"})
            with self.assertRaises(HTTPError) as denied: urlopen(attempt, timeout=5)
            self.assertEqual(denied.exception.code, 403)
            denied.exception.close()
            approved = Request(f"{base}/{action['id']}/approve", data=b"", method="POST",
                               headers={"Authorization": f"Bearer {admin_token}"})
            with urlopen(approved, timeout=5) as response: result = json.load(response)
            self.assertEqual(result["status"], "completed")
        finally:
            server.should_exit = True
            thread.join(timeout=5)
            listener.close()


if __name__ == "__main__":
    unittest.main()
