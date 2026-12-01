"""Compile & link universal PS1 EX Options + Built-in Achievements module at any base VA."""
from __future__ import annotations
import os, subprocess, tempfile

def build_ex_ach(
    gcc: str,
    ld: str,
    objcopy: str,
    nm: str,
    ex_dir: str,
    port_c: str,
    base_va: int,
    work_dir: str,
    extra_defs: list[str] | None = None,
    tag: str = "ex_ach",
) -> tuple[bytes, int, int]:
    """Returns (flat_binary_bytes, entry_va, total_mem_end_va)."""
    os.makedirs(work_dir, exist_ok=True)
    srcs = [
        os.path.join(ex_dir, "psx_osd.c"),
        os.path.join(ex_dir, "ex_ach.c"),
        port_c,
    ]
    defs = [f"-D{d}" for d in (extra_defs or [])]
    objs = []
    for s in srcs:
        o = os.path.join(work_dir, f"{tag}_{os.path.basename(s)}.o")
        subprocess.run([
            gcc, "-c", "-Os", "-ffreestanding", "-march=r3000", "-EL", "-G0",
            "-fno-builtin", "-fno-pic", "-mno-abicalls",
            "-ffunction-sections", "-fdata-sections",
            "-I", ex_dir, *defs, s, "-o", o
        ], check=True)
        objs.append(o)

    ld_script = os.path.join(work_dir, f"{tag}.ld")
    open(ld_script, "w").write(f"""
ENTRY(ex_ach_putdispenv)
SECTIONS {{
  . = 0x{base_va:08x};
  .text : {{ *(.text*) }}
  .rodata : {{ *(.rodata*) }}
  .data : {{ *(.data*) }}
  _edata = .;
  .bss : {{ *(.bss* COMMON) }}
  _end = .;
  /DISCARD/ : {{ *(.reginfo) *(.MIPS.abiflags) *(.pdr) *(.comment) *(.gnu.attributes) }}
}}
""")
    elf = os.path.join(work_dir, f"{tag}.elf")
    binp = os.path.join(work_dir, f"{tag}.bin")
    subprocess.run([ld, "--gc-sections", "-T", ld_script, *objs, "-o", elf], check=True)
    subprocess.run([objcopy, "-O", "binary", elf, binp], check=True)

    syms = {}
    for line in subprocess.check_output([nm, elf], text=True).splitlines():
        parts = line.split()
        if len(parts) == 3:
            syms[parts[2]] = int(parts[0], 16) & 0xFFFFFFFF
    data = open(binp, "rb").read()
    entry_va = syms["ex_ach_putdispenv"]
    end_va = syms["_end"]
    print(f"[ex_ach] {tag}: {len(data)} B image, {end_va - base_va} B total RAM (0x{base_va:08x}..0x{end_va:08x}), entry=0x{entry_va:08x}")
    return data, entry_va, end_va


def build_ex_ach_split(
    gcc: str,
    ld: str,
    objcopy: str,
    nm: str,
    ex_dir: str,
    port_c: str,
    text_va: int,
    data_va: int,
    work_dir: str,
    extra_defs: list[str] | None = None,
    tag: str = "ex_ach",
) -> tuple[bytes, bytes, int, int, int]:
    """Split-section build: .text @ text_va, .rodata/.data/.bss @ data_va.
    Returns (text_bytes, data_bytes, entry_va, text_end_va, data_end_va).
    """
    os.makedirs(work_dir, exist_ok=True)
    srcs = [
        os.path.join(ex_dir, "psx_osd.c"),
        os.path.join(ex_dir, "ex_ach.c"),
        port_c,
    ]
    defs = [f"-D{d}" for d in (extra_defs or [])]
    objs = []
    for s in srcs:
        o = os.path.join(work_dir, f"{tag}_{os.path.basename(s)}.o")
        subprocess.run([
            gcc, "-c", "-Os", "-ffreestanding", "-march=r3000", "-EL", "-G0",
            "-fno-builtin", "-fno-pic", "-mno-abicalls",
            "-ffunction-sections", "-fdata-sections",
            "-I", ex_dir, *defs, s, "-o", o
        ], check=True)
        objs.append(o)

    ld_script = os.path.join(work_dir, f"{tag}.ld")
    open(ld_script, "w").write(f"""
ENTRY(ex_ach_putdispenv)
SECTIONS {{
  . = 0x{text_va:08x};
  .text : {{ KEEP(*(.text.hooks*)) *(EXCLUDE_FILE(*psx_osd*.o) .text .text.ex_* .text.port_* .text.msh_* .text.handle_* .text.str_* .text.native_* .text.patch_* .text.ovl_* .text.apply_* .text.reset_* .text.draw_*) }}
  _etext = .;
  . = 0x{data_va:08x};
  .text2 : {{ *(.text.cold*) *psx_osd*.o(.text*) *(.text*) }}
  .rodata : {{ *(.rodata*) }}
  .data : {{ *(.data*) }}
  _edata = .;
  .bss : {{ *(.bss* COMMON) }}
  _end = .;
  /DISCARD/ : {{ *(.reginfo) *(.MIPS.abiflags) *(.pdr) *(.comment) *(.gnu.attributes) }}
}}
""")
    elf = os.path.join(work_dir, f"{tag}.elf")
    tbin = os.path.join(work_dir, f"{tag}.text.bin")
    dbin = os.path.join(work_dir, f"{tag}.data.bin")
    subprocess.run([ld, "--gc-sections", "-T", ld_script, *objs, "-o", elf], check=True)
    subprocess.run([objcopy, "-O", "binary", "-j", ".text", elf, tbin], check=True)
    subprocess.run([objcopy, "-O", "binary", "-j", ".text2", "-j", ".rodata", "-j", ".data", elf, dbin], check=True)

    syms = {}
    for line in subprocess.check_output([nm, elf], text=True).splitlines():
        parts = line.split()
        if len(parts) == 3:
            syms[parts[2]] = int(parts[0], 16) & 0xFFFFFFFF
    tb = open(tbin, "rb").read()
    db = open(dbin, "rb").read()
    entry_va = syms["ex_ach_putdispenv"]
    text_end = syms["_etext"]
    data_end = syms["_end"]
    print(f"[ex_ach] {tag}: .text {len(tb)} B (0x{text_va:08x}..0x{text_end:08x}), .rodata/.bss {data_end - data_va} B (0x{data_va:08x}..0x{data_end:08x}), entry=0x{entry_va:08x}")
    return tb, db, entry_va, text_end, data_end


def make_copy_stub(src_va: int, dst_va: int, img_len: int, bss_end_va: int, orig_pc0: int) -> bytes:
    """Emit a tiny 18-instruction MIPS R3000 boot stub:
    1) Copy [src_va .. src_va + aligned_img_len) -> dst_va
    2) Zero [dst_va + aligned_img_len .. aligned_bss_end)
    3) Jump to orig_pc0
    """
    import struct
    n_img = (img_len + 3) & ~3
    end_copy = dst_va + n_img
    end_bss = (bss_end_va + 3) & ~3

    def li_pair(reg: int, val: int) -> list[int]:
        hi = (val >> 16) & 0xFFFF
        lo = val & 0xFFFF
        return [
            0x3C000000 | (reg << 16) | hi,                # lui r, hi
            0x34000000 | (reg << 21) | (reg << 16) | lo,  # ori r, r, lo
        ]

    ins = []
    ins += li_pair(8, src_va)      # $t0 = src
    ins += li_pair(9, dst_va)      # $t1 = dst
    ins += li_pair(10, end_copy)   # $t2 = end_copy
    ins += li_pair(11, end_bss)    # $t3 = end_bss
    # copy loop (4 words): lw t4,0(t0); addiu t0,4; sw t4,0(t1); addiu t1,4; bne t1,t2,-4; nop
    ins += [
        0x8D0C0000,                # lw    $t4, 0($t0)
        0x25080004,                # addiu $t0, $t0, 4
        0xAD00FFFC,                # sw    $zero, -4($t0)  (clear src back to 0!)
        0xAD2C0000,                # sw    $t4, 0($t1)
        0x25290004,                # addiu $t1, $t1, 4
        0x152A0000 | ((-6) & 0xFFFF), # bne $t1, $t2, copy_loop
        0x00000000,                # nop
    ]
    # bss zero loop (if end_bss > end_copy)
    if end_bss > end_copy:
        ins += [
            0xAD200000,            # sw    $zero, 0($t1)
            0x25290004,            # addiu $t1, $t1, 4
            0x152B0000 | ((-3) & 0xFFFF), # bne $t1, $t3, zero_loop
            0x00000000,            # nop
        ]
    # j orig_pc0; nop
    ins += [
        0x08000000 | ((orig_pc0 & 0x0FFFFFFF) >> 2),
        0x00000000,
    ]
    return b"".join(struct.pack("<I", w) for w in ins)
