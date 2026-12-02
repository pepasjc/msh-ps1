/* Marvel Super Heroes (PS1, MSH.EXE) Turbo DSM1 + Fast-RD 16x16 sprite tile decoder (v3).
 *
 * Replaces both stock 16-mode row-delta decoders in-place:
 *   0x800451ec: msh_dec_buf1(a0=dst_off, a1=src_ptr, a2=slot) -> v0=next_src_ptr (buf = 0x800898b0)
 *   0x800451fc: msh_dec_buf0(a0=dst_off, a1=src_ptr, a2=slot) -> v0=next_src_ptr (buf = 0x800818b0)
 *
 * v3 Optimizations (100% inside MSH.EXE .text caves, ZERO kernel RAM, 100% PSIO-safe):
 *   1. Upper-bound guard: src_ptr < s4_end (0x80078f40[slot]) in addition to src_ptr >= s3_base.
 *   2. Direct branchless DRAM LUT lookup (4 instructions, 0 branches!) + 1-step xvm_sub subtable
 *      mlong (when K & 0x8000, ZERO loop!) + legacy canonical fallback.
 *   3. Turbo 4-bit nibble-skipping unrolled `msh_fast_rd` v3 with `bmask == 0xFF` word-load fast path!
 */
        .set    noreorder
        .set    noat
        .globl  msh_dec_buf1
        .globl  msh_dec_buf0
        .globl  msh_stock_fallback
        .globl  msh_fast_rd
        .globl  msh_raw_tile
        .globl  mlong

#define SP_NEXT_SRC  0x03ec     /* saved next_src_ptr */
#define RB           0x03f0     /* 8-byte scratchpad row ring (0x1f8003f0..0x1f8003f7) */
#define BUF1_HI      0x8009
#define BUF1_LO     -26448      /* 0x800898b0 */
#define BUF0_HI      0x8008
#define BUF0_LO      6320       /* 0x800818b0 */

        .section .text.main, "ax"
/* Linked at 0x800451ec (max 760 bytes up to 0x800454e4) */
msh_dec_buf1:                       /* 0x800451ec */
        lui     $v0, BUF1_HI
        addiu   $v0, $v0, BUF1_LO
        b       msh_dec_common
        addu    $v0, $a0, $v0       /* $v0 = dst (preserve $a2 = slot!) */

msh_dec_buf0:                       /* 0x800451fc (caller 0x800468c4 patched to jal 0x800451fc) */
        lui     $v0, BUF0_HI
        addiu   $v0, $v0, BUF0_LO
        addu    $v0, $a0, $v0       /* $v0 = dst (preserve $a2 = slot!) */

msh_dec_common:
        sltiu   $at, $a2, 2         /* only slots 0 (P1) and 1 (P2) can be DSM1/8WAR */
        beqz    $at, goto_stock
        sll     $t0, $a2, 2
        lui     $t1, 0x8008
        addu    $t1, $t1, $t0
        lw      $a3, -29176($t1)    /* 0x80078e08[slot] = sec[3] base */
        lw      $t7, -28864($t1)    /* 0x80078f40[slot] = sec[4] end */
        bgez    $a3, goto_stock     /* guard NULL / non-KSEG0 pointer */
        andi    $at, $a3, 3
        bnez    $at, goto_stock     /* guard unaligned pointer */
        sltu    $at, $a1, $a3       /* guard src_ptr < sec[3] base */
        bnez    $at, goto_stock
        lui     $t3, 0x314d         /* 'DSM1' hi */
        lw      $t2, 0($a3)         /* check 'DSM1' or '8WAR' magic */
        ori     $t3, $t3, 0x5344    /* 'DSM1' = 0x314d5344 */
        bne     $t2, $t3, check_raw
        addiu   $a0, $a1, 1         /* $a0 = payload start */
        sltu    $at, $a1, $t7       /* upper-bound guard: src_ptr < s4_end! */
        beqz    $at, goto_stock
        lbu     $t4, 0($a1)         /* stream_len (0 = fast_rd, 1..254 = DSM1!) */
        move    $a1, $v0            /* $a1 = dst (stride 128 B/row) */
        beqz    $t4, goto_fast_rd
        lui     $t2, 0x1f80

        addu    $t7, $a0, $t4       /* $t7 = next_src */
        sw      $t7, SP_NEXT_SRC($t2)
        ori     $t2, $t2, RB        /* $t2 = 0x1f8003f0 (scratchpad row ring) */

        /* === Inline DSM1 single-tile decoder (128-byte row stride) === */
        lbu     $v0, 1($a0)
        lbu     $v1, 2($a0)
        lbu     $t8, 3($a0)
        lbu     $t9, 4($a0)
        sll     $v0, $v0, 24
        sll     $v1, $v1, 16
        sll     $t8, $t8, 8
        or      $v0, $v0, $v1
        or      $t8, $t8, $t9
        lhu     $t9, 8($a3)         /* sub_off / ll_off */
        or      $t0, $v0, $t8
        addiu   $a0, $a0, 5
        addiu   $t5, $a1, 2048      /* dst_end = dst + 16 * 128 */
        addu    $a2, $t9, $a3       /* $a2 = sub_base / ll_meta */
        addiu   $t6, $t2, 8         /* rb_end = RB + 8 = 0x1f8003f8 */
        addiu   $v0, $zero, -1
        sw      $v0, 0($t2)
        sw      $v0, 4($t2)
        ori     $t1, $zero, 16
        ori     $t4, $zero, 0xff
        b       msym
        addiu   $t3, $a3, 0xf00

mesc:   srl     $v0, $t0, 24
        sll     $t0, $t0, 8
        addiu   $t1, $t1, -8
        b       mgot + 4
        sll     $v0, $v0, 4

msym:   lbu     $v0, 0($t2)
msym1:  srl     $t8, $t0, 25
        addu    $v0, $v0, $t3
        lbu     $t7, 76($v0)        /* table index t (0..47) */
        andi    $t8, $t8, 0x7e      /* bits6 * 2 */
        sll     $v0, $t7, 7         /* t * 128 */
        addu    $v0, $v0, $t8
        addu    $v0, $v0, $a3
        lh      $v0, 4172($v0)      /* direct branchless LUT lookup! */
        addiu   $t2, $t2, 1
mgot:   bltz    $v0, mspecial
        andi    $v1, $v0, 15
        srl     $t4, $v0, 4
        sllv    $t0, $t0, $v1
        subu    $t1, $t1, $v1
        andi    $t3, $v0, 0xf00
        sb      $t4, -1($t2)
        bltz    $t1, mrefill
        addu    $t3, $t3, $a3
mchk:   bne     $t2, $t6, msym1
        lbu     $v0, 0($t2)
mrow:   lw      $v0, -8($t6)
        lw      $t7, -4($t6)
        addiu   $t2, $t6, -8
        swl     $v0, 3($a1)
        swr     $v0, 0($a1)
        swl     $t7, 7($a1)
        swr     $t7, 4($a1)
        addiu   $a1, $a1, 128
        bne     $a1, $t5, msym
        nop
dret:   lw      $v0, -12($t6)       /* return next_src from 0x1f8003ec */
        jr      $ra
        nop

mrefill:
        lbu     $v0, 0($a0)
        lbu     $v1, 1($a0)
        subu    $t9, $zero, $t1
        sll     $v0, $v0, 8
        or      $v0, $v0, $v1
        sllv    $v0, $v0, $t9
        or      $t0, $t0, $v0
        addiu   $a0, $a0, 2
        bne     $t2, $t6, msym
        addiu   $t1, $t1, 16
        b       mrow
        nop

mspecial:
        sll     $t9, $v0, 17
        bltz    $t9, goto_mlong
        sll     $t9, $v0, 19
        sllv    $t0, $t0, $v1
        bltz    $t9, mesc
        subu    $t1, $t1, $v1
        srl     $t8, $v0, 3
        andi    $t8, $t8, 0x3e
        addu    $t8, $t8, $a3
        lhu     $t8, 12($t8)
        addiu   $t2, $t2, -1
        b       mseg
        andi    $at, $v0, 0x2000

mseg:   subu    $v1, $t6, $t2
        sltu    $v0, $t8, $v1
        beqz    $v0, 1f
        subu    $t9, $t8, $v1
        move    $v1, $t8
        move    $t9, $zero
1:      addu    $t7, $t2, $v1
        bnez    $at, mfill
        nop
        /* Prev-row copy: RB[$t2..$t7-1] already holds previous row bytes! Zero copy! */
        move    $t2, $t7
        b       mwrap
        lbu     $t4, -1($t2)

mfill:  sb      $t4, 0($t2)
        addiu   $t2, $t2, 1
        bne     $t2, $t7, mfill
        nop

mwrap:  bne     $t2, $t6, 6f
        move    $t8, $t9
        lw      $v0, -8($t6)
        lw      $t7, -4($t6)
        addiu   $t2, $t6, -8
        swl     $v0, 3($a1)
        swr     $v0, 0($a1)
        swl     $t7, 7($a1)
        swr     $t7, 4($a1)
        addiu   $a1, $a1, 128
        beq     $a1, $t5, dret
        nop
6:      bnez    $t8, mseg
        andi    $t3, $t4, 0xf0
        sll     $t3, $t3, 4
        bltz    $t1, mrefill
        addu    $t3, $t3, $a3
        b       msym
        nop

/* Inline 1-step xvm_sub mlong right inside .text.main (ZERO jump overhead when K&0x8000!) */
goto_mlong:
        srl     $t8, $v0, 11
        lhu     $t9, 10($a3)
        andi    $t8, $t8, 7
        andi    $at, $t9, 0x8000
        beqz    $at, mlong_canon    /* cold legacy canonical fallback */
        addiu   $t8, $t8, 24        /* s = (8 - b) + 24 = 32 - b */
        sll     $t9, $t0, 6
        srlv    $t9, $t9, $t8       /* idx = (buf << 6) >> (32 - b) */
        andi    $v0, $v0, 0x7ff     /* j >> 2 */
        sll     $v0, $v0, 2         /* j */
        addu    $v0, $v0, $t9       /* j + idx */
        sll     $v0, $v0, 1
        addu    $v0, $v0, $a2       /* model + sub_off + 2*(j + idx) */
        lh      $v0, 0($v0)
        b       mgot
        nop

goto_fast_rd:
        j       msh_fast_rd
        nop

check_raw:
        lui     $t3, 0x5241         /* '8WAR' = 0x52415738 (8 MB pre-decoded raw tiles!) */
        ori     $t3, $t3, 0x5738
        beq     $t2, $t3, goto_raw
        nop
goto_stock:
        j       msh_stock_fallback
        move    $a2, $v0
goto_raw:
        j       msh_raw_tile
        addiu   $t5, $a1, 128

/* ================================================================ Section .text.stock
 * Linked at 0x8004788c (max 640 bytes, replacing the 16 row-mode functions).
 * Holds: mlong_canon + msh_fast_rd v3 (with bmask==0xFF fast path!) + msh_raw_tile.
 */
        .section .text.stock, "ax"
mlong:
mlong_canon:
        sll     $t9, $t7, 5
        addu    $t9, $t9, $a2
        lw      $v0, 0($t9)
        lw      $v1, 4($t9)
        srl     $t8, $t0, 20
        andi    $at, $v0, 0xffff
        sltu    $at, $t8, $at
        bnez    $at, mlf
        ori     $t7, $zero, 5
        andi    $at, $v1, 0xffff
        sltu    $at, $t8, $at
        move    $v0, $v1
        bnez    $at, mlf
        ori     $t7, $zero, 4
1:      lw      $v0, 8($t9)
        addiu   $t9, $t9, 4
        andi    $at, $v0, 0xffff
        sltu    $at, $t8, $at
        beqz    $at, 1b
        addiu   $t7, $t7, -1
mlf:    sra     $v0, $v0, 16
        srlv    $t8, $t8, $t7
        sll     $t8, $t8, 1
        addu    $v0, $v0, $t8
        addu    $v0, $v0, $a3
        lh      $v0, 0($v0)
        j       mgot
        nop

/* Turbo 4-bit-nibble unrolled msh_fast_rd v3 (stream_len == 0):
 * - bmask == 0x00: instant zero row
 * - bmask == 0xFF: instant 8-byte lwl/lwr full-row load (zero bit tests!)
 * - nibble skip: skips unchanged hi/lo 4-byte halves in 2 cycles!
 */
msh_fast_rd:
        lbu     $t0, 0($a0)
        lbu     $t1, 1($a0)
        lui     $t6, 0x1f80
        ori     $t6, $t6, RB
        sll     $t1, $t1, 8
        or      $t0, $t0, $t1
        sll     $t0, $t0, 16
        sw      $zero, 0($t6)
        sw      $zero, 4($t6)
        move    $t2, $zero
        move    $t3, $zero
        addiu   $a0, $a0, 2
        addiu   $t5, $a1, 2048
        ori     $t8, $zero, 0xff
fr_row: bgez    $t0, fr_same
        sll     $t0, $t0, 1
        lbu     $t4, 0($a0)
        addiu   $a0, $a0, 1
        beqz    $t4, fr_zero
        nop
        beq     $t4, $t8, fr_full
        andi    $at, $t4, 0xf0      /* hi nibble: cols 0..3 */
        beqz    $at, fr_lo
        andi    $at, $t4, 0x80
        beqz    $at, 1f
        andi    $at, $t4, 0x40
        lbu     $v1, 0($a0); addiu $a0, $a0, 1; sb $v1, 0($t6)
1:      beqz    $at, 2f
        andi    $at, $t4, 0x20
        lbu     $v1, 0($a0); addiu $a0, $a0, 1; sb $v1, 1($t6)
2:      beqz    $at, 3f
        andi    $at, $t4, 0x10
        lbu     $v1, 0($a0); addiu $a0, $a0, 1; sb $v1, 2($t6)
3:      beqz    $at, 4f
        nop
        lbu     $v1, 0($a0); addiu $a0, $a0, 1; sb $v1, 3($t6)
4:      lw      $t2, 0($t6)
fr_lo:  andi    $at, $t4, 0x0f      /* lo nibble: cols 4..7 */
        beqz    $at, fr_same
        andi    $at, $t4, 0x08
        beqz    $at, 5f
        andi    $at, $t4, 0x04
        lbu     $v1, 0($a0); addiu $a0, $a0, 1; sb $v1, 4($t6)
5:      beqz    $at, 6f
        andi    $at, $t4, 0x02
        lbu     $v1, 0($a0); addiu $a0, $a0, 1; sb $v1, 5($t6)
6:      beqz    $at, 7f
        andi    $at, $t4, 0x01
        lbu     $v1, 0($a0); addiu $a0, $a0, 1; sb $v1, 6($t6)
7:      beqz    $at, 8f
        nop
        lbu     $v1, 0($a0); addiu $a0, $a0, 1; sb $v1, 7($t6)
8:      lw      $t3, 4($t6)
fr_same:
        swl     $t2, 3($a1)
        swr     $t2, 0($a1)
        swl     $t3, 7($a1)
        swr     $t3, 4($a1)
        addiu   $a1, $a1, 128
        bne     $a1, $t5, fr_row
        nop
        jr      $ra
        move    $v0, $a0
fr_full:
        lwl     $t2, 3($a0)
        lwr     $t2, 0($a0)
        lwl     $t3, 7($a0)
        lwr     $t3, 4($a0)
        addiu   $a0, $a0, 8
        sw      $t2, 0($t6)
        b       fr_same
        sw      $t3, 4($t6)
fr_zero:
        sw      $zero, 0($t6)
        sw      $zero, 4($t6)
        move    $t2, $zero
        b       fr_same
        move    $t3, $zero

/* 8 MB RAM pre-decoded raw 16x16 tile fast-path (magic '8WAR') */
msh_raw_tile:
        lw      $t0, 0($a1)
        lw      $t1, 4($a1)
        addiu   $a1, $a1, 8
        swl     $t0, 3($v0)
        swr     $t0, 0($v0)
        swl     $t1, 7($v0)
        swr     $t1, 4($v0)
        bne     $a1, $t5, msh_raw_tile
        addiu   $v0, $v0, 128
        jr      $ra
        move    $v0, $a1

/* ================================================================ Section .text.extra
 * Placed right after quad_b0_fast inside 0x80045cb0..0x80045ef4 (~260 B free!).
 * Holds msh_stock_fallback (non-fighter CDXs) + ~96 B spare!
 */
        .section .text.extra, "ax"
msh_stock_fallback:
        lbu     $t0, 0($a1)
        lbu     $t1, 1($a1)
        addiu   $a1, $a1, 2
        sll     $t1, $t1, 8
        or      $t0, $t0, $t1
        lw      $t2, 980($gp)
        ori     $t3, $zero, 16
srow:   sll     $t4, $t0, 16
        bgez    $t4, scopy
        sll     $t0, $t0, 1
        lbu     $t5, 0($a1)
        addiu   $a1, $a1, 1
        b       sbytes
        ori     $t6, $zero, 8
scopy:  move    $t5, $zero
        ori     $t6, $zero, 8
sbytes: move    $t7, $a2
        move    $t8, $t2
sbloop: andi    $at, $t5, 0x80
        beqz    $at, sbprev
        sll     $t5, $t5, 1
        lbu     $v0, 0($a1)
        addiu   $a1, $a1, 1
        b       sbst
        nop
sbprev: lbu     $v0, 0($t8)
        nop
sbst:   sb      $v0, 0($t7)
        addiu   $t7, $t7, 1
        addiu   $t6, $t6, -1
        bnez    $t6, sbloop
        addiu   $t8, $t8, 1

        move    $t2, $a2
        addiu   $t3, $t3, -1
        bnez    $t3, srow
        addiu   $a2, $a2, 128

        sw      $t2, 980($gp)
        jr      $ra
        move    $v0, $a1
