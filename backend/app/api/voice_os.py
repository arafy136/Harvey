"""Local voice commands: speech-to-text, instant commands and the local brain, all on this PC."""
import json
import threading

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from app.core.access import Permission
from app.core.permissions import require_permission
from app.services import local_stt, voice_commands
from app.services.auth_service import SessionPrincipal

router = APIRouter(prefix="/api/voice-os", tags=["voice"])
READ = Depends(require_permission(Permission.READ_BUSINESS_DATA))
OPERATE = Depends(require_permission(Permission.OPERATE_BUSINESS_DATA))
MANAGE = Depends(require_permission(Permission.MANAGE_INTEGRATIONS))
MAX_AUDIO_BYTES = local_stt.SAMPLE_RATE * local_stt.MAX_SECONDS * 4
_downloads = {}


class SettingsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    stt_model: str | None = Field(default=None, max_length=40)
    brain: str | None = Field(default=None, max_length=40)
    language: str | None = Field(default=None, max_length=8)
    hands_free: bool | None = None
    speak_replies: bool | None = None
    voice_name: str | None = Field(default=None, max_length=120)


class CommandIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=2000)


def _stream(events):
    def lines():
        for event in events:
            yield json.dumps(event, ensure_ascii=False) + "\n"
    return StreamingResponse(lines(), media_type="application/x-ndjson",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


@router.get("/status")
def voice_status(_: SessionPrincipal = READ) -> dict:
    return {**voice_commands.status(), "downloads": dict(_downloads)}


@router.put("/settings")
def voice_settings(payload: SettingsIn, _: SessionPrincipal = MANAGE) -> dict:
    try:
        current = voice_commands.update_settings(payload.model_dump(exclude_none=True))
    except voice_commands.VoiceError as error:
        raise HTTPException(status_code=422, detail=str(error)) from None
    voice_commands.warm_up()
    return current


@router.post("/warm-up")
def voice_warm_up(_: SessionPrincipal = READ) -> dict:
    voice_commands.warm_up()
    return {"ok": True}


@router.post("/download")
def download_model(name: str = Query(max_length=40), _: SessionPrincipal = MANAGE) -> dict:
    if name not in local_stt.KNOWN_MODELS:
        raise HTTPException(status_code=422, detail="Choose one of the listed speech models.")
    if _downloads.get(name, "").startswith("Downloading"):
        return {"status": _downloads[name]}

    def run():
        try:
            local_stt.download(name, progress=lambda text: _downloads.__setitem__(name, text))
            _downloads[name] = "Ready"
        except Exception as error:
            _downloads[name] = f"Failed: {error}"[:300]
    _downloads[name] = "Downloading…"
    threading.Thread(target=run, name=f"download-{name}", daemon=True).start()
    return {"status": _downloads[name]}


@router.post("/command")
def voice_command(payload: CommandIn, principal: SessionPrincipal = OPERATE):
    return _stream(voice_commands.handle(payload.text.strip(), principal.user.id))


@router.post("/listen")
async def voice_listen(request: Request, wake: bool = Query(default=False),
                       principal: SessionPrincipal = OPERATE):
    """Body: 16 kHz mono float32 little-endian samples. Transcribed here on this PC, then handled."""
    voice_commands.mark_active()          # background agents hold their AI calls while the owner talks
    audio = await request.body()
    if not audio or len(audio) > MAX_AUDIO_BYTES:
        raise HTTPException(status_code=422, detail="Send between a fraction of a second and 30 seconds of audio.")
    current = voice_commands.settings()
    try:
        heard = await run_in_threadpool(local_stt.transcribe_pcm, audio, language=current["language"],
                                        name=current["stt_model"])
    except local_stt.SpeechError as error:
        raise HTTPException(status_code=422, detail=str(error)) from None
    text = heard["text"].strip()
    if not text:
        return _stream(iter([{"type": "transcript", "text": "", "seconds": heard["seconds"]}, {"type": "done"}]))
    return _stream(voice_commands.handle(text, principal.user.id, require_wake=wake,
                                         transcript_meta={"seconds": heard["seconds"], "language": heard["language"]}))
