"""Graph traversal algorithms: k-hop expansion, shortest paths, and relevance scoring."""

from __future__ import annotations

from collections import deque
from typing import Sequence

from backend.knowledge_graph.models import Entity, Relationship, Subgraph
from backend.knowledge_graph.storage.base import GraphStorage


class GraphTraverser:
    """Provides algorithmic graph traversal over a GraphStorage repository."""

    def __init__(self, storage: GraphStorage) -> None:
        self._storage = storage

    def k_hop_subgraph(
        self,
        seed_ids: Sequence[str],
        *,
        max_depth: int = 2,
        max_nodes: int = 40,
        decay_factor: float = 0.75,
    ) -> tuple[Subgraph, dict[str, float]]:
        """Breadth-First Search (BFS) neighborhood expansion from seed entities.

        Returns:
            A tuple of (Subgraph, entity_score_map) where entity_score_map maps
            entity_id to its hop-decayed relevance score.
        """
        visited_nodes: dict[str, Entity] = {}
        visited_edges: dict[str, Relationship] = {}
        node_scores: dict[str, float] = {}

        # Queue contains: (entity_id, current_depth, current_score)
        queue: deque[tuple[str, int, float]] = deque()

        for s_id in seed_ids:
            ent = self._storage.get_entity(s_id)
            if ent:
                visited_nodes[ent.id] = ent
                node_scores[ent.id] = 1.0
                queue.append((ent.id, 0, 1.0))

        while queue and len(visited_nodes) < max_nodes:
            curr_id, curr_depth, curr_score = queue.popleft()

            if curr_depth >= max_depth:
                continue

            next_score = curr_score * decay_factor
            neighbors = self._storage.get_neighbors(curr_id, direction="both")

            for rel, neighbor_ent in neighbors:
                # Track edge
                visited_edges[rel.id] = rel

                # Track neighbor node
                if neighbor_ent.id not in visited_nodes:
                    if len(visited_nodes) >= max_nodes:
                        break
                    visited_nodes[neighbor_ent.id] = neighbor_ent
                    node_scores[neighbor_ent.id] = next_score
                    queue.append((neighbor_ent.id, curr_depth + 1, next_score))
                else:
                    # Update score if a higher score path reached it
                    if next_score > node_scores.get(neighbor_ent.id, 0.0):
                        node_scores[neighbor_ent.id] = next_score

        subgraph = Subgraph(
            nodes=list(visited_nodes.values()),
            edges=list(visited_edges.values()),
        )
        return subgraph, node_scores

    def find_shortest_path(
        self,
        start_id: str,
        end_id: str,
        *,
        max_depth: int = 5,
    ) -> list[tuple[Entity, Relationship, Entity]] | None:
        """Find the shortest unweighted directed/undirected path between two entities.

        Returns a list of (source_entity, relationship, target_entity) hops or None.
        """
        if start_id == end_id:
            start_node = self._storage.get_entity(start_id)
            return [] if start_node else None

        # Queue of paths: each element is list of (curr_ent, rel, next_ent)
        queue: deque[list[tuple[Entity, Relationship, Entity]]] = deque()
        visited: set[str] = {start_id}

        start_neighbors = self._storage.get_neighbors(start_id, direction="both")
        start_ent = self._storage.get_entity(start_id)
        if not start_ent:
            return None

        for rel, n_ent in start_neighbors:
            visited.add(n_ent.id)
            step = (start_ent, rel, n_ent)
            if n_ent.id == end_id:
                return [step]
            queue.append([step])

        while queue:
            path = queue.popleft()
            if len(path) >= max_depth:
                continue

            last_step = path[-1]
            curr_ent = last_step[2]

            neighbors = self._storage.get_neighbors(curr_ent.id, direction="both")
            for rel, n_ent in neighbors:
                if n_ent.id not in visited:
                    visited.add(n_ent.id)
                    new_step = (curr_ent, rel, n_ent)
                    new_path = path + [new_step]
                    if n_ent.id == end_id:
                        return new_path
                    queue.append(new_path)

        return None

    def get_relevant_subgraph_for_query(
        self,
        query: str,
        *,
        top_seeds: int = 3,
        max_depth: int = 2,
        max_nodes: int = 30,
    ) -> Subgraph:
        """Find seed entities matching query terms, then expand their neighborhood."""
        seeds = self._storage.search_entities(query, limit=top_seeds)
        if not seeds:
            return Subgraph()

        seed_ids = [s.id for s in seeds]
        subgraph, _ = self.k_hop_subgraph(
            seed_ids,
            max_depth=max_depth,
            max_nodes=max_nodes,
        )
        return subgraph
