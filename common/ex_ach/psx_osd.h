/* psx_osd.h: Universal zero-VRAM-conflict PS1 GP0 overlay renderer (5x7 font + boxes).
 * Draws directly to GP0 FIFO on the framebuffer passed to PutDispEnv(DISPENV *env).
 */
#pragma once
typedef signed char        int8_t;
typedef unsigned char      uint8_t;
typedef signed short       int16_t;
typedef unsigned short     uint16_t;
typedef signed int         int32_t;
typedef unsigned int       uint32_t;

typedef struct {
    int16_t x, y, w, h;
} psx_rect_t;

typedef struct {
    psx_rect_t disp;
    psx_rect_t screen;
    uint8_t isinter, isrgb24, pad0, pad1;
} psx_dispenv_t;

/* Prepare GP0 drawing area & offset to match the buffer about to be displayed */
void osd_begin(const psx_dispenv_t *env);
/* Restore GP0 idle state */
void osd_end(void);

/* Filled rectangle: semi=1 uses semi-transparent 50% blend (GP0 0x62), semi=0 opaque (0x60) */
void osd_rect(int x, int y, int w, int h, uint32_t bgr24, int semi);
/* Dark semi-transparent window with 1px colored border */
void osd_box(int x, int y, int w, int h, uint32_t border_bgr);
/* 5x7 uppercase ASCII text with 1px dark drop shadow (6px horizontal advance) */
void osd_text(int x, int y, const char *s, uint32_t bgr24);
/* Format unsigned integer into buf, return end pointer */
char *osd_u32(char *dst, uint32_t v);
