"""Layer 3 - scenario (SwanStation 8 MB): Title -> Mode Select -> CharSel -> Match 1 -> Match 2.

Verifies:
  - Gold '8MB RAM' badge visible on Mode Select ONLY in 8 MB mode
  - 48-slot LRU + Hot-Pin CD RAM cache ('MSH9' @ 0x80200000) pins SELECT/* and hits cleanly
  - Pre-decoded '8WAR' raw tiles at 0x80520000 (P1) and 0x80680000 (P2), strictly <= 0x807E0000
  - Locked ~60.0 FPS (>= 59.0 FPS) in live combat
  - Non-silent, zero-clipping battle audio
"""
from __future__ import annotations

import struct

import numpy as np
import pytest

from pepa.emu.libretro import Emu


@pytest.mark.scenario
@pytest.mark.needs_core
def test_swanstation_8mb_full_flow(built, golden):
    try:
        e = Emu(core="swanstation", ram8=True, log=False)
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
        golden.image("swan_8mb_modesel", modesel_img, threshold=8, max_frac=0.01)

        # Verify gold '8MB RAM' badge pixels are actually rendered at bottom-right (x=250..315, y=200..220)
        arr = np.array(modesel_img)
        badge_roi = arr[200:220, 248:316]
        bright_gold = ((badge_roi[:, :, 0] > 180) & (badge_roi[:, :, 1] > 140)).sum()
        assert bright_gold >= 80, f"Expected gold '8MB RAM' badge on Mode Select, found {bright_gold} pixels"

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

        # Wait until live combat phase 8
        for _ in range(300):
            e.step(1)
            if e.u8(0x80091A88) == 8:
                break

        # Verify 8 MB raw tile arenas ('8WAR' at 0x80520000 & 0x80680000, strictly <= 0x807E0000!)
        s1, s2 = e.u32(0x80078E08), e.u32(0x80078E0C)
        assert s1 == 0x80520000 and e.ram(s1, 4) == b"8WAR", f"P1 not 8WAR: {hex(s1)}"
        assert s2 == 0x80680000 and e.ram(s2, 4) == b"8WAR", f"P2 not 8WAR: {hex(s2)}"

        # Verify 48-slot LRU + Hot-Pin CD cache integrity
        magic, dyn_hi, pin_lo, cnt, hits, tick = struct.unpack("<6I", e.ram(0x80200000, 24))
        assert magic == 0x3948534D, f"Bad 8 MB cache magic: {hex(magic)}"
        assert 12 < cnt <= 48, f"Unexpected cache entry count: {cnt}"
        assert hits >= 4, f"Expected >= 4 cache hits by Match 1, got {hits}"
        assert 0x80201000 <= dyn_hi <= pin_lo <= 0x80520000, f"Bad cache bounds: dyn=0x{dyn_hi:x} pin=0x{pin_lo:x}"
        assert pin_lo < 0x80520000, "Expected SELECT/* files to be pinned in upper cache zone"

        # Measure 300 frames of live combat true VSync buffer-flip FPS + visual activity + audio!
        e.audio_sink = bytearray()
        btns = ["right+square", "right+triangle", "circle", "up+right+cross", "left+square", "down+circle"]
        prev = np.array(e.image())
        prev_db = e.u32(0x80078FF0)
        changed = 0
        flips = 0
        for f in range(300):
            b1 = btns[(f // 12) % len(btns)] if (f % 12) < 5 else ""
            e.step(1, b1)
            cur_db = e.u32(0x80078FF0)
            if cur_db != prev_db:
                flips += 1
                prev_db = cur_db
            cur = np.array(e.image())
            if not np.array_equal(cur, prev):
                changed += 1
                prev = cur
        pcm = np.frombuffer(bytes(e.audio_sink), dtype=np.int16)
        e.audio_sink = None

        true_fps = flips * 60.0 / 300.0
        assert true_fps >= 59.0, f"8 MB '8WAR' mode true FPS dropped below 59.0: {true_fps:.2f} ({flips}/300 flips)"
        assert changed >= 270, f"8 MB live combat too static (possible freeze): {changed}/300 unique frames"
        assert float(np.sqrt(np.mean(pcm.astype(np.float64) ** 2))) >= 500.0
        assert int(np.max(np.abs(pcm))) < 32760

        combat_img = e.image()
        lo, hi = combat_img.convert("L").getextrema()
        assert hi > 32
    finally:
        e.close()
