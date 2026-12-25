"""Desktop voice pipeline control, lease heartbeat, and status HTTP routes."""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field

from backend.security import (
    AuthContext,
    PrivacyBlackoutError,
    rate_limit_dependency,
    require_api_auth,
)
from backend.voice.desktop_voice_session import get_desktop_voice_controller

router = APIRouter(
    prefix="/api/v1/voice",
    tags=["voice"],
    dependencies=[
        Depends(require_api_auth),
        Depends(
            rate_limit_dependency(
                "voice",
                setting_attr="rate_limit_mobile_per_minute",
                default_limit=120,
                window_seconds=60.0,
            )
        ),
    ],
)


class VoiceStartRequest(BaseModel):
    """Session & client ownership metadata for starting desktop microphone listening."""

    session_id: str | None = Field(default=None, max_length=128)
    client_id: str | None = Field(default=None, max_length=128)


class VoiceClientRequest(BaseModel):
    """Client ownership metadata for pause/stop/heartbeat operations."""

    client_id: str | None = Field(default=None, max_length=128)
    force: bool = False


class VoiceSpeakRequest(BaseModel):
    """Payload to speak an assistant reply via the desktop voice engine."""

    text: str = Field(..., min_length=1, max_length=4000)
    language: str | None = Field(default=None, max_length=32)


class VoiceWakeWordRequest(BaseModel):
    """Toggle 'Hey Luck' wake-word gating."""

    enabled: bool


class VoiceStatusResponse(BaseModel):
    """Observable desktop voice controller state."""

    active: bool
    paused: bool
    mic_capturing: bool = False
    state: str
    message: str
    session_id: str | None = None
    owner_client_id: str | None = None
    voice_session_id: str | None = None
    seq: int = 0
    audio_level: float = 0.0
    wake_word_enabled: bool = False
    awake: bool = True
    last_error: str | None = None


@router.get("/status", response_model=VoiceStatusResponse)
def voice_status(_auth: AuthContext = Depends(require_api_auth)) -> VoiceStatusResponse:
    """Return current desktop voice controller state."""
    return VoiceStatusResponse(**get_desktop_voice_controller().get_status())


@router.post("/start", response_model=VoiceStatusResponse)
def start_voice(
    payload: VoiceStartRequest | None = None,
    _auth: AuthContext = Depends(require_api_auth),
) -> VoiceStatusResponse:
    """Start or wake full-duplex desktop microphone listening."""
    try:
        sid = payload.session_id if payload else None
        cid = payload.client_id if payload else None
        return VoiceStatusResponse(
            **get_desktop_voice_controller().start(session_id=sid, client_id=cid)
        )
    except PrivacyBlackoutError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc


@router.post("/heartbeat", response_model=VoiceStatusResponse)
def heartbeat_voice(
    payload: VoiceClientRequest | None = None,
    _auth: AuthContext = Depends(require_api_auth),
) -> VoiceStatusResponse:
    """Refresh active voice session lease while frontend window remains open."""
    cid = payload.client_id if payload else None
    return VoiceStatusResponse(**get_desktop_voice_controller().heartbeat(client_id=cid))


@router.post("/pause", response_model=VoiceStatusResponse)
def pause_voice(
    payload: VoiceClientRequest | None = None,
    _auth: AuthContext = Depends(require_api_auth),
) -> VoiceStatusResponse:
    """Pause/sleep desktop microphone listening and release active capture stream."""
    cid = payload.client_id if payload else None
    return VoiceStatusResponse(**get_desktop_voice_controller().pause(client_id=cid))


@router.post("/stop", response_model=VoiceStatusResponse)
async def stop_voice(
    request: Request,
    _auth: AuthContext = Depends(require_api_auth),
) -> VoiceStatusResponse:
    """Stop desktop voice loop and release audio hardware without stopping backend."""
    cid: str | None = None
    force = False
    try:
        raw = await request.body()
        if raw:
            data: Any = json.loads(raw.decode("utf-8"))
            if isinstance(data, dict):
                cid = data.get("client_id")
                force = bool(data.get("force", False))
    except Exception:
        pass
    return VoiceStatusResponse(**get_desktop_voice_controller().stop(client_id=cid, force=force))


@router.post("/interrupt", response_model=VoiceStatusResponse)
def interrupt_voice(_auth: AuthContext = Depends(require_api_auth)) -> VoiceStatusResponse:
    """Interrupt active TTS playback (barge-in)."""
    return VoiceStatusResponse(**get_desktop_voice_controller().interrupt())


@router.post("/wake-word", response_model=VoiceStatusResponse)
def set_wake_word(
    payload: VoiceWakeWordRequest,
    _auth: AuthContext = Depends(require_api_auth),
) -> VoiceStatusResponse:
    """Enable or disable 'Hey Luck' wake-word gating."""
    return VoiceStatusResponse(
        **get_desktop_voice_controller().set_wake_word_enabled(payload.enabled)
    )


@router.post("/speak", response_model=VoiceStatusResponse)
def speak_voice(
    payload: VoiceSpeakRequest,
    _auth: AuthContext = Depends(require_api_auth),
) -> VoiceStatusResponse:
    """Speak text on PC speakers using TTSService / ElevenLabs."""
    try:
        return VoiceStatusResponse(
            **get_desktop_voice_controller().speak(payload.text, language=payload.language, bg=True)
        )
    except PrivacyBlackoutError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
