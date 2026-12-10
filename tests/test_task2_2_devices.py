"""Comprehensive tests for Phase 2 Task 2.2: Device Identity, Secure Pairing & Device Registry."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from backend.ai.base import AIProvider
from backend.ai.types import ProviderType
from backend.devices.identity import load_or_create_desktop_identity, save_desktop_identity
from backend.devices.models import DeviceStatus, DeviceType
from backend.devices.repository import (
    DeviceRegistryRepository,
    DeviceRevokedError,
    normalize_uuid_device_id,
    reset_device_registry,
)
from backend.main import app
from backend.memory.managers.chat_orchestrator import ChatOrchestrator, reset_chat_orchestrator
from backend.memory.storage.database import get_connection, init_db
from backend.memory.storage.session_repository import SessionRepository
from backend.memory.storage.storage import MemoryRepository
from backend.security import (
    PrivacyMode,
    get_security_manager,
    get_token_manager,
    reset_rate_limiter,
    reset_security_manager,
    reset_token_manager,
)
from backend.tools.execution_context import ExecutionContext
from frontend.services.api_client import APIClient


class _StubAIProvider(AIProvider):
    _last_metadata = None

    @property
    def provider_type(self) -> ProviderType:
        return ProviderType.LOCAL

    @property
    def provider_name(self) -> str:
        return "stub"

    @property
    def model_name(self) -> str:
        return "stub-1"

    @property
    def last_metadata(self):
        return self._last_metadata

    def is_available(self) -> bool:
        return True

    def generate_structured(self, prompt: str, response_schema: Any) -> str:
        schema_name = getattr(response_schema, "__name__", "")
        if schema_name == "ClassificationResult":
            return '{"should_save":false,"category":"ignore","content":""}'
        return '{"turn_status":"FINAL_ANSWER","acknowledgment_text":"","clarification_question":"","reason":"done"}'

    def generate_reply(
        self,
        message: str,
        history: list[dict[str, str]] | None = None,
        memory_brief: str | None = None,
        tools: list[dict[str, Any]] | None = None,
    ) -> Any:
        return f"Reply (history={len(history or [])}): {message}", []

    def generate_reply_stream(self, message: str, history=None, memory_brief=None):
        yield f"Stream reply: {message}"


@pytest.fixture(autouse=True)
def _reset_singletons():
    reset_device_registry()
    reset_chat_orchestrator()
    reset_security_manager()
    reset_token_manager()
    reset_rate_limiter()
    ExecutionContext.reset_instance()
    yield
    reset_device_registry()
    reset_chat_orchestrator()
    reset_security_manager()
    reset_token_manager()
    reset_rate_limiter()
    ExecutionContext.reset_instance()


@pytest.fixture()
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Provide isolated SQLite DB, DeviceRegistryRepository, and ChatOrchestrator."""
    db_path = tmp_path / "hey_luck_devices.db"
    init_db(db_path)
    registry = DeviceRegistryRepository(db_path=db_path, offline_timeout_seconds=90)

    import backend.api.routes.auth as auth_routes
    import backend.api.routes.chat as chat_routes
    import backend.api.routes.devices as devices_routes
    import backend.api.routes.sessions as session_routes
    import backend.devices.repository as device_repo_mod
    import backend.memory.managers.chat_orchestrator as orch_mod
    import backend.memory.storage.database as db_mod

    monkeypatch.setattr(db_mod, "DB_PATH", db_path)
    monkeypatch.setattr(device_repo_mod, "get_device_registry", lambda: registry)
    monkeypatch.setattr(devices_routes, "get_device_registry", lambda: registry)
    monkeypatch.setattr(auth_routes, "get_device_registry", lambda: registry)

    mem_repo = MemoryRepository(db_path=db_path)
    orchestrator = ChatOrchestrator(ai_provider=_StubAIProvider(), memory_repository=mem_repo)
    monkeypatch.setattr(orch_mod, "get_chat_orchestrator", lambda: orchestrator)
    monkeypatch.setattr(chat_routes, "get_chat_orchestrator", lambda: orchestrator)
    monkeypatch.setattr(session_routes, "get_chat_orchestrator", lambda: orchestrator)
    session_repo = orchestrator.session_manager.repository

    return {
        "db_path": db_path,
        "registry": registry,
        "orchestrator": orchestrator,
        "session_repo": session_repo,
        "client": TestClient(app),
    }


def _issue_bootstrap_headers(owner: str = "local", subject: str = "desktop-bootstrap") -> dict[str, str]:
    token, _ = get_token_manager().issue_token(subject=subject, scope="desktop", owner=owner)
    return {"Authorization": f"Bearer {token}"}


def test_desktop_identity_creation_and_persistence_across_restarts(tmp_path: Path) -> None:
    identity_path = tmp_path / "auth" / "desktop_device.json"
    first = load_or_create_desktop_identity(identity_path)
    assert identity_path.exists()
    uuid.UUID(first.device_id)
    assert first.device_type == "desktop"
    assert first.device_name

    # Reload must reuse identical device_id
    second = load_or_create_desktop_identity(identity_path)
    assert second.device_id == first.device_id
    assert second.device_name == first.device_name

    # Custom rename persists via save_desktop_identity
    updated = first.__class__(
        device_id=first.device_id,
        device_name="Laksh Studio PC",
        device_type=first.device_type,
        platform_os=first.platform_os,
        platform_arch=first.platform_arch,
        app_version=first.app_version,
        capabilities=first.capabilities,
    )
    save_desktop_identity(updated, identity_path)
    third = load_or_create_desktop_identity(identity_path)
    assert third.device_id == first.device_id
    assert third.device_name == "Laksh Studio PC"

    # Corrupted file recovers safely with valid UUID
    identity_path.write_text("{not-json", encoding="utf-8")
    recovered = load_or_create_desktop_identity(identity_path)
    assert recovered.device_id != first.device_id
    uuid.UUID(recovered.device_id)


def test_devices_endpoints_require_auth_and_blackout_blocks_pairing_and_registration(
    isolated_env: dict[str, Any],
) -> None:
    client: TestClient = isolated_env["client"]

    assert client.get("/api/v1/devices").status_code == 401
    assert client.post("/api/v1/devices/pairing-code").status_code == 401
    assert client.post("/api/v1/devices/register", json={"device_name": "PC"}).status_code == 401

    headers = _issue_bootstrap_headers(owner="local")
    desktop_uuid = str(uuid.uuid4())
    reg = client.post(
        "/api/v1/devices/register",
        headers=headers,
        json={"device_id": desktop_uuid, "device_name": "Main Desktop", "device_type": "desktop"},
    )
    assert reg.status_code == 201
    dev_headers = {"Authorization": f"Bearer {reg.json()['token']}"}

    # Enable BLACKOUT mode
    sec_mgr = get_security_manager()
    sec_mgr.set_privacy_mode(PrivacyMode.BLACKOUT)
    assert sec_mgr.is_blackout

    # Pairing code creation, device registration, token rotation, and /auth/pair all blocked in BLACKOUT
    assert client.post("/api/v1/devices/pairing-code", headers=dev_headers).status_code == 403
    assert (
        client.post(
            "/api/v1/devices/register",
            headers=headers,
            json={"device_id": str(uuid.uuid4()), "device_name": "Blocked"},
        ).status_code
        == 403
    )
    assert client.post(f"/api/v1/devices/{desktop_uuid}/rotate-token", headers=dev_headers).status_code == 403
    assert (
        client.post(
            "/api/v1/auth/pair",
            json={"pairing_code": "123456", "device_name": "Phone"},
        ).status_code
        == 403
    )

    # Read-only device listing and revocation still remain allowed in BLACKOUT
    assert client.get("/api/v1/devices", headers=dev_headers).status_code == 200
    assert client.post(f"/api/v1/devices/{desktop_uuid}/revoke", headers=dev_headers).status_code == 200


def test_secure_pairing_single_use_expiry_uuid_validation_and_rate_limit(
    isolated_env: dict[str, Any],
) -> None:
    client: TestClient = isolated_env["client"]
    alice_headers = _issue_bootstrap_headers(owner="alice")

    # 1. Generate pairing code as alice
    pair_init = client.post("/api/v1/devices/pairing-code", headers=alice_headers, json={"ttl_seconds": 120})
    assert pair_init.status_code == 200
    pair_data = pair_init.json()
    code = pair_data["pairing_code"]
    assert len(code) >= 6
    assert "?pair=" in pair_data["pairing_url"]

    # 2. Invalid device_id format rejected cleanly (400) without consuming valid pairing code?
    # Note: pair_device consumes code when valid, or validates UUID first. Let's check UUID validation!
    bad_uuid_resp = client.post(
        "/api/v1/auth/pair",
        json={"pairing_code": code, "device_id": "not-a-valid-uuid", "device_name": "Bad Phone"},
    )
    assert bad_uuid_resp.status_code == 400

    # Because /auth/pair validated UUID before consuming pairing code (or let's verify), create fresh code for happy path
    code2 = client.post("/api/v1/devices/pairing-code", headers=alice_headers).json()["pairing_code"]
    phone_uuid = str(uuid.uuid4())
    ok_pair = client.post(
        "/api/v1/auth/pair",
        json={
            "pairing_code": code2,
            "device_id": phone_uuid,
            "device_name": "Pixel 9",
            "device_type": "mobile",
            "platform_os": "Android",
            "capabilities": ["voice_in", "chat"],
        },
    )
    assert ok_pair.status_code == 200
    body = ok_pair.json()
    assert body["device_id"] == phone_uuid
    assert body["owner_id"] == "alice"
    phone_headers = {"Authorization": f"Bearer {body['token']}", "X-Device-Id": phone_uuid}

    # Device details reflected accurately in /api/v1/devices/{id}
    dev_detail = client.get(f"/api/v1/devices/{phone_uuid}", headers=phone_headers)
    assert dev_detail.status_code == 200
    assert dev_detail.json()["device_name"] == "Pixel 9"
    assert dev_detail.json()["device_type"] == "mobile"

    # Verify /auth/verify reflects device binding
    verify = client.get("/api/v1/auth/verify", headers=phone_headers)
    assert verify.status_code == 200
    assert verify.json()["device_id"] == phone_uuid
    assert verify.json()["owner_id"] == "alice"

    # 3. Replay of same pairing code is rejected (single-use)
    replay = client.post(
        "/api/v1/auth/pair",
        json={"pairing_code": code2, "device_id": str(uuid.uuid4()), "device_name": "Replay Phone"},
    )
    assert replay.status_code == 401

    # 4. Expired pairing code rejected cleanly
    tm = get_token_manager()
    expired_code, _ = tm.create_pairing_code(ttl_seconds=60, owner_id="alice")
    # Expire it deterministically in token manager internals without sleeping
    exp_digest = hashlib.sha256(expired_code.encode("utf-8")).hexdigest()
    with tm._lock:
        _, used, owner = tm._pairing_codes[exp_digest]
        tm._pairing_codes[exp_digest] = (time.time() - 5.0, used, owner)
    exp_resp = client.post(
        "/api/v1/auth/pair",
        json={"pairing_code": expired_code, "device_id": str(uuid.uuid4()), "device_name": "Late Phone"},
    )
    assert exp_resp.status_code == 401

    # 5. Auth brute-force rate limit triggers 429 on /auth/pair
    hit_429 = False
    for _ in range(25):
        r = client.post(
            "/api/v1/auth/pair",
            json={"pairing_code": "000000", "device_name": "Brute"},
        )
        if r.status_code == 429:
            hit_429 = True
            break
    assert hit_429, "Expected /api/v1/auth/pair to enforce rate limiting (429)"


def test_ownership_isolation_and_no_secret_exposure(isolated_env: dict[str, Any]) -> None:
    client: TestClient = isolated_env["client"]
    alice_headers = _issue_bootstrap_headers(owner="alice", subject="alice-pc")
    bob_headers = _issue_bootstrap_headers(owner="bob", subject="bob-pc")

    alice_id = str(uuid.uuid4())
    bob_id = str(uuid.uuid4())

    a_reg = client.post(
        "/api/v1/devices/register",
        headers=alice_headers,
        json={"device_id": alice_id, "device_name": "Alice Laptop", "device_type": "desktop"},
    )
    b_reg = client.post(
        "/api/v1/devices/register",
        headers=bob_headers,
        json={"device_id": bob_id, "device_name": "Bob Phone", "device_type": "mobile"},
    )
    assert a_reg.status_code == 201 and b_reg.status_code == 201

    alice_dev_headers = {"Authorization": f"Bearer {a_reg.json()['token']}", "X-Device-Id": alice_id}
    bob_dev_headers = {"Authorization": f"Bearer {b_reg.json()['token']}", "X-Device-Id": bob_id}

    # Alice only lists Alice's devices; Bob only lists Bob's
    alice_list = client.get("/api/v1/devices", headers=alice_dev_headers).json()
    assert [d["device_id"] for d in alice_list] == [alice_id]
    bob_list = client.get("/api/v1/devices", headers=bob_dev_headers).json()
    assert [d["device_id"] for d in bob_list] == [bob_id]

    # Ensure no sensitive token/credential_version/secret fields leak in device responses
    serialized = json.dumps(alice_list[0])
    assert "credential_version" not in serialized
    assert "token" not in serialized
    assert "secret" not in serialized

    # Cross-owner access attempts all fail with 403
    assert client.get(f"/api/v1/devices/{alice_id}", headers=bob_dev_headers).status_code == 403
    assert (
        client.patch(f"/api/v1/devices/{alice_id}", headers=bob_dev_headers, json={"device_name": "Hacked"}).status_code
        == 403
    )
    assert client.post(f"/api/v1/devices/{alice_id}/heartbeat", headers=bob_dev_headers).status_code == 403
    assert client.post(f"/api/v1/devices/{alice_id}/rotate-token", headers=bob_dev_headers).status_code == 403
    assert client.post(f"/api/v1/devices/{alice_id}/revoke", headers=bob_dev_headers).status_code == 403
    assert client.delete(f"/api/v1/devices/{alice_id}", headers=bob_dev_headers).status_code == 403


def test_multiple_devices_share_sessions_and_record_initiating_device(isolated_env: dict[str, Any]) -> None:
    client: TestClient = isolated_env["client"]
    local_boot = _issue_bootstrap_headers(owner="local")

    desktop_id = str(uuid.uuid4())
    d_reg = client.post(
        "/api/v1/devices/register",
        headers=local_boot,
        json={"device_id": desktop_id, "device_name": "Home Desktop", "device_type": "desktop"},
    )
    desktop_headers = {"Authorization": f"Bearer {d_reg.json()['token']}", "X-Device-Id": desktop_id}

    pair_code = client.post("/api/v1/devices/pairing-code", headers=desktop_headers).json()["pairing_code"]
    mobile_id = str(uuid.uuid4())
    m_pair = client.post(
        "/api/v1/auth/pair",
        json={"pairing_code": pair_code, "device_id": mobile_id, "device_name": "Pixel 9", "device_type": "mobile"},
    )
    assert m_pair.status_code == 200
    mobile_headers = {"Authorization": f"Bearer {m_pair.json()['token']}", "X-Device-Id": mobile_id}

    # Desktop starts a conversation session
    chat1 = client.post(
        "/api/v1/chat",
        headers=desktop_headers,
        json={"message": "Start plan on desktop"},
    )
    assert chat1.status_code == 200
    session_id = chat1.json()["session_id"]

    # Mobile sees the exact same session in shared /api/v1/sessions with device_id=desktop_id
    mobile_sessions = client.get("/api/v1/sessions", headers=mobile_headers).json()
    matched = [s for s in mobile_sessions if s["session_id"] == session_id]
    assert len(matched) == 1
    assert matched[0]["device_id"] == desktop_id

    # Mobile continues the SAME session seamlessly
    chat2 = client.post(
        "/api/v1/chat",
        headers=mobile_headers,
        json={"message": "Continue from mobile", "session_id": session_id},
    )
    assert chat2.status_code == 200
    assert chat2.json()["session_id"] == session_id
    assert "history=2" in chat2.json()["reply"]

    # Desktop reads full 4-turn shared history without duplicate sessions
    all_sessions = client.get("/api/v1/sessions", headers=desktop_headers).json()
    assert len([s for s in all_sessions if s["session_id"] == session_id]) == 1
    detail = client.get(f"/api/v1/sessions/{session_id}", headers=desktop_headers).json()
    assert len(detail["history"]) == 4


def test_revocation_rotation_antispoofing_and_websocket_enforcement(isolated_env: dict[str, Any]) -> None:
    client: TestClient = isolated_env["client"]
    local_boot = _issue_bootstrap_headers(owner="local")

    desktop_id = str(uuid.uuid4())
    phone_id = str(uuid.uuid4())
    d_tok = client.post(
        "/api/v1/devices/register",
        headers=local_boot,
        json={"device_id": desktop_id, "device_name": "Desktop", "device_type": "desktop"},
    ).json()["token"]
    p_tok = client.post(
        "/api/v1/devices/register",
        headers=local_boot,
        json={"device_id": phone_id, "device_name": "Phone", "device_type": "mobile"},
    ).json()["token"]

    d_headers = {"Authorization": f"Bearer {d_tok}", "X-Device-Id": desktop_id}
    p_headers = {"Authorization": f"Bearer {p_tok}", "X-Device-Id": phone_id}

    # Anti-spoofing: Phone token cannot claim X-Device-Id: desktop_id
    spoof = client.get("/api/v1/devices", headers={"Authorization": f"Bearer {p_tok}", "X-Device-Id": desktop_id})
    assert spoof.status_code == 401

    # Anti-spoofing: Phone cannot post heartbeat for Desktop
    hb_spoof = client.post(f"/api/v1/devices/{desktop_id}/heartbeat", headers=p_headers)
    assert hb_spoof.status_code == 403

    # Rotate Phone token: old token immediately rejected (401), new token succeeds (200)
    rot = client.post(f"/api/v1/devices/{phone_id}/rotate-token", headers=p_headers)
    assert rot.status_code == 200
    p_tok_v2 = rot.json()["token"]
    assert client.get("/api/v1/devices", headers=p_headers).status_code == 401
    p_headers_v2 = {"Authorization": f"Bearer {p_tok_v2}", "X-Device-Id": phone_id}
    assert client.get("/api/v1/devices", headers=p_headers_v2).status_code == 200

    # Connect Phone over WebSocket /api/v1/stream with v2 token
    with client.websocket_connect("/api/v1/stream", subprotocols=["hey-luck-v1", f"bearer.{p_tok_v2}"]) as ws:
        init_msg = ws.receive_json()
        assert init_msg["type"] == "privacy_mode"

        # Valid event succeeds before revocation
        ws.send_json({"type": "location_update", "latitude": 17.385, "longitude": 78.486})

        # Desktop revokes Phone while Phone WebSocket is still open!
        rev = client.post(f"/api/v1/devices/{phone_id}/revoke", headers=d_headers, json={"reason": "Lost phone"})
        assert rev.status_code == 200
        assert rev.json()["status"] == "revoked"
        assert rev.json()["is_online"] is False

        # Next event on active WebSocket must reject revoked credential and close cleanly (1008)
        ws.send_json({"type": "location_update", "latitude": 17.385, "longitude": 78.486})
        with pytest.raises(WebSocketDisconnect) as ws_exc:
            ws.receive_json()
        assert ws_exc.value.code == 1008
        assert "revoked" in (ws_exc.value.reason or "").lower()

    # Revoked Phone cannot reconnect HTTP or WebSocket
    assert client.get("/api/v1/devices", headers=p_headers_v2).status_code == 401
    assert client.post("/api/v1/chat", headers=p_headers_v2, json={"message": "hi"}).status_code == 401
    with pytest.raises(Exception):
        with client.websocket_connect("/api/v1/stream", subprotocols=["hey-luck-v1", f"bearer.{p_tok_v2}"]):
            pass


def test_removed_device_loses_access_while_shared_sessions_remain_intact(isolated_env: dict[str, Any]) -> None:
    client: TestClient = isolated_env["client"]
    boot = _issue_bootstrap_headers(owner="local")

    d_id = str(uuid.uuid4())
    p_id = str(uuid.uuid4())
    d_tok = client.post(
        "/api/v1/devices/register",
        headers=boot,
        json={"device_id": d_id, "device_name": "Desktop", "device_type": "desktop"},
    ).json()["token"]
    p_tok = client.post(
        "/api/v1/devices/register",
        headers=boot,
        json={"device_id": p_id, "device_name": "Old Tablet", "device_type": "tablet"},
    ).json()["token"]

    d_headers = {"Authorization": f"Bearer {d_tok}", "X-Device-Id": d_id}
    p_headers = {"Authorization": f"Bearer {p_tok}", "X-Device-Id": p_id}

    # Tablet creates a shared session
    sess = client.post("/api/v1/chat", headers=p_headers, json={"message": "Notes from tablet"}).json()
    session_id = sess["session_id"]

    # Desktop permanently removes Tablet from device registry
    deleted = client.delete(f"/api/v1/devices/{p_id}", headers=d_headers)
    assert deleted.status_code == 200
    assert deleted.json() == {"removed": True, "device_id": p_id}

    # Removed device token is immediately invalid (401)
    assert client.get("/api/v1/devices", headers=p_headers).status_code == 401
    # Device no longer appears in registry
    ids = [d["device_id"] for d in client.get("/api/v1/devices", headers=d_headers).json()]
    assert p_id not in ids

    # Shared session & messages created by Tablet remain intact for Desktop
    detail = client.get(f"/api/v1/sessions/{session_id}", headers=d_headers)
    assert detail.status_code == 200
    assert detail.json()["history"][0]["content"] == "Notes from tablet"


def test_heartbeat_offline_detection_and_restart_persistence(tmp_path: Path) -> None:
    db_path = tmp_path / "restart.db"
    init_db(db_path)

    repo1 = DeviceRegistryRepository(db_path=db_path, offline_timeout_seconds=90)
    dev_id = normalize_uuid_device_id(None)
    created = repo1.register_device(
        device_id=dev_id,
        owner_id="local",
        device_name="Workstation",
        device_type=DeviceType.DESKTOP,
        platform_os="Windows",
        capabilities=["voice_in", "screen_vision"],
    )
    assert created.status == DeviceStatus.ACTIVE
    assert created.is_online is True
    assert created.connection_status == "online"

    # Explicit offline heartbeat (clean shutdown) sets offline without revoking
    off = repo1.mark_offline(dev_id, owner_id="local")
    assert off is not None
    assert off.connection_status == "offline"
    assert off.is_online is False
    assert off.status == DeviceStatus.ACTIVE

    # Online heartbeat restores online status
    hb = repo1.heartbeat(dev_id, owner_id="local", connection_status="online")
    assert hb is not None
    assert hb.is_online is True

    # Simulate stale last_seen_at beyond offline_timeout_seconds (90s)
    stale_ts = (datetime.now(timezone.utc) - timedelta(seconds=300)).isoformat()
    with get_connection(db_path) as conn:
        conn.execute("UPDATE devices SET last_seen_at = ? WHERE device_id = ?", (stale_ts, dev_id))

    # Re-instantiate repository (simulates backend restart)
    repo2 = DeviceRegistryRepository(db_path=db_path, offline_timeout_seconds=90)
    reloaded = repo2.get_device(dev_id, owner_id="local")
    assert reloaded is not None
    assert reloaded.device_name == "Workstation"
    assert reloaded.status == DeviceStatus.ACTIVE
    assert reloaded.connection_status == "offline"
    assert reloaded.is_online is False

    # Also verify DeviceRevokedError on heartbeat of revoked device
    repo2.revoke_device(dev_id, owner_id="local", reason="Decommissioned")
    with pytest.raises(DeviceRevokedError):
        repo2.heartbeat(dev_id, owner_id="local")


def test_desktop_api_client_device_lifecycle_and_heartbeat_shutdown(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    isolated_env: dict[str, Any],
) -> None:
    boot_tok, _ = get_token_manager().issue_token(subject="desktop", scope="desktop", owner="local")
    identity_file = tmp_path / "desktop_device.json"
    desktop_ident = load_or_create_desktop_identity(identity_file)
    desktop_ident.device_name = "Desktop Rig"
    save_desktop_identity(desktop_ident, identity_file)

    import frontend.services.api_client as api_client_mod
    monkeypatch.setattr(
        api_client_mod,
        "save_desktop_identity",
        lambda ident: save_desktop_identity(ident, identity_file),
    )

    class _TestClientCtx(TestClient):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(app)

    monkeypatch.setattr(api_client_mod.httpx, "Client", _TestClientCtx)

    api = APIClient(
        base_url="http://testserver",
        api_token=boot_tok,
        device_identity=desktop_ident,
    )
    try:
        reg_resp = api.register_desktop_device()
        assert reg_resp["device"]["device_id"] == api.device_id
        assert reg_resp["device"]["device_name"] == "Desktop Rig"
        assert api._get_auth_headers()["Authorization"] == f"Bearer {reg_resp['token']}"

        # Listed devices reflect Desktop Rig as current device
        devices = api.list_devices()
        assert len(devices) == 1
        assert devices[0]["is_current_device"] is True
        assert devices[0]["is_online"] is True

        # Rename updates both backend and isolated local identity file
        renamed = api.rename_device(api.device_id, "Studio Desktop")
        assert renamed["device_name"] == "Studio Desktop"
        assert load_or_create_desktop_identity(identity_file).device_name == "Studio Desktop"

        # Pairing code generated cleanly via APIClient
        pair_info = api.create_pairing_code(ttl_seconds=180)
        assert len(pair_info["pairing_code"]) >= 6

        # Heartbeat thread starts and stop_heartbeat(send_offline=True) marks offline
        api.start_heartbeat(interval_seconds=60)
        api.stop_heartbeat(send_offline=True)
        after_close = isolated_env["registry"].get_device(api.device_id, owner_id="local")
        assert after_close is not None
        assert after_close.connection_status == "offline"
        assert after_close.is_online is False
    finally:
        api.close()
