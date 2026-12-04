"""Desktop platform adapters wrapping existing Windows and OS automation libraries."""

from backend.platform.desktop.audio import DesktopAudioPlatform
from backend.platform.desktop.camera import DesktopCameraPlatform
from backend.platform.desktop.input import DesktopInputPlatform
from backend.platform.desktop.notification import DesktopNotificationPlatform
from backend.platform.desktop.path import DesktopPathPlatform
from backend.platform.desktop.screen import DesktopScreenPlatform

__all__ = [
    "DesktopAudioPlatform",
    "DesktopCameraPlatform",
    "DesktopInputPlatform",
    "DesktopNotificationPlatform",
    "DesktopPathPlatform",
    "DesktopScreenPlatform",
]
