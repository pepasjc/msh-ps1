"""Layer 1 - unit: pure synthetic tests of MSH codecs, descriptors, CDX packing, and VAB audio math.

Fast, deterministic, zero game bytes.
"""
from __future__ import annotations

import math
import struct

import numpy as np
import pytest

import build_msh
import restore_msh
import upgrade_audio
from pepa.systems.ps1 import spuadpcm


@pytest.mark.unit
def test_fast_rdelta_round_trip():
    rng = np.random.default_rng(12345)
    tiles = [
        bytes(128),                                    # all-zero tile
        bytes([0x55] * 128),                           # constant solid tile
        bytes(range(128)),                             # linear gradient
        b"\x11\x22\x33\x44\x55\x66\x77\x88" * 16,     # repeated row
        rng.integers(0, 256, size=128, dtype=np.uint8).tobytes(),  # dense random
    ]
    for tile in tiles:
        strm = restore_msh.encode_fast_rdelta(tile)
        assert strm[0] == 0
        restore_msh.verify_fast_rdelta(strm, tile)


@pytest.mark.unit
def test_sec1_descriptor_round_trip():
    # (bank, code, nx, ny, sz, attr, x, y)
    parts = [
        (0, 0x0010, 2, 2, 0x11, 0x03, -32, -48),
        (0, 0x0014, 1, 2, 0x10, 0x03, -16, -48),   # small dx/dy, same attr
        (0, 0x0020, 2, 1, 0x01, 0x05, 160, -48),   # large 16-bit dx, changed attr
        (0, 0x0022, 1, 1, 0x00, 0x05, 160, -48),   # zero dx/dy -> 16-bit escape
    ]
    sec2_ids = [10, 11, 250, 250]
    entry_ntiles = [0] * 300
    entry_ntiles[10] = 4
    entry_ntiles[11] = 2
    entry_ntiles[250] = 2
    entry_ntiles[251] = 1
    sec2_ids[-1] = 251

    desc = restore_msh.encode_ps1_sec1_desc(parts, sec2_ids, aux=0x1234)
    assert (len(desc) & 1) == 0
    s1 = bytearray(0x10) + desc
    parsed = build_msh.try_parse_s1_desc(bytes(s1), 0x10, len(entry_ntiles), entry_ntiles)
    assert parsed is not None
    next_off, aux, out_parts = parsed
    assert next_off == len(s1)
    assert aux == 0x1234
    assert len(out_parts) == len(parts)
    for (x, y, eid, sz, attr), (_, _, _, _, esz, eattr, ex, ey), eeid in zip(out_parts, parts, sec2_ids):
        assert (x, y, eid, sz, attr) == (ex, ey, eeid, esz, eattr)


@pytest.mark.unit
def test_rebuild_cdx_alignment_and_offsets():
    # Synthetic 4-section CDX with 0x20-byte header
    secs = [b"A" * 20, b"B" * 33, b"C" * 16, b"D" * 5]
    hdr = bytearray(0x20)
    struct.pack_into("<I", hdr, 0, 4)
    body = bytearray()
    cur = 0x20
    for i, s in enumerate(secs):
        struct.pack_into("<I", hdr, 4 + i * 4, cur)
        body += s + bytes((-len(s)) & 15)
        cur += len(s) + ((-len(s)) & 15)
    struct.pack_into("<I", hdr, 4 + 4 * 4, cur)
    orig = bytes(hdr) + bytes(body)

    rebuilt = build_msh.rebuild_cdx(orig, {1: b"X" * 50, 3: b"Y" * 12})
    n_sec, = struct.unpack_from("<I", rebuilt, 0)
    assert n_sec == 4
    offs = struct.unpack_from("<5I", rebuilt, 4)
    for o in offs:
        assert (o & 15) == 0
    assert rebuilt[offs[0] : offs[0] + 20] == secs[0]
    assert rebuilt[offs[1] : offs[1] + 50] == b"X" * 50
    assert rebuilt[offs[2] : offs[2] + 16] == secs[2]
    assert rebuilt[offs[3] : offs[3] + 12] == b"Y" * 12
    assert offs[4] == len(rebuilt)


@pytest.mark.unit
def test_vab_pitch_math_and_loop_detection():
    # Exact stock MSH center/shift pairs at MIDI note 60
    assert abs(upgrade_audio.ps1_rate(84, 0) - 11025.0) < 0.01
    assert abs(upgrade_audio.ps1_rate(91, 17) - 7414.97) < 0.1
    assert abs(upgrade_audio.ps1_rate(96, 20) - 5562.48) < 0.1

    # Round-trip within 0.5 cents for typical QSound target rates
    for hz in (5562.48, 7414.97, 11025.0, 12019.23, 14716.61, 16043.4):
        c, sh = upgrade_audio.rate_to_center_shift(hz)
        got = upgrade_audio.ps1_rate(c, sh)
        cents = abs(1200.0 * math.log2(got / hz))
        assert cents < 0.6, f"hz={hz} -> ({c},{sh}) -> {got} ({cents:.2f} cents)"

    # Loop detection: normal one-shot VAG vs looped VAG
    oneshot = spuadpcm.vag_body(np.zeros(56, dtype=np.int16))
    assert not upgrade_audio.is_looped_vag(oneshot)
    looped = bytearray(oneshot)
    looped[16 + 1] = 0x06  # loop start + repeat
    assert upgrade_audio.is_looped_vag(bytes(looped))


@pytest.mark.unit
def test_vab_parse_and_rebuild_round_trip():
    # Build minimal valid synthetic VAB: 1 program, 2 tones, 2 VAGs
    vh = bytearray(32 + 128 * 16 + 16 * 32 + 256 * 2)
    vag1 = spuadpcm.vag_body(np.full(56, 1000, dtype=np.int16))
    vag2 = spuadpcm.vag_body(np.full(84, -1000, dtype=np.int16))
    vb = vag1 + vag2
    struct.pack_into("<4sIIIHHHH", vh, 0, b"pBAV", 7, 0, len(vh) + len(vb), 0, 1, 2, 2)
    vh[32 + 0 * 16] = 2  # prog 0 has 2 tones
    t0 = 32 + 128 * 16
    # tone 0 -> vag 1, center=91, shift=17
    struct.pack_into("<BBBBBBBB", vh, t0, 1, 0, 127, 64, 91, 17, 0, 120)
    struct.pack_into("<H", vh, t0 + 22, 1)
    # tone 1 -> vag 2, center=84, shift=0
    struct.pack_into("<BBBBBBBB", vh, t0 + 32, 1, 0, 127, 64, 84, 0, 0, 120)
    struct.pack_into("<H", vh, t0 + 32 + 22, 2)
    vt = t0 + 16 * 32
    struct.pack_into("<H", vh, vt + 2, len(vag1) // 8)
    struct.pack_into("<H", vh, vt + 4, len(vag2) // 8)

    parsed = upgrade_audio.parse_vab(bytes(vh), vb)
    assert parsed.n_vag == 2
    assert parsed.vag_raws[1] == vag1 and parsed.vag_raws[2] == vag2

    vag1_new = spuadpcm.vag_body(np.full(112, 2000, dtype=np.int16))
    nvh, nvb = upgrade_audio.rebuild_vab(parsed, {1: vag1_new}, {t0: (83, 64)})
    reparsed = upgrade_audio.parse_vab(nvh, nvb)
    assert reparsed.vag_raws[1] == vag1_new
    assert reparsed.vag_raws[2] == vag2
    assert reparsed.vag_tones[1][0][1:] == (83, 64)
    assert struct.unpack_from("<I", nvh, 12)[0] == len(nvh) + len(nvb)


@pytest.mark.unit
def test_fast_xcorr_np_recovers_lag_and_sign():
    rng = np.random.default_rng(7)
    y = rng.normal(0, 5000, size=2000).astype(np.int16)
    x = (-y[320 : 320 + 512]).astype(np.int16)
    ncc, lag, sign = upgrade_audio.fast_xcorr_np(x, y)
    assert ncc > 0.99
    assert lag == 320
    assert sign == -1


@pytest.mark.unit
def test_dsm_subtable_round_trip():
    rng = np.random.default_rng(42)
    tiles = [bytes(128), bytes([0xAA] * 128)] + [
        rng.integers(0, 16, size=128, dtype=np.uint8).tobytes() for _ in range(32)
    ]
    model_raw, streams = restore_msh.build_dsm1_streams(tiles, K=16, passes=2)
    assert model_raw[:4] == b"DSM1"
    k_hdr, = struct.unpack_from("<H", model_raw, 10)
    assert (k_hdr & 0x8000) != 0 and (k_hdr & 0x7FFF) == 16
    restore_msh.verify_all_tile_streams(model_raw, tiles, streams, "synthetic")


@pytest.mark.unit
def test_asm_engine_caves_fit_and_symbols():
    eng = build_msh.assemble_msh_dsm()
    for name in ("main", "qb1_head", "qb1", "qb0", "buf10", "b0guard", "stock"):
        assert name in eng["caves"] and len(eng["caves"][name]) > 0
    for sym in ("buf1_fn_fast", "buf0_fn_fast", "vsync_decode_ahead", "buf1_entry_sync", "msh_buf0_flush_keep"):
        assert sym in eng["syms"], f"Missing ASM engine symbol: {sym}"
