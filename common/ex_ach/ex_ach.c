/* ex_ach.c: Universal PS1 EX Options + Built-in Achievements runtime & lightweight popup engine.
 * Controls:
 *   L2 + R2 (or SELECT + L2): toggle in-battle EX OPTIONS quick menu anytime
 *   UP / DOWN: move cursor
 *   LEFT / RIGHT / X: toggle option
 *   TRIANGLE / L2+R2: close overlay
 */
#include "ex_ach.h"

#define POP_FRAMES 210u        /* 3.5 seconds at 60 FPS */
#define MAX_ACHS   40u
#define POP_QSIZE  8u

/* Persistent option state (zero-initialized in BSS; initialized on first frame) */
static uint8_t  g_init;
static uint8_t  g_opts[5];     /* 0:arcade_frames, 1:hidden, 2:infsuper, 3:popups, 4:fps */

/* Overlay UI state: 0 = closed, 1 = EX OPTIONS, 2 = ACHIEVEMENTS */
static uint8_t  g_ui_mode;
static uint8_t  g_ex_sel;
static uint16_t g_pad_prev;
static uint8_t  g_rep_cnt;

/* Achievements unlock bitmask + popup queue */
static uint8_t  g_ach_bits[(MAX_ACHS + 7u) / 8u];
static uint8_t  g_pop_q[POP_QSIZE];
static uint8_t  g_pop_head, g_pop_tail;
static uint8_t  g_pop_active;
static uint8_t  g_pop_idx;
static uint16_t g_pop_timer;

/* Real hardware VSync FPS meter state */
static uint32_t g_last_vb;
static uint16_t g_fps_frames;
static uint8_t  g_fps_val;

uint8_t ex_ach_get_opt(uint8_t id) {
    return (id < 5u) ? g_opts[id] : 0u;
}

void ex_ach_toggle_opt(uint8_t id) {
    if (id < 5u) g_opts[id] ^= 1u;
}

uint8_t ex_ach_is_unlocked(uint8_t i) {
    if (i >= MAX_ACHS) return 0u;
    return (uint8_t)((g_ach_bits[i >> 3] >> (i & 7u)) & 1u);
}

void ex_ach_unlock(uint8_t idx) {
    if (idx >= port_ach_count || idx >= MAX_ACHS) return;
    if (ex_ach_is_unlocked(idx)) return;
    g_ach_bits[idx >> 3] |= (uint8_t)(1u << (idx & 7u));
    if (g_opts[EX_OPT_POPUPS]) {
        uint8_t next = (uint8_t)((g_pop_tail + 1u) % POP_QSIZE);
        if (next != g_pop_head) {
            g_pop_q[g_pop_tail] = idx;
            g_pop_tail = next;
        }
    }
}

void ex_ach_open(uint8_t mode) {
    g_ui_mode = mode;
    g_pad_prev = 0xFFFFu;
    if (mode == 1u) g_ex_sel = 0u;
}

uint8_t ex_ach_is_open(void) {
    return g_ui_mode;
}

static char *str_cat(char *dst, const char *src) {
    while (*src) *dst++ = *src++;
    *dst = 0;
    return dst;
}

static int str_len(const char *s) {
    int n = 0;
    while (s[n]) n++;
    return n;
}

void ex_ach_totals(uint32_t *out_cnt, uint32_t *out_pts, uint32_t *out_max_pts) {
    uint32_t c = 0, p = 0, mp = 0;
    for (uint8_t i = 0; i < port_ach_count; i++) {
        mp += port_achs[i].pts;
        if (ex_ach_is_unlocked(i)) {
            c++;
            p += port_achs[i].pts;
        }
    }
    *out_cnt = c;
    *out_pts = p;
    *out_max_pts = mp;
}

static void handle_ui_input(uint16_t pad, uint16_t nw) {
    if (port_native_menu_active()) {
        g_ui_mode = 0u;
        return;
    }
    /* L2 + R2 (or SELECT + L2) toggles quick EX OPTIONS mid-game */
    int combo_now  = ((pad & (PAD_L2 | PAD_R2)) == (PAD_L2 | PAD_R2)) ||
                     ((pad & (PAD_SELECT | PAD_L2)) == (PAD_SELECT | PAD_L2));
    int combo_prev = ((g_pad_prev & (PAD_L2 | PAD_R2)) == (PAD_L2 | PAD_R2)) ||
                     ((g_pad_prev & (PAD_SELECT | PAD_L2)) == (PAD_SELECT | PAD_L2));
    if (combo_now && !combo_prev) {
        g_ui_mode = g_ui_mode ? 0u : 1u;
        return;
    }
    if (g_ui_mode == 0u) return;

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
        const uint8_t max_row = 5u;
        if (act & PAD_UP)   g_ex_sel = (g_ex_sel == 0u) ? max_row : (uint8_t)(g_ex_sel - 1u);
        if (act & PAD_DOWN) g_ex_sel = (g_ex_sel >= max_row) ? 0u : (uint8_t)(g_ex_sel + 1u);
        if (nw & PAD_TRI) { g_ui_mode = 0u; return; }
        if (nw & (PAD_LEFT | PAD_RIGHT | PAD_CROSS | PAD_CIR)) {
            if (g_ex_sel < 5u) g_opts[g_ex_sel] ^= 1u;
            else g_ui_mode = 0u;
        }
    }
}

#ifdef EX_NATIVE_OSD
/* Zero-stall native OT font rendering (called right before DrawOTag: 0 DrawSync, 0 GP0 PIO!) */
void ex_ach_draw_native(void) {
    /* Fast idle early-out: 3 byte checks (~8 CPU cycles) when nothing to draw! */
    if (!g_ui_mode && !g_pop_active && !g_opts[EX_OPT_FPS]) return;

    if (g_ui_mode == 1u) {
        static const char *const labels[6] = {
            "ARCADE FRAMES",
            "HIDDEN CHARS",
            "INFINITE SUPER",
            "ACH POPUPS",
            "FPS METER",
            "CLOSE MENU"
        };
        port_draw_text_px(136, 48, 0u, "EX OPTIONS");
        for (uint8_t i = 0u; i < 6u; i++) {
            int py = 68 + (int)i * 14;
            uint8_t lc = (g_ex_sel == i) ? 2u : 0u;
            port_draw_text_px(88, py, lc, labels[i]);
            if (i < 5u) {
                uint8_t v = g_opts[i];
                port_draw_text_px(232, py, v ? 0u : 3u, "ON");
                port_draw_text_px(264, py, v ? 3u : 0u, "OFF");
            }
        }
        port_draw_text_px(96, 162, 5u, "X:TOGGLE  TRI:CLOSE");
        return;
    }

    /* XvSF / MVC-style lightweight 2-line centered native popup (NO box, NO DrawSync!) */
    if (g_pop_active && g_opts[EX_OPT_POPUPS]) {
        static const char head[] = "ACHIEVEMENT UNLOCKED";
        char buf[44], *p;
        p = str_cat(buf, port_achs[g_pop_idx].title);
        p = str_cat(p, " (");
        p = osd_u32(p, port_achs[g_pop_idx].pts);
        str_cat(p, ")");
        /* Centered on 384px screen: px = 192 - 4 * len (below timer & lifebars) */
        port_draw_text_px(192 - 4 * 20, 52, 4u, head);             /* Bright Gold (CLUT 4) */
        port_draw_text_px(192 - 4 * str_len(buf), 63, 0u, buf);    /* Crisp White/Cream (CLUT 0) */
    }

    /* Optional real-VSync FPS meter (bottom-right, native emerald green font) */
    if (g_opts[EX_OPT_FPS]) {
        char buf[12], *p;
        p = osd_u32(buf, g_fps_val);
        str_cat(p, " FPS");
        port_draw_text_px(320, 210, 8u, buf);
    }
}
#endif

void ex_ach_putdispenv(psx_dispenv_t *env) {
    if (!g_init) {
        g_init = 1u;
        g_opts[EX_OPT_ARCADE_FRAMES] = 1u; /* Restored CPS2 arcade frames ON by default */
        g_opts[EX_OPT_HIDDEN]        = 1u; /* Dr. Doom & Thanos unlocked on Character Select by default */
        g_opts[EX_OPT_INFSUPER]      = 0u;
        g_opts[EX_OPT_POPUPS]        = 1u;
        g_opts[EX_OPT_FPS]           = 0u;
        g_last_vb = port_vblank_count();
        g_fps_val = 60u;
    }

    /* True hardware VSync FPS measurement (reads real 60Hz VSync counter 0x800773B4) */
    g_fps_frames++;
    uint32_t vb = port_vblank_count();
    uint32_t dv = vb - g_last_vb;
    if (dv >= 60u) {
        uint32_t fps = (g_fps_frames * 60u + (dv >> 1)) / dv;
        g_fps_val = (fps > 60u) ? 60u : (uint8_t)fps;
        g_fps_frames = 0u;
        g_last_vb = vb;
    }

    /* Advance achievement popup queue once per displayed frame */
    if (g_pop_active) {
        if (--g_pop_timer == 0u) g_pop_active = 0u;
    }
    if (!g_pop_active && g_pop_head != g_pop_tail) {
        g_pop_idx = g_pop_q[g_pop_head];
        g_pop_head = (uint8_t)((g_pop_head + 1u) % POP_QSIZE);
        if (g_opts[EX_OPT_POPUPS]) {
            g_pop_active = 1u;
            g_pop_timer = POP_FRAMES;
        }
    }

    uint16_t pad = port_read_pad();
    uint16_t nw  = (uint16_t)(pad & ~g_pad_prev);
    handle_ui_input(pad, nw);
    g_pad_prev = pad;

    port_tick(
        g_opts[EX_OPT_HIDDEN],
        g_opts[EX_OPT_INFSUPER],
        (uint8_t)(g_opts[EX_OPT_INFSUPER] == 0u),
        g_opts[EX_OPT_ARCADE_FRAMES]
    );

    /* ZERO DrawSync(0) and ZERO GP0 PIO here — call stock PutDispEnv immediately! */
    port_orig_putdispenv(env);
}
