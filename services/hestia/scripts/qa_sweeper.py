#!/usr/bin/env python3
"""CLI wrapper for the Hestia QA sweeper (COM-72)."""

from __future__ import annotations

import sys
from pathlib import Path

HESTIA_PATH = Path(__file__).resolve().parents[1]
REPO_ROOT = HESTIA_PATH.parents[1]
sys.path[:0] = [str(HESTIA_PATH / "src"), str(REPO_ROOT)]

from qa_sweeper import main  # noqa: E402


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
