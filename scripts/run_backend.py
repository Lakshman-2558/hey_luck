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
from backend.core.network import ensure_ssl_certificates, format_startup_banner


def main() -> None:
    # Ensure UTF-8 output on Windows terminals
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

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
        default=getattr(settings, "hey_luck_ssl", False),
        help="Enable HTTPS with auto-generated self-signed SSL cert (unlocks live camera & mic in mobile Chrome)",
    )
    args = parser.parse_args()

    host = args.host
    port = args.port
    is_ssl = args.ssl

    ssl_certfile = None
    ssl_keyfile = None

    if is_ssl:
        try:
            ssl_certfile, ssl_keyfile = ensure_ssl_certificates()
        except Exception as exc:
            print(f"[!] Warning: Failed to generate SSL certificates ({exc}). Falling back to HTTP.")
            is_ssl = False

    # Print Wi-Fi connection info and terminal QR code
    try:
        print(format_startup_banner(host, port, is_ssl=is_ssl))
    except Exception as exc:
        proto = "https" if is_ssl else "http"
        print(f"Hey Luck Mobile URL: {proto}://{host}:{port}/mobile")

    uvicorn_kwargs = {
        "app": "backend.main:app",
        "host": host,
        "port": port,
        "reload": False,
    }
    if is_ssl and ssl_certfile and ssl_keyfile:
        uvicorn_kwargs["ssl_certfile"] = ssl_certfile
        uvicorn_kwargs["ssl_keyfile"] = ssl_keyfile

    uvicorn.run(**uvicorn_kwargs)


if __name__ == "__main__":
    main()
