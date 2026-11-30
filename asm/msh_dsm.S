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

#define RB          0x03f0      /* 8-byte row ring in untouched scratchpad */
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
        move    $t0, $a2            /* $t0 = slot */
        sltiu   $at, $t0, 2         /* only slots 0 (P1) and 1 (P2) can be DSM1 */
        beqz    $at, goto_stock
        move    $a2, $v0            /* $a2 = dst (required by both DSM1 and goto_stock) */
        sll     $t0, $t0, 2
        lui     $t1, 0x8008
        addu    $t1, $t1, $t0
        lw      $a3, -29176($t1)    /* 0x80078e08[slot] = sec[3] base */
        nop
        bgez    $a3, goto_stock     /* guard NULL / non-KSEG0 pointer */
        andi    $at, $a3, 3
        bnez    $at, goto_stock     /* guard unaligned pointer */
        sltu    $at, $a1, $a3       /* guard src_ptr < sec[3] base */
        bnez    $at, goto_stock
        nop
        lw      $t2, 0($a3)         /* check 'DSM1' magic (0x314d5344) */
        lui     $t3, 0x314d
        ori     $t3, $t3, 0x5344
        bne     $t2, $t3, goto_stock
        nop

        /* DSM1 tile: [u8 stream_len][bitstream...] */
        lbu     $t4, 0($a1)         /* stream_len */
        addiu   $a0, $a1, 1         /* $a0 = bitstream start */
        move    $a1, $a2            /* $a1 = dst (stride 128 B/row) */
        addu    $t7, $a0, $t4       /* save next_src in $k0? NO! Save on stack! */
        addiu   $sp, $sp, -16
        sw      $ra, 12($sp)
        sw      $t7, 8($sp)         /* saved next_src */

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
        lui     $t2, 0x1f80
        ori     $t2, $t2, RB
        addu    $t6, $t2, $t3       /* rb_end = RB + 8 */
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
        addiu   $a1, $a1, 1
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
        sb      $t4, -1($a1)
        sb      $t4, -1($t2)
        bltz    $t1, mrefill
        addu    $t3, $t3, $a3
mchk:   bne     $t2, $t6, msym1
        lbu     $v0, 0($t2)
mrow:   addiu   $a1, $a1, 120       /* 128-byte row stride: +8 written + 120 = +128! */
        lui     $t2, 0x1f80
        bne     $a1, $t5, msym
        ori     $t2, $t2, RB
dret:   lw      $ra, 12($sp)
        lw      $v0, 8($sp)         /* return next_src! */
        addiu   $sp, $sp, 16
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
        bltz    $t9, mlong
        sll     $t9, $v0, 19
        sllv    $t0, $t0, $v1
        bltz    $t9, mesc
        subu    $t1, $t1, $v1
        srl     $t8, $v0, 3
        andi    $t8, $t8, 0x3e
        addu    $t8, $t8, $a3
        lhu     $t8, 12($t8)
        addiu   $a1, $a1, -1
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
2:      lbu     $t8, 0($t2)
        addiu   $t2, $t2, 1
        sb      $t8, 0($a1)
        bne     $t2, $t7, 2b
        addiu   $a1, $a1, 1
        b       mwrap
        lbu     $t4, -1($t2)

mfill:  sb      $t4, 0($t2)
        addiu   $t2, $t2, 1
        sb      $t4, 0($a1)
        bne     $t2, $t7, mfill
        addiu   $a1, $a1, 1

mwrap:  bne     $t2, $t6, 6f
        move    $t8, $t9
        addiu   $a1, $a1, 120       /* 128-byte row stride on row wrap! */
        lui     $t2, 0x1f80
        beq     $a1, $t5, dret
        ori     $t2, $t2, RB
6:      bnez    $t8, mseg
        nop
        andi    $t3, $t4, 0xf0
        sll     $t3, $t3, 4
        bltz    $t1, mrefill
        addu    $t3, $t3, $a3
        b       msym
        nop

mlong:  sll     $t9, $t7, 5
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
        b       mgot
        nop

goto_stock:
        j       STOCK_FB
        nop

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
