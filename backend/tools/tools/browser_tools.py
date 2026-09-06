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


def search_youtube_and_play_handler(video_title: str) -> ToolResult:
    """Searches YouTube for a specific video, resolves the direct watch URL, launches playback with autoplay, and verifies."""
    cleaned = (video_title or "").strip()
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
        import time
        time.sleep(0.5)

        # 2. Focus browser window
        try:
            import pygetwindow as gw
            browser_wins = [w for w in gw.getAllWindows() if any(b in w.title.lower() for b in ("youtube", "chrome", "edge", "firefox", "browser"))]
            if browser_wins:
                win = browser_wins[0]
                if win.isMinimized:
                    win.restore()
                win.activate()
        except Exception:
            pass

        return ToolResult(
            success=opened,
            tool_name="search_youtube_and_play",
            result=display_msg,
            verified=opened,
            metadata={"url": play_url, "video_id": video_id, "query": cleaned},
        )
    except Exception as exc:
        return ToolResult(
            success=False,
            tool_name="search_youtube_and_play",
            error=f"Failed to play YouTube video for '{cleaned}': {exc}",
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
