"""Service layer orchestrating CustomTool lifecycle, storage, validation, and ToolRegistry integration."""

from __future__ import annotations

from typing import Any

from backend.core.logging import get_logger
from backend.tools.custom.models import CustomTool
from backend.tools.custom.runner import CustomToolRunner
from backend.tools.custom.storage.base import CustomToolStorage
from backend.tools.custom.storage.memory_storage import InMemoryCustomToolStorage
from backend.tools.custom.validator import CustomToolValidator
from backend.tools.tool_registry import ToolRegistry
from backend.tools.tool_schema import ToolResult

logger = get_logger(__name__)


class CustomToolService:
    """Central lifecycle and execution manager for user-defined Custom Tools."""

    def __init__(
        self,
        storage: CustomToolStorage | None = None,
        registry: ToolRegistry | None = None,
        executor: Any = None,  # ToolExecutor instance
        validator: CustomToolValidator | None = None,
        runner: CustomToolRunner | None = None,
    ) -> None:
        self.storage = storage or InMemoryCustomToolStorage()
        self.registry = registry or ToolRegistry()
        self.executor = executor
        self.validator = validator or CustomToolValidator()
        self.runner = runner or CustomToolRunner(validator=self.validator)

    def set_executor(self, executor: Any) -> None:
        """Sets or updates the ToolExecutor instance."""
        self.executor = executor

    # -------------------------------------------------------------------------
    # CRUD & LIFECYCLE OPERATIONS
    # -------------------------------------------------------------------------

    def create_tool(self, tool_def: CustomTool | dict[str, Any]) -> CustomTool:
        """Validates, stores, and optionally registers a new custom tool."""
        if isinstance(tool_def, dict):
            tool = CustomTool(**tool_def)
        else:
            tool = tool_def

        # 1. Check name uniqueness against storage
        existing = self.storage.get(tool.name)
        if existing and existing.id != tool.id:
            raise ValueError(f"A custom tool named '{tool.name}' already exists.")

        # 2. Run deterministic validation
        existing_tool_names = set(self.registry.list_tools())
        val_result = self.validator.validate(tool, existing_registered_tools=existing_tool_names)
        if not val_result.is_valid:
            error_msg = "; ".join(val_result.errors)
            logger.warning("[CUSTOM_TOOL] Validation failed for '%s': %s", tool.name, error_msg)
            raise ValueError(f"Custom tool validation failed: {error_msg}")

        # 3. Persist to storage
        self.storage.save(tool)
        logger.info("[CUSTOM_TOOL] Tool '%s' (id: %s) saved to storage.", tool.name, tool.id)

        # 4. If enabled, register in ToolRegistry
        if tool.is_enabled:
            self._register_in_registry(tool)

        return tool

    def update_tool(self, tool_id_or_name: str, updates: dict[str, Any]) -> CustomTool:
        """Updates an existing custom tool and refreshes its registry state."""
        tool = self.storage.get(tool_id_or_name)
        if not tool:
            raise KeyError(f"Custom tool '{tool_id_or_name}' not found.")

        # Disallow ID mutation
        updates.pop("id", None)
        old_name = tool.name

        # Create updated model
        updated_dict = tool.model_dump()
        updated_dict.update(updates)
        updated_tool = CustomTool(**updated_dict)

        # Validate
        existing_tool_names = set(self.registry.list_tools())
        val_result = self.validator.validate(updated_tool, existing_registered_tools=existing_tool_names)
        if not val_result.is_valid:
            error_msg = "; ".join(val_result.errors)
            raise ValueError(f"Custom tool update validation failed: {error_msg}")

        # If name changed, unregister old name
        if old_name != updated_tool.name:
            self.registry.unregister(old_name)

        self.storage.save(updated_tool)

        if updated_tool.is_enabled:
            self._register_in_registry(updated_tool)
        else:
            self.registry.unregister(updated_tool.name)

        return updated_tool

    def get_tool(self, tool_id_or_name: str) -> CustomTool | None:
        """Retrieves a custom tool from storage."""
        return self.storage.get(tool_id_or_name)

    def list_tools(self, include_disabled: bool = True) -> list[CustomTool]:
        """Lists all custom tools."""
        return self.storage.list_tools(include_disabled=include_disabled)

    def enable_tool(self, tool_id_or_name: str) -> CustomTool:
        """Enables a custom tool and dynamically registers it in ToolRegistry."""
        tool = self.storage.get(tool_id_or_name)
        if not tool:
            raise KeyError(f"Custom tool '{tool_id_or_name}' not found.")

        tool.is_enabled = True
        self.storage.save(tool)
        self._register_in_registry(tool)
        logger.info("[CUSTOM_TOOL] Enabled and registered tool '%s'.", tool.name)
        return tool

    def disable_tool(self, tool_id_or_name: str) -> CustomTool:
        """Disables a custom tool and removes it from ToolRegistry so it cannot be invoked."""
        tool = self.storage.get(tool_id_or_name)
        if not tool:
            raise KeyError(f"Custom tool '{tool_id_or_name}' not found.")

        tool.is_enabled = False
        self.storage.save(tool)
        self.registry.unregister(tool.name)
        logger.info("[CUSTOM_TOOL] Disabled and unregistered tool '%s'.", tool.name)
        return tool

    def delete_tool(self, tool_id_or_name: str) -> bool:
        """Deletes a custom tool from storage and unregisters it from ToolRegistry."""
        tool = self.storage.get(tool_id_or_name)
        if not tool:
            return False

        self.registry.unregister(tool.name)
        return self.storage.delete(tool.id)

    # -------------------------------------------------------------------------
    # REGISTRY SYNCHRONIZATION
    # -------------------------------------------------------------------------

    def sync_registry(self) -> int:
        """Loads all enabled custom tools from storage and registers them into ToolRegistry.
        
        Safe to call on application startup.
        Returns count of tools successfully synchronized.
        """
        enabled_tools = self.storage.list_tools(include_disabled=False)
        count = 0
        for tool in enabled_tools:
            try:
                self._register_in_registry(tool)
                count += 1
            except Exception as e:
                logger.error("[CUSTOM_TOOL] Failed to sync tool '%s' into registry: %s", tool.name, e)
        logger.info("[CUSTOM_TOOL] Synchronized %d custom tools into ToolRegistry.", count)
        return count

    def _register_in_registry(self, tool: CustomTool) -> None:
        """Internal helper to convert CustomTool to ToolSchema and register handler."""
        schema = tool.to_tool_schema()

        # Build execution handler
        def _handler(**kwargs: Any) -> ToolResult:
            # Re-fetch latest definition from storage to ensure current enabled state
            latest = self.storage.get(tool.id)
            if not latest or not latest.is_enabled:
                return ToolResult(
                    success=False,
                    tool_name=tool.name,
                    error=f"Custom tool '{tool.name}' is disabled or not found.",
                    verified=False,
                )
            return self.runner.execute(latest, kwargs, tool_executor=self.executor)

        self.registry.register(schema, _handler, allow_override=True)

    # -------------------------------------------------------------------------
    # VERIFICATION / DRY RUN & AI PROPOSAL REVIEW
    # -------------------------------------------------------------------------

    def verify_tool(self, tool_id_or_name: str, test_arguments: dict[str, Any]) -> ToolResult:
        """Performs a controlled verification or dry-run test of a custom tool."""
        tool = self.storage.get(tool_id_or_name)
        if not tool:
            return ToolResult(
                success=False,
                tool_name=tool_id_or_name,
                error=f"Custom tool '{tool_id_or_name}' does not exist.",
                verified=False,
            )

        logger.info("[CUSTOM_TOOL] Running dry-run verification for '%s'", tool.name)
        return self.runner.execute(tool, test_arguments, tool_executor=self.executor)

    def propose_tool(self, proposal: dict[str, Any]) -> dict[str, Any]:
        """Safely parses and validates an AI-proposed custom tool definition without executing it.
        
        AI providers can propose definitions, but this local deterministic validator
        strictly determines if the tool is accepted. Does NOT register or execute the tool.
        """
        try:
            tool = CustomTool(**proposal)
        except Exception as e:
            return {
                "valid": False,
                "errors": [f"Malformed tool proposal schema: {str(e)}"],
                "warnings": [],
                "tool": None,
            }

        existing_tools = set(self.registry.list_tools())
        val_result = self.validator.validate(tool, existing_registered_tools=existing_tools)

        return {
            "valid": val_result.is_valid,
            "errors": val_result.errors,
            "warnings": val_result.warnings,
            "tool": tool.model_dump() if val_result.is_valid else None,
        }
