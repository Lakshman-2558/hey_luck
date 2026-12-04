"""In-memory thread-safe implementation of CustomToolStorage for testing and ephemeral execution."""

from __future__ import annotations

from datetime import datetime, timezone
import threading

from backend.tools.custom.models import CustomTool
from backend.tools.custom.storage.base import CustomToolStorage


class InMemoryCustomToolStorage(CustomToolStorage):
    """In-memory dictionary-backed store for CustomTools."""

    def __init__(self) -> None:
        self._tools: dict[str, CustomTool] = {}  # keyed by id
        self._name_to_id: dict[str, str] = {}  # keyed by name
        self._lock = threading.RLock()

    def save(self, tool: CustomTool) -> None:
        with self._lock:
            # If a tool with this name already exists with a different ID, remove old mapping
            if tool.name in self._name_to_id and self._name_to_id[tool.name] != tool.id:
                old_id = self._name_to_id[tool.name]
                if old_id in self._tools:
                    del self._tools[old_id]

            # Deep copy or direct assign
            updated = tool.model_copy(deep=True)
            updated.updated_at = datetime.now(timezone.utc).isoformat()
            self._tools[tool.id] = updated
            self._name_to_id[tool.name] = tool.id

    def get(self, tool_id_or_name: str) -> CustomTool | None:
        with self._lock:
            if tool_id_or_name in self._tools:
                return self._tools[tool_id_or_name].model_copy(deep=True)
            if tool_id_or_name in self._name_to_id:
                tid = self._name_to_id[tool_id_or_name]
                return self._tools[tid].model_copy(deep=True)
            return None

    def list_tools(self, include_disabled: bool = True) -> list[CustomTool]:
        with self._lock:
            tools = list(self._tools.values())
            if not include_disabled:
                tools = [t for t in tools if t.is_enabled]
            return [t.model_copy(deep=True) for t in tools]

    def delete(self, tool_id_or_name: str) -> bool:
        with self._lock:
            target_id = None
            if tool_id_or_name in self._tools:
                target_id = tool_id_or_name
            elif tool_id_or_name in self._name_to_id:
                target_id = self._name_to_id[tool_id_or_name]

            if target_id and target_id in self._tools:
                name = self._tools[target_id].name
                del self._tools[target_id]
                self._name_to_id.pop(name, None)
                return True
            return False

    def enable(self, tool_id_or_name: str) -> bool:
        with self._lock:
            tool = self.get(tool_id_or_name)
            if tool:
                tool.is_enabled = True
                self.save(tool)
                return True
            return False

    def disable(self, tool_id_or_name: str) -> bool:
        with self._lock:
            tool = self.get(tool_id_or_name)
            if tool:
                tool.is_enabled = False
                self.save(tool)
                return True
            return False
