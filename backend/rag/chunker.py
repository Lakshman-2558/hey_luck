"""Text chunking engine with configurable size, overlap, and boundary preservation."""

from __future__ import annotations

import re
from typing import Any

from backend.core.logging import get_logger
from backend.rag.models import DocumentChunk

logger = get_logger(__name__)


class TextChunker:
    """Splits raw text into overlapping semantic chunks with stable IDs and offsets."""

    def __init__(
        self,
        *,
        chunk_size: int = 600,
        chunk_overlap: int = 100,
        min_chunk_length: int = 20,
    ) -> None:
        if chunk_overlap >= chunk_size:
            raise ValueError("chunk_overlap must be strictly less than chunk_size")
        self.chunk_size = chunk_size
        self.chunk_overlap = chunk_overlap
        self.min_chunk_length = min_chunk_length

    def _estimate_tokens(self, text: str) -> int:
        """Estimate token count (~4 characters per token)."""
        return max(1, len(text) // 4)

    def chunk_text(
        self,
        text: str,
        *,
        document_id: str,
        extra_metadata: dict[str, Any] | None = None,
    ) -> list[DocumentChunk]:
        """Produce overlapping chunks from input text."""
        cleaned = text.strip()
        if not cleaned:
            return []

        if len(cleaned) <= self.chunk_size:
            return [
                DocumentChunk(
                    id=f"{document_id}#chunk_0",
                    document_id=document_id,
                    chunk_index=0,
                    text=cleaned,
                    token_count=self._estimate_tokens(cleaned),
                    start_char=0,
                    end_char=len(cleaned),
                    metadata=dict(extra_metadata or {}),
                )
            ]

        chunks: list[DocumentChunk] = []
        start = 0
        total_len = len(cleaned)
        chunk_idx = 0

        while start < total_len:
            end = min(start + self.chunk_size, total_len)

            # If not at the end of the text, look for a natural boundary to break
            if end < total_len:
                # Look backwards for paragraph, newline, sentence, or word boundary
                slice_window = cleaned[start:end]

                break_offset = -1
                for delimiter in ("\n\n", "\n", ". ", "; ", ", ", " "):
                    pos = slice_window.rfind(delimiter)
                    if pos > self.chunk_size // 3:
                        break_offset = pos + len(delimiter)
                        break

                if break_offset > 0:
                    end = start + break_offset

            chunk_text = cleaned[start:end].strip()

            if len(chunk_text) >= self.min_chunk_length:
                chunk_id = f"{document_id}#chunk_{chunk_idx}"
                chunks.append(
                    DocumentChunk(
                        id=chunk_id,
                        document_id=document_id,
                        chunk_index=chunk_idx,
                        text=chunk_text,
                        token_count=self._estimate_tokens(chunk_text),
                        start_char=start,
                        end_char=end,
                        metadata=dict(extra_metadata or {}),
                    )
                )
                chunk_idx += 1

            # Advance window by (chunk_length - overlap)
            step = (end - start) - self.chunk_overlap
            if step <= 0:
                step = max(1, self.chunk_size - self.chunk_overlap)
            start += step

        return chunks
