#!/usr/bin/env python3
"""Synchronise the current official DaVinci Resolve reference manual locally.

Run with ``uv run python scripts/sync_official_manual.py``.  It accepts no
arguments and prints a machine-readable JSON result.
"""

from __future__ import annotations

import json
import sys

from freeland_davinci.resolve import Result
from freeland_davinci.services.manual import sync_official_manual


if __name__ == "__main__":
    try:
        result = Result.ok(
            sync_official_manual().to_dict(),
            "Official DaVinci Resolve reference manual synchronized locally",
        )
    except Exception as exc:
        result = Result.from_exception(exc)
    print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
    if not result.success:
        sys.exit(1)
