"""Tool Executor for safe, isolated, and timed execution of registered tools."""

from __future__ import annotations

import concurrent.futures
import time
from typing import Any

from backend.core.logging import get_logger
from backend.tools.permission_manager import PermissionManager
from backend.tools.tool_registry import ToolRegistry, ToolRegistryError
from backend.tools.tool_schema import ToolRequest, ToolResult
from backend.tools.tool_validator import ToolValidator

logger = get_logger(__name__)


class ToolExecutor:
    """Orchestrates tool lookup, security permission check, parameter validation, and execution.

    Explicitly decoupled from Gemini prompts, memory repositories, SQL, and voice hardware.
    """

    def __init__(
        self,
        registry: ToolRegistry,
        permission_manager: PermissionManager | None = None,
        validator: ToolValidator | None = None,
        default_timeout_seconds: float = 10.0,
    ) -> None:
        self.registry = registry
        self.permission_manager = permission_manager or PermissionManager()
        self.validator = validator or ToolValidator()
        self.default_timeout_seconds = default_timeout_seconds

    def execute(self, request: ToolRequest, confirmed: bool = False) -> ToolResult:
        """Executes a tool request after passing registry, permission, and validation checks."""
        start_time = time.perf_counter()
        logger.debug("[TOOL] name=%s args=%s status=START", request.tool_name, request.arguments)

        # 1. Lookup Tool in Registry
        if not self.registry.has_tool(request.tool_name):
            elapsed = (time.perf_counter() - start_time) * 1000
            res = ToolResult(
                success=False,
                tool_name=request.tool_name,
                error=f"Tool '{request.tool_name}' is not registered in Tool Engine.",
                execution_time_ms=elapsed,
            )
            logger.warning("[TOOL] name=%s result=FAILED error=%s", request.tool_name, res.error)
            return res

        try:
            registered_tool = self.registry.get(request.tool_name)
        except ToolRegistryError as e:
            elapsed = (time.perf_counter() - start_time) * 1000
            res = ToolResult(
                success=False,
                tool_name=request.tool_name,
                error=str(e),
                execution_time_ms=elapsed,
            )
            logger.warning("[TOOL] name=%s result=FAILED error=%s", request.tool_name, res.error)
            return res

        schema = registered_tool.schema

        # 2. Permission Evaluation
        decision = self.permission_manager.evaluate(schema, request.arguments, confirmed=confirmed)
        if not decision.allowed:
            elapsed = (time.perf_counter() - start_time) * 1000
            if decision.needs_confirmation:
                res = ToolResult(
                    success=False,
                    tool_name=request.tool_name,
                    error=decision.reason or "Confirmation required.",
                    execution_time_ms=elapsed,
                    metadata={
                        "needs_confirmation": True,
                        "confirmation_prompt": decision.confirmation_prompt,
                    },
                )
                logger.info("[TOOL] name=%s status=NEEDS_CONFIRMATION prompt=%s", request.tool_name, decision.confirmation_prompt)
                return res
            res = ToolResult(
                success=False,
                tool_name=request.tool_name,
                error=decision.reason or "Permission denied.",
                execution_time_ms=elapsed,
            )
            logger.warning("[TOOL] name=%s status=PERMISSION_DENIED error=%s", request.tool_name, res.error)
            return res

        # 3. Parameter Validation
        val_result = self.validator.validate(schema, request.arguments)
        if not val_result.valid:
            elapsed = (time.perf_counter() - start_time) * 1000
            res = ToolResult(
                success=False,
                tool_name=request.tool_name,
                error=val_result.error or "Invalid arguments.",
                execution_time_ms=elapsed,
            )
            logger.warning("[TOOL] name=%s status=VALIDATION_FAILED error=%s", request.tool_name, res.error)
            return res

        # 4. Timed Execution
        try:
            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
                future = executor.submit(registered_tool.handler, **request.arguments)
                raw_res = future.result(timeout=self.default_timeout_seconds)

            elapsed = (time.perf_counter() - start_time) * 1000

            # Normalize return value to ToolResult
            if isinstance(raw_res, ToolResult):
                raw_res.execution_time_ms = elapsed
                logger.info(
                    "[TOOL] name=%s success=%s verified=%s time_ms=%.1f",
                    request.tool_name,
                    raw_res.success,
                    raw_res.verified,
                    elapsed,
                )
                return raw_res
            else:
                res = ToolResult(
                    success=True,
                    tool_name=request.tool_name,
                    result=raw_res,
                    verified=True,
                    execution_time_ms=elapsed,
                )
                logger.info("[TOOL] name=%s success=True verified=True time_ms=%.1f", request.tool_name, elapsed)
                return res

        except concurrent.futures.TimeoutError:
            elapsed = (time.perf_counter() - start_time) * 1000
            res = ToolResult(
                success=False,
                tool_name=request.tool_name,
                error=f"Execution of tool '{request.tool_name}' timed out after {self.default_timeout_seconds}s.",
                execution_time_ms=elapsed,
            )
            logger.error("[TOOL] name=%s status=TIMEOUT error=%s", request.tool_name, res.error)
            return res
        except Exception as e:
            elapsed = (time.perf_counter() - start_time) * 1000
            res = ToolResult(
                success=False,
                tool_name=request.tool_name,
                error=f"Tool execution error: {str(e)}",
                execution_time_ms=elapsed,
            )
            logger.error("[TOOL] name=%s status=ERROR error=%s", request.tool_name, res.error)
            return res
