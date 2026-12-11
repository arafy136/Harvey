import io
import json
import unittest
import urllib.error
from unittest.mock import patch
from app.services.elevenlabs_service import save_key, speak, VOICE_ID, FREE_VOICE_ID, SERVICE, ACCOUNT
from app.services.voice_service import VoiceServiceError


class ElevenLabsTests(unittest.TestCase):
    def setUp(self):
        # Never read the owner's real database: treat every service as switched on.
        everything_on = patch("app.core.focus.settings", return_value={"switched_off": [], "visible_pages": []})
        everything_on.start()
        self.addCleanup(everything_on.stop)

    @patch('app.services.elevenlabs_service.keyring.set_password')
    def test_key_goes_to_vault(self, save):
        key = 'test-key-with-sufficient-length'
        save_key(key)
        save.assert_called_once_with(SERVICE, ACCOUNT, key)

    @patch('app.services.elevenlabs_service.keyring.get_password', return_value='test-key')
    @patch('app.services.elevenlabs_service.urllib.request.urlopen')
    def test_uses_selected_voice_and_returns_audio(self, urlopen, _get):
        urlopen.return_value.__enter__.return_value.read.return_value = b'audio'
        self.assertEqual(speak('Hello'), b'audio')
        request = urlopen.call_args.args[0]
        self.assertIn(VOICE_ID, request.full_url)
        self.assertNotIn('test-key', request.full_url)
        self.assertEqual(json.loads(request.data)['text'], 'Hello')
        self.assertEqual(request.get_header('Xi-api-key'), 'test-key')

    @patch('app.services.elevenlabs_service.keyring.get_password', return_value='test-key')
    @patch('app.services.elevenlabs_service.urllib.request.urlopen')
    def test_free_voice_and_payment_error(self, urlopen, _get):
        urlopen.return_value.__enter__.return_value.read.return_value = b'audio'
        self.assertEqual(speak('Hello', FREE_VOICE_ID), b'audio')
        self.assertIn(FREE_VOICE_ID, urlopen.call_args.args[0].full_url)
        urlopen.side_effect = urllib.error.HTTPError('https://example.test', 402, '', {}, io.BytesIO())
        with self.assertRaisesRegex(VoiceServiceError, 'paid'):
            speak('Hello')
        with self.assertRaises(VoiceServiceError):
            speak('Hello', 'unknown')

    def test_rejects_invalid_input(self):
        for text in ('', 'x' * 1501):
            with self.assertRaises(VoiceServiceError): speak(text)

    @patch('app.services.elevenlabs_service.keyring.get_password', return_value='test-key')
    @patch('app.services.elevenlabs_service.urllib.request.urlopen')
    def test_voice_access_error_is_actionable(self, urlopen, _get):
        urlopen.side_effect = urllib.error.HTTPError('https://example.test', 403, '', {}, io.BytesIO())
        with self.assertRaisesRegex(VoiceServiceError, 'voice is unavailable'):
            speak('Hello')
