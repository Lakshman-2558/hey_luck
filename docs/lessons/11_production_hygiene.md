# Lesson 11 — Production Hygiene (Phase 1)

## 1. Objective

Make failures understandable: logging, timeouts, and user-facing status messages — without adding Phase 2 features.

## 2. Theory

Demos crash with stack traces. Products explain what went wrong:

| Failure | User-facing status |
|---------|--------------------|
| Backend down | Start `python scripts/run_backend.py` |
| Bad/missing API key | Configure `.env` / 503 detail |
| Mic missing | Windows privacy / default device |
| STT unclear | Try speaking again |
| HTTP timeout | Gemini slow or network issue |

**Scalability note:** the chat API is stateless. That means later you can run multiple Uvicorn workers or hosts behind a load balancer without sticky sessions — memory (Phase 2) will change that design deliberately.

## 3. Architecture

```
Exception in service
        │
        ▼
Typed error (STT/API/TTS/Gemini)
        │
        ▼
UI status line  +  logger.exception / warning
```

## 7. Testing

1. Stop the backend; press Listen → speak → expect API error status (not a frozen window)
2. With backend up but empty key → expect clear 503-style message

## 10. Assignment

Intentionally break the mic or backend once and confirm the UI stays usable.
