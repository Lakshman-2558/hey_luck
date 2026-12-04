"""SQLite persistence repository for RAG documents and chunks."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from backend.core.logging import get_logger
from backend.memory.storage.database import get_connection, init_db
from backend.rag.models import DocumentChunk, DocumentMetadata

logger = get_logger(__name__)

RAG_SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS rag_documents (
    id              TEXT PRIMARY KEY,
    filename        TEXT NOT NULL,
    file_path       TEXT NOT NULL,
    file_hash       TEXT NOT NULL,
    file_size       INTEGER NOT NULL,
    mime_type       TEXT,
    total_chunks    INTEGER NOT NULL DEFAULT 0,
    extra_json      TEXT,
    created_at      TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at      TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_rag_docs_hash ON rag_documents(file_hash);
CREATE INDEX IF NOT EXISTS idx_rag_docs_path ON rag_documents(file_path);

CREATE TABLE IF NOT EXISTS rag_chunks (
    id              TEXT PRIMARY KEY,
    document_id     TEXT NOT NULL,
    chunk_index     INTEGER NOT NULL,
    text            TEXT NOT NULL,
    token_count     INTEGER NOT NULL DEFAULT 0,
    start_char      INTEGER DEFAULT 0,
    end_char        INTEGER DEFAULT 0,
    metadata_json   TEXT,
    created_at      TEXT NOT NULL DEFAULT (datetime('now')),
    FOREIGN KEY (document_id) REFERENCES rag_documents(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_rag_chunks_doc ON rag_chunks(document_id);
"""


class RAGRepository:
    """CRUD operations for persistent documents and chunks."""

    def __init__(self, db_path: Path | None = None) -> None:
        self._db_path = db_path
        init_db(self._db_path)
        self._init_rag_schema()

    def _init_rag_schema(self) -> None:
        """Ensure RAG tables exist."""
        with get_connection(self._db_path) as conn:
            conn.executescript(RAG_SCHEMA_SQL)
            conn.commit()

    def save_document(self, doc: DocumentMetadata) -> DocumentMetadata:
        """Insert or replace a document metadata record."""
        extra_json = json.dumps(doc.extra_metadata or {}, default=str)
        created_str = doc.created_at.isoformat()
        updated_str = doc.updated_at.isoformat()

        with get_connection(self._db_path) as conn:
            conn.execute(
                """
                INSERT INTO rag_documents (
                    id, filename, file_path, file_hash, file_size, mime_type,
                    total_chunks, extra_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    filename = excluded.filename,
                    file_path = excluded.file_path,
                    file_hash = excluded.file_hash,
                    file_size = excluded.file_size,
                    mime_type = excluded.mime_type,
                    total_chunks = excluded.total_chunks,
                    extra_json = excluded.extra_json,
                    updated_at = excluded.updated_at
                """,
                (
                    doc.id,
                    doc.filename,
                    doc.file_path,
                    doc.file_hash,
                    doc.file_size,
                    doc.mime_type,
                    doc.total_chunks,
                    extra_json,
                    created_str,
                    updated_str,
                ),
            )
            conn.commit()

        return doc

    def save_chunks(self, chunks: list[DocumentChunk]) -> None:
        """Bulk insert chunks into the database."""
        if not chunks:
            return

        rows = [
            (
                chunk.id,
                chunk.document_id,
                chunk.chunk_index,
                chunk.text,
                chunk.token_count,
                chunk.start_char,
                chunk.end_char,
                json.dumps(chunk.metadata or {}, default=str),
            )
            for chunk in chunks
        ]

        with get_connection(self._db_path) as conn:
            conn.executemany(
                """
                INSERT OR REPLACE INTO rag_chunks (
                    id, document_id, chunk_index, text, token_count,
                    start_char, end_char, metadata_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                rows,
            )
            conn.commit()

    def get_document_by_id(self, doc_id: str) -> DocumentMetadata | None:
        """Fetch document metadata by primary ID."""
        with get_connection(self._db_path) as conn:
            row = conn.execute(
                """
                SELECT id, filename, file_path, file_hash, file_size, mime_type,
                       total_chunks, extra_json, created_at, updated_at
                FROM rag_documents WHERE id = ?
                """,
                (doc_id,),
            ).fetchone()

        if row is None:
            return None

        extra = json.loads(row["extra_json"]) if row["extra_json"] else {}
        return DocumentMetadata(
            id=row["id"],
            filename=row["filename"],
            file_path=row["file_path"],
            file_hash=row["file_hash"],
            file_size=row["file_size"],
            mime_type=row["mime_type"],
            total_chunks=row["total_chunks"],
            created_at=datetime.fromisoformat(row["created_at"]),
            updated_at=datetime.fromisoformat(row["updated_at"]),
            extra_metadata=extra,
        )

    def get_document_by_hash(self, file_hash: str) -> DocumentMetadata | None:
        """Fetch document metadata by its SHA-256 hash for duplicate detection."""
        with get_connection(self._db_path) as conn:
            row = conn.execute(
                """
                SELECT id, filename, file_path, file_hash, file_size, mime_type,
                       total_chunks, extra_json, created_at, updated_at
                FROM rag_documents WHERE file_hash = ?
                """,
                (file_hash,),
            ).fetchone()

        if row is None:
            return None

        extra = json.loads(row["extra_json"]) if row["extra_json"] else {}
        return DocumentMetadata(
            id=row["id"],
            filename=row["filename"],
            file_path=row["file_path"],
            file_hash=row["file_hash"],
            file_size=row["file_size"],
            mime_type=row["mime_type"],
            total_chunks=row["total_chunks"],
            created_at=datetime.fromisoformat(row["created_at"]),
            updated_at=datetime.fromisoformat(row["updated_at"]),
            extra_metadata=extra,
        )

    def get_document_by_path(self, file_path: str) -> DocumentMetadata | None:
        """Fetch document metadata by its normalized file path."""
        norm_path = str(Path(file_path).resolve())
        with get_connection(self._db_path) as conn:
            row = conn.execute(
                """
                SELECT id, filename, file_path, file_hash, file_size, mime_type,
                       total_chunks, extra_json, created_at, updated_at
                FROM rag_documents WHERE file_path = ?
                """,
                (norm_path,),
            ).fetchone()

        if row is None:
            return None

        extra = json.loads(row["extra_json"]) if row["extra_json"] else {}
        return DocumentMetadata(
            id=row["id"],
            filename=row["filename"],
            file_path=row["file_path"],
            file_hash=row["file_hash"],
            file_size=row["file_size"],
            mime_type=row["mime_type"],
            total_chunks=row["total_chunks"],
            created_at=datetime.fromisoformat(row["created_at"]),
            updated_at=datetime.fromisoformat(row["updated_at"]),
            extra_metadata=extra,
        )

    def list_documents(self) -> list[DocumentMetadata]:
        """List all ingested documents ordered by update time descending."""
        with get_connection(self._db_path) as conn:
            rows = conn.execute(
                """
                SELECT id, filename, file_path, file_hash, file_size, mime_type,
                       total_chunks, extra_json, created_at, updated_at
                FROM rag_documents ORDER BY updated_at DESC
                """
            ).fetchall()

        docs: list[DocumentMetadata] = []
        for r in rows:
            extra = json.loads(r["extra_json"]) if r["extra_json"] else {}
            docs.append(
                DocumentMetadata(
                    id=r["id"],
                    filename=r["filename"],
                    file_path=r["file_path"],
                    file_hash=r["file_hash"],
                    file_size=r["file_size"],
                    mime_type=r["mime_type"],
                    total_chunks=r["total_chunks"],
                    created_at=datetime.fromisoformat(r["created_at"]),
                    updated_at=datetime.fromisoformat(r["updated_at"]),
                    extra_metadata=extra,
                )
            )
        return docs

    def get_chunks_by_doc_id(self, doc_id: str) -> list[DocumentChunk]:
        """Fetch all chunks belonging to a document ordered by chunk_index."""
        with get_connection(self._db_path) as conn:
            rows = conn.execute(
                """
                SELECT id, document_id, chunk_index, text, token_count,
                       start_char, end_char, metadata_json
                FROM rag_chunks WHERE document_id = ? ORDER BY chunk_index ASC
                """,
                (doc_id,),
            ).fetchall()

        chunks: list[DocumentChunk] = []
        for r in rows:
            meta = json.loads(r["metadata_json"]) if r["metadata_json"] else {}
            chunks.append(
                DocumentChunk(
                    id=r["id"],
                    document_id=r["document_id"],
                    chunk_index=r["chunk_index"],
                    text=r["text"],
                    token_count=r["token_count"],
                    start_char=r["start_char"],
                    end_char=r["end_char"],
                    metadata=meta,
                )
            )
        return chunks

    def get_all_chunks(self, limit: int = 5000) -> list[DocumentChunk]:
        """Fetch chunks across all documents."""
        with get_connection(self._db_path) as conn:
            rows = conn.execute(
                """
                SELECT id, document_id, chunk_index, text, token_count,
                       start_char, end_char, metadata_json
                FROM rag_chunks ORDER BY created_at DESC LIMIT ?
                """,
                (limit,),
            ).fetchall()

        chunks: list[DocumentChunk] = []
        for r in rows:
            meta = json.loads(r["metadata_json"]) if r["metadata_json"] else {}
            chunks.append(
                DocumentChunk(
                    id=r["id"],
                    document_id=r["document_id"],
                    chunk_index=r["chunk_index"],
                    text=r["text"],
                    token_count=r["token_count"],
                    start_char=r["start_char"],
                    end_char=r["end_char"],
                    metadata=meta,
                )
            )
        return chunks

    def delete_chunks_by_doc_id(self, doc_id: str) -> int:
        """Delete chunks for a specific document (used during incremental re-indexing)."""
        with get_connection(self._db_path) as conn:
            cur = conn.execute("DELETE FROM rag_chunks WHERE document_id = ?", (doc_id,))
            conn.commit()
            return cur.rowcount

    def delete_document(self, doc_id: str) -> bool:
        """Delete a document and cascade delete its chunks."""
        with get_connection(self._db_path) as conn:
            cur = conn.execute("DELETE FROM rag_documents WHERE id = ?", (doc_id,))
            conn.commit()
            return cur.rowcount > 0
