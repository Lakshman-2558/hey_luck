"""Voice State machine model for Hey Luck voice engine.

Represents formal, observable states of the full-duplex conversational voice engine.
"""

from enum import Enum


class VoiceState(str, Enum):
    """Explicit voice pipeline state machine."""

    IDLE = "IDLE"
    STARTING = "STARTING"
    LISTENING = "LISTENING"
    PROCESSING = "PROCESSING"
    ACTING = "ACTING"
    PERFORMING_TASK = "PERFORMING_TASK"
    SPEAKING = "SPEAKING"
    INTERRUPTED = "INTERRUPTED"
    STOPPING = "STOPPING"
    ERROR = "ERROR"
