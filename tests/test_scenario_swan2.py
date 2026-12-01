"""Layer 3 - scenario (SwanStation 2 MB): Title -> Mode Select -> CharSel -> Match 1.

Verifies SwanStation with 2 MB RAM detects 2 MB cleanly (no 8MB RAM badge, 'DSM1' codec,
zero upper-RAM access, >= 55 FPS, clean audio).
"""
from __future__ import annotations

import numpy as np
import pytest

from pepa.emu.libretro import Emu


@pytest.mark.scenario
@pytest.mark.needs_core
def test_swanstation_2mb_arcade_flow(built, golden):
    try:
        e = Emu(core="swanstation", ram8=False, log=False)
    except (FileNotFoundError, OSError) as ex:
        pytest.skip(f"swanstation core/BIOS not ready: {ex}")
    try:
        e.load(str(built))
        for _ in range(40):
            e.tap("start", 6, 55)
            if e.u32(0x80011380) == 0x27BDFFD8 and e.u32(0x800773B4) > 30:
                break
        for _ in range(30):
            w = e.u32(0x801E0534)
            if e.u16(0x800932B4) == 0 and (w >> 26) == 3 and w != 0x0C078FF2:
                break
            e.tap("start", 8, 60)
        e.step(30)
        modesel_img = e.image()
        arr = np.array(modesel_img)
        badge_roi = arr[200:220, 248:316]
        bright_gold = int(((badge_roi[:, :, 0] > 180) & (badge_roi[:, :, 1] > 140)).sum())
        assert bright_gold == 0, f"Unexpected '8MB RAM' badge pixels in SwanStation 2 MB mode: {bright_gold}"
        golden.image("swan_2mb_modesel", modesel_img, threshold=8, max_frac=0.01)

        # Enter Arcade Mode -> CharSel -> Match 1
        e.tap("cross", 8, 10)
        for _ in range(600):
            e.step(1)
            if e.u16(0x800932B4) == 4:
                break
        assert e.u16(0x800932B4) == 4
        e.step(120)
        for _ in range(10):
            e.tap("cross", 8, 35)
            if e.u16(0x800932B4) != 4:
                break
        for _ in range(2200):
            e.step(1)
            if e.u16(0x800932B4) == 8 and e.u8(0x80091A88) >= 6:
                break
        assert e.u16(0x800932B4) == 8

        s1, s2 = e.u32(0x80078E08), e.u32(0x80078E0C)
        assert 0x80080000 <= s1 < 0x80200000 and e.ram(s1, 4) == b"DSM1"
        assert 0x80080000 <= s2 < 0x80200000 and e.ram(s2, 4) == b"DSM1"

        e.audio_sink = bytearray()
        e.step(90)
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
        pcm = np.frombuffer(bytes(e.audio_sink), dtype=np.int16)
        e.audio_sink = None
        assert changed * 60.0 / 300.0 >= 55.0
        assert float(np.sqrt(np.mean(pcm.astype(np.float64) ** 2))) >= 500.0
        assert int(np.max(np.abs(pcm))) < 32760
    finally:
        e.close()
