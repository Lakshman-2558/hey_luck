"""Data models for Hey Luck RAG (Document ingestion, chunking, and search)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class DocumentMetadata(BaseModel):
    """Metadata for an ingested document."""

    id: str = Field(..., description="Unique document ID (UUID or content-addressed)")
    filename: str = Field(..., description="Original filename")
    file_path: str = Field(..., description="Normalized path where document is located")
    file_hash: str = Field(..., description="SHA-256 checksum of file contents")
    file_size: int = Field(default=0, description="Size in bytes")
    mime_type: str | None = Field(default=None, description="MIME type or file extension category")
    total_chunks: int = Field(default=0, ge=0, description="Number of chunks extracted")
    created_at: datetime = Field(default_factory=datetime.now)
    updated_at: datetime = Field(default_factory=datetime.now)
    extra_metadata: dict[str, Any] = Field(default_factory=dict)


class DocumentChunk(BaseModel):
    """A granular semantic slice of an ingested document."""

    id: str = Field(..., description="Unique chunk ID (e.g. {doc_id}#chunk_{index})")
    document_id: str = Field(..., description="Parent document identifier")
    chunk_index: int = Field(..., ge=0, description="0-indexed position in document")
    text: str = Field(..., min_length=1, description="Raw chunk text payload")
    token_count: int = Field(default=0, ge=0, description="Estimated token count")
    start_char: int = Field(default=0, ge=0, description="Starting character offset in source text")
    end_char: int = Field(default=0, ge=0, description="Ending character offset in source text")
    metadata: dict[str, Any] = Field(default_factory=dict, description="Chunk-level metadata")


class RAGSearchResult(BaseModel):
    """Container for retrieved document chunk results with citation details."""

    chunk: DocumentChunk = Field(..., description="Retrieved chunk payload")
    score: float = Field(default=0.0, ge=0.0, description="Normalized relevance score")
    engine_score: float = Field(default=0.0, description="Raw similarity or retrieval score")
    citation: str = Field(..., description="Human/model-readable citation reference")
    document: DocumentMetadata | None = Field(
        default=None, description="Parent document metadata if joined"
    )
