"""Comprehensive security tests for Phase 1 Task 1.1: API & WebSocket Authentication,

BLACKOUT privacy enforcement, Rate Limiting, and Desktop/Mobile Client Compatibility.
"""

from __future__ import annotations

import os
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.core.config import get_settings
from backend.main import app
from backend.memory.managers.chat_orchestrator import ChatOrchestrator, reset_chat_orchestrator
from backend.platform.manager import reset_platform_manager
from backend.security import (
    PrivacyBlackoutError,
    PrivacyMode,
    SecretSanitizer,
    get_security_manager,
    get_token_manager,
    mint_signed_token,
    reset_rate_limiter,
    reset_security_manager,
    reset_token_manager,
)
from frontend.services.api_client import APIClient, APIClientError


@pytest.fixture(autouse=True)
def clean_security_state():
    reset_chat_orchestrator()
    reset_platform_manager()
    reset_security_manager()
    reset_token_manager()
    reset_rate_limiter()
    yield
    reset_chat_orchestrator()
    reset_platform_manager()
    reset_security_manager()
    reset_token_manager()
    reset_rate_limiter()


class TestHTTPAuthentication:
    """Verify protected HTTP endpoints enforce Bearer auth while public health stays open."""

    @pytest.mark.parametrize(
        "method,path,payload",
        [
            ("POST", "/api/v1/chat", {"message": "what time is it"}),
            ("POST", "/api/v1/chat/stream", {"message": "what time is it"}),
            ("GET", "/api/v1/platform/status", None),
            ("POST", "/api/v1/security/privacy-mode", {"mode": "PRIVATE"}),
            ("POST", "/api/v1/mobile/telemetry", {"network_type": "wifi"}),
            ("POST", "/api/v1/mobile/contacts", {"contacts": []}),
            ("POST", "/api/v1/mobile/camera/analyze", {"frame": "aGVsbG8gd29ybGQ="}),
            ("POST", "/api/v1/mobile/tts", {"text": "hello"}),
            ("POST", "/api/v1/mobile/voice/transcribe", {"audio": "aGVsbG8gd29ybGQ="}),
            ("GET", "/api/v1/auth/verify", None),
        ],
    )
    def test_missing_and_invalid_tokens_rejected_with_401(self, method, path, payload):
        client = TestClient(app)

        # 1. Missing Authorization header
        resp_missing = client.request(method, path, json=payload)
        assert resp_missing.status_code == 401
        assert "bearer" in resp_missing.headers.get("www-authenticate", "").lower()

        # 2. Invalid Bearer token
        resp_invalid = client.request(
            method,
            path,
            json=payload,
            headers={"Authorization": "Bearer totally_invalid_token_12345"},
        )
        assert resp_invalid.status_code == 401

        # 3. Tampered signed hlk. token
        valid_token, _ = get_token_manager().issue_token(subject="user1", scope="mobile")
        tampered = valid_token[:-4] + ("AAAA" if valid_token[-4:] != "AAAA" else "BBBB")
        resp_tampered = client.request(
            method,
            path,
            json=payload,
            headers={"Authorization": f"Bearer {tampered}"},
        )
        assert resp_tampered.status_code == 401

    def test_expired_token_rejected_with_401(self):
        client = TestClient(app)
        secret = get_token_manager().get_signing_secret()
        expired_token, _ = mint_signed_token(
            secret,
            subject="mobile-1",
            scope="mobile",
            ttl_seconds=10,
            now=time.time() - 120,
        )
        resp = client.get(
            "/api/v1/platform/status",
            headers={"Authorization": f"Bearer {expired_token}"},
        )
        assert resp.status_code == 401
        assert "expired" in resp.json()["detail"].lower()

    def test_valid_bearer_token_succeeds_and_health_stays_public(self):
        client = TestClient(app)

        # Public health endpoints require no auth
        assert client.get("/health").status_code == 200
        assert client.get("/api/v1/health").status_code == 200

        # Valid signed token succeeds
        token, _ = get_token_manager().issue_token(subject="desktop", scope="desktop")
        headers = {"Authorization": f"Bearer {token}"}
        assert client.get("/api/v1/platform/status", headers=headers).status_code == 200
        verify_resp = client.get("/api/v1/auth/verify", headers=headers)
        assert verify_resp.status_code == 200
        assert verify_resp.json()["authenticated"] is True
        assert verify_resp.json()["subject"] == "desktop"

        chat_resp = client.post(
            "/api/v1/chat",
            json={"message": "what time is it"},
            headers=headers,
        )
        assert chat_resp.status_code == 200


class TestMobilePairingAndPWA:
    """Verify one-time pairing codes, PIN pairing, and PWA secret isolation."""

    def test_pairing_code_exchange_is_one_time(self):
        client = TestClient(app)
        code, ttl = get_token_manager().create_pairing_code(ttl_seconds=120)
        assert ttl == 120

        # Valid exchange issues signed token
        resp = client.post("/api/v1/auth/pair", json={"pairing_code": code, "device_name": "pixel-9"})
        assert resp.status_code == 200
        data = resp.json()
        assert data["token"].startswith("hlk.")
        assert data["token_type"] == "Bearer"

        # Issued token works against protected endpoints
        verify = client.get("/api/v1/auth/verify", headers={"Authorization": f"Bearer {data['token']}"})
        assert verify.status_code == 200
        assert verify.json()["subject"] == "pixel-9"

        # Reusing the same pairing code fails
        reuse = client.post("/api/v1/auth/pair", json={"pairing_code": code})
        assert reuse.status_code == 401

    def test_pin_pairing_works_when_configured(self):
        sec = get_security_manager()
        sec.authenticator.set_pin("4829")
        client = TestClient(app)

        bad_pin = client.post("/api/v1/auth/pair", json={"pin": "0000"})
        assert bad_pin.status_code == 401

        good_pin = client.post("/api/v1/auth/pair", json={"pin": "4829", "device_name": "watch"})
        assert good_pin.status_code == 200
        assert good_pin.json()["token"].startswith("hlk.")

    def test_mobile_pwa_contains_no_embedded_secret_and_supports_subprotocol_ws(self):
        client = TestClient(app)
        html_resp = client.get("/mobile")
        assert html_resp.status_code == 200
        assert "authCredentialInput" in html_resp.text

        app_js = Path("d:/Hey Luck/frontend/mobile/app.js").read_text(encoding="utf-8")
        # Must never embed a permanent key or secret literal
        assert "HEY_LUCK_API_KEY" not in app_js
        assert "bearer." in app_js
        assert "/api/v1/auth/pair" in app_js

        # Simulate mobile pairing -> WS connection using Sec-WebSocket-Protocol
        code, _ = get_token_manager().create_pairing_code()
        pair_resp = client.post("/api/v1/auth/pair", json={"pairing_code": code})
        token = pair_resp.json()["token"]

        with client.websocket_connect(
            "/api/v1/stream",
            subprotocols=["hey-luck-v1", f"bearer.{token}"],
        ) as ws:
            init_msg = ws.receive_json()
            assert init_msg["type"] == "privacy_mode"


class TestWebSocketSecurity:
    """Verify WebSocket rejects missing/invalid/expired auth even when env keys are empty."""

    def test_websocket_rejects_unauthenticated_when_env_keys_empty(self):
        with patch.dict(os.environ, {"HEY_LUCK_API_KEY": ""}):
            client = TestClient(app)
            with pytest.raises(Exception):
                with client.websocket_connect("/api/v1/stream"):
                    pass

    def test_websocket_rejects_expired_token(self):
        secret = get_token_manager().get_signing_secret()
        expired, _ = mint_signed_token(secret, subject="old", ttl_seconds=5, now=time.time() - 60)
        client = TestClient(app)
        with pytest.raises(Exception):
            with client.websocket_connect(f"/api/v1/stream?token={expired}"):
                pass

    def test_websocket_validates_malformed_base64_and_blackout(self):
        token, _ = get_token_manager().issue_token(subject="mobile-ws", scope="mobile")
        client = TestClient(app)
        with client.websocket_connect(
            "/api/v1/stream",
            headers={"Authorization": f"Bearer {token}"},
        ) as ws:
            _ = ws.receive_json()

            # Non-base64 payload rejected
            ws.send_json({"type": "audio_chunk", "payload": "!!!not-base64!!!"})
            err = ws.receive_json()
            assert err["type"] == "error"

            # Trigger BLACKOUT and verify audio/camera/location are blocked
            get_security_manager().set_privacy_mode(PrivacyMode.BLACKOUT)
            _ = ws.receive_json()  # privacy_mode broadcast

            ws.send_json({"type": "audio_chunk", "payload": "AAAA"})
            err_audio = ws.receive_json()
            assert err_audio["type"] == "error"
            assert "BLACKOUT" in err_audio["message"]

            ws.send_json({"type": "camera_frame", "payload": "AAAA"})
            err_cam = ws.receive_json()
            assert err_cam["status"] == "blackout"


class TestBlackoutAndSettingsWiring:
    """Verify BLACKOUT guard in handle_stream and SecurityManager settings initialization."""

    def test_security_manager_loads_settings_on_init(self):
        reset_security_manager()
        mock_settings = MagicMock()
        mock_settings.privacy_mode = "PRIVATE"
        mock_settings.allow_voice_recording = True
        mock_settings.device_auth_required_for_high_risk = True
        mock_settings.device_auth_pin_hash = ""

        with patch("backend.core.config.get_settings", return_value=mock_settings):
            sec = get_security_manager()
            assert sec.privacy_mode == PrivacyMode.PRIVATE
            assert sec.voice_privacy.allow_voice_recording is True
            assert sec.authenticator.required_for_high_risk is True

    def test_handle_stream_and_http_chat_blocked_in_blackout(self):
        get_security_manager().set_privacy_mode(PrivacyMode.BLACKOUT)
        orch = ChatOrchestrator()
        with pytest.raises(PrivacyBlackoutError):
            list(orch.handle_stream("what time is it", fast_path=True))

        token, _ = get_token_manager().issue_token(subject="desktop")
        client = TestClient(app, headers={"Authorization": f"Bearer {token}"})
        resp_chat = client.post("/api/v1/chat", json={"message": "what time is it"})
        assert resp_chat.status_code == 403
        resp_stream = client.post("/api/v1/chat/stream", json={"message": "what time is it"})
        assert resp_stream.status_code == 403


class TestRateLimitingAndSanitization:
    """Verify HTTP and WebSocket rate limiting and token redaction."""

    def test_http_auth_rate_limit_returns_429(self):
        settings = get_settings()
        with patch.object(settings, "rate_limit_enabled", True), \
             patch.object(settings, "rate_limit_auth_per_minute", 3):
            client = TestClient(app)
            for _ in range(3):
                r = client.post("/api/v1/auth/pair", json={"pairing_code": "wrong_code"})
                assert r.status_code == 401
            r4 = client.post("/api/v1/auth/pair", json={"pairing_code": "wrong_code"})
            assert r4.status_code == 429
            assert "Retry-After" in r4.headers

    def test_ws_rate_limit_emits_rate_limited_error(self):
        settings = get_settings()
        token, _ = get_token_manager().issue_token(subject="ws-flood")
        with patch.object(settings, "rate_limit_enabled", True), \
             patch.object(settings, "rate_limit_ws_messages_per_second", 2):
            client = TestClient(app)
            with client.websocket_connect(
                "/api/v1/stream",
                headers={"Authorization": f"Bearer {token}"},
            ) as ws:
                _ = ws.receive_json()
                ws.send_json({"type": "client_ping", "timestamp": 1.0})
                assert ws.receive_json()["type"] == "server_pong"
                ws.send_json({"type": "client_ping", "timestamp": 2.0})
                assert ws.receive_json()["type"] == "server_pong"
                ws.send_json({"type": "client_ping", "timestamp": 3.0})
                err = ws.receive_json()
                assert err["type"] == "error"
                assert err.get("code") == "rate_limited"

    def test_secret_sanitizer_redacts_tokens_and_pairing_urls(self):
        token, _ = get_token_manager().issue_token(subject="audit-test")
        msg = f"GET /api/v1/stream?token={token}&pair=secret_pair_code Authorization: Bearer {token}"
        redacted = SecretSanitizer.sanitize_text(msg)
        assert token not in redacted
        assert "secret_pair_code" not in redacted


class TestDesktopAPIClientAuthCompatibility:
    """Verify APIClient sends Bearer auth headers and surfaces 401/429 cleanly."""

    def test_api_client_attaches_bearer_token_and_handles_401(self):
        token, _ = get_token_manager().issue_token(subject="desktop-test", scope="desktop")
        api = APIClient(base_url="http://127.0.0.1:8000", api_token=token)

        mock_resp_ok = MagicMock(spec=httpx.Response)
        mock_resp_ok.status_code = 200
        mock_resp_ok.json.return_value = {"reply": "Hello!", "tools_used": []}

        with patch("httpx.Client") as mock_client_cls:
            mock_client = mock_client_cls.return_value.__enter__.return_value
            mock_client.post.return_value = mock_resp_ok

            reply, tools = api.chat_detailed("Hi")
            assert reply == "Hello!"
            assert tools == []
            sent_headers = mock_client.post.call_args.kwargs.get("headers", {})
            assert sent_headers.get("Authorization") == f"Bearer {token}"

            # 401 surfaces clear APIClientError
            mock_resp_401 = MagicMock(spec=httpx.Response)
            mock_resp_401.status_code = 401
            mock_client.post.return_value = mock_resp_401
            with pytest.raises(APIClientError, match="Authentication failed"):
                api.chat("Hi")

    def test_api_client_mints_loopback_token_automatically(self):
        api = APIClient(base_url="http://127.0.0.1:8000")
        headers = api._get_auth_headers()
        assert "Authorization" in headers
        assert headers["Authorization"].startswith("Bearer hlk.")
        # Verify the token minted by APIClient validates on backend APITokenManager
        raw_token = headers["Authorization"].split(" ", 1)[1]
        claims = get_token_manager().verify_token(raw_token)
        assert claims.subject == "desktop"



class TestPartASecurityHardening:
    """Tests for Part A security review hardening fixes."""

    def test_blackout_exit_blocked_for_remote_caller_and_enforces_pin_lockout(self):
        sec = get_security_manager()
        sec.authenticator.set_pin("2468")
        sec.set_privacy_mode(PrivacyMode.BLACKOUT)
        token, _ = get_token_manager().issue_token(subject="mobile-1", scope="mobile")
        client = TestClient(app, headers={"Authorization": f"Bearer {token}"})

        try:
            # Exiting BLACKOUT without PIN must fail (403)
            resp_no_pin = client.post("/api/v1/security/privacy-mode", json={"mode": "NORMAL"})
            assert resp_no_pin.status_code == 403
            assert sec.privacy_mode == PrivacyMode.BLACKOUT

            # Wrong PINs trigger lockout (5 failures -> 429)
            for _ in range(5):
                resp_wrong = client.post(
                    "/api/v1/security/privacy-mode",
                    json={"mode": "NORMAL", "pin": "0000"},
                )
                assert resp_wrong.status_code == 403

            resp_locked = client.post(
                "/api/v1/security/privacy-mode",
                json={"mode": "NORMAL", "pin": "2468"},
            )
            assert resp_locked.status_code == 429
            assert sec.privacy_mode == PrivacyMode.BLACKOUT

            # Reset lockout state and exit BLACKOUT with valid PIN
            sec.authenticator._pin_failures = 0
            sec.authenticator._pin_locked_until = 0.0
            resp_ok = client.post(
                "/api/v1/security/privacy-mode",
                json={"mode": "NORMAL", "pin": "2468"},
            )
            assert resp_ok.status_code == 200
            assert sec.privacy_mode == PrivacyMode.NORMAL
        finally:
            sec.authenticator._pin_failures = 0
            sec.authenticator._pin_locked_until = 0.0
            sec.authenticator._pin_hash = None
            sec.authenticator._salt = None
            sec.set_privacy_mode(PrivacyMode.NORMAL)

    def test_pin_lockout_on_pair_endpoint(self):
        sec = get_security_manager()
        sec.authenticator.set_pin("1357")
        client = TestClient(app)
        try:
            for _ in range(5):
                r = client.post("/api/v1/auth/pair", json={"pin": "9999"})
                assert r.status_code == 401
            r_locked = client.post("/api/v1/auth/pair", json={"pin": "1357"})
            assert r_locked.status_code == 429
            assert "Retry-After" in r_locked.headers
        finally:
            sec.authenticator._pin_failures = 0
            sec.authenticator._pin_locked_until = 0.0
            sec.authenticator._pin_hash = None
            sec.authenticator._salt = None

    def test_auth_revoke_invalidates_active_token(self):
        token, _ = get_token_manager().issue_token(subject="revoke-me", scope="mobile")
        client = TestClient(app, headers={"Authorization": f"Bearer {token}"})

        r1 = client.get("/api/v1/platform/status")
        assert r1.status_code == 200

        r_rev = client.post("/api/v1/auth/revoke")
        assert r_rev.status_code == 200
        assert r_rev.json().get("revoked") is True

        r2 = client.get("/api/v1/platform/status")
        assert r2.status_code == 401

    def test_ws_does_not_echo_bearer_subprotocol_and_blocks_permission_in_blackout(self):
        from starlette.datastructures import Headers
        from backend.security.token_auth import extract_ws_credentials

        token, _ = get_token_manager().issue_token(subject="ws-proto", scope="mobile")

        class _FakeWS:
            def __init__(self, headers, query_params=None):
                self.headers = Headers(headers)
                self.query_params = query_params or {}

        ws_only_bearer = _FakeWS({"sec-websocket-protocol": f"bearer.{token}"})
        cred, accepted_proto = extract_ws_credentials(ws_only_bearer)
        assert cred == token
        assert accepted_proto is None

        ws_with_app_proto = _FakeWS({"sec-websocket-protocol": f"hey-luck-v1, bearer.{token}"})
        cred2, accepted_proto2 = extract_ws_credentials(ws_with_app_proto)
        assert cred2 == token
        assert accepted_proto2 == "hey-luck-v1"

        sec = get_security_manager()
        sec.set_privacy_mode(PrivacyMode.BLACKOUT)
        try:
            client = TestClient(app)
            with client.websocket_connect(
                "/api/v1/stream",
                subprotocols=["hey-luck-v1", f"bearer.{token}"],
            ) as ws:
                welcome = ws.receive_json()
                assert welcome["type"] == "privacy_mode"
                ws.send_json({
                    "type": "permission_response",
                    "action_id": "act-1",
                    "approved": True,
                })
                err = ws.receive_json()
                assert err["type"] == "error"
                assert "blackout" in err.get("message", "").lower()
        finally:
            sec.set_privacy_mode(PrivacyMode.NORMAL)

    def test_blackout_blocks_prohibited_tools_and_orchestrator_forwards_auth_context(self):
        from backend.security.types import AuthContext, AuthSource
        from backend.tools.tool_registry import ToolRegistry
        from backend.tools.tools import register_default_tools
        from backend.tools.tool_executor import ToolExecutor
        from backend.tools.tool_schema import ToolRequest

        sec = get_security_manager()
        registry = ToolRegistry()
        register_default_tools(registry)
        executor = ToolExecutor(registry=registry)

        sec.set_privacy_mode(PrivacyMode.BLACKOUT)
        try:
            res_cmd = executor.execute(
                ToolRequest(tool_name="execute_terminal_command", arguments={"command": "echo hi"}),
                confirmed=True,
                auth_context=AuthContext(source=AuthSource.API, confirmed=True, device_authenticated=True),
            )
            assert res_cmd.success is False
            assert "blackout" in (res_cmd.error or "").lower()

            res_mail = executor.execute(
                ToolRequest(
                    tool_name="send_email",
                    arguments={"to": "a@example.com", "subject": "Hi", "body": "Test"},
                ),
                confirmed=True,
                auth_context=AuthContext(source=AuthSource.API, confirmed=True, device_authenticated=True),
            )
            assert res_mail.success is False
            assert "blackout" in (res_mail.error or "").lower()
        finally:
            sec.set_privacy_mode(PrivacyMode.NORMAL)

        # Verify ChatOrchestrator.handle passes auth_context into ToolExecutor.execute
        mock_executor = MagicMock()
        mock_executor.execute.return_value = MagicMock(
            success=True, result="ok", error=None, verified=True, metadata={}
        )
        mock_ai = MagicMock()
        mock_ai.generate_reply.side_effect = [
            ("", [{"name": "get_time", "args": {}}]),
            ("It is 10:00 AM.", []),
        ]
        orch = ChatOrchestrator(ai_provider=mock_ai, tool_executor=mock_executor)
        ctx = AuthContext(source=AuthSource.API, user_id="dev-1", device_authenticated=True)
        reply = orch.handle("what time is it", auth_context=ctx)
        assert "10:00 AM" in reply
        mock_executor.execute.assert_called_once()
        assert mock_executor.execute.call_args.kwargs.get("auth_context") is ctx
