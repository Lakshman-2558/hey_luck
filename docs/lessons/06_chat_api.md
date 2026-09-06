# Lesson 6 — Chat API Endpoint

## 1. Objective

Expose `POST /api/v1/chat` with validated request/response models.

## 2. Theory

**API versioning** (`/api/v1/...`) lets you ship `/api/v2` later without breaking old clients (desktop, phone, agents).

**Pydantic models** reject bad payloads early with HTTP 422 — better than cryptic 500s.

## 3. Architecture

```
Client JSON {"message":"..."}
        │
        ▼
  ChatRequest validation
        │
        ▼
  GeminiService
        │
        ▼
  ChatResponse {"reply":"..."}
```

## 7. Testing

```powershell
Invoke-RestMethod -Method POST -Uri http://127.0.0.1:8000/api/v1/chat `
  -ContentType "application/json" `
  -Body '{"message":"Hello Hey Luck"}'
```

Bad payload (expect 422):

```powershell
Invoke-RestMethod -Method POST -Uri http://127.0.0.1:8000/api/v1/chat `
  -ContentType "application/json" `
  -Body '{"message":""}'
```

## 8. Expected Output

JSON with a non-empty `reply` field.

## 9. Possible Errors

- 503 — missing API key or Gemini outage
- 422 — empty/invalid body

## 10. Assignment

Successful POST + intentional empty message returns 422.
