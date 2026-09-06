# Lesson 0 — Mindset & Roadmap

## 1. Objective

Understand what Hey Luck is becoming, what Phase 1 includes, and why we build in layers instead of dumping every feature into one script.

## 2. Theory

An AI assistant like JARVIS is not one program. It is a system of capabilities:

- **Ears** — speech to text
- **Brain** — language model + reasoning
- **Mouth** — text to speech
- **Face** — UI that shows the conversation
- **Hands** — desktop / phone / home control (later)
- **Memory** — remembering past talks (later)

If you build all of that in one file, the product dies the moment you change one piece. Companies separate concerns so teams can replace Whisper with another STT, or Gemini with another model, without rewriting the GUI.

**Phase 1 is only the conversation loop.** No memory. No automation. No files. No phone. That is intentional discipline, not incompleteness.

## 3. Architecture

```
VISION (Phase 10 destination)
  AI Operating System
       ↑
  Phases 2–9 add memory, control, vision, agents...
       ↑
PHASE 1 (now)
  Mic → STT → FastAPI + Gemini → TTS → Speakers
                + GUI transcript
```

### Roadmap at a glance

| Phase | Focus |
|-------|--------|
| 1 | Voice conversation |
| 2 | Memory |
| 3 | Desktop control |
| 4 | File system |
| 5 | Internet |
| 6 | Vision |
| 7 | AI Agent |
| 8 | Phone |
| 9 | Smart home |
| 10 | Deployment |

## 4. Folder Creation

No code folders yet beyond what Lesson 1 creates. This lesson is conceptual.

## 5–6. Implementation / Code Explanation

None. Mindset first.

## 7. Testing

Ask yourself: if someone requests “open Chrome” or “remember my name,” do you refuse because it is out of Phase 1? If yes, you understand the scope.

## 8. Expected Output

A clear mental model: Phase 1 = natural spoken chat + on-screen transcript only.

## 9. Possible Errors

- Scope creep (“just add memory quickly”) — reject it until Phase 2
- Treating tutorials as the architecture — we design for a product, then implement

## 10. Assignment

In your own words, write:

1. What Phase 1 **includes**
2. What Phase 1 **excludes**

Reply to your mentor when done, then continue to Lesson 1.
