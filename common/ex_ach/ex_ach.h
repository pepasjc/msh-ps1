/* ex_ach.h: Universal PS1 EX Options + Built-in Achievements + Memory Card runtime. */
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

#ifdef EX_COMPACT_ACHS
extern const uint8_t   port_ach_pts5[];
extern const uint8_t   port_ach_text[];
extern const uint8_t   port_ach_dict[];
uint8_t  ex_ach_pts(uint8_t i);
#else
typedef struct {
    const char *title;
    const char *desc;
    uint8_t     pts;
} ach_def_t;
extern const char      port_game_title[];
extern const char      port_card_file[];
extern const ach_def_t port_achs[];
#endif
extern const uint8_t   port_ach_count;

/* Per-game hooks implemented in port.c */
void     port_orig_putdispenv(psx_dispenv_t *env);
uint16_t port_read_pad(void);
uint32_t port_vblank_count(void);
void     port_tick(uint8_t hidden_on, uint8_t inf_super_on, uint8_t arcade_frames_on);
uint8_t  port_native_menu_active(void);
#ifdef EX_NATIVE_OSD
/* Zero-stall native OT font draw (no DrawSync, no GP0 PIO!) */
void     port_draw_text_px(int px, int py, uint8_t col, const char *s);
#else
void     port_orig_drawsync(int mode);
uint8_t  port_wants_osd(void);
void     port_draw_osd(int dw, int dh);
#endif

#ifdef EX_MEMCARD
/* Dedicated PS1 Memory Card slot saving (Vs-games architecture) */
extern const char     port_card_title[];      /* uppercase ASCII expanded to Shift-JIS */
extern const uint8_t  port_card_icon_2bpp[64];
extern const uint16_t port_card_pal4[4];
uint8_t  port_card_mode(void);                /* 0=unsafe, 1=safe for _card_write, 2=idle (main menu/ach) */
uint8_t  ex_mc_state(void);                   /* 0=init, 1=saved, 2=no card, 3=card full */
const char *ex_mc_text(void);
#endif

/* Shared string & state helpers */
char    *ex_str_cat(char *dst, const char *src);
void     ex_zero(void *dst, uint32_t n);
uint8_t  ex_ach_get_opt(uint8_t id);
void     ex_ach_toggle_opt(uint8_t id);
uint8_t  ex_ach_is_unlocked(uint8_t idx);
void     ex_ach_totals(uint32_t *out_cnt, uint32_t *out_pts);
#ifdef EX_COMPACT_ACHS
char    *ex_ach_unpack(char *dst, uint8_t idx, uint8_t is_desc);
#endif

/* Called by port_tick() when an achievement condition is met */
void     ex_ach_unlock(uint8_t idx);
#ifndef EX_NATIVE_ACH
void     ex_ach_open(uint8_t mode);
uint8_t  ex_ach_is_open(void);
#endif
/* Main PutDispEnv hook entry point */
void     ex_ach_putdispenv(psx_dispenv_t *env);
#ifdef EX_NATIVE_OSD
/* Called from game's native font OT flush hook (right before DrawOTag) */
void     ex_ach_draw_native(void);
#endif
