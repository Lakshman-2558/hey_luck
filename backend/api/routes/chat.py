"""Chat API — versioned HTTP surface for the assistant brain with streaming support."""

from typing import Any, Literal

from fastapi import APIRouter, HTTPException, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from backend.ai import AIProviderError
from backend.core.logging import get_logger
from backend.memory.managers.chat_orchestrator import get_chat_orchestrator

logger = get_logger(__name__)
router = APIRouter(prefix="/api/v1", tags=["chat"])


class HistoryTurn(BaseModel):
    """One prior turn from the current app session (not saved to disk)."""

    role: Literal["user", "assistant"]
    content: str = Field(..., min_length=1, max_length=8000)


class ChatRequest(BaseModel):
    """Incoming user utterance plus optional session history."""

    message: str = Field(..., min_length=1, max_length=8000)
    history: list[HistoryTurn] = Field(default_factory=list)
    language: str | None = Field(default=None)


class ChatResponse(BaseModel):
    """Assistant reply returned to the GUI for display + TTS."""

    reply: str
    tools_used: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] | None = Field(default=None)


@router.post("/chat", response_model=ChatResponse)
def chat(payload: ChatRequest) -> ChatResponse:
    """Accept text, apply memory rules, call AI Provider, return the reply."""
    try:
        orchestrator = get_chat_orchestrator()
        history = [{"role": t.role, "content": t.content} for t in payload.history]
        reply = orchestrator.handle(payload.message, history=history, language=payload.language, fast_path=True)
        tools_used = getattr(orchestrator, "last_tools_executed", [])
        meta_obj = getattr(getattr(orchestrator, "_provider", None), "last_metadata", None)
        meta_dict = meta_obj.model_dump() if meta_obj else None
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

    return ChatResponse(reply=reply, tools_used=tools_used, metadata=meta_dict)


@router.post("/chat/stream")
def chat_stream(payload: ChatRequest):
    """Accept text and stream AI text sentence chunks over SSE."""
    try:
        orchestrator = get_chat_orchestrator()
        history = [{"role": t.role, "content": t.content} for t in payload.history]
        generator = orchestrator.handle_stream(payload.message, history=history, language=payload.language, fast_path=True)

        def event_stream():
            for text_chunk in generator:
                if text_chunk:
                    yield f"data: {text_chunk}\n\n"

        return StreamingResponse(event_stream(), media_type="text/event-stream")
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
