"""Benchmark Marvel Super Heroes (PS1) Arcade battle load time & 60 FPS (2 MB & 8 MB)."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np

_TOOLS_DIR = str(Path(__file__).resolve().parent)
if _TOOLS_DIR not in sys.path:
    sys.path.insert(0, _TOOLS_DIR)

import paths
from pepa.emu.libretro import Emu


def run_bench(cue: str, tag: str, core: str = "mednafen_psx", ram8: bool = False) -> dict:
    out_dir = paths.WORK / "emu"
    out_dir.mkdir(parents=True, exist_ok=True)
    e = Emu(core=core, ram8=ram8, log=False)
    try:
        e.load(cue)
        # Skip Capcom logo + opening FMV + opening demo -> Title -> Mode Select -> Arcade -> Char Select
        e.step(600)
        for _ in range(10):
            e.tap("start", 8, 90)
        f_pick = None
        for k in range(30):
            if e.u32(0x80078E08) != 0 and e.u32(0x80078E0C) != 0:
                break
            e.tap("cross", 8, 60)
            if f_pick is None and k == 2:
                f_pick = e.frames

        for _ in range(1500):
            e.step(1)
            if e.u32(0x80078E08) != 0 and e.u32(0x80078E0C) != 0:
                break

        s1, s2 = e.u32(0x80078E08), e.u32(0x80078E0C)
        m1 = e.ram(s1, 4) if s1 else None
        m2 = e.ram(s2, 4) if s2 else None
        f_sec3 = e.frames

        load_end = None
        for s in range(600):
            e.step(1)
            if s % 5 == 0:
                im = np.array(e.image())
                if (im.sum(axis=2) > 30).mean() > 0.30:
                    load_end = e.frames
                    break

        e.step(150)
        e.image().save(out_dir / f"{tag}_start.png")

        # 300 frames of active combat
        btns = ["right+square", "right+triangle", "circle", "up+right+cross", "left+square", "down+circle"]
        prev = np.array(e.image())
        changed = 0
        for f in range(300):
            b1 = btns[(f // 12) % len(btns)] if (f % 12) < 5 else ""
            e.step(1, b1)
            cur = np.array(e.image())
            if not np.array_equal(cur, prev):
                changed += 1
                prev = cur

        s1_after, s2_after = e.u32(0x80078E08), e.u32(0x80078E0C)
        m1_after = e.ram(s1_after, 4) if s1_after else None
        m2_after = e.ram(s2_after, 4) if s2_after else None

        shot = out_dir / f"{tag}_combat.png"
        e.image().save(shot)
        fps = changed * 60.0 / 300.0
        print(
            f"[{tag}] MSH Arcade ({core}, ram8={ram8}): f_sec3={f_sec3} load_end={load_end} | "
            f"sec3=({hex(s1_after)} {m1_after}, {hex(s2_after)} {m2_after}) | "
            f"unique={changed}/300 ({fps:.2f} fps) | shot={shot}"
        )
        return dict(
            tag=tag, core=core, ram8=ram8, f_sec3=f_sec3, load_end=load_end,
            s1=s1_after, s2=s2_after, m1=m1_after, m2=m2_after,
            unique=changed, fps=fps, shot=str(shot),
        )
    finally:
        e.close()


def main(argv=None):
    ap = argparse.ArgumentParser(description="Benchmark MSH PS1 battle load & FPS")
    ap.add_argument("cue", nargs="?", default=str(paths.OUT_CUE))
    ap.add_argument("tag", nargs="?", default="msh")
    ap.add_argument("--core", default="mednafen_psx")
    ap.add_argument("--ram8", action="store_true")
    a = ap.parse_args(argv)
    run_bench(a.cue, a.tag, core=a.core, ram8=a.ram8)


if __name__ == "__main__":
    main()
