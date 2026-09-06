# Lesson 5 — Gemini Service

## 1. Objective

Wrap the Gemini SDK in a dedicated service so routes never import Google client code directly.

## 2. Theory

**Service layer pattern:** business logic lives in `services/`, HTTP lives in `routes/`. Benefits:

- Easier unit testing
- Swap Gemini → another model later
- Clear ownership for debugging

Phase 1 chat is **stateless**: each call is independent. Memory is Phase 2.

## 3. Architecture

```
ChatRequest.message
        │
        ▼
  GeminiService.generate_reply()
        │
        ▼
     Gemini API
        │
        ▼
     reply text
```

## 6. Code Explanation

Uses the current `google-genai` Client API (`client.models.generate_content`) with a system instruction that defines Hey Luck’s Phase 1 personality.

## 7. Testing

With `.env` configured and backend running, use Lesson 6’s chat endpoint — or a short Python REPL calling `GeminiService().generate_reply("Hello")`.

## 10. Assignment

Send “Hello” and confirm you get a natural reply string (no voice yet).
