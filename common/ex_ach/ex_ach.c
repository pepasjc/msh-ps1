/* ex_ach.c: Universal PS1 EX Options + Built-in Achievements overlay & popup engine.
 * Controls:
 *   L2 + R2 (or SELECT + L2): toggle EX OPTIONS overlay anytime
 *   UP / DOWN: move cursor
 *   LEFT / RIGHT / X: toggle option or open ACHIEVEMENTS viewer
 *   TRIANGLE / L2+R2: back / close overlay
 */
#include "ex_ach.h"

#define COL_WHITE  0xFFFFFFu
#define COL_YELLOW 0x40F0FFu   /* BGR: bright gold/yellow */
#define COL_CYAN   0xFFE860u   /* BGR: bright cyan */
#define COL_GREEN  0x60FF60u   /* BGR: bright green */
#define COL_GRAY   0x909090u
#define COL_BORDER 0xFFAA40u   /* BGR: crisp sky-blue border */
#define COL_GOLD   0x30D0FFu

#define POP_FRAMES 210u        /* 3.5 seconds at 60 FPS */
#define MAX_ACHS   40u
#define POP_QSIZE  8u

/* Persistent option state (zero-initialized in BSS; initialized on first frame) */
static uint8_t  g_init;
static uint8_t  g_opt_hidden;   /* 1 = ON (default), 0 = OFF */
static uint8_t  g_opt_infsuper; /* 0 = OFF (default), 1 = ON (suspends achievements) */
static uint8_t  g_opt_popups;   /* 1 = ON (default), 0 = OFF */
static uint8_t  g_opt_fps;      /* 0 = OFF (default), 1 = ON */

/* Overlay UI state: 0 = closed, 1 = EX OPTIONS, 2 = ACHIEVEMENTS */
static uint8_t  g_ui_mode;
static uint8_t  g_ach_return;
static uint8_t  g_ex_sel;
static uint8_t  g_ach_sel;
static uint8_t  g_ach_scroll;
static uint16_t g_pad_prev;
static uint8_t  g_rep_cnt;

/* Achievements unlock bitmask + popup queue */
static uint8_t  g_ach_bits[(MAX_ACHS + 7u) / 8u];
static uint8_t  g_pop_q[POP_QSIZE];
static uint8_t  g_pop_head, g_pop_tail;
static uint8_t  g_pop_active;
static uint8_t  g_pop_idx;
static uint16_t g_pop_timer;

/* FPS meter state */
static uint32_t g_last_vb;
static uint16_t g_fps_frames;
static uint8_t  g_fps_val;

static int ach_is_unlocked(uint8_t i) {
    return (g_ach_bits[i >> 3] >> (i & 7u)) & 1;
}

void ex_ach_unlock(uint8_t idx) {
    if (idx >= port_ach_count || idx >= MAX_ACHS) return;
    if (ach_is_unlocked(idx)) return;
    g_ach_bits[idx >> 3] |= (uint8_t)(1u << (idx & 7u));
    if (g_opt_popups) {
        uint8_t next = (uint8_t)((g_pop_tail + 1u) % POP_QSIZE);
        if (next != g_pop_head) {
            g_pop_q[g_pop_tail] = idx;
            g_pop_tail = next;
        }
    }
}

void ex_ach_open(uint8_t mode) {
    g_ui_mode = mode;
    g_pad_prev = 0xFFFFu; /* ignore held confirm button from game's Main Menu */
    if (mode == 1u) g_ex_sel = 0u;
    if (mode == 2u) { g_ach_sel = 0u; g_ach_scroll = 0u; g_ach_return = 0u; }
}

uint8_t ex_ach_is_open(void) {
    return g_ui_mode;
}

static char *str_cat(char *dst, const char *src) {
    while (*src) *dst++ = *src++;
    *dst = 0;
    return dst;
}

static void count_ach_totals(uint32_t *out_cnt, uint32_t *out_pts, uint32_t *out_max_pts) {
    uint32_t c = 0, p = 0, mp = 0;
    for (uint8_t i = 0; i < port_ach_count; i++) {
        mp += port_achs[i].pts;
        if (ach_is_unlocked(i)) {
            c++;
            p += port_achs[i].pts;
        }
    }
    *out_cnt = c;
    *out_pts = p;
    *out_max_pts = mp;
}

static void handle_ui_input(uint16_t pad, uint16_t nw) {
    /* L2 + R2 (or SELECT + L2) toggles EX OPTIONS */
    int combo_now  = ((pad & (PAD_L2 | PAD_R2)) == (PAD_L2 | PAD_R2)) ||
                     ((pad & (PAD_SELECT | PAD_L2)) == (PAD_SELECT | PAD_L2));
    int combo_prev = ((g_pad_prev & (PAD_L2 | PAD_R2)) == (PAD_L2 | PAD_R2)) ||
                     ((g_pad_prev & (PAD_SELECT | PAD_L2)) == (PAD_SELECT | PAD_L2));
    if (combo_now && !combo_prev) {
        g_ui_mode = g_ui_mode ? 0u : 1u;
        return;
    }
    if (g_ui_mode == 0u) return;

    /* Simple directional auto-repeat */
    uint16_t dir = pad & (PAD_UP | PAD_DOWN | PAD_LEFT | PAD_RIGHT);
    uint16_t act = nw;
    if (dir && !(nw & dir)) {
        if (++g_rep_cnt >= 16u) {
            g_rep_cnt = 11u;
            act |= dir;
        }
    } else {
        g_rep_cnt = 0u;
    }

    if (g_ui_mode == 1u) {
        /* EX OPTIONS menu: 6 rows (0..5) */
        if (act & PAD_UP)   g_ex_sel = (g_ex_sel == 0u) ? 5u : (uint8_t)(g_ex_sel - 1u);
        if (act & PAD_DOWN) g_ex_sel = (g_ex_sel >= 5u) ? 0u : (uint8_t)(g_ex_sel + 1u);
        if (nw & PAD_TRI) { g_ui_mode = 0u; return; }
        if (nw & (PAD_LEFT | PAD_RIGHT | PAD_CROSS | PAD_CIR)) {
            switch (g_ex_sel) {
                case 0: g_opt_hidden   ^= 1u; break;
                case 1: g_opt_infsuper ^= 1u; break;
                case 2: g_ach_return = 1u; g_ui_mode = 2u; break;
                case 3: g_opt_popups   ^= 1u; break;
                case 4: g_opt_fps      ^= 1u; break;
                case 5: g_ui_mode = 0u; break;
            }
        }
    } else if (g_ui_mode == 2u) {
        /* ACHIEVEMENTS viewer */
        if (nw & (PAD_TRI | PAD_CIR)) { g_ui_mode = g_ach_return; return; }
        if (port_ach_count == 0u) return;
        if (act & PAD_UP) {
            g_ach_sel = (g_ach_sel == 0u) ? (uint8_t)(port_ach_count - 1u) : (uint8_t)(g_ach_sel - 1u);
        }
        if (act & PAD_DOWN) {
            g_ach_sel = (uint8_t)((g_ach_sel + 1u) % port_ach_count);
        }
        if (act & PAD_LEFT) {
            g_ach_sel = (g_ach_sel >= 8u) ? (uint8_t)(g_ach_sel - 8u) : 0u;
        }
        if (act & PAD_RIGHT) {
            g_ach_sel = (uint8_t)(g_ach_sel + 8u);
            if (g_ach_sel >= port_ach_count) g_ach_sel = (uint8_t)(port_ach_count - 1u);
        }
        if (g_ach_sel < g_ach_scroll) g_ach_scroll = g_ach_sel;
        if (g_ach_sel >= g_ach_scroll + 8u) g_ach_scroll = (uint8_t)(g_ach_sel - 7u);
    }
}

static void draw_ex_options(int dw, int dh) {
    int bx = (dw - 264) / 2;
    int by = (dh - 132) / 2;
    if (bx < 8) bx = 8;
    if (by < 8) by = 8;
    osd_box(bx, by, 264, 132, COL_BORDER);

    char buf[48], *p;
    osd_text(bx + 10, by + 8, port_game_title, COL_GOLD);
    osd_text(bx + 186, by + 8, "EX OPTIONS", COL_CYAN);
    osd_rect(bx + 8, by + 19, 248, 1, COL_BORDER, 0);

    uint32_t cnt, pts, mpts;
    count_ach_totals(&cnt, &pts, &mpts);

    static const char *labels[6] = {
        "HIDDEN CHARACTERS",
        "INFINITE SUPER",
        "ACHIEVEMENTS",
        "ACH POPUPS",
        "FPS METER",
        "CLOSE MENU"
    };
    for (int i = 0; i < 6; i++) {
        int ry = by + 26 + i * 14;
        uint32_t lc = (g_ex_sel == (uint8_t)i) ? COL_YELLOW : COL_WHITE;
        if (g_ex_sel == (uint8_t)i) osd_text(bx + 8, ry, ">", COL_YELLOW);
        osd_text(bx + 18, ry, labels[i], lc);

        const char *val = 0;
        uint32_t vc = COL_GREEN;
        if (i == 0) { val = g_opt_hidden ? "ON" : "OFF"; vc = g_opt_hidden ? COL_GREEN : COL_GRAY; }
        else if (i == 1) { val = g_opt_infsuper ? "ON" : "OFF"; vc = g_opt_infsuper ? COL_YELLOW : COL_GRAY; }
        else if (i == 2) {
            p = osd_u32(buf, cnt); p = str_cat(p, "/"); p = osd_u32(p, port_ach_count);
            p = str_cat(p, " ("); p = osd_u32(p, pts); str_cat(p, "P)");
            val = buf; vc = COL_CYAN;
        }
        else if (i == 3) { val = g_opt_popups ? "ON" : "OFF"; vc = g_opt_popups ? COL_GREEN : COL_GRAY; }
        else if (i == 4) { val = g_opt_fps ? "ON" : "OFF"; vc = g_opt_fps ? COL_GREEN : COL_GRAY; }
        else { val = "[L2+R2]"; vc = COL_GRAY; }
        osd_text(bx + 150, ry, val, vc);
    }

    osd_rect(bx + 8, by + 112, 248, 1, COL_BORDER, 0);
    osd_text(bx + 10, by + 118, "X:TOGGLE  TRI:CLOSE  L2+R2", COL_GRAY);
}

static void draw_achievements(int dw, int dh) {
    int bx = (dw - 280) / 2;
    int by = (dh - 166) / 2;
    if (bx < 6) bx = 6;
    if (by < 6) by = 6;
    osd_box(bx, by, 280, 166, COL_GOLD);

    uint32_t cnt, pts, mpts;
    count_ach_totals(&cnt, &pts, &mpts);
    char buf[48], *p;
    p = str_cat(buf, "ACHIEVEMENTS ");
    p = osd_u32(p, cnt); p = str_cat(p, "/"); p = osd_u32(p, port_ach_count);
    p = str_cat(p, "  "); p = osd_u32(p, pts); p = str_cat(p, "/"); p = osd_u32(p, mpts); str_cat(p, " PTS");
    osd_text(bx + 8, by + 7, buf, COL_GOLD);
    osd_rect(bx + 6, by + 17, 268, 1, COL_GOLD, 0);

    for (uint8_t r = 0; r < 8u; r++) {
        uint8_t idx = (uint8_t)(g_ach_scroll + r);
        if (idx >= port_ach_count) break;
        int ry = by + 22 + r * 12;
        int unl = ach_is_unlocked(idx);
        int sel = (idx == g_ach_sel);
        if (sel) osd_text(bx + 6, ry, ">", COL_YELLOW);
        osd_text(bx + 14, ry, unl ? "+" : "-", unl ? COL_GREEN : COL_GRAY);
        osd_text(bx + 24, ry, port_achs[idx].title, sel ? COL_YELLOW : (unl ? COL_WHITE : COL_GRAY));
        p = osd_u32(buf, port_achs[idx].pts); str_cat(p, "P");
        osd_text(bx + 244, ry, buf, unl ? COL_GREEN : COL_GRAY);
    }

    osd_rect(bx + 6, by + 120, 268, 1, COL_GOLD, 0);
    if (g_ach_sel < port_ach_count) {
        int unl = ach_is_unlocked(g_ach_sel);
        osd_text(bx + 8, by + 125, port_achs[g_ach_sel].title, COL_CYAN);
        osd_text(bx + 216, by + 125, unl ? "UNLOCKED" : "LOCKED", unl ? COL_GREEN : COL_GRAY);
        osd_text(bx + 8, by + 137, port_achs[g_ach_sel].desc, COL_WHITE);
    }
    osd_text(bx + 8, by + 153, "U/D:MOVE  L/R:PAGE  TRI:BACK", COL_GRAY);
}

static void draw_popup(int dw) {
    if (!g_pop_active && g_pop_head != g_pop_tail) {
        g_pop_idx = g_pop_q[g_pop_head];
        g_pop_head = (uint8_t)((g_pop_head + 1u) % POP_QSIZE);
        g_pop_active = 1u;
        g_pop_timer = POP_FRAMES;
    }
    if (!g_pop_active) return;

    int bx = (dw - 220) / 2;
    if (bx < 8) bx = 8;
    osd_box(bx, 10, 220, 28, COL_GOLD);
    osd_text(bx + 8, 14, "ACHIEVEMENT UNLOCKED!", COL_GOLD);
    char buf[40], *p;
    p = str_cat(buf, port_achs[g_pop_idx].title);
    p = str_cat(p, " +");
    p = osd_u32(p, port_achs[g_pop_idx].pts);
    str_cat(p, "P");
    osd_text(bx + 8, 25, buf, COL_WHITE);

    if (--g_pop_timer == 0u) g_pop_active = 0u;
}

static void draw_fps(int dw) {
    char buf[16], *p;
    p = osd_u32(buf, g_fps_val);
    str_cat(p, " FPS");
    osd_box(dw - 64, 6, 48, 13, COL_CYAN);
    osd_text(dw - 59, 9, buf, COL_GREEN);
}

void ex_ach_putdispenv(psx_dispenv_t *env) {
    if (!g_init) {
        g_init = 1u;
        g_opt_hidden = 1u;   /* Hidden characters unlocked by default! */
        g_opt_infsuper = 0u;
        g_opt_popups = 1u;
        g_opt_fps = 0u;
        g_last_vb = port_vblank_count();
        g_fps_val = 60u;
    }

    /* Update FPS counter every ~60 vblanks */
    g_fps_frames++;
    uint32_t vb = port_vblank_count();
    if ((vb - g_last_vb) >= 60u) {
        g_fps_val = (g_fps_frames > 60u) ? 60u : (uint8_t)g_fps_frames;
        g_fps_frames = 0u;
        g_last_vb = vb;
    }

    /* Read controller & update EX/Ach UI */
    uint16_t pad = port_read_pad();
    uint16_t nw  = (uint16_t)(pad & ~g_pad_prev);
    handle_ui_input(pad, nw);
    g_pad_prev = pad;

    /* Run per-game unlock + infinite super + achievement evaluator */
    port_tick(g_opt_hidden, g_opt_infsuper, (uint8_t)(g_opt_infsuper == 0u));

    /* Draw OSD only when something needs to be rendered (zero GPU cost otherwise!) */
    int need_osd = (g_ui_mode != 0u) || g_pop_active || (g_pop_head != g_pop_tail) || g_opt_fps;
    if (need_osd && env) {
        port_orig_drawsync(0);
        osd_begin(env);
        int dw = (env->disp.w > 0) ? env->disp.w : 320;
        int dh = (env->disp.h > 0 && env->disp.h <= 224) ? env->disp.h : 224;

        if (g_ui_mode == 1u) {
            draw_ex_options(dw, dh);
        } else if (g_ui_mode == 2u) {
            draw_achievements(dw, dh);
        } else {
            if (g_opt_popups) draw_popup(dw);
            if (g_opt_fps) draw_fps(dw);
        }
        osd_end();
    }

    port_orig_putdispenv(env);
}
