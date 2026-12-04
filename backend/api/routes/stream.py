"""Bi-directional WebSocket streaming endpoint for mobile audio, vision, sensors, and state sync."""

from __future__ import annotations

import asyncio
import base64
import io
import json
import os
import time
from typing import Any
from fastapi import APIRouter, WebSocket, WebSocketDisconnect, status
from PIL import Image

from backend.core.config import get_settings
from backend.core.logging import get_logger
from backend.platform.manager import get_platform_manager
from backend.platform.mobile.bridge import MobileClientBridge
from backend.platform.mobile.capabilities import MobileCapabilities
from backend.platform.types import Geolocation, MobilePermission, PlatformCapability
from backend.security import PrivacyMode, get_security_manager

logger = get_logger(__name__)
router = APIRouter(prefix="/api/v1", tags=["stream"])

# Payload security boundaries
MAX_WS_TEXT_SIZE = 3 * 1024 * 1024  # 3 MB total message limit
MAX_AUDIO_CHUNK_BYTES = 256 * 1024   # 256 KB decoded audio
MAX_FRAME_BYTES = 2 * 1024 * 1024   # 2 MB decoded frame

# Active connections registry to prevent duplicate connection leaks
ACTIVE_CONNECTIONS: set[WebSocket] = set()
ACTIVE_QUEUES: set[tuple[asyncio.AbstractEventLoop, asyncio.Queue]] = set()


def broadcast_agent_state_sync(state: str, details: dict[str, Any] | None = None) -> None:
    """Broadcasts authoritative agent state to all connected WebSockets synchronously and thread-safely."""
    event = {
        "type": "voice_state",
        "state": state.upper(),
        "details": details or {},
        "timestamp": time.time(),
    }
    dead_items = set()
    for loop, q in list(ACTIVE_QUEUES):
        try:
            if loop.is_closed():
                dead_items.add((loop, q))
            else:
                loop.call_soon_threadsafe(q.put_nowait, event)
        except Exception:
            dead_items.add((loop, q))
    ACTIVE_QUEUES.difference_update(dead_items)


@router.websocket("/stream")
async def websocket_stream_endpoint(websocket: WebSocket) -> None:
    """Bi-directional WebSocket stream for client audio, video, telemetry, and server events."""
    # 1. Authentication check
    auth_token = websocket.query_params.get("token") or websocket.headers.get("Authorization")
    if auth_token and auth_token.startswith("Bearer "):
        auth_token = auth_token[7:]

    settings = get_settings()
    expected_key = os.environ.get("HEY_LUCK_API_KEY") or getattr(settings, "mobile_api_key", None)
    if expected_key and auth_token != expected_key:
        logger.warning("WebSocket rejected: Unauthorized client token.")
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="Unauthorized")
        return

    await websocket.accept()
    ACTIVE_CONNECTIONS.add(websocket)
    logger.info("WebSocket client connected to /api/v1/stream. Active connections: %d", len(ACTIVE_CONNECTIONS))

    pm = get_platform_manager()
    sec = get_security_manager()
    loop = asyncio.get_running_loop()

    # Active bridge handles
    bridge: MobileClientBridge | None = None
    if isinstance(pm.get_audio_platform(), MobileClientBridge):
        bridge = pm.get_audio_platform()  # type: ignore

    mobile_caps: MobileCapabilities | None = None
    if isinstance(pm.get_mobile_capabilities(), MobileCapabilities):
        mobile_caps = pm.get_mobile_capabilities()  # type: ignore

    # Send initial state synchronization event
    initial_event = {
        "type": "privacy_mode",
        "mode": sec.privacy_mode.value,
        "platform": pm.platform_type.value,
    }
    await websocket.send_text(json.dumps(initial_event))

    # Callback queue to send outbound events from background threads safely
    outbound_queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()

    def _on_privacy_change(new_mode: PrivacyMode) -> None:
        loop.call_soon_threadsafe(
            outbound_queue.put_nowait,
            {"type": "privacy_mode", "mode": new_mode.value},
        )

    def _on_notification(title: str, message: str) -> None:
        loop.call_soon_threadsafe(
            outbound_queue.put_nowait,
            {"type": "notification", "title": title, "message": message},
        )

    def _on_outbound_audio(audio_data: bytes, fmt: str) -> None:
        b64 = base64.b64encode(audio_data).decode("ascii")
        loop.call_soon_threadsafe(
            outbound_queue.put_nowait,
            {"type": "tts_chunk", "audio": b64, "format": fmt},
        )

    def _on_permission_request(perm: str) -> None:
        loop.call_soon_threadsafe(
            outbound_queue.put_nowait,
            {"type": "request_permission", "permission": perm},
        )

    # Wire up hooks
    sec.subscribe_privacy_mode_change(_on_privacy_change)
    ACTIVE_QUEUES.add((loop, outbound_queue))
    if bridge:
        bridge.set_notification_sink(_on_notification)
        bridge.set_audio_playback_sink(_on_outbound_audio)
    if mobile_caps:
        mobile_caps.set_permission_request_sink(_on_permission_request)

    async def _send_pump() -> None:
        """Pumps outbound server events to client."""
        try:
            while True:
                msg = await outbound_queue.get()
                await websocket.send_text(json.dumps(msg))
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            logger.debug("WebSocket send pump ended: %s", exc)

    pump_task = asyncio.create_task(_send_pump())

    try:
        while True:
            text_data = await websocket.receive_text()

            # Enforce message size limit
            if len(text_data) > MAX_WS_TEXT_SIZE:
                await websocket.send_text(
                    json.dumps({"type": "error", "message": "Payload size limit exceeded."})
                )
                continue

            try:
                msg = json.loads(text_data)
            except Exception:
                await websocket.send_text(
                    json.dumps({"type": "error", "message": "Malformed JSON payload."})
                )
                continue

            if not isinstance(msg, dict) or "type" not in msg:
                await websocket.send_text(
                    json.dumps({"type": "error", "message": "Message must contain 'type' field."})
                )
                continue

            msg_type = msg.get("type")

            # Client Ping
            if msg_type == "client_ping":
                await websocket.send_text(
                    json.dumps({"type": "server_pong", "timestamp": msg.get("timestamp", time.time())})
                )

            # Audio Chunk
            elif msg_type == "audio_chunk":
                b64_payload = msg.get("payload", "")
                try:
                    raw_audio = base64.b64decode(b64_payload)
                    if len(raw_audio) > MAX_AUDIO_CHUNK_BYTES:
                        await websocket.send_text(
                            json.dumps({"type": "error", "message": "Audio chunk exceeded 256KB limit."})
                        )
                        continue
                    if bridge:
                        bridge.ingest_audio_chunk(raw_audio)
                except Exception as exc:
                    await websocket.send_text(
                        json.dumps({"type": "error", "message": f"Invalid audio payload: {exc}"})
                    )

            # Camera Frame (with optional analysis trigger)
            elif msg_type == "camera_frame":
                b64_payload = msg.get("payload", "")
                analyze_requested = bool(msg.get("analyze", False))
                prompt = msg.get("prompt", "Analyze this image and describe what you see.")

                try:
                    raw_frame = base64.b64decode(b64_payload)
                    if len(raw_frame) > MAX_FRAME_BYTES:
                        await websocket.send_text(
                            json.dumps({"type": "error", "message": "Camera frame exceeded 2MB limit."})
                        )
                        continue
                    if bridge:
                        bridge.ingest_camera_frame(raw_frame)

                    if analyze_requested:
                        if sec.privacy_mode == PrivacyMode.BLACKOUT or sec.is_blackout:
                            await websocket.send_text(
                                json.dumps({
                                    "type": "camera_analysis",
                                    "status": "blackout",
                                    "description": "Camera observation disabled in BLACKOUT privacy mode.",
                                })
                            )
                        else:
                            def _run_vision() -> dict[str, Any]:
                                from backend.ai import get_ai_manager
                                from backend.vision.analyzer import VisionAnalyzer
                                from backend.vision.models import Screenshot
                                from backend.vision.ocr import CompositeOCREngine
                                from backend.tools.execution_context import ExecutionContext

                                img = Image.open(io.BytesIO(raw_frame))
                                img.load()
                                sc = Screenshot(image_bytes=raw_frame, width=img.width, height=img.height)
                                analyzer = VisionAnalyzer(provider=get_ai_manager())
                                analysis = analyzer.analyze_camera_frame(sc, prompt=prompt)
                                desc = analysis.description or "Scene analyzed."

                                # OCR text extraction
                                ocr_res = CompositeOCREngine().extract_text(raw_frame)
                                extracted_text = ocr_res.text.strip() if ocr_res.is_available else ""
                                ocr_success = bool(ocr_res.is_available and extracted_text)

                                ExecutionContext.get_instance().set_camera_frame(
                                    image_bytes=raw_frame,
                                    description=desc,
                                    extracted_text=extracted_text,
                                    ocr_success=ocr_success,
                                )
                                return {
                                    "description": desc,
                                    "extracted_text": extracted_text,
                                    "ocr_success": ocr_success,
                                }

                            vision_data = await asyncio.to_thread(_run_vision)
                            await websocket.send_text(
                                json.dumps({
                                    "type": "camera_analysis",
                                    "status": "ok",
                                    "description": vision_data["description"],
                                    "extracted_text": vision_data["extracted_text"],
                                    "ocr_success": vision_data["ocr_success"],
                                })
                            )
                except Exception as exc:
                    await websocket.send_text(
                        json.dumps({"type": "error", "message": f"Invalid frame payload: {exc}"})
                    )

            # Location Update
            elif msg_type == "location_update":
                lat = msg.get("latitude")
                lon = msg.get("longitude")
                if isinstance(lat, (int, float)) and isinstance(lon, (int, float)):
                    if -90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0:
                        geo = Geolocation(
                            latitude=float(lat),
                            longitude=float(lon),
                            accuracy_meters=msg.get("accuracy_meters"),
                            altitude=msg.get("altitude"),
                            timestamp=msg.get("timestamp", time.time()),
                        )
                        if mobile_caps:
                            mobile_caps.update_location(geo)
                    else:
                        await websocket.send_text(
                            json.dumps({"type": "error", "message": "Coordinates out of bounds."})
                        )
                else:
                    await websocket.send_text(
                        json.dumps({"type": "error", "message": "Invalid latitude/longitude."})
                    )

            # Permission Response
            elif msg_type == "permission_response":
                perm_str = msg.get("permission")
                granted = bool(msg.get("granted", False))
                try:
                    perm = MobilePermission(perm_str)
                    if mobile_caps:
                        mobile_caps.set_permission_state(perm, granted)
                except ValueError:
                    await websocket.send_text(
                        json.dumps({"type": "error", "message": f"Unknown permission: {perm_str}"})
                    )

            else:
                # Reject unsupported or arbitrary command execution attempts
                await websocket.send_text(
                    json.dumps({"type": "error", "message": f"Unsupported message type: {msg_type}"})
                )

    except WebSocketDisconnect:
        logger.info("WebSocket client disconnected.")
    except Exception as exc:
        logger.warning("WebSocket error: %s", exc)
    finally:
        ACTIVE_CONNECTIONS.discard(websocket)
        ACTIVE_QUEUES.discard((loop, outbound_queue))
        pump_task.cancel()
        if bridge:
            bridge.set_notification_sink(None)
            bridge.set_audio_playback_sink(None)
        if mobile_caps:
            mobile_caps.set_permission_request_sink(None)
