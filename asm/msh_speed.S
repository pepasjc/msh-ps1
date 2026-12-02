/* Marvel Super Heroes (PS1, MSH.EXE) 2 MB Engine Speed Pack 1 (100% inside MSH.EXE .text caves!).
 *
 * 1. .text.qb1_head (0x800454e4, 24 B) + .text.qb1 (0x80045ac8, <= 428 B):
 *    Zero-stack leaf word-wide POLY_FT4 + inline addPrim for unscaled fighter tiles (99.9% of calls!).
 *    Falls through to untouched stock scaled path (0x800454fc..0x80045ac4) whenever 970(gp) != 0.
 * 2. .text.qb0 (0x80045cb0, combined with msh_dsm .text.extra <= 580 B up to 0x80045ef4):
 *    Zero-stack leaf word-wide POLY_FT4 + inline addPrim for buf0 VFX / projectile / demon tiles.
 * 3. .text.b0guard (0x800477b0, <= 176 B up to 0x80047860):
 *    sprites_b0_guard: verifies persistent buf0 sentinel + s3[0..1] + combat state before sprites().
 * 4. .text.b1sync (appended to .text.stock at 0x8004788c, combined <= 640 B):
 *    buf1_entry_sync: waits for async buf1 LoadImage DMA ONLY if b1_dirty!=0 && DMA in-flight.
 */
        .set    noreorder
        .set    noat

        .globl  quad_b1_head
        .globl  quad_b1_leaf
        .globl  quad_b1_scaled_prolog
        .globl  quad_b0_fast
        .globl  msh_buf0_flush_keep
        .globl  buf1_entry_sync

#define SP_B0_MAGIC  0x038c     /* 0x42305031 ('B0P1') when persistent buf0 active */
#define SP_B0_X      0x0390     /* saved 1188(gp) */
#define SP_B0_Y      0x0394     /* saved 1190(gp) */
#define SP_B0_S3_0   0x0398     /* saved *(u32*)0x80078e08 */
#define SP_B0_S3_1   0x039c     /* saved *(u32*)0x80078e0c */
#define SP_B1_DMA    0x03a0     /* 0x1f800000 when async buf1 DMA is in-flight */

/* ================================================================ .text.qb1_head
 * Linked at 0x800454e4 (exact 24 B = 6 instructions; 0x800454fc..0x80045ac8 untouched!).
 */
        .section .text.qb1_head, "ax"
quad_b1_head:
        lh      $v1, 970($gp)           /* scale flag (0 = unscaled, 99.9% of tiles) */
        lw      $v0, 16($sp)            /* prim_idx (fills load delay of $v1!) */
        beqz    $v1, quad_b1_leaf       /* unscaled -> ZERO stack, ZERO s0..s7! */
        lhu     $t9, 1622($gp)          /* override tpage (branch delay!) */
        j       quad_b1_scaled_prolog   /* scaled -> run stock prolog */
        move    $t8, $a1                /* save y in $t8 (matches stock 0x800454e8) */

/* ================================================================ .text.qb1
 * Linked at 0x80045ac8 (max 428 B up to 0x80045c74; 0x80045c74..0x80045cb0 kept for scaled path!).
 */
        .section .text.qb1, "ax"
quad_b1_leaf:
        /* Entry: a0=x, a1=y, a2=u, a3=v, v0=16(sp)=prim_idx, t9=1622(gp), 20(sp)=attr, 24(sp)=ot */
        lui     $v1, 0x8008
        lw      $v1, -28688($v1)        /* cur_db */
        lhu     $t7, 20($sp)            /* attr */
        lw      $t8, 24($sp)            /* ot_ptr */
        bnez    $t9, qb1_dyn            /* override tpage -> alloc from cur_db->next_prim */
        sll     $v0, $v0, 16
        sra     $v0, $v0, 16
        slti    $at, $v0, 840
        beqz    $at, qb1_ret            /* prim_idx >= 840 -> return! */
        sll     $t6, $v0, 2
        addu    $t6, $t6, $v0           /* prim_idx * 5 */
        sll     $t6, $t6, 3             /* prim_idx * 40 */
        addiu   $t6, $t6, 632
        b       qb1_emit
        addu    $t6, $v1, $t6           /* t6 = &cur_db->static_prims[prim_idx] */

qb1_dyn:
        lw      $t6, 608($v1)           /* t6 = cur_db->next_prim */
        lui     $at, 0x0001
        addu    $at, $v1, $at
        lhu     $v0, 7608($at)
        addiu   $t0, $t6, 40
        addiu   $v0, $v0, 1
        sw      $t0, 608($v1)
        sh      $v0, 7608($at)
        sh      $t9, 22($t6)            /* store override tpage */

qb1_emit:
        /* CLUT = *(u16*)(0x801becf8 + ((attr & 0x1f) << 1)) */
        andi    $v0, $t7, 0x1f
        sll     $v0, $v0, 1
        lui     $at, 0x801c
        addu    $at, $at, $v0
        lhu     $t9, -4872($at)         /* clut */
        /* H-flip ($t7 & 0x20): swap xL/xR, u -= 1 */
        andi    $at, $t7, 0x20
        addiu   $t0, $a0, 16            /* xR = x + 16 */
        beqz    $at, 1f
        move    $t1, $a0                /* xL = x */
        move    $t1, $t0                /* H-flip: xL = x + 16 */
        move    $t0, $a0                /* H-flip: xR = x */
        addiu   $a2, $a2, -1            /* H-flip: u -= 1 */
1:      /* V-flip ($t7 & 0x40): swap yT/yB, v -= 1 */
        andi    $at, $t7, 0x40
        addiu   $t2, $a1, 16            /* yB = y + 16 */
        beqz    $at, 2f
        move    $t3, $a1                /* yT = y */
        move    $t3, $t2                /* V-flip: yT = y + 16 */
        move    $t2, $a1                /* V-flip: yB = y */
        addiu   $a3, $a3, -1            /* V-flip: v -= 1 */
2:      /* Pack XY0..XY3 (mask signed x to 16 bits!) */
        andi    $t1, $t1, 0xffff
        andi    $t0, $t0, 0xffff
        sll     $t3, $t3, 16
        sll     $t2, $t2, 16
        or      $a0, $t1, $t3           /* XY0 */
        or      $a1, $t0, $t3           /* XY1 */
        or      $t4, $t1, $t2           /* XY2 */
        or      $t5, $t0, $t2           /* XY3 */
        /* Pack UV0..UV3 + clut (preserve pre-init tpage at 22($t6)!) */
        andi    $t0, $a2, 0xff          /* u0 */
        addiu   $t1, $a2, 16
        andi    $t1, $t1, 0xff          /* u1 */
        andi    $t2, $a3, 0xff          /* v0 */
        addiu   $t3, $a3, 16
        andi    $t3, $t3, 0xff          /* v1 */
        sll     $t2, $t2, 8
        sll     $t3, $t3, 8
        sll     $t9, $t9, 16            /* clut << 16 */
        or      $a2, $t0, $t2
        or      $a3, $t1, $t2           /* UV1 (halfword -> preserves 22($t6)!) */
        or      $t0, $t0, $t3           /* UV2 */
        or      $t1, $t1, $t3           /* UV3 */
        or      $a2, $a2, $t9           /* UV0 | clut<<16 */
        sw      $a0, 8($t6)
        sw      $a2, 12($t6)
        sw      $a1, 16($t6)
        sh      $a3, 20($t6)
        sw      $t4, 24($t6)
        sw      $t0, 28($t6)
        sw      $t5, 32($t6)
        sw      $t1, 36($t6)
        /* Inline addPrim($t8 = ot, $t6 = prim) */
        lui     $a3, 0xff00
        nor     $a2, $a3, $zero         /* 0x00ffffff */
        lw      $v1, 0($t6)
        lw      $v0, 0($t8)
        and     $v1, $v1, $a3
        and     $t0, $v0, $a2
        or      $v1, $v1, $t0
        and     $v0, $v0, $a3
        and     $t1, $t6, $a2
        sw      $v1, 0($t6)
        or      $v0, $v0, $t1
        jr      $ra
        sw      $v0, 0($t8)

qb1_ret:
        jr      $ra
        nop

quad_b1_scaled_prolog:
        addiu   $sp, $sp, -56
        move    $a1, $t9                /* 1622(gp) */
        move    $t7, $a0                /* x */
        sw      $s4, 32($sp)
        j       0x800454fc              /* resume untouched stock scaled path */
        nop

/* ================================================================ .text.qb0
 * Linked at 0x80045cb0 (followed by msh_dsm .text.extra; combined max 580 B up to 0x80045ef4).
 */
        .section .text.qb0, "ax"
quad_b0_fast:
        /* Entry: a0=x, a1=y, a2=u, a3=v, 16(sp)=attr, 20(sp)=ot_ptr */
        lui     $v1, 0x8008
        lw      $v1, -28688($v1)        /* cur_db */
        lhu     $t7, 16($sp)            /* attr */
        lw      $t8, 20($sp)            /* ot_ptr */
        lw      $t6, 608($v1)           /* t6 = cur_db->next_prim */
        slti    $v0, $a3, 255           /* Page 10 (v < 255) vs Page 11; fills load delay of $t6! */
        addiu   $at, $t6, 40
        sw      $at, 608($v1)
        lui     $t9, 0x800b
        bnez    $v0, 1f
        lhu     $v1, 31476($t9)         /* 0x800b7af4 = Page 10 tpage (optimistic!) */
        lhu     $v1, 31478($t9)         /* 0x800b7af6 = Page 11 tpage */
        addiu   $a3, $a3, -256
1:      /* CLUT lookup */
        andi    $v0, $t7, 0x1f
        sll     $v0, $v0, 1
        lui     $at, 0x801c
        addu    $at, $at, $v0
        lhu     $t9, -4872($at)         /* clut */
        /* H-flip */
        andi    $at, $t7, 0x20
        addiu   $t0, $a0, 16
        beqz    $at, 2f
        move    $t1, $a0
        move    $t1, $t0
        move    $t0, $a0
        addiu   $a2, $a2, -1
2:      /* V-flip */
        andi    $at, $t7, 0x40
        addiu   $t2, $a1, 16
        beqz    $at, 3f
        move    $t3, $a1
        move    $t3, $t2
        move    $t2, $a1
        addiu   $a3, $a3, -1
3:      /* Pack XY0..XY3 */
        andi    $t1, $t1, 0xffff
        andi    $t0, $t0, 0xffff
        sll     $t3, $t3, 16
        sll     $t2, $t2, 16
        or      $a0, $t1, $t3
        or      $a1, $t0, $t3
        or      $t4, $t1, $t2
        or      $t5, $t0, $t2
        /* Pack UV0..UV3 + clut + tpage (8 word stores!) */
        andi    $t0, $a2, 0xff
        addiu   $t1, $a2, 16
        andi    $t1, $t1, 0xff
        andi    $t2, $a3, 0xff
        addiu   $t3, $a3, 16
        andi    $t3, $t3, 0xff
        sll     $t2, $t2, 8
        sll     $t3, $t3, 8
        sll     $t9, $t9, 16            /* clut << 16 */
        sll     $v1, $v1, 16            /* tpage << 16 */
        or      $a2, $t0, $t2
        or      $a3, $t1, $t2
        or      $t0, $t0, $t3
        or      $t1, $t1, $t3
        or      $a2, $a2, $t9
        or      $a3, $a3, $v1
        sw      $a0, 8($t6)
        sw      $a2, 12($t6)
        sw      $a1, 16($t6)
        sw      $a3, 20($t6)
        sw      $t4, 24($t6)
        sw      $t0, 28($t6)
        sw      $t5, 32($t6)
        sw      $t1, 36($t6)
        /* Inline addPrim($t8 = ot, $t6 = prim) */
        lui     $a3, 0xff00
        nor     $a2, $a3, $zero         /* 0x00ffffff */
        lw      $v1, 0($t6)
        lw      $v0, 0($t8)
        and     $v1, $v1, $a3
        and     $t0, $v0, $a2
        or      $v1, $v1, $t0
        and     $v0, $v0, $a3
        and     $t1, $t6, $a2
        sw      $v1, 0($t6)
        or      $v0, $v0, $t1
        jr      $ra
        sw      $v0, 0($t8)

/* ================================================================ .text.b0guard
 * Linked at 0x800477b0 (max 176 B up to 0x80047860 buf0_reset!).
 * Tail of msh_buf0_flush_fast: entry a0 = p11 (non-zero -> force reset), 32(sp) = saved ra!
 */
        .section .text.b0guard, "ax"
msh_buf0_flush_keep:
        /* 2-page persistent buf0 cache: keep iff gstate==8 && round_phase==8 && cur_y<444 && n_ent<44 */
        lui     $t0, 0x8009
        lhu     $v0, 0x32b4($t0)        /* gstate */
        lbu     $v1, 0x1a88($t0)        /* round_phase */
        li      $at, 8
        bne     $v0, $at, b0_do_reset
        lh      $t1, 1190($gp)          /* reload cur_y (1..511 across Page 10 & Page 11!) */
        bne     $v1, $at, b0_do_reset
        lh      $t2, 1188($gp)          /* reload cur_x */
        slti    $at, $t1, 444           /* Page 10 (210t) + 11 rows Page 11 (154t) = 364 tiles! */
        beqz    $at, b0_do_reset
        ori     $t3, $t0, 0x2578        /* 0x80092578 = buf0 cache table (56 entries max) */
        addiu   $t4, $t3, 440           /* 44 entries * 10 B (12 spare entries headroom!) */
1:      lhu     $v0, 0($t3)
        addiu   $t3, $t3, 10
        beqz    $v0, b0_keep
        nop
        bne     $t3, $t4, 1b
        nop

b0_do_reset:
        lui     $t6, 0x1f80
        sw      $zero, SP_B0_MAGIC($t6)
        jal     0x80047860              /* stock buf0_reset */
        sh      $zero, 320($gp)
b0_ret:
        lw      $ra, 32($sp)
        addiu   $sp, $sp, 40
        jr      $ra
        nop

b0_keep:
        lui     $t6, 0x1f80
        lui     $t7, 0x4230
        ori     $v0, $t7, 0x5031        /* 'B0P1' */
        ori     $v1, $t7, 0x4f4b        /* 'B0OK' sentinel at 0x800818b0 */
        lui     $t3, 0x8008
        lw      $t4, -29176($t3)        /* 0x80078e08 = s3[0] */
        lw      $t5, -29172($t3)        /* 0x80078e0c = s3[1] */
        sw      $t2, SP_B0_X($t6)
        sw      $t1, SP_B0_Y($t6)
        sw      $t4, SP_B0_S3_0($t6)
        sw      $t5, SP_B0_S3_1($t6)
        sw      $v0, SP_B0_MAGIC($t6)
        sw      $v1, 6320($t3)          /* *(u32*)0x800818b0 = 'B0OK' */
        b       b0_ret
        sh      $zero, 320($gp)

/* ================================================================ .text.b1sync
 * Appended to .text.stock (0x8004788c..0x80047b0c, combined max 640 B).
 * Async buf1 LoadImage guard (called from 0x80046e20 & 0x800470ec before buf1_fn 0x80045ef4).
 */
        .section .text.b1sync, "ax"
buf1_entry_sync:
        lh      $v0, 1376($gp)          /* b1_dirty? (0 = cache hit, won't write buf1!) */
        lui     $at, 0x1f80
        beqz    $v0, 1f
        lw      $v1, SP_B1_DMA($at)
        nop
        bne     $v1, $at, 1f            /* magic == 0x1f800000 means DMA in-flight */
        nop
        sw      $zero, SP_B1_DMA($at)
        addiu   $sp, $sp, -40           /* preserve O32 16B arg area + a0..a3, ra */
        sw      $ra, 32($sp)
        sw      $a0, 16($sp)
        sw      $a1, 20($sp)
        sw      $a2, 24($sp)
        sw      $a3, 28($sp)
        jal     0x8005e538              /* DrawSync(0) */
        move    $a0, $zero
        lw      $ra, 32($sp)
        lw      $a0, 16($sp)
        lw      $a1, 20($sp)
        lw      $a2, 24($sp)
        lw      $a3, 28($sp)
        addiu   $sp, $sp, 40
1:      j       0x80045ef4              /* tail-jump to buf1_fn with caller stack intact! */
        nop
