# Lesson 10 — Wire the Full Conversation Loop

## 1. Objective

Connect Listen → STT → FastAPI chat → transcript → TTS into one round trip.

## 2. Theory

The desktop app and API are **two processes** on purpose:

1. Backend = reusable brain
2. Frontend = local hardware + UI

A worker **thread** runs STT/API/TTS so the Tk event loop does not freeze. UI updates marshal back with `after(0, ...)`.

## 3. Architecture

```
[Listen]
   ↓
STTService.listen_once()
   ↓
APIClient.chat(text) ──HTTP──► FastAPI ──► Gemini
   ↓
append transcript
   ↓
TTSService.speak(reply)
```

## 5. Implementation — run order

Terminal A:

```powershell
.\.venv\Scripts\Activate.ps1
python scripts\run_backend.py
```

Terminal B:

```powershell
.\.venv\Scripts\Activate.ps1
python scripts\run_frontend.py
```

Press **Listen**, speak, wait for reply + speech.

## 8. Expected Output

Transcript shows `You:` and `Hey Luck:` lines; speakers play the reply.

## 9. Possible Errors

- Status “Cannot reach the Hey Luck backend” → start backend first
- STT errors → mic / internet
- 503 from API → check `GEMINI_API_KEY`

## 10. Assignment

Complete one full spoken round-trip successfully.
