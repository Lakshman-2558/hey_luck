# Phase 2 — Lesson 0: Memory Architecture (Theory Only)

## 1. Objective

Understand why Hey Luck needs a Memory Engine, what kinds of memory exist, how they differ, and how we will design Phase 2 **before writing any persistence code**.

Phase 1 stays untouched in behavior. We extend the brain; we do not rebuild Voice, UI, or Gemini wiring from scratch.

---

## 2. Theory — Why memory is required

Without durable memory, Hey Luck is a **chatbot with amnesia**:

| Without memory | With memory |
|----------------|-------------|
| Forgets your name after restart | “Your name is Lakshman.” |
| Treats every draft as a new task | Continues the brother-message draft |
| Cannot store preferences | “You prefer Python and VS Code.” |
| Cannot track project progress | “Hey Luck is in Phase 2.” |

A personal assistant is not “a smarter LLM.” It is an LLM **plus systems** that store, rank, retrieve, and inject the right facts into the prompt.

```
Hey Luck (product)

├── Voice Engine      ← Phase 1 (done)
├── AI Engine         ← Phase 1 (done: Gemini + FastAPI)
├── Memory Engine     ← Phase 2 (now)
├── Context Engine    ← Phase 2 (now)
├── Tool Engine       ← Phase 3+ (later)
└── UI Engine         ← Phase 1 (done; may show memory later)
```

---

## 3. Architecture — Concepts you must separate

### 3.1 Concept map

```
USER SPEAKS
    │
    ▼
┌───────────────┐
│ Working Memory│  ← current turn + active task (RAM, seconds/minutes)
└───────┬───────┘
        │
        ▼
┌───────────────┐
│ Session Memory│  ← this app run’s conversation (RAM + optional DB session)
└───────┬───────┘
        │  important facts extracted
        ▼
┌───────────────┐
│ Long-Term Mem │  ← profile, preferences, goals, projects (durable DB)
└───────┬───────┘
        │  ranked when relevant
        ▼
┌───────────────┐
│ Context Pack  │  ← selected snippets that FIT the model context window
└───────┬───────┘
        │
        ▼
     Gemini API
```

### 3.2 Definitions (memorize these)

| Term | What it is | Lifetime | Example |
|------|------------|----------|---------|
| **Chat history** | Raw turns (You / Hey Luck) | Session or stored transcript | “You: draft a message…” |
| **Session memory** | State for one open app run | Until Quit / crash | Current draft topic = brother |
| **Long-term memory** | Durable facts across days | Forever (until deleted) | Name = Lakshman |
| **Knowledge base** | Curated reference docs | Long | “Hey Luck stack = FastAPI…” |
| **Semantic memory** | Meaning-based recall | Long | Query “what do I study?” → CSE |
| **Working memory** | Active scratchpad for the current task | Seconds–minutes | “Awaiting message body” |
| **Context window** | Max tokens the model can see at once | Per API call | ~tens of thousands of tokens |
| **Token limits** | Hard budget for prompt + reply | Per call | Cannot send entire life history every time |

### 3.3 Chat history vs memory (critical)

```
CHAT HISTORY                         MEMORY
────────────                         ──────
Full transcript                      Distilled facts
"You said X at 5:20pm"               "User.name = Lakshman"
Grows forever if stored raw          Grows slowly (facts only)
Expensive to re-send every turn      Cheap to inject selectively
```

**Companies do both:** keep recent chat history for flow, plus a structured memory store for identity and preferences.

### 3.4 Why context cannot grow forever

Every Gemini call has a **context window**. If you paste 10,000 old messages:

- Cost rises
- Latency rises
- Quality often drops (model “drowns” in noise)

So production assistants use:

1. **Recent window** — last N turns  
2. **Retrieved memories** — top K relevant facts  
3. **Pinned profile** — always include name / prefs summary  

```
[System prompt]
[User profile summary]     ← pinned, small
[Retrieved long-term mem]  ← ranked, small
[Recent chat turns]        ← last 6–12 messages
[Current user message]
        │
        ▼
     Gemini
```

That assembly job is the **Context Manager**.

### 3.5 Memory types we will implement in Phase 2

| Type | Purpose | Persist? |
|------|---------|----------|
| Working memory | Current task state | Session (RAM) |
| Conversation memory | Recent turns | Session + optional DB |
| Persistent / long-term | Facts that should survive restart | SQLite |
| User memory / profile | Name, profession, skills | SQLite |
| Preference memory | Dark mode, language, tools | SQLite |
| Task / goal memory | “Build AI assistant” | SQLite |
| Project memory | Hey Luck phase/progress | SQLite |

### 3.6 Memory ranking (why it matters)

When 200 memories exist, you cannot inject all. Rank by:

| Signal | Meaning |
|--------|---------|
| Recent | Used or created lately |
| Important | User said “remember forever” / goals |
| Frequent | Asked often |
| Pinned | Always include (name, active project) |
| Priority | Explicit score |

**Retrieval** finds candidates → **Ranking** picks the best few → **Context Manager** packs them under a token budget.

### 3.7 Search approaches

| Approach | How | Pros | Cons | Phase 2? |
|----------|-----|------|------|----------|
| Keyword | SQL `LIKE` / FTS | Simple, fast | Misses synonyms | **Yes — start here** |
| Semantic | Embeddings + similarity | “CSE” ≈ “computer science” | Needs embedding model | Phase 2 late / Phase 5 |
| Vector DB | Chroma / FAISS / Pinecone | Scales semantic search | Extra infra | Later |

**Recommendation for beginner Phase 2:** SQLite + keyword/FTS first. Add embeddings only after profile + conversation persistence work.

### 3.8 Conversation manager rules (save / ignore / update / delete)

| Event | Action |
|-------|--------|
| “My name is Lakshman” | **Save** user profile field |
| “Hi” / “ok” / “thanks” | **Ignore** for long-term (keep in chat only) |
| “Actually my name is Laksh” | **Update** profile |
| “Forget my phone number” | **Delete** that memory |
| “Remember this forever” | **Save** + mark important/pinned |

---

## 4. Folder structure (Phase 2 design)

We extend the existing monorepo. Phase 1 folders stay. New memory engine lives under `backend/`:

```
Hey Luck/
├── backend/
│   ├── api/routes/          # HTTP only (Phase 1) + memory routes later
│   ├── core/                # config, logging (Phase 1)
│   ├── services/
│   │   └── gemini_service.py
│   └── memory/              # ★ NEW — Memory Engine
│       ├── __init__.py
│       ├── models/          # Pydantic / dataclass schemas for Memory, Profile
│       ├── storage/         # SQLite repository (read/write rows)
│       ├── short_term/      # Working + session conversation buffers
│       ├── long_term/       # Profile, prefs, goals, projects
│       ├── retrieval/       # Search candidates from storage
│       ├── ranking/         # Score and pick top-K
│       ├── context/         # Build the prompt pack under token budget
│       ├── managers/        # ConversationManager, SessionManager
│       └── extraction/      # Decide what to save from a turn (rules first)
├── frontend/                # unchanged entry; may call new APIs later
├── data/                    # ★ NEW — local DB file (gitignored)
│   └── hey_luck.db
├── docs/lessons/phase2/     # ★ NEW — Phase 2 lessons
└── tests/                   # ★ NEW — memory unit tests
    └── memory/
```

### Why each folder exists

| Folder | Single responsibility |
|--------|------------------------|
| `memory/models` | Shape of data (MemoryItem, UserProfile) — no I/O |
| `memory/storage` | Only place that talks to SQLite |
| `memory/short_term` | RAM session + working scratchpad |
| `memory/long_term` | Durable profile/prefs/goals APIs |
| `memory/retrieval` | Find candidates (keyword now) |
| `memory/ranking` | Order candidates |
| `memory/context` | Assemble final Gemini context |
| `memory/managers` | Orchestrate save/ignore/update/delete + sessions |
| `memory/extraction` | “Was this a rememberable fact?” |
| `data/` | Database file lives outside source |
| `tests/memory` | Prove memory behavior without the mic |

**Why not put SQL inside routes?**  
Routes should stay thin. Companies swap SQLite → Postgres later by changing `storage/` only.

---

## 5. Database decision

| Option | Advantages | Disadvantages |
|--------|------------|---------------|
| **JSON files** | Dead simple | Race conditions, weak query, poor scale |
| **TinyDB** | Easy JSON DB | Not great for relations/FTS |
| **MongoDB** | Flexible docs | Heavy for laptop Phase 2; ops overhead |
| **SQLite** | Zero server, SQL, ACID, FTS5, ships with Python | Single-writer limits (fine for desktop) |

### Recommendation: **SQLite** for Phase 2

**Why a startup would choose it now**

- No extra install (Python `sqlite3`)
- Real relational model (users, memories, sessions)
- Easy backup (`copy hey_luck.db`)
- Upgrade path: same SQL style → PostgreSQL in Phase 10

---

## 6. Implementation (this lesson)

**None.** Theory and design only.

What Phase 1 already accidentally started:

- Frontend `self._history` = **session chat history in RAM**  
- Lost on Quit → that is exactly why Phase 2 exists

---

## 7. Code explanation

N/A for Lesson 0.

---

## 8. Testing

Self-check quiz (assignment below).

---

## 9. Expected output

You can explain, in your own words:

1. Why assistants need memory  
2. Difference between chat history and long-term memory  
3. Why the context window forces retrieval + ranking  
4. Why SQLite is the Phase 2 store  

---

## 10. Possible errors (conceptual)

- Treating the entire transcript as “memory” → cost and noise explode  
- Saving every “ok/thanks” forever → junk memory  
- Sending unbounded history to Gemini → token errors / worse answers  

---

## 11. Assignment (do this before Lesson 1)

Reply with short answers:

1. In one sentence: difference between **session memory** and **long-term memory**.  
2. Why can’t we send **all** past messages to Gemini every time?  
3. Which database do we use in Phase 2, and name **one** reason.  
4. Give one example fact that should be **saved**, and one utterance that should be **ignored** for long-term memory.

When your answers are solid, we create folders and SQLite schema in **Lesson 1** — still small, still explained line by line.

---

## Phase 2 lesson roadmap (preview)

| Lesson | Focus |
|--------|--------|
| 0 | Architecture (this doc) |
| 1 | Folders + SQLite schema |
| 2 | User profile CRUD |
| 3 | Preference / goal / project memory |
| 4 | Short-term + session manager |
| 5 | Conversation manager (save/ignore/update) |
| 6 | Retrieval (keyword) + ranking |
| 7 | Context manager wired into chat API |
| 8 | End-to-end: “My name is X” → restart → “What is my name?” |
| 9 | Hygiene, tests, Phase 2 acceptance |

**Out of scope for Phase 2:** desktop/phone/files/browser/camera/email/smart home/agents/wake word.
