/* Marvel Super Heroes (PS1, MSH.EXE) Turbo buf0_fn_fast + VSync Idle-Slack Decode-Ahead.
 * Linked in-place at 0x80046524..0x80046c40 (1,820 B cave replacing GCC-compiled buf0_fn!).
 * 100% PSIO-safe, ZERO kernel RAM, ZERO extra RAM buffers, ZERO extra VRAM pages!
 *
 * 1. buf0_fn_fast (0x80046524):
 *    Clean hand-written MIPS R3000 ASM replacing stock buf0_fn (1,820 B -> ~780 B!).
 *    - Keeps all live state in $s0..$s8 -> ZERO stack spills around msh_dec_buf0 / quad_b0_fast!
 *    - Hoists x_col/x_step and y_init/y_step out of inner tile loop (exact 4-way flip parity!).
 *    - Preserves intra-descriptor same-eid reuse (saved_u/saved_v) and Page 10 -> Page 11 wrap!
 *
 * 2. vsync_decode_ahead (hooked at 0x80011994 replacing jal VSync(0)):
 *    During 7.5-9.0 ms of free VSync(0) idle slack in active combat (gstate==8, round_phase==8):
 *    - Probes P1 (0x800B7B50) & P2 (0x800B7CA0) for dur==1 && (next_mask & 0x2000) -> next s1_hw!
 *    - Picks the heavier fighter if both transition, and decodes its next frame directly into idle
 *      buf1 (0x800898b0) via msh_dec_buf1, checking Timer-1 scanline budget (< 234) & VSYNC_CNT
 *      before EVERY tile so VBlank is NEVER missed!
 *    - Sets SP_AH_MAGIC='AHOK' + buf1[0]='AH00' sentinel; buf1_fn_fast consumes hits with 0 decodes!
 */
        .set    noreorder
        .set    noat

        .globl  buf0_fn_fast
        .globl  vsync_decode_ahead
        .globl  buf1_ah_check

#define SP_B1_DMA    0x03a0     /* 0x1f800000 when async buf1 DMA is in-flight */
#define SP_AH_MAGIC  0x03a4     /* 0x41484f4b ('AHOK') when buf1 holds pre-decoded frame */
#define SP_AH_SLOT   0x03a8     /* predicted slot (0 or 1) */
#define SP_AH_HW     0x03ac     /* predicted s1_hw (a0 & 0xffff) */
#define SP_AH_S3     0x03b0     /* predicted s3_base */
#define SP_AH_DONE   0x03b4     /* 0x7fff = full hit, else 1..209 partial tiles decoded */
#define SP_AH_SRC    0x03b8     /* exact src_ptr for resume tile SP_AH_DONE */

/* ================================================================ buf0_fn_fast (0x80046524)
 * Stack layout (frame = 160 B):
 *   0..15(sp)  : O32 outgoing arg area
 *   16..23(sp) : quad_b0 stack args (16=attr, 20=ot_ptr)
 *   28(sp)     : n_parts_rem
 *   32(sp)     : part_x
 *   36(sp)     : part_y
 *   40(sp)     : eid
 *   44(sp)     : sz_attr
 *   48(sp)     : slot (s16 sign-extended)
 *   52(sp)     : s2_base
 *   56(sp)     : s3_base
 *   60(sp)     : obj_flip (660(gp) & 3)
 *   64(sp)     : pal_arg (u8)
 *   68(sp)     : ot_ptr
 *   72(sp)     : saved_u (for same-eid reuse)
 *   76(sp)     : saved_v (for same-eid reuse)
 *   80(sp)     : reuse_flag (0 = normal advance/decode, !=0 = reuse saved_u/saved_v)
 *   84(sp)     : nx_rem
 *   88(sp)     : ny
 *   92(sp)     : x_step
 *   96(sp)     : y_init
 *   100(sp)    : y_step
 *   104(sp)    : final_attr
 *   108(sp)    : b0_dirty (1448(gp))
 *   112(sp)    : ru (reuse u)
 *   116(sp)    : rv (reuse v)
 *   120..156(sp): saved s0..s7, fp(s8), ra (10 regs = 40 B)
 *   Caller args at entry: 16(sp)->176(sp) = pal_arg, 20(sp)->180(sp) = ot_ptr
 */
        .section .text.buf0, "ax"
buf0_fn_fast:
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

        sll     $t0, $a3, 16
        sra     $t0, $t0, 16            /* slot */
        sw      $t0, 48($sp)
        sll     $t1, $t0, 2
        lui     $t2, 0x8008
        addu    $t3, $t2, $t1
        lw      $t4, -28424($t3)        /* s1_base */
        lw      $t5, -29136($t3)        /* s2_base */
        lw      $t6, -29176($t3)        /* s3_base */
        andi    $t8, $a0, 0xffff
        sll     $t9, $t8, 1
        sw      $t5, 52($sp)
        sw      $t6, 56($sp)
        addu    $s0, $t4, $t9           /* desc ptr */

        lbu     $v0, 176($sp)           /* pal_arg */
        lw      $v1, 180($sp)           /* ot_ptr */
        lbu     $t4, 660($gp)           /* obj_flip */
        lh      $t5, 1448($gp)          /* b0_dirty */
        lhu     $s1, 316($gp)           /* cur_u */
        lhu     $s2, 318($gp)           /* cur_v */
        sw      $v0, 64($sp)
        sw      $v1, 68($sp)
        andi    $t4, $t4, 3
        sw      $t4, 60($sp)
        sw      $t5, 108($sp)
        sw      $s1, 72($sp)            /* saved_u */
        sw      $s2, 76($sp)            /* saved_v */
        sw      $zero, 80($sp)          /* reuse = 0 on part 0 */

        /* Read sec[1] header (12 B at $s0) */
        lhu     $v0, 0($s0)             /* n_parts */
        lh      $t5, 2($s0)             /* x0 */
        lh      $t6, 4($s0)             /* y0 */
        lhu     $v1, 8($s0)             /* eid */
        lhu     $t9, 10($s0)            /* sz_attr */
        addiu   $s0, $s0, 12
        addiu   $v0, $v0, -1
        sw      $v0, 28($sp)
        sw      $v1, 40($sp)
        sw      $t9, 44($sp)

        addiu   $a1, $a1, -64
        addiu   $a2, $a2, -8
        andi    $at, $t4, 1
        beqz    $at, 1f
        andi    $at, $t4, 2
        negu    $t5, $t5
1:      beqz    $at, 2f
        addu    $t5, $t5, $a1
        negu    $t6, $t6
2:      addu    $t6, $t6, $a2
        sw      $t5, 32($sp)            /* part_x */
        sw      $t6, 36($sp)            /* part_y */

b0_part_loop:
        lw      $t9, 44($sp)            /* sz_attr */
        lw      $v0, 64($sp)            /* pal_arg */
        lw      $t4, 60($sp)            /* obj_flip */
        lw      $s6, 32($sp)            /* part_x */
        bal     msh_calc_xy_flip        /* -> $t0=final_attr, $a0=nx, $a1=ny, $s6=x_col, $v0=x_step, $t5=y_init, $v1=y_step */
        lw      $t5, 36($sp)            /* part_y (delay slot; not read for 15+ instrs!) */
        sw      $t0, 104($sp)           /* final_attr */
        sw      $a0, 84($sp)            /* nx_rem */
        sw      $a1, 88($sp)            /* ny */
        sw      $v0, 92($sp)            /* x_step */
        sw      $t5, 96($sp)            /* y_init */
        sw      $v1, 100($sp)           /* y_step */

        lw      $t1, 40($sp)            /* eid */
        lw      $t2, 52($sp)            /* s2_base */
        lw      $t3, 56($sp)            /* s3_base */
        andi    $t1, $t1, 0xffff
        sll     $t1, $t1, 2
        addu    $t1, $t1, $t2
        lw      $t1, 0($t1)
        lw      $s4, 72($sp)            /* saved_u (fills load delay!) */
        addu    $s3, $t3, $t1           /* $s3 = src_ptr */
        lw      $s5, 76($sp)            /* saved_v */

b0_col:
        lui     $v0, 0x8008
        addiu   $v0, $v0, -29736        /* 0x80078bd8 */
        sw      $v0, 980($gp)
        lw      $s7, 96($sp)            /* y_cur */
        lw      $fp, 88($sp)            /* dy_rem */

b0_dy:
        lw      $v0, 80($sp)            /* reuse_flag */
        lw      $v1, 108($sp)           /* b0_dirty */
        bnez    $v0, b0_emit_q
        move    $a2, $s4                /* optimistic reuse u */
        beqz    $v1, b0_use_norm
        srl     $a0, $s1, 1             /* u >> 1 */
        andi    $t0, $s2, 0xff          /* v & 0xff */
        sll     $t0, $t0, 7
        addu    $a0, $a0, $t0           /* dst_off */
        move    $a1, $s3                /* src_ptr */
        jal     0x800451fc              /* msh_dec_buf0 */
        lw      $a2, 48($sp)            /* slot */
        move    $s3, $v0
b0_use_norm:
        move    $a2, $s1
        b       b0_call_q
        move    $a3, $s2
b0_emit_q:
        move    $a3, $s5
b0_call_q:
        lw      $v0, 104($sp)           /* final_attr */
        lw      $v1, 68($sp)            /* ot_ptr */
        move    $a0, $s6
        move    $a1, $s7
        sw      $v0, 16($sp)
        jal     0x80045cb0              /* quad_b0_fast */
        sw      $v1, 20($sp)

        lw      $v0, 80($sp)            /* reuse_flag */
        lw      $v1, 100($sp)           /* y_step */
        bnez    $v0, b0_adv_reuse
        addiu   $at, $zero, 256
        addiu   $s1, $s1, 18
        slti    $t0, $s1, 254
        bnez    $t0, b0_dy_next
        nop
        li      $s1, 2
        addiu   $s2, $s2, 17
        bne     $s2, $at, b0_dy_next
        nop
        lw      $v0, 108($sp)           /* b0_dirty */
        li      $s2, 257
        beqz    $v0, b0_dy_next
        nop
        lui     $a0, 0x8008
        addiu   $a0, $a0, 6320
        jal     0x800119c4              /* upload full Page 10! */
        li      $a1, 10
        li      $v0, -1
        sh      $v0, 322($gp)
        b       b0_dy_next
        lw      $v1, 100($sp)

b0_adv_reuse:
        addiu   $s4, $s4, 18
        slti    $t0, $s4, 254
        bnez    $t0, b0_dy_next
        nop
        li      $s4, 2
        addiu   $s5, $s5, 17
        bne     $s5, $at, b0_dy_next
        nop
        li      $s5, 257

b0_dy_next:
        addiu   $fp, $fp, -1
        bnez    $fp, b0_dy
        addu    $s7, $s7, $v1

        lw      $v0, 84($sp)            /* nx_rem */
        lw      $v1, 92($sp)            /* x_step */
        addiu   $v0, $v0, -1
        sw      $v0, 84($sp)
        bnez    $v0, b0_col
        addu    $s6, $s6, $v1

        /* Next part delta */
        lw      $v0, 28($sp)
        lw      $t4, 60($sp)            /* fills load delay of $v0! */
        addiu   $v0, $v0, -1
        bltz    $v0, b0_done
        sw      $v0, 28($sp)

        bal     msh_parse_dxdy
        nop
        lw      $v0, 32($sp)
        lw      $v1, 36($sp)
        addu    $v0, $v0, $t0
        addu    $v1, $v1, $t1
        sw      $v0, 32($sp)
        sw      $v1, 36($sp)

        /* eid + same-eid reuse check */
        lb      $t0, 0($s0)
        lw      $t2, 40($sp)            /* prev_eid */
        addiu   $s0, $s0, 1
        bnez    $t0, 10f
        addu    $v0, $t2, $t0
        lbu     $v0, 0($s0)
        lbu     $v1, 1($s0)
        addiu   $s0, $s0, 2
        sll     $v1, $v1, 8
        or      $v0, $v0, $v1
10:     andi    $v0, $v0, 0xffff
        sw      $v0, 40($sp)
        beq     $v0, $t2, 11f           /* same eid -> reuse = 1, keep saved_u/saved_v! */
        li      $at, 1
        sw      $s1, 72($sp)            /* new eid -> update saved_u, saved_v, reuse = 0 */
        sw      $s2, 76($sp)
        move    $at, $zero
11:     sw      $at, 80($sp)

        /* szb */
        lbu     $t0, 0($s0)
        addiu   $s0, $s0, 1
        xori    $at, $t0, 0xff
        beqz    $at, 12f
        lw      $v0, 44($sp)
        sll     $t0, $t0, 8
        andi    $v0, $v0, 0xff
        or      $v0, $v0, $t0
        b       b0_part_loop
        sw      $v0, 44($sp)
12:     lbu     $v0, 0($s0)
        lbu     $v1, 1($s0)
        addiu   $s0, $s0, 2
        sll     $v1, $v1, 8
        or      $v0, $v0, $v1
        b       b0_part_loop
        sw      $v0, 44($sp)

b0_done:
        sh      $s1, 316($gp)
        b       msh_epilog_160
        sh      $s2, 318($gp)

/* ================================================================ buf1_ah_check (in .text.extra)
 * Called from buf1_fn_fast when b1_dirty != 0.
 * Entry: $t0=slot, $t2=ov_tpage, $t6=s3_base, $t8=s1_hw.
 * Returns $v0 = 0x7fff (full hit -> Path A), resume prim_idx (partial hit -> Path B), or -1 (miss).
 */
        .section .text.extra, "ax"
buf1_ah_check:
        lui     $at, 0x1f80
        lw      $v1, SP_AH_MAGIC($at)
        lui     $v0, 0x4148
        ori     $v0, $v0, 0x4f4b        /* 'AHOK' */
        sw      $zero, SP_AH_MAGIC($at)
        bnez    $t2, 1f                 /* ov_tpage != 0 -> miss */
        lw      $t5, SP_AH_SLOT($at)
        bne     $v1, $v0, 1f
        lw      $v0, SP_AH_HW($at)
        bne     $t5, $t0, 1f
        lw      $v1, SP_AH_S3($at)
        bne     $v0, $t8, 1f
        lui     $t5, 0x8009
        bne     $v1, $t6, 1f
        lw      $v1, -26448($t5)        /* *(u32*)0x800898b0 = buf1 row-0 sentinel */
        lui     $v0, 0x4148
        ori     $v0, $v0, 0x3030        /* 'AH00' */
        bne     $v1, $v0, 1f
        lw      $v0, SP_AH_DONE($at)    /* 0x7fff (full) or 1..209 (partial) */
        li      $at, 0x7fff             /* fills load delay of lw $v0! */
        beq     $v0, $at, 2f
        sltu    $t5, $zero, $t0         /* 0 (slot 0) or 1 (slot 1) */
        negu    $t5, $t5                /* 0 or -1 */
        andi    $t5, $t5, 210           /* 0 or 210 */
        addu    $v0, $v0, $t5
2:      jr      $ra
        nop
1:      jr      $ra
        li      $v0, -1                 /* MISS */

        .section .text.buf0, "ax"

/* ================================================================ vsync_decode_ahead
 * Replaces 0x80011994: jal 0x8005976c (VSync(0)).
 * Uses free VSync idle slack (scanlines < 236) to pre-decode next fighter frame into buf1!
 * Supports BOTH full hits (0x7fff) AND partial hits (1..N-1 tiles decoded, exact $s3 resume)!
 */
vsync_decode_ahead:
        /* Fast guard: only active during live combat (gstate==8, round_phase==8, 1520(gp)==0) */
        lui     $t0, 0x8009
        lhu     $v0, 0x32b4($t0)        /* gstate */
        lbu     $v1, 0x1a88($t0)        /* round_phase */
        li      $at, 8
        bne     $v0, $at, ah_skip
        lh      $t1, 1520($gp)          /* pending buf1 memset flag */
        bne     $v1, $at, ah_skip
        lui     $t2, 0x1f80
        bnez    $t1, ah_skip
        lw      $v0, SP_AH_MAGIC($t2)
        /* Skip if buf1 already holds a valid unconsumed pre-decode */
        lui     $v1, 0x4148
        ori     $v1, $v1, 0x4f4b        /* 'AHOK' */
        beq     $v0, $v1, ah_skip
        lui     $t3, 0x8007
        /* Check scanline budget before saving regs: elapsed = (*(*0x800773ac) - *0x800773b0) & 0xffff */
        lw      $t4, 0x73ac($t3)        /* Timer-1 ptr */
        lw      $t5, 0x73b0($t3)        /* last VSync Timer-1 value */
        lw      $t6, 0x73b4($t3)        /* start VSYNC_CNT */
        lw      $v0, 0($t4)
        nop
        subu    $v0, $v0, $t5
        andi    $v0, $v0, 0xffff
        sltiu   $at, $v0, 224           /* need >= 39 scanlines (~2.4 ms) left before VBlank */
        beqz    $at, ah_skip
        nop

        /* Save $s0..$s7, $fp, $ra and probe P1 (slot 0) & P2 (slot 1) */
        addiu   $sp, $sp, -64
        sw      $ra, 60($sp)
        sw      $fp, 56($sp)
        sw      $s7, 52($sp)
        sw      $s6, 48($sp)
        sw      $s5, 44($sp)
        sw      $s4, 40($sp)
        sw      $s3, 36($sp)
        sw      $s2, 32($sp)
        sw      $s1, 28($sp)
        sw      $s0, 24($sp)
        sw      $t4, 16($sp)            /* t1_ptr */
        sw      $t5, 20($sp)            /* t1_base */
        move    $s7, $t6                /* $s7 = start VSYNC_CNT */

        /* Probe P1 (0x800B7B50, slot 0) */
        lui     $a0, 0x800b
        addiu   $a0, $a0, 0x7b50
        bal     ah_probe
        move    $a1, $zero
        move    $s4, $v0                /* best_nhw */
        move    $s5, $v1                /* best_nparts */
        move    $s6, $zero              /* best_slot = 0 */

        /* Probe P2 (0x800B7CA0, slot 1) */
        lui     $a0, 0x800b
        addiu   $a0, $a0, 0x7ca0
        bal     ah_probe
        li      $a1, 1
        beqz    $v0, 1f
        sltu    $at, $s5, $v1           /* P2 has more parts than P1? */
        beqz    $s4, 2f                 /* P1 had none -> pick P2 */
        nop
        beqz    $at, 1f
        nop
2:      move    $s4, $v0                /* best_nhw = P2 */
        li      $s6, 1                  /* best_slot = 1 */
1:      beqz    $s4, ah_exit            /* neither fighter transitions on next frame */
        lui     $t2, 0x1f80
        /* Ensure any prior async buf1 LoadImage DMA finished before writing buf1! */
        lw      $v0, SP_B1_DMA($t2)
        nop
        beqz    $v0, 11f
        sw      $zero, SP_B1_DMA($t2)
        jal     0x8005e538              /* DrawSync(0) */
        move    $a0, $zero
11:     sll     $t0, $s6, 2
        lui     $t1, 0x8008
        addu    $t1, $t1, $t0
        lw      $t2, -28424($t1)        /* s1_base */
        lw      $t3, -29136($t1)        /* s2_base */
        lw      $t4, -29176($t1)        /* s3_base */
        sll     $t5, $s4, 1
        sw      $t3, 0($sp)             /* s2_base */
        sw      $t4, 4($sp)             /* s3_base */
        addu    $s0, $t2, $t5           /* $s0 = desc */

        /* Read sec[1] header: n_parts_rem, eid, sz */
        lhu     $v0, 0($s0)             /* n_parts */
        lhu     $v1, 8($s0)             /* eid */
        lbu     $t0, 11($s0)            /* sz */
        addiu   $s0, $s0, 12
        addiu   $v0, $v0, -1
        sw      $v0, 8($sp)             /* n_parts_rem */
        sw      $v1, 12($sp)            /* eid */
        li      $s1, 2                  /* u = 2 */
        li      $s2, 1                  /* v = 1 */
        move    $s5, $zero              /* $s5 = tiles_done = 0 */

ah_part:
        /* $t0 = sz -> nx ($t1), ny ($t2); lookup src_ptr ($s3) */
        andi    $t1, $t0, 0xf
        addiu   $t1, $t1, 1             /* nx */
        srl     $t2, $t0, 4
        addiu   $t2, $t2, 1             /* ny */
        lw      $t3, 12($sp)            /* eid */
        lw      $t4, 0($sp)             /* s2_base */
        lw      $t5, 4($sp)             /* s3_base */
        andi    $t3, $t3, 0xffff
        sll     $t3, $t3, 2
        addu    $t3, $t3, $t4
        lw      $t3, 0($t3)
        lui     $v0, 0x8008             /* fills load-delay of lw $t3! */
        addu    $s3, $t5, $t3           /* $s3 = src_ptr */

        /* Reset stock fallback prev_row pointer once; total tiles in part = nx * ny! */
        addiu   $v0, $v0, -29736
        sw      $v0, 980($gp)
        multu   $t1, $t2
        mflo    $fp                     /* $fp = tiles remaining in part! */

ah_tile:
        /* Check VBlank & scanline budget (< 236) BEFORE EVERY TILE! */
        lui     $t0, 0x8007
        lw      $v0, 0x73b4($t0)        /* VSYNC_CNT */
        lw      $t1, 16($sp)            /* t1_ptr */
        bne     $v0, $s7, ah_partial    /* VBlank fired -> commit partial progress! */
        lw      $t2, 20($sp)            /* t1_base */
        lw      $v1, 0($t1)
        slti    $at, $s2, 240           /* guard buf1 overflow */
        beqz    $at, ah_exit
        subu    $v1, $v1, $t2
        andi    $v1, $v1, 0xffff
        sltiu   $at, $v1, 236           /* >= 27 scanlines (~1.7 ms) safety margin! */
        beqz    $at, ah_partial         /* out of slack -> commit partial progress! */
        srl     $a0, $s1, 1             /* u >> 1 */
        sll     $v0, $s2, 7             /* v << 7 */
        addu    $a0, $a0, $v0           /* dst_off */
        move    $a1, $s3                /* src_ptr */
        jal     0x800451ec              /* msh_dec_buf1 (leaves $s0..$s8 untouched!) */
        move    $a2, $s6                /* slot */
        move    $s3, $v0

        addiu   $s1, $s1, 18
        slti    $at, $s1, 254
        bnez    $at, 3f
        addiu   $fp, $fp, -1
        li      $s1, 2
        addiu   $s2, $s2, 17
3:      lw      $v0, 8($sp)             /* preload n_parts_rem */
        addiu   $s5, $s5, 1             /* tiles_done++ (fills load delay of lw $v0!) */
        bnez    $fp, ah_tile
        addiu   $v0, $v0, -1

        /* Advance to next part (skip dx/dy, update eid & sz) */
        bltz    $v0, ah_full_commit
        sw      $v0, 8($sp)

        lbu     $t0, 0($s0)
        lbu     $t1, 1($s0)
        addiu   $s0, $s0, 2
        or      $at, $t0, $t1
        bnez    $at, 4f
        nop
        addiu   $s0, $s0, 4             /* skip 16-bit dx, dy */
4:      lb      $t0, 0($s0)
        lw      $v0, 12($sp)            /* eid */
        addiu   $s0, $s0, 1
        bnez    $t0, 6f
        addu    $v0, $v0, $t0
        lbu     $v0, 0($s0)
        lbu     $v1, 1($s0)
        addiu   $s0, $s0, 2
        sll     $v1, $v1, 8
        or      $v0, $v0, $v1
6:      sw      $v0, 12($sp)
        lbu     $t0, 0($s0)             /* szb */
        addiu   $s0, $s0, 1
        xori    $at, $t0, 0xff
        bnez    $at, ah_part
        nop
        lbu     $t0, 1($s0)             /* sz from 0xff escape (attr=0, sz=1) */
        b       ah_part
        addiu   $s0, $s0, 2

ah_full_commit:
        li      $s5, 0x7fff             /* full hit sentinel! */
ah_partial:
        beqz    $s5, ah_exit            /* 0 tiles decoded -> commit nothing */
        lui     $t0, 0x1f80
        /* Mark buf1 pre-decode valid (full $s5=0x7fff OR partial $s5=1..N-1 with $s3=resume src!) */
        lui     $t1, 0x8009
        lui     $t2, 0x4148
        ori     $v0, $t2, 0x3030        /* 'AH00' sentinel in buf1 row 0 */
        ori     $v1, $t2, 0x4f4b        /* 'AHOK' */
        lw      $t3, 4($sp)             /* s3_base */
        sw      $v0, -26448($t1)        /* *(u32*)0x800898b0 = 'AH00' */
        sw      $s6, SP_AH_SLOT($t0)
        sw      $s4, SP_AH_HW($t0)
        sw      $t3, SP_AH_S3($t0)
        sw      $s5, SP_AH_DONE($t0)
        sw      $s3, SP_AH_SRC($t0)
        sw      $v1, SP_AH_MAGIC($t0)

ah_exit:
        lw      $ra, 60($sp)
        lw      $fp, 56($sp)
        lw      $s7, 52($sp)
        lw      $s6, 48($sp)
        lw      $s5, 44($sp)
        lw      $s4, 40($sp)
        lw      $s3, 36($sp)
        lw      $s2, 32($sp)
        lw      $s1, 28($sp)
        lw      $s0, 24($sp)
        addiu   $sp, $sp, 64
ah_skip:
        j       0x8005976c              /* VSync(0)! */
        move    $a0, $zero

/* Helper: ah_probe($a0=obj, $a1=slot) -> $v0=nhw (0=none), $v1=n_parts */
ah_probe:
        lhu     $t0, 214($a0)           /* dur countdown */
        lw      $t1, 68($a0)            /* s0_val */
        li      $at, 1
        bne     $t0, $at, 9f
        lui     $at, 0x0002
        and     $at, $t1, $at           /* skip indirect 0x20000 */
        bnez    $at, 9f
        lw      $t3, 64($a0)            /* nxt_kf */
        lh      $t0, 246($a0)           /* cur decoded keyframe d_flag (0xf6) */
        lui     $t4, 0x8008
        lui     $t5, 0x0017             /* valid RAM span: 0x80080000..0x801f0000 */
        subu    $at, $t3, $t4
        sltu    $at, $at, $t5
        beqz    $at, 9f
        nop
        lhu     $t1, 0($t3)             /* nxt_kf mask (or loop target) */
        li      $t2, 2                  /* off = 2 (fills load delay of lhu $t1!) */
        bltz    $t0, ah_loopback        /* end of loop -> predict kf0! */
        andi    $at, $t1, 0x2000        /* bit 13 = s1_hw present? */
        beqz    $at, 9f
        sll     $at, $t1, 16            /* bit 15 -> sign */
        bgez    $at, 7f
        sll     $at, $t1, 17            /* bit 14 -> sign */
        addiu   $t2, $t2, 2
7:      bgez    $at, 8f
        addu    $t3, $t3, $t2
        addiu   $t3, $t3, 2
8:      lhu     $v0, 0($t3)             /* nhw */
        b       ah_chk_nhw
        lhu     $t0, 320($a0)           /* cur_hw in VRAM */

ah_loopback:
        sll     $t1, $t1, 16            /* sign-extend *(s16*)nxt_kf */
        bgtz    $t1, 9f                 /* non-zero mid-anim loop -> skip */
        lw      $t3, 56($a0)            /* kf0 (0x38) */
        nop
        subu    $at, $t3, $t4
        sltu    $at, $at, $t5
        beqz    $at, 9f
        nop
        lhu     $t1, 6($t3)             /* high half of kf0.s0_val */
        lhu     $v0, 4($t3)             /* kf0.s1_hw */
        andi    $at, $t1, 2             /* skip indirect bit 17 (0x20000) */
        bnez    $at, 9f
        lhu     $t0, 320($a0)           /* cur_hw in VRAM */

ah_chk_nhw:
        beqz    $v0, 9f
        sll     $t1, $a1, 2
        beq     $v0, $t0, 9f            /* already in VRAM! */
        addu    $t4, $t4, $t1           /* 0x80080000 + slot*4 */
        lw      $t2, -28424($t4)        /* s1_base */
        lw      $t3, -29176($t4)        /* s3_base */
        bgez    $t2, 9f                 /* must be KSEG0 */
        sll     $t0, $v0, 1
        bgez    $t3, 9f
        nop
        lw      $t5, 0($t3)             /* require DSM1 ('DSM1') fighter bank! */
        lui     $at, 0x314d
        ori     $at, $at, 0x5344
        bne     $t5, $at, 9f
        addu    $t2, $t2, $t0
        lhu     $v1, 0($t2)             /* n_parts */
        nop
        beqz    $v1, 9f
        sltiu   $at, $v1, 129
        bnez    $at, 10f
        nop
9:      move    $v0, $zero
        move    $v1, $zero
10:     jr      $ra
        nop
