"""Advanced Voice Activity Detector (VAD) with Adaptive Noise Floor, Hysteresis & Leakage Protection.

Distinguishes genuine human speech from air puffs, fan noise, breathing,
keyboard clicks, room ambient sound, and speaker audio leakage.
"""

from __future__ import annotations

import math
import struct
from backend.core.logging import get_logger

logger = get_logger(__name__)


class VoiceActivityDetector:
    """Classifies audio frames into SPEECH vs SILENCE using Adaptive Noise Tracking and Debouncing."""

    def __init__(
        self,
        base_threshold: float = 38.0,
        leakage_multiplier: float = 3.5,  # Elevated barrier during active speaker playback prevents false self-interruption
        min_speech_frames: int = 3,      # ~90ms consecutive speech required to trigger onset
        min_silence_frames: int = 18,    # ~540ms consecutive silence required to trigger offset
    ) -> None:
        self._base_threshold = base_threshold
        self._leakage_multiplier = leakage_multiplier
        self._min_speech_frames = min_speech_frames
        self._min_silence_frames = min_silence_frames

        # Dynamic noise floor and hysteresis thresholds
        self._noise_floor = 12.0
        self._onset_threshold = max(base_threshold, self._noise_floor * 1.8 + 15.0)
        self._offset_threshold = max(base_threshold * 0.60, self._noise_floor * 1.2 + 8.0)

        # State counters for debouncing
        self._speech_counter = 0
        self._silence_counter = 0
        self._in_speech_state = False

    def reset(self) -> None:
        """Reset internal debouncing state counters."""
        self._speech_counter = 0
        self._silence_counter = 0
        self._in_speech_state = False

    @property
    def in_speech_state(self) -> bool:
        """Return True if currently in active speech state."""
        return self._in_speech_state

    @property
    def noise_floor(self) -> float:
        """Return estimated background noise floor RMS."""
        return self._noise_floor

    def compute_rms(self, pcm_frame: bytes) -> float:
        """Calculate Root Mean Square (RMS) energy for 16-bit PCM audio bytes."""
        if not pcm_frame or len(pcm_frame) % 2 != 0:
            return 0.0

        count = len(pcm_frame) // 2
        shorts = struct.unpack(f"<{count}h", pcm_frame)
        sum_squares = sum(s * s for s in shorts)
        return math.sqrt(sum_squares / count)

    def is_speech(self, pcm_frame: bytes, *, speaker_is_playing: bool = False) -> bool:
        """Process frame RMS using Adaptive Noise Tracking, Debouncing, and Speaker Leakage Suppression."""
        rms = self.compute_rms(pcm_frame)

        # 1. Update background noise floor when frame is quiet and not currently in active speech
        if not self._in_speech_state and not speaker_is_playing:
            if rms > self._noise_floor:
                self._noise_floor = 0.98 * self._noise_floor + 0.02 * min(rms, self._base_threshold * 1.5)
            else:
                self._noise_floor = 0.90 * self._noise_floor + 0.10 * rms
            
            # Adapt onset and offset thresholds relative to real ambient noise floor
            self._onset_threshold = max(self._base_threshold, self._noise_floor * 1.8 + 15.0)
            self._offset_threshold = max(self._base_threshold * 0.60, self._noise_floor * 1.2 + 8.0)

        # Dynamic leakage threshold: strongly raise barrier while AI speakers play to prevent self-interruption
        effective_onset = (
            max(self._onset_threshold * max(self._leakage_multiplier, 4.5), 1800.0)
            if speaker_is_playing
            else self._onset_threshold
        )
        effective_offset = (
            max(self._offset_threshold * max(self._leakage_multiplier, 3.5), 950.0)
            if speaker_is_playing
            else self._offset_threshold
        )

        required_speech_frames = (
            self._min_speech_frames + 5 if speaker_is_playing else self._min_speech_frames
        )

        # 2. Apply Hysteresis & Debouncing
        if not self._in_speech_state:
            # Transition from SILENCE -> SPEECH requires consecutive frames above ONSET threshold
            if rms >= effective_onset:
                self._speech_counter += 1
                self._silence_counter = 0
                if self._speech_counter >= required_speech_frames:
                    self._in_speech_state = True
                    logger.debug("VAD Onset: Entered SPEECH state (RMS=%.1f, Onset=%.1f)", rms, effective_onset)
            else:
                self._speech_counter = 0
        else:
            # Transition from SPEECH -> SILENCE requires consecutive frames below OFFSET threshold
            if rms < effective_offset:
                self._silence_counter += 1
                self._speech_counter = 0
                if self._silence_counter >= self._min_silence_frames:
                    self._in_speech_state = False
                    logger.debug("VAD Offset: Returned to SILENCE state (RMS=%.1f, Offset=%.1f)", rms, effective_offset)
            else:
                self._silence_counter = 0

        return self._in_speech_state
