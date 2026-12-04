"""Sentence and clause buffer for streaming AI tokens to streaming TTS.

Extracts natural sentence clauses from token streams on punctuation boundaries,
preventing micro-fragments and ensuring minimal time-to-first-audio (TTFA).
"""

from __future__ import annotations

import re


class SentenceClauseBuffer:
    """Accumulates incoming streaming LLM text chunks and yields coherent clauses for TTS."""

    # Sentence-ending boundaries
    SENTENCE_END_RE = re.compile(r'([.!?\n]+(?:\s+|$))')
    # Secondary clause boundaries for long thoughts (semicolon, colon, em-dash)
    CLAUSE_BREAK_RE = re.compile(r'([;:—]+(?:\s+|$))')

    def __init__(self, min_clause_chars: int = 12, min_sentence_chars: int | None = None) -> None:
        self._buffer: str = ""
        self._min_clause_chars = min_sentence_chars if min_sentence_chars is not None else min_clause_chars

    def feed(self, chunk: str) -> list[str]:
        """Feed a text chunk into the buffer (alias for add_chunk)."""
        return self.add_chunk(chunk)

    def add_chunk(self, chunk: str) -> list[str]:
        """Adds a streaming text chunk and extracts any completed sentences/clauses."""
        if not chunk:
            return []

        self._buffer += chunk
        clauses: list[str] = []

        while True:
            # 1. Look for terminal sentence punctuation (. ! ? \n)
            match = self.SENTENCE_END_RE.search(self._buffer)
            if match:
                end_idx = match.end()
                candidate = self._buffer[:end_idx].strip()
                # Avoid yielding tiny micro-fragments under min_clause_chars if more text might follow
                if len(candidate) < self._min_clause_chars:
                    next_match = self.SENTENCE_END_RE.search(self._buffer[end_idx:])
                    if not next_match:
                        break
                    end_idx = end_idx + next_match.end()
                    clause = self._buffer[:end_idx].strip()
                    self._buffer = self._buffer[end_idx:]
                    if clause:
                        clauses.append(clause)
                    continue

                clause = self._buffer[:end_idx].strip()
                self._buffer = self._buffer[end_idx:]
                if clause:
                    clauses.append(clause)
                continue

            # 2. If buffer has secondary break (; : -) and exceeds min chars, yield clause
            c_match = self.CLAUSE_BREAK_RE.search(self._buffer)
            if c_match:
                end_idx = c_match.end()
                clause = self._buffer[:end_idx].strip()
                if clause and len(clause) >= self._min_clause_chars:
                    self._buffer = self._buffer[end_idx:]
                    clauses.append(clause)
                    continue

            break

        return clauses

    def flush(self) -> list[str]:
        """Flushes any remaining text in the buffer at the end of the stream."""
        remaining = self._buffer.strip()
        self._buffer = ""
        if remaining:
            return [remaining]
        return []
