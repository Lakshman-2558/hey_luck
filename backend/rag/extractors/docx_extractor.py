"""Hardened DOCX text extractor rejecting XXE/DTD entities and oversized XML bombs."""

from __future__ import annotations

import re
import xml.parsers.expat
import zipfile
from pathlib import Path

from backend.core.logging import get_logger
from backend.rag.extractors.base import BaseDocumentExtractor
from backend.rag.security import assert_not_sensitive_path, scan_content_for_secrets

logger = get_logger(__name__)

# Word XML namespace
WORD_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
MAX_DOCX_XML_BYTES = 20 * 1024 * 1024  # 20 MB cap against zip/XML bombs
_FORBIDDEN_XML_DECL_RE = re.compile(rb"<!(?:DOCTYPE|ENTITY)\b", re.IGNORECASE)


def _safe_extract_docx_paragraphs(xml_content: bytes) -> list[str]:
    """Parse word/document.xml using a locked-down expat parser (no DTD or external entities)."""
    if _FORBIDDEN_XML_DECL_RE.search(xml_content):
        raise ValueError("Unsafe XML construct detected (DOCTYPE/ENTITY declarations are prohibited).")

    parser = xml.parsers.expat.ParserCreate(namespace_separator="}")
    parser.SetParamEntityParsing(xml.parsers.expat.XML_PARAM_ENTITY_PARSING_NEVER)

    def _reject_xml_entity(*_args, **_kwargs) -> None:
        raise ValueError("Unsafe XML entity declaration encountered.")

    parser.EntityDeclHandler = _reject_xml_entity
    parser.UnparsedEntityDeclHandler = _reject_xml_entity
    parser.ExternalEntityRefHandler = lambda *_a, **_kw: 0
    parser.NotationDeclHandler = _reject_xml_entity
    parser.StartDoctypeDeclHandler = _reject_xml_entity

    paragraphs: list[str] = []
    in_paragraph = 0
    in_text = 0
    current_para_chunks: list[str] = []

    def _start_elem(name: str, _attrs: dict[str, str]) -> None:
        nonlocal in_paragraph, in_text
        local = name.split("}")[-1] if "}" in name else name
        if local == "p":
            in_paragraph += 1
            if in_paragraph == 1:
                current_para_chunks.clear()
        elif local == "t" and in_paragraph > 0:
            in_text += 1

    def _end_elem(name: str) -> None:
        nonlocal in_paragraph, in_text
        local = name.split("}")[-1] if "}" in name else name
        if local == "t" and in_text > 0:
            in_text -= 1
        elif local == "p" and in_paragraph > 0:
            in_paragraph -= 1
            if in_paragraph == 0:
                cleaned = "".join(current_para_chunks).strip()
                if cleaned:
                    paragraphs.append(cleaned)
                current_para_chunks.clear()

    def _char_data(data: str) -> None:
        if in_paragraph > 0 and in_text > 0:
            current_para_chunks.append(data)

    parser.StartElementHandler = _start_elem
    parser.EndElementHandler = _end_elem
    parser.CharacterDataHandler = _char_data

    parser.Parse(xml_content, True)
    return paragraphs


class DocxExtractor(BaseDocumentExtractor):
    """Extracts text from Microsoft Word .docx files safely."""

    @property
    def supported_extensions(self) -> set[str]:
        return {".docx"}

    def extract_text(self, file_path: Path | str) -> str:
        assert_not_sensitive_path(file_path)
        path = Path(file_path).resolve()
        assert_not_sensitive_path(path)
        if not path.exists():
            raise FileNotFoundError(f"File not found: {path}")

        if not zipfile.is_zipfile(path):
            raise ValueError(f"File is not a valid docx archive: {path}")

        try:
            with zipfile.ZipFile(path, "r") as docx_zip:
                if "word/document.xml" not in docx_zip.namelist():
                    raise ValueError(f"No word/document.xml found in {path}")

                info = docx_zip.getinfo("word/document.xml")
                if info.file_size > MAX_DOCX_XML_BYTES:
                    raise ValueError(
                        f"word/document.xml exceeds safe size limit ({info.file_size} > {MAX_DOCX_XML_BYTES} bytes)."
                    )

                with docx_zip.open(info, "r") as member:
                    xml_content = member.read(MAX_DOCX_XML_BYTES + 1)
                    if len(xml_content) > MAX_DOCX_XML_BYTES:
                        raise ValueError("word/document.xml exceeds safe size limit after decompression.")

                paragraphs = _safe_extract_docx_paragraphs(xml_content)
                result_text = "\n\n".join(paragraphs)
        except PermissionError:
            raise
        except Exception as e:
            logger.error("Failed to extract docx text from %s: %s", path, e)
            raise ValueError(f"Error parsing .docx file {path}: {e}") from e

        has_secret, secret_reason = scan_content_for_secrets(result_text, source_name=path.name)
        if has_secret:
            raise PermissionError(f"Security error: {secret_reason}")
        return result_text
