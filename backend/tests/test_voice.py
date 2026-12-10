"""Isolated coverage for Harvey's secure AI voice configuration."""

import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

from app.db import database
from app.db.schema import initialize_database
from app.services.voice_service import (
    VOICE_KEYRING_ACCOUNT,
    VOICE_KEYRING_SERVICE,
    VoiceServiceError,
    _local_instructions,
    _normalise_local_reply,
    _local_action_from_message,
    configure_local_voice,
    configure_voice_ai,
    get_voice_status,
    stream_local_voice_reply,
    _iter_local_reply_deltas,
    _direct_system_request,
)
from app.services.assistant_tools import run_read_tool


class VoiceServiceTests(unittest.TestCase):
    """Ensure the local app never writes an AI credential into SQLite."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(
            prefix="harvey_voice_test_",
            dir=BACKEND_DIR,
        )
        self.original_database_path = database.DATABASE_PATH
        database.DATABASE_PATH = Path(self.temp_dir.name) / "harvey_test.db"
        initialize_database()

    def tearDown(self):
        database.DATABASE_PATH = self.original_database_path
        self.temp_dir.cleanup()

    @patch("app.services.voice_service._ollama_models", return_value=(False, set()))
    @patch("app.services.voice_service.keyring.get_password", return_value="voice-secret")
    @patch("app.services.voice_service.keyring.set_password")
    def test_configuration_uses_credential_vault_and_keeps_only_preferences(self, set_password, _get_password, _models):
        status = configure_voice_ai(
            "voice-secret-that-must-not-enter-sqlite",
            model="gpt-realtime-2.1",
            voice="cedar",
        )

        set_password.assert_called_once_with(
            VOICE_KEYRING_SERVICE,
            VOICE_KEYRING_ACCOUNT,
            "voice-secret-that-must-not-enter-sqlite",
        )
        self.assertTrue(status["configured"])
        self.assertEqual(status["voice"], "cedar")

        connection = database.get_connection()
        try:
            stored = connection.execute("""
                SELECT model, voice
                FROM voice_ai_configuration
                WHERE singleton = 1
            """).fetchone()
            database_text = " ".join(
                str(value)
                for row in connection.execute("SELECT sql FROM sqlite_master").fetchall()
                for value in row
            )
        finally:
            connection.close()

        self.assertEqual(stored["model"], "gpt-realtime-2.1")
        self.assertEqual(stored["voice"], "cedar")
        self.assertNotIn("voice-secret-that-must-not-enter-sqlite", database_text)

    def test_rejects_unknown_model_or_voice(self):
        with self.assertRaises(VoiceServiceError):
            configure_voice_ai("voice-secret-that-is-long-enough", model="unknown")
        with self.assertRaises(VoiceServiceError):
            configure_voice_ai("voice-secret-that-is-long-enough", voice="robot")

    @patch("app.services.voice_service._ollama_models", return_value=(False, set()))
    @patch("app.services.voice_service.keyring.get_password", return_value=None)
    def test_status_is_safe_when_not_configured(self, _get_password, _models):
        status = get_voice_status()

        self.assertFalse(status["configured"])
        self.assertEqual(status["model"], "gpt-realtime-2.1")
        self.assertNotIn("api_key", status)

    @patch("app.services.voice_service._ollama_models", return_value=(True, {"qwen3.5:4b"}))
    @patch("app.services.voice_service.keyring.get_password", return_value=None)
    def test_free_local_model_needs_no_credential(self, _get_password, _models):
        status = configure_local_voice("qwen3.5:4b")

        self.assertTrue(status["configured"])
        self.assertEqual(status["active_provider"], "local")
        self.assertTrue(status["local"]["model_ready"])
        self.assertEqual(status["local"]["active_model"], "qwen3.5:4b")

        connection = database.get_connection()
        try:
            stored = connection.execute("""
                SELECT model FROM voice_local_configuration WHERE singleton = 1
            """).fetchone()
        finally:
            connection.close()
        self.assertEqual(stored["model"], "qwen3.5:4b")

    def test_local_reply_allows_only_safe_workspace_or_company_actions(self):
        response = _normalise_local_reply(
            '{"reply":"Pipeline khol raha hoon.","action":{"type":"open_workspace","workspace":"pipeline"}}'
        )
        self.assertEqual(response["action"], {"type": "open_workspace", "workspace": "pipeline"})

        blocked = _normalise_local_reply(
            '{"reply":"Email bhej diya.","action":{"type":"send_email","recipient":"x@example.com"}}'
        )
        self.assertIsNone(blocked["action"])

        self.assertEqual(
            _local_action_from_message("Outreach approval screen kholo"),
            {"type": "open_workspace", "workspace": "outreach"},
        )
        self.assertEqual(
            _local_action_from_message("Run the prospecting autopilot"),
            {"type": "run_prospecting_autopilot"},
        )
        self.assertIsNone(_local_action_from_message("Send an email to every prospect"))

    def test_local_voice_defaults_to_english_and_keeps_clear_language_support(self):
        instructions = _local_instructions()

        self.assertIn("English is Harvey's default language.", instructions)
        self.assertIn("another language", instructions)
        self.assertIn("mixed, or uncertain input", instructions)

    def test_pipeline_lookup_streams_a_complete_instant_local_answer(self):
        connection = database.get_connection()
        try:
            with connection:
                connection.execute("INSERT INTO companies (name) VALUES ('Nova Tek')")
        finally:
            connection.close()

        async def collect_events():
            return [
                json.loads(event)
                async for event in stream_local_voice_reply(
                    "Find Nova Tek in the company pipeline"
                )
            ]

        events = asyncio.run(collect_events())

        self.assertEqual(events[0]["type"], "delta")
        self.assertIn("I found Nova Tek", events[0]["text"])
        self.assertEqual(events[-1]["type"], "done")
        self.assertEqual(
            events[-1]["action"],
            {"type": "open_workspace", "workspace": "pipeline"},
        )

    def test_local_ai_reply_streams_fragments_without_waiting_for_the_full_answer(self):
        async def collect_events():
            return [
                json.loads(event)
                async for event in stream_local_voice_reply(
                    "Give me a concise pipeline recommendation"
                )
            ]

        with patch(
            "app.services.voice_service._prepare_local_voice_request",
            return_value=("Give me a concise pipeline recommendation", "qwen2.5:3b"),
        ), patch(
            "app.services.voice_service._iter_local_reply_deltas",
            return_value=iter(("Start with ", "a clear target profile.")),
        ):
            events = asyncio.run(collect_events())

        self.assertEqual(
            [event["type"] for event in events],
            ["delta", "delta", "done"],
        )
        self.assertEqual(
            "".join(event.get("text", "") for event in events),
            "Start with a clear target profile.",
        )

    def test_real_estate_website_request_becomes_a_mission_control_outcome(self):
        async def collect_events():
            return [
                json.loads(event)
                async for event in stream_local_voice_reply(
                    "Start finding real estate businesses in the United States that need a website"
                )
            ]

        events = asyncio.run(collect_events())

        self.assertEqual(events[0]["type"], "delta")
        self.assertIn("creating this business-discovery mission", events[0]["text"])
        action = events[-1]["action"]
        self.assertEqual(action["type"], "create_mission")
        self.assertIn("real estate", action["outcome"].lower())
        self.assertEqual(action["priority"], "high")

    def test_read_tools_return_real_records_and_reject_other_actions(self):
        connection = database.get_connection()
        try:
            with connection:
                connection.execute("INSERT INTO companies (name) VALUES ('Nova Tek')")
        finally:
            connection.close()
        result = run_read_tool("search_companies", {"query": "Nova"})
        self.assertEqual(result["matches"][0]["name"], "Nova Tek")
        self.assertEqual(result["scope"], "local pipeline only")
        self.assertIn("error", run_read_tool("send_email", {"recipient": "test@example.com"}))
        self.assertIn("error", run_read_tool("search_companies", {"query": "", "extra": 1}))

    def test_local_model_tool_loop_sends_actual_result_back(self):
        class Response:
            def __init__(self, messages):
                self.messages = messages
            def __enter__(self):
                return iter(json.dumps(message).encode() + b"\n" for message in self.messages)
            def __exit__(self, *_args):
                return False

        requests = []
        def fake_urlopen(request, **_kwargs):
            body = json.loads(request.data)
            requests.append(body)
            if len(requests) == 1:
                return Response([{"message": {"tool_calls": [{"function": {
                    "name": "search_companies", "arguments": {"query": "Nova"}}}]}, "done": True}])
            return Response([{"message": {"content": "No matches in the local pipeline."}, "done": True}])

        with patch("app.services.voice_service.urllib.request.urlopen", side_effect=fake_urlopen):
            reply = "".join(_iter_local_reply_deltas("Look up Nova", "test-model"))
        self.assertEqual(reply, "No matches in the local pipeline.")
        self.assertEqual(len(requests), 2)
        tool_message = requests[1]["messages"][-1]
        self.assertEqual(tool_message["role"], "tool")
        self.assertEqual(json.loads(tool_message["content"])["matches"], [])

    def test_interrupted_model_response_is_not_reported_as_complete(self):
        class Response:
            def __enter__(self):
                return iter([b'{"message":{"content":"partial"},"done":false}\n'])
            def __exit__(self, *_args):
                return False
        with patch("app.services.voice_service.urllib.request.urlopen", return_value=Response()):
            with self.assertRaises(VoiceServiceError):
                list(_iter_local_reply_deltas("Hello", "test-model"))

    def test_model_length_limit_does_not_report_complete(self):
        class Response:
            def __enter__(self):
                return iter([b'{"message":{"content":"partial"},"done":true,"done_reason":"length"}\n'])
            def __exit__(self, *_args):
                return False
        with patch("app.services.voice_service.urllib.request.urlopen", return_value=Response()):
            with self.assertRaises(VoiceServiceError):
                list(_iter_local_reply_deltas("Hello", "test-model"))

    def test_explicit_system_commands_only_prepare_an_approval(self):
        cases = {
            "Open Notepad": {"kind": "open_app", "app_name": "notepad"},
            "Calculator kholo": {"kind": "open_app", "app_name": "calculator"},
            "List files in Documents/Harvey": {"kind": "list_folder", "relative_path": "Harvey"},
            "Harvey folder ki files dikhao": {"kind": "list_folder", "relative_path": "Harvey"},
            "Open https://example.com": {"kind": "open_website", "url": "https://example.com"},
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                action = _direct_system_request(text)["action"]
                self.assertEqual(action, {"type": "prepare_system_action", **expected})
        for text in ("Don't open Notepad", "open notepad and delete files", "send an email"):
            self.assertIsNone(_direct_system_request(text))


if __name__ == "__main__":
    unittest.main(verbosity=2)
