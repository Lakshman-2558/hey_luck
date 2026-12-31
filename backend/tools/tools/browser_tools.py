"""Built-in Browser Tools for web opening, web search, YouTube playback, and browser navigation."""

from __future__ import annotations

import logging
import re
import urllib.parse
import urllib.request
import webbrowser

from backend.tools.tool_schema import (
    PermissionLevel,
    ToolParameter,
    ToolResult,
    ToolSchema,
)

logger = logging.getLogger(__name__)

ALLOWED_SCHEMES = ("http", "https")


def _try_route_via_authorized_browser(url: str, *, tool_name: str) -> ToolResult | None:
    """
    Route legacy browser handlers through the authorized primary Edge session whenever:
    - an active BrowserSessionManager entry exists for this owner/session,
    - the Edge Companion Extension is connected for this owner, or
    - execution is inside an active conversation ExecutionContext session.

    Returns None ONLY when invoked standalone outside any browser/chat session (preserving legacy unit tests).
    """
    try:
        from backend.browser.extension_bridge import get_edge_extension_bridge
        from backend.browser.models import BrowserConnectionState
        from backend.browser.session_manager import get_browser_session_manager
        from backend.tools.execution_context import ExecutionContext
        from backend.tools.tools.persistent_browser_tools import browser_open_handler

        active_sid = ExecutionContext.get_current_session_id()
        sid = active_sid or "default"
        ctx = ExecutionContext.get_instance(sid)
        owner_id = str(ctx.get_metadata("owner_id") or "local")

        mgr = get_browser_session_manager()
        if active_sid is not None:
            entry = mgr.get_entry(session_id=sid, owner_id=owner_id)
        else:
            with mgr._lock:
                entry = mgr._sessions.get(mgr._key(sid, owner_id))
        ext_connected = get_edge_extension_bridge().is_extension_connected(owner_id=owner_id)
        has_active_browser_entry = bool(
            entry is not None
            and (
                entry.state.browser_authorized
                or entry.state.connection_state != BrowserConnectionState.DISCONNECTED
                or entry.driver.is_connected()
            )
        )

        if not has_active_browser_entry and not ext_connected and active_sid is None:
            return None

        res = browser_open_handler(url=url)
        meta = dict(res.metadata or {})
        meta.setdefault("url", url)
        meta["routed_via"] = "persistent_browser"
        return ToolResult(
            success=res.success,
            tool_name=tool_name,
            result=res.result,
            error=res.error,
            verified=res.verified,
            metadata=meta,
        )
    except Exception as exc:
        logger.debug("Authorized browser routing check failed (%s): %s", tool_name, exc)
        return None


def open_website_handler(url: str) -> ToolResult:
    """Safely opens a website in the authorized primary browser (or OS default outside sessions)."""
    cleaned = url.strip()
    parsed = urllib.parse.urlparse(cleaned)

    if parsed.scheme and parsed.scheme not in ALLOWED_SCHEMES:
        return ToolResult(
            success=False,
            tool_name="open_website",
            error=f"Blocked invalid or unsafe URL protocol '{parsed.scheme}'. Only http/https permitted.",
            verified=False,
        )

    if not parsed.scheme:
        cleaned = "https://" + cleaned
        parsed = urllib.parse.urlparse(cleaned)

    if parsed.scheme not in ALLOWED_SCHEMES:
        return ToolResult(
            success=False,
            tool_name="open_website",
            error=f"Blocked invalid or unsafe URL protocol '{parsed.scheme}'. Only http/https permitted.",
            verified=False,
        )

    routed = _try_route_via_authorized_browser(cleaned, tool_name="open_website")
    if routed is not None:
        return routed

    try:
        opened = webbrowser.open(cleaned)
        return ToolResult(
            success=opened,
            tool_name="open_website",
            result=f"Opened website: {cleaned}",
            verified=opened,
            metadata={"url": cleaned},
        )
    except Exception as e:
        return ToolResult(
            success=False,
            tool_name="open_website",
            error=f"Failed to open website '{cleaned}': {e}",
            verified=False,
        )


def search_web_handler(query: str) -> ToolResult:
    """Searches the web using the authorized primary browser when a session is active."""
    cleaned = query.strip()
    if not cleaned:
        return ToolResult(
            success=False,
            tool_name="search_web",
            error="Search query cannot be empty.",
            verified=False,
        )

    encoded_query = urllib.parse.quote_plus(cleaned)
    search_url = f"https://www.google.com/search?q={encoded_query}"

    routed = _try_route_via_authorized_browser(search_url, tool_name="search_web")
    if routed is not None:
        return routed

    try:
        opened = webbrowser.open(search_url)
        return ToolResult(
            success=opened,
            tool_name="search_web",
            result=f"Opened web search for '{cleaned}'",
            verified=opened,
            metadata={"search_url": search_url},
        )
    except Exception as e:
        return ToolResult(
            success=False,
            tool_name="search_web",
            error=f"Failed to execute web search: {e}",
            verified=False,
        )


def open_browser_handler(url: str = "https://www.google.com") -> ToolResult:
    """Opens default web browser window to a target URL or homepage."""
    target_url = url.strip() or "https://www.google.com"
    return open_website_handler(target_url)


def navigate_browser_handler(url: str) -> ToolResult:
    """Navigates web browser to a target URL."""
    return open_website_handler(url)


def resolve_youtube_video_id(query: str) -> str | None:
    """Searches YouTube and extracts the top video ID for direct playback."""
    try:
        encoded = urllib.parse.quote_plus(query)
        search_url = f"https://www.youtube.com/results?search_query={encoded}"
        req = urllib.request.Request(
            search_url,
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
        )
        with urllib.request.urlopen(req, timeout=4.0) as resp:
            html = resp.read().decode("utf-8", errors="ignore")
            matches = re.findall(r"/watch\?v=([a-zA-Z0-9_-]{11})", html)
            if matches:
                return matches[0]
            matches_vid = re.findall(r'"videoId":"([a-zA-Z0-9_-]{11})"', html)
            if matches_vid:
                return matches_vid[0]
    except Exception as exc:
        logger.debug("[YOUTUBE] Failed to resolve video ID for '%s': %s", query, exc)
    return None


def search_youtube_and_play_handler(video_title: str = "", query: str = "") -> ToolResult:
    """Searches YouTube, resolves direct watch URL, launches playback, sends play action, and tracks verification lifecycle."""
    cleaned = (video_title or query).strip()
    if not cleaned:
        return ToolResult(
            success=False,
            tool_name="search_youtube_and_play",
            error="Video title query cannot be empty.",
            verified=False,
        )

    # 1. State: searched
    video_id = resolve_youtube_video_id(cleaned)
    from backend.tools.execution_context import ExecutionContext
    ctx = ExecutionContext.get_instance()
    if video_id:
        ctx.set_youtube_video_id(video_id)
        play_url = f"https://www.youtube.com/watch?v={video_id}&autoplay=1"
    else:
        encoded_query = urllib.parse.quote_plus(cleaned)
        play_url = f"https://www.youtube.com/results?search_query={encoded_query}"
    ctx.set_current_url(play_url)
    state_searched = True

    # 2. State: video_opened
    try:
        opened = webbrowser.open(play_url)
        if not opened:
            return ToolResult(
                success=False,
                tool_name="search_youtube_and_play",
                error=f"Failed to open browser for YouTube playback '{cleaned}'.",
                verified=False,
                metadata={"state": "search_failed_to_open", "searched": state_searched, "video_opened": False},
            )
        state_video_opened = True

        # 3. State: play_action_sent (focus player window and dispatch play action)
        play_action_sent = False
        browser_win_title = ""
        try:
            import pygetwindow as gw
            import time
            for _ in range(15):
                browser_wins = [
                    w for w in gw.getAllWindows()
                    if any(b in w.title.lower() for b in ("youtube", "chrome", "edge", "firefox", "browser"))
                ]
                if browser_wins:
                    win = browser_wins[0]
                    browser_win_title = getattr(win, "title", "")
                    if getattr(win, "isMinimized", False):
                        win.restore()
                    win.activate()
                    ctx.set_browser_window(browser_win_title)
                    break
                time.sleep(0.04)

            # Perform the real play action in the focused player
            import pyautogui
            time.sleep(0.05)
            pyautogui.press("k")
            play_action_sent = True
        except Exception as win_err:
            logger.debug("[YOUTUBE] Player focus/keystroke notice: %s", win_err)

        # 4. State: playback_verified using TaskVerifier
        # Strict rule: browser focus, window title, URL, or video ID alone are NOT playback verification.
        # An observable audio session or explicit player state signal must be confirmed.
        from backend.tools.task_verifier import TaskVerifier
        v_res = TaskVerifier.verify_youtube_state(
            video_title_or_query=cleaned,
            require_playback=True,
            action="search_youtube_and_play",
        )
        meta = v_res.to_dict()
        meta.update({
            "url": play_url,
            "video_id": video_id,
            "query": cleaned,
            "searched": state_searched,
            "video_opened": state_video_opened,
            "play_action_sent": play_action_sent,
            "playback_verified": v_res.verified,
            "status": "playback_verified" if v_res.verified else "opened but playback not verified",
        })

        if v_res.verified:
            return ToolResult(
                success=True,
                tool_name="search_youtube_and_play",
                result=f"Playing YouTube video for '{cleaned}' (playback verified).",
                verified=True,
                metadata=meta,
            )
        else:
            return ToolResult(
                success=True,
                tool_name="search_youtube_and_play",
                result=f"Opened YouTube video for '{cleaned}' (opened but playback not verified).",
                verified=False,
                metadata=meta,
            )
    except Exception as exc:
        return ToolResult(
            success=False,
            tool_name="search_youtube_and_play",
            error=f"Failed to play YouTube video for '{cleaned}': {exc}",
            verified=False,
        )


def open_google_maps_directions_handler(
    destination: str,
    origin: str | None = "Current Location",
    travel_mode: str = "driving",
    start_navigation: bool = False,
) -> ToolResult:
    """Opens Google Maps with route directions from origin to destination, starting live navigation only if explicitly requested."""
    dest_clean = (destination or "").strip()
    if not dest_clean:
        return ToolResult(
            success=False,
            tool_name="open_google_maps_directions",
            error="Destination cannot be empty for Google Maps navigation.",
            verified=False,
        )

    orig_clean = (origin or "").strip() or "Current Location"
    encoded_dest = urllib.parse.quote_plus(dest_clean)

    # If start_navigation is True, append navigation intent; otherwise show directions overview
    if orig_clean.lower() in ("current location", "your location", "here", "my location"):
        maps_url = f"https://www.google.com/maps/dir/Current+Location/{encoded_dest}"
        if start_navigation:
            maps_url += "?entry=ttu&dir_action=navigate"
    else:
        encoded_orig = urllib.parse.quote_plus(orig_clean)
        nav_suffix = "&dir_action=navigate" if start_navigation else ""
        maps_url = f"https://www.google.com/maps/dir/?api=1&origin={encoded_orig}&destination={encoded_dest}&travelmode={travel_mode}{nav_suffix}"

    try:
        opened = webbrowser.open(maps_url)

        from backend.tools.task_verifier import TaskVerifier
        v_res = TaskVerifier.verify_maps_directions(
            destination=dest_clean,
            origin=orig_clean,
            start_navigation=start_navigation,
            action="open_google_maps_directions",
        )
        meta = v_res.to_dict()
        meta.update({
            "url": maps_url,
            "destination": dest_clean,
            "origin": orig_clean,
            "browser_opened": opened,
            "maps_window_active": v_res.verified,
            "route_verified": False,
            "navigation_started": start_navigation,
            "status": "executed but not verified",
        })

        nav_desc = "live navigation" if start_navigation else "route directions"
        if opened:
            return ToolResult(
                success=True,
                tool_name="open_google_maps_directions",
                result=f"Opened Google Maps {nav_desc} from '{orig_clean}' to '{dest_clean}' (executed but not verified).",
                verified=False,
                metadata=meta,
            )
        else:
            return ToolResult(
                success=False,
                tool_name="open_google_maps_directions",
                error=f"Failed to open Google Maps navigation to '{dest_clean}'.",
                verified=False,
            )
    except Exception as exc:
        return ToolResult(
            success=False,
            tool_name="open_google_maps_directions",
            error=f"Failed to open Google Maps directions to '{dest_clean}': {exc}",
            verified=False,
        )


_GENERIC_AMAZON_QUERIES = frozenset({
    "product", "products", "item", "items", "thing", "things",
    "this", "that", "it", "one", "something", "anything", "object", "stuff",
    "this product", "that product", "this item", "that item", "my product",
    "product in hand", "product in my hand", "product in and", "item in hand",
})


def search_amazon_handler(query: str, domain: str = "amazon.in") -> ToolResult:
    """Searches Amazon for a product or gadget directly, bypassing external search engines."""
    cleaned = (query or "").strip()
    if not cleaned:
        return ToolResult(
            success=False,
            tool_name="search_amazon",
            error="Product query cannot be empty for Amazon search.",
            verified=False,
        )
    normalized_q = re.sub(r"\s+", " ", cleaned.lower()).strip(" .!?,:;'\"")
    if normalized_q in _GENERIC_AMAZON_QUERIES:
        return ToolResult(
            success=False,
            tool_name="search_amazon",
            error="Refused generic placeholder Amazon search query. Identify the exact product name (e.g. from the camera observation) or ask the user: 'What would you like me to search for on Amazon?'",
            verified=False,
        )

    dom = (domain or "").strip() or "amazon.in"
    encoded_q = urllib.parse.quote_plus(cleaned)
    amazon_url = f"https://www.{dom}/s?k={encoded_q}"

    routed = _try_route_via_authorized_browser(amazon_url, tool_name="search_amazon")
    if routed is not None:
        return routed

    try:
        opened = webbrowser.open(amazon_url)

        from backend.tools.task_verifier import TaskVerifier
        v_res = TaskVerifier.verify_amazon_search(
            query=cleaned,
            domain=dom,
            action="search_amazon",
        )
        meta = v_res.to_dict()
        meta.update({"url": amazon_url, "query": cleaned, "domain": dom})

        if opened and v_res.verified:
            return ToolResult(
                success=True,
                tool_name="search_amazon",
                result=f"Searched Amazon for '{cleaned}' (results page opened and verified).",
                verified=True,
                metadata=meta,
            )
        elif opened:
            return ToolResult(
                success=True,
                tool_name="search_amazon",
                result=f"Dispatched Amazon search for '{cleaned}', but browser window could not be confirmed directly (executed but not verified).",
                verified=False,
                metadata=meta,
            )
        else:
            return ToolResult(
                success=False,
                tool_name="search_amazon",
                error=f"Failed to open browser for Amazon search '{cleaned}'.",
                verified=False,
            )
    except Exception as exc:
        return ToolResult(
            success=False,
            tool_name="search_amazon",
            error=f"Failed to search Amazon for '{cleaned}': {exc}",
            verified=False,
        )


def research_web_handler(query: str, max_results: int = 5) -> ToolResult:
    """Fetch lightweight web research snippets over HTTPS without launching a browser window."""
    import html as html_lib
    import json as json_lib
    import re
    import urllib.request

    cleaned = (query or "").strip()
    if not cleaned:
        return ToolResult(
            success=False,
            tool_name="research_web",
            error="Research query cannot be empty.",
            verified=False,
        )

    limit = max(1, min(8, int(max_results or 5)))
    encoded = urllib.parse.quote_plus(cleaned)
    snippets: list[str] = []

    try:
        api_url = f"https://api.duckduckgo.com/?q={encoded}&format=json&no_html=1&skip_disambig=1"
        req = urllib.request.Request(api_url, headers={"User-Agent": "HeyLuckAssistant/1.0"})
        with urllib.request.urlopen(req, timeout=5.0) as resp:
            payload = json_lib.loads(resp.read().decode("utf-8", errors="ignore"))

        abstract = (payload.get("AbstractText") or "").strip()
        abstract_url = (payload.get("AbstractURL") or "").strip()
        if abstract:
            snippets.append(f"Summary ({abstract_url}): {abstract}" if abstract_url else abstract)

        for item in payload.get("RelatedTopics") or []:
            if isinstance(item, dict) and item.get("Text"):
                snippets.append(item["Text"].strip())
            elif isinstance(item, dict) and isinstance(item.get("Topics"), list):
                for sub in item["Topics"]:
                    if isinstance(sub, dict) and sub.get("Text"):
                        snippets.append(sub["Text"].strip())
            if len(snippets) >= limit:
                break

        if not snippets:
            html_url = f"https://html.duckduckgo.com/html/?q={encoded}"
            req_html = urllib.request.Request(html_url, headers={"User-Agent": "HeyLuckAssistant/1.0"})
            with urllib.request.urlopen(req_html, timeout=5.0) as resp_html:
                raw_html = resp_html.read().decode("utf-8", errors="ignore")
            raw_snips = re.findall(
                r'class="result__snippet"[^>]*>(.*?)</(?:a|div|span)>',
                raw_html,
                flags=re.IGNORECASE | re.DOTALL,
            )
            for s in raw_snips[:limit]:
                text = re.sub(r"<[^>]+>", " ", s)
                text = html_lib.unescape(re.sub(r"\s+", " ", text)).strip()
                if text:
                    snippets.append(text)
    except Exception as exc:
        return ToolResult(
            success=False,
            tool_name="research_web",
            error=f"Web research lookup failed for '{cleaned}': {exc}",
            verified=False,
        )

    if not snippets:
        return ToolResult(
            success=False,
            tool_name="research_web",
            error=f"No verifiable web research results returned for '{cleaned}'.",
            verified=False,
        )

    summary_text = "\n".join(f"- {s}" for s in snippets[:limit])[:2000]
    return ToolResult(
        success=True,
        tool_name="research_web",
        result=summary_text,
        verified=True,
        metadata={"query": cleaned, "result_count": min(len(snippets), limit)},
    )


# --- Tool Schemas ---

OPEN_WEBSITE_SCHEMA = ToolSchema(
    name="open_website",
    description="Open a website URL in the authorized browser session (deprecated for interactive automation; prefer browser_open)",
    permission_level=PermissionLevel.LOW_RISK,
    parameters=[
        ToolParameter(
            name="url",
            type="string",
            description="URL to open (e.g. 'https://github.com')",
            required=True,
        )
    ],
)

SEARCH_WEB_SCHEMA = ToolSchema(
    name="search_web",
    description="Search the web for a query using search engine (routes via authorized browser when connected; prefer browser_open)",
    permission_level=PermissionLevel.LOW_RISK,
    parameters=[
        ToolParameter(
            name="query",
            type="string",
            description="Query string to search for",
            required=True,
        )
    ],
)

RESEARCH_WEB_SCHEMA = ToolSchema(
    name="research_web",
    description="Look up factual web research summaries and snippets for a topic and return them for synthesis",
    permission_level=PermissionLevel.LOW_RISK,
    parameters=[
        ToolParameter(
            name="query",
            type="string",
            description="Research topic or search query",
            required=True,
        ),
        ToolParameter(
            name="max_results",
            type="integer",
            description="Maximum number of summary snippets to retrieve (default: 5)",
            required=False,
            default=5,
        ),
    ],
)

OPEN_BROWSER_SCHEMA = ToolSchema(
    name="open_browser",
    description="Open a web browser window to a target URL or homepage (deprecated; prefer browser_open)",
    permission_level=PermissionLevel.LOW_RISK,
    parameters=[
        ToolParameter(
            name="url",
            type="string",
            description="Target URL (default: https://www.google.com)",
            required=False,
            default="https://www.google.com",
        )
    ],
)

NAVIGATE_BROWSER_SCHEMA = ToolSchema(
    name="navigate_browser",
    description="Navigate the authorized browser to a target URL (deprecated; prefer browser_open)",
    permission_level=PermissionLevel.LOW_RISK,
    parameters=[
        ToolParameter(
            name="url",
            type="string",
            description="Target URL to navigate to",
            required=True,
        )
    ],
)

SEARCH_YOUTUBE_AND_PLAY_SCHEMA = ToolSchema(
    name="search_youtube_and_play",
    description="Search YouTube for a video and open the video playback directly in the browser",
    permission_level=PermissionLevel.LOW_RISK,
    parameters=[
        ToolParameter(
            name="video_title",
            type="string",
            description="Name or keywords of the YouTube video to search for and play",
            required=False,
            default="",
        ),
        ToolParameter(
            name="query",
            type="string",
            description="Query or title keywords of the YouTube video",
            required=False,
            default="",
        ),
    ],
)

OPEN_GOOGLE_MAPS_DIRECTIONS_SCHEMA = ToolSchema(
    name="open_google_maps_directions",
    description="Open Google Maps directions with origin (defaults to Current Location) and destination",
    permission_level=PermissionLevel.LOW_RISK,
    parameters=[
        ToolParameter(
            name="destination",
            type="string",
            description="Destination place, city, or address (e.g. 'Vijayawada', 'Hyderabad airport')",
            required=True,
        ),
        ToolParameter(
            name="origin",
            type="string",
            description="Starting location (default: 'Current Location')",
            required=False,
            default="Current Location",
        ),
        ToolParameter(
            name="travel_mode",
            type="string",
            description="Travel mode: 'driving', 'transit', 'walking', or 'bicycling' (default: 'driving')",
            required=False,
            default="driving",
        ),
        ToolParameter(
            name="start_navigation",
            type="boolean",
            description="Set True only if user explicitly asked to start turn-by-turn navigation (default: False)",
            required=False,
            default=False,
        ),
    ],
)

SEARCH_AMAZON_SCHEMA = ToolSchema(
    name="search_amazon",
    description="Search Amazon for gadgets/products (routes through authorized Edge session when connected)",
    permission_level=PermissionLevel.LOW_RISK,
    parameters=[
        ToolParameter(
            name="query",
            type="string",
            description="Product or gadget name to search on Amazon",
            required=True,
        ),
        ToolParameter(
            name="domain",
            type="string",
            description="Amazon domain (default: 'amazon.in')",
            required=False,
            default="amazon.in",
        ),
    ],
)
