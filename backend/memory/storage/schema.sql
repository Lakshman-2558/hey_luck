-- Hey Luck Phase 2 — Memory Engine schema
-- Categorized durable storage (SQLite)

PRAGMA foreign_keys = ON;

-- Single-row style identity card for the human user.
CREATE TABLE IF NOT EXISTS user_profile (
    id              INTEGER PRIMARY KEY CHECK (id = 1),
    display_name    TEXT,
    profession      TEXT,
    favourite_language TEXT,
    study_field     TEXT,
    notes           TEXT,
    created_at      TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at      TEXT NOT NULL DEFAULT (datetime('now'))
);

-- One app run (from launch until quit).
CREATE TABLE IF NOT EXISTS sessions (
    id              TEXT PRIMARY KEY,
    started_at      TEXT NOT NULL DEFAULT (datetime('now')),
    ended_at        TEXT,
    summary         TEXT
);

-- Categorized long-term facts (your suggested structure).
-- category: personal | preferences | goals | projects | skills | tasks | other
CREATE TABLE IF NOT EXISTS memories (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    category        TEXT NOT NULL,
    key             TEXT,
    content         TEXT NOT NULL,
    importance      REAL NOT NULL DEFAULT 0.5,
    priority        INTEGER NOT NULL DEFAULT 0,
    pinned          INTEGER NOT NULL DEFAULT 0 CHECK (pinned IN (0, 1)),
    access_count    INTEGER NOT NULL DEFAULT 0,
    last_accessed_at TEXT,
    source_session_id TEXT,
    created_at      TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at      TEXT NOT NULL DEFAULT (datetime('now')),
    FOREIGN KEY (source_session_id) REFERENCES sessions(id)
);

CREATE INDEX IF NOT EXISTS idx_memories_category ON memories(category);
CREATE INDEX IF NOT EXISTS idx_memories_pinned ON memories(pinned);
CREATE INDEX IF NOT EXISTS idx_memories_importance ON memories(importance DESC);

-- Raw conversation transcript per session (grows fast; separate from facts).
CREATE TABLE IF NOT EXISTS conversation_turns (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id      TEXT NOT NULL,
    role            TEXT NOT NULL CHECK (role IN ('user', 'assistant', 'system')),
    content         TEXT NOT NULL,
    created_at      TEXT NOT NULL DEFAULT (datetime('now')),
    FOREIGN KEY (session_id) REFERENCES sessions(id)
);

CREATE INDEX IF NOT EXISTS idx_turns_session ON conversation_turns(session_id);

-- Durable reminders storage for offline persistence & recovery
CREATE TABLE IF NOT EXISTS reminders (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    message         TEXT NOT NULL,
    trigger_time    TEXT NOT NULL,
    original_time   TEXT NOT NULL,
    recurrence      TEXT,
    status          TEXT NOT NULL DEFAULT 'PENDING' CHECK (status IN ('PENDING', 'FIRED', 'MISSED', 'CANCELLED')),
    missed_notified INTEGER NOT NULL DEFAULT 0 CHECK (missed_notified IN (0, 1)),
    snooze_count    INTEGER NOT NULL DEFAULT 0,
    created_at      TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at      TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_reminders_status ON reminders(status);
CREATE INDEX IF NOT EXISTS idx_reminders_trigger ON reminders(trigger_time);
