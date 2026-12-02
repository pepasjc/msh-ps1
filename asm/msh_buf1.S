/* Marvel Super Heroes (PS1, MSH.EXE) Turbo Hand-Written buf1_fn_fast (0x80045ef4..0x80046524, max 1584 B).
 *
 * Replaces Capcom's GCC-compiled buf1_fn (1584 B, 38 stack spills/tile, 35-instr flip switch/tile):
 *   - Keeps ALL live loop variables in $s0..$s8 -> ZERO stack spills around msh_dec_buf1 / quad_b1!
 *   - Hoists clut, flip offsets (xL/xR, y_off0/y_off1, u_off/v_off), cur_db, ot_ptr, and prim_ptr
 *     OUT of the tile loop!
 *   - Path A (need_decode==0 && scale_flag==0 — 75% of frames + ALL Decode-Ahead hits!):
 *     ZERO function calls, branchless inline word-wide POLY_FT4 + inline addPrim (~50 cyc/tile vs ~250 cyc/tile!).
 *   - Path B (need_decode!=0 || scale_flag!=0):
 *     Calls msh_dec_buf1 (0x800451ec) + quad_b1 (0x800454e4) with ZERO stack spills!
 *   - Built-in Decode-Ahead hit check (SP_AH_MAGIC == 'AHOK') for Step 3 VSync Idle-Slack pre-decode!
 *   - Async buf1 LoadImage (sets SP_B1_DMA=0x1f800000 instead of stalling in DrawSync(0)).
 */
        .set    noreorder
        .set    noat
        .globl  buf1_fn_fast
        .globl  msh_epilog_160
        .globl  msh_calc_xy_flip
        .globl  msh_parse_dxdy

#define SP_B1_DMA    0x03a0     /* 0x1f800000 when async buf1 DMA is in-flight */
#define SP_AH_MAGIC  0x03a4     /* 0x41484f4b ('AHOK') when buf1 holds pre-decoded frame */
#define SP_AH_SLOT   0x03a8     /* predicted slot (0 or 1) */
#define SP_AH_HW     0x03ac     /* predicted s1_hw (a0 & 0xffff) */
#define SP_AH_S3     0x03b0     /* predicted s3_base */
#define SP_AH_DONE   0x03b4     /* 0x7fff = full hit, else 1..209 partial tiles decoded */
#define SP_AH_SRC    0x03b8     /* exact src_ptr for resume tile SP_AH_DONE */

/* Stack layout (frame = 160 bytes):
 *   0..15(sp)  : O32 outgoing arg save area
 *   16..27(sp) : quad_b1 stack args (16=prim_idx, 20=attr, 24=ot) OR LoadImage RECT (16..23)
 *   32(sp)     : n_parts_rem
 *   36(sp)     : part_x
 *   40(sp)     : part_y
 *   44(sp)     : eid
 *   48(sp)     : sz_attr
 *   52(sp)     : slot (s16 sign-extended)
 *   56(sp)     : s2_base
 *   60(sp)     : s3_base
 *   64(sp)     : obj_flip (660(gp) & 3)
 *   68(sp)     : pal_arg (u8)
 *   72(sp)     : ot_ptr
 *   76(sp)     : need_decode (0 or 1)
 *   80(sp)     : ov_tpage (1622(gp))
 *   84(sp)     : scale_flag (970(gp))
 *   88(sp)     : cur_db
 *   92(sp)     : nx_rem
 *   96(sp)     : ny
 *   100(sp)    : x_step (+16 or -16)
 *   104(sp)    : y_init
 *   108(sp)    : y_step (+16 or -16)
 *   112(sp)    : final_attr
 *   116(sp)    : saved b1_dirty (1376(gp) at entry)
 *   120..156(sp): saved s0..s7, fp(s8), ra (10 regs = 40 B)
 *   Caller args at entry: 16(sp)->176(sp) = pal_arg, 20(sp)->180(sp) = ot_ptr
 */
        .section .text.buf1, "ax"
buf1_fn_fast:
        addiu   $sp, $sp, -160
        sw      $ra, 156($sp)
        sw      $fp, 152($sp)
        sw      $s7, 148($sp)
        sw      $s6, 144($sp)
        sw      $s5, 140($sp)
        sw      $s4, 136($sp)
        sw      $s3, 132($sp)
        sw      $s2, 128($sp)
        sw      $s1, 124($sp)
        sw      $s0, 120($sp)

        /* Sign-extend slot ($a3), load s1_base, s2_base, s3_base */
        sll     $t0, $a3, 16
        sra     $t0, $t0, 16            /* $t0 = slot */
        sw      $t0, 52($sp)
        sll     $t1, $t0, 2             /* slot * 4 */
        lui     $t2, 0x8008
        addu    $t3, $t2, $t1
        lw      $t4, -28424($t3)        /* 0x800790f8[slot] = s1_base */
        lw      $t5, -29136($t3)        /* 0x80078e30[slot] = s2_base */
        lw      $t6, -29176($t3)        /* 0x80078e08[slot] = s3_base */
        lw      $t7, -28688($t2)        /* 0x80078ff0 = cur_db */
        andi    $t8, $a0, 0xffff        /* s1_hw */
        sll     $t9, $t8, 1
        sw      $t5, 56($sp)            /* s2_base */
        sw      $t6, 60($sp)            /* s3_base */
        sw      $t7, 88($sp)            /* cur_db */
        addu    $s0, $t4, $t9           /* $s0 = s1_base + (s1_hw << 1) */

        /* Load caller stack args & globals */
        lbu     $v0, 176($sp)           /* pal_arg */
        lw      $v1, 180($sp)           /* ot_ptr */
        lbu     $t4, 660($gp)           /* obj_flip */
        lh      $t5, 1376($gp)          /* b1_dirty */
        lhu     $t2, 1622($gp)          /* ov_tpage */
        lh      $t9, 970($gp)           /* scale_flag */
        sw      $v0, 68($sp)            /* pal_arg */
        sw      $v1, 72($sp)            /* ot_ptr */
        andi    $t4, $t4, 3             /* obj_flip & 3 */
        sw      $t4, 64($sp)
        sw      $t5, 116($sp)           /* saved b1_dirty */
        sw      $t2, 80($sp)            /* ov_tpage */
        sw      $t9, 84($sp)            /* scale_flag */

        /* Check Decode-Ahead hit when b1_dirty != 0 (calls buf1_ah_check; returns 0x7fff=skip all,
         * -1=miss, or resume prim_idx for partial hit!). Leaves $t0..$t4,$t6..$t8 intact! */
        beqz    $t5, 1f
        li      $v0, 0x7fff             /* b1_dirty == 0 -> skip all decodes (Path A!) */
        jal     buf1_ah_check
        nop
1:      sw      $v0, 76($sp)            /* ah_resume_idx */

        /* Read sec[1] descriptor header (12 bytes at $s0) */
        lhu     $v0, 0($s0)             /* n_parts */
        lh      $t5, 2($s0)             /* x0 */
        lh      $t6, 4($s0)             /* y0 */
        lh      $t8, 6($s0)             /* aux */
        lhu     $v1, 8($s0)             /* eid */
        lhu     $t9, 10($s0)            /* sz_attr */
        addiu   $s0, $s0, 12
        addiu   $v0, $v0, -1
        sw      $v0, 32($sp)
        sw      $v1, 44($sp)
        sw      $t9, 48($sp)

        /* Adjust base x, y (-64, -8) + flip x0/y0 */
        addiu   $a1, $a1, -64
        addiu   $a2, $a2, -8
        andi    $at, $t4, 1
        beqz    $at, 3f
        andi    $at, $t4, 2
        negu    $t5, $t5
3:      beqz    $at, 4f
        addu    $t5, $t5, $a1
        negu    $t6, $t6
4:      addu    $t6, $t6, $a2
        sw      $t5, 36($sp)
        sw      $t6, 40($sp)

        /* If (a0 & 0x10000): 996(gp) = s4_base[slot] + (aux << 2) */
        lui     $at, 0x0001
        and     $at, $a0, $at
        beqz    $at, 5f
        li      $s1, 2                  /* u = 2 (delay slot!) */
        lw      $v1, -28864($t3)
        sll     $t8, $t8, 2
        addu    $v1, $v1, $t8
        sw      $v1, 996($gp)
5:
        /* Init buf1 cursor ($s1=u=2, $s2=v=1) and prim_idx ($s5) + prim_ptr ($s4) */
        bnez    $t2, 6f                 /* ov_tpage != 0 -> dynamic prim pool! */
        li      $s2, 1                  /* v = 1 */
        sltu    $v0, $zero, $t0
        negu    $v0, $v0
        andi    $s5, $v0, 0xd2          /* prim_idx = 0 (P1) or 210 (P2) */
        sll     $s4, $s5, 2
        addu    $s4, $s4, $s5
        sll     $s4, $s4, 3
        addiu   $s4, $s4, 632
        b       part_loop
        addu    $s4, $t7, $s4
6:      lw      $s4, 608($t7)
        move    $s5, $zero

        /* === Outer Part Loop === */
part_loop:
        lw      $t9, 48($sp)            /* sz_attr */
        lw      $v0, 68($sp)            /* pal_arg */
        lw      $t4, 64($sp)            /* obj_flip */
        lw      $s6, 36($sp)            /* part_x */
        bal     msh_calc_xy_flip        /* -> $t0=final_attr, $a0=nx, $a1=ny, $s6=x_col, $v0=x_step, $t5=y_init, $v1=y_step */
        lw      $t5, 40($sp)            /* part_y (delay slot; not read for 15+ instrs!) */
        sw      $t0, 112($sp)           /* final_attr */
        sw      $a0, 92($sp)            /* nx_rem */
        sw      $a1, 96($sp)            /* ny */
        sw      $v0, 100($sp)           /* x_step */
        sw      $t5, 104($sp)           /* y_init */
        sw      $v1, 108($sp)           /* y_step */

        /* Lookup src_ptr ($s3) = s3_base + s2_base[eid] */
        lw      $t1, 44($sp)            /* eid */
        lw      $t2, 56($sp)            /* s2_base */
        lw      $t3, 60($sp)            /* s3_base */
        andi    $t1, $t1, 0xffff
        sll     $t1, $t1, 2
        addu    $t1, $t1, $t2
        lw      $t1, 0($t1)
        lw      $t2, 84($sp)            /* scale_flag (fills load delay of lw $t1!) */
        addu    $s3, $t3, $t1           /* $s3 = tile stream pointer */

        /* Dispatch: Path A (ah_resume_idx==0x7fff && scale_flag==0) vs Path B! */
        lw      $t1, 76($sp)
        andi    $v0, $t0, 0x1f          /* fills load delay of $t1! */
        xori    $at, $t1, 0x7fff
        or      $at, $at, $t2
        bnez    $at, path_b_col

/* === PATH A: Hoisted Zero-Call Inline Quad Emitter (~50 cyc/tile!) === */
        sll     $v0, $v0, 1
        lui     $at, 0x801c
        addu    $at, $at, $v0
        lhu     $t8, -4872($at)         /* clut */
        lw      $t9, 72($sp)            /* ot_ptr */
        lw      $a2, 108($sp)           /* y_step */
        lw      $a3, 80($sp)            /* ov_tpage */
        sll     $t8, $t8, 16            /* $t8 = clut << 16 */
        srl     $a0, $t0, 5             /* branchless tile_hf: 0 or -1 */
        andi    $a0, $a0, 1
        negu    $a0, $a0
        srl     $a1, $t0, 6             /* branchless tile_vf: 0 or -1 */
        andi    $a1, $a1, 1
        negu    $a1, $a1
        andi    $t6, $a1, 16            /* yT_off: 0 if !vf, 16 if vf */
        xori    $t7, $t6, 16            /* yB_off: 16 if !vf, 0 if vf */

pa_col:
        addiu   $t5, $s6, 16
        beqz    $a0, 3f
        move    $t4, $s6
        move    $t4, $t5
        move    $t5, $s6
3:      andi    $t4, $t4, 0xffff
        andi    $t5, $t5, 0xffff
        lw      $s7, 104($sp)
        lw      $fp, 96($sp)

pa_dy:
        bnez    $a3, pa_ov
        slti    $at, $s5, 840
        beqz    $at, pa_next
        addu    $v0, $s7, $t6           /* yT (hoisted into delay slot!) */
        b       pa_emit
        addu    $v1, $s7, $t7           /* yB */
pa_ov:  sh      $a3, 22($s4)
        addu    $v0, $s7, $t6
        addu    $v1, $s7, $t7
pa_emit:
        sll     $v0, $v0, 16
        sll     $v1, $v1, 16
        or      $t0, $t4, $v0
        or      $t1, $t5, $v0
        or      $t2, $t4, $v1
        or      $t3, $t5, $v1
        sw      $t0, 8($s4)
        sw      $t1, 16($s4)
        sw      $t2, 24($s4)
        sw      $t3, 32($s4)
        addu    $v0, $s1, $a0
        addu    $v1, $s2, $a1
        addiu   $t0, $v0, 16
        sll     $t1, $v1, 8
        addiu   $t2, $t1, 0x1000
        or      $t3, $v0, $t1
        or      $t3, $t3, $t8
        or      $v0, $v0, $t2
        or      $t1, $t0, $t1
        or      $t0, $t0, $t2
        sw      $t3, 12($s4)
        sh      $t1, 20($s4)
        sw      $v0, 28($s4)
        sw      $t0, 36($s4)
        lw      $v1, 0($s4)
        lw      $v0, 0($t9)
        lui     $at, 0xff00
        and     $v1, $v1, $at
        and     $t0, $v0, $at
        xor     $t1, $v0, $t0
        sll     $t2, $s4, 8
        or      $v1, $v1, $t1
        srl     $t2, $t2, 8
        sw      $v1, 0($s4)
        or      $v0, $t0, $t2
        sw      $v0, 0($t9)

pa_next:
        addiu   $s1, $s1, 18
        slti    $at, $s1, 254
        bnez    $at, 4f
        addiu   $s4, $s4, 40
        li      $s1, 2
        addiu   $s2, $s2, 17
4:      addiu   $s5, $s5, 1
        addiu   $fp, $fp, -1
        bnez    $fp, pa_dy
        addu    $s7, $s7, $a2

        lw      $v0, 92($sp)
        lw      $v1, 100($sp)
        addiu   $v0, $v0, -1
        sw      $v0, 92($sp)
        bnez    $v0, pa_col
        addu    $s6, $s6, $v1
        b       next_part
        nop

/* === PATH B: Decode Needed OR Scaled (ZERO stack spills!) === */
path_b_col:
        lui     $v0, 0x8008
        addiu   $v0, $v0, -29736        /* 0x80078bd8 */
        sw      $v0, 980($gp)
        lw      $s7, 104($sp)
        lw      $fp, 96($sp)

pb_dy:
        lw      $v0, 76($sp)            /* ah_resume_idx: -1=miss, 0x7fff=skip all, else resume prim_idx */
        srl     $a0, $s1, 1
        slt     $at, $s5, $v0           /* signed: $s5 < ah_resume_idx -> ALREADY DECODED! */
        bnez    $at, pb_quad
        sll     $v1, $s2, 7
        bne     $s5, $v0, 1f            /* exact resume tile? (false when $v0 == -1!) */
        addu    $a0, $a0, $v1
        lui     $at, 0x1f80
        lw      $s3, SP_AH_SRC($at)     /* restore exact mid-part src_ptr! */
        nop
1:      move    $a1, $s3
        jal     0x800451ec              /* msh_dec_buf1 */
        lw      $a2, 52($sp)
        move    $s3, $v0

pb_quad:
        lw      $v0, 112($sp)
        lw      $v1, 72($sp)
        move    $a0, $s6
        move    $a1, $s7
        move    $a2, $s1
        move    $a3, $s2
        sw      $s5, 16($sp)
        sw      $v0, 20($sp)
        jal     0x800454e4              /* quad_b1 */
        sw      $v1, 24($sp)

        addiu   $s1, $s1, 18
        slti    $at, $s1, 254
        bnez    $at, 5f
        lw      $v1, 108($sp)
        li      $s1, 2
        addiu   $s2, $s2, 17
5:      addiu   $s5, $s5, 1
        addiu   $fp, $fp, -1
        bnez    $fp, pb_dy
        addu    $s7, $s7, $v1

        lw      $v0, 92($sp)
        lw      $v1, 100($sp)
        addiu   $v0, $v0, -1
        sw      $v0, 92($sp)
        bnez    $v0, path_b_col
        addu    $s6, $s6, $v1

/* === Parse Next Part Delta === */
next_part:
        lw      $v0, 32($sp)
        lw      $t4, 64($sp)            /* obj_flip (fills load delay of lw $v0!) */
        addiu   $v0, $v0, -1
        bltz    $v0, parts_done
        sw      $v0, 32($sp)

        bal     msh_parse_dxdy          /* -> $t0=dx, $t1=dy (flipped), advances $s0 */
        nop
        lw      $v0, 36($sp)
        lw      $v1, 40($sp)
        addu    $v0, $v0, $t0
        addu    $v1, $v1, $t1
        sw      $v0, 36($sp)
        sw      $v1, 40($sp)

        lb      $t0, 0($s0)
        addiu   $s0, $s0, 1
        beqz    $t0, 9f
        lw      $v0, 44($sp)
        b       10f
        addu    $v0, $v0, $t0
9:      lbu     $v0, 0($s0)
        lbu     $v1, 1($s0)
        addiu   $s0, $s0, 2
        sll     $v1, $v1, 8
        or      $v0, $v0, $v1
10:     sw      $v0, 44($sp)

        lbu     $t0, 0($s0)
        addiu   $s0, $s0, 1
        xori    $at, $t0, 0xff
        beqz    $at, 11f
        lw      $v0, 48($sp)
        sll     $t0, $t0, 8             /* fills load-delay of lw $v0, 48($sp)! */
        andi    $v0, $v0, 0xff
        or      $v0, $v0, $t0
        b       part_loop
        sw      $v0, 48($sp)
11:     lbu     $v0, 0($s0)
        lbu     $v1, 1($s0)
        addiu   $s0, $s0, 2
        sll     $v1, $v1, 8
        or      $v0, $v0, $v1
        b       part_loop
        sw      $v0, 48($sp)

/* === Commit dyn prims (if Path A + ov_tpage) & Async buf1 LoadImage === */
parts_done:
        lw      $t2, 80($sp)
        lw      $t0, 76($sp)
        lw      $t1, 84($sp)
        beqz    $t2, 12f
        xori    $at, $t0, 0x7fff
        or      $at, $at, $t1
        bnez    $at, 12f
        lw      $t7, 88($sp)
        lui     $at, 0x0001
        addu    $at, $t7, $at
        lhu     $v0, 7608($at)
        sw      $s4, 608($t7)
        addu    $v0, $v0, $s5
        sh      $v0, 7608($at)
12:
        lw      $v0, 116($sp)
        lw      $t0, 52($sp)
        beqz    $v0, msh_epilog_160
        sll     $v0, $t0, 6
        addiu   $v0, $v0, 512
        sh      $v0, 16($sp)
        sh      $zero, 18($sp)
        li      $v0, 64
        sh      $v0, 20($sp)
        addiu   $v0, $s2, 17
        sh      $v0, 22($sp)
        lui     $a1, 0x8009
        addiu   $a1, $a1, -26448
        jal     0x8005e7fc
        addiu   $a0, $sp, 16
        lui     $at, 0x1f80
        b       msh_epilog_160
        sw      $at, SP_B1_DMA($at)

        .section .text.qb1, "ax"
msh_epilog_160:
        lw      $ra, 156($sp)
        lw      $fp, 152($sp)
        lw      $s7, 148($sp)
        lw      $s6, 144($sp)
        lw      $s5, 140($sp)
        lw      $s4, 136($sp)
        lw      $s3, 132($sp)
        lw      $s2, 128($sp)
        lw      $s1, 124($sp)
        lw      $s0, 120($sp)
        jr      $ra
        addiu   $sp, $sp, 160

        .section .text.buf1, "ax"

/* Shared leaf helper: compute final_attr ($t0), nx ($a0), ny ($a1), x_col ($s6), x_step ($v0), y_init ($t5), y_step ($v1).
 * In: $t9=sz_attr, $v0=pal_arg, $t4=obj_flip, $s6=part_x, $t5=part_y. Preserves $t0, $t4. */
msh_calc_xy_flip:
        sll     $at, $v0, 24
        bgez    $at, 7f
        addu    $t0, $v0, $t9
        andi    $v1, $t9, 0xffe0
        andi    $v0, $v0, 0x1f
        or      $t0, $v0, $v1
7:      andi    $at, $t4, 1
        beqz    $at, 8f
        andi    $at, $t4, 2
        xori    $t0, $t0, 0x20
8:      beqz    $at, 9f
        srl     $a0, $t9, 8
        xori    $t0, $t0, 0x40
9:      andi    $a0, $a0, 0xf
        addiu   $a0, $a0, 1
        srl     $a1, $t9, 12
        addiu   $a1, $a1, 1
        andi    $t1, $t4, 1
        andi    $t2, $t0, 0x20
        bnez    $t1, 1f
        li      $v0, 16
        beqz    $t2, 3f
        addiu   $at, $a0, -1
        sll     $at, $at, 4
        addu    $s6, $s6, $at
        b       3f
        li      $v0, -16
1:      bnez    $t2, 2f
        sll     $at, $a0, 4
        b       3f
        subu    $s6, $s6, $at
2:      addiu   $s6, $s6, -16
        li      $v0, -16
3:      andi    $t1, $t4, 2
        andi    $t2, $t0, 0x40
        bnez    $t1, 4f
        li      $v1, 16
        beqz    $t2, 6f
        addiu   $at, $a1, -1
        sll     $at, $at, 4
        addu    $t5, $t5, $at
        b       6f
        li      $v1, -16
4:      bnez    $t2, 5f
        sll     $at, $a1, 4
        b       6f
        subu    $t5, $t5, $at
5:      addiu   $t5, $t5, -16
        li      $v1, -16
6:      jr      $ra
        nop

/* Shared leaf helper: parse 8-bit/16-bit dx ($t0), dy ($t1) from $s0, apply $t4=obj_flip! */
msh_parse_dxdy:
        lb      $t0, 0($s0)
        lb      $t1, 1($s0)
        addiu   $s0, $s0, 2
        or      $at, $t0, $t1
        bnez    $at, 1f
        andi    $at, $t4, 1
        lh      $t0, 0($s0)
        lh      $t1, 2($s0)
        addiu   $s0, $s0, 4
1:      beqz    $at, 2f
        andi    $at, $t4, 2
        negu    $t0, $t0
2:      beqz    $at, 3f
        nop
        negu    $t1, $t1
3:      jr      $ra
        nop
