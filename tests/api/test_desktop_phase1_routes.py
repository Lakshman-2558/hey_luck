"""Tests for Phase 1-8 Desktop UI backend endpoints, voice lifecycle, lease cleanup, and visualization routes."""

from __future__ import annotations

import json
import time
import uuid
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from backend.main import app
from backend.memory.managers.chat_orchestrator import reset_chat_orchestrator
from backend.platform.manager import reset_platform_manager
from backend.security import (
    PrivacyMode,
    get_security_manager,
    get_token_manager,
    reset_rate_limiter,
    reset_security_manager,
    reset_token_manager,
)
from backend.services.visualization_service import (
    VisualizationService,
    detect_visualization_intent,
    sanitize_svg,
)
from backend.voice.desktop_voice_session import (
    DesktopVoiceController,
    get_desktop_voice_controller,
    reset_desktop_voice_controller,
)
from backend.voice.voice_state import VoiceState


@pytest.fixture(autouse=True)
def reset_state():
    reset_desktop_voice_controller()
    reset_chat_orchestrator()
    reset_platform_manager()
    reset_security_manager()
    reset_token_manager()
    reset_rate_limiter()
    yield
    reset_desktop_voice_controller()
    reset_chat_orchestrator()
    reset_platform_manager()
    reset_security_manager()
    reset_token_manager()
    reset_rate_limiter()


class TestDesktopBootstrapAuth:
    def test_loopback_bootstrap_succeeds_and_registers_device(self):
        client = TestClient(app, client=("127.0.0.1", 51234))
        did = str(uuid.uuid4())
        resp = client.post(
            "/api/v1/auth/desktop-bootstrap",
            json={"device_id": did, "device_name": "Test Desktop"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["token"].startswith("hlk.")
        assert data["device_id"] == did

        verify = client.get(
            "/api/v1/auth/verify",
            headers={"Authorization": f"Bearer {data['token']}", "X-Device-Id": did},
        )
        assert verify.status_code == 200
        assert verify.json()["authenticated"] is True

    def test_non_loopback_bootstrap_is_rejected(self):
        client = TestClient(app, client=("192.168.1.44", 51234))
        resp = client.post("/api/v1/auth/desktop-bootstrap", json={})
        assert resp.status_code == 403

    def test_blackout_blocks_bootstrap(self):
        get_security_manager().set_privacy_mode(PrivacyMode.BLACKOUT)
        client = TestClient(app, client=("127.0.0.1", 51234))
        resp = client.post("/api/v1/auth/desktop-bootstrap", json={})
        assert resp.status_code == 403


class TestVisualizationServiceAndRoutes:
    def test_detect_visualization_intents(self):
        assert detect_visualization_intent("Draw a flowchart of user authentication").requested is True
        assert detect_visualization_intent("Show me a system architecture diagram").kind == "architecture"
        assert detect_visualization_intent("Plot a bar chart of monthly revenue").kind == "chart"
        assert detect_visualization_intent("Explain how DNS works visually").requested is True
        assert detect_visualization_intent("What time is it?").requested is False
        assert detect_visualization_intent("Show me my emails").requested is False

    def test_extracts_mermaid_from_reply_without_ai_call(self):
        mock_provider = MagicMock()
        svc = VisualizationService(ai_provider=mock_provider)
        spec = svc.generate(
            "Draw a diagram",
            assistant_reply="Here is the flow:\n```mermaid\nflowchart TD\n  A[Start] --> B[End]\n```",
        )
        assert spec.type == "mermaid"
        assert "flowchart TD" in (spec.mermaid_code or "")
        mock_provider.generate_structured.assert_not_called()

    def test_svg_sanitization_strips_scripts_and_events(self):
        dirty = '<svg viewBox="0 0 100 100" onload="alert(1)"><script>evil()</script><circle cx="50" cy="50" r="20" onclick="hack()"/></svg>'
        cleaned = sanitize_svg(dirty)
        assert "<script" not in cleaned.lower()
        assert "onload" not in cleaned.lower()
        assert "onclick" not in cleaned.lower()
        assert "<circle" in cleaned

    def test_visualization_routes_require_auth_and_generate_chart_and_steps(self):
        client = TestClient(app)
        assert client.post("/api/v1/visualizations/detect", json={"message": "draw chart"}).status_code == 401

        token, _ = get_token_manager().issue_token(subject="desktop", scope="desktop")
        headers = {"Authorization": f"Bearer {token}"}

        fake_steps = json.dumps(
            {
                "render_type": "steps",
                "kind": "visual_explanation",
                "title": "How DNS Resolution Works",
                "subtitle": "Step-by-step lookup",
                "summary": "Resolves domain names into IP addresses hierarchically.",
                "steps": [
                    {"step_number": 1, "title": "Browser Cache", "description": "Check local cache.", "tag": "Local"},
                    {"step_number": 2, "title": "Recursive Resolver", "description": "Query ISP/public resolver.", "tag": "Network"},
                ],
            }
        )
        with patch("backend.services.visualization_service.get_ai_manager") as mock_mgr:
            mock_mgr.return_value.generate_structured.return_value = fake_steps
            gen_resp = client.post(
                "/api/v1/visualizations/generate",
                json={"message": "Explain how DNS works visually"},
                headers=headers,
            )
        assert gen_resp.status_code == 200
        body = gen_resp.json()
        assert body["type"] == "steps"
        assert len(body["steps"]) == 2

    def test_chat_response_includes_visualization_intent(self):
        client = TestClient(app)
        token, _ = get_token_manager().issue_token(subject="desktop", scope="desktop")
        resp = client.post(
            "/api/v1/chat",
            json={"message": "what time is it"},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert "visualization_intent" in data
        assert data["visualization_intent"]["requested"] is False


class TestDesktopVoiceLifecycleAndRoutes:
    def test_voice_status_and_blackout_guard(self):
        client = TestClient(app)
        assert client.get("/api/v1/voice/status").status_code == 401

        token, _ = get_token_manager().issue_token(subject="desktop", scope="desktop")
        headers = {"Authorization": f"Bearer {token}"}

        status_resp = client.get("/api/v1/voice/status", headers=headers)
        assert status_resp.status_code == 200
        assert status_resp.json()["state"] == "IDLE"
        assert status_resp.json()["mic_capturing"] is False

        get_security_manager().set_privacy_mode(PrivacyMode.BLACKOUT)
        start_resp = client.post("/api/v1/voice/start", json={}, headers=headers)
        assert start_resp.status_code == 403
        speak_resp = client.post("/api/v1/voice/speak", json={"text": "hello"}, headers=headers)
        assert speak_resp.status_code == 403

    def test_single_mic_session_graceful_close_and_reopen(self):
        """Covers Lifecycle Scenario: start -> verify capturing -> close frontend -> mic stops, backend stays alive -> reopen -> single session."""
        ctrl = DesktopVoiceController(lease_ttl_seconds=8.0)

        mock_tts = MagicMock()
        mock_stt = MagicMock()
        # Block listen_once cleanly until cancel() is called
        import threading
        cancelled_ev = threading.Event()
        mock_stt.cancel.side_effect = cancelled_ev.set
        mock_stt.reset_cancel.side_effect = cancelled_ev.clear

        def fake_listen_once(**_kwargs):
            from frontend.services.stt_service import STTServiceCancelled
            cancelled_ev.wait(timeout=2.0)
            raise STTServiceCancelled("cancelled")

        mock_stt.listen_once.side_effect = fake_listen_once

        mock_engine = MagicMock()
        mock_engine.is_microphone_active = False

        def fake_start_fd():
            mock_engine.is_microphone_active = True
            ctrl._on_voice_state_change(VoiceState.LISTENING, "Listening...")

        def fake_stop_fd():
            mock_engine.is_microphone_active = False

        mock_engine.start_full_duplex.side_effect = fake_start_fd
        mock_engine.stop_full_duplex.side_effect = fake_stop_fd
        mock_engine.state = VoiceState.LISTENING

        ctrl._tts = mock_tts
        ctrl._stt = mock_stt
        ctrl._voice_engine = mock_engine
        ctrl._privacy_subscribed = True

        # 1. Frontend window 1 starts mic
        st1 = ctrl.start(session_id="sess-1", client_id="win-1")
        assert st1["active"] is True
        assert st1["mic_capturing"] is True
        assert st1["state"] == "LISTENING"
        assert st1["owner_client_id"] == "win-1"
        vsid1 = st1["voice_session_id"]

        # 2. Duplicate start does NOT create duplicate audio stream or second worker
        st_dup = ctrl.start(session_id="sess-1", client_id="win-1")
        assert st_dup["voice_session_id"] == vsid1
        assert mock_engine.start_full_duplex.call_count == 1

        # 3. Frontend window 1 closes -> sends stop(client_id="win-1")
        st_closed = ctrl.stop(client_id="win-1")
        assert st_closed["active"] is False
        assert st_closed["mic_capturing"] is False
        assert st_closed["state"] == "IDLE"
        assert mock_engine.stop_full_duplex.call_count == 1
        assert mock_engine.is_microphone_active is False

        # 4. Reopened frontend window 2 starts listening -> single new session
        st2 = ctrl.start(session_id="sess-1", client_id="win-2")
        assert st2["active"] is True
        assert st2["mic_capturing"] is True
        assert st2["owner_client_id"] == "win-2"
        assert st2["voice_session_id"] != vsid1
        assert mock_engine.start_full_duplex.call_count == 2

        ctrl.stop(force=True)

    def test_unexpected_disconnect_and_lease_expiration_stop_mic(self):
        ctrl = DesktopVoiceController(lease_ttl_seconds=3.0)
        mock_tts = MagicMock()
        mock_stt = MagicMock()
        mock_stt.listen_once.return_value = ""
        mock_engine = MagicMock()
        mock_engine.is_microphone_active = True
        mock_engine.stop_full_duplex.side_effect = lambda: setattr(mock_engine, "is_microphone_active", False)
        ctrl._tts = mock_tts
        ctrl._stt = mock_stt
        ctrl._voice_engine = mock_engine
        ctrl._privacy_subscribed = True

        ctrl.start(client_id="crash-win")
        assert ctrl.get_status()["mic_capturing"] is True

        # Simulating WS disconnect callback stops mic cleanly
        stopped = ctrl.on_client_disconnected("crash-win")
        assert stopped is True
        assert ctrl.get_status()["active"] is False
        assert ctrl.get_status()["mic_capturing"] is False

        # Also verify lease expiry forces stop if heartbeat stops arriving
        ctrl.start(client_id="hung-win")
        with ctrl._lock:
            ctrl._lease_expires_at = time.monotonic() - 1.0
        time.sleep(2.3)
        assert ctrl.get_status()["active"] is False
        assert ctrl.get_status()["mic_capturing"] is False

    def test_speaking_without_active_mic_never_leaks_listening_state(self):
        ctrl = DesktopVoiceController()
        mock_engine = MagicMock()
        mock_engine.is_microphone_active = False
        ctrl._voice_engine = mock_engine
        ctrl._tts = MagicMock()
        ctrl._stt = MagicMock()
        ctrl._privacy_subscribed = True

        # Simulate RealTimeVoiceEngine._finish_speak_state attempting to set LISTENING when mic is OFF
        ctrl._on_voice_state_change(VoiceState.SPEAKING, "Speaking response")
        assert ctrl.get_status()["state"] == "SPEAKING"

        ctrl._on_voice_state_change(VoiceState.LISTENING, "Speak naturally")
        # Must be clamped back to IDLE/Standby since mic is NOT capturing
        assert ctrl.get_status()["state"] == "IDLE"
        assert ctrl.get_status()["mic_capturing"] is False

    def test_http_voice_stop_accepts_keepalive_json_and_preserves_backend(self):
        client = TestClient(app)
        token, _ = get_token_manager().issue_token(subject="desktop", scope="desktop")
        headers = {"Authorization": f"Bearer {token}"}

        ctrl = get_desktop_voice_controller()
        with patch.object(ctrl, "stop", wraps=ctrl.stop) as spy_stop:
            resp = client.post(
                "/api/v1/voice/stop",
                content=json.dumps({"client_id": "win-test-99"}),
                headers=headers,
            )
            assert resp.status_code == 200
            spy_stop.assert_called_once_with(client_id="win-test-99", force=False)

        # Backend remains healthy after frontend voice stop
        assert client.get("/health").status_code == 200
