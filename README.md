# Marvel Super Heroes (PS1) — CPS2 Frame Restoration & Fast-Load Patch

Restores **815 cut animation frame slots** (**581 unique frames**, **+10,604 CPS2 arcade tiles**) across all 12 playable characters on a **stock 2 MB PlayStation 1 console** (`SLUS_002.57` + `MSH.EXE`, USA), while **shrinking character disc files by 16.2%** for **faster CD-ROM load times** and **full 60 FPS** combat.

## Restoration Results (All 12 Fighters)

On PlayStation 1, every `CHR/PL00..PL0B.CDX` character archive was hard-capped to fit inside a 483 KB (`0x78C00`) RAM slot (`P1 @ 0x800b9970`, `P2 @ 0x80132570`), forcing Capcom to cut hundreds of animation frames due to MSH's naive 16-mode row-bitmask sprite codec (~54 B/tile).

Replacing the stock codec with our in-place R3000 **`DSM1`** decoder (`asm/msh_dsm.S`) frees **100–146 KB per character** inside the exact stock 483 KB slots, allowing massive in-place CPS2 arcade frame restoration from `msh.zip` while preserving 100% of `sec[0]` animation offsets and keeping every `.CDX` smaller than stock:

| Character | Matched Anims | Restored Slots | Unique Restored | +Arcade Tiles | `.CDX` Size (Stock → Restored) |
| --- | ---: | ---: | ---: | ---: | ---: |
| **Spider-Man** (`PL00`) | 300 | 129 | 90 | **+856** | 493,136 → 416,848 B (**-15.5%**) |
| **Captain America** (`PL01`) | 225 | 70 | 52 | **+705** | 489,536 → 406,368 B (**-17.0%**) |
| **Hulk** (`PL02`) | 171 | 61 | 27 | **+790** | 491,104 → 399,216 B (**-18.7%**) |
| **Iron Man** (`PL03`) | 165 | 82 | 60 | **+905** | 491,168 → 431,456 B (**-12.2%**) |
| **Wolverine** (`PL04`) | 183 | 49 | 31 | **+604** | 492,880 → 404,448 B (**-17.9%**) |
| **Psylocke** (`PL05`) | 168 | 72 | 52 | **+772** | 486,960 → 403,344 B (**-17.2%**) |
| **Shuma-Gorath** (`PL06`) | 247 | 64 | 61 | **+1,118** | 493,904 → 426,816 B (**-13.6%**) |
| **Magneto** (`PL07`) | 164 | 76 | 54 | **+901** | 493,648 → 394,144 B (**-20.2%**) |
| **Juggernaut** (`PL08`) | 150 | 33 | 19 | **+1,239** | 491,360 → 393,392 B (**-19.9%**) |
| **Blackheart** (`PL09`) | 177 | 72 | 54 | **+883** | 486,592 → 435,040 B (**-10.6%**) |
| **Thanos** (`PL0A`) | 141 | 46 | 33 | **+687** | 485,552 → 403,712 B (**-16.9%**) |
| **Dr. Doom** (`PL0B`) | 157 | 61 | 48 | **+1,144** | 492,192 → 419,472 B (**-14.8%**) |
| **TOTAL** | **2,248** | **815** | **581** | **+10,604** | **5,888,032 → 4,934,256 B (-16.2%)** |

## Technical Highlights

1. **In-Place `DSM1` Sprite Decoder + Stock Fallback ([asm/msh_dsm.S](asm/msh_dsm.S))**:
   - Replaces both stock 16-mode row-delta decoders (`0x800451ec` for buffer 1 `0x800898b0`, `0x80045368` for buffer 0 `0x800818b0`) and their 16 helper functions (`0x8004788c..0x80047b0c`) with a 736-byte R3000 `DSM1` decoder (writing directly with 128-byte row stride) + 156-byte compact stock fallback for non-`DSM1` `.CDX` archives (e.g. `SEL0.CDX`/`SEL1.CDX`).
   - Zero extra RAM used, zero EXE size growth, zero callee-saved registers clobbered.
2. **Exact CPS2 → PS1 Frame Restorer ([tools/restore_msh.py](tools/restore_msh.py))**:
   - Decodes the 32 MB CPS2 GFX ROM (`msh.13m..20m`) with exact MAME 64-bit unshuffle and CPS2→PS1 pen remapping (`ps1_pen = (cps2_pen + 1) & 15`, column-major strip order).
   - Matches PS1 `sec[1]` descriptors to CPS2 sprite descriptors by 128-byte tile hash across all 12 character banks, then aligns PS1 `sec[0]` delta-encoded animation scripts to CPS2 (`0x0963de` table).
   - Restores reused-frame cuts via 100% offset-preserving in-place 2-byte `sec[1]` halfword offset patches (preserving all `sec[0]` offsets, hitboxes, `CHROVL` references, and stock 2 MB RAM layout).
3. **Real PS1 / MiSTer FPGA Hardware Safety**:
   - Zero-VRAM GP0 PIO renderer (`common/ex_ach/psx_osd.c`) strictly polls `GPUSTAT` bit 26 (`0x04000000`, Ready for Cmd Word) — never bit 28 (`0x10000000`, which stalls when `GP1(04h) == 0` during `NOW LOADING...`).
   - Resident `msh_ex` runtime is placed in verified-untouched low RAM (`0x8000C000..0x8000CF80` `.text`, `0x8000E800..0x8000F870` `.rodata/.data/.bss`), 100% clear of MSH's CD-ROM load buffers (`0x801F3000..0x801FD7FF`) and stack.
4. **Main Menu Integration, EX Options, Built-in Achievements & Hidden Characters (`common/ex_ach/` + `asm/msh_port.c`)**:
   - **`EX OPTIONS`** and **`ACHIEVEMENTS`** are integrated directly into MSH's **Main Menu (`MODE SELECT`)** using the game's native Capcom arcade font (`OPT.BIN` runtime patch + BIOS `FlushCache`), and can also be toggled anytime with **`L2 + R2`** (or **`SELECT + L2`**).
   - **Hidden Characters Unlocked (ON by default, safe `SELECT`-only — never hijacks `L1`/`R1` Heavy Punch/Kick)**:
     - Hold **`SELECT`** while picking = **Dr. Doom**
     - Hold **`SELECT + RIGHT`** while picking = **Thanos**
     - Hold **`SELECT + UP`** while picking = **Anita**
   - Includes **Infinite Super** toggle, **FPS Meter**, and **18 Built-in Achievements** with live unlock popups & scrollable viewer (gated on active human gameplay — never triggers in Attract/Demo mode).

## Building

No copyrighted game or ROM files are included. Supply your own legally dumped USA `SLUS_002.57` disc image (`disc/msh.bin` + `disc/msh.cue`), CPS2 `msh.zip`, and configure `local_paths.json`:

```bash
python tools/restore_msh.py
```

Outputs `build/msh_restored.bin` + `build/msh_restored.cue`.
