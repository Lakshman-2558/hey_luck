# Lesson 9 — CustomTkinter Shell UI

## 1. Objective

Build the desktop window: brand title, transcript, status line, Listen / Quit.

## 2. Theory

**CustomTkinter** modernizes Tkinter with themes and nicer widgets while staying pure Python.

**Rule:** the UI must not embed Gemini SDK or SpeechRecognition calls inline in button handlers forever — it *orchestrates* services. That keeps the face swappable (later: web UI, tray app) without rewriting the brain.

## 3. Architecture

```
MainWindow
  ├── transcript (CTkTextbox)
  ├── status label
  └── Listen → starts worker thread → services
```

## 7. Testing

```powershell
python scripts\run_frontend.py
```

Window opens; Quit closes it.

## 9. Possible Errors

- DPI / scaling quirks on Windows — resize the window
- Import path errors — always launch via `scripts/run_frontend.py` from repo root

## 10. Assignment

Confirm the GUI opens and shows the Hey Luck title.
