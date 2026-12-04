"""Camera tools for discovering, starting, stopping, capturing, and analyzing camera video streams.

Integrated with ToolRegistry, ToolExecutor, TaskVerifier, and ExecutionContext.
Adheres strictly to Rule 12 and Rule 14 (Camera Privacy & BLACKOUT).
"""

from __future__ import annotations

from typing import Any

from backend.camera.models import CameraObservation, CameraState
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

        return ToolResult(
            success=success and verifier_result.verified,
            tool_name="start_camera",
            result={
                "state": current_state,
                "active": service.is_active,
                "device": service.current_device.device_info.model_dump() if service.current_device else None,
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
    """Perceives camera frame and runs visual analysis."""
    service = get_camera_service()
    ctx = ExecutionContext.get_instance()

    try:
        user_prompt = prompt.strip() if prompt else None
        observation = service.observe_and_analyze(prompt=user_prompt)

        ctx.set_camera_observation(observation)
        success = observation.status == "success"

        analysis_dict = None
        if observation.analysis is not None:
            if hasattr(observation.analysis, "model_dump"):
                analysis_dict = observation.analysis.model_dump()
            elif isinstance(observation.analysis, dict):
                analysis_dict = observation.analysis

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
