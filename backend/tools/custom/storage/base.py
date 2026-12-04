"""Abstract persistence interface for Custom Tools."""

from __future__ import annotations

from abc import ABC, abstractmethod

from backend.tools.custom.models import CustomTool


class CustomToolStorage(ABC):
    """Abstract storage contract for persisting and retrieving user-defined CustomTools."""

    @abstractmethod
    def save(self, tool: CustomTool) -> None:
        """Persists or updates a custom tool definition."""
        pass

    @abstractmethod
    def get(self, tool_id_or_name: str) -> CustomTool | None:
        """Retrieves a custom tool by ID or unique name."""
        pass

    @abstractmethod
    def list_tools(self, include_disabled: bool = True) -> list[CustomTool]:
        """Lists stored custom tools with optional filtering by enabled status."""
        pass

    @abstractmethod
    def delete(self, tool_id_or_name: str) -> bool:
        """Deletes a custom tool by ID or name. Returns True if deleted, False if not found."""
        pass

    @abstractmethod
    def enable(self, tool_id_or_name: str) -> bool:
        """Enables a custom tool. Returns True if updated."""
        pass

    @abstractmethod
    def disable(self, tool_id_or_name: str) -> bool:
        """Disables a custom tool. Returns True if updated."""
        pass
