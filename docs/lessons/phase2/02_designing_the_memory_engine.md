# Phase 2 — Lesson 2: Designing the Memory Engine (Architecture Only)

**No implementation in this lesson.** Design, rules, and engineering judgment only.

Phase 1 and Lesson 1 stay as-is. We already created folders + SQLite tables; this lesson teaches *how the engine should think and depend* before we write CRUD and managers.

---

## 1. Objective

Design the complete Memory Engine for Hey Luck so that by the end you understand:

- Why a Memory Engine exists
- Why the AI must never talk to the database directly
- Architecture, data flow, modules, lifecycle
- Save / retrieve / update / delete rules
- How this scales toward a real product

---

## 2. Theory

### What is a Memory Engine?

A **Memory Engine** is the subsystem that:

1. Decides what is worth remembering  
2. Stores it in a durable, structured way  
3. Finds the right memories later  
4. Hands a *small, relevant pack* to the Context Engine  

It is **not** the LLM. It is **not** the microphone. It is the assistant’s **hippocampus**.

### Why separate memory from the AI brain?

| If Gemini talks to SQLite directly | If Memory Engine sits in between |
|------------------------------------|----------------------------------|
| Prompt logic mixed with SQL | Brain stays “think”; memory stays “store/recall” |
| Hard to test without API keys | Test save/retrieve with fake data |
| Swap Gemini → another model = rewrite DB code | Swap model; memory unchanged |
| Model may invent “saved” facts | Explicit save rules you control |
| One giant god-file | Startup-ready boundaries |

**Real-world analogy**

- **Brain (Gemini)** = CEO who decides what to say  
- **Memory Engine** = chief of staff with filing cabinets  
- **SQLite** = the cabinets  

The CEO does not rummage through cabinets. The chief of staff brings a short brief.

**Another analogy:** Google Search does not dump the whole internet into one HTTP response. It **indexes, ranks, and returns top results**. Memory works the same way for a personal assistant.

---

## 3. Architecture diagram

### Product engines

```
┌──────────────────────────────────────────────────────────┐
│                     HEY LUCK                             │
│                                                          │
│  ┌─────────────┐   ┌─────────────┐   ┌──────────────┐  │
│  │ Voice Engine│   │  UI Engine  │   │ Tool Engine  │  │
│  │ STT / TTS   │   │ Chat window │   │ (Phase 3+)   │  │
│  └──────┬──────┘   └──────┬──────┘   └──────────────┘  │
│         │                 │                              │
│         └────────┬────────┘                              │
│                  ▼                                       │
│         ┌─────────────────┐                              │
│         │   AI Engine     │  FastAPI + Gemini            │
│         │   (Brain)       │                              │
│         └────────┬────────┘                              │
│                  │ asks for context / may request save   │
│         ┌────────▼────────┐     ┌─────────────────────┐  │
│         │ Context Engine  │◄────│   Memory Engine     │  │
│         │ pack the prompt │     │ store / find / rank │  │
│         └────────┬────────┘     └──────────┬──────────┘  │
│                  │                         │             │
│                  ▼                         ▼             │
│              Gemini API                 SQLite           │
└──────────────────────────────────────────────────────────┘
```

| Engine | Job | Phase |
|--------|-----|-------|
| Voice | Ears + mouth (STT/TTS) | 1 done |
| UI | Face (chat bubbles) | 1 done |
| AI | Brain (Gemini calls) | 1 done |
| Memory | Store + recall facts | 2 now |
| Context | Build prompt under token budget | 2 now |
| Tool | Hands (desktop/phone/…) | later |

### End-to-end arrows (explain every arrow)

```
User speaks
   │
   ▼
Voice Engine (STT)          ← sound → text
   │
   ▼
UI / API receives text      ← user message enters the system
   │
   ▼
AI Engine (chat route)      ← orchestration starts
   │
   ├─► Memory Engine.retrieve(query, categories)
   │         │
   │         ▼
   │      SQLite                ← read only candidates
   │         │
   │         ▼
   │      Ranker                ← pick top-K
   │
   ├─► Context Engine.pack(profile, memories, recent turns, message)
   │         │
   │         ▼
   │      Gemini                ← generate reply
   │
   ├─► Voice/UI show + speak reply
   │
   └─► Memory Engine.classify + save/ignore/update
             │
             ▼
          SQLite                ← write only if rules say so
```

**Why AI → Memory → SQLite, never AI → SQLite?**  
The brain must not know SQL. Tomorrow we change schema; the brain should not care.

---

## 4. Folder design

We keep Lesson 1’s production layout (already on disk). Map names to responsibilities:

```
backend/memory/
├── models/        # WHAT data looks like (Pydantic / enums)
├── storage/       # ONLY place that opens SQLite
├── extraction/    # classifier: is this memorable? which category?
├── short_term/    # working + session buffers (RAM)
├── long_term/     # profile / categorized facts APIs
├── retrieval/     # find candidates (keyword now)
├── ranking/       # score + top-K
├── context/       # merge into prompt pack
└── managers/      # ConversationManager + SessionManager (orchestration)
```

| Folder | Exists because… |
|--------|-----------------|
| `models` | Types without I/O — shared language |
| `storage` | One door to the database |
| `extraction` | Save/ignore decisions stay testable |
| `short_term` | Fast, ephemeral context |
| `long_term` | Durable profile & categories |
| `retrieval` | Search strategy can change (keyword → embeddings) |
| `ranking` | Relevance ≠ storage |
| `context` | Token budget policy in one place |
| `managers` | Use-cases: “handle this turn” |

`data/hey_luck.db` stays outside source. `tests/memory/` proves rules without the mic.

---

## 5. Module design (dependencies)

Conceptual modules (files we will implement in later lessons):

| Module | Responsibility | May call | Must NEVER call |
|--------|----------------|----------|-----------------|
| `models` | Schemas / enums | nothing in memory | storage, Gemini |
| `storage` | SQL CRUD | sqlite3 only | Gemini, UI, retrieval |
| `extraction` (classifier) | Save? category? key? | models | storage directly* |
| `retriever` | Candidate list | storage, models | Gemini |
| `ranker` | Order candidates | models | storage, Gemini |
| `context` | Build prompt sections | models | storage, Gemini |
| `managers` | Orchestrate turn lifecycle | extraction, long_term, short_term, retrieval, ranking, context, storage | UI widgets |
| `gemini_service` | Call LLM | context output (text) | storage |

\*Classifier returns a *decision object*; the manager asks storage to persist. That keeps “policy” separate from “I/O”.

### Dependency direction (important)

```
UI / routes
    → managers
        → extraction, retrieval, ranking, context, long_term, short_term
            → storage
                → SQLite

gemini_service ← receives packed context from managers/context
                 NEVER imports storage
```

**Rule of thumb:** dependencies point **inward** toward storage and models, never outward toward UI or Gemini from storage.

---

## 6. Data flow (memory lifecycle)

```
1. INCOMING TURN
2. APPEND to conversation_turns (transcript)
3. CLASSIFY utterance
      ├─ ignore → stop (no long-term write)
      ├─ save   → insert memory / profile field
      └─ update → modify existing memory by key/category
4. ON REPLY TIME
      retrieve → rank → context pack → Gemini
5. OPTIONAL
      delete when user says “forget X”
```

---

## 7. Examples

### Categories (why not one pile?)

| Category | Example utterances | Stored as |
|----------|--------------------|-----------|
| Personal | “My name is Lakshman.” | name / identity |
| Preferences | “I use VS Code.” / “I like Python.” | tools, languages |
| Goals | “I want to become an AI Engineer.” | long-horizon aims |
| Projects | “I’m building Hey Luck.” | project cards |
| Skills | “I know Flutter and MERN.” | capability list |
| Tasks | “Remind me to finish Lesson 3.” | actionable items |
| Notes | “Parking note: API key in .env.” | misc durable notes |
| Conversations | raw turns | `conversation_turns` table (not mixed into facts) |

**Why categories beat one table of blobs:**  
Retrieval can say “load Preferences only” when the user asks “what editor do I use?” — faster, cleaner, scalable to Phase 3+.

### Save rules

| Save | Why |
|------|-----|
| “My name is Lakshman” | Identity — useful forever |
| “My goal is to become an AI Engineer” | Directs future help |
| “I use VS Code” | Preference for tooling advice |

| Ignore | Why |
|--------|-----|
| “Hello” / “Thanks” | Social grease, no lasting fact |
| “What time is it?” | Ephemeral question |
| “Tell me a joke” | Entertainment, not identity |

### Update rules

```
Before: favourite_language = Python
User:  "My favorite language is Java."
After: favourite_language = Java   (UPDATE, do not keep two conflicting truths)
```

Professionals:

- Prefer **one canonical key** per fact (`favourite_language`)
- On conflict → **update** (or version + mark superseded later)
- Avoid duplicate rows saying opposite things

### Retrieval (what we use NOW)

| Method | Now? | Why |
|--------|------|-----|
| Keyword / SQL | **Yes** | Simple, local, enough for profile+prefs |
| Semantic / embeddings / vector DB | Later | Needs extra model/infra; after basics work |

### Context building

Never:

```
SELECT * FROM memories;  -- dump into Gemini
```

Instead:

```
[System: You are Hey Luck…]
[Pinned profile: Name=Lakshman, Prefers=Python, VS Code]
[Top memories: Goal=Become AI Engineer; Project=Hey Luck Phase 2]
[Recent turns: last 6–12 messages]
[Current user message]
```

---

## 8. Best practices

- Single Responsibility: one module, one job  
- Loose coupling: swap retriever without touching Gemini  
- High cohesion: ranking logic lives together  
- Explicit save rules > “let the model decide silently”  
- Transcript ≠ long-term memory  

---

## 9. Professional tips

- Log *why* something was saved/ignored (future debugging)  
- Cap injected memories (e.g. top 5) under a token budget  
- Pin profile summary every turn; retrieve the rest on demand  
- Design keys (`name`, `favourite_language`) early — updates become easy  
- Assume you’ll migrate SQLite → Postgres in Phase 10; keep SQL in `storage/` only  

### SQLite fields (design — SQL already sketched in Lesson 1)

| Field | Why |
|-------|-----|
| Primary key `id` | Stable identity of a row |
| `category` | Partitioned retrieval |
| `key` | Canonical fact name for updates |
| `content` / value | Human-readable fact text |
| `importance` | Ranking signal |
| `pinned` / `priority` | Always-include vs optional |
| `created_at` / `updated_at` | Audit + freshness |
| `access_count` / `last_accessed_at` | Frequency ranking later |

---

## 10. Assignment

Answer in your own words (short is fine):

1. Why should **storage** (e.g. `storage.py` / `storage/`) be the **only** layer that talks to SQLite?  
2. Why shouldn’t **Gemini** directly save memory?  
3. Which category should **“I use Python”** belong to? Why?  
4. Should temporary greetings like **“Hello”** be stored in long-term memory? Why?  
5. If the user says favourite language was Python and later says Java, should we **duplicate** or **update**? Why?

**Gate:** Do not start Lesson 3 (User Profile CRUD implementation) until these answers are correct.

---

## Out of scope (reminder)

Desktop automation, phone, files, browser, camera, email, smart home, agents, wake word — future phases.
