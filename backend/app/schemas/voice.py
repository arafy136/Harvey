"""Request models for Harvey's local AI voice configuration."""

from typing import Literal

from pydantic import BaseModel, SecretStr


class VoiceConfigurationRequest(BaseModel):
    """An administrator-supplied API key that is never persisted in SQLite."""

    api_key: SecretStr
    model: Literal["gpt-realtime-2.1"] = "gpt-realtime-2.1"
    voice: Literal["marin", "cedar"] = "marin"


class LocalVoiceConfigurationRequest(BaseModel):
    """The free local model choice; no credential is required."""

    model: Literal["qwen2.5:3b", "qwen3.5:4b"] = "qwen2.5:3b"


class GeminiConfigurationRequest(BaseModel):
    api_key: SecretStr


class ElevenLabsConfigurationRequest(BaseModel):
    api_key: SecretStr


class ElevenLabsSpeechRequest(BaseModel):
    text: str
    voice_id: Literal["UgBBYS2sOqTuMpoF3BR0", "JBFqnCBsd6RMkjVDRZzb"] = "UgBBYS2sOqTuMpoF3BR0"


class LocalVoiceChatRequest(BaseModel):
    """A single bounded user turn for the local Harvey assistant."""

    message: str
