"""Optional ElevenLabs speech output using the local credential vault."""
import json
import urllib.error
import urllib.request
import keyring
from app.services.voice_service import VoiceServiceError, _safe_api_key
from app.core import focus

SERVICE = "Harvey ElevenLabs Voice"
ACCOUNT = "api-key"
VOICE_ID = "UgBBYS2sOqTuMpoF3BR0"
FREE_VOICE_ID = "JBFqnCBsd6RMkjVDRZzb"
ALLOWED_VOICES = {VOICE_ID, FREE_VOICE_ID}
MODEL = "eleven_flash_v2_5"


def save_key(key):
    key = _safe_api_key(key)
    try:
        keyring.set_password(SERVICE, ACCOUNT, key)
    except Exception:
        raise VoiceServiceError("Could not save the ElevenLabs key in Windows Credential Manager.") from None


def configured():
    try:
        return bool(focus.secret(SERVICE, ACCOUNT))
    except Exception:
        return False


def speak(text, voice_id=VOICE_ID):
    if voice_id not in ALLOWED_VOICES:
        raise VoiceServiceError("This voice is not supported.")
    if not isinstance(text, str) or not text.strip() or len(text) > 1500:
        raise VoiceServiceError("Speech text must contain between 1 and 1500 characters.")
    try:
        key = focus.secret(SERVICE, ACCOUNT)
    except Exception:
        key = None
    if not key:
        raise VoiceServiceError("Connect ElevenLabs before selecting its voice.")
    req = urllib.request.Request(
        f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}",
        data=json.dumps({"text": text, "model_id": MODEL}).encode(), method="POST",
        headers={"xi-api-key": key, "Content-Type": "application/json", "Accept": "audio/mpeg"},
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as response:
            audio = response.read(8 * 1024 * 1024 + 1)
        if not audio or len(audio) > 8 * 1024 * 1024:
            raise VoiceServiceError("ElevenLabs returned an invalid audio response.")
        return audio
    except urllib.error.HTTPError as error:
        if error.code in (401, 403, 404):
            raise VoiceServiceError("ElevenLabs rejected the key or this voice is unavailable for your account or plan.") from None
        if error.code == 402:
            raise VoiceServiceError("This voice may require a paid ElevenLabs plan. Select the free built-in voice and try again.") from None
        if error.code == 429:
            raise VoiceServiceError("ElevenLabs usage limit reached. Try later or use the computer voice.") from None
        raise VoiceServiceError("ElevenLabs could not generate speech. Check your plan and try again.") from None
    except (urllib.error.URLError, TimeoutError):
        raise VoiceServiceError("Could not reach ElevenLabs. Check your connection.") from None
