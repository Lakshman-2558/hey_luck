"""Text-only smoke test: POST a message to the local chat API."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from frontend.services.api_client import APIClient, APIClientError


def main() -> int:
    message = " ".join(sys.argv[1:]).strip() or "Hello Hey Luck"
    client = APIClient()
    if not client.health():
        print("FAIL: backend /health is not reachable. Start scripts/run_backend.py first.")
        return 1
    try:
        reply = client.chat(message)
    except APIClientError as exc:
        print(f"FAIL: {exc}")
        return 1
    print(f"You: {message}")
    print(f"Hey Luck: {reply}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
