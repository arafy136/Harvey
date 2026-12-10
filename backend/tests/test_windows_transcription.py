import asyncio
import unittest
from unittest.mock import AsyncMock, patch
from app.services.windows_transcription import transcribe_windows


class WindowsTranscriptionTests(unittest.TestCase):
    def test_recognized_text_is_returned(self):
        class Process:
            returncode = 0
            communicate = AsyncMock(return_value=(b'"Open notepad"', b""))
            wait = AsyncMock()
        request = type("Request", (), {"is_disconnected": AsyncMock(return_value=False)})()
        with patch("app.services.windows_transcription.asyncio.create_subprocess_exec", new=AsyncMock(return_value=Process())):
            result = asyncio.run(transcribe_windows(request))
        self.assertEqual(result, "Open notepad")
