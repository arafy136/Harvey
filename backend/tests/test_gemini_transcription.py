import io
import json
import unittest
import urllib.error
from unittest.mock import patch

from app.services.gemini_transcription import transcribe, MAX_AUDIO_BYTES
from app.services.voice_service import VoiceServiceError


class GeminiTranscriptionTests(unittest.TestCase):
    def setUp(self):
        # Never read the owner's real database: treat every service as switched on.
        everything_on = patch("app.core.focus.settings", return_value={"switched_off": [], "visible_pages": []})
        everything_on.start()
        self.addCleanup(everything_on.stop)

    def test_rejects_empty_invalid_and_oversized_audio(self):
        for audio, mime in [(b'', 'audio/webm'), (b'voice', 'text/plain'), (b'x' * (MAX_AUDIO_BYTES + 1), 'audio/webm')]:
            with self.assertRaises(VoiceServiceError):
                transcribe(audio, mime)

    @patch('app.services.gemini_transcription.keyring.get_password', return_value='secret-test-key')
    @patch('app.services.gemini_transcription.urllib.request.urlopen')
    def test_audio_is_sent_to_gemini_and_result_returned(self, urlopen, _key):
        urlopen.return_value.__enter__.return_value.read.return_value = json.dumps({
            'candidates': [{'finishReason': 'STOP', 'content': {'parts': [{'text': 'السلام علیکم'}]}}]
        }).encode()
        self.assertEqual(transcribe(b'voice', 'audio/webm;codecs=opus'), 'السلام علیکم')
        request = urlopen.call_args.args[0]
        self.assertEqual(request.get_header('X-goog-api-key'), 'secret-test-key')
        self.assertNotIn('secret-test-key', request.full_url)
        self.assertNotIn(b'secret-test-key', request.data)
        self.assertEqual(json.loads(request.data)['contents'][0]['parts'][1]['inline_data']['mime_type'], 'audio/webm')

    @patch('app.services.gemini_transcription.keyring.get_password', return_value='secret-test-key')
    @patch('app.services.gemini_transcription.urllib.request.urlopen')
    def test_quota_and_incomplete_transcription(self, urlopen, _key):
        urlopen.side_effect = urllib.error.HTTPError('https://example.test', 429, '', {}, io.BytesIO())
        with self.assertRaisesRegex(VoiceServiceError, 'usage limit'):
            transcribe(b'voice', 'audio/webm')
        urlopen.side_effect = None
        urlopen.return_value.__enter__.return_value.read.return_value = b'{"candidates":[{"finishReason":"MAX_TOKENS"}]}'
        with self.assertRaisesRegex(VoiceServiceError, 'incomplete'):
            transcribe(b'voice', 'audio/webm')
