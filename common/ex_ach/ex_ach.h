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
void     port_orig_drawsync(int mode);
uint16_t port_read_pad(void);
uint32_t port_vblank_count(void);
void     port_tick(uint8_t hidden_on, uint8_t inf_super_on, uint8_t ach_enabled);

/* Called by port_tick() when an achievement condition is met */
void     ex_ach_unlock(uint8_t idx);
/* Open EX Options (mode=1) or Achievements (mode=2) directly from the game's Main Menu */
void     ex_ach_open(uint8_t mode);
/* Returns non-zero while EX Options or Achievements overlay is open */
uint8_t  ex_ach_is_open(void);
/* Main PutDispEnv hook entry point */
void     ex_ach_putdispenv(psx_dispenv_t *env);
