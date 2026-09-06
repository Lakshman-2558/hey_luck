"""Lesson 3 demo: save a profile name and read it back from SQLite."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.memory.long_term import ProfileRepository


def main() -> int:
    repo = ProfileRepository()

    print("--- before ---")
    print(repo.get().model_dump())

    # Change this to your name when testing the assignment.
    saved = repo.set_display_name("Lakshman")
    print("--- after set_display_name ---")
    print(saved.model_dump())

    # Simulate "restart": new repository instance, same DB file.
    reloaded = ProfileRepository().get()
    print("--- after fresh reload ---")
    print(reloaded.model_dump())

    if reloaded.display_name != "Lakshman":
        print("FAIL: name did not persist.")
        return 1

    print("OK: long-term profile persisted across reload.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
