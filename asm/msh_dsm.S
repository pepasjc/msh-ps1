/* Marvel Super Heroes (PS1, MSH.EXE) DSX (DSH1+4-bit LUT) + Fast Row-Delta sprite tile decoder.
 *
 * Replaces both stock 16-mode row-delta decoders in-place:
 *   0x800451ec: msh_dec_buf1(a0=dst_off, a1=src_ptr, a2=slot) -> v0=next_src_ptr (buf = 0x800898b0)
 *   0x800451fc: msh_dec_buf0(a0=dst_off, a1=src_ptr, a2=slot) -> v0=next_src_ptr (buf = 0x800818b0)
 *
 * Output writes 16 rows of 8 bytes each with 128-byte row stride (dst + r*128).
 *
 * Model base ($a3) is selected directly from caller's slot index ($a2: 0=P1, 1=P2):
 *   $a3 = *(u32*)(0x80078e08 + slot*4)
 * If *(u32*)($a3) == 'DSH1' (0x31485344):
 *   - stream_len == 0: ultra-fast alignment-safe scratchpad row-delta (msh_fast_rd)
 *   - stream_len != 0: DSX 4-bit LUT canonical Huffman decoder (zero callee-saved regs!)
 * Otherwise jumps to compact stock row-delta fallback at 0x8004788c.
 *
 * Scratchpad (MSH.EXE never uses 0x1f800000..0x1f8003ff):
 *   0x1f800300..0x1f800313: DSX rb[0..19] (16 pixels + 4 padding bytes of 15; low byte == 0x00!)
 *   0x1f8003ec:             saved next_src_ptr for DSX return
 *   0x1f8003f0..0x1f8003f7: msh_fast_rd 8-byte previous-row buffer
 */
        .set    noreorder
        .set    noat
        .globl  msh_dec_buf1
        .globl  msh_dec_buf0
        .globl  msh_stock_fallback
        .globl  msh_fast_rd

#define RB_DSX      0x0300      /* low byte MUST be 0x00 for row-start check! */
#define NEXT_SRC    0x03ec
#define RB_FR       0x03f0
#define O_TOFS      12
#define BUF1_HI     0x8009
#define BUF1_LO     -26448      /* 0x800898b0 */
#define BUF0_HI     0x8008
#define BUF0_LO     6320        /* 0x800818b0 */
#define STOCK_FB    0x8004788c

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
        sltiu   $at, $a2, 2         /* only slots 0 (P1) and 1 (P2) can be DSH1/DSX */
        beqz    $at, goto_stock
        sll     $t0, $a2, 2
        lui     $t1, 0x8008
        addu    $t1, $t1, $t0
        lw      $a3, -29176($t1)    /* 0x80078e08[slot] = sec[3] base */
        lui     $t3, 0x3148         /* 'DSH1' hi (fills lw delay slot) */
        bgez    $a3, goto_stock     /* guard NULL / non-KSEG0 pointer */
        andi    $at, $a3, 3
        bnez    $at, goto_stock     /* guard unaligned pointer */
        sltu    $at, $a1, $a3       /* guard src_ptr < sec[3] base */
        bnez    $at, goto_stock
        ori     $t3, $t3, 0x5344    /* 'DSH1' = 0x31485344 */
        lw      $t2, 0($a3)         /* check 'DSH1' magic */
        lbu     $t4, 0($a1)         /* stream_len (0 = msh_fast_rd, 1..255 = DSX!) */
        bne     $t2, $t3, goto_stock
        addiu   $a0, $a1, 1         /* $a0 = payload start (safe if goto_stock) */
        beqz    $t4, msh_fast_rd    /* 0 = ultra-fast scratchpad row-delta */
        move    $a1, $v0            /* $a1 = dst (stride 128 B/row; shared by BOTH paths!) */

        /* === Inline DSX (DSH1 + 4-bit LUT) 16x16 4bpp tile decoder (128-byte row stride) === */
        addu    $t7, $a0, $t4       /* $t7 = next_src */
        lui     $t6, 0x1f80
        sw      $t7, NEXT_SRC($t6)  /* save next_src @ 0x1f8003ec */
        lbu     $v0, 0($a0)         /* first 16 code bits, MSB-first */
        lbu     $v1, 1($a0)
        addiu   $a0, $a0, 2
        sll     $v0, $v0, 24
        sll     $v1, $v1, 16
        or      $t0, $v0, $v1
        ori     $t0, $t0, 0x8000    /* sentinel at bit 15 (16 data bits in 31..16) */
        addiu   $a2, $a1, 2048      /* dst_end = dst + 16 * 128 */

        ori     $t1, $t6, RB_DSX    /* &rb[0] = 0x1f800300 */
        addiu   $t2, $t1, 16        /* &rb[16] = 0x1f800310 (W = 16 pixels) */
        lui     $v0, 0x0f0f
        ori     $v0, $v0, 0x0f0f
        sw      $v0, 0($t1)         /* rb[0..19] = 15 */
        sw      $v0, 4($t1)
        sw      $v0, 8($t1)
        sw      $v0, 12($t1)
        sw      $v0, 16($t1)

        lhu     $v0, 10($a3)        /* tables */
        ori     $t3, $zero, 0xf0f   /* L = UL = 15 (fills lhu delay slot) */
        sll     $v1, $v0, 4
        sll     $v0, $v0, 1
        addu    $v0, $v0, $v1       /* 18 * tables (tofs + 16B LUT array) */
        addu    $t4, $a3, $v0
        addiu   $t4, $t4, O_TOFS    /* map1 (LUT of table t at map1 - 16*(t + 1)) */

sym:    lbu     $t8, 0($t1)         /* U */
sym1:   lbu     $t9, 1($t1)         /* UR */
        sll     $v0, $t8, 4
        or      $v0, $v0, $t3
        addu    $v0, $v0, $t4
        lbu     $v0, 0($v0)         /* class = map1[L<<8 | U<<4 | UL] */
        addu    $t9, $t9, $t4
        sll     $t6, $t0, 12        /* <= 11 bits before sentinel: refill 16 */
        beqz    $t6, dsx_refill
        sll     $v0, $v0, 4
sym2:   addu    $v0, $v0, $t9
        lbu     $v0, 4096($v0)      /* table = map2[class<<4 | UR] */
        srl     $v1, $t0, 28        /* next 4 bits (fills lbu delay slot) */
        sll     $at, $v0, 4
        subu    $at, $t4, $at
        addu    $at, $at, $v1
        lbu     $at, -16($at)       /* LUT: sym | (len-1)<<6, 0xff = >4 bits */
        andi    $v1, $t1, 1         /* x odd? (fills lbu delay slot) */
        sltiu   $t7, $at, 0xff
        beqz    $t7, dsx_esc
        srl     $t7, $at, 6
        addiu   $t7, $t7, 1
        sllv    $t0, $t0, $t7
        andi    $v0, $at, 63        /* symbol */
found:  sltiu   $at, $v0, 16
        beqz    $at, goto_isrun
        sll     $t3, $v0, 8
        or      $t3, $t3, $t8       /* L = p, UL = U */
        sb      $v0, 0($t1)         /* rb[x] = p */
        beqz    $v1, even
        addiu   $t1, $t1, 1
        sll     $v0, $v0, 4
        or      $v0, $v0, $t5
        sb      $v0, 0($a1)         /* byte = low | (p << 4) */
        beq     $t1, $t2, rowend
        addiu   $a1, $a1, 1
next:   bne     $a1, $a2, sym1
        lbu     $t8, 0($t1)
        lui     $t1, 0x1f80
        lw      $v0, NEXT_SRC($t1)  /* return saved next_src */
        jr      $ra
        nop

even:   b       sym
        move    $t5, $v0
rowend: lui     $t1, 0x1f80
        ori     $t1, $t1, RB_DSX
        addiu   $a1, $a1, 120       /* 128-byte row stride: +8 written + 120 = +128! */
        b       next
        ori     $t3, $zero, 0xf0f

/* DSX >4-bit Huffman escape (local in .text.main for zero trampoline overhead) */
dsx_esc:
        sll     $v0, $v0, 1
        addu    $v0, $v0, $a3
        lhu     $t6, O_TOFS($v0)
        srl     $v1, $t0, 28
        addu    $t6, $t6, $a3
        lbu     $at, -14($t6)       /* K4 */
        lbu     $v0, -13($t6)       /* S4 */
        addiu   $t7, $t6, -5        /* -> cnt[5] */
        subu    $v1, $v1, $at       /* d = prefix - K4 */
        addu    $t6, $t6, $v0       /* sp */
        sll     $t0, $t0, 4
escl:   srl     $v0, $t0, 31
        lbu     $at, 0($t7)
        sll     $t0, $t0, 1
        sll     $v1, $v1, 1
        addu    $v1, $v1, $v0
        addiu   $t7, $t7, -1
        sltu    $v0, $v1, $at
        bnez    $v0, 2f
        addu    $v0, $t6, $v1
        subu    $v1, $v1, $at
        b       escl
        addu    $t6, $t6, $at
2:      lbu     $v0, 0($v0)
        b       found
        andi    $v1, $t1, 1

/* DSX 16-bit refill (local in .text.main) */
dsx_refill:
        lbu     $t6, 0($a0)
        lbu     $t7, 1($a0)
        addiu   $a0, $a0, 2
        sll     $t6, $t6, 9
        sll     $t7, $t7, 1
        or      $t6, $t6, $t7
        ori     $t6, $t6, 1
        subu    $t7, $zero, $t0
        and     $t7, $t7, $t0
        xor     $t0, $t0, $t7
        srl     $t7, $t7, 16
        multu   $t6, $t7
        mflo    $t6
        b       sym2
        or      $t0, $t0, $t6

goto_isrun:
        j       dsx_isrun
        sltiu   $at, $v0, 32

goto_stock:
        j       STOCK_FB
        move    $a2, $v0

/* Ultra-fast scratchpad-cached word-wide row-delta tile decoder (stream_len == 0).
 * Entry: $a0 = payload ptr (u16 row_mask), $a1 = dst (stride 128, ANY alignment).
 * Returns: $v0 = next_src_ptr.
 */
msh_fast_rd:
        lbu     $t0, 0($a0)         /* row_mask lo */
        lbu     $t1, 1($a0)         /* row_mask hi */
        lui     $t6, 0x1f80
        ori     $t6, $t6, RB_FR     /* $t6 = 0x1f8003f0 (8-byte scratchpad row buf) */
        sll     $t1, $t1, 8
        or      $t0, $t0, $t1       /* $t0 = 16-bit row_mask */
        sll     $t0, $t0, 16        /* bit 15 -> bit 31 for bgez */
        sw      $zero, 0($t6)       /* prev_row = all zeros */
        sw      $zero, 4($t6)
        move    $t2, $zero          /* cached prev_row word 0 */
        move    $t3, $zero          /* cached prev_row word 1 */
        addiu   $a0, $a0, 2         /* advance past row_mask */
        addiu   $t5, $a1, 2048      /* dst_end = dst + 16 * 128 */
fr_row: bgez    $t0, fr_same        /* bit 31 == 0 -> unchanged row */
        sll     $t0, $t0, 1
        lbu     $t4, 0($a0)         /* bmask (bit 7 = col 0 .. bit 0 = col 7) */
        addiu   $a0, $a0, 1         /* fills $t4 load-delay slot */
        sll     $t4, $t4, 24        /* bit 7 -> bit 31 */
        move    $t7, $t6            /* $t7 = &RB_FR[0] */
fr_bit: bgez    $t4, fr_skip
        sll     $t4, $t4, 1
        lbu     $v1, 0($a0)         /* literal byte */
        addiu   $a0, $a0, 1         /* fills $v1 load-delay slot */
        sb      $v1, 0($t7)         /* patch 1-cycle scratchpad */
fr_skip:
        bnez    $t4, fr_bit         /* early exit once remaining bits == 0 */
        addiu   $t7, $t7, 1
        lw      $t2, 0($t6)         /* reload cached row words from scratchpad */
        lw      $t3, 4($t6)
        nop                         /* fills $t3 load-delay slot */
fr_same:
        swl     $t2, 3($a1)         /* write 8 bytes (alignment-safe for ANY dst offset!) */
        swr     $t2, 0($a1)
        swl     $t3, 7($a1)
        swr     $t3, 4($a1)
        addiu   $a1, $a1, 128
        bne     $a1, $t5, fr_row
        nop
        jr      $ra
        move    $v0, $a0            /* return next_src_ptr */

/* ================================================================ Secondary Cave (.text.stock)
 * Linked at 0x8004788c (max 640 bytes, replacing the 16 row-mode helper functions).
 * Contains:
 *   1. msh_stock_fallback (non-player / stock CDX row-delta decoder)
 *   2. dsx_isrun (DSX copy-from-row-above run copier with 128-byte row stride)
 */
        .section .text.stock, "ax"
msh_stock_fallback:
        lbu     $t0, 0($a1)
        lbu     $t1, 1($a1)
        addiu   $a1, $a1, 2
        sll     $t1, $t1, 8
        or      $t0, $t0, $t1       /* 16-bit row flags (MSB-first) */
        lw      $t2, 980($gp)       /* prev_row ptr (row 0) */
        ori     $t3, $zero, 16      /* 16 rows */
srow:   sll     $t4, $t0, 16
        bgez    $t4, scopy
        sll     $t0, $t0, 1
        lbu     $t5, 0($a1)         /* 8-bit byte mask (MSB-first) */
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

        move    $t2, $a2            /* next row's prev = this row! */
        addiu   $t3, $t3, -1
        bnez    $t3, srow
        addiu   $a2, $a2, 128

        sw      $t2, 980($gp)       /* update prev_row for next tile */
        jr      $ra
        move    $v0, $a1

/* Copy `run` pixels from row above (entered from goto_isrun with $at = ($v0 < 32)) */
dsx_isrun:
        bnez    $at, 3f
        addiu   $t9, $v0, -15       /* 16..31 -> 1..16 */
        addiu   $v0, $v0, -32
        sltiu   $t8, $v0, 12
        beqz    $t8, 2f
        srl     $t8, $v0, 1
        andi    $t9, $v0, 1
        addiu   $t9, $t9, 3
        addiu   $t8, $t8, 3
        b       3f
        sllv    $t9, $t9, $t8
2:      ori     $t9, $zero, 1
        addiu   $t8, $v0, -1
        sllv    $t9, $t9, $t8
3:      beqz    $v1, 4f
        nop
        lbu     $v0, 0($t1)         /* x odd: finish pending byte */
        addiu   $t1, $t1, 1
        addiu   $t9, $t9, -1
        sll     $v0, $v0, 4
        or      $v0, $v0, $t5
        sb      $v0, 0($a1)
        bne     $t1, $t2, 4f
        addiu   $a1, $a1, 1
        lui     $t1, 0x1f80
        ori     $t1, $t1, RB_DSX
        addiu   $a1, $a1, 120
4:      andi    $v0, $t1, 2         /* align x to 4 */
        beqz    $v0, 42f
        sltiu   $v0, $t9, 2
        bnez    $v0, 6f
        nop
        lbu     $v0, 0($t1)
        lbu     $v1, 1($t1)
        addiu   $t1, $t1, 2
        addiu   $t9, $t9, -2
        sll     $v1, $v1, 4
        or      $v0, $v0, $v1
        sb      $v0, 0($a1)
        bne     $t1, $t2, 42f
        addiu   $a1, $a1, 1
        lui     $t1, 0x1f80
        ori     $t1, $t1, RB_DSX
        addiu   $a1, $a1, 120
42:     sltiu   $v0, $t9, 4
        bnez    $v0, 44f
        nop
        lw      $v0, 0($t1)         /* 4 pixels -> 2 bytes */
        addiu   $t9, $t9, -4
        addiu   $t1, $t1, 4
        srl     $v1, $v0, 4
        or      $v0, $v0, $v1
        sb      $v0, 0($a1)
        srl     $v0, $v0, 16
        sb      $v0, 1($a1)
        bne     $t1, $t2, 42b
        addiu   $a1, $a1, 2
        lui     $t1, 0x1f80
        ori     $t1, $t1, RB_DSX
        b       42b
        addiu   $a1, $a1, 120
44:     sltiu   $v0, $t9, 2
        bnez    $v0, 6f
        nop
        lbu     $v0, 0($t1)
        lbu     $v1, 1($t1)
        addiu   $t1, $t1, 2
        addiu   $t9, $t9, -2
        sll     $v1, $v1, 4
        or      $v0, $v0, $v1
        sb      $v0, 0($a1)
        bne     $t1, $t2, 6f
        addiu   $a1, $a1, 1
        lui     $t1, 0x1f80
        ori     $t1, $t1, RB_DSX
        addiu   $a1, $a1, 120
6:      beqz    $t9, 7f
        nop
        lbu     $t5, 0($t1)
        addiu   $t1, $t1, 1
7:      andi    $v0, $t1, 0xff      /* RB_DSX & 0xff == 0 at row start! */
        beqz    $v0, 8f
        ori     $t3, $zero, 0xf0f
        lbu     $t3, -1($t1)
        nop
        sll     $v0, $t3, 8
        or      $t3, $t3, $v0
8:      j       next
        nop
