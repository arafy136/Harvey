import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from app.core import focus
from app.db import database
from app.db.schema import initialize_database
from app.services import agent_llm, gemini_service, lead_hunter_service as hunter
from app.services.auth_service import authenticate_user, create_initial_admin


class FocusTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1])
        self.original = database.DATABASE_PATH
        database.DATABASE_PATH = Path(self.temp.name) / "test.db"
        initialize_database()
        self.addCleanup(mock.patch.stopall)

    def tearDown(self):
        database.DATABASE_PATH = self.original
        self.temp.cleanup()

    def test_everything_is_on_by_default(self):
        self.assertEqual(focus.settings(), {"switched_off": [], "visible_pages": []})
        with mock.patch.object(focus.keyring, "get_password", return_value="saved-key"):
            self.assertEqual(focus.secret(gemini_service.SERVICE, gemini_service.ACCOUNT), "saved-key")

    def test_a_switched_off_service_cannot_load_its_key_but_the_key_stays_saved(self):
        focus.update(switched_off=["gemini", "elevenlabs", "cpanel_mail", "google_calendar", "ollama"])
        with mock.patch.object(focus.keyring, "get_password", return_value="saved-key") as stored, \
                mock.patch.object(focus.keyring, "delete_password") as deleted:
            self.assertIsNone(focus.secret(gemini_service.SERVICE, gemini_service.ACCOUNT))
            self.assertFalse(gemini_service.has_key())
            self.assertIsNone(focus.secret("Harvey cPanel Mail", "harvey@thenovatek.test"))
            self.assertEqual(focus.secret("Harvey Freelancer Search", "oauth-access-token"), "saved-key")
            stored.assert_called_once_with("Harvey Freelancer Search", "oauth-access-token")
            deleted.assert_not_called()
        with self.assertRaises(agent_llm.BrainError):
            agent_llm.decide("local", "system", [])
        with self.assertRaises(focus.SwitchedOff):
            focus.require("ollama")
        with self.assertRaises(ValueError):
            focus.update(switched_off=["codex-typo"])

    def test_lead_hunter_uses_only_codex_while_gemini_is_off(self):
        focus.update(switched_off=["gemini"])
        self.assertEqual(hunter.model_choices(), ["local", "codex"])
        self.assertEqual(hunter.get_settings()["model"], "local")
        hunter.update_settings(model="codex")
        self.assertEqual(hunter.get_settings()["model"], "codex")
        gemini = mock.patch.object(hunter, "_call_model").start()
        codex = mock.patch.object(hunter, "_call_codex", return_value=('{"ok": 1}', [], [])).start()
        data, _, model = hunter.ask("q", search=False, model="gemini-pro-latest")
        self.assertEqual((data, model), ({"ok": 1}, "codex"))
        gemini.assert_not_called()
        codex.assert_called_once()
        with self.assertRaises(hunter.LeadHunterError):
            hunter.update_settings(model="gemini-pro-latest")

    def test_focus_api(self):
        from app.main import app
        create_initial_admin("admin@example.test", "test administrator password")
        token = authenticate_user("admin@example.test", "test administrator password").token
        client = TestClient(app)
        self.assertEqual(client.get("/api/focus").status_code, 401)
        headers = {"Authorization": f"Bearer {token}"}
        changed = client.put("/api/focus", headers=headers,
                             json={"switched_off": ["gemini"], "visible_pages": ["dashboard", "lead-hunter", "accounts"]})
        self.assertEqual(changed.status_code, 200, changed.text)
        body = client.get("/api/focus", headers=headers).json()
        self.assertEqual(body["visible_pages"], ["dashboard", "lead-hunter", "accounts"])
        self.assertEqual(body["switched_off"], ["gemini"])
        self.assertEqual(client.put("/api/focus", headers=headers, json={"switched_off": ["nope"]}).status_code, 422)


if __name__ == "__main__":
    unittest.main()
