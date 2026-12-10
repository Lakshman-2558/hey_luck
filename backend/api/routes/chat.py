"""Chat API — versioned HTTP surface for the assistant brain with streaming support."""

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from backend.ai import AIProviderError
from backend.core.logging import get_logger
from backend.memory.managers.chat_orchestrator import get_chat_orchestrator
from backend.security import (
    AuthContext,
    PrivacyBlackoutError,
    get_security_manager,
    rate_limit_dependency,
    require_api_auth,
)
from backend.security.token_auth import resolve_session_owner
from backend.services.visualization_service import detect_visualization_intent

logger = get_logger(__name__)
router = APIRouter(
    prefix="/api/v1",
    tags=["chat"],
    dependencies=[
        Depends(require_api_auth),
        Depends(
            rate_limit_dependency(
                "chat",
                setting_attr="rate_limit_chat_per_minute",
                default_limit=60,
                window_seconds=60.0,
            )
        ),
    ],
)


class HistoryTurn(BaseModel):
    """One prior turn from the current app session (not saved to disk)."""

    role: Literal["user", "assistant"]
    content: str = Field(..., min_length=1, max_length=8000)


class ChatRequest(BaseModel):
    """Incoming user utterance plus optional session ID, client message ID, and history."""

    message: str = Field(..., min_length=1, max_length=8000)
    history: list[HistoryTurn] = Field(default_factory=list)
    language: str | None = Field(default=None)
    session_id: str | None = Field(default=None, max_length=128)
    client_message_id: str | None = Field(default=None, max_length=128)


class ChatResponse(BaseModel):
    """Assistant reply returned to the GUI for display + TTS."""

    reply: str
    tools_used: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] | None = Field(default=None)
    task_state: str = "COMPLETED"
    session_id: str = "default"
    clarification_pending: bool = False
    needs_reconciliation: bool = False
    visualization_intent: dict[str, Any] | None = Field(default=None)


@router.post("/chat", response_model=ChatResponse)
def chat(payload: ChatRequest, auth: AuthContext = Depends(require_api_auth)) -> ChatResponse:
    """Accept text, apply memory rules, call AI Provider, return the reply."""
    owner_id = resolve_session_owner(auth)
    resolved_session_id = (payload.session_id or "").strip() or (
        "default" if owner_id == "local" else f"default:{owner_id}"
    )
    try:
        orchestrator = get_chat_orchestrator()
        history = [{"role": t.role, "content": t.content} for t in payload.history]
        reply = orchestrator.handle(
            payload.message,
            history=history,
            session_id=resolved_session_id,
            language=payload.language,
            fast_path=True,
            auth_context=auth,
            client_message_id=payload.client_message_id,
        )
        if hasattr(orchestrator, "get_last_tools_executed"):
            tools_used = orchestrator.get_last_tools_executed(resolved_session_id)
        else:
            tools_used = getattr(orchestrator, "last_tools_executed", [])
        meta_obj = getattr(getattr(orchestrator, "_provider", None), "last_metadata", None)
        meta_dict = meta_obj.model_dump() if meta_obj else None
    except PermissionError as exc:
        logger.warning("Session access denied: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc
    except PrivacyBlackoutError as exc:
        logger.warning("Chat blocked by BLACKOUT mode: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc
    except AIProviderError as exc:
        logger.warning("Chat failed: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    except Exception as exc:  # noqa: BLE001
        logger.exception("Unexpected chat failure")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unexpected server error while generating a reply.",
        ) from exc

    task_state_val = "COMPLETED"
    clarification_pending = False
    needs_reconciliation = False
    if hasattr(orchestrator, "get_task_state"):
        try:
            state_obj = orchestrator.get_task_state(resolved_session_id)
            task_state_val = state_obj.value if hasattr(state_obj, "value") else str(state_obj)
            clarification_pending = task_state_val.lower() == "waiting_for_input"
        except Exception:
            pass
    if hasattr(orchestrator, "task_state_manager"):
        try:
            task_rec = orchestrator.task_state_manager.get_session_task(resolved_session_id)
            if task_rec is not None:
                needs_reconciliation = bool(getattr(task_rec, "needs_reconciliation", False))
        except Exception:
            pass
    viz_intent: dict[str, Any] | None = None
    try:
        viz_intent = detect_visualization_intent(payload.message, reply).model_dump()
    except Exception:
        viz_intent = None
    return ChatResponse(
        reply=reply,
        tools_used=tools_used,
        metadata=meta_dict,
        task_state=task_state_val,
        session_id=resolved_session_id,
        clarification_pending=clarification_pending,
        needs_reconciliation=needs_reconciliation,
        visualization_intent=viz_intent,
    )


@router.post("/chat/stream")
def chat_stream(payload: ChatRequest, auth: AuthContext = Depends(require_api_auth)):
    """Accept text and stream AI text sentence chunks over SSE."""
    owner_id = resolve_session_owner(auth)
    resolved_session_id = (payload.session_id or "").strip() or (
        "default" if owner_id == "local" else f"default:{owner_id}"
    )
    try:
        if get_security_manager().is_blackout:
            raise PrivacyBlackoutError("Cloud AI queries are blocked in BLACKOUT mode.")
        orchestrator = get_chat_orchestrator()
        history = [{"role": t.role, "content": t.content} for t in payload.history]
        generator = orchestrator.handle_stream(
            payload.message,
            history=history,
            session_id=resolved_session_id,
            language=payload.language,
            fast_path=True,
            auth_context=auth,
            client_message_id=payload.client_message_id,
        )

        def event_stream():
            try:
                for text_chunk in generator:
                    if text_chunk:
                        yield f"data: {text_chunk}\n\n"
            except PrivacyBlackoutError:
                yield "data: [BLOCKED: BLACKOUT mode active]\n\n"

        return StreamingResponse(
            event_stream(),
            media_type="text/event-stream",
            headers={"X-Session-Id": resolved_session_id},
        )
    except PermissionError as exc:
        logger.warning("Chat stream session access denied: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc
    except PrivacyBlackoutError as exc:
        logger.warning("Chat stream blocked by BLACKOUT mode: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc
    except AIProviderError as exc:
        logger.warning("Chat stream failed: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    except Exception as exc:  # noqa: BLE001
        logger.exception("Unexpected chat stream failure")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unexpected server error while streaming reply.",
        ) from exc
