#!/usr/bin/env python3
"""Synchronise the current official DaVinci Resolve reference manual locally.

Run with ``uv run python scripts/sync_official_manual.py``.  It accepts no
arguments and prints a machine-readable JSON result.
"""

from __future__ import annotations

import json

from freeland_davinci.services.manual import sync_official_manual


if __name__ == "__main__":
    print(json.dumps(sync_official_manual().to_dict(), ensure_ascii=False, indent=2))
