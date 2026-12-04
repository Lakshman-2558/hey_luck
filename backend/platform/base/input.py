"""Base abstract interface for keyboard, mouse, and window control."""

from __future__ import annotations

from abc import ABC, abstractmethod


class BaseInputPlatform(ABC):
    """Abstract interface for user input simulation and application window management."""

    @abstractmethod
    def type_text(self, text: str, interval: float = 0.0) -> bool:
        """Types unicode string into the active focus element."""
        pass

    @abstractmethod
    def press_key(self, key: str) -> bool:
        """Simulates single key press and release."""
        pass

    @abstractmethod
    def press_hotkey(self, keys: list[str]) -> bool:
        """Presses and releases a combination of keys simultaneously (e.g. ['ctrl', 'c'])."""
        pass

    @abstractmethod
    def mouse_click(self, x: int | None = None, y: int | None = None, button: str = "left", clicks: int = 1) -> bool:
        """Clicks the mouse at specified coordinates or current position."""
        pass

    @abstractmethod
    def mouse_scroll(self, amount: int) -> bool:
        """Scrolls the mouse wheel vertically."""
        pass

    @abstractmethod
    def get_cursor_position(self) -> tuple[int, int]:
        """Returns the current mouse cursor position (x, y)."""
        pass

    @abstractmethod
    def focus_window(self, title: str) -> bool:
        """Brings an application window matching the title to the foreground."""
        pass

    @abstractmethod
    def open_application(self, name_or_path: str) -> bool:
        """Launches an application by name or executable path."""
        pass

    @abstractmethod
    def close_application(self, title_or_name: str) -> bool:
        """Gracefully closes an application matching title or process name."""
        pass
