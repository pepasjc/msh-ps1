"""In-game decode check (the XvSF tilecheck idea): every call of the tile decoder during a fight is logged by a
test wrapper (tilelog.S, placed in RAM that is zero in the fight dumps; the game's jal sites to the decoder are
redirected to it), with (src, n, checksum of the output).  Each call into a character's pixel section is mapped
to its tile and compared with the checksum of the STOCK tile (decoded by the model from the original file).
Calls elsewhere (effects, stage...) go through the RLE path and are counted.

    python tilecheck.py GAME STATE FRAMES [dir|stock]      dir = re-encoded files (games/G/work/dsp/<dir>), default dsm
                                                           (dsh*: the DSH1 decoder is poked to 0x801fe200 / MvC 0x801fd800 too)
Timing differs from the stock run (slower decoder) so the fight diverges; correctness is judged per call.
"""
import os, sys, struct, subprocess, json, time
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, HERE); sys.path.insert(0, os.path.join(ROOT, "common"))
import dsp as D, dsmpatch as P, ingame as G

CALLS = {"mshvsf": [0x80083c58, 0x80084c40, 0x80086408], "mvc": [0x80045a90, 0x8008c434]}
WRAP = {"mshvsf": 0x80013580, "mvc": 0x8007d040}   # inside dead ranges the decoder patch leaves free
MAXN = 18
SAVEAT = [int(v) for v in os.environ.get("TC_SAVE", "").split(",") if v]


def csum(b):
    s = 0
    for x in b: s = (s * 33 + x) & 0xFFFFFFFF
    return s


def wrapper(game, at):
    log = at + 0xb0
    o = os.path.join(P.OBJ, "tilelog_%s" % game)
    subprocess.check_call([P.GCC + "gcc", "-mips1", "-G0", "-mno-abicalls", "-fno-pic", "-DDEC=0x%08x" % P.GAMES[game]["dec"][0],
                           "-DLOG=0x%08x" % log, "-DSAVE=0x%08x" % (at + 0xa0), "-DMAXN=%d" % MAXN, "-c", os.path.join(HERE, "tilelog.S"), "-o", o + ".o"])
    subprocess.check_call([P.GCC + "ld", "-Ttext=0x%08x" % at, "-e", "wrap", o + ".o", "-o", o + ".elf"])
    subprocess.check_call([P.GCC + "objcopy", "-O", "binary", "-j", ".text", o + ".elf", o + ".bin"])
    return open(o + ".bin", "rb").read(), log


def main():
    game, state, frames = sys.argv[1], sys.argv[2], int(sys.argv[3])
    sub = sys.argv[4] if len(sys.argv) > 4 else "dsm"
    from emu import E
    e = E(game); e.loadst(state)
    at = WRAP[game]
    lo, hi = at, at + 0xb0 + 4 + 12 * MAXN
    assert hi <= {"mshvsf": 0x80013748, "mvc": 0x8007d040 + 12224}[game], "wrapper + log leave the dead range"
    assert all(not (a < hi and lo < a + len(b)) for a, b in P.test_pokes(game)), "wrapper overlaps the decoder patch"
    code, log = wrapper(game, at)
    if sub != "stock":                                     # MvC: the loader's pointer build (DSH1 + DSA1 routes)
        for a, b in P.test_patches(game): e.poke(a, b)
        G.install_dsh_decoder(e, game)
    if sub == "rlepatch": sub = "stock"
    e.poke(at, code); e.poke(log, bytes(4 + 12 * MAXN))  # (exactly the log: the bytes after it are live)
    for site in CALLS[game]:
        w = struct.unpack("<I", e.ram(site, 4))[0]
        assert w == 0x0C000000 | ((P.GAMES[game]["dec"][0] >> 2) & 0x3FFFFFF), hex(site)
        e.poke(site, struct.pack("<I", 0x0C000000 | ((at >> 2) & 0x3FFFFFF)))
    maps = []
    for addr, cid in G.LOADED[game][state]:
        G.install_file(e, game, addr, cid, None if sub == "stock" else sub)
        b, base, l = D.char_dsp(game, cid); x = D.DSP(b, base); x.decode_all()
        y = x if sub == "stock" else D.DSP(open(os.path.join(ROOT, "games", game, "work", "dsp", sub, l + ".DSP"), "rb").read())
        exp = {}
        for t, u in zip(x.tiles, y.tiles): exp.setdefault(u.off, set()).add((t.n, csum(t.raw)))
        maps.append((l, addr + 0x14, addr + 0x14 + len(y.sec[0]), exp))
    G.flush_icache(e)
    ok = bad = other = lost = 0; nbytes = 0; t0 = time.time(); perf = []
    for f in range(frames):
        k = (f // 8) % len(G.PAD)
        e.step(1, G.PAD[k], G.PAD[(k + 7) % len(G.PAD)])
        if f + 1 in SAVEAT: open(os.path.join(ROOT, "games", game, "work", "dsp", "tc_%s_%d.st" % (sub, f + 1)), "wb").write(e.state())
        if f % 60 == 59: e.image().save(os.path.join(ROOT, "games", game, "work", "dsp", "ingame", "tc_%s_%04d.png" % (sub, f + 1)))
        n = struct.unpack("<I", e.ram(log, 4))[0]; fb = 0
        if n:
            ent = e.ram(log + 4, 12 * min(n, MAXN)); lost += max(0, n - MAXN)
            e.poke(log, b"\0\0\0\0")
            for i in range(min(n, MAXN)):
                src, nb, cs = struct.unpack_from("<3I", ent, 12 * i)
                for l, lo, hi, exp in maps:
                    if lo <= src < hi:
                        if (nb, cs) in exp.get(src - lo, ()): ok += 1; nbytes += nb; fb += nb
                        else:
                            bad += 1
                            if bad < 10: print("BAD frame %d %s off %x n %d" % (f, l, src - lo, nb))
                        break
                else:
                    other += 1
        perf.append(fb)
    ps = sorted(perf)
    print("decoded character bytes per frame: mean %.0f, p99 %d, max %d" % (sum(ps) / len(ps), ps[int(len(ps) * .99)], ps[-1]))
    print("%s %s %s: %d frames, character tile decodes %d ok (%d bytes), %d BAD, other decodes %d, lost %d  (%.0fs)" % (
        game, state, sub, frames, ok, nbytes, bad, other, lost, time.time() - t0))
    e.image().save(os.path.join(ROOT, "games", game, "work", "dsp", "ingame", "tilecheck_%s_%s.png" % (sub, state)))


if __name__ == "__main__":
    main()
