"""Upgrade Marvel Super Heroes (PS1) VAB sound banks from CPS2 QSound ROMs (msh.zip).

Stock MSH PS1 fighter voices (SE_DATA/PL00..PL0B.VB) are downsampled to 7,415 Hz
(center=91, shift=17 at MIDI note 60) and time-compressed to fit in 41-83 KB per fighter,
leaving ~148 KB of PS1 SPU RAM completely unused during battle.

This module:
  1. Waveform-confirms non-looped VAGs in SE_DATA/PL00..PL0B, SELECT/SELECT, and SYS/SYSTEM
     against CPS2 QSound ROMs (Z80 table @ 0x8000, byte-swapped signed 8-bit .11m+.12m)
     using vectorized windowed-chunk FFT normalized cross-correlation (robust to Capcom's
     1997 PS1 time-compression/splicing!).
  2. Re-encodes confirmed VAGs at full native CPS2 QSound bandwidth (12,019-16,046 Hz,
     ~1.6x-2.2x stock bandwidth!) using pepa.audio.resample (Kaiser windowed-sinc) and
     pepa.systems.ps1.spuadpcm.encode (beam-search SPU-ADPCM), RMS-matched with zero clipping.
  3. Updates VabHdr.fsize, VagAtr (center, shift), and VAG size tables in .VH, strictly
     respecting the PS1 512 KB SPU RAM ceiling (0x1010 + SYSTEM + 2 * max(PLxx) <= 0x7F000).
  4. Never commits arcade audio bytes; gracefully skips if msh.zip is absent.
"""
from __future__ import annotations

import hashlib
import json
import math
import struct
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

import numpy as np

_TOOLS_DIR = str(Path(__file__).resolve().parent)
if _TOOLS_DIR not in sys.path:
    sys.path.insert(0, _TOOLS_DIR)

import paths
from pepa.audio.resample import resample
from pepa.disc.iso import Disc
from pepa.systems.arcade import qsound
from pepa.systems.ps1 import spuadpcm

AUDIO_CACHE_VER = "v2"
SPU_BASE = 0x1010
SPU_CEIL = 0x61000            # MSH.EXE stores SO*OBJ.TXL @ 0x61000..0x66800 & GAMESYS.TXL @ 0x66800..0x7BA90 in SPU RAM!
FIGHTER_MAX_VB = 0x17800      # 96,256 B (94 KB) per fighter slot -> leaves 200,688 B for SYS/SYSTEM.VB (< 0x61000!)
MAX_TARGET_RATE = 16046.0     # Cap high-rate SFX at ~16 kHz (voices are 12,019 Hz native)


def ps1_rate(center: int, shift: int) -> float:
    """Exact PsyQ Note2Pitch(center, shift, note=60, fine=0) playback sample rate in Hz."""
    return 44100.0 * (2.0 ** ((60.0 - center + shift / 128.0) / 12.0))


def rate_to_center_shift(hz: float) -> tuple[int, int]:
    """Convert desired playback rate (Hz at MIDI note 60, fine 0) to PS1 VAB (center, shift)."""
    semis = 60.0 - 12.0 * math.log2(hz / 44100.0)
    center = int(math.ceil(semis))
    shift = int(round((center - semis) * 128.0))
    if shift >= 128:
        center -= 1
        shift = 0
    if shift < 0:
        shift = 0
    center = max(0, min(127, center))
    return center, shift


def shift_center_shift(center: int, shift: int, ratio: float) -> tuple[int, int]:
    """Scale an existing (center, shift) tone's playback rate by `ratio`."""
    return rate_to_center_shift(ps1_rate(center, shift) * ratio)


def is_looped_vag(raw: bytes) -> bool:
    """True if any SPU-ADPCM block before the trailing filler has the repeat flag (bit 1)."""
    n = len(raw)
    for off in range(0, max(0, n - 16), 16):
        fl = raw[off + 1]
        if (fl & 2) and fl != 7:
            return True
    return False


@dataclass
class VabParsed:
    vh: bytes
    vb: bytes
    n_prog: int
    n_tone: int
    n_vag: int
    vag_table_off: int
    vag_sizes: list[int]                              # index 0..255 (byte sizes)
    vag_tones: dict[int, list[tuple[int, int, int]]]  # vid -> [(tone_off, center, shift), ...]
    vag_raws: dict[int, bytes]                        # vid -> raw VAG bytes


def parse_vab(vh: bytes, vb: bytes) -> VabParsed:
    magic, ver, vab_id, fsize, res, n_prog, n_tone, n_vag = struct.unpack_from("<4sIIIHHHH", vh, 0)
    assert magic == b"pBAV", f"Not a VAB header: {magic!r}"
    prog_tones = [(p, vh[32 + p * 16]) for p in range(128) if vh[32 + p * 16] > 0]
    pos = 32 + 128 * 16
    vag_tones: dict[int, list[tuple[int, int, int]]] = {}
    for _p, _nt in prog_tones:
        for _ti in range(16):
            _pri, _mode, _vol, _pan, center, shift, _mn, _mx = struct.unpack_from("<BBBBBBBB", vh, pos)
            vag, = struct.unpack_from("<H", vh, pos + 22)
            if vag != 0:
                vag_tones.setdefault(vag, []).append((pos, center, shift))
            pos += 32
    vag_table_off = pos
    raw_sizes = struct.unpack_from("<256H", vh, pos)
    vag_sizes = [s * 8 for s in raw_sizes]
    vag_raws: dict[int, bytes] = {}
    off = 0
    for vid in range(1, n_vag + 1):
        sz = vag_sizes[vid]
        vag_raws[vid] = vb[off : off + sz]
        off += sz
    assert off == len(vb), f"VAB VB size mismatch: sum={off} != {len(vb)}"
    return VabParsed(vh, vb, n_prog, n_tone, n_vag, vag_table_off, vag_sizes, vag_tones, vag_raws)


def rebuild_vab(
    parsed: VabParsed,
    new_vags: dict[int, bytes],
    tone_updates: dict[int, tuple[int, int]],
) -> tuple[bytes, bytes]:
    """Rebuild (.VH, .VB) with replaced VAG bodies and updated (center, shift) tone headers."""
    vh = bytearray(parsed.vh)
    for tone_off, (center, shift) in tone_updates.items():
        vh[tone_off + 4] = center
        vh[tone_off + 5] = shift

    vb = bytearray()
    for vid in range(1, parsed.n_vag + 1):
        body = new_vags.get(vid, parsed.vag_raws[vid])
        assert (len(body) & 15) == 0, f"VAG {vid} not 16-byte aligned: {len(body)}"
        sz8 = len(body) // 8
        assert sz8 <= 0xFFFF, f"VAG {vid} exceeds u16 size table: {len(body)}"
        struct.pack_into("<H", vh, parsed.vag_table_off + vid * 2, sz8)
        vb += body

    struct.pack_into("<I", vh, 12, len(vh) + len(vb))
    return bytes(vh), bytes(vb)


def fast_xcorr_np(x: np.ndarray, y: np.ndarray) -> tuple[float, int, int]:
    """Vectorized FFT normalized cross-correlation. Returns (abs_ncc, lag_in_y, sign)."""
    nx, ny = len(x), len(y)
    if nx < 32 or ny < 32:
        return 0.0, 0, 1
    xf = x.astype(np.float64)
    xf -= xf.mean()
    norm_x = float(np.linalg.norm(xf))
    if norm_x < 1e-6:
        return 0.0, 0, 1
    yf = y.astype(np.float64)
    yf -= yf.mean()
    nfft = 1 << (nx + ny - 1).bit_length()
    cc = np.fft.irfft(np.fft.rfft(yf, nfft) * np.conj(np.fft.rfft(xf, nfft)), nfft)
    pad = min(nx // 4, 256)
    lags = np.arange(-pad, max(0, ny - nx) + pad + 1)
    y0 = np.maximum(0, lags)
    y1 = np.minimum(ny, lags + nx)
    valid = (y1 - y0) >= int(nx * 0.70)
    lags = lags[valid]
    y0 = y0[valid]
    y1 = y1[valid]
    if len(lags) == 0:
        return 0.0, 0, 1
    y2 = np.empty(ny + 1, dtype=np.float64)
    y2[0] = 0.0
    np.cumsum(yf * yf, out=y2[1:])
    ey = y2[y1] - y2[y0]
    good = ey > 1e-6
    if not np.any(good):
        return 0.0, 0, 1
    lags = lags[good]
    ey = ey[good]
    cval = cc[lags % nfft]
    ncc = cval / (norm_x * np.sqrt(ey))
    bi = int(np.argmax(np.abs(ncc)))
    return float(abs(ncc[bi])), int(lags[bi]), (1 if ncc[bi] >= 0 else -1)


@dataclass
class VabMatch:
    sample: qsound.QSample
    arc_rate: float
    start_arc: int
    end_arc: int
    score: float
    top_ncc: float
    ps1_rms: float
    sign: int


class QSoundMatcher:
    """Pre-resampled CPS2 QSound sample matcher for MSH PS1 VABs."""

    def __init__(self, qs: qsound.QSoundRom):
        self.qs = qs
        self._banks: dict[float, list[tuple[int, qsound.QSample, float, np.ndarray]]] = {}

    def _get_bank(self, target_r: float) -> list[tuple[int, qsound.QSample, float, np.ndarray]]:
        key = round(target_r, 1)
        if key not in self._banks:
            out = []
            for smp in self.qs.samples:
                # Capcom PS1 port treated QSound clock as 24,000 Hz (vs hardware 24,038.46 Hz)
                ar_nom = smp.rate * (12000.0 / 12019.23)
                rates = [ar_nom]
                if abs(ar_nom - 12000.0) > 50.0 and len(smp.pcm) >= 3000:
                    rates.append(12000.0)
                for r_try in rates:
                    rat = target_r / r_try
                    if 0.15 <= rat <= 1.5:
                        frac = Fraction(rat).limit_denominator(512)
                        ds = resample(smp.pcm, frac.numerator, frac.denominator)
                        out.append((smp.index, smp, r_try, ds))
            self._banks[key] = out
        return self._banks[key]

    def match(self, ps1_pcm: np.ndarray, r_ps1: float) -> VabMatch | None:
        s0, s1 = qsound._trim_silence(ps1_pcm)
        p1 = ps1_pcm[s0:s1]
        if len(p1) < 128:
            return None
        ps1_rms = float(np.sqrt(np.mean(p1.astype(np.float64) ** 2)))
        if ps1_rms < 15.0:
            return None

        bank = self._get_bank(r_ps1)
        w = min(512, max(128, len(p1) // 3))
        step = max(w, (len(p1) - w) // 4) if len(p1) > w else w
        starts = list(range(0, max(1, len(p1) - w + 1), step))[:5]
        energies = [
            float(np.dot(p1[s : s + w].astype(np.float64), p1[s : s + w].astype(np.float64)))
            for s in starts
        ]
        s_best = starts[int(np.argmax(energies))]
        seg0 = p1[s_best : s_best + w]

        best: tuple | None = None
        for idx, smp, ar, ds in bank:
            if len(ds) < len(p1) * 0.65 or len(ds) > len(p1) * 2.6:
                continue
            ncc0, _lag0, _sgn0 = fast_xcorr_np(seg0, ds)
            if ncc0 < 0.48:
                continue
            scores, lags, signs = [], [], []
            for s in starts:
                nc, lg, sg = fast_xcorr_np(p1[s : s + w], ds)
                scores.append(nc)
                lags.append(lg)
                signs.append(sg)
            mono = sum(1 for i in range(1, len(lags)) if lags[i] >= lags[i - 1] - w // 2)
            mono_frac = mono / max(1, len(lags) - 1) if len(lags) > 1 else 1.0
            med = float(np.median(scores))
            top = float(max(scores))
            sc = med * (0.5 + 0.5 * mono_frac)
            if best is None or sc > best[0]:
                dom_sign = 1 if sum(signs) >= 0 else -1
                best = (sc, top, med, mono_frac, smp, ar, lags, scores, dom_sign, len(ds))

        if best is None:
            return None
        sc, top, _med, mono_frac, smp, ar, lags, scores, dom_sign, dslen = best
        if not (sc >= 0.52 or (top >= 0.72 and mono_frac >= 0.75)):
            return None

        # Anchor arcade span cleanly on the strongly correlated chunks (undoing time-compression!)
        inv_scale = ar / r_ps1
        good_pts = [(starts[i], lags[i]) for i in range(len(starts)) if scores[i] >= 0.45]
        if not good_pts:
            good_pts = [(starts[0], lags[0]), (starts[-1], lags[-1])]
        first_s, first_lag = good_pts[0]
        last_s, last_lag = good_pts[-1]

        # Back-project lead-in before first good chunk and tail after last good chunk
        lead_ds = max(0, first_lag - first_s - min(s0, 96))
        tail_rem = max(0, (len(p1) - (last_s + w)) + min(len(ps1_pcm) - s1, 160))
        end_ds = min(dslen, last_lag + w + int(tail_rem * 1.15))

        st_arc = max(0, int(round(lead_ds * inv_scale)))
        en_arc = min(len(smp.pcm), max(st_arc + 64, int(round(end_ds * inv_scale))))

        # If matched span covers >= 82% of the entire arcade sample, take the clean full sample!
        if (en_arc - st_arc) >= int(len(smp.pcm) * 0.82):
            st_arc = 0
            en_arc = len(smp.pcm)

        return VabMatch(smp, ar, st_arc, en_arc, sc, top, ps1_rms, dom_sign)


def render_upgraded_vag(
    hit: VabMatch,
    target_rate: float,
    max_bytes: int | None = None,
) -> tuple[bytes, float]:
    """Resample & beam-search ADPCM encode an arcade match at exact PS1 quantized rate."""
    center, shift = rate_to_center_shift(target_rate)
    actual_rate = ps1_rate(center, shift)
    seg = hit.sample.pcm[hit.start_arc : hit.end_arc].astype(np.float64) * float(hit.sign)
    if len(seg) < 28:
        return b"", actual_rate

    cur_rms = float(np.sqrt(np.mean(seg * seg)))
    if cur_rms > 1.0 and hit.ps1_rms > 1.0:
        peak = max(1.0, float(np.max(np.abs(seg))))
        gain = min(hit.ps1_rms / cur_rms, 30000.0 / peak)
        seg = seg * gain

    # 2 ms smooth linear fade-out at end to guarantee zero click
    fade_n = min(len(seg) // 4, max(16, int(round(hit.arc_rate * 0.002))))
    if fade_n > 1:
        seg[-fade_n:] *= np.linspace(1.0, 0.0, fade_n)
    seg_i16 = np.clip(np.round(seg), -32768, 32767).astype(np.int16)

    frac = Fraction(actual_rate / hit.arc_rate).limit_denominator(512)
    rs = resample(seg_i16, frac.numerator, frac.denominator)
    if max_bytes is not None:
        max_blocks = max(1, (max_bytes - 32) // 16)
        max_samples = max_blocks * 28
        if len(rs) > max_samples:
            rs = rs[:max_samples].copy()
            f = min(len(rs), 32)
            rs[-f:] = (rs[-f:].astype(np.float64) * np.linspace(1.0, 0.0, f)).astype(np.int16)

    blocks = spuadpcm.encode(rs)
    return spuadpcm.frame_body(blocks), actual_rate


def upgrade_single_vab(
    name: str,
    vh: bytes,
    vb: bytes,
    matcher: QSoundMatcher,
    max_vb_bytes: int,
    max_rate: float = MAX_TARGET_RATE,
) -> tuple[bytes, bytes, dict]:
    """Upgrade one VAB (.VH + .VB) within `max_vb_bytes` SPU RAM budget."""
    parsed = parse_vab(vh, vb)
    candidates: list[tuple[int, float, VabMatch, float, int]] = []  # (vid, orig_r, hit, tgt_r, est_bytes)

    for vid in range(1, parsed.n_vag + 1):
        raw = parsed.vag_raws[vid]
        tones = parsed.vag_tones.get(vid, [])
        if not tones or len(raw) <= 32 or is_looped_vag(raw):
            continue
        # Primary rate: highest rate among tones using this VAG (or the single tone's rate)
        distinct_cs = sorted(set((c, s) for _, c, s in tones))
        primary_c, primary_s = distinct_cs[0]  # lowest center = highest playback rate
        r_orig = ps1_rate(primary_c, primary_s)

        pcm = spuadpcm.decode(raw)
        hit = matcher.match(pcm, r_orig)
        if hit is None:
            continue

        # Target rate: full native arcade rate (capped at max_rate); must improve over stock!
        tgt_r = min(hit.arc_rate, max_rate)
        if tgt_r <= r_orig * 1.05:
            # Even at same rate, CPS2 8-bit PCM -> beam-search ADPCM is cleaner,
            # so keep native rate as long as it doesn't shrink bandwidth!
            tgt_r = max(r_orig, min(hit.arc_rate, max_rate))

        # Check multi-pitch tones stay within valid PS1 MIDI center range 0..127
        ratio = tgt_r / r_orig
        valid_tones = True
        for _, tc, ts in tones:
            nc, _ns = shift_center_shift(tc, ts, ratio)
            if not (12 <= nc <= 115):
                valid_tones = False
                break
        if not valid_tones:
            continue

        span_len = hit.end_arc - hit.start_arc
        est_samp = int(math.ceil(span_len * tgt_r / hit.arc_rate))
        est_bytes = 32 + ((est_samp + 27) // 28) * 16
        candidates.append((vid, r_orig, hit, tgt_r, est_bytes))

    # Budget packing: prioritize biggest bandwidth gain (lowest stock rate first, then best NCC!)
    # If total exceeds max_vb_bytes, first gently lower rates above 12,021 Hz to 12,021 Hz,
    # then greedily pick best bandwidth-gain-per-extra-byte!
    cur_vb = len(vb)
    chosen: dict[int, tuple[float, VabMatch, float]] = {}

    def total_est(items: list[tuple[int, float, VabMatch, float, int]]) -> int:
        delta = sum(eb - len(parsed.vag_raws[v]) for v, _, _, _, eb in items)
        return cur_vb + delta

    work = list(candidates)
    if total_est(work) > max_vb_bytes:
        # Step 1: cap >12,021 Hz upgrades to 12,021 Hz (still +62% over 7.4 kHz!)
        work2 = []
        for vid, r_orig, hit, tgt_r, _eb in work:
            tr2 = min(tgt_r, max(r_orig, 12021.0))
            est_s = int(math.ceil((hit.end_arc - hit.start_arc) * tr2 / hit.arc_rate))
            eb2 = 32 + ((est_s + 27) // 28) * 16
            work2.append((vid, r_orig, hit, tr2, eb2))
        work = work2

    if total_est(work) <= max_vb_bytes:
        for vid, r_orig, hit, tgt_r, _eb in work:
            chosen[vid] = (r_orig, hit, tgt_r)
    else:
        # Step 2: greedy pack by bandwidth-gain-per-extra-byte (5.5 kHz & 7.4 kHz first!)
        slack = max_vb_bytes - cur_vb
        ranked = []
        for vid, r_orig, hit, tgt_r, eb in work:
            extra = eb - len(parsed.vag_raws[vid])
            bw_gain = tgt_r / max(1.0, r_orig)
            # Free or shrinking upgrades first, then highest bw_gain / extra
            prio = 1e9 if extra <= 0 else (bw_gain * bw_gain * hit.score) / extra
            ranked.append((prio, extra, vid, r_orig, hit, tgt_r))
        ranked.sort(key=lambda x: -x[0])
        for _prio, extra, vid, r_orig, hit, tgt_r in ranked:
            if extra <= slack:
                chosen[vid] = (r_orig, hit, tgt_r)
                slack -= extra

    # Encode all chosen VAGs in parallel using beam-search SPU-ADPCM!
    vids_sorted = sorted(chosen.keys())
    with ThreadPoolExecutor() as pool:
        futs = {
            vid: pool.submit(render_upgraded_vag, chosen[vid][1], chosen[vid][2])
            for vid in vids_sorted
        }
        rendered = {vid: futs[vid].result() for vid in vids_sorted}

    # Final exact-byte budget enforcement (beam-search length is exact to 16 bytes)
    new_vags: dict[int, bytes] = {}
    tone_updates: dict[int, tuple[int, int]] = {}
    running_vb = cur_vb
    upgraded_rates: list[tuple[float, float]] = []

    # Sort by lowest stock rate first if we need to drop 1 item for rounding
    for vid in sorted(vids_sorted, key=lambda v: chosen[v][0]):
        body, actual_rate = rendered[vid]
        if not body:
            continue
        delta = len(body) - len(parsed.vag_raws[vid])
        if running_vb + delta > max_vb_bytes:
            continue
        running_vb += delta
        new_vags[vid] = body
        r_orig = chosen[vid][0]
        ratio = actual_rate / r_orig
        for tone_off, tc, ts in parsed.vag_tones[vid]:
            tone_updates[tone_off] = shift_center_shift(tc, ts, ratio)
        upgraded_rates.append((r_orig, actual_rate))

    new_vh, new_vb = rebuild_vab(parsed, new_vags, tone_updates)
    assert len(new_vb) <= max_vb_bytes, f"{name} exceeded budget: {len(new_vb)} > {max_vb_bytes}"

    avg_old_hz = float(np.mean([a for a, _ in upgraded_rates])) if upgraded_rates else 0.0
    avg_new_hz = float(np.mean([b for _, b in upgraded_rates])) if upgraded_rates else 0.0
    stats = {
        "name": name,
        "n_vag": parsed.n_vag,
        "matched": len(candidates),
        "upgraded": len(new_vags),
        "old_vb": len(vb),
        "new_vb": len(new_vb),
        "avg_old_hz": round(avg_old_hz, 1),
        "avg_new_hz": round(avg_new_hz, 1),
    }
    return new_vh, new_vb, stats


def upgrade_all_vabs(disc_path: str | Path, use_cache: bool = True) -> dict | None:
    """Upgrade all 14 MSH VABs (12 fighters + SELECT + SYSTEM).

    Returns dict with keys:
      'files': { 'SE_DATA/PL00.VH': bytes, 'SE_DATA/PL00.VB': bytes, ... }
      'sys_vb_stride': int (16-byte aligned SPU size for slot 0)
      'fighter_vb_stride': int (16-byte aligned SPU size for slot 1 & slot 2)
      'stats': list[dict]
    Returns None if msh.zip is not available.
    """
    zp = paths.arcade_zip()
    if zp is None:
        print("[audio] CPS2 msh.zip not found — keeping stock PS1 audio.", flush=True)
        return None

    cache_dir = paths.WORK / "audio_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    meta_path = cache_dir / f"msh_audio_{AUDIO_CACHE_VER}.json"

    d = Disc(str(disc_path))
    try:
        fmap = {full: (lba, sz) for full, lba, sz, fl in d.walk() if not (fl & 2)}
        vab_names = [f"SE_DATA/PL{i:02X}" for i in range(12)] + ["SELECT/SELECT", "SYS/SYSTEM"]
        orig_data = {}
        h = hashlib.sha1(AUDIO_CACHE_VER.encode())
        for base in vab_names:
            vh = d.read(*fmap[f"{base}.VH"])
            vb = d.read(*fmap[f"{base}.VB"])
            orig_data[base] = (vh, vb)
            h.update(hashlib.sha1(vh + vb).digest())
        sig = h.hexdigest()
    finally:
        d.close()

    if use_cache and meta_path.is_file():
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        if meta.get("sig") == sig:
            files = {}
            ok = True
            for base in vab_names:
                safe = base.replace("/", "_")
                p_vh = cache_dir / f"{safe}.VH"
                p_vb = cache_dir / f"{safe}.VB"
                if not (p_vh.is_file() and p_vb.is_file()):
                    ok = False
                    break
                files[f"{base}.VH"] = p_vh.read_bytes()
                files[f"{base}.VB"] = p_vb.read_bytes()
            if ok:
                print(
                    f"[audio] Loaded cached QSound upgrade ({meta['total_upgraded']}/{meta['total_vags']} VAGs, "
                    f"SPU: SYS={meta['sys_vb_stride']:,} + 2x{meta['fighter_vb_stride']:,} = "
                    f"{SPU_BASE + meta['sys_vb_stride'] + 2*meta['fighter_vb_stride']:,} / 524,288 B)",
                    flush=True,
                )
                return {
                    "files": files,
                    "sys_vb_stride": meta["sys_vb_stride"],
                    "fighter_vb_stride": meta["fighter_vb_stride"],
                    "stats": meta["stats"],
                }

    print(f"[audio] Loading CPS2 QSound ROMs from {zp} ...", flush=True)
    qs = qsound.load_zip(str(zp))
    matcher = QSoundMatcher(qs)

    files: dict[str, bytes] = {}
    stats: list[dict] = []

    # 1. Upgrade all 12 fighters first (budget = FIGHTER_MAX_VB each) so we know exact max_fighter_vb!
    max_fighter_vb = 0
    for ci in range(12):
        base = f"SE_DATA/PL{ci:02X}"
        vh, vb = orig_data[base]
        nvh, nvb, st = upgrade_single_vab(base, vh, vb, matcher, max_vb_bytes=FIGHTER_MAX_VB)
        files[f"{base}.VH"] = nvh
        files[f"{base}.VB"] = nvb
        stats.append(st)
        max_fighter_vb = max(max_fighter_vb, len(nvb))
        print(
            f"  {base:14s}: {st['upgraded']:2d}/{st['n_vag']:2d} VAGs | "
            f"{st['avg_old_hz']:6.0f} -> {st['avg_new_hz']:6.0f} Hz | "
            f"{st['old_vb']:6d} -> {st['new_vb']:6d} B (+{st['new_vb']-st['old_vb']:5d})",
            flush=True,
        )

    fighter_vb_stride = (max_fighter_vb + 15) & ~15
    sys_budget = SPU_CEIL - SPU_BASE - 2 * fighter_vb_stride
    assert sys_budget >= len(orig_data["SYS/SYSTEM"][1]), f"SPU budget too tight: {sys_budget}"

    # 2. Upgrade SYS/SYSTEM with ALL remaining SPU RAM!
    base = "SYS/SYSTEM"
    vh, vb = orig_data[base]
    nvh, nvb, st = upgrade_single_vab(base, vh, vb, matcher, max_vb_bytes=sys_budget)
    files[f"{base}.VH"] = nvh
    files[f"{base}.VB"] = nvb
    stats.append(st)
    sys_vb_stride = (len(nvb) + 15) & ~15
    print(
        f"  {base:14s}: {st['upgraded']:2d}/{st['n_vag']:2d} VAGs | "
        f"{st['avg_old_hz']:6.0f} -> {st['avg_new_hz']:6.0f} Hz | "
        f"{st['old_vb']:6d} -> {st['new_vb']:6d} B (+{st['new_vb']-st['old_vb']:5d})",
        flush=True,
    )

    # 3. Upgrade SELECT/SELECT (uses slot 1 + slot 2 during Character Select!)
    select_budget = SPU_CEIL - SPU_BASE - sys_vb_stride
    base = "SELECT/SELECT"
    vh, vb = orig_data[base]
    nvh, nvb, st = upgrade_single_vab(base, vh, vb, matcher, max_vb_bytes=select_budget)
    files[f"{base}.VH"] = nvh
    files[f"{base}.VB"] = nvb
    stats.append(st)
    print(
        f"  {base:14s}: {st['upgraded']:2d}/{st['n_vag']:2d} VAGs | "
        f"{st['avg_old_hz']:6.0f} -> {st['avg_new_hz']:6.0f} Hz | "
        f"{st['old_vb']:6d} -> {st['new_vb']:6d} B (+{st['new_vb']-st['old_vb']:5d})",
        flush=True,
    )

    spu_peak = SPU_BASE + sys_vb_stride + 2 * fighter_vb_stride
    assert spu_peak <= SPU_CEIL, f"SPU RAM overflow: 0x{spu_peak:x} > 0x{SPU_CEIL:x}"
    assert SPU_BASE + sys_vb_stride + len(files["SELECT/SELECT.VB"]) <= SPU_CEIL

    tot_up = sum(s["upgraded"] for s in stats)
    tot_vags = sum(s["n_vag"] for s in stats)
    print(
        f"[audio] TOTAL: {tot_up}/{tot_vags} VAGs upgraded | "
        f"SPU peak = 0x{spu_peak:05x} ({spu_peak:,} / 524,288 B, {100.0*spu_peak/524288:.1f}%)",
        flush=True,
    )

    # Save deterministic cache
    for base in vab_names:
        safe = base.replace("/", "_")
        (cache_dir / f"{safe}.VH").write_bytes(files[f"{base}.VH"])
        (cache_dir / f"{safe}.VB").write_bytes(files[f"{base}.VB"])
    meta_path.write_text(
        json.dumps(
            {
                "sig": sig,
                "sys_vb_stride": sys_vb_stride,
                "fighter_vb_stride": fighter_vb_stride,
                "total_upgraded": tot_up,
                "total_vags": tot_vags,
                "stats": stats,
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    return {
        "files": files,
        "sys_vb_stride": sys_vb_stride,
        "fighter_vb_stride": fighter_vb_stride,
        "stats": stats,
    }


def main() -> None:
    use_cache = "--no-cache" not in sys.argv
    upgrade_all_vabs(paths.IMAGE_BIN, use_cache=use_cache)


if __name__ == "__main__":
    main()
