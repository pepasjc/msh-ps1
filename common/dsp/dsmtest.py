"""Unicorn tests for the DSP tile decoders (common/dsp/dsmdec.S via dsmpatch.py) + cycle estimates.

  python dsmtest.py GAME rle   [ids]   every tile of the stock files: game's own RLE decoder vs the new one
                                       (output + 64 bytes after it must be equal; callee-saved regs, sp)
  python dsmtest.py GAME dsm   [ids]   every tile of games/GAME/work/dsp/<dir>/ files (default dsm) through the
                                       new decoder vs the stock tile
  python dsmtest.py GAME dsh   [ids]   every tile of games/GAME/work/dsp/<dir>/ (default dsh) through the new entry
                                       (DSH1 decoder at 0x801fe200 / MvC 0x801fd800) vs the STOCK decoder on the stock file, output +
                                       64 bytes (the stock RLE overrun included)
  python dsmtest.py GAME play IDS DIR..  play-weighted cyc/byte per tier (hot/<label>.json volume); "rle" = stock file
  python dsmtest.py GAME tiercost       the same for every character with play data and every tier dir
                                       -> games/GAME/work/dsp/tiercost.json {label: {tier: cyc_per_byte_x10}}
env DSMREF=<dir>: the reference is the (stock-format, RLE) file in that dir instead of the stock file (cut tiers:
DSMREF=cut16_stock DSMDIR=dsa_cut16 dsmtest.py mvc dsm / DSMDIR=dsh_cut16 ... dsh).
MvC: the patched image is the loader's pointer build (dsmpatch.TEST: DSH1 + DSA1 routes via the words at 0x8001b4f0/4,
decoders at 0x801fd400 / 0x801fd808) unless env DSH=0 (DSM1 + RLE only).  "dsa" files: `dsmtest.py mvc dsm` with DSMDIR.
  python dsmtest.py GAME cost  [ids]   R3000/Beetle cost model (tools/speed/decode/cost.py): cycles per output
                                       byte, stock RLE (old decoder), new RLE, DSM1; env DSMDIR=<dir> for the file set
Memory image: the game's fight RAM dump (MSHvSF ram_co4.bin, MvC ram_fight1.bin) + patches; the file under test is
written to FILEBASE and section-table slot 0 points at its pixel section (all other slots cleared).
"""
import os, sys, struct, time
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, HERE); sys.path.insert(0, os.path.join(ROOT, "tools", "speed", "decode")); sys.path.insert(0, os.path.join(ROOT, "tools"))
import dsp as D, dsmpatch as P
import dlib as DL

RAM = {"mshvsf": "games/mshvsf/work/ram_co4.bin", "mvc": "games/mvc/work/ram_fight1.bin"}
FILEBASE, DST = 0x80100000, 0x80180000
SLACK = 64


DSH = None if os.environ.get("DSH", "1") == "0" else True     # MvC: test the dispatch build with the DSH1 route


def image(game, patched, dsh=DSH):
    m = bytearray(open(os.path.join(ROOT, RAM[game]), "rb").read())
    if patched:                                      # EXE patches + decoders + pointer words (dsmpatch.TEST layout)
        for a, d in (P.test_pokes(game) if dsh else P.patches(game)): m[a & 0x1fffff:(a & 0x1fffff) + len(d)] = d
    return m


class Run:
    def __init__(self, game, patched):
        self.g = game; self.uc = DL.UC(image(game, patched)); self.uc.mu.mem_map(0x1f800000, 0x1000)
        self.fn = P.GAMES[game]["dec"][0]

    def load(self, data):
        """data = DSP bytes -> address of its pixel section"""
        mu = self.uc.mu
        mu.mem_write(FILEBASE & 0x1fffff, data + bytes(64))
        tab = P.GAMES[self.g]["tab"]
        if not os.environ.get("KEEPTAB"):            # KEEPTAB=1: keep the fight dump's table (real dispatch cost)
            mu.mem_write(tab & 0x1fffff, bytes(4 * P.GAMES[self.g]["nslot"]))
        mu.mem_write(tab & 0x1fffff, struct.pack("<I", FILEBASE + 0x14))
        return FILEBASE + 0x14

    def call(self, src, n, count=False):
        return self.uc.call(self.fn, src, DST, n, n_read=n + SLACK, count=count)


def files(game, ids, sub=None):
    for c in ids:
        b, base, l = D.char_dsp(game, c)
        x = D.DSP(b, base)
        if os.environ.get("DSMREF"):                 # reference = a modified stock DSP (e.g. cut16_stock, dscut.py)
            x = D.DSP(open(os.path.join(ROOT, "games", game, "work", "dsp", os.environ["DSMREF"], l + ".DSP"), "rb").read())
        new = open(os.path.join(ROOT, "games", game, "work", "dsp", sub, l + ".DSP"), "rb").read() if sub else None
        yield l, x, new


def t_rle(game, ids):
    old, new = Run(game, False), Run(game, True)
    tot = bad = 0
    for l, x, _ in files(game, ids):
        b0 = old.load(x.d); new.load(x.d)
        nb = 0
        for t in x.tiles:
            a = old.call(b0 + t.off, t.n); c = new.call(b0 + t.off, t.n)
            nb += 1; bad += a != c
        tot += nb
        print("%s tiles %5d mismatching so far %d" % (l, nb, bad), flush=True)
    print("TOTAL rle tiles %d mismatching %d" % (tot, bad))


def t_dsm(game, ids, sub):
    new = Run(game, True); tot = bad = 0
    for l, x, data in files(game, ids, sub):
        x.decode_all(); y = D.DSP(data)
        b = new.load(data); nb = 0
        for t, u in zip(x.tiles, y.tiles):
            out = new.call(b + u.off, t.n)
            nb += 1; bad += out[:t.n] != t.raw
        tot += nb
        print("%s tiles %5d mismatching so far %d" % (l, nb, bad), flush=True)
    print("TOTAL %s tiles %d mismatching %d" % (sub, tot, bad))


def t_dsh(game, ids, sub):
    """every tile of a DSH1 file set through the patched entry vs the STOCK decoder on the stock file: output and
    the 64 bytes after it (DSH1 reproduces the stock RLE overrun past nbytes; RLE tiles behind the DSH1 part too)"""
    old, new = Run(game, False), Run(game, True); tot = bad = 0
    for l, x, data in files(game, ids, sub):
        y = D.DSP(data)
        b0 = old.load(x.d); b1 = new.load(data); nb = 0
        for t, u in zip(x.tiles, y.tiles):
            a = old.call(b0 + t.off, t.n); c = new.call(b1 + u.off, t.n)
            nb += 1; bad += a != c
        tot += nb
        print("%s tiles %5d mismatching so far %d" % (l, nb, bad), flush=True)
    print("TOTAL %s tiles %d mismatching %d (output + %d bytes)" % (sub, tot, bad, SLACK))


def t_cost(game, ids, sub):
    import cost as C
    res = {}
    for which in ("stock", "rle", sub):
        img = image(game, which != "stock")
        cyc = nbytes = 0
        for l, x, data in files(game, ids, sub):
            d = x.d if which in ("stock", "rle") else data
            y = D.DSP(d)
            tl = [(u.off, u.n) for u in y.tiles]
            uc = DL.UC(img); uc.mu.mem_map(0x1f800000, 0x1000)
            m = C.Model()
            mu = uc.mu
            r = Run.__new__(Run); r.g = game; r.uc = uc; r.fn = P.GAMES[game]["dec"][0]
            base = r.load(d)
            rd = lambda a: struct.unpack("<I", bytes(mu.mem_read(a & 0x1fffff, 4)))[0]
            import unicorn as U
            def hook(u_, addr, size, ud):
                info = C.decode_at(rd, addr); sc = False
                if info[0]:
                    i = next(C.md.disasm(struct.pack("<I", rd(addr)), addr))
                    sc = (u_.reg_read(C._ucreg(i.reg_name(i.operands[1].mem.base))) & 0xfff00000) == 0x1f800000
                m.step(addr, info, sc)
            h = mu.hook_add(U.UC_HOOK_CODE, hook, begin=0x80010000, end=0x80200000)
            for off, n in tl: r.call(base + off, n)
            mu.hook_del(h)
            C._dec.clear()
            cyc += m.cyc; nbytes += sum(n for o, n in tl)
            print("  %-6s %s %.2f cyc/byte" % (which, l, m.cyc / sum(n for o, n in tl)), flush=True)
        res[which] = cyc / nbytes
    print("MODEL cycles per output byte (all tiles, uniform weight):", {k: round(v, 2) for k, v in res.items()})


MULPEN = int(os.environ.get("MULPEN", "4"))     # extra cycles per multu/mflo pair (6-cycle multiply, rs = 8-bit operand); only DSA1 multiplies


def tile_cycles(game, data, tl, patched):
    """cost-model cycles for decoding each (off, n) of a DSP image `data` -> list"""
    import cost as C, unicorn as U
    img = image(game, patched)
    uc = DL.UC(img); uc.mu.mem_map(0x1f800000, 0x1000); mu = uc.mu
    r = Run.__new__(Run); r.g = game; r.uc = uc; r.fn = P.GAMES[game]["dec"][0]
    base = r.load(data); m = C.Model()
    rd = lambda a: struct.unpack("<I", bytes(mu.mem_read(a & 0x1fffff, 4)))[0]
    def hook(u_, addr, size, ud):
        info = C.decode_at(rd, addr); sc = False
        if info[0]:
            i = next(C.md.disasm(struct.pack("<I", rd(addr)), addr))
            sc = (u_.reg_read(C._ucreg(i.reg_name(i.operands[1].mem.base))) & 0xfff00000) == 0x1f800000
        m.step(addr, info, sc)
        if info[3].startswith("mfl"): m.cyc += MULPEN           # the cost model counts multu + mflo as 2 cycles
    h = mu.hook_add(U.UC_HOOK_CODE, hook, begin=0x80010000, end=0x80200000)
    out = []
    for off, n in tl:
        c0 = m.cyc; r.call(base + off, n); out.append(m.cyc - c0)
    mu.hook_del(h); C._dec.clear()
    return out


def t_play(game, ids, dirs):
    """play-weighted cycles per decoded byte: per played tile (hot/<label>.json volume) the model cost of one decode"""
    import json
    for l, x, _ in files(game, ids):
        hp = os.path.join(ROOT, "games", game, "work", "dsp", "hot", l + ".json")
        if not os.path.exists(hp): continue
        vol = {int(k): v for k, v in json.load(open(hp)).items()}
        ks = sorted(vol); tot = sum(vol.values())
        row = []
        for d in ["stock"] + dirs:
            data = x.d if d in ("stock", "rle") else open(os.path.join(ROOT, "games", game, "work", "dsp", d, l + ".DSP"), "rb").read()
            y = D.DSP(data)
            cyc = tile_cycles(game, data, [(y.tiles[k].off, y.tiles[k].n) for k in ks], d != "stock")
            w = sum(c / y.tiles[k].n * vol[k] for c, k in zip(cyc, ks)) / tot
            row.append("%s %.2f" % (d, w))
        print("%s play-weighted cyc/byte: %s" % (l, "  ".join(row)), flush=True)


def _tc_job(a):
    game, l, d = a
    import json
    b, base, _ = D.char_dsp(game, int(l[2:4], 16)); x = D.DSP(b, base)
    vol = {int(k): v for k, v in json.load(open(os.path.join(ROOT, "games", game, "work", "dsp", "hot", l + ".json"))).items()}
    ks = sorted(vol); tot = sum(vol.values())
    data = x.d if d in ("stock", "rle") else open(os.path.join(ROOT, "games", game, "work", "dsp", d, l + ".DSP"), "rb").read()
    y = D.DSP(data)
    ns = int(os.environ.get("TC_SAMPLE", "40"))
    if d.startswith("dsa") and ns:
        # DSA1 is ~60x slower to trace: its tiles are SAMPLED with probability ~ volume (importance sampling, seed 1;
        # estimator of the volume-weighted mean = plain mean of the sampled tiles' cyc/byte); RLE tiles stay exact
        import random
        end = struct.unpack_from("<I", y.sec[0], 4)[0]
        ka = [k for k in ks if y.tiles[k].off < end]; kr = [k for k in ks if y.tiles[k].off >= end]
        cr = tile_cycles(game, data, [(y.tiles[k].off, y.tiles[k].n) for k in kr], True) if kr else []
        part = sum(c / y.tiles[k].n * vol[k] for c, k in zip(cr, kr))
        if ka:
            draw = random.Random(1).choices(ka, weights=[vol[k] for k in ka], k=ns)
            uk = sorted(set(draw))
            cu = dict(zip(uk, tile_cycles(game, data, [(y.tiles[k].off, y.tiles[k].n) for k in uk], True)))
            part += sum(cu[k] / y.tiles[k].n for k in draw) / ns * sum(vol[k] for k in ka)
        return l, d, part / tot
    cyc = tile_cycles(game, data, [(y.tiles[k].off, y.tiles[k].n) for k in ks], d != "stock")
    return l, d, sum(c / y.tiles[k].n * vol[k] for c, k in zip(cyc, ks)) / tot


def t_tiercost(game, dirs, nproc=4):
    """play-weighted cyc/byte for every character with hot data and every tier dir -> tiercost.json (x10, int)"""
    import json, glob
    from multiprocessing import Pool
    base = os.path.join(ROOT, "games", game, "work", "dsp")
    labels = sorted(os.path.basename(f)[:-5] for f in glob.glob(os.path.join(base, "hot", "*.json")))
    jobs = [(game, l, d) for l in labels for d in dirs if d in ("stock", "rle") or os.path.exists(os.path.join(base, d, l + ".DSP"))]
    p = os.path.join(base, "tiercost.json")
    res = json.load(open(p)) if os.path.exists(p) else {}
    with Pool(nproc) as pool:
        for l, d, v in pool.imap_unordered(_tc_job, jobs):
            res.setdefault(l, {})[d] = int(round(v * 10))
            print("%s %-10s %.1f cyc/byte" % (l, d, v), flush=True)
            json.dump(res, open(p, "w"), indent=1, sort_keys=True)
    return res


if __name__ == "__main__":
    if sys.argv[2] == "tiercost":
        g = sys.argv[1]
        t_tiercost(g, sys.argv[3:] or ["stock", "rle", "dsh", "dsh_hot4", "dsh_hot8", "dsh_hot16", "dsh_hot32",
                                       "dsm", "dsm_hot16", "dsm_hot32", "dsm_hot64"],
                   int(os.environ.get("NPROC", "4"))); sys.exit()
    if sys.argv[2] == "play":
        g = sys.argv[1]; t_play(g, [int(v, 16) for v in sys.argv[3].split(",")], sys.argv[4:]); sys.exit()
    game, cmd = sys.argv[1], sys.argv[2]
    ids = [int(v, 16) for v in sys.argv[3:]] or D.char_ids(game)
    sub = os.environ.get("DSMDIR", "dsm")
    t0 = time.time()
    if cmd == "dsh": sub = os.environ.get("DSMDIR", "dsh")
    {"rle": lambda: t_rle(game, ids), "dsm": lambda: t_dsm(game, ids, sub), "dsh": lambda: t_dsh(game, ids, sub),
     "cost": lambda: t_cost(game, ids, sub)}[cmd]()
    print("%.0fs" % (time.time() - t0))
