"""Unit and integration tests for Phase 10: Hey Luck Mobile Client and Wi-Fi API routes."""

import base64
import io
import json
import os
from unittest.mock import MagicMock, patch
from PIL import Image
import pytest
from fastapi.testclient import TestClient

from backend.core.config import get_settings
from backend.core.network import (
    format_startup_banner,
    get_firewall_setup_command,
    get_mobile_url,
    get_wifi_ip,
    render_ascii_qr,
)
from backend.main import app
from backend.platform.manager import get_platform_manager, reset_platform_manager
from backend.platform.types import PlatformType
from backend.security import (
    PrivacyMode,
    get_security_manager,
    get_token_manager,
    reset_rate_limiter,
    reset_security_manager,
    reset_token_manager,
)


@pytest.fixture(autouse=True)
def clean_state():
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
    token, _ = get_token_manager().issue_token(subject="test-mobile", scope="mobile")
    return TestClient(app, headers={"Authorization": f"Bearer {token}"})


class TestMobileNetworkAndConfig:
    def test_wifi_ip_detection(self):
        ip = get_wifi_ip()
        assert isinstance(ip, str)
        assert len(ip.split(".")) == 4

    def test_mobile_url_generation(self):
        url = get_mobile_url("127.0.0.1", 8000)
        assert url == "http://127.0.0.1:8000/mobile"

        url_lan = get_mobile_url("0.0.0.0", 8000)
        assert url_lan.startswith("http://")
        assert url_lan.endswith(":8000/mobile")

    def test_firewall_command_generation(self):
        cmd = get_firewall_setup_command(8000)
        assert "netsh advfirewall" in cmd
        assert "localport=8000" in cmd

    def test_startup_banner_formatting(self):
        banner = format_startup_banner("0.0.0.0", 8000)
        assert "HEY LUCK" in banner
        assert "Wi-Fi Connection: ENABLED" in banner
        assert "FIREWALL NOTE" in banner

    def test_qr_code_rendering(self):
        qr = render_ascii_qr("http://192.168.1.100:8000/mobile")
        # Should render ASCII QR code matrix string
        assert qr is not None
        assert len(qr) > 50


class TestMobileEndpoints:
    def test_health_check_endpoint(self):
        client = TestClient(app)
        resp = client.get("/health")
        assert resp.status_code == 200
        assert resp.json() == {"status": "ok", "service": "hey-luck-backend"}

    def test_api_v1_health_endpoint(self):
        client = TestClient(app)
        resp = client.get("/api/v1/health")
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "ok"
        assert data["privacy_mode"] == "NORMAL"
        assert "platform" in data

    def test_mobile_page_served(self):
        client = TestClient(app)
        resp = client.get("/mobile")
        assert resp.status_code == 200
        assert "HEY LUCK" in resp.text
        assert "cameraViewfinder" in resp.text
        assert "chatContainer" in resp.text


class TestMobileCameraVision:
    def _create_sample_jpeg_base64(self, width: int = 64, height: int = 64, color: str = "blue") -> str:
        img = Image.new("RGB", (width, height), color=color)
        buf = io.BytesIO()
        img.save(buf, format="JPEG")
        return base64.b64encode(buf.getvalue()).decode("ascii")

    def test_mobile_camera_analyze_valid_frame(self):
        client = _auth_client()
        b64_frame = self._create_sample_jpeg_base64(width=32, height=32, color="green")

        with patch("backend.ai.get_ai_manager") as mock_ai:
            mock_provider = MagicMock()
            mock_provider.analyze_image.return_value = "A green desk surface."
            mock_ai.return_value = mock_provider

            resp = client.post(
                "/api/v1/mobile/camera/analyze",
                json={"frame": b64_frame, "prompt": "Describe this image."},
            )
            assert resp.status_code == 200
            data = resp.json()
            assert data["status"] == "ok"
            assert "green" in data["description"].lower() or "scene captured" in data["description"].lower()

    def test_mobile_camera_analyze_blackout_rejection(self):
        sec = get_security_manager()
        sec.set_privacy_mode(PrivacyMode.BLACKOUT)

        client = _auth_client()
        b64_frame = self._create_sample_jpeg_base64()

        resp = client.post(
            "/api/v1/mobile/camera/analyze",
            json={"frame": b64_frame},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "blackout"
        assert "disabled in blackout" in data["description"].lower()

    def test_mobile_camera_analyze_oversized_rejection(self):
        client = _auth_client()
        # 2.5 MB of dummy base64 data
        oversized = base64.b64encode(b"x" * (2500 * 1024)).decode("ascii")

        resp = client.post(
            "/api/v1/mobile/camera/analyze",
            json={"frame": oversized},
        )
        assert resp.status_code == 413
        assert "exceeds the 2mb limit" in resp.json()["detail"].lower()

    def test_mobile_camera_analyze_invalid_payload(self):
        client = _auth_client()
        resp = client.post(
            "/api/v1/mobile/camera/analyze",
            json={"frame": "not_a_valid_image_base64_string_here"},
        )
        assert resp.status_code == 400


class TestMobileTTSAndVoice:
    def test_mobile_tts_blackout_rejection(self):
        sec = get_security_manager()
        sec.set_privacy_mode(PrivacyMode.BLACKOUT)

        client = _auth_client()
        resp = client.post("/api/v1/mobile/tts", json={"text": "Hello there"})
        assert resp.status_code == 403
        assert "blackout" in resp.json()["detail"].lower()

    def test_mobile_tts_synthesis_success(self):
        client = _auth_client()
        # Mock communicate in edge_tts to return synthetic MP3 audio bytes
        mock_chunk = {"type": "audio", "data": b"ID3\x03\x00\x00\x00synthetic_mp3_audio_frame"}

        async def _mock_stream():
            yield mock_chunk

        mock_settings = MagicMock(tts_engine="edge")
        with patch("backend.core.config.get_settings", return_value=mock_settings), patch(
            "edge_tts.Communicate"
        ) as mock_comm:
            instance = MagicMock()
            instance.stream = _mock_stream
            mock_comm.return_value = instance

            resp = client.post("/api/v1/mobile/tts", json={"text": "Hello from Hey Luck"})
            assert resp.status_code == 200
            assert resp.headers["content-type"] == "audio/mpeg"
            assert resp.content == mock_chunk["data"]

    def test_mobile_tts_elevenlabs_primary_when_configured(self):
        client = _auth_client()
        mock_settings = MagicMock(tts_engine="elevenlabs")
        with patch("backend.core.config.get_settings", return_value=mock_settings), patch(
            "backend.voice.streaming_tts.ElevenLabsStreamingTTS.stream_text",
            return_value=iter([b"ID3_ELEVEN_CHUNK"]),
        ):
            resp = client.post("/api/v1/mobile/tts", json={"text": "Hello from ElevenLabs"})
            assert resp.status_code == 200
            assert resp.headers["content-type"] == "audio/mpeg"
            assert resp.content == b"ID3_ELEVEN_CHUNK"

    def test_mobile_tts_gemini_primary_when_configured(self):
        client = _auth_client()
        mock_settings = MagicMock(tts_engine="gemini")
        with patch("backend.core.config.get_settings", return_value=mock_settings), patch(
            "backend.voice.gemini_tts.GeminiTTSService.synthesize_bytes",
            return_value=(b"RIFF\x24\x00\x00\x00WAVE", "audio/wav"),
        ):
            resp = client.post("/api/v1/mobile/tts", json={"text": "Hello from Gemini Fola"})
            assert resp.status_code == 200
            assert resp.headers["content-type"] == "audio/wav"
            assert resp.content.startswith(b"RIFF")


class TestMobileStreamWebSocket:
    def test_stream_websocket_handshake(self):
        client = _auth_client()
        with client.websocket_connect("/api/v1/stream") as ws:
            init_data = ws.receive_json()
            assert init_data["type"] == "privacy_mode"
            assert init_data["mode"] == "NORMAL"

            # Ping Pong
            ws.send_json({"type": "client_ping", "timestamp": 100.0})
            pong = ws.receive_json()
            assert pong["type"] == "server_pong"
            assert pong["timestamp"] == 100.0

    def test_stream_websocket_camera_frame_with_analysis(self):
        pm = get_platform_manager()
        pm.set_platform_type(PlatformType.MOBILE)

        client = _auth_client()
        with client.websocket_connect("/api/v1/stream") as ws:
            _ = ws.receive_json()  # init event

            # Send camera frame with analyze flag
            img = Image.new("RGB", (32, 32), color="red")
            buf = io.BytesIO()
            img.save(buf, format="JPEG")
            b64_frame = base64.b64encode(buf.getvalue()).decode("ascii")

            with patch("backend.ai.get_ai_manager") as mock_ai:
                mock_provider = MagicMock()
                mock_provider.analyze_image.return_value = "Red visual scene."
                mock_ai.return_value = mock_provider

                ws.send_json({
                    "type": "camera_frame",
                    "payload": b64_frame,
                    "analyze": True,
                })

                analysis_msg = ws.receive_json()
                assert analysis_msg["type"] == "camera_analysis"
                assert analysis_msg["status"] == "ok"
                assert len(analysis_msg["description"]) > 0


class TestMobileSSLAndVoiceTranscription:
    """Tests for auto-generated SSL certificates and mobile voice transcription."""

    def test_ensure_ssl_certificates_generation(self, tmp_path):
        from pathlib import Path
        from backend.core.network import ensure_ssl_certificates

        cert_file, key_file = ensure_ssl_certificates(ssl_dir=tmp_path, ip_addresses=["192.168.1.50"])
        assert Path(cert_file).exists()
        assert Path(key_file).exists()
        assert Path(cert_file).stat().st_size > 500
        assert Path(key_file).stat().st_size > 500

        # Calling again should reuse existing files
        cert2, key2 = ensure_ssl_certificates(ssl_dir=tmp_path)
        assert cert2 == cert_file
        assert key2 == key_file

    def test_mobile_voice_transcribe_endpoint(self):
        client = _auth_client()
        # Create a mock 100-byte audio payload
        dummy_audio = b"RIFF" + b"\x00" * 96
        b64_audio = base64.b64encode(dummy_audio).decode("ascii")

        with patch("speech_recognition.Recognizer") as mock_sr_cls:
            mock_sr = MagicMock()
            mock_sr.record.return_value = MagicMock()
            mock_sr.recognize_google.return_value = "hello hey luck"
            mock_sr_cls.return_value = mock_sr

            with patch("speech_recognition.AudioFile"):
                resp = client.post(
                    "/api/v1/mobile/voice/transcribe",
                    json={"audio": b64_audio, "language": "en-US"},
                )
                assert resp.status_code == 200
                data = resp.json()
                assert data["status"] == "ok"
                assert data["transcript"] == "hello hey luck"

    def test_mobile_voice_transcribe_blackout(self):
        from backend.main import app
        from backend.security import get_security_manager, PrivacyMode

        sec = get_security_manager()
        original_mode = sec.privacy_mode
        try:
            sec.set_privacy_mode(PrivacyMode.BLACKOUT)
            client = _auth_client()
            dummy_audio = b"RIFF" + b"\x00" * 96
            b64_audio = base64.b64encode(dummy_audio).decode("ascii")

            resp = client.post(
                "/api/v1/mobile/voice/transcribe",
                json={"audio": b64_audio},
            )
            assert resp.status_code == 200
            data = resp.json()
            assert data["status"] == "blackout"
            assert data["transcript"] == ""
        finally:
            sec.set_privacy_mode(original_mode)

