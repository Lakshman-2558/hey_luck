"""Centralized IntentRouter, CapabilityRegistry, model profiles, and scoped tool views.

Builds directly on the Phase 1 routing foundation so ChatOrchestrator, AgentOrchestrator,
Planner, and AIProviderManager share a single deterministic classification contract,
capability registry, and scoped tool selection policy without duplicating logic.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Iterable

from pydantic import BaseModel, Field

from backend.ai.types import (
    CapabilityCategory,
    CapabilityDescriptor,
    IntentCategory,
    IntentRoute,
    ModelCapability,
    ModelProfileConfig,
    ModelProfileName,
    PreferenceSlot,
    PreferenceSource,
    TransactionalContext,
)
from backend.core.logging import get_logger

if TYPE_CHECKING:
    from backend.core.config import Settings
    from backend.tools.tool_registry import ToolRegistry
    from backend.tools.tool_schema import ToolSchema

logger = get_logger(__name__)


# Built-in tool domain mapping used to expose only task-relevant tools per request.
TOOL_DOMAIN_MAP: dict[str, frozenset[str]] = {
    "system": frozenset({
        "get_time",
        "get_date",
        "calculate",
        "get_system_info",
    }),
    "coding": frozenset({
        "list_files",
        "read_file",
        "create_file",
        "create_directory",
        "delete_file",
        "open_file_or_document",
        "execute_terminal_command",
        "rag_search_documents",
        "rag_list_documents",
    }),
    "desktop": frozenset({
        "open_application",
        "close_application",
        "open_file_or_document",
        "focus_window",
        "type_text",
        "press_key",
        "press_hotkey",
        "mouse_click",
        "click_element",
        "double_click",
        "select_all",
        "copy_to_clipboard",
        "paste_from_clipboard",
        "save_file",
        "scroll",
        "play_media",
        "execute_terminal_command",
    }),
    "document": frozenset({
        "create_word_document",
        "word_insert_text",
        "word_select_text",
        "word_replace_text",
        "word_save_document",
        "create_powerpoint_presentation",
        "powerpoint_add_slide",
        "powerpoint_select_slide",
        "powerpoint_edit_slide",
        "powerpoint_delete_slide",
        "powerpoint_save_presentation",
        "create_file",
        "read_file",
        "open_file_or_document",
    }),
    "file": frozenset({
        "list_files",
        "read_file",
        "create_file",
        "create_directory",
        "delete_file",
        "open_file_or_document",
    }),
    "browser": frozenset({
        "open_website",
        "search_web",
        "research_web",
        "open_browser",
        "navigate_browser",
        "search_youtube_and_play",
        "open_google_maps_directions",
        "search_amazon",
        "browser_open",
        "browser_inspect",
        "browser_select_result",
        "browser_click",
        "browser_type",
        "browser_select_option",
        "browser_scroll",
        "browser_back",
        "browser_tabs",
        "browser_wait",
        "browser_screenshot",
        "browser_confirm_submit",
    }),
    "research": frozenset({
        "research_web",
        "search_web",
        "rag_search_documents",
        "rag_list_documents",
        "browser_open",
        "browser_inspect",
        "browser_tabs",
        "browser_scroll",
        "browser_back",
    }),
    "gmail": frozenset({
        "search_emails",
        "read_email",
        "create_email_draft",
        "send_email",
        "modify_email_labels",
    }),
    "calendar": frozenset({
        "list_calendar_events",
        "get_calendar_event",
        "create_calendar_event",
        "update_calendar_event",
        "delete_calendar_event",
    }),
    "reminder": frozenset({
        "create_reminder",
        "list_reminders",
        "cancel_reminder",
    }),
    "rag": frozenset({
        "rag_search_documents",
        "rag_ingest_document",
        "rag_list_documents",
        "rag_delete_document",
    }),
    "vision": frozenset({
        "list_cameras",
        "start_camera",
        "stop_camera",
        "capture_camera_frame",
        "analyze_camera_frame",
        "browser_screenshot",
    }),
    "camera": frozenset({
        "list_cameras",
        "start_camera",
        "stop_camera",
        "capture_camera_frame",
        "analyze_camera_frame",
    }),
    "train": frozenset({
        "train_search",
        "train_get_status",
        "train_start_tracking",
        "train_stop_tracking",
        "train_get_tracking",
        "train_list_tracking",
    }),
    "mobile": frozenset({
        "get_current_location",
        "search_contacts",
        "send_mobile_notification",
    }),
}
TOOL_DOMAIN_MAP["computer_action"] = TOOL_DOMAIN_MAP["desktop"] | TOOL_DOMAIN_MAP["file"]

ALL_BUILTIN_TOOL_NAMES: frozenset[str] = frozenset().union(*TOOL_DOMAIN_MAP.values())
BLACKOUT_BLOCKED_DOMAINS: frozenset[str] = frozenset({
    "browser",
    "research",
    "gmail",
    "calendar",
    "camera",
    "vision",
    "train",
    "mobile",
})


class CapabilityRegistry:
    """Central extensible registry mapping CapabilityCategory -> profile & tool domains."""

    def __init__(self, initial: dict[CapabilityCategory, CapabilityDescriptor] | None = None) -> None:
        self._capabilities: dict[CapabilityCategory, CapabilityDescriptor] = dict(initial or {})

    def register(self, descriptor: CapabilityDescriptor, *, allow_override: bool = True) -> None:
        if not allow_override and descriptor.category in self._capabilities:
            raise ValueError(f"Capability '{descriptor.category.value}' is already registered.")
        self._capabilities[descriptor.category] = descriptor

    def get(self, category: CapabilityCategory | str) -> CapabilityDescriptor | None:
        key = category if isinstance(category, CapabilityCategory) else CapabilityCategory(str(category).strip().lower())
        return self._capabilities.get(key)

    def list_capabilities(self) -> list[CapabilityDescriptor]:
        return list(self._capabilities.values())

    def domains_for(self, categories: Iterable[CapabilityCategory]) -> tuple[str, ...]:
        domains: list[str] = []
        for cat in categories:
            desc = self._capabilities.get(cat)
            if not desc:
                continue
            for dom in desc.tool_domains:
                if dom not in domains:
                    domains.append(dom)
        return tuple(domains)


CAPABILITY_REGISTRY: dict[CapabilityCategory, CapabilityDescriptor] = {
    CapabilityCategory.CONVERSATION: CapabilityDescriptor(
        category=CapabilityCategory.CONVERSATION,
        default_profile=ModelProfileName.FAST_CHAT,
        tool_domains=(),
        requires_reasoning=False,
        requires_execution=False,
        description="Natural dialogue, greetings, acknowledgments, and direct verbal answers.",
    ),
    CapabilityCategory.REASONING: CapabilityDescriptor(
        category=CapabilityCategory.REASONING,
        default_profile=ModelProfileName.REASONING,
        tool_domains=(),
        requires_reasoning=True,
        requires_execution=False,
        description="Multi-step analysis, comparisons, tradeoffs, recommendations, and planning.",
    ),
    CapabilityCategory.CODING: CapabilityDescriptor(
        category=CapabilityCategory.CODING,
        default_profile=ModelProfileName.CODING,
        tool_domains=("coding",),
        requires_reasoning=True,
        requires_execution=False,
        description="Programming explanations, debugging, implementation, and project/test execution.",
    ),
    CapabilityCategory.RESEARCH: CapabilityDescriptor(
        category=CapabilityCategory.RESEARCH,
        default_profile=ModelProfileName.REASONING,
        tool_domains=("research",),
        requires_reasoning=True,
        requires_execution=True,
        description="Web and knowledge research across multiple sources with synthesis.",
    ),
    CapabilityCategory.BROWSER: CapabilityDescriptor(
        category=CapabilityCategory.BROWSER,
        default_profile=ModelProfileName.GENERAL,
        tool_domains=("browser",),
        requires_reasoning=False,
        requires_execution=True,
        description="Persistent web browsing, product search, page interaction, and bookings.",
    ),
    CapabilityCategory.COMPUTER_ACTION: CapabilityDescriptor(
        category=CapabilityCategory.COMPUTER_ACTION,
        default_profile=ModelProfileName.GENERAL,
        tool_domains=("desktop", "file"),
        requires_reasoning=False,
        requires_execution=True,
        description="Controlled OS window, app, file, email, calendar, reminder, and device actions.",
    ),
    CapabilityCategory.VISION: CapabilityDescriptor(
        category=CapabilityCategory.VISION,
        default_profile=ModelProfileName.VISION,
        tool_domains=("vision",),
        requires_reasoning=False,
        requires_execution=False,
        description="Screenshot, camera frame, and multimodal visual understanding.",
    ),
    CapabilityCategory.DOCUMENT: CapabilityDescriptor(
        category=CapabilityCategory.DOCUMENT,
        default_profile=ModelProfileName.GENERAL,
        tool_domains=("document",),
        requires_reasoning=False,
        requires_execution=True,
        description="Creating, editing, saving, and summarizing Word, PowerPoint, and PDF documents.",
    ),
    CapabilityCategory.KNOWLEDGE_RETRIEVAL: CapabilityDescriptor(
        category=CapabilityCategory.KNOWLEDGE_RETRIEVAL,
        default_profile=ModelProfileName.FAST_CHAT,
        tool_domains=("rag",),
        requires_reasoning=False,
        requires_execution=False,
        description="Factual lookup, memory recall, and ingested RAG knowledge base retrieval.",
    ),
    CapabilityCategory.MULTI_STEP_WORKFLOW: CapabilityDescriptor(
        category=CapabilityCategory.MULTI_STEP_WORKFLOW,
        default_profile=ModelProfileName.REASONING,
        tool_domains=(),
        requires_reasoning=True,
        requires_execution=True,
        description="Coordinated multi-stage tasks combining reasoning and tool execution.",
    ),
}

_DEFAULT_CAPABILITY_REGISTRY = CapabilityRegistry(CAPABILITY_REGISTRY)


def get_capability_registry() -> CapabilityRegistry:
    """Return the centralized capability registry singleton."""
    return _DEFAULT_CAPABILITY_REGISTRY


@dataclass(frozen=True)
class TaskClassification:
    """Phase 1 compatibility classification view backed by IntentRoute."""

    profile: ModelProfileName
    task_category: str
    tools_required: bool
    tool_domains: tuple[str, ...]
    reason: str
    intent_route: IntentRoute | None = None


class _DisambiguationPayload(BaseModel):
    intent: IntentCategory
    needs_tools: bool = False
    needs_clarification: bool = False
    clarification_question: str = ""
    reason: str = ""


# --- Compiled intent patterns (fast, deterministic, zero-LLM) ---

_GREETING_OR_ACK_RE = re.compile(
    r"^(hi|hello|hey|howdy|hola|yo|good\s+(morning|afternoon|evening)|"
    r"thanks|thank\s+you|ok|okay|yes|no|sure|cool|great|bye|goodbye|"
    r"how\s+are\s+you|who\s+are\s+you|what\s+is\s+your\s+name)"
    r"(\s+(hey\s+)?luck)?[\s.,!?]*$",
    re.IGNORECASE,
)

_SIMPLE_FACTUAL_PREFIX_RE = re.compile(
    r"^(what\s+is|what\s+are|who\s+is|who\s+was|when\s+was|where\s+is|"
    r"define|explain|tell\s+me\s+about|summarize|meaning\s+of|why\s+is)\b",
    re.IGNORECASE,
)

_CODING_EXPLAIN_RE = re.compile(
    r"^(?:explain|what\s+does|why\s+does|how\s+does|why\s+is)\b.*\b"
    r"(?:syntax\s*error|type\s*error|value\s*error|import\s*error|"
    r"traceback|stack\s*trace|exception|error|bug|function|method|class|code|script)\b"
    r"|```",
    re.IGNORECASE,
)

_CODING_STRONG_RE = re.compile(
    r"(```|\btraceback\b|\bstack\s*trace\b|\bsyntax\s*error\b|\btype\s*error\b|"
    r"\bvalue\s*error\b|\bimport\s*error\b|\bpytest\b|\bunittest\b|\brefactor\b|"
    r"\bdebug(?:ging)?\b|\bfix\s+(?:the\s+|this\s+|a\s+)?bug\b|\bidentify\s+(?:a\s+|the\s+)?bug\b|"
    r"\binspect\s+(?:my\s+|the\s+)?(?:python|code|project|repo|repository|codebase)\b|"
    r"\brun\s+(?:the\s+|all\s+)?tests?\b|\bwrite\s+(?:a\s+|the\s+)?(?:python|javascript|typescript|sql|code|function|class|script|test)\b|"
    r"\bimplement\s+(?:a\s+|an\s+|the\s+)?(?:function|class|method|api|endpoint|feature|algorithm)\b|"
    r"\b(?:implement|write|create|build|add|fix|debug|refactor|review|test)\b.*\b(?:python|javascript|typescript|java|go|rust|c\+\+|sql|code|unit\s+tests?|pytest|unittest|error)\b|"
    r"\bdef\s+\w+\s*\(|\bclass\s+\w+\s*[:(]|\.(?:py|ts|tsx|js|jsx|rs|go|java|cpp|sql)\b)",
    re.IGNORECASE,
)

_CODING_EXECUTION_RE = re.compile(
    r"\b(fix|inspect|run\s+(?:the\s+|all\s+)?tests?|in\s+my\s+project|project|repo|repository|codebase|"
    r"create\s+file|read\s+file|write\s+file|save|refactor|edit)\b",
    re.IGNORECASE,
)

_BROWSER_CONTEXT_REF_RE = re.compile(
    r"\b(page|tab|screen|cart|checkout|button|link|form|result|results|price|menu|option|options|site|website|order|item|items)\b",
    re.IGNORECASE,
)

_FOLLOWUP_CUE_RE = re.compile(
    r"\b(second\s+one|first\s+one|third\s+one|that\s+one|next\s+one|add\s+to\s+cart|"
    r"select\s+the|click\s+(?:the|that|it)|scroll|go\s+back|open\s+it|save\s+it|"
    r"continue|proceed|go\s+ahead|do\s+it|step\s+2|next\s+step)\b",
    re.IGNORECASE,
)

_REASONING_STRONG_RE = re.compile(
    r"(\banalyze\s+(?:this|the)\s+(?:problem|issue|situation|trade-?offs?|architecture|system|data)\b|"
    r"\bcompare\s+(?:approaches|options|solutions|architectures|strategies|alternatives|specifications|specs|\w+\s+and\s+\w+|three|two)\b|"
    r"\brecommend\s+(?:the\s+|a\s+)?(?:best\s+)?(?:solution|approach|option|strategy|one)\b|"
    r"\b(?:pros\s+and\s+cons|trade-?offs?|deep\s+dive|root\s+cause|step[- ]by[- ]step\s+(?:plan|analysis|strategy))\b|"
    r"\bdesign\s+(?:an?\s+)?(?:architecture|system|workflow|strategy|solution)\b|"
    r"\bevaluate\s+(?:the\s+)?(?:options|alternatives|approaches|risks)\b|"
    r"\bbest\s+option\b)",
    re.IGNORECASE,
)

_RESEARCH_STRONG_RE = re.compile(
    r"\b(research\b|multiple\s+websites|web\s+research|gather\s+evidence|"
    r"search\s+for\s+the\s+best\b|find\s+(?:a\s+|the\s+best\s+)?(?:restaurant|hotel|flight|laptop|phone|product)|"
    r"compare\s+(?:(?:three|two|\d+|the|several|different|various)\s+)*(?:specifications|specs|laptops|phones|smartphones|products|hotels|flights|restaurants|cameras|headphones|options|models))\b",
    re.IGNORECASE,
)

_VISION_TEXT_RE = re.compile(
    r"\b(analyze\s+(?:this|the)\s+(?:screenshot|image|photo|picture|frame|screen)|"
    r"read\s+(?:this|the)\s+(?:screenshot|image|photo|picture)|"
    r"(?:capture\s+(?:a\s+)?(?:camera\s+)?frame.*(?:analyze|see|read|explain|describe))|"
    r"what(?:'s|\s+is)\s+(?:on\s+(?:my|the)\s+screen|in\s+(?:this|the)\s+(?:screenshot|image|photo|picture))|"
    r"what\s+(?:can|do)\s+you\s+see|analyze\s+what\s+you\s+see|"
    r"read\s+(?:the\s+)?text\s+(?:from|in)\s+(?:the\s+)?(?:image|screenshot|photo|screen))\b",
    re.IGNORECASE,
)

_DOMAIN_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("train", re.compile(r"\b(train|irctc|pnr|railway|tracked\s+trains?)\b", re.IGNORECASE)),
    ("gmail", re.compile(r"\b(gmail|email|emails|inbox|e-?mail)\b", re.IGNORECASE)),
    ("calendar", re.compile(r"\b(calendar|meeting|meetings|appointment|agenda|schedule\s+an?\s+event)\b", re.IGNORECASE)),
    ("reminder", re.compile(r"\b(remind\s+me|reminder|reminders)\b", re.IGNORECASE)),
    ("camera", re.compile(r"\b(camera|webcam|take\s+a\s+photo|capture\s+(?:a\s+)?frame)\b", re.IGNORECASE)),
    ("document", re.compile(
        r"\b(word\s+doc|word\s+document|microsoft\s+word|powerpoint|ppt|pptx|docx|pdf|"
        r"presentation|slides?|report)\b",
        re.IGNORECASE,
    )),
    ("rag", re.compile(r"\b(rag|ingested\s+documents?|knowledge\s+base|indexed\s+documents?|saved\s+notes?)\b", re.IGNORECASE)),
    ("browser", re.compile(
        r"\b(amazon|flipkart|myntra|ajio|meesho|nykaa|swiggy|zomato|blinkit|zepto|instamart|"
        r"youtube|google\s+maps|directions\s+to|navigate\s+to|"
        r"browser|website|webpage|url|http://|https://|add\s+to\s+cart|checkout|"
        r"book\s+(?:a\s+|an\s+)?(?:table|restaurant)|reserve\s+(?:a\s+|an\s+)?table|order\s+food|"
        r"buy\s+.{1,60}\s+(?:on|from|online)|order\s+.{1,60}\s+(?:on|from)|shop\s+(?:on|for)\s+|"
        r"download\s+(?:this|the)\s+pdf|open\s+the\s+best\s+option|"
        r"search\s+(?:the\s+)?web|search\s+for|look\s+up\s+online)\b",
        re.IGNORECASE,
    )),
    ("research", re.compile(r"\b(research\b|multiple\s+websites|web\s+research|gather\s+evidence|compare\s+the\s+specifications)\b", re.IGNORECASE)),
    ("file", re.compile(
        r"\b(file|files|folder|directory|mkdir|workspace|read_file|create_file|delete_file|"
        r"on\s+(?:my\s+)?desktop|in\s+(?:my\s+)?documents|in\s+downloads)\b",
        re.IGNORECASE,
    )),
    ("desktop", re.compile(
        r"\b(open\s+(?:notepad|chrome|edge|word|powerpoint|excel|vscode|calculator|explorer|cmd|terminal)|"
        r"close\s+(?:notepad|chrome|edge|word|powerpoint|excel|vscode|calculator|explorer|cmd|terminal)|"
        r"launch\s+\w+|focus\s+window|type\s+text|press\s+key|hotkey|mouse\s+click|"
        r"click\s+(?:the|on)\s+\w+|in\s+terminal|in\s+cmd|run\s+(?:this\s+)?command|play\s+music|pause\s+music|volume)\b",
        re.IGNORECASE,
    )),
    ("system", re.compile(
        r"\b(what\s+time|current\s+time|time\s+is\s+it|today'?s\s+date|what\s+date|"
        r"what\s+day\s+is\s+it|system\s+info|system\s+status|calculate\b)\b",
        re.IGNORECASE,
    )),
    ("mobile", re.compile(r"\b(current\s+location|gps\s+location|search\s+contacts|mobile\s+notification)\b", re.IGNORECASE)),
)

_ACTION_IMPERATIVE_RE = re.compile(
    r"\b(open|close|launch|create|make|write|edit|update|delete|remove|save|"
    r"read|list|find|search|research|send|draft|book|reserve|order|add|click|type|"
    r"press|scroll|play|pause|stop|start|track|remind|schedule|run|execute|"
    r"check|fetch|inspect|fix|ingest|calculate|download)\b",
    re.IGNORECASE,
)

# Concrete food/booking slot hints (strictly dishes & cuisines—NEVER delivery site brands like Swiggy/Zomato/Blinkit).
_CONCRETE_FOOD_RE = re.compile(
    r"\b(pizza|biryani|burger|pasta|noodles|dosa|idli|rice|thali|curry|sandwich|salad|"
    r"sushi|taco|tacos|cake|coffee|tea|chai|lassi|juice|milkshake|smoothie|"
    r"pav\s+bhaji|butter\s+chicken|paneer|dal|roti|naan|korma|haleem|bhature|"
    r"shawarma|momos|fried\s+rice|uttapam|vada|samosa|paratha|kebab|manchurian|soup|"
    r"rolls?|wrap|ice\s+cream|dessert|pulao|pulav|khichdi|chole|rajma|poha|upma|maggi|"
    r"fries|nuggets|chowmein|hakka\s+noodles|lasagna|risotto|ramen|burrito|nachos|"
    r"gulab\s+jamun|rasmalai|italian|indian|chinese|mexican|thai|korean|japanese|"
    r"hyderabadi|mughlai|continental)\b",
    re.IGNORECASE,
)
_DELIVERY_PLATFORM_RE = re.compile(
    r"\b(swiggy|zomato|blinkit|zepto|instamart|ubereats|doordash|deliveroo|grubhub|foodpanda)\b",
    re.IGNORECASE,
)
_ECOMMERCE_PLATFORM_RE = re.compile(
    r"\b(amazon|flipkart|myntra|ajio|meesho|nykaa|ebay|walmart|target|bestbuy|bigbasket)\b",
    re.IGNORECASE,
)
_RESTAURANT_NOUN_RE = re.compile(
    r"\b(restaurant|cafe|bistro|kitchen|dhaba|bakery|pizzeria|eatery|hotel|diner)\b",
    re.IGNORECASE,
)
_GENERIC_FOOD_ORDER_RE = re.compile(
    r"(?:\b(order|get|buy|want)\s+(?:me\s+)?(?:some\s+)?(?:food|dinner|lunch|breakfast|meal|snacks?|something\s+to\s+eat|a\s+dish)\b"
    r"|\b(?:order|get|buy)\s+(?:something|anything)\s+(?:spicy|mild|hot|sweet|tasty|healthy|vegetarian|veg|non[- ]?veg)\b"
    r"|\b(?:order|get|buy)\s+(?:some\s+)?(?:spicy|mild|healthy|vegetarian|veg|non[- ]?veg)\s+(?:food|meal|dinner|lunch|snacks?)\b)",
    re.IGNORECASE,
)
_FOOD_REQUEST_CUE_RE = re.compile(
    r"\b(order|get|buy|checkout)\b.*\b(food|dinner|lunch|breakfast|meal|snacks?|eat|restaurant|dish|"
    r"pizza|biryani|burger|pasta|noodles|dosa|idli|rice|thali|curry|sandwich|salad|sushi|taco|paneer|pav\s+bhaji|fried\s+rice|"
    r"momos|shawarma|paratha|samosa|vada|uttapam|manchurian|kebab|chole|rajma|pulao|ramen|burrito|gulab\s+jamun)\b",
    re.IGNORECASE,
)
_SPICE_LEVEL_RE = re.compile(r"\b(extra\s+spicy|very\s+spicy|less\s+spicy|non[- ]spicy|spicy|mild)\b", re.IGNORECASE)
_DIETARY_PREF_RE = re.compile(r"\b(non[- ]?vegetarian|non[- ]?veg|vegetarian|veg\s+only|vegan|eggetarian|jain|veg)\b", re.IGNORECASE)
_BUDGET_RE = re.compile(r"\b(?:under|below|within|budget(?:\s+of)?)\s*(?:₹|rs\.?|inr|\$)?\s*(\d+)\b", re.IGNORECASE)
_BARE_BOOK_RESTAURANT_RE = re.compile(
    r"\b(book|reserve)\s+(?:a\s+|an\s+)?(restaurant|table)\b",
    re.IGNORECASE,
)
_GENERIC_ECOMMERCE_RE = re.compile(
    r"\b(?:buy|purchase|shop(?:\s+for)?|order)\s+(?:me\s+)?(?:something|anything|a\s+gift|some\s+items?|online)(?:\s+(?:on|from)\s+(?:amazon|flipkart|myntra|ajio|meesho|nykaa))?[\s.,!?]*$"
    r"|\bshop\s+on\s+(?:amazon|flipkart|myntra|ajio|meesho|nykaa)[\s.,!?]*$",
    re.IGNORECASE,
)
_ECOMMERCE_PRODUCT_CUE_RE = re.compile(
    r"\b(?:search\s+(?:amazon|flipkart|myntra|ajio)(?:\s+for)?|"
    r"(?:buy|purchase|shop(?:\s+on\s+(?:amazon|flipkart|myntra|ajio|meesho|nykaa))?\s+for|shop\s+for))\s+(.+)$"
    r"|\b(?:order|get)\s+(.+?)\s+(?:on|from)\s+(?:amazon|flipkart|myntra|ajio|meesho|nykaa)\b",
    re.IGNORECASE,
)
_TIME_SLOT_RE = re.compile(
    r"\b(today|tonight|tomorrow|this\s+weekend|weekend|monday|tuesday|wednesday|thursday|friday|saturday|sunday|"
    r"morning|afternoon|evening|night|lunchtime|dinner\s*time|\d{1,2}(?::\d{2})?\s*(?:am|pm)|at\s+\d{1,2})\b",
    re.IGNORECASE,
)
_PARTY_SIZE_RE = re.compile(
    r"\b(?:for|party\s+of|table\s+for)\s+\d+|\b\d+\s+(?:people|guests?|persons?)\b",
    re.IGNORECASE,
)
_RETRY_CUE_RE = re.compile(
    r"^(?:hey\s+luck[, ]+)?(?:on\s+)?(?:please\s+)?(?:try\s+again|retry|continue|proceed|do\s+it(?:\s+now)?|go\s+ahead|resume(?:\s+it)?)(?:\s+please)?[\s.,!?]*$",
    re.IGNORECASE,
)
_MEMORY_FAV_FOOD_RE = re.compile(
    r"(?:pref_key\s*=\s*(?:favorite_food|favourite_food|food_preference|preferred_food)\s*,\s*value\s*=\s*([^\n]+))"
    r"|(?:\((?:favorite_food|favourite_food|food_preference|preferred_food)\)\s*:\s*(?:.*?value\s*=\s*)?([^\n]+))"
    r"|(?:(?:favorite_food|favou?rite\s+food|liked|prefers?)\s*[:=]\s*([^\n]+))",
    re.IGNORECASE,
)

_GENERIC_DISH_STOPWORDS = frozenset({
    "from", "at", "on", "via", "with", "to", "in", "of", "the", "a", "an", "by", "near", "some", "me",
    "food", "some food", "dinner", "lunch", "breakfast", "meal", "meals", "snack", "snacks",
    "something", "anything", "something to eat", "something spicy", "something mild",
    "something sweet", "something veg", "something vegetarian", "a dish", "dish",
    "restaurant", "a restaurant", "for me", "please", "online", "now", "it", "this", "that",
    "checkout", "proceed to checkout", "place order", "and place order", "place the order",
    "cart", "my cart", "the cart", "payment", "pay", "pay now", "order",
    "swiggy", "zomato", "blinkit", "zepto", "instamart", "amazon", "flipkart", "myntra", "ajio",
    "try again", "on try again", "continue", "proceed", "retry", "do it now",
    "veg", "vegetarian", "non veg", "non-veg", "non vegetarian", "spicy", "mild",
})


def is_retry_or_continue_cue(text: str) -> bool:
    """Return True for short retry/continuation phrases without new target details."""
    return bool(_RETRY_CUE_RE.match((text or "").strip()))


def _split_context_brief(context_brief: str | None) -> tuple[str, list[str]]:
    """Separate trusted non-browser context from untrusted webpage text & stored memory suggestions.

    Returns ``(trusted_text, memory_suggestions)``.
    Browser observations / ``[UNTRUSTED_WEBPAGE_DATA]`` are completely discarded so webpage text
    can never pose as confirmed user preferences. Stored ``[PREFERENCES]`` items are returned only
    as unconfirmed suggestions.
    """
    if not context_brief:
        return "", []

    trusted_lines: list[str] = []
    memory_suggestions: list[str] = []
    section = "trusted"

    for raw_line in str(context_brief).splitlines():
        line = raw_line.strip()
        if not line:
            continue
        low = line.lower()

        if any(
            marker in low
            for marker in (
                "[untrusted_webpage_data]",
                "persistent browser session",
                "active persistent browser session",
                "page snippet",
                "selectable results",
                "interactive elements",
                "pre-existing baseline cart",
                "current cart/form state",
                "restaurant/store context",
                "domain context",
                "form/filter context",
                "preserved evidence/documents",
                "general browsing safety rules",
                "preserved search results",
            )
        ):
            section = "untrusted_browser"
            continue
        if low.startswith("retrieved relevant memories"):
            section = "memories"
            continue
        if low.startswith("language policy for this turn"):
            section = "policy"
            continue
        if low.startswith("current in-memory camera"):
            section = "camera"
            continue

        if section == "memories":
            if "[preferences]" in low or "favorite" in low or "favourite" in low:
                m_fav = _MEMORY_FAV_FOOD_RE.search(line)
                if m_fav:
                    val = next((g for g in m_fav.groups() if g), "").strip(" .,'\"")
                    if val and val.lower() not in _GENERIC_DISH_STOPWORDS:
                        if val not in memory_suggestions:
                            memory_suggestions.append(val)
            continue

        if section in ("untrusted_browser", "policy", "camera"):
            continue

        # Also strip trailing "[UNTRUSTED_WEBPAGE_DATA]" inline fragments if present
        if "[untrusted_webpage_data]" not in low:
            trusted_lines.append(line)

    return "\n".join(trusted_lines), memory_suggestions


def _extract_restaurant_name(text: str) -> str | None:
    """Extract explicit restaurant name from phrases like 'from Paradise' or 'at Spice Garden'."""
    if not text:
        return None
    m = re.search(
        r"\b(?:from|at)\s+(?:restaurant\s+)?([A-Za-z][A-Za-z0-9'& .-]{1,45}?)(?=\s+(?:tonight|today|tomorrow|for|now|please|under|below|on\s+(?:swiggy|zomato))\b|[.,!?]|$)",
        text,
        re.IGNORECASE,
    )
    if not m:
        return None
    cand = m.group(1).strip(" .,")
    cand_low = cand.lower()
    if cand_low in _GENERIC_DISH_STOPWORDS or cand_low in ("home", "work", "current location", "here", "me", "the restaurant", "a restaurant"):
        return None
    if _DELIVERY_PLATFORM_RE.fullmatch(cand_low):
        return None
    return cand


def _extract_explicit_food_phrase(text: str) -> str | None:
    """Extract an explicitly requested dish/cuisine from user text, excluding sites and generics."""
    raw = (text or "").strip()
    if not raw or is_retry_or_continue_cue(raw):
        return None

    # When resuming a clarified request formatted as "Original request: ...\nUser clarification: ...",
    # prioritize the explicit clarification segment so "Order food." does not shadow the new reply.
    if "user clarification:" in raw.lower():
        raw = re.split(r"user\s+clarification\s*:", raw, flags=re.I)[-1].strip()
        if not raw:
            return None

    m_concrete = _CONCRETE_FOOD_RE.search(raw)
    cleaned = re.sub(
        r"^(?:hey\s+luck[, ]+)?(?:actually[, ]+)?(?:please\s+|can\s+you\s+|i\s+want\s+to\s+|i(?:'d|\s+would)\s+like\s+to\s+)?",
        "",
        raw,
        flags=re.I,
    ).strip()
    m_ord = re.search(
        r"\b(?:order|get|buy|want|craving|prefer|choose|pick|make\s+it|proceed\s+with|continue\s+with|go\s+with|switch\s+to|change(?:\s+order)?\s+to"
        r"|have(?!\s+(?:asked|told|said|ordered|requested|tried|been|done|to|you)\b))\s+(.+)$",
        cleaned,
        flags=re.I,
    )
    if m_ord:
        frag = m_ord.group(1).strip()
        frag = re.sub(
            r"\b(?:from\s+[A-Za-z0-9'& .-]+|on(?:\s+(?:swiggy|zomato|blinkit|zepto|instamart|amazon))?|via\s+[A-Za-z0-9'& .-]+|"
            r"to\s+(?:the\s+)?cart|for\s+me|for\s+\d+\s+people|tonight|today|now|please|under\s+.*|"
            r"what\s+are\s+you\s+doing|why\s+(?:didn't|did\s+not|aren't|are\s+not|haven't|have\s+not)\s+you.*|"
            r"where\s+is\s+it|hurry\s+up|tell\s+me)\b.*$",
            "",
            frag,
            flags=re.I,
        ).strip(" ,.!?")
        frag = re.sub(r"^(?:and|some|a|an|the|me|on|via|from|at|in)\s+", "", frag, flags=re.I).strip()
        frag_low = re.sub(r"\s+", " ", frag.lower())
        if (
            frag
            and frag_low not in _GENERIC_DISH_STOPWORDS
            and not _GENERIC_FOOD_ORDER_RE.fullmatch(raw)
            and not re.match(r"^(?:a\s+|an\s+)?(?:restaurant|table)\b", frag_low)
        ):
            if m_concrete or (1 <= len(frag.split()) <= 6 and not _SPICE_LEVEL_RE.fullmatch(frag_low) and not _DIETARY_PREF_RE.fullmatch(frag_low)):
                return frag[:80]

    # Handle bare clarification reply or phrase with a concrete food token (e.g. "Paneer tikka", "Masala Dosa")
    words = re.findall(r"[A-Za-z0-9'-]+", cleaned)
    if 1 <= len(words) <= 5:
        bare = " ".join(words)
        bare_low = bare.lower()
        if (
            bare_low not in _GENERIC_DISH_STOPWORDS
            and not _SPICE_LEVEL_RE.fullmatch(bare_low)
            and not _DIETARY_PREF_RE.fullmatch(bare_low)
            and not _DELIVERY_PLATFORM_RE.fullmatch(bare_low)
            and not _SIMPLE_FACTUAL_PREFIX_RE.match(bare_low)
            and not _GREETING_OR_ACK_RE.match(bare_low)
            and not re.match(r"^(?:in|near|at|on|for)\s+", bare_low)
        ):
            if m_concrete:
                return bare

    if m_concrete:
        m_rich = re.search(
            r"\b(?:(?:veg|non[- ]?veg|chicken|mutton|paneer|egg|butter|masala|fried|dum|cheese|margherita)\s+)*"
            + re.escape(m_concrete.group(1))
            + r"(?:\s+(?:rice|masala|curry|pizza|biryani|dosa|noodles|tikka))?\b",
            raw,
            re.IGNORECASE,
        )
        return (m_rich.group(0) if m_rich else m_concrete.group(1)).strip()
    return None


def _extract_ecommerce_product(text: str) -> str | None:
    """Extract an explicitly requested product name when shopping on ecommerce sites."""
    raw = (text or "").strip()
    if not raw or _GENERIC_ECOMMERCE_RE.search(raw):
        return None
    if _CONCRETE_FOOD_RE.search(raw) or _DELIVERY_PLATFORM_RE.search(raw):
        return None
    m = _ECOMMERCE_PRODUCT_CUE_RE.search(raw)
    if not m:
        return None
    captured = next((g for g in m.groups() if g), "")
    prod = re.sub(
        r"\b(?:on\s+(?:amazon|flipkart|myntra|ajio|meesho|nykaa)|from\s+(?:amazon|flipkart|myntra|ajio|meesho|nykaa)|"
        r"and\s+add\s+to\s+cart|to\s+(?:the\s+)?cart|and\s+checkout|and\s+place\s+order|and\s+pay|under\s+.*|below\s+.*|for\s+me|please|now)\b.*$",
        "",
        captured,
        flags=re.I,
    ).strip(" .,")
    prod = re.sub(r"^(?:me\s+|a\s+|an\s+|the\s+|some\s+)", "", prod, flags=re.I).strip()
    prod_low = prod.lower()
    if not prod or prod_low in _GENERIC_DISH_STOPWORDS or prod_low in ("products", "product", "items", "item", "gift", "something", "anything"):
        return None
    if _ECOMMERCE_PLATFORM_RE.fullmatch(prod_low):
        return None
    return prod[:80]


def _match_tool_domains(text: str) -> tuple[str, ...]:
    matched: list[str] = []
    for domain, pat in _DOMAIN_PATTERNS:
        if pat.search(text):
            matched.append(domain)
    return tuple(matched)


def _trusted_user_history_window(history: list[dict[str, str]] | None) -> str:
    """Collect ONLY recent trusted ``role == 'user'`` utterances, never assistant/memory echoes."""
    if not history:
        return ""
    user_lines: list[str] = []
    for turn in history[-6:]:
        role = str(turn.get("role") or "").strip().lower()
        if role != "user":
            continue
        c = str(turn.get("content") or "").strip()
        if not c or is_retry_or_continue_cue(c):
            continue
        user_lines.append(c)
    # Keep at most the latest 2 non-retry user turns to prevent stale distant history contamination
    return "\n".join(user_lines[-2:])


def build_transactional_context(
    cleaned: str,
    *,
    history: list[dict[str, str]] | None = None,
    context_brief: str | None = None,
    active_context: TransactionalContext | dict[str, Any] | None = None,
) -> tuple[TransactionalContext, str | None]:
    """Build deterministic TransactionalContext with strict provenance and detect missing info."""
    trusted_brief, memory_suggestions = _split_context_brief(context_brief)
    prior_tx: TransactionalContext | None = None
    if isinstance(active_context, TransactionalContext):
        prior_tx = active_context.model_copy(deep=True)
    elif isinstance(active_context, dict) and active_context:
        try:
            prior_tx = TransactionalContext(**active_context)
        except Exception:
            prior_tx = None

    user_hist = _trusted_user_history_window(history)
    # Remove platform/site brands before inspecting user food tokens
    sanitized_cleaned = _DELIVERY_PLATFORM_RE.sub("", cleaned or "").strip()
    trusted_non_memory = "\n".join(p for p in (user_hist, trusted_brief) if p).strip()
    sanitized_trusted = _DELIVERY_PLATFORM_RE.sub("", trusted_non_memory).strip()

    is_retry = is_retry_or_continue_cue(cleaned)

    # Determine workflow type from current turn or prior active transactional task
    wf_type: str = prior_tx.workflow_type if prior_tx is not None else "none"
    has_delivery_brand = bool(_DELIVERY_PLATFORM_RE.search(cleaned or ""))
    has_ecom_brand = bool(_ECOMMERCE_PLATFORM_RE.search(cleaned or ""))
    has_order_verb = bool(re.search(r"\b(order|get|buy|want|shop|purchase)\b", cleaned or "", re.I))
    if _BARE_BOOK_RESTAURANT_RE.search(cleaned) and not re.search(r"\b(find|search|look\s+for|compare)\b", cleaned, re.I):
        wf_type = "restaurant_booking"
    elif _GENERIC_FOOD_ORDER_RE.search(sanitized_cleaned) or _FOOD_REQUEST_CUE_RE.search(sanitized_cleaned) or (has_delivery_brand and has_order_verb and not has_ecom_brand):
        wf_type = "food_ordering"
    elif (
        _GENERIC_ECOMMERCE_RE.search(cleaned)
        or (
            not has_delivery_brand
            and not _CONCRETE_FOOD_RE.search(sanitized_cleaned)
            and (_ECOMMERCE_PRODUCT_CUE_RE.search(cleaned) or (has_ecom_brand and has_order_verb))
        )
    ):
        wf_type = "ecommerce_shopping"

    if wf_type == "none":
        return TransactionalContext(workflow_type="none", suggested_preferences=memory_suggestions), None

    slots: dict[str, PreferenceSlot] = dict(prior_tx.slots) if prior_tx is not None else {}
    confirmed_terms: list[str] = list(prior_tx.confirmed_terms) if prior_tx is not None else []
    suggestions: list[str] = list(dict.fromkeys([*(prior_tx.suggested_preferences if prior_tx else []), *memory_suggestions]))

    def _set_slot(name: str, val: str | None, source: PreferenceSource) -> None:
        if not val:
            return
        clean_v = val.strip()
        if not clean_v:
            return
        is_conf = source in (PreferenceSource.EXPLICIT_CURRENT_TURN, PreferenceSource.CONFIRMED_ACTIVE_TASK)
        slots[name] = PreferenceSlot(value=clean_v, source=source, confirmed=is_conf)
        if is_conf and clean_v not in confirmed_terms:
            confirmed_terms.append(clean_v)

    if wf_type == "food_ordering":
        # 1. Extract explicit slots from current user turn first
        dish_now = _extract_explicit_food_phrase(sanitized_cleaned)
        rest_now = _extract_restaurant_name(cleaned)
        spice_now = _SPICE_LEVEL_RE.search(sanitized_cleaned)
        diet_now = _DIETARY_PREF_RE.search(sanitized_cleaned)
        budget_now = _BUDGET_RE.search(sanitized_cleaned)

        if dish_now:
            _set_slot("dish", dish_now, PreferenceSource.EXPLICIT_CURRENT_TURN)
        if rest_now:
            _set_slot("restaurant", rest_now, PreferenceSource.EXPLICIT_CURRENT_TURN)
        if spice_now:
            _set_slot("spice_level", spice_now.group(1), PreferenceSource.EXPLICIT_CURRENT_TURN)
        if diet_now:
            _set_slot("dietary", diet_now.group(1), PreferenceSource.EXPLICIT_CURRENT_TURN)
        if budget_now:
            _set_slot("budget", budget_now.group(0), PreferenceSource.EXPLICIT_CURRENT_TURN)

        # 2. If still missing and trusted caller/user history supplied it, mark CONFIRMED_ACTIVE_TASK
        if "dish" not in slots or not slots["dish"].confirmed:
            dish_hist = _extract_explicit_food_phrase(sanitized_trusted)
            if dish_hist:
                _set_slot("dish", dish_hist, PreferenceSource.CONFIRMED_ACTIVE_TASK)
        if "restaurant" not in slots or not slots["restaurant"].confirmed:
            rest_hist = _extract_restaurant_name(trusted_non_memory)
            if rest_hist:
                _set_slot("restaurant", rest_hist, PreferenceSource.CONFIRMED_ACTIVE_TASK)

        # 3. Record stored user preference suggestion (NEVER confirmed!)
        for sug in suggestions:
            if "favorite_suggestion" not in slots:
                slots["favorite_suggestion"] = PreferenceSlot(
                    value=sug,
                    source=PreferenceSource.STORED_USER_PREFERENCE,
                    confirmed=False,
                )

        has_confirmed_dish = bool(slots.get("dish") and slots["dish"].confirmed and slots["dish"].value)
        has_confirmed_rest = bool(slots.get("restaurant") and slots["restaurant"].confirmed and slots["restaurant"].value)
        has_spice = bool(slots.get("spice_level") and slots["spice_level"].confirmed)
        has_diet = bool(slots.get("dietary") and slots["dietary"].confirmed)

        missing: list[str] = []
        clar_prompt: str | None = None
        if not has_confirmed_dish:
            if has_confirmed_rest:
                rest_val = slots["restaurant"].value
                missing = ["dish or item"]
                clar_prompt = f"What dish or food item would you like to order from {rest_val}?"
            elif has_spice and not has_diet:
                missing = ["dietary preference", "food item"]
                clar_prompt = (
                    f"Got it — something {slots['spice_level'].value}. "
                    "Would you prefer vegetarian or non-vegetarian food, or a specific dish?"
                )
            elif has_spice and has_diet:
                missing = ["food item"]
                clar_prompt = (
                    f"Got it — {slots['spice_level'].value} {slots['dietary'].value}. "
                    "What specific food or cuisine would you like me to order?"
                )
            elif has_diet:
                missing = ["food item"]
                clar_prompt = (
                    f"Got it — {slots['dietary'].value}. "
                    "What specific food item or cuisine would you like to order?"
                )
            else:
                missing = ["food item or cuisine", "restaurant"]
                if suggestions:
                    clar_prompt = (
                        f"What food or cuisine would you like to order? "
                        f"You previously liked {suggestions[0]} — would you like that today, or something else?"
                    )
                else:
                    clar_prompt = "What food or cuisine would you like to order, and do you have a preferred restaurant?"

        tx = TransactionalContext(
            workflow_type="food_ordering",
            slots=slots,
            confirmed_terms=confirmed_terms,
            suggested_preferences=suggestions,
            missing_slots=missing,
            clarification_stage="awaiting_food_details" if missing else "ready",
            unresolved_task_id=prior_tx.unresolved_task_id if prior_tx else None,
            original_goal=(prior_tx.original_goal if prior_tx and prior_tx.original_goal else cleaned),
            has_sufficient_details=not bool(missing),
        )
        return tx, clar_prompt

    if wf_type == "restaurant_booking":
        combined_trusted = f"{sanitized_cleaned}\n{sanitized_trusted}".strip()
        m_time = _TIME_SLOT_RE.search(combined_trusted)
        m_party = _PARTY_SIZE_RE.search(combined_trusted)
        rest_bk = _extract_restaurant_name(cleaned) or _extract_restaurant_name(trusted_non_memory)
        m_loc = re.search(r"\b(in|near|at)\s+([A-Za-z]{3,})\b", combined_trusted)
        m_food = _CONCRETE_FOOD_RE.search(combined_trusted)

        if m_time:
            _set_slot("date_time", m_time.group(0), PreferenceSource.EXPLICIT_CURRENT_TURN if _TIME_SLOT_RE.search(sanitized_cleaned) else PreferenceSource.CONFIRMED_ACTIVE_TASK)
        if m_party:
            _set_slot("party_size", m_party.group(0), PreferenceSource.EXPLICIT_CURRENT_TURN if _PARTY_SIZE_RE.search(sanitized_cleaned) else PreferenceSource.CONFIRMED_ACTIVE_TASK)
        if rest_bk:
            _set_slot("restaurant", rest_bk, PreferenceSource.EXPLICIT_CURRENT_TURN)
        if m_food:
            _set_slot("cuisine", m_food.group(0), PreferenceSource.EXPLICIT_CURRENT_TURN)
        if m_loc and not rest_bk:
            _set_slot("location", m_loc.group(0), PreferenceSource.EXPLICIT_CURRENT_TURN)

        missing = []
        if "date_time" not in slots:
            missing.append("date and time")
        if "party_size" not in slots:
            missing.append("party size")
        if not any(k in slots for k in ("restaurant", "cuisine", "location")):
            missing.append("cuisine or restaurant/location")

        clar_prompt = None
        if missing and (not is_retry or missing):
            clar_prompt = f"I can help book a restaurant once I know your preferences: {', '.join(missing)}."

        tx = TransactionalContext(
            workflow_type="restaurant_booking",
            slots=slots,
            confirmed_terms=confirmed_terms,
            suggested_preferences=suggestions,
            missing_slots=missing,
            clarification_stage="awaiting_booking_details" if missing else "ready",
            unresolved_task_id=prior_tx.unresolved_task_id if prior_tx else None,
            original_goal=(prior_tx.original_goal if prior_tx and prior_tx.original_goal else cleaned),
            has_sufficient_details=not bool(missing),
        )
        return tx, clar_prompt

    # Ecommerce shopping
    prod = _extract_ecommerce_product(cleaned) or _extract_ecommerce_product(trusted_non_memory)
    budget_ec = _BUDGET_RE.search(cleaned or "")
    ecom_site = _ECOMMERCE_PLATFORM_RE.search(cleaned or "")
    if budget_ec:
        _set_slot("budget", budget_ec.group(0), PreferenceSource.EXPLICIT_CURRENT_TURN)
    if ecom_site:
        _set_slot("platform", ecom_site.group(0), PreferenceSource.EXPLICIT_CURRENT_TURN)
    if prod:
        _set_slot("product", prod, PreferenceSource.EXPLICIT_CURRENT_TURN)
    missing_ec = [] if ("product" in slots and slots["product"].confirmed) else ["product"]
    clar_ec = "What specific product would you like me to search for or buy?" if missing_ec else None
    tx_ec = TransactionalContext(
        workflow_type="ecommerce_shopping",
        slots=slots,
        confirmed_terms=confirmed_terms,
        suggested_preferences=suggestions,
        missing_slots=missing_ec,
        clarification_stage="awaiting_product" if missing_ec else "ready",
        unresolved_task_id=prior_tx.unresolved_task_id if prior_tx else None,
        original_goal=(prior_tx.original_goal if prior_tx and prior_tx.original_goal else cleaned),
        has_sufficient_details=not bool(missing_ec),
    )
    return tx_ec, clar_ec


def _detect_missing_preferences(
    cleaned: str,
    *,
    history: list[dict[str, str]] | None = None,
    context_brief: str | None = None,
    has_browser_activity: bool = False,
    resumed_task: bool = False,
    active_transactional_context: TransactionalContext | dict[str, Any] | None = None,
) -> tuple[bool, list[str], str | None, TransactionalContext | None]:
    """Identify genuinely missing user preferences with strict provenance isolation.

    Passive browser activity or untrusted webpage text NEVER satisfies missing preferences.
    """
    _ = has_browser_activity  # Deliberately ignored: browser activity does not imply confirmed user preferences
    _ = resumed_task  # Evaluated via active_transactional_context & user history rather than skipping blindly

    tx, clar_prompt = build_transactional_context(
        cleaned,
        history=history,
        context_brief=context_brief,
        active_context=active_transactional_context,
    )
    if tx.workflow_type != "none":
        if not tx.has_sufficient_details:
            return True, list(tx.missing_slots), clar_prompt, tx
        return False, [], None, tx

    # 3. Bare "Send email" with no recipient and no body/subject
    trusted_brief, _ = _split_context_brief(context_brief)
    combined_trusted = f"{cleaned}\n{_trusted_user_history_window(history)}\n{trusted_brief}"
    if re.match(r"^(?:please\s+)?(?:send|write|draft)\s+(?:an?\s+)?e-?mail[\s.,!?]*$", cleaned, re.I):
        if "@" not in combined_trusted and not re.search(r"\bto\s+\w+", combined_trusted, re.I):
            missing = ["recipient", "subject or message content"]
            return True, missing, "Who should I send the email to, and what would you like it to say?", None

    return False, [], None, None


def merge_transactional_clarification(
    prior_tx: TransactionalContext | dict[str, Any] | None,
    user_reply: str,
    *,
    context_brief: str | None = None,
) -> tuple[TransactionalContext, str | None]:
    """Merge a user's clarification turn into an existing TransactionalContext cleanly."""
    clean_reply = (user_reply or "").strip()
    low_reply = clean_reply.lower().strip(" .!?,:;")

    base_tx: TransactionalContext | None = None
    if isinstance(prior_tx, TransactionalContext):
        base_tx = prior_tx.model_copy(deep=True)
    elif isinstance(prior_tx, dict) and prior_tx:
        try:
            base_tx = TransactionalContext(**prior_tx)
        except Exception:
            base_tx = None

    if base_tx is None or base_tx.workflow_type == "none":
        return build_transactional_context(clean_reply, context_brief=context_brief)

    # Explicit confirmation of an offered single memory suggestion (e.g. "Yes" to "Would you like Paneer fried rice today?")
    if (
        base_tx.workflow_type == "food_ordering"
        and base_tx.suggested_preferences
        and low_reply in ("yes", "yeah", "yep", "sure", "ok", "okay", "that one", "same", "yes please", "sure thing")
    ):
        chosen = base_tx.suggested_preferences[0]
        base_tx.slots["dish"] = PreferenceSlot(
            value=chosen,
            source=PreferenceSource.CONFIRMED_ACTIVE_TASK,
            confirmed=True,
        )
        if chosen not in base_tx.confirmed_terms:
            base_tx.confirmed_terms.append(chosen)
        base_tx.missing_slots = []
        base_tx.clarification_stage = "ready"
        base_tx.has_sufficient_details = True
        return base_tx, None

    # Handle bare dish/restaurant/product/booking reply that may not contain an action verb
    sanitized_reply = _DELIVERY_PLATFORM_RE.sub("", clean_reply)
    sanitized_reply = re.sub(r"\b(?:on|via|from|use|in)\s*$", "", sanitized_reply.strip(), flags=re.I).strip(" .,!?")
    sanitized_reply_low = sanitized_reply.lower().strip()

    if (
        base_tx.workflow_type == "food_ordering"
        and sanitized_reply
        and not is_retry_or_continue_cue(clean_reply)
        and not _SPICE_LEVEL_RE.fullmatch(sanitized_reply_low)
        and not _DIETARY_PREF_RE.fullmatch(sanitized_reply_low)
        and sanitized_reply_low not in _GENERIC_DISH_STOPWORDS
        and 1 <= len(sanitized_reply.split()) <= 6
    ):
        extracted = _extract_explicit_food_phrase(sanitized_reply)
        explicit_rest = _extract_restaurant_name(clean_reply)
        if explicit_rest and not extracted:
            base_tx.slots["restaurant"] = PreferenceSlot(
                value=explicit_rest,
                source=PreferenceSource.CONFIRMED_ACTIVE_TASK,
                confirmed=True,
            )
        elif not extracted and _RESTAURANT_NOUN_RE.search(sanitized_reply) and not _CONCRETE_FOOD_RE.search(sanitized_reply):
            base_tx.slots["restaurant"] = PreferenceSlot(
                value=sanitized_reply,
                source=PreferenceSource.CONFIRMED_ACTIVE_TASK,
                confirmed=True,
            )
        else:
            if not extracted and not explicit_rest:
                # Preserve direct user dish reply cleanly (e.g., "Chicken Manchurian", "Idli Sambar")
                if not _SIMPLE_FACTUAL_PREFIX_RE.match(sanitized_reply_low) and not _ACTION_IMPERATIVE_RE.match(sanitized_reply_low):
                    extracted = sanitized_reply
            if extracted:
                base_tx.slots["dish"] = PreferenceSlot(
                    value=extracted,
                    source=PreferenceSource.CONFIRMED_ACTIVE_TASK,
                    confirmed=True,
                )
                if extracted not in base_tx.confirmed_terms:
                    base_tx.confirmed_terms.append(extracted)
    elif (
        base_tx.workflow_type == "ecommerce_shopping"
        and not is_retry_or_continue_cue(clean_reply)
        and low_reply not in _GENERIC_DISH_STOPWORDS
        and not _ECOMMERCE_PLATFORM_RE.fullmatch(low_reply)
        and 1 <= len(clean_reply.split()) <= 8
    ):
        cleaned_ec_reply = re.sub(_BUDGET_RE, "", clean_reply).strip(" .,!?")
        cleaned_ec_reply = re.sub(
            r"\b(?:on|from)\s+(?:amazon|flipkart|myntra|ajio|meesho|nykaa)\b",
            "",
            cleaned_ec_reply,
            flags=re.I,
        ).strip(" .,!?")
        prod = _extract_ecommerce_product(clean_reply) or cleaned_ec_reply
        if prod and prod.lower() not in _GENERIC_DISH_STOPWORDS and not _ECOMMERCE_PLATFORM_RE.fullmatch(prod.lower()):
            base_tx.slots["product"] = PreferenceSlot(
                value=prod,
                source=PreferenceSource.CONFIRMED_ACTIVE_TASK,
                confirmed=True,
            )
            if prod not in base_tx.confirmed_terms:
                base_tx.confirmed_terms.append(prod)
    elif (
        base_tx.workflow_type == "restaurant_booking"
        and not is_retry_or_continue_cue(clean_reply)
        and not _TIME_SLOT_RE.search(clean_reply)
        and not _PARTY_SIZE_RE.search(clean_reply)
        and low_reply not in _GENERIC_DISH_STOPWORDS
        and 1 <= len(clean_reply.split()) <= 5
    ):
        rest_or_cuisine = _extract_restaurant_name(clean_reply) or clean_reply.strip(" .,!?")
        if rest_or_cuisine:
            slot_key = "cuisine" if _CONCRETE_FOOD_RE.fullmatch(rest_or_cuisine.lower()) else "restaurant"
            base_tx.slots[slot_key] = PreferenceSlot(
                value=rest_or_cuisine,
                source=PreferenceSource.CONFIRMED_ACTIVE_TASK,
                confirmed=True,
            )
            if rest_or_cuisine not in base_tx.confirmed_terms:
                base_tx.confirmed_terms.append(rest_or_cuisine)

    return build_transactional_context(
        clean_reply,
        context_brief=context_brief,
        active_context=base_tx,
    )


class IntentRouter:
    """Centralized Intent & Capability Router producing structured IntentRoute contracts."""

    @classmethod
    def route(
        cls,
        text: str = "",
        *,
        operation: str = "reply",
        tools: list[dict[str, Any]] | None = None,
        tools_required: bool | None = None,
        explicit_profile: ModelProfileName | str | None = None,
        task_category: str | None = None,
        has_image: bool = False,
        has_browser_activity: bool = False,
        resumed_task: bool = False,
        active_task_domains: tuple[str, ...] = (),
        active_transactional_context: TransactionalContext | dict[str, Any] | None = None,
        history: list[dict[str, str]] | None = None,
        context_brief: str | None = None,
        security_blackout: bool = False,
        registry: ToolRegistry | None = None,
        schema_format: str = "gemini",
    ) -> IntentRoute:
        cleaned = (text or "").strip()
        op = (operation or "reply").strip().lower()
        domains = _match_tool_domains(cleaned) if cleaned else ()

        # Explicit override path (callers like Planner, MemoryExtractor, VisionAnalyzer)
        if explicit_profile is not None:
            prof = (
                explicit_profile
                if isinstance(explicit_profile, ModelProfileName)
                else ModelProfileName(str(explicit_profile).strip().lower())
            )
            route = cls._from_explicit_profile(
                prof,
                cleaned=cleaned,
                domains=domains,
                tools=tools,
                tools_required=tools_required,
                task_category=task_category,
                has_browser_activity=has_browser_activity,
                resumed_task=resumed_task,
                security_blackout=security_blackout,
            )
            return cls._attach_scoped_tools(route, registry=registry, schema_format=schema_format, security_blackout=security_blackout)

        # Operation-driven routes
        if op == "vision" or has_image:
            wants_cam = any(w in cleaned.lower() for w in ("capture", "camera", "webcam", "take a photo"))
            vision_domains = ("camera",) if wants_cam else ()
            caps = [CapabilityCategory.VISION]
            sec: list[IntentCategory] = []
            if any(w in cleaned.lower() for w in ("explain", "describe", "what", "tell")):
                caps.append(CapabilityCategory.CONVERSATION)
                sec.append(IntentCategory.CONVERSATION)
            route = IntentRoute(
                primary_intent=IntentCategory.VISION,
                secondary_intents=sec,
                required_capabilities=caps,
                selected_profile=ModelProfileName.VISION,
                task_category=task_category or "vision",
                relevant_tool_domains=cls._filter_blackout_domains(vision_domains, security_blackout),
                tools_required=wants_cam and not security_blackout,
                requires_reasoning=False,
                requires_execution=wants_cam and not security_blackout,
                confidence=0.98,
                reason="Visual input requires VISION capability and vision-capable model.",
            )
            return cls._attach_scoped_tools(route, registry=registry, schema_format=schema_format, security_blackout=security_blackout)

        if op == "audio":
            route = IntentRoute(
                primary_intent=IntentCategory.CONVERSATION,
                required_capabilities=[CapabilityCategory.CONVERSATION],
                selected_profile=ModelProfileName.GENERAL,
                task_category=task_category or "audio_transcription",
                tools_required=False,
                confidence=0.95,
                reason="Audio transcription operation.",
            )
            return route

        if op == "plan":
            route = cls._build_planning_route(cleaned, domains=domains, task_category=task_category, security_blackout=security_blackout)
            return cls._attach_scoped_tools(route, registry=registry, schema_format=schema_format, security_blackout=security_blackout)

        if op == "structured":
            route = IntentRoute(
                primary_intent=IntentCategory.CONVERSATION,
                required_capabilities=[CapabilityCategory.CONVERSATION],
                selected_profile=ModelProfileName.FAST_CHAT,
                task_category=task_category or "structured_output",
                tools_required=False,
                confidence=0.92,
                reason="Structured extraction/evaluation uses FAST_CHAT profile.",
            )
            return route

        # Greeting or short acknowledgment (never hijacked by background browser sessions)
        if not cleaned or _GREETING_OR_ACK_RE.match(cleaned):
            return IntentRoute(
                primary_intent=IntentCategory.CONVERSATION,
                required_capabilities=[CapabilityCategory.CONVERSATION],
                selected_profile=ModelProfileName.FAST_CHAT,
                task_category=task_category or "conversation",
                tools_required=False,
                requires_reasoning=False,
                requires_execution=False,
                confidence=0.99,
                reason="Simple greeting or conversational acknowledgment.",
            )

        is_simple_factual = bool(_SIMPLE_FACTUAL_PREFIX_RE.match(cleaned)) and not _ACTION_IMPERATIVE_RE.search(cleaned)
        is_followup = bool(_FOLLOWUP_CUE_RE.search(cleaned)) or bool(_BROWSER_CONTEXT_REF_RE.search(cleaned))

        # Apply active workflow / browser continuity ONLY when request isn't unrelated chitchat/factual Q
        if has_browser_activity and "browser" not in domains and (not is_simple_factual or is_followup):
            domains = (*domains, "browser")
        if active_task_domains and (resumed_task or (is_followup and not is_simple_factual)):
            domains = tuple(dict.fromkeys([*active_task_domains, *domains]))

        # Check clarification / missing preferences before deciding execution tools
        needs_clar, missing_prefs, clar_prompt, tx_ctx = _detect_missing_preferences(
            cleaned,
            history=history,
            context_brief=context_brief,
            has_browser_activity=has_browser_activity,
            resumed_task=resumed_task,
            active_transactional_context=active_transactional_context,
        )
        if tx_ctx is not None and tx_ctx.workflow_type != "none" and "browser" not in domains and not is_simple_factual:
            domains = (*domains, "browser")

        # Extract multi-dimensional capability signals
        caps: list[CapabilityCategory] = []
        intents: list[IntentCategory] = []

        def _add_cap(cap: CapabilityCategory) -> None:
            if cap not in caps:
                caps.append(cap)

        def _add_intent(intent: IntentCategory) -> None:
            if intent not in intents:
                intents.append(intent)

        # Vision phrased in text
        if _VISION_TEXT_RE.search(cleaned):
            _add_cap(CapabilityCategory.VISION)
            _add_intent(IntentCategory.VISION)
            if any(w in cleaned.lower() for w in ("explain", "describe", "tell", "what")):
                _add_cap(CapabilityCategory.CONVERSATION)
                _add_intent(IntentCategory.CONVERSATION)
            wants_cam = "camera" in domains or "capture" in cleaned.lower()
            vis_domains = ("vision",) if wants_cam else ()
            route = IntentRoute(
                primary_intent=IntentCategory.VISION,
                secondary_intents=[i for i in intents if i != IntentCategory.VISION],
                required_capabilities=caps,
                selected_profile=ModelProfileName.VISION,
                task_category=task_category or "vision",
                relevant_tool_domains=cls._filter_blackout_domains(vis_domains, security_blackout),
                tools_required=wants_cam and not security_blackout,
                requires_reasoning=False,
                requires_execution=wants_cam and not security_blackout,
                confidence=0.95,
                reason="Visual understanding request detected.",
            )
            return cls._attach_scoped_tools(route, registry=registry, schema_format=schema_format, security_blackout=security_blackout)

        # Coding signals (separate explanation vs implementation/debugging with project tools)
        is_coding_explain = bool(_CODING_EXPLAIN_RE.match(cleaned)) and not _CODING_EXECUTION_RE.search(cleaned)
        has_coding = (bool(_CODING_STRONG_RE.search(cleaned)) and not is_simple_factual) or is_coding_explain

        if has_coding:
            if is_coding_explain:
                _add_cap(CapabilityCategory.CONVERSATION)
            elif _CODING_EXECUTION_RE.search(cleaned) or _REASONING_STRONG_RE.search(cleaned):
                _add_cap(CapabilityCategory.REASONING)
            _add_cap(CapabilityCategory.CODING)
            _add_intent(IntentCategory.CODING)
            if _CODING_EXECUTION_RE.search(cleaned):
                _add_cap(CapabilityCategory.COMPUTER_ACTION)
                if CapabilityCategory.REASONING in caps:
                    _add_intent(IntentCategory.COMPLEX_REASONING)
                _add_intent(IntentCategory.COMPUTER_ACTION)
                code_domains: tuple[str, ...] = ("coding",)
                need_code_tools = True
                is_multi = any(k in cleaned.lower() for k in ("identify", "fix", "and run", "and then", "project"))
                if is_multi:
                    _add_cap(CapabilityCategory.MULTI_STEP_WORKFLOW)
            else:
                if is_coding_explain:
                    _add_intent(IntentCategory.CONVERSATION)
                code_domains = ()
                need_code_tools = bool(tools_required)
                is_multi = False

            route = IntentRoute(
                primary_intent=IntentCategory.CODING,
                secondary_intents=[i for i in intents if i != IntentCategory.CODING],
                required_capabilities=caps,
                selected_profile=ModelProfileName.CODING,
                task_category=task_category or "coding",
                relevant_tool_domains=cls._filter_blackout_domains(code_domains, security_blackout),
                tools_required=need_code_tools,
                requires_reasoning=True,
                requires_execution=need_code_tools,
                is_multi_step=is_multi,
                confidence=0.94,
                reason=(
                    "Coding explanation request (no local tool execution required)."
                    if not need_code_tools
                    else "Coding debugging/implementation request with scoped coding/project tools."
                ),
            )
            return cls._attach_scoped_tools(route, registry=registry, schema_format=schema_format, security_blackout=security_blackout)

        # Research, Reasoning, Browser, Document, Knowledge, Computer Action
        has_research = "research" in domains or bool(_RESEARCH_STRONG_RE.search(cleaned))
        has_reasoning = (
            bool(_REASONING_STRONG_RE.search(cleaned))
            or has_research
            or (bool(domains) and bool(re.search(r"\b(summarize|synthesi[sz]e)\b", cleaned, re.I)))
        )
        has_browser = "browser" in domains
        has_doc = "document" in domains or bool(re.search(r"\bsummarize\s+it\b", cleaned, re.I) and "document" in domains)
        has_rag = "rag" in domains or bool(re.search(r"\b(knowledge\s+base|ingested\s+documents?|saved\s+notes?)\b", cleaned, re.I))
        computer_domains = tuple(d for d in domains if d in ("desktop", "file", "gmail", "calendar", "reminder", "train", "mobile", "camera"))
        has_computer = bool(computer_domains)

        if has_research:
            _add_cap(CapabilityCategory.RESEARCH)
            _add_intent(IntentCategory.RESEARCH)
            if "research" not in domains:
                domains = ("research", *domains)
        if has_reasoning:
            _add_cap(CapabilityCategory.REASONING)
            _add_intent(IntentCategory.COMPLEX_REASONING)
        if has_browser:
            _add_cap(CapabilityCategory.BROWSER)
            _add_intent(IntentCategory.BROWSER_AUTOMATION)
        if has_doc:
            _add_cap(CapabilityCategory.DOCUMENT)
            _add_intent(IntentCategory.DOCUMENT_PROCESSING)
        if has_rag or is_simple_factual:
            _add_cap(CapabilityCategory.KNOWLEDGE_RETRIEVAL)
            if is_simple_factual and not (has_research or has_reasoning or has_browser or has_doc or has_computer):
                _add_cap(CapabilityCategory.CONVERSATION)
                _add_intent(IntentCategory.INFORMATION_RETRIEVAL)
            elif "rag" in domains:
                _add_intent(IntentCategory.KNOWLEDGE_RETRIEVAL)
        if has_computer:
            _add_cap(CapabilityCategory.COMPUTER_ACTION)
            _add_intent(IntentCategory.COMPUTER_ACTION)

        # Compound multi-step detection
        distinct_exec_caps = [c for c in caps if c not in (CapabilityCategory.CONVERSATION, CapabilityCategory.REASONING)]
        is_multi_step = (
            len(distinct_exec_caps) >= 2
            or (CapabilityCategory.RESEARCH in caps and CapabilityCategory.BROWSER in caps)
            or (bool(domains) and any(sep in cleaned.lower() for sep in (" and then ", ", then ", ", compare ", " and open ", " and save ", " and summarize ", " and book ")))
            or len(domains) >= 2
        )
        if is_multi_step:
            _add_cap(CapabilityCategory.MULTI_STEP_WORKFLOW)

        # Clarification short-circuit preserves detected capabilities & missing slot prompt
        if needs_clar:
            eff_domains = cls._filter_blackout_domains(domains, security_blackout)
            route = IntentRoute(
                primary_intent=IntentCategory.CLARIFICATION_NEEDED,
                secondary_intents=intents,
                required_capabilities=caps or [CapabilityCategory.BROWSER],
                selected_profile=ModelProfileName.GENERAL,
                task_category=task_category or "clarification",
                relevant_tool_domains=eff_domains,
                selected_tool_names=(),
                tools_required=False,
                requires_reasoning=False,
                requires_execution=False,
                is_multi_step=is_multi_step,
                needs_clarification=True,
                clarification_prompt=clar_prompt,
                missing_preferences=missing_prefs,
                transactional_context=tx_ctx,
                confidence=0.92,
                reason=f"Clarification required before execution: {', '.join(missing_prefs)}.",
            )
            return route

        # Pure reasoning (no research/browser/computer execution domains)
        if has_reasoning and not has_browser and not has_doc and not has_computer and not has_rag and "research" not in _match_tool_domains(cleaned):
            # Distinguish "Compare three laptops and recommend one" (product research) vs architectural/abstract comparison
            is_product_research = bool(re.search(r"\b(laptops?|phones?|smartphones?|products?|hotels?|flights?|restaurants?|cameras?|headphones?|under\s*[₹$])\b", cleaned, re.I))
            if not is_product_research:
                route = IntentRoute(
                    primary_intent=IntentCategory.COMPLEX_REASONING,
                    required_capabilities=[CapabilityCategory.REASONING],
                    selected_profile=ModelProfileName.REASONING,
                    task_category=task_category or "reasoning",
                    relevant_tool_domains=(),
                    tools_required=bool(tools_required),
                    requires_reasoning=True,
                    requires_execution=bool(tools_required),
                    is_multi_step=False,
                    confidence=0.94,
                    reason="Complex analytical/comparison reasoning intent detected.",
                )
                return cls._attach_scoped_tools(route, registry=registry, schema_format=schema_format, security_blackout=security_blackout)

        # Multi-step or actionable domain route
        if is_multi_step or domains or resumed_task:
            filtered_domains = cls._filter_blackout_domains(domains, security_blackout)
            need_exec = bool(filtered_domains) or resumed_task or (bool(tools_required) if tools_required is not None else False)
            need_reason = (CapabilityCategory.REASONING in caps) or (CapabilityCategory.RESEARCH in caps) or is_multi_step
            if need_reason:
                selected_prof = ModelProfileName.REASONING
            else:
                selected_prof = ModelProfileName.GENERAL

            if is_multi_step:
                primary = IntentCategory.MULTI_STEP_WORKFLOW
            elif intents:
                primary = intents[0]
            else:
                primary = IntentCategory.COMPUTER_ACTION
            secondary = [i for i in intents if i != primary]

            route = IntentRoute(
                primary_intent=primary,
                secondary_intents=secondary,
                required_capabilities=caps or [CapabilityCategory.COMPUTER_ACTION],
                selected_profile=selected_prof,
                task_category=task_category or primary.value,
                relevant_tool_domains=filtered_domains,
                tools_required=need_exec,
                requires_reasoning=need_reason,
                requires_execution=need_exec,
                is_multi_step=is_multi_step,
                transactional_context=tx_ctx,
                confidence=0.91,
                reason=(
                    f"Multi-step workflow combining {[c.value for c in caps]}."
                    if is_multi_step
                    else f"Action/capability domain matched: {filtered_domains or ('resumed_task',)}."
                ),
            )
            return cls._attach_scoped_tools(route, registry=registry, schema_format=schema_format, security_blackout=security_blackout)

        # Simple factual / information retrieval or conversational question (no unnecessary tools)
        if is_simple_factual or (len(cleaned) <= 140 and not _ACTION_IMPERATIVE_RE.search(cleaned)):
            primary = IntentCategory.INFORMATION_RETRIEVAL if is_simple_factual else IntentCategory.CONVERSATION
            req_caps = (
                [CapabilityCategory.CONVERSATION, CapabilityCategory.KNOWLEDGE_RETRIEVAL]
                if is_simple_factual
                else [CapabilityCategory.CONVERSATION]
            )
            return IntentRoute(
                primary_intent=primary,
                required_capabilities=req_caps,
                selected_profile=ModelProfileName.FAST_CHAT,
                task_category=task_category or "conversation",
                tools_required=False,
                requires_reasoning=False,
                requires_execution=False,
                confidence=0.95,
                reason="Simple conversational or general factual question (tools not required).",
            )

        # Remaining imperative or ambiguous utterances
        has_action_verb = bool(_ACTION_IMPERATIVE_RE.search(cleaned))
        need_tools = bool(tools_required) if tools_required is not None else has_action_verb
        if not need_tools and len(cleaned.split()) <= 25:
            return IntentRoute(
                primary_intent=IntentCategory.CONVERSATION,
                required_capabilities=[CapabilityCategory.CONVERSATION],
                selected_profile=ModelProfileName.FAST_CHAT,
                task_category=task_category or "conversation",
                tools_required=False,
                confidence=0.82,
                reason="Conversational query without tool action intent.",
            )

        route = IntentRoute(
            primary_intent=IntentCategory.COMPUTER_ACTION if need_tools else IntentCategory.CONVERSATION,
            required_capabilities=[CapabilityCategory.COMPUTER_ACTION] if need_tools else [CapabilityCategory.CONVERSATION],
            selected_profile=ModelProfileName.GENERAL,
            task_category=task_category or ("tool_action" if need_tools else "general_chat"),
            tools_required=need_tools,
            requires_reasoning=False,
            requires_execution=need_tools,
            confidence=0.50 if (not domains and need_tools) else 0.72,
            reason="General/ambiguous request routed to GENERAL profile.",
        )
        return cls._attach_scoped_tools(route, registry=registry, schema_format=schema_format, security_blackout=security_blackout)

    @classmethod
    def _from_explicit_profile(
        cls,
        prof: ModelProfileName,
        *,
        cleaned: str,
        domains: tuple[str, ...],
        tools: list[dict[str, Any]] | None,
        tools_required: bool | None,
        task_category: str | None,
        has_browser_activity: bool,
        resumed_task: bool,
        security_blackout: bool,
    ) -> IntentRoute:
        prof_map = {
            ModelProfileName.FAST_CHAT: (IntentCategory.CONVERSATION, CapabilityCategory.CONVERSATION, False),
            ModelProfileName.REASONING: (IntentCategory.COMPLEX_REASONING, CapabilityCategory.REASONING, True),
            ModelProfileName.CODING: (IntentCategory.CODING, CapabilityCategory.CODING, True),
            ModelProfileName.VISION: (IntentCategory.VISION, CapabilityCategory.VISION, False),
            ModelProfileName.GENERAL: (IntentCategory.COMPUTER_ACTION, CapabilityCategory.COMPUTER_ACTION, False),
        }
        primary, cap, req_reason = prof_map[prof]
        need_tools = (
            bool(tools_required)
            if tools_required is not None
            else bool(tools and (domains or has_browser_activity or resumed_task))
        )
        return IntentRoute(
            primary_intent=primary,
            required_capabilities=[cap],
            selected_profile=prof,
            task_category=task_category or prof.value,
            relevant_tool_domains=cls._filter_blackout_domains(domains, security_blackout),
            tools_required=need_tools,
            requires_reasoning=req_reason,
            requires_execution=need_tools,
            confidence=1.0,
            reason=f"Explicit profile override: {prof.value}",
        )

    @classmethod
    def _build_planning_route(
        cls,
        goal_description: str,
        *,
        domains: tuple[str, ...],
        task_category: str | None,
        security_blackout: bool,
    ) -> IntentRoute:
        caps = [CapabilityCategory.REASONING, CapabilityCategory.MULTI_STEP_WORKFLOW]
        if "coding" in _match_tool_domains(goal_description) or _CODING_STRONG_RE.search(goal_description):
            caps.append(CapabilityCategory.CODING)
            if "coding" not in domains:
                domains = (*domains, "coding")
        if "browser" in domains:
            caps.append(CapabilityCategory.BROWSER)
        if "document" in domains:
            caps.append(CapabilityCategory.DOCUMENT)
        if any(d in domains for d in ("desktop", "file", "gmail", "calendar", "reminder", "train", "mobile")):
            caps.append(CapabilityCategory.COMPUTER_ACTION)

        return IntentRoute(
            primary_intent=IntentCategory.MULTI_STEP_WORKFLOW,
            required_capabilities=caps,
            selected_profile=ModelProfileName.REASONING,
            task_category=task_category or "planning",
            relevant_tool_domains=cls._filter_blackout_domains(domains, security_blackout),
            tools_required=True,
            requires_reasoning=True,
            requires_execution=True,
            is_multi_step=True,
            confidence=0.95,
            reason="Multi-step planning uses REASONING profile and scoped workflow tools.",
        )

    @staticmethod
    def _filter_blackout_domains(domains: tuple[str, ...], security_blackout: bool) -> tuple[str, ...]:
        if not security_blackout:
            return domains
        return tuple(d for d in domains if d not in BLACKOUT_BLOCKED_DOMAINS)

    @classmethod
    def _attach_scoped_tools(
        cls,
        route: IntentRoute,
        *,
        registry: ToolRegistry | None,
        schema_format: str,
        security_blackout: bool,
    ) -> IntentRoute:
        if registry is None:
            return route
        schemas = select_tool_schemas(
            registry,
            route,
            blackout_active=security_blackout,
        )
        names = tuple(s.name for s in schemas)
        return route.model_copy(update={"selected_tool_names": names})

    @classmethod
    def disambiguate_with_provider(
        cls,
        route: IntentRoute,
        *,
        text: str,
        provider: Any | None,
    ) -> IntentRoute:
        """Optionally refine low-confidence routes (< 0.55) via opt-in FAST_CHAT structured output."""
        if route.confidence >= 0.55 or provider is None:
            return route
        if getattr(provider, "supports_model_routing", False) is not True:
            return route
        if not hasattr(provider, "generate_structured"):
            return route

        prompt = (
            "Classify the user's primary intent cleanly without executing tools.\n"
            f"Request: {text.strip()[:300]}\n"
        )
        try:
            raw = provider.generate_structured(
                prompt,
                _DisambiguationPayload,
                **build_routing_kwargs(
                    provider,
                    profile=ModelProfileName.FAST_CHAT,
                    task_category="intent_disambiguation",
                ),
            )
            payload = _DisambiguationPayload.model_validate_json(raw)
            return route.model_copy(
                update={
                    "primary_intent": payload.intent,
                    "needs_clarification": payload.needs_clarification,
                    "clarification_prompt": payload.clarification_question or route.clarification_prompt,
                    "confidence": 0.78,
                    "disambiguated_by_ai": True,
                    "reason": payload.reason or route.reason,
                }
            )
        except Exception as exc:
            logger.debug("Optional intent disambiguation skipped cleanly: %s", exc)
            return route


class TaskRouter:
    """Compatibility wrapper adapting IntentRouter.route() into TaskClassification."""

    @classmethod
    def classify(
        cls,
        text: str = "",
        *,
        operation: str = "reply",
        tools: list[dict[str, Any]] | None = None,
        tools_required: bool | None = None,
        explicit_profile: ModelProfileName | str | None = None,
        task_category: str | None = None,
        has_image: bool = False,
        has_browser_activity: bool = False,
        resumed_task: bool = False,
    ) -> TaskClassification:
        route = IntentRouter.route(
            text,
            operation=operation,
            tools=tools,
            tools_required=tools_required,
            explicit_profile=explicit_profile,
            task_category=task_category,
            has_image=has_image,
            has_browser_activity=has_browser_activity,
            resumed_task=resumed_task,
        )
        return TaskClassification(
            profile=route.selected_profile,
            task_category=route.task_category,
            tools_required=route.tools_required,
            tool_domains=route.relevant_tool_domains,
            reason=route.reason,
            intent_route=route,
        )


def _extract_route_fields(route_or_cls: IntentRoute | TaskClassification) -> tuple[bool, bool, tuple[str, ...]]:
    if isinstance(route_or_cls, IntentRoute):
        return route_or_cls.needs_clarification, route_or_cls.tools_required, route_or_cls.relevant_tool_domains
    return (
        bool(route_or_cls.intent_route and route_or_cls.intent_route.needs_clarification),
        route_or_cls.tools_required,
        route_or_cls.tool_domains,
    )


def select_tool_schemas(
    registry: ToolRegistry,
    route_or_cls: IntentRoute | TaskClassification,
    *,
    force_all: bool = False,
    include_system_tools: bool = False,
    blackout_active: bool = False,
    allowed_tool_names: set[str] | frozenset[str] | None = None,
    exclude_tools: set[str] | frozenset[str] | None = None,
) -> list[ToolSchema]:
    """Return validated, scoped ToolSchema entries for the classified route.

    - Clarification-needed or conversation turns (``tools_required=False``): ``[]``.
    - Focused domain tasks: only tools mapped to matching domains (plus optional system tools)
      and all dynamically registered custom/non-builtin tools.
    - Broad tasks without narrow domains: full registry schemas (subject to blackout/exclusions).
    """
    needs_clar, tools_req, domains = _extract_route_fields(route_or_cls)
    if needs_clar and not force_all:
        return []
    if not force_all and not tools_req:
        return []

    all_schemas = registry.list_schemas()
    if not isinstance(all_schemas, list):
        return []

    blocked_names: set[str] = set(exclude_tools or ())
    if blackout_active:
        for dom in BLACKOUT_BLOCKED_DOMAINS:
            blocked_names.update(TOOL_DOMAIN_MAP.get(dom, ()))
        for schema in all_schemas:
            if schema.name.startswith("mcp__"):
                blocked_names.add(schema.name)

    if force_all or not domains:
        result = list(all_schemas)
    else:
        allowed: set[str] = set()
        if include_system_tools:
            allowed.update(TOOL_DOMAIN_MAP["system"])
        for dom in domains:
            if blackout_active and dom in BLACKOUT_BLOCKED_DOMAINS:
                continue
            allowed.update(TOOL_DOMAIN_MAP.get(dom, ()))

        # Preserve dynamically registered custom tools not in built-in sets
        for schema in all_schemas:
            if schema.name not in ALL_BUILTIN_TOOL_NAMES:
                allowed.add(schema.name)

        result = [s for s in all_schemas if s.name in allowed]

    filtered: list[ToolSchema] = []
    for schema in result:
        if schema.name in blocked_names:
            continue
        if allowed_tool_names is not None and schema.name not in allowed_tool_names:
            continue
        filtered.append(schema)
    return filtered


def select_tool_declarations(
    registry: ToolRegistry,
    classification: IntentRoute | TaskClassification,
    *,
    schema_format: str = "gemini",
    force_all: bool = False,
    include_system_tools: bool = False,
    blackout_active: bool = False,
    allowed_tool_names: set[str] | frozenset[str] | None = None,
    exclude_tools: set[str] | frozenset[str] | None = None,
) -> list[dict[str, Any]]:
    """Convert scoped ToolSchemas into Gemini or OpenAI tool declaration dicts."""
    schemas = select_tool_schemas(
        registry,
        classification,
        force_all=force_all,
        include_system_tools=include_system_tools,
        blackout_active=blackout_active,
        allowed_tool_names=allowed_tool_names,
        exclude_tools=exclude_tools,
    )
    if not schemas:
        needs_clar, tools_req, domains = _extract_route_fields(classification)
        if not needs_clar and (force_all or (tools_req and not domains)):
            # Mock ToolRegistry fallback when list_schemas() isn't a real list
            if (schema_format or "gemini").strip().lower() == "openai":
                return registry.get_openai_declarations()
            return registry.get_gemini_declarations()
        return []

    fmt = (schema_format or "gemini").strip().lower()
    if fmt == "openai":
        return [s.to_openai_declaration() for s in schemas]
    return [s.to_gemini_declaration() for s in schemas]


def build_default_profiles(settings: Settings | None = None) -> dict[ModelProfileName, ModelProfileConfig]:
    """Build capability-based model profiles from centralized Settings (or safe defaults)."""
    cloud_name = (getattr(settings, "cloud_provider", "gemini") or "gemini").strip().lower() if settings else "gemini"

    def _cfg_str(attr: str, default: str = "") -> str:
        if settings is None:
            return default
        return (getattr(settings, attr, default) or default).strip()

    def _cfg_float(attr: str, default: float) -> float:
        if settings is None:
            return default
        val = getattr(settings, attr, default)
        return float(val) if val is not None else default

    def _cfg_int(attr: str) -> int | None:
        if settings is None:
            return None
        val = getattr(settings, attr, None)
        return int(val) if val is not None else None

    # Use verified responsive Gemini 3.5 Flash for reasoning/coding if not overridden in .env
    default_heavy_cloud_model = "gemini-3.5-flash" if cloud_name == "gemini" else ""

    return {
        ModelProfileName.FAST_CHAT: ModelProfileConfig(
            name=ModelProfileName.FAST_CHAT,
            preferred_provider=_cfg_str("fast_chat_provider", "auto") or "auto",  # type: ignore[arg-type]
            preferred_model=_cfg_str("fast_chat_model", ""),
            fallback_provider="auto",
            fallback_model="",
            temperature=_cfg_float("fast_chat_temperature", 0.7),
            max_output_tokens=_cfg_int("fast_chat_max_tokens"),
            timeout_sec=_cfg_float("fast_chat_timeout_sec", 20.0),
            required_capabilities=[ModelCapability.CHAT],
            cost_preference="free",
            latency_preference="ultra_low",
        ),
        ModelProfileName.REASONING: ModelProfileConfig(
            name=ModelProfileName.REASONING,
            preferred_provider=_cfg_str("reasoning_provider", "cloud") or "cloud",  # type: ignore[arg-type]
            preferred_model=_cfg_str("reasoning_model", default_heavy_cloud_model),
            fallback_provider="auto",
            fallback_model=_cfg_str("cloud_model", ""),
            temperature=_cfg_float("reasoning_temperature", 0.2),
            max_output_tokens=_cfg_int("reasoning_max_tokens"),
            timeout_sec=_cfg_float("reasoning_timeout_sec", 45.0),
            required_capabilities=[ModelCapability.CHAT, ModelCapability.REASONING],
            cost_preference="balanced",
            latency_preference="medium",
        ),
        ModelProfileName.CODING: ModelProfileConfig(
            name=ModelProfileName.CODING,
            preferred_provider=_cfg_str("coding_provider", "cloud") or "cloud",  # type: ignore[arg-type]
            preferred_model=_cfg_str("coding_model", default_heavy_cloud_model),
            fallback_provider="auto",
            fallback_model=_cfg_str("cloud_model", ""),
            temperature=_cfg_float("coding_temperature", 0.1),
            max_output_tokens=_cfg_int("coding_max_tokens"),
            timeout_sec=_cfg_float("coding_timeout_sec", 45.0),
            required_capabilities=[ModelCapability.CHAT, ModelCapability.CODING],
            cost_preference="balanced",
            latency_preference="medium",
        ),
        ModelProfileName.VISION: ModelProfileConfig(
            name=ModelProfileName.VISION,
            preferred_provider=_cfg_str("vision_provider", "cloud") or "cloud",  # type: ignore[arg-type]
            preferred_model=_cfg_str("vision_model", ""),
            fallback_provider="auto",
            fallback_model=_cfg_str("cloud_model", ""),
            temperature=_cfg_float("vision_temperature", 0.2),
            max_output_tokens=_cfg_int("vision_max_tokens"),
            timeout_sec=_cfg_float("vision_timeout_sec", 45.0),
            required_capabilities=[ModelCapability.VISION],
            cost_preference="balanced",
            latency_preference="low",
        ),
        ModelProfileName.GENERAL: ModelProfileConfig(
            name=ModelProfileName.GENERAL,
            preferred_provider=_cfg_str("general_provider", "auto") or "auto",  # type: ignore[arg-type]
            preferred_model=_cfg_str("general_model", ""),
            fallback_provider="auto",
            fallback_model="",
            temperature=_cfg_float("general_temperature", 0.5),
            max_output_tokens=_cfg_int("general_max_tokens"),
            timeout_sec=_cfg_float("general_timeout_sec", 30.0),
            required_capabilities=[ModelCapability.CHAT],
            cost_preference="low",
            latency_preference="low",
        ),
    }


def build_routing_kwargs(
    provider: Any,
    *,
    profile: ModelProfileName | None = None,
    task_category: str | None = None,
    tools_required: bool | None = None,
) -> dict[str, Any]:
    """Return routing kwargs only when the provider explicitly opts into model routing."""
    if getattr(provider, "supports_model_routing", False) is not True:
        return {}
    kwargs: dict[str, Any] = {}
    if profile is not None:
        kwargs["profile"] = profile
    if task_category is not None:
        kwargs["task_category"] = task_category
    if tools_required is not None:
        kwargs["tools_required"] = tools_required
    return kwargs
