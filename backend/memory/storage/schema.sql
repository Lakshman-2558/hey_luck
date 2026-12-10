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

-- Persistent conversation session metadata and safe state snapshot.
CREATE TABLE IF NOT EXISTS sessions (
    id                        TEXT PRIMARY KEY,
    owner_id                  TEXT NOT NULL DEFAULT 'local',
    device_id                 TEXT,
    title                     TEXT,
    status                    TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'archived', 'ended')),
    started_at                TEXT NOT NULL DEFAULT (datetime('now')),
    ended_at                  TEXT,
    last_activity_at          TEXT NOT NULL DEFAULT (datetime('now')),
    summary                   TEXT,
    context_json              TEXT,
    pending_confirmation_json TEXT,
    updated_at                TEXT NOT NULL DEFAULT (datetime('now'))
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
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id        TEXT NOT NULL,
    role              TEXT NOT NULL CHECK (role IN ('user', 'assistant', 'system')),
    content           TEXT NOT NULL,
    client_message_id TEXT,
    metadata_json     TEXT,
    created_at        TEXT NOT NULL DEFAULT (datetime('now')),
    FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_turns_session ON conversation_turns(session_id);

-- Persistent execution and clarification state per session task.
CREATE TABLE IF NOT EXISTS session_tasks (
    task_id                 TEXT PRIMARY KEY,
    session_id              TEXT NOT NULL,
    execution_id            TEXT NOT NULL,
    owner_id                TEXT NOT NULL DEFAULT 'local',
    user_request            TEXT NOT NULL,
    state                   TEXT NOT NULL,
    acknowledgment          TEXT NOT NULL DEFAULT '',
    clarification_question  TEXT,
    progress_steps_json     TEXT NOT NULL DEFAULT '[]',
    tools_executed_json     TEXT NOT NULL DEFAULT '[]',
    completed_steps_json    TEXT NOT NULL DEFAULT '[]',
    result                  TEXT,
    error                   TEXT,
    cancelled               INTEGER NOT NULL DEFAULT 0,
    needs_reconciliation    INTEGER NOT NULL DEFAULT 0,
    non_idempotent_in_flight INTEGER NOT NULL DEFAULT 0,
    reconciled              INTEGER NOT NULL DEFAULT 0,
    created_at              TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at              TEXT NOT NULL DEFAULT (datetime('now')),
    FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_session_tasks_session ON session_tasks(session_id, updated_at);
CREATE INDEX IF NOT EXISTS idx_session_tasks_state ON session_tasks(state);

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

-- Registered user devices and revocation / presence metadata (Phase 2 Task 2.2).
CREATE TABLE IF NOT EXISTS devices (
    device_id          TEXT PRIMARY KEY,
    owner_id           TEXT NOT NULL DEFAULT 'local',
    device_name        TEXT NOT NULL,
    device_type        TEXT NOT NULL DEFAULT 'other' CHECK (device_type IN ('desktop', 'mobile', 'tablet', 'tv', 'smartwatch', 'other')),
    platform_os        TEXT NOT NULL DEFAULT '',
    platform_arch      TEXT NOT NULL DEFAULT '',
    app_version        TEXT NOT NULL DEFAULT '',
    status             TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'revoked')),
    connection_status  TEXT NOT NULL DEFAULT 'offline' CHECK (connection_status IN ('online', 'offline')),
    capabilities_json  TEXT NOT NULL DEFAULT '[]',
    credential_version INTEGER NOT NULL DEFAULT 1,
    token_jti          TEXT,
    registered_at      TEXT NOT NULL DEFAULT (datetime('now')),
    last_seen_at       TEXT NOT NULL DEFAULT (datetime('now')),
    revoked_at         TEXT,
    revoked_reason     TEXT,
    updated_at         TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_devices_owner_status ON devices(owner_id, status);

-- Persistent general-purpose browser task & session state (Phase D).
CREATE TABLE IF NOT EXISTS browser_sessions (
    id                        INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id                TEXT NOT NULL,
    owner_id                  TEXT NOT NULL DEFAULT 'local',
    task_id                   TEXT NOT NULL,
    task_category             TEXT NOT NULL DEFAULT 'general',
    status                    TEXT NOT NULL DEFAULT 'idle',
    original_goal             TEXT NOT NULL DEFAULT '',
    latest_instruction        TEXT NOT NULL DEFAULT '',
    current_url               TEXT NOT NULL DEFAULT 'about:blank',
    current_title             TEXT NOT NULL DEFAULT '',
    active_tab_id             TEXT,
    state_json                TEXT NOT NULL,
    pending_confirmation_json TEXT,
    needs_reconciliation      INTEGER NOT NULL DEFAULT 0,
    has_blocker               INTEGER NOT NULL DEFAULT 0,
    recovery_attempts         INTEGER NOT NULL DEFAULT 0,
    expires_at                TEXT,
    created_at                TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at                TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE(owner_id, session_id)
);

CREATE INDEX IF NOT EXISTS idx_browser_sessions_status ON browser_sessions(status, needs_reconciliation, updated_at);
CREATE INDEX IF NOT EXISTS idx_browser_sessions_owner ON browser_sessions(owner_id, updated_at);
