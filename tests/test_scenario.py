"""Layer 3 - scenario (Beetle PSX 2 MB): Title -> Mode Select -> CharSel -> Match 1.

Verifies:
  - Clean boot to patched Mode Select with NO '8MB RAM' badge in 2 MB mode
  - Character Select loads cleanly
  - Match 1 loads with 'DSM1' in both fighter slots, active combat >= 55 FPS
  - Non-silent, zero-clipping, upgraded high-clarity battle audio
"""
from __future__ import annotations

import numpy as np
import pytest


def _audio_stats(raw: bytes) -> tuple[float, int, float]:
    pcm = np.frombuffer(raw, dtype=np.int16).reshape(-1, 2)
    mono = pcm.mean(axis=1).astype(np.float64)
    rms = float(np.sqrt(np.mean(mono * mono)))
    peak = int(np.max(np.abs(pcm)))
    spec = np.abs(np.fft.rfft(mono)) ** 2
    freqs = np.fft.rfftfreq(len(mono), d=1.0 / 44100.0)
    tot = float(spec[(freqs >= 200) & (freqs <= 8000)].sum())
    hi = float(spec[(freqs >= 3700) & (freqs <= 8000)].sum())
    return rms, peak, 100.0 * hi / max(1.0, tot)


@pytest.mark.scenario
def test_beetle_2mb_arcade_flow(emu, built, golden):
    emu.load(str(built))

    # Boot -> MSH.EXE loaded & VSync ticking
    for _ in range(40):
        emu.tap("start", 6, 55)
        if emu.u32(0x80011380) == 0x27BDFFD8 and emu.u32(0x800773B4) > 30:
            break
    assert emu.u32(0x8000F040) != 0, "msh_ex runtime not loaded at PSIO-safe span 0x8000F040"
    assert emu.u32(0x8000C000) == 0, "PSIO reserved kernel RAM 0x8000C000 must stay untouched"

    # Reach Mode Select (OPT.BIN patched)
    for _ in range(30):
        w = emu.u32(0x801E0534)
        if emu.u16(0x800932B4) == 0 and (w >> 26) == 3 and w != 0x0C078FF2:
            break
        emu.tap("start", 8, 60)
    emu.step(30)
    modesel_img = emu.image()
    arr = np.array(modesel_img)
    badge_roi = arr[200:220, 248:316]
    bright_gold = int(((badge_roi[:, :, 0] > 180) & (badge_roi[:, :, 1] > 140)).sum())
    assert bright_gold == 0, f"Unexpected '8MB RAM' badge pixels in Beetle 2 MB mode: {bright_gold}"
    golden.image("beetle_2mb_modesel", modesel_img, threshold=8, max_frac=0.01)

    # Enter Arcade Mode -> Character Select
    emu.tap("cross", 8, 10)
    for _ in range(600):
        emu.step(1)
        if emu.u16(0x800932B4) == 4:
            break
    assert emu.u16(0x800932B4) == 4, "Failed to reach Character Select"
    emu.step(120)

    # Pick Spider-Man -> Match 1
    for _ in range(10):
        emu.tap("cross", 8, 35)
        if emu.u16(0x800932B4) != 4:
            break
    for _ in range(2200):
        emu.step(1)
        if emu.u16(0x800932B4) == 8 and emu.u8(0x80091A88) >= 6:
            break
    assert emu.u16(0x800932B4) == 8, "Failed to enter Match 1"

    # Verify 2 MB mode uses 'DSM1' in lower 2 MB RAM (NOT 8 MB '8WAR')
    s1, s2 = emu.u32(0x80078E08), emu.u32(0x80078E0C)
    assert 0x80080000 <= s1 < 0x80200000 and emu.ram(s1, 4) == b"DSM1"
    assert 0x80080000 <= s2 < 0x80200000 and emu.ram(s2, 4) == b"DSM1"

    # Capture intro + 300 frames of live combat audio & FPS
    emu.audio_sink = bytearray()
    emu.step(90)
    btns = ["right+square", "right+triangle", "circle", "up+right+cross", "left+square", "down+circle"]
    prev = np.array(emu.image())
    changed = 0
    for f in range(300):
        b1 = btns[(f // 12) % len(btns)] if (f % 12) < 5 else ""
        emu.step(1, b1)
        cur = np.array(emu.image())
        if not np.array_equal(cur, prev):
            changed += 1
            prev = cur
    audio_raw = bytes(emu.audio_sink)
    emu.audio_sink = None

    fps = changed * 60.0 / 300.0
    assert fps >= 57.0, f"Beetle 2 MB FPS too low: {fps:.2f}"
    rms, peak, hi_pct = _audio_stats(audio_raw)
    assert rms >= 500.0, f"Battle audio silent/too quiet: rms={rms:.1f}"
    assert peak < 32760, f"Battle audio clipping: peak={peak}"
    # SPU ceiling is capped at 0x61000 so audio never collides with SO*OBJ.TXL / GAMESYS.TXL
    assert hi_pct >= 2.0, f"Expected upgraded high-frequency clarity >= 2.0%, got {hi_pct:.2f}%"

    combat_img = emu.image()
    lo, hi = combat_img.convert("L").getextrema()
    assert hi > 32, "Black screen during Beetle 2 MB combat"
