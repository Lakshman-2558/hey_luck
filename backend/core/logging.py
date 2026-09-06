"""Central logging setup for the backend.

Structured, consistent logs make production debugging possible.
Print() debugging does not scale past a demo.
"""

import logging
import sys

from backend.core.config import get_settings


def setup_logging() -> None:
    """Configure root logger once at process start."""
    settings = get_settings()
    level = getattr(logging, settings.log_level.upper(), logging.INFO)

    logging.basicConfig(
        level=level,
        format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        handlers=[logging.StreamHandler(sys.stdout)],
        force=True,
    )


def get_logger(name: str) -> logging.Logger:
    """Return a named logger for a module."""
    return logging.getLogger(name)
