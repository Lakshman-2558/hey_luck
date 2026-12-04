"""Diagnostic utility to display PC Wi-Fi connection info, mobile URL, QR code, and firewall help."""

from __future__ import annotations

import socket
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.core.config import get_settings
from backend.core.network import (
    format_startup_banner,
    get_all_lan_ips,
    get_firewall_setup_command,
    get_mobile_url,
    get_wifi_ip,
    render_ascii_qr,
)


def is_port_listening(host: str, port: int, timeout: float = 1.0) -> bool:
    """Checks if a TCP port is accepting connections."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(timeout)
            s.connect((host, port))
            return True
    except Exception:
        return False


def main() -> None:
    settings = get_settings()
    port = settings.hey_luck_port or settings.api_port
    wifi_ip = get_wifi_ip()
    all_ips = get_all_lan_ips()
    mobile_url = get_mobile_url("0.0.0.0", port)

    print("\n" + "=" * 66)
    print("  HEY LUCK -- WI-FI CONNECTION DIAGNOSTICS")
    print("=" * 66)
    print(f"  Primary Wi-Fi IPv4:   {wifi_ip}")
    print(f"  All Detected LAN IPs: {', '.join(all_ips)}")
    print(f"  Configured Port:      {port}")
    print(f"  Mobile Client URL:    {mobile_url}")
    print("-" * 66)

    # Ensure UTF-8 output on Windows terminals
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    # Check listening status
    local_listening = is_port_listening("127.0.0.1", port)
    wifi_listening = is_port_listening(wifi_ip, port) if wifi_ip != "127.0.0.1" else local_listening

    if wifi_listening:
        print(f"  Backend Status:       [ONLINE] LISTENING on {wifi_ip}:{port}")
        print("                        (Ready for Android phone connection!)")
    elif local_listening:
        print(f"  Backend Status:       [LOCAL ONLY] LISTENING on 127.0.0.1:{port}")
        print("                        Restart with --host 0.0.0.0 to enable phone access:")
        print(f"                        python scripts/run_backend.py --host 0.0.0.0 --port {port}")
    else:
        print(f"  Backend Status:       [OFFLINE] NOT RUNNING")
        print("                        Start the backend with:")
        print(f"                        python scripts/run_backend.py --host 0.0.0.0 --port {port}")

    print("-" * 66)
    print("  SCAN WITH ANDROID PHONE CAMERA:")
    qr = render_ascii_qr(mobile_url)
    if qr:
        print(qr)
    else:
        print(f"  Open in phone browser: {mobile_url}\n")

    print("-" * 66)
    print("  FIREWALL TROUBLESHOOTING:")
    print("  If your phone cannot load the page, allow port in Windows Firewall:")
    print(f"  {get_firewall_setup_command(port)}")
    print("=" * 66 + "\n")


if __name__ == "__main__":
    main()
