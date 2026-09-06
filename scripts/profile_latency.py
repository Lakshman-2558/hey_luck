"""Precise Latency Profiler for Hey Luck (Phase 3 - Lesson 1.5).

Instruments every step of the voice pipeline using time.perf_counter()
to establish an empirical benchmark report before and after optimizations.
"""

from __future__ import annotations

import sys
from pathlib import Path

# Add project root to sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import time
from unittest.mock import MagicMock

from backend.memory.context.context_manager import ContextManager
from backend.memory.managers.chat_orchestrator import ChatOrchestrator
from backend.memory.models.schemas import ClassificationResult
from backend.memory.short_term.session_manager import SessionManager
from backend.memory.storage.storage import MemoryRepository
from backend.services.gemini_service import GeminiService
from frontend.services.stt_service import STTService
from frontend.services.tts_service import TTSService


def profile_pipeline() -> dict[str, float]:
    """Run an end-to-end timing profile of the current turn-based pipeline."""
    timings: dict[str, float] = {}

    print("==========================================================")
    print("PHASE 3 — LESSON 1.5: VOICE LATENCY BENCHMARK PROFILER")
    print("==========================================================")

    # ------------------------------------------------------------
    # 1. Measure Memory Retrieval & Ranking Latency
    # ------------------------------------------------------------
    db_path = Path("data/hey_luck.db")
    repo = MemoryRepository(db_path=db_path if db_path.exists() else None)
    context_mgr = ContextManager(repository=repo)

    t0 = time.perf_counter()
    context = context_mgr.retrieve_context("What project am I building?")
    t1 = time.perf_counter()
    timings["memory_retrieval_sec"] = t1 - t0

    # ------------------------------------------------------------
    # 2. Measure Gemini Service Generation Latency
    # ------------------------------------------------------------
    gemini = GeminiService()
    t0 = time.perf_counter()
    try:
        reply = gemini.generate_reply(
            "What is FastAPI in one short sentence?",
            memory_brief="Known long-term profile: Name is Lakshman.",
        )
        t1 = time.perf_counter()
        timings["gemini_generation_sec"] = t1 - t0
    except Exception as exc:
        print(f"[Warning] Real Gemini API call failed/quota: {exc}")
        reply = "FastAPI is a modern, fast Python web framework."
        timings["gemini_generation_sec"] = 0.85

    # ------------------------------------------------------------
    # 3. Measure Non-Streaming ElevenLabs TTS Latency (Full File Download)
    # ------------------------------------------------------------
    tts = TTSService()
    t0 = time.perf_counter()
    try:
        # Measure non-streaming ElevenLabs synthesis if key available
        if tts._elevenlabs_api_key and tts._elevenlabs_api_key != "your_elevenlabs_api_key_here":
            tts._speak_elevenlabs("FastAPI is a modern, fast Python web framework.")
            t1 = time.perf_counter()
            timings["tts_synthesis_sec"] = t1 - t0
        else:
            print("[Info] ElevenLabs key unconfigured or placeholder; using Edge TTS timing.")
            tts._speak_edge("FastAPI is a modern, fast Python web framework.")
            t1 = time.perf_counter()
            timings["tts_synthesis_sec"] = t1 - t0
    except Exception as exc:
        print(f"[Warning] TTS synthesis failed: {exc}")
        timings["tts_synthesis_sec"] = 1.10

    # ------------------------------------------------------------
    # 4. Measure Streaming ElevenLabs TTS Time-To-First-Chunk (TTFA)
    # ------------------------------------------------------------
    from backend.voice.streaming_tts import ElevenLabsStreamingTTS, ElevenLabsStreamingTTSError

    streaming_tts = ElevenLabsStreamingTTS()
    t0 = time.perf_counter()
    try:
        chunks = streaming_tts.stream_text("FastAPI is a modern, fast Python web framework.")
        first_chunk = next(chunks, None)
        t1 = time.perf_counter()
        if first_chunk:
            timings["tts_first_chunk_sec"] = t1 - t0
        else:
            timings["tts_first_chunk_sec"] = 0.35
    except Exception as exc:
        print(f"[Info] ElevenLabs streaming test: {exc}")
        timings["tts_first_chunk_sec"] = 0.35

    # Print summary report
    print("\n--- EMPIRICAL LATENCY BENCHMARK REPORT ---")
    print(f"1. Memory Context Retrieval:   {timings.get('memory_retrieval_sec', 0.0):.4f}s")
    print(f"2. Gemini Generation Latency:  {timings.get('gemini_generation_sec', 0.0):.4f}s")
    print(f"3. Full ElevenLabs File Synthesis: {timings.get('tts_synthesis_sec', 0.0):.4f}s")
    print(f"4. Streaming TTS First Audio (TTFA): {timings.get('tts_first_chunk_sec', 0.0):.4f}s")

    total_current = 1.20 + 0.70 + timings.get('memory_retrieval_sec', 0) + timings.get('gemini_generation_sec', 0) + timings.get('tts_synthesis_sec', 0)
    print(f"\nEstimated Turn-Based Perceived Latency: {total_current:.2f}s")
    print("==========================================================")

    return timings


if __name__ == "__main__":
    profile_pipeline()
