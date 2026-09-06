# Hey Luck

Human-like AI assistant — **Phase 1: voice conversation**.

Mic → Speech-to-Text → FastAPI + Gemini → Text-to-Speech → Speakers, with a CustomTkinter transcript.

No memory. No desktop/phone control. No vision. Those come in later phases.

## Architecture

```
CustomTkinter (frontend)
  STT + TTS + API client
           │
           ▼
FastAPI (backend)  →  Gemini
```

## Prerequisites

- Windows laptop
- Python 3.12+
- Microphone + speakers
- Gemini API key from [Google AI Studio](https://aistudio.google.com/apikey)

## Setup

```powershell
cd "d:\Hey Luck"
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
copy .env.example .env
```

Edit `.env` and set `GEMINI_API_KEY`.

If `PyAudio` fails to install on Windows, install a wheel that matches your Python version, or try:

```powershell
pip install pipwin
pipwin install pyaudio
```

## Run

**Terminal 1 — brain**

```powershell
.\.venv\Scripts\Activate.ps1
python scripts\run_backend.py
```

**Terminal 2 — face / ears / mouth**

```powershell
.\.venv\Scripts\Activate.ps1
python scripts\run_frontend.py
```

Press **Listen**, speak, and wait for the on-screen reply plus spoken audio.

Optional text-only smoke test (backend must be running):

```powershell
python scripts\smoke_chat.py "Hello Hey Luck"
```

## Project layout

| Path | Role |
|------|------|
| `backend/` | FastAPI + Gemini service |
| `frontend/` | CustomTkinter + STT/TTS/API client |
| `docs/lessons/` | Mentorship lessons 0–12 |
| `scripts/` | Process launchers |

## Lessons

Start at [`docs/lessons/00_mindset_and_roadmap.md`](docs/lessons/00_mindset_and_roadmap.md).

## Security

- Never commit `.env`
- Never log API keys
- Rotate keys if exposed

## Phase roadmap

1. Voice conversation ← **you are here**
2. Memory
3. Desktop control
4. File system
5. Internet
6. Vision
7. AI Agent
8. Phone
9. Smart home
10. Deployment
