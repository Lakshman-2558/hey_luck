"""Unified RAG Service orchestrating ingestion, extraction, chunking, storage, and search."""

from __future__ import annotations

import hashlib
import re
import uuid
from pathlib import Path
from typing import Any

from backend.core.logging import get_logger
from backend.rag.chunker import TextChunker
from backend.rag.context import RAGContextBuilder
from backend.rag.extractors.registry import DocumentExtractorRegistry
from backend.rag.models import DocumentChunk, DocumentMetadata, RAGSearchResult
from backend.rag.security import scan_content_for_secrets, validate_safe_rag_path
from backend.rag.storage import RAGRepository
from backend.rag.vector_index import RAGVectorIndex
from backend.tools.tool_validator import ToolValidator

logger = get_logger(__name__)


def compute_file_hash(file_path: Path | str) -> str:
    """Compute SHA-256 hash of a file for duplicate detection and change tracking."""
    hasher = hashlib.sha256()
    with open(file_path, "rb") as f:
        while chunk := f.read(65536):
            hasher.update(chunk)
    return hasher.hexdigest()


class RAGService:
    """Core RAG service providing ingestion, deletion, retrieval, and context building."""

    def __init__(
        self,
        repository: RAGRepository | None = None,
        extractor_registry: DocumentExtractorRegistry | None = None,
        chunker: TextChunker | None = None,
        vector_index: RAGVectorIndex | None = None,
        context_builder: RAGContextBuilder | None = None,
        validator: ToolValidator | None = None,
        *,
        auto_sync: bool = True,
    ) -> None:
        self._repo = repository or RAGRepository()
        self._extractors = extractor_registry or DocumentExtractorRegistry()
        self._chunker = chunker or TextChunker()
        self._vector_index = vector_index or RAGVectorIndex()
        self._context_builder = context_builder or RAGContextBuilder()
        self._validator = validator or ToolValidator()

        if auto_sync:
            self.sync_index_from_storage()

    @property
    def repository(self) -> RAGRepository:
        return self._repo

    @property
    def vector_index(self) -> RAGVectorIndex:
        return self._vector_index

    @property
    def context_builder(self) -> RAGContextBuilder:
        return self._context_builder

    def sync_index_from_storage(self, limit: int = 5000) -> None:
        """Load stored chunks from SQLite into vector index on initialization."""
        try:
            chunks = self._repo.get_all_chunks(limit=limit)
            if chunks:
                self._vector_index.add_chunks(chunks)
                logger.info("Synced %d chunks into RAG vector index.", len(chunks))
        except Exception as e:
            logger.warning("Could not pre-sync RAG chunks into vector index: %s", e)

    def ingest_file(
        self,
        file_path: Path | str,
        *,
        extra_metadata: dict[str, Any] | None = None,
        enforce_workspace: bool = True,
    ) -> tuple[DocumentMetadata, bool]:
        """Ingests, chunks, and indexes a file.

        Returns:
            tuple[DocumentMetadata, bool]: (metadata, was_created_or_updated)
        """
        # 1. Path, symlink, sensitive-file & workspace sandbox validation
        path = validate_safe_rag_path(
            file_path,
            validator=self._validator,
            enforce_workspace=enforce_workspace,
        )

        if not path.exists():
            raise FileNotFoundError(f"File does not exist: {path}")

        if not path.is_file():
            raise ValueError(f"Path is not a regular file: {path}")

        if not self._extractors.is_supported(path):
            raise ValueError(f"Unsupported file format '{path.suffix}' for RAG ingestion.")

        # 2. SHA-256 calculation for duplicate detection
        file_hash = compute_file_hash(path)
        file_size = path.stat().st_size
        filename = path.name
        norm_path_str = str(path)

        # 3. Check duplicate by hash
        existing_by_hash = self._repo.get_document_by_hash(file_hash)
        if existing_by_hash:
            logger.info(
                "Duplicate detected for %s (matches existing doc id=%s, hash=%s). Skipping re-ingest.",
                filename,
                existing_by_hash.id,
                file_hash[:8],
            )
            return existing_by_hash, False

        # 4. Check if path exists with different hash (incremental update)
        existing_by_path = self._repo.get_document_by_path(norm_path_str)
        if existing_by_path:
            logger.info("File modified at %s. Performing incremental re-index.", filename)
            doc_id = existing_by_path.id
            # Clean old chunks from DB and vector index
            self._repo.delete_chunks_by_doc_id(doc_id)
            self._vector_index.remove_chunks_for_document(doc_id)
        else:
            doc_id = f"doc_{uuid.uuid4().hex[:12]}"

        # 5. Extract text and scan for embedded secrets/credentials
        extracted_text = self._extractors.extract(path)
        if not extracted_text:
            logger.warning("No text extracted from %s.", filename)
        else:
            has_secret, secret_reason = scan_content_for_secrets(extracted_text, source_name=filename)
            if has_secret:
                raise PermissionError(f"Security error: {secret_reason}")

        # 6. Chunk text
        chunks = self._chunker.chunk_text(
            extracted_text,
            document_id=doc_id,
            extra_metadata={
                "filename": filename,
                "file_path": norm_path_str,
                **(extra_metadata or {}),
            },
        )

        # 7. Persist document & chunks
        doc = DocumentMetadata(
            id=doc_id,
            filename=filename,
            file_path=norm_path_str,
            file_hash=file_hash,
            file_size=file_size,
            mime_type=path.suffix.lower(),
            total_chunks=len(chunks),
            extra_metadata=extra_metadata or {},
        )

        self._repo.save_document(doc)
        if chunks:
            self._repo.save_chunks(chunks)
            # 8. Index chunks in vector store
            self._vector_index.add_chunks(chunks)

        logger.info("Successfully ingested %s: %d chunks created.", filename, len(chunks))
        return doc, True

    def delete_document(self, doc_id: str) -> bool:
        """Delete document from SQLite and vector index."""
        self._vector_index.remove_chunks_for_document(doc_id)
        return self._repo.delete_document(doc_id)

    def search(
        self,
        query: str,
        *,
        top_k: int = 5,
        relevance_threshold: float = 0.05,
    ) -> list[RAGSearchResult]:
        """Search indexed document chunks using vector index with keyword fallback."""
        query_text = (query or "").strip()
        if not query_text:
            return []

        search_hits: list[tuple[str, float]] = []

        # 1. Try vector index search
        if self._vector_index.is_available():
            try:
                search_hits = self._vector_index.search(query_text, top_k=top_k * 2)
            except Exception as e:
                logger.warning("Vector index search failed (falling back to keyword): %s", e)

        # 2. If vector index returned 0 hits or is disabled, fallback to token overlap search over DB chunks
        if not search_hits:
            logger.debug("Falling back to token search over repository chunks.")
            query_tokens = set(re.findall(r"\w+", query_text.lower()))
            all_chunks = self._repo.get_all_chunks(limit=1000)

            for chunk in all_chunks:
                chunk_tokens = set(re.findall(r"\w+", chunk.text.lower()))
                overlap = query_tokens.intersection(chunk_tokens)
                if overlap:
                    score = len(overlap) / len(query_tokens)
                    search_hits.append((chunk.id, score))

            search_hits.sort(key=lambda x: x[1], reverse=True)
            search_hits = search_hits[: top_k * 2]

        if not search_hits:
            return []

        # 3. Filter by relevance threshold and assemble search results
        results: list[RAGSearchResult] = []
        doc_cache: dict[str, DocumentMetadata | None] = {}

        # Look up chunks
        for chunk_id, score in search_hits:
            if score < relevance_threshold:
                continue

            # Parse doc_id from chunk_id (format: {doc_id}#chunk_{idx})
            doc_id = chunk_id.split("#")[0] if "#" in chunk_id else ""
            if doc_id not in doc_cache:
                doc_cache[doc_id] = self._repo.get_document_by_id(doc_id)

            doc = doc_cache.get(doc_id)
            chunks = self._repo.get_chunks_by_doc_id(doc_id)
            target_chunk = next((c for c in chunks if c.id == chunk_id), None)

            if not target_chunk:
                continue

            doc_name = doc.filename if doc else "Document"
            doc_path = doc.file_path if doc else "N/A"
            citation = f"[Doc: {doc_name}, Chunk #{target_chunk.chunk_index + 1}, Path: {doc_path}]"

            results.append(
                RAGSearchResult(
                    chunk=target_chunk,
                    score=round(score, 4),
                    engine_score=round(score, 4),
                    citation=citation,
                    document=doc,
                )
            )

            if len(results) >= top_k:
                break

        return results

    def build_context(self, query: str, *, top_k: int = 5, relevance_threshold: float = 0.05) -> str:
        """Search and format results directly into a secure context block."""
        results = self.search(query, top_k=top_k, relevance_threshold=relevance_threshold)
        return self._context_builder.build_context_block(results)
