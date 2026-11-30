/* ex_ach.h: Universal PS1 EX Options + Built-in Achievements + Hidden Chars runtime. */
#pragma once
#include "psx_osd.h"

/* Standard PS1 controller bitmask (active HIGH, matching PsyQ PadRead / raw inverted) */
#define PAD_SELECT 0x0001u
#define PAD_START  0x0008u
#define PAD_UP     0x0010u
#define PAD_RIGHT  0x0020u
#define PAD_DOWN   0x0040u
#define PAD_LEFT   0x0080u
#define PAD_L2     0x0100u
#define PAD_R2     0x0200u
#define PAD_L1     0x0400u
#define PAD_R1     0x0800u
#define PAD_TRI    0x1000u
#define PAD_CIR    0x2000u
#define PAD_CROSS  0x4000u
#define PAD_SQ     0x8000u

/* Option IDs shared between native menus and in-battle quick overlay */
#define EX_OPT_ARCADE_FRAMES 0u  /* 1 = ON (default), 0 = OFF (stock PS1 frames) */
#define EX_OPT_HIDDEN        1u  /* 1 = ON (default), 0 = OFF */
#define EX_OPT_INFSUPER      2u  /* 0 = OFF (default), 1 = ON (suspends achievements) */
#define EX_OPT_POPUPS        3u  /* 1 = ON (default), 0 = OFF */
#define EX_OPT_FPS           4u  /* 0 = OFF (default), 1 = ON */

typedef struct {
    const char *title;
    const char *desc;
    uint8_t     pts;
} ach_def_t;

/* Per-game port contract */
extern const char      port_game_title[];
extern const char      port_card_file[];
extern const ach_def_t port_achs[];
extern const uint8_t   port_ach_count;

/* Per-game hooks implemented in port.c */
void     port_orig_putdispenv(psx_dispenv_t *env);
uint16_t port_read_pad(void);
uint32_t port_vblank_count(void);
void     port_tick(uint8_t hidden_on, uint8_t inf_super_on, uint8_t ach_enabled, uint8_t arcade_frames_on);
uint8_t  port_native_menu_active(void);
#ifdef EX_NATIVE_OSD
/* Zero-stall native OT font draw (no DrawSync, no GP0 PIO!) */
void     port_draw_text_px(int px, int py, uint8_t col, const char *s);
#else
void     port_orig_drawsync(int mode);
uint8_t  port_wants_osd(void);
void     port_draw_osd(int dw, int dh);
#endif

/* Shared option / achievement state helpers */
uint8_t  ex_ach_get_opt(uint8_t id);
void     ex_ach_toggle_opt(uint8_t id);
uint8_t  ex_ach_is_unlocked(uint8_t idx);
void     ex_ach_totals(uint32_t *out_cnt, uint32_t *out_pts, uint32_t *out_max_pts);

/* Called by port_tick() when an achievement condition is met */
void     ex_ach_unlock(uint8_t idx);
/* Open EX Options (mode=1) or Achievements (mode=2) overlay */
void     ex_ach_open(uint8_t mode);
/* Returns non-zero while EX Options or Achievements overlay is open */
uint8_t  ex_ach_is_open(void);
/* Main PutDispEnv hook entry point */
void     ex_ach_putdispenv(psx_dispenv_t *env);
#ifdef EX_NATIVE_OSD
/* Called from game's native font OT flush hook (right before DrawOTag) */
void     ex_ach_draw_native(void);
#endif
