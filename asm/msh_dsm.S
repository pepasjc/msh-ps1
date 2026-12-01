/* Marvel Super Heroes (PS1, MSH.EXE) fast DSM1 16x16 sprite tile decoder.
 *
 * Replaces both stock 16-mode row-delta decoders in-place:
 *   0x800451ec: msh_dec_buf1(a0=dst_off, a1=src_ptr) -> v0=next_src_ptr (buf = 0x800898b0)
 *   0x80045368: msh_dec_buf0(a0=dst_off, a1=src_ptr) -> v0=next_src_ptr (buf = 0x800818b0)
 *
 * Output writes 16 rows of 8 bytes each with 128-byte row stride (dst + r*128).
 *
 * Model base ($a3) is selected automatically from src_ptr:
 *   src_ptr < *(0x80078dfc) ? *(0x80078e08) : *(0x80078e0c)
 * If *(u32*)($a3) == 'DSM1' (0x314d5344), decodes via DSM1 ([u8 len][bitstream...]).
 * Otherwise jumps to compact stock row-delta fallback at 0x8004788c (freed jump-table space).
 */
        .set    noreorder
        .set    noat
        .globl  msh_dec_buf1
        .globl  msh_dec_buf0
        .globl  msh_stock_fallback

#define RB          0x03f0      /* 8-byte row ring in untouched scratchpad (0x1f8003ec = next_src) */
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
        /* Select model base $a3 directly from caller's slot index ($a2: 0=P1, 1=P2).
         * Non-player slots (>= 2), NULL/non-KSEG0/unaligned pointers, or src < sec[3]
         * fall straight through to msh_stock_fallback with $a2 = dst! */
        sltiu   $at, $a2, 2         /* only slots 0 (P1) and 1 (P2) can be DSM1 */
        beqz    $at, goto_stock
        sll     $t0, $a2, 2
        lui     $t1, 0x8008
        addu    $t1, $t1, $t0
        lw      $a3, -29176($t1)    /* 0x80078e08[slot] = sec[3] base */
        lui     $t3, 0x314d         /* 'DSM1' hi (fills lw delay slot) */
        bgez    $a3, goto_stock     /* guard NULL / non-KSEG0 pointer */
        andi    $at, $a3, 3
        bnez    $at, goto_stock     /* guard unaligned pointer */
        sltu    $at, $a1, $a3       /* guard src_ptr < sec[3] base */
        bnez    $at, goto_stock
        ori     $t3, $t3, 0x5344    /* 'DSM1' = 0x314d5344 */
        lw      $t2, 0($a3)         /* check 'DSM1' or '8WAR' magic */
        lbu     $t4, 0($a1)         /* stream_len (0 = fast row-delta, 1..254 = DSM1!) */
        bne     $t2, $t3, check_raw
        addiu   $a0, $a1, 1         /* $a0 = payload start (safe if check_raw) */
        beqz    $t4, goto_fast_rd   /* 0 = ultra-fast scratchpad word-wide row-delta! */
        move    $a1, $v0            /* $a1 = dst (stride 128 B/row; shared by BOTH paths!) */

        /* DSM1 tile: [u8 stream_len][bitstream...]
         * Zero stack traffic, zero per-byte DRAM writes: all bytes decode into 1-cycle
         * scratchpad RB[0..7] (0x1f8003f0) and flush word-wide to dst once per row! */
        addu    $t7, $a0, $t4       /* $t7 = next_src */
        lui     $t2, 0x1f80
        ori     $t2, $t2, RB        /* $t2 = 0x1f8003f0 (scratchpad row ring) */
        sw      $t7, -4($t2)        /* save next_src @ 0x1f8003ec (1-cycle scratchpad!) */

        /* === Inline DSM1 single-tile decoder (128-byte row stride) === */
        lbu     $t3, 0($a0)         /* W (= 8) */
        lbu     $v0, 1($a0)
        lbu     $v1, 2($a0)
        lbu     $t8, 3($a0)
        lbu     $t9, 4($a0)
        sll     $v0, $v0, 24
        sll     $v1, $v1, 16
        sll     $t8, $t8, 8
        or      $v0, $v0, $v1
        or      $t8, $t8, $t9
        lhu     $t9, 8($a3)         /* ll_off */
        or      $t0, $v0, $t8
        addiu   $a0, $a0, 5
        addiu   $t5, $a1, 2048      /* dst_end = dst + 16 * 128 */
        addu    $a2, $t9, $a3       /* $a2 = ll_meta */
        addu    $t6, $t2, $t3       /* rb_end = RB + 8 = 0x1f8003f8 (hoisted constant!) */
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
        lbu     $t7, 76($v0)
        andi    $t8, $t8, 0x7e
        addu    $t8, $t8, $a3
        sll     $v0, $t7, 7
        addu    $v0, $v0, $t8
        lh      $v0, 4172($v0)
        addiu   $t2, $t2, 1
mgot:   bltz    $v0, mspecial
        andi    $v1, $v0, 15
        srl     $t4, $v0, 4
        sllv    $t0, $t0, $v1
        subu    $t1, $t1, $v1
        andi    $t3, $v0, 0xf00
        sb      $t4, -1($t2)        /* 1-cycle scratchpad only (flushed word-wide at mrow!) */
        bltz    $t1, mrefill
        addu    $t3, $t3, $a3
mchk:   bne     $t2, $t6, msym1
        lbu     $v0, 0($t2)
mrow:   lw      $v0, -8($t6)        /* flush completed 8-byte row from 1-cycle scratchpad! */
        lw      $t7, -4($t6)
        addiu   $t2, $t6, -8        /* reset $t2 = RB (fills $t7 load delay!) */
        swl     $v0, 3($a1)
        swr     $v0, 0($a1)
        swl     $t7, 7($a1)
        swr     $t7, 4($a1)
        addiu   $a1, $a1, 128       /* 128-byte row stride */
        bne     $a1, $t5, msym
        nop
dret:   lw      $v0, -12($t6)       /* return next_src from 0x1f8003ec! */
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
        /* Prev-row copy: RB[$t2..$t7-1] ALREADY holds the exact previous row bytes! Zero copy! */
        move    $t2, $t7
        b       mwrap
        lbu     $t4, -1($t2)

        /* Scratchpad-only fill (1-cycle scratchpad, zero DRAM writes until row flush!) */
mfill:  sb      $t4, 0($t2)
        addiu   $t2, $t2, 1
        bne     $t2, $t7, mfill
        nop

mwrap:  bne     $t2, $t6, 6f
        move    $t8, $t9
        lw      $v0, -8($t6)
        lw      $t7, -4($t6)
        addiu   $t2, $t6, -8        /* hoisted RB reset (fills $t7 load delay!) */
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

goto_mlong:
        j       mlong
        sll     $t9, $t7, 5

goto_fast_rd:
        j       msh_fast_rd
        nop

check_raw:
        lui     $t3, 0x5241         /* '8WAR' = 0x52415738 (8 MB pre-decoded raw tiles!) */
        ori     $t3, $t3, 0x5738
        beq     $t2, $t3, goto_raw
        nop
goto_stock:
        j       STOCK_FB
        move    $a2, $v0
goto_raw:
        j       msh_raw_tile
        addiu   $t5, $a1, 128       /* $t5 = next_src_ptr = src + 128 */

/* ================================================================ Compact Stock Row-Delta Fallback
 * Linked at 0x8004788c (max 640 bytes, replacing the 16 row-mode functions).
 * Entry: $a1 = src_ptr, $a2 = dst_ptr (stride 128 B/row). Returns $v0 = next_src_ptr.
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

/* Cold DSM1 long-code Huffman lookup (jumped from goto_mlong with $t9 = $t7 << 5) */
mlong:  addu    $t9, $t9, $a2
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

/* Ultra-fast scratchpad-cached word-wide row-delta tile decoder (stream_len == 0).
 * Entry: $a0 = payload ptr (u16 row_mask), $a1 = dst (8-byte aligned, stride 128).
 * Returns: $v0 = next_src_ptr. Zero stack, zero DRAM reads for copied bytes!
 */
msh_fast_rd:
        lbu     $t0, 0($a0)         /* row_mask lo */
        lbu     $t1, 1($a0)         /* row_mask hi */
        lui     $t6, 0x1f80
        ori     $t6, $t6, RB        /* $t6 = 0x1f8003f0 (8-byte scratchpad row buf) */
        sll     $t1, $t1, 8
        or      $t0, $t0, $t1       /* $t0 = 16-bit row_mask */
        sll     $t0, $t0, 16        /* bit 15 -> bit 31 for bgez */
        sw      $zero, 0($t6)       /* prev_row = all zeros */
        sw      $zero, 4($t6)
        move    $t2, $zero          /* cached prev_row word 0 */
        move    $t3, $zero          /* cached prev_row word 1 */
        addiu   $a0, $a0, 2         /* advance past row_mask */
        addiu   $t5, $a1, 2048      /* dst_end = dst + 16 * 128 */
fr_row: bgez    $t0, fr_same        /* bit 31 == 0 -> unchanged row (4 cycles!) */
        sll     $t0, $t0, 1
        lbu     $t4, 0($a0)         /* bmask (bit 7 = col 0 .. bit 0 = col 7; 0 = all-zero row!) */
        addiu   $a0, $a0, 1         /* fills $t4 load-delay slot */
        beqz    $t4, fr_zero        /* bmask == 0 -> all-zero row (saves 8B & 65 cycles!) */
        sll     $t4, $t4, 24        /* bit 7 -> bit 31 */
        move    $t7, $t6            /* $t7 = &RB[0] */
fr_bit: bgez    $t4, fr_skip
        sll     $t4, $t4, 1
        lbu     $v1, 0($a0)         /* literal byte */
        addiu   $a0, $a0, 1         /* fills $v1 load-delay slot */
        sb      $v1, 0($t7)         /* patch 1-cycle scratchpad */
fr_skip:
        bnez    $t4, fr_bit         /* early exit once remaining bits == 0! */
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
fr_zero:
        sw      $zero, 0($t6)
        sw      $zero, 4($t6)
        move    $t2, $zero
        b       fr_same
        move    $t3, $zero

/* 8 MB RAM pre-decoded raw 16x16 tile fast-path (magic '8WAR' at sec[3] base).
 * Entry: $a1 = 4-byte-aligned raw 128B tile in 8 MB RAM, $v0 = dst (stride 128), $t5 = $a1 + 128.
 * Returns: $v0 = $a1 + 128. ~220 cycles/tile (10x faster than DSM1, 2x faster than Stock!).
 */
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
