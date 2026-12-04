"""Integration tests for RAG tools executed via ToolExecutor."""

import tempfile
import unittest
from pathlib import Path

from backend.memory.storage.database import init_db
from backend.rag.service import RAGService
from backend.rag.storage import RAGRepository
from backend.tools.tool_executor import ToolExecutor
from backend.tools.tool_registry import ToolRegistry
from backend.tools.tool_schema import ToolRequest
from backend.tools.tools.rag_tools import register_rag_tools


class TestRAGTools(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.workspace_dir = Path(self.temp_dir.name) / "workspace"
        self.workspace_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.temp_dir.name + "/test_rag_tools.db"
        init_db(Path(self.db_path))

        # Set workspace for ToolValidator
        from backend.tools.tool_validator import ToolValidator
        self.validator = ToolValidator(workspace_dir=self.workspace_dir)

        self.repo = RAGRepository(Path(self.db_path))
        self.rag_service = RAGService(
            repository=self.repo,
            validator=self.validator,
            auto_sync=False,
        )

        self.registry = ToolRegistry()
        register_rag_tools(self.registry, rag_service=self.rag_service)
        self.executor = ToolExecutor(registry=self.registry, validator=self.validator)

        # Create a test file in workspace
        self.test_file = self.workspace_dir / "project_info.md"
        self.test_file.write_text(
            "# Project Info\n\nHey Luck RAG tool executor integration test.",
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        try:
            self.temp_dir.cleanup()
        except Exception:
            pass

    def test_rag_ingest_and_list_tools(self) -> None:
        # Ingest document
        ingest_req = ToolRequest(
            tool_name="rag_ingest_document",
            arguments={"file_path": "project_info.md"},
        )
        ingest_res = self.executor.execute(ingest_req)
        self.assertTrue(ingest_res.success)
        self.assertIn("document_id", ingest_res.result)

        doc_id = ingest_res.result["document_id"]

        # List documents
        list_req = ToolRequest(tool_name="rag_list_documents", arguments={})
        list_res = self.executor.execute(list_req)
        self.assertTrue(list_res.success)
        self.assertEqual(len(list_res.result), 1)
        self.assertEqual(list_res.result[0]["id"], doc_id)

    def test_rag_search_tool(self) -> None:
        # First ingest
        self.rag_service.ingest_file(self.test_file)

        search_req = ToolRequest(
            tool_name="rag_search_documents",
            arguments={"query": "executor integration", "top_k": 2},
        )
        search_res = self.executor.execute(search_req)
        self.assertTrue(search_res.success)
        self.assertGreaterEqual(len(search_res.result), 1)
        self.assertIn("project_info.md", search_res.result[0]["filename"])

    def test_rag_delete_tool(self) -> None:
        doc, _ = self.rag_service.ingest_file(self.test_file)

        del_req = ToolRequest(
            tool_name="rag_delete_document",
            arguments={"document_id": doc.id},
        )
        # Requires confirmation because it's CONFIRMATION_REQUIRED level
        del_res = self.executor.execute(del_req, confirmed=True)
        self.assertTrue(del_res.success)

        # Verify doc is gone
        self.assertIsNone(self.repo.get_document_by_id(doc.id))


if __name__ == "__main__":
    unittest.main()
