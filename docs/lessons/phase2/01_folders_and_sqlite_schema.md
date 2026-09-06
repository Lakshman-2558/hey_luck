# Phase 2 — Lesson 1: Folders + SQLite Schema

## 1. Objective

Create the Memory Engine folder tree and a **categorized** SQLite schema so Hey Luck stores Personal, Preferences, Goals, Projects, Skills, Tasks, and Conversations separately — not one mixed junk drawer.

## 2. Theory

Your Lesson 0 suggestion is production thinking:

> Retrieve only the *type* of memory needed.

That is **partitioned storage**. Companies do the same with tables (or collections) per domain so queries stay fast and clear.

### Schema design (why these tables)

| Table | Why it exists |
|-------|----------------|
| `user_profile` | Single row identity (name, profession, …) |
| `memories` | Categorized facts with ranking fields |
| `sessions` | One row per app run |
| `conversation_turns` | Chat history belonging to a session |

`memories.category` values:

`personal` | `preferences` | `goals` | `projects` | `skills` | `tasks` | `other`

Conversations live in `conversation_turns` (they grow fast and are queried differently than facts).

## 3. Architecture

```
Turn happens
    │
    ▼
ConversationManager decides: save fact? ignore? update?
    │
    ├──► conversation_turns  (always for transcript)
    └──► memories / user_profile  (only if memorable)
```

## 4. Folder creation

See repo under `backend/memory/` and `data/` + `tests/memory/`.

## 5–6. Implementation / explanation

- `memory/models/schemas.py` — Pydantic shapes (no I/O)
- `memory/storage/database.py` — open SQLite + create tables
- `memory/storage/schema.sql` — source of truth for DDL
- `data/.gitkeep` — DB file `hey_luck.db` created at runtime (gitignored)

## 7. Testing

```powershell
.\.venv\Scripts\Activate.ps1
python -c "from backend.memory.storage.database import init_db, get_connection; init_db(); c=get_connection(); print(c.execute(\"SELECT name FROM sqlite_master WHERE type='table' ORDER BY name\").fetchall())"
```

## 8. Expected output

Tables: `conversation_turns`, `memories`, `sessions`, `user_profile` (and optionally `sqlite_sequence`).

## 9. Common errors

- DB path wrong → run from project root
- Forgetting to gitignore `*.db` → never commit personal data

## 10. Assignment

1. Run `init_db()` successfully  
2. Explain in one sentence why `memories` has a `category` column  
3. Reply “Lesson 1 done” when tables print
