"""Tool Validator for parameter type checking, allowlist enforcement, and path sandboxing."""

from __future__ import annotations

import os
import re
import urllib.parse
from pathlib import Path
from typing import Any

from backend.tools.tool_schema import ToolSchema


_TRANSACTIONAL_BROWSER_TOOLS = frozenset({
    "browser_open",
    "browser_type",
    "browser_click",
    "browser_select_result",
    "browser_select_option",
    "browser_confirm_submit",
    "open_website",
    "open_browser",
    "navigate_browser",
    "search_web",
    "research_web",
    "search_amazon",
})
_SEARCH_URL_QUERY_KEYS = ("query", "q", "k", "search", "keyword", "keywords", "term", "search_query")
_TERM_STOPWORDS = frozenset({
    "the", "a", "an", "for", "with", "and", "or", "in", "on", "of", "to", "from", "at",
    "order", "add", "buy", "get", "find", "search", "food", "dish", "item", "menu", "restaurant",
    "please", "now", "extra", "spicy", "mild", "hot", "veg", "vegetarian", "non",
})
_NON_SEARCH_FIELD_HINTS = (
    "address", "street", "flat", "door", "landmark", "pincode", "zip", "phone", "mobile",
    "email", "name", "otp", "cvv", "card", "coupon", "promo", "note", "instruction",
    "date", "time", "guest", "people", "party", "quantity", "qty",
)
_GENERIC_UI_ACTION_LABELS = frozenset({
    "add", "add to cart", "add item", "+", "-", "buy now", "checkout", "proceed to checkout",
    "view cart", "cart", "place order", "confirm", "confirm booking", "reserve", "book now",
    "continue", "proceed", "next", "apply", "search", "filters", "filter", "sort", "sort by",
    "restaurants", "dishes", "back", "go back", "close", "done", "ok", "save",
})
_NON_PRODUCT_UI_TOKENS = frozenset({
    "add", "cart", "buy", "now", "checkout", "proceed", "view", "place", "order", "confirm",
    "continue", "next", "apply", "search", "filter", "filters", "sort", "price", "low", "high",
    "rating", "ratings", "star", "stars", "review", "reviews", "delivery", "free", "prime",
    "size", "small", "medium", "large", "xl", "xxl", "color", "colour", "black", "white",
    "blue", "red", "green", "silver", "grey", "gray", "quantity", "qty", "pay", "upi", "cod",
    "card", "cash", "wallet", "address", "home", "work", "submit", "book", "reserve", "table",
    "remove", "delete", "update", "save", "close", "cancel", "back", "menu",
})


class ValidationResult:
    """Outcome of tool parameter validation."""

    def __init__(self, valid: bool, error: str | None = None) -> None:
        self.valid = valid
        self.error = error


class ToolValidator:
    """Validates tool arguments against their declared ToolSchema and workspace boundaries."""

    def __init__(self, workspace_dir: str | Path | None = None) -> None:
        if workspace_dir is None:
            workspace_dir = Path("data/workspace").resolve()
        else:
            workspace_dir = Path(workspace_dir).resolve()

        self.workspace_dir = workspace_dir
        self.workspace_dir.mkdir(parents=True, exist_ok=True)

    def validate(self, schema: ToolSchema, arguments: dict[str, Any]) -> ValidationResult:
        """Validates arguments against schema parameters and type constraints."""
        # 1. Required parameters check
        for param in schema.parameters:
            if param.required and param.name not in arguments:
                return ValidationResult(
                    valid=False,
                    error=f"Missing required parameter '{param.name}' for tool '{schema.name}'.",
                )

        # 2. Type & allowed values check
        for param in schema.parameters:
            if param.name not in arguments:
                continue

            val = arguments[param.name]

            # Allowed values check
            if param.allowed_values is not None:
                if val not in param.allowed_values and str(val) not in [
                    str(v) for v in param.allowed_values
                ]:
                    return ValidationResult(
                        valid=False,
                        error=(
                            f"Value '{val}' for parameter '{param.name}' is not in allowed list: "
                            f"{param.allowed_values}."
                        ),
                    )

            # Type check
            expected_type = param.type.lower()
            if expected_type == "string" and not isinstance(val, str):
                return ValidationResult(
                    valid=False,
                    error=f"Parameter '{param.name}' must be a string, got {type(val).__name__}.",
                )
            elif expected_type == "integer" and (
                not isinstance(val, int) or isinstance(val, bool)
            ):
                return ValidationResult(
                    valid=False,
                    error=f"Parameter '{param.name}' must be an integer, got {type(val).__name__}.",
                )
            elif expected_type == "number" and not isinstance(val, (int, float)):
                return ValidationResult(
                    valid=False,
                    error=f"Parameter '{param.name}' must be a number, got {type(val).__name__}.",
                )
            elif expected_type == "boolean" and not isinstance(val, bool):
                return ValidationResult(
                    valid=False,
                    error=f"Parameter '{param.name}' must be a boolean, got {type(val).__name__}.",
                )
            elif expected_type == "array" and not isinstance(val, list):
                return ValidationResult(
                    valid=False,
                    error=f"Parameter '{param.name}' must be a list, got {type(val).__name__}.",
                )
            elif expected_type == "object" and not isinstance(val, dict):
                return ValidationResult(
                    valid=False,
                    error=f"Parameter '{param.name}' must be a dict, got {type(val).__name__}.",
                )

        return ValidationResult(valid=True)

    def validate_path_in_workspace(self, path_str: str) -> tuple[bool, Path | None, str | None]:
        """Validates that a file/dir path resides strictly within the safe workspace directory."""
        try:
            raw_str = str(path_str or "").strip()
            if not raw_str or "\x00" in raw_str:
                return False, None, "Invalid empty or null-byte path."

            raw_path = Path(raw_str)
            ws_root = self.workspace_dir.resolve()
            candidate = raw_path if raw_path.is_absolute() else (ws_root / raw_path)

            # Reject symlinks / reparse escapes before and after resolution
            if candidate.is_symlink() or os.path.islink(candidate):
                return (
                    False,
                    None,
                    f"Access denied. Symbolic link '{path_str}' is not permitted inside workspace.",
                )

            resolved = candidate.resolve()

            # Check directory traversal / sandbox breakout cleanly using relative_to (no prefix collision)
            try:
                resolved.relative_to(ws_root)
            except ValueError:
                return (
                    False,
                    None,
                    f"Access denied. Path '{path_str}' is outside the safe workspace boundary.",
                )

            return True, resolved, None
        except Exception as e:
            return False, None, f"Invalid path syntax '{path_str}': {e}"

    @staticmethod
    def _extract_url_search_query(url_or_text: str) -> str:
        raw = (url_or_text or "").strip()
        if not raw:
            return ""
        try:
            parsed = urllib.parse.urlparse(raw)
            params = urllib.parse.parse_qs(parsed.query)
            for key in _SEARCH_URL_QUERY_KEYS:
                vals = params.get(key)
                if vals and str(vals[0]).strip():
                    return str(vals[0]).strip()
            path_low = (parsed.path or "").lower()
            if "/search/" in path_low:
                tail = parsed.path.split("/search/", 1)[-1].strip("/")
                return urllib.parse.unquote_plus(tail.split("/")[0]).strip()
        except Exception:
            pass
        return ""

    @staticmethod
    def _term_matches_confirmed(candidate: str, confirmed_phrases: list[str]) -> bool:
        clean_cand = re.sub(r"\s+", " ", (candidate or "").strip().lower())
        if not clean_cand or clean_cand in _GENERIC_UI_ACTION_LABELS:
            return True
        cand_tokens = {
            tok
            for tok in re.findall(r"[a-z0-9]+", clean_cand)
            if tok not in _TERM_STOPWORDS and len(tok) >= 2
        }
        if not cand_tokens:
            return True
        for phrase in confirmed_phrases:
            clean_p = re.sub(r"\s+", " ", (phrase or "").strip().lower())
            if not clean_p:
                continue
            if clean_p in clean_cand or clean_cand in clean_p:
                return True
            p_tokens = {
                tok
                for tok in re.findall(r"[a-z0-9]+", clean_p)
                if tok not in _TERM_STOPWORDS and len(tok) >= 2
            }
            if p_tokens and (p_tokens.issubset(cand_tokens) or cand_tokens.issubset(p_tokens) or bool(p_tokens & cand_tokens)):
                return True
        return False

    def validate_path_safe(
        self, path_str: str, allow_known_folders: bool = True
    ) -> tuple[bool, Path | None, str | None]:
        """Validates a path ensuring it is safe, resolving known folders (Desktop, Documents, etc.) when allowed."""
        from backend.tools.path_resolver import (
            get_known_folder,
            is_safe_path,
            resolve_known_folder_path,
        )

        try:
            if not allow_known_folders:
                return self.validate_path_in_workspace(path_str)

            resolved = resolve_known_folder_path(
                path_str, default_to_workspace=True, workspace_dir=self.workspace_dir
            )

            # Check directory traversal breakout out of workspace
            if ".." in Path(path_str).parts and not str(resolved).lower().startswith(str(self.workspace_dir).lower()):
                return (
                    False,
                    None,
                    f"Access denied. Path '{path_str}' is outside the safe workspace boundary.",
                )

            # Check system directory / root restrictions
            safe, err = is_safe_path(resolved)
            if not safe:
                return False, None, err

            # Check that resolved path is inside workspace OR inside user home/known folders
            home = Path.home().resolve()
            is_in_ws = str(resolved).lower().startswith(str(self.workspace_dir).lower())
            is_in_home = str(resolved).lower().startswith(str(home).lower())

            # Also check OneDrive or user shell folders if on Windows
            desktop = get_known_folder("desktop")
            docs = get_known_folder("documents")
            downloads = get_known_folder("downloads")
            is_in_known = (
                str(resolved).lower().startswith(str(desktop).lower())
                or str(resolved).lower().startswith(str(docs).lower())
                or str(resolved).lower().startswith(str(downloads).lower())
            )

            if not (is_in_ws or is_in_home or is_in_known):
                return (
                    False,
                    None,
                    f"Access denied. Path '{path_str}' is outside permitted user and workspace directories.",
                )

            return True, resolved, None
        except Exception as e:
            return False, None, f"Invalid path syntax '{path_str}': {e}"

    @staticmethod
    def _extract_url_search_query(url_or_text: str) -> str:
        raw = (url_or_text or "").strip()
        if not raw:
            return ""
        try:
            parsed = urllib.parse.urlparse(raw)
            params = urllib.parse.parse_qs(parsed.query)
            for key in _SEARCH_URL_QUERY_KEYS:
                vals = params.get(key)
                if vals and str(vals[0]).strip():
                    return str(vals[0]).strip()
            path_low = (parsed.path or "").lower()
            if "/search/" in path_low:
                tail = parsed.path.split("/search/", 1)[-1].strip("/")
                return urllib.parse.unquote_plus(tail.split("/")[0]).strip()
        except Exception:
            pass
        return ""

    @staticmethod
    def _term_matches_confirmed(candidate: str, confirmed_phrases: list[str]) -> bool:
        clean_cand = re.sub(r"\s+", " ", (candidate or "").strip().lower())
        if not clean_cand or clean_cand in _GENERIC_UI_ACTION_LABELS:
            return True
        cand_tokens = {
            tok
            for tok in re.findall(r"[a-z0-9]+", clean_cand)
            if tok not in _TERM_STOPWORDS and len(tok) >= 2
        }
        if not cand_tokens:
            return True
        for phrase in confirmed_phrases:
            clean_p = re.sub(r"\s+", " ", (phrase or "").strip().lower())
            if not clean_p:
                continue
            if clean_p in clean_cand or clean_cand in clean_p:
                return True
            p_tokens = {
                tok
                for tok in re.findall(r"[a-z0-9]+", clean_p)
                if tok not in _TERM_STOPWORDS and len(tok) >= 2
            }
            if p_tokens and (p_tokens.issubset(cand_tokens) or cand_tokens.issubset(p_tokens) or bool(p_tokens & cand_tokens)):
                return True
        return False

    def validate_transactional_context(self, schema: ToolSchema, arguments: dict[str, Any]) -> ValidationResult:
        """Enforce deterministic preference provenance before executing transactional browser tools."""
        if schema.name not in _TRANSACTIONAL_BROWSER_TOOLS:
            return ValidationResult(valid=True)

        from backend.ai.routing import _CONCRETE_FOOD_RE, build_transactional_context
        from backend.ai.types import TransactionalContext
        from backend.tools.execution_context import ExecutionContext

        sid = ExecutionContext.get_current_session_id() or "default"
        exec_ctx = ExecutionContext.for_session(sid)
        owner_id = str(exec_ctx.get_metadata("owner_id") or "local")

        tx_ctx: TransactionalContext | None = None
        tx_raw = exec_ctx.get_metadata("transactional_context")
        if isinstance(tx_raw, dict) and tx_raw:
            try:
                tx_ctx = TransactionalContext(**tx_raw)
            except Exception:
                tx_ctx = None

        b_mgr = None
        b_state = None
        try:
            from backend.browser.session_manager import get_browser_session_manager

            b_mgr = get_browser_session_manager()
            b_state = b_mgr.get_state(session_id=sid, owner_id=owner_id)
        except Exception:
            b_mgr = None
            b_state = None

        if tx_ctx is None and b_state is not None:
            b_tx_raw = (b_state.domain_context or {}).get("transactional_context")
            if isinstance(b_tx_raw, dict) and b_tx_raw:
                try:
                    tx_ctx = TransactionalContext(**b_tx_raw)
                except Exception:
                    tx_ctx = None
            elif b_state.original_goal and not b_state.original_goal.lower().startswith(("open ", "interact with ")):
                inferred_tx, _ = build_transactional_context(b_state.original_goal)
                if inferred_tx.workflow_type != "none":
                    if b_state.requested_items:
                        for it in b_state.requested_items:
                            if it and it not in inferred_tx.confirmed_terms:
                                inferred_tx.confirmed_terms.append(it)
                        if inferred_tx.workflow_type in ("food_ordering", "ecommerce_shopping"):
                            inferred_tx.missing_slots = []
                            inferred_tx.has_sufficient_details = True
                    tx_ctx = inferred_tx

        if tx_ctx is None or tx_ctx.workflow_type == "none":
            return ValidationResult(valid=True)

        confirmed_phrases: list[str] = [p for p in tx_ctx.confirmed_terms if str(p).strip()]
        for slot in tx_ctx.slots.values():
            if slot.confirmed and slot.value and slot.value not in confirmed_phrases:
                confirmed_phrases.append(slot.value)
        if b_state is not None and b_state.requested_items:
            for item in b_state.requested_items:
                if item and item not in confirmed_phrases:
                    confirmed_phrases.append(item)

        # 1. Missing essential transactional preferences -> block searching, clicking items, typing dishes, submitting
        if not tx_ctx.has_sufficient_details or tx_ctx.missing_slots:
            missing_desc = ", ".join(tx_ctx.missing_slots or ["required preferences"])
            return ValidationResult(
                valid=False,
                error=(
                    f"Blocked '{schema.name}' during {tx_ctx.workflow_type}: "
                    f"missing confirmed user preferences ({missing_desc}). Ask the user first."
                ),
            )

        # 2. Details exist -> verify transactional arguments do not substitute an unconfirmed dish/product
        if schema.name == "browser_type":
            target_low = str(arguments.get("target") or "").strip().lower()
            text_val = str(arguments.get("text") or "").strip()
            text_low = text_val.lower()
            is_numeric_only = bool(re.fullmatch(r"[\d\s+\-().]+", text_val))
            is_non_search_field = any(h in target_low for h in _NON_SEARCH_FIELD_HINTS) and not any(
                s in target_low for s in ("search", "query", "find", "dish", "food", "product", "item", "restaurant")
            )
            if (
                text_val
                and not is_numeric_only
                and not is_non_search_field
                and tx_ctx.workflow_type in ("food_ordering", "ecommerce_shopping")
                and confirmed_phrases
                and not self._term_matches_confirmed(text_low, confirmed_phrases)
            ):
                return ValidationResult(
                    valid=False,
                    error=(
                        f"Blocked unconfirmed search/input '{text_val}' in '{schema.name}': "
                        f"only user-confirmed terms {confirmed_phrases} are authorized."
                    ),
                )

        elif schema.name in ("browser_open", "open_website", "open_browser", "navigate_browser"):
            query_val = str(arguments.get("query") or arguments.get("video_title") or "").strip()
            if not query_val and arguments.get("url"):
                query_val = self._extract_url_search_query(str(arguments.get("url") or ""))
            # Ignore generic/noisy voice filler tokens (e.g. 'by new one') when checking search URLs
            meaningful_confirmed = [
                p for p in confirmed_phrases
                if any(
                    tok not in _TERM_STOPWORDS
                    and tok not in {"by", "buy", "new", "one", "item", "items", "product", "products", "thing"}
                    and len(tok) >= 3
                    for tok in re.findall(r"[a-z0-9]+", str(p).lower())
                )
            ]
            if (
                query_val
                and tx_ctx.workflow_type in ("food_ordering", "ecommerce_shopping")
                and meaningful_confirmed
                and not self._term_matches_confirmed(query_val, meaningful_confirmed)
            ):
                return ValidationResult(
                    valid=False,
                    error=(
                        f"Blocked unconfirmed query '{query_val}' via '{schema.name}': "
                        f"only user-confirmed terms {meaningful_confirmed} are authorized."
                    ),
                )

        elif schema.name in ("search_amazon", "search_web", "research_web"):
            # Read-only search tools allow clean LLM-extracted product/research keywords
            # even when voice transcripts paraphrase (e.g. 'by new one' -> 'men sandals').
            pass

        elif schema.name in ("browser_click", "browser_select_result", "browser_confirm_submit"):
            check_parts: list[tuple[str, bool]] = []
            for field_name in ("target", "container", "reference", "summary"):
                raw_v = str(arguments.get(field_name) or "").strip()
                if raw_v:
                    check_parts.append((raw_v, field_name in ("container", "reference")))

            for part, is_card_field in check_parts:
                part_low = re.sub(r"\s+", " ", part.lower()).strip()
                if part_low in _GENERIC_UI_ACTION_LABELS:
                    continue
                resolved_from_ref = False
                if re.fullmatch(r"e\d+", part_low):
                    if b_mgr is not None:
                        el = b_mgr.resolve_element_ref(part, session_id=sid, owner_id=owner_id)
                        if el is not None:
                            resolved = " ".join(
                                p for p in (el.name, el.text, getattr(el, "container_text", "")) if p
                            ).strip()
                            if resolved:
                                part = resolved
                                part_low = re.sub(r"\s+", " ", resolved.lower()).strip()
                                resolved_from_ref = True
                            else:
                                continue
                        else:
                            continue
                    else:
                        continue
                if ">>" in part:
                    part = part.split(">>", 1)[0].strip()
                    part_low = part.lower()
                    is_card_field = True
                if (
                    tx_ctx.workflow_type == "food_ordering"
                    and _CONCRETE_FOOD_RE.search(part_low)
                    and confirmed_phrases
                    and not self._term_matches_confirmed(part_low, confirmed_phrases)
                ):
                    return ValidationResult(
                        valid=False,
                        error=(
                            f"Blocked unconfirmed food item '{part}' in '{schema.name}': "
                            f"conflicts with confirmed preferences {confirmed_phrases}."
                        ),
                    )
                if (
                    tx_ctx.workflow_type == "ecommerce_shopping"
                    and confirmed_phrases
                    and (schema.name == "browser_select_result" or is_card_field or resolved_from_ref)
                ):
                    part_words = {
                        w for w in re.findall(r"[a-z0-9]+", part_low)
                        if len(w) > 2 and w not in _TERM_STOPWORDS and w not in _NON_PRODUCT_UI_TOKENS and not w.isdigit()
                    }
                    # Only block when candidate contains multiple non-UI product identity tokens with zero overlap
                    if len(part_words) >= 2 and not self._term_matches_confirmed(part_low, confirmed_phrases):
                        return ValidationResult(
                            valid=False,
                            error=(
                                f"Blocked unconfirmed product '{part}' in '{schema.name}': "
                                f"conflicts with confirmed preferences {confirmed_phrases}."
                            ),
                        )

        return ValidationResult(valid=True)
