"""Unit tests for platform, mobile, and security API routes."""

import pytest
from fastapi.testclient import TestClient

from backend.main import app
from backend.platform.manager import get_platform_manager, reset_platform_manager
from backend.platform.types import PlatformType
from backend.security import (
    PrivacyMode,
    get_security_manager,
    get_token_manager,
    reset_rate_limiter,
    reset_security_manager,
    reset_token_manager,
)


@pytest.fixture(autouse=True)
def clean_state():
    reset_platform_manager()
    reset_security_manager()
    reset_token_manager()
    reset_rate_limiter()
    yield
    reset_platform_manager()
    reset_security_manager()
    reset_token_manager()
    reset_rate_limiter()


def _auth_client() -> TestClient:
    token, _ = get_token_manager().issue_token(subject="test-platform", scope="mobile")
    return TestClient(app, headers={"Authorization": f"Bearer {token}"})


class TestPlatformRoutes:
    def test_get_platform_status(self):
        client = _auth_client()
        resp = client.get("/api/v1/platform/status")
        assert resp.status_code == 200
        data = resp.json()
        assert "platform" in data
        assert "capabilities" in data
        assert "privacy_mode" in data
        assert data["privacy_mode"] == "NORMAL"

    def test_mobile_telemetry_endpoint(self):
        pm = get_platform_manager()
        pm.set_platform_type(PlatformType.MOBILE)

        client = _auth_client()
        payload = {
            "battery_level": 0.77,
            "is_charging": False,
            "network_type": "wifi",
            "location": {
                "latitude": 34.0522,
                "longitude": -118.2437,
                "accuracy_meters": 12.5,
            },
        }
        resp = client.post("/api/v1/mobile/telemetry", json=payload)
        assert resp.status_code == 200
        assert resp.json() == {"status": "ok"}

        # Verify ingested into mobile capabilities
        mobile = pm.get_mobile_capabilities()
        assert mobile is not None
        info = mobile.get_device_info()
        assert info.battery_level == 0.77
        loc = mobile.get_location()
        assert loc is not None
        assert loc.latitude == 34.0522

    def test_mobile_contacts_endpoint(self):
        pm = get_platform_manager()
        pm.set_platform_type(PlatformType.MOBILE)

        client = _auth_client()
        payload = {
            "contacts": [
                {"id": "1", "name": "Dave Grohl", "phone_numbers": ["123-456"], "emails": ["dave@foos.com"]}
            ]
        }
        resp = client.post("/api/v1/mobile/contacts", json=payload)
        assert resp.status_code == 200
        assert resp.json() == {"status": "ok", "count": 1}

        mobile = pm.get_mobile_capabilities()
        assert mobile is not None
        search_res = mobile.search_contacts("Dave")
        assert len(search_res) == 1

    def test_security_privacy_mode_endpoint(self):
        client = _auth_client()
        resp = client.post("/api/v1/security/privacy-mode", json={"mode": "BLACKOUT"})
        assert resp.status_code == 200
        assert resp.json() == {"privacy_mode": "BLACKOUT"}

        sec = get_security_manager()
        assert sec.privacy_mode == PrivacyMode.BLACKOUT
