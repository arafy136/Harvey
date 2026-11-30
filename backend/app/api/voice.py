"""Authenticated setup and WebRTC session relay for Harvey AI Voice."""

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import StreamingResponse

from app.core.access import Permission
from app.core.permissions import require_permission
from app.schemas.voice import (
    LocalVoiceChatRequest,
    LocalVoiceConfigurationRequest,
    VoiceConfigurationRequest,
)
from app.services.auth_service import SessionPrincipal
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
    _: SessionPrincipal = Depends(require_permission(Permission.READ_BUSINESS_DATA)),
) -> dict:
    """Have the local model respond without sending the turn to a cloud provider."""

    try:
        return await create_local_voice_reply(payload.message)
    except VoiceServiceError as error:
        raise HTTPException(status_code=422, detail=str(error)) from None


@router.post("/local-chat-stream")
async def local_voice_chat_stream(
    payload: LocalVoiceChatRequest,
    _: SessionPrincipal = Depends(require_permission(Permission.READ_BUSINESS_DATA)),
) -> StreamingResponse:
    """Stream local AI text immediately instead of waiting for a complete reply."""

    try:
        validate_local_voice_request(payload.message)
    except VoiceServiceError as error:
        raise HTTPException(status_code=422, detail=str(error)) from None
    return StreamingResponse(
        stream_local_voice_reply(payload.message),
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
