# Marvel Super Heroes (PS1) — True 1:1 CPS2 Frame Restoration Patch

Restores **3,995 cut animation frame slots** (**1,887 unique sprites**, **+46,807 CPS2 arcade tiles**) across all 12 playable characters on a **stock 2 MB PlayStation 1 console** (`SLUS_002.57` + `MSH.EXE`, USA), including **100.0% of all Tier 0 Idle, Walk Forward, Walk Back, and Crouch animations (`504/504` unique sprites) for all 12/12 fighters** and **100.0% complete 1:1 arcade Spider-Man (`532/532` slots)**, all inside the stock 483 KB (`0x78C00`) P1/P2 RAM slots and disc sector spans.

## Restoration Results (All 12 Fighters)

On PlayStation 1, every `CHR/PL00..PL0B.CDX` character archive was hard-capped to fit inside a 483 KB (`0x78C00`) RAM slot (`P1 @ 0x800b9970`, `P2 @ 0x80132570`), forcing Capcom to cut thousands of animation frames due to MSH's naive 16-mode row-bitmask sprite codec (~54 B/tile).

Replacing the stock codec with our in-place R3000 **`DSX` (`DSH1` + 4-bit LUT)** + alignment-safe **`msh_fast_rd`** decoder (`asm/msh_dsm.S`), lifting `sec[1]` to MSH's true unsigned 16-bit halfword limit (`0x1FFE0` / 128 KB), fixing `sec[0]` `mask == 0` parsing with stateful `+2B` `s1_hw` insertion, and mapping animations 1:1 via CPS2 `0x097934` packs **maximum 1:1 arcade frames first** in strict priority tiers (spending only leftover RAM slack + free size-reducing wins on `msh_fast_rd`):

| Character | Restored Slots | Unique Sprites | Tier 0 (Idle/Walk/Crouch) | +Arcade Tiles | `sec[1]` Size | `.CDX` Size (Stock → Restored) | DSX / `fast_rd` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **Spider-Man** (`PL00`) | **532 / 532 (100%)** | **181 / 181 (100%)** | **16 / 16 (100.0%)** | +3,119 | 47,938 B | 493,136 → 493,552 B | 68.5% / 31.5% |
| **Captain America** (`PL01`) | 896 / 1,030 | 192 / 248 | **34 / 34 (100.0%)** | +4,189 | 35,064 B | 489,536 → 491,504 B | 90.5% / 9.5% |
| **Hulk** (`PL02`) | 192 / 695 | 120 / 269 | **38 / 38 (100.0%)** | +4,819 | 25,526 B | 491,104 → 491,520 B | 91.6% / 8.4% |
| **Iron Man** (`PL03`) | 347 / 460 | 248 / 325 | **30 / 30 (100.0%)** | +3,184 | 60,338 B | 491,168 → 491,520 B | 85.1% / 14.9% |
| **Wolverine** (`PL04`) | 322 / 501 | 142 / 223 | **46 / 46 (100.0%)** | +3,511 | 25,622 B | 492,880 → 493,568 B | 77.5% / 22.5% |
| **Psylocke** (`PL05`) | 370 / 446 | 228 / 272 | **39 / 39 (100.0%)** | +4,178 | 35,044 B | 486,960 → 487,424 B | 83.0% / 17.0% |
| **Blackheart** (`PL06`) | 210 / 1,333 | 135 / 781 | **90 / 90 (100.0%)** | +3,103 | 55,444 B | 493,904 → 493,568 B | 77.0% / 23.0% |
| **Shuma-Gorath** (`PL07`) | 280 / 394 | 136 / 195 | **43 / 43 (100.0%)** | +4,008 | 29,718 B | 493,648 → 493,552 B | 84.1% / 15.9% |
| **Juggernaut** (`PL08`) | 166 / 503 | 85 / 254 | **35 / 35 (100.0%)** | +5,594 | 20,034 B | 491,360 → 491,520 B | 94.1% / 5.9% |
| **Magneto** (`PL09`) | 288 / 987 | 163 / 550 | **71 / 71 (100.0%)** | +2,971 | 64,230 B | 486,592 → 487,424 B | 74.8% / 25.2% |
| **Dr. Doom** (`PL0A`) | 212 / 271 | 165 / 204 | **28 / 28 (100.0%)** | +4,212 | 78,738 B | 485,552 → 487,424 B | 88.1% / 11.9% |
| **Thanos** (`PL0B`) | 180 / 292 | 92 / 148 | **34 / 34 (100.0%)** | +3,919 | 47,756 B | 492,192 → 493,552 B | 79.9% / 20.1% |
| **TOTAL** | **3,995 / 7,444 (53.7%)** | **1,887 / 3,650** | **504 / 504 (100.0%)** | **+46,807** | **≤ 78.7 KB** | **5,888,032 → 5,896,128 B** | **DSX + slack FR** |

Highlights:
- **Magneto**: Full 72-step / 47-sprite floating idle (arms & cape sweeping!) + 11-frame walk forward & walk back + crouch!
- **Blackheart**: Full 32-frame breathing idle (was 2 frames!) + 12-frame striding walks (was 1 static frame!) + crouch!
- **Juggernaut**: Full 8-frame idle + 16-frame heavy lumbering walk forward + 12-frame distinct guarded walk back!
- **Spider-Man**: **100.0% 1:1 complete arcade animation set** (`532/532` cut slots, `181/181` unique sprites)!

## Technical Highlights

1. **In-Place `DSX` (`DSH1` + 4-bit LUT) + `msh_fast_rd` + Stock Fallback ([asm/msh_dsm.S](asm/msh_dsm.S))**:
   - Fits cleanly inside MSH's existing `1,400 B` freed decoder caves (`740 B / 760 B` at `0x800451ec`, `512 B / 640 B` at `0x8004788c`), with **0 R3000 load-delay hazards** and **0 callee-saved registers touched**.
   - Supports `stream_len == 0` alignment-safe scratchpad row-delta (`msh_fast_rd` using `swl`/`swr`), `stream_len > 0` DSX 4-bit LUT canonical Huffman (`~31 B/tile`), and compact stock fallback for non-player CDXs.
2. **Exact 1:1 CPS2 `0x097934` Animation Restorer & Stateful `sec[0]` Rebuilder ([tools/restore_msh.py](tools/restore_msh.py))**:
   - Directly maps PS1 `sec[0]` groups/animations 1:1 via CPS2 `0x097934` with exact duration parity across single- and multi-block animations (skipping `grp[25]` where PS1 merged sub-object VFX tables, keeping `grp[25]` on `PL01, PL06, PL08`).
   - Implements exact `MSH.EXE 0x80021168` `mask == 0` parsing and stateful `+2B` `s1_hw` insertion (setting bit `0x2000` when absent), cleanly rebuilding `sec[0]` offset tables while keeping all virtual keyframe offsets (`k*32`) and 4-byte loop footers 100% preserved.
   - Lifts `sec[1]` to MSH's true unsigned 16-bit halfword limit `0x1FFE0` (128 KB), filters the 60 compact-format CPS2 descriptors (`sum(nx*ny) != ncells`), enforces ≤ 201 tiles (inside MSH's 210-tile `buf1`), `stock_pals`, and non-empty pixel validation, and bit-exact verifies every emitted `sec[0]`, `sec[1]`, and DSX/`fast_rd` tile.
   - Embeds a live `AF01` toggle table at the end of `sec[0]` enabling instant **ARCADE FRAMES: ON / OFF** switching (both modes verified round-trip identical!).
3. **Zero-Stall Native `EX OPTIONS`, 30 RetroAchievements-Grade Achievements & Clean Hidden Chars ([asm/msh_port.c](asm/msh_port.c), [common/ex_ach/ex_ach.c](common/ex_ach/ex_ach.c))**:
   - Native `OPT.BIN` **`ACHIEVEMENTS`** (30 achievements, silent zero-stall OT popups) and **`EX OPTIONS`** (`ARCADE FRAMES`, `HIDDEN CHARS`, `INFINITE SUPER`, `ACH POPUPS`, `FPS METER`), plus mid-battle `L2 + R2` quick toggle menu.
   - Clean boss selection UX (`Hulk/Iron Man` ← **Dr. Doom** ← **Thanos** ← `Juggernaut/Blackheart`, grid cursor suppressed on bosses while keeping portraits & name banners intact).

## Building

No copyrighted game or ROM files are included. Supply your own legally dumped USA `SLUS_002.57` disc image (`disc/msh.bin` + `disc/msh.cue`), CPS2 `msh.zip`, and configure `local_paths.json`:

```bash
python tools/restore_msh.py
```

Outputs `build/msh_restored.bin` + `build/msh_restored.cue`.
