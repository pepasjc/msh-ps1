"""In-game test of the DSP decoders: from a mid-fight savestate, run N frames
  ref : stock game
  rle : new decoder patched in (stock files)
  dsm : new decoder + the characters' pixel sections replaced by re-encoded ones (files from games/G/work/dsp/<dir>)
and compare the frames (screenshots of every frame, hashes) against ref.  The re-encoded pixel section is written at
the original file address (sec0 start = file + 0x14) and the tile table is rewritten in place; sec1 / sec3 stay where
they are (objects keep pointers into them), so only the decoder path changes.

    python ingame.py GAME STATE FRAMES [dir] [pad]     e.g.  python ingame.py mshvsf co4_fight 600 dsm
pad = scripted input (default: P1 and P2 press attacks so that new frames get decoded).
Output: games/G/work/dsp/ingame/<mode>_<frame>.png every 30 frames, contact sheet, summary of differing frames.
"""
import os, sys, struct, hashlib, json
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, HERE); sys.path.insert(0, os.path.join(ROOT, "common"))
import dsp as D, dsmpatch as P

# file load addresses in the savestates (verified by comparing RAM with the disc file)
LOADED = {"mshvsf": {"co4_fight": [(0x800c9f18, 0x09), (0x80156a90, 0x01)]},
          "mvc": {"fight1": [(0x800dbe1c, 0x09), (0x80178b44, 0x07)]}}

def flush_icache(e):
    """invalidate every I-cache line (Beetle keeps stale code across pokes; tag bit 1 = invalid)"""
    s = bytearray(e.state()); j = s.find(b"ICache_Bulk"); p = j + 15
    assert j > 0 and struct.unpack_from("<I", s, p - 4)[0] == 8192
    for i in range(1024): struct.pack_into("<I", s, p + 8 * i, struct.unpack_from("<I", s, p + 8 * i)[0] | 2)
    e.restore(bytes(s))


def install_dsh_decoder(e, game):
    """the DSH1 decoder where the battle loader puts it (MSHvSF 0x801fe200, MvC 0x801fd800; zero RAM in the fight states)"""
    for a, code in P.test_pokes(game)[len(P.test_patches(game)):]:   # decoders (+ MvC pointer words)
        cur = e.ram(a, len(code))
        assert a < 0x80100000 or cur in (bytes(len(code)), code), "decoder area not free in this state"
        e.poke(a, code)


PAD = ["", "square", "", "", "cross", "", "triangle", "", "", "circle", "", "down", "down+square", "", "right", "right+triangle",
       "", "l", "", "r", "", "", "left", "left", "", "up", "", "", "down+cross", ""]


def install_file(e, game, addr, cid, sub):
    b, base, l = D.char_dsp(game, cid)
    x = D.DSP(b, base)
    assert e.ram(addr, 4096) == x.d[:4096], "%s not at %08x" % (l, addr)
    if sub is None: return l
    y = D.DSP(open(os.path.join(ROOT, "games", game, "work", "dsp", sub, l + ".DSP"), "rb").read())
    assert len(y.sec[0]) <= len(x.sec[0])
    e.poke(addr + 0x14, y.sec[0])
    e.poke(addr + x.offs[2], y.sec[2])                     # tile table (same entry count / dims, new offsets)
    if y.sec[1] != x.sec[1]:                               # cut tiers (dscut.py): frames rewritten in place
        assert len(y.sec[1]) == len(x.sec[1])
        e.poke(addr + x.offs[1], y.sec[1])
    return l


def run(game, state, frames, mode, sub="dsm", every=30):
    from emu import E
    e = E(game); e.loadst(state)
    if mode != "ref":
        for a, b in P.test_patches(game): e.poke(a, b)  # MvC: the loader's pointer build (DSH1 + DSA1 routes)
        install_dsh_decoder(e, game)
    labels = [install_file(e, game, a, c, sub if mode == "dsm" else None) for a, c in LOADED[game][state]]
    out = os.path.join(ROOT, "games", game, "work", "dsp", "ingame"); os.makedirs(out, exist_ok=True)
    flush_icache(e)
    hashes = []; shots = []
    for f in range(frames):
        k = (f // 8) % len(PAD)
        e.step(1, PAD[k], PAD[(k + 7) % len(PAD)])
        im = e.image(); h = hashlib.md5(im.tobytes()).hexdigest(); hashes.append(h)
        if f % every == every - 1:
            p = os.path.join(out, "%s_%s_%04d.png" % (mode, state, f + 1)); im.save(p); shots.append(p)
    st = dict(mode=mode, labels=labels, hashes=hashes, shots=shots,
              objs=[e.ram(a, 0x60).hex() for a in (0x80070b50, 0x80070f10)] if game == "mshvsf" else [])
    json.dump(st, open(os.path.join(out, "%s_%s.json" % (mode, state)), "w"))
    return st


if __name__ == "__main__":
    game, state, frames = sys.argv[1], sys.argv[2], int(sys.argv[3])
    mode = sys.argv[4] if len(sys.argv) > 4 else "dsm"
    sub = sys.argv[5] if len(sys.argv) > 5 else "dsm"
    if mode == "compare":
        out = os.path.join(ROOT, "games", game, "work", "dsp", "ingame")
        ref = json.load(open(os.path.join(out, "ref_%s.json" % state)))
        for m in sys.argv[5:]:
            s = json.load(open(os.path.join(out, "%s_%s.json" % (m, state))))
            diff = [i for i, (a, b) in enumerate(zip(ref["hashes"], s["hashes"])) if a != b]
            print("%-4s vs ref: %d frames, %d differ%s" % (m, len(s["hashes"]), len(diff), (" (first %d)" % diff[0]) if diff else ""))
        sys.exit()
    st = run(game, state, frames, mode, sub)
    print(mode, st["labels"], "frames", frames)
