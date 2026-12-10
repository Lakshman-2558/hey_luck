"""Visualization intent detection and structured visual generation API routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from backend.ai import AIProviderError
from backend.core.logging import get_logger
from backend.security import (
    AuthContext,
    PrivacyBlackoutError,
    rate_limit_dependency,
    require_api_auth,
)
from backend.services.visualization_service import (
    VisualizationIntent,
    VisualizationService,
    VisualizationSpec,
    detect_visualization_intent,
)

logger = get_logger(__name__)

router = APIRouter(
    prefix="/api/v1/visualizations",
    tags=["visualizations"],
    dependencies=[
        Depends(require_api_auth),
        Depends(
            rate_limit_dependency(
                "visualizations",
                setting_attr="rate_limit_chat_per_minute",
                default_limit=60,
                window_seconds=60.0,
            )
        ),
    ],
)


class DetectVisualizationRequest(BaseModel):
    """Input for checking whether a turn warrants visualization mode."""

    message: str = Field(..., min_length=1, max_length=8000)
    assistant_reply: str = Field(default="", max_length=16000)


class GenerateVisualizationRequest(BaseModel):
    """Input for generating a structured VisualizationSpec."""

    message: str = Field(..., min_length=1, max_length=8000)
    assistant_reply: str = Field(default="", max_length=16000)
    preferred_kind: str | None = Field(default=None, max_length=64)


@router.post("/detect", response_model=VisualizationIntent)
def detect_visualization(
    payload: DetectVisualizationRequest,
    _auth: AuthContext = Depends(require_api_auth),
) -> VisualizationIntent:
    """Detect whether the user message or assistant reply requests a visual workspace."""
    return detect_visualization_intent(payload.message, payload.assistant_reply)


@router.post("/generate", response_model=VisualizationSpec)
def generate_visualization(
    payload: GenerateVisualizationRequest,
    _auth: AuthContext = Depends(require_api_auth),
) -> VisualizationSpec:
    """Generate a structured Mermaid, Chart, or SVG VisualizationSpec via AIProviderManager."""
    service = VisualizationService()
    try:
        return service.generate(
            payload.message,
            assistant_reply=payload.assistant_reply,
            preferred_kind=payload.preferred_kind,
        )
    except PrivacyBlackoutError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except AIProviderError as exc:
        logger.warning("Visualization generation failed: %s", exc)
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        logger.exception("Unexpected visualization generation error")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to generate visualization specification.",
        ) from exc
