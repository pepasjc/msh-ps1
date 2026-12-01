"""Entry point expected by `pepa check` (`built` fixture) — delegates to tools/restore_msh.py."""
from __future__ import annotations

import sys
from pathlib import Path

_TOOLS_DIR = str(Path(__file__).resolve().parent)
if _TOOLS_DIR not in sys.path:
    sys.path.insert(0, _TOOLS_DIR)

import restore_msh


def main() -> None:
    restore_msh.main()


if __name__ == "__main__":
    main()
