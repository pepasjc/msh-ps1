/* Marvel Super Heroes (PS1, MSH.EXE) 2-Page Persistent buf0 VFX Cache Flush + Guard (PSIO-safe msh_ex).
 *
 * - msh_buf0_flush_fast: replaces 0x80015a84 (buf0_flush).
 *   Supports BOTH VRAM Page 10 (x=640, y<256) AND VRAM Page 11 (x=704, y>=257) persistently
 *   (up to 364 unique VFX tiles cached across frames!), uploading ONLY newly decoded rows!
 *   Cache hit frames perform ZERO tile decodes, ZERO DrawSync, and ZERO LoadImage DMA!
 * - sprites_b0_guard: replaces 0x8001a208 calls, checks persistent buf0 sentinel + s3[0..1] + combat state.
 */
        .set    noreorder
        .set    noat

        .globl  msh_buf0_flush_fast
        .globl  sprites_b0_guard
        .globl  bios_firstfile
        .globl  bios_card_write
        .globl  psx_flush_cache
        .globl  ex_zero

#define SP_B0_MAGIC  0x038c     /* 0x42305031 ('B0P1') when persistent buf0 active */
#define SP_B0_X      0x0390     /* saved 1188(gp) */
#define SP_B0_Y      0x0394     /* saved 1190(gp) */
#define SP_B0_S3_0   0x0398     /* saved *(u32*)0x80078e08 */
#define SP_B0_S3_1   0x039c     /* saved *(u32*)0x80078e0c */
#define SP_B1_DMA    0x03a0     /* 0x1f800000 when async buf1 DMA is in-flight */

        .section .text.msh_buf0_flush_fast, "ax"
msh_buf0_flush_fast:
        addiu   $sp, $sp, -40
        sw      $ra, 32($sp)
        lui     $t6, 0x1f80
        sw      $zero, SP_B1_DMA($t6)   /* 0x80015a14 DrawSync(0) completed any pending buf1 DMA */
        lh      $t1, 1190($gp)          /* cur_y (1..511) */
        lh      $t0, 1188($gp)          /* cur_x */
        lh      $t2, 322($gp)           /* p11 flag (0 = Page 10, -1 = Page 11) */
        lw      $v0, SP_B0_MAGIC($t6)
        lui     $t7, 0x4230
        ori     $t7, $t7, 0x5031        /* 'B0P1' */
        bne     $v0, $t7, b0_fresh
        li      $t4, 2
        lw      $t5, SP_B0_Y($t6)
        lw      $t4, SP_B0_X($t6)
        slt     $at, $t1, $t5
        bnez    $at, b0_fresh
        nop
        bne     $t1, $t5, b0_have_prev
        slt     $at, $t0, $t4
        beqz    $at, b0_have_prev
        nop
b0_fresh:
        li      $t4, 2
        li      $t5, 1
b0_have_prev:
        /* 100% CACHE HIT on either Page 10 or Page 11 -> ZERO DrawSync, ZERO LoadImage! */
        bne     $t1, $t5, b0_dirty
        li      $v0, 64
        beq     $t0, $t4, b0_to_keep
        nop
b0_dirty:
        sh      $v0, 20($sp)            /* rect.w = 64 */
        bnez    $t2, b0_p11
        li      $v0, 640
        /* Page 10 dirty strip: [prev_y .. min(256, cur_y + 17)) -> VRAM (640, prev_y) */
        addiu   $t3, $t1, 17
        b       b0_calc_h
        sh      $v0, 16($sp)            /* rect.x = 640 */

b0_p11:
        /* Page 11 dirty strip -> VRAM (704, y0):
         * If prev_y < 257 (crossed Page 10->11 this frame): y0 = 0
         * Else (already on Page 11): y0 = prev_y - 256 */
        li      $v0, 704
        sh      $v0, 16($sp)            /* rect.x = 704 */
        slti    $at, $t5, 257
        bnez    $at, 1f
        addiu   $t3, $t1, -239          /* end_y = cur_y - 256 + 17 */
        b       b0_calc_h
        addiu   $t5, $t5, -256          /* y0 = prev_y - 256 */
1:      move    $t5, $zero              /* y0 = 0 */

b0_calc_h:
        slti    $at, $t3, 257
        bnez    $at, 2f
        nop
        li      $t3, 256
2:      subu    $t3, $t3, $t5           /* h = end_y - y0 */
        blez    $t3, b0_to_keep
        sh      $t5, 18($sp)            /* rect.y = y0 */
        sh      $t3, 22($sp)            /* rect.h = h */
        sw      $t5, 28($sp)
        jal     0x8005e538              /* DrawSync(0) */
        move    $a0, $zero
        lw      $t5, 28($sp)
        lui     $a1, 0x8008
        sll     $t5, $t5, 7             /* y0 * 128 B/row */
        addiu   $a1, $a1, 6320          /* 0x800818b0 */
        addu    $a1, $a1, $t5
        jal     0x8005e7fc              /* LoadImage(&rect, buf0 + y0*128) */
        addiu   $a0, $sp, 16
b0_to_keep:
        j       0x800477b0              /* msh_buf0_flush_keep() */
        nop

        .section .text.sprites_b0_guard, "ax"
sprites_b0_guard:
        lui     $t6, 0x1f80
        lw      $v0, SP_B0_MAGIC($t6)
        lui     $t7, 0x4230
        ori     $v1, $t7, 0x5031        /* 'B0P1' */
        bne     $v0, $v1, 2f
        ori     $v1, $t7, 0x4f4b        /* 'B0OK' */
        lui     $t3, 0x8008
        lw      $v0, 6320($t3)          /* *(u32*)0x800818b0 */
        lw      $t4, -29176($t3)        /* s3[0] */
        bne     $v0, $v1, 1f
        lw      $t5, SP_B0_S3_0($t6)
        lw      $t0, -29172($t3)        /* s3[1] */
        bne     $t4, $t5, 1f
        lw      $t1, SP_B0_S3_1($t6)
        lui     $t2, 0x8009
        bne     $t0, $t1, 1f
        lhu     $v0, 0x32b4($t2)        /* gstate */
        lbu     $v1, 0x1a88($t2)        /* round_phase */
        li      $at, 8
        bne     $v0, $at, 1f
        nop
        beq     $v1, $at, 2f
        nop
1:      sw      $zero, SP_B0_MAGIC($t6)
        addiu   $sp, $sp, -16
        sw      $ra, 12($sp)
        jal     0x80047860
        nop
        lw      $ra, 12($sp)
        addiu   $sp, $sp, 16
2:      j       0x8001a208
        nop

/* Minimal PS1 BIOS B-table / A-table stubs (open/read/write/close reuse MSH.EXE 0x80061d90..dc0) */
        .section .text.bios_firstfile, "ax"
        .p2align 2
bios_firstfile:
        addiu   $t2, $zero, 0xB0
        jr      $t2
        addiu   $t1, $zero, 0x42

        .section .text.bios_card_write, "ax"
        .p2align 2
bios_card_write:
        addiu   $t2, $zero, 0xB0
        jr      $t2
        addiu   $t1, $zero, 0x4E

        .section .text.psx_flush_cache, "ax"
        .p2align 2
psx_flush_cache:
        addiu   $t2, $zero, 0xA0
        jr      $t2
        addiu   $t1, $zero, 0x44

        .section .text.ex_zero, "ax"
        .p2align 2
ex_zero:
        addiu   $t2, $zero, 0xA0
        jr      $t2
        addiu   $t1, $zero, 0x28        /* BIOS A0:28 = bzero(dst, len) */
