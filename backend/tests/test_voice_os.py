import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
from fastapi.testclient import TestClient

from app.core import focus
from app.db import database
from app.db.schema import initialize_database
from app.services import local_stt, voice_commands as voice
from app.services.auth_service import authenticate_user, create_initial_admin


class SpeechModelTests(unittest.TestCase):
    def test_whisper_features_have_the_trained_shape_and_range(self):
        filters = local_stt.mel_filters()
        self.assertEqual(filters.shape, (80, 201))
        self.assertTrue(np.all(filters >= 0))
        tone = np.sin(2 * np.pi * 440 * np.arange(16000) / 16000).astype(np.float32)
        features = local_stt.log_mel(tone)
        self.assertEqual(features.shape, (80, 3000))
        self.assertLessEqual(features.max(), 2.5)
        self.assertGreaterEqual(features.min(), features.max() - 2.0 - 1e-5)   # clamped to 8 log units

    def test_trailing_filler_is_cleaned(self):
        self.assertEqual(local_stt._clean("Open the lead hunter. . . . ."), "Open the lead hunter.")
        self.assertEqual(local_stt._clean("go go go go go now"), "go now")

    def test_bad_audio_is_refused(self):
        with self.assertRaises(local_stt.SpeechError):
            local_stt.transcribe_pcm(b"\x00\x00\x00")
        with self.assertRaises(local_stt.SpeechError):
            local_stt.transcribe_pcm(np.array([np.nan], dtype="<f4").tobytes())

    def test_unknown_model_is_not_installed(self):
        self.assertFalse(local_stt.installed("not-a-model"))


class VoiceCommandTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1])
        self.original = database.DATABASE_PATH
        database.DATABASE_PATH = Path(self.temp.name) / "test.db"
        initialize_database()
        self.addCleanup(mock.patch.stopall)

    def tearDown(self):
        database.DATABASE_PATH = self.original
        self.temp.cleanup()

    def test_instant_commands_need_no_ai(self):
        brain = mock.patch.object(voice, "_ollama_stream").start()
        cases = {
            "open the lead hunter": {"type": "open_page", "page": "lead-hunter"},
            "show me my agents": {"type": "open_page", "page": "agents"},
            "lead hunter kholo": {"type": "open_page", "page": "lead-hunter"},
            "night mode": {"type": "theme", "value": "dark"},
            "stop": {"type": "stop"},
        }
        for text, action in cases.items():
            self.assertEqual(voice.instant(text, 1)["action"], action, text)
        self.assertTrue(voice.instant("what time is it", 1)["say"].startswith("It's"))
        self.assertIn("0 leads", voice.instant("how many leads do I have", 1)["say"])
        self.assertIsNone(voice.instant("tell me a joke", 1))
        brain.assert_not_called()

    def test_hidden_pages_are_not_opened(self):
        focus.update(visible_pages=["dashboard", "lead-hunter"])
        self.assertIsNone(voice.instant("open accounts", 1)["action"])
        self.assertEqual(voice.instant("open lead hunter", 1)["action"]["page"], "lead-hunter")

    def test_a_spoken_goal_is_created_for_the_agents(self):
        result = voice.instant("new goal: find five Shopify store owners in Australia", 1)
        self.assertEqual(result["action"], {"type": "open_page", "page": "work"})
        from app.services import agent_service
        self.assertIn("find five Shopify store owners in Australia", [g["title"] for g in agent_service.list_goals()])

    def test_a_spoken_link_starts_a_lead_hunt(self):
        mock.patch("app.services.lead_hunter_service.WORKER.wake").start()
        result = voice.instant("research https://www.freelancer.com/projects/shopify/store-setup", 1)
        self.assertEqual(result["action"]["page"], "lead-hunter")
        self.assertTrue(result["action"]["hunt_id"])

    def test_hands_free_needs_the_wake_word(self):
        brain = mock.patch.object(voice, "ask_brain").start()
        events = list(voice.handle("open the lead hunter", 1, require_wake=True))
        self.assertEqual([e["type"] for e in events], ["transcript", "ignored", "done"])
        events = list(voice.handle("Hey Harvey, open the lead hunter", 1, require_wake=True))
        self.assertIn({"type": "action", "action": {"type": "open_page", "page": "lead-hunter"}}, events)
        brain.assert_not_called()

    def test_the_brain_reply_streams_sentence_by_sentence(self):
        pieces = ["Sure. ", "Lead Hunter ", "is ready.", " Anything", " else?"]
        mock.patch.object(voice, "_ollama_stream", return_value=iter(pieces)).start()
        events = list(voice.handle("what should I do now", 1))
        self.assertEqual([e["text"] for e in events if e["type"] == "say"],
                         ["Sure.", "Lead Hunter is ready.", "Anything else?"])

    def test_brain_switched_off_says_so(self):
        focus.update(switched_off=["ollama"])
        events = list(voice.handle("tell me a joke", 1))
        self.assertEqual(events[-2]["type"], "error")
        self.assertIn("switched off", events[-2]["text"])

    def test_settings_are_checked(self):
        self.assertEqual(voice.settings()["stt_model"], "moonshine-base")
        self.assertTrue(voice.update_settings({"hands_free": True})["hands_free"])
        for bad in ({"stt_model": "nope"}, {"brain": "gpt-5"}, {"language": "xx"}):
            with self.assertRaises(voice.VoiceError):
                voice.update_settings(bad)

    def test_api_listens_to_raw_audio(self):
        from app.main import app
        create_initial_admin("admin@example.test", "test administrator password")
        token = authenticate_user("admin@example.test", "test administrator password").token
        client = TestClient(app)
        self.assertEqual(client.post("/api/voice-os/command", json={"text": "night mode"}).status_code, 401)
        headers = {"Authorization": f"Bearer {token}"}
        heard = {"text": "Harvey, open the lead hunter", "language": "en", "seconds": 0.3}
        with mock.patch.object(local_stt, "transcribe_pcm", return_value=heard):
            response = client.post("/api/voice-os/listen?wake=true", headers={**headers, "Content-Type": "application/octet-stream"},
                                   content=np.zeros(16000, dtype="<f4").tobytes())
        self.assertEqual(response.status_code, 200, response.text)
        events = [json.loads(line) for line in response.text.splitlines()]
        self.assertEqual(events[0]["text"], heard["text"])
        self.assertIn({"type": "action", "action": {"type": "open_page", "page": "lead-hunter"}}, events)
        too_long = np.zeros(16000 * 31, dtype="<f4").tobytes()
        self.assertEqual(client.post("/api/voice-os/listen", headers=headers, content=too_long).status_code, 422)
        typed = client.post("/api/voice-os/command", headers=headers, json={"text": "night mode"})
        self.assertIn('"theme"', typed.text)
        self.assertEqual(client.put("/api/voice-os/settings", headers=headers, json={"brain": "nope"}).status_code, 422)


if __name__ == "__main__":
    unittest.main()
