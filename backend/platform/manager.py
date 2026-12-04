"""PlatformManager: authoritative source of platform capabilities and adapter lookup."""

from __future__ import annotations

import os
import platform
import sys
import threading
from typing import Any

from backend.core.logging import get_logger
from backend.platform.base.audio import BaseAudioPlatform
from backend.platform.base.camera import BaseCameraPlatform
from backend.platform.base.input import BaseInputPlatform
from backend.platform.base.mobile import BaseMobileCapabilities
from backend.platform.base.notification import BaseNotificationPlatform
from backend.platform.base.path import BasePathPlatform
from backend.platform.base.screen import BaseScreenPlatform
from backend.platform.desktop.audio import DesktopAudioPlatform
from backend.platform.desktop.camera import DesktopCameraPlatform
from backend.platform.desktop.input import DesktopInputPlatform
from backend.platform.desktop.notification import DesktopNotificationPlatform
from backend.platform.desktop.path import DesktopPathPlatform
from backend.platform.desktop.screen import DesktopScreenPlatform
from backend.platform.mobile.bridge import MobileClientBridge
from backend.platform.mobile.capabilities import MobileCapabilities
from backend.platform.types import PlatformCapability, PlatformType

logger = get_logger(__name__)


def detect_host_platform() -> PlatformType:
    """Infers the runtime platform from environment variables or OS system."""
    env_override = os.environ.get("HEY_LUCK_PLATFORM", "").strip().lower()
    if env_override == "mobile":
        return PlatformType.MOBILE
    if env_override == "headless":
        return PlatformType.HEADLESS
    if env_override == "desktop":
        return PlatformType.DESKTOP

    # Check for Android / iOS runtime indicators (e.g. android / kivy / rubicon)
    if "ANDROID_ARGUMENT" in os.environ or "ANDROID_ROOT" in os.environ:
        return PlatformType.MOBILE

    # Standard desktop environments (Windows, Darwin/macOS, Linux with DISPLAY)
    sys_name = platform.system().lower()
    if sys_name in ("windows", "darwin"):
        return PlatformType.DESKTOP
    if sys_name == "linux":
        if "DISPLAY" in os.environ or "WAYLAND_DISPLAY" in os.environ:
            return PlatformType.DESKTOP
        return PlatformType.HEADLESS

    return PlatformType.DESKTOP


class PlatformManager:
    """Authoritative coordinator of platform capabilities, adapters, and environment state."""

    def __init__(self, platform_type: PlatformType | None = None) -> None:
        self._lock = threading.Lock()
        self._platform_type = platform_type or detect_host_platform()

        # Platform adapters
        self._audio: BaseAudioPlatform | None = None
        self._camera: BaseCameraPlatform | None = None
        self._screen: BaseScreenPlatform | None = None
        self._input: BaseInputPlatform | None = None
        self._notification: BaseNotificationPlatform | None = None
        self._path: BasePathPlatform | None = None
        self._mobile: BaseMobileCapabilities | None = None

        # Custom capability overrides (if any)
        self._capability_overrides: set[PlatformCapability] | None = None

        self._initialize_defaults()

    def _initialize_defaults(self) -> None:
        """Initializes default adapters appropriate for current platform_type."""
        if self._platform_type == PlatformType.DESKTOP:
            self._audio = DesktopAudioPlatform()
            self._camera = DesktopCameraPlatform()
            self._screen = DesktopScreenPlatform()
            self._input = DesktopInputPlatform()
            self._notification = DesktopNotificationPlatform()
            self._path = DesktopPathPlatform()
            self._mobile = None
        elif self._platform_type == PlatformType.MOBILE:
            bridge = MobileClientBridge()
            self._audio = bridge
            self._camera = bridge
            self._notification = bridge
            self._screen = None
            self._input = None
            self._path = DesktopPathPlatform()  # sandbox paths
            self._mobile = MobileCapabilities()
        else:  # HEADLESS
            self._audio = None
            self._camera = None
            self._screen = None
            self._input = None
            self._notification = None
            self._path = DesktopPathPlatform()
            self._mobile = None

    @property
    def platform_type(self) -> PlatformType:
        with self._lock:
            return self._platform_type

    def set_platform_type(self, ptype: PlatformType) -> None:
        """Switches active platform type and re-initializes appropriate adapters."""
        with self._lock:
            self._platform_type = ptype
            self._capability_overrides = None
            self._initialize_defaults()
        logger.info("PlatformManager switched to platform: %s", ptype.value)

    @property
    def capabilities(self) -> set[PlatformCapability]:
        """Returns the set of active capabilities supported by current platform and adapters."""
        with self._lock:
            if self._capability_overrides is not None:
                return set(self._capability_overrides)

            caps: set[PlatformCapability] = set()
            if self._path:
                caps.add(PlatformCapability.FILE_SYSTEM)
            if self._audio:
                caps.add(PlatformCapability.AUDIO_INPUT)
                caps.add(PlatformCapability.AUDIO_OUTPUT)
            if self._camera:
                caps.add(PlatformCapability.CAMERA)
            if self._notification:
                caps.add(PlatformCapability.NOTIFICATIONS)

            if self._platform_type == PlatformType.DESKTOP:
                if self._input:
                    caps.add(PlatformCapability.DESKTOP_INPUT)
                    caps.add(PlatformCapability.WINDOW_MANAGEMENT)
                if self._screen:
                    caps.add(PlatformCapability.DESKTOP_SCREEN)
                if platform.system() == "Windows":
                    caps.add(PlatformCapability.DESKTOP_OFFICE)
            elif self._platform_type == PlatformType.MOBILE:
                if self._mobile:
                    caps.add(PlatformCapability.MOBILE_SENSORS)
                    caps.add(PlatformCapability.MOBILE_CONTACTS)
                    caps.add(PlatformCapability.MOBILE_PERMISSIONS)

            return caps

    def has_capability(self, capability: PlatformCapability) -> bool:
        """Returns True if the capability is currently active and available."""
        return capability in self.capabilities

    def set_capability_override(self, caps: set[PlatformCapability] | None) -> None:
        """Allows test suites to explicitly inject or mock supported capabilities."""
        with self._lock:
            self._capability_overrides = set(caps) if caps is not None else None

    # --- Adapter Accessors ---
    def get_audio_platform(self) -> BaseAudioPlatform | None:
        with self._lock:
            return self._audio

    def set_audio_platform(self, adapter: BaseAudioPlatform | None) -> None:
        with self._lock:
            self._audio = adapter

    def get_camera_platform(self) -> BaseCameraPlatform | None:
        with self._lock:
            return self._camera

    def set_camera_platform(self, adapter: BaseCameraPlatform | None) -> None:
        with self._lock:
            self._camera = adapter

    def get_screen_platform(self) -> BaseScreenPlatform | None:
        with self._lock:
            return self._screen

    def set_screen_platform(self, adapter: BaseScreenPlatform | None) -> None:
        with self._lock:
            self._screen = adapter

    def get_input_platform(self) -> BaseInputPlatform | None:
        with self._lock:
            return self._input

    def set_input_platform(self, adapter: BaseInputPlatform | None) -> None:
        with self._lock:
            self._input = adapter

    def get_notification_platform(self) -> BaseNotificationPlatform | None:
        with self._lock:
            return self._notification

    def set_notification_platform(self, adapter: BaseNotificationPlatform | None) -> None:
        with self._lock:
            self._notification = adapter

    def get_path_platform(self) -> BasePathPlatform:
        with self._lock:
            if not self._path:
                self._path = DesktopPathPlatform()
            return self._path

    def set_path_platform(self, adapter: BasePathPlatform) -> None:
        with self._lock:
            self._path = adapter

    def get_mobile_capabilities(self) -> BaseMobileCapabilities | None:
        with self._lock:
            return self._mobile

    def set_mobile_capabilities(self, adapter: BaseMobileCapabilities | None) -> None:
        with self._lock:
            self._mobile = adapter


# Singleton management
_global_platform_manager: PlatformManager | None = None
_manager_lock = threading.Lock()


def get_platform_manager() -> PlatformManager:
    """Returns the global PlatformManager singleton instance."""
    global _global_platform_manager
    if _global_platform_manager is None:
        with _manager_lock:
            if _global_platform_manager is None:
                _global_platform_manager = PlatformManager()
    return _global_platform_manager


def reset_platform_manager(instance: PlatformManager | None = None) -> None:
    """Resets the global PlatformManager singleton (for tests and isolation)."""
    global _global_platform_manager
    with _manager_lock:
        _global_platform_manager = instance
