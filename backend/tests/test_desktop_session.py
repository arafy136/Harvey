import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from datetime import datetime, timezone
from app.db import database
from app.db.schema import initialize_database
from app.services.auth_service import create_initial_admin, authenticate_user, revoke_session
from app.services.desktop_session import DesktopSession


class DesktopSessionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1])
        self.original = database.DATABASE_PATH
        database.DATABASE_PATH = Path(self.temp.name) / "test.db"
        initialize_database()
        create_initial_admin("test@example.test", "temporary sample password")

    def tearDown(self):
        database.DATABASE_PATH = self.original
        self.temp.cleanup()

    def test_restore_valid_session_and_reject_revoked(self):
        session = authenticate_user("test@example.test", "temporary sample password", remember=True)
        self.assertGreater((datetime.fromisoformat(session.expires_at.replace("Z", "+00:00")) - datetime.now(timezone.utc)).days, 28)
        bridge = DesktopSession(1234)
        bridge._attach_window(type("Window", (), {"get_current_url": lambda self: "http://127.0.0.1:1234/dashboard/"})())
        with patch("app.services.desktop_session.keyring.set_password") as store, patch("app.services.desktop_session.keyring.get_password", return_value=session.token), patch("app.services.desktop_session.keyring.delete_password") as delete:
            self.assertTrue(bridge.remember_session(session.token))
            store.assert_called_once()
            self.assertEqual(bridge.restore_session(), session.token)
            revoke_session(session.principal.session_id)
            self.assertIsNone(bridge.restore_session())
            delete.assert_called_once()

    def test_bridge_exposes_only_methods_to_pywebview(self):
        # pywebview walks every public attribute of the js_api object. A public
        # Window reference made it traverse native WinForms/WebView2 objects
        # and froze desktop startup, so only the bridge methods may be public.
        bridge = DesktopSession(1234)
        bridge._attach_window(object())
        public = {name for name in dir(bridge) if not name.startswith("_")}
        self.assertEqual(public, {"choose_folder", "choose_program", "clear_session", "get_theme", "remember_session",
                                  "restore_session", "set_theme"})

    def test_untrusted_page_cannot_retrieve_session(self):
        bridge = DesktopSession(1234)
        bridge._attach_window(type("Window", (), {"get_current_url": lambda self: "https://example.com/"})())
        with patch("app.services.desktop_session.keyring.get_password") as load:
            self.assertIsNone(bridge.restore_session())
            load.assert_not_called()

    def test_desktop_theme_is_saved_only_for_trusted_dashboard(self):
        bridge = DesktopSession(1234)
        bridge._attach_window(type("Window", (), {"get_current_url": lambda self: "http://127.0.0.1:1234/dashboard/"})())
        with patch("app.services.desktop_session.keyring.set_password") as store, patch("app.services.desktop_session.keyring.get_password", return_value="dark"):
            self.assertTrue(bridge.set_theme("dark"))
            store.assert_called_once_with("Harvey Desktop Appearance", "theme", "dark")
            self.assertEqual(bridge.get_theme(), "dark")
            self.assertFalse(bridge.set_theme("invalid"))
        bridge._attach_window(type("Window", (), {"get_current_url": lambda self: "https://example.com/"})())
        with patch("app.services.desktop_session.keyring.get_password") as load, patch("app.services.desktop_session.keyring.set_password") as store:
            self.assertIsNone(bridge.get_theme())
            self.assertFalse(bridge.set_theme("dark"))
            load.assert_not_called()
            store.assert_not_called()
