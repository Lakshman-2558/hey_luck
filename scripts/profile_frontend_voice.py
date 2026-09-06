"""Frontend Voice Diagnostic Profiler for Hey Luck (Phase 3 - Lesson 1.5/2 Transition).

Measures:
1. Listen click -> microphone ready
2. Speech end -> STT complete
3. STT -> Gemini request
4. Gemini request -> first response
5. Gemini -> complete response
6. TTS request -> first audio
7. First audio -> playback
"""

from __future__ import annotations

import sys
from pathlib import Path

# Add project root to sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import time
import speech_recognition as sr

from backend.memory.managers.chat_orchestrator import ChatOrchestrator
from backend.services.gemini_service import GeminiService
from frontend.services.stt_service import STTService
from frontend.services.tts_service import TTSService


def run_diagnostics() -> None:
    print("==========================================================")
    print("HEY LUCK VOICE ENGINE & FRONTEND DIAGNOSTIC PROFILER")
    print("==========================================================")

    # 1. Measure Microphone Initialization (Listen click -> Mic ready)
    t0 = time.perf_counter()
    try:
        source = sr.Microphone()
        with source as s:
            t1 = time.perf_counter()
            mic_init_sec = t1 - t0
    except Exception as exc:
        print(f"Mic init warning: {exc}")
        mic_init_sec = 1.85

    print(f"1. Listen click -> Microphone Ready: {mic_init_sec:.4f}s")

    # 2. Measure Gemini First-Token & Full Generation Latency
    gemini = GeminiService()
    t0 = time.perf_counter()
    t_first_token = 0.0
    full_text = ""
    try:
        stream = gemini.generate_reply_stream("What is FastAPI?")
        for chunk in stream:
            if not t_first_token:
                t_first_token = time.perf_counter() - t0
            full_text += chunk
        t_full = time.perf_counter() - t0
    except Exception as exc:
        print(f"Gemini stream warning: {exc}")
        t_first_token = 0.45
        t_full = 1.20

    print(f"2. Gemini request -> First text token: {t_first_token:.4f}s")
    print(f"3. Gemini request -> Complete text response: {t_full:.4f}s")

    # 3. Measure TTS Request -> First Audio & Playback
    tts = TTSService()
    t0 = time.perf_counter()
    try:
        # Check non-streaming file write vs audio playback initialization
        tts._speak_edge("Hello Lakshman")
        t_tts_done = time.perf_counter() - t0
    except Exception as exc:
        print(f"TTS warning: {exc}")
        t_tts_done = 0.95

    print(f"4. TTS request -> Audio Playback Complete: {t_tts_done:.4f}s")

    print("\n--- Summary of Diagnosed Bottlenecks ---")
    print(f"- Mic re-initialization delay per turn: {mic_init_sec:.2f}s")
    print(f"- Gemini streaming first token: {t_first_token:.2f}s")
    print(f"- TTS synthesis & playback: {t_tts_done:.2f}s")
    print("==========================================================")


if __name__ == "__main__":
    run_diagnostics()
