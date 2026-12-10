"""Store only a validated desktop session token in the Windows credential vault."""
import keyring
from urllib.parse import urlsplit
from app.services.auth_service import AuthenticationError, get_session_principal

SERVICE = "Harvey Desktop Session"
ACCOUNT = "current"
THEME_SERVICE = "Harvey Desktop Appearance"


class DesktopSession:
    def __init__(self, port):
        # Keep every attribute private. pywebview exposes the js_api object by
        # walking its public attributes; a public Window reference makes it
        # traverse the native WinForms/WebView2 object graph from a background
        # thread, which can freeze startup ("Not Responding") and leave
        # window.pywebview.api without these methods.
        self._port = port
        self._window = None

    def _attach_window(self, window):
        """Called by the launcher only; private so the page cannot replace it."""
        self._window = window

    def _trusted_window(self):
        try:
            url = urlsplit(self._window.get_current_url())
            return (url.scheme == "http" and url.hostname == "127.0.0.1"
                    and url.port == self._port and url.path == "/dashboard/")
        except Exception:
            return False

    def restore_session(self):
        if not self._trusted_window():
            return None
        try:
            token = keyring.get_password(SERVICE, ACCOUNT)
            if token:
                get_session_principal(token)
                return token if self._trusted_window() else None
        except AuthenticationError:
            self.clear_session()
        except Exception:
            pass
        return None

    def remember_session(self, token):
        if not self._trusted_window():
            return False
        try:
            get_session_principal(token)
            keyring.set_password(SERVICE, ACCOUNT, token)
            return True
        except Exception:
            return False

    def clear_session(self):
        if not self._trusted_window():
            return False
        try:
            keyring.delete_password(SERVICE, ACCOUNT)
        except Exception:
            pass
        return True

    def get_theme(self):
        if not self._trusted_window():
            return None
        try:
            value = keyring.get_password(THEME_SERVICE, "theme")
            return value if value in ("light", "dark") and self._trusted_window() else None
        except Exception:
            return None

    def set_theme(self, value):
        if not self._trusted_window() or value not in ("light", "dark"):
            return False
        try:
            keyring.set_password(THEME_SERVICE, "theme", value)
            return True
        except Exception:
            return False

    def _pick(self, dialog, **options):
        if not self._trusted_window():
            return None
        try:
            chosen = self._window.create_file_dialog(dialog, **options)
        except Exception:
            return None
        if not chosen:
            return None
        path = chosen[0] if isinstance(chosen, (list, tuple)) else chosen
        return str(path) if self._trusted_window() else None

    def choose_folder(self):
        """Native folder picker for the Computer page. Returns a path, nothing else."""
        import webview
        return self._pick(webview.FileDialog.FOLDER)

    def choose_program(self):
        """Native picker limited to .exe files for the app list."""
        import webview
        return self._pick(webview.FileDialog.OPEN, file_types=("Programs (*.exe)",))
