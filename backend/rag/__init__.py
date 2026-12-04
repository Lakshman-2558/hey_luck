"""Hey Luck RAG (Retrieval-Augmented Generation) package.

Provides document ingestion, multi-format text extraction, sliding-window chunking,
vector search, and secure context assembly.
"""

from backend.rag.chunker import TextChunker
from backend.rag.context import RAGContextBuilder
from backend.rag.extractors.registry import DocumentExtractorRegistry
from backend.rag.models import DocumentChunk, DocumentMetadata, RAGSearchResult
from backend.rag.retrieval_engine import RAGRetrievalEngine
from backend.rag.service import RAGService
from backend.rag.storage import RAGRepository
from backend.rag.vector_index import RAGVectorIndex

__all__ = [
    "DocumentChunk",
    "DocumentExtractorRegistry",
    "DocumentMetadata",
    "RAGContextBuilder",
    "RAGRepository",
    "RAGRetrievalEngine",
    "RAGSearchResult",
    "RAGService",
    "RAGVectorIndex",
    "TextChunker",
]
