"""Network discovery and Wi-Fi connection utilities for Hey Luck Mobile Client."""

from __future__ import annotations

import io
import socket
from pathlib import Path
from typing import Optional

from backend.core.config import PROJECT_ROOT, get_settings
from backend.core.logging import get_logger

logger = get_logger(__name__)


def get_wifi_ip() -> str:
    """Detects the active IPv4 address on the primary Wi-Fi / LAN interface."""
    # Method 1: Ask routing table via a UDP socket (no actual packets sent)
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(0.5)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        if ip and not ip.startswith("127."):
            return ip
    except Exception:
        pass

    # Method 2: Inspect host interfaces
    try:
        hostname = socket.gethostname()
        for ip in socket.gethostbyname_ex(hostname)[2]:
            if not ip.startswith("127.") and not ip.startswith("169.254."):
                return ip
    except Exception:
        pass

    return "127.0.0.1"


def get_all_lan_ips() -> list[str]:
    """Returns all non-loopback IPv4 addresses detected on the system."""
    ips: list[str] = []
    primary = get_wifi_ip()
    if primary != "127.0.0.1":
        ips.append(primary)

    try:
        hostname = socket.gethostname()
        for ip in socket.gethostbyname_ex(hostname)[2]:
            if ip not in ips and not ip.startswith("127.") and not ip.startswith("169.254."):
                ips.append(ip)
    except Exception:
        pass

    if not ips:
        ips.append("127.0.0.1")
    return ips


def _resolve_ssl_directory(ssl_dir: Optional[Path] = None) -> Path:
    """Resolve the certificate storage directory using Settings and PROJECT_ROOT."""
    if ssl_dir is not None:
        return Path(ssl_dir)
    settings = get_settings()
    raw_ssl_dir = (getattr(settings, "ssl_dir", "") or "").strip()
    if raw_ssl_dir:
        candidate = Path(raw_ssl_dir)
    else:
        data_dir = (getattr(settings, "data_dir", "") or "data").strip()
        candidate = Path(data_dir) / "ssl"
    return candidate if candidate.is_absolute() else (PROJECT_ROOT / candidate)


def validate_ssl_certificate_pair(cert_path: str | Path, key_path: str | Path) -> tuple[str, str]:
    """Validate that PEM cert and private key exist, load cleanly, and are not expired."""
    import datetime
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization

    cert_p = Path(cert_path)
    key_p = Path(key_path)
    if not cert_p.exists() or not cert_p.is_file():
        raise FileNotFoundError(f"SSL certificate file not found: {cert_p}")
    if not key_p.exists() or not key_p.is_file():
        raise FileNotFoundError(f"SSL private key file not found: {key_p}")

    try:
        cert = x509.load_pem_x509_certificate(cert_p.read_bytes())
    except Exception as exc:
        raise ValueError(f"Invalid SSL certificate PEM at {cert_p}: {exc}") from exc

    now = datetime.datetime.now(datetime.timezone.utc)
    if cert.not_valid_after_utc <= now:
        raise ValueError(f"SSL certificate at {cert_p} has expired.")

    try:
        serialization.load_pem_private_key(key_p.read_bytes(), password=None)
    except Exception as exc:
        raise ValueError(f"Invalid SSL private key at {key_p}: {exc}") from exc

    return str(cert_p.resolve()), str(key_p.resolve())


def ensure_ssl_certificates(
    ssl_dir: Optional[Path] = None,
    ip_addresses: Optional[list[str]] = None,
    *,
    strict_existing: bool = False,
) -> tuple[str, str]:
    """Ensure self-signed SSL/TLS certificates exist with valid SANs for localhost and Wi-Fi IPs.

    Note for mobile browsers: browsers on LAN phones will warn on self-signed local
    certificates unless trusted (Android Chrome: Advanced -> Proceed to site).
    """
    import datetime
    import ipaddress
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID

    target_dir = _resolve_ssl_directory(ssl_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    cert_path = target_dir / "cert.pem"
    key_path = target_dir / "key.pem"

    # Reuse existing certificates only if they validate cleanly
    if cert_path.exists() and key_path.exists():
        try:
            return validate_ssl_certificate_pair(cert_path, key_path)
        except Exception as exc:
            if strict_existing:
                raise RuntimeError(f"Configured SSL certificate/key pair is invalid: {exc}") from exc
            logger.warning("Existing SSL cert/key invalid (%s); regenerating local self-signed pair.", exc)
    elif strict_existing and (cert_path.exists() or key_path.exists()):
        raise RuntimeError("Incomplete SSL pair: both certificate and private key are required.")

    logger.info("Generating self-signed SSL certificate for Wi-Fi mobile access...")
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    subject = issuer = x509.Name([
        x509.NameAttribute(NameOID.COMMON_NAME, "Hey Luck Local AI"),
        x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Hey Luck"),
    ])

    san_items: list[x509.GeneralName] = [
        x509.DNSName("localhost"),
        x509.IPAddress(ipaddress.ip_address("127.0.0.1")),
    ]

    discovered_ips = set(get_all_lan_ips())
    if ip_addresses:
        discovered_ips.update(ip_addresses)

    for ip_str in discovered_ips:
        try:
            clean_ip = ip_str.strip()
            if clean_ip and not clean_ip.startswith("127."):
                san_items.append(x509.IPAddress(ipaddress.ip_address(clean_ip)))
        except Exception:
            pass

    san = x509.SubjectAlternativeName(san_items)
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(private_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=3650))
        .add_extension(san, critical=False)
        .sign(private_key, hashes.SHA256())
    )

    with open(key_path, "wb") as f:
        f.write(
            private_key.private_bytes(
                encoding=serialization.Encoding.PEM,
                format=serialization.PrivateFormat.PKCS8,
                encryption_algorithm=serialization.NoEncryption(),
            )
        )

    with open(cert_path, "wb") as f:
        f.write(cert.public_bytes(serialization.Encoding.PEM))

    logger.info("SSL certificates generated at %s and %s", cert_path, key_path)
    return validate_ssl_certificate_pair(cert_path, key_path)


def get_mobile_url(
    host: str | None = None,
    port: int | None = None,
    is_ssl: bool = False,
    pairing_code: str | None = None,
) -> str:
    """Returns the full Wi-Fi URL for the mobile web client."""
    settings = get_settings()
    configured_host = host or settings.hey_luck_host
    configured_port = port or settings.hey_luck_port

    if configured_host in ("0.0.0.0", "::"):
        connect_ip = get_wifi_ip()
    else:
        connect_ip = configured_host

    scheme = "https" if is_ssl else "http"
    base_url = f"{scheme}://{connect_ip}:{configured_port}/mobile"
    if pairing_code:
        return f"{base_url}?pair={pairing_code}"
    return base_url


def get_firewall_setup_command(port: int = 8000) -> str:
    """Returns the Windows Defender Firewall command to allow inbound TCP traffic."""
    return (
        f'netsh advfirewall firewall add rule name="Hey Luck Mobile (Port {port})" '
        f'dir=in action=allow protocol=TCP localport={port}'
    )


def render_ascii_qr(url: str) -> Optional[str]:
    """Renders a terminal QR code, safe on both UTF-8 and legacy Windows CP1252 consoles."""
    try:
        import qrcode
        import sys

        qr = qrcode.QRCode(
            version=1,
            error_correction=qrcode.constants.ERROR_CORRECT_L,
            box_size=1,
            border=2,
        )
        qr.add_data(url)
        qr.make(fit=True)

        encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
        supports_blocks = True
        try:
            "█▀▄".encode(encoding)
        except Exception:
            supports_blocks = False

        if supports_blocks:
            try:
                buf = io.StringIO()
                qr.print_ascii(out=buf, invert=True)
                return buf.getvalue()
            except Exception:
                pass

        # Pure ASCII fallback using '##' and '  ' (100% safe on CP1252, CMD, PowerShell)
        matrix = qr.get_matrix()
        lines = []
        for row in matrix:
            line = "".join("##" if cell else "  " for cell in row)
            lines.append("  " + line)
        return "\n".join(lines)
    except Exception as exc:
        logger.debug("QR code generation unavailable: %s", exc)
        return None


def format_startup_banner(
    host: str,
    port: int,
    is_ssl: bool = False,
    pairing_code: str | None = None,
) -> str:
    """Generates the startup console banner with Wi-Fi URL, QR code, and firewall guidance."""
    mobile_url = get_mobile_url(host, port, is_ssl=is_ssl, pairing_code=pairing_code)
    wifi_ip = get_wifi_ip()
    is_lan_enabled = host in ("0.0.0.0", "::") or host != "127.0.0.1"

    banner_lines = [
        "",
        "==================================================================",
        "  HEY LUCK AI ASSISTANT -- WI-FI MOBILE ACCESS",
        "==================================================================",
    ]

    banner_lines.extend([
        f"  [PC Wi-Fi IP] {wifi_ip}",
        f"  [PORT]        {port}",
        f"  [MOBILE URL]  {mobile_url}",
        f"  [PROTOCOL]    {'HTTPS (Secure - Live Camera & Mic unlocked)' if is_ssl else 'HTTP (Camera & Voice Fallbacks active)'}",
        *( [f"  [PAIR CODE]   {pairing_code} (one-time, expires shortly)"] if pairing_code else [] ),
        "",
    ])

    if is_lan_enabled:
        banner_lines.extend([
            "  [STATUS] Wi-Fi Connection: ENABLED (0.0.0.0)",
            "  1. Connect your Android phone to the SAME Wi-Fi network.",
            "  2. Open Chrome on your phone and navigate to the URL, or scan the QR code:",
            "",
        ])
    else:
        banner_lines.extend([
            f"  [STATUS] Bound to LOCALHOST (127.0.0.1:{port})",
            "  [!] To connect an Android phone over Wi-Fi, restart backend with:",
            f"      python scripts/run_backend.py --host 0.0.0.0 --port {port}" + (" --ssl" if is_ssl else ""),
            f"      (or set HEY_LUCK_HOST=0.0.0.0 in .env)",
            "",
            "  QR CODE for Wi-Fi URL (when bound to 0.0.0.0):",
        ])

    qr_art = render_ascii_qr(mobile_url)
    if qr_art:
        banner_lines.append(qr_art)
    else:
        banner_lines.append(f"     -->  {mobile_url}")
        banner_lines.append("")

    if is_ssl:
        banner_lines.extend([
            "  SSL CERTIFICATE NOTE:",
            "  When Chrome opens the https:// URL on your phone:",
            "  1. Tap 'Advanced' (or 'Details')",
            "  2. Tap 'Proceed to site (unsafe)' to accept the local self-signed certificate.",
            "  3. This completely unlocks continuous LIVE CAMERA and IN-BROWSER MICROPHONE!",
            "",
        ])
    else:
        banner_lines.extend([
            "  MOBILE CAMERA & MIC IN HTTP MODE:",
            "  - Camera: Tapping the camera icon opens your phone's native camera to snap a photo.",
            "  - Voice: Tap the chat input and use the microphone key on your phone keyboard (Gboard).",
            "  - To enable continuous live camera viewfinder and in-browser mic, launch with: --ssl",
            "",
        ])

    banner_lines.extend([
        "  FIREWALL NOTE:",
        "  If your phone cannot connect, run this command in Administrator PowerShell:",
        f"  {get_firewall_setup_command(port)}",
    ])

    banner_lines.append("==================================================================")
    banner_lines.append("")
    return "\n".join(banner_lines)
