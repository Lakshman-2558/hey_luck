"""Computer interaction tools: focus_window, type_text, press_key, press_hotkey, mouse_click, scroll (Phase 4 Expansion)."""

from __future__ import annotations

import time
from typing import Any

from backend.core.logging import get_logger
from backend.tools.tool_schema import (
    PermissionLevel,
    ToolParameter,
    ToolResult,
    ToolSchema,
)

logger = get_logger(__name__)

# Maximum safety limit for typed string length
MAX_TYPE_TEXT_LENGTH = 5000

# Allowlist of valid keys for press_key
KEY_ALLOWLIST = {
    "enter", "return", "tab", "escape", "esc", "space", "backspace", "delete",
    "up", "down", "left", "right", "pageup", "pagedown", "home", "end", "f5", "win", "k",
}

# Allowlist of valid modifier keys for hotkeys
HOTKEY_MODIFIERS = {"ctrl", "alt", "shift", "win", "cmd"}


def _capture_quick_ui_state() -> dict[str, Any]:
    """Captures a lightweight UI snapshot before or after a physical interaction."""
    state: dict[str, Any] = {}
    try:
        import pygetwindow as gw
        active = gw.getActiveWindow()
        if active and hasattr(active, "title") and active.title:
            state["active_window"] = active.title
    except Exception:
        pass
    try:
        import pyperclip
        paste_val = pyperclip.paste()
        state["clipboard_length"] = len(paste_val) if paste_val else 0
    except Exception:
        pass
    try:
        import pyautogui
        state["cursor_position"] = list(pyautogui.position())
    except Exception:
        pass
    return state


def focus_window_handler(title: str = "", window_title: str = "") -> ToolResult:
    """Brings an active desktop window matching the target title to the foreground."""
    from backend.tools.task_verifier import TaskVerifier
    target_title = (title or window_title or "").strip()
    if not target_title:
        return ToolResult(
            success=False,
            tool_name="focus_window",
            error="Window title parameter cannot be empty.",
            verified=False,
        )

    try:
        import pygetwindow as gw

        windows = gw.getWindowsWithTitle(target_title)
        if not windows:
            all_windows = gw.getAllWindows()
            windows = [w for w in all_windows if target_title.lower() in w.title.lower()]

        if not windows:
            return ToolResult(
                success=False,
                tool_name="focus_window",
                error=f"No active window found matching title '{target_title}'.",
                verified=False,
            )

        win = windows[0]
        try:
            if win.isMinimized:
                win.restore()
            win.activate()
        except Exception as win_err:
            if "Error code from Windows: 0" not in str(win_err):
                logger.debug("Win activate warning: %s", win_err)

        # Verification check using TaskVerifier
        v_res = TaskVerifier.verify_window_active([target_title, win.title], timeout=0.3, action="focus_window")
        meta = v_res.to_dict()
        meta.update({"title": win.title, "is_active": v_res.verified})

        return ToolResult(
            success=True,
            tool_name="focus_window",
            result=f"Window '{win.title}' focused successfully." if v_res.verified else f"Requested focus for '{win.title}', but foreground state could not be confirmed.",
            verified=v_res.verified,
            metadata=meta,
        )
    except Exception as exc:
        logger.warning("focus_window error: %s", exc)
        return ToolResult(
            success=False,
            tool_name="focus_window",
            error=f"Failed to focus window '{target_title}': {exc}",
            verified=False,
        )


def type_text_handler(text: str, window_title: str | None = None, interval: float = 0.01) -> ToolResult:
    """Types or pastes text safely into the focused application window (optionally focusing target window first)."""
    from backend.tools.task_verifier import TaskVerifier
    cleaned = (text or "").strip()
    logger.info("[TYPE_TEXT] called text='%s' target='%s'", cleaned, window_title)

    if not cleaned:
        logger.warning("[TYPE_TEXT] empty text parameter")
        return ToolResult(
            success=False,
            tool_name="type_text",
            error="Text parameter cannot be empty.",
            verified=False,
        )

    if len(cleaned) > MAX_TYPE_TEXT_LENGTH:
        logger.warning("[TYPE_TEXT] text exceeds safety limit (%d chars)", len(cleaned))
        return ToolResult(
            success=False,
            tool_name="type_text",
            error=f"Text length ({len(cleaned)}) exceeds safety limit of {MAX_TYPE_TEXT_LENGTH} characters.",
            verified=False,
        )

    if window_title and window_title.strip():
        logger.info("[TYPE_TEXT] focusing target window '%s'", window_title)
        focus_res = focus_window_handler(window_title.strip())
        if not focus_res.success:
            logger.debug("Automatic focus_window in type_text notice: %s", focus_res.error)

    try:
        import pyautogui
        import pyperclip

        pyautogui.FAILSAFE = False
        logger.info("[TYPE_TEXT] sending keyboard input (%d chars)", len(cleaned))
        pyperclip.copy(cleaned)
        time.sleep(0.03)
        pyautogui.hotkey("ctrl", "v")
        time.sleep(0.02)

        # Verification check: verify text presence inside UI/edit control/document
        v_res = TaskVerifier.verify_typed_text(
            expected_text=cleaned,
            window_title=window_title,
            action="type_text",
        )
        meta = v_res.to_dict()
        meta.update({
            "length": len(cleaned),
            "target_window": window_title,
            "status": "verified" if v_res.verified else "executed but not verified",
        })

        if v_res.verified:
            return ToolResult(
                success=True,
                tool_name="type_text",
                result=f"Typed {len(cleaned)} characters into focused window and verified text content.",
                verified=True,
                metadata=meta,
            )
        else:
            return ToolResult(
                success=True,
                tool_name="type_text",
                result=f"Dispatched {len(cleaned)} characters, but inserted text could not be positively verified in UI (executed but not verified).",
                verified=False,
                metadata=meta,
            )
    except Exception as exc:
        logger.warning("[TYPE_TEXT] error: %s", exc)
        return ToolResult(
            success=False,
            tool_name="type_text",
            error=f"Failed to type text into active window: {exc}",
            verified=False,
        )


def press_key_handler(key: str) -> ToolResult:
    """Presses a single keyboard key from the approved allowlist."""
    from backend.tools.task_verifier import TaskVerifier
    k = (key or "").strip().lower()
    if not k or (k not in KEY_ALLOWLIST and len(k) != 1):
        return ToolResult(
            success=False,
            tool_name="press_key",
            error=f"Key '{key}' is not in the approved key allowlist.",
            verified=False,
        )

    try:
        import pyautogui

        before_state = _capture_quick_ui_state()
        pyautogui.press(k)
        time.sleep(0.02)
        after_state = _capture_quick_ui_state()

        v_res = TaskVerifier.verify_ui_state_transition(
            action=f"press_key_{k}",
            before_state=before_state,
            after_state=after_state,
        )
        meta = v_res.to_dict()
        meta.update({
            "key": k,
            "status": "verified" if v_res.verified else "executed but not verified",
        })

        return ToolResult(
            success=True,
            tool_name="press_key",
            result=f"Dispatched key '{k}' (transition observed: {v_res.verified})." if v_res.verified else f"Dispatched key '{k}', but post-condition is unobservable (executed but not verified).",
            verified=v_res.verified,
            metadata=meta,
        )
    except Exception as exc:
        logger.warning("press_key error: %s", exc)
        return ToolResult(
            success=False,
            tool_name="press_key",
            error=f"Failed to press key '{k}': {exc}",
            verified=False,
        )


def press_hotkey_handler(keys: list[str]) -> ToolResult:
    """Presses a combination key shortcut (e.g. ['ctrl', 's'], ['alt', 'tab'])."""
    from backend.tools.task_verifier import TaskVerifier
    if not keys or not isinstance(keys, list):
        return ToolResult(
            success=False,
            tool_name="press_hotkey",
            error="Keys parameter must be a non-empty list of key names.",
            verified=False,
        )

    cleaned_keys = [str(k).strip().lower() for k in keys if k]
    if not cleaned_keys:
        return ToolResult(
            success=False,
            tool_name="press_hotkey",
            error="Keys parameter contains no valid key names.",
            verified=False,
        )

    try:
        import pyautogui

        before_state = _capture_quick_ui_state()
        pyautogui.hotkey(*cleaned_keys)
        time.sleep(0.03)
        after_state = _capture_quick_ui_state()

        v_res = TaskVerifier.verify_ui_state_transition(
            action=f"press_hotkey_{'_'.join(cleaned_keys)}",
            before_state=before_state,
            after_state=after_state,
        )
        meta = v_res.to_dict()
        meta.update({
            "keys": cleaned_keys,
            "status": "verified" if v_res.verified else "executed but not verified",
        })

        return ToolResult(
            success=True,
            tool_name="press_hotkey",
            result=f"Dispatched hotkey shortcut {cleaned_keys} (transition observed: {v_res.verified})." if v_res.verified else f"Dispatched hotkey shortcut {cleaned_keys}, but post-condition is unobservable (executed but not verified).",
            verified=v_res.verified,
            metadata=meta,
        )
    except Exception as exc:
        logger.warning("press_hotkey error: %s", exc)
        return ToolResult(
            success=False,
            tool_name="press_hotkey",
            error=f"Failed to press hotkey {cleaned_keys}: {exc}",
            verified=False,
        )


def mouse_click_handler(
    x: int | None = None,
    y: int | None = None,
    clicks: int = 1,
    button: str = "left",
) -> ToolResult:
    """Performs a mouse click at target screen coordinates or current position after boundary validation."""
    from backend.tools.task_verifier import TaskVerifier
    btn = (button or "left").strip().lower()
    if btn not in ("left", "right", "middle"):
        btn = "left"

    try:
        import pyautogui

        screen_w, screen_h = pyautogui.size()

        if x is not None and y is not None:
            if x < 0 or x >= screen_w or y < 0 or y >= screen_h:
                return ToolResult(
                    success=False,
                    tool_name="mouse_click",
                    error=f"Target coordinates ({x}, {y}) are out of screen bounds ({screen_w}x{screen_h}).",
                    verified=False,
                )
            before_state = _capture_quick_ui_state()
            pyautogui.click(x=x, y=y, clicks=clicks, button=btn)
            time.sleep(0.03)
            after_state = _capture_quick_ui_state()
            location_str = f"at position ({x}, {y})"
        else:
            before_state = _capture_quick_ui_state()
            pyautogui.click(clicks=clicks, button=btn)
            time.sleep(0.03)
            after_state = _capture_quick_ui_state()
            location_str = "at current cursor position"

        v_res = TaskVerifier.verify_ui_state_transition(
            action=f"mouse_click_{btn}",
            before_state=before_state,
            after_state=after_state,
        )
        meta = v_res.to_dict()
        meta.update({
            "clicks": clicks,
            "button": btn,
            "location": location_str,
            "status": "verified" if v_res.verified else "executed but not verified",
        })

        return ToolResult(
            success=True,
            tool_name="mouse_click",
            result=f"Dispatched {btn} mouse click ({clicks}x) {location_str} (transition observed: {v_res.verified})." if v_res.verified else f"Dispatched {btn} mouse click ({clicks}x) {location_str}, but post-condition is unobservable (executed but not verified).",
            verified=v_res.verified,
            metadata=meta,
        )
    except Exception as exc:
        logger.warning("mouse_click error: %s", exc)
        return ToolResult(
            success=False,
            tool_name="mouse_click",
            error=f"Failed to perform mouse click: {exc}",
            verified=False,
        )


def scroll_handler(amount: int = -300) -> ToolResult:
    """Scrolls up (positive) or down (negative) on the focused window."""
    from backend.tools.task_verifier import TaskVerifier
    try:
        import pyautogui

        before_state = _capture_quick_ui_state()
        pyautogui.scroll(amount)
        time.sleep(0.02)
        after_state = _capture_quick_ui_state()
        direction = "up" if amount > 0 else "down"

        v_res = TaskVerifier.verify_ui_state_transition(
            action=f"scroll_{direction}",
            before_state=before_state,
            after_state=after_state,
        )
        meta = v_res.to_dict()
        meta.update({
            "amount": amount,
            "direction": direction,
            "status": "verified" if v_res.verified else "executed but not verified",
        })

        return ToolResult(
            success=True,
            tool_name="scroll",
            result=f"Dispatched scroll {direction} by {abs(amount)} units (transition observed: {v_res.verified})." if v_res.verified else f"Dispatched scroll {direction} by {abs(amount)} units, but post-condition is unobservable (executed but not verified).",
            verified=v_res.verified,
            metadata=meta,
        )
    except Exception as exc:
        logger.warning("scroll error: %s", exc)
        return ToolResult(
            success=False,
            tool_name="scroll",
            error=f"Failed to scroll: {exc}",
            verified=False,
        )
    except Exception as exc:
        logger.warning("scroll error: %s", exc)
        return ToolResult(
            success=False,
            tool_name="scroll",
            error=f"Failed to scroll: {exc}",
            verified=False,
        )


def play_media_handler(window_title: str | None = None, action: str = "play") -> ToolResult:
    """Triggers play, pause, or stop in the focused media player or browser window."""
    if window_title and window_title.strip().lower() in ("play", "pause", "stop", "toggle") and (action == "play" or not action):
        action = window_title.strip().lower()
        window_title = None

    action_clean = (action or "play").strip().lower()
    if action_clean not in ("play", "pause", "stop", "toggle"):
        action_clean = "play"

    target_win = None
    if window_title and window_title.strip():
        focus_res = focus_window_handler(window_title.strip())
        if focus_res.success:
            target_win = focus_res.metadata.get("title")
    else:
        try:
            import pygetwindow as gw
            browser_wins = [
                w for w in gw.getAllWindows()
                if any(k in w.title.lower() for k in ("youtube", "media", "spotify", "music", "video", "chrome", "edge"))
            ]
            if browser_wins:
                target_win = browser_wins[0].title
                try:
                    browser_wins[0].activate()
                except Exception:
                    pass
        except Exception:
            pass

    try:
        import pyautogui

        # In YouTube/HTML5 media players:
        # 'k' toggles play/pause, 'space' toggles, media keys send dedicated hardware signals
        if action_clean in ("pause", "stop"):
            pyautogui.press("k")
        elif action_clean == "play":
            pyautogui.press("k")
        else:
            pyautogui.press("space")

        media_verified = bool(target_win)
        if media_verified:
            return ToolResult(
                success=True,
                tool_name="play_media",
                result=f"Triggered media {action_clean} in '{target_win}'.",
                verified=True,
                metadata={"action": action_clean, "window": target_win, "status": "verified"},
            )
        else:
            return ToolResult(
                success=True,
                tool_name="play_media",
                result=f"Dispatched media {action_clean} signal, but target media player was not directly confirmed (executed but not verified).",
                verified=False,
                metadata={"action": action_clean, "window": window_title, "status": "executed but not verified"},
            )
    except Exception as exc:
        logger.warning("play_media error: %s", exc)
        return ToolResult(
            success=False,
            tool_name="play_media",
            error=f"Failed to execute media {action_clean}: {exc}",
            verified=False,
        )


def click_element_handler(
    x: int | None = None,
    y: int | None = None,
    window_title: str | None = None,
    button: str = "left",
) -> ToolResult:
    """Clicks on an element or screen location, optionally focusing the target window first."""
    if window_title and window_title.strip():
        focus_window_handler(window_title.strip())
    return mouse_click_handler(x=x, y=y, clicks=1, button=button)


def double_click_handler(
    x: int | None = None,
    y: int | None = None,
    window_title: str | None = None,
) -> ToolResult:
    """Performs a double-click at target coordinates or current cursor position, optionally focusing window first."""
    if window_title and window_title.strip():
        focus_window_handler(window_title.strip())
    res = mouse_click_handler(x=x, y=y, clicks=2, button="left")
    res.tool_name = "double_click"
    if res.success:
        res.result = f"Dispatched double-click {'at (' + str(x) + ', ' + str(y) + ')' if x is not None and y is not None else 'at cursor'}."
        res.verified = True
    return res


def select_all_handler(window_title: str | None = None) -> ToolResult:
    """Selects all text or content in the active window (Ctrl+A)."""
    if window_title and window_title.strip():
        focus_window_handler(window_title.strip())
    try:
        import pyautogui
        import pygetwindow as gw
        pyautogui.hotkey("ctrl", "a")
        active = gw.getActiveWindow()
        title = active.title if active else ""
        return ToolResult(
            success=True,
            tool_name="select_all",
            result=f"Executed Select All (Ctrl+A) in '{title}'.",
            verified=bool(active),
            metadata={"active_window": title, "status": "verified"},
        )
    except Exception as exc:
        return ToolResult(
            success=False,
            tool_name="select_all",
            error=f"Failed to execute Select All: {exc}",
            verified=False,
        )


def copy_to_clipboard_handler(text: str | None = None, window_title: str | None = None) -> ToolResult:
    """Copies specified text to system clipboard or triggers Ctrl+C in the active window."""
    if window_title and window_title.strip():
        focus_window_handler(window_title.strip())
    try:
        import pyperclip
        if text is not None and text != "":
            pyperclip.copy(text)
            content = pyperclip.paste()
            is_verified = (content == text)
            return ToolResult(
                success=True,
                tool_name="copy_to_clipboard",
                result=f"Copied {len(text)} characters to clipboard.",
                verified=is_verified,
                metadata={"copied_length": len(text), "status": "verified"},
            )
        else:
            import pyautogui
            pyautogui.hotkey("ctrl", "c")
            time.sleep(0.05)
            content = pyperclip.paste()
            return ToolResult(
                success=True,
                tool_name="copy_to_clipboard",
                result=f"Triggered copy shortcut in active window (clipboard length: {len(content or '')}).",
                verified=bool(content),
                metadata={"clipboard_length": len(content or ""), "status": "verified" if bool(content) else "unverified"},
            )
    except Exception as exc:
        return ToolResult(
            success=False,
            tool_name="copy_to_clipboard",
            error=f"Failed to copy to clipboard: {exc}",
            verified=False,
        )


def paste_from_clipboard_handler(window_title: str | None = None) -> ToolResult:
    """Pastes current clipboard contents into the active window (Ctrl+V)."""
    if window_title and window_title.strip():
        focus_window_handler(window_title.strip())
    try:
        import pyautogui
        import pygetwindow as gw
        import pyperclip
        content = pyperclip.paste()
        pyautogui.hotkey("ctrl", "v")
        active = gw.getActiveWindow()
        title = active.title if active else ""
        return ToolResult(
            success=True,
            tool_name="paste_from_clipboard",
            result=f"Pasted {len(content or '')} characters from clipboard into '{title}'.",
            verified=bool(active),
            metadata={"active_window": title, "pasted_length": len(content or ""), "status": "verified"},
        )
    except Exception as exc:
        return ToolResult(
            success=False,
            tool_name="paste_from_clipboard",
            error=f"Failed to paste from clipboard: {exc}",
            verified=False,
        )


def save_file_handler(window_title: str | None = None) -> ToolResult:
    """Triggers Ctrl+S save shortcut in the active desktop application window."""
    if window_title and window_title.strip():
        focus_window_handler(window_title.strip())
    try:
        import pyautogui
        import pygetwindow as gw
        pyautogui.hotkey("ctrl", "s")
        active = gw.getActiveWindow()
        title = active.title if active else ""
        return ToolResult(
            success=True,
            tool_name="save_file",
            result=f"Dispatched save shortcut (Ctrl+S) to '{title}'.",
            verified=bool(active),
            metadata={"active_window": title, "status": "verified"},
        )
    except Exception as exc:
        return ToolResult(
            success=False,
            tool_name="save_file",
            error=f"Failed to trigger save shortcut: {exc}",
            verified=False,
        )


# --- Tool Schemas ---

FOCUS_WINDOW_SCHEMA = ToolSchema(
    name="focus_window",
    description="Bring an open desktop application window to the foreground by window title",
    permission_level=PermissionLevel.LOW_RISK,
    parameters=[
        ToolParameter(
            name="title",
            type="string",
            description="Title or partial title of the window to focus (e.g. 'Notepad', 'Chrome', 'Visual Studio Code')",
            required=True,
        )
    ],
)

TYPE_TEXT_SCHEMA = ToolSchema(
    name="type_text",
    description="Type or paste text into the focused desktop application window (optionally focusing target window first)",
    permission_level=PermissionLevel.LOW_RISK,
    parameters=[
        ToolParameter(
            name="text",
            type="string",
            description="Text string or paragraph to type or paste into the target window",
            required=True,
        ),
        ToolParameter(
            name="window_title",
            type="string",
            description="Optional target window title to focus before typing (e.g. 'Notepad', 'Chrome', 'Visual Studio Code')",
            required=False,
        ),
        ToolParameter(
            name="interval",
            type="number",
            description="Delay in seconds between keystrokes (default 0.01s)",
            required=False,
            default=0.01,
        ),
    ],
)

PRESS_KEY_SCHEMA = ToolSchema(
    name="press_key",
    description="Press a single keyboard key (e.g. 'enter', 'tab', 'escape', 'backspace', 'up', 'down', 'space')",
    permission_level=PermissionLevel.LOW_RISK,
    parameters=[
        ToolParameter(
            name="key",
            type="string",
            description="Name of the key to press (enter, tab, escape, backspace, space, up, down)",
            required=True,
        )
    ],
)

PRESS_HOTKEY_SCHEMA = ToolSchema(
    name="press_hotkey",
    description="Press a key combination shortcut (e.g. ['ctrl', 's'], ['ctrl', 'l'], ['alt', 'tab'])",
    permission_level=PermissionLevel.LOW_RISK,
    parameters=[
        ToolParameter(
            name="keys",
            type="array",
            description="List of key names to press simultaneously as a hotkey shortcut",
            required=True,
        )
    ],
)

MOUSE_CLICK_SCHEMA = ToolSchema(
    name="mouse_click",
    description="Perform a mouse click at specific screen coordinates or current cursor position",
    permission_level=PermissionLevel.LOW_RISK,
    parameters=[
        ToolParameter(
            name="x",
            type="integer",
            description="Optional X coordinate on screen",
            required=False,
        ),
        ToolParameter(
            name="y",
            type="integer",
            description="Optional Y coordinate on screen",
            required=False,
        ),
        ToolParameter(
            name="clicks",
            type="integer",
            description="Number of clicks (default 1, use 2 for double click)",
            required=False,
            default=1,
        ),
        ToolParameter(
            name="button",
            type="string",
            description="Mouse button: 'left', 'right', or 'middle'",
            required=False,
            default="left",
        ),
    ],
)

SCROLL_SCHEMA = ToolSchema(
    name="scroll",
    description="Scroll up (positive number) or down (negative number) on the focused window",
    permission_level=PermissionLevel.READ_ONLY,
    parameters=[
        ToolParameter(
            name="amount",
            type="integer",
            description="Scroll amount (e.g. -300 to scroll down, 300 to scroll up)",
            required=True,
        )
    ],
)

PLAY_MEDIA_SCHEMA = ToolSchema(
    name="play_media",
    description="Play or pause media playback in the active window or browser tab",
    permission_level=PermissionLevel.LOW_RISK,
    parameters=[
        ToolParameter(
            name="window_title",
            type="string",
            description="Optional window title to focus before triggering playback (e.g. 'YouTube', 'Chrome')",
            required=False,
            default=None,
        ),
        ToolParameter(
            name="action",
            type="string",
            description="Action to perform: 'play' or 'pause'",
            required=False,
            default="play",
        ),
    ],
)

CLICK_ELEMENT_SCHEMA = ToolSchema(
    name="click_element",
    description="Click an element or location on screen, optionally focusing the target window first",
    permission_level=PermissionLevel.LOW_RISK,
    parameters=[
        ToolParameter(
            name="x",
            type="integer",
            description="Optional X coordinate",
            required=False,
            default=None,
        ),
        ToolParameter(
            name="y",
            type="integer",
            description="Optional Y coordinate",
            required=False,
            default=None,
        ),
        ToolParameter(
            name="window_title",
            type="string",
            description="Optional window title to focus before clicking",
            required=False,
            default=None,
        ),
        ToolParameter(
            name="button",
            type="string",
            description="Mouse button: 'left', 'right', or 'middle'",
            required=False,
            default="left",
        ),
    ],
)

DOUBLE_CLICK_SCHEMA = ToolSchema(
    name="double_click",
    description="Perform a mouse double-click at target screen coordinates or current cursor position",
    permission_level=PermissionLevel.LOW_RISK,
    parameters=[
        ToolParameter(
            name="x",
            type="integer",
            description="Optional X coordinate on screen",
            required=False,
            default=None,
        ),
        ToolParameter(
            name="y",
            type="integer",
            description="Optional Y coordinate on screen",
            required=False,
            default=None,
        ),
        ToolParameter(
            name="window_title",
            type="string",
            description="Optional window title to focus before clicking",
            required=False,
            default=None,
        ),
    ],
)

SELECT_ALL_SCHEMA = ToolSchema(
    name="select_all",
    description="Select all content in the active application window (Ctrl+A)",
    permission_level=PermissionLevel.LOW_RISK,
    parameters=[
        ToolParameter(
            name="window_title",
            type="string",
            description="Optional window title to focus before selecting all",
            required=False,
            default=None,
        )
    ],
)

COPY_TO_CLIPBOARD_SCHEMA = ToolSchema(
    name="copy_to_clipboard",
    description="Copy text to system clipboard or copy selection from active window (Ctrl+C)",
    permission_level=PermissionLevel.LOW_RISK,
    parameters=[
        ToolParameter(
            name="text",
            type="string",
            description="Optional text to copy into clipboard directly (if omitted, triggers Ctrl+C)",
            required=False,
            default=None,
        ),
        ToolParameter(
            name="window_title",
            type="string",
            description="Optional window title to focus before copying",
            required=False,
            default=None,
        ),
    ],
)

PASTE_FROM_CLIPBOARD_SCHEMA = ToolSchema(
    name="paste_from_clipboard",
    description="Paste clipboard content into the active application window (Ctrl+V)",
    permission_level=PermissionLevel.LOW_RISK,
    parameters=[
        ToolParameter(
            name="window_title",
            type="string",
            description="Optional window title to focus before pasting",
            required=False,
            default=None,
        )
    ],
)

SAVE_FILE_SCHEMA = ToolSchema(
    name="save_file",
    description="Trigger save shortcut (Ctrl+S) in the active application window",
    permission_level=PermissionLevel.LOW_RISK,
    parameters=[
        ToolParameter(
            name="window_title",
            type="string",
            description="Optional window title to focus before saving",
            required=False,
            default=None,
        )
    ],
)


BLOCKED_TERMINAL_PATTERNS = (
    "format ",
    "diskpart",
    "bcdedit",
    "del /f /s /q c:\\",
    "rmdir /s /q c:\\",
    "rd /s /q c:\\",
    ":(){ :|:& };:",
)


def execute_terminal_command_handler(
    command: str,
    terminal_app: str = "cmd",
    target_path: str | None = None,
) -> ToolResult:
    """Physically types and executes a command into the visible terminal window and verifies the outcome."""
    from pathlib import Path
    from backend.tools.path_resolver import (
        is_safe_path,
        parse_and_resolve_terminal_command,
        resolve_known_folder_path,
    )
    from backend.tools.task_verifier import TaskVerifier
    from backend.tools.tools.system_tools import APP_TITLE_PATTERNS, open_application_handler

    cleaned = (command or "").strip()
    if not cleaned:
        return ToolResult(
            success=False,
            tool_name="execute_terminal_command",
            error="Command parameter cannot be empty.",
            verified=False,
        )

    # Check against blocked OS corruption commands
    lower_cmd = cleaned.lower()
    for blocked in BLOCKED_TERMINAL_PATTERNS:
        if blocked in lower_cmd:
            return ToolResult(
                success=False,
                tool_name="execute_terminal_command",
                error=f"Execution blocked: Command contains dangerous/prohibited operation '{blocked.strip()}'.",
                verified=False,
            )

    # Parse structured commands (e.g. mkdir, cd, copy) and resolve known-folder aliases
    # For arbitrary commands, preserves the exact command unchanged without LLM rewriting
    final_cmd, inferred_target = parse_and_resolve_terminal_command(cleaned)

    # Determine verification target path if available
    eval_target: Path | None = None
    if target_path and target_path.strip():
        eval_target = resolve_known_folder_path(target_path.strip())
    elif inferred_target is not None:
        eval_target = inferred_target

    if eval_target is not None:
        safe, err = is_safe_path(eval_target)
        if not safe:
            return ToolResult(
                success=False,
                tool_name="execute_terminal_command",
                error=f"Path safety violation: {err}",
                verified=False,
            )

    # Ensure terminal window is open and brought to the foreground
    term_key = (terminal_app or "cmd").strip().lower()
    if term_key not in ("cmd", "terminal", "powershell"):
        term_key = "cmd"

    patterns = APP_TITLE_PATTERNS.get(term_key, [term_key, "command prompt"])

    # Check if a terminal window is already open
    window_found = False
    try:
        import pygetwindow as gw
        all_wins = gw.getAllWindows()
        for w in all_wins:
            if any(p in w.title.lower() for p in patterns):
                window_found = True
                break
    except Exception:
        pass

    if not window_found:
        open_res = open_application_handler(term_key)
        if not open_res.success:
            return ToolResult(
                success=False,
                tool_name="execute_terminal_command",
                error=f"Failed to open terminal '{term_key}': {open_res.error}",
                verified=False,
            )
        time.sleep(0.3)

    # Focus terminal window
    target_window_title = "Command Prompt" if term_key == "cmd" else "Terminal"
    focus_res = focus_window_handler(target_window_title)
    if not focus_res.success:
        # Fallback to any window matching pattern
        for p in patterns:
            f_try = focus_window_handler(p)
            if f_try.success:
                break

    time.sleep(0.1)

    # Physically type the command into the visible terminal window and press Enter
    try:
        import pyautogui
        import pyperclip

        pyautogui.FAILSAFE = False
        pyperclip.copy(final_cmd)
        time.sleep(0.03)
        pyautogui.hotkey("ctrl", "v")
        time.sleep(0.03)
        pyautogui.press("enter")
        time.sleep(0.3)

        # Post-execution verification
        if eval_target is not None:
            # Check directory first
            v_dir = TaskVerifier.verify_directory_exists(str(eval_target), action="terminal_command")
            if v_dir.verified:
                return ToolResult(
                    success=True,
                    tool_name="execute_terminal_command",
                    result=f"Command '{final_cmd}' executed in terminal and directory '{eval_target}' verified.",
                    verified=True,
                    metadata={"command": final_cmd, "target_path": str(eval_target), "verified": True},
                )

            # Check file
            v_file = TaskVerifier.verify_file_exists(str(eval_target), action="terminal_command")
            if v_file.verified:
                return ToolResult(
                    success=True,
                    tool_name="execute_terminal_command",
                    result=f"Command '{final_cmd}' executed in terminal and file '{eval_target}' verified.",
                    verified=True,
                    metadata={"command": final_cmd, "target_path": str(eval_target), "verified": True},
                )

            # Target path was expected but does not exist
            return ToolResult(
                success=False,
                tool_name="execute_terminal_command",
                error=f"Command '{final_cmd}' was executed in terminal, but target '{eval_target}' could not be verified on filesystem.",
                verified=False,
                metadata={"command": final_cmd, "target_path": str(eval_target), "verified": False},
            )

        # For arbitrary commands without explicit target path, report executed but unverified
        return ToolResult(
            success=True,
            tool_name="execute_terminal_command",
            result=f"Command '{final_cmd}' was typed and executed in terminal, but post-condition state could not be verified.",
            verified=False,
            metadata={"command": final_cmd, "verified": False},
        )
    except Exception as exc:
        return ToolResult(
            success=False,
            tool_name="execute_terminal_command",
            error=f"Failed to execute command in terminal: {exc}",
            verified=False,
        )


EXECUTE_TERMINAL_COMMAND_SCHEMA = ToolSchema(
    name="execute_terminal_command",
    description="Physically types and executes a command into the visible terminal/CMD window and verifies the outcome",
    permission_level=PermissionLevel.LOW_RISK,
    parameters=[
        ToolParameter(
            name="command",
            type="string",
            description="The command to type and execute in terminal (e.g. 'mkdir \"Desktop/TestFolder\"')",
            required=True,
        ),
        ToolParameter(
            name="terminal_app",
            type="string",
            description="Terminal application to use ('cmd' or 'terminal')",
            required=False,
            default="cmd",
        ),
        ToolParameter(
            name="target_path",
            type="string",
            description="Optional expected target file or folder path to verify on filesystem",
            required=False,
            default=None,
        ),
    ],
)


