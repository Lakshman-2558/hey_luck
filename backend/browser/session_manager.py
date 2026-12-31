"""Persistent Browser Session & Goal-Driven Task Manager."""

from __future__ import annotations

from collections import Counter
import re
import threading
import uuid
from typing import Any, Callable

from backend.browser.backend_adapter import (
    BrowserActionResult,
    BrowserDriver,
    PlaywrightEdgeDriver,
    detect_user_edge_cdp,
)
from backend.browser.extension_bridge import (
    ExtensionEdgeDriver,
    get_edge_extension_bridge,
)
from backend.browser.models import (
    BrowserConnectionMode,
    BrowserConnectionState,
    BrowserTaskState,
    BrowserTaskStatus,
    PageElementInfo,
    PageObservation,
    SearchResultItem,
)
from backend.core.logging import get_logger

logger = get_logger(__name__)

_ORDINAL_MAP = {
    "first": 1, "1st": 1, "one": 1,
    "second": 2, "2nd": 2, "two": 2,
    "third": 3, "3rd": 3, "three": 3,
    "fourth": 4, "4th": 4, "four": 4,
    "fifth": 5, "5th": 5, "five": 5,
    "sixth": 6, "6th": 6, "six": 6,
    "seventh": 7, "7th": 7, "seven": 7,
    "eighth": 8, "8th": 8, "eight": 8,
    "ninth": 9, "9th": 9, "nine": 9,
    "tenth": 10, "10th": 10, "ten": 10,
}

_STOP_ITEM_PHRASES = {
    "yes", "yeah", "yep", "sure", "proceed", "continue", "ok", "okay", "confirm",
    "do it", "do it now", "go ahead", "start", "allow", "no", "nope", "cancel", "stop", "abort",
    "try again", "on try again", "retry", "resume",
    "food", "some food", "dinner", "lunch", "breakfast", "meal", "meals", "snack", "snacks",
    "something", "anything", "something to eat", "something spicy", "something mild",
    "restaurant", "a restaurant", "table", "a table", "swiggy", "zomato", "blinkit", "zepto",
    "instamart", "ubereats", "doordash", "amazon", "flipkart", "myntra", "ajio", "meesho", "nykaa",
    "checkout", "proceed to checkout", "place order", "place the order", "pay",
    "pay now", "cart", "the cart", "my cart", "add to cart", "it", "this", "that",
    "the order", "this order", "order", "payment", "the payment", "my order",
    "the first one", "the second one", "the third one", "first one", "second one",
    "third one", "that restaurant", "the restaurant", "this restaurant",
}


def _extract_cart_items(cart_summary: dict[str, Any] | None) -> list[str]:
    if not isinstance(cart_summary, dict) or not cart_summary:
        return []
    raw_items = cart_summary.get("items")
    if isinstance(raw_items, list) and raw_items:
        return [str(it).strip() for it in raw_items if str(it).strip()]
    text = str(cart_summary.get("text") or "").strip()
    if not text:
        return []
    low = text.lower()
    if any(empty_hint in low for empty_hint in ("cart is empty", "0 items", "no items in cart")):
        return []
    return [text[:140]]


def _normalize_item_key(item: str) -> str:
    clean = re.sub(r"\s+", " ", (item or "").strip().lower())
    clean = re.sub(r"\s*x\d+\b", "", clean)
    clean = re.sub(r"[^a-z0-9\s]+", " ", clean)
    return re.sub(r"\s+", " ", clean).strip()


def _parse_item_qty(item: str) -> int:
    m = re.search(r"\bx\s*(\d+)\b|\b(\d+)\s*x\b", item or "", flags=re.I)
    if m:
        try:
            return max(1, int(m.group(1) or m.group(2)))
        except ValueError:
            return 1
    return 1


def _compute_added_items(baseline_items: list[str], current_items: list[str]) -> list[str]:
    base_counts: Counter[str] = Counter()
    for it in baseline_items:
        key = _normalize_item_key(it)
        if key:
            base_counts[key] += _parse_item_qty(it)

    cur_counts: Counter[str] = Counter()
    cur_labels: dict[str, str] = {}
    for it in current_items:
        key = _normalize_item_key(it)
        if key:
            cur_counts[key] += _parse_item_qty(it)
            cur_labels.setdefault(key, it.strip())

    added: list[str] = []
    for key, qty in cur_counts.items():
        diff = qty - base_counts.get(key, 0)
        if diff > 0:
            label = cur_labels[key]
            if base_counts.get(key, 0) > 0 and diff != qty:
                added.append(f"{re.sub(r'\s*x\d+\b', '', label, flags=re.I).strip()} x{diff}")
            else:
                added.append(label)
    return added


def extract_requested_items_from_text(text: str) -> list[str]:
    """Extract requested food/product item targets while ignoring generic control utterances."""
    raw = (text or "").strip()
    if not raw:
        return []
    low = re.sub(r"[.!?]+$", "", raw.lower()).strip()
    if low in _STOP_ITEM_PHRASES:
        return []

    candidate = raw
    # Strip leading polite / task verbs cleanly
    candidate = re.sub(
        r"^(?:hey\s+luck[, ]+)?(?:actually[, ]+)?(?:please\s+|can\s+you\s+)?(?:yes[, ]+|proceed(?!\s+with)[, ]+|okay[, ]+)?",
        "",
        candidate,
        flags=re.I,
    ).strip()
    m = re.search(
        r"\b(?:order|add|buy|get|find|search(?:\s+for)?|want|choose|pick|proceed\s+with|continue\s+with|go\s+with|switch\s+to|change(?:\s+order)?\s+to)\s+(.+)$",
        candidate,
        flags=re.I,
    )
    if m:
        frag = m.group(1).strip()
    else:
        return []

    frag = re.sub(
        r"\b(?:to\s+(?:the\s+)?cart|into\s+(?:the\s+)?cart|"
        r"(?:on|from)\s+(?:swiggy|zomato|blinkit|zepto|instamart|amazon|flipkart|myntra|ajio|meesho|nykaa)|"
        r"under\s+.*|below\s+.*|instead|for\s+me|now|please|from\s+the\s+second\s+one|"
        r"what\s+are\s+you\s+doing|why\s+(?:didn't|did\s+not|aren't|are\s+not|haven't|have\s+not)\s+you.*|"
        r"where\s+is\s+it|hurry\s+up|tell\s+me)\b.*$",
        "",
        frag,
        flags=re.I,
    ).strip(" ,.!?")
    frag = re.sub(r"^(?:some|a|an|the)\s+", "", frag, flags=re.I).strip()
    frag = re.sub(r"\b(?:and\s+add(?:\s+it)?(?:\s+to\s+cart)?|and\s+proceed|and\s+checkout)\b.*$", "", frag, flags=re.I).strip(" ,.")

    if not frag:
        return []
    frag_low = frag.lower()
    if frag_low in _STOP_ITEM_PHRASES or re.search(r"\b(first|second|third|2nd|3rd)\s+(restaurant|result|option|one)\b", frag_low):
        return []
    if len(frag) > 80:
        frag = frag[:80].strip()
    return [frag]


def items_match_request(requested_item: str, candidate_item: str) -> bool:
    """Return True if a cart/page item matches the user's requested item."""
    req_tokens = [t for t in _normalize_item_key(requested_item).split() if t not in {"best", "good", "plate", "plates", "of"}]
    cand_tokens = set(_normalize_item_key(candidate_item).split())
    if not req_tokens or not cand_tokens:
        return False
    return all(tok in cand_tokens for tok in req_tokens) or (
        len(req_tokens) >= 2 and sum(1 for tok in req_tokens if tok in cand_tokens) >= len(req_tokens) - 1
    )


def _broadcast_browser_state(state: BrowserTaskState) -> None:
    try:
        from backend.api.routes.stream import broadcast_event_sync
        from backend.security.manager import get_security_manager

        include_shot = not get_security_manager().is_blackout
        broadcast_event_sync(
            "browser_state",
            {
                "session_id": state.session_id,
                "owner_id": state.owner_id,
                "browser_state": state.to_public_dict(include_screenshot=include_shot),
            },
            target_owner_id=state.owner_id,
            target_session_id=state.session_id,
        )
    except Exception as exc:
        logger.debug("WebSocket browser_state broadcast skipped: %s", exc)


def _broadcast_browser_closed(owner_id: str, session_id: str) -> None:
    try:
        from backend.api.routes.stream import broadcast_event_sync

        broadcast_event_sync(
            "browser_state",
            {
                "session_id": session_id,
                "owner_id": owner_id,
                "closed": True,
                "browser_state": None,
            },
            target_owner_id=owner_id,
            target_session_id=session_id,
        )
    except Exception as exc:
        logger.debug("WebSocket browser_state close broadcast skipped: %s", exc)


def _infer_task_category(goal: str, url: str = "") -> str:
    """Infer a general task category hint from user intent (never tied to specific vendor domains)."""
    low = f"{goal or ''} {url or ''}".lower()
    if any(k in low for k in ("flight", "hotel", "train", "bus", "itinerary", "check-in", "book ", "reservation")):
        return "booking"
    if any(k in low for k in ("pdf", "download", "invoice", "receipt", "syllabus", "brochure", "document")):
        return "document"
    if any(k in low for k in ("course", "assignment", "lecture", "quiz", "grades", "campus", "learn")):
        return "education"
    if any(k in low for k in ("bank", "statement", "balance", "transaction", "tax", "insurance", "claim")):
        return "finance"
    if any(k in low for k in ("passport", "visa", "license", "permit", "portal", "application", "utility", "bill")):
        return "government"
    if any(k in low for k in ("email", "inbox", "calendar", "schedule", "meeting", "draft", "spreadsheet")):
        return "productivity"
    if any(k in low for k in ("compare", "research", "article", "paper", "documentation", "docs", "wiki", "summary")):
        return "research"
    if any(k in low for k in ("restaurant", "menu", "dish", "food", "delivery", "meal")):
        return "food_delivery"
    if any(k in low for k in ("cart", "buy", "order", "checkout", "product", "price", "catalog", "item")):
        return "ecommerce"
    return "general"


def extract_goal_targets(text: str) -> list[str]:
    """Extract primary requested entities/targets across general browser categories."""
    items = extract_requested_items_from_text(text)
    if items:
        return items
    raw = (text or "").strip()
    if not raw or re.sub(r"[.!?]+$", "", raw.lower()).strip() in _STOP_ITEM_PHRASES:
        return []
    m = re.search(
        r"\b(?:book|reserve|apply\s+for|download|research|compare|check|open|schedule|submit)\s+(.+)$",
        raw,
        flags=re.I,
    )
    if not m:
        return []
    frag = re.sub(r"\b(?:for\s+me|please|now|instead|online)\b.*$", "", m.group(1), flags=re.I).strip(" ,.")
    if not frag or frag.lower() in _STOP_ITEM_PHRASES:
        return []
    return [frag[:80]]


class BrowserSessionEntry:
    """Isolated browser driver + goal state for one (owner_id, session_id)."""

    def __init__(
        self,
        *,
        session_id: str,
        owner_id: str,
        driver: BrowserDriver,
        state: BrowserTaskState | None = None,
    ) -> None:
        self.session_id = session_id
        self.owner_id = owner_id
        self.driver = driver
        self.state = state or BrowserTaskState(session_id=session_id, owner_id=owner_id)
        self.last_observation: PageObservation | None = None
        self.lock = threading.RLock()


class BrowserSessionManager:
    """Manages persistent browser sessions, active tabs, goal context, SQLite recovery, and safe teardown."""

    def __init__(
        self,
        driver_factory: Callable[[str, str], BrowserDriver] | None = None,
        *,
        session_repository: Any | None = None,
        db_path: Any | None = None,
        persist: bool = False,
    ) -> None:
        self._lock = threading.RLock()
        self._sessions: dict[tuple[str, str], BrowserSessionEntry] = {}
        self._custom_driver_factory = driver_factory is not None
        self._driver_factory = driver_factory or (
            lambda owner, sid: PlaywrightEdgeDriver(
                owner_id=owner,
                session_id=sid,
                connection_mode="managed_profile",
            )
        )
        if session_repository is not None:
            self._repo: Any | None = session_repository
        elif db_path is not None or persist:
            from backend.memory.storage.session_repository import SessionRepository
            self._repo = SessionRepository(db_path=db_path)
        else:
            self._repo = None

    @property
    def repository(self) -> Any | None:
        return self._repo

    def _save_entry_locked(self, entry: BrowserSessionEntry) -> None:
        if self._repo is None:
            return
        try:
            self._repo.upsert_browser_session(entry.state.model_dump(mode="json"))
        except Exception as exc:
            logger.debug("SQLite browser session persistence warning: %s", exc)

    def _hydrate_entry_locked(self, key: tuple[str, str]) -> BrowserSessionEntry | None:
        if self._repo is None:
            return None
        try:
            row = self._repo.get_browser_session(key[1], owner_id=key[0])
        except Exception as exc:
            logger.debug("SQLite browser session load warning: %s", exc)
            return None
        if not row:
            return None
        try:
            restored_state = BrowserTaskState.model_validate(row)
        except Exception as exc:
            logger.debug("Invalid persisted browser session snapshot ignored: %s", exc)
            return None
        if self._custom_driver_factory:
            driver = self._driver_factory(key[0], key[1])
        elif restored_state.connection_mode == BrowserConnectionMode.USER_EDGE_EXTENSION:
            bridge = get_edge_extension_bridge()
            driver = ExtensionEdgeDriver(
                owner_id=key[0],
                session_id=key[1],
                bridge=bridge,
                controlled_tab_id=restored_state.controlled_tab_id or None,
            )
            if restored_state.browser_authorized and restored_state.controlled_tab_id:
                if bridge.is_extension_connected(owner_id=key[0]):
                    bridge.authorize_tab(
                        owner_id=key[0],
                        session_id=key[1],
                        tab_id=restored_state.controlled_tab_id,
                    )
                else:
                    restored_state.control_active = False
                    restored_state.controller_role = "user"
        elif restored_state.connection_mode == BrowserConnectionMode.USER_EDGE_CDP:
            driver = PlaywrightEdgeDriver(
                owner_id=key[0],
                session_id=key[1],
                connection_mode="user_edge_cdp",
                cdp_url=restored_state.cdp_endpoint or None,
            )
        else:
            driver = PlaywrightEdgeDriver(
                owner_id=key[0],
                session_id=key[1],
                connection_mode="managed_profile",
            )
        entry = BrowserSessionEntry(
            session_id=key[1],
            owner_id=key[0],
            driver=driver,
            state=restored_state,
        )
        self._sessions[key] = entry
        return entry

    @staticmethod
    def _key(session_id: str | None, owner_id: str | None) -> tuple[str, str]:
        clean_owner = (owner_id or "local").strip() or "local"
        clean_sid = (session_id or "default").strip() or "default"
        return clean_owner, clean_sid

    def get_or_create_entry(
        self,
        *,
        session_id: str | None = None,
        owner_id: str | None = None,
    ) -> BrowserSessionEntry:
        key = self._key(session_id, owner_id)
        with self._lock:
            entry = self._sessions.get(key)
            if entry is None:
                entry = self._hydrate_entry_locked(key)
            if entry is None:
                driver = self._driver_factory(key[0], key[1])
                entry = BrowserSessionEntry(session_id=key[1], owner_id=key[0], driver=driver)
                self._sessions[key] = entry
            return entry

    def get_entry(
        self,
        *,
        session_id: str | None = None,
        owner_id: str | None = None,
    ) -> BrowserSessionEntry | None:
        key = self._key(session_id, owner_id)
        with self._lock:
            entry = self._sessions.get(key)
            if entry is None:
                entry = self._hydrate_entry_locked(key)
            return entry

    def get_state(
        self,
        *,
        session_id: str | None = None,
        owner_id: str | None = None,
    ) -> BrowserTaskState | None:
        entry = self.get_entry(session_id=session_id, owner_id=owner_id)
        if entry is None:
            return None
        with entry.lock:
            return entry.state.model_copy(deep=True)

    def list_sessions(
        self,
        *,
        owner_id: str | None = None,
    ) -> list[BrowserTaskState]:
        """List active browser session snapshots optionally filtered by owner_id."""
        clean_owner = (owner_id or "").strip() or None
        with self._lock:
            entries = [
                e for (own, _), e in self._sessions.items()
                if clean_owner is None or own == clean_owner
            ]
        out: list[BrowserTaskState] = []
        for entry in entries:
            with entry.lock:
                out.append(entry.state.model_copy(deep=True))
        return out

    def has_active_session(
        self,
        *,
        session_id: str | None = None,
        owner_id: str | None = None,
    ) -> bool:
        entry = self.get_entry(session_id=session_id, owner_id=owner_id)
        if entry is None:
            return False
        with entry.lock:
            return entry.state.status in (
                BrowserTaskStatus.EXECUTING,
                BrowserTaskStatus.WAITING_FOR_USER,
                BrowserTaskStatus.WAITING_CONFIRMATION,
                BrowserTaskStatus.BLOCKED,
            ) or (
                entry.state.current_url != "about:blank"
                and entry.state.status != BrowserTaskStatus.CANCELLED
            )

    def ensure_goal(
        self,
        goal_description: str,
        *,
        session_id: str | None = None,
        owner_id: str | None = None,
        plan_steps: list[str] | None = None,
        is_user_goal: bool = True,
        supersede: bool = False,
    ) -> BrowserTaskState:
        entry = self.get_or_create_entry(session_id=session_id, owner_id=owner_id)
        clean_goal = (goal_description or "").strip()
        with entry.lock:
            st = entry.state
            new_items = extract_requested_items_from_text(clean_goal) if is_user_goal else []
            new_entities = extract_goal_targets(clean_goal) if is_user_goal else []
            if not is_user_goal:
                if not st.original_goal and clean_goal:
                    st.original_goal = clean_goal
                    st.latest_instruction = clean_goal
                    if st.task_category == "general":
                        st.task_category = _infer_task_category(clean_goal, st.current_url)
            else:
                if clean_goal:
                    st.latest_instruction = clean_goal
                starting_fresh = (
                    supersede
                    or (not st.original_goal)
                    or st.status
                    in (
                        BrowserTaskStatus.IDLE,
                        BrowserTaskStatus.COMPLETED,
                        BrowserTaskStatus.FAILED,
                        BrowserTaskStatus.CANCELLED,
                    )
                )
                if not starting_fresh and new_items and st.requested_items:
                    has_overlap = any(
                        items_match_request(n, prev) or items_match_request(prev, n)
                        for n in new_items
                        for prev in st.requested_items
                    )
                    if not has_overlap:
                        starting_fresh = True
                if not starting_fresh and not new_items and new_entities and st.requested_entities:
                    entity_overlap = any(
                        items_match_request(n, prev) or items_match_request(prev, n)
                        for n in new_entities
                        for prev in st.requested_entities
                    )
                    if not entity_overlap:
                        starting_fresh = True

                if starting_fresh:
                    st.task_id = f"btask_{uuid.uuid4().hex[:10]}"
                    st.original_goal = clean_goal
                    st.task_category = _infer_task_category(clean_goal, st.current_url)
                    st.requested_entities = list(new_entities)
                    st.requested_items = list(new_items)
                    st.newly_added_items = []
                    st.completed_steps = []
                    st.failed_steps = []
                    st.execution_history = []
                    st.extracted_evidence = []
                    st.errors = []
                    st.recovery_attempts = 0
                    st.recovery_metadata = {}
                    st.needs_reconciliation = False
                    st.clarification_question = None
                    st.paused_reason = None
                    st.final_outcome = None
                    st.pending_confirmation = None
                    obs_cart = entry.last_observation.cart_summary if entry.last_observation else st.cart_or_form_state
                    obs_forms = entry.last_observation.form_fields if entry.last_observation else st.form_context
                    st.baseline_cart_items = _extract_cart_items(obs_cart)
                    st.baseline_state = {
                        "cart_items": list(st.baseline_cart_items),
                        "form_fields": dict(obs_forms or {}),
                        "url": st.current_url,
                    }
                    st.cart_baseline_captured = bool(
                        entry.last_observation is not None
                        or (st.current_url and st.current_url != "about:blank")
                        or st.baseline_cart_items
                    )
                    st.baseline_captured = st.cart_baseline_captured
                else:
                    if new_items and not st.requested_items:
                        st.requested_items = list(new_items)
                    if new_entities and not st.requested_entities:
                        st.requested_entities = list(new_entities)

            if not st.requested_items or not st.domain_context.get("transactional_context"):
                try:
                    from backend.tools.execution_context import ExecutionContext

                    tx_raw = ExecutionContext.for_session(st.session_id).get_metadata("transactional_context")
                    if isinstance(tx_raw, dict) and tx_raw.get("workflow_type") not in (None, "", "none"):
                        st.domain_context["transactional_context"] = dict(tx_raw)
                        if tx_raw.get("has_sufficient_details"):
                            slots = tx_raw.get("slots") or {}
                            if not st.requested_items:
                                for slot_key in ("dish", "product"):
                                    sl = slots.get(slot_key)
                                    if isinstance(sl, dict) and sl.get("confirmed") and sl.get("value"):
                                        st.requested_items = [str(sl["value"]).strip()]
                                        break
                            if not st.restaurant_context:
                                rest_sl = slots.get("restaurant") or slots.get("platform")
                                if isinstance(rest_sl, dict) and rest_sl.get("confirmed") and rest_sl.get("value"):
                                    st.restaurant_context = str(rest_sl["value"]).strip()
                except Exception:
                    pass

            if plan_steps is not None:
                st.plan_steps = list(plan_steps)
                st.pending_steps = [s for s in plan_steps if s not in st.completed_steps]
            st.status = BrowserTaskStatus.EXECUTING
            if st.status == BrowserTaskStatus.PAUSED:
                st.connection_state = BrowserConnectionState.PAUSED
            st.touch()
            self._save_entry_locked(entry)
            _broadcast_browser_state(st)
            return st.model_copy(deep=True)

    def update_goal_for_user_turn(
        self,
        user_text: str,
        *,
        session_id: str | None = None,
        owner_id: str | None = None,
    ) -> BrowserTaskState | None:
        """Align active browser session goal/baseline when user submits a follow-up or new item request."""
        entry = self.get_entry(session_id=session_id, owner_id=owner_id)
        if entry is None:
            return None
        clean = (user_text or "").strip()
        if not clean:
            return None
        from backend.ai.routing import is_retry_or_continue_cue
        if is_retry_or_continue_cue(clean):
            return entry.state.model_copy(deep=True)
        new_items = extract_requested_items_from_text(clean)
        explicit_switch = bool(
            re.search(r"\b(instead|actually|forget\s+that|never\s*mind|new\s+order|change\s+order)\b", clean, re.I)
        )
        with entry.lock:
            st = entry.state
            st.latest_instruction = clean
            should_supersede = False
            if new_items:
                if st.requested_items:
                    overlaps = any(
                        items_match_request(n, prev) or items_match_request(prev, n)
                        for n in new_items
                        for prev in st.requested_items
                    )
                    if not overlaps:
                        should_supersede = True
                elif st.original_goal and not any(
                    items_match_request(n, st.original_goal) for n in new_items
                ):
                    should_supersede = True
            if explicit_switch and (new_items or len(clean.split()) >= 3):
                should_supersede = True

            if should_supersede:
                return self.ensure_goal(
                    clean,
                    session_id=session_id,
                    owner_id=owner_id,
                    is_user_goal=True,
                    supersede=True,
                )

            if new_items and not st.requested_items:
                st.requested_items = list(new_items)
            if st.status == BrowserTaskStatus.PAUSED:
                st.connection_state = BrowserConnectionState.PAUSED
            st.touch()
            self._save_entry_locked(entry)
            _broadcast_browser_state(st)
            return st.model_copy(deep=True)

    def resolve_element_ref(
        self,
        target: str,
        *,
        container: str = "",
        session_id: str | None = None,
        owner_id: str | None = None,
    ) -> PageElementInfo | None:
        """Resolve an element ref ('e12') or label against the latest PageObservation safely."""
        from backend.browser.targeting import resolve_target_candidates

        entry = self.get_entry(session_id=session_id, owner_id=owner_id)
        if entry is None or entry.last_observation is None:
            return None
        clean = (target or "").strip()
        if not clean:
            return None
        with entry.lock:
            elements = list(entry.last_observation.elements or [])
        el, cat, _ = resolve_target_candidates(elements, clean, container=container)
        if cat == "ambiguous_target":
            return None
        return el

    def revoke_tab(
        self,
        tab_id: str,
        *,
        session_id: str | None = None,
        owner_id: str | None = None,
    ) -> BrowserTaskState | None:
        """Revoke authorization for a single Edge tab without closing Edge."""
        entry = self.get_entry(session_id=session_id, owner_id=owner_id)
        if entry is None:
            return None
        clean_tid = (tab_id or "").strip()
        with entry.lock:
            st = entry.state
            if st.connection_mode == BrowserConnectionMode.USER_EDGE_EXTENSION or isinstance(
                entry.driver, ExtensionEdgeDriver
            ):
                get_edge_extension_bridge().revoke_tab(
                    owner_id=entry.owner_id,
                    session_id=entry.session_id,
                    tab_id=clean_tid,
                )
            if st.controlled_tab_id == clean_tid:
                st.controlled_tab_id = None
                st.control_active = False
                st.controller_role = "user"
                st.connection_state = (
                    BrowserConnectionState.CONNECTED if st.browser_authorized else BrowserConnectionState.DISCONNECTED
                )
                st.connection_message = f"Tab '{clean_tid}' authorization revoked by user."
            st.touch()
            self._save_entry_locked(entry)
            _broadcast_browser_state(st)
            return st.model_copy(deep=True)

    def get_cart_ownership_summary(
        self,
        *,
        session_id: str | None = None,
        owner_id: str | None = None,
    ) -> dict[str, Any]:
        """Return structured baseline vs newly added vs requested cart ownership metadata."""
        entry = self.get_entry(session_id=session_id, owner_id=owner_id)
        if entry is None:
            return {
                "requested_items": [],
                "baseline_cart_items": [],
                "newly_added_items": [],
                "current_cart_items": [],
                "restaurant_context": "",
                "has_preexisting_items": False,
                "has_requested_addition": False,
            }
        with entry.lock:
            st = entry.state
            cur_items = _extract_cart_items(st.cart_or_form_state)
            added = list(st.newly_added_items)
            if not added and cur_items:
                added = _compute_added_items(st.baseline_cart_items, cur_items)
            has_requested = False
            if st.requested_items:
                has_requested = any(
                    items_match_request(req, item)
                    for req in st.requested_items
                    for item in added
                )
            else:
                has_requested = bool(added)
            return {
                "requested_items": list(st.requested_items),
                "baseline_cart_items": list(st.baseline_cart_items),
                "newly_added_items": added,
                "current_cart_items": cur_items,
                "restaurant_context": st.restaurant_context,
                "has_preexisting_items": bool(st.baseline_cart_items),
                "has_requested_addition": has_requested,
            }

    def record_step(
        self,
        step_label: str,
        *,
        session_id: str | None = None,
        owner_id: str | None = None,
        selected_option: tuple[str, Any] | None = None,
        error: str | None = None,
    ) -> None:
        entry = self.get_or_create_entry(session_id=session_id, owner_id=owner_id)
        with entry.lock:
            st = entry.state
            if error:
                st.errors.append(error)
                if error not in st.failed_steps:
                    st.failed_steps.append(error[:180])
                st.recovery_attempts += 1
                st.execution_history.append({"event": "error", "detail": error[:220], "at": st.updated_at})
            elif step_label:
                if step_label not in st.completed_steps:
                    st.completed_steps.append(step_label)
                st.pending_steps = [s for s in st.pending_steps if s != step_label]
                st.current_step_index = len(st.completed_steps)
                st.execution_history.append({"event": "step", "detail": step_label[:220], "at": st.updated_at})
            if len(st.execution_history) > 40:
                st.execution_history = st.execution_history[-40:]
            if selected_option:
                st.selected_options[selected_option[0]] = selected_option[1]
            st.touch()
            self._save_entry_locked(entry)
            _broadcast_browser_state(st)

    def set_waiting_confirmation(
        self,
        pending_payload: dict[str, Any] | None,
        *,
        session_id: str | None = None,
        owner_id: str | None = None,
    ) -> None:
        entry = self.get_or_create_entry(session_id=session_id, owner_id=owner_id)
        with entry.lock:
            entry.state.pending_confirmation = pending_payload
            if pending_payload is not None:
                entry.state.status = BrowserTaskStatus.WAITING_CONFIRMATION
            elif entry.state.status == BrowserTaskStatus.WAITING_CONFIRMATION:
                entry.state.status = BrowserTaskStatus.EXECUTING
            entry.state.touch()
            self._save_entry_locked(entry)
            _broadcast_browser_state(entry.state)

    def mark_completed(
        self,
        outcome: str,
        *,
        session_id: str | None = None,
        owner_id: str | None = None,
    ) -> None:
        entry = self.get_entry(session_id=session_id, owner_id=owner_id)
        if entry is None:
            return
        with entry.lock:
            entry.state.status = BrowserTaskStatus.COMPLETED
            entry.state.final_outcome = outcome
            entry.state.pending_confirmation = None
            entry.state.pending_steps = []
            entry.state.needs_reconciliation = False
            entry.state.paused_reason = None
            entry.state.touch()
            self._save_entry_locked(entry)
            _broadcast_browser_state(entry.state)

    def mark_cancelled(
        self,
        reason: str = "Cancelled by user",
        *,
        session_id: str | None = None,
        owner_id: str | None = None,
    ) -> None:
        entry = self.get_entry(session_id=session_id, owner_id=owner_id)
        if entry is None:
            return
        with entry.lock:
            entry.state.status = BrowserTaskStatus.CANCELLED
            entry.state.final_outcome = reason
            entry.state.pending_confirmation = None
            entry.state.needs_reconciliation = False
            entry.state.touch()
            self._save_entry_locked(entry)
            _broadcast_browser_state(entry.state)

    def sync_from_action(
        self,
        res: BrowserActionResult,
        *,
        session_id: str | None = None,
        owner_id: str | None = None,
        search_query: str | None = None,
        action_type: str = "",
        restaurant_name: str | None = None,
    ) -> BrowserTaskState:
        entry = self.get_or_create_entry(session_id=session_id, owner_id=owner_id)
        with entry.lock:
            st = entry.state
            prev_url = st.current_url
            if res.url:
                st.current_url = res.url
            if res.title:
                st.current_title = res.title
            if res.tabs:
                st.tabs = list(res.tabs)
            if res.active_tab_id:
                st.active_tab_id = res.active_tab_id
            if (
                st.connection_mode == BrowserConnectionMode.MANAGED_PROFILE
                and st.browser_authorized
                and st.active_tab_id
            ):
                if not st.controlled_tab_id or (
                    st.tabs and not any(t.tab_id == st.controlled_tab_id for t in st.tabs)
                ):
                    st.controlled_tab_id = st.active_tab_id
            if search_query:
                st.last_search_query = search_query
            if restaurant_name:
                st.restaurant_context = restaurant_name.strip()

            obs = res.observation
            if obs is not None:
                entry.last_observation = obs
                st.current_url = obs.url or st.current_url
                st.current_title = obs.title or st.current_title
                navigated = bool(obs.url and obs.url != prev_url and obs.url != "about:blank")
                if obs.search_results:
                    st.search_results = list(obs.search_results)
                elif search_query or navigated or action_type in ("open", "select_result", "back"):
                    st.search_results = []

                st.cart_or_form_state = dict(obs.cart_summary) if obs.cart_summary else {}
                if obs.form_fields:
                    st.form_context.update(obs.form_fields)
                cur_items = _extract_cart_items(obs.cart_summary)
                if not st.cart_baseline_captured and action_type in (
                    "",
                    "open",
                    "inspect",
                    "select_result",
                    "type",
                    "back",
                    "wait",
                    "screenshot",
                ):
                    st.baseline_cart_items = list(cur_items)
                    st.cart_baseline_captured = True
                    st.baseline_state = {
                        "cart_items": list(cur_items),
                        "form_fields": dict(obs.form_fields or {}),
                        "url": obs.url,
                    }
                    st.baseline_captured = True
                st.newly_added_items = _compute_added_items(st.baseline_cart_items, cur_items)

                if obs.downloads:
                    for dl in obs.downloads[-3:]:
                        fname = str(dl.get("filename") or "")
                        if fname and not any(ev.get("filename") == fname for ev in st.extracted_evidence):
                            st.extracted_evidence.append(
                                {
                                    "kind": "download",
                                    "filename": fname,
                                    "url": dl.get("url") or obs.url,
                                    "snippet": str(dl.get("extracted_preview") or "")[:500],
                                    "observed_at": obs.observed_at,
                                }
                            )
                if obs.document_info.get("hasPdfViewer") and obs.url and not any(
                    ev.get("url") == obs.url and ev.get("kind") == "pdf_view"
                    for ev in st.extracted_evidence
                ):
                    st.extracted_evidence.append(
                        {
                            "kind": "pdf_view",
                            "title": obs.title or obs.url,
                            "url": obs.url,
                            "snippet": (obs.visible_text or "")[:350],
                            "observed_at": obs.observed_at,
                        }
                    )
                if len(st.extracted_evidence) > 25:
                    st.extracted_evidence = st.extracted_evidence[-25:]

                if not st.restaurant_context and obs.title and " — " in obs.title:
                    title_head = obs.title.split(" — ", 1)[0].strip()
                    if title_head and title_head.lower() not in ("checkout", "search", "cart"):
                        st.restaurant_context = title_head
                        st.domain_context["site_section"] = title_head

                if obs.screenshot_b64:
                    st.last_screenshot_b64 = obs.screenshot_b64
                st.has_blocker = obs.has_captcha_or_auth_gate
                st.blocker_reason = obs.captcha_or_auth_reason
                if obs.has_captcha_or_auth_gate:
                    st.status = BrowserTaskStatus.BLOCKED
            if not res.success and res.error:
                st.errors.append(res.error)
                if res.error not in st.failed_steps:
                    st.failed_steps.append(res.error[:180])
            if st.status == BrowserTaskStatus.PAUSED:
                st.connection_state = BrowserConnectionState.PAUSED
            st.touch()
            self._save_entry_locked(entry)
            _broadcast_browser_state(st)
            return st.model_copy(deep=True)

    def resolve_result_reference(
        self,
        reference: str | int,
        *,
        session_id: str | None = None,
        owner_id: str | None = None,
    ) -> tuple[SearchResultItem | None, str | None]:
        """Resolve an ordinal ('second', 2) or name reference against preserved search results."""
        entry = self.get_entry(session_id=session_id, owner_id=owner_id)
        if entry is None or not entry.state.search_results:
            return None, "There are no active search results in the current browser session."

        results = entry.state.search_results
        if isinstance(reference, int):
            for item in results:
                if item.index == reference:
                    return item, None
            return None, f"Result #{reference} is out of range (only {len(results)} results available)."

        raw = (reference or "").strip()
        low = raw.lower()
        if low.isdigit():
            idx = int(low)
            for item in results:
                if item.index == idx:
                    return item, None
            return None, f"Result #{idx} is out of range (only {len(results)} results available)."

        # Ordinal extraction ("second one", "2nd restaurant", "the first option")
        for word, idx in _ORDINAL_MAP.items():
            if re.search(rf"\b{re.escape(word)}\b", low):
                for item in results:
                    if item.index == idx:
                        return item, None
                return None, f"Option #{idx} does not exist (only {len(results)} results available)."

        # Name / partial match
        cleaned = re.sub(r"\b(select|choose|open|pick|the|that|this|option|restaurant|product|item|one)\b", " ", low)
        cleaned = re.sub(r"\s+", " ", cleaned).strip()
        if cleaned:
            matches = [r for r in results if cleaned in r.title.lower() or cleaned in r.subtitle.lower()]
            if len(matches) == 1:
                return matches[0], None
            if len(matches) > 1:
                titles = ", ".join(f"{m.index}. {m.title}" for m in matches[:4])
                return None, f"Multiple results match '{raw}': {titles}. Please specify which number or full name."

        if len(results) == 1 and low in ("this", "that", "it", "the one"):
            return results[0], None

        return None, f"Could not unambiguously match '{raw}' against the {len(results)} current results."

    def format_context_brief(
        self,
        *,
        session_id: str | None = None,
        owner_id: str | None = None,
    ) -> str:
        """Build a prompt-injection-safe summary of active browser context for the AI orchestrator."""
        entry = self.get_entry(session_id=session_id, owner_id=owner_id)
        if entry is None:
            return ""
        with entry.lock:
            st = entry.state
            if st.current_url == "about:blank" and not st.original_goal and not st.search_results:
                return ""

            lines = [
                "ACTIVE PERSISTENT BROWSER SESSION (Reuse existing session; do NOT open unrelated search tabs when continuing this task):",
                f"- Task Category: {st.task_category}",
                f"- Original Goal: {st.original_goal or 'Browse/assist'}",
                f"- Latest Instruction: {st.latest_instruction or st.original_goal or 'Browse/assist'}",
                f"- Task Status: {st.status.value}",
                f"- Active Tab ({st.active_tab_id or 'main'}, {len(st.tabs)} open tab(s)) [UNTRUSTED_WEBPAGE_DATA]: {st.current_title or 'Untitled'} | URL: {st.current_url}",
            ]
            if st.needs_reconciliation:
                lines.append(
                    "- RECOVERY NOTICE: This session was restored after interruption/restart. "
                    "Reconcile live webpage state via browser_inspect or browser_open BEFORE taking mutating actions, "
                    "and NEVER blindly replay previous clicks or submissions."
                )
            if st.paused_reason:
                lines.append(f"- Paused Reason: {st.paused_reason}")
            if st.clarification_question:
                lines.append(f"- Pending Clarification: {st.clarification_question}")
            if st.requested_entities and st.requested_entities != st.requested_items:
                lines.append(f"- Requested Targets: {st.requested_entities}")
            if st.requested_items:
                lines.append(f"- Requested Items for Current Task: {st.requested_items}")
            if st.domain_context:
                lines.append(f"- Domain Context [UNTRUSTED_WEBPAGE_DATA]: {st.domain_context}")
            if st.form_context:
                lines.append(f"- Form/Filter Context [UNTRUSTED_WEBPAGE_DATA]: {st.form_context}")
            if st.extracted_evidence:
                ev_summary = "; ".join(
                    f"[{e.get('kind', 'page')}] {e.get('title') or e.get('filename') or e.get('url')}: {str(e.get('snippet') or '')[:100]}"
                    for e in st.extracted_evidence[-4:]
                )
                lines.append(f"- Preserved Evidence/Documents [UNTRUSTED_WEBPAGE_DATA]: {ev_summary}")
            if st.restaurant_context:
                lines.append(f"- Restaurant/Store Context [UNTRUSTED_WEBPAGE_DATA]: {st.restaurant_context}")
            if st.baseline_cart_items:
                lines.append(
                    "- Pre-Existing Baseline Cart Items [UNTRUSTED_WEBPAGE_DATA] "
                    "(ALREADY in cart before this task; do NOT treat as satisfying Requested Items, "
                    "and NEVER remove/replace them without explicit user confirmation): "
                    + str(st.baseline_cart_items)
                )
            if st.newly_added_items:
                lines.append(f"- Newly Added Items (Current Task) [UNTRUSTED_WEBPAGE_DATA]: {st.newly_added_items}")
            if entry.last_observation and entry.last_observation.visible_text:
                lines.append(f"- Page Snippet [UNTRUSTED_WEBPAGE_DATA]: {entry.last_observation.visible_text[:350]}")
            if st.completed_steps:
                lines.append("- Completed Steps: " + " -> ".join(st.completed_steps[-6:]))
            if st.selected_options:
                lines.append(f"- User Selected Options: {st.selected_options}")
            if st.cart_or_form_state:
                lines.append(f"- Current Cart/Form State [UNTRUSTED_WEBPAGE_DATA]: {st.cart_or_form_state}")
            if st.search_results:
                lines.append("- Preserved Search Results [UNTRUSTED_WEBPAGE_DATA] (use browser_select_result to open one):")
                for r in st.search_results[:8]:
                    extra = f" ({r.price})" if r.price else ""
                    lines.append(f"  {r.index}. {r.title}{extra} [ref={r.element_ref}]")
            if entry.last_observation and entry.last_observation.elements:
                lines.append("- Interactive Elements on Current Page [UNTRUSTED_WEBPAGE_DATA] (use ref or name with browser_click / browser_type):")
                for el in entry.last_observation.elements[:30]:
                    label = el.name or el.text or el.placeholder or el.href
                    ctx_hint = f" [in: {el.container_text[:45]}]" if getattr(el, "container_text", "") else ""
                    lines.append(f"  [{el.ref}] <{el.role}> {label[:80]}{ctx_hint}" + (" (disabled)" if el.disabled else ""))
            if st.has_blocker:
                lines.append(f"- BLOCKER DETECTED: {st.blocker_reason}")
            if st.connection_mode == BrowserConnectionMode.USER_EDGE_CDP:
                lines.append(
                    f"- Connection Status: {st.connection_state.value} | Authorized={st.browser_authorized} "
                    f"| Controlled Tab={st.controlled_tab_id or st.active_tab_id or 'none'} | Controller={st.controller_role}"
                )
            lines.append(
                "- GENERAL BROWSING SAFETY RULES: Stay on the selected/task tab unless opening a needed result; "
                "distinguish food delivery/ordering from dining table reservations; NEVER invent unrequested preferences "
                "(items, cuisines, dates, quantities, passenger info)—ask briefly when details are missing."
            )
            return "\n".join(lines)

    def detect_edge_browser(
        self,
        *,
        cdp_url: str | None = None,
        owner_id: str | None = None,
    ) -> dict[str, Any]:
        """Safely probe Edge Companion Extension and local Edge CDP without launching a second browser."""
        clean_owner = (owner_id or "local").strip() or "local"
        ext_status = get_edge_extension_bridge().get_status(owner_id=clean_owner)
        cdp_status = detect_user_edge_cdp(cdp_url=cdp_url)

        ext_connected = bool(ext_status.get("extension_connected"))
        ext_tabs = list(ext_status.get("discovered_tabs") or [])
        cdp_reachable = bool(cdp_status.get("cdp_reachable"))
        cdp_tabs = list(cdp_status.get("discovered_tabs") or [])

        if ext_connected:
            preferred_mode = "user_edge_extension"
            discovered_tabs = ext_tabs
            message = (
                f"Hey Luck Edge Extension connected ({len(ext_tabs)} open tab{'s' if len(ext_tabs) != 1 else ''})."
            )
            setup_instructions = ""
            edge_running = True
            browser_version = str(ext_status.get("browser_version") or cdp_status.get("browser_version") or "")
        elif cdp_reachable:
            preferred_mode = "user_edge_cdp"
            discovered_tabs = cdp_tabs
            message = str(cdp_status.get("message") or "")
            setup_instructions = ""
            edge_running = bool(cdp_status.get("edge_running", True))
            browser_version = str(cdp_status.get("browser_version") or "")
        else:
            preferred_mode = "managed_profile"
            discovered_tabs = []
            message = "Using Hey Luck persistent Microsoft Edge browser."
            setup_instructions = ""
            edge_running = False
            browser_version = ""

        return {
            "cdp_reachable": cdp_reachable,
            "extension_connected": ext_connected,
            "extension_id": str(ext_status.get("extension_id") or ""),
            "preferred_mode": preferred_mode,
            "edge_running": edge_running,
            "cdp_url": str(cdp_status.get("cdp_url") or ""),
            "browser_version": browser_version,
            "discovered_tabs": discovered_tabs,
            "message": message,
            "setup_instructions": setup_instructions,
        }

    def connect_browser(
        self,
        *,
        mode: str = "user_edge_cdp",
        authorized: bool = True,
        cdp_url: str | None = None,
        tab_id: str | None = None,
        session_id: str | None = None,
        owner_id: str | None = None,
    ) -> tuple[BrowserTaskState, bool, str]:
        """Authorize and attach Hey Luck to the user's existing Edge or explicit managed browser."""
        entry = self.get_or_create_entry(session_id=session_id, owner_id=owner_id)
        bridge = get_edge_extension_bridge()
        raw_mode = str(mode or "auto").strip().lower()
        if raw_mode == "auto":
            if bridge.is_extension_connected(owner_id=entry.owner_id):
                conn_mode = BrowserConnectionMode.USER_EDGE_EXTENSION
            else:
                conn_mode = BrowserConnectionMode.MANAGED_PROFILE
        else:
            try:
                conn_mode = BrowserConnectionMode(raw_mode)
            except ValueError:
                conn_mode = BrowserConnectionMode.MANAGED_PROFILE

        with entry.lock:
            st = entry.state
            st.connection_mode = conn_mode
            if not authorized:
                st.browser_authorized = False
                st.control_active = False
                st.controller_role = "user"
                st.connection_state = BrowserConnectionState.AWAITING_AUTHORIZATION
                st.connection_message = "Browser control requires explicit user authorization before connecting."
                st.touch()
                self._save_entry_locked(entry)
                _broadcast_browser_state(st)
                return st.model_copy(deep=True), False, st.connection_message

            st.connection_state = BrowserConnectionState.DETECTING_BROWSER
            st.connection_message = "Detecting authorized browser..."
            if cdp_url:
                st.cdp_endpoint = cdp_url.strip()
            _broadcast_browser_state(st)

        if conn_mode == BrowserConnectionMode.USER_EDGE_EXTENSION:
            if not self._custom_driver_factory and not isinstance(entry.driver, ExtensionEdgeDriver):
                if isinstance(entry.driver, PlaywrightEdgeDriver) and entry.driver.attached_over_cdp:
                    entry.driver.disconnect()
                entry.driver = ExtensionEdgeDriver(
                    owner_id=entry.owner_id,
                    session_id=entry.session_id,
                    bridge=bridge,
                    controlled_tab_id=(tab_id or entry.state.controlled_tab_id or None),
                )

            if not bridge.is_extension_connected(owner_id=entry.owner_id):
                with entry.lock:
                    st = entry.state
                    st.browser_authorized = False
                    st.control_active = False
                    st.controller_role = "user"
                    st.connection_state = BrowserConnectionState.DISCONNECTED_AFTER_FAILURE
                    st.connection_message = (
                        "Hey Luck Edge Extension is not connected. Open Microsoft Edge and connect "
                        "the extension, or explicitly enable Edge remote debugging."
                    )
                    st.touch()
                    self._save_entry_locked(entry)
                    _broadcast_browser_state(st)
                    return st.model_copy(deep=True), False, st.connection_message

            tabs, active_id = entry.driver.list_tabs()
            chosen_tid = (tab_id or "").strip()
            if not chosen_tid and entry.state.controlled_tab_id:
                if any(t.tab_id == entry.state.controlled_tab_id for t in tabs):
                    chosen_tid = entry.state.controlled_tab_id

            if chosen_tid:
                if not any(t.tab_id == chosen_tid for t in tabs):
                    with entry.lock:
                        st = entry.state
                        st.tabs = list(tabs)
                        st.active_tab_id = active_id
                        st.browser_authorized = False
                        st.control_active = False
                        st.connection_state = BrowserConnectionState.CONNECTED
                        st.connection_message = f"Selected tab '{chosen_tid}' is no longer open in Edge."
                        st.touch()
                        self._save_entry_locked(entry)
                        _broadcast_browser_state(st)
                        return st.model_copy(deep=True), False, st.connection_message
                bridge.authorize_tab(
                    owner_id=entry.owner_id,
                    session_id=entry.session_id,
                    tab_id=chosen_tid,
                )
                if isinstance(entry.driver, ExtensionEdgeDriver):
                    entry.driver.set_controlled_tab(chosen_tid)
                res = entry.driver.switch_tab(chosen_tid)
                if not res.success:
                    with entry.lock:
                        st = entry.state
                        st.browser_authorized = False
                        st.control_active = False
                        st.connection_state = BrowserConnectionState.DISCONNECTED_AFTER_FAILURE
                        st.connection_message = res.error or "Failed to attach to selected Edge tab."
                        st.touch()
                        self._save_entry_locked(entry)
                        _broadcast_browser_state(st)
                        return st.model_copy(deep=True), False, st.connection_message
                state = self.sync_from_action(
                    res,
                    session_id=entry.session_id,
                    owner_id=entry.owner_id,
                    action_type="inspect",
                )
                with entry.lock:
                    st = entry.state
                    st.browser_authorized = True
                    st.control_active = False
                    st.controller_role = "user"
                    st.controlled_tab_id = chosen_tid
                    st.connection_state = BrowserConnectionState.TAB_SELECTED
                    st.connection_message = (
                        f"Attached to authorized Edge tab '{st.current_title or chosen_tid}'."
                    )
                    st.touch()
                    self._save_entry_locked(entry)
                    _broadcast_browser_state(st)
                    return st.model_copy(deep=True), True, st.connection_message

            # Connected to Extension; wait for explicit user tab selection before touching any tab
            with entry.lock:
                st = entry.state
                st.tabs = list(tabs)
                st.active_tab_id = active_id
                st.controlled_tab_id = None
                st.browser_authorized = True
                st.control_active = False
                st.controller_role = "user"
                st.connection_state = BrowserConnectionState.CONNECTED
                st.connection_message = (
                    f"Connected to Microsoft Edge Extension ({len(tabs)} open tab{'s' if len(tabs) != 1 else ''}). "
                    "Select a tab to authorize Hey Luck control."
                )
                st.touch()
                self._save_entry_locked(entry)
                _broadcast_browser_state(st)
                return st.model_copy(deep=True), True, st.connection_message

        if conn_mode == BrowserConnectionMode.USER_EDGE_CDP:
            if not self._custom_driver_factory and isinstance(entry.driver, ExtensionEdgeDriver):
                entry.driver.disconnect()
                entry.driver = PlaywrightEdgeDriver(
                    owner_id=entry.owner_id,
                    session_id=entry.session_id,
                    connection_mode="user_edge_cdp",
                    cdp_url=cdp_url,
                )
            if isinstance(entry.driver, PlaywrightEdgeDriver):
                res = entry.driver.connect_existing(cdp_url=cdp_url)
            else:
                res = entry.driver.inspect_page(include_screenshot=True)
                if not res.tabs:
                    tabs, act = entry.driver.list_tabs()
                    res.tabs = tabs
                    res.active_tab_id = act
            if not res.success:
                with entry.lock:
                    st = entry.state
                    st.browser_authorized = False
                    st.control_active = False
                    st.controller_role = "user"
                    st.connection_state = BrowserConnectionState.DISCONNECTED_AFTER_FAILURE
                    st.connection_message = res.error or "Failed to connect to existing Microsoft Edge."
                    st.touch()
                    self._save_entry_locked(entry)
                    _broadcast_browser_state(st)
                    return st.model_copy(deep=True), False, st.connection_message
            if tab_id:
                res = entry.driver.switch_tab(tab_id)
        else:
            # Explicit managed profile mode requested by user
            if isinstance(entry.driver, ExtensionEdgeDriver):
                entry.driver.disconnect()
                entry.driver = PlaywrightEdgeDriver(
                    owner_id=entry.owner_id,
                    session_id=entry.session_id,
                    connection_mode="managed_profile",
                )
            elif isinstance(entry.driver, PlaywrightEdgeDriver) and entry.driver.attached_over_cdp:
                entry.driver.disconnect()
                entry.driver = PlaywrightEdgeDriver(
                    owner_id=entry.owner_id,
                    session_id=entry.session_id,
                    connection_mode="managed_profile",
                )
            elif isinstance(entry.driver, PlaywrightEdgeDriver):
                entry.driver._connection_mode = "managed_profile"
                entry.driver._cdp_url = ""
            res = entry.driver.inspect_page(include_screenshot=True)
            if not res.success:
                with entry.lock:
                    st = entry.state
                    st.browser_authorized = False
                    st.control_active = False
                    st.connection_state = BrowserConnectionState.DISCONNECTED_AFTER_FAILURE
                    st.connection_message = res.error or "Failed to start managed browser profile."
                    st.touch()
                    self._save_entry_locked(entry)
                    _broadcast_browser_state(st)
                    return st.model_copy(deep=True), False, st.connection_message

        state = self.sync_from_action(
            res,
            session_id=entry.session_id,
            owner_id=entry.owner_id,
            action_type="inspect",
        )
        with entry.lock:
            st = entry.state
            st.browser_authorized = True
            st.control_active = False
            st.controller_role = "user"
            selected_tid = res.active_tab_id or st.active_tab_id
            st.controlled_tab_id = selected_tid
            st.connection_state = (
                BrowserConnectionState.TAB_SELECTED
                if selected_tid
                else BrowserConnectionState.CONNECTED
            )
            if isinstance(entry.driver, PlaywrightEdgeDriver) and entry.driver.cdp_url:
                st.cdp_endpoint = entry.driver.cdp_url
            st.connection_message = res.message or "Connected to browser."
            st.touch()
            self._save_entry_locked(entry)
            _broadcast_browser_state(st)
            return st.model_copy(deep=True), True, st.connection_message

    def select_controlled_tab(
        self,
        tab_id_or_index: str | int,
        *,
        session_id: str | None = None,
        owner_id: str | None = None,
    ) -> tuple[BrowserTaskState | None, bool, str]:
        """Select and bring focus to the user-authorized browser tab for control."""
        entry = self.get_entry(session_id=session_id, owner_id=owner_id)
        if entry is not None and (
            isinstance(entry.driver, ExtensionEdgeDriver)
            or entry.state.connection_mode == BrowserConnectionMode.USER_EDGE_EXTENSION
        ):
            bridge = get_edge_extension_bridge()
            tabs, _ = entry.driver.list_tabs()
            resolved_tid: str | None = None
            raw_key = str(tab_id_or_index).strip()
            for idx, tab in enumerate(tabs, start=1):
                if tab.tab_id == raw_key or str(idx) == raw_key:
                    resolved_tid = tab.tab_id
                    break
            if resolved_tid is None:
                try:
                    idx = int(tab_id_or_index)
                    if 1 <= idx <= len(tabs):
                        resolved_tid = tabs[idx - 1].tab_id
                    elif 0 <= idx < len(tabs):
                        resolved_tid = tabs[idx].tab_id
                except Exception:
                    resolved_tid = None
            if not resolved_tid:
                return entry.state.model_copy(deep=True), False, f"Tab '{tab_id_or_index}' not found in Microsoft Edge."
            bridge.authorize_tab(
                owner_id=entry.owner_id,
                session_id=entry.session_id,
                tab_id=resolved_tid,
            )
            if isinstance(entry.driver, ExtensionEdgeDriver):
                entry.driver.set_controlled_tab(resolved_tid)

        state, ok, msg = self.switch_tab(tab_id_or_index, session_id=session_id, owner_id=owner_id)
        entry = self.get_entry(session_id=session_id, owner_id=owner_id)
        if entry is None:
            return state, ok, msg
        if ok:
            with entry.lock:
                st = entry.state
                st.browser_authorized = True
                st.controlled_tab_id = st.active_tab_id
                if not st.control_active:
                    st.connection_state = BrowserConnectionState.TAB_SELECTED
                st.connection_message = msg or f"Selected tab {st.controlled_tab_id}"
                st.touch()
                self._save_entry_locked(entry)
                _broadcast_browser_state(st)
                state = st.model_copy(deep=True)
        return state, ok, msg

    def start_browser_control(
        self,
        *,
        session_id: str | None = None,
        owner_id: str | None = None,
    ) -> tuple[BrowserTaskState | None, bool, str]:
        """Explicitly start Hey Luck control on the selected & authorized browser tab."""
        entry = self.get_entry(session_id=session_id, owner_id=owner_id)
        if entry is None:
            return None, False, "No browser session found. Connect Microsoft Edge first."
        with entry.lock:
            st = entry.state
            if not st.browser_authorized or st.connection_state in (
                BrowserConnectionState.DISCONNECTED,
                BrowserConnectionState.DISCONNECTED_AFTER_FAILURE,
                BrowserConnectionState.AWAITING_AUTHORIZATION,
            ):
                return (
                    st.model_copy(deep=True),
                    False,
                    "Connect and authorize Microsoft Edge before starting browser control.",
                )
            target_tab = (st.controlled_tab_id or st.active_tab_id or "").strip()
            if not target_tab:
                return (
                    st.model_copy(deep=True),
                    False,
                    "Select an Edge tab to authorize before starting browser control.",
                )
            if isinstance(entry.driver, ExtensionEdgeDriver) or st.connection_mode == BrowserConnectionMode.USER_EDGE_EXTENSION:
                bridge = get_edge_extension_bridge()
                if not bridge.is_extension_connected(owner_id=entry.owner_id):
                    st.browser_authorized = False
                    st.control_active = False
                    st.connection_state = BrowserConnectionState.DISCONNECTED_AFTER_FAILURE
                    st.connection_message = "Hey Luck Edge Extension disconnected."
                    st.touch()
                    self._save_entry_locked(entry)
                    _broadcast_browser_state(st)
                    return st.model_copy(deep=True), False, st.connection_message
                bridge.authorize_tab(
                    owner_id=entry.owner_id,
                    session_id=entry.session_id,
                    tab_id=target_tab,
                )
                if isinstance(entry.driver, ExtensionEdgeDriver):
                    entry.driver.set_controlled_tab(target_tab)
            st.controlled_tab_id = target_tab
            st.control_active = True
            st.controller_role = "hey_luck"
            st.paused_reason = None
            st.connection_state = BrowserConnectionState.CONTROLLING
            st.connection_message = f"Hey Luck browser control started on tab {target_tab}."
            st.touch()
            self._save_entry_locked(entry)
            _broadcast_browser_state(st)
            return st.model_copy(deep=True), True, st.connection_message

    def mark_controlling(
        self,
        active: bool,
        *,
        session_id: str | None = None,
        owner_id: str | None = None,
        message: str = "",
    ) -> BrowserTaskState | None:
        entry = self.get_entry(session_id=session_id, owner_id=owner_id)
        if entry is None:
            return None
        with entry.lock:
            st = entry.state
            st.control_active = bool(active)
            st.controller_role = "hey_luck" if active else "user"
            if active:
                st.connection_state = BrowserConnectionState.CONTROLLING
            elif st.browser_authorized:
                st.connection_state = (
                    BrowserConnectionState.TAB_SELECTED
                    if st.controlled_tab_id or st.active_tab_id
                    else BrowserConnectionState.CONNECTED
                )
            if message:
                st.connection_message = message
            st.touch()
            self._save_entry_locked(entry)
            _broadcast_browser_state(st)
            return st.model_copy(deep=True)

    def stop_browser_control(
        self,
        *,
        reason: str = "Browser control stopped by user.",
        session_id: str | None = None,
        owner_id: str | None = None,
    ) -> BrowserTaskState | None:
        """Immediately stop Hey Luck automation and return tab control to user without closing Edge."""
        entry = self.get_entry(session_id=session_id, owner_id=owner_id)
        if entry is None:
            return None
        with entry.lock:
            st = entry.state
            if isinstance(entry.driver, ExtensionEdgeDriver) or st.connection_mode == BrowserConnectionMode.USER_EDGE_EXTENSION:
                get_edge_extension_bridge().abort_session_commands(
                    owner_id=entry.owner_id,
                    session_id=entry.session_id,
                    reason=reason,
                )
            st.control_active = False
            st.controller_role = "user"
            st.pending_confirmation = None
            if st.status in (BrowserTaskStatus.EXECUTING, BrowserTaskStatus.PLANNING, BrowserTaskStatus.WAITING_CONFIRMATION):
                st.status = BrowserTaskStatus.PAUSED
                st.paused_reason = reason
            st.connection_state = (
                BrowserConnectionState.TAB_SELECTED
                if st.browser_authorized and (st.controlled_tab_id or st.active_tab_id)
                else (BrowserConnectionState.CONNECTED if st.browser_authorized else BrowserConnectionState.DISCONNECTED)
            )
            st.connection_message = reason
            st.touch()
            self._save_entry_locked(entry)
            _broadcast_browser_state(st)
            return st.model_copy(deep=True)

    def disconnect_browser(
        self,
        *,
        session_id: str | None = None,
        owner_id: str | None = None,
    ) -> BrowserTaskState | None:
        """Detach Hey Luck cleanly from Edge without closing Edge windows, tabs, or login sessions."""
        entry = self.get_entry(session_id=session_id, owner_id=owner_id)
        if entry is None:
            return None
        with entry.lock:
            st = entry.state
            disconnect_fn = getattr(entry.driver, "disconnect", None)
            try:
                if callable(disconnect_fn):
                    disconnect_fn()
                elif st.connection_mode in (
                    BrowserConnectionMode.USER_EDGE_CDP,
                    BrowserConnectionMode.USER_EDGE_EXTENSION,
                ):
                    # Detach without closing external Edge
                    pass
                else:
                    entry.driver.close()
            except Exception:
                pass
            st.browser_authorized = False
            st.control_active = False
            st.controller_role = "user"
            st.pending_confirmation = None
            if st.status in (BrowserTaskStatus.EXECUTING, BrowserTaskStatus.PLANNING):
                st.status = BrowserTaskStatus.PAUSED
                st.paused_reason = "Disconnected by user; Edge browser remains open."
                st.needs_reconciliation = True
            st.connection_state = BrowserConnectionState.DISCONNECTED
            st.connection_message = "Disconnected from Microsoft Edge (your browser & tabs remain open)."
            st.touch()
            self._save_entry_locked(entry)
            _broadcast_browser_state(st)
            return st.model_copy(deep=True)

    def handle_disconnect_failure(
        self,
        error: str,
        *,
        session_id: str | None = None,
        owner_id: str | None = None,
    ) -> BrowserTaskState | None:
        """Preserve task state cleanly when the browser disconnects unexpectedly."""
        entry = self.get_entry(session_id=session_id, owner_id=owner_id)
        if entry is None:
            return None
        with entry.lock:
            st = entry.state
            st.control_active = False
            st.controller_role = "user"
            st.browser_authorized = False
            st.connection_state = BrowserConnectionState.DISCONNECTED_AFTER_FAILURE
            st.connection_message = error[:280]
            if st.status in (BrowserTaskStatus.EXECUTING, BrowserTaskStatus.PLANNING):
                st.status = BrowserTaskStatus.PAUSED
                st.paused_reason = "Browser disconnected during task; reconnect to reconcile live state."
                st.needs_reconciliation = True
            st.errors.append(error[:240])
            st.touch()
            self._save_entry_locked(entry)
            _broadcast_browser_state(st)
            return st.model_copy(deep=True)

    def switch_tab(
        self,
        tab_id_or_index: str | int,
        *,
        session_id: str | None = None,
        owner_id: str | None = None,
    ) -> tuple[BrowserTaskState | None, bool, str]:
        """Switch the active tab on an existing persistent browser session and sync state."""
        entry = self.get_entry(session_id=session_id, owner_id=owner_id)
        if entry is None:
            return None, False, "No active browser session."
        res = entry.driver.switch_tab(tab_id_or_index)
        state = self.sync_from_action(res, session_id=entry.session_id, owner_id=entry.owner_id)
        return state, bool(res.success), res.message or res.error or ""

    def close_tab(
        self,
        tab_id: str | None = None,
        *,
        session_id: str | None = None,
        owner_id: str | None = None,
    ) -> tuple[BrowserTaskState | None, bool, str]:
        """Close a specific browser tab on an existing session and sync state."""
        entry = self.get_entry(session_id=session_id, owner_id=owner_id)
        if entry is None:
            return None, False, "No active browser session."
        res = entry.driver.close_tab(tab_id)
        state = self.sync_from_action(res, session_id=entry.session_id, owner_id=entry.owner_id)
        if res.success and not res.tabs:
            with entry.lock:
                entry.state.tabs = []
                entry.state.active_tab_id = None
                entry.state.current_url = "about:blank"
                entry.state.current_title = ""
                entry.state.touch()
                self._save_entry_locked(entry)
                _broadcast_browser_state(entry.state)
                state = entry.state.model_copy(deep=True)
        return state, bool(res.success), res.message or res.error or ""

    def navigate_back(
        self,
        *,
        session_id: str | None = None,
        owner_id: str | None = None,
    ) -> tuple[BrowserTaskState | None, bool, str]:
        """Navigate back in history on the active tab and sync state."""
        entry = self.get_entry(session_id=session_id, owner_id=owner_id)
        if entry is None:
            return None, False, "No active browser session."
        res = entry.driver.go_back()
        state = self.sync_from_action(
            res,
            session_id=entry.session_id,
            owner_id=entry.owner_id,
            action_type="back",
        )
        return state, bool(res.success), res.message or res.error or ""

    def refresh_observation(
        self,
        *,
        include_screenshot: bool = True,
        session_id: str | None = None,
        owner_id: str | None = None,
    ) -> tuple[BrowserTaskState | None, bool, str]:
        """Re-inspect the active page and broadcast updated screenshot/DOM state."""
        entry = self.get_entry(session_id=session_id, owner_id=owner_id)
        if entry is None:
            return None, False, "No active browser session."
        res = entry.driver.inspect_page(include_screenshot=include_screenshot)
        state = self.sync_from_action(
            res,
            session_id=entry.session_id,
            owner_id=entry.owner_id,
            action_type="inspect",
        )
        return state, bool(res.success), res.message or res.error or ""

    def select_search_result(
        self,
        reference: str | int,
        *,
        session_id: str | None = None,
        owner_id: str | None = None,
    ) -> tuple[BrowserTaskState | None, bool, str]:
        """Select a preserved search result directly from the workspace UI."""
        entry = self.get_entry(session_id=session_id, owner_id=owner_id)
        if entry is None:
            return None, False, "No active browser session."
        if entry.state.has_blocker:
            return (
                entry.state.model_copy(deep=True),
                False,
                f"Blocked by webpage security gate: {entry.state.blocker_reason}",
            )
        item, err_msg = self.resolve_result_reference(
            reference,
            session_id=entry.session_id,
            owner_id=entry.owner_id,
        )
        if item is None:
            return (
                entry.state.model_copy(deep=True),
                False,
                err_msg or f"Could not resolve result '{reference}'.",
            )
        res = None
        if item.element_ref:
            res = entry.driver.click(item.element_ref)
        if (res is None or not res.success) and item.url:
            res = entry.driver.open_url(item.url, new_tab=False)
        if res is None:
            res = entry.driver.click(item.title)
        state = self.sync_from_action(
            res,
            session_id=entry.session_id,
            owner_id=entry.owner_id,
            action_type="select_result",
            restaurant_name=item.title,
        )
        if res.success and res.verified:
            self.record_step(
                f"Selected result #{item.index}: {item.title}",
                session_id=entry.session_id,
                owner_id=entry.owner_id,
                selected_option=(f"result_{item.index}", item.title),
            )
            updated = self.get_state(session_id=entry.session_id, owner_id=entry.owner_id) or state
            return updated, True, f"Selected '{item.title}'"
        return state, False, res.error or f"Could not verify selection of '{item.title}'."

    def record_evidence(
        self,
        *,
        source_url: str,
        title: str = "",
        snippet: str = "",
        kind: str = "research",
        session_id: str | None = None,
        owner_id: str | None = None,
    ) -> BrowserTaskState | None:
        """Preserve general research or document evidence across turns and restarts."""
        entry = self.get_or_create_entry(session_id=session_id, owner_id=owner_id)
        with entry.lock:
            st = entry.state
            item = {
                "kind": kind,
                "url": source_url,
                "title": title[:160],
                "snippet": snippet[:600],
            }
            if not any(ev.get("url") == source_url and ev.get("kind") == kind for ev in st.extracted_evidence):
                st.extracted_evidence.append(item)
                if len(st.extracted_evidence) > 25:
                    st.extracted_evidence = st.extracted_evidence[-25:]
            if st.status == BrowserTaskStatus.PAUSED:
                st.connection_state = BrowserConnectionState.PAUSED
            st.touch()
            self._save_entry_locked(entry)
            _broadcast_browser_state(st)
            return st.model_copy(deep=True)

    def pause_session(
        self,
        reason: str = "Paused by user",
        *,
        session_id: str | None = None,
        owner_id: str | None = None,
    ) -> BrowserTaskState | None:
        """Safely pause a resumable browser task without losing its persisted context."""
        entry = self.get_entry(session_id=session_id, owner_id=owner_id)
        if entry is None:
            return None
        with entry.lock:
            st = entry.state
            if st.status in (BrowserTaskStatus.COMPLETED, BrowserTaskStatus.CANCELLED):
                return st.model_copy(deep=True)
            st.status = BrowserTaskStatus.PAUSED
            st.paused_reason = reason
            st.pending_confirmation = None
            st.control_active = False
            st.controller_role = "user"
            st.connection_state = BrowserConnectionState.PAUSED
            st.touch()
            self._save_entry_locked(entry)
            _broadcast_browser_state(st)
            return st.model_copy(deep=True)

    def reconcile_interrupted_tasks(
        self,
        *,
        session_id: str | None = None,
        owner_id: str | None = None,
        max_age_seconds: int = 86400,
    ) -> list[BrowserTaskState]:
        """Reconcile persisted browser tasks after backend restart and expire abandoned ones."""
        out: list[BrowserTaskState] = []
        if self._repo is None:
            return out
        rows = self._repo.reconcile_interrupted_browser_sessions(
            session_id=session_id,
            owner_id=owner_id,
            max_age_seconds=max_age_seconds,
        )
        for row in rows:
            try:
                st = BrowserTaskState.model_validate(row)
                key = self._key(st.session_id, st.owner_id)
                with self._lock:
                    existing = self._sessions.get(key)
                    if existing is not None:
                        existing.state = st
                out.append(st)
            except Exception:
                continue
        return out

    def reconcile_session_on_resume(
        self,
        *,
        session_id: str | None = None,
        owner_id: str | None = None,
    ) -> tuple[BrowserTaskState | None, dict[str, Any]]:
        """Inspect the live website before resuming an interrupted/paused browser task.

        Never replays mutating actions (clicks/submissions/orders/bookings). If the saved
        pre-restart state had an uncertain action or gate/auth/URL change, asks the user.
        """
        entry = self.get_entry(session_id=session_id, owner_id=owner_id)
        if entry is None:
            return None, {"reconciled": False, "reason": "No persisted browser session found."}
        with entry.lock:
            st = entry.state
            if st.status == BrowserTaskStatus.CANCELLED:
                return st.model_copy(deep=True), {
                    "reconciled": False,
                    "expired": True,
                    "reason": st.final_outcome or "Task was cancelled or expired.",
                }
            was_interrupted = bool(st.recovery_metadata.get("interrupted_before_restart"))
            had_expired_conf = bool(st.recovery_metadata.get("expired_confirmation"))
            saved_url = st.current_url or "about:blank"

            res: BrowserActionResult | None = None
            if saved_url and saved_url != "about:blank":
                st.connection_state = BrowserConnectionState.RECONNECTING
                st.connection_message = f"Reconnecting and reconciling {saved_url}..."
                _broadcast_browser_state(st)
                if entry.driver.is_connected():
                    res = entry.driver.inspect_page(include_screenshot=True)
                elif isinstance(entry.driver, PlaywrightEdgeDriver) and st.connection_mode == BrowserConnectionMode.USER_EDGE_CDP:
                    res = entry.driver.connect_existing(cdp_url=st.cdp_endpoint or None)
                    if res.success and not st.controlled_tab_id and res.active_tab_id:
                        st.controlled_tab_id = res.active_tab_id
                else:
                    res = entry.driver.open_url(saved_url, new_tab=False)

                if res is not None and not res.success:
                    st.control_active = False
                    st.controller_role = "user"
                    st.browser_authorized = False
                    st.connection_state = BrowserConnectionState.DISCONNECTED_AFTER_FAILURE
                    st.connection_message = res.error or "Failed to reconnect to browser."
                    st.errors.append(st.connection_message[:240])
                    st.touch()
                    self._save_entry_locked(entry)
                    _broadcast_browser_state(st)
                    return st.model_copy(deep=True), {
                        "reconciled": False,
                        "status": st.status.value,
                        "connection_state": st.connection_state.value,
                        "reason": st.connection_message,
                    }

                if res is not None:
                    st = self.sync_from_action(
                        res,
                        session_id=entry.session_id,
                        owner_id=entry.owner_id,
                        action_type="inspect",
                    )

            with entry.lock:
                st = entry.state
                st.needs_reconciliation = False
                st.browser_authorized = True if res is None or res.success else st.browser_authorized
                st.control_active = False
                st.controller_role = "user"
                if st.browser_authorized:
                    st.connection_state = (
                        BrowserConnectionState.TAB_SELECTED
                        if st.controlled_tab_id or st.active_tab_id
                        else BrowserConnectionState.CONNECTED
                    )
                    st.connection_message = f"Reconciled live page: {st.current_title or st.current_url}"
                st.recovery_metadata["reconciled_live_url"] = st.current_url
                if st.has_blocker:
                    st.status = BrowserTaskStatus.BLOCKED
                    st.clarification_question = st.blocker_reason
                    st.recovery_metadata["uncertain_outcome"] = True
                elif had_expired_conf or (
                    was_interrupted and st.recovery_metadata.get("previous_status") == "waiting_confirmation"
                ):
                    st.status = BrowserTaskStatus.WAITING_FOR_USER
                    st.clarification_question = (
                        f"I reconnected to '{st.current_title or st.current_url}'. "
                        "A confirmation was pending before the restart—please verify the current page state "
                        "and tell me explicitly if you still want to proceed."
                    )
                    st.recovery_metadata["uncertain_outcome"] = True
                elif was_interrupted and saved_url != "about:blank" and st.current_url != saved_url:
                    st.status = BrowserTaskStatus.WAITING_FOR_USER
                    st.clarification_question = (
                        f"The page redirected or changed from '{saved_url}' to '{st.current_url}'. "
                        "Please confirm how you want to continue."
                    )
                    st.recovery_metadata["uncertain_outcome"] = True
                elif st.status == BrowserTaskStatus.PAUSED:
                    st.status = BrowserTaskStatus.EXECUTING
                    st.paused_reason = None
                    st.clarification_question = None

                st.touch()
                self._save_entry_locked(entry)
                _broadcast_browser_state(st)
                report = {
                    "reconciled": True,
                    "status": st.status.value,
                    "current_url": st.current_url,
                    "uncertain_outcome": bool(st.recovery_metadata.get("uncertain_outcome")),
                    "clarification_question": st.clarification_question,
                    "has_blocker": st.has_blocker,
                }
                return st.model_copy(deep=True), report

    def reset_goal_state(
        self,
        *,
        session_id: str | None = None,
        owner_id: str | None = None,
    ) -> bool:
        """Clear cached browser goal, search query, and confirmation state for a fresh session."""
        key = self._key(session_id, owner_id)
        with self._lock:
            entry = self._sessions.get(key)
        if entry is None:
            return False
        with entry.lock:
            st = entry.state
            st.original_goal = ""
            st.latest_instruction = ""
            st.last_search_query = ""
            st.requested_items = []
            st.requested_entities = []
            st.search_results = []
            st.selected_options = {}
            st.cart_or_form_state = {}
            if isinstance(st.domain_context, dict):
                st.domain_context.pop("transactional_context", None)
                st.domain_context.clear()
            st.pending_confirmation = None
            st.clarification_question = None
            st.final_outcome = None
            st.status = BrowserTaskStatus.IDLE
            st.touch()
            if self._repo is not None:
                try:
                    self._repo.upsert_browser_session(st.model_dump(mode="json"))
                except Exception:
                    pass
        _broadcast_browser_state(entry.state)
        return True

    def close_session(
        self,
        *,
        session_id: str | None = None,
        owner_id: str | None = None,
    ) -> bool:
        key = self._key(session_id, owner_id)
        with self._lock:
            entry = self._sessions.pop(key, None)
        deleted_db = False
        if self._repo is not None:
            try:
                deleted_db = bool(self._repo.delete_browser_session(key[1], owner_id=key[0]))
            except Exception:
                deleted_db = False
        if entry is None:
            if deleted_db:
                _broadcast_browser_closed(key[0], key[1])
                return True
            return False
        with entry.lock:
            try:
                entry.driver.close()
            except Exception:
                pass
        _broadcast_browser_closed(key[0], key[1])
        return True

    def close_all(self) -> None:
        with self._lock:
            entries = list(self._sessions.values())
            self._sessions.clear()
        for entry in entries:
            try:
                entry.driver.close()
            except Exception:
                pass


_global_browser_lock = threading.Lock()
_global_browser_manager: BrowserSessionManager | None = None


def get_browser_session_manager() -> BrowserSessionManager:
    """Return singleton SQLite-backed BrowserSessionManager."""
    global _global_browser_manager
    with _global_browser_lock:
        if _global_browser_manager is None:
            _global_browser_manager = BrowserSessionManager(persist=True)
        return _global_browser_manager


def reset_browser_session_manager() -> None:
    """Close and reset the singleton BrowserSessionManager (for tests)."""
    global _global_browser_manager
    with _global_browser_lock:
        if _global_browser_manager is not None:
            _global_browser_manager.close_all()
            _global_browser_manager = None
