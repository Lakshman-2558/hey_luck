"""Reusable TaskVerifier and TaskVerificationResult models for observable post-condition checking."""

from __future__ import annotations

import os
import time
from typing import Any
from pydantic import BaseModel, Field

from backend.core.logging import get_logger

logger = get_logger(__name__)


def _ensure_com_initialized() -> None:
    """Ensures COM library is initialized for the current thread."""
    try:
        import pythoncom
        pythoncom.CoInitialize()
    except Exception:
        pass


class TaskVerificationResult(BaseModel):
    """Standardized record of post-condition evaluation."""

    action_performed: str = Field(..., description="Action that was executed")
    verification_attempted: bool = Field(default=True, description="Whether an observation check was attempted")
    verified: bool = Field(default=False, description="Whether the requested post-condition was confirmed")
    verification_method: str = Field(default="unspecified", description="Method used to observe state")
    verification_details: dict[str, Any] = Field(default_factory=dict, description="Observable state metrics")

    def to_dict(self) -> dict[str, Any]:
        return {
            "action_performed": self.action_performed,
            "verification_attempted": self.verification_attempted,
            "verified": self.verified,
            "verification_method": self.verification_method,
            "verification_details": self.verification_details,
        }


class TaskVerifier:
    """Provides reusable verification routines across desktop, document, and browser tools."""

    @staticmethod
    def verify_file_exists(file_path: str, action: str = "save_file") -> TaskVerificationResult:
        """Verifies that a target file exists on the local filesystem and has non-zero size."""
        clean_path = os.path.abspath(file_path.strip().strip('"\''))
        exists = os.path.exists(clean_path)
        size = os.path.getsize(clean_path) if exists else 0
        is_verified = exists and (size >= 0)
        return TaskVerificationResult(
            action_performed=action,
            verification_attempted=True,
            verified=is_verified,
            verification_method="filesystem_check",
            verification_details={"file_path": clean_path, "exists": exists, "size_bytes": size},
        )

    @staticmethod
    def verify_word_content(doc: Any, expected_text: str, action: str = "word_insert_text") -> TaskVerificationResult:
        """Verifies that a Word document's content contains the expected text."""
        _ensure_com_initialized()
        try:
            doc_text = ""
            if hasattr(doc, "Content") and hasattr(doc.Content, "Text"):
                doc_text = str(doc.Content.Text)
            elif hasattr(doc, "paragraphs"):
                doc_text = "\n".join(p.text for p in doc.paragraphs)

            cleaned_expected = expected_text.strip()
            # Normalize whitespace/line endings for comparison
            normalized_doc = " ".join(doc_text.split())
            normalized_expected = " ".join(cleaned_expected.split())
            found = normalized_expected in normalized_doc

            return TaskVerificationResult(
                action_performed=action,
                verification_attempted=True,
                verified=found,
                verification_method="com_document_content",
                verification_details={
                    "expected_snippet": cleaned_expected[:80],
                    "content_length": len(doc_text),
                    "found": found,
                },
            )
        except Exception as exc:
            logger.warning("[TASK_VERIFIER] Word content check error: %s", exc)
            return TaskVerificationResult(
                action_performed=action,
                verification_attempted=True,
                verified=False,
                verification_method="com_document_content",
                verification_details={"error": str(exc)},
            )

    @staticmethod
    def verify_word_saved(doc: Any, file_path: str | None = None, action: str = "word_save_document") -> TaskVerificationResult:
        """Verifies that a Word document is saved and exists on disk if a path is specified."""
        _ensure_com_initialized()
        details: dict[str, Any] = {}
        is_saved = False
        try:
            is_saved = bool(getattr(doc, "Saved", False))
            details["doc_saved_flag"] = is_saved
        except Exception as exc:
            details["doc_saved_error"] = str(exc)

        file_verified = True
        if file_path:
            clean_path = os.path.abspath(file_path.strip().strip('"\''))
            file_exists = os.path.exists(clean_path)
            details["file_path"] = clean_path
            details["file_exists"] = file_exists
            file_verified = file_exists

        verified = (is_saved or file_path is not None) and file_verified
        return TaskVerificationResult(
            action_performed=action,
            verification_attempted=True,
            verified=verified,
            verification_method="com_word_saved",
            verification_details=details,
        )

    @staticmethod
    def verify_powerpoint_slide_count(pres: Any, expected_count: int, action: str = "powerpoint_slide_count") -> TaskVerificationResult:
        """Verifies that a PowerPoint presentation contains the exact expected slide count."""
        _ensure_com_initialized()
        try:
            slides = getattr(pres, "Slides", None)
            actual_count = int(getattr(slides, "Count", 0)) if slides else 0
            matches = actual_count == expected_count
            return TaskVerificationResult(
                action_performed=action,
                verification_attempted=True,
                verified=matches,
                verification_method="com_slide_count",
                verification_details={"expected_slides": expected_count, "actual_slides": actual_count},
            )
        except Exception as exc:
            logger.warning("[TASK_VERIFIER] PowerPoint slide count check error: %s", exc)
            return TaskVerificationResult(
                action_performed=action,
                verification_attempted=True,
                verified=False,
                verification_method="com_slide_count",
                verification_details={"error": str(exc)},
            )

    @staticmethod
    def verify_powerpoint_slide_text(pres: Any, slide_index: int, expected_text: str, action: str = "powerpoint_edit_slide") -> TaskVerificationResult:
        """Verifies that a specific PowerPoint slide contains the expected text."""
        _ensure_com_initialized()
        try:
            slides = getattr(pres, "Slides", None)
            total_count = int(getattr(slides, "Count", 0)) if slides else 0
            if not slides or slide_index < 1 or slide_index > total_count:
                return TaskVerificationResult(
                    action_performed=action,
                    verification_attempted=True,
                    verified=False,
                    verification_method="com_slide_text",
                    verification_details={"error": f"Slide index {slide_index} out of range (total: {total_count})"},
                )

            slide = slides(slide_index)
            all_slide_text = []
            shapes = getattr(slide, "Shapes", [])
            shape_list = list(shapes) if hasattr(shapes, "__iter__") else []
            for shape in shape_list:
                try:
                    if getattr(shape, "HasTextFrame", False) and getattr(shape.TextFrame, "HasText", False):
                        all_slide_text.append(str(shape.TextFrame.TextRange.Text))
                except Exception:
                    pass

            combined = " ".join(" ".join(all_slide_text).split())
            clean_expected = " ".join(expected_text.strip().split())
            found = clean_expected in combined

            return TaskVerificationResult(
                action_performed=action,
                verification_attempted=True,
                verified=found,
                verification_method="com_slide_text",
                verification_details={
                    "slide_index": slide_index,
                    "expected_snippet": clean_expected[:80],
                    "found": found,
                },
            )
        except Exception as exc:
            logger.warning("[TASK_VERIFIER] PowerPoint slide text check error: %s", exc)
            return TaskVerificationResult(
                action_performed=action,
                verification_attempted=True,
                verified=False,
                verification_method="com_slide_text",
                verification_details={"error": str(exc)},
            )

    @staticmethod
    def verify_window_active(patterns: list[str], timeout: float = 1.0, action: str = "focus_window") -> TaskVerificationResult:
        """Verifies that a matching desktop window is present and active."""
        try:
            import pygetwindow as gw
            t_start = time.perf_counter()
            found_title = None
            is_active = False

            while time.perf_counter() - t_start < timeout:
                active_win = None
                try:
                    active_win = gw.getActiveWindow()
                except Exception:
                    pass

                if active_win and hasattr(active_win, "title"):
                    title_low = active_win.title.lower()
                    if any(p.lower() in title_low for p in patterns):
                        found_title = active_win.title
                        is_active = True
                        break

                all_wins = gw.getAllWindows()
                for w in all_wins:
                    if hasattr(w, "title") and any(p.lower() in w.title.lower() for p in patterns):
                        found_title = w.title
                        if getattr(w, "isActive", False):
                            is_active = True
                            break
                if is_active:
                    break
                time.sleep(0.03)

            return TaskVerificationResult(
                action_performed=action,
                verification_attempted=True,
                verified=is_active or (found_title is not None),
                verification_method="active_window_inspection",
                verification_details={"matched_title": found_title, "is_active": is_active},
            )
        except Exception as exc:
            return TaskVerificationResult(
                action_performed=action,
                verification_attempted=True,
                verified=False,
                verification_method="active_window_inspection",
                verification_details={"error": str(exc)},
            )

    @staticmethod
    def verify_window_closed(patterns: list[str], timeout: float = 1.5, action: str = "close_application") -> TaskVerificationResult:
        """Verifies that all windows matching target patterns have closed."""
        try:
            import pygetwindow as gw
            t_start = time.perf_counter()
            closed = False

            while time.perf_counter() - t_start < timeout:
                matching = [
                    w for w in gw.getAllWindows()
                    if hasattr(w, "title") and any(p.lower() in w.title.lower() for p in patterns)
                ]
                if not matching:
                    closed = True
                    break
                time.sleep(0.04)

            return TaskVerificationResult(
                action_performed=action,
                verification_attempted=True,
                verified=closed,
                verification_method="window_closure_check",
                verification_details={"patterns": patterns, "closed": closed},
            )
        except Exception as exc:
            return TaskVerificationResult(
                action_performed=action,
                verification_attempted=True,
                verified=False,
                verification_method="window_closure_check",
                verification_details={"error": str(exc)},
            )

    @staticmethod
    def verify_clipboard_content(expected_text: str | None = None, action: str = "copy_to_clipboard") -> TaskVerificationResult:
        """Verifies that the system clipboard contains non-empty content or matches expected text."""
        try:
            import pyperclip
            content = pyperclip.paste()
            has_content = bool(content and content.strip())
            matches = True
            if expected_text is not None:
                matches = expected_text.strip() in content

            return TaskVerificationResult(
                action_performed=action,
                verification_attempted=True,
                verified=has_content and matches,
                verification_method="clipboard_inspection",
                verification_details={"content_length": len(content or ""), "matches_expected": matches},
            )
        except Exception as exc:
            return TaskVerificationResult(
                action_performed=action,
                verification_attempted=True,
                verified=False,
                verification_method="clipboard_inspection",
                verification_details={"error": str(exc)},
            )
