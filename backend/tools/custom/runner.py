"""Execution runner for Custom Tools enforcing safety boundaries and observable verification."""

from __future__ import annotations

import json
import os
import platform
import re
import shutil
import socket
import sys
import time
from datetime import datetime, timezone
from typing import Any, Callable
from urllib.parse import quote, urlencode, urlparse
import urllib.request
import urllib.error

from backend.core.logging import get_logger
from backend.tools.custom.models import (
    CustomTool,
    CustomToolType,
    HttpActionConfig,
    SystemActionConfig,
    WorkflowConfig,
    WorkflowStep,
)
from backend.tools.custom.validator import (
    PLACEHOLDER_REGEX,
    SAFE_SYSTEM_ACTIONS,
    CustomToolValidator,
)
from backend.tools.tool_schema import ToolRequest, ToolResult

logger = get_logger(__name__)

SENSITIVE_HEADER_KEYS = frozenset(
    {"authorization", "x-api-key", "api-key", "token", "secret", "cookie", "set-cookie"}
)


class CustomToolRunner:
    """Orchestrates execution of HTTP requests, system actions, and structured workflows."""

    def __init__(
        self,
        validator: CustomToolValidator | None = None,
        http_requester: Callable[[str, str, dict[str, str], bytes | None, float], tuple[int, dict[str, str], str]] | None = None,
    ) -> None:
        self.validator = validator or CustomToolValidator()
        self._http_requester = http_requester or self._default_http_requester

    def execute(
        self,
        tool: CustomTool,
        arguments: dict[str, Any],
        tool_executor: Any = None,  # Optional ToolExecutor instance for workflows
    ) -> ToolResult:
        """Executes a custom tool and returns a verified ToolResult."""
        start_time = time.perf_counter()

        if not tool.is_enabled:
            return ToolResult(
                success=False,
                tool_name=tool.name,
                error=f"Custom tool '{tool.name}' is currently disabled.",
                verified=False,
            )

        try:
            if tool.tool_type == CustomToolType.HTTP_REQUEST:
                return self._execute_http(tool, arguments, start_time)
            elif tool.tool_type == CustomToolType.SYSTEM_ACTION:
                return self._execute_system_action(tool, arguments, start_time)
            elif tool.tool_type == CustomToolType.WORKFLOW:
                return self._execute_workflow(tool, arguments, tool_executor, start_time)
            else:
                return ToolResult(
                    success=False,
                    tool_name=tool.name,
                    error=f"Unsupported custom tool type '{tool.tool_type}'.",
                    verified=False,
                )
        except Exception as e:
            elapsed = (time.perf_counter() - start_time) * 1000
            logger.error("[CUSTOM_TOOL] Error executing '%s': %s", tool.name, e)
            return ToolResult(
                success=False,
                tool_name=tool.name,
                error=f"Custom tool execution failed: {str(e)}",
                execution_time_ms=elapsed,
                verified=False,
            )

    # -------------------------------------------------------------------------
    # 1. HTTP REQUEST EXECUTION
    # -------------------------------------------------------------------------

    def _execute_http(
        self, tool: CustomTool, arguments: dict[str, Any], start_time: float
    ) -> ToolResult:
        config = tool.http_config
        if not config:
            return ToolResult(
                success=False,
                tool_name=tool.name,
                error="Missing HTTP configuration.",
                verified=False,
            )

        # 1. Resolve URL template
        resolved_url = self._interpolate_string(config.url_template, arguments, url_encode=True)

        # 2. CRITICAL: Validate the FINAL resolved URL immediately before request
        safe, reason = self.validator.is_safe_resolved_url(resolved_url)
        if not safe:
            elapsed = (time.perf_counter() - start_time) * 1000
            logger.warning("[CUSTOM_TOOL] SSRF block for '%s': URL '%s' rejected (%s)", tool.name, resolved_url, reason)
            return ToolResult(
                success=False,
                tool_name=tool.name,
                error=f"Security violation: Final resolved URL is prohibited ({reason}).",
                execution_time_ms=elapsed,
                verified=False,
            )

        # 3. Resolve Headers
        resolved_headers: dict[str, str] = {}
        for k, v in config.headers.items():
            resolved_headers[k] = self._interpolate_string(v, arguments, url_encode=False)

        # 4. Resolve Body Payload
        body_bytes: bytes | None = None
        if config.body_template is not None:
            if isinstance(config.body_template, dict):
                body_str = json.dumps(self._interpolate_dict(config.body_template, arguments))
            else:
                body_str = self._interpolate_string(str(config.body_template), arguments, url_encode=False)
            body_bytes = body_str.encode("utf-8")
            if "Content-Type" not in resolved_headers and "content-type" not in resolved_headers:
                resolved_headers["Content-Type"] = "application/json"

        # 5. Execute HTTP Request via bounded requester
        method = config.method.value
        try:
            status_code, resp_headers, resp_text = self._http_requester(
                resolved_url,
                method,
                resolved_headers,
                body_bytes,
                config.timeout_seconds,
            )
        except Exception as req_err:
            elapsed = (time.perf_counter() - start_time) * 1000
            return ToolResult(
                success=False,
                tool_name=tool.name,
                error=f"HTTP request error: {str(req_err)}",
                execution_time_ms=elapsed,
                verified=False,
            )

        elapsed = (time.perf_counter() - start_time) * 1000

        # Parse JSON if possible
        parsed_body: Any = resp_text
        try:
            parsed_body = json.loads(resp_text)
        except Exception:
            pass

        # 6. Verification: verify status code
        is_verified = status_code in config.allowed_status_codes
        success = is_verified

        sanitized_headers = self._sanitize_headers(resp_headers)

        payload = {
            "status_code": status_code,
            "data": parsed_body,
            "headers": sanitized_headers,
        }

        if not is_verified:
            return ToolResult(
                success=False,
                tool_name=tool.name,
                result=payload,
                error=f"HTTP status {status_code} not in allowed status codes {config.allowed_status_codes}.",
                execution_time_ms=elapsed,
                verified=False,
                metadata={"url": resolved_url, "method": method, "status_code": status_code},
            )

        return ToolResult(
            success=True,
            tool_name=tool.name,
            result=payload,
            execution_time_ms=elapsed,
            verified=True,
            metadata={"url": resolved_url, "method": method, "status_code": status_code},
        )

    def _default_http_requester(
        self,
        url: str,
        method: str,
        headers: dict[str, str],
        body: bytes | None,
        timeout: float,
    ) -> tuple[int, dict[str, str], str]:
        """Standard library urllib HTTP implementation with timeout and size caps."""
        req = urllib.request.Request(url, data=body, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as response:
                status_code = response.status
                resp_headers = dict(response.headers)
                raw_data = response.read(1_048_576)  # 1MB limit
                resp_text = raw_data.decode("utf-8", errors="replace")
                return status_code, resp_headers, resp_text
        except urllib.error.HTTPError as e:
            resp_headers = dict(e.headers) if e.headers else {}
            raw_data = e.read(1_048_576) if e.fp else b""
            resp_text = raw_data.decode("utf-8", errors="replace")
            return e.code, resp_headers, resp_text

    # -------------------------------------------------------------------------
    # 2. SYSTEM ACTION EXECUTION
    # -------------------------------------------------------------------------

    def _execute_system_action(
        self, tool: CustomTool, arguments: dict[str, Any], start_time: float
    ) -> ToolResult:
        config = tool.system_config
        if not config:
            return ToolResult(
                success=False,
                tool_name=tool.name,
                error="Missing system configuration.",
                verified=False,
            )

        action = config.action_type
        if action not in SAFE_SYSTEM_ACTIONS:
            return ToolResult(
                success=False,
                tool_name=tool.name,
                error=f"Prohibited system action '{action}'.",
                verified=False,
            )

        merged_args = {**config.parameters, **arguments}

        if action == "system_info":
            result_data = {
                "platform": platform.platform(),
                "python_version": sys.version.split()[0],
                "cpu_count": os.cpu_count() or 1,
                "machine": platform.machine(),
            }
            try:
                import psutil  # type: ignore
                result_data["cpu_percent"] = psutil.cpu_percent(interval=None)
                result_data["virtual_memory_percent"] = psutil.virtual_memory().percent
            except Exception:
                pass
            verified = True

        elif action == "network_check":
            host = merged_args.get("host", "8.8.8.8")
            port = int(merged_args.get("port", 53))
            timeout = float(merged_args.get("timeout", 3.0))

            t0 = time.perf_counter()
            try:
                with socket.create_connection((host, port), timeout=timeout):
                    latency_ms = (time.perf_counter() - t0) * 1000
                    result_data = {
                        "host": host,
                        "port": port,
                        "reachable": True,
                        "latency_ms": round(latency_ms, 2),
                    }
                    verified = True
            except Exception as net_err:
                result_data = {
                    "host": host,
                    "port": port,
                    "reachable": False,
                    "error": str(net_err),
                }
                verified = False

        elif action == "disk_usage":
            path = merged_args.get("path", ".")
            total, used, free = shutil.disk_usage(path)
            result_data = {
                "path": path,
                "total_bytes": total,
                "used_bytes": used,
                "free_bytes": free,
                "percent_used": round((used / total) * 100, 2) if total > 0 else 0,
            }
            verified = True

        elif action == "datetime_now":
            now_utc = datetime.now(timezone.utc)
            result_data = {
                "iso": now_utc.isoformat(),
                "timestamp": now_utc.timestamp(),
                "utc_date": now_utc.strftime("%Y-%m-%d"),
                "utc_time": now_utc.strftime("%H:%M:%S"),
            }
            verified = True
        else:
            return ToolResult(
                success=False,
                tool_name=tool.name,
                error=f"Unknown system action '{action}'.",
                verified=False,
            )

        elapsed = (time.perf_counter() - start_time) * 1000
        return ToolResult(
            success=verified,
            tool_name=tool.name,
            result=result_data,
            execution_time_ms=elapsed,
            verified=verified,
        )

    # -------------------------------------------------------------------------
    # 3. WORKFLOW EXECUTION
    # -------------------------------------------------------------------------

    def _execute_workflow(
        self,
        tool: CustomTool,
        arguments: dict[str, Any],
        tool_executor: Any,
        start_time: float,
    ) -> ToolResult:
        config = tool.workflow_config
        if not config:
            return ToolResult(
                success=False,
                tool_name=tool.name,
                error="Missing workflow configuration.",
                verified=False,
            )

        if tool_executor is None:
            return ToolResult(
                success=False,
                tool_name=tool.name,
                error="ToolExecutor instance is required to run workflow tools.",
                verified=False,
            )

        context: dict[str, Any] = dict(arguments)
        step_results: dict[str, Any] = {}

        for step in config.steps:
            # Resolve arguments for this step
            resolved_step_args = self._resolve_step_arguments(step.arguments, context)

            logger.debug(
                "[CUSTOM_TOOL_WORKFLOW] Running step '%s' (tool: %s) with args: %s",
                step.step_id,
                step.tool_name,
                resolved_step_args,
            )

            # Invoke step via ToolExecutor (guaranteeing permissions, confirmation, and timeout)
            req = ToolRequest(tool_name=step.tool_name, arguments=resolved_step_args)
            step_result: ToolResult = tool_executor.execute(req)

            step_results[step.step_id] = {
                "success": step_result.success,
                "tool_name": step.tool_name,
                "result": step_result.result,
                "error": step_result.error,
                "verified": step_result.verified,
            }

            # Put in context for subsequent steps
            context[step.step_id] = {
                "result": step_result.result,
                "success": step_result.success,
            }

            # Verify intermediate outcome
            if not step_result.success and step.stop_on_failure:
                elapsed = (time.perf_counter() - start_time) * 1000
                return ToolResult(
                    success=False,
                    tool_name=tool.name,
                    error=f"Workflow step '{step.step_id}' failed: {step_result.error}",
                    execution_time_ms=elapsed,
                    verified=False,
                    metadata={"step_results": step_results, "failed_step": step.step_id},
                )

        elapsed = (time.perf_counter() - start_time) * 1000

        # Determine final payload
        if config.output_mapping:
            final_output = self._resolve_template_value(config.output_mapping, context)
        else:
            final_output = {sid: data["result"] for sid, data in step_results.items()}

        all_verified = all(data.get("verified", False) for data in step_results.values())

        return ToolResult(
            success=True,
            tool_name=tool.name,
            result=final_output,
            execution_time_ms=elapsed,
            verified=all_verified,
            metadata={"step_results": step_results},
        )

    # -------------------------------------------------------------------------
    # TEMPLATE & VARIABLE RESOLUTION HELPERS
    # -------------------------------------------------------------------------

    def _interpolate_string(
        self, template: str, context: dict[str, Any], url_encode: bool = False
    ) -> str:
        """Replaces {param} placeholders in string with values from context."""
        def repl(match: re.Match[str]) -> str:
            path = match.group(1)
            val = self._extract_dotted_path(path, context)
            if val is None:
                return ""
            str_val = str(val)
            if url_encode:
                return quote(str_val, safe="")
            return str_val

        return PLACEHOLDER_REGEX.sub(repl, template)

    def _interpolate_dict(
        self, d: dict[str, Any], context: dict[str, Any]
    ) -> dict[str, Any]:
        """Recursively interpolates placeholders in dict values."""
        res: dict[str, Any] = {}
        for k, v in d.items():
            if isinstance(v, str):
                # If value is exact placeholder like "{step_1.result}", extract raw object
                m = re.fullmatch(r"\{([a-zA-Z0-9_]+(?:\.[a-zA-Z0-9_]+)*)\}", v)
                if m:
                    res[k] = self._extract_dotted_path(m.group(1), context)
                else:
                    res[k] = self._interpolate_string(v, context, url_encode=False)
            elif isinstance(v, dict):
                res[k] = self._interpolate_dict(v, context)
            elif isinstance(v, list):
                res[k] = [
                    self._interpolate_dict(item, context) if isinstance(item, dict)
                    else (self._interpolate_string(item, context, url_encode=False) if isinstance(item, str) else item)
                    for item in v
                ]
            else:
                res[k] = v
        return res

    def _resolve_step_arguments(
        self, arguments: dict[str, Any], context: dict[str, Any]
    ) -> dict[str, Any]:
        """Resolves argument expressions for a workflow step."""
        resolved: dict[str, Any] = {}
        for k, v in arguments.items():
            if isinstance(v, str):
                # Check for single placeholder like "{query}" or "{step_1.result.text}"
                m = re.fullmatch(r"\{([a-zA-Z0-9_]+(?:\.[a-zA-Z0-9_]+)*)\}", v.strip())
                if m:
                    resolved[k] = self._extract_dotted_path(m.group(1), context)
                else:
                    resolved[k] = self._interpolate_string(v, context, url_encode=False)
            elif isinstance(v, dict):
                resolved[k] = self._interpolate_dict(v, context)
            else:
                resolved[k] = v
        return resolved

    def _resolve_template_value(self, expr: str, context: dict[str, Any]) -> Any:
        m = re.fullmatch(r"\{([a-zA-Z0-9_]+(?:\.[a-zA-Z0-9_]+)*)\}", expr.strip())
        if m:
            return self._extract_dotted_path(m.group(1), context)
        return self._interpolate_string(expr, context, url_encode=False)

    def _extract_dotted_path(self, path: str, context: dict[str, Any]) -> Any:
        """Walks nested dictionaries/attributes for a dotted path like step_1.result.data."""
        parts = path.split(".")
        current: Any = context
        for part in parts:
            if current is None:
                return None
            if isinstance(current, dict):
                current = current.get(part)
            elif hasattr(current, part):
                current = getattr(current, part)
            else:
                return None
        return current

    def _sanitize_headers(self, headers: dict[str, str]) -> dict[str, str]:
        """Redacts sensitive credentials from headers for safe logging/metadata."""
        sanitized: dict[str, str] = {}
        for k, v in headers.items():
            if k.lower() in SENSITIVE_HEADER_KEYS:
                sanitized[k] = "[REDACTED]"
            else:
                sanitized[k] = v
        return sanitized
