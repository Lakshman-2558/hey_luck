"""Camera tools for discovering, starting, stopping, capturing, and analyzing camera video streams.

Integrated with ToolRegistry, ToolExecutor, TaskVerifier, and ExecutionContext.
Adheres strictly to Rule 12 and Rule 14 (Camera Privacy & BLACKOUT).
"""

from __future__ import annotations

import threading
import uuid
from typing import Any

from backend.camera.models import CameraFrame, CameraObservation, CameraState
from backend.camera.service import (
    CameraError,
    CameraPermissionError,
    CameraPrivacyError,
    CameraService,
)
from backend.core.logging import get_logger
from backend.tools.execution_context import ExecutionContext
from backend.tools.task_verifier import TaskVerifier
from backend.tools.tool_schema import PermissionLevel, ToolParameter, ToolResult, ToolSchema

logger = get_logger(__name__)

# Module-level default camera service (can be injected/mocked for testing)
_DEFAULT_CAMERA_SERVICE: CameraService | None = None


def get_camera_service() -> CameraService:
    """Returns or lazily creates the singleton CameraService instance."""
    global _DEFAULT_CAMERA_SERVICE
    if _DEFAULT_CAMERA_SERVICE is None:
        _DEFAULT_CAMERA_SERVICE = CameraService()
    return _DEFAULT_CAMERA_SERVICE


def set_camera_service(service: CameraService | None) -> None:
    """Sets the CameraService instance (used for tests and dependency injection)."""
    global _DEFAULT_CAMERA_SERVICE
    _DEFAULT_CAMERA_SERVICE = service


# In-memory live frame rendezvous for desktop WebView -> backend VisionAnalyzer
_FRAME_REQ_LOCK = threading.Lock()
_PENDING_FRAME_REQUESTS: dict[str, dict[str, Any]] = {}


def request_live_camera_frame(
    *,
    timeout_sec: float = 6.0,
    session_id: str | None = None,
) -> CameraFrame | None:
    """Ask a connected desktop Live Vision UI to capture one temporary in-memory JPEG frame.

    Never persists audio/video/images to disk and respects BLACKOUT privacy mode.
    Returns None immediately if no WebSocket client is connected or request times out.
    """
    from backend.security import get_security_manager

    if get_security_manager().is_blackout:
        return None

    try:
        from backend.api.routes.stream import ACTIVE_QUEUES, broadcast_event_sync

        if not ACTIVE_QUEUES:
            return None
    except Exception:
        return None

    req_id = f"camreq_{uuid.uuid4().hex[:12]}"
    event = threading.Event()
    slot: dict[str, Any] = {"event": event, "bytes": None, "mime": "image/jpeg"}
    with _FRAME_REQ_LOCK:
        _PENDING_FRAME_REQUESTS[req_id] = slot

    try:
        broadcast_event_sync(
            "camera_capture_request",
            {"request_id": req_id, "session_id": session_id},
        )
        if not event.wait(timeout=max(0.5, float(timeout_sec))):
            logger.info("[CAMERA_TOOLS] Timed out waiting %.1fs for live UI frame (req=%s).", timeout_sec, req_id)
            return None
        raw_bytes = slot.get("bytes")
        if not raw_bytes:
            return None
        mime = str(slot.get("mime") or "image/jpeg").lower()
        fmt = "PNG" if "png" in mime else "JPEG"
        img_w, img_h = 0, 0
        try:
            import io
            from PIL import Image

            with Image.open(io.BytesIO(raw_bytes)) as pil_img:
                img_w, img_h = pil_img.size
                if pil_img.format:
                    fmt = pil_img.format.upper()
        except Exception as img_exc:
            logger.warning("[CAMERA_TOOLS] Could not decode live frame dimensions: %s", img_exc)
            return None
        if img_w <= 0 or img_h <= 0:
            return None
        logger.info("[CAMERA_TOOLS] Received live UI frame %dx%d %s (%d bytes, req=%s).", img_w, img_h, fmt, len(raw_bytes), req_id)
        return CameraFrame(
            width=img_w,
            height=img_h,
            format=fmt,
            image_bytes=raw_bytes,
            is_temporary=True,
        )
    finally:
        with _FRAME_REQ_LOCK:
            _PENDING_FRAME_REQUESTS.pop(req_id, None)


def deliver_live_camera_frame(request_id: str, image_bytes: bytes, mime_type: str = "image/jpeg") -> bool:
    """Deliver temporary in-memory JPEG/PNG bytes from the desktop UI to a waiting request."""
    req_id = (request_id or "").strip()
    if not req_id or not image_bytes:
        return False
    with _FRAME_REQ_LOCK:
        slot = _PENDING_FRAME_REQUESTS.get(req_id)
        if slot is None:
            return False
        slot["bytes"] = bytes(image_bytes)
        slot["mime"] = mime_type or "image/jpeg"
        slot["event"].set()
        return True


def _broadcast_camera_state(
    state: str,
    active: bool,
    device: dict[str, Any] | None = None,
    *,
    source: str = "tool",
) -> None:
    """Notify connected desktop/mobile clients about verified camera state changes."""
    try:
        from backend.api.routes.stream import broadcast_event_sync

        broadcast_event_sync(
            "camera_state",
            {
                "state": state,
                "active": bool(active),
                "device": device,
                "source": source,
            },
        )
    except Exception as exc:
        logger.debug("[CAMERA_TOOLS] WebSocket camera_state broadcast skipped: %s", exc)


# -----------------------------------------------------------------------------
# TOOL SCHEMAS
# -----------------------------------------------------------------------------

LIST_CAMERAS_SCHEMA = ToolSchema(
    name="list_cameras",
    description="Enumerates all available physical and virtual camera devices.",
    parameters=[],
    permission_level=PermissionLevel.LOW_RISK,
)

START_CAMERA_SCHEMA = ToolSchema(
    name="start_camera",
    description="Activates camera hardware after explicit user permission and confirmation. Camera is OFF by default.",
    parameters=[
        ToolParameter(
            name="device_id",
            type="string",
            description="Optional identifier or index of the camera device to activate (e.g. '0' or 'mock_camera_0')",
            required=False,
            default=None,
        ),
    ],
    permission_level=PermissionLevel.CONFIRMATION_REQUIRED,
)

STOP_CAMERA_SCHEMA = ToolSchema(
    name="stop_camera",
    description="Deactivates the camera hardware, halts active stream observation, and releases camera resources.",
    parameters=[],
    permission_level=PermissionLevel.LOW_RISK,
)

CAPTURE_CAMERA_FRAME_SCHEMA = ToolSchema(
    name="capture_camera_frame",
    description="Captures a single in-memory temporary image frame from the active camera. Never written to disk.",
    parameters=[],
    permission_level=PermissionLevel.LOW_RISK,
)

ANALYZE_CAMERA_FRAME_SCHEMA = ToolSchema(
    name="analyze_camera_frame",
    description="Captures a temporary frame and performs visual scene analysis using AI or heuristics.",
    parameters=[
        ToolParameter(
            name="prompt",
            type="string",
            description="Specific question or visual query to analyze about the camera view",
            required=False,
            default="",
        ),
    ],
    permission_level=PermissionLevel.LOW_RISK,
)


# -----------------------------------------------------------------------------
# HANDLERS
# -----------------------------------------------------------------------------

def handle_list_cameras() -> ToolResult:
    """Lists detected camera devices."""
    service = get_camera_service()
    try:
        devices = service.list_devices()
        device_dicts = [dev.model_dump() for dev in devices]
        return ToolResult(
            success=True,
            tool_name="list_cameras",
            result={"devices": device_dicts, "count": len(device_dicts)},
            verified=True,
        )
    except Exception as exc:
        logger.error("[CAMERA_TOOLS] Failed to list camera devices: %s", exc)
        return ToolResult(success=False, tool_name="list_cameras", error=str(exc))


def handle_start_camera(device_id: Any = None) -> ToolResult:
    """Activates camera hardware after ensuring permission."""
    service = get_camera_service()
    ctx = ExecutionContext.get_instance()

    try:
        # Convert device_id if integer string
        parsed_id = device_id
        if isinstance(device_id, str) and device_id.isdigit():
            parsed_id = int(device_id)

        # Rule 12: If permission is not yet granted, request/grant it for confirmation-approved action
        if not service.has_permission():
            service.request_permission(granted_by="user_confirmed_action")

        success = service.start(device_id=parsed_id)
        current_state = service.state.value
        ctx.set_camera_state(current_state)

        # Verify state transition
        verifier_result = TaskVerifier.verify_camera_state(
            expected_state="ACTIVE",
            actual_state=current_state,
            action="start_camera",
        )

        device_info = (
            service.current_device.device_info.model_dump()
            if service.current_device
            else None
        )
        if success and verifier_result.verified:
            _broadcast_camera_state(current_state, True, device=device_info, source="tool")

        return ToolResult(
            success=success and verifier_result.verified,
            tool_name="start_camera",
            result={
                "state": current_state,
                "active": service.is_active,
                "device": device_info,
            },
            verified=verifier_result.verified,
            metadata={"verification": verifier_result.to_dict()},
        )
    except CameraPrivacyError as priv_err:
        logger.warning("[CAMERA_TOOLS] Camera start blocked by privacy policy: %s", priv_err)
        ctx.set_camera_state("BLACKOUT")
        return ToolResult(
            success=False,
            tool_name="start_camera",
            error=f"Privacy policy violation: {priv_err}",
            result={"state": "BLACKOUT", "privacy_mode": service.privacy_mode},
        )
    except (CameraPermissionError, CameraError, Exception) as exc:
        logger.error("[CAMERA_TOOLS] Camera start failed: %s", exc)
        ctx.set_camera_state(service.state.value)
        return ToolResult(
            success=False,
            tool_name="start_camera",
            error=str(exc),
            result={"state": service.state.value},
        )


def handle_stop_camera() -> ToolResult:
    """Immediately halts camera hardware and releases resources."""
    service = get_camera_service()
    ctx = ExecutionContext.get_instance()

    try:
        service.stop()
        current_state = service.state.value
        ctx.set_camera_state(current_state)

        verifier_result = TaskVerifier.verify_camera_state(
            expected_state="STOPPED" if service.privacy_mode != "BLACKOUT" else "BLACKOUT",
            actual_state=current_state,
            action="stop_camera",
        )

        if verifier_result.verified:
            _broadcast_camera_state(current_state, False, source="tool")

        return ToolResult(
            success=verifier_result.verified,
            tool_name="stop_camera",
            result={"state": current_state, "active": False},
            verified=verifier_result.verified,
            metadata={"verification": verifier_result.to_dict()},
        )
    except Exception as exc:
        logger.error("[CAMERA_TOOLS] Camera stop error: %s", exc)
        return ToolResult(success=False, tool_name="stop_camera", error=str(exc))


def handle_capture_camera_frame() -> ToolResult:
    """Captures an in-memory temporary camera frame."""
    service = get_camera_service()
    ctx = ExecutionContext.get_instance()

    try:
        frame = service.capture_frame()
        verifier_result = TaskVerifier.verify_camera_frame(frame, action="capture_camera_frame")

        output_data = {
            "frame_id": frame.frame_id,
            "timestamp": frame.timestamp,
            "width": frame.width,
            "height": frame.height,
            "format": frame.format,
            "is_temporary": frame.is_temporary,
            "byte_size": len(frame.image_bytes) if frame.image_bytes else 0,
        }
        ctx.set_camera_observation(output_data)

        return ToolResult(
            success=verifier_result.verified,
            tool_name="capture_camera_frame",
            result=output_data,
            verified=verifier_result.verified,
            metadata={"verification": verifier_result.to_dict()},
        )
    except CameraPrivacyError as priv_err:
        return ToolResult(success=False, tool_name="capture_camera_frame", error=f"BLACKOUT mode: {priv_err}")
    except Exception as exc:
        logger.error("[CAMERA_TOOLS] Frame capture failed: %s", exc)
        return ToolResult(success=False, tool_name="capture_camera_frame", error=str(exc))


def handle_analyze_camera_frame(prompt: str = "") -> ToolResult:
    """Perceives a camera frame (backend OpenCV or live desktop UI WebView) and runs visual analysis."""
    from backend.security import get_security_manager

    if get_security_manager().is_blackout:
        return ToolResult(
            success=False,
            tool_name="analyze_camera_frame",
            error="Camera analysis is prohibited in BLACKOUT mode.",
            verified=False,
        )

    service = get_camera_service()
    ctx = ExecutionContext.get_instance()
    user_prompt = prompt.strip() if prompt else "Identify the main object/product in view, including brand, model, or category if visible."

    try:
        observation: CameraObservation | None = None

        # 1. If backend CameraService hardware is open and active, capture directly
        if service.is_active:
            observation = service.observe_and_analyze(prompt=user_prompt)

        # 2. Otherwise (or if backend OpenCV failed because desktop Live Vision owns the webcam),
        #    pull one fresh temporary frame straight from the desktop Live Vision preview
        if observation is None or observation.status != "success":
            live_frame = request_live_camera_frame(
                timeout_sec=6.0,
                session_id=getattr(ctx, "session_id", None),
            )
            if live_frame is not None and live_frame.has_content():
                from backend.ai import get_ai_manager
                from backend.vision.analyzer import VisionAnalyzer

                analyzer = service.vision_analyzer or VisionAnalyzer(provider=get_ai_manager())
                analysis = analyzer.analyze_camera_frame(live_frame, prompt=user_prompt)
                observation = CameraObservation(
                    status="success",
                    frame_metadata={
                        "format": live_frame.format,
                        "frame_id": live_frame.frame_id,
                        "source": "desktop_live_vision",
                    },
                    analysis=analysis,
                    privacy_mode=service.privacy_mode,
                )

        # 3. Fallback to any existing in-memory observation stored in this session's ExecutionContext
        if (observation is None or observation.status != "success") and (
            ctx.get_last_camera_description() or ""
        ).strip():
            cached_desc = (ctx.get_last_camera_description() or "").strip()
            cached_ocr = (ctx.get_last_camera_extracted_text() or "").strip()
            return ToolResult(
                success=True,
                tool_name="analyze_camera_frame",
                result={
                    "status": "success",
                    "source": "cached_session_observation",
                    "analysis": {
                        "description": cached_desc,
                        "ocr_text": cached_ocr,
                    },
                    "privacy_mode": service.privacy_mode,
                },
                verified=True,
            )

        if observation is None:
            return ToolResult(
                success=False,
                tool_name="analyze_camera_frame",
                error="Camera is not active and no live preview frame was available. Ask the user to enable the camera or click Capture & Analyze.",
                verified=False,
            )

        ctx.set_camera_observation(observation)
        success = observation.status == "success"

        analysis_dict = None
        desc_text = ""
        ocr_text = ""
        if observation.analysis is not None:
            if hasattr(observation.analysis, "model_dump"):
                analysis_dict = observation.analysis.model_dump()
            elif isinstance(observation.analysis, dict):
                analysis_dict = observation.analysis
            desc_text = str(getattr(observation.analysis, "description", "") or (analysis_dict or {}).get("description") or "").strip()
            ocr_text = str(getattr(observation.analysis, "ocr_text", "") or (analysis_dict or {}).get("ocr_text") or "").strip()
            if analysis_dict is None and (desc_text or ocr_text):
                analysis_dict = {"description": desc_text, "ocr_text": ocr_text}

        if success and desc_text:
            ctx.set_camera_frame(None, desc_text, ocr_text, ocr_success=bool(ocr_text))

        return ToolResult(
            success=success,
            tool_name="analyze_camera_frame",
            result={
                "observation_id": observation.observation_id,
                "status": observation.status,
                "frame_metadata": observation.frame_metadata,
                "analysis": analysis_dict,
                "privacy_mode": observation.privacy_mode,
            },
            verified=success,
            error=observation.error,
        )
    except Exception as exc:
        logger.error("[CAMERA_TOOLS] Camera analysis failed: %s", exc)
        return ToolResult(success=False, tool_name="analyze_camera_frame", error=str(exc))


# -----------------------------------------------------------------------------
# ALL CAMERA SCHEMAS & HANDLERS
# -----------------------------------------------------------------------------

ALL_CAMERA_SCHEMAS = [
    LIST_CAMERAS_SCHEMA,
    START_CAMERA_SCHEMA,
    STOP_CAMERA_SCHEMA,
    CAPTURE_CAMERA_FRAME_SCHEMA,
    ANALYZE_CAMERA_FRAME_SCHEMA,
]

CAMERA_HANDLERS = {
    "list_cameras": handle_list_cameras,
    "start_camera": handle_start_camera,
    "stop_camera": handle_stop_camera,
    "capture_camera_frame": handle_capture_camera_frame,
    "analyze_camera_frame": handle_analyze_camera_frame,
}
