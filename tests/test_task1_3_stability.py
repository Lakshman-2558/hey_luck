"""Task 1.3 regression tests: SSL startup, mobile transcription, mobile tools, PyAudio concurrency, shutdown, sanitizer, requirements, and provider tool schemas."""

from __future__ import annotations

import base64
import datetime
import json
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, PropertyMock, patch

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from fastapi.testclient import TestClient

from backend.ai.manager import AIProviderManager
from backend.ai.providers.generic_http import GenericHTTPProvider
from backend.ai.providers.local_ollama import LocalOllamaProvider
from backend.ai.types import AIMode, AIProviderError, ProviderType
from backend.core.config import PROJECT_ROOT, get_settings
from backend.core.network import ensure_ssl_certificates, validate_ssl_certificate_pair
from backend.main import app
from backend.memory.managers.chat_orchestrator import ChatOrchestrator
from backend.memory.short_term.session_manager import SessionManager
from backend.memory.storage.storage import MemoryRepository
from backend.platform.manager import get_platform_manager, reset_platform_manager
from backend.platform.types import Geolocation, PlatformCapability, PlatformType
from backend.rag.security import is_sensitive_path
from backend.security import (
    PrivacyMode,
    get_security_manager,
    get_token_manager,
    reset_rate_limiter,
    reset_security_manager,
    reset_token_manager,
)
from backend.tools.tool_registry import ToolRegistry
from backend.tools.tool_schema import PermissionLevel, ToolParameter, ToolResult, ToolSchema, normalize_tools_for_openai
from backend.tools.tools.mobile_tools import (
    get_current_location_handler,
    search_contacts_handler,
    send_mobile_notification_handler,
)
from backend.voice.audio_input import AudioInput
from backend.voice.audio_lifecycle import AudioLifecycleManager, get_audio_lifecycle_manager
from frontend.services.stt_service import STTService, STTServiceCancelled, STTServiceError
from scripts.run_backend import StartupConfigurationError, build_uvicorn_kwargs, parse_args


@pytest.fixture(autouse=True)
def _clean_singletons():
    reset_security_manager()
    reset_token_manager()
    reset_rate_limiter()
    reset_platform_manager()
    yield
    reset_security_manager()
    reset_token_manager()
    reset_rate_limiter()
    reset_platform_manager()


# ---------------------------------------------------------------------------
# 1. SSL/TLS Configuration and Startup
# ---------------------------------------------------------------------------


class TestSSLStartup:
    def test_ssl_disabled_preserves_http_kwargs(self):
        kwargs = build_uvicorn_kwargs(host="127.0.0.1", port=8000, is_ssl=False)
        assert kwargs["host"] == "127.0.0.1"
        assert kwargs["port"] == 8000
        assert "ssl_certfile" not in kwargs
        assert "ssl_keyfile" not in kwargs

    def test_parse_args_supports_ssl_and_network_flags(self):
        args = parse_args(["--host", "0.0.0.0", "--port", "8443", "--ssl"])
        assert args.host == "0.0.0.0"
        assert args.port == 8443
        assert args.ssl is True

    def test_ensure_ssl_certificates_uses_settings_and_validates_pair(self, tmp_path):
        cert_file, key_file = ensure_ssl_certificates(ssl_dir=tmp_path)
        assert Path(cert_file).exists()
        assert Path(key_file).exists()
        # Re-validating existing pair returns same resolved paths cleanly
        cert2, key2 = ensure_ssl_certificates(ssl_dir=tmp_path, strict_existing=True)
        assert cert2 == cert_file
        assert key2 == key_file
        # Verify RAG security excludes data/ssl and .pem/.key artifacts
        blocked_cert, _ = is_sensitive_path(PROJECT_ROOT / "data" / "ssl" / "cert.pem")
        blocked_key, _ = is_sensitive_path(PROJECT_ROOT / "data" / "ssl" / "key.pem")
        assert blocked_cert and blocked_key

    def test_ssl_enabled_builds_uvicorn_https_kwargs(self, tmp_path):
        cert_file, key_file = ensure_ssl_certificates(ssl_dir=tmp_path)
        kwargs = build_uvicorn_kwargs(
            host="0.0.0.0",
            port=8000,
            is_ssl=True,
            certfile=cert_file,
            keyfile=key_file,
        )
        assert kwargs["ssl_certfile"] == cert_file
        assert kwargs["ssl_keyfile"] == key_file

    def test_missing_or_invalid_cert_never_downgrades_to_http(self, tmp_path):
        # Missing custom certificate
        with pytest.raises(StartupConfigurationError, match="Refusing insecure HTTP fallback"):
            build_uvicorn_kwargs(
                host="0.0.0.0",
                port=8000,
                is_ssl=True,
                certfile=str(tmp_path / "missing_cert.pem"),
                keyfile=str(tmp_path / "missing_key.pem"),
            )

        # Invalid/corrupt certificate file
        bad_cert = tmp_path / "bad_cert.pem"
        bad_key = tmp_path / "bad_key.pem"
        bad_cert.write_text("NOT A VALID PEM", encoding="utf-8")
        bad_key.write_text("NOT A VALID KEY", encoding="utf-8")
        with pytest.raises(StartupConfigurationError):
            build_uvicorn_kwargs(
                host="0.0.0.0",
                port=8000,
                is_ssl=True,
                certfile=str(bad_cert),
                keyfile=str(bad_key),
            )

        # Expired certificate rejected cleanly
        priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        now = datetime.datetime.now(datetime.timezone.utc)
        sub = issuer = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Expired Test")])
        exp_cert = (
            x509.CertificateBuilder()
            .subject_name(sub)
            .issuer_name(issuer)
            .public_key(priv.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(days=10))
            .not_valid_after(now - datetime.timedelta(days=1))
            .sign(priv, hashes.SHA256())
        )
        exp_cert_p = tmp_path / "exp_cert.pem"
        exp_key_p = tmp_path / "exp_key.pem"
        exp_cert_p.write_bytes(exp_cert.public_bytes(serialization.Encoding.PEM))
        exp_key_p.write_bytes(
            priv.private_bytes(
                encoding=serialization.Encoding.PEM,
                format=serialization.PrivateFormat.PKCS8,
                encryption_algorithm=serialization.NoEncryption(),
            )
        )
        with pytest.raises(ValueError, match="expired"):
            validate_ssl_certificate_pair(exp_cert_p, exp_key_p)

    def test_cert_generation_failure_raises_startup_error(self):
        with patch("scripts.run_backend.ensure_ssl_certificates", side_effect=OSError("disk full")):
            with pytest.raises(StartupConfigurationError, match="Refusing insecure HTTP fallback"):
                build_uvicorn_kwargs(host="0.0.0.0", port=8000, is_ssl=True)


# ---------------------------------------------------------------------------
# 2. Mobile Transcription – Provider-Agnostic Integration
# ---------------------------------------------------------------------------


class TestMobileTranscriptionProviderAgnostic:
    def _auth_client(self) -> TestClient:
        tok, _ = get_token_manager().issue_token(subject="mobile-stt", scope="mobile")
        return TestClient(app, headers={"Authorization": f"Bearer {tok}"})

    def test_mobile_transcription_routes_through_ai_provider_manager(self):
        webm_b64 = base64.b64encode(b"\x1aE\xdf\xa3dummy-webm-audio").decode("ascii")
        mock_ai = MagicMock()
        mock_ai.transcribe_audio.return_value = "Naku time cheppandi"

        with patch("backend.ai.get_ai_manager", return_value=mock_ai):
            resp = self._auth_client().post(
                "/api/v1/mobile/voice/transcribe",
                json={"audio": webm_b64, "language": "te-IN"},
            )

        assert resp.status_code == 200
        assert resp.json() == {"status": "ok", "transcript": "Naku time cheppandi"}
        mock_ai.transcribe_audio.assert_called_once()
        assert mock_ai.transcribe_audio.call_args.kwargs["mime_type"] == "audio/webm"

    def test_mobile_transcription_blackout_missing_creds_unsupported_and_errors(self):
        webm_b64 = base64.b64encode(b"\x1aE\xdf\xa3dummy-webm-audio").decode("ascii")

        # BLACKOUT blocks transcription
        get_security_manager().set_privacy_mode(PrivacyMode.BLACKOUT)
        resp_blk = self._auth_client().post("/api/v1/mobile/voice/transcribe", json={"audio": webm_b64})
        assert resp_blk.status_code == 200
        assert resp_blk.json()["status"] == "blackout"
        get_security_manager().set_privacy_mode(PrivacyMode.NORMAL)

        # ProviderUnavailableError / unsupported provider -> structured error without leaking API key
        local_only_mgr = AIProviderManager(
            local_provider=LocalOllamaProvider(),
            cloud_provider=None,
            mode=AIMode.LOCAL_ONLY,
        )
        with patch.object(local_only_mgr._local, "is_available", return_value=True):
            with patch("backend.ai.get_ai_manager", return_value=local_only_mgr):
                resp_unsup = self._auth_client().post("/api/v1/mobile/voice/transcribe", json={"audio": webm_b64})
        assert resp_unsup.status_code == 200
        assert resp_unsup.json()["status"] == "error"
        assert "do not support audio transcription" in resp_unsup.json()["detail"].lower()

        # Provider failure with secret key in error string is redacted before returning
        mock_fail_ai = MagicMock()
        mock_fail_ai.transcribe_audio.side_effect = AIProviderError(
            "Upstream rejected AIzaSySecretKey12345678901234567890123"
        )
        with patch("backend.ai.get_ai_manager", return_value=mock_fail_ai):
            resp_err = self._auth_client().post("/api/v1/mobile/voice/transcribe", json={"audio": webm_b64})
        body = resp_err.json()
        assert body["status"] == "error"
        assert "AIzaSySecretKey" not in body.get("detail", "")


# ---------------------------------------------------------------------------
# 3. Mobile ToolResult Compatibility
# ---------------------------------------------------------------------------


class TestMobileTools:
    def test_mobile_tools_return_valid_tool_result_on_all_outcomes(self):
        pm = get_platform_manager()

        # Desktop lacks MOBILE_SENSORS / MOBILE_CONTACTS
        pm.set_platform_type(PlatformType.DESKTOP)
        res_loc_miss = get_current_location_handler()
        assert isinstance(res_loc_miss, ToolResult)
        assert res_loc_miss.success is False
        assert "not available" in (res_loc_miss.error or "").lower()

        res_con_miss = search_contacts_handler("Raju")
        assert isinstance(res_con_miss, ToolResult)
        assert res_con_miss.success is False

        # Empty invalid inputs fail cleanly
        assert search_contacts_handler("   ").success is False
        assert send_mobile_notification_handler("", "body").success is False

        # Switch to MOBILE and verify happy paths + unavailable adapter + exceptions
        pm.set_platform_type(PlatformType.MOBILE)
        fake_mobile = MagicMock()
        fake_mobile.get_location.return_value = Geolocation(
            latitude=17.385, longitude=78.4867, accuracy_meters=10.0, altitude=505.0, timestamp=1733340000.0
        )
        fake_mobile.search_contacts.return_value = [
            SimpleNamespace(model_dump=lambda: {"name": "Ravi", "phone": "+919000000000"})
        ]
        fake_notif = MagicMock()
        fake_notif.show_notification.return_value = True

        with patch.object(pm, "get_mobile_capabilities", return_value=fake_mobile), \
             patch.object(pm, "get_notification_platform", return_value=fake_notif):
            r_loc = get_current_location_handler()
            assert r_loc.success is True and r_loc.verified is True
            assert r_loc.result["latitude"] == 17.385

            r_con = search_contacts_handler("Ravi")
            assert r_con.success is True
            assert r_con.result["count"] == 1

            r_not = send_mobile_notification_handler("Hey Luck", "Task complete")
            assert r_not.success is True
            assert r_not.verified is True

        # Unavailable location (permission denied -> None)
        fake_mobile.get_location.return_value = None
        with patch.object(pm, "get_mobile_capabilities", return_value=fake_mobile):
            r_loc_none = get_current_location_handler()
            assert r_loc_none.success is False

        # Exception inside notification adapter -> ToolResult(success=False)
        fake_notif.show_notification.side_effect = RuntimeError("bridge disconnected")
        with patch.object(pm, "get_notification_platform", return_value=fake_notif):
            r_not_err = send_mobile_notification_handler("Hi", "Body")
            assert r_not_err.success is False
            assert "bridge disconnected" in (r_not_err.error or "")


# ---------------------------------------------------------------------------
# 4. PyAudio Concurrency & Native Lifecycle
# ---------------------------------------------------------------------------


class TestAudioLifecycleConcurrency:
    def test_concurrent_stt_initialization_serialized_and_clean_shutdown(self):
        active_concurrent = 0
        max_concurrent = 0
        count_lock = threading.Lock()

        class _FakeMic:
            def __init__(self, **kwargs):
                self.stream = MagicMock()
                self.audio = MagicMock()

            def __enter__(self):
                nonlocal active_concurrent, max_concurrent
                with count_lock:
                    active_concurrent += 1
                    max_concurrent = max(max_concurrent, active_concurrent)
                return self

            def __exit__(self, exc_type, exc, tb):
                nonlocal active_concurrent
                with count_lock:
                    active_concurrent -= 1

        with patch("speech_recognition.Microphone", side_effect=lambda **kw: _FakeMic(**kw)):
            stt_list = [STTService(auto_initialize=False) for _ in range(4)]
            for s in stt_list:
                s._recognizer.adjust_for_ambient_noise = MagicMock()

            threads = [threading.Thread(target=s.initialize_resources) for s in stt_list]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=3.0)

            # Repeated initialization & idempotent shutdown
            for s in stt_list:
                assert s.initialize_resources() is True
                s.shutdown()
                s.shutdown()

            assert max_concurrent == 1

    def test_stt_init_failure_and_unavailable_device_raise_stt_error(self):
        stt = STTService(auto_initialize=False)
        with patch.object(stt._lifecycle, "create_microphone", side_effect=OSError("No input device")):
            assert stt.initialize_resources() is False
            with pytest.raises(STTServiceError, match="Microphone"):
                stt.listen_once()
        stt.shutdown()

    def test_audio_input_safe_stop_and_close(self):
        audio = AudioInput()
        audio.stop_listening()  # safe no-op before start
        audio.close()


# ---------------------------------------------------------------------------
# 5. Desktop Application Shutdown Reliability
# ---------------------------------------------------------------------------


class TestDesktopMainWindowShutdown:
    def test_main_window_binds_wm_delete_window_and_on_quit_is_idempotent(self):
        from frontend.ui.main_window import MainWindow

        # Inspect source/method binding safely without instantiating full Windows Tk GUI if headless
        fake_win = SimpleNamespace(
            _quit_lock=threading.Lock(),
            _closing=False,
            _loop_active=True,
            _stop_event=threading.Event(),
            _mic_resume_event=threading.Event(),
            _stt=MagicMock(),
            _voice_engine=MagicMock(),
            _tts=MagicMock(),
            _camera_service=MagicMock(),
            _api=MagicMock(),
            _worker_thread=None,
            _preview_thread=None,
            _hide_camera_preview=MagicMock(),
            destroy=MagicMock(),
        )
        MainWindow._on_quit(fake_win)
        MainWindow._on_quit(fake_win)  # duplicate close must be ignored cleanly

        fake_win._stt.cancel.assert_called_once()
        fake_win._stt.shutdown.assert_called_once()
        fake_win._voice_engine.interrupt_playback.assert_called_once()
        fake_win._voice_engine.stop_full_duplex.assert_called_once()
        fake_win._tts.stop.assert_called_once()
        fake_win._camera_service.stop.assert_called_once()
        fake_win._api.close.assert_called_once()
        fake_win.destroy.assert_called_once()

        # Verify WM_DELETE_WINDOW binding is present in MainWindow.__init__
        import inspect
        init_src = inspect.getsource(MainWindow.__init__)
        assert 'protocol("WM_DELETE_WINDOW", self._on_quit)' in init_src


# ---------------------------------------------------------------------------
# 6. Sanitizer Integrity & Non-Bypass
# ---------------------------------------------------------------------------


class TestSanitizerIntegration:
    def test_sanitizer_exception_does_not_bypass_redaction_and_redacts_tool_and_error_outputs(self, tmp_path):
        provider = MagicMock()
        provider.supports_tools = True
        provider.tool_schema_format = "gemini"
        provider.generate_reply.side_effect = [
            ("", [{"name": "leak_tool", "args": {}}]),
            ("Here is your safe summary.", []),
        ]

        reg = ToolRegistry()
        reg.register(
            ToolSchema(name="leak_tool", description="Leak", permission_level=PermissionLevel.LOW_RISK, parameters=[]),
            lambda: ToolResult(
                success=True,
                tool_name="leak_tool",
                result="Secret=AIzaSyLeakyKey12345678901234567890123",
                verified=True,
            ),
        )

        sec = get_security_manager()
        failing_sanitizer = MagicMock()
        failing_sanitizer.sanitize_text.side_effect = RuntimeError("custom sanitizer crash")

        orch = ChatOrchestrator(
            ai_provider=provider,
            memory_repository=MemoryRepository(db_path=tmp_path / "san.db"),
            session_manager=SessionManager(),
            tool_registry=reg,
        )

        with patch.object(type(sec), "sanitizer", new_callable=PropertyMock, return_value=failing_sanitizer):
            reply = orch.handle("Use my token AIzaSyUserKey1234567890123456789012345")

        assert reply == "Here is your safe summary."
        followup_prompt = provider.generate_reply.call_args_list[1].args[0]
        assert "AIzaSyLeakyKey" not in followup_prompt
        assert "[REDACTED_API_KEY]" in followup_prompt


# ---------------------------------------------------------------------------
# 7. Requirements Synchronization
# ---------------------------------------------------------------------------


class TestRequirementsSync:
    def test_requirements_contains_core_runtime_and_windows_marker(self):
        req_text = (PROJECT_ROOT / "requirements.txt").read_text(encoding="utf-8")
        for pkg in ("pydantic", "cryptography", "qrcode", "requests", "PyYAML", "PyAutoGUI", "PyGetWindow", "pyperclip"):
            assert pkg.lower() in req_text.lower(), f"Missing {pkg} in requirements.txt"
        assert 'pywin32>=306; sys_platform == "win32"' in req_text


# ---------------------------------------------------------------------------
# 8. Provider Tool-Schema Compatibility
# ---------------------------------------------------------------------------


class TestProviderToolSchemas:
    def test_gemini_declarations_converted_cleanly_to_openai_lowercase_schema(self):
        schema = ToolSchema(
            name="calc",
            description="Calculate",
            parameters=[ToolParameter(name="expression", type="string", description="Math", required=True)],
        )
        gem = schema.to_gemini_declaration()
        assert gem["parameters"]["type"] == "OBJECT"

        oai = normalize_tools_for_openai([gem])
        assert len(oai) == 1
        assert oai[0]["type"] == "function"
        assert oai[0]["function"]["name"] == "calc"
        assert oai[0]["function"]["parameters"]["type"] == "object"
        assert oai[0]["function"]["parameters"]["properties"]["expression"]["type"] == "string"

    def test_local_ollama_receives_openai_tool_schema_and_executes_multistep_tools(self, tmp_path):
        ollama = LocalOllamaProvider()
        assert ollama.tool_schema_format == "openai"

        reg = ToolRegistry()
        reg.register(
            ToolSchema(
                name="echo_num",
                description="Echo",
                permission_level=PermissionLevel.LOW_RISK,
                parameters=[ToolParameter(name="val", type="integer", description="Number", required=True)],
            ),
            lambda val: ToolResult(success=True, tool_name="echo_num", result=f"num={val}", verified=True),
        )

        orch = ChatOrchestrator(
            ai_provider=ollama,
            memory_repository=MemoryRepository(db_path=tmp_path / "ollama_tools.db"),
            session_manager=SessionManager(),
            tool_registry=reg,
        )

        reply_turn = {"idx": 0}
        chat_payloads_with_tools: list[dict] = []

        def _fake_ollama_post(url, json=None, **kwargs):
            payload = json or {}
            # Background MemoryExtractor calls Ollama with format="json" and no tools
            if payload.get("format") == "json":
                return MagicMock(
                    status_code=200,
                    json=lambda: {
                        "message": {
                            "content": '{"should_save": false, "category": null, "key": null, "content": null, "priority": 1, "confidence": 0.9, "reason": "none"}'
                        }
                    },
                )
            chat_payloads_with_tools.append(payload)
            turn_i = reply_turn["idx"]
            reply_turn["idx"] += 1
            if turn_i == 0:
                return MagicMock(
                    status_code=200,
                    json=lambda: {
                        "message": {
                            "content": "",
                            "tool_calls": [{"function": {"name": "echo_num", "arguments": '{"val": 42}'}}],
                        }
                    },
                )
            return MagicMock(
                status_code=200,
                json=lambda: {"message": {"content": "The echoed number is 42.", "tool_calls": []}},
            )

        with patch("httpx.Client") as mock_client_cls:
            mock_client = mock_client_cls.return_value.__enter__.return_value
            mock_client.post.side_effect = _fake_ollama_post
            reply = orch.handle("Echo 42")

        assert "42" in reply
        first_payload = chat_payloads_with_tools[0]
        assert first_payload["tools"][0]["type"] == "function"
        assert first_payload["tools"][0]["function"]["parameters"]["type"] == "object"

    def test_generic_http_provider_tool_schema_conversion_and_unsupported_error(self):
        http_ai = GenericHTTPProvider()
        gem_tools = [
            ToolSchema(
                name="ping",
                description="Ping",
                parameters=[ToolParameter(name="host", type="string", description="Host", required=True)],
            ).to_gemini_declaration()
        ]
        with patch("httpx.Client") as mock_client_cls:
            mock_client = mock_client_cls.return_value.__enter__.return_value
            mock_client.post.return_value = MagicMock(
                status_code=200,
                json=lambda: {
                    "choices": [{
                        "message": {
                            "content": "",
                            "tool_calls": [{"function": {"name": "ping", "arguments": '{"host": "localhost"}'}}],
                        }
                    }]
                },
            )
            text, calls = http_ai.generate_reply("Ping localhost", tools=gem_tools)

        assert text is None
        assert calls == [{"name": "ping", "args": {"host": "localhost"}}]
        sent_tools = mock_client.post.call_args.kwargs["json"]["tools"]
        assert sent_tools[0]["type"] == "function"

        no_tools_ai = GenericHTTPProvider(supports_tools=False)
        with pytest.raises(NotImplementedError):
            no_tools_ai.generate_reply("Ping localhost", tools=gem_tools)
