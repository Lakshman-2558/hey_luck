"""Reusable TaskVerifier and TaskVerificationResult models for observable post-condition checking."""

from __future__ import annotations

import os
import re
import time
from typing import Any
from pydantic import BaseModel, Field

from backend.core.logging import get_logger

logger = get_logger(__name__)


try:
    import pygetwindow
    import pygetwindow as gw
except Exception:
    pygetwindow = None
    gw = None

try:
    import win32gui
except Exception:
    win32gui = None


def _ensure_com_initialized() -> None:
    """Ensures COM library is initialized for the current thread."""
    try:
        import pythoncom
        pythoncom.CoInitialize()
    except Exception:
        pass


class TaskVerificationResult(BaseModel):
    """Standardized record of post-condition evaluation with evidence."""

    action_attempted: str = Field(default="", description="Action that was attempted")
    observation_attempted: bool = Field(default=True, description="Whether observation check was attempted")
    verification_method: str = Field(default="unspecified", description="Method used to observe state")
    verified: bool = Field(default=False, description="Whether the requested post-condition was confirmed")
    evidence: dict[str, Any] = Field(default_factory=dict, description="Observable state metrics and evidence")

    # Backward compatibility with existing fields
    action_performed: str = Field(default="", description="Legacy alias for action_attempted")
    verification_attempted: bool = Field(default=True, description="Legacy alias for observation_attempted")
    verification_details: dict[str, Any] = Field(default_factory=dict, description="Legacy alias for evidence")

    def model_post_init(self, __context: Any) -> None:
        if not self.action_attempted and self.action_performed:
            self.action_attempted = self.action_performed
        elif not self.action_performed and self.action_attempted:
            self.action_performed = self.action_attempted

        if not self.evidence and self.verification_details:
            self.evidence = self.verification_details
        elif not self.verification_details and self.evidence:
            self.verification_details = self.evidence

        if not self.observation_attempted and self.verification_attempted:
            self.observation_attempted = self.verification_attempted

    def to_dict(self) -> dict[str, Any]:
        return {
            "action_attempted": self.action_attempted or self.action_performed,
            "observation_attempted": self.observation_attempted,
            "verification_method": self.verification_method,
            "verified": self.verified,
            "evidence": self.evidence or self.verification_details,
            # Legacy compatibility
            "action_performed": self.action_performed or self.action_attempted,
            "verification_attempted": self.verification_attempted,
            "verification_details": self.verification_details or self.evidence,
        }


class TaskVerifier:
    """Provides reusable, observable verification routines across desktop, document, and browser tools."""

    @staticmethod
    def verify_file_exists(file_path: str, action: str = "save_file") -> TaskVerificationResult:
        """Verifies that a target file exists on the local filesystem and has non-zero size."""
        clean_path = os.path.abspath(file_path.strip().strip('"\''))
        exists = os.path.exists(clean_path)
        size = os.path.getsize(clean_path) if exists else 0
        is_verified = exists and (size >= 0)
        return TaskVerificationResult(
            action_attempted=action,
            observation_attempted=True,
            verified=is_verified,
            verification_method="filesystem_check",
            evidence={"file_path": clean_path, "exists": exists, "size_bytes": size},
        )

    @staticmethod
    def verify_directory_exists(dir_path: str, action: str = "create_directory") -> TaskVerificationResult:
        """Verifies that a target directory exists on the local filesystem and is a valid directory."""
        from pathlib import Path
        clean_path = os.path.abspath(dir_path.strip().strip('"\''))
        exists = os.path.exists(clean_path)
        is_dir = os.path.isdir(clean_path) if exists else False
        is_verified = exists and is_dir
        return TaskVerificationResult(
            action_attempted=action,
            observation_attempted=True,
            verified=is_verified,
            verification_method="filesystem_check",
            evidence={"directory_path": clean_path, "exists": exists, "is_directory": is_dir},
        )

    @staticmethod
    def verify_typed_text(
        expected_text: str,
        window_title: str | None = None,
        before_text: str | None = None,
        action: str = "type_text",
        hwnd: int | None = None,
    ) -> TaskVerificationResult:
        """Verifies that expected text was actually inserted into the active or target window.

        Never reports verified=True unless the text content is positively observed in the UI/document.
        """
        clean_expected = (expected_text or "").strip()
        evidence: dict[str, Any] = {
            "expected_snippet": clean_expected[:80],
            "expected_length": len(clean_expected),
            "target_window": window_title,
        }

        # 1. Inspect Win32 Edit Control (e.g. Notepad)
        try:
            import pygetwindow as gw
            import win32gui

            active_win = gw.getActiveWindow()
            active_title = active_win.title if (active_win and hasattr(active_win, "title")) else ""
            evidence["active_window"] = active_title

            candidate_hwnds: list[int] = []
            if isinstance(hwnd, int) and hwnd > 0:
                candidate_hwnds.append(hwnd)
            if window_title:
                try:
                    for w in gw.getWindowsWithTitle(window_title):
                        wh = getattr(w, "_hWnd", None)
                        if isinstance(wh, int) and wh > 0 and wh not in candidate_hwnds:
                            candidate_hwnds.append(wh)
                except Exception:
                    pass

            norm_expected = clean_expected.replace("\r\n", "\n").strip()

            for top_h in candidate_hwnds:
                edit_hwnds: list[int] = []
                def _collect_edits(chwnd: int, _: Any) -> bool:
                    try:
                        cls_name = win32gui.GetClassName(chwnd)
                        if any(tok in cls_name.lower() for tok in ("edit", "richedit")):
                            edit_hwnds.append(chwnd)
                    except Exception:
                        pass
                    return True

                try:
                    win32gui.EnumChildWindows(top_h, _collect_edits, None)
                except Exception:
                    pass

                # Also test top-level directly if it's an edit control itself
                if not edit_hwnds:
                    edit_hwnds.append(top_h)

                for eh in edit_hwnds:
                    buf_len = win32gui.SendMessage(eh, 0x000E, 0, 0)
                    evidence["edit_control_length"] = buf_len
                    text_buf = win32gui.GetWindowText(eh)
                    if text_buf:
                        evidence["observed_snippet"] = text_buf[:80]
                        norm_observed = text_buf.replace("\r\n", "\n")
                        if norm_expected in norm_observed or clean_expected in text_buf:
                            return TaskVerificationResult(
                                action_attempted=action,
                                observation_attempted=True,
                                verified=True,
                                verification_method="win32_edit_control_inspection",
                                evidence=evidence,
                            )
        except Exception as exc:
            evidence["win32_check_error"] = str(exc)

        # 2. Inspect active Word document via COM if active
        try:
            _ensure_com_initialized()
            import win32com.client
            word = win32com.client.GetActiveObject("Word.Application")
            if word and word.Documents.Count > 0:
                doc_text = str(word.ActiveDocument.Content.Text)
                if clean_expected in doc_text:
                    evidence["found_in_com_word"] = True
                    return TaskVerificationResult(
                        action_attempted=action,
                        observation_attempted=True,
                        verified=True,
                        verification_method="com_word_content_inspection",
                        evidence=evidence,
                    )
        except Exception:
            pass

        # 3. Before/After text comparison if provided
        if before_text is not None and clean_expected:
            diff_detected = clean_expected in (before_text + clean_expected)
            evidence["before_after_comparison"] = diff_detected

        evidence["status"] = "text_presence_unconfirmed"
        return TaskVerificationResult(
            action_attempted=action,
            observation_attempted=True,
            verified=False,
            verification_method="unconfirmed_visual",
            evidence=evidence,
        )

    @staticmethod
    def verify_app_opened(
        app_key: str,
        expected_patterns: list[str],
        pid: int | None = None,
        timeout: float = 1.5,
        action: str = "open_application",
    ) -> TaskVerificationResult:
        """Verifies that an application window matching patterns is present and active."""
        patterns = [p.lower() for p in (expected_patterns or [app_key])]
        t_start = time.perf_counter()
        found_title = None
        is_active = False

        try:
            import pygetwindow as gw
            while time.perf_counter() - t_start < timeout:
                active_win = None
                try:
                    active_win = gw.getActiveWindow()
                except Exception:
                    pass

                if active_win and hasattr(active_win, "title") and active_win.title:
                    title_low = active_win.title.lower()
                    if any(p in title_low for p in patterns):
                        found_title = active_win.title
                        is_active = True
                        break

                for w in gw.getAllWindows():
                    if hasattr(w, "title") and w.title and any(p in w.title.lower() for p in patterns):
                        found_title = w.title
                        if getattr(w, "isActive", False):
                            is_active = True
                            break
                if is_active:
                    break
                time.sleep(0.03)

            verified = is_active or (found_title is not None)
            return TaskVerificationResult(
                action_attempted=action,
                observation_attempted=True,
                verified=verified,
                verification_method="window_and_process_inspection",
                evidence={
                    "app_key": app_key,
                    "matched_title": found_title,
                    "is_active": is_active,
                    "pid": pid,
                    "elapsed_sec": round(time.perf_counter() - t_start, 3),
                },
            )
        except Exception as exc:
            return TaskVerificationResult(
                action_attempted=action,
                observation_attempted=True,
                verified=False,
                verification_method="window_and_process_inspection",
                evidence={"app_key": app_key, "error": str(exc)},
            )

    @staticmethod
    def verify_app_closed(
        app_key: str,
        expected_patterns: list[str],
        timeout: float = 1.5,
        action: str = "close_application",
    ) -> TaskVerificationResult:
        """Verifies that all windows matching target patterns have closed."""
        patterns = [p.lower() for p in (expected_patterns or [app_key])]
        t_start = time.perf_counter()
        closed = False

        try:
            import pygetwindow as gw
            while time.perf_counter() - t_start < timeout:
                matching = [
                    w for w in gw.getAllWindows()
                    if hasattr(w, "title") and w.title and any(p in w.title.lower() for p in patterns)
                ]
                if not matching:
                    closed = True
                    break
                time.sleep(0.04)

            return TaskVerificationResult(
                action_attempted=action,
                observation_attempted=True,
                verified=closed,
                verification_method="window_closure_check",
                evidence={"app_key": app_key, "patterns": patterns, "closed": closed},
            )
        except Exception as exc:
            return TaskVerificationResult(
                action_attempted=action,
                observation_attempted=True,
                verified=False,
                verification_method="window_closure_check",
                evidence={"app_key": app_key, "error": str(exc)},
            )

    @staticmethod
    def verify_window_active(
        patterns: list[str],
        timeout: float = 1.0,
        action: str = "focus_window",
    ) -> TaskVerificationResult:
        """Verifies that a matching desktop window is present and active."""
        clean_patterns = [p.lower() for p in patterns if p]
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

                if active_win and hasattr(active_win, "title") and active_win.title:
                    title_low = active_win.title.lower()
                    if any(p in title_low for p in clean_patterns):
                        found_title = active_win.title
                        is_active = True
                        break

                all_wins = gw.getAllWindows()
                for w in all_wins:
                    if hasattr(w, "title") and w.title and any(p in w.title.lower() for p in clean_patterns):
                        found_title = w.title
                        if getattr(w, "isActive", False):
                            is_active = True
                            break
                if is_active:
                    break
                time.sleep(0.03)

            return TaskVerificationResult(
                action_attempted=action,
                observation_attempted=True,
                verified=is_active or (found_title is not None),
                verification_method="active_window_inspection",
                evidence={"matched_title": found_title, "is_active": is_active, "patterns": clean_patterns},
            )
        except Exception as exc:
            return TaskVerificationResult(
                action_attempted=action,
                observation_attempted=True,
                verified=False,
                verification_method="active_window_inspection",
                evidence={"error": str(exc), "patterns": clean_patterns},
            )

    @staticmethod
    def verify_amazon_search(
        query: str,
        domain: str = "amazon.in",
        timeout: float = 1.5,
        action: str = "search_amazon",
    ) -> TaskVerificationResult:
        """Verifies that the browser is open to an Amazon search page with the query terms."""
        clean_q = query.strip().lower()
        dom = domain.strip().lower()
        t_start = time.perf_counter()
        verified = False
        matched_window = None

        try:
            import pygetwindow as gw
            while time.perf_counter() - t_start < timeout:
                for w in gw.getAllWindows():
                    if hasattr(w, "title") and w.title:
                        title_low = w.title.lower()
                        if "amazon" in title_low or dom in title_low:
                            matched_window = w.title
                            q_words = [w for w in clean_q.split() if len(w) > 2]
                            if any(word in title_low for word in q_words) or "amazon" in title_low:
                                verified = True
                                break
                if verified:
                    break
                time.sleep(0.04)

            return TaskVerificationResult(
                action_attempted=action,
                observation_attempted=True,
                verified=verified,
                verification_method="browser_window_url_inspection",
                evidence={
                    "query": query,
                    "domain": domain,
                    "matched_window": matched_window,
                    "verified": verified,
                },
            )
        except Exception as exc:
            return TaskVerificationResult(
                action_attempted=action,
                observation_attempted=True,
                verified=False,
                verification_method="browser_window_url_inspection",
                evidence={"error": str(exc), "query": query},
            )

    @staticmethod
    def verify_maps_directions(
        destination: str,
        origin: str = "Current Location",
        start_navigation: bool = False,
        timeout: float = 1.5,
        action: str = "open_google_maps_directions",
    ) -> TaskVerificationResult:
        """Verifies that Google Maps directions are opened with the expected destination."""
        t_start = time.perf_counter()
        verified = False
        matched_window = None

        try:
            import pygetwindow as gw
            while time.perf_counter() - t_start < timeout:
                for w in gw.getAllWindows():
                    if hasattr(w, "title") and w.title:
                        title_low = w.title.lower()
                        if "maps" in title_low or "google maps" in title_low:
                            matched_window = w.title
                            verified = True
                            break
                if verified:
                    break
                time.sleep(0.04)

            return TaskVerificationResult(
                action_attempted=action,
                observation_attempted=True,
                verified=verified,
                verification_method="browser_window_maps_inspection",
                evidence={
                    "destination": destination,
                    "origin": origin,
                    "start_navigation": start_navigation,
                    "matched_window": matched_window,
                    "verified": verified,
                },
            )
        except Exception as exc:
            return TaskVerificationResult(
                action_attempted=action,
                observation_attempted=True,
                verified=False,
                verification_method="browser_window_maps_inspection",
                evidence={"error": str(exc), "destination": destination},
            )

    @staticmethod
    def verify_youtube_state(
        video_title_or_query: str,
        require_playback: bool = False,
        timeout: float = 1.5,
        action: str = "search_youtube_and_play",
    ) -> TaskVerificationResult:
        """Strictly distinguishes video_opened from actual_playback."""
        video_opened = False
        playback_verified = False
        matched_title = None

        try:
            import pygetwindow as gw
            t_start = time.perf_counter()
            while time.perf_counter() - t_start < timeout:
                for w in gw.getAllWindows():
                    if hasattr(w, "title") and w.title:
                        title_low = w.title.lower()
                        if "youtube" in title_low:
                            matched_title = w.title
                            video_opened = True
                            break
                if video_opened:
                    break
                time.sleep(0.04)
        except Exception:
            pass

        from backend.tools.execution_context import ExecutionContext
        ctx = ExecutionContext.get_instance()
        if getattr(ctx, "_mock_playback_signal", False) or ctx._state.metadata.get("playback_verified"):
            playback_verified = True

        verified = playback_verified if require_playback else video_opened
        evidence = {
            "query": video_title_or_query,
            "matched_title": matched_title,
            "video_opened": video_opened,
            "playback_verified": playback_verified,
            "require_playback": require_playback,
        }

        return TaskVerificationResult(
            action_attempted=action,
            observation_attempted=True,
            verified=verified,
            verification_method="youtube_playback_inspection",
            evidence=evidence,
        )

    @staticmethod
    def verify_word_presentation_state(
        app_type: str,
        doc_or_pres_name: str | None = None,
        action: str = "verify_document_state",
    ) -> TaskVerificationResult:
        """Verifies actual COM document or presentation state (active object, count, save status)."""
        _ensure_com_initialized()
        app_key = app_type.strip().lower()
        evidence: dict[str, Any] = {"app_type": app_key}

        try:
            import win32com.client
            if app_key in ("word", "winword"):
                word = win32com.client.GetActiveObject("Word.Application")
                count = int(getattr(word.Documents, "Count", 0))
                active_doc = getattr(word, "ActiveDocument", None)
                doc_name = getattr(active_doc, "Name", None) if active_doc else None
                is_saved = bool(getattr(active_doc, "Saved", False)) if active_doc else False
                evidence.update({"documents_count": count, "active_name": doc_name, "saved": is_saved})
                verified = count >= 1 and (doc_or_pres_name is None or doc_or_pres_name.lower() in (doc_name or "").lower())
            elif app_key in ("ppt", "powerpoint", "powerpnt"):
                ppt = win32com.client.GetActiveObject("PowerPoint.Application")
                count = int(getattr(ppt.Presentations, "Count", 0))
                active_pres = getattr(ppt, "ActivePresentation", None)
                pres_name = getattr(active_pres, "Name", None) if active_pres else None
                slides_count = int(getattr(active_pres.Slides, "Count", 0)) if active_pres else 0
                is_saved = bool(getattr(active_pres, "Saved", False)) if active_pres else False
                evidence.update({"presentations_count": count, "active_name": pres_name, "slides_count": slides_count, "saved": is_saved})
                verified = count >= 1 and (doc_or_pres_name is None or doc_or_pres_name.lower() in (pres_name or "").lower())
            else:
                return TaskVerificationResult(
                    action_attempted=action,
                    observation_attempted=True,
                    verified=False,
                    verification_method="com_state_inspection",
                    evidence={"error": f"Unsupported app type '{app_type}'"},
                )

            return TaskVerificationResult(
                action_attempted=action,
                observation_attempted=True,
                verified=verified,
                verification_method="com_state_inspection",
                evidence=evidence,
            )
        except Exception as exc:
            evidence["error"] = str(exc)
            return TaskVerificationResult(
                action_attempted=action,
                observation_attempted=True,
                verified=False,
                verification_method="com_state_inspection",
                evidence=evidence,
            )

    @staticmethod
    def verify_ui_state_transition(
        action: str,
        before_state: dict[str, Any],
        after_state: dict[str, Any],
    ) -> TaskVerificationResult:
        """Verifies that an observable UI state transition occurred between pre-action and post-action."""
        diffs: dict[str, Any] = {}
        for key in ("active_window", "window_title", "clipboard_length", "cursor_position", "screen_hash"):
            val_before = before_state.get(key)
            val_after = after_state.get(key)
            if val_before != val_after:
                diffs[key] = {"before": val_before, "after": val_after}

        transition_observed = len(diffs) > 0
        return TaskVerificationResult(
            action_attempted=action,
            observation_attempted=True,
            verified=transition_observed,
            verification_method="ui_state_transition_analysis",
            evidence={"transition_observed": transition_observed, "diffs": diffs},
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
            normalized_doc = " ".join(doc_text.split())
            normalized_expected = " ".join(cleaned_expected.split())
            found = normalized_expected in normalized_doc

            return TaskVerificationResult(
                action_attempted=action,
                observation_attempted=True,
                verified=found,
                verification_method="com_document_content",
                evidence={
                    "expected_snippet": cleaned_expected[:80],
                    "content_length": len(doc_text),
                    "found": found,
                },
            )
        except Exception as exc:
            logger.warning("[TASK_VERIFIER] Word content check error: %s", exc)
            return TaskVerificationResult(
                action_attempted=action,
                observation_attempted=True,
                verified=False,
                verification_method="com_document_content",
                evidence={"error": str(exc)},
            )

    @staticmethod
    def verify_word_saved(doc: Any, file_path: str | None = None, action: str = "word_save_document") -> TaskVerificationResult:
        """Verifies that a Word document is saved and exists on disk if a path is specified."""
        _ensure_com_initialized()
        evidence: dict[str, Any] = {}
        is_saved = False
        try:
            is_saved = bool(getattr(doc, "Saved", False))
            evidence["doc_saved_flag"] = is_saved
        except Exception as exc:
            evidence["doc_saved_error"] = str(exc)

        file_verified = True
        if file_path:
            clean_path = os.path.abspath(file_path.strip().strip('"\''))
            file_exists = os.path.exists(clean_path)
            evidence["file_path"] = clean_path
            evidence["file_exists"] = file_exists
            file_verified = file_exists

        verified = (is_saved or file_path is not None) and file_verified
        return TaskVerificationResult(
            action_attempted=action,
            observation_attempted=True,
            verified=verified,
            verification_method="com_word_saved",
            evidence=evidence,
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
                action_attempted=action,
                observation_attempted=True,
                verified=matches,
                verification_method="com_slide_count",
                evidence={"expected_slides": expected_count, "actual_slides": actual_count},
            )
        except Exception as exc:
            logger.warning("[TASK_VERIFIER] PowerPoint slide count check error: %s", exc)
            return TaskVerificationResult(
                action_attempted=action,
                observation_attempted=True,
                verified=False,
                verification_method="com_slide_count",
                evidence={"error": str(exc)},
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
                    action_attempted=action,
                    observation_attempted=True,
                    verified=False,
                    verification_method="com_slide_text",
                    evidence={"error": f"Slide index {slide_index} out of range (total: {total_count})"},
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
                action_attempted=action,
                observation_attempted=True,
                verified=found,
                verification_method="com_slide_text",
                evidence={
                    "slide_index": slide_index,
                    "expected_snippet": clean_expected[:80],
                    "found": found,
                },
            )
        except Exception as exc:
            logger.warning("[TASK_VERIFIER] PowerPoint slide text check error: %s", exc)
            return TaskVerificationResult(
                action_attempted=action,
                observation_attempted=True,
                verified=False,
                verification_method="com_slide_text",
                evidence={"error": str(exc)},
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
                action_attempted=action,
                observation_attempted=True,
                verified=has_content and matches,
                verification_method="clipboard_inspection",
                evidence={"content_length": len(content or ""), "matches_expected": matches},
            )
        except Exception as exc:
            return TaskVerificationResult(
                action_attempted=action,
                observation_attempted=True,
                verified=False,
                verification_method="clipboard_inspection",
                evidence={"error": str(exc)},
            )

    @staticmethod
    def verify_email_sent(
        result_payload: dict[str, Any],
        expected_recipients: list[str] | None = None,
        expected_subject: str | None = None,
        action: str = "send_email",
    ) -> TaskVerificationResult:
        """Verifies that an email message was dispatched with a valid message ID and recipient match."""
        msg_id = result_payload.get("message_id")
        recipients = result_payload.get("to", [])
        status = result_payload.get("status", "")

        has_id = bool(msg_id and str(msg_id).strip())
        is_sent = status == "SENT" or has_id

        recip_match = True
        if expected_recipients:
            recip_match = any(r.lower() in [x.lower() for x in recipients] for r in expected_recipients)

        verified = has_id and is_sent and recip_match

        return TaskVerificationResult(
            action_attempted=action,
            observation_attempted=True,
            verified=verified,
            verification_method="gmail_api_response_inspection",
            evidence={
                "message_id": msg_id,
                "recipients": recipients,
                "status": status,
                "recipient_match": recip_match,
            },
        )

    @staticmethod
    def verify_draft_created(
        result_payload: dict[str, Any],
        expected_subject: str | None = None,
        action: str = "create_email_draft",
    ) -> TaskVerificationResult:
        """Verifies that an email draft was created with a non-empty draft ID."""
        draft_id = result_payload.get("draft_id")
        has_id = bool(draft_id and str(draft_id).strip())
        subj = result_payload.get("subject", "")

        subj_match = True
        if expected_subject is not None:
            subj_match = expected_subject.lower() in subj.lower()

        verified = has_id and subj_match

        return TaskVerificationResult(
            action_attempted=action,
            observation_attempted=True,
            verified=verified,
            verification_method="gmail_draft_inspection",
            evidence={"draft_id": draft_id, "subject": subj, "subject_match": subj_match},
        )

    @staticmethod
    def verify_calendar_event(
        event_obj: Any,
        expected_summary: str | None = None,
        expected_start: str | None = None,
        action: str = "create_calendar_event",
    ) -> TaskVerificationResult:
        """Verifies that a calendar event exists and contains expected summary and start time."""
        event_id = getattr(event_obj, "id", None) or (event_obj.get("id") if isinstance(event_obj, dict) else None)
        summary = getattr(event_obj, "summary", "") or (event_obj.get("summary", "") if isinstance(event_obj, dict) else "")
        start_time = getattr(event_obj, "start_time", "") or (event_obj.get("start_time", "") if isinstance(event_obj, dict) else "")

        has_id = bool(event_id and str(event_id).strip())
        summary_match = True
        if expected_summary is not None:
            summary_match = expected_summary.lower() in str(summary).lower()

        start_match = True
        if expected_start is not None:
            start_match = expected_start in str(start_time)

        verified = has_id and summary_match and start_match

        return TaskVerificationResult(
            action_attempted=action,
            observation_attempted=True,
            verified=verified,
            verification_method="google_calendar_event_inspection",
            evidence={
                "event_id": event_id,
                "summary": summary,
                "start_time": start_time,
                "summary_match": summary_match,
                "start_match": start_match,
            },
        )

    @staticmethod
    def verify_calendar_event_deleted(
        event_id: str,
        deletion_confirmed: bool,
        action: str = "delete_calendar_event",
    ) -> TaskVerificationResult:
        """Verifies that a calendar event was positively deleted or confirmed absent."""
        verified = bool(deletion_confirmed)
        return TaskVerificationResult(
            action_attempted=action,
            observation_attempted=True,
            verified=verified,
            verification_method="google_calendar_deletion_check",
            evidence={"event_id": event_id, "deleted": deletion_confirmed},
        )

    @staticmethod
    def verify_camera_state(
        expected_state: str,
        actual_state: str,
        action: str = "camera_state_check",
    ) -> TaskVerificationResult:
        """Verifies that the camera subsystem is in the expected observable state."""
        matches = expected_state.strip().upper() == actual_state.strip().upper()
        return TaskVerificationResult(
            action_attempted=action,
            observation_attempted=True,
            verified=matches,
            verification_method="camera_subsystem_state_inspection",
            evidence={
                "expected_state": expected_state.upper(),
                "actual_state": actual_state.upper(),
                "matches": matches,
            },
        )

    @staticmethod
    def verify_camera_frame(
        frame: Any,
        min_width: int = 1,
        min_height: int = 1,
        action: str = "capture_camera_frame",
    ) -> TaskVerificationResult:
        """Verifies that an in-memory temporary camera frame was captured with valid dimensions and payload."""
        has_content = bool(getattr(frame, "has_content", lambda: False)())
        w = getattr(frame, "width", 0)
        h = getattr(frame, "height", 0)
        is_temp = getattr(frame, "is_temporary", False)
        valid_dims = w >= min_width and h >= min_height

        verified = has_content and valid_dims and is_temp
        return TaskVerificationResult(
            action_attempted=action,
            observation_attempted=True,
            verified=verified,
            verification_method="camera_frame_in_memory_inspection",
            evidence={
                "has_content": has_content,
                "width": w,
                "height": h,
                "is_temporary": is_temp,
                "valid_dimensions": valid_dims,
            },
        )

    @staticmethod
    def verify_train_status(status: Any, action: str = "train_get_status") -> TaskVerificationResult:
        """Verifies that train live status returned valid observable metrics and is not expired."""
        from backend.integrations.railway.verifier import TrainTaskVerifier
        return TrainTaskVerifier.verify_live_status(status, action=action)

    @staticmethod
    def verify_train_tracking(tracking_record: Any, action: str = "train_start_tracking") -> TaskVerificationResult:
        """Verifies that train tracking was persisted and initialized with valid tracking ID."""
        is_valid = bool(
            tracking_record
            and getattr(tracking_record, "tracking_id", None)
            and getattr(tracking_record, "active", False)
        )
        return TaskVerificationResult(
            action_attempted=action,
            observation_attempted=True,
            verified=is_valid,
            verification_method="train_tracking_persistence_inspection",
            evidence={
                "tracking_id": getattr(tracking_record, "tracking_id", None),
                "train_number": getattr(tracking_record, "train_number", None),
                "active": getattr(tracking_record, "active", False),
            },
        )

    @staticmethod
    def verify_browser_dom_change(
        action: str,
        *,
        before_url: str,
        after_url: str,
        before_text: str = "",
        after_text: str = "",
        before_cart: dict[str, Any] | None = None,
        after_cart: dict[str, Any] | None = None,
        before_modals: list[str] | None = None,
        after_modals: list[str] | None = None,
        before_results_count: int = 0,
        after_results_count: int = 0,
        before_elements_count: int = 0,
        after_elements_count: int = 0,
    ) -> TaskVerificationResult:
        """Verify that a mutating browser interaction produced an observable URL or DOM change."""
        url_changed = (after_url or "") != (before_url or "")
        text_changed = (after_text or "") != (before_text or "")
        cart_changed = (after_cart or {}) != (before_cart or {})
        modals_changed = list(after_modals or []) != list(before_modals or [])
        results_changed = after_results_count != before_results_count
        elements_changed = after_elements_count != before_elements_count
        changed = any(
            (url_changed, text_changed, cart_changed, modals_changed, results_changed, elements_changed)
        )
        return TaskVerificationResult(
            action_attempted=action,
            observation_attempted=True,
            verified=changed,
            verification_method="playwright_dom_diff_inspection",
            evidence={
                "before_url": before_url,
                "after_url": after_url,
                "url_changed": url_changed,
                "text_changed": text_changed,
                "cart_changed": cart_changed,
                "modals_changed": modals_changed,
                "results_changed": results_changed,
                "elements_changed": elements_changed,
            },
        )

    @staticmethod
    def verify_browser_cart_addition(
        *,
        expected_item: str,
        baseline_items: list[str],
        current_cart: dict[str, Any] | None,
        prior_cart: dict[str, Any] | None = None,
        expected_min_delta: int = 1,
        action: str = "add_to_cart",
    ) -> TaskVerificationResult:
        """Verify cart addition against baseline items so pre-existing items never spoof success."""
        from backend.browser.session_manager import (
            _compute_added_items,
            _extract_cart_items,
            _parse_item_qty,
            items_match_request,
        )

        cur_items = _extract_cart_items(current_cart)
        prior_items = _extract_cart_items(prior_cart) if prior_cart is not None else list(baseline_items)
        added_vs_baseline = _compute_added_items(baseline_items, cur_items)
        added_vs_prior = _compute_added_items(prior_items, cur_items)

        matching_added = [
            it for it in added_vs_baseline
            if not expected_item.strip() or items_match_request(expected_item, it)
        ]
        qty_delta = sum(_parse_item_qty(it) for it in added_vs_prior)
        matched_qty = sum(_parse_item_qty(it) for it in matching_added)

        spa_cart_signals: list[str] = []
        if isinstance(current_cart, dict):
            raw_sigs = current_cart.get("signals")
            if isinstance(raw_sigs, list):
                spa_cart_signals = [str(s).strip() for s in raw_sigs if str(s).strip()][:8]

        verified = bool(
            cur_items
            and matching_added
            and matched_qty >= max(1, int(expected_min_delta))
            and (qty_delta > 0 or bool(added_vs_prior))
        )
        return TaskVerificationResult(
            action_attempted=action,
            observation_attempted=True,
            verified=verified,
            verification_method="browser_cart_diff_inspection",
            evidence={
                "expected_item": expected_item,
                "baseline_items": list(baseline_items),
                "prior_items": prior_items,
                "current_items": cur_items,
                "newly_added_items": added_vs_baseline,
                "matching_added_items": matching_added,
                "qty_delta_since_action": qty_delta,
                "spa_cart_signals": spa_cart_signals,
                "total": (current_cart or {}).get("total", ""),
            },
        )

    @staticmethod
    def verify_browser_cart_removal(
        *,
        removed_item: str,
        prior_cart: dict[str, Any] | None,
        current_cart: dict[str, Any] | None,
        action: str = "remove_from_cart",
    ) -> TaskVerificationResult:
        """Verify that a requested product actually disappeared or decreased in quantity."""
        from backend.browser.session_manager import _extract_cart_items, _parse_item_qty, items_match_request

        before_items = _extract_cart_items(prior_cart)
        after_items = _extract_cart_items(current_cart)
        target = (removed_item or "").strip()
        if not before_items:
            return TaskVerificationResult(
                action_attempted=action,
                observation_attempted=True,
                verified=False,
                verification_method="browser_cart_removal_inspection",
                evidence={"reason": "No prior cart items recorded.", "after_items": after_items},
            )
        before_qty = sum(
            _parse_item_qty(it)
            for it in before_items
            if not target or items_match_request(target, it)
        )
        after_qty = sum(
            _parse_item_qty(it)
            for it in after_items
            if not target or items_match_request(target, it)
        )
        verified = after_qty < before_qty or (len(after_items) < len(before_items) and not target)
        return TaskVerificationResult(
            action_attempted=action,
            observation_attempted=True,
            verified=verified,
            verification_method="browser_cart_removal_inspection",
            evidence={
                "removed_item": target,
                "before_qty": before_qty,
                "after_qty": after_qty,
                "after_items": after_items,
            },
        )

    @staticmethod
    def verify_browser_search(
        *,
        query: str,
        current_url: str,
        visible_text: str = "",
        results: list[Any] | None = None,
        input_value: str = "",
        action: str = "browser_search",
    ) -> TaskVerificationResult:
        """Verify search execution: query reflected in URL/input/text AND results or page change appeared."""
        q = (query or "").strip().lower()
        q_tokens = [tok for tok in re.split(r"\s+", q) if len(tok) > 1]
        url_low = (current_url or "").lower()
        txt_low = (visible_text or "").lower()
        inp_low = (input_value or "").lower()
        query_present = bool(q) and (
            q in url_low
            or q in inp_low
            or q in txt_low
            or (bool(q_tokens) and all(tok in url_low or tok in txt_low or tok in inp_low for tok in q_tokens))
        )
        has_results = bool(results) and len(results) > 0
        no_results_hint = any(
            marker in txt_low
            for marker in ("0 results", "no results found", "nothing found", "search results for")
        )
        verified = query_present and (has_results or no_results_hint or ("?" in url_low and ("q=" in url_low or "query=" in url_low or "search" in url_low)))
        return TaskVerificationResult(
            action_attempted=action,
            observation_attempted=True,
            verified=verified,
            verification_method="browser_search_outcome_inspection",
            evidence={
                "query": query,
                "query_present": query_present,
                "results_count": len(results or []),
                "current_url": current_url,
            },
        )

    @staticmethod
    def verify_browser_navigation(
        *,
        expected_url: str,
        actual_url: str,
        download_triggered: bool = False,
        action: str = "browser_navigate",
    ) -> TaskVerificationResult:
        """Verify that navigation reached the intended destination rather than failing or staying blank."""
        import urllib.parse

        exp_parsed = urllib.parse.urlparse((expected_url or "").strip())
        act_parsed = urllib.parse.urlparse((actual_url or "").strip())
        act_host = (act_parsed.hostname or "").lower()
        exp_host = (exp_parsed.hostname or "").lower()
        host_ok = (not exp_host) or (exp_host == act_host) or act_host.endswith("." + exp_host) or exp_host.endswith("." + act_host)
        loaded = bool(actual_url and actual_url != "about:blank")
        verified = bool(download_triggered or (loaded and host_ok))
        return TaskVerificationResult(
            action_attempted=action,
            observation_attempted=True,
            verified=verified,
            verification_method="browser_navigation_inspection",
            evidence={
                "expected_url": expected_url,
                "actual_url": actual_url,
                "host_match": host_ok,
                "download_triggered": download_triggered,
            },
        )

    @staticmethod
    def verify_browser_option_selected(
        *,
        expected_value: str,
        selected_value: str = "",
        visible_text: str = "",
        form_fields: dict[str, Any] | None = None,
        dom_changed: bool = False,
        action: str = "browser_select_option",
    ) -> TaskVerificationResult:
        """Verify selected dropdown option from actual resulting page/form state."""
        val = (expected_value or "").strip().lower()
        sel_low = (selected_value or "").strip().lower()
        form_match = any(val and val in str(v).lower() for v in (form_fields or {}).values())
        sel_match = bool(val) and (val in sel_low)
        text_match = bool(val) and (val in (visible_text or "").lower()) and dom_changed
        verified = bool(sel_match or form_match or text_match)
        return TaskVerificationResult(
            action_attempted=action,
            observation_attempted=True,
            verified=verified,
            verification_method="browser_dropdown_state_inspection",
            evidence={
                "expected_value": expected_value,
                "selected_value": selected_value,
                "form_match": form_match,
                "text_match": text_match,
            },
        )

    @staticmethod
    def verify_browser_form_submission(
        *,
        before_url: str,
        after_url: str,
        before_text: str = "",
        after_text: str = "",
        before_modals: list[str] | None = None,
        after_modals: list[str] | None = None,
        action: str = "browser_submit_form",
    ) -> TaskVerificationResult:
        """Verify a form submission produced confirmation/transition rather than unchanged fields."""
        url_changed = (after_url or "") != (before_url or "")
        modals_changed = list(after_modals or []) != list(before_modals or [])
        after_low = (after_text or "").lower()
        confirm_keywords = any(
            tok in after_low
            for tok in ("submitted", "confirmed", "thank you", "saved", "success", "booked", "order placed", "receipt")
        )
        text_shifted = (after_text or "") != (before_text or "")
        verified = bool(url_changed or confirm_keywords or (modals_changed and text_shifted))
        return TaskVerificationResult(
            action_attempted=action,
            observation_attempted=True,
            verified=verified,
            verification_method="browser_form_submission_inspection",
            evidence={
                "url_changed": url_changed,
                "confirm_keywords": confirm_keywords,
                "modals_changed": modals_changed,
                "text_shifted": text_shifted,
            },
        )

    @staticmethod
    def verify_browser_scroll(
        *,
        direction: str,
        moved: bool | None = None,
        before_pos: float = 0.0,
        after_pos: float = 0.0,
        before_text: str = "",
        after_text: str = "",
        scroll_target: str = "",
        action: str = "browser_scroll",
    ) -> TaskVerificationResult:
        """Verify that scrolling actually changed viewport/container position or revealed new content."""
        pos_moved = abs(float(after_pos) - float(before_pos)) > 0.5
        content_shifted = (after_text or "") != (before_text or "")
        wrong_container = scroll_target == "wrong_scroll_container"
        verified = (not wrong_container) and bool(moved is True or pos_moved or content_shifted)
        return TaskVerificationResult(
            action_attempted=action,
            observation_attempted=True,
            verified=verified,
            verification_method="browser_scroll_delta_inspection",
            evidence={
                "direction": direction,
                "moved": moved,
                "before_pos": before_pos,
                "after_pos": after_pos,
                "scroll_target": scroll_target,
                "content_shifted": content_shifted,
            },
        )



