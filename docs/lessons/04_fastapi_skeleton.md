# Lesson 4 — FastAPI Brain Skeleton

## 1. Objective

Run a local FastAPI server with a `/health` endpoint that proves the brain process is alive.

## 2. Theory

**FastAPI** is a modern Python web framework for APIs. It uses type hints for validation and generates interactive docs at `/docs`.

**ASGI** (Asynchronous Server Gateway Interface) is how Python async web apps talk to servers. **Uvicorn** is the ASGI server that runs FastAPI.

Why FastAPI over Flask for Hey Luck?

- Built-in request validation (Pydantic)
- Automatic OpenAPI docs
- Natural fit for future async work (agents, streaming)
- Industry-standard for AI backends

## 3. Architecture

```
Browser / frontend
       │
       ▼
   Uvicorn  →  FastAPI app  →  /health → {"status":"ok"}
```

## 4. Folder Creation

- `backend/main.py`
- `backend/api/routes/health.py`
- `scripts/run_backend.py`

## 5. Implementation

```powershell
.\.venv\Scripts\Activate.ps1
python scripts\run_backend.py
```

Open http://127.0.0.1:8000/health

## 6. Code Explanation

`main.py` creates the `FastAPI` app and mounts routers. Health stays separate from chat so load balancers can probe liveness without touching Gemini.

## 7. Testing

Visit `/health` or:

```powershell
Invoke-RestMethod http://127.0.0.1:8000/health
```

## 8. Expected Output

`status` = `ok`

## 9. Possible Errors

- Port 8000 in use — change `API_PORT` in `.env`
- Module not found — run from project root via `scripts/run_backend.py`

## 10. Assignment

Confirm `/health` returns HTTP 200 before adding Gemini.
