"""Tool Executor for safe, isolated, and timed execution of registered tools.

Phase 9: Centralized Privacy, Blackout, and Voice Security.
"""

from __future__ import annotations

import concurrent.futures
import contextvars
import time
from typing import Any

from backend.core.logging import get_logger
from backend.security.manager import get_security_manager
from backend.security.sanitizer import SecretSanitizer
from backend.security.types import AuthContext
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

    def execute(
        self,
        request: ToolRequest,
        confirmed: bool = False,
        auth_context: AuthContext | None = None,
    ) -> ToolResult:
        """Executes a tool request after passing registry, permission, and validation checks."""
        start_time = time.perf_counter()
        audit = get_security_manager().audit
        auth_method = "VOICE" if (auth_context and auth_context.is_voice_only) else ("DEVICE_AUTH" if (auth_context and auth_context.device_authenticated) else ("CONFIRMED" if confirmed else "NONE"))

        # 1. Audit Start
        audit.record_event(
            event_type="TOOL_INVOCATION",
            component="ToolExecutor",
            action=request.tool_name,
            status="START",
            auth_method=auth_method,
            metadata={"arguments": SecretSanitizer.sanitize_dict(request.arguments)},
        )

        # 2. Lookup Tool in Registry
        if not self.registry.has_tool(request.tool_name):
            elapsed = (time.perf_counter() - start_time) * 1000
            res = ToolResult(
                success=False,
                tool_name=request.tool_name,
                error=f"Tool '{request.tool_name}' is not registered in Tool Engine.",
                execution_time_ms=elapsed,
            )
            audit.record_event(
                event_type="TOOL_INVOCATION",
                component="ToolExecutor",
                action=request.tool_name,
                status="NOT_FOUND",
                auth_method=auth_method,
                metadata={"error": res.error},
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
            audit.record_event(
                event_type="TOOL_INVOCATION",
                component="ToolExecutor",
                action=request.tool_name,
                status="REGISTRY_ERROR",
                auth_method=auth_method,
                metadata={"error": str(e)},
            )
            logger.warning("[TOOL] name=%s result=FAILED error=%s", request.tool_name, res.error)
            return res

        schema = registered_tool.schema

        # 3. Permission Evaluation (Passing AuthContext)
        decision = self.permission_manager.evaluate(
            schema,
            request.arguments,
            confirmed=confirmed,
            auth_context=auth_context,
        )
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
                audit.record_event(
                    event_type="TOOL_INVOCATION",
                    component="ToolExecutor",
                    action=request.tool_name,
                    status="NEEDS_CONFIRMATION",
                    auth_method=auth_method,
                    metadata={"reason": decision.reason},
                )
                logger.info("[TOOL] name=%s status=NEEDS_CONFIRMATION prompt=%s", request.tool_name, decision.confirmation_prompt)
                return res

            if getattr(decision, "needs_device_auth", False):
                res = ToolResult(
                    success=False,
                    tool_name=request.tool_name,
                    error=decision.reason or "Device authentication required.",
                    execution_time_ms=elapsed,
                    metadata={"needs_device_auth": True},
                )
                audit.record_event(
                    event_type="TOOL_INVOCATION",
                    component="ToolExecutor",
                    action=request.tool_name,
                    status="NEEDS_DEVICE_AUTH",
                    auth_method=auth_method,
                    metadata={"reason": decision.reason},
                )
                logger.warning("[TOOL] name=%s status=NEEDS_DEVICE_AUTH error=%s", request.tool_name, res.error)
                return res

            res = ToolResult(
                success=False,
                tool_name=request.tool_name,
                error=decision.reason or "Permission denied.",
                execution_time_ms=elapsed,
            )
            audit.record_event(
                event_type="TOOL_INVOCATION",
                component="ToolExecutor",
                action=request.tool_name,
                status="PERMISSION_DENIED",
                auth_method=auth_method,
                metadata={"reason": decision.reason},
            )
            logger.warning("[TOOL] name=%s status=PERMISSION_DENIED error=%s", request.tool_name, res.error)
            return res

        # 4. Parameter Validation
        val_result = self.validator.validate(schema, request.arguments)
        if not val_result.valid:
            elapsed = (time.perf_counter() - start_time) * 1000
            res = ToolResult(
                success=False,
                tool_name=request.tool_name,
                error=val_result.error or "Invalid arguments.",
                execution_time_ms=elapsed,
            )
            audit.record_event(
                event_type="TOOL_INVOCATION",
                component="ToolExecutor",
                action=request.tool_name,
                status="VALIDATION_FAILED",
                auth_method=auth_method,
                metadata={"error": val_result.error},
            )
            logger.warning("[TOOL] name=%s status=VALIDATION_FAILED error=%s", request.tool_name, res.error)
            return res

        # 4b. Transactional Preference Provenance Validation
        if hasattr(self.validator, "validate_transactional_context"):
            tx_val = self.validator.validate_transactional_context(schema, request.arguments)
            if not tx_val.valid:
                elapsed = (time.perf_counter() - start_time) * 1000
                res = ToolResult(
                    success=False,
                    tool_name=request.tool_name,
                    error=tx_val.error or "Unconfirmed transactional action blocked.",
                    execution_time_ms=elapsed,
                )
                audit.record_event(
                    event_type="TOOL_INVOCATION",
                    component="ToolExecutor",
                    action=request.tool_name,
                    status="TRANSACTIONAL_VALIDATION_FAILED",
                    auth_method=auth_method,
                    metadata={"error": tx_val.error},
                )
                logger.warning("[TOOL] name=%s status=TRANSACTIONAL_VALIDATION_FAILED error=%s", request.tool_name, res.error)
                return res

        # 5. Timed Execution (propagate ContextVars into worker thread for ExecutionContext.bind_session)
        try:
            timeout_sec = (
                max(self.default_timeout_seconds, 25.0)
                if request.tool_name.startswith("browser_") and self.default_timeout_seconds >= 5.0
                else self.default_timeout_seconds
            )
            ctx_copy = contextvars.copy_context()
            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
                future = executor.submit(ctx_copy.run, registered_tool.handler, **request.arguments)
                raw_res = future.result(timeout=timeout_sec)

            elapsed = (time.perf_counter() - start_time) * 1000

            # Normalize return value to ToolResult
            if isinstance(raw_res, ToolResult):
                raw_res.execution_time_ms = elapsed
                audit.record_event(
                    event_type="TOOL_INVOCATION",
                    component="ToolExecutor",
                    action=request.tool_name,
                    status="SUCCESS" if raw_res.success else "FAILED",
                    auth_method=auth_method,
                    metadata={"verified": raw_res.verified, "execution_time_ms": elapsed},
                )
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
                audit.record_event(
                    event_type="TOOL_INVOCATION",
                    component="ToolExecutor",
                    action=request.tool_name,
                    status="SUCCESS",
                    auth_method=auth_method,
                    metadata={"verified": True, "execution_time_ms": elapsed},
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
            audit.record_event(
                event_type="TOOL_INVOCATION",
                component="ToolExecutor",
                action=request.tool_name,
                status="TIMEOUT",
                auth_method=auth_method,
                metadata={"timeout_s": self.default_timeout_seconds},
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
            audit.record_event(
                event_type="TOOL_INVOCATION",
                component="ToolExecutor",
                action=request.tool_name,
                status="ERROR",
                auth_method=auth_method,
                metadata={"error": str(e)},
            )
            logger.error("[TOOL] name=%s status=ERROR error=%s", request.tool_name, res.error)
            return res
