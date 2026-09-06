"""Built-in System Tools for date/time, safe math, system info, and app launching."""

from __future__ import annotations

import ast
import datetime
import operator
import platform
import subprocess
import sys
from typing import Any

from backend.tools.tool_schema import (
    PermissionLevel,
    ToolParameter,
    ToolResult,
    ToolSchema,
)

# Safe math AST parser (no arbitrary eval)
_SAFE_OPERATORS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
    ast.USub: operator.neg,
    ast.UAdd: operator.pos,
}


def _safe_eval_ast(node: ast.AST) -> float | int:
    if isinstance(node, ast.Expression):
        return _safe_eval_ast(node.body)
    elif isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    elif isinstance(node, ast.UnaryOp):
        op_type = type(node.op)
        if op_type in _SAFE_OPERATORS:
            return _SAFE_OPERATORS[op_type](_safe_eval_ast(node.operand))
    elif isinstance(node, ast.BinOp):
        op_type = type(node.op)
        if op_type in _SAFE_OPERATORS:
            left = _safe_eval_ast(node.left)
            right = _safe_eval_ast(node.right)
            return _SAFE_OPERATORS[op_type](left, right)
    raise ValueError("Expression contains unsupported operators or syntax.")


# App allowlist mapping friendly names to execution commands
APP_ALLOWLIST: dict[str, list[str]] = {
    "chrome": ["cmd", "/c", "start", "chrome"],
    "browser": ["cmd", "/c", "start", "chrome"],
    "edge": ["cmd", "/c", "start", "msedge"],
    "msedge": ["cmd", "/c", "start", "msedge"],
    "vscode": ["cmd", "/c", "start", "code"],
    "code": ["cmd", "/c", "start", "code"],
    "notepad": ["cmd", "/c", "start", "notepad"],
    "word": ["cmd", "/c", "start", "winword"],
    "winword": ["cmd", "/c", "start", "winword"],
    "powerpoint": ["cmd", "/c", "start", "powerpnt"],
    "powerpnt": ["cmd", "/c", "start", "powerpnt"],
    "excel": ["cmd", "/c", "start", "excel"],
    "calculator": ["cmd", "/c", "start", "calc"],
    "calc": ["cmd", "/c", "start", "calc"],
    "explorer": ["explorer"],
    "terminal": ["cmd", "/c", "start", "cmd"],
    "cmd": ["cmd", "/c", "start", "cmd"],
}

# --- Tool Handlers ---


def get_time_handler(timezone: str = "local") -> ToolResult:
    """Returns current date and time."""
    now = datetime.datetime.now()
    formatted = now.strftime("%Y-%m-%d %I:%M:%S %p")
    return ToolResult(
        success=True,
        tool_name="get_time",
        result=f"Current time ({timezone}): {formatted}",
        verified=True,
    )


def get_date_handler() -> ToolResult:
    """Returns current formatted date and day of week."""
    now = datetime.datetime.now()
    formatted = now.strftime("%A, %B %d, %Y")
    return ToolResult(
        success=True,
        tool_name="get_date",
        result=f"Today is {formatted}",
        verified=True,
    )


def calculate_handler(expression: str) -> ToolResult:
    """Safely evaluates mathematical expressions using AST parsing."""
    try:
        cleaned = expression.strip()
        parsed_ast = ast.parse(cleaned, mode="eval")
        res = _safe_eval_ast(parsed_ast)
        return ToolResult(
            success=True,
            tool_name="calculate",
            result=f"{expression} = {res}",
            verified=True,
        )
    except Exception as e:
        return ToolResult(
            success=False,
            tool_name="calculate",
            error=f"Failed to calculate expression '{expression}': {e}",
            verified=False,
        )


def get_system_info_handler() -> ToolResult:
    """Returns safe platform and system information."""
    info = {
        "os": platform.system(),
        "os_version": platform.version(),
        "architecture": platform.machine(),
        "python_version": sys.version.split()[0],
    }
    summary = f"OS: {info['os']} ({info['architecture']}), Python: {info['python_version']}"
    return ToolResult(
        success=True,
        tool_name="get_system_info",
        result=summary,
        verified=True,
        metadata=info,
    )


def open_application_handler(application: str) -> ToolResult:
    """Opens an application from the approved allowlist and verifies window launch."""
    import time

    app_key = application.strip().lower()
    if app_key not in APP_ALLOWLIST:
        return ToolResult(
            success=False,
            tool_name="open_application",
            error=f"Application '{application}' is not in the allowed application list. Allowed: {list(APP_ALLOWLIST.keys())}",
            verified=False,
        )
    cmd = APP_ALLOWLIST[app_key]
    try:
        proc = subprocess.Popen(cmd, shell=False)
        time.sleep(0.5)

        # Verification via pygetwindow if available
        window_found = False
        try:
            import pygetwindow as gw

            for _ in range(5):
                all_wins = gw.getAllWindows()
                matching = [w for w in all_wins if app_key in w.title.lower()]
                if matching:
                    window_found = True
                    break
                time.sleep(0.3)
        except Exception:
            pass

        verified_status = window_found or (proc.poll() is None)
        return ToolResult(
            success=True,
            tool_name="open_application",
            result=f"Application '{app_key}' launched successfully.",
            verified=verified_status,
            metadata={"window_verified": window_found, "app": app_key},
        )
    except Exception as e:
        return ToolResult(
            success=False,
            tool_name="open_application",
            error=f"Failed to launch application '{app_key}': {e}",
            verified=False,
        )


# --- Tool Schemas ---

GET_TIME_SCHEMA = ToolSchema(
    name="get_time",
    description="Get the current time",
    permission_level=PermissionLevel.READ_ONLY,
    parameters=[
        ToolParameter(
            name="timezone",
            type="string",
            description="Timezone name (default: local)",
            required=False,
            default="local",
        )
    ],
)

GET_DATE_SCHEMA = ToolSchema(
    name="get_date",
    description="Get current date and day of week",
    permission_level=PermissionLevel.READ_ONLY,
    parameters=[],
)

CALCULATE_SCHEMA = ToolSchema(
    name="calculate",
    description="Safely evaluate a mathematical expression",
    permission_level=PermissionLevel.READ_ONLY,
    parameters=[
        ToolParameter(
            name="expression",
            type="string",
            description="Mathematical expression (e.g. '15 * 4 + 10')",
            required=True,
        )
    ],
)

GET_SYSTEM_INFO_SCHEMA = ToolSchema(
    name="get_system_info",
    description="Get operating system and system info",
    permission_level=PermissionLevel.READ_ONLY,
    parameters=[],
)

OPEN_APPLICATION_SCHEMA = ToolSchema(
    name="open_application",
    description="Open a desktop application (notepad, word, powerpoint, excel, chrome, edge, vscode, calculator, explorer, etc.)",
    permission_level=PermissionLevel.LOW_RISK,
    parameters=[
        ToolParameter(
            name="application",
            type="string",
            description="Application to open (notepad, word, powerpoint, excel, chrome, edge, vscode, calculator, explorer)",
            required=True,
        )
    ],
)
