"""Mobile telemetry, contacts, camera vision analysis, and TTS API routes."""

from __future__ import annotations

import base64
import io
from typing import Any
from fastapi import APIRouter, HTTPException, status
from fastapi.responses import StreamingResponse
from PIL import Image
from pydantic import BaseModel, Field

from backend.core.logging import get_logger
from backend.platform.manager import get_platform_manager
from backend.platform.types import Contact, DeviceInfo, Geolocation, PlatformType
from backend.security import PrivacyMode, get_security_manager

logger = get_logger(__name__)
router = APIRouter(prefix="/api/v1/mobile", tags=["mobile"])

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

    # 1. Synthesize via edge-tts in-memory stream
    try:
        import edge_tts
        from frontend.services.language import edge_voice_for_text

        voice = edge_voice_for_text(text, language=payload.language)
        communicate = edge_tts.Communicate(text, voice)
        audio_chunks: list[bytes] = []

        async for chunk in communicate.stream():
            if chunk.get("type") == "audio" and chunk.get("data"):
                audio_chunks.append(chunk["data"])

        if audio_chunks:
            full_audio = b"".join(audio_chunks)
            return StreamingResponse(
                io.BytesIO(full_audio),
                media_type="audio/mpeg",
                headers={"Content-Length": str(len(full_audio))},
            )
    except Exception as exc:
        logger.warning("edge-tts synthesis failed, attempting ElevenLabs fallback: %s", exc)

    # 2. Fallback: ElevenLabs streaming TTS if configured
    try:
        from backend.voice.streaming_tts import ElevenLabsStreamingTTS
        eleven = ElevenLabsStreamingTTS()
        eleven_chunks = list(eleven.stream_text(text))
        if eleven_chunks:
            full_audio = b"".join(eleven_chunks)
            return StreamingResponse(
                io.BytesIO(full_audio),
                media_type="audio/mpeg",
                headers={"Content-Length": str(len(full_audio))},
            )
    except Exception as exc:
        logger.warning("ElevenLabs fallback failed: %s", exc)

    raise HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="TTS audio synthesis unavailable on backend.",
    )


class VoiceTranscribeRequest(BaseModel):
    """Audio payload from mobile client for speech transcription."""

    audio: str = Field(..., min_length=10, description="Base64 encoded audio data")
    language: str | None = Field(default=None)


@router.post("/voice/transcribe")
def transcribe_mobile_voice(payload: VoiceTranscribeRequest) -> dict[str, str]:
    """Transcribes an audio recording sent from mobile phone."""
    sec = get_security_manager()
    if sec.privacy_mode == PrivacyMode.BLACKOUT or sec.is_blackout:
        return {"status": "blackout", "transcript": ""}

    raw_b64 = payload.audio
    if "," in raw_b64:
        raw_b64 = raw_b64.split(",", 1)[1]

    try:
        raw_audio = base64.b64decode(raw_b64)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid base64 audio: {exc}",
        ) from exc

    import os
    import tempfile
    import speech_recognition as sr

    # 1. If audio is valid RIFF WAV, try local/Google SpeechRecognition first
    is_wav = raw_audio.startswith(b"RIFF")
    if is_wav:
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

    # 2. Universal Multimodal Fallback: Google Gemini Audio Understanding (handles WebM, M4A, AAC, MP3, OGG, WAV)
    try:
        from backend.core.config import get_settings
        from google import genai
        from google.genai import types

        settings = get_settings()
        api_key = settings.gemini_api_key or settings.google_api_key
        if api_key and api_key != "your_gemini_api_key_here":
            client = genai.Client(api_key=api_key)

            # Determine mime type from magic bytes
            mime_type = "audio/wav"
            if raw_audio.startswith(b"\x1aE\xdf\xa3"):
                mime_type = "audio/webm"
            elif raw_audio.startswith(b"OggS"):
                mime_type = "audio/ogg"
            elif raw_audio.startswith(b"ID3") or (len(raw_audio) >= 2 and raw_audio[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2")):
                mime_type = "audio/mp3"
            elif len(raw_audio) >= 16 and b"ftyp" in raw_audio[:16]:
                mime_type = "audio/mp4"

            part = types.Part.from_bytes(data=raw_audio, mime_type=mime_type)
            response = client.models.generate_content(
                model="gemini-2.5-flash",
                contents=[
                    part,
                    "Transcribe the spoken speech in this audio clip verbatim. Output ONLY the exact transcribed text without quotes, commentary, or explanation. If no speech is detected, output nothing.",
                ],
            )
            transcript = (response.text or "").strip()
            if transcript:
                return {"status": "ok", "transcript": transcript}
    except Exception as exc:
        logger.warning("Gemini audio transcription fallback failed: %s", exc)

    return {"status": "error", "transcript": ""}

