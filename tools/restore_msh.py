"""True 1:1 CPS2 arcade animation restoration for Marvel Super Heroes (PS1, SLUS_002.57 + MSH.EXE).

Key technical architecture:
  1. Direct 1:1 CPS2 <-> PS1 animation lookup via CPS2 0x097934 (13 x u32_be group tables)
     with exact duration parity verification across single- and multi-block animations.
     Skips grp[25] where PS1 merged separate sub-object VFX tables, keeping grp[25] on
     PL01, PL06, PL08 where it matches 1:1.
  2. Exact MSH.EXE 0x80021168 sec[0] delta parser (mask == 0x0000 is a valid 2-byte
     repeat-previous-keyframe delta) + stateful +2B s1_hw insertion (setting bit 0x2000
     when absent) and clean sec[0] offset-table rebuild + live AF01 Arcade Frames toggle.
  3. Lifted sec[1] limit to true hardware limit 0x1FFE0 (128 KB; all 4 MSH.EXE readers use
     unsigned 16-bit halfword offsets << 1), filtering the 60 compact-format CPS2 descriptors
     (sum(nx*ny) != ncells), enforcing <= 201 tiles (inside 210-tile buf1), stock_pals, and
     non-empty pixel validation.
  4. DSX (DSH1 + 4-bit LUT) + alignment-safe msh_fast_rd + stock fallback in asm/msh_dsm.S.
     Packs MAXIMUM 1:1 arcade frames inside the universal 483 KB stock RAM slot & disc sector
     span in strict priority tiers (T0 Idle/Walk/Crouch 100% for all 12/12 fighters -> T1
     Jumps/Normals -> T2 Throws/Specials/Supers -> T3 Hitstun/Knockdown/Win/Misc), spending
     ONLY leftover slack (plus free size-reducing wins) on msh_fast_rd!
"""
from __future__ import annotations

import hashlib
import json
import os
import struct
import sys
import zipfile
from pathlib import Path

import numba as nb
import numpy as np

_TOOLS_DIR = str(Path(__file__).resolve().parent)
if _TOOLS_DIR not in sys.path:
    sys.path.insert(0, _TOOLS_DIR)

import paths
import upgrade_audio
from build_msh import (
    BUILD_DIR,
    DEC_BUF0_CALLER,
    DEC_BUF0_VA,
    DEC_MAIN_VA,
    DEC_STOCK_VA,
    DISC_BIN,
    DISC_CUE,
    T_ADDR,
    assemble_msh_dsm,
    decode_stock_sec3_entries,
    rebuild_cdx,
    try_parse_s1_desc,
)
from pepa.core import config
from pepa.disc.iso import Disc
from pepa.disc.iso9660 import IsoImage, prepare_output
from pepa.engines.capcom_dsp import dsm as DSM
from pepa.engines.capcom_dsp import nsp_mid as XM
from pepa.systems.arcade import cps2gfx
from pepa.systems.ps1 import build_ex, hooks_build

CPS2_TILES_NPY = str(paths.CPS2_TILES_NPY)
CDX_SLOT_MAX = 0x78C00 - 0x400   # 493,568 B (1 KB margin inside stock 0x78c00 slot)
SEC1_MAX_BYTES = 0x1FFE0         # 131,040 B (true unsigned u16 halfword limit: 0xFFF0 * 2)
MAX_FRAME_TILES = 201            # MSH buf1 (0x800898b0, 32 KB) holds 210 tiles max; keep 9-tile margin

DSM_K = 48
DSM_PASSES = 3
FAST_RD_RESERVE = 48 * 1024     # Reserve 48 KB for combat-hot (T0+T1 first) msh_fast_rd tiles (never cuts T0!) for locked ~60 FPS on real PS1/MiSTer!

NAMES = [
    "PL00 Spider-Man", "PL01 Capt.America", "PL02 Hulk", "PL03 Iron Man",
    "PL04 Wolverine", "PL05 Psylocke", "PL06 Blackheart", "PL07 Shuma-Gorath",
    "PL08 Juggernaut", "PL09 Magneto", "PL0A Dr. Doom", "PL0B Thanos",
]
# Verified per-character CPS2 64K GFX ROM bank (0..3)
CPS2_BANKS = [2, 0, 2, 3, 3, 2, 0, 3, 2, 0, 0, 3]

# Characters whose grp[25] is a 1:1 CPS2 move group (others have PS1-merged VFX tables there)
GRP25_1TO1_CHARS = {1, 6, 8}


def group_tier(gi: int) -> int:
    """Strict restoration priority tier:
      0 = Idle, Walk Forward, Walk Back, Crouch (grp 0, 2) -> 100.0% for ALL 12/12 fighters!
      1 = Jumps, Guard, Standing/Crouching/Jumping Normals (grp 1, 3..8, 15..18)
      2 = Throws, Specials, Supers (grp 14, 19..25)
      3 = Hitstun, Knockdown, Win/Intro/Taunt, Misc (grp 9..13, 26..29)
    """
    if gi in (0, 2):
        return 0
    if gi in (1, 3, 4, 5, 6, 7, 8, 15, 16, 17, 18):
        return 1
    if gi in (14, 19, 20, 21, 22, 23, 24, 25):
        return 2
    return 3


def load_cps2_68k(zip_path=None) -> bytes:
    zp = zip_path or paths.arcade_zip()
    if not zp:
        raise FileNotFoundError(
            "CPS2 msh.zip not found: set MSH_ARCADE_ZIP in local_paths.json or place msh.zip in disc/"
        )
    with zipfile.ZipFile(zp) as zf:
        order = ["mshe.03e", "mshe.04e", "msh.05", "msh.06b", "msh.07a", "msh.08a", "msh.09a", "msh.10b"]
        raw = b"".join(zf.read(n) for n in order)
    return np.frombuffer(raw, dtype=np.uint8).reshape(-1, 2)[:, ::-1].tobytes()


def load_cps2_tiles(zip_path=None) -> np.ndarray:
    """Load cached PS1-packed CPS2 tiles, decoding from msh.zip via pepa.systems.arcade.cps2gfx if needed."""
    if os.path.isfile(CPS2_TILES_NPY):
        return np.load(CPS2_TILES_NPY)
    zp = zip_path or paths.arcade_zip()
    if not zp:
        raise FileNotFoundError(
            "CPS2 msh.zip not found: set MSH_ARCADE_ZIP in local_paths.json or place msh.zip in disc/"
        )
    with zipfile.ZipFile(zp) as zf:
        pen = cps2gfx.tiles_from_zip(zf, "msh")
    p = (pen + 1) & 15
    packed = (p[:, :, 0::2] | (p[:, :, 1::2] << 4)).reshape(-1, 128).astype(np.uint8)
    os.makedirs(os.path.dirname(CPS2_TILES_NPY), exist_ok=True)
    np.save(CPS2_TILES_NPY, packed)
    return packed


def parse_cps2_spr(D: bytes, sp: int):
    """Parse one CPS2 sprite descriptor, rejecting compact-format descriptors where sum(nx*ny) != ncells."""
    if not (0x200000 <= sp < 0x3FF000) or (sp & 1):
        return None
    bank, ncells, nm1, pos = struct.unpack_from(">HHHI", D, sp)
    nparts = nm1 + 1
    if bank > 7 or nparts == 0 or nparts > 80 or not (0x200000 <= pos < 0x3FF000):
        return None
    ty, x0, y0 = struct.unpack_from(">Hhh", D, pos)
    if ty not in (0, 2):
        return None
    parts = []
    x, y = x0, y0
    tot_cells = 0
    for i in range(nparts):
        code, sz, attr = struct.unpack_from(">HBB", D, sp + 10 + i * 4)
        nx = (sz & 0xF) + 1
        ny = (sz >> 4) + 1
        tot_cells += nx * ny
        if i > 0:
            if ty == 2:
                dx, dy = struct.unpack_from(">bb", D, pos + 6 + (i - 1) * 2)
                x += dx; y += dy
            else:
                dx, dy = struct.unpack_from(">hh", D, pos + 6 + (i - 1) * 4)
                x += dx; y += dy
        parts.append((bank, code, nx, ny, sz, attr, x, y))
    if tot_cells != ncells:
        return None  # Reject compact-format descriptors!
    return parts


def encode_ps1_sec1_desc(parts, sec2_ids: list[int], aux: int = 0) -> bytes:
    n = len(parts)
    _, _, _, _, sz0, attr0, x0, y0 = parts[0]
    out = bytearray(struct.pack("<HhhH", n, x0, y0, aux & 0xFFFF))
    prev_id = sec2_ids[0]
    prev_attr = attr0
    prev_x, prev_y = x0, y0
    out += struct.pack("<HH", prev_id, (sz0 << 8) | attr0)
    for k in range(1, n):
        _, _, _, _, sz, attr, x, y = parts[k]
        dx, dy = x - prev_x, y - prev_y
        prev_x, prev_y = x, y
        if (dx == 0 and dy == 0) or not (-128 <= dx <= 127 and -128 <= dy <= 127):
            assert (len(out) & 1) == 0, "sec[1] 16-bit dx/dy must be 2-byte aligned for MIPS lhu!"
            out += struct.pack("<BBhh", 0, 0, dx, dy)
        else:
            out += struct.pack("<bb", dx, dy)
        cur_id = sec2_ids[k]
        did = cur_id - prev_id
        prev_id = cur_id
        if -128 <= did <= 127 and did != 0:
            out += struct.pack("<b", did)
        else:
            out += struct.pack("<BH", 0, cur_id)
        if attr == prev_attr and sz != 0xFF:
            out += struct.pack("<B", sz)
        else:
            out += struct.pack("<BBB", 0xFF, attr, sz)
            prev_attr = attr
    if len(out) & 1:
        out.append(0)
    return bytes(out)


def encode_fast_rdelta(tile: bytes) -> bytes:
    """Encode 128-byte tile for msh_fast_rd (stream_len=0 + u16 LE rmask + per-changed-row bmask/lits)."""
    out = bytearray(3)
    out[0] = 0
    rmask = 0
    prev = bytes(8)
    for r in range(16):
        row = tile[r * 8 : (r + 1) * 8]
        if row != prev:
            rmask |= 1 << (15 - r)
            if not any(row):
                out.append(0)  # bmask == 0 -> all-zero row shortcut!
            else:
                bmask = 0
                lits = bytearray()
                for c in range(8):
                    if row[c] != prev[c]:
                        bmask |= 1 << (7 - c)
                        lits.append(row[c])
                out.append(bmask)
                out.extend(lits)
        prev = row
    struct.pack_into("<H", out, 1, rmask)
    return bytes(out)


def verify_fast_rdelta(strm: bytes, expected: bytes) -> None:
    assert strm[0] == 0
    rmask, = struct.unpack_from("<H", strm, 1)
    p = 3
    prev = bytearray(8)
    dec = bytearray(128)
    for r in range(16):
        if rmask & (1 << (15 - r)):
            bmask = strm[p]; p += 1
            if bmask == 0:
                prev[:] = bytes(8)
            else:
                for c in range(8):
                    if bmask & (0x80 >> c):
                        prev[c] = strm[p]; p += 1
        dec[r * 8 : (r + 1) * 8] = prev
    assert p == len(strm) and bytes(dec) == expected


@nb.njit
def dsx_ref_decode_tile(model: np.ndarray, strm: np.ndarray, runs: np.ndarray, out: np.ndarray) -> None:
    """Bit-exact reference model of asm/msh_dsm.S DSX (DSH1 + 4-bit LUT) 16x16 tile decoder."""
    tables = np.int64(model[10]) | (np.int64(model[11]) << 8)
    m1 = 12 + 18 * tables
    rb = np.full(20, 15, np.int64)

    # Initial 16-bit buffer + sentinel at bit 15
    t0 = (np.uint64(strm[0]) << np.uint64(24)) | (np.uint64(strm[1]) << np.uint64(16)) | np.uint64(0x8000)
    sp = 2
    x = 0
    L = 15
    UL = 15
    lo = 0
    o = 0
    while o < 128:
        U = rb[x]
        UR = rb[x + 1]
        c1 = np.int64(model[m1 + ((L << 8) | (U << 4) | UL)])
        # Refill if <= 11 bits before sentinel: (t0 << 12) & 0xFFFFFFFF == 0
        if ((t0 << np.uint64(12)) & np.uint64(0xFFFFFFFF)) == np.uint64(0):
            b0 = np.uint64(strm[sp])
            b1 = np.uint64(strm[sp + 1])
            sp += 2
            val = (b0 << np.uint64(9)) | (b1 << np.uint64(1)) | np.uint64(1)
            lowbit = t0 & ((~t0 + np.uint64(1)) & np.uint64(0xFFFFFFFF))
            t0 ^= lowbit
            t0 |= (val * (lowbit >> np.uint64(16))) & np.uint64(0xFFFFFFFF)
        tab = np.int64(model[m1 + 4096 + ((c1 << 4) | UR)])
        p4 = np.int64((t0 >> np.uint64(28)) & np.uint64(0xF))
        lut_e = np.int64(model[m1 - 16 * (tab + 1) + p4])
        if lut_e != 0xFF:
            clen = (lut_e >> 6) + 1
            t0 = (t0 << np.uint64(clen)) & np.uint64(0xFFFFFFFF)
            sym = lut_e & 63
        else:
            tof = np.int64(model[12 + 2 * tab]) | (np.int64(model[13 + 2 * tab]) << 8)
            k4 = np.int64(model[tof - 14])
            s4 = np.int64(model[tof - 13])
            d = p4 - k4
            sym_p = tof + s4
            cnt_p = tof - 5
            t0 = (t0 << np.uint64(4)) & np.uint64(0xFFFFFFFF)
            while True:
                bit = np.int64((t0 >> np.uint64(31)) & np.uint64(1))
                t0 = (t0 << np.uint64(1)) & np.uint64(0xFFFFFFFF)
                d = (d << 1) | bit
                c = np.int64(model[cnt_p])
                cnt_p -= 1
                if d < c:
                    sym = np.int64(model[sym_p + d])
                    break
                d -= c
                sym_p += c
        if sym < 16:
            rb[x] = sym
            L = sym
            UL = U
            if x & 1:
                out[o] = lo | (sym << 4)
                o += 1
            else:
                lo = sym
            x += 1
            if x == 16:
                x = 0
                L = 15
                UL = 15
        else:
            rlen = runs[sym - 16]
            for _ in range(rlen):
                p = rb[x]
                if x & 1:
                    out[o] = lo | (p << 4)
                    o += 1
                else:
                    lo = p
                x += 1
                if x == 16:
                    x = 0
            if x == 0:
                L = 15
                UL = 15
            else:
                L = rb[x - 1]
                UL = rb[x - 1]


@nb.njit
def dsm_sub_ref_decode(mem, src, n, model, out):
    """Exact bit-for-bit model of asm/msh_dsm.S v2 (handles BOTH K&0x8000 1-step xvm_sub AND canonical)."""
    M = 0xFFFFFFFF
    sub_off = model + (np.int64(mem[model + 8]) | (np.int64(mem[model + 9]) << 8))
    K_raw = np.int64(mem[model + 10]) | (np.int64(mem[model + 11]) << 8)
    use_sub = (K_raw & 0x8000) != 0
    W = np.int64(mem[src])
    buf = (np.int64(mem[src + 1]) << 24) | (np.int64(mem[src + 2]) << 16) | (np.int64(mem[src + 3]) << 8) | np.int64(mem[src + 4])
    src0 = src
    src += 5
    c = 16
    P = 255
    ph = 15 << 8
    o = 0
    while o < n:
        U = np.int64(out[o - W]) if o >= W else 255
        t = np.int64(mem[model + 76 + (ph | U)])
        a = model + 4172 + (t << 7) + ((buf >> 25) & 0x7E)
        e = np.int64(mem[a]) | (np.int64(mem[a + 1]) << 8)
        if (e & 0xC000) == 0xC000:
            if use_sub:
                sh = ((e >> 11) & 7) + 24
                idx = ((buf << 6) & M) >> sh
                j = (e & 0x7FF) << 2
                sa = sub_off + ((j + idx) << 1)
                e = np.int64(mem[sa]) | (np.int64(mem[sa + 1]) << 8)
            else:
                w = buf >> 20
                p = sub_off + (t << 5)
                sh = 5
                while True:
                    lim = np.int64(mem[p]) | (np.int64(mem[p + 1]) << 8)
                    if w < lim:
                        break
                    p += 4
                    sh -= 1
                adj = np.int64(mem[p + 2]) | (np.int64(mem[p + 3]) << 8)
                if adj & 0x8000:
                    adj -= 0x10000
                sa = model + adj + ((w >> sh) << 1)
                e = np.int64(mem[sa]) | (np.int64(mem[sa + 1]) << 8)
        l = e & 15
        buf = (buf << l) & M
        c -= l
        if e & 0x8000:
            if e & 0x1000:
                P = buf >> 24
                buf = (buf << 8) & M
                c -= 8
                out[o] = P
                o += 1
            else:
                ra = model + 12 + ((e >> 3) & 0x3E)
                r = np.int64(mem[ra]) | (np.int64(mem[ra + 1]) << 8)
                if e & 0x2000:
                    for _k in range(r):
                        out[o] = P
                        o += 1
                else:
                    for _k in range(r):
                        out[o] = out[o - W] if o >= W else 255
                        o += 1
                    P = np.int64(out[o - 1])
        else:
            P = (e >> 4) & 255
            out[o] = P
            o += 1
        ph = (P >> 4) << 8
        if c < 0:
            v = (np.int64(mem[src]) << 8) | np.int64(mem[src + 1])
            buf = (buf | (v << (-c))) & M
            src += 2
            c += 16
    return src - src0


def _dsm_sym_entry(sym: int, length: int) -> int:
    """Encode 16-bit DSM1 LUT/subtable entry for symbol `sym` of bit length `length`."""
    if sym < 256:
        return (sym << 4) | length
    nr = len(DSM.R)
    if sym < 256 + nr:
        return 0x8000 | ((sym - 256) << 4) | length
    if sym < 256 + 2 * nr:
        return 0xA000 | ((sym - 256 - nr) << 4) | length
    return 0x9000 | length  # ESC


def build_dsm1_streams(u_tiles: list[bytes], K: int = DSM_K, passes: int = DSM_PASSES):
    """Train a DSM1 (K=48) model with frequency-sorted Top-7 Scratchpad LUTs + 1-step xvm_sub subtables.
    Returns (model_bytes_4b_aligned, u_streams) where each stream is [u8 len][dsm_bits] or [0][fast_rd].
    Matches asm/msh_dsm.S v2 (Scratchpad Top-7 LUTs + 1-step subtable mlong + fast_rd v2)!
    """
    data = [XM.tile_ctx(t, 8) + (8,) for t in u_tiles]
    _model_raw, tmap, lens, _codes, choices, hist = DSM.build_model(data, K=K, passes=passes)

    # 1. Sort K tables by descending symbol frequency so Tables 0..6 (896 B) are the 7 hottest
    #    tables served from 1-cycle PS1 Scratchpad RAM (0x1f800000..0x1f80037f)!
    k_act = int(lens.shape[0])
    th = np.zeros((k_act, DSM.NS), np.int64)
    np.add.at(th, tmap, hist)
    order = np.argsort(-th.sum(axis=1))
    inv = np.empty(k_act, np.int32)
    inv[order] = np.arange(k_act, dtype=np.int32)
    tmap = inv[tmap]
    lens = lens[order]
    model_raw, codes = XM.make_model(tmap, lens)

    # 2. Replace canonical fallback records/lists with 4-entry-aligned 1-step xvm_sub subtables!
    sub_off = 4172 + k_act * 128
    model = bytearray(model_raw[:sub_off])
    struct.pack_into("<I", model, 0, DSM.MAGIC)
    subs: list[int] = []
    use_sub = True
    for t in range(k_act):
        # Group long codes (len 7..12) by their 6-bit prefix p
        by_pref: dict[int, list[tuple[int, int, int]]] = {}
        row_l = lens[t]
        row_c = codes[t]
        for sym in range(DSM.NS):
            l = int(row_l[sym])
            if l > 6:
                c = int(row_c[sym])
                p = c >> (l - 6)
                by_pref.setdefault(p, []).append((sym, l, c))
        for p, items in by_pref.items():
            max_l = max(it[1] for it in items)
            b = max_l - 6  # 1..6 -> (8 - b) in 2..7
            while len(subs) & 3:
                subs.append(0)
            j = len(subs)
            if (j >> 2) >= 0x800:
                use_sub = False
                break
            span = 1 << b
            subs.extend([0] * span)
            for sym, l, c in items:
                ent = _dsm_sym_entry(sym, l)
                sub_c = c & ((1 << (l - 6)) - 1)
                rep = 1 << (max_l - l)
                base = j + (sub_c << (max_l - l))
                for r in range(rep):
                    subs[base + r] = ent
            lut_val = 0xC000 | ((8 - b) << 11) | (j >> 2)
            struct.pack_into("<H", model, 4172 + (t << 7) + (p << 1), lut_val)
        if not use_sub:
            break

    if use_sub:
        struct.pack_into("<HH", model, 8, sub_off, k_act | 0x8000)
        if subs:
            model += struct.pack(f"<{len(subs)}H", *subs)
    else:
        model = bytearray(model_raw)
        struct.pack_into("<I", model, 0, DSM.MAGIC)

    if len(model) & 3:
        model += bytes(4 - (len(model) & 3))

    out_buf = np.empty(512, np.uint8)
    u_streams: list[bytes] = []
    for i in range(len(u_tiles)):
        S, c, W = data[i]
        n = int(DSM.emit(S, W, tmap[c], choices[i], DSM.R, lens, codes, out_buf))
        if 1 <= n <= 255:
            u_streams.append(bytes([n]) + out_buf[:n].tobytes())
        else:
            u_streams.append(encode_fast_rdelta(u_tiles[i]))
    return bytes(model), u_streams


def verify_all_tile_streams(model_bytes: bytes, u_tiles: list[bytes], u_streams: list[bytes], label: str) -> None:
    """Verify EVERY unique tile stream (both DSM1 subtable/canonical and msh_fast_rd) decodes bit-for-bit identical."""
    buf = bytearray(model_bytes)
    offs = []
    for strm in u_streams:
        offs.append(len(buf))
        buf += strm
    buf += b"\x00\x00\x00\x00"
    mem = np.frombuffer(buf, np.uint8)
    ver_out = np.zeros(128, np.uint8)
    for i, (tile, strm, off) in enumerate(zip(u_tiles, u_streams, offs)):
        if strm[0] == 0:
            verify_fast_rdelta(strm, tile)
        else:
            slen = strm[0]
            assert len(strm) == 1 + slen
            dsm_sub_ref_decode(mem, off + 1, 128, 0, ver_out)
            assert ver_out.tobytes() == tile, f"{label} DSM1 tile {i} round-trip mismatch!"


def parse_ps1_sec0_full(s0: bytes):
    """Exact byte-preserving parser of PS1 sec[0] matching MSH.EXE 0x80021168 & 0x80021324.

    Handles:
      - mask == 0x0000 as a valid 2-byte repeat-previous-keyframe delta
      - multi-block animations separated by (dur & 0x8000) + 4-byte footer
      - untouched header region s0[0:a0_g0] (preserving PL01/PL09 inline metadata tables)
    """
    g0, = struct.unpack_from("<H", s0, 0)
    n_grp = g0 // 2
    ps1_grps = list(struct.unpack_from(f"<{n_grp}H", s0, 0))
    uniq_g = sorted(set(g for g in ps1_grps if 0 < g < len(s0)))
    a0_g0, = struct.unpack_from("<H", s0, ps1_grps[0])

    # Collect all (gi, ai, ptr_pos, aoff) in every group table up to its 0x0000 terminator
    grp_entries: list[tuple[int, int, int, int]] = []
    ptr_positions: dict[int, int] = {}  # ptr_pos -> old_aoff
    anim_offs: set[int] = set()
    for gi, g in enumerate(ps1_grps):
        if g == 0 or g >= len(s0):
            continue
        idx = uniq_g.index(g)
        end_g = uniq_g[idx + 1] if idx + 1 < len(uniq_g) else a0_g0
        p = g
        ai = 0
        while p + 2 <= end_g:
            v, = struct.unpack_from("<H", s0, p)
            if v == 0:
                break
            if a0_g0 <= v < len(s0) and (v & 1) == 0:
                grp_entries.append((gi, ai, p, v))
                ptr_positions[p] = v
                anim_offs.add(v)
            p += 2
            ai += 1

    sorted_a = sorted(anim_offs)
    assert sorted_a[0] == a0_g0, f"min_anim 0x{sorted_a[0]:x} != a0_g0 0x{a0_g0:x}"

    # Parse every animation into exact reconstructable items!
    anims: dict[int, dict] = {}
    for idx, aoff in enumerate(sorted_a):
        end_off = sorted_a[idx + 1] if idx + 1 < len(sorted_a) else len(s0)
        assert aoff + 32 <= end_off
        kf0_raw = bytes(s0[aoff : aoff + 32])
        dur = struct.unpack_from("<H", kf0_raw, 2)[0]
        s1_hw = struct.unpack_from("<H", kf0_raw, 4)[0]

        items = [("kf0", kf0_raw)]
        kfs = [(dur, s1_hw, 0, 0)]  # (dur, s1_hw, blk_id, item_idx)
        p = aoff + 32
        blk = 0
        while p + 2 <= end_off:
            if dur & 0x8000:
                assert p + 4 <= end_off
                items.append(("footer", bytes(s0[p : p + 4])))
                p += 4
                if p >= end_off:
                    break
                if all(b == 0 for b in s0[p:end_off]):
                    items.append(("pad", bytes(s0[p:end_off])))
                    p = end_off
                    break
                blk += 1
                dur = 0
            mask, = struct.unpack_from("<H", s0, p)
            p += 2
            fields: dict[int, int] = {}
            for bit in range(15, -1, -1):
                if mask & (1 << bit):
                    val, = struct.unpack_from("<H", s0, p)
                    fields[bit] = val
                    if bit == 14:
                        dur = val
                    elif bit == 13:
                        s1_hw = val
                    p += 2
            item_idx = len(items)
            items.append(("delta", mask, fields))
            kfs.append((dur, s1_hw, blk, item_idx))
        if p < end_off:
            assert all(b == 0 for b in s0[p:end_off]), f"non-zero tail at 0x{p:x}..0x{end_off:x}"
            items.append(("pad", bytes(s0[p:end_off])))

        anims[aoff] = {"aoff": aoff, "end_off": end_off, "items": items, "kfs": kfs}

    return a0_g0, ps1_grps, grp_entries, ptr_positions, sorted_a, anims


def rebuild_sec0_with_targets(
    orig_s0: bytes,
    a0_g0: int,
    ptr_positions: dict[int, int],
    sorted_a: list[int],
    anims: dict[int, dict],
    target_hws: dict[int, list[int]],
) -> tuple[bytearray, list[tuple[int, int, int]], dict[int, int]]:
    """Rebuild sec[0] cleanly with stateful +2B s1_hw insertion (bit 0x2000) and AF01 toggle records.
    Returns (new_s0_before_af01, af_records, aoff_map).
    """
    new_s0 = bytearray(orig_s0[:a0_g0])
    aoff_map: dict[int, int] = {}
    af_records: list[tuple[int, int, int]] = []  # (final_sec0_pos, stock_hw, arcade_hw)

    for aoff in sorted_a:
        a = anims[aoff]
        kfs = a["kfs"]
        items = a["items"]
        t_hws = target_hws.get(aoff)
        new_aoff = len(new_s0)
        aoff_map[aoff] = new_aoff

        if t_hws is None:
            # Unmodified animation: emit exact original bytes
            for it in items:
                if it[0] in ("kf0", "footer", "pad"):
                    new_s0 += it[1]
                else:
                    _, mask, fields = it
                    new_s0 += struct.pack("<H", mask)
                    for bit in range(15, -1, -1):
                        if mask & (1 << bit):
                            new_s0 += struct.pack("<H", fields[bit])
            continue

        # Map item_idx -> keyframe index k
        item_to_k = {item_idx: k for k, (_d, _hw, _blk, item_idx) in enumerate(kfs)}
        cur_arc_hw = t_hws[0]

        for idx_it, it in enumerate(items):
            kind = it[0]
            if kind == "kf0":
                kf0 = bytearray(it[1])
                stk_hw = kfs[0][1]
                want_hw = t_hws[0]
                if want_hw != stk_hw:
                    pos = len(new_s0) + 4
                    struct.pack_into("<H", kf0, 4, want_hw)
                    af_records.append((pos, stk_hw, want_hw))
                new_s0 += kf0
                cur_arc_hw = want_hw
            elif kind in ("footer", "pad"):
                new_s0 += it[1]
            else:
                k = item_to_k[idx_it]
                stk_hw = kfs[k][1]
                want_hw = t_hws[k]
                _, orig_mask, orig_fields = it
                new_mask = orig_mask
                new_fields = dict(orig_fields)

                if orig_mask & 0x2000:
                    new_fields[13] = want_hw
                    cur_arc_hw = want_hw
                    emit_af = (want_hw != stk_hw)
                elif want_hw != cur_arc_hw:
                    new_mask |= 0x2000
                    new_fields[13] = want_hw
                    cur_arc_hw = want_hw
                    emit_af = (want_hw != stk_hw)
                else:
                    emit_af = False

                new_s0 += struct.pack("<H", new_mask)
                for bit in range(15, -1, -1):
                    if new_mask & (1 << bit):
                        if bit == 13 and emit_af:
                            af_records.append((len(new_s0), stk_hw, want_hw))
                        new_s0 += struct.pack("<H", new_fields[bit])

    # Update ALL u16 animation offset pointers in s0[0:a0_g0]
    assert len(new_s0) < 0x10000, f"Rebuilt sec[0] exceeded 64KB u16 offset space: {len(new_s0)}"
    for ptr_pos, old_aoff in ptr_positions.items():
        struct.pack_into("<H", new_s0, ptr_pos, aoff_map[old_aoff])

    return new_s0, af_records, aoff_map


def verify_rebuilt_sec0(
    new_s0: bytes,
    af_records: list[tuple[int, int, int]],
    orig_anims: dict[int, dict],
    aoff_map: dict[int, int],
    target_hws: dict[int, list[int]],
    s1: bytes,
    orig_s1_hw_end: int,
    n_ent: int,
    entry_ntiles: list[int],
    label: str,
) -> None:
    """Verify BOTH Arcade Mode (as-built) AND Stock Mode (AF01 OFF) decode 100% identically!"""
    # Mode 1: Arcade Mode (as-built)
    _a0, _grps, _ge, _pp, _sa, arc_anims = parse_ps1_sec0_full(new_s0)
    # Mode 2: Stock Mode (simulate msh_port.c AF01 toggle OFF!)
    stk_s0 = bytearray(new_s0)
    for pos, stk_hw, arc_hw in af_records:
        assert struct.unpack_from("<H", stk_s0, pos)[0] == arc_hw
        struct.pack_into("<H", stk_s0, pos, stk_hw)
    _a0b, _grpsb, _geb, _ppb, _sab, stk_anims = parse_ps1_sec0_full(bytes(stk_s0))

    s1_valid_cache: dict[int, bool] = {}
    for old_aoff, orig_a in orig_anims.items():
        new_aoff = aoff_map[old_aoff]
        arc_kfs = arc_anims[new_aoff]["kfs"]
        stk_kfs = stk_anims[new_aoff]["kfs"]
        orig_kfs = orig_a["kfs"]
        exp_arc = target_hws.get(old_aoff, [kf[1] for kf in orig_kfs])

        assert len(arc_kfs) == len(orig_kfs), f"{label} anim 0x{old_aoff:x}: arcade len mismatch"
        assert len(stk_kfs) == len(orig_kfs), f"{label} anim 0x{old_aoff:x}: stock len mismatch"
        for k in range(len(orig_kfs)):
            assert arc_kfs[k][0] == orig_kfs[k][0], f"{label} anim 0x{old_aoff:x}[{k}]: arcade dur mismatch"
            assert stk_kfs[k][0] == orig_kfs[k][0], f"{label} anim 0x{old_aoff:x}[{k}]: stock dur mismatch"
            assert arc_kfs[k][1] == exp_arc[k], f"{label} anim 0x{old_aoff:x}[{k}]: arcade hw {arc_kfs[k][1]} != {exp_arc[k]}"
            assert stk_kfs[k][1] == orig_kfs[k][1], f"{label} anim 0x{old_aoff:x}[{k}]: stock hw {stk_kfs[k][1]} != {orig_kfs[k][1]}"
            hw = arc_kfs[k][1]
            if hw >= orig_s1_hw_end and hw not in s1_valid_cache:
                res = try_parse_s1_desc(s1, hw * 2, n_ent, entry_ntiles)
                assert res is not None, f"{label} invalid emitted sec[1] desc @ hw=0x{hw:x}"
                s1_valid_cache[hw] = True


def restore_character(ci: int, blob: bytes, D: bytes, T: np.ndarray) -> tuple[bytes, dict]:
    label = f"PL{ci:02X}"
    bank = CPS2_BANKS[ci]
    ns, = struct.unpack_from("<I", blob, 0)
    offs = list(struct.unpack_from(f"<{ns+1}I", blob, 4))
    orig_s0 = blob[offs[0]:offs[1]]
    orig_s1 = blob[offs[1]:offs[2]]
    orig_s2 = blob[offs[2]:offs[3]]
    orig_s3 = blob[offs[3]:offs[4]]
    max_allowed = min(CDX_SLOT_MAX, (len(blob) + 0x7FF) & ~0x7FF)

    # 1. Decode existing stock sec[3] entries with exact per-column prev_row=0 resets
    stock_entries, _e_dims = decode_stock_sec3_entries(orig_s0, orig_s1, orig_s2, orig_s3)
    n_stock_ent = len(stock_entries)
    stock_entry_ntiles = [len(et) for et in stock_entries]

    stock_grid_to_id: dict[tuple[bytes, ...], int] = {}
    stock_tile_set: set[bytes] = set()
    for e, etiles in enumerate(stock_entries):
        if etiles:
            for tb in etiles:
                stock_tile_set.add(tb)
            key = tuple(etiles)
            if key not in stock_grid_to_id:
                stock_grid_to_id[key] = e

    # 2. Parse PS1 sec[0] byte-for-byte (verify unmodified round-trip == orig_s0!)
    a0_g0, ps1_grps, grp_entries, ptr_positions, sorted_a, anims = parse_ps1_sec0_full(orig_s0)
    rt_s0, _, _ = rebuild_sec0_with_targets(orig_s0, a0_g0, ptr_positions, sorted_a, anims, {})
    assert bytes(rt_s0) == orig_s0, f"{label} unmodified sec[0] round-trip mismatch!"

    # Collect stock_pals, s1_aux, and stock s1 sprite signatures (so existing stock sprites reuse for FREE!)
    stock_pals: set[int] = set()
    s1_aux: dict[int, int] = {}
    s1_sig_noattr: dict[int, tuple] = {}
    stock_key_to_s1: dict[tuple, int] = {}
    for aoff in sorted_a:
        for _dur, hw, _blk, _it in anims[aoff]["kfs"]:
            if hw == 0 or hw in s1_sig_noattr:
                continue
            res = try_parse_s1_desc(orig_s1, hw * 2, n_stock_ent, stock_entry_ntiles)
            if res is None:
                continue
            _pe, aux, ps1_parts = res
            s1_aux[hw] = aux
            for _px, _py, _peid, _psz, pattr in ps1_parts:
                stock_pals.add(pattr & 0x1F)
            sig_no = tuple((px, py, psz, tuple(stock_entries[peid])) for px, py, peid, psz, _pa in ps1_parts)
            sig_at = tuple((px, py, psz, pattr, tuple(stock_entries[peid])) for px, py, peid, psz, pattr in ps1_parts)
            s1_sig_noattr[hw] = sig_no
            if (sig_at, aux) not in stock_key_to_s1:
                stock_key_to_s1[(sig_at, aux)] = hw

    # 3. Direct 1:1 CPS2 <-> PS1 mapping via CPS2 0x097934!
    gp = struct.unpack_from(">I", D, 0x097934 + ci * 4)[0]
    c_ngrp = struct.unpack_from(">H", D, gp)[0] // 2
    cps2_grps = [struct.unpack_from(">H", D, gp + gi * 2)[0] for gi in range(c_ngrp)]

    # For each unique PS1 aoff, pick its highest-priority (tier, gi, ai) and corresponding CPS2 addr
    anim_best_ref: dict[int, tuple[int, int, int, int]] = {}  # aoff -> (tier, gi, ai, ca)
    for gi, ai, _ptr_pos, aoff in grp_entries:
        if gi >= c_ngrp:
            continue
        if gi == 25 and ci not in GRP25_1TO1_CHARS:
            continue
        cg_base = gp + cps2_grps[gi]
        if cg_base + ai * 2 + 2 > len(D):
            continue
        ca_rel, = struct.unpack_from(">H", D, cg_base + ai * 2)
        ca = cg_base + ca_rel
        cand_key = (group_tier(gi), gi, ai, ca)
        prev = anim_best_ref.get(aoff)
        if prev is None or cand_key[:3] < prev[:3]:
            anim_best_ref[aoff] = cand_key

    # Validate CPS2 sprites (filter compact-format, >201 tiles, bad_pal, empty)
    sp_parsed_cache: dict[int, tuple | None] = {}

    def get_valid_cps2_sp(sp: int):
        if sp in sp_parsed_cache:
            return sp_parsed_cache[sp]
        parts = parse_cps2_spr(D, sp)
        if not parts:
            sp_parsed_cache[sp] = None
            return None
        rev_parts = list(reversed(parts))
        if any((attr & 0x1F) not in stock_pals for _, _, _, _, _, attr, _, _ in rev_parts):
            sp_parsed_cache[sp] = None
            return None
        total_tiles = sum(nx * ny for _, _, nx, ny, _, _, _, _ in rev_parts)
        if total_tiles == 0 or total_tiles > MAX_FRAME_TILES:
            sp_parsed_cache[sp] = None
            return None
        part_grids = []
        sig_no = []
        sig_at = []
        has_nz = False
        for _, code, nx, ny, sz, attr, x, y in rev_parts:
            grid = []
            for dx in range(nx):
                for dy in range(ny):
                    tid = (bank << 16) | ((code & ~0xF) + ((code + dx) & 0xF) + 0x10 * dy)
                    if tid >= len(T):
                        sp_parsed_cache[sp] = None
                        return None
                    tb = T[tid].tobytes()
                    if not has_nz and any(tb):
                        has_nz = True
                    grid.append(tb)
            gt = tuple(grid)
            part_grids.append((gt, grid))
            sig_no.append((x, y, sz, gt))
            sig_at.append((x, y, sz, attr, gt))
        if not has_nz:
            sp_parsed_cache[sp] = None
            return None
        res = (rev_parts, part_grids, tuple(sig_no), tuple(sig_at), total_tiles)
        sp_parsed_cache[sp] = res
        return res

    # Gather ALL cut slots across all 1:1 matched animations
    # Each cut slot: (tier, gi, ai, k, aoff, orig_hw, sp, aux)
    cut_slots: list[tuple[int, int, int, int, int, int, int, int]] = []
    matched_anims = 0
    t0_total_uniq_sps: set[int] = set()
    t0_total_slots = 0

    for aoff, (tier, gi, ai, ca) in anim_best_ref.items():
        pk = anims[aoff]["kfs"]
        # Read corresponding CPS2 keyframes following exact +32 / +4 footer steps
        cq = ca
        ck = []
        for _ in range(len(pk)):
            if cq + 32 > len(D):
                break
            _w0, d2, sp = struct.unpack_from(">HHI", D, cq)
            ck.append((d2, sp))
            cq += 32
            if d2 & 0x8000:
                cq += 4
        if len(ck) == len(pk) and all(pk[k][0] == ck[k][0] for k in range(len(pk))):
            n_check = len(pk)
        else:
            n_b0 = sum(1 for x in pk if x[2] == 0)
            if len(ck) >= n_b0 and all(pk[k][0] == ck[k][0] for k in range(n_b0)):
                n_check = n_b0
            else:
                continue

        matched_anims += 1
        for k in range(n_check):
            orig_hw = pk[k][1]
            if orig_hw == 0:
                continue
            sp = ck[k][1]
            psig = s1_sig_noattr.get(orig_hw)
            cinfo = get_valid_cps2_sp(sp)
            if psig is None or cinfo is None:
                continue
            if cinfo[2] != psig:
                aux = s1_aux.get(orig_hw, 0)
                cut_slots.append((tier, gi, ai, k, aoff, orig_hw, sp, aux))
                if tier == 0:
                    t0_total_uniq_sps.add(sp)
                    t0_total_slots += 1

    # Sort strictly by priority tier -> group -> anim -> keyframe!
    cut_slots.sort(key=lambda x: (x[0], x[1], x[2], x[3]))

    # 4. Measure baseline DSM1 bytes-per-tile-ref on stock entries for accurate initial packing estimate
    stock_u_tiles = list(stock_tile_set)
    stock_u_idx = {t: i for i, t in enumerate(stock_u_tiles)}
    base_model, base_streams = build_dsm1_streams(stock_u_tiles, K=DSM_K, passes=2)
    base_refs = sum(len(et) for et in stock_entries)
    base_stream_bytes = sum(len(base_streams[stock_u_idx[t]]) for et in stock_entries for t in et)
    est_bpt = base_stream_bytes / max(1, base_refs)
    est_model_sz = len(base_model)
    # Fixed CDX overhead outside sec[0..3]
    other_cdx_sz = len(rebuild_cdx(blob, {0: b"", 1: b"", 2: b"", 3: b""}))

    def materialize_selection(selected_indices: list[int]):
        """Build exact (s0_full, s1, entries, target_hws, af_records, aoff_map, uniq_new_sp) for chosen cut_slots."""
        entries = list(stock_entries)
        grid_to_id = dict(stock_grid_to_id)
        s1 = bytearray(orig_s1)
        if len(s1) & 1:
            s1.append(0)
        sp_aux_to_hw: dict[tuple[int, int], int] = {}
        target_hws: dict[int, list[int]] = {}
        uniq_restored_sps: set[int] = set()
        new_tiles_added = 0
        seen_tiles = set(stock_tile_set)

        for idx in selected_indices:
            _tier, _gi, _ai, k, aoff, orig_hw, sp, aux = cut_slots[idx]
            key = (sp, aux)
            hw = sp_aux_to_hw.get(key)
            if hw is None:
                rev_parts, part_grids, _sig_no, sig_at, _nt = get_valid_cps2_sp(sp)
                # Check if exact sprite already exists in stock sec[1] (ZERO cost!)
                stk_reuse = stock_key_to_s1.get((sig_at, aux))
                if stk_reuse is not None:
                    hw = stk_reuse
                    sp_aux_to_hw[key] = hw
                else:
                    sec2_ids = []
                    for gkey, grid in part_grids:
                        eid = grid_to_id.get(gkey)
                        if eid is None:
                            eid = len(entries)
                            entries.append(grid)
                            grid_to_id[gkey] = eid
                            for tb in grid:
                                if tb not in seen_tiles:
                                    seen_tiles.add(tb)
                                    new_tiles_added += 1
                        sec2_ids.append(eid)
                    hw = len(s1) // 2
                    desc = encode_ps1_sec1_desc(rev_parts, sec2_ids, aux=aux)
                    assert len(s1) + len(desc) <= SEC1_MAX_BYTES, f"{label} sec[1] exceeded 0x1FFE0!"
                    s1.extend(desc)
                    sp_aux_to_hw[key] = hw
            if aoff not in target_hws:
                target_hws[aoff] = [kf[1] for kf in anims[aoff]["kfs"]]
            target_hws[aoff][k] = hw
            uniq_restored_sps.add(sp)

        # Keep s1[0:2] capped at 0xFFFE (MSH.EXE never reads s1[0:2])
        struct.pack_into("<H", s1, 0, min(len(s1), 0xFFFE))

        new_s0, af_records, aoff_map = rebuild_sec0_with_targets(
            orig_s0, a0_g0, ptr_positions, sorted_a, anims, target_hws
        )
        # Append 4B-aligned AF01 toggle table + 16B-aligned footer
        s0_full = bytearray(new_s0)
        if len(s0_full) & 3:
            s0_full += bytes(4 - (len(s0_full) & 3))
        af_table_off = len(s0_full)
        for pos, stk_hw, arc_hw in af_records:
            s0_full += struct.pack("<HHH", pos, stk_hw, arc_hw)
        if len(s0_full) & 15:
            s0_full += bytes(16 - (len(s0_full) & 15))
        s0_full += struct.pack("<4sIII", b"AF01", af_table_off, len(af_records), 0)

        return s0_full, new_s0, s1, entries, target_hws, af_records, aoff_map, uniq_restored_sps, new_tiles_added

    def greedy_select(bpt: float, model_sz: int, safety_pad: int) -> list[int]:
        """Greedily pack MAXIMUM cut_slots in strict priority order inside (max_allowed - safety_pad) & SEC1_MAX_BYTES."""
        sim_grids = set(stock_grid_to_id.keys())
        sim_s1_len = len(orig_s1) + (len(orig_s1) & 1)
        sim_n_ent = n_stock_ent
        sim_tile_refs = base_refs
        sim_s0_extra = 0
        sim_af_cnt = 0
        sim_sp_aux: set[tuple[int, int]] = set()
        selected: list[int] = []

        # Base sec[0] overhead (rounded + AF01 footer)
        base_s0_sz = len(orig_s0) + 32

        for idx, (tier, gi, ai, k, aoff, orig_hw, sp, aux) in enumerate(cut_slots):
            key = (sp, aux)
            # Check sec[0] + AF01 marginal cost (~8 bytes per slot: up to +2B delta + 6B AF01)
            add_s0 = 8
            if key in sim_sp_aux:
                add_s1 = 0
                add_ent = 0
                add_refs = 0
                new_gkeys = ()
            else:
                rev_parts, part_grids, _sig_no, sig_at, _nt = get_valid_cps2_sp(sp)
                if (sig_at, aux) in stock_key_to_s1:
                    add_s1 = 0
                    add_ent = 0
                    add_refs = 0
                    new_gkeys = ()
                else:
                    # Exact sec[1] descriptor length upper bound (usually tight within 2-4 B)
                    add_s1 = 12 + 8 * len(rev_parts) + 2
                    if sim_s1_len + add_s1 > SEC1_MAX_BYTES:
                        continue
                    new_gkeys = []
                    add_refs = 0
                    for gkey, grid in part_grids:
                        if gkey not in sim_grids and gkey not in new_gkeys:
                            new_gkeys.append(gkey)
                            add_refs += len(grid)
                    add_ent = len(new_gkeys)

            est_s0 = (base_s0_sz + sim_s0_extra + add_s0 + 15) & ~15
            est_s1 = (sim_s1_len + add_s1 + 15) & ~15
            est_s2 = ((sim_n_ent + add_ent) * 4 + 15) & ~15
            est_s3 = (model_sz + int((sim_tile_refs + add_refs) * bpt) + 64 + 15) & ~15
            est_tot = other_cdx_sz + est_s0 + est_s1 + est_s2 + est_s3

            limit_here = (max_allowed - safety_pad) if tier == 0 else (max_allowed - safety_pad - FAST_RD_RESERVE)
            if est_tot <= limit_here and (len(orig_s0) + sim_s0_extra + 2) < 0xFF00:
                selected.append(idx)
                sim_s0_extra += add_s0
                sim_af_cnt += 1
                sim_s1_len += add_s1
                sim_n_ent += add_ent
                sim_tile_refs += add_refs
                sim_sp_aux.add(key)
                for gk in new_gkeys:
                    sim_grids.add(gk)
        return selected

    def encode_and_measure_dsm1(selected_indices: list[int], passes: int = DSM_PASSES):
        s0_full, new_s0, s1, entries, target_hws, af_records, aoff_map, uniq_sps, new_tiles = materialize_selection(selected_indices)
        u_tiles = list({t for et in entries for t in et})
        u_idx = {t: i for i, t in enumerate(u_tiles)}
        u_freq = [0] * len(u_tiles)
        for et in entries:
            for t in et:
                u_freq[u_idx[t]] += 1
        model_bytes, u_streams = build_dsm1_streams(u_tiles, K=DSM_K, passes=passes)

        # Free-win fast_rd pass: tiles where fast_rd <= DSM1 shrink sec[3] AND decode faster!
        n_fast_free = 0
        for i, t in enumerate(u_tiles):
            if u_streams[i][0] == 0:
                n_fast_free += u_freq[i]
                continue
            rd_s = encode_fast_rdelta(t)
            if len(rd_s) <= len(u_streams[i]):
                u_streams[i] = rd_s
                n_fast_free += u_freq[i]

        tot_refs = sum(u_freq)
        stream_bytes = sum(len(u_streams[u_idx[t]]) for et in entries for t in et)
        s3_sz = ((len(model_bytes) + stream_bytes + 4) + 15) & ~15
        s2_sz = len(entries) * 4
        cdx_sz = len(rebuild_cdx(blob, {0: bytes(s0_full), 1: bytes(s1), 2: bytes(s2_sz), 3: bytes(s3_sz)}))
        real_bpt = stream_bytes / max(1, tot_refs)
        return (
            cdx_sz, real_bpt, len(model_bytes),
            s0_full, new_s0, s1, entries, target_hws, af_records, aoff_map,
            uniq_sps, new_tiles, u_tiles, u_idx, u_freq, model_bytes, u_streams, n_fast_free,
        )

    # 5. Iterative DSM1 packing: guarantee 100% T0 + max T1..T3 while keeping 24 KB for hottest msh_fast_rd tiles!
    sel = greedy_select(est_bpt, est_model_sz, safety_pad=512)
    res = encode_and_measure_dsm1(sel, passes=2)
    cdx_sz, real_bpt, real_model_sz = res[0], res[1], res[2]

    if cdx_sz <= max_allowed - FAST_RD_RESERVE and (max_allowed - FAST_RD_RESERVE - cdx_sz) >= 1500 and len(sel) < len(cut_slots):
        sel2 = greedy_select(real_bpt, real_model_sz, safety_pad=256)
        if len(sel2) > len(sel):
            res2 = encode_and_measure_dsm1(sel2, passes=DSM_PASSES)
            sel = sel2
            res = res2
            cdx_sz, real_bpt, real_model_sz = res[0], res[1], res[2]
    elif cdx_sz <= max_allowed:
        res = encode_and_measure_dsm1(sel, passes=DSM_PASSES)
        cdx_sz, real_bpt, real_model_sz = res[0], res[1], res[2]

    safety = 512
    while cdx_sz > max_allowed:
        over = cdx_sz - max_allowed
        safety += max(1024, over + 512)
        sel = greedy_select(real_bpt, real_model_sz, safety_pad=safety)
        res = encode_and_measure_dsm1(sel, passes=DSM_PASSES)
        cdx_sz, real_bpt, real_model_sz = res[0], res[1], res[2]

    (
        cdx_sz, _rbpt, _rmod,
        s0_full, new_s0, s1, entries, target_hws, af_records, aoff_map,
        uniq_sps, new_tiles, u_tiles, u_idx, u_freq, model_bytes, u_streams, n_fast_tiles,
    ) = res

    # 6. Compute Decode-Ahead-aware spike heat for EVERY unique tile:
    #    - kf_idx == 0 (unpredictable player button-press / hitstun entry) gets 3x weight because
    #      VSync Decode-Ahead handles predictable kf > 0 transitions during idle slack!
    #    - Heavy frames (>= 34 tiles) get super-quadratic spike scaling ((nt_frame / 34)^2.5) to crush
    #      single-frame decode spikes (45..112 tiles) while still keeping core combat frames hot.
    TIER_W = (70, 50, 30, 2)
    aoff_to_weight: dict[int, int] = {}
    for gi_i, _ai_i, _ptr_pos, aoff_i in grp_entries:
        w = TIER_W[group_tier(gi_i)]
        if w > aoff_to_weight.get(aoff_i, 0):
            aoff_to_weight[aoff_i] = w

    entry_ntiles = [len(et) for et in entries]
    s1_bytes = bytes(s1)
    hw_to_eids: dict[int, list[int]] = {}
    tile_heat = [0.0] * len(u_tiles)
    for aoff_i, a_i in anims.items():
        w = aoff_to_weight.get(aoff_i, 1)
        hws = target_hws.get(aoff_i)
        if hws is None:
            hws = [kf[1] for kf in a_i["kfs"]]
        for kf_idx, hw in enumerate(hws):
            if hw == 0:
                continue
            eids = hw_to_eids.get(hw)
            if eids is None:
                parsed = try_parse_s1_desc(s1_bytes, hw * 2, len(entries), entry_ntiles)
                eids = [pt[2] for pt in parsed[2]] if parsed is not None else []
                hw_to_eids[hw] = eids
            nt_frame = sum(entry_ntiles[eid] for eid in eids)
            unpred_mul = 3.0 if kf_idx == 0 else 1.0
            spike_mul = max(1.0, (nt_frame / 34.0) ** 2.5)
            w_eff = w * unpred_mul * spike_mul
            for eid in eids:
                for tb in entries[eid]:
                    tile_heat[u_idx[tb]] += w_eff
    for i in range(len(u_tiles)):
        if tile_heat[i] == 0.0:
            # Unreferenced in sec[0] -> buf0 VFX / demons / projectiles! Give strong combat weight.
            tile_heat[i] = 35.0 * u_freq[i]

    budget = max(0, max_allowed - cdx_sz)
    if budget > 0:
        rem_cands = []
        for i, t in enumerate(u_tiles):
            if u_streams[i][0] == 0:
                continue
            rd_s = encode_fast_rdelta(t)
            extra_total = (len(rd_s) - len(u_streams[i])) * u_freq[i]
            if 0 < extra_total <= budget:
                # Maximize live combat decodes saved per extra byte spent!
                rem_cands.append((tile_heat[i] / extra_total, extra_total, i, rd_s))
        rem_cands.sort(key=lambda x: x[0], reverse=True)
        for _, extra_total, i, rd_s in rem_cands:
            if extra_total <= budget:
                u_streams[i] = rd_s
                budget -= extra_total
                n_fast_tiles += u_freq[i]

    # 7. Bit-exact verification of EVERY unique tile stream (DSM1 + msh_fast_rd) AND rebuilt sec[0] (ON & OFF)!
    verify_all_tile_streams(model_bytes, u_tiles, u_streams, label)
    verify_rebuilt_sec0(
        bytes(new_s0), af_records, anims, aoff_map, target_hws,
        s1_bytes, (len(orig_s1) + (len(orig_s1) & 1)) // 2, len(entries), entry_ntiles, label,
    )

    # Assemble final sec[2] and sec[3]
    new_s3 = bytearray(model_bytes)
    new_t2 = []
    for etiles in entries:
        new_t2.append(len(new_s3))
        for t in etiles:
            new_s3 += u_streams[u_idx[t]]
    new_s3 += b"\xFF\x00\x00\x00"
    if len(new_s3) & 15:
        new_s3 += bytes(16 - (len(new_s3) & 15))
    new_s2 = struct.pack(f"<{len(new_t2)}I", *new_t2)

    new_cdx = rebuild_cdx(blob, {0: bytes(s0_full), 1: bytes(s1), 2: new_s2, 3: bytes(new_s3)})
    assert len(new_cdx) <= max_allowed, f"{label} overflowed limit: {len(new_cdx)} > {max_allowed}"

    # Compute exact Tier 0 coverage
    sel_set = set(sel)
    t0_rest_sps = {cut_slots[idx][6] for idx in sel if cut_slots[idx][0] == 0}
    t0_rest_slots = sum(1 for idx in sel if cut_slots[idx][0] == 0)
    tot_refs = sum(u_freq)
    fast_pct = 100.0 * n_fast_tiles / max(1, tot_refs)

    stats = {
        "matched_anims": matched_anims,
        "total_cut_slots": len(cut_slots),
        "restored_slots": len(sel),
        "restored_frames": len(uniq_sps),
        "total_cut_frames": len({c[6] for c in cut_slots}),
        "restored_tiles": new_tiles,
        "t0_rest_sp": len(t0_rest_sps),
        "t0_tot_sp": len(t0_total_uniq_sps),
        "t0_rest_slots": t0_rest_slots,
        "t0_tot_slots": t0_total_slots,
        "s0_sz": len(s0_full),
        "s1_sz": len(s1),
        "af_cnt": len(af_records),
        "fast_rd_pct": fast_pct,
        "dsx_pct": 100.0 - fast_pct,
        "old_sz": len(blob),
        "new_sz": len(new_cdx),
        "max_sz": max_allowed,
    }
    return new_cdx, stats


def main():
    exe_only = "--exe-only" in sys.argv
    no_audio = "--no-audio" in sys.argv
    no_cache = "--no-cache" in sys.argv
    eng = assemble_msh_dsm()

    d = Disc(DISC_BIN)
    fmap = {full: (lba, sz) for full, lba, sz, fl in d.walk() if not (fl & 2)}

    audio_res = None if no_audio else upgrade_audio.upgrade_all_vabs(DISC_BIN, use_cache=not no_cache)

    cdx_updates: dict[str, tuple[int, bytes]] = {}
    all_stats = []
    tot_slots = tot_cut_slots = tot_frames = tot_cut_frames = tot_tiles = tot_old = tot_new = 0
    tot_t0_r = tot_t0_t = 0

    if not exe_only:
        cdx_cache_dir = paths.WORK / "cdx_cache"
        cdx_cache_dir.mkdir(parents=True, exist_ok=True)
        cdx_meta_p = cdx_cache_dir / "cdx_cache_v4.json"
        h_cdx = hashlib.sha1(
            f"v4_sub_da_blend:{CDX_SLOT_MAX}:{SEC1_MAX_BYTES}:{MAX_FRAME_TILES}:{DSM_K}:{DSM_PASSES}:{FAST_RD_RESERVE}".encode()
        )
        stock_blobs = {}
        for ci in range(12):
            fname = f"PL{ci:02X}.CDX"
            lba, old_sz = fmap[f"CHR/{fname}"]
            blob = d.read(lba, old_sz)
            stock_blobs[ci] = (fname, lba, old_sz, blob)
            h_cdx.update(hashlib.sha1(blob).digest())
        cdx_sig = h_cdx.hexdigest()

        loaded_cache = False
        if not no_cache and cdx_meta_p.is_file():
            meta = json.loads(cdx_meta_p.read_text(encoding="utf-8"))
            if meta.get("sig") == cdx_sig:
                ok = True
                for ci in range(12):
                    fname, lba, old_sz, _ = stock_blobs[ci]
                    cp = cdx_cache_dir / fname
                    if not cp.is_file():
                        ok = False
                        break
                    cdx_updates[fname] = (lba, cp.read_bytes())
                if ok:
                    loaded_cache = True
                    tot_slots = meta["tot_slots"]
                    tot_frames = meta["tot_frames"]
                    tot_tiles = meta["tot_tiles"]
                    print(
                        f"[cdx] Loaded cached restored CDXs ({tot_slots} frame slots / {tot_frames} unique sprites, "
                        f"+{tot_tiles:,} arcade tiles)",
                        flush=True,
                    )

        if not loaded_cache:
            D = load_cps2_68k()
            T = load_cps2_tiles()
            hdr = f"{'Character':18s} {'Slots':>11s} {'UniqF':>9s} {'T0 (Idl/Wlk)':>12s} {'sec1':>7s} {'CDX Size':>15s} {'DSX/FR':>11s}"
            print(hdr, flush=True)
            print("-" * len(hdr), flush=True)
            for ci in range(12):
                fname, lba, old_sz, blob = stock_blobs[ci]
                new_cdx, st = restore_character(ci, blob, D, T)
                cdx_updates[fname] = (lba, new_cdx)
                (cdx_cache_dir / fname).write_bytes(new_cdx)
                all_stats.append((NAMES[ci], st))
                tot_slots += st["restored_slots"]
                tot_cut_slots += st["total_cut_slots"]
                tot_frames += st["restored_frames"]
                tot_cut_frames += st["total_cut_frames"]
                tot_tiles += st["restored_tiles"]
                tot_old += old_sz
                tot_new += len(new_cdx)
                tot_t0_r += st["t0_rest_sp"]
                tot_t0_t += st["t0_tot_sp"]
                t0_pct = 100.0 * st["t0_rest_sp"] / max(1, st["t0_tot_sp"])
                print(
                    f"{NAMES[ci]:18s} "
                    f"{st['restored_slots']:4d}/{st['total_cut_slots']:<4d}  "
                    f"{st['restored_frames']:3d}/{st['total_cut_frames']:<3d}  "
                    f"{st['t0_rest_sp']:2d}/{st['t0_tot_sp']:<2d} ({t0_pct:5.1f}%) "
                    f"{st['s1_sz']:6d}B "
                    f"{old_sz:6d}->{len(new_cdx):6d} "
                    f"{st['dsx_pct']:4.1f}/{st['fast_rd_pct']:4.1f}%",
                    flush=True,
                )
            print("-" * len(hdr), flush=True)
            print(
                f"TOTAL RESTORED: {tot_slots}/{tot_cut_slots} frame slots ({100.0*tot_slots/max(1,tot_cut_slots):.1f}%), "
                f"{tot_frames}/{tot_cut_frames} unique sprites (+{tot_tiles:,} arcade tiles), "
                f"T0={tot_t0_r}/{tot_t0_t} ({100.0*tot_t0_r/max(1,tot_t0_t):.1f}%)",
                flush=True,
            )
            print(f"TOTAL 12 CDXs : {tot_old:,} -> {tot_new:,} B ({100*(tot_new/tot_old - 1):+.1f}%)", flush=True)

            (paths.WORK / "restore_stats.json").write_text(
                json.dumps([{"name": n, **s} for n, s in all_stats], indent=2),
                encoding="utf-8",
            )
            cdx_meta_p.write_text(
                json.dumps({"sig": cdx_sig, "tot_slots": tot_slots, "tot_frames": tot_frames, "tot_tiles": tot_tiles}, indent=2),
                encoding="utf-8",
            )

    exe_lba, exe_sz = fmap["MSH.EXE"]
    exe = bytearray(d.read(exe_lba, exe_sz))
    def va2off(va: int) -> int:
        return 0x800 + (va - T_ADDR)
    for _key, (va, blob) in eng["caves"].items():
        exe[va2off(va) : va2off(va) + len(blob)] = blob

    # Hook VSync(0) wrapper (0x80011994) -> vsync_decode_ahead (idle-slack pre-decode into buf1!)
    ah_va = eng["syms"]["vsync_decode_ahead"]
    old_vs, = struct.unpack_from("<I", exe, va2off(0x80011994))
    assert old_vs == (0x0C000000 | ((0x8005976C & 0x0FFFFFFF) >> 2)), f"unexpected @ 0x80011994: 0x{old_vs:08x}"
    struct.pack_into("<I", exe, va2off(0x80011994), 0x0C000000 | ((ah_va & 0x0FFFFFFF) >> 2))

    # Retarget buf0_fn callers (0x80047130, 0x800471d4) -> buf0_fn_fast inside contiguous buf10 cave
    b0fn_va = eng["syms"]["buf0_fn_fast"]
    for caller in (0x80047130, 0x800471D4):
        old_w, = struct.unpack_from("<I", exe, va2off(caller))
        assert old_w == (0x0C000000 | ((0x80046524 & 0x0FFFFFFF) >> 2)), f"unexpected @ 0x{caller:08x}: 0x{old_w:08x}"
        struct.pack_into("<I", exe, va2off(caller), 0x0C000000 | ((b0fn_va & 0x0FFFFFFF) >> 2))

    # Async buf1 LoadImage guard (buf1_fn_fast sets SP_B1_DMA=0x1f800000 after LoadImage)
    b1_sync_va = eng["syms"]["buf1_entry_sync"]
    for caller in (0x80046E20, 0x800470EC):
        old_w, = struct.unpack_from("<I", exe, va2off(caller))
        assert old_w == (0x0C000000 | ((0x80045EF4 & 0x0FFFFFFF) >> 2)), f"unexpected @ 0x{caller:08x}: 0x{old_w:08x}"
        struct.pack_into("<I", exe, va2off(caller), 0x0C000000 | ((b1_sync_va & 0x0FFFFFFF) >> 2))

    # Patch MSH.EXE SPU RAM slot strides if CPS2 QSound audio upgrade is active
    if audio_res is not None:
        sys_sz = audio_res["sys_vb_stride"]
        pl_sz = audio_res["fighter_vb_stride"]
        assert upgrade_audio.SPU_BASE + sys_sz + 2 * pl_sz <= upgrade_audio.SPU_CEIL
        # 1. Slot 0 (SYS/SYSTEM.VB) size @ 0x80024ac4 (lui $v0, 2) / 0x80024ac8 (ori $v0, $v0, 0xff00)
        assert struct.unpack_from("<II", exe, va2off(0x80024AC4)) == (0x3C020002, 0x3442FF00)
        struct.pack_into("<II", exe, va2off(0x80024AC4), 0x3C020000 | (sys_sz >> 16), 0x34420000 | (sys_sz & 0xFFFF))
        # 2. Slot 1/2 (SE_DATA/PLxx.VB) size @ 0x80024ac0 (lui $v0, 1) / 0x80024adc (ori $v0, $v0, 0x4520)
        assert struct.unpack_from("<I", exe, va2off(0x80024AC0))[0] == 0x3C020001
        assert struct.unpack_from("<I", exe, va2off(0x80024ADC))[0] == 0x34424520
        struct.pack_into("<I", exe, va2off(0x80024AC0), 0x3C020000 | (pl_sz >> 16))
        struct.pack_into("<I", exe, va2off(0x80024ADC), 0x34420000 | (pl_sz & 0xFFFF))
        # 3. P1 -> P2 SPU slot stride @ 0x80025420 (lui $a2, 1) / 0x80025424 (ori $a2, $a2, 0x4520)
        assert struct.unpack_from("<II", exe, va2off(0x80025420)) == (0x3C060001, 0x34C64520)
        struct.pack_into("<II", exe, va2off(0x80025420), 0x3C060000 | (pl_sz >> 16), 0x34C60000 | (pl_sz & 0xFFFF))
        print(
            f"[audio] Patched MSH.EXE SPU layout: SYS=0x{sys_sz:x} ({sys_sz:,} B), "
            f"P1/P2 stride=0x{pl_sz:x} ({pl_sz:,} B), peak=0x{upgrade_audio.SPU_BASE + sys_sz + 2 * pl_sz:x}",
            flush=True,
        )

    # Inject EX Options + Built-in Achievements + Visible Hidden Chars + Live Arcade Frames toggle
    # Strictly inside real-PS1/PSIO-safe kernel RAM spans (proven free on SCPH-5500 + PSIO with & without
    # Memory Card; avoiding live PSIO kernel RAM 0x8000C000..0x8000C100, 0x8000C800..0x8000F000,
    # BIOS 0x80008700..0x80008900, and MSH boot-cleared 0x8000B110..0x8000B7F0).
    msh_safe_spans = sorted(
        [(0x8000F010, 0x8000FFE0)]
        + [s for s in hooks_build.PSIO_SAFE_SPANS if s[0] not in (0x8000F040, 0x8000B110)]
        + [(0x80009A10, 0x80009CF0)],
        key=lambda s: s[1] - s[0],
        reverse=True,
    )
    ex_srcs = build_ex._srcs(str(paths.EX_ACH_DIR), str(paths.ASM / "msh_port.c"), None) + [
        str(paths.ASM / "msh_b0flush.S"),
    ]
    ex_chunks, _syms = hooks_build.compile_spanned_blob(
        [(s, "-Os") for s in ex_srcs],
        spans=msh_safe_spans,
        out_dir=str(paths.WORK),
        includes=[str(paths.EX_ACH_DIR), build_ex.C_DIR, str(paths.ASM), str(paths.WORK)],
        defines=["EX_NATIVE_ACH", "EX_NATIVE_OSD", "EX_COMPACT_ACHS", "EX_MEMCARD"],
        keep_syms=["ex_ach_putdispenv", "msh_font_flush_hook", "msh_cd_read_hook", "msh_buf0_flush_fast", "sprites_b0_guard", "g_mc_dbg"],
        entry="ex_ach_putdispenv",
        name="msh_ex",
    )
    ex_entry      = _syms["ex_ach_putdispenv"]
    font_hook_va  = _syms["msh_font_flush_hook"]
    cd_hook_va    = _syms["msh_cd_read_hook"]
    b0_flush_va   = _syms["msh_buf0_flush_fast"]
    b0_guard_va   = _syms["sprites_b0_guard"]
    print(
        f"[ex_ach] msh_ex spanned across {len(ex_chunks)} PSIO-safe spans "
        f"(entry=0x{ex_entry:08x} font=0x{font_hook_va:08x} cd=0x{cd_hook_va:08x} b0flush=0x{b0_flush_va:08x} b0guard=0x{b0_guard_va:08x})",
        flush=True,
    )

    def make_spanned_copy_stub(
        stub_va: int,
        entries: list[tuple[int, int, int, int]],
        orig_pc0: int,
        flush: str | None = "jal",
    ) -> bytes:
        """Table-driven MIPS R3000 copy+clear+zero+FlushCache boot stub.
        Each entry is (src_va, dst_va, copy_len, total_len), all 4-byte aligned.
        """
        n_flush = 2 if flush == "jal" else (4 if flush == "jalr" else 0)
        n_code = 21 + n_flush + 2
        table_va = stub_va + n_code * 4
        ins = [
            0x3C080000 | ((table_va >> 16) & 0xFFFF),          # 0:  lui   $t0, %hi(table_va)
            0x35080000 | (table_va & 0xFFFF),                  # 1:  ori   $t0, $t0, %lo(table_va)
            # outer (2):
            0x8D0A0004,                                        # 2:  lw    $t2, 4($t0)  (dst)
            0x8D090000,                                        # 3:  lw    $t1, 0($t0)  (src)
            0x11400000 | ((21 - 5) & 0xFFFF),                  # 4:  beq   $t2, $zero, done
            0x8D0B0008,                                        # 5:  lw    $t3, 8($t0)  (copy_end)
            0x8D0C000C,                                        # 6:  lw    $t4, 12($t0) (zero_end)
            0x25080010,                                        # 7:  addiu $t0, $t0, 16
            # copy_loop (8):
            0x114B0000 | ((16 - 9) & 0xFFFF),                  # 8:  beq   $t2, $t3, zero_loop
            0x00000000,                                        # 9:  nop
            0x8D2D0000,                                        # 10: lw    $t5, 0($t1)
            0x25290004,                                        # 11: addiu $t1, $t1, 4
            0xAD20FFFC,                                        # 12: sw    $zero, -4($t1)
            0xAD4D0000,                                        # 13: sw    $t5, 0($t2)
            0x10000000 | ((8 - 15) & 0xFFFF),                  # 14: b     copy_loop
            0x254A0004,                                        # 15: addiu $t2, $t2, 4
            # zero_loop (16):
            0x114C0000 | ((2 - 17) & 0xFFFF),                  # 16: beq   $t2, $t4, outer
            0x00000000,                                        # 17: nop
            0xAD400000,                                        # 18: sw    $zero, 0($t2)
            0x10000000 | ((16 - 20) & 0xFFFF),                 # 19: b     zero_loop
            0x254A0004,                                        # 20: addiu $t2, $t2, 4
        ]
        # done (21):
        if flush == "jal":
            ins += [0x0C000028, 0x34090044]                    # jal 0x800000A0; ori $t1, $zero, 0x44
        elif flush == "jalr":
            ins += [0x3C0A8000, 0x354A00A0, 0x0140F809, 0x24090044]
        ins += [0x08000000 | ((orig_pc0 & 0x0FFFFFFF) >> 2), 0x00000000]
        assert len(ins) == n_code
        tbl = bytearray()
        for src_va, dst_va, copy_len, total_len in entries:
            assert (src_va & 3) == 0 and (dst_va & 3) == 0
            assert (copy_len & 3) == 0 and (total_len & 3) == 0 and total_len >= copy_len
            tbl += struct.pack("<IIII", src_va, dst_va, dst_va + copy_len, dst_va + total_len)
        tbl += struct.pack("<IIII", 0, 0, 0, 0)
        return b"".join(struct.pack("<I", w) for w in ins) + bytes(tbl)

    boot_lba, boot_sz = fmap["SLUS_002.57"]
    boot_exe = bytearray(d.read(boot_lba, boot_sz))
    d.close()
    def bva2off(va: int) -> int:
        return 0x800 + (va - 0x80100000)

    # Pack spanned PSIO-safe chunks into verified-zero caves across MSH.EXE and SLUS_002.57.
    # Every source cave is cleared back to 0x00000000 by the boot stub BEFORE orig_pc0 runs.
    caves = [
        ("main", exe,      va2off,  0x80077410, 4192),
        ("main", exe,      va2off,  0x80076AB8, 1040),
        ("main", exe,      va2off,  0x80078E00,  512),
        ("boot", boot_exe, bva2off, 0x801221A0, 4192),
        ("boot", boot_exe, bva2off, 0x8010FFF4, 2060),
        ("boot", boot_exe, bva2off, 0x801233E0, 1056),
        ("boot", boot_exe, bva2off, 0x801112F8,  256),
    ]
    cave_cur = [va for _, _, _, va, _ in caves]
    cave_end = [va + cap for _, _, _, va, cap in caves]
    main_entries: list[tuple[int, int, int, int]] = []
    boot_entries: list[tuple[int, int, int, int]] = []

    for dst_va, blob in ex_chunks:
        total_len = (len(blob) + 3) & ~3
        padded = blob + bytes(total_len - len(blob))
        copy_len = (len(padded.rstrip(b"\x00")) + 3) & ~3
        pos = 0
        while pos < copy_len:
            rem = copy_len - pos
            placed = False
            for ci_idx, (owner, buf, fn_off, _, _) in enumerate(caves):
                avail = cave_end[ci_idx] - cave_cur[ci_idx]
                if avail <= 0:
                    continue
                take = min(rem, avail) & ~3
                if take <= 0:
                    continue
                src_va = cave_cur[ci_idx]
                cave_cur[ci_idx] += take
                off = fn_off(src_va)
                assert all(x == 0 for x in buf[off : off + take]), f"cave 0x{src_va:08x} not zero!"
                buf[off : off + take] = padded[pos : pos + take]
                is_last = (pos + take == copy_len)
                seg_total = (total_len - pos) if is_last else take
                ent = (src_va, dst_va + pos, take, seg_total)
                (main_entries if owner == "main" else boot_entries).append(ent)
                pos += take
                placed = True
                break
            if not placed:
                raise RuntimeError(f"msh_ex exceeded verified-zero caves ({rem} B remaining)")
        if copy_len == 0 and total_len > 0:
            main_entries.append((0, dst_va, 0, total_len))

    m_stub_va = 0x80078C60
    orig_m_pc0, = struct.unpack_from("<I", exe, 0x10)
    m_stub = make_spanned_copy_stub(m_stub_va, main_entries, orig_m_pc0, flush="jal")
    assert len(m_stub) <= 0x80078E00 - m_stub_va, f"m_stub overflow: {len(m_stub)}"
    assert all(x == 0 for x in exe[va2off(m_stub_va) : va2off(m_stub_va) + len(m_stub)])
    exe[va2off(m_stub_va) : va2off(m_stub_va) + len(m_stub)] = m_stub
    struct.pack_into("<I", exe, 0x10, m_stub_va)

    b_stub_va = 0x801232C0
    orig_b_pc0, = struct.unpack_from("<I", boot_exe, 0x10)
    b_stub = make_spanned_copy_stub(b_stub_va, boot_entries, orig_b_pc0, flush="jal")
    assert len(b_stub) <= 0x801233E0 - b_stub_va, f"b_stub overflow: {len(b_stub)}"
    assert all(x == 0 for x in boot_exe[bva2off(b_stub_va) : bva2off(b_stub_va) + len(b_stub)])
    boot_exe[bva2off(b_stub_va) : bva2off(b_stub_va) + len(b_stub)] = b_stub
    struct.pack_into("<I", boot_exe, 0x10, b_stub_va)

    for caller in (0x800119A0, 0x80011B24, 0x80011B2C):
        old_w, = struct.unpack_from("<I", exe, va2off(caller))
        assert old_w == (0x0C000000 | ((0x8005EE04 & 0x0FFFFFFF) >> 2)), f"unexpected @ 0x{caller:08x}: 0x{old_w:08x}"
        struct.pack_into("<I", exe, va2off(caller), 0x0C000000 | ((ex_entry & 0x0FFFFFFF) >> 2))
    for caller in (0x800159B8, 0x80015A5C, 0x80015B74, 0x80015D34):
        old_w, = struct.unpack_from("<I", exe, va2off(caller))
        assert old_w == (0x0C000000 | ((0x800163A8 & 0x0FFFFFFF) >> 2)), f"unexpected @ 0x{caller:08x}: 0x{old_w:08x}"
        struct.pack_into("<I", exe, va2off(caller), 0x0C000000 | ((font_hook_va & 0x0FFFFFFF) >> 2))
    old_cd, = struct.unpack_from("<I", exe, va2off(0x800112FC))
    assert old_cd == (0x0C000000 | ((0x80011380 & 0x0FFFFFFF) >> 2)), f"unexpected @ 0x800112FC: 0x{old_cd:08x}"
    struct.pack_into("<I", exe, va2off(0x800112FC), 0x0C000000 | ((cd_hook_va & 0x0FFFFFFF) >> 2))
    old_b0f, = struct.unpack_from("<I", exe, va2off(0x80015A84))
    assert old_b0f == (0x0C000000 | ((0x800477B0 & 0x0FFFFFFF) >> 2)), f"unexpected @ 0x80015A84: 0x{old_b0f:08x}"
    struct.pack_into("<I", exe, va2off(0x80015A84), 0x0C000000 | ((b0_flush_va & 0x0FFFFFFF) >> 2))
    for caller in (0x80017F28, 0x80027358, 0x800273E8, 0x800274D8):
        old_w, = struct.unpack_from("<I", exe, va2off(caller))
        assert old_w == (0x0C000000 | ((0x8001A208 & 0x0FFFFFFF) >> 2)), f"unexpected @ 0x{caller:08x}: 0x{old_w:08x}"
        struct.pack_into("<I", exe, va2off(caller), 0x0C000000 | ((b0_guard_va & 0x0FFFFFFF) >> 2))

    paths.BUILD.mkdir(parents=True, exist_ok=True)
    out_bin = str(paths.OUT_BIN)
    out_cue = str(paths.OUT_CUE)
    if not exe_only:
        prepare_output(DISC_BIN, out_bin, fresh=True)
        cue_txt = Path(DISC_CUE).read_text(encoding="utf-8").replace("msh.bin", paths.OUT_BIN.name)
        Path(out_cue).write_text(cue_txt, encoding="utf-8")

    iso = IsoImage(out_bin, writable=True)
    try:
        iso.write_sectors(boot_lba, bytes(boot_exe), eof=True, zero_tail=True)
        iso.write_sectors(exe_lba, bytes(exe), eof=True, zero_tail=True)
        if cdx_updates:
            dir_updates = {}
            for fname, (lba, new_cdx) in cdx_updates.items():
                _, old_sz = fmap[f"CHR/{fname}"]
                assert len(new_cdx) <= ((old_sz + 0x7FF) & ~0x7FF), f"{fname} grew past disc sector span!"
                iso.write_sectors(lba, new_cdx, eof=True, zero_tail=True)
                dir_updates[fname] = (lba, len(new_cdx))
            n_dir = iso.update_dir_entries("CHR", dir_updates)
            assert n_dir == len(dir_updates)
        if audio_res is not None and not exe_only:
            reloc_cnt = 0
            for iso_path, blob_data in audio_res["files"].items():
                lba, old_sz = fmap[iso_path]
                old_span = ((old_sz + 2047) // 2048) * 2048
                if len(blob_data) <= old_span:
                    iso.write_sectors(lba, blob_data, eof=True, zero_tail=True)
                    if len(blob_data) != old_sz:
                        iso.set_extent(iso_path, lba, len(blob_data))
                else:
                    iso.append_file(iso_path, blob_data, update_volume=True)
                    reloc_cnt += 1
            print(f"[audio] Wrote {len(audio_res['files'])} VAB files ({reloc_cnt} enlarged .VB relocated cleanly)", flush=True)
    finally:
        iso.close()
    print(f"[done] Built {out_bin} ({'exe-only' if exe_only else f'{tot_slots} frame slots / {tot_frames} unique sprites, +{tot_tiles:,} arcade tiles'}, 0 errors!)", flush=True)


if __name__ == "__main__":
    main()
