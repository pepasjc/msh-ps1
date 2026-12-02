"""Build Marvel Super Heroes (PS1, USA SLUS_002.57 + MSH.EXE) DSM1 disc image.

  - Replaces both stock 16-mode row-delta sprite decoders (0x800451ec, 0x80045368)
    and the 16 row-mode helper functions (0x8004788c..0x80047b0c) with our fast
    in-place DSM1 decoder (asm/msh_dsm.S) + compact stock fallback for non-DSM1 CDXs.
  - Re-encodes all 12 character sprite banks (CHR/PL00..PL0B.CDX sec[3]) to DSM1
    (with [u8 len][bitstream...] per 16x16 tile), shrinking character data by ~30%
    and slashing CD-ROM battle load times while maintaining 60 FPS!
"""
from __future__ import annotations

import os
import struct
import subprocess
import sys
from pathlib import Path

import numpy as np

_TOOLS_DIR = str(Path(__file__).resolve().parent)
if _TOOLS_DIR not in sys.path:
    sys.path.insert(0, _TOOLS_DIR)

import paths
from pepa.core import config
from pepa.disc.iso import Disc
from pepa.disc.iso9660 import IsoImage, prepare_output
from pepa.engines.capcom_dsp import dsm as DSM
from pepa.engines.capcom_dsp import nsp_mid as XM

DISC_BIN = str(paths.IMAGE_BIN)
DISC_CUE = str(paths.IMAGE_CUE)
CACHE_DIR = str(paths.WORK / "dsm_cache")
BUILD_DIR = str(paths.BUILD)

T_ADDR = 0x80010000
DEC_MAIN_VA = 0x800451EC
DEC_MAIN_MAX = 0x800454E4 - DEC_MAIN_VA  # 760 B
DEC_BUF0_VA = 0x800451FC
DEC_BUF0_CALLER = 0x800468C4
QB1_HEAD_VA = 0x800454E4
QB1_HEAD_MAX = 24
QB1_VA = 0x80045AC8
QB1_MAX = 0x80045C74 - QB1_VA  # 428 B
QB0_VA = 0x80045CB0
QB0_MAX = 0x80045EF4 - QB0_VA  # 580 B
BUF10_VA = 0x80045EF4
BUF10_MAX = 0x80046C40 - BUF10_VA  # 3404 B (contiguous buf1_fn + buf0_fn + vsync_decode_ahead!)
B0GUARD_VA = 0x800477B0
B0GUARD_MAX = 0x80047860 - B0GUARD_VA  # 176 B
DEC_STOCK_VA = 0x8004788C
DEC_STOCK_MAX = 0x80047B0C - DEC_STOCK_VA  # 640 B


def decode_msh_tile(buf: bytes, off: int, prev_row: bytes) -> tuple[bytes, int, bytes]:
    flags, = struct.unpack_from("<H", buf, off)
    p = off + 2
    out = bytearray(128)
    prev = bytearray(prev_row)
    for r in range(16):
        if flags & 0x8000:
            mask = buf[p]; p += 1
            for b in range(8):
                if mask & (0x80 >> b):
                    prev[b] = buf[p]; p += 1
        flags = (flags << 1) & 0xFFFF
        out[r * 8 : r * 8 + 8] = prev
    return bytes(out), p, bytes(prev)


def try_parse_s1_desc(s1: bytes, bo: int, n_ent: int, entry_ntiles: list[int] | None = None):
    """Parse one MSH PS1 sec[1] sprite descriptor at byte offset `bo`.
    Returns (next_even_off, aux, [(x, y, eid, sz, attr), ...]) or None if invalid.
    Matches MSH.EXE 0x80045f50..0x800464a0 byte-for-byte.
    """
    if bo < 0x10 or (bo & 1) or bo + 12 > len(s1):
        return None
    n, x0, y0, aux, eid, sz_attr = struct.unpack_from("<HhhHHH", s1, bo)
    if n == 0 or n > 128 or eid >= n_ent or abs(x0) > 1024 or abs(y0) > 1024:
        return None
    sz = (sz_attr >> 8) & 0xFF
    attr = sz_attr & 0xFF
    nx = (sz & 0xF) + 1
    ny = (sz >> 4) + 1
    if entry_ntiles is not None and entry_ntiles[eid] != nx * ny:
        return None
    parts = [(x0, y0, eid, sz, attr)]
    p = bo + 12
    x, y = x0, y0
    for _ in range(1, n):
        if p + 4 > len(s1):
            return None
        dx, dy = struct.unpack_from("<bb", s1, p)
        p += 2
        if dx == 0 and dy == 0:
            if (p & 1) or p + 4 > len(s1):  # MSH.EXE uses aligned lhu for 16-bit dx, dy!
                return None
            dx, dy = struct.unpack_from("<hh", s1, p)
            p += 4
        x += dx
        y += dy
        if p + 1 > len(s1):
            return None
        did = struct.unpack_from("<b", s1, p)[0]
        p += 1
        if did == 0:
            if p + 2 > len(s1):
                return None
            eid = s1[p] | (s1[p + 1] << 8)
            p += 2
        else:
            eid = (eid + did) & 0xFFFF
        if eid >= n_ent or p + 1 > len(s1):
            return None
        szb = s1[p]
        p += 1
        if szb == 0xFF:
            if p + 2 > len(s1):
                return None
            attr = s1[p]
            sz = s1[p + 1]
            p += 2
        else:
            sz = szb
        nx = (sz & 0xF) + 1
        ny = (sz >> 4) + 1
        if entry_ntiles is not None and entry_ntiles[eid] != nx * ny:
            return None
        parts.append((x, y, eid, sz, attr))
    if p & 1:
        p += 1
    return p, aux, parts


def decode_stock_sec3_entries(s0: bytes, s1: bytes, s2: bytes, s3: bytes) -> tuple[list[list[bytes]], dict[int, tuple[int, int]]]:
    """Decode all stock sec[3] entries with EXACT per-column prev_row=0 resets.
    MSH.EXE (0x8004616c / 0x800467ac) resets 980($gp) = 0x80078bd8 (8 zero bytes)
    at the start of EVERY column (every `ny` tiles) in a part's nx x ny tile grid!
    """
    n_ent_raw = len(s2) // 4
    t2 = list(struct.unpack_from(f"<{n_ent_raw}I", s2, 0))
    n_ent = n_ent_raw
    while n_ent > 1 and t2[n_ent - 1] == 0:
        n_ent -= 1

    # Pass 1: exact tile count per sec[2] entry (byte consumption does not depend on prev_row)
    entry_ntiles = [0] * n_ent
    for e in range(n_ent):
        o0 = t2[e]
        o1 = t2[e + 1] if e + 1 < n_ent else len(s3)
        cnt = 0
        p = o0
        prev = bytes(8)
        while p + 2 <= o1:
            if e == n_ent - 1 and all(x == 0 for x in s3[p:o1]):
                break
            _, p, prev = decode_msh_tile(s3, p, prev)
            cnt += 1
        entry_ntiles[e] = cnt

    # Pass 2: collect exact (nx, ny) for every sec[2] entry from all sec[1] descriptors
    e_dims: dict[int, tuple[int, int]] = {}
    end_s1, = struct.unpack_from("<H", s1, 0)
    end_s1 = min(end_s1, len(s1))
    p = 0x10
    while p + 12 <= end_s1:
        res = try_parse_s1_desc(s1, p, n_ent, entry_ntiles)
        if res is not None:
            p_next, _aux, parts = res
            for _x, _y, eid, sz, _attr in parts:
                e_dims[eid] = ((sz & 0xF) + 1, (sz >> 4) + 1)
            p = p_next
        else:
            p += 2
    for off in range(0, len(s0) - 1, 2):
        hw, = struct.unpack_from("<H", s0, off)
        res = try_parse_s1_desc(s1, hw * 2, n_ent, entry_ntiles)
        if res is not None:
            for _x, _y, eid, sz, _attr in res[2]:
                e_dims[eid] = ((sz & 0xF) + 1, (sz >> 4) + 1)

    # Pass 3: decode every entry resetting prev = bytes(8) at every column boundary (ti % ny == 0)
    entries: list[list[bytes]] = []
    for e in range(n_ent):
        o0 = t2[e]
        o1 = t2[e + 1] if e + 1 < n_ent else len(s3)
        etiles = []
        if o1 > o0:
            _nx, ny = e_dims.get(e, (1, max(1, entry_ntiles[e])))
            prev = bytes(8)
            p = o0
            ti = 0
            while p + 2 <= o1:
                if e == n_ent - 1 and all(x == 0 for x in s3[p:o1]):
                    break
                if ti % ny == 0:
                    prev = bytes(8)
                t, p, prev = decode_msh_tile(s3, p, prev)
                etiles.append(t)
                ti += 1
        entries.append(etiles)
    return entries, e_dims


def encode_msh_sec23_dsm(idx: int, s0: bytes, s1: bytes, s2: bytes, s3: bytes, use_cache: bool = False) -> tuple[bytes, bytes]:
    """Decode all sec[3] entries (with exact column prev_row resets) and re-encode as DSM1."""
    os.makedirs(CACHE_DIR, exist_ok=True)
    c2 = os.path.join(CACHE_DIR, f"PL{idx:02X}.s2")
    c3 = os.path.join(CACHE_DIR, f"PL{idx:02X}.s3")
    if use_cache and os.path.exists(c2) and os.path.exists(c3):
        return open(c2, "rb").read(), open(c3, "rb").read()

    n_ent_raw = len(s2) // 4
    entries, _ = decode_stock_sec3_entries(s0, s1, s2, s3)
    uniq: dict[bytes, int] = {}
    u_tiles: list[bytes] = []
    for etiles in entries:
        for t in etiles:
            if t not in uniq:
                uniq[t] = len(u_tiles)
                u_tiles.append(t)

    # Train DSM1 model on unique tiles
    data = [XM.tile_ctx(t, 8) + (8,) for t in u_tiles]
    model_raw, tmap, lens, codes, choices, _hist = DSM.build_model(data, K=48, passes=3)
    out_buf = np.empty(512, np.uint8)
    u_streams: list[bytes] = []
    for i in range(len(u_tiles)):
        S, c, W = data[i]
        n = int(DSM.emit(S, W, tmap[c], choices[i], DSM.R, lens, codes, out_buf))
        assert n <= 255
        u_streams.append(bytes([n]) + out_buf[:n].tobytes())

    # Pack sec[3] = [model_raw (4-byte aligned)] + [entry streams...] + 4B tail pad
    new_s3 = bytearray(model_raw)
    if len(new_s3) & 3:
        new_s3 += bytes(4 - (len(new_s3) & 3))

    new_t2 = [0] * n_ent_raw
    for e, etiles in enumerate(entries):
        new_t2[e] = len(new_s3)
        for t in etiles:
            new_s3 += u_streams[uniq[t]]
    new_s3 += b"\x00\x00\x00\x00"
    if len(new_s3) & 15:
        new_s3 += bytes(16 - (len(new_s3) & 15))

    new_s2 = struct.pack(f"<{n_ent_raw}I", *new_t2)
    open(c2, "wb").write(new_s2)
    open(c3, "wb").write(bytes(new_s3))
    return new_s2, bytes(new_s3)


def rebuild_cdx(blob: bytes, repl: dict[int, bytes]) -> bytes:
    n_sec, = struct.unpack_from("<I", blob, 0)
    offs = list(struct.unpack_from(f"<{n_sec+1}I", blob, 4))
    secs = []
    for i in range(n_sec):
        s0 = offs[i]
        s1 = offs[i + 1] if i + 1 < len(offs) and offs[i + 1] else len(blob)
        secs.append(repl.get(i, blob[s0:s1]))
    hdr = bytearray(offs[0])
    struct.pack_into("<I", hdr, 0, n_sec)
    body = bytearray()
    cur = len(hdr)
    for i, sec in enumerate(secs):
        struct.pack_into("<I", hdr, 4 + i * 4, cur)
        body += sec
        pad = (-len(sec)) & 15
        if pad:
            body += bytes(pad)
        cur += len(sec) + pad
    if 4 + n_sec * 4 < len(hdr):
        struct.pack_into("<I", hdr, 4 + n_sec * 4, cur)
    return bytes(hdr) + bytes(body)


def assemble_msh_dsm() -> dict:
    mips = config.mips_prefix()
    gcc, ld, objcopy, nm = mips + "gcc", mips + "ld", mips + "objcopy", mips + "nm"
    paths.WORK.mkdir(parents=True, exist_ok=True)
    src_dsm = str(paths.ASM / "msh_dsm.S")
    src_spd = str(paths.ASM / "msh_speed.S")
    src_b1  = str(paths.ASM / "msh_buf1.S")
    src_b0  = str(paths.ASM / "msh_buf0_ahead.S")
    obj_dsm = str(paths.WORK / "msh_dsm.o")
    obj_spd = str(paths.WORK / "msh_speed.o")
    obj_b1  = str(paths.WORK / "msh_buf1.o")
    obj_b0  = str(paths.WORK / "msh_buf0_ahead.o")
    ld_s = str(paths.WORK / "msh_engine.ld")
    elf = str(paths.WORK / "msh_engine.elf")
    open(ld_s, "w").write(f"""
SECTIONS {{
  .text.main     0x{DEC_MAIN_VA:08x} : {{ *(.text.main) }}
  .text.qb1_head 0x{QB1_HEAD_VA:08x} : {{ *(.text.qb1_head) }}
  .text.qb1      0x{QB1_VA:08x}      : {{ *(.text.qb1) }}
  .text.qb0      0x{QB0_VA:08x}      : {{ *(.text.qb0) *(.text.extra) }}
  .text.buf10    0x{BUF10_VA:08x}    : {{ *(.text.buf1) *(.text.buf0) }}
  .text.b0guard  0x{B0GUARD_VA:08x}  : {{ *(.text.b0guard) }}
  .text.stock    0x{DEC_STOCK_VA:08x}: {{ *(.text.stock) *(.text.b1sync) }}
}}
""")
    subprocess.run([gcc, "-c", "-march=r3000", "-EL", "-G0", src_dsm, "-o", obj_dsm], check=True)
    subprocess.run([gcc, "-c", "-march=r3000", "-EL", "-G0", src_spd, "-o", obj_spd], check=True)
    subprocess.run([gcc, "-c", "-march=r3000", "-EL", "-G0", src_b1,  "-o", obj_b1],  check=True)
    subprocess.run([gcc, "-c", "-march=r3000", "-EL", "-G0", src_b0,  "-o", obj_b0],  check=True)
    subprocess.run([ld, "-T", ld_s, obj_dsm, obj_spd, obj_b1, obj_b0, "-o", elf], check=True)

    specs = [
        ("main",     ".text.main",     DEC_MAIN_VA,  DEC_MAIN_MAX),
        ("qb1_head", ".text.qb1_head", QB1_HEAD_VA,  QB1_HEAD_MAX),
        ("qb1",      ".text.qb1",      QB1_VA,       QB1_MAX),
        ("qb0",      ".text.qb0",      QB0_VA,       QB0_MAX),
        ("buf10",    ".text.buf10",    BUF10_VA,     BUF10_MAX),
        ("b0guard",  ".text.b0guard",  B0GUARD_VA,   B0GUARD_MAX),
        ("stock",    ".text.stock",    DEC_STOCK_VA, DEC_STOCK_MAX),
    ]
    caves = {}
    summary = []
    for key, sec, va, lim in specs:
        bf = str(paths.WORK / f"msh_eng_{key}.bin")
        subprocess.run([objcopy, "-O", "binary", "-j", sec, elf, bf], check=True)
        blob = open(bf, "rb").read()
        assert len(blob) <= lim, f"{sec} too large: {len(blob)} > {lim}"
        caves[key] = (va, blob)
        summary.append(f"{key}={len(blob)}/{lim}B")
    syms = {}
    for line in subprocess.check_output([nm, elf], text=True).splitlines():
        parts = line.split()
        if len(parts) >= 3:
            syms[parts[2]] = int(parts[0], 16)
    print("[asm] " + " | ".join(summary))
    return {"caves": caves, "syms": syms}


def main():
    eng = assemble_msh_dsm()
    d = Disc(DISC_BIN)
    fmap = {full: (lba, sz) for full, lba, sz, fl in d.walk() if not (fl & 2)}

    # 1. Re-encode all 12 character CDX files to DSM1
    cdx_updates: dict[str, tuple[int, bytes]] = {}
    tot_old = tot_new = 0
    for idx in range(12):
        fname = f"PL{idx:02X}.CDX"
        full = f"CHR/{fname}"
        lba, old_sz = fmap[full]
        blob = d.read(lba, old_sz)
        n_sec, = struct.unpack_from("<I", blob, 0)
        offs = list(struct.unpack_from(f"<{n_sec+1}I", blob, 4))
        s0 = blob[offs[0]:offs[1]]
        s1 = blob[offs[1]:offs[2]]
        s2 = blob[offs[2]:offs[3]]
        s3 = blob[offs[3]:offs[4]]
        new_s2, new_s3 = encode_msh_sec23_dsm(idx, s0, s1, s2, s3)
        new_cdx = rebuild_cdx(blob, {2: new_s2, 3: new_s3})
        assert len(new_cdx) <= old_sz
        cdx_updates[fname] = (lba, new_cdx)
        tot_old += old_sz; tot_new += len(new_cdx)
        print(f"  {fname}: {old_sz:6d} -> {len(new_cdx):6d} B (-{100*(1-len(new_cdx)/old_sz):4.1f}%, saves {old_sz-len(new_cdx):6d} B)")
    print(f"  TOTAL 12 CDXs: {tot_old:,} -> {tot_new:,} B (-{100*(1-tot_new/tot_old):.1f}%, saves {tot_old-tot_new:,} B!)")
    d.close()

    # 2. Patch MSH.EXE
    exe_lba, exe_sz = fmap["MSH.EXE"]
    with Disc(DISC_BIN) as rd:
        exe = bytearray(rd.read(exe_lba, exe_sz))

    def va2off(va: int) -> int:
        return 0x800 + (va - T_ADDR)

    for _key, (va, blob) in eng["caves"].items():
        exe[va2off(va) : va2off(va) + len(blob)] = blob
    old_jal, = struct.unpack_from("<I", exe, va2off(DEC_BUF0_CALLER))
    assert old_jal == (0x0C000000 | ((0x80045368 & 0x0FFFFFFF) >> 2)), f"unexpected 0x{old_jal:08x}"
    struct.pack_into("<I", exe, va2off(DEC_BUF0_CALLER), 0x0C000000 | ((DEC_BUF0_VA & 0x0FFFFFFF) >> 2))

    # 3. Write build/msh_dsm.bin + .cue
    paths.BUILD.mkdir(parents=True, exist_ok=True)
    out_bin = str(paths.BUILD / "msh_dsm.bin")
    out_cue = str(paths.BUILD / "msh_dsm.cue")
    prepare_output(DISC_BIN, out_bin, fresh=True)
    cue_txt = Path(DISC_CUE).read_text(encoding="utf-8").replace("msh.bin", "msh_dsm.bin")
    Path(out_cue).write_text(cue_txt, encoding="utf-8")

    iso = IsoImage(out_bin, writable=True)
    try:
        iso.write_sectors(exe_lba, bytes(exe), eof=True, zero_tail=True)
        dir_updates = {}
        for fname, (lba, new_cdx) in cdx_updates.items():
            iso.write_sectors(lba, new_cdx, eof=True, zero_tail=True)
            dir_updates[fname] = (lba, len(new_cdx))
        n_dir = iso.update_dir_entries("CHR", dir_updates)
        assert n_dir == len(dir_updates)
    finally:
        iso.close()
    print(f"[done] Built {out_bin} (12 CDXs updated, MSH.EXE patched!)")


if __name__ == "__main__":
    main()
