"""Persistent local device identity storage (desktop UUID & OS metadata)."""

from __future__ import annotations

import json
import os
import platform
import socket
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from backend.core.config import PROJECT_ROOT, get_settings
from backend.core.logging import get_logger

logger = get_logger(__name__)


def _default_desktop_name() -> str:
    try:
        host = socket.gethostname().strip()
        if host:
            return f"{host} (Desktop)"[:64]
    except Exception:
        pass
    return "Hey Luck Desktop"


def _default_platform_os() -> str:
    try:
        sys_name = platform.system().strip()
        rel = platform.release().strip()
        return f"{sys_name} {rel}".strip() or "Windows"
    except Exception:
        return "Windows"


def _default_capabilities() -> list[str]:
    return ["voice", "chat", "tts", "camera", "desktop_tools"]


@dataclass
class LocalDeviceIdentity:
    """Persistent identity descriptor for the local desktop client."""

    device_id: str
    device_name: str
    device_type: str = "desktop"
    platform_os: str = ""
    platform_arch: str = ""
    app_version: str = "0.2.0"
    capabilities: list[str] = field(default_factory=_default_capabilities)


def load_or_create_desktop_identity(identity_path: Path | None = None) -> LocalDeviceIdentity:
    """Load persistent desktop device UUID & metadata from disk, generating once if missing."""
    if identity_path is None:
        settings = get_settings()
        rel_or_abs = Path(settings.desktop_device_identity_path or "data/auth/desktop_device.json")
        identity_path = rel_or_abs if rel_or_abs.is_absolute() else (PROJECT_ROOT / rel_or_abs)

    if identity_path.exists():
        try:
            raw = json.loads(identity_path.read_text(encoding="utf-8"))
            parsed_uuid = str(uuid.UUID(str(raw.get("device_id") or "").strip()))
            name = str(raw.get("device_name") or "").strip() or _default_desktop_name()
            return LocalDeviceIdentity(
                device_id=parsed_uuid,
                device_name=name,
                device_type="desktop",
                platform_os=str(raw.get("platform_os") or _default_platform_os()),
                platform_arch=str(raw.get("platform_arch") or platform.machine() or ""),
                app_version=str(raw.get("app_version") or "0.2.0"),
                capabilities=list(raw.get("capabilities") or _default_capabilities()),
            )
        except Exception as exc:
            logger.warning("Regenerating corrupted desktop device identity file (%s): %s", identity_path, exc)

    identity = LocalDeviceIdentity(
        device_id=str(uuid.uuid4()),
        device_name=_default_desktop_name(),
        device_type="desktop",
        platform_os=_default_platform_os(),
        platform_arch=platform.machine() or "",
        app_version="0.2.0",
        capabilities=_default_capabilities(),
    )
    save_desktop_identity(identity, identity_path=identity_path)
    return identity


def save_desktop_identity(identity: LocalDeviceIdentity, identity_path: Path | None = None) -> None:
    """Persist updated desktop device identity metadata without altering device_id."""
    if identity_path is None:
        settings = get_settings()
        rel_or_abs = Path(settings.desktop_device_identity_path or "data/auth/desktop_device.json")
        identity_path = rel_or_abs if rel_or_abs.is_absolute() else (PROJECT_ROOT / rel_or_abs)

    payload = {
        "device_id": str(uuid.UUID(identity.device_id)),
        "device_name": identity.device_name,
        "device_type": identity.device_type,
        "platform_os": identity.platform_os,
        "platform_arch": identity.platform_arch,
        "app_version": identity.app_version,
        "capabilities": list(identity.capabilities),
    }
    try:
        identity_path.parent.mkdir(parents=True, exist_ok=True)
        identity_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        try:
            os.chmod(identity_path, 0o600)
        except OSError:
            pass
    except OSError as exc:
        logger.warning("Could not persist desktop device identity file: %s", exc)
