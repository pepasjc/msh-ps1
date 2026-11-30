"""Test the DSA1 MIPS decoder (dsadec.S; DSA_C=1: the C reference dsadec.c) and test it under unicorn against the stock tiles; cycle cost
with the Beetle cost model.   python dsatest.py GAME DIR ids...   (DIR = dsa | dsa_hotN)"""
import os, sys, struct, subprocess
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, HERE); sys.path.insert(0, os.path.join(ROOT, "tools", "speed", "decode")); sys.path.insert(0, os.path.join(ROOT, "tools"))
import dsp as D, dsmpatch as P, dsmtest as TT
import dlib as DL
ORG = 0x801e0000          # test location only (unicorn)


FIXED = ["-ffixed-%s" % r for r in ("s0", "s1", "s2", "s3", "s4", "s5", "s6", "s7", "fp", "gp", "k0", "k1")]


def build(org=ORG):
    """dsadec.c linked at org -> (bytes, {symbol: address}).  Callee-saved registers fixed; checks the result uses
    no $sp / $s* / $fp / $gp, makes no calls, has no load-delay hazards and that dsa_dec is at org."""
    o = os.path.join(P.OBJ, "dsadec_%08x_%d" % (org, os.getpid()))
    subprocess.check_call([P.GCC + "gcc", "-O2", "-mips1", "-G0", "-mno-abicalls", "-fno-pic", "-msoft-float", "-ffreestanding",
                           "-fno-builtin", "-fno-jump-tables", "-fomit-frame-pointer"] + FIXED +
                          ["-c", os.path.join(HERE, "dsadec.c"), "-o", o + ".o"])
    subprocess.check_call([P.GCC + "ld", "-Ttext=0x%08x" % org, "-e", "dsa_dec", o + ".o", "-o", o + ".elf"])
    subprocess.check_call([P.GCC + "objcopy", "-O", "binary", "-j", ".text", "-j", ".rodata", o + ".elf", o + ".bin"])
    sym = {}
    for l in subprocess.check_output([P.GCC + "nm", o + ".elf"]).decode().splitlines():
        p = l.split()
        if len(p) == 3: sym[p[2]] = int(p[0], 16) & 0xffffffff
    code = open(o + ".bin", "rb").read()
    assert sym["dsa_dec"] == org, "dsa_dec not at the start"
    dis = subprocess.check_output([P.GCC + "objdump", "-d", o + ".elf"]).decode()
    import re
    ins = [l.split("\t")[-1] for l in dis.splitlines() if l.count("\t") >= 2]
    bad = [l for l in ins if re.search(r"\b(sp|s[0-8]|fp|gp|jal|jalr|syscall|break)\b", l)]
    assert not bad, "dsadec uses stack / saved registers / calls:\n" + "\n".join(bad)
    import importlib.util
    spec = importlib.util.spec_from_file_location("dlib2", os.path.join(ROOT, "tools", "speed", "decode", "dlib.py"))
    dl = importlib.util.module_from_spec(spec); spec.loader.exec_module(dl)
    hz = dl.hazards(code, org)
    assert not hz, "load-delay hazards: " + "; ".join(hz)
    return code, sym


def main():
    game, sub = sys.argv[1], sys.argv[2]; ids = [int(v, 16) for v in sys.argv[3:]]
    import dsa as A
    code, sym = A.decoder(ORG) if os.environ.get("DSA_C") != "1" else build()     # asm decoder (DSA_C=1: the C reference)
    print("dsa_dec %d bytes" % len(code))
    import cost as C, unicorn as U
    for c in ids:
        b, base, l = D.char_dsp(game, c); x = D.DSP(b, base); x.decode_all()
        data = open(os.path.join(ROOT, "games", game, "work", "dsp", sub, l + ".DSP"), "rb").read(); y = D.DSP(data)
        end = struct.unpack_from("<I", y.sec[0], 4)[0]
        img = TT.image(game, False); img[ORG & 0x1fffff:(ORG & 0x1fffff) + len(code)] = code
        uc = DL.UC(img); uc.mu.mem_map(0x1f800000, 0x1000); mu = uc.mu
        mu.mem_write(TT.FILEBASE & 0x1fffff, data + bytes(64)); model = TT.FILEBASE + 0x14
        m = C.Model()
        rd = lambda a: struct.unpack("<I", bytes(mu.mem_read(a & 0x1fffff, 4)))[0]
        def hook(u_, addr, size, ud):
            info = C.decode_at(rd, addr); sc = False
            if info[0]:
                i = next(C.md.disasm(struct.pack("<I", rd(addr)), addr))
                sc = (u_.reg_read(C._ucreg(i.reg_name(i.operands[1].mem.base))) & 0xfff00000) == 0x1f800000
            m.step(addr, info, sc)
        h = mu.hook_add(U.UC_HOOK_CODE, hook, begin=ORG, end=ORG + len(code))
        bad = nb = nt = 0
        for t, u in zip(x.tiles, y.tiles):
            if u.off >= end: continue
            out = uc.call(sym["dsa_dec"], model + u.off, TT.DST, t.n, model, n_read=t.n)
            bad += out[:t.n] != t.raw; nb += t.n; nt += 1
            if nt >= int(os.environ.get("NT", "100000")): break
        mu.hook_del(h); C._dec.clear()
        print("%s DSA1 tiles %d bad %d   %.1f cyc/byte (cost model)" % (l, nt, bad, m.cyc / nb), flush=True)


if __name__ == "__main__":
    main()
