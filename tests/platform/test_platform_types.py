"""Unit tests for platform types, capabilities, permissions, and sensor models."""

import pytest
from pydantic import ValidationError
from backend.platform.types import (
    Contact,
    DeviceInfo,
    Geolocation,
    MobilePermission,
    PlatformCapability,
    PlatformType,
)


class TestPlatformTypes:
    def test_platform_type_values(self):
        assert PlatformType.DESKTOP.value == "desktop"
        assert PlatformType.MOBILE.value == "mobile"
        assert PlatformType.HEADLESS.value == "headless"

    def test_platform_capabilities_exist(self):
        assert PlatformCapability.DESKTOP_INPUT == "desktop_input"
        assert PlatformCapability.DESKTOP_SCREEN == "desktop_screen"
        assert PlatformCapability.DESKTOP_OFFICE == "desktop_office"
        assert PlatformCapability.AUDIO_INPUT == "audio_input"
        assert PlatformCapability.CAMERA == "camera"
        assert PlatformCapability.MOBILE_SENSORS == "mobile_sensors"
        assert PlatformCapability.MOBILE_CONTACTS == "mobile_contacts"

    def test_mobile_permissions_exist(self):
        assert MobilePermission.CAMERA == "camera"
        assert MobilePermission.MICROPHONE == "microphone"
        assert MobilePermission.LOCATION == "location"
        assert MobilePermission.CONTACTS == "contacts"

    def test_device_info_validation(self):
        info = DeviceInfo(
            platform_type=PlatformType.MOBILE,
            os_name="Android",
            battery_level=0.85,
            is_charging=True,
            network_type="5g",
        )
        assert info.platform_type == PlatformType.MOBILE
        assert info.battery_level == 0.85
        assert info.is_charging is True

        # Invalid battery level > 1.0
        with pytest.raises(ValidationError):
            DeviceInfo(battery_level=1.5)

    def test_geolocation_model(self):
        geo = Geolocation(latitude=37.7749, longitude=-122.4194, accuracy_meters=5.0)
        assert geo.latitude == 37.7749
        assert geo.longitude == -122.4194
        assert geo.accuracy_meters == 5.0

    def test_contact_model(self):
        c = Contact(
            id="c1",
            name="Alice Smith",
            phone_numbers=["+1234567890"],
            emails=["alice@example.com"],
        )
        assert c.name == "Alice Smith"
        assert len(c.phone_numbers) == 1
        assert len(c.emails) == 1
