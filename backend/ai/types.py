"""Provider-agnostic types, enumerations, model profiles, error classes, and metadata models."""

from __future__ import annotations

from enum import Enum
import uuid
from typing import Any, Literal
from pydantic import BaseModel, Field


class ProviderType(str, Enum):
    """Core classification of provider execution environment."""
    LOCAL = "LOCAL"
    CLOUD = "CLOUD"


class AIMode(str, Enum):
    """Routing modes for AIProviderManager."""
    AUTO = "auto"
    LOCAL = "local"
    CLOUD = "cloud"
    LOCAL_ONLY = "local_only"
    CLOUD_ONLY = "cloud_only"


class ModelProfileName(str, Enum):
    """Capability-based model selection profiles (not independent agents)."""
    FAST_CHAT = "fast_chat"
    REASONING = "reasoning"
    CODING = "coding"
    VISION = "vision"
    GENERAL = "general"


class ModelCapability(str, Enum):
    """Atomic capabilities a provider/model can support."""
    CHAT = "chat"
    STREAMING = "streaming"
    TOOLS = "tools"
    STRUCTURED = "structured"
    VISION = "vision"
    AUDIO = "audio"
    REASONING = "reasoning"
    CODING = "coding"


class CapabilityCategory(str, Enum):
    """High-level functional capability categories (capabilities, not autonomous agents)."""
    CONVERSATION = "conversation"
    REASONING = "reasoning"
    CODING = "coding"
    RESEARCH = "research"
    BROWSER = "browser"
    COMPUTER_ACTION = "computer_action"
    VISION = "vision"
    DOCUMENT = "document"
    KNOWLEDGE_RETRIEVAL = "knowledge_retrieval"
    MULTI_STEP_WORKFLOW = "multi_step_workflow"


class PreferenceSource(str, Enum):
    """Provenance of a transactional preference or constraint."""
    EXPLICIT_CURRENT_TURN = "explicit_current_turn"
    CONFIRMED_ACTIVE_TASK = "confirmed_active_task"
    STORED_USER_PREFERENCE = "stored_user_preference"
    SUGGESTION = "suggestion"
    INFERRED_ASSUMPTION = "inferred_assumption"
    MISSING = "missing"


class PreferenceSlot(BaseModel):
    """Single transactional slot paired with explicit provenance."""
    value: str | None = None
    source: PreferenceSource = PreferenceSource.MISSING
    confirmed: bool = False


class TransactionalContext(BaseModel):
    """Structured transactional preference and clarification state with provenance."""
    workflow_type: Literal[
        "none",
        "food_ordering",
        "restaurant_booking",
        "ecommerce_shopping",
        "general_transactional",
    ] = "none"
    slots: dict[str, PreferenceSlot] = Field(default_factory=dict)
    confirmed_terms: list[str] = Field(default_factory=list)
    suggested_preferences: list[str] = Field(default_factory=list)
    missing_slots: list[str] = Field(default_factory=list)
    clarification_stage: str | None = None
    unresolved_task_id: str | None = None
    original_goal: str = ""
    has_sufficient_details: bool = True


class IntentCategory(str, Enum):
    """Normalized primary/secondary intent categories recognized by IntentRouter."""
    CONVERSATION = "conversation"
    INFORMATION_RETRIEVAL = "information_retrieval"
    COMPLEX_REASONING = "complex_reasoning"
    CODING = "coding"
    RESEARCH = "research"
    BROWSER_AUTOMATION = "browser_automation"
    COMPUTER_ACTION = "computer_action"
    VISION = "vision"
    DOCUMENT_PROCESSING = "document_processing"
    KNOWLEDGE_RETRIEVAL = "knowledge_retrieval"
    MULTI_STEP_WORKFLOW = "multi_step_workflow"
    CLARIFICATION_NEEDED = "clarification_needed"


class CapabilityDescriptor(BaseModel):
    """Central definition binding a CapabilityCategory to model profile & tool domains."""
    category: CapabilityCategory
    default_profile: ModelProfileName
    tool_domains: tuple[str, ...] = ()
    requires_reasoning: bool = False
    requires_execution: bool = False
    description: str = ""


class IntentRoute(BaseModel):
    """Shared structured routing contract consumed by orchestrators, planner, and providers."""
    request_id: str = Field(default_factory=lambda: uuid.uuid4().hex[:12])
    primary_intent: IntentCategory = IntentCategory.CONVERSATION
    secondary_intents: list[IntentCategory] = Field(default_factory=list)
    required_capabilities: list[CapabilityCategory] = Field(default_factory=list)
    selected_profile: ModelProfileName = ModelProfileName.GENERAL
    task_category: str = "general"
    relevant_tool_domains: tuple[str, ...] = ()
    selected_tool_names: tuple[str, ...] = ()
    tools_required: bool = False
    requires_reasoning: bool = False
    requires_execution: bool = False
    is_multi_step: bool = False
    needs_clarification: bool = False
    clarification_prompt: str | None = None
    missing_preferences: list[str] = Field(default_factory=list)
    transactional_context: TransactionalContext | None = None
    confidence: float = Field(default=0.9, ge=0.0, le=1.0)
    reason: str = ""
    disambiguated_by_ai: bool = False


class ModelProfileConfig(BaseModel):
    """Declarative configuration for a capability-based model profile."""
    name: ModelProfileName
    preferred_provider: Literal["local", "cloud", "auto"] = "auto"
    preferred_model: str = ""
    fallback_provider: Literal["local", "cloud", "auto", "none"] = "auto"
    fallback_model: str = ""
    temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    max_output_tokens: int | None = Field(default=None, gt=0)
    timeout_sec: float | None = Field(default=None, gt=0.0)
    required_capabilities: list[ModelCapability] = Field(default_factory=list)
    cost_preference: Literal["free", "low", "balanced", "quality"] = "balanced"
    latency_preference: Literal["ultra_low", "low", "medium", "high"] = "medium"


class RoutingDecision(BaseModel):
    """Structured audit/telemetry record for a single routing decision."""
    task_category: str = "general"
    intent: str | None = None
    required_capabilities: list[str] = Field(default_factory=list)
    profile: ModelProfileName = ModelProfileName.GENERAL
    selected_provider_type: Literal["LOCAL", "CLOUD", "NONE"] = "NONE"
    selected_provider_name: str = "none"
    selected_model: str = "none"
    selection_reason: str = ""
    fallback_used: bool = False
    fallback_reason: str | None = None
    tools_required: bool = False
    tool_count: int = 0


class AIProviderError(Exception):
    """Base exception for all AI provider and model execution errors."""
    pass


class ProviderUnavailableError(AIProviderError):
    """Raised when an AI provider is unreachable or unconfigured."""
    pass


class ProviderQuotaExceededError(AIProviderError):
    """Raised when an AI provider runs out of quota or hits rate limits."""
    pass


class ProviderTimeoutError(AIProviderError):
    """Raised when an AI provider times out."""
    pass


class ProviderCapabilityError(AIProviderError):
    """Raised when no available provider supports a required capability."""
    pass


class ProviderMetadata(BaseModel):
    """Structured telemetry metadata for an AI operation."""
    provider_type: Literal["LOCAL", "CLOUD"]
    provider_name: str
    model: str
    latency: float = Field(default=0.0, description="Latency in seconds")
    fallback_used: bool = False
    success: bool = True
    error: str | None = None
    profile: str | None = None
    task_category: str | None = None
    selection_reason: str | None = None
    fallback_reason: str | None = None


class AIResponse(BaseModel):
    """Encapsulated response payload from an AIProvider."""
    text: str | None = None
    function_calls: list[dict[str, Any]] = Field(default_factory=list)
    metadata: ProviderMetadata | None = None
