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
    "word": ["cmd", "/c", "start", "winword", "/w"],
    "winword": ["cmd", "/c", "start", "winword", "/w"],
    "powerpoint": ["cmd", "/c", "start", "powerpnt"],
    "powerpnt": ["cmd", "/c", "start", "powerpnt"],
    "excel": ["cmd", "/c", "start", "excel"],
    "calculator": ["cmd", "/c", "start", "calc"],
    "calc": ["cmd", "/c", "start", "calc"],
    "explorer": ["explorer"],
    "terminal": ["cmd", "/c", "start", "cmd"],
    "cmd": ["cmd", "/c", "start", "cmd"],
}

APP_TITLE_PATTERNS: dict[str, list[str]] = {
    "notepad": ["notepad"],
    "chrome": ["chrome", "google chrome"],
    "browser": ["chrome", "edge", "browser"],
    "edge": ["edge", "microsoft edge"],
    "msedge": ["edge", "microsoft edge"],
    "vscode": ["visual studio code", "code"],
    "code": ["visual studio code", "code"],
    "word": ["word", "winword"],
    "winword": ["word", "winword"],
    "powerpoint": ["powerpoint", "powerpnt"],
    "powerpnt": ["powerpoint", "powerpnt"],
    "excel": ["excel"],
    "calculator": ["calculator", "calc"],
    "calc": ["calculator", "calc"],
    "explorer": ["file explorer", "explorer"],
    "cmd": ["command prompt", "cmd"],
    "terminal": ["terminal", "command prompt", "powershell"],
}


def wait_for_window_active(patterns: list[str], timeout: float = 1.5, poll_interval: float = 0.03) -> bool:
    """Event-driven poll waiting for a matching window to appear and be active."""
    import time
    try:
        import pygetwindow as gw
        t_start = time.perf_counter()
        while time.perf_counter() - t_start < timeout:
            for w in gw.getAllWindows():
                if any(p in w.title.lower() for p in patterns):
                    return True
            time.sleep(poll_interval)
    except Exception:
        pass
    return False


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
    app_key = application.strip().lower()
    if app_key not in APP_ALLOWLIST:
        return ToolResult(
            success=False,
            tool_name="open_application",
            error=f"Application '{application}' is not in the allowed application list. Allowed: {list(APP_ALLOWLIST.keys())}",
            verified=False,
        )

    # For Word and PowerPoint, use document tools to ensure an active blank document/presentation is immediately available
    if app_key in ("word", "winword"):
        try:
            from backend.tools.tools.document_tools import create_word_document_handler
            doc_res = create_word_document_handler()
            if doc_res.success:
                return ToolResult(
                    success=True,
                    tool_name="open_application",
                    result="Application 'word' opened with a new blank document ready for editing.",
                    verified=True,
                    metadata={"window_verified": True, "app": app_key, "document_created": True},
                )
        except Exception:
            pass

    cmd = APP_ALLOWLIST[app_key]
    try:
        proc = subprocess.Popen(cmd, shell=False)

        patterns = APP_TITLE_PATTERNS.get(app_key, [app_key])
        from backend.tools.task_verifier import TaskVerifier
        v_res = TaskVerifier.verify_app_opened(
            app_key=app_key,
            expected_patterns=patterns,
            pid=proc.pid if proc else None,
            timeout=1.5,
            action="open_application",
        )
        meta = v_res.to_dict()
        meta.update({"app": app_key, "pid": proc.pid if proc else None})

        return ToolResult(
            success=True,
            tool_name="open_application",
            result=f"Application '{app_key}' launched successfully." if v_res.verified else f"Application '{app_key}' process spawned, but window state could not be verified.",
            verified=v_res.verified,
            metadata=meta,
        )
    except Exception as e:
        return ToolResult(
            success=False,
            tool_name="open_application",
            error=f"Failed to launch application '{app_key}': {e}",
            verified=False,
        )


def close_application_handler(application: str = "", app_name: str = "") -> ToolResult:
    """Closes an active desktop application window and verifies it is closed."""
    import time
    target_app = (application or app_name).strip()
    app_key = target_app.lower()
    patterns = APP_TITLE_PATTERNS.get(app_key, [app_key])

    # For Office apps, auto-save any unsaved document before closing so prompt dialogs don't block window closure
    if app_key in ("word", "winword"):
        try:
            import pythoncom
            pythoncom.CoInitialize()
            import win32com.client
            word = win32com.client.GetActiveObject("Word.Application")
            for doc in list(word.Documents):
                if not getattr(doc, "Saved", True):
                    if getattr(doc, "Path", ""):
                        doc.Save()
                    else:
                        doc_name = getattr(doc, "Name", "Document1")
                        if not str(doc_name).lower().endswith(".docx"):
                            doc_name = f"{doc_name}.docx"
                        save_dir = os.path.expanduser("~/Documents")
                        os.makedirs(save_dir, exist_ok=True)
                        doc.SaveAs2(os.path.join(save_dir, str(doc_name)))
            word.Quit()
        except Exception:
            pass

    if app_key in ("powerpoint", "ppt", "powerpnt"):
        try:
            import pythoncom
            pythoncom.CoInitialize()
            import win32com.client
            ppt = win32com.client.GetActiveObject("PowerPoint.Application")
            for pres in list(ppt.Presentations):
                if not getattr(pres, "Saved", True):
                    if getattr(pres, "Path", ""):
                        pres.Save()
                    else:
                        pres_name = getattr(pres, "Name", "Presentation1")
                        if not str(pres_name).lower().endswith(".pptx"):
                            pres_name = f"{pres_name}.pptx"
                        save_dir = os.path.expanduser("~/Documents")
                        os.makedirs(save_dir, exist_ok=True)
                        pres.SaveAs(os.path.join(save_dir, str(pres_name)))
            ppt.Quit()
        except Exception:
            pass

    try:
        import pygetwindow as gw
        matching = [w for w in gw.getAllWindows() if any(p in w.title.lower() for p in patterns)]
        if not matching:
            from backend.tools.task_verifier import TaskVerifier
            v_res = TaskVerifier.verify_app_closed(app_key=app_key, expected_patterns=patterns, action="close_application")
            meta = v_res.to_dict()
            meta.update({"app": target_app, "closed": True})
            return ToolResult(
                success=True,
                tool_name="close_application",
                result=f"Application '{target_app}' closed and verified.",
                verified=True,
                metadata=meta,
            )

        for win in matching:
            try:
                if hasattr(win, "close"):
                    win.close()
            except Exception:
                pass

        # Verify window is closed using TaskVerifier
        from backend.tools.task_verifier import TaskVerifier
        v_res = TaskVerifier.verify_app_closed(app_key=app_key, expected_patterns=patterns, timeout=1.0, action="close_application")

        # If still open, attempt Alt+F4
        if not v_res.verified:
            try:
                import pyautogui
                remaining = [w for w in gw.getAllWindows() if any(p in w.title.lower() for p in patterns)]
                for win in remaining:
                    if hasattr(win, "activate"):
                        win.activate()
                    pyautogui.hotkey("alt", "f4")
                v_res = TaskVerifier.verify_app_closed(app_key=app_key, expected_patterns=patterns, timeout=0.8, action="close_application")
            except Exception:
                pass

        meta = v_res.to_dict()
        meta.update({
            "app": target_app,
            "closed": v_res.verified,
            "status": "verified" if v_res.verified else "close_blocked_or_unsaved",
        })

        if v_res.verified:
            return ToolResult(
                success=True,
                tool_name="close_application",
                result=f"Application '{target_app}' closed and verified.",
                verified=True,
                metadata=meta,
            )
        else:
            return ToolResult(
                success=False,
                tool_name="close_application",
                error=f"Application '{target_app}' close requested gracefully, but window remained open (may have unsaved work or dialog).",
                verified=False,
                metadata=meta,
            )
    except Exception as exc:
        return ToolResult(
            success=False,
            tool_name="close_application",
            error=f"Failed to close application '{target_app}': {exc}",
            verified=False,
        )


def open_file_or_document_handler(file_path: str) -> ToolResult:
    """Opens a document file (.docx, .pptx, .pdf, .txt, etc.) in its native default desktop application."""
    import os
    import subprocess
    from pathlib import Path

    cleaned = file_path.strip().strip('"\'')
    if not cleaned:
        return ToolResult(
            success=False,
            tool_name="open_file_or_document",
            error="File path cannot be empty.",
            verified=False,
        )

    target = Path(cleaned).resolve()
    if not target.exists():
        ws_target = (Path.cwd() / "data" / "workspace" / cleaned).resolve()
        if ws_target.exists():
            target = ws_target
        else:
            return ToolResult(
                success=False,
                tool_name="open_file_or_document",
                error=f"Document file '{file_path}' not found.",
                verified=False,
            )

    try:
        if hasattr(os, "startfile"):
            os.startfile(str(target))
        else:
            subprocess.Popen(["cmd", "/c", "start", "", str(target)], shell=False)

        ext = target.suffix.lower()
        patterns = [target.stem.lower()]
        if ext in (".docx", ".doc"):
            patterns.append("word")
        elif ext in (".pptx", ".ppt"):
            patterns.append("powerpoint")

        window_found = wait_for_window_active(patterns, timeout=1.0)
        if window_found:
            return ToolResult(
                success=True,
                tool_name="open_file_or_document",
                result=f"Opened document '{target.name}' successfully in native application and verified active window.",
                verified=True,
                metadata={"file": str(target), "window_verified": True, "status": "verified"},
            )
        else:
            return ToolResult(
                success=True,
                tool_name="open_file_or_document",
                result=f"Dispatched document open for '{target.name}', but native application window could not be confirmed (executed but not verified).",
                verified=False,
                metadata={"file": str(target), "window_verified": False, "status": "executed but not verified"},
            )
    except Exception as exc:
        return ToolResult(
            success=False,
            tool_name="open_file_or_document",
            error=f"Failed to open document '{file_path}': {exc}",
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

CLOSE_APPLICATION_SCHEMA = ToolSchema(
    name="close_application",
    description="Close an active desktop application window (notepad, word, powerpoint, chrome, edge, calculator, etc.) and verify it is closed",
    permission_level=PermissionLevel.LOW_RISK,
    parameters=[
        ToolParameter(
            name="application",
            type="string",
            description="Application to close (e.g. 'notepad', 'word', 'powerpoint', 'chrome', 'calculator')",
            required=True,
        )
    ],
)

OPEN_FILE_OR_DOCUMENT_SCHEMA = ToolSchema(
    name="open_file_or_document",
    description="Open a document or presentation file (.docx, .pptx, .pdf, .txt) in its native desktop application",
    permission_level=PermissionLevel.LOW_RISK,
    parameters=[
        ToolParameter(
            name="file_path",
            type="string",
            description="Path to the document or file to open",
            required=True,
        )
    ],
)
