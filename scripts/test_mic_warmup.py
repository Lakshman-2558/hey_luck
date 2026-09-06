"""Microphone Warm-up & Initialization Profiler for Hey Luck."""

import time
import speech_recognition as sr

def test_mic_performance():
    print("--- Testing Un-warmed Microphone (Cold Start) ---")
    t0 = time.perf_counter()
    with sr.Microphone() as source:
        t1 = time.perf_counter()
        print(f"Cold Start Mic Open: {t1 - t0:.4f}s")

    print("\n--- Testing Persistent Pre-warmed Microphone ---")
    t0 = time.perf_counter()
    mic = sr.Microphone()
    # Enter once to pre-initialize PyAudio handles
    source = mic.__enter__()
    t1 = time.perf_counter()
    print(f"Pre-warm initialization time: {t1 - t0:.4f}s")

    # Measure subsequent listen trigger delay
    t_trigger_start = time.perf_counter()
    r = sr.Recognizer()
    r.pause_threshold = 0.65
    t_ready = time.perf_counter()
    print(f"Subsequent Listen Click -> Capture Ready: {t_ready - t_trigger_start:.4f}s")

    # Clean up
    mic.__exit__(None, None, None)

if __name__ == "__main__":
    test_mic_performance()
