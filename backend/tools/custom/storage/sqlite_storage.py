"""SQLite implementation for CustomTool persistence."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
from typing import Any

from backend.core.config import PROJECT_ROOT
from backend.core.logging import get_logger
from backend.tools.custom.models import (
    CustomTool,
    CustomToolOutputSchema,
    CustomToolType,
    HttpActionConfig,
    SystemActionConfig,
    WorkflowConfig,
)
from backend.tools.custom.storage.base import CustomToolStorage
from backend.tools.tool_schema import PermissionLevel, ToolParameter

logger = get_logger(__name__)

DEFAULT_CUSTOM_TOOLS_DB = PROJECT_ROOT / "data" / "custom_tools.db"

CUSTOM_TOOLS_SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS custom_tools (
    id                      TEXT PRIMARY KEY,
    name                    TEXT UNIQUE NOT NULL,
    description             TEXT NOT NULL,
    tool_type               TEXT NOT NULL,
    parameters_json         TEXT NOT NULL,
    output_schema_json      TEXT,
    permission_level        TEXT NOT NULL,
    requires_confirmation   INTEGER NOT NULL DEFAULT 0,
    is_enabled              INTEGER NOT NULL DEFAULT 1,
    http_config_json        TEXT,
    system_config_json      TEXT,
    workflow_config_json    TEXT,
    created_at              TEXT NOT NULL,
    updated_at              TEXT NOT NULL,
    metadata_json           TEXT
);

CREATE INDEX IF NOT EXISTS idx_custom_tools_name ON custom_tools(name);
CREATE INDEX IF NOT EXISTS idx_custom_tools_enabled ON custom_tools(is_enabled);
"""


class SQLiteCustomToolStorage(CustomToolStorage):
    """Stores CustomTool definitions in SQLite with transaction safety."""

    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = db_path or DEFAULT_CUSTOM_TOOLS_DB
        self._init_db()

    def _get_connection(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        return conn

    def _init_db(self) -> None:
        with self._get_connection() as conn:
            conn.executescript(CUSTOM_TOOLS_SCHEMA_SQL)
            conn.commit()

    def save(self, tool: CustomTool) -> None:
        """Saves or updates a custom tool."""
        now_iso = datetime.now(timezone.utc).isoformat()
        params_json = json.dumps([p.model_dump() for p in tool.parameters])
        out_schema_json = json.dumps(tool.output_schema.model_dump()) if tool.output_schema else None
        http_json = json.dumps(tool.http_config.model_dump()) if tool.http_config else None
        system_json = json.dumps(tool.system_config.model_dump()) if tool.system_config else None
        workflow_json = json.dumps(tool.workflow_config.model_dump()) if tool.workflow_config else None
        meta_json = json.dumps(tool.metadata)

        with self._get_connection() as conn:
            conn.execute(
                """
                INSERT INTO custom_tools (
                    id, name, description, tool_type, parameters_json, output_schema_json,
                    permission_level, requires_confirmation, is_enabled,
                    http_config_json, system_config_json, workflow_config_json,
                    created_at, updated_at, metadata_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    name = excluded.name,
                    description = excluded.description,
                    tool_type = excluded.tool_type,
                    parameters_json = excluded.parameters_json,
                    output_schema_json = excluded.output_schema_json,
                    permission_level = excluded.permission_level,
                    requires_confirmation = excluded.requires_confirmation,
                    is_enabled = excluded.is_enabled,
                    http_config_json = excluded.http_config_json,
                    system_config_json = excluded.system_config_json,
                    workflow_config_json = excluded.workflow_config_json,
                    updated_at = excluded.updated_at,
                    metadata_json = excluded.metadata_json;
                """,
                (
                    tool.id,
                    tool.name,
                    tool.description,
                    tool.tool_type.value,
                    params_json,
                    out_schema_json,
                    tool.permission_level.value,
                    1 if tool.requires_confirmation else 0,
                    1 if tool.is_enabled else 0,
                    http_json,
                    system_json,
                    workflow_json,
                    tool.created_at,
                    now_iso,
                    meta_json,
                ),
            )
            conn.commit()

    def get(self, tool_id_or_name: str) -> CustomTool | None:
        """Retrieves custom tool by ID or unique name."""
        with self._get_connection() as conn:
            row = conn.execute(
                "SELECT * FROM custom_tools WHERE id = ? OR name = ? LIMIT 1;",
                (tool_id_or_name, tool_id_or_name),
            ).fetchone()
            if not row:
                return None
            return self._row_to_tool(row)

    def list_tools(self, include_disabled: bool = True) -> list[CustomTool]:
        """Lists custom tools."""
        query = "SELECT * FROM custom_tools"
        params: list[Any] = []
        if not include_disabled:
            query += " WHERE is_enabled = 1"
        query += " ORDER BY created_at ASC;"

        with self._get_connection() as conn:
            rows = conn.execute(query, params).fetchall()
            return [self._row_to_tool(r) for r in rows]

    def delete(self, tool_id_or_name: str) -> bool:
        """Deletes custom tool by ID or name."""
        with self._get_connection() as conn:
            cur = conn.execute(
                "DELETE FROM custom_tools WHERE id = ? OR name = ?;",
                (tool_id_or_name, tool_id_or_name),
            )
            conn.commit()
            return cur.rowcount > 0

    def enable(self, tool_id_or_name: str) -> bool:
        """Enables a custom tool."""
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._get_connection() as conn:
            cur = conn.execute(
                "UPDATE custom_tools SET is_enabled = 1, updated_at = ? WHERE id = ? OR name = ?;",
                (now_iso, tool_id_or_name, tool_id_or_name),
            )
            conn.commit()
            return cur.rowcount > 0

    def disable(self, tool_id_or_name: str) -> bool:
        """Disables a custom tool."""
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._get_connection() as conn:
            cur = conn.execute(
                "UPDATE custom_tools SET is_enabled = 0, updated_at = ? WHERE id = ? OR name = ?;",
                (now_iso, tool_id_or_name, tool_id_or_name),
            )
            conn.commit()
            return cur.rowcount > 0

    def _row_to_tool(self, row: sqlite3.Row) -> CustomTool:
        """Deserializes a database row to a CustomTool model."""
        raw_params = json.loads(row["parameters_json"])
        params = [ToolParameter(**p) for p in raw_params]

        out_schema = (
            CustomToolOutputSchema(**json.loads(row["output_schema_json"]))
            if row["output_schema_json"]
            else None
        )

        http_cfg = (
            HttpActionConfig(**json.loads(row["http_config_json"]))
            if row["http_config_json"]
            else None
        )
        sys_cfg = (
            SystemActionConfig(**json.loads(row["system_config_json"]))
            if row["system_config_json"]
            else None
        )
        wf_cfg = (
            WorkflowConfig(**json.loads(row["workflow_config_json"]))
            if row["workflow_config_json"]
            else None
        )
        metadata = json.loads(row["metadata_json"]) if row["metadata_json"] else {}

        return CustomTool(
            id=row["id"],
            name=row["name"],
            description=row["description"],
            tool_type=CustomToolType(row["tool_type"]),
            parameters=params,
            output_schema=out_schema,
            permission_level=PermissionLevel(row["permission_level"]),
            requires_confirmation=bool(row["requires_confirmation"]),
            is_enabled=bool(row["is_enabled"]),
            http_config=http_cfg,
            system_config=sys_cfg,
            workflow_config=wf_cfg,
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            metadata=metadata,
        )
