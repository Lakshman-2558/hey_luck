"""Frontend entry point — opens the Hey Luck desktop window."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.core.logging import setup_logging
from frontend.ui.main_window import MainWindow


def main() -> None:
    setup_logging()
    app = MainWindow()
    app.mainloop()


if __name__ == "__main__":
    main()
