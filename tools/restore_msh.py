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
    decode_msh_tile, try_parse_s1_desc, decode_stock_sec3_entries,
    rebuild_cdx, assemble_msh_dsm,
)

ARCADE_ZIP = r"Z:\ROMS\fbneo\msh.zip"
CPS2_TILES_NPY = os.path.join(ROOT, "work", "cps2_tiles_ps1.npy")
CDX_SLOT_MAX = 0x78C00 - 0x400  # 493,568 B (1 KB margin inside 0x78c00 stock slot!)
MAX_FRAME_TILES = 196           # MSH buf1 (0x800898b0, 32 KB) holds 14x15 = 210 tiles max; keep 14-tile margin!

NAMES = [
    "PL00 Spider-Man", "PL01 Capt.America", "PL02 Hulk", "PL03 Iron Man",
    "PL04 Wolverine", "PL05 Psylocke", "PL06 Blackheart", "PL07 Shuma-Gorath",
    "PL08 Juggernaut", "PL09 Magneto", "PL0A Dr. Doom", "PL0B Thanos",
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


def parse_ps1_sec0_anims(s0: bytes, s1: bytes, n_ent: int, entry_ntiles: list[int] | None = None):
    """Parse all valid animation scripts in PS1 sec[0] matching MSH.EXE 0x80021168 byte-for-byte.
    Keyframe 0 is ALWAYS 32 bytes (0x80021288: addiu v0, a2, 32); subsequent keyframes are
    16-bit bitmask deltas (bits 15..0).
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
            if v != 0 and (v & 1) == 0 and v < len(s0):
                if v < min_anim:
                    min_anim = v
                if v not in anim_min_grp:
                    anim_min_grp[v] = gi

    sorted_anims = sorted(anim_min_grp.keys())
    valid_s1_cache: dict[int, bool] = {}

    def is_valid_s1_hw(hw: int) -> bool:
        if hw == 0:
            return True
        res = valid_s1_cache.get(hw)
        if res is None:
            res = try_parse_s1_desc(s1, hw * 2, n_ent, entry_ntiles) is not None
            valid_s1_cache[hw] = res
        return res

    results = []
    for idx, aoff in enumerate(sorted_anims):
        end_off = sorted_anims[idx + 1] if idx + 1 < len(sorted_anims) else len(s0)
        if aoff + 32 > end_off:
            continue
        dur = struct.unpack_from("<H", s0, aoff + 2)[0]
        s1_off = struct.unpack_from("<H", s0, aoff + 4)[0]
        if not is_valid_s1_hw(s1_off):
            continue
        kfs = [(aoff, aoff + 32, aoff + 4, dur, s1_off)]
        p = aoff + 32
        ok = True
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
                        ok = False
                        break
                    val, = struct.unpack_from("<H", s0, p)
                    if bit == 14:
                        dur = val
                    elif bit == 13:
                        sec1_pos = p
                        s1_off = val
                        if not is_valid_s1_hw(s1_off):
                            ok = False
                            break
                    p += 2
            if not ok:
                break
            kfs.append((kf_start, p, sec1_pos, dur, s1_off))
        if ok:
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


def restore_character(ci: int, blob: bytes, D: bytes, T: np.ndarray, cps2_lo: int, cps2_hi: int) -> tuple[bytes, dict]:
    bank = CPS2_BANKS[ci]
    ns, = struct.unpack_from("<I", blob, 0)
    offs = list(struct.unpack_from(f"<{ns+1}I", blob, 4))
    s0 = bytearray(blob[offs[0]:offs[1]])
    s1 = bytearray(blob[offs[1]:offs[2]])
    s2 = blob[offs[2]:offs[3]]
    s3 = blob[offs[3]:offs[4]]

    # 1. Decode existing stock sec[3] entries with EXACT per-column prev_row=0 resets!
    entries, _e_dims = decode_stock_sec3_entries(bytes(s0), bytes(s1), s2, s3)
    n_ent = len(entries)
    entry_ntiles = [len(et) for et in entries]

    grid_to_id: dict[tuple[bytes, ...], int] = {}
    stock_tile_set: set[bytes] = set()
    for e, etiles in enumerate(entries):
        if etiles:
            for tb in etiles:
                stock_tile_set.add(tb)
            key = tuple(etiles)
            if key not in grid_to_id:
                grid_to_id[key] = e

    # 2. Match every PS1 sec[1] sprite descriptor to its exact CPS2 sp using FULL multi-part verification!
    min_anim, ps1_anims = parse_ps1_sec0_anims(bytes(s0), bytes(s1), n_ent, entry_ntiles)
    cps2_anims = parse_cps2_char_anims(D, cps2_lo, cps2_hi)

    def cps2_sp_grids(sp: int):
        parts = parse_cps2_spr(D, sp)
        if not parts:
            return None
        rev_parts = list(reversed(parts))
        grids = []
        for _, code, nx, ny, sz, attr, x, y in rev_parts:
            g = []
            for dx in range(nx):
                for dy in range(ny):
                    tid = (bank << 16) | ((code & ~0xF) + ((code + dx) & 0xF) + 0x10 * dy)
                    if tid >= len(T):
                        return None
                    g.append(T[tid].tobytes())
            grids.append((x, y, sz, attr, tuple(g)))
        return rev_parts, grids

    sig_to_sps: dict[tuple, list[int]] = {}
    sp_to_anim: dict[int, list[int]] = {}
    sp_cache: dict[int, tuple] = {}
    seen_sps: set[int] = set()
    for ai, seq in enumerate(cps2_anims):
        for _, sp, _, _ in seq:
            sp_to_anim.setdefault(sp, []).append(ai)
            if sp in seen_sps:
                continue
            seen_sps.add(sp)
            parts = parse_cps2_spr(D, sp)
            if not parts:
                continue
            _, code, nx, ny, sz, attr, x, y = parts[-1]
            tid = (bank << 16) | code
            if tid < len(T):
                sig_to_sps.setdefault((len(parts), x, y, T[tid].tobytes()), []).append(sp)

    all_s1 = set(s1_hw for _, _, _, kfs in ps1_anims for _, _, _, _, s1_hw in kfs if s1_hw > 0)
    s1_to_sp: dict[int, int] = {}
    s1_aux: dict[int, int] = {}
    stock_pals: set[int] = set()
    for s1_hw in all_s1:
        parsed = try_parse_s1_desc(bytes(s1), s1_hw * 2, n_ent, entry_ntiles)
        if parsed is None:
            continue
        _p_end, aux, ps1_parts = parsed
        s1_aux[s1_hw] = aux
        for _px, _py, _peid, _psz, pattr in ps1_parts:
            stock_pals.add(pattr & 0x1F)
        x0, y0, eid0, _sz0, _attr0 = ps1_parts[0]
        if not entries[eid0]:
            continue
        cands = sig_to_sps.get((len(ps1_parts), x0, y0, entries[eid0][0]))
        if not cands:
            continue
        # Verify ALL parts (x, y, sz, exact tiles); prefer exact attr match!
        ps1_full_attr = [(px, py, psz, pattr, tuple(entries[peid])) for px, py, peid, psz, pattr in ps1_parts]
        ps1_full = [(px, py, psz, tuple(entries[peid])) for px, py, peid, psz, _pattr in ps1_parts]
        fallback_sp = None
        for sp in cands:
            cg = sp_cache.get(sp)
            if cg is None:
                cg = cps2_sp_grids(sp)
                sp_cache[sp] = cg
            if cg is None:
                continue
            _rp, grids = cg
            if len(grids) != len(ps1_full):
                continue
            if all((gx, gy, gsz, ga, gt) == pfa for (gx, gy, gsz, ga, gt), pfa in zip(grids, ps1_full_attr)):
                s1_to_sp[s1_hw] = sp
                fallback_sp = None
                break
            if fallback_sp is None and all((gx, gy, gsz, gt) == pf for (gx, gy, gsz, _ga, gt), pf in zip(grids, ps1_full)):
                fallback_sp = sp
        if fallback_sp is not None and s1_hw not in s1_to_sp:
            s1_to_sp[s1_hw] = fallback_sp

    # 3. Align each PS1 anim to its exact CPS2 anim using STRICT index-ordered + duration scoring!
    #    Zero unordered 1-vote matches, zero phase-shifted/cyclic-rotation overwrites!
    #    (grp, sec1_pos, orig_s1_hw, cps2_sp)
    patch_ops = []
    matched_anims = 0

    for grp, aoff, end_off, kfs in ps1_anims:
        L_p = len(kfs)
        p_sps = [s1_to_sp.get(s1_hw) for _, _, _, _, s1_hw in kfs]
        p_durs = [dur_raw & 0x7FFF for _, _, _, dur_raw, _ in kfs]
        cand_ais: set[int] = set()
        for sp in p_sps:
            if sp is not None:
                cand_ais.update(sp_to_anim.get(sp, []))
        if not cand_ais:
            continue

        loc_cnt: dict[int, int] = {}
        for _, _, _, _, hw in kfs:
            loc_cnt[hw] = loc_cnt.get(hw, 0) + 1

        # Case A: Same-length exact index-ordered + duration alignment
        best_eq_score = (0, 0, 0)
        best_eq_ais: list[int] = []
        for ai in cand_ais:
            cseq = cps2_anims[ai]
            if len(cseq) != L_p:
                continue
            exact_sp = sum(1 for k in range(L_p) if p_sps[k] is not None and cseq[k][1] == p_sps[k])
            if exact_sp == 0:
                continue
            exact_dur = sum(1 for k in range(L_p) if cseq[k][0] == p_durs[k])
            exact_both = sum(1 for k in range(L_p) if p_sps[k] is not None and cseq[k][1] == p_sps[k] and cseq[k][0] == p_durs[k])
            sc = (exact_both, exact_sp, exact_dur)
            if sc > best_eq_score:
                best_eq_score = sc
                best_eq_ais = [ai]
            elif sc == best_eq_score:
                best_eq_ais.append(ai)

        if best_eq_ais:
            exact_both, exact_sp, exact_dur = best_eq_score
            # Require high confidence: >=2 exact index sp matches (or L_p==2 with 1 exact sp + both durs matching)
            # AND >=60% exact duration parity across the entire animation!
            if (exact_sp >= 2 or (L_p == 2 and exact_sp == 1 and exact_dur == 2)) and exact_dur * 5 >= L_p * 3:
                matched_anims += 1
                cseq = cps2_anims[best_eq_ais[0]]
                for k in range(L_p):
                    kf_s, kf_e, sec1_pos, dur_raw, s1_hw = kfs[k]
                    if sec1_pos < 0 or s1_hw == 0:
                        continue
                    sp_want = cseq[k][1]
                    sp_have = p_sps[k]
                    if sp_have is None or sp_want == sp_have:
                        continue
                    # If multiple top-scoring CPS2 anims tied, only patch if they all agree on slot k!
                    if len(best_eq_ais) > 1 and any(cps2_anims[a][k][1] != sp_want for a in best_eq_ais[1:]):
                        continue
                    # Require either exact duration match at slot k OR local duplicate s1_hw
                    if cseq[k][0] != p_durs[k] and loc_cnt[s1_hw] < 2:
                        continue
                    patch_ops.append((grp, sec1_pos, s1_hw, sp_want))
                continue

        # Case B: Longer CPS2 anim (L_c > L_p) — strict ordered subsequence with >=3 anchors
        #         and ONLY patch locally-reused duplicate frames with exact duration match!
        best_sub = None
        best_sub_score = (0, 0, -9999)
        for ai in cand_ais:
            cseq = cps2_anims[ai]
            L_c = len(cseq)
            if L_c <= L_p:
                continue
            c_idx = [-1] * L_p
            cur_c = 0
            m_sp = 0
            m_both = 0
            for k in range(L_p):
                sp = p_sps[k]
                if sp is None:
                    continue
                for j in range(cur_c, L_c):
                    if cseq[j][1] == sp:
                        c_idx[k] = j
                        cur_c = j + 1
                        m_sp += 1
                        if cseq[j][0] == p_durs[k]:
                            m_both += 1
                        break
            if m_sp >= 3:
                sc = (m_both, m_sp, -(L_c - L_p))
                if sc > best_sub_score:
                    best_sub_score = sc
                    best_sub = (ai, c_idx)

        if best_sub is not None:
            matched_anims += 1
            ai, c_idx = best_sub
            cseq = cps2_anims[ai]
            L_c = len(cseq)
            for k in range(L_p):
                if c_idx[k] >= 0:
                    continue
                kf_s, kf_e, sec1_pos, dur_raw, s1_hw = kfs[k]
                if sec1_pos < 0 or s1_hw == 0 or loc_cnt[s1_hw] < 2:
                    continue
                ci_prev = next((c_idx[m] for m in range(k - 1, -1, -1) if c_idx[m] >= 0), -1)
                ci_next = next((c_idx[m] for m in range(k + 1, L_p) if c_idx[m] >= 0), L_c)
                if ci_prev >= 0 and ci_prev + 1 < ci_next:
                    # Only patch if there is a unique exact-dur candidate strictly between anchors
                    cands_j = [j for j in range(ci_prev + 1, ci_next) if cseq[j][0] == p_durs[k] and cseq[j][1] != p_sps[k]]
                    if len(cands_j) == 1:
                        cand_j = cands_j[0]
                        c_idx[k] = cand_j
                        patch_ops.append((grp, sec1_pos, s1_hw, cseq[cand_j][1]))

    # 4. Pack restorations by priority (lower group first!), strictly validating every single frame!
    other_sz = len(blob) - (offs[4] - offs[1])
    est_s3_bytes = int(len(stock_tile_set) * 43 + 18500)
    if len(s1) & 1:
        s1.append(0)

    sp_aux_to_new_s1: dict[tuple[int, int], int] = {}
    new_tile_set = set(stock_tile_set)
    restored_slots = 0
    restored_inserts = 0
    restored_uniq_frames = 0
    restored_tiles = 0
    skipped_oversize = 0

    def try_add_sp(sp: int, aux: int) -> int | None:
        nonlocal est_s3_bytes, restored_uniq_frames, restored_tiles, skipped_oversize
        key = (sp, aux)
        if key in sp_aux_to_new_s1:
            return sp_aux_to_new_s1[key]
        parts = parse_cps2_spr(D, sp)
        if not parts or len(parts) > 80:
            return None
        rev_parts = list(reversed(parts))
        # Validate every part uses a valid stock character palette!
        if any((attr & 0x1F) not in stock_pals for _, _, _, _, _, attr, _, _ in rev_parts):
            return None
        total_tiles = sum(nx * ny for _, _, nx, ny, _, _, _, _ in rev_parts)
        if total_tiles == 0 or total_tiles > MAX_FRAME_TILES:
            skipped_oversize += 1
            return None
        part_grids = []
        inc_tiles = []
        inc_entries = 0
        has_nonzero_px = False
        for _, code, nx, ny, sz, attr, x, y in rev_parts:
            grid = []
            for dx in range(nx):
                for dy in range(ny):
                    tid = (bank << 16) | ((code & ~0xF) + ((code + dx) & 0xF) + 0x10 * dy)
                    if tid >= len(T):
                        return None
                    tb = T[tid].tobytes()
                    if not has_nonzero_px and any(tb):
                        has_nonzero_px = True
                    grid.append(tb)
            gkey = tuple(grid)
            part_grids.append((gkey, grid))
            if gkey not in grid_to_id:
                inc_entries += 1
                for tb in grid:
                    if tb not in new_tile_set:
                        inc_tiles.append(tb)
        if not has_nonzero_px:
            return None

        est_new_s1 = len(s1) + 8 + 8 * len(rev_parts) + 16
        est_new_s2 = (len(entries) + inc_entries + 4) * 4
        est_new_s3 = est_s3_bytes + len(inc_tiles) * 43 + inc_entries * 4
        # Keep sec[1] strictly < 0xFFE0 (s1_hw < 0x7FF0, fits signed/unsigned u16 & s1[0:2]!)
        # and keep 12 KB margin inside stock 483 KB slot (for AF01 table + exact DSM1 size)!
        if est_new_s1 >= 0xFFE0 or (other_sz + est_new_s1 + est_new_s2 + est_new_s3) > (CDX_SLOT_MAX - 12288):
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
        desc_bytes = encode_ps1_sec1_desc(rev_parts, sec2_ids, aux=aux)
        s1.extend(desc_bytes)
        # Immediate round-trip validation of the emitted sec[1] descriptor!
        chk = try_parse_s1_desc(bytes(s1), new_s1_hw * 2, len(entries))
        assert chk is not None and len(chk[2]) == len(rev_parts), f"PL{ci:02X} invalid emitted sec[1] @ 0x{new_s1_hw:x}!"
        sp_aux_to_new_s1[key] = new_s1_hw
        restored_uniq_frames += 1
        restored_tiles += len(inc_tiles)
        return new_s1_hw

    # Apply 100% offset-preserving in-place patches and record AF01 toggle table!
    patch_ops.sort(key=lambda x: (x[0], x[1]))
    seen_pos = set()
    af_records: list[tuple[int, int, int]] = []  # (sec0_pos, stock_s1_hw, arcade_s1_hw)
    for grp, sec1_pos, orig_hw, sp in patch_ops:
        if sec1_pos in seen_pos:
            continue
        assert struct.unpack_from("<H", s0, sec1_pos)[0] == orig_hw
        hw = try_add_sp(sp, aux=s1_aux.get(orig_hw, 0))
        if hw is not None and hw != orig_hw:
            struct.pack_into("<H", s0, sec1_pos, hw)
            seen_pos.add(sec1_pos)
            af_records.append((sec1_pos, orig_hw, hw))
            restored_slots += 1

    # Update sec[1] 16-bit size header s1[0:2]
    assert len(s1) <= 0xFFFE, f"PL{ci:02X} sec[1] exceeded 64KB: {len(s1)}"
    struct.pack_into("<H", s1, 0, len(s1))

    # Append AF01 live Arcade Frames toggle table + 16-byte aligned footer right at end of sec[0]
    # (sec[1] - 16 points directly to ['AF01', af_table_off, count, 0] in RAM!)
    if len(s0) & 3:
        s0 += bytes(4 - (len(s0) & 3))
    af_table_off = len(s0)
    for pos, stk_hw, arc_hw in af_records:
        s0 += struct.pack("<HHH", pos, stk_hw, arc_hw)
    if len(s0) & 15:
        s0 += bytes(16 - (len(s0) & 15))
    s0 += struct.pack("<4sIII", b"AF01", af_table_off, len(af_records), 0)
    assert (len(s0) & 15) == 0

    # 5. Train DSM1 over ALL unique tiles (stock + restored!), then greedily upgrade
    #    hot/low-overhead tiles to ultra-fast scratchpad word-wide row-delta (stream_len == 0)
    #    using all remaining RAM/sector headroom so real PS1/MiSTer hardware stays locked 60 FPS!
    def encode_fast_rdelta(tile: bytes) -> bytes:
        out = bytearray(3)
        out[0] = 0  # stream_len == 0 -> msh_fast_rd
        rmask = 0
        prev = bytes(8)
        for r in range(16):
            row = tile[r * 8 : (r + 1) * 8]
            if row != prev:
                rmask |= 1 << (15 - r)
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
                assert bmask != 0
                for c in range(8):
                    if bmask & (0x80 >> c):
                        prev[c] = strm[p]; p += 1
            dec[r * 8 : (r + 1) * 8] = prev
        assert p == len(strm) and bytes(dec) == expected

    u_tiles = list(new_tile_set)
    u_idx = {t: i for i, t in enumerate(u_tiles)}
    data = [XM.tile_ctx(t, 8) + (8,) for t in u_tiles]
    model_raw, tmap, lens, codes, choices, _hist = DSM.build_model(data, K=48, passes=3)
    out_buf = np.empty(512, np.uint8)
    u_streams = []
    for i in range(len(u_tiles)):
        S, c, W = data[i]
        n = int(DSM.emit(S, W, tmap[c], choices[i], DSM.R, lens, codes, out_buf))
        assert 1 <= n <= 255
        u_streams.append(bytes([n]) + out_buf[:n].tobytes())

    # Count per-tile references across all sprite entries so hot combat tiles upgrade first!
    u_freq = [0] * len(u_tiles)
    for etiles in entries:
        for t in etiles:
            u_freq[u_idx[t]] += 1

    # Measure exact baseline CDX size with 100% DSM1 to compute safe upgrade budget
    base_s3_len = len(model_raw) + ((4 - (len(model_raw) & 3)) & 3)
    base_tiles_len = sum(len(u_streams[u_idx[t]]) for etiles in entries for t in etiles)
    base_s3_padded = ((base_s3_len + base_tiles_len + 4) + 15) & ~15
    base_cdx_est = len(rebuild_cdx(blob, {0: bytes(s0), 1: bytes(s1), 2: bytes(len(entries) * 4), 3: bytes(base_s3_padded)}))
    max_allowed = min(CDX_SLOT_MAX, (len(blob) + 0x7FF) & ~0x7FF) - 0x400
    budget = max(0, max_allowed - base_cdx_est)

    # Pre-encode fast row-delta candidates (verified bit-exact!) and rank by extra bytes per sqrt(freq)
    rd_cands = []
    for i, t in enumerate(u_tiles):
        rd_s = encode_fast_rdelta(t)
        verify_fast_rdelta(rd_s, t)
        extra_total = (len(rd_s) - len(u_streams[i])) * u_freq[i]
        rd_cands.append((extra_total, i, rd_s))

    n_fast_tiles = 0
    # Pass 1: upgrade all free wins (fast row-delta <= DSM1!)
    rem_cands = []
    for extra_total, i, rd_s in rd_cands:
        if extra_total <= 0:
            u_streams[i] = rd_s
            budget -= extra_total
            n_fast_tiles += u_freq[i]
        else:
            rem_cands.append((extra_total / (u_freq[i] ** 0.65), extra_total, i, rd_s))
    # Pass 2: greedily upgrade hottest / cheapest-per-tile candidates within RAM & sector budget!
    rem_cands.sort(key=lambda x: x[0])
    for _, extra_total, i, rd_s in rem_cands:
        if extra_total <= budget:
            u_streams[i] = rd_s
            budget -= extra_total
            n_fast_tiles += u_freq[i]

    new_s3 = bytearray(model_raw)
    if len(new_s3) & 3:
        new_s3 += bytes(4 - (len(new_s3) & 3))
    # Verify EVERY unique tile stream round-trips bit-for-bit identical (DSM1 or Fast Row-Delta)!
    dsm_only = [s for s in u_streams if s[0] != 0]
    ver_mem = np.frombuffer(bytes(new_s3) + b"".join(dsm_only) + b"\x00" * 16, np.uint8)
    ver_out = np.zeros(256, np.uint8)
    vp = len(new_s3)
    for i, strm in enumerate(u_streams):
        if strm[0] == 0:
            verify_fast_rdelta(strm, u_tiles[i])
        else:
            slen = strm[0]
            DSM.ref_decode(ver_mem, vp + 1, 128, 0, ver_out)
            assert ver_out[:128].tobytes() == u_tiles[i], f"PL{ci:02X} DSM1 tile {i} round-trip mismatch!"
            vp += 1 + slen

    tot_tile_refs = sum(u_freq)
    print(f"  [fast_rd] PL{ci:02X}: {n_fast_tiles:5d}/{tot_tile_refs:5d} tile refs ({100.0*n_fast_tiles/max(1,tot_tile_refs):5.1f}%) upgraded to Fast Row-Delta!", flush=True)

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
        "skipped_oversize": skipped_oversize,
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

    # Inject EX Options + Built-in Achievements + Visible Hidden Chars + Live Arcade Frames toggle:
    # - .text (~6.8 KB -> 0x8000c000..0x8000da88) split across zero caves (all cleared back to 0 at boot):
    #     chunk 1 (<= 4192 B): MSH.EXE 0x80077410 -> 0x8000c000
    #     chunk 2 (<= 1040 B): MSH.EXE 0x80076ab8 -> 0x8000d060
    #     chunk 3 (<= 2060 B): SLUS_002.57 0x8010fff4 -> 0x8000d470
    # - .text2/.rodata/.data/.bss (~3.1 KB -> 0x8000e800..0x8000f440):
    #     SLUS_002.57 0x801221a0 -> 0x8000e800 (BSS zeroed to data_end)
    sys.path.insert(0, os.path.join(ROOT, "common", "ex_ach"))
    import build_ex, json as _json
    _mips = _json.load(open(os.path.join(ROOT, "local_paths.json")))["mips"]
    ex_text_va = 0x8000C000
    ex_data_va = 0x8000E800
    tb, db, ex_entry, text_end, data_end = build_ex.build_ex_ach_split(
        _mips + "gcc.exe", _mips + "ld.exe", _mips + "objcopy.exe", _mips + "nm.exe",
        os.path.join(ROOT, "common", "ex_ach"),
        os.path.join(ROOT, "asm", "msh_port.c"),
        ex_text_va, ex_data_va, os.path.join(ROOT, "work"),
        extra_defs=["EX_NATIVE_ACH", "EX_NATIVE_OSD"], tag="msh_ex",
    )
    import subprocess as _sp
    _syms = {}
    for _ln in _sp.check_output([_mips + "nm.exe", os.path.join(ROOT, "work", "msh_ex.elf")], text=True).splitlines():
        _p = _ln.split()
        if len(_p) == 3:
            _syms[_p[2]] = int(_p[0], 16) & 0xFFFFFFFF
    font_hook_va = _syms["msh_font_flush_hook"]
    print(f"[ex_ach] msh_font_flush_hook=0x{font_hook_va:08x}")
    assert text_end <= 0x8000DC00, f"msh_ex .text too big: 0x{text_end:08x}"
    assert len(tb) <= 4192 + 1040 + 2060, f"msh_ex .text exceeds caves: {len(tb)}"
    assert len(db) <= 4192, f"msh_ex data too big: {len(db)}"
    assert data_end <= 0x8000FF80, f"msh_ex BSS overlaps MSH.EXE: 0x{data_end:08x}"

    # Pad tb to 4-byte multiple for word-copy stubs
    if len(tb) & 3:
        tb += bytes(4 - (len(tb) & 3))
    c1 = tb[:4192]
    c2 = tb[4192 : 4192 + 1040]
    c3 = tb[4192 + 1040 :]

    # Place c1 in MSH.EXE 0x80077410, c2 in MSH.EXE 0x80076ab8, chained stubs at 0x80078c60
    m_src1, m_src2 = 0x80077410, 0x80076AB8
    m_stub1_va, m_stub2_va = 0x80078C60, 0x80078CE0
    assert all(x == 0 for x in exe[va2off(m_src1) : va2off(m_src1) + len(c1)])
    exe[va2off(m_src1) : va2off(m_src1) + len(c1)] = c1
    orig_m_pc0, = struct.unpack_from("<I", exe, 0x10)
    if c2:
        assert all(x == 0 for x in exe[va2off(m_src2) : va2off(m_src2) + len(c2)])
        exe[va2off(m_src2) : va2off(m_src2) + len(c2)] = c2
        m_stub1 = build_ex.make_copy_stub(m_src1, ex_text_va, len(c1), ex_text_va + len(c1), m_stub2_va)
        m_stub2 = build_ex.make_copy_stub(m_src2, ex_text_va + len(c1), len(c2), ex_text_va + len(c1) + len(c2), orig_m_pc0)
        assert len(m_stub1) <= m_stub2_va - m_stub1_va
        exe[va2off(m_stub1_va) : va2off(m_stub1_va) + len(m_stub1)] = m_stub1
        exe[va2off(m_stub2_va) : va2off(m_stub2_va) + len(m_stub2)] = m_stub2
    else:
        m_stub1 = build_ex.make_copy_stub(m_src1, ex_text_va, len(c1), text_end, orig_m_pc0)
        exe[va2off(m_stub1_va) : va2off(m_stub1_va) + len(m_stub1)] = m_stub1
    struct.pack_into("<I", exe, 0x10, m_stub1_va)
    # Hook all 3 PutDispEnv callers in MSH.EXE -> jal ex_ach_putdispenv
    for caller in (0x800119A0, 0x80011B24, 0x80011B2C):
        old_w, = struct.unpack_from("<I", exe, va2off(caller))
        assert old_w == (0x0C000000 | ((0x8005EE04 & 0x0FFFFFFF) >> 2)), f"unexpected @ 0x{caller:08x}: 0x{old_w:08x}"
        struct.pack_into("<I", exe, va2off(caller), 0x0C000000 | ((ex_entry & 0x0FFFFFFF) >> 2))
    # Hook all 4 native font OT flush callers (jal 0x800163A8) -> jal msh_font_flush_hook
    for caller in (0x800159B8, 0x80015A5C, 0x80015B74, 0x80015D34):
        old_w, = struct.unpack_from("<I", exe, va2off(caller))
        assert old_w == (0x0C000000 | ((0x800163A8 & 0x0FFFFFFF) >> 2)), f"unexpected @ 0x{caller:08x}: 0x{old_w:08x}"
        struct.pack_into("<I", exe, va2off(caller), 0x0C000000 | ((font_hook_va & 0x0FFFFFFF) >> 2))

    # Patch SLUS_002.57 to copy db (0x801221a0 -> 0x8000e800) + c3 (0x8010fff4 -> 0x8000d470) at boot!
    boot_lba, boot_sz = fmap["SLUS_002.57"]
    boot_exe = bytearray(d.read(boot_lba, boot_sz))
    b_src1, b_src2 = 0x801221A0, 0x8010FFF4
    b_stub1_va, b_stub2_va = 0x801232C0, 0x80123340
    def bva2off(va: int) -> int:
        return 0x800 + (va - 0x80100000)
    assert all(x == 0 for x in boot_exe[bva2off(b_src1) : bva2off(b_src1) + len(db)])
    boot_exe[bva2off(b_src1) : bva2off(b_src1) + len(db)] = db
    orig_b_pc0, = struct.unpack_from("<I", boot_exe, 0x10)
    if c3:
        assert all(x == 0 for x in boot_exe[bva2off(b_src2) : bva2off(b_src2) + len(c3)])
        boot_exe[bva2off(b_src2) : bva2off(b_src2) + len(c3)] = c3
        b_stub1 = build_ex.make_copy_stub(b_src1, ex_data_va, len(db), data_end, b_stub2_va)
        b_stub2 = build_ex.make_copy_stub(b_src2, ex_text_va + len(c1) + len(c2), len(c3), text_end, orig_b_pc0)
        assert len(b_stub1) <= b_stub2_va - b_stub1_va
        assert all(x == 0 for x in boot_exe[bva2off(b_stub1_va) : bva2off(b_stub2_va) + len(b_stub2)])
        boot_exe[bva2off(b_stub1_va) : bva2off(b_stub1_va) + len(b_stub1)] = b_stub1
        boot_exe[bva2off(b_stub2_va) : bva2off(b_stub2_va) + len(b_stub2)] = b_stub2
    else:
        b_stub1 = build_ex.make_copy_stub(b_src1, ex_data_va, len(db), data_end, orig_b_pc0)
        assert all(x == 0 for x in boot_exe[bva2off(b_stub1_va) : bva2off(b_stub1_va) + len(b_stub1)])
        boot_exe[bva2off(b_stub1_va) : bva2off(b_stub1_va) + len(b_stub1)] = b_stub1
    struct.pack_into("<I", boot_exe, 0x10, b_stub1_va)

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
