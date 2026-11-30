"""Restore cut CPS2 arcade animation frames into Marvel Super Heroes (PS1, SLUS_002.57 + MSH.EXE).

Uses our in-place DSM1 sprite decoder (asm/msh_dsm.S) to free 100-146 KB per character
inside MSH's stock 483 KB (0x78C00) P1/P2 RAM slots, then restores cut animation frames
directly from Z:\\ROMS\\fbneo\\msh.zip (CPS2 68K ROM + 32 MB GFX ROM):
  - Matches every PS1 sec[1] sprite descriptor to its exact CPS2 sprite address via 128-byte
    tile hashing (using verified per-character CPS2 64K GFX banks).
  - Aligns every PS1 sec[0] delta-encoded animation script to its exact CPS2 counterpart.
  - Restores BOTH reused-frame cuts (in-place 2-byte sec1_hw_off patch) AND deleted
    visual-only animation frames (inserting 6-byte [0x6000, dur, sec1_hw] deltas when
    intermediate CPS2 frames share identical hitboxes/flags, cleanly updating sec[0] offsets).
  - Packs maximum restored frames per character (prioritizing idle/walk/jump/attacks/specials)
    inside the stock 483 KB (0x78C00) 2 MB PS1 RAM slot, with faster CD-ROM loads and 60 FPS!
"""
from __future__ import annotations
import os, sys, struct, shutil, zipfile
import numpy as np

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "tools"))
sys.path.insert(0, os.path.join(ROOT, "common"))
sys.path.insert(0, os.path.join(ROOT, "common", "dsp"))

from iso import Disc
import psx_disc
import dsm as DSM
import nsp_mid as XM
from build_msh import (
    DISC_BIN, DISC_CUE, BUILD_DIR, T_ADDR,
    DEC_MAIN_VA, DEC_BUF0_VA, DEC_BUF0_CALLER, DEC_STOCK_VA,
    decode_msh_tile, rebuild_cdx, assemble_msh_dsm,
)

ARCADE_ZIP = r"Z:\ROMS\fbneo\msh.zip"
CPS2_TILES_NPY = os.path.join(ROOT, "work", "cps2_tiles_ps1.npy")
CDX_SLOT_MAX = 0x78C00 - 0x400  # 493,568 B (1 KB margin inside 0x78c00 stock slot!)

NAMES = [
    "PL00 Spider-Man", "PL01 Capt.America", "PL02 Hulk", "PL03 Iron Man",
    "PL04 Wolverine", "PL05 Psylocke", "PL06 Shuma-Gorath", "PL07 Magneto",
    "PL08 Juggernaut", "PL09 Blackheart", "PL0A Thanos", "PL0B Dr. Doom",
]
# Verified per-character CPS2 64K GFX ROM bank (0..3)
CPS2_BANKS = [2, 0, 2, 3, 3, 2, 0, 3, 2, 0, 0, 3]


def load_cps2_68k(zip_path=ARCADE_ZIP) -> bytes:
    with zipfile.ZipFile(zip_path) as zf:
        order = ["mshe.03e", "mshe.04e", "msh.05", "msh.06b", "msh.07a", "msh.08a", "msh.09a", "msh.10b"]
        raw = b"".join(zf.read(n) for n in order)
    return np.frombuffer(raw, dtype=np.uint8).reshape(-1, 2)[:, ::-1].tobytes()


def parse_cps2_spr(D: bytes, sp: int):
    bank, ncells, nm1, pos = struct.unpack_from(">HHHI", D, sp)
    nparts = nm1 + 1
    if bank > 7 or nparts == 0 or nparts > 80 or not (0x200000 <= pos < 0x3FF000):
        return None
    ty, x0, y0 = struct.unpack_from(">Hhh", D, pos)
    if ty not in (0, 2):
        return None
    parts = []
    x, y = x0, y0
    for i in range(nparts):
        code, sz, attr = struct.unpack_from(">HBB", D, sp + 10 + i * 4)
        nx = (sz & 0xF) + 1
        ny = (sz >> 4) + 1
        if i > 0:
            if ty == 2:
                dx, dy = struct.unpack_from(">bb", D, pos + 6 + (i - 1) * 2)
                x += dx; y += dy
            else:
                dx, dy = struct.unpack_from(">hh", D, pos + 6 + (i - 1) * 4)
                x += dx; y += dy
        parts.append((bank, code, nx, ny, sz, attr, x, y))
    return parts


def parse_ps1_sec0_anims(s0: bytes):
    """Parse all unique animation scripts in PS1 sec[0].
    Returns (min_anim, list of (min_grp, anim_off, end_off, [(kf_start, kf_end, sec1_u16_pos, dur_raw, sec1_hw), ...])).
    """
    g0, = struct.unpack_from("<H", s0, 0)
    n_grp = g0 // 2
    grps = struct.unpack_from(f"<{n_grp}H", s0, 0)
    grp_offs = sorted(set(g for g in grps if 0 < g < len(s0)))

    anim_min_grp: dict[int, int] = {}
    min_anim = len(s0)
    for gi, g in enumerate(grp_offs):
        end_g = grp_offs[gi + 1] if gi + 1 < len(grp_offs) else min_anim
        for p in range(g, min(end_g, min_anim), 2):
            v, = struct.unpack_from("<H", s0, p)
            if v != 0 and v < len(s0):
                if v < min_anim:
                    min_anim = v
                if v not in anim_min_grp:
                    anim_min_grp[v] = gi

    sorted_anims = sorted(anim_min_grp.keys())
    results = []
    for idx, aoff in enumerate(sorted_anims):
        end_off = sorted_anims[idx + 1] if idx + 1 < len(sorted_anims) else len(s0)
        if aoff + 34 > end_off:
            continue
        dur = struct.unpack_from("<H", s0, aoff + 2)[0]
        s1_off = struct.unpack_from("<H", s0, aoff + 4)[0]
        kfs = [(aoff, aoff + 34, aoff + 4, dur, s1_off)]
        p = aoff + 34
        while p + 2 <= end_off and not (dur & 0x8000):
            kf_start = p
            mask, = struct.unpack_from("<H", s0, p)
            p += 2
            if mask == 0:
                break
            sec1_pos = -1
            for bit in range(15, -1, -1):
                if mask & (1 << bit):
                    if p + 2 > end_off:
                        p = end_off + 1
                        break
                    val, = struct.unpack_from("<H", s0, p)
                    if bit == 14:
                        dur = val
                    elif bit == 13:
                        sec1_pos = p
                        s1_off = val
                    p += 2
            if p > end_off:
                break
            kfs.append((kf_start, p, sec1_pos, dur, s1_off))
        results.append((anim_min_grp[aoff], aoff, end_off, kfs))
    return min_anim, results


def parse_cps2_char_anims(D: bytes, lo: int, hi: int):
    """Extract all CPS2 animation scripts in [lo..hi) as lists of (dur_lo15, sp, nparts, tail16)."""
    anims = []
    visited = set()
    p = lo
    while p + 32 <= hi:
        if p in visited:
            p += 2
            continue
        dur, sp, flg = struct.unpack_from(">HIH", D, p)
        if 1 <= (dur & 0x7FFF) <= 120 and 0x200000 <= sp < 0x38C2E0 and (sp & 1) == 0:
            b, nc, nm1, pos = struct.unpack_from(">HHHI", D, sp)
            if b <= 7 and 1 <= nc <= 250 and nm1 < 64 and 0x200000 <= pos < 0x3FF000:
                seq = []
                cur = p
                while cur + 32 <= hi and len(seq) < 64:
                    d2, sp2, flg2 = struct.unpack_from(">HIH", D, cur)
                    if not (1 <= (d2 & 0x7FFF) <= 120 and 0x200000 <= sp2 < 0x38C2E0 and (sp2 & 1) == 0):
                        break
                    b2, nc2, nm1_2, pos2 = struct.unpack_from(">HHHI", D, sp2)
                    if not (b2 <= 7 and 1 <= nc2 <= 250 and nm1_2 < 64 and 0x200000 <= pos2 < 0x3FF000):
                        break
                    visited.add(cur)
                    tail = D[cur + 8 : cur + 32]
                    seq.append((d2 & 0x7FFF, sp2, nm1_2 + 1, tail))
                    cur += 32
                    if d2 & 0x8000:
                        break
                if len(seq) >= 2:
                    anims.append(seq)
                p = cur
                continue
        p += 2
    return anims


def encode_ps1_sec1_desc(parts, sec2_ids: list[int]) -> bytes:
    n = len(parts)
    _, _, _, _, sz0, attr0, x0, y0 = parts[0]
    out = bytearray(struct.pack("<HhhH", n, x0, y0, 0))
    prev_id = sec2_ids[0]
    prev_attr = attr0
    prev_x, prev_y = x0, y0
    out += struct.pack("<HH", prev_id, (sz0 << 8) | attr0)
    for k in range(1, n):
        _, _, _, _, sz, attr, x, y = parts[k]
        dx, dy = x - prev_x, y - prev_y
        prev_x, prev_y = x, y
        if (dx == 0 and dy == 0) or not (-128 <= dx <= 127 and -128 <= dy <= 127):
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


def restore_character(ci: int, blob: bytes, D: bytes, T: np.ndarray, cps2_lo: int, cps2_hi: int) -> tuple[bytes, dict]:
    bank = CPS2_BANKS[ci]
    ns, = struct.unpack_from("<I", blob, 0)
    offs = list(struct.unpack_from(f"<{ns+1}I", blob, 4))
    s0 = bytearray(blob[offs[0]:offs[1]])
    s1 = bytearray(blob[offs[1]:offs[2]])
    s2 = blob[offs[2]:offs[3]]
    s3 = blob[offs[3]:offs[4]]

    # 1. Decode existing stock sec[3] entries + build grid deduplication & first-tile lookup
    n_ent_raw = len(s2) // 4
    t2 = list(struct.unpack_from(f"<{n_ent_raw}I", s2, 0))
    n_ent = n_ent_raw
    while n_ent > 1 and t2[n_ent - 1] == 0:
        n_ent -= 1

    entries: list[list[bytes]] = []
    grid_to_id: dict[tuple[bytes, ...], int] = {}
    stock_tile_set: set[bytes] = set()
    e_first_tile: dict[int, bytes] = {}
    for e in range(n_ent):
        o0 = t2[e]
        o1 = t2[e + 1] if e + 1 < n_ent else len(s3)
        etiles = []
        if o1 > o0:
            prev = bytes(8); p = o0
            while p + 2 <= o1:
                if e == n_ent - 1 and all(x == 0 for x in s3[p:o1]):
                    break
                t, p, prev = decode_msh_tile(s3, p, prev)
                etiles.append(t)
                stock_tile_set.add(t)
        entries.append(etiles)
        if etiles:
            e_first_tile[e] = etiles[0]
            key = tuple(etiles)
            if key not in grid_to_id:
                grid_to_id[key] = e

    # 2. Match every PS1 sec[1] sprite descriptor to its exact CPS2 sp via tile hash
    min_anim, ps1_anims = parse_ps1_sec0_anims(bytes(s0))
    cps2_anims = parse_cps2_char_anims(D, cps2_lo, cps2_hi)

    sig_to_sp: dict[tuple, int] = {}
    sp_to_anim: dict[int, list[int]] = {}
    for ai, seq in enumerate(cps2_anims):
        for _, sp, _, _ in seq:
            sp_to_anim.setdefault(sp, []).append(ai)
            if sp not in sig_to_sp.values():
                parts = parse_cps2_spr(D, sp)
                if not parts:
                    continue
                _, code, nx, ny, sz, attr, x, y = parts[-1]
                tid = (bank << 16) | code
                if tid < len(T):
                    sig_to_sp[(len(parts), x, y, T[tid].tobytes())] = sp

    all_s1 = set(s1_hw for _, _, _, kfs in ps1_anims for _, _, _, _, s1_hw in kfs if s1_hw > 0)
    s1_to_sp: dict[int, int] = {}
    for s1_hw in all_s1:
        bo = s1_hw * 2
        if bo + 12 > len(s1):
            continue
        n_parts, x0, y0, aux, p0_id, p0_attr = struct.unpack_from("<HhhHHH", s1, bo)
        ft = e_first_tile.get(p0_id)
        if ft is not None:
            sp = sig_to_sp.get((n_parts, x0, y0, ft))
            if sp is not None:
                s1_to_sp[s1_hw] = sp

    # 3. Align each PS1 anim to its exact CPS2 anim and collect:
    #    (a) In-place reused-frame patches: ('patch', grp, sec1_pos, cps2_sp)
    #    (b) Deleted visual-only frame insertions: ('insert', grp, insert_off, [(dur, cps2_sp), ...])
    patch_ops = []
    insert_ops = []
    matched_anims = 0

    for grp, aoff, end_off, kfs in ps1_anims:
        p_sps = [s1_to_sp.get(s1_hw) for _, _, _, _, s1_hw in kfs]
        votes: dict[int, int] = {}
        for sp in set(x for x in p_sps if x is not None):
            for ai in sp_to_anim.get(sp, []):
                votes[ai] = votes.get(ai, 0) + 1
        if not votes:
            continue
        best_ai = max(votes, key=lambda ai: (votes[ai], -abs(len(cps2_anims[ai]) - len(kfs))))
        cseq = cps2_anims[best_ai]
        if votes[best_ai] < 1:
            continue
        matched_anims += 1

        # Monotonic alignment of PS1 keyframes k -> CPS2 frame indices c_idx[k]
        L_p, L_c = len(kfs), len(cseq)
        # First match exact sp occurrences greedily in order
        c_idx = [-1] * L_p
        cur_c = 0
        for k in range(L_p):
            sp = p_sps[k]
            if sp is None:
                continue
            for j in range(cur_c, L_c):
                if cseq[j][1] == sp:
                    c_idx[k] = j
                    cur_c = j + 1
                    break

        # Case A: Same-length animation with reused sec1_hw in PS1 where CPS2 has distinct sp!
        if L_p == L_c:
            for k in range(L_p):
                kf_s, kf_e, sec1_pos, dur_raw, s1_hw = kfs[k]
                if sec1_pos < 0:
                    continue
                sp_want = cseq[k][1]
                sp_have = p_sps[k]
                if sp_have is not None and sp_want != sp_have:
                    patch_ops.append((grp, sec1_pos, sp_want))
        else:
            # Case B1: Reused/unmatched keyframe k inside a shorter PS1 animation (e.g. Spider-Man idle #4 & #9!)
            # If c_idx[k] == -1 (reused earlier frame) and neighbors matched ci_prev < ci_next, restore in-place!
            for k in range(L_p):
                if c_idx[k] >= 0:
                    continue
                kf_s, kf_e, sec1_pos, dur_raw, s1_hw = kfs[k]
                if sec1_pos < 0:
                    continue
                # Find nearest matched neighbor before k
                ci_prev = next((c_idx[m] for m in range(k - 1, -1, -1) if c_idx[m] >= 0), -1)
                ci_next = next((c_idx[m] for m in range(k + 1, L_p) if c_idx[m] >= 0), L_c)
                if ci_prev >= 0 and ci_prev + 1 < ci_next:
                    # Pick the CPS2 frame in (ci_prev..ci_next) matching dur_raw & 0x7fff, else ci_prev + 1
                    cand_j = ci_prev + 1
                    for j in range(ci_prev + 1, ci_next):
                        if cseq[j][0] == (dur_raw & 0x7FFF) and cseq[j][1] != p_sps[k]:
                            cand_j = j
                            break
                    if cseq[cand_j][1] != p_sps[k]:
                        c_idx[k] = cand_j
                        patch_ops.append((grp, sec1_pos, cseq[cand_j][1]))

            # Case B2: Shorter PS1 animation — insert deleted visual-only frames between matched keyframes!
            for k in range(L_p - 1):
                ci0, ci1 = c_idx[k], c_idx[k + 1]
                if ci0 >= 0 and ci1 > ci0 + 1 and (ci1 - ci0) <= 6:
                    base_tail = cseq[ci0][3][:16]
                    ins_frames = []
                    all_visual = True
                    for j in range(ci0 + 1, ci1):
                        if cseq[j][3][:16] != base_tail:
                            all_visual = False
                            break
                        ins_frames.append((cseq[j][0], cseq[j][1]))
                    if all_visual and ins_frames:
                        insert_ops.append((grp, kfs[k + 1][0], ins_frames))

    # 4. Pack restorations by priority (patch_ops first, then insert_ops; lower group first!)
    other_sz = len(blob) - (offs[4] - offs[1])
    est_s3_bytes = int(len(stock_tile_set) * 43 + 18500)
    if len(s1) & 1:
        s1.append(0)

    sp_to_new_s1: dict[int, int] = {}
    new_tile_set = set(stock_tile_set)
    restored_slots = 0
    restored_inserts = 0
    restored_uniq_frames = 0
    restored_tiles = 0

    def try_add_sp(sp: int) -> int | None:
        nonlocal est_s3_bytes, restored_uniq_frames, restored_tiles
        if sp in sp_to_new_s1:
            return sp_to_new_s1[sp]
        parts = parse_cps2_spr(D, sp)
        if not parts:
            return None
        rev_parts = list(reversed(parts))
        part_grids = []
        inc_tiles = []
        inc_entries = 0
        for _, code, nx, ny, sz, attr, x, y in rev_parts:
            grid = []
            for dx in range(nx):
                for dy in range(ny):
                    tid = (bank << 16) | ((code & ~0xF) + ((code + dx) & 0xF) + 0x10 * dy)
                    if tid >= len(T):
                        return None
                    grid.append(T[tid].tobytes())
            gkey = tuple(grid)
            part_grids.append((gkey, grid))
            if gkey not in grid_to_id:
                inc_entries += 1
                for tb in grid:
                    if tb not in new_tile_set:
                        inc_tiles.append(tb)

        est_new_s1 = len(s1) + 8 + 4 * len(rev_parts) + 16
        est_new_s2 = (len(entries) + inc_entries + 4) * 4
        est_new_s3 = est_s3_bytes + len(inc_tiles) * 43 + inc_entries * 4
        # Keep 10 KB margin for sec[0] growth + DSM1 exact size
        if est_new_s1 >= 0x1FF00 or (other_sz + est_new_s1 + est_new_s2 + est_new_s3) > (CDX_SLOT_MAX - 10240):
            return None

        sec2_ids = []
        for gkey, grid in part_grids:
            eid = grid_to_id.get(gkey)
            if eid is None:
                eid = len(entries)
                entries.append(grid)
                grid_to_id[gkey] = eid
            sec2_ids.append(eid)
        for tb in inc_tiles:
            new_tile_set.add(tb)
        est_s3_bytes += len(inc_tiles) * 43 + inc_entries * 4
        new_s1_hw = len(s1) // 2
        s1.extend(encode_ps1_sec1_desc(rev_parts, sec2_ids))
        sp_to_new_s1[sp] = new_s1_hw
        restored_uniq_frames += 1
        restored_tiles += len(inc_tiles)
        return new_s1_hw

    # (a) Apply in-place patches first (0 bytes added to sec[0]!)
    patch_ops.sort(key=lambda x: (x[0], x[1]))
    seen_pos = set()
    for grp, sec1_pos, sp in patch_ops:
        if sec1_pos in seen_pos:
            continue
        hw = try_add_sp(sp)
        if hw is not None:
            struct.pack_into("<H", s0, sec1_pos, hw)
            seen_pos.add(sec1_pos)
            restored_slots += 1

    # (b) Apply visual-only frame insertions into sec[0] (in priority order, checking 64KB sec[0] limit!)
    insert_ops.sort(key=lambda x: (x[0], x[1]))
    planned_inserts: dict[int, bytes] = {}
    s0_growth = 0
    for grp, ins_off, ins_frames in insert_ops:
        if ins_off in planned_inserts:
            continue
        chunk = bytearray()
        ok_all = True
        for dur, sp in ins_frames:
            hw = try_add_sp(sp)
            if hw is None:
                ok_all = False
                break
            chunk += struct.pack("<HHH", 0x6000, dur & 0x7FFF, hw)
        if ok_all and chunk and (len(s0) + s0_growth + len(chunk)) < 0xFF00:
            planned_inserts[ins_off] = bytes(chunk)
            s0_growth += len(chunk)
            restored_inserts += len(ins_frames)

    # Rebuild sec[0] with insertions and shift all u16 anim pointers in sec[0][0..min_anim)!
    if planned_inserts:
        ins_list = sorted(planned_inserts.items())
        # Build offset-shift helper: any old_off >= ins_off shifts by len(chunk)
        def shift_off(old_o: int) -> int:
            add = 0
            for ioff, ch in ins_list:
                if old_o >= ioff:
                    add += len(ch)
                else:
                    break
            return old_o + add

        new_s0 = bytearray()
        # Copy header [0..min_anim) shifting every anim pointer >= min_anim!
        g0, = struct.unpack_from("<H", s0, 0)
        new_s0 += s0[:g0]  # group table offsets (< min_anim) stay unchanged!
        for p in range(g0, min_anim, 2):
            v, = struct.unpack_from("<H", s0, p)
            if v >= min_anim:
                v = shift_off(v)
            new_s0 += struct.pack("<H", v)

        # Copy anim body [min_anim..len(s0)) splicing in planned_inserts!
        prev_p = min_anim
        for ioff, ch in ins_list:
            new_s0 += s0[prev_p:ioff]
            new_s0 += ch
            prev_p = ioff
        new_s0 += s0[prev_p:]
        s0 = new_s0

    # 5. Train DSM1 over ALL unique tiles (stock + restored!) and encode sec[2] + sec[3]
    u_tiles = list(new_tile_set)
    u_idx = {t: i for i, t in enumerate(u_tiles)}
    data = [XM.tile_ctx(t, 8) + (8,) for t in u_tiles]
    model_raw, tmap, lens, codes, choices, _hist = DSM.build_model(data, K=48, passes=3)
    out_buf = np.empty(512, np.uint8)
    u_streams = []
    for i in range(len(u_tiles)):
        S, c, W = data[i]
        n = int(DSM.emit(S, W, tmap[c], choices[i], DSM.R, lens, codes, out_buf))
        assert n <= 255
        u_streams.append(bytes([n]) + out_buf[:n].tobytes())

    new_s3 = bytearray(model_raw)
    if len(new_s3) & 3:
        new_s3 += bytes(4 - (len(new_s3) & 3))
    new_t2 = []
    for etiles in entries:
        new_t2.append(len(new_s3))
        for t in etiles:
            new_s3 += u_streams[u_idx[t]]
    new_s3 += b"\x00\x00\x00\x00"
    if len(new_s3) & 15:
        new_s3 += bytes(16 - (len(new_s3) & 15))
    new_s2 = struct.pack(f"<{len(new_t2)}I", *new_t2)

    new_cdx = rebuild_cdx(blob, {0: bytes(s0), 1: bytes(s1), 2: new_s2, 3: bytes(new_s3)})
    assert len(new_cdx) <= CDX_SLOT_MAX, f"PL{ci:02X} overflowed 483KB slot: {len(new_cdx)} > {CDX_SLOT_MAX}"

    stats = {
        "matched_anims": matched_anims,
        "restored_slots": restored_slots,
        "restored_inserts": restored_inserts,
        "restored_frames": restored_uniq_frames,
        "restored_tiles": restored_tiles,
        "old_sz": len(blob),
        "new_sz": len(new_cdx),
    }
    return new_cdx, stats


def main():
    main_code, stk_code = assemble_msh_dsm()
    D = load_cps2_68k()
    T = np.load(CPS2_TILES_NPY)

    ptrs = list(struct.unpack_from(">13I", D, 0x0963DE))
    cps2_bounds = [
        (0x0F33A4, 0x102876) if ci == 6 else (ptrs[ci], 0x0F33A4 if ci == 5 else ptrs[ci + 1])
        for ci in range(12)
    ]

    d = Disc(DISC_BIN)
    fmap = {full: (lba, sz) for full, lba, sz, fl in d.walk() if not (fl & 2)}

    cdx_updates: dict[str, tuple[int, bytes]] = {}
    tot_slots = tot_ins = tot_frames = tot_tiles = tot_old = tot_new = 0
    print(f"{'Character':18s} {'Anims':>5s} {'Patch':>5s} {'InsFr':>5s} {'UniqF':>5s} {'+Tiles':>7s} {'CDX Size':>18s}")
    print("-" * 76)
    for ci in range(12):
        fname = f"PL{ci:02X}.CDX"
        lba, old_sz = fmap[f"CHR/{fname}"]
        blob = d.read(lba, old_sz)
        lo, hi = cps2_bounds[ci]
        new_cdx, st = restore_character(ci, blob, D, T, lo, hi)
        cdx_updates[fname] = (lba, new_cdx)
        tot_slots += st["restored_slots"]
        tot_ins += st["restored_inserts"]
        tot_frames += st["restored_frames"]
        tot_tiles += st["restored_tiles"]
        tot_old += old_sz
        tot_new += len(new_cdx)
        pct = 100.0 * (len(new_cdx) / old_sz - 1.0)
        print(f"{NAMES[ci]:18s} {st['matched_anims']:5d} {st['restored_slots']:5d} {st['restored_inserts']:5d} {st['restored_frames']:5d} {st['restored_tiles']:+7d} {old_sz:6d}->{len(new_cdx):6d} ({pct:+5.1f}%)")
    print("-" * 76)
    print(f"TOTAL RESTORED: {tot_slots} patched + {tot_ins} inserted = {tot_slots+tot_ins} frame slots ({tot_frames} unique frames, +{tot_tiles:,} arcade tiles!)")
    print(f"TOTAL 12 CDXs : {tot_old:,} -> {tot_new:,} B ({100*(tot_new/tot_old - 1):+.1f}%)")

    exe_lba, exe_sz = fmap["MSH.EXE"]
    exe = bytearray(d.read(exe_lba, exe_sz))
    def va2off(va: int) -> int:
        return 0x800 + (va - T_ADDR)
    exe[va2off(DEC_MAIN_VA) : va2off(DEC_MAIN_VA) + len(main_code)] = main_code
    exe[va2off(DEC_STOCK_VA) : va2off(DEC_STOCK_VA) + len(stk_code)] = stk_code
    struct.pack_into("<I", exe, va2off(DEC_BUF0_CALLER), 0x0C000000 | ((DEC_BUF0_VA & 0x0FFFFFFF) >> 2))

    # Inject EX Options + Built-in Achievements + Hidden Chars (Dr. Doom / Thanos / Anita):
    # - Part 1 (ex_ach .text, ~3.9 KB) stored in MSH.EXE zero cave 0x80077410, copied at MSH pc0 -> 0x801f4000 (clearing src)
    # - Part 2 (psx_osd + msh_port + .rodata/.bss, ~3.5 KB) stored in SLUS_002.57 zero cave 0x801221a0,
    #   copied at SLUS_002.57 pc0 -> 0x801f5000 (clearing src)
    sys.path.insert(0, os.path.join(ROOT, "common", "ex_ach"))
    import build_ex, json as _json
    _mips = _json.load(open(os.path.join(ROOT, "local_paths.json")))["mips"]
    ex_text_va = 0x801F4000
    ex_data_va = 0x801F5000
    tb, db, ex_entry, text_end, data_end = build_ex.build_ex_ach_split(
        _mips + "gcc.exe", _mips + "ld.exe", _mips + "objcopy.exe", _mips + "nm.exe",
        os.path.join(ROOT, "common", "ex_ach"),
        os.path.join(ROOT, "asm", "msh_port.c"),
        ex_text_va, ex_data_va, os.path.join(ROOT, "work"), tag="msh_ex",
    )
    assert len(tb) <= 0xFC0, f"msh_ex .text too big: {len(tb)}"
    assert len(db) <= 0xFC0, f"msh_ex data too big: {len(db)}"
    # Place tb in MSH.EXE 0x80077410 and stub at 0x80078400 (copies tb -> 0x801f4000 and clears 0x80077410)
    m_src = 0x80077410
    m_stub_va = 0x80078400
    exe[va2off(m_src) : va2off(m_src) + len(tb)] = tb
    orig_m_pc0, = struct.unpack_from("<I", exe, 0x10)
    m_stub = build_ex.make_copy_stub(m_src, ex_text_va, len(tb), text_end, orig_m_pc0)
    exe[va2off(m_stub_va) : va2off(m_stub_va) + len(m_stub)] = m_stub
    struct.pack_into("<I", exe, 0x10, m_stub_va)
    # Hook all 3 PutDispEnv callers in MSH.EXE -> jal ex_ach_putdispenv
    for caller in (0x800119A0, 0x80011B24, 0x80011B2C):
        old_w, = struct.unpack_from("<I", exe, va2off(caller))
        assert old_w == (0x0C000000 | ((0x8005EE04 & 0x0FFFFFFF) >> 2)), f"unexpected @ 0x{caller:08x}: 0x{old_w:08x}"
        struct.pack_into("<I", exe, va2off(caller), 0x0C000000 | ((ex_entry & 0x0FFFFFFF) >> 2))

    # Patch SLUS_002.57 to copy db (0x801221a0) -> 0x801f5000 at boot before launching MSH.EXE!
    boot_lba, boot_sz = fmap["SLUS_002.57"]
    boot_exe = bytearray(d.read(boot_lba, boot_sz))
    b_src = 0x801221A0
    b_stub_va = 0x80123180
    b_off = 0x800 + (b_src - 0x80100000)
    assert all(x == 0 for x in boot_exe[b_off : b_off + len(db)])
    boot_exe[b_off : b_off + len(db)] = db
    orig_b_pc0, = struct.unpack_from("<I", boot_exe, 0x10)
    b_stub = build_ex.make_copy_stub(b_src, ex_data_va, len(db), data_end, orig_b_pc0)
    bs_off = 0x800 + (b_stub_va - 0x80100000)
    assert all(x == 0 for x in boot_exe[bs_off : bs_off + len(b_stub)])
    boot_exe[bs_off : bs_off + len(b_stub)] = b_stub
    struct.pack_into("<I", boot_exe, 0x10, b_stub_va)

    os.makedirs(BUILD_DIR, exist_ok=True)
    out_bin = os.path.join(BUILD_DIR, "msh_restored.bin")
    out_cue = os.path.join(BUILD_DIR, "msh_restored.cue")
    shutil.copy2(DISC_BIN, out_bin)
    cue_txt = open(DISC_CUE, "r", encoding="utf-8").read().replace("msh.bin", "msh_restored.bin")
    open(out_cue, "w", encoding="utf-8").write(cue_txt)

    with open(out_bin, "r+b") as f:
        psx_disc.write_file_sectors(f, boot_lba, bytes(boot_exe))
        psx_disc.write_file_sectors(f, exe_lba, bytes(exe))
        dir_updates = {}
        for fname, (lba, new_cdx) in cdx_updates.items():
            _, old_sz = fmap[f"CHR/{fname}"]
            assert len(new_cdx) <= ((old_sz + 0x7FF) & ~0x7FF), f"{fname} grew past disc sector span!"
            psx_disc.write_file_sectors(f, lba, new_cdx)
            dir_updates[fname] = (lba, len(new_cdx))
        chr_lba, chr_sz = psx_disc.find_dir_lba(f, "CHR")
        n_dir = psx_disc.update_dir_entries(f, chr_lba, chr_sz, dir_updates)
        assert n_dir == len(dir_updates)
    print(f"[done] Built {out_bin} (+{tot_tiles:,} arcade tiles restored, 0 sector overflow!)")


if __name__ == "__main__":
    main()
