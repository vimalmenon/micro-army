#!/usr/bin/env python3
"""Repository-level CLI wrapper for the Hestia QA sweeper (COM-72)."""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
HESTIA_SRC = REPO_ROOT / "services" / "hestia" / "src"
sys.path[:0] = [str(HESTIA_SRC), str(REPO_ROOT)]

from qa_sweeper import main  # noqa: E402


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
