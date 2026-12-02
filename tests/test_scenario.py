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


def _make_blank_mcd() -> bytes:
    mc = bytearray(128 * 1024)
    mc[0], mc[1] = ord("M"), ord("C")
    xor = 0
    for b in mc[:127]:
        xor ^= b
    mc[127] = xor
    for i in range(1, 16):
        o = i * 128
        mc[o] = 0xA0
        mc[o + 8] = 0xFF
        mc[o + 9] = 0xFF
        x = 0
        for b in mc[o : o + 127]:
            x ^= b
        mc[o + 127] = x
    mc[63 * 128 : 64 * 128] = mc[0:128]
    return bytes(mc)


def _parse_ach_block(mc: bytes) -> dict | None:
    import struct

    for i in range(1, 16):
        o = i * 128
        if mc[o] == 0x51:
            name = mc[o + 10 : o + 30].split(b"\x00", 1)[0].decode("ascii", errors="replace")
            if name == "BASLUS-00257ACH":
                blk = i * 0x2000
                sec4 = mc[blk + 0x200 : blk + 0x280]
                magic, n, ver = struct.unpack_from("<IHH", sec4, 0)
                bits = struct.unpack_from("<I", sec4, 8)[0]
                opts = list(sec4[16:21])
                stored_sum = struct.unpack_from("<I", sec4, 24)[0]
                s = 0x01234567
                for b in sec4[:24]:
                    s = ((((s << 5) | (s >> 27)) & 0xFFFFFFFF) + b) & 0xFFFFFFFF
                return {
                    "sc": mc[blk : blk + 4],
                    "sjis": mc[blk + 4 : blk + 68].split(b"\x00", 1)[0].decode("shift_jis", errors="replace"),
                    "magic": magic,
                    "n": n,
                    "ver": ver,
                    "bits": bits,
                    "opts": opts,
                    "sum_ok": s == stored_sum,
                }
    return None


@pytest.mark.scenario
def test_beetle_2mb_memcard_persistence(built, tmp_path):
    """Dedicated BASLUS-00257ACH Memory Card slot: create, async _card_write, cold-reboot reload."""
    import struct
    from pepa.emu.libretro import Emu
    from pepa.systems.ps1 import hooks_build

    syms = hooks_build.nm("work/msh_ex.elf")
    mc_dbg_va, st_va = syms["g_mc_dbg"], syms["g_st"]

    def boot_modesel(e: Emu) -> None:
        for _ in range(40):
            e.tap("start", 6, 55)
            if e.u32(0x80011380) == 0x27BDFFD8 and e.u32(0x800773B4) > 30:
                break
        for _ in range(30):
            w = e.u32(0x801E0534)
            if e.u16(0x800932B4) == 0 and (w >> 26) == 3 and w != 0x0C078FF2 and e.u32(0x8007F8E4) == 0x801E04F4:
                break
            e.tap("start", 8, 60)
        e.step(30)

    blank_mcd = tmp_path / "blank.mcd"
    saved_mcd = tmp_path / "saved.mcd"
    blank_mcd.write_bytes(_make_blank_mcd())

    # Session 1: boot with blank card -> creates BASLUS-00257ACH -> toggle FPS -> unlock in Arcade -> async save
    e = Emu(system="ps1", savedir=str(tmp_path / "s1"), log=False)
    try:
        e.load(str(built))
        e.load_card(str(blank_mcd))
        boot_modesel(e)
        port, sec, res, state, loaded, pending, tries = struct.unpack_from("<hhhBBBB", e.ram(mc_dbg_va, 12), 0)
        assert loaded == 1 and state == 1 and port == 0 and sec >= 68

        # Open EX OPTIONS -> toggle FPS METER ON -> verify async _card_write
        for _ in range(3):
            e.tap("down", 6, 10)
        e.tap("cross", 6, 20)
        for _ in range(4):
            e.tap("down", 6, 10)
        e.tap("right", 6, 30)
        _, _, res, _, _, pending, _ = struct.unpack_from("<hhhBBBB", e.ram(mc_dbg_va, 12), 0)
        assert res == 1 and pending == 0
        e.tap("start", 6, 30)

        # Enter Arcade Mode -> live combat -> unlock FIRST STRIKE -> async _card_write
        for _ in range(3):
            e.tap("up", 6, 10)
        e.tap("cross", 8, 10)
        for _ in range(600):
            e.step(1)
            if e.u16(0x800932B4) == 4:
                break
        e.step(120)
        for _ in range(10):
            e.tap("cross", 8, 35)
            if e.u16(0x800932B4) != 4:
                break
        for _ in range(2200):
            e.step(1)
            if e.u16(0x800932B4) == 8 and e.u8(0x80091A88) == 8:
                break
        btns = ["right+square", "right+triangle", "right+circle", "right+cross", "right", "up+right+square"]
        for f in range(360):
            e.step(1, btns[(f // 10) % len(btns)] if (f % 10) < 6 else "")
            if struct.unpack_from("<II", e.ram(st_va, 8), 0)[1] != 0:
                break
        e.step(160)
        bits_s1 = struct.unpack_from("<II", e.ram(st_va, 8), 0)[1]
        assert bits_s1 != 0, "Expected combat achievement unlock in Arcade Mode"
        e.save_card(str(saved_mcd))
        blk = _parse_ach_block(saved_mcd.read_bytes())
        assert blk is not None and blk["sc"] == b"SC\x11\x01"
        assert blk["sjis"] == "ＭＳＨ　ＡＣＨＩＥＶＥＭＥＮＴＳ"
        assert blk["magic"] == 0x56484341 and blk["sum_ok"] and blk["bits"] == bits_s1 and blk["opts"][4] == 1
    finally:
        e.close()

    # Session 2: cold reboot fresh emulator with saved Memory Card -> verify reload!
    e2 = Emu(system="ps1", savedir=str(tmp_path / "s2"), log=False)
    try:
        e2.load(str(built))
        e2.load_card(str(saved_mcd))
        boot_modesel(e2)
        st2 = e2.ram(st_va, 24)
        bits_s2 = struct.unpack_from("<II", st2, 0)[1]
        opts_s2 = list(st2[13:18])
        assert bits_s2 == bits_s1, f"Cold reboot lost achievements: 0x{bits_s2:x} != 0x{bits_s1:x}"
        assert opts_s2[4] == 1 and opts_s2[2] == 0, f"Cold reboot EX options mismatch: {opts_s2}"
    finally:
        e2.close()
