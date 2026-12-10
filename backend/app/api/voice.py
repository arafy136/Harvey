"""Authenticated setup and WebRTC session relay for Harvey AI Voice."""

import asyncio

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import StreamingResponse

from app.core.access import Permission, role_has_permission
from app.core.permissions import require_permission
from app.schemas.voice import (
    ElevenLabsConfigurationRequest,
    ElevenLabsSpeechRequest,
    GeminiConfigurationRequest,
    LocalVoiceChatRequest,
    LocalVoiceConfigurationRequest,
    VoiceConfigurationRequest,
)
from app.services.auth_service import SessionPrincipal
from app.services.windows_transcription import transcribe_windows
from app.services.voice_service import (
    VoiceServiceError,
    configure_local_voice,
    configure_voice_ai,
    create_local_voice_reply,
    create_realtime_sdp_answer,
    get_voice_status,
    stream_local_voice_reply,
    validate_local_voice_request,
)


router = APIRouter(prefix="/api/voice", tags=["AI voice"])


@router.post("/gemini-transcribe")
async def gemini_transcribe(
    request: Request,
    _: SessionPrincipal = Depends(require_permission(Permission.READ_BUSINESS_DATA)),
) -> dict:
    from app.services.gemini_transcription import MAX_AUDIO_BYTES, transcribe
    from app.services.voice_service import selected_voice_provider
    if selected_voice_provider() != "gemini":
        raise HTTPException(status_code=422, detail="Select Gemini before using Gemini transcription.")
    chunks = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > MAX_AUDIO_BYTES:
            raise HTTPException(status_code=413, detail="Recording is too large.")
        chunks.append(chunk)
    try:
        text = await asyncio.to_thread(transcribe, b"".join(chunks), request.headers.get("content-type", ""))
        return {"text": text}
    except VoiceServiceError as error:
        raise HTTPException(status_code=422, detail=str(error)) from None


@router.post("/windows-transcribe")
async def windows_transcribe(
    request: Request,
    _: SessionPrincipal = Depends(require_permission(Permission.READ_BUSINESS_DATA)),
) -> dict:
    try:
        return {"text": await transcribe_windows(request)}
    except Exception:
        raise HTTPException(status_code=422, detail="Windows speech recognition could not access the microphone. Check Windows microphone access and the default input device.") from None


@router.get("/status")
def voice_status(
    _: SessionPrincipal = Depends(require_permission(Permission.READ_BUSINESS_DATA)),
) -> dict:
    """Return safe setup status; an API key is never returned."""

    return get_voice_status()


@router.put("/configuration")
def configure_voice(
    payload: VoiceConfigurationRequest,
    _: SessionPrincipal = Depends(require_permission(Permission.MANAGE_INTEGRATIONS)),
) -> dict:
    """Save the administrator's API key in the local credential vault."""

    try:
        return configure_voice_ai(
            api_key=payload.api_key.get_secret_value(),
            model=payload.model,
            voice=payload.voice,
        )
    except VoiceServiceError as error:
        raise HTTPException(status_code=422, detail=str(error)) from None


@router.get("/elevenlabs-status")
def elevenlabs_status(_: SessionPrincipal = Depends(require_permission(Permission.READ_BUSINESS_DATA))) -> dict:
    from app.services.elevenlabs_service import configured, VOICE_ID
    return {"configured": configured(), "voice_id": VOICE_ID}


@router.put("/elevenlabs-configuration")
def elevenlabs_configuration(payload: ElevenLabsConfigurationRequest, _: SessionPrincipal = Depends(require_permission(Permission.MANAGE_INTEGRATIONS))) -> dict:
    from app.services.elevenlabs_service import save_key, VOICE_ID
    try:
        save_key(payload.api_key.get_secret_value())
        return {"configured": True, "voice_id": VOICE_ID}
    except VoiceServiceError as error:
        raise HTTPException(status_code=422, detail=str(error)) from None


@router.post("/elevenlabs-speech")
async def elevenlabs_speech(payload: ElevenLabsSpeechRequest, _: SessionPrincipal = Depends(require_permission(Permission.READ_BUSINESS_DATA))) -> Response:
    from app.services.elevenlabs_service import speak
    try:
        audio = await asyncio.to_thread(speak, payload.text, payload.voice_id)
        return Response(content=audio, media_type="audio/mpeg", headers={"Cache-Control": "no-store"})
    except VoiceServiceError as error:
        raise HTTPException(status_code=422, detail=str(error)) from None


@router.put("/gemini-configuration")
def configure_gemini_provider(
    payload: GeminiConfigurationRequest,
    _: SessionPrincipal = Depends(require_permission(Permission.MANAGE_INTEGRATIONS)),
) -> dict:
    from app.services.gemini_service import save_key
    from app.services.voice_service import select_voice_provider
    try:
        save_key(payload.api_key.get_secret_value())
        select_voice_provider("gemini")
        return get_voice_status()
    except VoiceServiceError as error:
        raise HTTPException(status_code=422, detail=str(error)) from None


@router.put("/local-configuration")
def configure_local_voice_provider(
    payload: LocalVoiceConfigurationRequest,
    _: SessionPrincipal = Depends(require_permission(Permission.MANAGE_INTEGRATIONS)),
) -> dict:
    """Choose Harvey's key-free, local model preference."""

    try:
        return configure_local_voice(model=payload.model)
    except VoiceServiceError as error:
        raise HTTPException(status_code=422, detail=str(error)) from None


@router.post("/local-chat")
async def local_voice_chat(
    payload: LocalVoiceChatRequest,
    principal: SessionPrincipal = Depends(require_permission(Permission.READ_BUSINESS_DATA)),
) -> dict:
    """Have the local model respond without sending the turn to a cloud provider."""

    try:
        return await create_local_voice_reply(payload.message, role_has_permission(principal.user.role, Permission.MANAGE_INTEGRATIONS))
    except VoiceServiceError as error:
        raise HTTPException(status_code=422, detail=str(error)) from None


@router.post("/local-chat-stream")
async def local_voice_chat_stream(
    payload: LocalVoiceChatRequest,
    principal: SessionPrincipal = Depends(require_permission(Permission.READ_BUSINESS_DATA)),
) -> StreamingResponse:
    """Stream local AI text immediately instead of waiting for a complete reply."""

    try:
        validate_local_voice_request(payload.message, role_has_permission(principal.user.role, Permission.MANAGE_INTEGRATIONS))
    except VoiceServiceError as error:
        raise HTTPException(status_code=422, detail=str(error)) from None
    return StreamingResponse(
        stream_local_voice_reply(payload.message, role_has_permission(principal.user.role, Permission.MANAGE_INTEGRATIONS)),
        media_type="application/x-ndjson",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


@router.post("/realtime-session")
async def create_voice_session(
    request: Request,
    principal: SessionPrincipal = Depends(require_permission(Permission.READ_BUSINESS_DATA)),
) -> Response:
    """Exchange a local browser SDP offer for OpenAI's SDP answer."""

    try:
        sdp_answer = await create_realtime_sdp_answer(
            await request.body(), principal.user.id
        )
    except VoiceServiceError as error:
        raise HTTPException(status_code=422, detail=str(error)) from None
    return Response(
        content=sdp_answer,
        media_type="application/sdp",
        headers={"Cache-Control": "no-store"},
    )
