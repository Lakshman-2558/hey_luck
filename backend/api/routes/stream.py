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
from backend.security import (
    PrivacyMode,
    TokenAuthError,
    check_ws_message_rate_limit,
    extract_ws_credentials,
    get_security_manager,
    get_token_manager,
    validate_device_claims,
)

logger = get_logger(__name__)
router = APIRouter(prefix="/api/v1", tags=["stream"])

# Payload security boundaries
MAX_WS_TEXT_SIZE = 3 * 1024 * 1024  # 3 MB total message limit
MAX_AUDIO_CHUNK_BYTES = 256 * 1024   # 256 KB decoded audio
MAX_FRAME_BYTES = 2 * 1024 * 1024   # 2 MB decoded frame

# Active connections registry to prevent duplicate connection leaks
ACTIVE_CONNECTIONS: set[WebSocket] = set()
ACTIVE_QUEUES: set[tuple[asyncio.AbstractEventLoop, asyncio.Queue]] = set()
ACTIVE_QUEUE_META: dict[asyncio.Queue, dict[str, str | None]] = {}
ACTIVE_CLIENT_SOCKETS: dict[str, set[WebSocket]] = {}


def broadcast_event_sync(
    event_type: str,
    payload: dict[str, Any] | None = None,
    *,
    target_owner_id: str | None = None,
    target_session_id: str | None = None,
) -> None:
    """Broadcasts a typed event to matching connected WebSockets synchronously and thread-safely."""
    event: dict[str, Any] = {
        "type": event_type,
        "timestamp": time.time(),
    }
    if payload:
        event.update(payload)
    dead_items = set()
    clean_target_owner = (target_owner_id or "").strip() or None
    clean_target_sid = (target_session_id or "").strip() or None
    for loop, q in list(ACTIVE_QUEUES):
        meta = ACTIVE_QUEUE_META.get(q)
        if meta is not None:
            q_owner = meta.get("owner_id")
            if clean_target_owner and q_owner and q_owner != clean_target_owner:
                continue
            q_sid = meta.get("session_id")
            if clean_target_sid and q_sid and q_sid != clean_target_sid:
                continue
        try:
            if loop.is_closed():
                dead_items.add((loop, q))
            else:
                loop.call_soon_threadsafe(q.put_nowait, event)
        except Exception:
            dead_items.add((loop, q))
    for _, q in dead_items:
        ACTIVE_QUEUE_META.pop(q, None)
    ACTIVE_QUEUES.difference_update(dead_items)


def broadcast_agent_state_sync(state: str, details: dict[str, Any] | None = None) -> None:
    """Broadcasts authoritative agent state to all connected WebSockets synchronously and thread-safely."""
    normalized = (state or "").strip().upper()
    if normalized == "EXECUTING":
        normalized = "PERFORMING_TASK"
    merged_details: dict[str, Any] = dict(details or {})
    try:
        from backend.voice.desktop_voice_session import get_desktop_voice_controller

        v_status = get_desktop_voice_controller().get_status()
        merged_details.setdefault("active", bool(v_status.get("active", False)))
        merged_details.setdefault("paused", bool(v_status.get("paused", False)))
        merged_details.setdefault("mic_capturing", bool(v_status.get("mic_capturing", False)))
        merged_details.setdefault("wake_word_enabled", bool(v_status.get("wake_word_enabled", False)))
        merged_details.setdefault("awake", bool(v_status.get("awake", True)))
    except Exception:
        merged_details.setdefault("mic_capturing", False)

    broadcast_event_sync(
        "voice_state",
        {
            "state": normalized or "IDLE",
            "details": merged_details,
        },
    )


@router.websocket("/stream")
async def websocket_stream_endpoint(websocket: WebSocket) -> None:
    """Bi-directional WebSocket stream for client audio, video, telemetry, and server events."""
    # 1. Mandatory pre-accept authentication check (reject missing/invalid/expired credentials)
    token, accepted_subprotocol = extract_ws_credentials(websocket)
    client_host = websocket.client.host if websocket.client else "unknown"
    sec = get_security_manager()

    try:
        claims = get_token_manager().verify_token(token)
        validate_device_claims(claims, header_device_id=websocket.headers.get("X-Device-Id"))
    except TokenAuthError as exc:
        logger.warning("WebSocket rejected from %s: %s", client_host, exc)
        sec.audit.record_event(
            event_type="WS_AUTH_REJECTED",
            component="/api/v1/stream",
            action="connect",
            status="REJECTED",
            auth_method="BEARER",
            metadata={"client_ip": client_host, "reason": str(exc)},
        )
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="Unauthorized")
        return

    if accepted_subprotocol:
        await websocket.accept(subprotocol=accepted_subprotocol)
    else:
        await websocket.accept()
    ACTIVE_CONNECTIONS.add(websocket)
    bound_client_id: str | None = (websocket.query_params.get("client_id") or "").strip() or None
    if bound_client_id:
        ACTIVE_CLIENT_SOCKETS.setdefault(bound_client_id, set()).add(websocket)
    logger.info(
        "WebSocket client '%s' connected to /api/v1/stream. Active connections: %d",
        claims.subject,
        len(ACTIVE_CONNECTIONS),
    )

    pm = get_platform_manager()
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
    try:
        from backend.tools.tools.camera_tools import get_camera_service

        cam_svc = get_camera_service()
        if cam_svc.is_active and not sec.is_blackout:
            await websocket.send_text(
                json.dumps(
                    {
                        "type": "camera_state",
                        "state": cam_svc.state.value,
                        "active": True,
                        "source": "sync",
                    }
                )
            )
    except Exception:
        pass

    # Callback queue to send outbound events from background threads safely
    outbound_queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
    socket_owner_id = (claims.owner or claims.subject or "local").strip() or "local"
    bound_session_id: str | None = (websocket.query_params.get("session_id") or "").strip() or None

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
    ACTIVE_QUEUE_META[outbound_queue] = {
        "owner_id": socket_owner_id,
        "session_id": bound_session_id,
    }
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

    ws_rate_key = f"{client_host}:{claims.subject}:{id(websocket)}"

    try:
        while True:
            text_data = await websocket.receive_text()

            allowed, retry_after = check_ws_message_rate_limit(ws_rate_key)
            if not allowed:
                await websocket.send_text(
                    json.dumps({
                        "type": "error",
                        "code": "rate_limited",
                        "message": f"WebSocket rate limit exceeded. Retry after {retry_after}s.",
                    })
                )
                continue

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

            if not isinstance(msg, dict) or not isinstance(msg.get("type"), str) or not msg.get("type"):
                await websocket.send_text(
                    json.dumps({"type": "error", "message": "Message must contain non-empty string 'type' field."})
                )
                continue

            msg_type = msg.get("type")

            # Enforce immediate server-side revocation for device-bound WebSockets
            if claims.device_id:
                try:
                    validate_device_claims(claims)
                except TokenAuthError as exc:
                    await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason=str(exc))
                    return

            # Client Ping
            if msg_type == "client_ping":
                ts = msg.get("timestamp", time.time())
                if not isinstance(ts, (int, float)) or isinstance(ts, bool):
                    await websocket.send_text(
                        json.dumps({"type": "error", "message": "Invalid ping timestamp."})
                    )
                    continue
                if bound_client_id:
                    try:
                        from backend.voice.desktop_voice_session import get_desktop_voice_controller
                        get_desktop_voice_controller().heartbeat(client_id=bound_client_id)
                    except Exception:
                        pass
                await websocket.send_text(
                    json.dumps({"type": "server_pong", "timestamp": ts})
                )

            # Desktop Voice Client Binding / Lease Heartbeat
            elif msg_type == "voice_client_bind":
                cid = str(msg.get("client_id") or "").strip()
                if cid and len(cid) <= 128:
                    if bound_client_id and bound_client_id != cid:
                        prev_set = ACTIVE_CLIENT_SOCKETS.get(bound_client_id)
                        if prev_set:
                            prev_set.discard(websocket)
                            if not prev_set:
                                ACTIVE_CLIENT_SOCKETS.pop(bound_client_id, None)
                    bound_client_id = cid
                    ACTIVE_CLIENT_SOCKETS.setdefault(bound_client_id, set()).add(websocket)
                    try:
                        from backend.voice.desktop_voice_session import get_desktop_voice_controller
                        get_desktop_voice_controller().heartbeat(client_id=bound_client_id)
                    except Exception:
                        pass

            elif msg_type == "voice_heartbeat":
                cid = str(msg.get("client_id") or bound_client_id or "").strip() or None
                try:
                    from backend.voice.desktop_voice_session import get_desktop_voice_controller
                    get_desktop_voice_controller().heartbeat(client_id=cid)
                except Exception:
                    pass

            elif msg_type == "session_bind":
                raw_sid = msg.get("session_id")
                next_sid = str(raw_sid).strip()[:128] if raw_sid is not None else ""
                bound_session_id = next_sid or None
                meta = ACTIVE_QUEUE_META.get(outbound_queue)
                if meta is not None:
                    meta["session_id"] = bound_session_id
                if bound_session_id:
                    try:
                        from backend.voice.desktop_voice_session import get_desktop_voice_controller
                        get_desktop_voice_controller().bind_session(
                            bound_session_id,
                            client_id=bound_client_id,
                        )
                    except Exception:
                        pass

            # Audio Chunk
            elif msg_type == "audio_chunk":
                if sec.privacy_mode == PrivacyMode.BLACKOUT or sec.is_blackout:
                    await websocket.send_text(
                        json.dumps({"type": "error", "message": "Audio streaming is prohibited in BLACKOUT mode."})
                    )
                    continue
                b64_payload = msg.get("payload", "")
                if not isinstance(b64_payload, str) or not b64_payload:
                    await websocket.send_text(
                        json.dumps({"type": "error", "message": "Invalid audio payload type."})
                    )
                    continue
                try:
                    raw_audio = base64.b64decode(b64_payload, validate=True)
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
                if sec.privacy_mode == PrivacyMode.BLACKOUT or sec.is_blackout:
                    await websocket.send_text(
                        json.dumps({
                            "type": "camera_analysis",
                            "status": "blackout",
                            "description": "Camera observation disabled in BLACKOUT privacy mode.",
                        })
                    )
                    continue
                b64_payload = msg.get("payload", "")
                analyze_requested = bool(msg.get("analyze", False))
                prompt = msg.get("prompt", "Analyze this image and describe what you see.")
                if not isinstance(b64_payload, str) or not b64_payload:
                    await websocket.send_text(
                        json.dumps({"type": "error", "message": "Invalid frame payload type."})
                    )
                    continue
                if not isinstance(prompt, str) or len(prompt) > 1000:
                    await websocket.send_text(
                        json.dumps({"type": "error", "message": "Invalid camera prompt."})
                    )
                    continue

                try:
                    raw_frame = base64.b64decode(b64_payload, validate=True)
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
                if sec.privacy_mode == PrivacyMode.BLACKOUT or sec.is_blackout:
                    await websocket.send_text(
                        json.dumps({"type": "error", "message": "Location updates are prohibited in BLACKOUT mode."})
                    )
                    continue
                lat = msg.get("latitude")
                lon = msg.get("longitude")
                if (
                    isinstance(lat, (int, float))
                    and not isinstance(lat, bool)
                    and isinstance(lon, (int, float))
                    and not isinstance(lon, bool)
                ):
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
                if sec.privacy_mode == PrivacyMode.BLACKOUT or sec.is_blackout:
                    await websocket.send_text(
                        json.dumps({"type": "error", "message": "Permission updates are prohibited in BLACKOUT mode."})
                    )
                    continue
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
        ACTIVE_QUEUE_META.pop(outbound_queue, None)
        ACTIVE_QUEUES.discard((loop, outbound_queue))
        pump_task.cancel()
        if bound_client_id:
            client_set = ACTIVE_CLIENT_SOCKETS.get(bound_client_id)
            if client_set:
                client_set.discard(websocket)
                if not client_set:
                    ACTIVE_CLIENT_SOCKETS.pop(bound_client_id, None)
                    disconnected_cid = bound_client_id

                    async def _delayed_voice_cleanup(cid_to_check: str) -> None:
                        await asyncio.sleep(2.0)
                        if not ACTIVE_CLIENT_SOCKETS.get(cid_to_check):
                            try:
                                from backend.voice.desktop_voice_session import get_desktop_voice_controller
                                await asyncio.to_thread(
                                    get_desktop_voice_controller().on_client_disconnected,
                                    cid_to_check,
                                )
                            except Exception as exc:
                                logger.debug("Delayed voice cleanup notice: %s", exc)

                    asyncio.create_task(_delayed_voice_cleanup(disconnected_cid))
        if bridge:
            bridge.set_notification_sink(None)
            bridge.set_audio_playback_sink(None)
        if mobile_caps:
            mobile_caps.set_permission_request_sink(None)
