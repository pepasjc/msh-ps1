"""Per-tile play volume (decoded bytes per tile) from fight runs, via the tilecheck wrapper on the STOCK files and the
stock decoder.  -> games/G/work/dsp/hot/<label>.json {tile index: bytes}
    python hot.py GAME STATE FRAMES [seed]
    python hot.py mvc boot P1 P1P P2 P2P FRAMES SEEDS..   cold boot to a versus fight with that team, then FRAMES random
                                                          frames per seed (DSPs found in RAM; all 4 characters counted)
Only the characters loaded in the savestate are measured (G.LOADED); characters not measured fall back to the
average hot fraction in the tier model.
"""
import os, sys, struct, json, random
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, HERE); sys.path.insert(0, os.path.join(ROOT, "common"))
import dsp as D, dsmpatch as P, ingame as G, tilecheck as T

MOVES = ["", "square", "triangle", "l", "cross", "circle", "r", "down+square", "down+circle", "down+r",
         "up+triangle", "right+l", "left", "right", "down", "up", "l+r"]


def find_loaded(e, game, cids):
    """RAM addresses of the characters' DSPs (search for the first 4 KB of the stock DSP) -> [(addr, cid)]"""
    ram = e.allram(); out = []
    for cid in dict.fromkeys(cids):
        b, base, l = D.char_dsp(game, cid); x = D.DSP(b, base)
        i = ram.find(x.d[:4096])
        if i >= 0: out.append((0x80000000 | i, cid))
        else: print("  %s not found in RAM" % l)
    return out


def collect(e, game, loaded, frames, seed, out=None):
    """random-input frames with the tilelog wrapper on the stock decoder; adds the per-tile volume to hot/<label>.json"""
    rnd = random.Random(seed)
    at = T.WRAP[game]; code, log = T.wrapper(game, at)
    e.poke(at, code); e.poke(log, bytes(4 + 12 * T.MAXN))
    for site in T.CALLS[game]:
        w = struct.unpack("<I", e.ram(site, 4))[0]
        assert w in (0x0C000000 | ((P.GAMES[game]["dec"][0] >> 2) & 0x3FFFFFF), 0x0C000000 | ((at >> 2) & 0x3FFFFFF)), hex(site)
        e.poke(site, struct.pack("<I", 0x0C000000 | ((at >> 2) & 0x3FFFFFF)))
    G.flush_icache(e)
    maps = []
    for addr, cid in loaded:
        b, base, l = D.char_dsp(game, cid); x = D.DSP(b, base)
        off = {}
        for t in x.tiles: off.setdefault(t.off, t.idx)
        maps.append((l, addr + 0x14, addr + x.offs[1], off, {}, addr, x.d[:256]))
    p1 = p2 = ""
    for f in range(frames):
        if f % 6 == 0: p1 = rnd.choice(MOVES); p2 = rnd.choice(MOVES)
        e.step(1, p1, p2)
        if f % 300 == 299:                                # a file replaced (match over -> select)? stop counting it
            maps = [m for m in maps if e.ram(m[5], 256) == m[6]]
        n = struct.unpack("<I", e.ram(log, 4))[0]
        if n:
            ent = e.ram(log + 4, 12 * min(n, T.MAXN)); e.poke(log, bytes(4))
            for i in range(min(n, T.MAXN)):
                src, nb, cs = struct.unpack_from("<3I", ent, 12 * i)
                for l, lo, hi, off, vol, a_, h_ in maps:
                    if lo <= src < hi and (src - lo) in off:
                        k = off[src - lo]; vol[k] = vol.get(k, 0) + nb
    out = out or os.path.join(ROOT, "games", game, "work", "dsp", "hot"); os.makedirs(out, exist_ok=True)
    res = {}
    for l, lo, hi, off, vol, a_, h_ in maps:
        p = os.path.join(out, l + ".json")
        old = json.load(open(p)) if os.path.exists(p) else {}
        for k, v in vol.items(): old[str(k)] = old.get(str(k), 0) + v
        json.dump(old, open(p, "w"))
        res[l] = sum(vol.values())
        print(l, "tiles", len(vol), "bytes", sum(vol.values()), "(accumulated tiles %d)" % len(old), flush=True)
    return res


def boot_main(a):
    """python hot.py mvc boot P1 P1P P2 P2P FRAMES SEEDS..   (MvC: cold boot to a versus fight via games/mvc/tools/boot.py,
    savestate work/states/hot_<team>; then per seed FRAMES random-input frames from that state)"""
    game = a[0]; team = tuple(int(v, 16) for v in a[2:6]); frames = int(a[6]); seeds = [int(v) for v in a[7:]] or [1]
    assert game == "mvc"
    sys.path.insert(0, os.path.join(ROOT, "games", "mvc", "tools"))
    import boot as B
    name = "hot_%02x%02x%02x%02x" % team
    from emu import E
    e = E(game)
    if os.path.exists(os.path.join(e.work, "states", name + ".st")): e.loadst(name)
    else: B.boot("versus", team, save=name, e=e)
    loaded = find_loaded(e, game, team)
    if os.environ.get("HOT_ONLY"):                       # count only these characters (hex ids, comma separated)
        only = {int(v, 16) for v in os.environ["HOT_ONLY"].split(",")}
        loaded = [(x, c) for x, c in loaded if c in only]
    print("team", [hex(c) for c in team], "loaded", [(hex(x), hex(c)) for x, c in loaded], flush=True)
    for sd in seeds:
        e.loadst(name)
        collect(e, game, loaded, frames, sd)
        e.shot("hot_%s_%d" % (name, sd))


def main():
    if sys.argv[2] == "boot": return boot_main(sys.argv[1:])
    game, state, frames = sys.argv[1], sys.argv[2], int(sys.argv[3])
    seed = int(sys.argv[4]) if len(sys.argv) > 4 else 1
    rnd = random.Random(seed)
    from emu import E
    e = E(game); e.loadst(state)
    at = T.WRAP[game]; code, log = T.wrapper(game, at)
    e.poke(at, code); e.poke(log, bytes(4 + 12 * T.MAXN))
    for site in T.CALLS[game]: e.poke(site, struct.pack("<I", 0x0C000000 | ((at >> 2) & 0x3FFFFFF)))
    G.flush_icache(e)
    maps = []
    for addr, cid in G.LOADED[game][state]:
        b, base, l = D.char_dsp(game, cid); x = D.DSP(b, base)
        off = {}
        for t in x.tiles: off.setdefault(t.off, t.idx)
        maps.append((l, addr + 0x14, addr + x.offs[1], off, {}))
    p1 = p2 = ""
    for f in range(frames):
        if f % 6 == 0: p1 = rnd.choice(MOVES); p2 = rnd.choice(MOVES)
        e.step(1, p1, p2)
        n = struct.unpack("<I", e.ram(log, 4))[0]
        if n:
            ent = e.ram(log + 4, 12 * min(n, T.MAXN)); e.poke(log, b"\0\0\0\0")
            for i in range(min(n, T.MAXN)):
                src, nb, cs = struct.unpack_from("<3I", ent, 12 * i)
                for l, lo, hi, off, vol in maps:
                    if lo <= src < hi and (src - lo) in off:
                        k = off[src - lo]; vol[k] = vol.get(k, 0) + nb
    out = os.path.join(ROOT, "games", game, "work", "dsp", "hot"); os.makedirs(out, exist_ok=True)
    for l, lo, hi, off, vol in maps:
        p = os.path.join(out, l + ".json")
        old = json.load(open(p)) if os.path.exists(p) else {}
        for k, v in vol.items(): old[str(k)] = old.get(str(k), 0) + v
        json.dump(old, open(p, "w"))
        print(l, "tiles", len(vol), "bytes", sum(vol.values()), "(accumulated tiles %d)" % len(old))
    e.shot("hot_%s_%d" % (state, seed))


if __name__ == "__main__":
    main()
