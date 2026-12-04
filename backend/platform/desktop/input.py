"""Desktop user input adapter wrapping PyAutoGUI, PyGetWindow, and Win32 APIs."""

from __future__ import annotations

import os
import subprocess
import sys
from typing import Any

from backend.core.logging import get_logger
from backend.platform.base.input import BaseInputPlatform

logger = get_logger(__name__)


class DesktopInputPlatform(BaseInputPlatform):
    """Desktop implementation using OS automation libraries (PyAutoGUI, PyGetWindow, Win32)."""

    def type_text(self, text: str, interval: float = 0.0) -> bool:
        """Types string into active window."""
        try:
            import pyautogui
            pyautogui.FAILSAFE = False
            # For multiline or unicode, clipboard paste is most reliable
            if any(ord(c) > 127 or c in "\n\r" for c in text):
                import pyperclip
                old = pyperclip.paste()
                pyperclip.copy(text)
                pyautogui.hotkey("ctrl", "v")
                return True
            pyautogui.write(text, interval=interval)
            return True
        except Exception as exc:
            logger.warning("DesktopInputPlatform type_text error: %s", exc)
            return False

    def press_key(self, key: str) -> bool:
        """Presses a single key."""
        try:
            import pyautogui
            pyautogui.FAILSAFE = False
            pyautogui.press(key.lower())
            return True
        except Exception as exc:
            logger.warning("DesktopInputPlatform press_key error: %s", exc)
            return False

    def press_hotkey(self, keys: list[str]) -> bool:
        """Presses key combination."""
        try:
            import pyautogui
            pyautogui.FAILSAFE = False
            cleaned = [k.lower().strip() for k in keys]
            pyautogui.hotkey(*cleaned)
            return True
        except Exception as exc:
            logger.warning("DesktopInputPlatform press_hotkey error: %s", exc)
            return False

    def mouse_click(self, x: int | None = None, y: int | None = None, button: str = "left", clicks: int = 1) -> bool:
        """Clicks the mouse."""
        try:
            import pyautogui
            pyautogui.FAILSAFE = False
            btn = button.lower()
            if x is not None and y is not None:
                pyautogui.click(x=x, y=y, clicks=clicks, button=btn)
            else:
                pyautogui.click(clicks=clicks, button=btn)
            return True
        except Exception as exc:
            logger.warning("DesktopInputPlatform mouse_click error: %s", exc)
            return False

    def mouse_scroll(self, amount: int) -> bool:
        """Scrolls mouse wheel."""
        try:
            import pyautogui
            pyautogui.FAILSAFE = False
            pyautogui.scroll(amount)
            return True
        except Exception as exc:
            logger.warning("DesktopInputPlatform mouse_scroll error: %s", exc)
            return False

    def get_cursor_position(self) -> tuple[int, int]:
        """Returns cursor coordinates."""
        try:
            import pyautogui
            pos = pyautogui.position()
            return int(pos[0]), int(pos[1])
        except Exception:
            return 0, 0

    def focus_window(self, title: str) -> bool:
        """Focuses desktop window by title substring."""
        try:
            import pygetwindow as gw
            candidates = [w for w in gw.getAllWindows() if title.lower() in w.title.lower()]
            if candidates:
                target = candidates[0]
                if target.isMinimized:
                    target.restore()
                target.activate()
                return True
            return False
        except Exception as exc:
            logger.warning("DesktopInputPlatform focus_window error: %s", exc)
            return False

    def open_application(self, name_or_path: str) -> bool:
        """Opens a desktop application."""
        clean = name_or_path.strip().lower()
        KNOWN_APPS = {
            "notepad": ["notepad.exe"],
            "calculator": ["calc.exe"],
            "calc": ["calc.exe"],
            "explorer": ["explorer.exe"],
            "file explorer": ["explorer.exe"],
            "terminal": ["powershell.exe"],
            "powershell": ["powershell.exe"],
            "cmd": ["cmd.exe"],
            "command prompt": ["cmd.exe"],
        }
        cmd = KNOWN_APPS.get(clean, [name_or_path])
        try:
            subprocess.Popen(cmd, shell=False)
            return True
        except Exception as exc:
            logger.warning("DesktopInputPlatform open_application error: %s", exc)
            return False

    def close_application(self, title_or_name: str) -> bool:
        """Closes application window gracefully."""
        try:
            import pygetwindow as gw
            candidates = [w for w in gw.getAllWindows() if title_or_name.lower() in w.title.lower()]
            if candidates:
                candidates[0].close()
                return True
            return False
        except Exception as exc:
            logger.warning("DesktopInputPlatform close_application error: %s", exc)
            return False
