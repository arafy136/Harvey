import io
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from app.db import database
from app.db.schema import initialize_database
from app.services import operator_agent as op
from app.services import tunnel_service as tunnel


def tiny_jpeg():
    from PIL import Image
    buffer = io.BytesIO()
    Image.new("RGB", (64, 40), "navy").save(buffer, "JPEG")
    return buffer.getvalue()


class FakeExecutor:
    def __init__(self):
        self.ran = []
        self.browser = mock.Mock()

    def look(self):
        return tiny_jpeg(), 64, 40

    def run(self, action, args):
        self.ran.append((action, args))
        return f"ran {action}"


class OperatorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1])
        self.original = database.DATABASE_PATH
        database.DATABASE_PATH = Path(self.temp.name) / "test.db"
        initialize_database()
        self.wake = mock.patch.object(op.WORKER, "wake").start()
        self.addCleanup(mock.patch.stopall)
        mock.patch.object(op.pc, "active_window", return_value="Desktop").start()

    def tearDown(self):
        database.DATABASE_PATH = self.original
        self.temp.cleanup()

    def run_task(self, decisions):
        worker = op.OperatorWorker()
        worker.executor = FakeExecutor()
        with mock.patch.object(op, "_gemini", side_effect=decisions):
            task = op._db("SELECT * FROM operator_tasks WHERE status = 'queued' ORDER BY id LIMIT 1", fetch="one")
            worker._run(task)
        return worker.executor

    def test_operator_is_off_until_the_owner_turns_it_on(self):
        with self.assertRaises(op.OperatorError):
            op.create_task("Open notepad", 1)
        op.update_settings(enabled=True)
        self.assertEqual(op.create_task("Open notepad", 1)["status"], "queued")

    def test_risk_classification(self):
        settings = {"approval_mode": "risky"}
        self.assertIsNone(op.classify("open_app", {"name": "notepad"}, False, settings))
        self.assertIsNone(op.classify("read_file", {"path": r"C:\Users\me\Documents\notes.txt"}, False, settings))
        self.assertIsNone(op.classify("write_file", {"path": r"C:\Users\me\new.txt", "mode": "create"}, False, settings))
        for action, args in [("run_command", {"command": "Get-Date"}), ("delete", {"path": "C:\\x.txt"}),
                             ("move_path", {"source": "a", "destination": "b"}),
                             ("write_file", {"path": r"C:\x.txt", "mode": "overwrite"}),
                             ("read_file", {"path": r"C:\Users\me\.ssh\id_rsa"}),
                             ("browser_click", {"target": "Send message"}),
                             ("click", {"x": 1, "y": 2, "target": "Place bid"}),
                             ("browser_type", {"target": "q", "text": "hi", "submit": True}),
                             ("open_path", {"path": r"C:\Downloads\setup.exe"})]:
            with self.subTest(action=action):
                self.assertIsNotNone(op.classify(action, args, False, settings))
        self.assertIsNotNone(op.classify("click", {"x": 1, "y": 1}, True, settings))  # model flagged it
        self.assertIsNone(op.classify("run_command", {"command": "x"}, True, {"approval_mode": "never"}))
        self.assertIsNotNone(op.classify("open_app", {"name": "calc"}, False, {"approval_mode": "everything"}))

    def test_safe_steps_run_and_risky_steps_wait_for_approval(self):
        op.update_settings(enabled=True)
        task = op.create_task("Tidy my notes", 1)
        executor = self.run_task([
            {"action": "open_app", "args": {"name": "notepad"}, "thought": "open it"},
            {"action": "delete", "args": {"path": r"C:\Users\me\old.txt"}, "thought": "remove old file"},
        ])
        self.assertEqual(executor.ran, [("open_app", {"name": "notepad"})])
        state = op.get_task(task["id"])
        self.assertEqual(state["status"], "waiting_approval")
        waiting = [s for s in state["steps"] if s["status"] == "waiting"][0]
        self.assertTrue(waiting["has_image"])

        op.decide(waiting["id"], approve=True)
        executor = self.run_task([{"action": "done", "args": {"summary": "Old file moved to the Recycle Bin."}}])
        self.assertEqual(executor.ran, [("delete", {"path": r"C:\Users\me\old.txt"})])
        final = op.get_task(task["id"])
        self.assertEqual(final["status"], "done")
        self.assertIn("Recycle Bin", final["result"])

    def test_rejected_step_is_not_run_and_owner_can_stop(self):
        op.update_settings(enabled=True)
        task = op.create_task("Send the report", 1)
        self.run_task([{"action": "run_command", "args": {"command": "Remove-Item x"}}])
        waiting = [s for s in op.get_task(task["id"])["steps"] if s["status"] == "waiting"][0]
        op.decide(waiting["id"], approve=False)
        executor = self.run_task([{"action": "done", "args": {"summary": "Did not delete, owner said no."}}])
        self.assertEqual(executor.ran, [])
        second = op.create_task("Another", 1)
        op.stop_task(second["id"])
        self.assertEqual(op.get_task(second["id"])["status"], "stopped")

    def test_ask_user_pauses_until_reply(self):
        op.update_settings(enabled=True)
        task = op.create_task("Log in to Freelancer", 1)
        self.run_task([{"action": "ask_user", "args": {"question": "Please sign in in Harvey's browser."}}])
        self.assertEqual(op.get_task(task["id"])["status"], "waiting_reply")
        op.reply(task["id"], "Signed in", 1)
        self.assertEqual(op.get_task(task["id"])["status"], "queued")

    def test_never_types_passwords_and_step_limit(self):
        executor = op.Executor.__new__(op.Executor)
        executor.browser = mock.Mock()
        with self.assertRaises(op.OperatorError):
            executor._browser_type("Password", "hunter2", False)
        executor.browser.type.assert_not_called()
        op.update_settings(enabled=True, max_steps=5)
        task = op.create_task("Loop", 1)
        self.run_task([{"action": "wait", "args": {"seconds": 1}}] * 6)
        self.assertEqual(op.get_task(task["id"])["status"], "failed")

    def test_switching_off_stops_waiting_tasks(self):
        op.update_settings(enabled=True)
        task = op.create_task("Something", 1)
        op.update_settings(enabled=False)
        self.assertEqual(op.get_task(task["id"])["status"], "stopped")

    def test_tunnel_token_is_validated_and_kept_out_of_the_database(self):
        with self.assertRaises(tunnel.TunnelError):
            tunnel.save_named("short", "harvey.example.com")
        with mock.patch.object(tunnel.keyring, "set_password") as saved, mock.patch.object(tunnel, "has_token", return_value=True):
            tunnel.save_named("A" * 120, "https://Harvey.Example.com/")
        saved.assert_called_once()
        settings = op._db("SELECT * FROM operator_settings WHERE id = 1", fetch="one")
        self.assertEqual(settings["remote_hostname"], "harvey.example.com")
        self.assertNotIn("AAAA", str(settings))


class OperatorFixTests(OperatorTests):
    def test_normalized_coordinates_map_to_screen_pixels(self):
        executor = op.Executor.__new__(op.Executor)
        executor.browser = mock.Mock()
        executor.scale, executor.origin, executor.width, executor.height = 1.5, (0, 0), 1280, 720
        with mock.patch.object(op.pc, "click", return_value="ok") as click:
            executor.run("click", {"x": 500, "y": 500})
        args, kwargs = click.call_args
        self.assertEqual((args[0], args[1]), (640.0, 360.0))
        with mock.patch.object(op.pc, "scroll", return_value="ok") as scroll:
            executor.run("scroll", {"x": 1000, "y": 0, "amount": 300})
        self.assertEqual(scroll.call_args[0][:3], (1280.0, 0.0, 10))

    def test_gemini_busy_is_retried_then_fallback_model(self):
        import urllib.error
        calls = []

        def fake_open(request, timeout):
            calls.append(request.full_url)
            if len(calls) < 4:
                raise urllib.error.HTTPError(request.full_url, 503, "busy", {}, None)
            response = mock.MagicMock()
            response.__enter__.return_value.read.return_value = b'{"ok": 1}'
            return response
        with mock.patch.object(op.urllib.request, "urlopen", side_effect=fake_open), \
                mock.patch.object(op, "RETRY_WAITS", (0, 0, 0, 0, 0)):
            self.assertEqual(op._gemini_call(b"{}", "k", lambda: False), {"ok": 1})
        self.assertIn(op.FALLBACK_MODEL, calls[-1])
        self.assertIn(op.GEMINI_MODEL, calls[0])

    def test_failed_task_can_be_resumed(self):
        op.update_settings(enabled=True)
        task = op.create_task("Tidy the desktop", 1)
        with mock.patch.object(op, "_gemini", side_effect=op.OperatorError("Gemini was busy")):
            worker = op.OperatorWorker()
            worker.executor = FakeExecutor()
            worker._run(op._db("SELECT * FROM operator_tasks WHERE id = ?", (task["id"],), "one"))
        self.assertEqual(op.get_task(task["id"])["status"], "failed")
        self.assertEqual(op.resume_task(task["id"])["status"], "queued")
        with self.assertRaises(op.OperatorError):
            op.resume_task(task["id"])


class LoginThrottleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1])
        self.original = database.DATABASE_PATH
        database.DATABASE_PATH = Path(self.temp.name) / "test.db"
        initialize_database()
        from app.api import auth
        auth._FAILURES.clear()
        self.addCleanup(auth._FAILURES.clear)

    def tearDown(self):
        database.DATABASE_PATH = self.original
        self.temp.cleanup()

    def test_repeated_wrong_passwords_are_locked_out(self):
        from app.main import app
        client = TestClient(app)
        body = {"email": "nobody@harvey.test", "password": "wrong-password-123"}
        codes = [client.post("/auth/login", json=body, headers={"CF-Connecting-IP": "203.0.113.9"}).status_code
                 for _ in range(6)]
        self.assertEqual(codes[:5], [401] * 5)
        self.assertEqual(codes[5], 429)
        other = client.post("/auth/login", json=body | {"email": "else@harvey.test"}, headers={"CF-Connecting-IP": "198.51.100.4"})
        self.assertEqual(other.status_code, 401)


if __name__ == "__main__":
    unittest.main()
