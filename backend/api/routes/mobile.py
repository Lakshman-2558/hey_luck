"""Mobile telemetry, contacts, camera vision analysis, and TTS API routes."""

from __future__ import annotations

import base64
import io
from typing import Any
from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse
from PIL import Image
from pydantic import BaseModel, Field

from backend.core.logging import get_logger
from backend.platform.manager import get_platform_manager
from backend.platform.types import Contact, DeviceInfo, Geolocation, PlatformType
from backend.security import PrivacyMode, get_security_manager, rate_limit_dependency, require_api_auth

logger = get_logger(__name__)
router = APIRouter(
    prefix="/api/v1/mobile",
    tags=["mobile"],
    dependencies=[
        Depends(require_api_auth),
        Depends(
            rate_limit_dependency(
                "mobile",
                setting_attr="rate_limit_mobile_per_minute",
                default_limit=120,
                window_seconds=60.0,
            )
        ),
    ],
)

MAX_FRAME_BYTES = 2 * 1024 * 1024  # 2 MB max per camera frame


class TelemetryRequest(BaseModel):
    """Client device telemetry payload."""

    battery_level: float | None = Field(default=None, ge=0.0, le=1.0)
    is_charging: bool | None = None
    network_type: str = "wifi"
    location: Geolocation | None = None
    os_name: str | None = None
    os_version: str | None = None
    device_model: str | None = None


class ContactsRequest(BaseModel):
    """Batch contact sync/upload payload from mobile client."""

    contacts: list[Contact] = Field(..., max_length=5000)


class CameraAnalyzeRequest(BaseModel):
    """Incoming frame from mobile camera for in-memory visual scene understanding."""

    frame: str = Field(..., min_length=10, description="Base64 encoded JPEG/PNG frame")
    prompt: str | None = Field(
        default="Analyze this image and describe what you see, including key objects and text.",
        max_length=1000,
    )


class CameraAnalyzeResponse(BaseModel):
    """Structured response from vision service analysis."""

    status: str
    description: str
    elements: list[dict[str, Any]] = Field(default_factory=list)
    ocr_text: str = ""


class MobileTTSRequest(BaseModel):
    """Request speech synthesis for mobile playback."""

    text: str = Field(..., min_length=1, max_length=2000)
    language: str | None = Field(default=None)


@router.post("/telemetry")
def ingest_telemetry(payload: TelemetryRequest) -> dict[str, str]:
    """Ingests mobile client status, battery, and location updates."""
    sec = get_security_manager()
    if sec.privacy_mode == PrivacyMode.BLACKOUT:
        return {"status": "dropped_blackout"}

    pm = get_platform_manager()
    mobile = pm.get_mobile_capabilities()
    if not mobile:
        if pm.platform_type != PlatformType.MOBILE:
            return {"status": "ignored_non_mobile"}
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Mobile capabilities not initialized.",
        )

    if payload.location:
        mobile.update_location(payload.location)

    curr_info = mobile.get_device_info()
    if payload.battery_level is not None:
        curr_info.battery_level = payload.battery_level
    if payload.is_charging is not None:
        curr_info.is_charging = payload.is_charging
    if payload.network_type:
        curr_info.network_type = payload.network_type
    if payload.os_name:
        curr_info.os_name = payload.os_name
    if payload.os_version:
        curr_info.os_version = payload.os_version
    if payload.device_model:
        curr_info.device_model = payload.device_model

    mobile.update_device_info(curr_info)
    return {"status": "ok"}


@router.post("/contacts")
def ingest_contacts(payload: ContactsRequest) -> dict[str, Any]:
    """Ingests mobile address book contacts."""
    sec = get_security_manager()
    if sec.privacy_mode == PrivacyMode.BLACKOUT:
        return {"status": "dropped_blackout", "count": 0}

    pm = get_platform_manager()
    mobile = pm.get_mobile_capabilities()
    if not mobile:
        if pm.platform_type != PlatformType.MOBILE:
            return {"status": "ignored_non_mobile", "count": 0}
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Mobile capabilities not initialized.",
        )

    mobile.update_contacts(payload.contacts)
    logger.info("Updated %d contacts from mobile client.", len(payload.contacts))
    return {"status": "ok", "count": len(payload.contacts)}


@router.post("/camera/analyze", response_model=CameraAnalyzeResponse)
def analyze_camera_frame(payload: CameraAnalyzeRequest) -> CameraAnalyzeResponse:
    """Analyze a single in-memory frame captured by the mobile camera (Rule 12 & Rule 16).

    Flow: Phone Camera -> In-memory Canvas -> Base64 -> VisionService / AIProvider -> Result.
    Never writes raw image to disk; immediately discards raw bytes after analysis.
    """
    sec = get_security_manager()
    if sec.privacy_mode == PrivacyMode.BLACKOUT or sec.is_blackout:
        return CameraAnalyzeResponse(
            status="blackout",
            description="Camera observation is disabled in BLACKOUT privacy mode.",
            elements=[],
            ocr_text="",
        )

    # 1. Base64 decode and size boundary check
    raw_b64 = payload.frame
    if "," in raw_b64:
        raw_b64 = raw_b64.split(",", 1)[1]

    try:
        raw_bytes = base64.b64decode(raw_b64)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid base64 image data: {exc}",
        ) from exc

    if len(raw_bytes) > MAX_FRAME_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"Frame size ({len(raw_bytes)} bytes) exceeds the 2MB limit.",
        )

    if not raw_bytes:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Empty image payload received.",
        )

    # 2. In-memory validation with PIL (Rule 12: Never write to disk)
    try:
        img = Image.open(io.BytesIO(raw_bytes))
        img.verify()
        img = Image.open(io.BytesIO(raw_bytes))
        img.load()
        if img.width <= 0 or img.height <= 0:
            raise ValueError("Invalid image dimensions.")
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Corrupted or unsupported image format: {exc}",
        ) from exc

    # 3. Process frame through existing VisionService / VisionAnalyzer (Camera-specific path)
    prompt = payload.prompt or "Analyze this image and describe what you see."
    description = ""
    elements: list[dict[str, Any]] = []
    ocr_text = ""
    ocr_success = False

    try:
        from backend.ai import get_ai_manager
        from backend.vision.analyzer import VisionAnalyzer
        from backend.vision.models import Screenshot
        from backend.vision.ocr import CompositeOCREngine
        from backend.tools.execution_context import ExecutionContext

        ai_manager = get_ai_manager()
        analyzer = VisionAnalyzer(provider=ai_manager)

        # Temporary in-memory representation
        temp_screenshot = Screenshot(
            image_bytes=raw_bytes,
            width=img.width,
            height=img.height,
        )

        analysis = analyzer.analyze_camera_frame(temp_screenshot, prompt=prompt)
        description = analysis.description or ""
        elements = [
            {
                "element_type": el.element_type.value if hasattr(el.element_type, "value") else str(el.element_type),
                "label": el.label,
                "confidence": el.confidence,
            }
            for el in getattr(analysis, "detected_elements", getattr(analysis, "elements", []))
        ]

        # Extract text via CompositeOCREngine (Tesseract -> Windows OCR -> AIProvider -> Fallback)
        try:
            ocr_res = CompositeOCREngine().extract_text(raw_bytes)
            if ocr_res.is_available and ocr_res.text.strip():
                ocr_text = ocr_res.text.strip()
                ocr_success = True
        except Exception as ocr_err:
            logger.debug("OCR extraction in mobile route caught error: %s", ocr_err)

        # Store in volatile RAM in ExecutionContext (Rule 11, 12, 13)
        ExecutionContext.get_instance().set_camera_frame(
            image_bytes=raw_bytes,
            description=description,
            extracted_text=ocr_text,
            ocr_success=ocr_success,
        )

    except Exception as exc:
        logger.warning("Error during mobile camera vision analysis: %s", exc)
        description = f"Scene captured ({img.width}x{img.height} {img.format}), but visual analysis was unavailable."
    finally:
        # Guarantee memory release of local reference
        del raw_bytes

    if not description:
        description = f"Scene captured successfully ({img.width}x{img.height})."

    return CameraAnalyzeResponse(
        status="ok",
        description=description,
        elements=elements,
        ocr_text=ocr_text,
    )


@router.post("/camera/release")
def release_backend_camera() -> dict[str, Any]:
    """Release backend OpenCV camera lock so the integrated UI can open Live Vision preview."""
    try:
        from backend.tools.execution_context import ExecutionContext
        from backend.tools.tools.camera_tools import get_camera_service

        svc = get_camera_service()
        was_active = bool(svc.is_active)
        if was_active:
            svc.stop()
            ExecutionContext.get_instance().set_camera_state(svc.state.value)
        return {"released": was_active, "state": svc.state.value}
    except Exception as exc:  # noqa: BLE001
        logger.debug("Backend camera release notice: %s", exc)
        return {"released": False, "error": str(exc)}


class LiveCameraFrameUpload(BaseModel):
    """Temporary in-memory frame submitted by desktop Live Vision for a pending capture request."""

    request_id: str = Field(..., min_length=4, max_length=128)
    frame: str = Field(..., min_length=10, description="Base64 encoded JPEG/PNG frame")


@router.post("/camera/frame")
def submit_live_camera_frame(payload: LiveCameraFrameUpload) -> dict[str, Any]:
    """Deliver a single temporary in-memory webcam frame to a waiting analyze_camera_frame call."""
    sec = get_security_manager()
    if sec.privacy_mode == PrivacyMode.BLACKOUT or sec.is_blackout:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Camera frame capture is disabled in BLACKOUT mode.",
        )

    b64_data = payload.frame.strip()
    mime = "image/jpeg"
    if "," in b64_data and b64_data.startswith("data:image/"):
        header, b64_data = b64_data.split(",", 1)
        if "png" in header.lower():
            mime = "image/png"

    try:
        raw_bytes = base64.b64decode(b64_data)
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid base64 image.") from exc

    if len(raw_bytes) > MAX_FRAME_BYTES:
        raise HTTPException(status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail="Frame too large.")

    try:
        with Image.open(io.BytesIO(raw_bytes)) as img:
            img.verify()
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid image payload.") from exc

    from backend.tools.tools.camera_tools import deliver_live_camera_frame

    delivered = deliver_live_camera_frame(payload.request_id, raw_bytes, mime_type=mime)
    del raw_bytes
    return {"delivered": delivered, "request_id": payload.request_id}


@router.post("/tts")
async def generate_mobile_tts(payload: MobileTTSRequest):
    """Synthesize speech audio for local playback on mobile phone speaker."""
    sec = get_security_manager()
    if sec.privacy_mode == PrivacyMode.BLACKOUT or sec.is_blackout:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Speech synthesis is disabled in BLACKOUT mode.",
        )

    text = payload.text.strip()
    if not text:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Empty text for speech synthesis.",
        )

    from backend.core.config import get_settings

    settings = get_settings()
    engine = (settings.tts_engine or "edge").strip().lower()

    def _try_gemini() -> tuple[bytes, str] | None:
        from backend.voice.gemini_tts import GeminiTTSService

        return GeminiTTSService().synthesize_bytes(text)

    def _try_elevenlabs() -> tuple[bytes, str] | None:
        from backend.voice.streaming_tts import ElevenLabsStreamingTTS

        eleven = ElevenLabsStreamingTTS()
        chunks = list(eleven.stream_text(text))
        return (b"".join(chunks), "audio/mpeg") if chunks else None

    async def _try_edge() -> tuple[bytes, str] | None:
        import edge_tts
        from frontend.services.language import prepare_text_for_tts

        spoken_text, voice = prepare_text_for_tts(
            text,
            fallback_voice=settings.tts_voice,
            language=payload.language,
        )
        if not spoken_text:
            return None
        communicate = edge_tts.Communicate(spoken_text, voice)
        audio_chunks: list[bytes] = []
        async for chunk in communicate.stream():
            if chunk.get("type") == "audio" and chunk.get("data"):
                audio_chunks.append(chunk["data"])
        return (b"".join(audio_chunks), "audio/mpeg") if audio_chunks else None

    providers: list[str]
    if engine == "gemini":
        providers = ["gemini", "edge", "elevenlabs"]
    elif engine == "elevenlabs":
        providers = ["elevenlabs", "edge"]
    else:
        providers = ["edge", "elevenlabs"]

    for prov in providers:
        try:
            res: tuple[bytes, str] | None = None
            if prov == "gemini":
                res = _try_gemini()
            elif prov == "elevenlabs":
                res = _try_elevenlabs()
            else:
                res = await _try_edge()
            if res and res[0]:
                audio_bytes, media_type = res
                return StreamingResponse(
                    io.BytesIO(audio_bytes),
                    media_type=media_type,
                    headers={"Content-Length": str(len(audio_bytes))},
                )
        except Exception as exc:
            logger.warning("%s mobile TTS failed, trying fallback: %s", prov, exc)

    raise HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="TTS audio synthesis unavailable on backend.",
    )


class VoiceTranscribeRequest(BaseModel):
    """Audio payload from mobile client for speech transcription."""

    audio: str = Field(..., min_length=10, description="Base64 encoded audio data")
    language: str | None = Field(default=None)


def _detect_audio_mime_type(raw_audio: bytes) -> str:
    """Detect common audio container MIME types from magic bytes."""
    if raw_audio.startswith(b"\x1aE\xdf\xa3"):
        return "audio/webm"
    if raw_audio.startswith(b"OggS"):
        return "audio/ogg"
    if raw_audio.startswith(b"ID3") or (len(raw_audio) >= 2 and raw_audio[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2")):
        return "audio/mp3"
    if len(raw_audio) >= 16 and b"ftyp" in raw_audio[:16]:
        return "audio/mp4"
    return "audio/wav"


@router.post("/voice/transcribe")
def transcribe_mobile_voice(payload: VoiceTranscribeRequest) -> dict[str, str]:
    """Transcribes an audio recording sent from mobile phone using provider-agnostic AI routing."""
    sec = get_security_manager()
    if sec.privacy_mode == PrivacyMode.BLACKOUT or sec.is_blackout:
        return {"status": "blackout", "transcript": ""}

    raw_b64 = payload.audio
    if "," in raw_b64:
        raw_b64 = raw_b64.split(",", 1)[1]

    try:
        raw_audio = base64.b64decode(raw_b64, validate=True)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid base64 audio: {exc}",
        ) from exc

    if not raw_audio:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Audio payload cannot be empty.",
        )

    import os
    import tempfile
    import speech_recognition as sr
    from backend.ai import AIProviderError, ProviderUnavailableError, get_ai_manager
    from backend.security.sanitizer import SecretSanitizer
    from backend.security.types import PrivacyBlackoutError

    # 1. If audio is valid RIFF WAV, try SpeechRecognition first
    if raw_audio.startswith(b"RIFF"):
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
            tf.write(raw_audio)
            tmp_name = tf.name

        try:
            recognizer = sr.Recognizer()
            with sr.AudioFile(tmp_name) as source:
                audio_data = recognizer.record(source)
                lang = payload.language or "en-IN"
                transcript = recognizer.recognize_google(audio_data, language=lang)
                if transcript and transcript.strip():
                    return {"status": "ok", "transcript": transcript.strip()}
        except Exception as exc:
            logger.debug("SpeechRecognition WAV parsing did not yield transcript: %s", exc)
        finally:
            try:
                os.remove(tmp_name)
            except Exception:
                pass

    # 2. Provider-Agnostic Multimodal Audio Transcription via AIProviderManager
    mime_type = _detect_audio_mime_type(raw_audio)
    try:
        ai_mgr = get_ai_manager()
        transcript = ai_mgr.transcribe_audio(
            raw_audio,
            mime_type=mime_type,
            language=payload.language,
        )
        cleaned_transcript = (transcript or "").strip()
        if cleaned_transcript:
            return {"status": "ok", "transcript": cleaned_transcript}
        return {"status": "error", "transcript": "", "detail": "No speech detected in audio."}
    except PrivacyBlackoutError:
        return {"status": "blackout", "transcript": ""}
    except (NotImplementedError, ProviderUnavailableError) as exc:
        safe_err = SecretSanitizer.sanitize_text(str(exc))
        logger.warning("Audio transcription unavailable for active provider configuration: %s", safe_err)
        return {"status": "error", "transcript": "", "detail": safe_err}
    except AIProviderError as exc:
        safe_err = SecretSanitizer.sanitize_text(str(exc))
        logger.warning("Provider audio transcription failed: %s", safe_err)
        return {"status": "error", "transcript": "", "detail": safe_err}
    except Exception as exc:
        safe_err = SecretSanitizer.sanitize_text(str(exc))
        logger.warning("Unexpected mobile audio transcription error: %s", safe_err)
        return {"status": "error", "transcript": "", "detail": "Audio transcription failed."}

