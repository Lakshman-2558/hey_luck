"""RAG tools for searching, ingesting, listing, and deleting documents via ToolExecutor."""

from __future__ import annotations

from typing import Any

from backend.rag.service import RAGService
from backend.tools.tool_registry import ToolRegistry
from backend.tools.tool_schema import (
    PermissionLevel,
    ToolParameter,
    ToolResult,
    ToolSchema,
)
from backend.tools.tool_validator import ToolValidator

_global_rag_service: RAGService | None = None


def get_rag_service() -> RAGService:
    global _global_rag_service
    if _global_rag_service is None:
        _global_rag_service = RAGService()
    return _global_rag_service


def set_rag_service(service: RAGService | None) -> None:
    global _global_rag_service
    _global_rag_service = service


# Handlers
def rag_search_documents_handler(query: str, top_k: int = 5) -> ToolResult:
    """Search ingested document chunks and return cited excerpts."""
    try:
        service = get_rag_service()
        results = service.search(query, top_k=top_k)
        formatted = [
            {
                "citation": r.citation,
                "score": r.score,
                "text": r.chunk.text,
                "filename": r.document.filename if r.document else "unknown",
                "document_id": r.chunk.document_id,
                "chunk_index": r.chunk.chunk_index,
            }
            for r in results
        ]
        return ToolResult(
            success=True,
            tool_name="rag_search_documents",
            result=formatted,
            verified=True,
            metadata={"count": len(formatted), "query": query},
        )
    except Exception as e:
        return ToolResult(
            success=False,
            tool_name="rag_search_documents",
            error=f"RAG search failed: {e}",
            verified=False,
        )


def rag_ingest_document_handler(file_path: str) -> ToolResult:
    """Ingest, chunk, and index a document within the safe workspace."""
    try:
        service = get_rag_service()
        doc_meta, is_new_or_updated = service.ingest_file(file_path, enforce_workspace=True)
        return ToolResult(
            success=True,
            tool_name="rag_ingest_document",
            result={
                "document_id": doc_meta.id,
                "filename": doc_meta.filename,
                "file_path": doc_meta.file_path,
                "total_chunks": doc_meta.total_chunks,
                "file_size": doc_meta.file_size,
                "is_new_or_updated": is_new_or_updated,
            },
            verified=True,
            metadata={"document_id": doc_meta.id},
        )
    except PermissionError as e:
        return ToolResult(
            success=False,
            tool_name="rag_ingest_document",
            error=str(e),
            verified=False,
        )
    except Exception as e:
        return ToolResult(
            success=False,
            tool_name="rag_ingest_document",
            error=f"Document ingestion failed: {e}",
            verified=False,
        )


def rag_list_documents_handler() -> ToolResult:
    """List all currently indexed RAG documents."""
    try:
        service = get_rag_service()
        docs = service.repository.list_documents()
        doc_list = [
            {
                "id": d.id,
                "filename": d.filename,
                "file_path": d.file_path,
                "total_chunks": d.total_chunks,
                "file_size": d.file_size,
                "updated_at": d.updated_at.isoformat(),
            }
            for d in docs
        ]
        return ToolResult(
            success=True,
            tool_name="rag_list_documents",
            result=doc_list,
            verified=True,
            metadata={"count": len(doc_list)},
        )
    except Exception as e:
        return ToolResult(
            success=False,
            tool_name="rag_list_documents",
            error=f"Failed to list documents: {e}",
            verified=False,
        )


def rag_delete_document_handler(document_id: str) -> ToolResult:
    """Delete an ingested document and all its chunks from the RAG index."""
    try:
        service = get_rag_service()
        deleted = service.delete_document(document_id)
        if deleted:
            return ToolResult(
                success=True,
                tool_name="rag_delete_document",
                result=f"Document '{document_id}' successfully deleted.",
                verified=True,
                metadata={"document_id": document_id},
            )
        else:
            return ToolResult(
                success=False,
                tool_name="rag_delete_document",
                error=f"Document '{document_id}' was not found.",
                verified=False,
            )
    except Exception as e:
        return ToolResult(
            success=False,
            tool_name="rag_delete_document",
            error=f"Failed to delete document: {e}",
            verified=False,
        )


# Schemas
RAG_SEARCH_DOCUMENTS_SCHEMA = ToolSchema(
    name="rag_search_documents",
    description="Search ingested local documents and knowledge files for relevant information",
    permission_level=PermissionLevel.READ_ONLY,
    parameters=[
        ToolParameter(
            name="query",
            type="string",
            description="The search query or keywords to look up in documents",
            required=True,
        ),
        ToolParameter(
            name="top_k",
            type="integer",
            description="Maximum number of document chunks to return (default 5)",
            required=False,
            default=5,
        ),
    ],
)

RAG_INGEST_DOCUMENT_SCHEMA = ToolSchema(
    name="rag_ingest_document",
    description="Ingest, chunk, and index a workspace document into the RAG database",
    permission_level=PermissionLevel.LOW_RISK,
    parameters=[
        ToolParameter(
            name="file_path",
            type="string",
            description="Relative path of file inside workspace to ingest",
            required=True,
        )
    ],
)

RAG_LIST_DOCUMENTS_SCHEMA = ToolSchema(
    name="rag_list_documents",
    description="List all ingested documents and their chunk counts in the RAG knowledge store",
    permission_level=PermissionLevel.READ_ONLY,
    parameters=[],
)

RAG_DELETE_DOCUMENT_SCHEMA = ToolSchema(
    name="rag_delete_document",
    description="Delete a document and its chunks from the RAG knowledge store",
    permission_level=PermissionLevel.CONFIRMATION_REQUIRED,
    parameters=[
        ToolParameter(
            name="document_id",
            type="string",
            description="The ID of the document to delete",
            required=True,
        )
    ],
)


def register_rag_tools(
    registry: ToolRegistry,
    rag_service: RAGService | None = None,
) -> ToolRegistry:
    """Register RAG tools with the given ToolRegistry."""
    if rag_service is not None:
        set_rag_service(rag_service)

    registry.register(RAG_SEARCH_DOCUMENTS_SCHEMA, rag_search_documents_handler)
    registry.register(RAG_INGEST_DOCUMENT_SCHEMA, rag_ingest_document_handler)
    registry.register(RAG_LIST_DOCUMENTS_SCHEMA, rag_list_documents_handler)
    registry.register(RAG_DELETE_DOCUMENT_SCHEMA, rag_delete_document_handler)

    return registry
