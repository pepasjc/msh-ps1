"""Project paths. Every tool imports these instead of building its own."""
from pathlib import Path

from pepa.core import config

ROOT = Path(__file__).resolve().parents[1]
DISC = ROOT / "disc"          # original dump (not committed)
BUILD = ROOT / "build"        # patched output
WORK = ROOT / "work"          # scratch
RELEASE = ROOT / "release"
ASM = ROOT / "asm"
EX_ACH_DIR = ROOT / "common" / "ex_ach"

SYSTEM = "psx"
IMAGE_CUE = DISC / "msh.cue"
IMAGE_BIN = DISC / "msh.bin"
OUT_CUE = BUILD / "msh_restored.cue"
OUT_BIN = BUILD / "msh_restored.bin"

# Standard aliases expected by pepa testkit fixtures
IMAGE = IMAGE_CUE
OUT = OUT_CUE

CPS2_TILES_NPY = WORK / "cps2_tiles_ps1.npy"


def arcade_zip() -> Path | None:
    """Path to the user's CPS2 msh.zip ROM set, or None if unavailable."""
    cfg = config.get("MSH_ARCADE_ZIP") or config.get("ARCADE_ZIP")
    if cfg:
        p = Path(cfg)
        if p.is_file():
            return p
    local = DISC / "msh.zip"
    if local.is_file():
        return local
    return None
