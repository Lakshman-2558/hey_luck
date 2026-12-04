"""Unit tests for PlatformManager lifecycle, detection, capabilities, and swapping."""

import os
from unittest.mock import patch
import pytest

from backend.platform.manager import (
    PlatformManager,
    detect_host_platform,
    get_platform_manager,
    reset_platform_manager,
)
from backend.platform.types import PlatformCapability, PlatformType


@pytest.fixture(autouse=True)
def clean_platform_manager():
    reset_platform_manager()
    yield
    reset_platform_manager()


class TestPlatformManager:
    def test_singleton_accessor(self):
        pm1 = get_platform_manager()
        pm2 = get_platform_manager()
        assert pm1 is pm2

    def test_reset_platform_manager(self):
        pm1 = get_platform_manager()
        reset_platform_manager()
        pm2 = get_platform_manager()
        assert pm1 is not pm2

    def test_detect_host_platform_environment_override(self):
        with patch.dict(os.environ, {"HEY_LUCK_PLATFORM": "mobile"}):
            assert detect_host_platform() == PlatformType.MOBILE

        with patch.dict(os.environ, {"HEY_LUCK_PLATFORM": "headless"}):
            assert detect_host_platform() == PlatformType.HEADLESS

        with patch.dict(os.environ, {"HEY_LUCK_PLATFORM": "desktop"}):
            assert detect_host_platform() == PlatformType.DESKTOP

    def test_desktop_capabilities_exposed(self):
        pm = PlatformManager(platform_type=PlatformType.DESKTOP)
        assert pm.platform_type == PlatformType.DESKTOP
        caps = pm.capabilities
        assert PlatformCapability.DESKTOP_INPUT in caps
        assert PlatformCapability.DESKTOP_SCREEN in caps
        assert PlatformCapability.AUDIO_INPUT in caps
        assert PlatformCapability.CAMERA in caps
        assert PlatformCapability.MOBILE_SENSORS not in caps

        assert pm.has_capability(PlatformCapability.DESKTOP_INPUT) is True
        assert pm.has_capability(PlatformCapability.MOBILE_SENSORS) is False

    def test_mobile_capabilities_exposed(self):
        pm = PlatformManager(platform_type=PlatformType.MOBILE)
        assert pm.platform_type == PlatformType.MOBILE
        caps = pm.capabilities
        assert PlatformCapability.MOBILE_SENSORS in caps
        assert PlatformCapability.MOBILE_CONTACTS in caps
        assert PlatformCapability.MOBILE_PERMISSIONS in caps
        assert PlatformCapability.DESKTOP_INPUT not in caps
        assert PlatformCapability.DESKTOP_SCREEN not in caps

        assert pm.has_capability(PlatformCapability.MOBILE_SENSORS) is True
        assert pm.has_capability(PlatformCapability.DESKTOP_INPUT) is False

    def test_headless_capabilities_exposed(self):
        pm = PlatformManager(platform_type=PlatformType.HEADLESS)
        assert pm.platform_type == PlatformType.HEADLESS
        caps = pm.capabilities
        assert PlatformCapability.DESKTOP_INPUT not in caps
        assert PlatformCapability.MOBILE_SENSORS not in caps

    def test_set_platform_type_dynamic_switch(self):
        pm = PlatformManager(platform_type=PlatformType.DESKTOP)
        assert pm.has_capability(PlatformCapability.DESKTOP_INPUT) is True

        pm.set_platform_type(PlatformType.MOBILE)
        assert pm.platform_type == PlatformType.MOBILE
        assert pm.has_capability(PlatformCapability.MOBILE_SENSORS) is True
        assert pm.has_capability(PlatformCapability.DESKTOP_INPUT) is False

    def test_capability_override_for_tests(self):
        pm = PlatformManager(platform_type=PlatformType.DESKTOP)
        pm.set_capability_override({PlatformCapability.MOBILE_SENSORS})
        assert pm.capabilities == {PlatformCapability.MOBILE_SENSORS}
        assert pm.has_capability(PlatformCapability.MOBILE_SENSORS) is True
        assert pm.has_capability(PlatformCapability.DESKTOP_INPUT) is False

        # Clear override
        pm.set_capability_override(None)
        assert pm.has_capability(PlatformCapability.DESKTOP_INPUT) is True

    def test_adapter_accessors(self):
        pm = PlatformManager(platform_type=PlatformType.DESKTOP)
        assert pm.get_audio_platform() is not None
        assert pm.get_camera_platform() is not None
        assert pm.get_screen_platform() is not None
        assert pm.get_input_platform() is not None
        assert pm.get_notification_platform() is not None
        assert pm.get_path_platform() is not None
