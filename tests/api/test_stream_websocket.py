"""Unit tests for WebSocket streaming endpoint (/api/v1/stream)."""

import base64
import io
import json
import os
from unittest.mock import patch
from PIL import Image
import pytest
from fastapi.testclient import TestClient

from backend.main import app
from backend.platform.manager import get_platform_manager, reset_platform_manager
from backend.platform.types import MobilePermission, PlatformType
from backend.security import (
    PrivacyMode,
    get_security_manager,
    get_token_manager,
    reset_rate_limiter,
    reset_security_manager,
    reset_token_manager,
)


@pytest.fixture(autouse=True)
def clean_environment():
    reset_platform_manager()
    reset_security_manager()
    reset_token_manager()
    reset_rate_limiter()
    yield
    reset_platform_manager()
    reset_security_manager()
    reset_token_manager()
    reset_rate_limiter()


def _auth_client() -> TestClient:
    token, _ = get_token_manager().issue_token(subject="test-ws", scope="mobile")
    return TestClient(app, headers={"Authorization": f"Bearer {token}"})


class TestStreamWebSocket:
    def test_websocket_handshake_and_initial_sync(self):
        pm = get_platform_manager()
        pm.set_platform_type(PlatformType.MOBILE)

        client = _auth_client()
        with client.websocket_connect("/api/v1/stream") as ws:
            data = ws.receive_json()
            assert data["type"] == "privacy_mode"
            assert data["mode"] == "NORMAL"
            assert data["platform"] == "mobile"

    def test_websocket_client_ping_pong(self):
        client = _auth_client()
        with client.websocket_connect("/api/v1/stream") as ws:
            _ = ws.receive_json()  # initial sync

            ws.send_json({"type": "client_ping", "timestamp": 12345.67})
            resp = ws.receive_json()
            assert resp["type"] == "server_pong"
            assert resp["timestamp"] == 12345.67

    def test_websocket_audio_chunk_stream(self):
        pm = get_platform_manager()
        pm.set_platform_type(PlatformType.MOBILE)
        bridge = pm.get_audio_platform()

        audio_chunks = []
        bridge.start_recording(lambda c: audio_chunks.append(c))

        client = _auth_client()
        with client.websocket_connect("/api/v1/stream") as ws:
            _ = ws.receive_json()  # initial sync

            raw_pcm = b"\x01\x02\x03\x04" * 16
            b64_audio = base64.b64encode(raw_pcm).decode("ascii")

            ws.send_json({"type": "audio_chunk", "payload": b64_audio})

        assert len(audio_chunks) == 1
        assert audio_chunks[0] == raw_pcm

    def test_websocket_camera_frame_stream(self):
        pm = get_platform_manager()
        pm.set_platform_type(PlatformType.MOBILE)
        bridge = pm.get_camera_platform()
        bridge.start()

        client = _auth_client()
        with client.websocket_connect("/api/v1/stream") as ws:
            _ = ws.receive_json()

            img = Image.new("RGB", (16, 16), color="yellow")
            buf = io.BytesIO()
            img.save(buf, format="JPEG")
            b64_frame = base64.b64encode(buf.getvalue()).decode("ascii")

            ws.send_json({"type": "camera_frame", "payload": b64_frame})

        assert bridge.capture_frame() is not None
        assert bridge.capture_frame().size == (16, 16)

    def test_websocket_location_update(self):
        pm = get_platform_manager()
        pm.set_platform_type(PlatformType.MOBILE)
        mobile = pm.get_mobile_capabilities()

        client = _auth_client()
        with client.websocket_connect("/api/v1/stream") as ws:
            _ = ws.receive_json()

            ws.send_json({
                "type": "location_update",
                "latitude": 51.5074,
                "longitude": -0.1278,
                "accuracy_meters": 8.0,
            })

        loc = mobile.get_location()
        assert loc is not None
        assert loc.latitude == 51.5074
        assert loc.longitude == -0.1278

    def test_websocket_permission_response(self):
        pm = get_platform_manager()
        pm.set_platform_type(PlatformType.MOBILE)
        mobile = pm.get_mobile_capabilities()

        assert mobile.check_permission(MobilePermission.LOCATION) is False

        client = _auth_client()
        with client.websocket_connect("/api/v1/stream") as ws:
            _ = ws.receive_json()

            ws.send_json({
                "type": "permission_response",
                "permission": "location",
                "granted": True,
            })

        assert mobile.check_permission(MobilePermission.LOCATION) is True

    def test_websocket_malformed_and_unknown_message(self):
        client = _auth_client()
        with client.websocket_connect("/api/v1/stream") as ws:
            _ = ws.receive_json()

            # Malformed missing type
            ws.send_text("not_valid_json")
            err1 = ws.receive_json()
            assert err1["type"] == "error"

            # Unknown message type
            ws.send_json({"type": "arbitrary_shell_command"})
            err2 = ws.receive_json()
            assert err2["type"] == "error"
            assert "Unsupported message type" in err2["message"]

    def test_websocket_authentication_enforcement(self):
        with patch.dict(os.environ, {"HEY_LUCK_API_KEY": "super_secret_token"}):
            client = TestClient(app)

            # Connect without token -> rejected with 1008 policy violation
            with pytest.raises(Exception):
                with client.websocket_connect("/api/v1/stream") as ws:
                    pass

            # Connect with valid token
            with client.websocket_connect("/api/v1/stream?token=super_secret_token") as ws:
                data = ws.receive_json()
                assert data["type"] == "privacy_mode"

    def test_websocket_privacy_mode_propagation(self):
        sec = get_security_manager()
        client = _auth_client()

        with client.websocket_connect("/api/v1/stream") as ws:
            initial = ws.receive_json()
            assert initial["mode"] == "NORMAL"

            # Trigger blackout on backend
            sec.set_privacy_mode(PrivacyMode.BLACKOUT)

            # WebSocket client should receive privacy_mode event
            event = ws.receive_json()
            assert event["type"] == "privacy_mode"
            assert event["mode"] == "BLACKOUT"
