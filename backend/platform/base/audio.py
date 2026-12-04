"""Base abstract interface for audio capture and playback."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Callable


class BaseAudioPlatform(ABC):
    """Abstract interface for audio capture and playback across platforms."""

    @abstractmethod
    def start_recording(self, on_chunk: Callable[[bytes], None]) -> None:
        """Starts capturing audio stream chunks and invokes callback with bytes."""
        pass

    @abstractmethod
    def stop_recording(self) -> None:
        """Stops capturing audio stream chunks."""
        pass

    @abstractmethod
    def is_recording(self) -> bool:
        """Returns True if audio capture is currently active."""
        pass

    @abstractmethod
    def play_audio(self, audio_data: bytes, format: str = "wav") -> None:
        """Plays back an audio buffer on the platform output device."""
        pass

    @abstractmethod
    def stop_playback(self) -> None:
        """Stops any currently playing audio."""
        pass
