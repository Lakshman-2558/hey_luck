"""Comprehensive tests for Section 12: Conversation Management (Archive, Unarchive & Delete)."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.ai.base import AIProvider
from backend.ai.types import ProviderType
from backend.main import app
from backend.memory.managers.chat_orchestrator import ChatOrchestrator, reset_chat_orchestrator
from backend.memory.models.schemas import MemoryCategory, PreferencePayload
from backend.memory.storage.database import get_connection
from backend.memory.storage.session_repository import ActiveTaskConflictError, SessionRepository
from backend.memory.storage.storage import MemoryRepository
from backend.security import (
    get_token_manager,
    reset_rate_limiter,
    reset_security_manager,
    reset_token_manager,
)
from backend.tools.execution_context import ExecutionContext
from frontend.services.api_client import APIClient


class _StubAI(AIProvider):
    @property
    def provider_type(self) -> ProviderType:
        return ProviderType.LOCAL

    @property
    def provider_name(self) -> str:
        return "stub"

    @property
    def model_name(self) -> str:
        return "stub-1"

    def is_available(self) -> bool:
        return True

    def generate_structured(self, prompt: str, response_schema: Any) -> str:
        if getattr(response_schema, "__name__", "") == "ClassificationResult":
            return '{"should_save":false,"category":"ignore","content":""}'
        return '{"turn_status":"FINAL_ANSWER","acknowledgment_text":"","clarification_question":"","reason":"done"}'

    def generate_reply(self, message: str, history=None, memory_brief=None, tools=None):
        return f"Reply: {message}", []

    def generate_reply_stream(self, message: str, history=None, memory_brief=None):
        yield "ok"


@pytest.fixture(autouse=True)
def _clean():
    reset_chat_orchestrator()
    reset_security_manager()
    reset_token_manager()
    reset_rate_limiter()
    ExecutionContext.reset_instance()
    yield
    reset_chat_orchestrator()
    reset_security_manager()
    reset_token_manager()
    reset_rate_limiter()
    ExecutionContext.reset_instance()


def _setup_api_with_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[ChatOrchestrator, Path]:
    db_path = tmp_path / "conv_mgmt.db"
    mem_repo = MemoryRepository(db_path=db_path)
    orch = ChatOrchestrator(ai_provider=_StubAI(), memory_repository=mem_repo)

    import backend.api.routes.chat as chat_route
    import backend.api.routes.sessions as sess_route
    import backend.memory.managers.chat_orchestrator as co_mod

    monkeypatch.setattr(co_mod, "get_chat_orchestrator", lambda: orch)
    monkeypatch.setattr(sess_route, "get_chat_orchestrator", lambda: orch)
    monkeypatch.setattr(chat_route, "get_chat_orchestrator", lambda: orch)
    return orch, db_path


def test_archive_persistence_retrieval_and_unarchive_across_restarts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    orch, db_path = _setup_api_with_db(tmp_path, monkeypatch)

    # Seed long-term memory that must never be touched by archive/unarchive
    orch._memories.create(
        category=MemoryCategory.PREFERENCES.value,
        key="language",
        content=PreferencePayload(pref_key="language", value="Roman Telugu"),
    )

    token, _ = get_token_manager().issue_token(subject="desktop", scope="desktop", owner="local")
    client = TestClient(app, headers={"Authorization": f"Bearer {token}"})

    # Create two conversations and add messages
    s1 = client.post("/api/v1/sessions", json={"title": "Trip Notes"}).json()["session_id"]
    s2 = client.post("/api/v1/sessions", json={"title": "Keep Active"}).json()["session_id"]
    client.post("/api/v1/chat", json={"message": "Book flights", "session_id": s1})
    client.post("/api/v1/chat", json={"message": "Daily standup", "session_id": s2})

    # Archive s1
    arch_resp = client.post(f"/api/v1/sessions/{s1}/archive")
    assert arch_resp.status_code == 200
    assert arch_resp.json()["status"] == "archived"

    # Idempotent repeat archive preserves exact state cleanly
    arch_again = client.post(f"/api/v1/sessions/{s1}/archive")
    assert arch_again.status_code == 200
    assert arch_again.json()["status"] == "archived"

    # Default active list excludes s1, archived endpoint includes s1
    active_ids = [item["session_id"] for item in client.get("/api/v1/sessions").json()]
    assert s1 not in active_ids
    assert s2 in active_ids

    archived_list = client.get("/api/v1/sessions/archived").json()
    assert [item["session_id"] for item in archived_list] == [s1]
    assert archived_list[0]["title"] == "Trip Notes"

    # Reading archived conversation preserves turns & keeps status='archived'
    detail_resp = client.get(f"/api/v1/sessions/{s1}")
    assert detail_resp.status_code == 200
    detail = detail_resp.json()
    assert detail["status"] == "archived"
    assert [t["content"] for t in detail["history"]] == ["Book flights", "Reply: Book flights"]

    # Simulated restart: instantiate brand-new ChatOrchestrator pointing to same DB
    orch_restarted = ChatOrchestrator(ai_provider=_StubAI(), memory_repository=MemoryRepository(db_path=db_path))
    assert [s.session_id for s in orch_restarted.session_manager.list_sessions()] == [s2]
    assert [s.session_id for s in orch_restarted.session_manager.list_archived_sessions()] == [s1]

    # Unarchive via API restores original ID + turns with zero duplicates
    import backend.api.routes.sessions as sess_route
    monkeypatch.setattr(sess_route, "get_chat_orchestrator", lambda: orch_restarted)
    unarch_resp = client.post(f"/api/v1/sessions/{s1}/unarchive")
    assert unarch_resp.status_code == 200
    assert unarch_resp.json()["status"] == "active"
    assert unarch_resp.json()["session_id"] == s1

    # Duplicate unarchive is safely idempotent and creates no duplicates
    assert client.post(f"/api/v1/sessions/{s1}/unarchive").status_code == 200

    all_active = client.get("/api/v1/sessions").json()
    assert sorted(i["session_id"] for i in all_active) == sorted([s1, s2])
    assert client.get("/api/v1/sessions/archived").json() == []

    # History preserved verbatim & long-term memory untouched
    assert [t["content"] for t in client.get(f"/api/v1/sessions/{s1}/history").json()] == [
        "Book flights",
        "Reply: Book flights",
    ]
    assert len(orch_restarted._memories.list(category=MemoryCategory.PREFERENCES)) == 1


def test_rename_and_permanent_delete_and_restart_isolation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    orch, db_path = _setup_api_with_db(tmp_path, monkeypatch)

    orch._memories.create(
        category=MemoryCategory.PERSONAL.value,
        key="employer",
        content="Works on Hey Luck",
    )

    token, _ = get_token_manager().issue_token(subject="desktop", scope="desktop", owner="local")
    client = TestClient(app, headers={"Authorization": f"Bearer {token}"})

    s_del = client.post("/api/v1/sessions", json={"title": "Temp Chat"}).json()["session_id"]
    s_keep = client.post("/api/v1/sessions", json={"title": "Keep Chat"}).json()["session_id"]
    client.post("/api/v1/chat", json={"message": "Delete me later", "session_id": s_del})
    client.post("/api/v1/chat", json={"message": "Stay forever", "session_id": s_keep})

    # Rename s_keep
    ren_resp = client.patch(f"/api/v1/sessions/{s_keep}", json={"title": "Renamed Keeper"})
    assert ren_resp.status_code == 200
    assert ren_resp.json()["title"] == "Renamed Keeper"

    # Permanently delete s_del
    del_resp = client.delete(f"/api/v1/sessions/{s_del}")
    assert del_resp.status_code == 200
    assert del_resp.json() == {"deleted": True, "session_id": s_del}

    # Gone from API and SQLite tables completely
    assert client.get(f"/api/v1/sessions/{s_del}").status_code == 404
    assert client.delete(f"/api/v1/sessions/{s_del}").status_code == 404
    with get_connection(db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM sessions WHERE id = ?;", (s_del,)).fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM conversation_turns WHERE session_id = ?;", (s_del,)).fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM session_tasks WHERE session_id = ?;", (s_del,)).fetchone()[0] == 0
        # Other session + long-term memory completely unaffected
        assert conn.execute("SELECT COUNT(*) FROM sessions WHERE id = ?;", (s_keep,)).fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM conversation_turns WHERE session_id = ?;", (s_keep,)).fetchone()[0] == 2
        assert conn.execute("SELECT COUNT(*) FROM memories;").fetchone()[0] == 1

    # Simulated restart: deleted conversation does NOT reappear
    orch2 = ChatOrchestrator(ai_provider=_StubAI(), memory_repository=MemoryRepository(db_path=db_path))
    assert orch2.session_manager.get_session(s_del) is None
    assert [s.session_id for s in orch2.session_manager.list_sessions(include_archived=True)] == [s_keep]


def test_active_executing_task_blocks_delete_until_cancelled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    orch, db_path = _setup_api_with_db(tmp_path, monkeypatch)
    token, _ = get_token_manager().issue_token(subject="desktop", scope="desktop", owner="local")
    client = TestClient(app, headers={"Authorization": f"Bearer {token}"})

    sid = client.post("/api/v1/sessions", json={"title": "Busy Task"}).json()["session_id"]
    rec = orch.task_state_manager.start_task(sid, "Execute long operation", owner_id="local")
    orch.task_state_manager.mark_running(rec.task_id)

    # Deletion refused with HTTP 409 Conflict while task is RUNNING
    blocked = client.delete(f"/api/v1/sessions/{sid}")
    assert blocked.status_code == 409
    assert client.get(f"/api/v1/sessions/{sid}").status_code == 200

    # After safe cancellation, permanent deletion succeeds cleanly
    assert orch.task_state_manager.cancel_active_task(sid, reason="Cancelled before delete.") is True
    allowed = client.delete(f"/api/v1/sessions/{sid}")
    assert allowed.status_code == 200
    assert allowed.json()["deleted"] is True


def test_ownership_enforcement_on_archive_unarchive_rename_delete(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setup_api_with_db(tmp_path, monkeypatch)
    tm = get_token_manager()
    alice_client = TestClient(app, headers={"Authorization": f"Bearer {tm.issue_token(subject='alice')[0]}"})
    bob_client = TestClient(app, headers={"Authorization": f"Bearer {tm.issue_token(subject='bob')[0]}"})

    alice_sid = alice_client.post("/api/v1/sessions", json={"title": "Alice Private"}).json()["session_id"]
    alice_client.post("/api/v1/chat", json={"message": "Secret", "session_id": alice_sid})

    # Bob cannot archive, list archived, open, rename, unarchive, or delete Alice's session
    assert bob_client.post(f"/api/v1/sessions/{alice_sid}/archive").status_code == 403
    assert bob_client.patch(f"/api/v1/sessions/{alice_sid}", json={"title": "Hacked"}).status_code == 403
    assert bob_client.delete(f"/api/v1/sessions/{alice_sid}").status_code == 403

    # Alice archives -> Bob still cannot list or unarchive it
    assert alice_client.post(f"/api/v1/sessions/{alice_sid}/archive").status_code == 200
    assert bob_client.get("/api/v1/sessions/archived").json() == []
    assert bob_client.post(f"/api/v1/sessions/{alice_sid}/unarchive").status_code == 403

    # Alice still owns it intact
    assert alice_client.get(f"/api/v1/sessions/{alice_sid}").json()["status"] == "archived"


def test_concurrent_archive_unarchive_and_delete_safety(tmp_path: Path) -> None:
    repo = SessionRepository(db_path=tmp_path / "concurrent_mgmt.db")
    for idx in range(6):
        s = repo.create_session(session_id=f"c-{idx}", title=f"Conv {idx}")
        repo.append_turn(s.session_id, "user", f"msg {idx}")

    errors: list[Exception] = []

    def _worker_archive_unarchive(sid: str) -> None:
        try:
            repo.archive_session(sid)
            repo.unarchive_session(sid)
            repo.rename_session(sid, f"Renamed {sid}")
        except Exception as exc:
            errors.append(exc)

    def _worker_archive_and_delete(sid: str) -> None:
        try:
            repo.archive_session(sid)
            repo.delete_session(sid)
        except ActiveTaskConflictError as exc:
            errors.append(exc)
        except Exception as exc:
            errors.append(exc)

    threads = [
        threading.Thread(target=_worker_archive_unarchive, args=("c-0",)),
        threading.Thread(target=_worker_archive_unarchive, args=("c-0",)),
        threading.Thread(target=_worker_archive_and_delete, args=("c-1",)),
        threading.Thread(target=_worker_archive_and_delete, args=("c-1",)),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)

    assert not errors
    c0 = repo.get_session("c-0")
    assert c0 is not None and c0.status == "active"
    assert repo.get_session("c-1") is None


def test_api_client_archive_unarchive_rename_delete(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setup_api_with_db(tmp_path, monkeypatch)
    tc = TestClient(app)

    class _MockHttpxClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def request(self, method: str, url: str, json=None, params=None, headers=None):
            path = "/" + url.split("://", 1)[1].split("/", 1)[1]
            return tc.request(method, path, json=json, params=params, headers=headers)

        def post(self, url: str, json=None, headers=None):
            return self.request("POST", url, json=json, headers=headers)

    import frontend.services.api_client as api_client_mod
    monkeypatch.setattr(api_client_mod.httpx, "Client", _MockHttpxClient)

    token, _ = get_token_manager().issue_token(subject="desktop", scope="desktop", owner="local")
    client = APIClient(base_url="http://127.0.0.1:8000", api_token=token)

    created = client.create_session(title="Client Session")
    sid = created["session_id"]
    client.chat("Hello client", session_id=sid)

    renamed = client.rename_session(sid, "Updated Client Title")
    assert renamed["title"] == "Updated Client Title"

    client.archive_session(sid)
    assert client.session_id is None
    assert sid not in [s["session_id"] for s in client.list_sessions()]
    assert [s["session_id"] for s in client.list_archived_sessions()] == [sid]

    client.unarchive_session(sid)
    assert [s["session_id"] for s in client.list_sessions()] == [sid]

    deleted = client.delete_session(sid)
    assert deleted["deleted"] is True
    assert client.list_sessions() == []
