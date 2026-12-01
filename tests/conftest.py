"""Project test setup. The fixtures (dump, built, emu, golden, project) and the layers
(unit / build / scenario) come from pepa's pytest plugin: see pepa-tools docs/testing.md.

tools/ is put on sys.path so tests can import this project's tools like the scripts do.
"""
from __future__ import annotations

import sys
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[1] / "tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))
