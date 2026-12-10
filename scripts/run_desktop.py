"""Launch Hey Luck Desktop Frontend independently against the running Python Backend."""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DESKTOP_DIR = ROOT / "frontend" / "desktop"
_LOOPBACK_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _http_status(url: str, timeout: float = 1.5) -> int | None:
    try:
        with _LOOPBACK_OPENER.open(url, timeout=timeout) as resp:
            return int(resp.status)
    except urllib.error.HTTPError as exc:
        return int(exc.code)
    except Exception:
        return None


def _is_backend_healthy(base_url: str) -> bool:
    return _http_status(f"{base_url}/health") == 200


def _backend_supports_desktop(base_url: str) -> bool:
    return _http_status(f"{base_url}/desktop") == 200


def _wait_for_backend(base_url: str, timeout_sec: float = 20.0) -> bool:
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        if _is_backend_healthy(base_url):
            return True
        time.sleep(0.25)
    return False


def _find_edge_or_chrome() -> str | None:
    candidates = [
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))
        / "Microsoft/Edge/Application/msedge.exe",
        Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
        / "Microsoft/Edge/Application/msedge.exe",
        Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
        / "Google/Chrome/Application/chrome.exe",
    ]
    for path in candidates:
        if path.exists():
            return str(path)
    return shutil.which("msedge") or shutil.which("chrome")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Launch Hey Luck Desktop Frontend (independent of Python backend)"
    )
    parser.add_argument("--host", default="127.0.0.1", help="Backend host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8000, help="Backend port (default: 8000)")
    parser.add_argument(
        "--mode",
        choices=["auto", "tauri", "dev", "web"],
        default="auto",
        help="Desktop shell mode: auto (Tauri if cargo present else web app), tauri, dev, web",
    )
    parser.add_argument(
        "--start-backend",
        action="store_true",
        help="Optionally spawn an independent Python backend process if none is running.",
    )
    args = parser.parse_args(argv)

    base_url = f"http://{args.host}:{args.port}"
    has_cargo = shutil.which("cargo") is not None
    selected_mode = args.mode
    if selected_mode == "auto":
        selected_mode = "tauri" if has_cargo else "web"

    if not _is_backend_healthy(base_url):
        if args.start_backend:
            print(f"[Hey Luck] Starting independent Python backend on {base_url}...")
            creationflags = 0
            if os.name == "nt":
                creationflags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS
            subprocess.Popen(
                [
                    sys.executable,
                    str(ROOT / "scripts" / "run_backend.py"),
                    "--host",
                    args.host,
                    "--port",
                    str(args.port),
                ],
                cwd=str(ROOT),
                creationflags=creationflags,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            if not _wait_for_backend(base_url, timeout_sec=25.0):
                print("[Hey Luck] Backend failed to start within 25s.", file=sys.stderr)
                return 1
        else:
            print(
                f"[Hey Luck] Backend is not running on {base_url}; frontend will launch in Disconnected state.\n"
                f"           Start the backend independently with:\n"
                f"             .\\.venv\\Scripts\\python.exe scripts\\run_backend.py",
            )
    else:
        print(f"[Hey Luck] Connected to running Python backend on {base_url}.")
        if selected_mode == "web" and not _backend_supports_desktop(base_url):
            print(
                f"[Hey Luck] ERROR: Running backend on {base_url} returned 404 for /desktop.\n"
                f"           Restart scripts\\run_backend.py so it loads the updated desktop routes.",
                file=sys.stderr,
            )
            return 1

    if selected_mode == "tauri":
        if not has_cargo:
            print(
                "[Hey Luck] Rust/Cargo not found in PATH; install Rust or use --mode web / --mode dev.",
                file=sys.stderr,
            )
            return 1
        npm_bin = shutil.which("npm.cmd") or shutil.which("npm") or "npm"
        print("[Hey Luck] Launching Tauri 2 desktop window (backend remains independent)...")
        return subprocess.call([npm_bin, "run", "tauri", "dev"], cwd=str(DESKTOP_DIR))

    if selected_mode == "dev":
        npm_bin = shutil.which("npm.cmd") or shutil.which("npm") or "npm"
        print("[Hey Luck] Starting Vite dev server on http://127.0.0.1:5173 ...")
        vite_proc = subprocess.Popen([npm_bin, "run", "dev"], cwd=str(DESKTOP_DIR))
        time.sleep(2.0)
        browser = _find_edge_or_chrome()
        if browser:
            subprocess.Popen([browser, "--app=http://127.0.0.1:5173"])
        else:
            webbrowser.open("http://127.0.0.1:5173")
        return vite_proc.wait()

    # web mode: ensure dist exists, then open /desktop in app-mode window
    dist_index = DESKTOP_DIR / "dist" / "index.html"
    if not dist_index.exists():
        npm_bin = shutil.which("npm.cmd") or shutil.which("npm") or "npm"
        print("[Hey Luck] Building frontend/desktop bundle...")
        rc = subprocess.call([npm_bin, "run", "build"], cwd=str(DESKTOP_DIR))
        if rc != 0:
            return rc

    desktop_url = f"{base_url}/desktop"
    print(f"[Hey Luck] Opening Desktop UI at {desktop_url} (closing window will NOT stop backend)")
    browser = _find_edge_or_chrome()
    if browser:
        subprocess.Popen([browser, f"--app={desktop_url}"])
    else:
        webbrowser.open(desktop_url)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
