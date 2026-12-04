"""Unit tests for MobileClientBridge and MobileCapabilities."""

import io
from PIL import Image
import pytest

from backend.platform.mobile.bridge import MobileClientBridge
from backend.platform.mobile.capabilities import MobileCapabilities
from backend.platform.types import Contact, DeviceInfo, Geolocation, MobilePermission, PlatformType
from backend.security import PrivacyMode, get_security_manager, reset_security_manager


@pytest.fixture(autouse=True)
def reset_security():
    reset_security_manager()
    yield
    reset_security_manager()


class TestMobileBridge:
    def test_mobile_bridge_audio_ingest(self):
        bridge = MobileClientBridge()
        received = []
        bridge.start_recording(lambda c: received.append(c))

        chunk = b"mock_pcm_audio_data"
        success = bridge.ingest_audio_chunk(chunk)
        assert success is True
        assert received == [chunk]

    def test_mobile_bridge_audio_blackout_rejection(self):
        bridge = MobileClientBridge()
        received = []
        bridge.start_recording(lambda c: received.append(c))

        sec = get_security_manager()
        sec.set_privacy_mode(PrivacyMode.BLACKOUT)

        success = bridge.ingest_audio_chunk(b"secret_audio")
        assert success is False
        assert len(received) == 0

    def test_mobile_bridge_audio_oversized_rejection(self):
        bridge = MobileClientBridge()
        bridge.start_recording(lambda c: None)

        oversized = b"x" * (MobileClientBridge.MAX_AUDIO_CHUNK_BYTES + 10)
        assert bridge.ingest_audio_chunk(oversized) is False

    def test_mobile_bridge_camera_frame_ingest(self):
        bridge = MobileClientBridge()
        bridge.start()

        img = Image.new("RGB", (32, 32), color="green")
        buf = io.BytesIO()
        img.save(buf, format="JPEG")
        frame_bytes = buf.getvalue()

        success = bridge.ingest_camera_frame(frame_bytes)
        assert success is True

        captured_img = bridge.capture_frame()
        assert captured_img is not None
        assert captured_img.size == (32, 32)
        assert bridge.capture_jpeg_bytes() == frame_bytes

    def test_mobile_bridge_camera_blackout_rejection(self):
        bridge = MobileClientBridge()
        bridge.start()

        sec = get_security_manager()
        sec.set_privacy_mode(PrivacyMode.BLACKOUT)

        img = Image.new("RGB", (32, 32), color="green")
        buf = io.BytesIO()
        img.save(buf, format="JPEG")

        # Ingestion rejected
        assert bridge.ingest_camera_frame(buf.getvalue()) is False
        # Capture in blackout returns None
        assert bridge.capture_frame() is None

    def test_mobile_bridge_notification_sink(self):
        bridge = MobileClientBridge()
        pushed = []
        bridge.set_notification_sink(lambda t, m: pushed.append((t, m)))

        res = bridge.show_notification("Alert", "Meeting at 2pm")
        assert res is True
        assert pushed == [("Alert", "Meeting at 2pm")]


class TestMobileCapabilities:
    def test_device_info_update(self):
        caps = MobileCapabilities()
        dev = DeviceInfo(platform_type=PlatformType.MOBILE, os_name="iOS", battery_level=0.92)
        caps.update_device_info(dev)

        read_back = caps.get_device_info()
        assert read_back.os_name == "iOS"
        assert read_back.battery_level == 0.92

    def test_location_updates_and_blackout(self):
        caps = MobileCapabilities()
        loc = Geolocation(latitude=40.7128, longitude=-74.0060, accuracy_meters=10.0)
        caps.update_location(loc)

        retrieved = caps.get_location()
        assert retrieved is not None
        assert retrieved.latitude == 40.7128

        sec = get_security_manager()
        sec.set_privacy_mode(PrivacyMode.BLACKOUT)

        # In blackout, get_location returns None
        assert caps.get_location() is None

    def test_contacts_search_and_blackout(self):
        caps = MobileCapabilities()
        contacts = [
            Contact(id="1", name="Bob Jones", phone_numbers=["555-1234"], emails=["bob@example.com"]),
            Contact(id="2", name="Charlie Brown", phone_numbers=["555-5678"], emails=["charlie@peanuts.com"]),
        ]
        caps.update_contacts(contacts)

        # Search by name
        res_name = caps.search_contacts("Bob")
        assert len(res_name) == 1
        assert res_name[0].name == "Bob Jones"

        # Search by email
        res_email = caps.search_contacts("peanuts")
        assert len(res_email) == 1
        assert res_email[0].name == "Charlie Brown"

        # Search in blackout returns empty
        sec = get_security_manager()
        sec.set_privacy_mode(PrivacyMode.BLACKOUT)
        assert len(caps.search_contacts("Bob")) == 0

    def test_runtime_permissions(self):
        caps = MobileCapabilities()
        assert caps.check_permission(MobilePermission.CAMERA) is False

        caps.set_permission_state(MobilePermission.CAMERA, True)
        assert caps.check_permission(MobilePermission.CAMERA) is True
