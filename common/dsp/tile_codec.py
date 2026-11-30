"""Unified COTA PS1 sprite bank encoders: DSM1 (fast) and DSX (dense DSH1+LUT).

Both formats share the exact same 8-byte COTA bank prefix and 12-byte-per-8-tiles
index table layout so tools/cota_dsm.S dispatches both with one shared path:
  +0x00 u32 base_tile_id (little-endian)
  +0x04 u32 ntiles (big-endian, matches Probe header)
  +0x08 u32 magic ('DSM1' = 0x314d5344, or 'DSH1' = 0x31485344)
  +0x0c u32 idx_off (offset from +0x08 to 12-byte-per-8-tiles index table)
  ... model ...
  +0x08 + idx_off: ceil(ntiles / 8) records of (u32 base_stream_off, u8 len[8])
  ... compressed tile streams (+ 4 bytes zero tail padding for safe refill) ...
"""
from __future__ import annotations
import os, sys, struct
import numpy as np

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "common", "dsp"))
sys.path.insert(0, os.path.join(ROOT, "tools"))

import dsm as DSM
import dsh as DSH
import dsx as DSX
import nsp_mid as XM


def _pack_index_and_streams(base_tile_id: int, model_bytes: bytes, tile_streams: list[bytes],
                            gap_before: int | None = None, tail_bytes: bytes = b"") -> bytes:
    """Append 4-byte aligned 12-byte-per-8-tiles index table + concatenated streams.
    If `gap_before` is given, keeps `tail_bytes` at exact byte offset `gap_before` from the
    start of the 8-byte blob header (jumping any overflowing 8-tile blocks cleanly over `tail_bytes`!)."""
    ntiles = len(tile_streams)
    pad = (-len(model_bytes)) % 4
    body = bytearray(model_bytes) + bytes(pad)
    idx_off = len(body)
    nblk = (ntiles + 7) // 8
    stream_base = idx_off + nblk * 12

    # Note: offsets in body are relative to blob+8 ($a3).
    # So `gap_before` relative to blob+0 is `gap_body = gap_before - 8` relative to $a3!
    gap_body = (gap_before - 8) if gap_before is not None else None
    if gap_body is not None:
        assert stream_base <= gap_body, f"Model+index ({stream_base}) exceeds gap_body ({gap_body})"

    idx_buf = bytearray()
    streams_pre = bytearray()
    streams_post = bytearray()
    jumped = False
    cur_off = stream_base

    for b in range(nblk):
        t0 = b * 8
        blk_streams = []
        lens = []
        for j in range(8):
            idx = t0 + j
            if idx < ntiles:
                st = tile_streams[idx]
                assert len(st) <= 255, f"tile {idx} compressed len {len(st)} > 255"
                lens.append(len(st))
                blk_streams.append(st)
            else:
                lens.append(0)
        blk_bytes = b"".join(blk_streams)

        if gap_body is not None and not jumped and (cur_off + len(blk_bytes) + 4) > gap_body:
            # Pad pre-tail region to exact gap_body, place tail_bytes untouched, continue after tail!
            jumped = True
            cur_off = gap_body + len(tail_bytes)

        idx_buf += struct.pack("<I8B", cur_off, *lens)
        if jumped:
            streams_post += blk_bytes
        else:
            streams_pre += blk_bytes
        cur_off += len(blk_bytes)

    struct.pack_into("<I", body, 4, idx_off)
    if gap_body is None:
        body += idx_buf + streams_pre + b"\x00\x00\x00\x00"
    else:
        pre_total = stream_base + len(streams_pre)
        assert pre_total <= gap_body, f"pre_total {pre_total} > gap_body {gap_body}"
        body += idx_buf + streams_pre + bytes(gap_body - pre_total) + tail_bytes
        if jumped:
            body += streams_post + b"\x00\x00\x00\x00"
    return struct.pack("<I", base_tile_id) + struct.pack(">I", ntiles) + bytes(body)


def encode_dsm1(tiles: list[bytes], base_tile_id: int, K: int = 48, passes: int = 3,
                gap_before: int | None = None, tail_bytes: bytes = b"") -> bytes:
    """Encode list of 128-byte PS1 4bpp tiles into a COTA DSM1 bank."""
    uniq: dict[bytes, int] = {}
    u_tiles: list[bytes] = []
    t_map: list[int] = []
    for t in tiles:
        assert len(t) == 128
        idx = uniq.get(t)
        if idx is None:
            idx = len(u_tiles)
            uniq[t] = idx
            u_tiles.append(t)
        t_map.append(idx)

    data = [XM.tile_ctx(t, 8) + (8,) for t in u_tiles]
    model_raw, tmap, lens, codes, choices, _hist = DSM.build_model(data, K=K, passes=passes)

    out_buf = np.empty(512, np.uint8)
    u_streams: list[bytes] = []
    for i in range(len(u_tiles)):
        S, c, W = data[i]
        n = int(DSM.emit(S, W, tmap[c], choices[i], DSM.R, lens, codes, out_buf))
        u_streams.append(out_buf[:n].tobytes())

    tile_streams = [u_streams[idx] for idx in t_map]
    return _pack_index_and_streams(base_tile_id, bytes(model_raw), tile_streams, gap_before, tail_bytes)


def encode_dsx(tiles: list[bytes], base_tile_id: int, K: int = 256, C1: int = 256, passes: int = 3,
               gap_before: int | None = None, tail_bytes: bytes = b"") -> bytes:
    """Encode list of 128-byte PS1 4bpp tiles into a COTA DSX (DSH1+LUT, 0 header bits) bank."""
    uniq: dict[bytes, int] = {}
    u_tiles: list[bytes] = []
    t_map: list[int] = []
    for t in tiles:
        assert len(t) == 128
        idx = uniq.get(t)
        if idx is None:
            idx = len(u_tiles)
            uniq[t] = idx
            u_tiles.append(t)
        t_map.append(idx)

    data = [DSH.tile_ctx(t, 8) + (16,) for t in u_tiles]
    model_dsh, lens, codes, tabs, choices, ntab, nc1 = DSH.build_model(data, K=K, C1=C1, passes=passes)

    classes, tables, tofs, recs, rec_lo, rec_hi = DSX.records(model_dsh)
    m1 = DSX.O_TOFS + 2 * tables
    model = bytearray(model_dsh[:m1]) + bytes(16 * tables) + model_dsh[m1:rec_lo]
    ntofs = [0] * tables
    for t in sorted(range(tables), key=lambda t: tofs[t]):
        cnt, sym = recs[t]
        lt, k4, s4 = DSX.lut(cnt, sym)
        lo = m1 + 16 * (tables - 1 - t)
        model[lo:lo + 16] = lt
        model += bytes((k4, s4)) + bytes(reversed(cnt + [0] * (DSX.MAXLEN - len(cnt)))) + sym
        ntofs[t] = len(model) - len(sym)
    struct.pack_into("<%dH" % tables, model, DSX.O_TOFS, *ntofs)
    struct.pack_into("<H", model, 8, classes | 0x8000)
    assert len(model) < 0x10000, f"DSX model overflow: {len(model)}"

    empty_tail = np.empty(0, np.int64)
    out_buf = np.empty(512, np.uint8)
    u_streams: list[bytes] = []
    for i in range(len(u_tiles)):
        S = data[i][0]
        n = int(DSH.enc_tile(S, 0, 0, empty_tail, tabs[i], lens, codes, DSH.R16, choices[i], out_buf))
        u_streams.append(out_buf[:n].tobytes())

    tile_streams = [u_streams[idx] for idx in t_map]
    return _pack_index_and_streams(base_tile_id, bytes(model), tile_streams, gap_before, tail_bytes)
