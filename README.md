# Marvel Super Heroes (PS1) — CPS2 Frame Restoration & Fast-Load Patch

Restores **1,011 cut animation frame slots** (**684 unique frames**, **+11,579 CPS2 arcade tiles**) across all 12 playable characters on a **stock 2 MB PlayStation 1 console** (`SLUS_002.57` + `MSH.EXE`, USA), while **shrinking character disc files by 15.2%** for **faster CD-ROM load times** and **full 60 FPS** combat.

## Restoration Results (All 12 Fighters)

On PlayStation 1, every `CHR/PL00..PL0B.CDX` character archive was hard-capped to fit inside a 483 KB (`0x78C00`) RAM slot (`P1 @ 0x800b9970`, `P2 @ 0x80132570`), forcing Capcom to cut hundreds of animation frames due to MSH's naive 16-mode row-bitmask sprite codec (~54 B/tile).

Replacing the stock codec with our in-place R3000 **`DSM1`** decoder (`asm/msh_dsm.S`) frees **100–146 KB per character** inside the exact stock 483 KB slots, allowing massive CPS2 arcade frame restoration from `msh.zip` while keeping every `.CDX` smaller than stock:

| Character | Matched Anims | Patched Slots | Inserted Frames | Unique Restored | +Arcade Tiles | `.CDX` Size (Stock → Restored) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| **Spider-Man** (`PL00`) | 300 | 129 | 45 | 114 | **+1,087** | 493,136 → 427,712 B (**-13.3%**) |
| **Captain America** (`PL01`) | 225 | 70 | 0 | 52 | **+705** | 489,536 → 406,368 B (**-17.0%**) |
| **Hulk** (`PL02`) | 171 | 61 | 9 | 27 | **+790** | 491,104 → 399,280 B (**-18.7%**) |
| **Iron Man** (`PL03`) | 165 | 82 | 38 | 89 | **+1,054** | 491,168 → 445,152 B (**-9.4%**) |
| **Wolverine** (`PL04`) | 183 | 49 | 19 | 41 | **+773** | 492,880 → 414,160 B (**-16.0%**) |
| **Psylocke** (`PL05`) | 168 | 72 | 34 | 76 | **+814** | 486,960 → 409,952 B (**-15.8%**) |
| **Shuma-Gorath** (`PL06`) | 247 | 64 | 6 | 61 | **+1,118** | 493,904 → 426,864 B (**-13.6%**) |
| **Magneto** (`PL07`) | 164 | 76 | 30 | 67 | **+1,132** | 493,648 → 406,432 B (**-17.7%**) |
| **Juggernaut** (`PL08`) | 150 | 33 | 8 | 22 | **+1,392** | 491,360 → 398,080 B (**-19.0%**) |
| **Blackheart** (`PL09`) | 177 | 72 | 2 | 54 | **+883** | 486,592 → 435,120 B (**-10.6%**) |
| **Thanos** (`PL0A`) | 141 | 46 | 5 | 33 | **+687** | 485,552 → 403,744 B (**-16.8%**) |
| **Dr. Doom** (`PL0B`) | 157 | 61 | 0 | 48 | **+1,144** | 492,192 → 419,472 B (**-14.8%**) |
| **TOTAL** | **2,248** | **815** | **196** | **684** | **+11,579** | **5,888,032 → 4,992,336 B (-15.2%)** |

## Technical Highlights

1. **In-Place `DSM1` Sprite Decoder + Stock Fallback ([asm/msh_dsm.S](asm/msh_dsm.S))**:
   - Replaces both stock 16-mode row-delta decoders (`0x800451ec` for buffer 1 `0x800898b0`, `0x80045368` for buffer 0 `0x800818b0`) and their 16 helper functions (`0x8004788c..0x80047b0c`) with a 736-byte R3000 `DSM1` decoder (writing directly with 128-byte row stride) + 156-byte compact stock fallback for non-`DSM1` `.CDX` archives (e.g. `SEL0.CDX`/`SEL1.CDX`).
   - Zero extra RAM used, zero EXE size growth, zero callee-saved registers clobbered.
2. **Exact CPS2 → PS1 Frame Restorer ([tools/restore_msh.py](tools/restore_msh.py))**:
   - Decodes the 32 MB CPS2 GFX ROM (`msh.13m..20m`) with exact MAME 64-bit unshuffle and CPS2→PS1 pen remapping (`ps1_pen = (cps2_pen + 1) & 15`, column-major strip order).
   - Matches PS1 `sec[1]` descriptors to CPS2 sprite descriptors by 128-byte tile hash across all 12 character banks, then aligns PS1 `sec[0]` delta-encoded animation scripts to CPS2 (`0x0963de` table).
   - Restores both reused-frame cuts (in-place 2-byte `sec[1]` halfword offset patches) and deleted visual-only frames (inserting 6-byte `[0x6000, dur, sec1_hw]` deltas with matching hitboxes/flags, cleanly shifting `sec[0]` header pointers).
   - Preserves 100% of original hitboxes, gameplay logic, and stock 2 MB RAM layout.
3. **Verified Performance (Beetle PSX, Stock 2 MB Hardware)**:
   - Faster CD-ROM battle load times (`-0.65s` to `-0.82s` faster even with `+11,579` extra arcade tiles!).
   - Visually verified 100% pixel-perfect in live combat with zero glitches or slowdown.
4. **EX Options, Built-in Achievements & Hidden Characters (`common/ex_ach/` + `asm/msh_port.c`)**:
   - Press **`L2 + R2`** (or **`SELECT + L2`**) at any time for the zero-VRAM GP0 overlay.
   - **Hidden Characters Unlocked (ON by default)**: Hold `SELECT` = **Dr. Doom**, `L1` = **Thanos**, `R1` = **Anita** on Character Select.
   - Includes **Infinite Super** toggle, **FPS Meter**, and **18 Built-in Achievements** with live unlock popups & scrollable viewer.

## Building

No copyrighted game or ROM files are included. Supply your own legally dumped USA `SLUS_002.57` disc image (`disc/msh.bin` + `disc/msh.cue`), CPS2 `msh.zip`, and configure `local_paths.json`:

```bash
python tools/restore_msh.py
```

Outputs `build/msh_restored.bin` + `build/msh_restored.cue`.
