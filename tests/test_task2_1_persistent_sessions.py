"""Comprehensive tests for Task 2.1: Shared Persistent Sessions & Central Conversation State."""

from __future__ import annotations

import sqlite3
import threading
import time
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from backend.agent.task_state import TaskState, TaskStateManager
from backend.ai.base import AIProvider
from backend.ai.types import ProviderType
from backend.main import app
from backend.memory.managers.chat_orchestrator import (
    ChatOrchestrator,
    get_chat_orchestrator,
    reset_chat_orchestrator,
)
from backend.memory.short_term.session_manager import SessionManager
from backend.memory.storage.database import get_connection, init_db
from backend.memory.storage.session_repository import SessionRepository
from backend.memory.storage.storage import MemoryRepository
from backend.security import (
    get_token_manager,
    reset_rate_limiter,
    reset_security_manager,
    reset_token_manager,
)
from backend.tools.execution_context import ExecutionContext
from backend.tools.tool_schema import ToolResult
from frontend.services.api_client import APIClient


class _BaseStubAI(AIProvider):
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


class _StubAIProvider(_BaseStubAI):
    def __init__(self, reply_text: str = "Acknowledged.") -> None:
        self.reply_text = reply_text
        self.calls: list[dict[str, Any]] = []

    def generate_reply(
        self,
        message: str,
        history: list[dict[str, str]] | None = None,
        memory_brief: str | None = None,
        tools: list[dict[str, Any]] | None = None,
    ) -> Any:
        self.calls.append({"prompt": message, "history": list(history or []), "memory_brief": memory_brief})
        return f"{self.reply_text} (turns_in_history={len(history or [])})", []

    def generate_reply_stream(self, message: str, history=None, memory_brief=None):
        yield self.reply_text


class _ClarifyingThenFinalAI(_BaseStubAI):
    def __init__(self) -> None:
        self.step = 0
        self.prompts: list[str] = []

    def generate_structured(self, prompt: str, response_schema: Any) -> str:
        schema_name = getattr(response_schema, "__name__", "")
        if schema_name == "ClassificationResult":
            return '{"should_save":false,"category":"ignore","content":""}'
        if "Which city?" in prompt and "User clarification" not in prompt:
            return (
                '{"turn_status":"NEEDS_USER_INPUT","acknowledgment_text":"",'
                '"clarification_question":"Which city?","reason":"need city"}'
            )
        return '{"turn_status":"FINAL_ANSWER","acknowledgment_text":"","clarification_question":"","reason":"done"}'

    def generate_reply(
        self,
        message: str,
        history: list[dict[str, str]] | None = None,
        memory_brief: str | None = None,
        tools: list[dict[str, Any]] | None = None,
    ) -> Any:
        self.prompts.append(message)
        self.step += 1
        if self.step == 1:
            return "Which city?", []
        return f"Confirmed forecast for {message.splitlines()[-1]}", []

    def generate_reply_stream(self, message: str, history=None, memory_brief=None):
        yield "ok"


@pytest.fixture(autouse=True)
def _reset_globals():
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


def _build_isolated_orchestrator(db_path: Path, ai: AIProvider | None = None) -> ChatOrchestrator:
    mem_repo = MemoryRepository(db_path=db_path)
    return ChatOrchestrator(
        ai_provider=ai or _StubAIProvider(),
        memory_repository=mem_repo,
    )


def test_schema_migration_preserves_legacy_sessions_and_turns(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy.db"
    # Create pre-Task-2.1 legacy schema cleanly
    with sqlite3.connect(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE user_profile (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                display_name TEXT,
                profession TEXT,
                favourite_language TEXT DEFAULT 'English',
                study_field TEXT,
                notes TEXT,
                updated_at TEXT NOT NULL DEFAULT (datetime('now'))
            );
            CREATE TABLE sessions (
                id TEXT PRIMARY KEY,
                started_at TEXT NOT NULL DEFAULT (datetime('now')),
                ended_at TEXT,
                summary TEXT
            );
            CREATE TABLE conversation_turns (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            );
            INSERT INTO sessions (id, summary) VALUES ('legacy-1', 'Old conversation');
            INSERT INTO conversation_turns (session_id, role, content) VALUES ('legacy-1', 'user', 'Hello legacy');
            INSERT INTO conversation_turns (session_id, role, content) VALUES ('legacy-1', 'assistant', 'Hi there');
            """
        )
        conn.commit()

    # Run Task 2.1 idempotent migration twice
    init_db(db_path)
    init_db(db_path)

    repo = SessionRepository(db_path=db_path)
    rec = repo.get_session("legacy-1")
    assert rec is not None
    assert rec.owner_id == "local"
    assert rec.status == "active"
    assert rec.summary == "Old conversation"
    turns = repo.get_turns("legacy-1")
    assert [t.content for t in turns] == ["Hello legacy", "Hi there"]

    with get_connection(db_path) as conn:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table';").fetchall()}
        assert "session_tasks" in tables


def test_sessions_persist_and_resume_across_orchestrator_restarts(tmp_path: Path) -> None:
    db_path = tmp_path / "sessions.db"

    orch1 = _build_isolated_orchestrator(db_path, _StubAIProvider("Reply One"))
    sid = orch1.session_manager.start_session(title="Project Planning")
    reply1 = orch1.handle("First question", session_id=sid)
    assert "Reply One" in reply1

    # Raw conversation turns MUST NOT leak into long-term extracted facts table
    with get_connection(db_path) as conn:
        mem_count = conn.execute("SELECT COUNT(*) FROM memories;").fetchone()[0]
        assert mem_count == 0

    # Simulate fresh process / backend restart by building a brand-new orchestrator on same DB
    ai2 = _StubAIProvider("Reply Two")
    orch2 = _build_isolated_orchestrator(db_path, ai2)

    resumed = orch2.session_manager.resume_session(sid)
    assert resumed is not None
    assert resumed.session_id == sid
    assert resumed.title == "Project Planning"
    history_before = orch2.session_manager.get_full_history(sid)
    assert [(t.role, t.content) for t in history_before] == [
        ("user", "First question"),
        ("assistant", reply1),
    ]

    reply2 = orch2.handle("Followup question", session_id=sid)
    assert "turns_in_history=2" in reply2
    assert len(ai2.calls) == 1
    assert [t["content"] for t in ai2.calls[0]["history"]] == ["First question", reply1]

    # Archiving hides session when include_archived=False
    orch2.session_manager.archive_session(sid)
    assert [s.session_id for s in orch2.session_manager.list_sessions(include_archived=False)] == []
    assert [s.session_id for s in orch2.session_manager.list_sessions(include_archived=True)] == [sid]


def test_clarification_and_pending_confirmation_survive_restart(tmp_path: Path) -> None:
    db_path = tmp_path / "clarify.db"

    # Part A: Clarification state survives restart
    orch1 = _build_isolated_orchestrator(db_path, _ClarifyingThenFinalAI())
    sid = orch1.session_manager.start_session()
    q = orch1.handle("Check weather tomorrow", session_id=sid)
    assert q == "Which city?"
    assert orch1.task_state_manager.get_state(sid) == TaskState.WAITING_FOR_INPUT

    orch2 = _build_isolated_orchestrator(db_path, _ClarifyingThenFinalAI())
    orch2._provider.step = 1  # Next call simulates post-clarification turn
    ans = orch2.handle("Hyderabad", session_id=sid)
    assert "Hyderabad" in ans
    assert orch2.task_state_manager.get_state(sid) == TaskState.COMPLETED

    # Part B: Pending tool confirmation survives restart and executes on "yes"
    orch3 = _build_isolated_orchestrator(db_path, _StubAIProvider("unused"))
    sid_conf = orch3.session_manager.start_session()
    fake_executor = MagicMock()
    fake_executor.execute.return_value = ToolResult(success=True, tool_name="open_app", result="done", verified=True)
    orch3.session_manager.set_pending_confirmation(
        sid_conf,
        {"tool_name": "open_app", "arguments": {"app_name": "notepad"}, "session_id": sid_conf},
    )

    orch4 = _build_isolated_orchestrator(db_path, _StubAIProvider("should not call AI"))
    orch4._tool_executor = fake_executor
    conf_reply = orch4.handle("yes", session_id=sid_conf)
    assert "confirmed and completed successfully" in conf_reply
    fake_executor.execute.assert_called_once()
    assert orch4.session_manager.get_pending_confirmation(sid_conf) is None


def test_crash_reconciliation_marks_interrupted_tasks_failed_never_reruns_destructive(tmp_path: Path) -> None:
    db_path = tmp_path / "reconcile.db"
    repo = SessionRepository(db_path=db_path)
    mgr1 = TaskStateManager(session_repository=repo)

    t_running = mgr1.start_task("s-run", "Delete temp file")
    mgr1.mark_running(t_running.task_id)
    mgr1.add_progress(t_running.task_id, "Prepared delete_file", tool_name="delete_file")

    t_waiting = mgr1.start_task("s-wait", "Book meeting")
    mgr1.mark_waiting_for_input(t_waiting.task_id, "What time?")

    # Restart simulation with fresh TaskStateManager pointing at same SQLite DB
    mgr2 = TaskStateManager(session_repository=SessionRepository(db_path=db_path))
    reconciled = mgr2.reconcile_interrupted_tasks()
    assert len(reconciled) == 1
    rec = reconciled[0]
    assert rec.task_id == t_running.task_id
    assert rec.state == TaskState.FAILED
    assert rec.needs_reconciliation is True
    assert rec.non_idempotent_in_flight is True
    assert rec.execution_id == t_running.execution_id

    # Waiting task must NOT be marked failed; remains resumable!
    waiting_loaded = mgr2.get_waiting_task("s-wait")
    assert waiting_loaded is not None
    assert waiting_loaded.task_id == t_waiting.task_id
    assert waiting_loaded.clarification_question == "What time?"

    ack = mgr2.mark_reconciled(t_running.task_id)
    assert ack is not None
    assert ack.needs_reconciliation is False
    assert ack.reconciled is True


def test_per_session_execution_context_isolation_and_safe_snapshot(tmp_path: Path) -> None:
    db_path = tmp_path / "exec_ctx.db"
    orch = _build_isolated_orchestrator(db_path)

    with ExecutionContext.bind_session("sess-A"):
        ctx_a = ExecutionContext.get_instance()
        ctx_a.set_saved_file_path("D:/notes/alpha.txt")
        ctx_a.set_browser_window("Alpha Window")
        ctx_a.set_camera_frame(b"secret-camera-bytes", "desk", "TEXT")
        ctx_a.update_observation("token", "should-be-redacted")
        orch.session_manager.save_context_snapshot("sess-A", ctx_a.to_persistent_dict())

    with ExecutionContext.bind_session("sess-B"):
        ctx_b = ExecutionContext.get_instance()
        ctx_b.set_saved_file_path("D:/notes/beta.txt")
        assert ctx_b.get_saved_file_path() == "D:/notes/beta.txt"
        assert ctx_b.get_last_camera_frame() is None

    assert ExecutionContext.for_session("sess-A").get_saved_file_path() == "D:/notes/alpha.txt"
    assert ExecutionContext.for_session("sess-B").get_saved_file_path() == "D:/notes/beta.txt"

    # Restart simulation: load safe snapshot into fresh ExecutionContext for sess-A
    ExecutionContext.reset_instance()
    orch2 = _build_isolated_orchestrator(db_path)
    restored_snap = orch2.session_manager.get_context_snapshot("sess-A")
    restored_ctx = ExecutionContext.for_session("sess-A")
    restored_ctx.load_persistent_dict(restored_snap)
    assert restored_ctx.get_saved_file_path() == "D:/notes/alpha.txt"
    assert restored_ctx.get_state().active_browser_window == "Alpha Window"
    assert restored_ctx.get_last_camera_frame() is None
    assert "token" not in restored_ctx.get_latest_observations()


def test_duplicate_client_message_id_is_idempotent(tmp_path: Path) -> None:
    db_path = tmp_path / "idempotent.db"
    ai = _StubAIProvider("Exactly Once")
    orch = _build_isolated_orchestrator(db_path, ai)
    sid = orch.session_manager.start_session()

    first = orch.handle("Run step", session_id=sid, client_message_id="req-001")
    second = orch.handle("Run step", session_id=sid, client_message_id="req-001")

    assert first == second
    assert len(ai.calls) == 1
    assert len(orch.session_manager.get_full_history(sid)) == 2


def test_concurrent_sessions_isolated_and_same_session_serialized(tmp_path: Path) -> None:
    db_path = tmp_path / "concurrent.db"

    class _SlowAI(_BaseStubAI):
        def generate_reply(self, message, history=None, memory_brief=None, tools=None):
            time.sleep(0.05)
            return f"ECHO:{message}", []

        def generate_reply_stream(self, message, history=None, memory_brief=None):
            yield message

    orch = _build_isolated_orchestrator(db_path, _SlowAI())
    errors: list[Exception] = []
    results: dict[str, str] = {}

    def _run_turn(key: str, sid: str, text: str) -> None:
        try:
            results[key] = orch.handle(text, session_id=sid)
        except Exception as exc:
            errors.append(exc)

    threads = [
        threading.Thread(target=_run_turn, args=("a1", "s-alpha", "Alpha 1")),
        threading.Thread(target=_run_turn, args=("b1", "s-beta", "Beta 1")),
        threading.Thread(target=_run_turn, args=("a2", "s-alpha", "Alpha 2")),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)

    assert not errors
    assert "Alpha 1" in results["a1"]
    assert "Beta 1" in results["b1"]
    assert "Alpha 2" in results["a2"]

    hist_a = [t.content for t in orch.session_manager.get_full_history("s-alpha")]
    hist_b = [t.content for t in orch.session_manager.get_full_history("s-beta")]
    assert len(hist_a) == 4
    assert all("Beta" not in c for c in hist_a)
    assert len(hist_b) == 2
    assert all("Alpha" not in c for c in hist_b)


def test_session_api_routes_and_cross_user_isolation_and_desktop_mobile_sharing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import backend.memory.managers.chat_orchestrator as co_mod
    import backend.memory.storage.database as db_mod

    db_path = tmp_path / "api_sessions.db"
    monkeypatch.setattr(db_mod, "DB_PATH", db_path)
    shared_orch = _build_isolated_orchestrator(db_path, _StubAIProvider("API Reply"))
    monkeypatch.setattr(co_mod, "get_chat_orchestrator", lambda: shared_orch)
    import backend.api.routes.sessions as sess_route
    import backend.api.routes.chat as chat_route
    monkeypatch.setattr(sess_route, "get_chat_orchestrator", lambda: shared_orch)
    monkeypatch.setattr(chat_route, "get_chat_orchestrator", lambda: shared_orch)

    tm = get_token_manager()
    alice_token, _ = tm.issue_token(subject="alice", scope="api")
    bob_token, _ = tm.issue_token(subject="bob", scope="api")

    # Desktop & Paired Mobile both resolve owner='local'
    desktop_token, _ = tm.issue_token(subject="desktop", scope="desktop", owner="local")
    code, _ = tm.create_pairing_code()
    mobile_token, _ = tm.exchange_pairing_code(code, client_label="Pixel-8")

    alice_client = TestClient(app, headers={"Authorization": f"Bearer {alice_token}"})
    bob_client = TestClient(app, headers={"Authorization": f"Bearer {bob_token}"})
    desktop_client = TestClient(app, headers={"Authorization": f"Bearer {desktop_token}"})
    mobile_client = TestClient(app, headers={"Authorization": f"Bearer {mobile_token}"})

    # Alice creates and uses a session
    c_resp = alice_client.post("/api/v1/sessions", json={"title": "Alice Notes"})
    assert c_resp.status_code == 201
    alice_sid = c_resp.json()["session_id"]

    chat_resp = alice_client.post(
        "/api/v1/chat",
        json={"message": "Hello Alice", "session_id": alice_sid, "client_message_id": "cid-1"},
    )
    assert chat_resp.status_code == 200
    assert chat_resp.json()["session_id"] == alice_sid

    # Duplicate client_message_id via HTTP returns identical reply without calling AI again
    dup_resp = alice_client.post(
        "/api/v1/chat",
        json={"message": "Hello Alice", "session_id": alice_sid, "client_message_id": "cid-1"},
    )
    assert dup_resp.status_code == 200
    assert dup_resp.json()["reply"] == chat_resp.json()["reply"]
    assert len(shared_orch._provider.calls) == 1

    # Bob CANNOT read, resume, archive, or chat inside Alice's session
    assert bob_client.get("/api/v1/sessions").json() == []
    assert bob_client.get(f"/api/v1/sessions/{alice_sid}").status_code == 403
    assert bob_client.get(f"/api/v1/sessions/{alice_sid}/history").status_code == 403
    assert bob_client.post(f"/api/v1/sessions/{alice_sid}/resume").status_code == 403
    assert bob_client.post(f"/api/v1/sessions/{alice_sid}/archive").status_code == 403
    assert (
        bob_client.post("/api/v1/chat", json={"message": "Hijack", "session_id": alice_sid}).status_code == 403
    )

    # Desktop creates session -> Paired Mobile resumes and sees the same turns
    d_sess = desktop_client.post("/api/v1/sessions", json={"title": "Shared Local Session"}).json()
    local_sid = d_sess["session_id"]
    desktop_client.post("/api/v1/chat", json={"message": "From Desktop", "session_id": local_sid})

    m_list = mobile_client.get("/api/v1/sessions").json()
    assert any(s["session_id"] == local_sid for s in m_list)
    m_resumed = mobile_client.post(f"/api/v1/sessions/{local_sid}/resume")
    assert m_resumed.status_code == 200
    assert [t["content"] for t in m_resumed.json()["history"]][0] == "From Desktop"

    # Reconcile endpoint marks interrupted task reconciled cleanly
    interrupted = shared_orch.task_state_manager.start_task(alice_sid, "Stopped midway", owner_id="alice")
    shared_orch.task_state_manager.mark_running(interrupted.task_id)
    shared_orch.task_state_manager.reconcile_interrupted_tasks(session_id=alice_sid)
    rec_resp = alice_client.post(f"/api/v1/sessions/{alice_sid}/reconcile", json={"task_id": interrupted.task_id})
    assert rec_resp.status_code == 200
    assert rec_resp.json()["needs_reconciliation"] is False
    assert rec_resp.json()["reconciled"] is True


def test_api_client_session_lifecycle(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    import backend.memory.managers.chat_orchestrator as co_mod
    import backend.api.routes.sessions as sess_route
    import backend.api.routes.chat as chat_route

    db_path = tmp_path / "client_test.db"
    shared_orch = _build_isolated_orchestrator(db_path, _StubAIProvider("Client OK"))
    monkeypatch.setattr(co_mod, "get_chat_orchestrator", lambda: shared_orch)
    monkeypatch.setattr(sess_route, "get_chat_orchestrator", lambda: shared_orch)
    monkeypatch.setattr(chat_route, "get_chat_orchestrator", lambda: shared_orch)

    tc = TestClient(app)

    class _PatchedHttpxClient:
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
    monkeypatch.setattr(api_client_mod.httpx, "Client", _PatchedHttpxClient)

    token, _ = get_token_manager().issue_token(subject="desktop", scope="desktop", owner="local")
    client = APIClient(base_url="http://127.0.0.1:8000", api_token=token)
    created = client.create_session(title="Desktop Restart Test")
    sid = created["session_id"]
    reply, _ = client.chat_detailed("Remember this session")
    assert "Client OK" in reply
    assert client.session_id == sid

    # New client after restart finds active session and resumes full history
    client2 = APIClient(base_url="http://127.0.0.1:8000", api_token=token)
    sessions = client2.list_sessions(status="active", include_archived=False)
    assert any(s["session_id"] == sid for s in sessions)
    resumed = client2.resume_session(sid)
    assert client2.session_id == sid
    assert [t["content"] for t in resumed["history"]][0] == "Remember this session"
