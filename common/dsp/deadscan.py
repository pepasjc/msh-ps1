"""Unreferenced code ranges in the MSHvSF / MvC executables (candidate patch space), as tools/deadcode.py for XvSF.

A range [start, end) between two function prologues is reported when no address inside it is the target of a
jal / j / branch from outside the range, equals a data word, or is built by a lui + lo pair, in the EXE or in any
overlay (every .A0 / .BIN / .ARC on the disc: character code, select, opening, ending, MvC stage overlays such as
DAT/BG09.ARC and DAT/END.ARC, which call into the EXE).  Second opinion for MvC: games/mvc/tools/tagload/refscan.py
(every disc file, any aligned word).  Static only: a break-fill
boot + fight test is required before use (deadtest in tools.py of this directory).

    python deadscan.py mshvsf|mvc [minsize=128]
"""
import os, sys, struct, json
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "tools"))


def load(game):
    g = {"mshvsf": "SLUS_007.93", "mvc": "SLUS_010.59"}[game]
    exe = open(os.path.join(ROOT, "games", game, "disc", g), "rb").read()
    cache = os.path.join(ROOT, "games", game, "work", "dsp", "overlays_arc.bin")       # .A0 / .BIN / .ARC
    if not os.path.exists(cache):
        from iso import Disc
        d = Disc(os.path.join(ROOT, "games", game, "disc", game + ".bin"))
        blobs = []
        for full, lba, sz, fl in d.walk():
            n = full.split("/")[-1].split(";")[0]
            if n.endswith(".A0") or n.endswith(".BIN") or n.endswith(".ARC"):     # .ARC: MvC stage / ending overlays
                b = d.read(lba, sz); blobs.append(struct.pack("<I", len(b)) + b)
        open(cache, "wb").write(b"".join(blobs))
    ov = []; c = open(cache, "rb").read(); p = 0
    while p < len(c):
        n = struct.unpack_from("<I", c, p)[0]; ov.append(c[p + 4:p + 4 + n]); p += 4 + n + 0
    return exe, ov


def words(b):
    return struct.unpack_from("<%dI" % (len(b) // 4), b)


def refs_from(W, base, own, LO, HI):
    n = len(W)
    for i, w in enumerate(W):
        op = w >> 26
        if LO <= w < HI: yield w, base + i * 4, "word"
        if op in (2, 3):
            t = 0x80000000 | ((w & 0x3FFFFFF) << 2)
            if LO <= t < HI: yield t, base + i * 4, "j"
        elif own and (op in (4, 5, 6, 7) or (op == 1 and ((w >> 16) & 31) in (0, 1, 16, 17))):
            imm = w & 0xFFFF
            imm -= 0x10000 if imm & 0x8000 else 0
            yield base + i * 4 + 4 + imm * 4, base + i * 4, "b"
        elif op == 15:
            rt, hi = (w >> 16) & 31, w & 0xFFFF
            if 0x8001 <= hi <= 0x801c:
                for k in range(1, 12):
                    if i + k >= n: break
                    w2 = W[i + k]; op2 = w2 >> 26
                    if ((w2 >> 21) & 31) == rt and op2 in (9, 13, 0x23, 0x21, 0x25, 0x20, 0x24, 0x2b, 0x29, 0x28, 0x22, 0x26):
                        lo = w2 & 0xFFFF
                        v = (hi << 16) + (lo if op2 == 13 else (lo - 0x10000 if lo & 0x8000 else lo))
                        if LO <= v < HI: yield v, base + i * 4, "const"


def scan(game, minsize=128):
    exe, ov = load(game)
    TADDR, TSIZE = struct.unpack_from("<2I", exe, 0x18)
    LO = 0x80010000
    body = exe[0x800:]
    nz = len(body.rstrip(b"\0")); HI = TADDR + ((nz + 3) & ~3)
    W = words(body[:HI - TADDR])
    refs = list(refs_from(W, TADDR, True, LO, HI))
    for b in ov:
        refs += [(t, "ov", k) for t, a, k in refs_from(words(b[:len(b) & ~3]), 0, False, LO, HI) if k != "b"]
    hit = {}
    for t, src, k in refs: hit.setdefault(t & ~3, []).append((src, k))
    w = lambda a: W[(a - TADDR) // 4]
    isprol = lambda x: (x >> 16) == 0x27BD and (x & 0xFFFF) >= 0x8000
    starts = [a for a in range(LO + 16, HI, 4) if isprol(w(a)) and (w(a - 8) == 0x03E00008 or (w(a - 4) == 0 and 0x03E00008 in (w(a - 12), w(a - 16), w(a - 8))))]
    def referenced(a, b):
        for x in range(a, b, 4):
            for src, k in hit.get(x, ()):
                if isinstance(src, int) and a <= src < b and k in ("b", "j"): continue
                return True
        return False
    dead = []
    for i, s in enumerate(starts[:-1]):
        e = starts[i + 1]
        if not referenced(s, e):
            if dead and dead[-1][1] == s: dead[-1][1] = e
            else: dead.append([s, e])
    return [(s, e) for s, e in dead if e - s >= minsize]


if __name__ == "__main__":
    game = sys.argv[1]; ms = int(sys.argv[2]) if len(sys.argv) > 2 else 128
    tot = 0
    for s, e in scan(game, ms):
        tot += e - s; print("%08x-%08x %6d" % (s, e, e - s))
    print("total", tot)
