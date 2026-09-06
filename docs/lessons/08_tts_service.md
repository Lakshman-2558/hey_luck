# Lesson 8 — Text-to-Speech Service

## 1. Objective

Speak assistant replies through the laptop speakers using pyttsx3.

## 2. Theory

**TTS** is the mouth. pyttsx3 uses OS voices (SAPI5 on Windows) — offline and free.

Later upgrades when quality matters more than cost:

- edge-tts (neural, free-ish)
- ElevenLabs / cloud TTS (highest quality, paid)

## 3. Architecture

```
reply text → pyttsx3 engine → Speakers
```

## 7. Testing

```powershell
python -c "from frontend.services.tts_service import TTSService; TTSService().speak('Hello, I am Hey Luck.')"
```

## 9. Possible Errors

- No system voices installed
- Volume muted
- Engine init failure on some Windows setups

## 10. Assignment

Hear a fixed sentence spoken successfully.
