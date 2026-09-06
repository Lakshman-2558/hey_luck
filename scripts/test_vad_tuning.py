"""VAD Tuning & Speech Processing Profiler for Hey Luck (Phase 3)."""

from __future__ import annotations

import sys
from pathlib import Path

# Add project root to sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import struct
import time
from backend.voice.vad import VoiceActivityDetector


def generate_pcm_frame(rms_target: int, count: int = 480) -> bytes:
    """Generate 16-bit PCM frame with specific target RMS energy."""
    return struct.pack(f"<{count}h", *[rms_target] * count)


def profile_vad_tuning():
    print("==========================================================")
    print("VOICE ACTIVITY DETECTOR (VAD) PERFORMANCE PROFILER")
    print("==========================================================")

    vad = VoiceActivityDetector(base_threshold=300.0)

    # 1. Fan Noise / Background Hum Frame (RMS = 180)
    fan_noise = generate_pcm_frame(180)
    is_fan_speech = vad.is_speech(fan_noise)
    print(f"1. Fan Noise Hum (RMS 180): Is Speech? {is_fan_speech} (Expected: False)")

    # 2. Keyboard Click (Transient spike: 1 frame of RMS 450)
    click_frame = generate_pcm_frame(450)
    is_click_speech = vad.is_speech(click_frame)
    print(f"2. Transient Keyboard Click (1 frame RMS 450): Is Speech? {is_click_speech}")

    # 3. User Speech Frames (3 consecutive frames of RMS 500)
    speech_frame = generate_pcm_frame(500)
    speech_results = [vad.is_speech(speech_frame) for _ in range(3)]
    print(f"3. Sustained User Speech (3 frames RMS 500): Results={speech_results}")

    # 4. Speaker Leakage (AI output bleeding into mic: RMS 600 while playing)
    vad_leak = VoiceActivityDetector(base_threshold=300.0, leakage_multiplier=3.0)
    leakage_frame = generate_pcm_frame(600)
    is_leakage_speech = vad_leak.is_speech(leakage_frame, speaker_is_playing=True)
    print(f"4. Speaker Leakage (RMS 600 while playing): Is Speech? {is_leakage_speech} (Expected: False due to leakage multiplier)")

    print("\n==========================================================")


if __name__ == "__main__":
    profile_vad_tuning()
