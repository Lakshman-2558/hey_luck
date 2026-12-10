"""Unit tests for /api/v1/chat and /api/v1/chat/stream endpoints with fast-path verification."""

import pytest
from fastapi.testclient import TestClient
from backend.main import app
from backend.memory.managers.chat_orchestrator import reset_chat_orchestrator
from backend.security import get_token_manager, reset_rate_limiter, reset_security_manager, reset_token_manager


@pytest.fixture(autouse=True)
def clean_state():
    reset_chat_orchestrator()
    reset_security_manager()
    reset_token_manager()
    reset_rate_limiter()
    yield
    reset_chat_orchestrator()
    reset_security_manager()
    reset_token_manager()
    reset_rate_limiter()


def _auth_client() -> TestClient:
    token, _ = get_token_manager().issue_token(subject="test-chat", scope="desktop")
    return TestClient(app, headers={"Authorization": f"Bearer {token}"})


def test_chat_fast_path_time():
    """Verify that 'what time is it' executes via fast path in the chat API."""
    client = _auth_client()
    response = client.post("/api/v1/chat", json={"message": "what time is it"})
    assert response.status_code == 200
    data = response.json()
    assert "reply" in data
    assert "tools_used" in data
    assert "get_time" in data["tools_used"]
    assert ":" in data["reply"]


def test_chat_stream_fast_path():
    """Verify that SSE stream works with fast path."""
    client = _auth_client()
    response = client.post("/api/v1/chat/stream", json={"message": "what is the time"})
    assert response.status_code == 200
    assert "text/event-stream" in response.headers["content-type"]
    body = response.text
    assert "data: " in body
    assert ":" in body
