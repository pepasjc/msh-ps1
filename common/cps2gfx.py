"""cps2gfx.py: CPS2 graphics ROMs -> 16x16 pen tiles (uint8 [n, 16, 16]), MAME's path:
ROM_LOAD64_WORD (13m/15m/17m/19m at +0/+2/+4/+6 of the first half, 14m/16m/18m/20m of the second), cps2_gfx_decode
(recursive 64-bit unshuffle per 2 MB bank), cps1_layout16x16 (planes {24,16,8,0}, x STEP8(0)+STEP8(32), y STEP16(0,64),
128 B per tile, bits MSB first)."""
import numpy as np
def load64(z, names_lo, names_hi):
    halves = []
    for names in (names_lo, names_hi):
        parts = [np.frombuffer(z.read(n), np.uint8).reshape(-1, 2) for n in names]
        halves.append(np.stack(parts, 1).reshape(-1))          # word k of rom j -> 8*k + 2*j
    return np.concatenate(halves)
def unshuffle(buf):                                           # buf: uint64 array (in place, recursive like MAME)
    n = len(buf)
    if n == 2: return
    h = n // 2
    unshuffle(buf[:h]); unshuffle(buf[h:])
    t = buf[h // 2:h].copy(); buf[h // 2:h] = buf[h:h + h // 2]; buf[h:h + h // 2] = t
def decode(gfx):
    g = gfx.copy()
    bank = 0x200000
    for i in range(0, len(g), bank):
        unshuffle(g[i:i + bank].view(np.uint64))
    t = g.reshape(-1, 16, 8)                                  # tile, row, 8 bytes (64 bits)
    bits = np.unpackbits(t, axis=2)                           # MSB first, 64 bits per row
    xs = np.r_[0:8, 32:40]
    pen = np.zeros(t.shape[:2] + (16,), np.uint8)
    for j, po in enumerate((24, 16, 8, 0)):
        pen |= bits[:, :, po + xs] << (3 - j)
    return pen
def tiles_from_zip(z):
    lo = ["mvc.13m", "mvc.15m", "mvc.17m", "mvc.19m"]; hi = ["mvc.14m", "mvc.16m", "mvc.18m", "mvc.20m"]
    return decode(load64(z, lo, hi))
