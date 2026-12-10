"""Launch the FastAPI backend with Uvicorn and Wi-Fi connection support."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

# Ensure project root is on sys.path when running as a script
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import uvicorn

from backend.core.config import get_settings
from backend.core.network import ensure_ssl_certificates, format_startup_banner, validate_ssl_certificate_pair
from backend.security import get_token_manager


class StartupConfigurationError(RuntimeError):
    """Raised when explicit backend startup requirements (such as SSL/TLS) cannot be met."""


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    settings = get_settings()
    parser = argparse.ArgumentParser(description="Run the Hey Luck FastAPI Backend")
    parser.add_argument(
        "--host",
        type=str,
        default=settings.hey_luck_host or settings.api_host,
        help="Bind socket host (e.g. 127.0.0.1 for local only, 0.0.0.0 for Wi-Fi access)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=settings.hey_luck_port or settings.api_port,
        help="Bind socket port (default: 8000)",
    )
    parser.add_argument(
        "--ssl",
        action="store_true",
        default=bool(getattr(settings, "hey_luck_ssl", False)),
        help="Enable HTTPS with SSL/TLS certificates (unlocks live camera & mic in mobile Chrome)",
    )
    return parser.parse_args(argv)


def build_uvicorn_kwargs(
    *,
    host: str,
    port: int,
    is_ssl: bool,
    certfile: str | None = None,
    keyfile: str | None = None,
) -> dict[str, object]:
    """Resolve Uvicorn startup arguments strictly without downgrading HTTPS to HTTP on failure."""
    uvicorn_kwargs: dict[str, object] = {
        "app": "backend.main:app",
        "host": host,
        "port": port,
        "reload": False,
    }
    if not is_ssl:
        return uvicorn_kwargs

    try:
        if certfile or keyfile:
            if not (certfile and keyfile):
                raise ValueError("Both ssl_certfile and ssl_keyfile must be provided when configuring custom SSL.")
            validated_cert, validated_key = validate_ssl_certificate_pair(certfile, keyfile)
        else:
            validated_cert, validated_key = ensure_ssl_certificates()
    except Exception as exc:
        raise StartupConfigurationError(
            f"HTTPS startup failed: unable to load or generate valid SSL certificates ({exc}). Refusing insecure HTTP fallback."
        ) from exc

    uvicorn_kwargs["ssl_certfile"] = validated_cert
    uvicorn_kwargs["ssl_keyfile"] = validated_key
    return uvicorn_kwargs


def main(argv: list[str] | None = None) -> None:
    # Ensure UTF-8 output on Windows terminals
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    settings = get_settings()
    args = parse_args(argv)

    host = args.host
    port = args.port
    is_ssl = bool(args.ssl)

    try:
        uvicorn_kwargs = build_uvicorn_kwargs(
            host=host,
            port=port,
            is_ssl=is_ssl,
            certfile=(getattr(settings, "ssl_certfile", "") or "").strip() or None,
            keyfile=(getattr(settings, "ssl_keyfile", "") or "").strip() or None,
        )
    except StartupConfigurationError as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        sys.exit(1)

    # Generate one-time short-lived pairing code for mobile QR onboarding
    pairing_code: str | None = None
    try:
        pairing_code, _ = get_token_manager().create_pairing_code()
    except Exception:
        pairing_code = None

    # Print Wi-Fi connection info and terminal QR code
    try:
        print(format_startup_banner(host, port, is_ssl=is_ssl, pairing_code=pairing_code))
    except Exception:
        proto = "https" if is_ssl else "http"
        print(f"Hey Luck Mobile URL: {proto}://{host}:{port}/mobile")

    uvicorn.run(**uvicorn_kwargs)


if __name__ == "__main__":
    main()
