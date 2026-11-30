# Marvel Super Heroes (PS1) — CPS2 Frame Restoration & Fast-Load Patch

Restores **1,133 cut animation frame slots** (**669 unique frames**, **+13,073 CPS2 arcade tiles**) across all 12 playable characters on a **stock 2 MB PlayStation 1 console** (`SLUS_002.57` + `MSH.EXE`, USA), while **shrinking character disc files by 17.2%** for **faster CD-ROM load times** and **full 60 FPS** combat.

## Restoration Results (All 12 Fighters)

On PlayStation 1, every `CHR/PL00..PL0B.CDX` character archive was hard-capped to fit inside a 483 KB (`0x78C00`) RAM slot (`P1 @ 0x800b9970`, `P2 @ 0x80132570`), forcing Capcom to cut hundreds of animation frames due to MSH's naive 16-mode row-bitmask sprite codec (~54 B/tile).

Replacing the stock codec with our in-place R3000 **`DSM1`** decoder (`asm/msh_dsm.S`) frees **100–146 KB per character** inside the exact stock 483 KB slots, allowing massive in-place CPS2 arcade frame restoration from `msh.zip` while preserving 100% of `sec[0]` animation offsets and keeping every `.CDX` smaller than stock:

| Character | Matched Anims | Restored Slots | Unique Restored | +Arcade Tiles | `.CDX` Size (Stock → Restored) |
| --- | ---: | ---: | ---: | ---: | ---: |
| **Spider-Man** (`PL00`) | 298 | 165 | 77 | **+922** | 493,136 → 410,048 B (**-16.8%**) |
| **Captain America** (`PL01`) | 224 | 78 | 39 | **+674** | 489,536 → 393,440 B (**-19.6%**) |
| **Hulk** (`PL02`) | 161 | 56 | 30 | **+755** | 491,104 → 385,008 B (**-21.6%**) |
| **Iron Man** (`PL03`) | 165 | 149 | 101 | **+1,364** | 491,168 → 425,408 B (**-13.4%**) |
| **Wolverine** (`PL04`) | 175 | 100 | 53 | **+1,302** | 492,880 → 422,896 B (**-14.2%**) |
| **Psylocke** (`PL05`) | 156 | 102 | 66 | **+1,204** | 486,960 → 406,768 B (**-16.5%**) |
| **Blackheart** (`PL06`) | 246 | 69 | 44 | **+1,132** | 493,904 → 411,728 B (**-16.6%**) |
| **Shuma-Gorath** (`PL07`) | 171 | 174 | 94 | **+1,766** | 493,648 → 414,832 B (**-16.0%**) |
| **Juggernaut** (`PL08`) | 138 | 47 | 27 | **+1,322** | 491,360 → 388,896 B (**-20.9%**) |
| **Magneto** (`PL09`) | 171 | 74 | 61 | **+882** | 486,592 → 420,112 B (**-13.7%**) |
| **Dr. Doom** (`PL0A`) | 146 | 48 | 39 | **+649** | 485,552 → 390,912 B (**-19.5%**) |
| **Thanos** (`PL0B`) | 157 | 71 | 38 | **+1,101** | 492,192 → 406,640 B (**-17.4%**) |
| **TOTAL** | **2,208** | **1,133** | **669** | **+13,073** | **5,888,032 → 4,876,688 B (-17.2%)** |

## Technical Highlights

1. **In-Place `DSM1` Sprite Decoder + Slot-Safe Stock Fallback ([asm/msh_dsm.S](asm/msh_dsm.S))**:
   - Replaces both stock 16-mode row-delta decoders (`0x800451ec` for buffer 1 `0x800898b0`, `0x80045368` for buffer 0 `0x800818b0`) and their 16 helper functions (`0x8004788c..0x80047b0c`) with an optimized 732-byte R3000 `DSM1` decoder (zero per-tile stack push/pop via scratchpad `0x1f8003ec`, hoisted row-ring base, fast 4/8-byte aligned word fill & copy) + compact stock fallback.
   - Dispatches directly from the caller's slot index (`$a2`: 0 = P1, 1 = P2) with tightened KSEG0 pointer, alignment, and range guards so non-player slots and non-`DSM1` `.CDX` archives (`SEL0.CDX`/`SEL1.CDX`) always fall back cleanly.
2. **Exact CPS2 → PS1 Frame Restorer with Full Validation ([tools/restore_msh.py](tools/restore_msh.py))**:
   - Decodes stock `sec[3]` tiles with exact per-column `prev_row = 0` resets matching `MSH.EXE 0x8004616c` / `0x800467ac`.
   - Parses PS1 `sec[0]` animation scripts with exact 32-byte keyframe-0 headers (`MSH.EXE 0x80021168`) and full multi-part CPS2 sprite verification (zero hash collisions).
   - Validates every restored `sec[1]` descriptor (≤ 196 tiles strictly inside MSH's 210-tile 32 KB scratch buffer, 2-byte aligned `lhu` deltas, `< 0xFFE0` section size, preserved `aux` word) and round-trip verifies 100% of DSM1 tiles.
   - Embeds a compact `AF01` footer at the end of `sec[0]` enabling live **ARCADE FRAMES: ON / OFF** toggling between restored CPS2 frames and stock PS1 frames with zero extra RAM or CD reads.
3. **Zero-Stall Native `EX OPTIONS`, 30 RetroAchievements-Grade Achievements & Lightweight Popups ([asm/msh_port.c](asm/msh_port.c), [common/ex_ach/ex_ach.c](common/ex_ach/ex_ach.c))**:
   - **`ACHIEVEMENTS`** (30 achievements / 385 points across combos, Infinity Gems, Hyper KOs, Perfect/Clutch wins, No-Continue / No-Loss clears, and all 12 character Arcade clears, with strict Arcade-only & `INFINITE SUPER` anti-cheat) and **`EX OPTIONS`** (5 clean rows: `ARCADE FRAMES`, `HIDDEN CHARS`, `INFINITE SUPER`, `ACH POPUPS`, `FPS METER`) are integrated directly into **`MODE SELECT`** as native `OPT.BIN` sub-pages.
   - **Zero `DrawSync(0)` / Zero GP0 PIO**: Achievement popups (`ACHIEVEMENT UNLOCKED` in gold + `TITLE (PTS)` in white, no box), the optional hardware-VSync (`0x800773b4`) emerald-green `FPS METER`, and the mid-battle `L2 + R2` quick toggle menu are rendered directly into MSH's native `ASCIIC.TEX` Ordering Table (`0x800163a8` hook) for 0 FPS overhead on real PS1 and cycle-accurate MiSTer FPGA hardware.
4. **Clean Hidden Characters UX (`HIDDEN CHARS: ON` by default)**:
   - Unlocks MSH's native boss flags (`0x800b79a8..ac`) and extends `SELECT.BIN`'s left/right edge navigation (`Hulk/Iron Man` ← **Dr. Doom** ← **Thanos** ← `Juggernaut/Blackheart`, and reverse; UP/DOWN stays strictly on the 2×5 grid) while suppressing the `1P`/`2P` grid cursor frame, badge, and glow whenever Dr. Doom or Thanos is highlighted (keeping the giant portraits & name banners intact with zero intrusive text overlays; note USA `SLUS_002.57` omits Japan-only Anita `PL0C.CDX`).
5. **Live `ARCADE FRAMES: ON / OFF` Toggle (default `ON`)**:
   - Switch between restored CPS2 arcade animations and stock PS1 animations anytime from `EX OPTIONS` or mid-battle (`L2 + R2`).
   - *(Note: PS1 Marvel Super Heroes ported CPS2 damage/hitstun/Infinity Gem logic directly without a separate console rebalance, so no artificial Arcade Balance toggle is needed.)*

## Building

No copyrighted game or ROM files are included. Supply your own legally dumped USA `SLUS_002.57` disc image (`disc/msh.bin` + `disc/msh.cue`), CPS2 `msh.zip`, and configure `local_paths.json`:

```bash
python tools/restore_msh.py
```

Outputs `build/msh_restored.bin` + `build/msh_restored.cue`.
