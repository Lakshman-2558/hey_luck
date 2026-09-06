# Lesson 2 — Virtual Environment & Dependencies

## 1. Objective

Isolate Hey Luck’s Python packages in a virtual environment and install everything listed in `requirements.txt`.

## 2. Theory

A **virtual environment (`venv`)** is a private Python installation for one project. Without it, package versions collide across projects (“dependency hell”).

`requirements.txt` is the bill of materials: anyone (or CI) can recreate the same environment.

### Libraries (Phase 1)

| Library | Problem it solves | Why we use it | Alternatives | Pros | Cons |
|---------|-------------------|---------------|--------------|------|------|
| FastAPI | Build typed HTTP APIs fast | Our brain’s public interface | Flask, Django | Auto docs, Pydantic, async | Slightly more concepts than Flask |
| Uvicorn | Run ASGI apps | Production-grade ASGI server | Hypercorn | Fast, standard with FastAPI | Another process to run |
| pydantic-settings | Load/validate env config | Type-safe `.env` loading | python-dotenv alone | Validation + types | Extra dependency |
| google-genai | Call Gemini | Current official Google Gen AI SDK | REST via httpx; old `google-generativeai` | Maintained, modern Client API | API surface still evolving |
| httpx | HTTP from frontend | Talk to local FastAPI | requests | Modern API, timeouts | Must learn if you know requests only |
| SpeechRecognition | Mic → text | Simple online STT wrapper | Whisper, Azure STT | Easy, light on RAM | Needs internet; Google free endpoint limits |
| PyAudio | Mic access | PortAudio bindings | sounddevice | Works with SpeechRecognition | Painful on Windows sometimes |
| pyttsx3 | Text → speech offline | Zero API cost | edge-tts, ElevenLabs | Offline, free | Robotic voice |
| CustomTkinter | Modern Tk GUI | Pure Python desktop UI | PyQt, web UI | Simple, no Flutter | Not as flashy as web |

## 3. Architecture

```
System Python
     │
     ▼
  .venv/          ← isolated site-packages
     │
     ▼
requirements.txt  ← pinned-ish dependency list
```

## 4. Folder Creation

`.venv/` is created locally and gitignored — never commit it.

## 5. Implementation

```powershell
cd "d:\Hey Luck"
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
```

If `PyAudio` fails on Windows, install a matching wheel or:

```powershell
pip install pipwin
pipwin install pyaudio
```

## 6. Code Explanation

`python -m venv .venv` creates the environment. Activation prepends `.venv\Scripts` to PATH so `python` / `pip` refer to the project, not the system.

## 7. Testing

```powershell
python -c "import fastapi, customtkinter, speech_recognition, pyttsx3; print('ok')"
```

## 8. Expected Output

`ok` printed; no ImportError.

## 9. Possible Errors

- Execution policy blocks Activate.ps1 → `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`
- PyAudio build errors → use a prebuilt wheel for your Python version (3.12)

## 10. Assignment

Activate the venv and confirm `pip list` shows `fastapi` and `customtkinter`.
