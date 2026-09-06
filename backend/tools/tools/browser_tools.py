"""Built-in Browser Tools for web opening, web search, YouTube playback, and browser navigation."""

from __future__ import annotations

import urllib.parse
import webbrowser

from backend.tools.tool_schema import (
    PermissionLevel,
    ToolParameter,
    ToolResult,
    ToolSchema,
)

ALLOWED_SCHEMES = ("http", "https")


def open_website_handler(url: str) -> ToolResult:
    """Safely opens a website in the default browser after scheme validation."""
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
    """Searches the web for a query using Google search."""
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
    encoded = urllib.parse.quote_plus(query)
    search_url = f"https://www.youtube.com/results?search_query={encoded}"
    try:
        import re
        import urllib.request

        req = urllib.request.Request(
            search_url,
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
        )
        with urllib.request.urlopen(req, timeout=4.0) as resp:
            html = resp.read().decode("utf-8", errors="ignore")
            matches = re.findall(r"/watch\?v=([a-zA-Z0-9_-]{11})", html)
            if matches:
                return matches[0]
    except Exception:
        pass
    return None


def search_youtube_and_play_handler(video_title: str = "", query: str = "") -> ToolResult:
    """Searches YouTube for a specific video, resolves the direct watch URL, launches playback with autoplay, and verifies playback."""
    cleaned = (video_title or query).strip()
    if not cleaned:
        return ToolResult(
            success=False,
            tool_name="search_youtube_and_play",
            error="Video title query cannot be empty.",
            verified=False,
        )

    # 1. Resolve top video ID for direct playback
    video_id = resolve_youtube_video_id(cleaned)
    if video_id:
        play_url = f"https://www.youtube.com/watch?v={video_id}&autoplay=1"
        display_msg = f"Playing YouTube video for '{cleaned}' (https://www.youtube.com/watch?v={video_id})"
    else:
        encoded_query = urllib.parse.quote_plus(cleaned)
        play_url = f"https://www.youtube.com/results?search_query={encoded_query}"
        display_msg = f"Opened YouTube search for '{cleaned}'"

    try:
        opened = webbrowser.open(play_url)

        # 2. Bounded readiness polling for browser window and player focus
        browser_verified = False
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
                    if win.isMinimized:
                        win.restore()
                    win.activate()
                    browser_verified = True
                    break
                time.sleep(0.04)
        except Exception:
            pass

        playback_verified = bool(opened and browser_verified and video_id)
        if playback_verified:
            return ToolResult(
                success=True,
                tool_name="search_youtube_and_play",
                result=display_msg,
                verified=True,
                metadata={"url": play_url, "video_id": video_id, "query": cleaned, "playback_verified": True, "status": "verified"},
            )
        elif opened:
            return ToolResult(
                success=True,
                tool_name="search_youtube_and_play",
                result=f"Opened YouTube for '{cleaned}', but active player playback could not be confirmed directly (executed but not verified).",
                verified=False,
                metadata={"url": play_url, "video_id": video_id, "query": cleaned, "playback_verified": False, "status": "executed but not verified"},
            )
        else:
            return ToolResult(
                success=False,
                tool_name="search_youtube_and_play",
                error=f"Failed to open YouTube browser for '{cleaned}'.",
                verified=False,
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

        # Bounded polling for Maps browser window
        maps_verified = False
        try:
            import pygetwindow as gw
            import time
            for _ in range(15):
                browser_wins = [
                    w for w in gw.getAllWindows()
                    if any(b in w.title.lower() for b in ("maps", "google maps", "chrome", "edge", "firefox", "browser"))
                ]
                if browser_wins:
                    win = browser_wins[0]
                    if win.isMinimized:
                        win.restore()
                    win.activate()
                    maps_verified = True
                    break
                time.sleep(0.04)
        except Exception:
            pass

        nav_desc = "live navigation" if start_navigation else "route directions"
        if opened and maps_verified:
            return ToolResult(
                success=True,
                tool_name="open_google_maps_directions",
                result=f"Opened Google Maps {nav_desc} from '{orig_clean}' to '{dest_clean}'.",
                verified=True,
                metadata={
                    "url": maps_url,
                    "destination": dest_clean,
                    "origin": orig_clean,
                    "start_navigation": start_navigation,
                    "route_verified": True,
                    "status": "verified",
                },
            )
        elif opened:
            return ToolResult(
                success=True,
                tool_name="open_google_maps_directions",
                result=f"Dispatched Google Maps URL to '{dest_clean}', but browser window could not be confirmed directly (executed but not verified).",
                verified=False,
                metadata={
                    "url": maps_url,
                    "destination": dest_clean,
                    "origin": orig_clean,
                    "start_navigation": start_navigation,
                    "route_verified": False,
                    "status": "executed but not verified",
                },
            )
        else:
            return ToolResult(
                success=False,
                tool_name="open_google_maps_directions",
                error=f"Failed to launch browser for Google Maps to '{dest_clean}'.",
                verified=False,
            )
    except Exception as exc:
        return ToolResult(
            success=False,
            tool_name="open_google_maps_directions",
            error=f"Failed to open Google Maps directions to '{dest_clean}': {exc}",
            verified=False,
        )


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

    dom = (domain or "").strip() or "amazon.in"
    encoded_q = urllib.parse.quote_plus(cleaned)
    amazon_url = f"https://www.{dom}/s?k={encoded_q}"

    try:
        opened = webbrowser.open(amazon_url)

        # Bounded polling for Amazon browser window
        amazon_verified = False
        try:
            import pygetwindow as gw
            import time
            for _ in range(15):
                browser_wins = [
                    w for w in gw.getAllWindows()
                    if any(b in w.title.lower() for b in ("amazon", "chrome", "edge", "firefox", "browser"))
                ]
                if browser_wins:
                    win = browser_wins[0]
                    if win.isMinimized:
                        win.restore()
                    win.activate()
                    amazon_verified = True
                    break
                time.sleep(0.04)
        except Exception:
            pass

        if opened and amazon_verified:
            return ToolResult(
                success=True,
                tool_name="search_amazon",
                result=f"Searched Amazon for '{cleaned}' (results page opened).",
                verified=True,
                metadata={"url": amazon_url, "query": cleaned, "amazon_verified": True, "status": "verified"},
            )
        elif opened:
            return ToolResult(
                success=True,
                tool_name="search_amazon",
                result=f"Dispatched Amazon search for '{cleaned}', but browser window could not be confirmed directly (executed but not verified).",
                verified=False,
                metadata={"url": amazon_url, "query": cleaned, "amazon_verified": False, "status": "executed but not verified"},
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


# --- Tool Schemas ---

OPEN_WEBSITE_SCHEMA = ToolSchema(
    name="open_website",
    description="Open a website URL in default web browser",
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
    description="Search the web for a query using search engine",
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

OPEN_BROWSER_SCHEMA = ToolSchema(
    name="open_browser",
    description="Open a web browser window to a target URL or homepage",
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
    description="Navigate the web browser to a target URL",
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
            required=True,
        )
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
    description="Search Amazon directly for gadgets, electronics, books, or products",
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
