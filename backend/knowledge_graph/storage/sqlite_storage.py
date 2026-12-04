"""SQLite persistence repository for Knowledge Graph entities and relationships."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Sequence

from backend.core.logging import get_logger
from backend.memory.storage.database import get_connection, init_db
from backend.knowledge_graph.models import (
    Entity,
    Relationship,
    Subgraph,
    normalize_entity_name,
)
from backend.knowledge_graph.storage.base import GraphStorage

logger = get_logger(__name__)

KG_SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS kg_entities (
    id              TEXT PRIMARY KEY,
    name            TEXT NOT NULL,
    canonical_name  TEXT NOT NULL,
    entity_type     TEXT NOT NULL DEFAULT 'concept',
    aliases_json    TEXT,
    attributes_json TEXT,
    confidence      REAL NOT NULL DEFAULT 1.0,
    source          TEXT,
    created_at      TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at      TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_kg_entities_canonical ON kg_entities(canonical_name);
CREATE INDEX IF NOT EXISTS idx_kg_entities_name ON kg_entities(name);
CREATE INDEX IF NOT EXISTS idx_kg_entities_type ON kg_entities(entity_type);

CREATE TABLE IF NOT EXISTS kg_relationships (
    id              TEXT PRIMARY KEY,
    source_id       TEXT NOT NULL,
    target_id       TEXT NOT NULL,
    relation_type   TEXT NOT NULL,
    attributes_json TEXT,
    weight          REAL NOT NULL DEFAULT 1.0,
    source          TEXT,
    created_at      TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at      TEXT NOT NULL DEFAULT (datetime('now')),
    FOREIGN KEY (source_id) REFERENCES kg_entities(id) ON DELETE CASCADE,
    FOREIGN KEY (target_id) REFERENCES kg_entities(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_kg_rel_source ON kg_relationships(source_id);
CREATE INDEX IF NOT EXISTS idx_kg_rel_target ON kg_relationships(target_id);
CREATE INDEX IF NOT EXISTS idx_kg_rel_type ON kg_relationships(relation_type);
"""


class SQLiteGraphStorage(GraphStorage):
    """SQLite-backed knowledge graph repository."""

    def __init__(self, db_path: Path | None = None) -> None:
        self._db_path = db_path
        init_db(self._db_path)
        self._init_kg_schema()

    def _init_kg_schema(self) -> None:
        with get_connection(self._db_path) as conn:
            conn.executescript(KG_SCHEMA_SQL)
            conn.commit()

    def _row_to_entity(self, row: dict) -> Entity:
        aliases = json.loads(row["aliases_json"]) if row.get("aliases_json") else []
        attributes = json.loads(row["attributes_json"]) if row.get("attributes_json") else {}
        return Entity(
            id=row["id"],
            name=row["name"],
            canonical_name=row["canonical_name"],
            entity_type=row["entity_type"],
            aliases=aliases,
            attributes=attributes,
            confidence=float(row["confidence"]),
            source=row.get("source") or "",
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def _row_to_relationship(self, row: dict) -> Relationship:
        attributes = json.loads(row["attributes_json"]) if row.get("attributes_json") else {}
        return Relationship(
            id=row["id"],
            source_id=row["source_id"],
            target_id=row["target_id"],
            relation_type=row["relation_type"],
            attributes=attributes,
            weight=float(row["weight"]),
            source=row.get("source") or "",
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def add_entity(self, entity: Entity) -> Entity:
        sql = """
        INSERT INTO kg_entities (
            id, name, canonical_name, entity_type, aliases_json, attributes_json,
            confidence, source, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
            name = excluded.name,
            canonical_name = excluded.canonical_name,
            entity_type = excluded.entity_type,
            aliases_json = excluded.aliases_json,
            attributes_json = excluded.attributes_json,
            confidence = excluded.confidence,
            source = excluded.source,
            updated_at = excluded.updated_at;
        """
        aliases_str = json.dumps(entity.aliases)
        attrs_str = json.dumps(entity.attributes)
        now_str = datetime.now(timezone.utc).isoformat()
        entity.updated_at = now_str

        with get_connection(self._db_path) as conn:
            conn.execute(
                sql,
                (
                    entity.id,
                    entity.name,
                    entity.canonical_name,
                    entity.entity_type,
                    aliases_str,
                    attrs_str,
                    entity.confidence,
                    entity.source,
                    entity.created_at,
                    entity.updated_at,
                ),
            )
            conn.commit()
        return entity

    def get_entity(self, entity_id: str) -> Entity | None:
        with get_connection(self._db_path) as conn:
            row = conn.execute("SELECT * FROM kg_entities WHERE id = ?;", (entity_id,)).fetchone()
            if not row:
                return None
            return self._row_to_entity(dict(row))

    def get_entity_by_name(self, name: str, entity_type: str | None = None) -> Entity | None:
        norm = normalize_entity_name(name)
        with get_connection(self._db_path) as conn:
            # 1. Exact canonical name match
            if entity_type:
                row = conn.execute(
                    "SELECT * FROM kg_entities WHERE canonical_name = ? AND entity_type = ?;",
                    (norm, entity_type),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT * FROM kg_entities WHERE canonical_name = ?;",
                    (norm,),
                ).fetchone()

            if row:
                return self._row_to_entity(dict(row))

            # 2. Case-insensitive display name match
            if entity_type:
                row = conn.execute(
                    "SELECT * FROM kg_entities WHERE lower(name) = lower(?) AND entity_type = ?;",
                    (name, entity_type),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT * FROM kg_entities WHERE lower(name) = lower(?);",
                    (name,),
                ).fetchone()

            if row:
                return self._row_to_entity(dict(row))

            # 3. Scan aliases_json containing the name
            if entity_type:
                rows = conn.execute(
                    "SELECT * FROM kg_entities WHERE entity_type = ? AND aliases_json LIKE ?;",
                    (entity_type, f"%{name}%"),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM kg_entities WHERE aliases_json LIKE ?;",
                    (f"%{name}%",),
                ).fetchall()

            for r in rows:
                ent = self._row_to_entity(dict(r))
                if any(normalize_entity_name(a) == norm for a in ent.aliases):
                    return ent

        return None

    def update_entity(self, entity: Entity) -> Entity:
        return self.add_entity(entity)

    def delete_entity(self, entity_id: str) -> bool:
        with get_connection(self._db_path) as conn:
            cur = conn.execute("DELETE FROM kg_entities WHERE id = ?;", (entity_id,))
            conn.commit()
            return cur.rowcount > 0

    def list_entities(
        self,
        entity_type: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[Entity]:
        with get_connection(self._db_path) as conn:
            if entity_type:
                rows = conn.execute(
                    "SELECT * FROM kg_entities WHERE entity_type = ? ORDER BY name ASC LIMIT ? OFFSET ?;",
                    (entity_type, limit, offset),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM kg_entities ORDER BY name ASC LIMIT ? OFFSET ?;",
                    (limit, offset),
                ).fetchall()
            return [self._row_to_entity(dict(r)) for r in rows]

    def search_entities(self, query: str, limit: int = 20) -> list[Entity]:
        norm = normalize_entity_name(query)
        if not norm:
            return []

        stopwords = {
            "what", "where", "who", "when", "why", "how", "is", "are", "was",
            "were", "the", "a", "an", "in", "on", "at", "to", "for", "of",
            "and", "or", "do", "does", "did", "my", "me", "i", "you", "tell"
        }
        words = [w for w in norm.split() if len(w) > 1 and w not in stopwords]

        with get_connection(self._db_path) as conn:
            where_clauses = [
                "canonical_name = ?",
                "canonical_name LIKE ?",
                "aliases_json LIKE ?",
            ]
            pattern = f"%{norm}%"
            params: list[Any] = [norm, pattern, pattern]

            for word in words:
                w_pat = f"%{word}%"
                where_clauses.extend([
                    "canonical_name = ?",
                    "canonical_name LIKE ?",
                    "aliases_json LIKE ?",
                ])
                params.extend([word, w_pat, w_pat])

            sql = f"SELECT * FROM kg_entities WHERE {' OR '.join(where_clauses)} LIMIT ?;"
            params.append(limit * 3)

            rows = conn.execute(sql, tuple(params)).fetchall()
            results = [self._row_to_entity(dict(r)) for r in rows]

            # If no direct hits, scan entities to see if any entity's canonical_name is in norm
            if not results:
                scan_rows = conn.execute("SELECT * FROM kg_entities LIMIT 100;").fetchall()
                for r in scan_rows:
                    ent = self._row_to_entity(dict(r))
                    if ent.canonical_name and ent.canonical_name in norm:
                        results.append(ent)

            # Deduplicate by entity ID
            seen_ids = set()
            deduped = []
            for e in results:
                if e.id not in seen_ids:
                    seen_ids.add(e.id)
                    deduped.append(e)

            # Rank: exact canonical first, entity in query second, query in entity third
            deduped.sort(
                key=lambda e: (
                    0 if e.canonical_name == norm else 1,
                    0 if e.canonical_name in norm else 1,
                    0 if norm in e.canonical_name else 1,
                )
            )
            return deduped[:limit]

    def add_relationship(self, relationship: Relationship) -> Relationship:
        sql = """
        INSERT INTO kg_relationships (
            id, source_id, target_id, relation_type, attributes_json, weight,
            source, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
            relation_type = excluded.relation_type,
            attributes_json = excluded.attributes_json,
            weight = excluded.weight,
            source = excluded.source,
            updated_at = excluded.updated_at;
        """
        attrs_str = json.dumps(relationship.attributes)
        now_str = datetime.now(timezone.utc).isoformat()
        relationship.updated_at = now_str

        with get_connection(self._db_path) as conn:
            conn.execute(
                sql,
                (
                    relationship.id,
                    relationship.source_id,
                    relationship.target_id,
                    relationship.relation_type,
                    attrs_str,
                    relationship.weight,
                    relationship.source,
                    relationship.created_at,
                    relationship.updated_at,
                ),
            )
            conn.commit()
        return relationship

    def get_relationship(self, rel_id: str) -> Relationship | None:
        with get_connection(self._db_path) as conn:
            row = conn.execute("SELECT * FROM kg_relationships WHERE id = ?;", (rel_id,)).fetchone()
            if not row:
                return None
            return self._row_to_relationship(dict(row))

    def find_relationships(
        self,
        source_id: str | None = None,
        target_id: str | None = None,
        relation_type: str | None = None,
    ) -> list[Relationship]:
        query_parts = ["SELECT * FROM kg_relationships WHERE 1=1"]
        params: list[Any] = []

        if source_id:
            query_parts.append("AND source_id = ?")
            params.append(source_id)
        if target_id:
            query_parts.append("AND target_id = ?")
            params.append(target_id)
        if relation_type:
            query_parts.append("AND relation_type = ?")
            params.append(relation_type.strip().lower().replace(" ", "_"))

        sql = " ".join(query_parts) + " ORDER BY created_at DESC;"

        with get_connection(self._db_path) as conn:
            rows = conn.execute(sql, tuple(params)).fetchall()
            return [self._row_to_relationship(dict(r)) for r in rows]

    def update_relationship(self, relationship: Relationship) -> Relationship:
        return self.add_relationship(relationship)

    def delete_relationship(self, rel_id: str) -> bool:
        with get_connection(self._db_path) as conn:
            cur = conn.execute("DELETE FROM kg_relationships WHERE id = ?;", (rel_id,))
            conn.commit()
            return cur.rowcount > 0

    def get_neighbors(
        self,
        entity_id: str,
        direction: str = "both",
    ) -> list[tuple[Relationship, Entity]]:
        neighbors: list[tuple[Relationship, Entity]] = []

        with get_connection(self._db_path) as conn:
            if direction in ("out", "both"):
                rows = conn.execute(
                    """
                    SELECT r.*, e.id as e_id, e.name as e_name, e.canonical_name as e_canonical,
                           e.entity_type as e_type, e.aliases_json as e_aliases,
                           e.attributes_json as e_attrs, e.confidence as e_conf,
                           e.source as e_source, e.created_at as e_created, e.updated_at as e_updated
                    FROM kg_relationships r
                    JOIN kg_entities e ON r.target_id = e.id
                    WHERE r.source_id = ?;
                    """,
                    (entity_id,),
                ).fetchall()
                for r in rows:
                    d = dict(r)
                    rel = self._row_to_relationship(d)
                    ent = Entity(
                        id=d["e_id"],
                        name=d["e_name"],
                        canonical_name=d["e_canonical"],
                        entity_type=d["e_type"],
                        aliases=json.loads(d["e_aliases"]) if d.get("e_aliases") else [],
                        attributes=json.loads(d["e_attrs"]) if d.get("e_attrs") else {},
                        confidence=float(d["e_conf"]),
                        source=d.get("e_source") or "",
                        created_at=d["e_created"],
                        updated_at=d["e_updated"],
                    )
                    neighbors.append((rel, ent))

            if direction in ("in", "both"):
                rows = conn.execute(
                    """
                    SELECT r.*, e.id as e_id, e.name as e_name, e.canonical_name as e_canonical,
                           e.entity_type as e_type, e.aliases_json as e_aliases,
                           e.attributes_json as e_attrs, e.confidence as e_conf,
                           e.source as e_source, e.created_at as e_created, e.updated_at as e_updated
                    FROM kg_relationships r
                    JOIN kg_entities e ON r.source_id = e.id
                    WHERE r.target_id = ?;
                    """,
                    (entity_id,),
                ).fetchall()
                for r in rows:
                    d = dict(r)
                    rel = self._row_to_relationship(d)
                    ent = Entity(
                        id=d["e_id"],
                        name=d["e_name"],
                        canonical_name=d["e_canonical"],
                        entity_type=d["e_type"],
                        aliases=json.loads(d["e_aliases"]) if d.get("e_aliases") else [],
                        attributes=json.loads(d["e_attrs"]) if d.get("e_attrs") else {},
                        confidence=float(d["e_conf"]),
                        source=d.get("e_source") or "",
                        created_at=d["e_created"],
                        updated_at=d["e_updated"],
                    )
                    neighbors.append((rel, ent))

        return neighbors

    def get_subgraph_by_ids(
        self,
        entity_ids: Sequence[str],
        include_internal_edges: bool = True,
    ) -> Subgraph:
        if not entity_ids:
            return Subgraph()

        placeholders = ",".join("?" for _ in entity_ids)
        with get_connection(self._db_path) as conn:
            node_rows = conn.execute(
                f"SELECT * FROM kg_entities WHERE id IN ({placeholders});",
                tuple(entity_ids),
            ).fetchall()
            nodes = [self._row_to_entity(dict(r)) for r in node_rows]

            edges: list[Relationship] = []
            if include_internal_edges and nodes:
                edge_rows = conn.execute(
                    f"SELECT * FROM kg_relationships WHERE source_id IN ({placeholders}) AND target_id IN ({placeholders});",
                    tuple(entity_ids) + tuple(entity_ids),
                ).fetchall()
                edges = [self._row_to_relationship(dict(r)) for r in edge_rows]

            return Subgraph(nodes=nodes, edges=edges)

    def clear(self) -> None:
        with get_connection(self._db_path) as conn:
            conn.execute("DELETE FROM kg_relationships;")
            conn.execute("DELETE FROM kg_entities;")
            conn.commit()
