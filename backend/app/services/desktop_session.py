"""Store only a validated desktop session token in the Windows credential vault."""
import keyring
from urllib.parse import urlsplit
from app.services.auth_service import AuthenticationError, get_session_principal

SERVICE = "Harvey Desktop Session"
ACCOUNT = "current"
THEME_SERVICE = "Harvey Desktop Appearance"


class DesktopSession:
    def __init__(self, port):
        self.port = port
        self.window = None

    def _trusted_window(self):
        try:
            url = urlsplit(self.window.get_current_url())
            return (url.scheme == "http" and url.hostname == "127.0.0.1"
                    and url.port == self.port and url.path == "/dashboard/")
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
