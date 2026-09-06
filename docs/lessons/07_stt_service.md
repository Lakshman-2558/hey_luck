# Lesson 7 — Speech-to-Text Service

## 1. Objective

Capture microphone audio and convert it to text using SpeechRecognition’s online Google backend.

## 2. Theory

**STT** turns sound waves into strings the LLM can understand.

| Approach | Pros | Cons |
|----------|------|------|
| SpeechRecognition + Google Web Speech | Light RAM, easy | Needs internet; free endpoint limits |
| Whisper local | Offline, strong accuracy | Heavy on 8 GB RAM |

We wrap STT in `STTService` so Phase 5+ can swap engines without GUI rewrites.

## 3. Architecture

```
Microphone → PyAudio → SpeechRecognition → recognize_google → text
```

## 7. Testing

```powershell
python -c "from frontend.services.stt_service import STTService; print(STTService().listen_once())"
```

(Speak after “Listening...”)

## 9. Possible Errors

- No default mic / Windows microphone privacy off
- PyAudio not installed
- `UnknownValueError` → speak clearer / reduce noise
- `RequestError` → no internet

## 10. Assignment

Print a transcript of a short spoken sentence.
