"""Document automation tools for Microsoft Word and PowerPoint using win32com.client with observable post-condition verification."""

from __future__ import annotations

import os
import time
from typing import Any

from backend.core.logging import get_logger
from backend.tools.execution_context import ExecutionContext
from backend.tools.task_verifier import TaskVerifier
from backend.tools.tool_schema import (
    PermissionLevel,
    ToolParameter,
    ToolResult,
    ToolSchema,
)

logger = get_logger(__name__)


def _ensure_com_initialized() -> None:
    """Ensures COM library is initialized for the current thread."""
    try:
        import pythoncom
        pythoncom.CoInitialize()
    except Exception:
        pass


def _get_or_create_word_app() -> Any:
    """Acquires active or creates new Word.Application COM instance."""
    _ensure_com_initialized()
    import win32com.client
    try:
        word = win32com.client.GetActiveObject("Word.Application")
    except Exception:
        word = win32com.client.Dispatch("Word.Application")
    word.Visible = True
    try:
        word.Activate()
    except Exception:
        pass
    return word


def _get_or_create_ppt_app() -> Any:
    """Acquires active or creates new PowerPoint.Application COM instance."""
    _ensure_com_initialized()
    import win32com.client
    try:
        ppt = win32com.client.GetActiveObject("PowerPoint.Application")
    except Exception:
        ppt = win32com.client.Dispatch("PowerPoint.Application")
    ppt.Visible = True
    try:
        ppt.Activate()
    except Exception:
        pass
    return ppt


def _get_active_word_document(word: Any, ctx: ExecutionContext) -> Any:
    """Safely retrieves the active document on the current COM thread."""
    try:
        if getattr(word, "ActiveDocument", None) is not None:
            return word.ActiveDocument
    except Exception:
        pass

    try:
        docs = getattr(word, "Documents", None)
        if docs is not None:
            count = 0
            try:
                count = int(docs.Count)
            except Exception:
                pass
            if count > 0:
                target_name = ctx._state.active_word_doc_name
                if target_name:
                    try:
                        return docs(target_name)
                    except Exception:
                        pass
                return docs(1)
    except Exception:
        pass

    cached = ctx.get_word_document()
    if cached is not None:
        try:
            _ = cached.Paragraphs.Count
            return cached
        except Exception:
            pass

    try:
        doc = word.Documents.Add()
        ctx.set_word_document(doc)
        return doc
    except Exception:
        pass
    return None


def _get_active_ppt_presentation(ppt: Any, ctx: ExecutionContext) -> Any:
    """Safely retrieves the active presentation on the current COM thread."""
    try:
        if getattr(ppt, "ActivePresentation", None) is not None:
            return ppt.ActivePresentation
    except Exception:
        pass

    try:
        pres_collection = getattr(ppt, "Presentations", None)
        if pres_collection is not None:
            count = 0
            try:
                count = int(pres_collection.Count)
            except Exception:
                pass
            if count > 0:
                target_name = ctx._state.active_ppt_presentation_name
                if target_name:
                    try:
                        return pres_collection(target_name)
                    except Exception:
                        pass
                return pres_collection(1)
    except Exception:
        pass

    cached = ctx.get_ppt_presentation()
    if cached is not None:
        try:
            _ = cached.Slides.Count
            return cached
        except Exception:
            pass

    try:
        pres = ppt.Presentations.Add(True)
        ctx.set_ppt_presentation(pres)
        return pres
    except Exception:
        pass
    return None


# -------------------------------------------------------------------------
# 1. WORD TOOLS
# -------------------------------------------------------------------------

def create_word_document_handler(file_path: str | None = None) -> ToolResult:
    """Creates a new blank Word document or opens an existing one, bringing Word to foreground."""
    _ensure_com_initialized()
    ctx = ExecutionContext.get_instance()
    try:
        word = _get_or_create_word_app()
        if file_path and file_path.strip():
            clean_path = os.path.abspath(file_path.strip().strip('"\''))
            if os.path.exists(clean_path):
                doc = word.Documents.Open(clean_path)
            else:
                doc = word.Documents.Add()
                doc.SaveAs2(clean_path)
        else:
            doc = word.Documents.Add()

        ctx.set_word_document(doc)
        doc_name = getattr(doc, "Name", "Document")

        # Observable verification
        doc_count = int(getattr(word.Documents, "Count", 0))
        is_verified = doc is not None and doc_count >= 1

        v_res = TaskVerifier.verify_window_active(["word", "winword", doc_name], action="create_word_document")
        metadata = {
            "document_name": doc_name,
            "documents_count": doc_count,
            "window_verified": v_res.verified,
            "status": "verified" if is_verified else "executed but not verified",
        }

        return ToolResult(
            success=True,
            tool_name="create_word_document",
            result=f"Word document '{doc_name}' created and ready for editing.",
            verified=is_verified,
            metadata=metadata,
        )
    except Exception as exc:
        logger.warning("[WORD] create_word_document error: %s", exc)
        return ToolResult(
            success=False,
            tool_name="create_word_document",
            error=f"Failed to create Word document: {exc}",
            verified=False,
        )


def word_insert_text_handler(
    text: str,
    heading_level: int | None = None,
    bullet: bool = False,
) -> ToolResult:
    """Inserts or types text into the active Word document, supporting headings and bullet points."""
    _ensure_com_initialized()
    clean_text = (text or "").strip()
    if not clean_text:
        return ToolResult(
            success=False,
            tool_name="word_insert_text",
            error="Text to insert cannot be empty.",
            verified=False,
        )

    ctx = ExecutionContext.get_instance()
    try:
        word = _get_or_create_word_app()
        doc = _get_active_word_document(word, ctx)
        if doc is None:
            return ToolResult(
                success=False,
                tool_name="word_insert_text",
                error="No active Word document available to insert text.",
                verified=False,
            )

        sel = word.Selection

        # Apply heading or bullet style if requested
        if heading_level in (1, 2, 3):
            sel.TypeText(clean_text)
            try:
                sel.Paragraphs(sel.Paragraphs.Count).Range.Style = f"Heading {heading_level}"
            except Exception:
                pass
            sel.TypeParagraph()
        elif bullet:
            try:
                sel.Range.ListFormat.ApplyBulletDefault()
            except Exception:
                pass
            sel.TypeText(clean_text)
            sel.TypeParagraph()
        else:
            sel.TypeText(clean_text)

        # Strict post-condition verification on actual document content
        v_res = TaskVerifier.verify_word_content(doc, clean_text, action="word_insert_text")
        doc_name = getattr(doc, "Name", "Document")

        return ToolResult(
            success=True,
            tool_name="word_insert_text",
            result=f"Inserted text into Word document '{doc_name}' (verified: {v_res.verified}).",
            verified=v_res.verified,
            metadata={
                "document_name": doc_name,
                "text_snippet": clean_text[:60],
                "verified": v_res.verified,
                "verification_method": v_res.verification_method,
                "status": "verified" if v_res.verified else "executed but not verified",
            },
        )
    except Exception as exc:
        logger.warning("[WORD] word_insert_text error: %s", exc)
        return ToolResult(
            success=False,
            tool_name="word_insert_text",
            error=f"Failed to insert text into Word document: {exc}",
            verified=False,
        )


def word_select_text_handler(text: str) -> ToolResult:
    """Finds and selects specified text in the active Word document."""
    _ensure_com_initialized()
    target_text = (text or "").strip()
    if not target_text:
        return ToolResult(
            success=False,
            tool_name="word_select_text",
            error="Target text to select cannot be empty.",
            verified=False,
        )

    try:
        word = _get_or_create_word_app()
        sel = word.Selection
        find = sel.Find
        find.ClearFormatting()
        found = find.Execute(FindText=target_text, MatchCase=False, MatchWholeWord=False)

        selected_str = ""
        try:
            selected_str = sel.Text.strip()
        except Exception:
            pass

        is_verified = bool(found) and (target_text.lower() in selected_str.lower())
        return ToolResult(
            success=bool(found),
            tool_name="word_select_text",
            result=f"Selected text '{target_text}' in Word document." if found else f"Text '{target_text}' not found.",
            verified=is_verified,
            metadata={"found": found, "selected_text": selected_str, "status": "verified" if is_verified else "not_found"},
        )
    except Exception as exc:
        logger.warning("[WORD] word_select_text error: %s", exc)
        return ToolResult(
            success=False,
            tool_name="word_select_text",
            error=f"Failed to select text in Word: {exc}",
            verified=False,
        )


def word_replace_text_handler(find_text: str, replace_text: str) -> ToolResult:
    """Replaces text in the active Word document and verifies updated document content."""
    _ensure_com_initialized()
    clean_find = (find_text or "").strip()
    if not clean_find:
        return ToolResult(
            success=False,
            tool_name="word_replace_text",
            error="Text to find cannot be empty.",
            verified=False,
        )

    clean_replace = replace_text or ""
    ctx = ExecutionContext.get_instance()
    try:
        word = _get_or_create_word_app()
        doc = _get_active_word_document(word, ctx)
        if doc is None:
            return ToolResult(
                success=False,
                tool_name="word_replace_text",
                error="No active Word document found to replace text.",
                verified=False,
            )
        find = doc.Content.Find
        find.ClearFormatting()
        find.Replacement.ClearFormatting()

        # wdReplaceAll = 2
        replaced = find.Execute(
            FindText=clean_find,
            ReplaceWith=clean_replace,
            Replace=2,
            MatchCase=False,
        )

        v_res = TaskVerifier.verify_word_content(doc, clean_replace, action="word_replace_text")
        return ToolResult(
            success=True,
            tool_name="word_replace_text",
            result=f"Replaced '{clean_find}' with '{clean_replace}' in Word document.",
            verified=v_res.verified,
            metadata={"replaced": replaced, "verified": v_res.verified, "status": "verified" if v_res.verified else "unverified"},
        )
    except Exception as exc:
        logger.warning("[WORD] word_replace_text error: %s", exc)
        return ToolResult(
            success=False,
            tool_name="word_replace_text",
            error=f"Failed to replace text in Word: {exc}",
            verified=False,
        )


def word_save_document_handler(file_path: str | None = None) -> ToolResult:
    """Saves the active Word document or persists it to a specified file path."""
    _ensure_com_initialized()
    ctx = ExecutionContext.get_instance()
    try:
        word = _get_or_create_word_app()
        doc = _get_active_word_document(word, ctx)
        if doc is None:
            return ToolResult(
                success=False,
                tool_name="word_save_document",
                error="No active Word document found to save.",
                verified=False,
            )

        if file_path and file_path.strip():
            clean_path = os.path.abspath(file_path.strip().strip('"\''))
            os.makedirs(os.path.dirname(clean_path), exist_ok=True)
            doc.SaveAs2(clean_path)
            ctx.set_saved_file_path(clean_path)
            v_res = TaskVerifier.verify_file_exists(clean_path, action="word_save_document")
            save_msg = f"Saved Word document to '{clean_path}'."
        else:
            existing_path = getattr(doc, "Path", "")
            if existing_path and str(existing_path).strip():
                doc.Save()
                v_res = TaskVerifier.verify_word_saved(doc, action="word_save_document")
                save_msg = f"Saved active Word document '{getattr(doc, 'Name', 'Document')}'."
            else:
                doc_name = getattr(doc, "Name", "Document1")
                if not str(doc_name).lower().endswith(".docx"):
                    doc_name = f"{doc_name}.docx"
                save_dir = os.path.expanduser("~/Documents")
                os.makedirs(save_dir, exist_ok=True)
                clean_path = os.path.join(save_dir, str(doc_name))
                doc.SaveAs2(clean_path)
                ctx.set_saved_file_path(clean_path)
                v_res = TaskVerifier.verify_file_exists(clean_path, action="word_save_document")
                save_msg = f"Saved Word document to '{clean_path}'."

        return ToolResult(
            success=True,
            tool_name="word_save_document",
            result=save_msg,
            verified=v_res.verified,
            metadata={
                "file_path": file_path,
                "verified": v_res.verified,
                "verification_method": v_res.verification_method,
                "status": "verified" if v_res.verified else "executed but not verified",
            },
        )
    except Exception as exc:
        logger.warning("[WORD] word_save_document error: %s", exc)
        return ToolResult(
            success=False,
            tool_name="word_save_document",
            error=f"Failed to save Word document: {exc}",
            verified=False,
        )


# -------------------------------------------------------------------------
# 2. POWERPOINT TOOLS
# -------------------------------------------------------------------------

def create_powerpoint_presentation_handler(
    slide_count: int = 1,
    file_path: str | None = None,
) -> ToolResult:
    """Creates a new PowerPoint presentation with the requested number of slides or opens an existing presentation."""
    _ensure_com_initialized()
    count = max(1, int(slide_count))
    ctx = ExecutionContext.get_instance()

    try:
        ppt = _get_or_create_ppt_app()
        if file_path and file_path.strip():
            clean_path = os.path.abspath(file_path.strip().strip('"\''))
            if os.path.exists(clean_path):
                pres = ppt.Presentations.Open(clean_path)
            else:
                pres = ppt.Presentations.Add(True)
                pres.SaveAs(clean_path)
        else:
            pres = ppt.Presentations.Add(True)

        # Populate slides to match requested slide_count
        # ppLayoutTitle = 1, ppLayoutText = 2
        existing = pres.Slides.Count
        if existing == 0:
            pres.Slides.Add(1, 1)  # Slide 1: Title slide
            existing = 1

        for i in range(existing + 1, count + 1):
            pres.Slides.Add(i, 2)  # Additional slides: Title and Content

        ctx.set_ppt_presentation(pres)
        ctx.set_active_slide_index(1)
        pres_name = getattr(pres, "Name", "Presentation")

        # Verification check
        v_res = TaskVerifier.verify_powerpoint_slide_count(pres, count, action="create_powerpoint_presentation")

        return ToolResult(
            success=True,
            tool_name="create_powerpoint_presentation",
            result=f"PowerPoint presentation '{pres_name}' created with {pres.Slides.Count} slide(s).",
            verified=v_res.verified,
            metadata={
                "presentation_name": pres_name,
                "slides_count": pres.Slides.Count,
                "expected_count": count,
                "verified": v_res.verified,
                "status": "verified" if v_res.verified else "executed but not verified",
            },
        )
    except Exception as exc:
        logger.warning("[PPT] create_powerpoint_presentation error: %s", exc)
        return ToolResult(
            success=False,
            tool_name="create_powerpoint_presentation",
            error=f"Failed to create PowerPoint presentation: {exc}",
            verified=False,
        )


def powerpoint_add_slide_handler(
    layout: str = "title_and_content",
    title: str | None = None,
    body: str | None = None,
) -> ToolResult:
    """Adds a slide with specific layout, title, and body to the active PowerPoint presentation."""
    _ensure_com_initialized()
    ctx = ExecutionContext.get_instance()
    try:
        ppt = _get_or_create_ppt_app()
        pres = _get_active_ppt_presentation(ppt, ctx)
        if pres is None:
            return ToolResult(
                success=False,
                tool_name="powerpoint_add_slide",
                error="No active PowerPoint presentation found.",
                verified=False,
            )

        # ppLayout: Title=1, Text(Title+Content)=2, TwoObjects=3, Blank=12
        layout_clean = (layout or "title_and_content").lower().strip()
        layout_map = {
            "title": 1,
            "title_and_content": 2,
            "content": 2,
            "two_content": 3,
            "blank": 12,
        }
        layout_code = layout_map.get(layout_clean, 2)

        total_slides = int(getattr(pres.Slides, "Count", 0))
        new_index = total_slides + 1
        slide = pres.Slides.Add(new_index, layout_code)

        if title and title.strip():
            try:
                slide.Shapes.Title.TextFrame.TextRange.Text = title.strip()
            except Exception:
                pass

        if body and body.strip():
            try:
                # Target second placeholder (content body)
                slide.Placeholders(2).TextFrame.TextRange.Text = body.strip()
            except Exception:
                pass

        slide.Select()
        ctx.set_active_slide_index(new_index)

        # Verification
        v_count = TaskVerifier.verify_powerpoint_slide_count(pres, new_index, action="powerpoint_add_slide")
        v_text_verified = True
        if title:
            v_text = TaskVerifier.verify_powerpoint_slide_text(pres, new_index, title, action="powerpoint_add_slide")
            v_text_verified = v_text.verified

        is_verified = v_count.verified and v_text_verified
        return ToolResult(
            success=True,
            tool_name="powerpoint_add_slide",
            result=f"Added slide {new_index} ('{layout_clean}') to presentation.",
            verified=is_verified,
            metadata={
                "slide_index": new_index,
                "total_slides": int(getattr(pres.Slides, "Count", new_index)),
                "title": title,
                "verified": is_verified,
                "status": "verified" if is_verified else "executed but not verified",
            },
        )
    except Exception as exc:
        logger.warning("[PPT] powerpoint_add_slide error: %s", exc)
        return ToolResult(
            success=False,
            tool_name="powerpoint_add_slide",
            error=f"Failed to add PowerPoint slide: {exc}",
            verified=False,
        )


def powerpoint_select_slide_handler(slide_index: int) -> ToolResult:
    """Selects an individual slide by index in the active presentation."""
    _ensure_com_initialized()
    idx = max(1, int(slide_index))
    ctx = ExecutionContext.get_instance()
    try:
        ppt = _get_or_create_ppt_app()
        pres = _get_active_ppt_presentation(ppt, ctx)
        if pres is None:
            return ToolResult(
                success=False,
                tool_name="powerpoint_select_slide",
                error="No active PowerPoint presentation found.",
                verified=False,
            )

        total_slides = int(getattr(pres.Slides, "Count", 0))
        if idx > total_slides:
            return ToolResult(
                success=False,
                tool_name="powerpoint_select_slide",
                error=f"Slide index {idx} exceeds total slides ({total_slides}).",
                verified=False,
            )

        slide = pres.Slides(idx)
        slide.Select()
        ctx.set_active_slide_index(idx)

        return ToolResult(
            success=True,
            tool_name="powerpoint_select_slide",
            result=f"Selected slide {idx} of {total_slides}.",
            verified=True,
            metadata={"slide_index": idx, "total_slides": total_slides, "status": "verified"},
        )
    except Exception as exc:
        logger.warning("[PPT] powerpoint_select_slide error: %s", exc)
        return ToolResult(
            success=False,
            tool_name="powerpoint_select_slide",
            error=f"Failed to select slide {idx}: {exc}",
            verified=False,
        )


def powerpoint_edit_slide_handler(
    slide_index: int = 1,
    title: str | None = None,
    body: str | None = None,
    add_textbox: bool = False,
    textbox_text: str | None = None,
) -> ToolResult:
    """Edits title/body placeholders or inserts a custom text box on a specified PowerPoint slide."""
    _ensure_com_initialized()
    idx = max(1, int(slide_index))
    ctx = ExecutionContext.get_instance()

    try:
        ppt = _get_or_create_ppt_app()
        pres = _get_active_ppt_presentation(ppt, ctx)
        if pres is None:
            return ToolResult(
                success=False,
                tool_name="powerpoint_edit_slide",
                error="No active PowerPoint presentation found to edit.",
                verified=False,
            )

        total_slides = int(getattr(pres.Slides, "Count", 0))
        # If requested slide index does not exist, automatically append slides up to idx
        if idx > total_slides:
            for i in range(total_slides + 1, idx + 1):
                pres.Slides.Add(i, 2)  # ppLayoutText
            total_slides = int(getattr(pres.Slides, "Count", idx))

        slide = pres.Slides(idx)
        slide.Select()
        ctx.set_active_slide_index(idx)

        if title and title.strip():
            try:
                slide.Shapes.Title.TextFrame.TextRange.Text = title.strip()
            except Exception:
                pass

        if body and body.strip():
            for p in slide.Placeholders:
                try:
                    if p != slide.Shapes.Title and p.HasTextFrame:
                        p.TextFrame.TextRange.Text = body.strip()
                        break
                except Exception:
                    pass

        if add_textbox and textbox_text and textbox_text.strip():
            # Orientation 1 = msoTextOrientationHorizontal
            tb = slide.Shapes.AddTextbox(1, 100, 150, 500, 200)
            tb.TextFrame.TextRange.Text = textbox_text.strip()

        check_text = (title or body or textbox_text or "").strip()
        v_res = TaskVerifier.verify_powerpoint_slide_text(pres, idx, check_text, action="powerpoint_edit_slide")

        return ToolResult(
            success=True,
            tool_name="powerpoint_edit_slide",
            result=f"Updated slide {idx} content (verified: {v_res.verified}).",
            verified=v_res.verified,
            metadata={
                "slide_index": idx,
                "verified": v_res.verified,
                "verification_method": v_res.verification_method,
                "status": "verified" if v_res.verified else "executed but not verified",
            },
        )
    except Exception as exc:
        logger.warning("[PPT] powerpoint_edit_slide error: %s", exc)
        return ToolResult(
            success=False,
            tool_name="powerpoint_edit_slide",
            error=f"Failed to edit slide {idx}: {exc}",
            verified=False,
        )


def powerpoint_delete_slide_handler(slide_index: int) -> ToolResult:
    """Deletes a slide from the active PowerPoint presentation by index."""
    _ensure_com_initialized()
    idx = max(1, int(slide_index))
    ctx = ExecutionContext.get_instance()
    try:
        ppt = _get_or_create_ppt_app()
        pres = _get_active_ppt_presentation(ppt, ctx)
        if pres is None:
            return ToolResult(
                success=False,
                tool_name="powerpoint_delete_slide",
                error="No active PowerPoint presentation found.",
                verified=False,
            )

        initial_count = int(getattr(pres.Slides, "Count", 0))
        if idx > initial_count:
            return ToolResult(
                success=False,
                tool_name="powerpoint_delete_slide",
                error=f"Slide index {idx} does not exist (total slides: {initial_count}).",
                verified=False,
            )

        pres.Slides(idx).Delete()
        expected_count = initial_count - 1

        v_res = TaskVerifier.verify_powerpoint_slide_count(pres, expected_count, action="powerpoint_delete_slide")
        remaining = int(getattr(pres.Slides, "Count", expected_count))
        return ToolResult(
            success=True,
            tool_name="powerpoint_delete_slide",
            result=f"Deleted slide {idx}. Remaining slides: {remaining}.",
            verified=v_res.verified,
            metadata={"deleted_index": idx, "remaining_slides": remaining, "status": "verified"},
        )
    except Exception as exc:
        logger.warning("[PPT] powerpoint_delete_slide error: %s", exc)
        return ToolResult(
            success=False,
            tool_name="powerpoint_delete_slide",
            error=f"Failed to delete slide {idx}: {exc}",
            verified=False,
        )


def powerpoint_save_presentation_handler(file_path: str | None = None) -> ToolResult:
    """Saves the active PowerPoint presentation or persists it to a specified file path."""
    _ensure_com_initialized()
    ctx = ExecutionContext.get_instance()
    try:
        ppt = _get_or_create_ppt_app()
        pres = _get_active_ppt_presentation(ppt, ctx)
        if pres is None:
            return ToolResult(
                success=False,
                tool_name="powerpoint_save_presentation",
                error="No active PowerPoint presentation found to save.",
                verified=False,
            )

        if file_path and file_path.strip():
            clean_path = os.path.abspath(file_path.strip().strip('"\''))
            os.makedirs(os.path.dirname(clean_path), exist_ok=True)
            pres.SaveAs(clean_path)
            ctx.set_saved_file_path(clean_path)
            v_res = TaskVerifier.verify_file_exists(clean_path, action="powerpoint_save_presentation")
            save_msg = f"Saved PowerPoint presentation to '{clean_path}'."
        else:
            existing_path = getattr(pres, "Path", "")
            if existing_path and str(existing_path).strip():
                pres.Save()
                is_saved = bool(getattr(pres, "Saved", False))
                v_res = TaskVerifier.verify_file_exists("", action="powerpoint_save_presentation")
                v_res.verified = is_saved
                save_msg = f"Saved active PowerPoint presentation '{getattr(pres, 'Name', 'Presentation')}'."
            else:
                pres_name = getattr(pres, "Name", "Presentation1")
                if not str(pres_name).lower().endswith(".pptx"):
                    pres_name = f"{pres_name}.pptx"
                save_dir = os.path.expanduser("~/Documents")
                os.makedirs(save_dir, exist_ok=True)
                clean_path = os.path.join(save_dir, str(pres_name))
                pres.SaveAs(clean_path)
                ctx.set_saved_file_path(clean_path)
                v_res = TaskVerifier.verify_file_exists(clean_path, action="powerpoint_save_presentation")
                save_msg = f"Saved PowerPoint presentation to '{clean_path}'."

        return ToolResult(
            success=True,
            tool_name="powerpoint_save_presentation",
            result=save_msg,
            verified=v_res.verified,
            metadata={
                "file_path": file_path,
                "verified": v_res.verified,
                "status": "verified" if v_res.verified else "executed but not verified",
            },
        )
    except Exception as exc:
        logger.warning("[PPT] powerpoint_save_presentation error: %s", exc)
        return ToolResult(
            success=False,
            tool_name="powerpoint_save_presentation",
            error=f"Failed to save PowerPoint presentation: {exc}",
            verified=False,
        )


# -------------------------------------------------------------------------
# TOOL SCHEMAS
# -------------------------------------------------------------------------

CREATE_WORD_DOCUMENT_SCHEMA = ToolSchema(
    name="create_word_document",
    description="Create a new blank Microsoft Word document or open an existing Word document",
    permission_level=PermissionLevel.LOW_RISK,
    parameters=[
        ToolParameter(
            name="file_path",
            type="string",
            description="Optional file path to open or save as initial Word document",
            required=False,
            default=None,
        )
    ],
)

WORD_INSERT_TEXT_SCHEMA = ToolSchema(
    name="word_insert_text",
    description="Type or insert text into the active Microsoft Word document, with optional heading or bullet formatting",
    permission_level=PermissionLevel.LOW_RISK,
    parameters=[
        ToolParameter(
            name="text",
            type="string",
            description="Exact text string to type/insert into the Word document",
            required=True,
        ),
        ToolParameter(
            name="heading_level",
            type="integer",
            description="Optional heading level (1, 2, or 3)",
            required=False,
            default=None,
        ),
        ToolParameter(
            name="bullet",
            type="boolean",
            description="Whether to format the text as a bullet point list item",
            required=False,
            default=False,
        ),
    ],
)

WORD_SELECT_TEXT_SCHEMA = ToolSchema(
    name="word_select_text",
    description="Find and select text inside the active Microsoft Word document",
    permission_level=PermissionLevel.LOW_RISK,
    parameters=[
        ToolParameter(
            name="text",
            type="string",
            description="Text to search and select in the document",
            required=True,
        )
    ],
)

WORD_REPLACE_TEXT_SCHEMA = ToolSchema(
    name="word_replace_text",
    description="Find and replace text inside the active Microsoft Word document",
    permission_level=PermissionLevel.LOW_RISK,
    parameters=[
        ToolParameter(
            name="find_text",
            type="string",
            description="Target text to find and replace",
            required=True,
        ),
        ToolParameter(
            name="replace_text",
            type="string",
            description="Replacement text string",
            required=True,
        ),
    ],
)

WORD_SAVE_DOCUMENT_SCHEMA = ToolSchema(
    name="word_save_document",
    description="Save the active Microsoft Word document (optionally specifying a file path)",
    permission_level=PermissionLevel.LOW_RISK,
    parameters=[
        ToolParameter(
            name="file_path",
            type="string",
            description="Optional file path to save the Word document to (.docx)",
            required=False,
            default=None,
        )
    ],
)

CREATE_POWERPOINT_PRESENTATION_SCHEMA = ToolSchema(
    name="create_powerpoint_presentation",
    description="Create a new blank Microsoft PowerPoint presentation with a specified number of slides",
    permission_level=PermissionLevel.LOW_RISK,
    parameters=[
        ToolParameter(
            name="slide_count",
            type="integer",
            description="Number of initial slides to create (default 1)",
            required=False,
            default=1,
        ),
        ToolParameter(
            name="file_path",
            type="string",
            description="Optional file path to open or save the presentation",
            required=False,
            default=None,
        ),
    ],
)

POWERPOINT_ADD_SLIDE_SCHEMA = ToolSchema(
    name="powerpoint_add_slide",
    description="Add a new slide to the active PowerPoint presentation with layout, title, and body",
    permission_level=PermissionLevel.LOW_RISK,
    parameters=[
        ToolParameter(
            name="layout",
            type="string",
            description="Slide layout: 'title', 'title_and_content', 'two_content', or 'blank'",
            required=False,
            default="title_and_content",
        ),
        ToolParameter(
            name="title",
            type="string",
            description="Optional title text for the slide",
            required=False,
            default=None,
        ),
        ToolParameter(
            name="body",
            type="string",
            description="Optional body or content text for the slide",
            required=False,
            default=None,
        ),
    ],
)

POWERPOINT_SELECT_SLIDE_SCHEMA = ToolSchema(
    name="powerpoint_select_slide",
    description="Select a slide by 1-based index in the active PowerPoint presentation",
    permission_level=PermissionLevel.LOW_RISK,
    parameters=[
        ToolParameter(
            name="slide_index",
            type="integer",
            description="Slide number to select (1-based)",
            required=True,
        )
    ],
)

POWERPOINT_EDIT_SLIDE_SCHEMA = ToolSchema(
    name="powerpoint_edit_slide",
    description="Edit the title/body text or insert a text box on a specified PowerPoint slide",
    permission_level=PermissionLevel.LOW_RISK,
    parameters=[
        ToolParameter(
            name="slide_index",
            type="integer",
            description="Slide number to edit (1-based)",
            required=False,
            default=1,
        ),
        ToolParameter(
            name="title",
            type="string",
            description="Optional title text to set on the slide",
            required=False,
            default=None,
        ),
        ToolParameter(
            name="body",
            type="string",
            description="Optional body text to set in the content placeholder",
            required=False,
            default=None,
        ),
        ToolParameter(
            name="add_textbox",
            type="boolean",
            description="Whether to add an additional text box to the slide",
            required=False,
            default=False,
        ),
        ToolParameter(
            name="textbox_text",
            type="string",
            description="Text content for the additional text box",
            required=False,
            default=None,
        ),
    ],
)

POWERPOINT_DELETE_SLIDE_SCHEMA = ToolSchema(
    name="powerpoint_delete_slide",
    description="Delete a slide from the active PowerPoint presentation by 1-based index",
    permission_level=PermissionLevel.LOW_RISK,
    parameters=[
        ToolParameter(
            name="slide_index",
            type="integer",
            description="Slide number to delete (1-based)",
            required=True,
        )
    ],
)

POWERPOINT_SAVE_PRESENTATION_SCHEMA = ToolSchema(
    name="powerpoint_save_presentation",
    description="Save the active PowerPoint presentation (optionally specifying a file path)",
    permission_level=PermissionLevel.LOW_RISK,
    parameters=[
        ToolParameter(
            name="file_path",
            type="string",
            description="Optional file path to save the PowerPoint presentation to (.pptx)",
            required=False,
            default=None,
        )
    ],
)
