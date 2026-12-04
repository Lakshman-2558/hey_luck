"""Base platform abstract interfaces."""

from backend.platform.base.audio import BaseAudioPlatform
from backend.platform.base.camera import BaseCameraPlatform
from backend.platform.base.input import BaseInputPlatform
from backend.platform.base.mobile import BaseMobileCapabilities
from backend.platform.base.notification import BaseNotificationPlatform
from backend.platform.base.path import BasePathPlatform
from backend.platform.base.screen import BaseScreenPlatform

__all__ = [
    "BaseAudioPlatform",
    "BaseCameraPlatform",
    "BaseInputPlatform",
    "BaseMobileCapabilities",
    "BaseNotificationPlatform",
    "BasePathPlatform",
    "BaseScreenPlatform",
]
