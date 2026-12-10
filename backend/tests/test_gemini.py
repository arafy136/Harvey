import asyncio
import io
import json
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

from app.db import database
from app.db.schema import initialize_database
from app.services import gemini_service as gemini
from app.services.voice_service import VoiceServiceError, select_voice_provider, selected_voice_provider, stream_local_voice_reply


class GeminiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.old = database.DATABASE_PATH
        database.DATABASE_PATH = Path(self.temp.name) / "test.db"
        initialize_database()

    def tearDown(self):
        database.DATABASE_PATH = self.old
        self.temp.cleanup()

    def test_provider_selection_persists_and_can_return_to_local(self):
        self.assertEqual(selected_voice_provider(), "local")

    def test_selected_gemini_reply_reaches_stream(self):
        select_voice_provider("gemini")
        async def collect():
            return [json.loads(event) async for event in stream_local_voice_reply("Tell me a short joke")]
        with patch("app.services.gemini_service.generate", return_value="Hello from Gemini"):
            events = asyncio.run(collect())
        self.assertEqual(events[0], {"type": "delta", "text": "Hello from Gemini"})
        self.assertEqual(events[-1]["type"], "done")
        select_voice_provider("gemini")
        self.assertEqual(selected_voice_provider(), "gemini")
        select_voice_provider("local")
        self.assertEqual(selected_voice_provider(), "local")

    @patch("app.services.gemini_service.keyring.set_password")
    def test_key_saved_in_vault_not_database(self, save):
        secret = "a-test-key-with-sufficient-length"
        gemini.save_key(secret)
        save.assert_called_once_with(gemini.SERVICE, gemini.ACCOUNT, secret)
        self.assertNotIn(secret.encode(), database.DATABASE_PATH.read_bytes())

    @patch("app.services.gemini_service._local_instructions", return_value="safe instructions")
    @patch("app.services.gemini_service.keyring.get_password", return_value="fake-key")
    @patch("app.services.gemini_service.urllib.request.urlopen")
    def test_response_and_key_only_in_header(self, urlopen, _key, _instructions):
        result = {"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": "Hello"}]}}]}
        urlopen.return_value.__enter__.return_value.read.return_value = json.dumps(result).encode()
        self.assertEqual(gemini.generate("hello"), "Hello")
        request = urlopen.call_args.args[0]
        self.assertEqual(request.get_header("X-goog-api-key"), "fake-key")
        self.assertNotIn("fake-key", request.full_url)
        self.assertNotIn(b"fake-key", request.data)

    @patch("app.services.gemini_service._local_instructions", return_value="safe")
    @patch("app.services.gemini_service.keyring.get_password", return_value="fake-key")
    @patch("app.services.gemini_service.urllib.request.urlopen")
    def test_quota_and_incomplete_reply_are_reported(self, urlopen, _key, _instructions):
        urlopen.side_effect = urllib.error.HTTPError("https://example.test", 429, "", {}, io.BytesIO())
        with self.assertRaisesRegex(VoiceServiceError, "usage limit"):
            gemini.generate("hello")
        urlopen.side_effect = None
        urlopen.return_value.__enter__.return_value.read.return_value = b'{"candidates":[{"finishReason":"MAX_TOKENS"}]}'
        with self.assertRaisesRegex(VoiceServiceError, "could not complete"):
            gemini.generate("hello")
