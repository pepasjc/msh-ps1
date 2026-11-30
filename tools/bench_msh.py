"""Benchmark Marvel Super Heroes (PS1) Arcade battle load time & 60 FPS."""
import sys, os
import numpy as np
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "common")))
from emu import E

cue = sys.argv[1]
tag = sys.argv[2]

e = E(cue=cue)
# Skip Capcom logo + opening FMV + opening demo -> Title Screen -> Mode Select -> Arcade Mode -> Char Select
e.step(600)
for _ in range(10):
    e.tap("start", 8, 90)
# By now we're in Mode Select or Character Select; tap cross until battle starts loading (sec[3] != 0)
f_pick = None
for k in range(30):
    if e.u32(0x80078E08) != 0 and e.u32(0x80078E0C) != 0:
        break
    e.tap("cross", 8, 60)
    if f_pick is None and k == 2:
        f_pick = e.f

# If sec[3] still not loaded, step until it loads
f0 = e.f
for s in range(1500):
    e.step(1)
    if e.u32(0x80078E08) != 0 and e.u32(0x80078E0C) != 0:
        break

s1, s2 = e.u32(0x80078E08), e.u32(0x80078E0C)
m1 = e.ram(s1, 4) if s1 else None
m2 = e.ram(s2, 4) if s2 else None
f_sec3 = e.f

# Wait until stage is visible
load_end = None
for s in range(600):
    e.step(1)
    if s % 5 == 0:
        im = np.array(e.image())
        if (im.sum(axis=2) > 30).mean() > 0.30:
            load_end = e.f
            break

e.step(150)
e.shot(f"{tag}_start")

# 300 frames of active combat
btns = ["right+square", "right+triangle", "circle", "up+right+cross", "left+square", "down+circle"]
prev = np.array(e.image())
changed = 0
for f in range(300):
    b1 = btns[(f // 12) % len(btns)] if (f % 12) < 5 else ""
    e.step(1, b1)
    cur = np.array(e.image())
    if not np.array_equal(cur, prev):
        changed += 1
        prev = cur

shot = e.shot(f"{tag}_combat")
print(f"[{tag}] MSH Arcade: f_sec3={f_sec3} load_end={load_end} | sec3=({hex(s1)} {m1}, {hex(s2)} {m2}) | unique={changed}/300 ({changed*60.0/300.0:.1f} fps) | shot={shot}")
