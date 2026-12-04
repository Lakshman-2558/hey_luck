"""Docx text extractor using standard library zipfile and XML parsing."""

from __future__ import annotations

import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

from backend.core.logging import get_logger
from backend.rag.extractors.base import BaseDocumentExtractor

logger = get_logger(__name__)

# Word XML namespace
WORD_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


class DocxExtractor(BaseDocumentExtractor):
    """Extracts text from Microsoft Word .docx files."""

    @property
    def supported_extensions(self) -> set[str]:
        return {".docx"}

    def extract_text(self, file_path: Path | str) -> str:
        path = Path(file_path)
        if not path.exists():
            raise FileNotFoundError(f"File not found: {path}")

        if not zipfile.is_zipfile(path):
            raise ValueError(f"File is not a valid docx archive: {path}")

        try:
            with zipfile.ZipFile(path, "r") as docx_zip:
                if "word/document.xml" not in docx_zip.namelist():
                    raise ValueError(f"No word/document.xml found in {path}")

                xml_content = docx_zip.read("word/document.xml")
                root = ET.fromstring(xml_content)

                paragraphs: list[str] = []
                # Find all paragraph tags {http://schemas.openxmlformats.org/wordprocessingml/2006/main}p
                for elem in root.iter():
                    tag_name = elem.tag.split("}")[-1] if "}" in elem.tag else elem.tag
                    if tag_name == "p":
                        # Collect all text nodes {http://...}t in this paragraph
                        para_text = "".join(
                            child.text for child in elem.iter()
                            if child.text and (child.tag.endswith("}t") or child.tag == "t")
                        )
                        cleaned = para_text.strip()
                        if cleaned:
                            paragraphs.append(cleaned)

                return "\n\n".join(paragraphs)
        except Exception as e:
            logger.error("Failed to extract docx text from %s: %s", path, e)
            raise ValueError(f"Error parsing .docx file {path}: {e}") from e
