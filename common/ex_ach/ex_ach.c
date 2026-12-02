/* ex_ach.c: Universal PS1 EX Options + Built-in Achievements + Dedicated Memory Card runtime. */
#include "ex_ach.h"

#define POP_FRAMES 210u        /* 3.5 seconds at 60 FPS */
#define MAX_ACHS   32u
#define NBYTES     4u
#define POP_QSIZE  4u

static struct {
    uint32_t last_vb;
    uint32_t ach_bits;
    uint16_t pop_timer;
    uint16_t fps_frames;
    uint8_t  init;
    uint8_t  opts[5];     /* 0:arcade_frames, 1:hidden, 2:infsuper, 3:popups, 4:fps */
    uint8_t  pop_q[POP_QSIZE];
    uint8_t  pop_head, pop_tail, pop_active, pop_idx, fps_val;
    uint8_t  mc_wait, mc_recheck, mc_idle_seen;
} g_st;

#define g_init       g_st.init
#define g_opts       g_st.opts
#define g_ach_bits   ((uint8_t *)&g_st.ach_bits)
#define g_pop_q      g_st.pop_q
#define g_pop_head   g_st.pop_head
#define g_pop_tail   g_st.pop_tail
#define g_pop_active g_st.pop_active
#define g_pop_idx    g_st.pop_idx
#define g_pop_timer  g_st.pop_timer
#define g_last_vb    g_st.last_vb
#define g_fps_frames g_st.fps_frames
#define g_fps_val    g_st.fps_val
#define mc_wait      g_st.mc_wait
#define mc_recheck   g_st.mc_recheck
#define mc_idle_seen g_st.mc_idle_seen

char *ex_str_cat(char *dst, const char *src) {
    while (*src) *dst++ = *src++;
    *dst = 0;
    return dst;
}

#ifdef EX_COMPACT_ACHS
static const uint8_t *nth_str(const uint8_t *p, uint32_t n) {
    while (n--) {
        while (*p++) ;
    }
    return p;
}

uint8_t ex_ach_pts(uint8_t i) {
    return (uint8_t)(((port_ach_pts5[i >> 1] >> ((i & 1u) << 2)) & 15u) * 5u);
}

char *ex_ach_unpack(char *dst, uint8_t idx, uint8_t is_desc) {
    const uint8_t *s = nth_str(port_ach_text, (uint32_t)idx * 2u + (is_desc ? 1u : 0u));
    for (; *s; s++) {
        if (*s >= 0x80u) {
            dst = ex_str_cat(dst, (const char *)nth_str(port_ach_dict, (uint32_t)(*s - 0x80u)));
        } else {
            *dst++ = (char)*s;
        }
    }
    *dst = 0;
    return dst;
}
#endif

#ifdef EX_MEMCARD
/* ================================================================ Dedicated PS1 Memory Card Slot */
#define MC_BLK_MAGIC 0x56484341u /* "ACHV" */
#define MC_BLK_OFF   0x200u      /* 5th sector (offset 512) of dedicated 1-block save */

typedef struct {
    uint32_t magic;
    uint16_t n;
    uint16_t version;
    uint8_t  bits[8];
    uint8_t  opts[5];
    uint8_t  opts_valid;
    uint8_t  pad[2];
    uint32_t sum;
} mc_block_t;

struct ps_dirent {
    char  name[20];
    int   attr;
    int   size;
    void *next;
    int   head;
    char  sys[4];
};

typedef struct {
    int16_t  port;       /* -1 unlocated, -2 no card/full, 0x00 slot 1, 0x10 slot 2 */
    int16_t  sector;     /* physical sector (d.head + 4) */
    int16_t  last_res;   /* last bios_card_write return value */
    uint8_t  state;      /* 0=init, 1=saved, 2=no card, 3=card full */
    uint8_t  loaded;
    uint8_t  pending;
    uint8_t  tries;
    uint8_t  pad[2];
} mc_dbg_t;

/* Exported for emulator diagnostics / unit verification */
mc_dbg_t g_mc_dbg;

/* Reuse MSH.EXE's existing BIOS B-table stubs (open/read/write/close); lseek/firstfile/card_write in asm */
#define BIOS_OPEN(n, m)     ((int (*)(const char *, int))0x80061D90u)((n), (m))
#define BIOS_READ(fd, b, n) ((int (*)(int, void *, int))0x80061DA0u)((fd), (b), (n))
#define BIOS_WRITE(fd, b,n) ((int (*)(int, const void *, int))0x80061DB0u)((fd), (b), (n))
#define BIOS_CLOSE(fd)      ((int (*)(int))0x80061DC0u)(fd)
void *bios_firstfile(const char *name, struct ps_dirent *d);
int   bios_card_write(int port, int sector, const void *buf);

static uint8_t  mc_sec[0x80] __attribute__((aligned(4)));

#define mc_zero ex_zero

static char g_mc_file[] = "bu00:BASLUS-00257ACH";

static char *mc_path(int slot) {
    g_mc_file[2] = slot ? '1' : '0';
    return g_mc_file;
}

static uint32_t mc_block_sum(const mc_block_t *b) {
    const uint8_t *p = (const uint8_t *)b;
    uint32_t s = 0x01234567u;
    for (uint32_t i = 0u; i < sizeof(*b) - 4u; i++) {
        s = ((s << 5) | (s >> 27)) + p[i];
    }
    return s;
}

static void mc_make_block(void *buf) {
    mc_block_t *b = (mc_block_t *)buf;
    mc_zero(buf, 0x80u);
    b->magic = MC_BLK_MAGIC;
    b->n = port_ach_count;
    b->version = 1u;
    *(uint32_t *)b->bits = *(const uint32_t *)g_ach_bits;
    for (uint32_t i = 0u; i < 5u; i++) b->opts[i] = g_opts[i];
    b->opts[EX_OPT_INFSUPER] = 0u; /* never persist cheat mode across boots */
    b->opts_valid = 1u;
    b->sum = mc_block_sum(b);
}

/* Locate our dedicated file on Slot 1 or Slot 2; validate filename & 64-sector block head. */
static void mc_locate(void) {
    struct ps_dirent d;
    g_mc_dbg.port = -1;
    for (int k = 0; k < 2; k++) {
        char *p = mc_path(k);
        mc_zero(&d, sizeof(d));
        bios_firstfile(p, &d);
        const char *fn = p + 5;
        int i = 0;
        while (fn[i] && d.name[i] == fn[i]) i++;
        if (fn[i] || d.name[i] || ((uint32_t)d.head - 64u) >= 960u || (d.head & 63)) continue;
        g_mc_dbg.port = (int16_t)(k ? 0x10 : 0x00);
        g_mc_dbg.sector = (int16_t)(d.head + (int)(MC_BLK_OFF / 0x80u));
        return;
    }
}

/* Create 1-block dedicated save file (SC header + Shift-JIS title + 16x16 4bpp trophy icon + ACHV block). */
__attribute__((noinline))
static void mc_create(void) {
    uint8_t buf[MC_BLK_OFF + 0x80u] __attribute__((aligned(4)));
    char *p = 0;
    int fd = -1;
    for (int k = 0; k < 2 && fd < 0; k++) {
        p = mc_path(k);
        fd = BIOS_OPEN(p, (1 << 16) | 0x200); /* create, 1 block (8 KB) */
    }
    if (fd < 0) return;
    BIOS_CLOSE(fd);

    mc_zero(buf, sizeof(buf));
    *(uint32_t *)buf = 0x01114353u; /* 'S','C', 0x11 (1 icon frame), 0x01 (1 block) */
    uint8_t *tp = buf + 4u;
    for (const char *s = port_card_title; *s; s++) {
        uint8_t c = (uint8_t)*s;
        *tp++ = (c == ' ') ? 0x81u : 0x82u;
        *tp++ = (c == ' ') ? 0x40u : (uint8_t)(c + 0x1Fu);
    }
    for (uint32_t i = 0u; i < 4u; i++) ((uint16_t *)(buf + 0x60u))[i] = port_card_pal4[i];
    uint8_t *ic = buf + 0x80u;
    for (uint32_t i = 0u; i < 64u; i++) {
        uint8_t b = port_card_icon_2bpp[i];
        *ic++ = (uint8_t)((b & 3u) | ((b & 0x0Cu) << 2));
        *ic++ = (uint8_t)(((b >> 4) & 3u) | ((b & 0xC0u) >> 2));
    }
    mc_make_block(buf + MC_BLK_OFF);

    fd = BIOS_OPEN(p, 2);
    if (fd >= 0) {
        BIOS_WRITE(fd, buf, (int)sizeof(buf));
        BIOS_CLOSE(fd);
    }
}

static void mc_status_update(void) {
    if (g_mc_dbg.port >= 0) { g_mc_dbg.state = 1u; return; }
    g_mc_dbg.state = 2u;
    for (int k = 0; k < 2; k++) {
        struct ps_dirent d;
        mc_zero(&d, sizeof(d));
        if (bios_firstfile(k ? "bu10:*" : "bu00:*", &d)) g_mc_dbg.state = 3u;
    }
    if (*(const uint32_t *)g_ach_bits) g_mc_dbg.pending = 1u;
}

static void mc_refresh(void) {
    mc_locate();
    if (g_mc_dbg.port < 0 && (g_mc_dbg.pending || port_native_menu_active() == 2u)) {
        mc_create();
        mc_locate();
    }
    mc_status_update();
    g_mc_dbg.tries = 0u;
}

__attribute__((noinline))
static void mc_load(void) {
    uint8_t buf[MC_BLK_OFF + 0x80u] __attribute__((aligned(4)));
    int found = 0, got_opts = 0;
    for (int k = 0; k < 2; k++) {
        int fd = BIOS_OPEN(mc_path(k), 1);
        if (fd < 0) continue;
        found++;
        if (BIOS_READ(fd, buf, (int)sizeof(buf)) == (int)sizeof(buf)) {
            const mc_block_t *b = (const mc_block_t *)(buf + MC_BLK_OFF);
            if (b->magic == MC_BLK_MAGIC && b->sum == mc_block_sum(b) &&
                b->n == port_ach_count && b->version == 1u) {
                *(uint32_t *)g_ach_bits |= *(const uint32_t *)b->bits;
                if (!got_opts && b->opts_valid == 1u) {
                    for (uint32_t i = 0u; i < 5u; i++) g_opts[i] = b->opts[i] & 1u;
                    g_opts[EX_OPT_INFSUPER] = 0u;
                    got_opts = 1;
                }
            }
        }
        BIOS_CLOSE(fd);
    }
    if (!found) mc_create();
    mc_locate();
    if (g_mc_dbg.port < 0) g_mc_dbg.port = -2;
    else if (found > 1) g_mc_dbg.pending = 1u; /* flush merged bits back to primary slot */
    mc_status_update();
    g_mc_dbg.loaded = 1u;
    g_mc_dbg.tries = 0u;
}

static void mc_card_tick(void) {
    uint8_t mode = port_card_mode();
    if (mode >= 2u) {
        if (!mc_idle_seen) {
            mc_idle_seen = 1u;
            if (!g_mc_dbg.loaded) mc_load();
            else mc_refresh();
        } else if (g_mc_dbg.loaded && ++mc_recheck >= 240u) {
            mc_recheck = 0u;
            mc_refresh();
        }
    } else {
        mc_idle_seen = 0u;
    }

    if (mc_wait) { mc_wait--; return; }
    if (!g_mc_dbg.pending || g_mc_dbg.port < 0 || g_mc_dbg.tries >= 3u || !mode) return;
    mc_make_block(mc_sec);
    g_mc_dbg.last_res = (int16_t)bios_card_write(g_mc_dbg.port, g_mc_dbg.sector, mc_sec);
    if (g_mc_dbg.last_res == 1) { g_mc_dbg.pending = 0u; mc_wait = 120u; }
    else { mc_wait = 60u; g_mc_dbg.tries++; }
}

uint8_t ex_mc_state(void) {
    return g_mc_dbg.state;
}

const char *ex_mc_text(void) {
    static char saved[] = "SAVED: MEMORY CARD 1";
    static const char *const err[2] = { "NO MEMORY CARD", "MEMORY CARD FULL" };
    if (g_mc_dbg.state == 1u) {
        saved[19] = g_mc_dbg.port ? '2' : '1';
        return saved;
    }
    return (g_mc_dbg.state >= 2u) ? err[g_mc_dbg.state - 2u] : "";
}
#endif /* EX_MEMCARD */

/* ================================================================ Options & Achievements API */

uint8_t ex_ach_get_opt(uint8_t id) {
    return g_opts[id];
}

void ex_ach_toggle_opt(uint8_t id) {
    g_opts[id] ^= 1u;
#ifdef EX_MEMCARD
    if (id != EX_OPT_INFSUPER) {
        g_mc_dbg.pending = 1u;
        g_mc_dbg.tries = 0u;
    }
#endif
}

uint8_t ex_ach_is_unlocked(uint8_t i) {
    return (uint8_t)((g_ach_bits[i >> 3] >> (i & 7u)) & 1u);
}

void ex_ach_unlock(uint8_t idx) {
    if (idx >= port_ach_count) return;
    uint8_t bit = (uint8_t)(1u << (idx & 7u));
    if (g_ach_bits[idx >> 3] & bit) return;
    g_ach_bits[idx >> 3] |= bit;
#ifdef EX_MEMCARD
    g_mc_dbg.pending = 1u;
    g_mc_dbg.tries = 0u;
#endif
    if (g_opts[EX_OPT_POPUPS]) {
        uint8_t next = (uint8_t)((g_pop_tail + 1u) % POP_QSIZE);
        if (next != g_pop_head) {
            g_pop_q[g_pop_tail] = idx;
            g_pop_tail = next;
        }
    }
}

#ifndef EX_NATIVE_ACH
void ex_ach_open(uint8_t mode) {
    g_ui_mode = mode;
    g_pad_prev = 0xFFFFu;
    if (mode == 1u) g_ex_sel = 0u;
}

uint8_t ex_ach_is_open(void) {
    return g_ui_mode;
}
#endif

void ex_ach_totals(uint32_t *out_cnt, uint32_t *out_pts) {
    uint32_t c = 0u, p = 0u;
    for (uint8_t i = 0u; i < port_ach_count; i++) {
        if (ex_ach_is_unlocked(i)) {
            c++;
#ifdef EX_COMPACT_ACHS
            p += ex_ach_pts(i);
#else
            p += port_achs[i].pts;
#endif
        }
    }
    *out_cnt = c;
    *out_pts = p;
}

#ifdef EX_NATIVE_OSD
/* Zero-stall native OT font rendering (called right before DrawOTag: 0 DrawSync, 0 GP0 PIO!) */
void ex_ach_draw_native(void) {
    if (!g_pop_active && !g_opts[EX_OPT_FPS]) return;

    if (g_pop_active) {
#ifdef EX_MEMCARD
        const char *head = (g_mc_dbg.state >= 2u) ? "UNLOCKED (NOT SAVED)" : "ACHIEVEMENT UNLOCKED";
#else
        const char *head = "ACHIEVEMENT UNLOCKED";
#endif
        char buf[44], *p;
#ifdef EX_COMPACT_ACHS
        p = ex_ach_unpack(buf, g_pop_idx, 0u);
        uint8_t pts = ex_ach_pts(g_pop_idx);
#else
        p = ex_str_cat(buf, port_achs[g_pop_idx].title);
        uint8_t pts = port_achs[g_pop_idx].pts;
#endif
        p = ex_str_cat(p, " (");
        p = osd_u32(p, pts);
        p = ex_str_cat(p, ")");
        /* Both headers are exactly 20 chars -> px = 192 - 4 * 20 = 112 */
        port_draw_text_px(112, 52, 4u, head);                     /* Bright Gold (CLUT 4) */
        port_draw_text_px(192 - 4 * (int)(p - buf), 63, 0u, buf); /* Crisp White (CLUT 0) */
    }

    if (g_opts[EX_OPT_FPS]) {
        char buf[12], *p;
        p = osd_u32(buf, g_fps_val);
        ex_str_cat(p, " FPS");
        port_draw_text_px(320, 210, 8u, buf);
    }
}
#endif

void ex_ach_putdispenv(psx_dispenv_t *env) {
    if (!g_init) {
        g_init = 1u;
        g_opts[EX_OPT_ARCADE_FRAMES] = 1u;
        g_opts[EX_OPT_HIDDEN]        = 1u;
        g_opts[EX_OPT_POPUPS]        = 1u;
        g_last_vb = port_vblank_count();
        g_fps_val = 60u;
#ifdef EX_MEMCARD
        g_mc_dbg.port = -1;
#endif
    }

    /* True hardware VSync FPS measurement (reads real 60Hz VSync counter 0x800773B4) */
    g_fps_frames++;
    uint32_t vb = port_vblank_count();
    uint32_t dv = vb - g_last_vb;
    if (dv >= 60u) {
        uint32_t fps = (g_fps_frames * 60u) / dv;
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
        g_pop_active = 1u;
        g_pop_timer = POP_FRAMES;
    }

    port_tick(
        g_opts[EX_OPT_HIDDEN],
        g_opts[EX_OPT_INFSUPER],
        g_opts[EX_OPT_ARCADE_FRAMES]
    );

#ifdef EX_MEMCARD
    mc_card_tick();
#endif

    /* ZERO DrawSync(0) and ZERO GP0 PIO here — call stock PutDispEnv immediately! */
    port_orig_putdispenv(env);
}
