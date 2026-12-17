"""Universal semantic element identity, ambiguity detection, stale-ref validation, and failure classification."""

from __future__ import annotations

import hashlib
import re
from typing import Any

from backend.browser.models import PageElementInfo, PageObservation

INTERACTIVE_ROLES = frozenset(
    {
        "button",
        "link",
        "textbox",
        "searchbox",
        "combobox",
        "menuitem",
        "menuitemcheckbox",
        "menuitemradio",
        "option",
        "tab",
        "checkbox",
        "radio",
        "switch",
        "spinbutton",
        "slider",
    }
)

TEXT_INPUT_ROLES = frozenset({"textbox", "searchbox", "combobox", "spinbutton"})

FAILURE_RECOVERY_HINTS: dict[str, str] = {
    "target_not_found": "Re-inspect the current page or scroll the main/product container to reveal the control, then target by accessible role, label, or container.",
    "ambiguous_target": "Multiple matching controls exist on the page. Scope the action using the 'container' parameter (card title, product name, dialog, or row text) or ask the user to clarify.",
    "stale_element_ref": "The cached element reference changed after a DOM update. Call browser_inspect to refresh element identities and re-resolve the target semantically.",
    "click_intercepted": "Another element, sticky header, modal, or floating overlay intercepted the click. Dismiss the overlay or scroll the element away from sticky bars before trying an alternative target.",
    "element_outside_viewport": "Scroll the target element or its enclosing scrollable container cleanly into view before interacting.",
    "wrong_scroll_container": "The scrolled container did not move. Inspect dialogs or nested overflow containers and pass a specific scrollable target container.",
    "input_resolution_failure": "Could not uniquely resolve an editable input field. Do not fall back to the first visible input; inspect the page and specify exact label, placeholder, or container.",
    "element_disabled": "The resolved control is currently disabled on the page. Fill prerequisite fields, select required options, or inspect why the button is disabled.",
    "page_loading_timeout": "The page did not finish updating in time. Use browser_wait or browser_inspect to check actual page readiness before acting.",
    "unexpected_navigation": "The page navigated unexpectedly away from the expected destination. Inspect the current URL and page content before continuing.",
    "no_expected_result": "The browser action ran, but the expected goal state change did not occur. Inspect the page to diagnose whether options/modals/validation prevented progress.",
    "unauthorized": "This Edge tab or browser session is not authorized. Ask the user to select and authorize the tab.",
    "security_gate": "Execution halted by a login wall, CAPTCHA, or BLACKOUT restriction. Hand off control to the user.",
}


def compute_element_fingerprint(
    *,
    role: str = "",
    tag: str = "",
    name: str = "",
    text: str = "",
    placeholder: str = "",
    element_id: str = "",
    test_id: str = "",
    container_text: str = "",
    href: str = "",
) -> str:
    """Compute a deterministic semantic fingerprint independent of DOM sibling index."""
    parts = [
        (role or "").strip().lower(),
        (tag or "").strip().lower(),
        re.sub(r"\s+", " ", (name or text or "").strip().lower())[:100],
        (placeholder or "").strip().lower()[:60],
        (element_id or "").strip()[:60],
        (test_id or "").strip()[:60],
        re.sub(r"\s+", " ", (container_text or "").strip().lower())[:90],
        (href or "").split("?", 1)[0].strip().lower()[:120],
    ]
    raw = "|".join(parts)
    return hashlib.sha256(raw.encode("utf-8", errors="ignore")).hexdigest()[:16]


def ensure_element_fingerprint(el: PageElementInfo) -> str:
    """Return existing fingerprint or compute it deterministically from PageElementInfo."""
    if el.fingerprint:
        return el.fingerprint
    fp = compute_element_fingerprint(
        role=el.role,
        tag=el.tag,
        name=el.name,
        text=el.text,
        placeholder=el.placeholder,
        element_id=el.element_id,
        test_id=el.test_id,
        container_text=el.container_text,
        href=el.href,
    )
    return fp


def is_element_ref(target: str) -> bool:
    clean = (target or "").strip().lower()
    return bool(clean.startswith("e") and len(clean) >= 2 and clean[1:].isdigit())


def parse_target_and_container(target: str, container: str = "") -> tuple[str, str]:
    raw_target = (target or "").strip()
    clean_container = (container or "").strip()
    if " >> " in raw_target and not clean_container:
        ctx_part, tgt_part = raw_target.split(" >> ", 1)
        return tgt_part.strip(), ctx_part.strip()
    return raw_target, clean_container


def is_same_semantic_element(cached: PageElementInfo, live: PageElementInfo) -> bool:
    """Verify whether a live element matches the previously observed semantic identity."""
    c_fp = ensure_element_fingerprint(cached)
    l_fp = ensure_element_fingerprint(live)
    if c_fp == l_fp:
        return True
    if cached.test_id and live.test_id and cached.test_id == live.test_id:
        return (cached.role or "").lower() == (live.role or "").lower()
    if cached.element_id and live.element_id and cached.element_id == live.element_id:
        return (cached.tag or "").lower() == (live.tag or "").lower()
    c_lbl = re.sub(r"\s+", " ", (cached.name or cached.text or cached.placeholder or "").strip().lower())
    l_lbl = re.sub(r"\s+", " ", (live.name or live.text or live.placeholder or "").strip().lower())
    c_ctx = re.sub(r"\s+", " ", (cached.container_text or "").strip().lower())[:70]
    l_ctx = re.sub(r"\s+", " ", (live.container_text or "").strip().lower())[:70]
    if c_lbl and l_lbl and c_lbl == l_lbl and (cached.role or "").lower() == (live.role or "").lower():
        if not c_ctx or not l_ctx or c_ctx == l_ctx:
            return True
    return False


def validate_element_reference(
    ref: str,
    prior_observation: PageObservation | None,
    live_observation: PageObservation | None,
    *,
    container: str = "",
) -> tuple[bool, PageElementInfo | None, str, str]:
    """
    Validate an `eN` ref before executing an action against live DOM elements.

    Returns ``(ok, matched_live_element, failure_category, error_message)``.
    Never allows a stale ref that shifted onto a different control to proceed silently.
    """
    clean_ref = (ref or "").strip().lower()
    if not is_element_ref(clean_ref):
        return True, None, "", ""

    prior_el = None
    if prior_observation is not None:
        for el in prior_observation.elements or []:
            if (el.ref or "").strip().lower() == clean_ref:
                prior_el = el
                break

    live_el_same_ref = None
    live_elements = list(live_observation.elements or []) if live_observation is not None else []
    for el in live_elements:
        if (el.ref or "").strip().lower() == clean_ref:
            live_el_same_ref = el
            break

    if prior_el is None:
        if live_el_same_ref is None:
            return (
                False,
                None,
                "stale_element_ref",
                f"Element reference '{ref}' is no longer present on the page (stale_element_ref). Call browser_inspect and re-target semantically.",
            )
        if container and container.lower() not in (live_el_same_ref.container_text or "").lower():
            return (
                False,
                None,
                "stale_element_ref",
                f"Element reference '{ref}' does not match container '{container}'. Call browser_inspect to re-target.",
            )
        return True, live_el_same_ref, "", ""

    if live_el_same_ref is not None and is_same_semantic_element(prior_el, live_el_same_ref):
        if container and container.lower() not in (live_el_same_ref.container_text or "").lower():
            return (
                False,
                None,
                "stale_element_ref",
                f"Element reference '{ref}' moved outside container '{container}'. Call browser_inspect to re-target.",
            )
        return True, live_el_same_ref, "", ""

    prior_desc = prior_el.name or prior_el.text or prior_el.placeholder or prior_el.role
    live_desc = (
        f"'{live_el_same_ref.name or live_el_same_ref.text or live_el_same_ref.role}'"
        if live_el_same_ref is not None
        else "missing"
    )
    return (
        False,
        None,
        "stale_element_ref",
        (
            f"Stale element reference '{ref}': previously referred to '{prior_desc}' "
            f"(container='{prior_el.container_text[:50]}') but DOM changed (now {live_desc}). "
            "Call browser_inspect to get fresh element identities."
        ),
    )


def resolve_target_candidates(
    elements: list[PageElementInfo],
    target: str,
    *,
    container: str = "",
    input_only: bool = False,
) -> tuple[PageElementInfo | None, str, str]:
    """
    Pure-Python semantic candidate validator matching exact Phase F3 priority.
    Detects disabled controls and ambiguous multi-card matches deterministically.
    Returns ``(best_element, failure_category, diagnostic_message)``.
    """
    clean, eff_container = parse_target_and_container(target, container)
    if not clean:
        return None, "target_not_found", "Target cannot be empty."

    low = clean.lower()
    ctx_low = eff_container.lower()
    pool = [
        el for el in elements
        if not input_only or (el.role or "").lower() in TEXT_INPUT_ROLES or (el.tag or "").lower() in ("input", "textarea")
    ]
    if eff_container:
        scoped = [el for el in pool if ctx_low in (el.container_text or "").lower()]
        pool = scoped

    if is_element_ref(clean):
        for el in pool:
            if (el.ref or "").strip().lower() == low:
                if el.disabled:
                    return el, "element_disabled", f"Element '{clean}' ({el.name or el.text}) is disabled."
                return el, "", ""
        return None, "stale_element_ref", f"Element reference '{clean}' not found in current observation."

    # Score by Phase F3 priority: 1) role+name/aria/label exact -> 2) placeholder -> 3) id/testid -> 4) substring interactive
    scored: list[tuple[int, PageElementInfo]] = []
    for el in pool:
        name = (el.name or "").strip().lower()
        text = (el.text or "").strip().lower()
        ph = (el.placeholder or "").strip().lower()
        eid = (el.element_id or "").strip().lower()
        tid = (el.test_id or "").strip().lower()
        if eid and (eid == low or f"#{eid}" == low):
            scored.append((100, el))
        elif tid and (tid == low or tid == low.strip("[]")):
            scored.append((98, el))
        elif name and name == low:
            scored.append((95, el))
        elif text and text == low:
            scored.append((90, el))
        elif ph and ph == low:
            scored.append((85, el))
        elif name and low in name:
            scored.append((70, el))
        elif text and low in text:
            scored.append((65, el))
        elif ph and low in ph:
            scored.append((60, el))

    if not scored:
        cat = "input_resolution_failure" if input_only else "target_not_found"
        return None, cat, f"No matching interactive element found for '{clean}'."

    top_score = max(s for s, _ in scored)
    top_matches = [el for s, el in scored if s == top_score]
    enabled_top = [el for el in top_matches if not el.disabled]
    if not enabled_top:
        first_dis = top_matches[0]
        return first_dis, "element_disabled", f"Target '{clean}' ({first_dis.name or first_dis.text}) is disabled."

    if len(enabled_top) > 1 and not eff_container:
        distinct_containers = {
            re.sub(r"\s+", " ", (el.container_text or "").strip()[:60])
            for el in enabled_top
            if (el.container_text or "").strip()
        }
        if len(distinct_containers) > 1 or len(enabled_top) > 1:
            preview = "; ".join(sorted(distinct_containers)[:3]) or f"{len(enabled_top)} matching controls"
            return (
                None,
                "ambiguous_target",
                f"Ambiguous target '{clean}': matched {len(enabled_top)} controls ({preview}). Specify 'container' to disambiguate.",
            )

    return enabled_top[0], "", ""


def classify_browser_failure(error_text: str | None, *, default_category: str = "no_expected_result") -> str:
    """Classify a browser error or failure message into a standard Phase F3 recovery category."""
    low = (error_text or "").strip().lower()
    if not low:
        return default_category
    if "stale_element_ref" in low or "stale element reference" in low:
        return "stale_element_ref"
    if "ambiguous_target" in low or "ambiguous" in low or "multiple matching" in low:
        return "ambiguous_target"
    if "element_disabled" in low or "disabled" in low:
        return "element_disabled"
    if "click_intercepted" in low or "intercept" in low or "obscured" in low or "overlay" in low or "element_from_point" in low:
        return "click_intercepted"
    if "element_outside_viewport" in low or "outside viewport" in low:
        return "element_outside_viewport"
    if "wrong_scroll_container" in low or "non-scrollable" in low or "did not move" in low:
        return "wrong_scroll_container"
    if "input_resolution_failure" in low or ("input" in low and ("not found" in low or "editable" in low)):
        return "input_resolution_failure"
    if "target_not_found" in low or "could not find" in low or "not found" in low:
        return "target_not_found"
    if "timeout" in low or "timed out" in low:
        return "page_loading_timeout"
    if "unexpected navigation" in low or "navigated away" in low:
        return "unexpected_navigation"
    if "not authorized" in low or "unauthorized" in low or "awaiting_authorization" in low:
        return "unauthorized"
    if "captcha" in low or "blackout" in low or "security gate" in low or "password" in low:
        return "security_gate"
    return default_category


def build_action_lifecycle(
    *,
    attempted: bool = True,
    executed: bool = False,
    expected_change_observed: bool = False,
    goal_achieved: bool = False,
) -> dict[str, Any]:
    """Explicitly separate requested -> attempted -> executed -> expected_change_observed -> goal_achieved."""
    if goal_achieved:
        stage = "goal_achieved"
    elif expected_change_observed:
        stage = "expected_change_observed"
    elif executed:
        stage = "executed"
    elif attempted:
        stage = "attempted"
    else:
        stage = "requested"
    return {
        "requested": True,
        "attempted": bool(attempted),
        "executed": bool(executed),
        "expected_change_observed": bool(expected_change_observed),
        "goal_achieved": bool(goal_achieved),
        "stage": stage,
    }
