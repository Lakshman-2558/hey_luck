# Lesson 3 — Secrets & Configuration

## 1. Objective

Store the Gemini API key outside source code and load it through a typed settings module.

## 2. Theory

**Secrets** (API keys, tokens) must never live in Git. If they leak, attackers burn your quota or worse.

Pattern used by professional teams:

1. `.env.example` — safe template committed to Git
2. `.env` — real secrets, gitignored
3. Settings module — reads env, validates types

**Security practices**

- Rotate keys if leaked
- Prefer least privilege (API key only for Gemini, nothing else)
- Never log the raw key
- Do not paste keys into screenshots or chat logs

## 3. Architecture

```
.env  ──►  pydantic-settings (Settings)  ──►  services / routes
              │
              └── never print gemini_api_key
```

## 4. Folder Creation

- `.env.example` at repo root
- `backend/core/config.py`

## 5. Implementation

1. Copy `.env.example` → `.env`
2. Create a key at https://aistudio.google.com/apikey
3. Set `GEMINI_API_KEY=...` in `.env`

## 6. Code Explanation

`Settings` maps env vars to typed fields (`gemini_api_key`, `api_port`, …). `get_settings()` caches the object so we do not re-parse `.env` on every request.

`gemini_configured` detects missing/placeholder keys so the API can return a clear error instead of a cryptic SDK failure.

## 7. Testing

```powershell
.\.venv\Scripts\Activate.ps1
python -c "from backend.core.config import get_settings; s=get_settings(); print('configured=', s.gemini_configured); print('model=', s.gemini_model)"
```

## 8. Expected Output

`configured= True` after you set a real key (never print the key itself).

## 9. Possible Errors

- `configured= False` — `.env` missing, wrong folder, or placeholder still present
- Import errors — run from project root so `backend` is importable (`PYTHONPATH=.` or run via scripts)

## 10. Assignment

Confirm `gemini_configured` is True without ever printing the key value.
