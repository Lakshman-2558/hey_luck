# Lesson 12 — Phase 1 Acceptance & Retrospective

## 1. Objective

Verify Phase 1 is complete and understand what comes next — without building it yet.

## 2. Theory

**Acceptance criteria** turn “it kind of works” into a shippable Phase 1. Startups use checklists so scope stays honest.

## 3. Architecture (what you built)

```
CustomTkinter  →  STT  →  FastAPI /api/v1/chat  →  Gemini
       ↑                      │
       └──── TTS ← reply ←────┘
```

## 7. Testing — acceptance checklist

- [ ] Backend starts; `GET /health` returns ok
- [ ] `POST /api/v1/chat` returns a Gemini reply
- [ ] STT converts speech to text
- [ ] TTS speaks the reply
- [ ] GUI shows You + Hey Luck turns
- [ ] Restarting the app forgets prior chat (no memory — by design)
- [ ] Secrets live only in `.env`
- [ ] Logic is modular (no single god file)

## 8. Expected Output

All boxes checked.

## 9. What we intentionally did **not** build

Memory, wake words, continuous listen daemon, desktop/file/phone control, vision, browsing, agents, database, cloud deploy.

## Preview — Phase 2 (do not implement yet)

Conversation memory: store turns (in-memory first, then persistent DB) and send recent history with each Gemini call so Hey Luck can remember your name within a session — and later across sessions.

## 10. Assignment

1. Sign off Phase 1 mentally (or in a note)
2. Write one improvement you want next (feature or quality)
