"""Validation and security policy engine for user-defined Custom Tools."""

from __future__ import annotations

import ipaddress
import re
import socket
from typing import Any
from urllib.parse import urlparse

from pydantic import BaseModel, Field

from backend.tools.custom.models import (
    CustomTool,
    CustomToolType,
    HttpActionConfig,
    SystemActionConfig,
    WorkflowConfig,
)

# Strict allowlist of permitted system action identifiers
SAFE_SYSTEM_ACTIONS: frozenset[str] = frozenset(
    {"system_info", "network_check", "disk_usage", "datetime_now"}
)

# Dangerous tokens and shell patterns prohibited in any text field
FORBIDDEN_CODE_TOKENS: tuple[str, ...] = (
    "eval(",
    "exec(",
    "__import__",
    "subprocess",
    "os.system",
    "os.popen",
    "os.spawn",
    "pty.",
    "shutil.rmtree",
    "ctypes.",
    "__builtins__",
    "importlib",
    ";",
    "&&",
    "||",
    "`",
    "$(",
    ">",
    "<",
    "|",
)

# Regex to extract placeholders like {city} or {step_1.result.data}
PLACEHOLDER_REGEX = re.compile(r"\{([a-zA-Z0-9_]+(?:\.[a-zA-Z0-9_]+)*)\}")


class CustomToolValidationResult(BaseModel):
    """Encapsulates outcome of a CustomTool validation check."""

    is_valid: bool = Field(..., description="True if custom tool complies with all safety rules")
    errors: list[str] = Field(default_factory=list, description="List of detected validation errors")
    warnings: list[str] = Field(default_factory=list, description="Non-fatal warnings or advisories")


class CustomToolValidator:
    """Deterministic validation and safety analysis for custom tool definitions."""

    def __init__(self, allow_private_ips: bool = False) -> None:
        self.allow_private_ips = allow_private_ips

    def validate(
        self, tool: CustomTool, existing_registered_tools: set[str] | None = None
    ) -> CustomToolValidationResult:
        """Thoroughly checks a CustomTool definition against all safety rules."""
        errors: list[str] = []
        warnings: list[str] = []

        # 1. Name & Description Validation
        if not tool.name or not tool.name.isidentifier():
            errors.append(
                f"Tool name '{tool.name}' is invalid. Must be a non-empty valid identifier (alphanumeric and underscores)."
            )

        if len(tool.name) > 64:
            errors.append(f"Tool name '{tool.name}' exceeds maximum length of 64 characters.")

        if not tool.description or not tool.description.strip():
            errors.append("Tool description cannot be empty.")

        # 2. Dangerous Code and Shell Tokens Scan
        dangerous_match = self._scan_forbidden_tokens(tool)
        if dangerous_match:
            errors.append(f"Dangerous token or shell metacharacter detected: '{dangerous_match}'.")

        # 3. Parameters Validation
        param_names = set()
        for p in tool.parameters:
            if not p.name or not p.name.isidentifier():
                errors.append(f"Parameter name '{p.name}' is invalid. Must be a valid identifier.")
            if p.name in param_names:
                errors.append(f"Duplicate parameter name '{p.name}' declared.")
            param_names.add(p.name)

        # 4. Type-Specific Validation
        if tool.tool_type == CustomToolType.HTTP_REQUEST:
            if not tool.http_config:
                errors.append("Missing http_config for tool_type HTTP_REQUEST.")
            else:
                self._validate_http_config(tool.http_config, param_names, errors, warnings)

        elif tool.tool_type == CustomToolType.SYSTEM_ACTION:
            if not tool.system_config:
                errors.append("Missing system_config for tool_type SYSTEM_ACTION.")
            else:
                self._validate_system_config(tool.system_config, errors)

        elif tool.tool_type == CustomToolType.WORKFLOW:
            if not tool.workflow_config:
                errors.append("Missing workflow_config for tool_type WORKFLOW.")
            else:
                self._validate_workflow_config(
                    tool.name,
                    tool.workflow_config,
                    param_names,
                    existing_registered_tools or set(),
                    errors,
                )
        else:
            errors.append(f"Unsupported tool type '{tool.tool_type}'.")

        return CustomToolValidationResult(
            is_valid=len(errors) == 0, errors=errors, warnings=warnings
        )

    def _scan_forbidden_tokens(self, tool: CustomTool) -> str | None:
        """Scans all string values in tool definition for forbidden tokens."""
        strings_to_check: list[str] = [
            tool.name,
            tool.description,
        ]

        if tool.http_config:
            strings_to_check.append(tool.http_config.url_template)
            strings_to_check.extend(tool.http_config.headers.keys())
            strings_to_check.extend(tool.http_config.headers.values())
            if isinstance(tool.http_config.body_template, str):
                strings_to_check.append(tool.http_config.body_template)

        if tool.system_config:
            strings_to_check.append(tool.system_config.action_type)

        if tool.workflow_config:
            for step in tool.workflow_config.steps:
                strings_to_check.append(step.tool_name)
                for val in step.arguments.values():
                    if isinstance(val, str):
                        strings_to_check.append(val)
            if tool.workflow_config.output_mapping:
                strings_to_check.append(tool.workflow_config.output_mapping)

        for text in strings_to_check:
            for token in FORBIDDEN_CODE_TOKENS:
                if token in text:
                    return token
        return None

    def _validate_http_config(
        self,
        config: HttpActionConfig,
        declared_params: set[str],
        errors: list[str],
        warnings: list[str],
    ) -> None:
        """Validates HTTP action configuration and SSRF protections."""
        url_template = config.url_template
        if not url_template or not url_template.strip():
            errors.append("HTTP url_template cannot be empty.")
            return

        # Check scheme
        parsed = urlparse(url_template.strip())
        if parsed.scheme.lower() not in ("http", "https"):
            errors.append(
                f"Invalid URL scheme '{parsed.scheme}'. Only 'http' and 'https' are allowed."
            )
            return

        # Check host
        host = parsed.hostname
        if not host:
            errors.append("Invalid URL: missing hostname.")
            return

        # Check static SSRF/private address if URL is static (doesn't contain host placeholder)
        if not re.search(r"\{[a-zA-Z0-9_]+\}", host):
            is_safe, reason = self.is_safe_host(host)
            if not is_safe:
                errors.append(f"SSRF violation: Host '{host}' is prohibited ({reason}).")

        # Validate placeholder variables exist in declared_params
        template_strings = [url_template]
        template_strings.extend(config.headers.values())
        if isinstance(config.body_template, str):
            template_strings.append(config.body_template)

        for text in template_strings:
            placeholders = PLACEHOLDER_REGEX.findall(text)
            for ph in placeholders:
                root_var = ph.split(".")[0]
                if root_var not in declared_params:
                    errors.append(
                        f"Placeholder '{{{ph}}}' does not match any declared tool parameter."
                    )

    def _validate_system_config(self, config: SystemActionConfig, errors: list[str]) -> None:
        """Validates system action configuration against strict allowlist."""
        if config.action_type not in SAFE_SYSTEM_ACTIONS:
            errors.append(
                f"System action '{config.action_type}' is not allowed. Permitted actions: {sorted(SAFE_SYSTEM_ACTIONS)}."
            )

    def _validate_workflow_config(
        self,
        tool_name: str,
        config: WorkflowConfig,
        declared_params: set[str],
        existing_registered_tools: set[str],
        errors: list[str],
    ) -> None:
        """Validates workflow composition, cycle prevention, and step references."""
        if not config.steps:
            errors.append("Workflow must contain at least one step.")
            return

        if len(config.steps) > config.max_steps:
            errors.append(
                f"Workflow contains {len(config.steps)} steps, exceeding maximum of {config.max_steps}."
            )

        seen_step_ids: set[str] = set()

        for idx, step in enumerate(config.steps):
            if not step.step_id or not step.step_id.isidentifier():
                errors.append(
                    f"Step #{idx+1} has invalid step_id '{step.step_id}'. Must be a valid identifier."
                )

            if step.step_id in seen_step_ids:
                errors.append(f"Duplicate step_id '{step.step_id}' found in workflow.")
            seen_step_ids.add(step.step_id)

            # Self-call prohibition
            if step.tool_name == tool_name:
                errors.append(
                    f"Workflow recursion/self-call detected: Step '{step.step_id}' calls parent tool '{tool_name}'."
                )

            # Check argument placeholder dependencies
            for arg_key, arg_val in step.arguments.items():
                if isinstance(arg_val, str):
                    for ph in PLACEHOLDER_REGEX.findall(arg_val):
                        parts = ph.split(".")
                        root_ref = parts[0]
                        # Must be either a declared parameter or a preceding step id
                        if root_ref in declared_params:
                            continue
                        elif root_ref in seen_step_ids and root_ref != step.step_id:
                            continue
                        elif root_ref == step.step_id:
                            errors.append(
                                f"Circular reference: Step '{step.step_id}' references its own output '{{{ph}}}'."
                            )
                        else:
                            errors.append(
                                f"Invalid placeholder reference '{{{ph}}}' in step '{step.step_id}'. Reference must be a declared tool parameter or an earlier step."
                            )

        # Validate final output mapping
        if config.output_mapping:
            for ph in PLACEHOLDER_REGEX.findall(config.output_mapping):
                parts = ph.split(".")
                root_ref = parts[0]
                if root_ref not in declared_params and root_ref not in seen_step_ids:
                    errors.append(
                        f"output_mapping references unknown parameter or step '{{{ph}}}'."
                    )

    def is_safe_host(self, host: str) -> tuple[bool, str | None]:
        """Validates that a hostname or IP address does not point to internal/private infrastructure."""
        if self.allow_private_ips:
            return True, None

        host_lower = host.lower().strip()

        # Reject obvious loopback names
        if host_lower in ("localhost", "localhost.localdomain", "ip6-localhost", "ip6-loopback"):
            return False, "loopback address"

        # Check IP literal or resolve hostname
        try:
            ip = ipaddress.ip_address(host_lower)
            return self._is_safe_ip(ip)
        except ValueError:
            # It's a hostname, check known blocked domains
            if host_lower.endswith(".local") or host_lower.endswith(".internal"):
                return False, "internal domain suffix"
            return True, None

    def is_safe_resolved_url(self, resolved_url: str) -> tuple[bool, str | None]:
        """Runtime validator to be called immediately before executing an HTTP request."""
        try:
            parsed = urlparse(resolved_url)
            if parsed.scheme.lower() not in ("http", "https"):
                return False, f"Prohibited scheme: {parsed.scheme}"

            host = parsed.hostname
            if not host:
                return False, "Missing hostname"

            # Check hostname safety
            safe_host, reason = self.is_safe_host(host)
            if not safe_host:
                return False, f"Prohibited host: {reason}"

            # Check if resolved host is an IP or DNS resolves to private IP
            if not self.allow_private_ips:
                try:
                    # Check DNS resolution
                    addr_info = socket.getaddrinfo(host, None)
                    for family, _, _, _, sockaddr in addr_info:
                        ip_str = sockaddr[0]
                        ip = ipaddress.ip_address(ip_str)
                        safe_ip, ip_reason = self._is_safe_ip(ip)
                        if not safe_ip:
                            return False, f"Host resolves to prohibited IP {ip_str} ({ip_reason})"
                except (socket.gaierror, ValueError):
                    pass

            return True, None
        except Exception as e:
            return False, f"URL parse failure: {str(e)}"

    def _is_safe_ip(self, ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> tuple[bool, str | None]:
        """Checks if an IP address belongs to private/reserved ranges."""
        if ip.is_loopback:
            return False, "loopback address"
        if ip.is_private:
            return False, "private network range"
        if ip.is_link_local:
            return False, "link-local address"
        if ip.is_reserved:
            return False, "reserved address"
        if ip.is_unspecified:
            return False, "unspecified address"
        # Check AWS/cloud metadata address
        if str(ip) == "169.254.169.254":
            return False, "cloud metadata service address"
        return True, None
