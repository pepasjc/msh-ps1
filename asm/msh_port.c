/* msh_port.c: Marvel Super Heroes (PS1, SLUS_002.57 / MSH.EXE)
 * Native OPT.BIN EX Options + Achievements menus, visible D-pad Hidden Characters
 * (Dr. Doom & Thanos on Character Select), and live Arcade Frames ON/OFF toggle!
 */
#include "ex_ach.h"

#define ORIG_PUTDISPENV 0x8005EE04u
#define ORIG_DRAWSYNC   0x8005E310u
#define PAD1_ADDR       0x8007F73Au  /* raw InitPAD buffer (~pad1, exact PAD_* bit order) */
#define ACTIVE_PLR_ADDR 0x800932B1u  /* bit 0 = P1 human, bit 1 = P2 human, 0 = Attract/Demo */
#define P1_HP_ADDR      0x800921E4u
#define P2_HP_ADDR      0x80092414u
#define P1_SUP_ADDR     0x800921E8u
#define P2_SUP_ADDR     0x80092418u
#define P1_SEL_CHR_ADDR 0x800B7BB2u  /* P1 char ID (u16: 0x00..0x16, 0x14=Doom, 0x16=Thanos) */
#define P2_SEL_CHR_ADDR 0x800B7D02u  /* P2 char ID */

/* Native MSH.EXE & OPT.BIN menu drawing routines */
#define MSH_SFX(id)           ((void (*)(int))0x80023750u)(id)
#define MSH_SET_STATE(fn, m)  ((void (*)(void *, int))0x8001879Cu)((void *)(fn), (m))
#define MSH_FONT_SMALL(x,y,c,s) ((void (*)(int,int,int,const char*))0x80015EE8u)((x)*8+24, (y)*8, (c), (s))
#define MSH_FONT_BIG(x,y,c,s)   ((void (*)(int,int,int,const char*))0x80016230u)((x)*8+24, (y)*8, (c), (s))
#define OPT_BG_BEGIN()        ((void (*)(void))0x801E004Cu)()
#define OPT_BG_SUBMIT()       ((void (*)(void))0x801E008Cu)()
#define OPT_PAD_READ()        ((void (*)(void))0x801E3FC8u)()
#define OPT_MAIN_INIT         0x801E0450u

#define U32(a) (*(volatile uint32_t *)(a))
#define U16(a) (*(volatile uint16_t *)(a))
#define JAL(t) (0x0C000000u | (((uint32_t)(t) >> 2) & 0x03FFFFFFu))

const char port_game_title[] = "MSH RESTORED";
const char port_card_file[]  = "bu00:BASLUS-00257ACH";

const ach_def_t port_achs[] = {
    { "FIRST BLOOD",    "LAND A HIT IN BATTLE",       5  },
    { "INFINITY MAX",   "FILL INFINITY GAUGE TO MAX", 10 },
    { "SUPER HERO",     "DEAL 50+ DMG IN A ROUND",    5  },
    { "KNOCKOUT!",      "KO AN OPPONENT",             10 },
    { "PERFECT HERO",   "WIN WITH FULL 144 HP",       15 },
    { "CLUTCH SAVE",    "WIN WITH UNDER 25 HP",       15 },
    { "WEB SLINGER",    "WIN AS SPIDER-MAN",          10 },
    { "STARS STRIPES",  "WIN AS CAPTAIN AMERICA",     10 },
    { "HULK SMASH!",    "WIN AS HULK",                10 },
    { "IRON AVENGER",   "WIN AS IRON MAN",            10 },
    { "BERSERKER!",     "WIN AS WOLVERINE",           10 },
    { "PSYCHIC KNIFE",  "WIN AS PSYLOCKE",            10 },
    { "DARK HEART",     "WIN AS BLACKHEART",          10 },
    { "CHAOS LORD",     "WIN AS SHUMA-GORATH",        10 },
    { "UNSTOPPABLE!",   "WIN AS JUGGERNAUT",          10 },
    { "MAGNETIC FURY",  "WIN AS MAGNETO",             10 },
    { "LATVERIA KING",  "WIN AS DR. DOOM",            15 },
    { "MAD TITAN",      "WIN AS THANOS",              15 },
};
const uint8_t port_ach_count = (uint8_t)(sizeof(port_achs) / sizeof(port_achs[0]));

/* Extended Mode Select (OPT.BIN) menu tables using MSH's native big arcade font (fnt=2) */
typedef struct {
    uint8_t     x;
    uint8_t     y;
    uint8_t     col;
    uint8_t     fnt;
    const char *str;
} msh_menu_item_t;

static msh_menu_item_t s_menu_tab1[8] = {
    { 10,  8, 2, 2, (const char *)0x801DF284u }, /* ARCADE MODE */
    { 10, 11, 3, 2, (const char *)0x801DF278u }, /* VERSUS MODE */
    {  9, 14, 3, 2, "ACHIEVEMENTS"            },
    { 11, 17, 3, 2, "EX OPTIONS"              },
    { 10, 20, 3, 2, (const char *)0x801DF26Cu }, /* OPTION MODE */
    { 14, 23, 3, 2, (const char *)0x801DF264u }, /* BACK UP */
    { 10,  3, 0, 2, (const char *)0x801DF258u }, /* MODE SELECT */
    {  0,  0, 0, 0, (const char *)0           },
};

static msh_menu_item_t s_menu_tab2[7] = {
    { 10,  9, 2, 2, (const char *)0x801DF284u }, /* ARCADE MODE */
    { 10, 12, 3, 2, (const char *)0x801DF278u }, /* VERSUS MODE */
    {  9, 15, 3, 2, "ACHIEVEMENTS"            },
    { 11, 18, 3, 2, "EX OPTIONS"              },
    { 10, 21, 3, 2, (const char *)0x801DF26Cu }, /* OPTION MODE */
    { 10,  3, 0, 2, (const char *)0x801DF258u }, /* MODE SELECT */
    {  0,  0, 0, 0, (const char *)0           },
};

/* SELECT.BIN D-pad grid transition tables @ 0x801D04D4 (12 entries x [UP, DOWN, LEFT, RIGHT]):
 * Grid layout:
 *   Top:    Hulk(04)  Wolv(08)   Spidey(00) Magneto(12) Jugg(10)
 *   Bottom: Iron(06)  Psyl(0A)   Cap(02)    Shuma(0E)   Blackh(0C)
 * With HIDDEN CHARS ON:
 *   Left of Hulk/IronMan (or UP from left half)  -> DR. DOOM (0x14)
 *   Right of Jugg/Blackh (or DOWN from right half) -> THANOS (0x16)
 */
static const uint16_t s_grid_stock[12][4] = {
    {0x00,0x02,0x08,0x12}, {0x00,0x02,0x0A,0x0E}, {0x04,0x06,0x04,0x08}, {0x04,0x06,0x06,0x0A},
    {0x08,0x0A,0x04,0x00}, {0x08,0x0A,0x06,0x02}, {0x10,0x0C,0x0E,0x0C}, {0x12,0x0E,0x02,0x0C},
    {0x10,0x0C,0x12,0x10}, {0x12,0x0E,0x00,0x10}, {0x00,0x02,0x08,0x12}, {0x00,0x02,0x0A,0x0E},
};
static const uint16_t s_grid_hidden[12][4] = {
    {0x14,0x02,0x08,0x12}, /* 00 Spidey:  UP->Doom */
    {0x00,0x16,0x0A,0x0E}, /* 02 Cap:     DN->Thanos */
    {0x14,0x06,0x14,0x08}, /* 04 Hulk:    UP/LT->Doom */
    {0x04,0x14,0x14,0x0A}, /* 06 IronMan: DN/LT->Doom */
    {0x14,0x0A,0x04,0x00}, /* 08 Wolv:    UP->Doom */
    {0x08,0x14,0x06,0x02}, /* 0A Psylocke:DN->Doom */
    {0x10,0x16,0x0E,0x16}, /* 0C Blackh:  DN/RT->Thanos */
    {0x12,0x16,0x02,0x0C}, /* 0E Shuma:   DN->Thanos */
    {0x16,0x0C,0x12,0x16}, /* 10 Jugg:    UP/RT->Thanos */
    {0x16,0x0E,0x00,0x10}, /* 12 Magneto: UP->Thanos */
    {0x00,0x06,0x16,0x04}, /* 14 DOOM:    UP->Spidey DN->IronMan LT->Thanos RT->Hulk */
    {0x12,0x0C,0x10,0x14}, /* 16 THANOS:  UP->Magneto DN->Blackh LT->Jugg RT->Doom */
};

static uint32_t s_vblanks;
static uint16_t s_prev_p2_hp;
static uint8_t  s_in_round;
static uint8_t  s_native_mode;   /* 0=none, 1=native EX OPTIONS, 2=native ACHIEVEMENTS */
static uint8_t  s_native_ret_ex; /* 1 if ACHIEVEMENTS was opened from EX OPTIONS */
static uint8_t  s_nex_sel;
static uint8_t  s_nach_sel;
static uint8_t  s_nach_scroll;
static uint16_t s_npad_prev;
static uint8_t  s_nrep_cnt;
static uint8_t  s_charsel_vis;

static char *msh_cat(char *dst, const char *src) {
    while (*src) *dst++ = *src++;
    *dst = 0;
    return dst;
}

static void psx_flush_cache(void) {
    register uint32_t t1 __asm__("$9") = 0x44u;
    __asm__ volatile (
        "li $t2, 0xA0\n"
        "jalr $t2\n"
        "nop\n"
        : "+r"(t1)
        :
        : "$1", "$2", "$3", "$4", "$5", "$6", "$7", "$8", "$10", "$11",
          "$12", "$13", "$14", "$15", "$24", "$25", "$31", "memory"
    );
}

/* ================================================================ Native OPT.BIN EX OPTIONS & ACHIEVEMENTS */

static void msh_native_ach_tick(void);
static void msh_native_ex_tick(void);

static void draw_native_ex_frame(void) {
    static const char *const lab[6] = {
        "ARCADE FRAMES",
        "HIDDEN CHARS",
        "INFINITE SUPER",
        "ACHIEVEMENTS",
        "ACH POPUPS",
        "FPS METER",
    };
    uint32_t cnt, pts, mpts;
    ex_ach_totals(&cnt, &pts, &mpts);

    OPT_BG_BEGIN();
    MSH_FONT_BIG(9, 3, 0, "EX OPTIONS");

    for (uint8_t i = 0u; i < 6u; i++) {
        int y = 7 + (int)i * 3;
        MSH_FONT_SMALL(4, y, (s_nex_sel == i) ? 2 : 0, lab[i]);
        if (i == 3u) {
            char buf[24], *p = buf;
            p = osd_u32(p, cnt);
            p = msh_cat(p, "//"); /* MSH small font uses '//' for literal '/'! */
            p = osd_u32(p, port_ach_count);
            p = msh_cat(p, " ");
            p = osd_u32(p, pts);
            msh_cat(p, "P");
            MSH_FONT_SMALL(21, y, (s_nex_sel == i) ? 2 : 0, buf);
        } else {
            uint8_t oid = (i < 3u) ? i : (uint8_t)(i - 1u);
            uint8_t v = ex_ach_get_opt(oid);
            MSH_FONT_SMALL(22, y, v ? 0 : 3, "ON");
            MSH_FONT_SMALL(28, y, v ? 3 : 0, "OFF");
        }
    }
    MSH_FONT_SMALL(4, 26, 0, "PRESS START OR TRIANGLE TO EXIT.");
    OPT_BG_SUBMIT();
}

static void draw_native_ach_frame(void) {
    uint32_t cnt, pts, mpts;
    ex_ach_totals(&cnt, &pts, &mpts);
    char buf[40], *p;

    OPT_BG_BEGIN();
    MSH_FONT_BIG(8, 2, 0, "ACHIEVEMENTS");

    p = msh_cat(buf, "UNLOCKED ");
    p = osd_u32(p, cnt); p = msh_cat(p, "//"); p = osd_u32(p, port_ach_count);
    p = msh_cat(p, "  ");
    p = osd_u32(p, pts); p = msh_cat(p, "//"); p = osd_u32(p, mpts);
    msh_cat(p, " PTS");
    MSH_FONT_SMALL(6, 5, 0, buf);

    for (uint8_t r = 0u; r < 8u; r++) {
        uint8_t idx = (uint8_t)(s_nach_scroll + r);
        if (idx >= port_ach_count) break;
        int y = 7 + (int)r * 2;
        uint8_t unl = ex_ach_is_unlocked(idx);
        uint8_t sel = (uint8_t)(idx == s_nach_sel);
        /* Lowercase 'a' in MSH's native ASCIIC.TEX small font is the Capcom star icon! */
        MSH_FONT_SMALL(3, y, unl ? 0 : 3, "a");
        MSH_FONT_SMALL(5, y, sel ? 2 : (unl ? 0 : 3), port_achs[idx].title);
        p = osd_u32(buf, port_achs[idx].pts);
        msh_cat(p, "P");
        MSH_FONT_SMALL(29, y, unl ? 0 : 3, buf);
    }

    if (s_nach_sel < port_ach_count) {
        uint8_t unl = ex_ach_is_unlocked(s_nach_sel);
        MSH_FONT_SMALL(3, 24, 0, port_achs[s_nach_sel].desc);
        MSH_FONT_SMALL(27, 24, unl ? 0 : 3, unl ? "CLEAR" : "LOCK ");
    }
    MSH_FONT_SMALL(3, 26, 0, "U//D:MOVE  L//R:PAGE  START:EXIT");
    OPT_BG_SUBMIT();
}

static uint16_t native_read_edges(void) {
    uint16_t pad = port_read_pad();
    uint16_t nw  = (uint16_t)(pad & ~s_npad_prev);
    s_npad_prev  = pad;
    uint16_t dir = (uint16_t)(pad & (PAD_UP | PAD_DOWN | PAD_LEFT | PAD_RIGHT));
    if (dir && !(nw & dir)) {
        if (++s_nrep_cnt >= 16u) {
            s_nrep_cnt = 11u;
            nw |= dir;
        }
    } else {
        s_nrep_cnt = 0u;
    }
    return nw;
}

static void msh_native_return_main(int16_t cur) {
    MSH_SFX(100);
    s_native_mode = 0u;
    *(volatile int16_t *)0x801E53E0u = cur;
    MSH_SET_STATE(OPT_MAIN_INIT, 2);
}

static void msh_native_enter_ex(void) {
    s_native_mode = 1u;
    s_npad_prev = 0xFFFFu;
    s_nrep_cnt = 0u;
    draw_native_ex_frame();
    draw_native_ex_frame();
    MSH_SET_STATE(msh_native_ex_tick, 2);
}

static void msh_native_enter_ach(uint8_t ret_ex) {
    s_native_mode = 2u;
    s_native_ret_ex = ret_ex;
    s_npad_prev = 0xFFFFu;
    s_nrep_cnt = 0u;
    draw_native_ach_frame();
    draw_native_ach_frame();
    MSH_SET_STATE(msh_native_ach_tick, 2);
}

static void msh_native_ex_tick(void) {
    OPT_PAD_READ();
    uint16_t nw = native_read_edges();
    if (nw & (PAD_START | PAD_TRI | PAD_CIR)) {
        msh_native_return_main(3);
        return;
    }
    if (nw & PAD_UP) {
        s_nex_sel = (s_nex_sel == 0u) ? 5u : (uint8_t)(s_nex_sel - 1u);
        MSH_SFX(98);
    } else if (nw & PAD_DOWN) {
        s_nex_sel = (s_nex_sel >= 5u) ? 0u : (uint8_t)(s_nex_sel + 1u);
        MSH_SFX(98);
    } else if (nw & (PAD_LEFT | PAD_RIGHT | PAD_CROSS)) {
        if (s_nex_sel == 3u) {
            MSH_SFX(100);
            s_nach_sel = 0u;
            s_nach_scroll = 0u;
            msh_native_enter_ach(1u);
            return;
        }
        uint8_t oid = (s_nex_sel < 3u) ? s_nex_sel : (uint8_t)(s_nex_sel - 1u);
        ex_ach_toggle_opt(oid);
        MSH_SFX(98);
    }
    draw_native_ex_frame();
}

static void msh_native_ach_tick(void) {
    OPT_PAD_READ();
    uint16_t nw = native_read_edges();
    if (nw & (PAD_START | PAD_TRI | PAD_CIR)) {
        if (s_native_ret_ex) {
            MSH_SFX(100);
            msh_native_enter_ex();
        } else {
            msh_native_return_main(2);
        }
        return;
    }
    if (port_ach_count > 0u) {
        uint8_t old = s_nach_sel;
        if (nw & PAD_UP) {
            s_nach_sel = (s_nach_sel == 0u) ? (uint8_t)(port_ach_count - 1u) : (uint8_t)(s_nach_sel - 1u);
        } else if (nw & PAD_DOWN) {
            s_nach_sel = (uint8_t)((s_nach_sel + 1u) % port_ach_count);
        } else if (nw & PAD_LEFT) {
            s_nach_sel = (s_nach_sel >= 8u) ? (uint8_t)(s_nach_sel - 8u) : 0u;
        } else if (nw & PAD_RIGHT) {
            uint8_t n = (uint8_t)(s_nach_sel + 8u);
            s_nach_sel = (n >= port_ach_count) ? (uint8_t)(port_ach_count - 1u) : n;
        }
        if (s_nach_sel != old) MSH_SFX(98);
        if (s_nach_sel < s_nach_scroll) s_nach_scroll = s_nach_sel;
        if (s_nach_sel >= s_nach_scroll + 8u) s_nach_scroll = (uint8_t)(s_nach_sel - 7u);
    }
    draw_native_ach_frame();
}

static void msh_menu_pad_hook(void) {
    if (ex_ach_is_open()) {
        U16(0x801E53E8u) = 0u;
        U16(0x801E53ECu) = 0u;
        U16(0x801E53F0u) = 0u;
        U16(0x801E53F4u) = 0u;
        return;
    }
    OPT_PAD_READ();
    uint16_t f0 = U16(0x801E53F0u);
    uint16_t f4 = U16(0x801E53F4u);
    if ((f0 & 0x0100u) || (f4 & 0x0003u)) {
        int16_t cur = *(volatile int16_t *)0x801E53E0u;
        if (cur == 2 || cur == 3) {
            MSH_SFX(100);
            U16(0x801E53F0u) = 0u;
            U16(0x801E53F4u) = 0u;
            if (cur == 2) {
                s_nach_sel = 0u;
                s_nach_scroll = 0u;
                msh_native_enter_ach(0u);
            } else {
                s_nex_sel = 0u;
                msh_native_enter_ex();
            }
        }
    }
}

static void patch_lui_addiu(uint32_t addr, uint32_t reg, uint32_t val) {
    uint32_t hi = ((val + 0x8000u) >> 16) & 0xFFFFu;
    uint32_t lo = val & 0xFFFFu;
    U32(addr)     = 0x3C000000u | (reg << 16) | hi;
    U32(addr + 4) = 0x24000000u | (reg << 21) | (reg << 16) | lo;
}

static void ovl_patch_main_menu(void) {
    if (U32(0x801E0468u) != 0x3C04801Eu ||
        U32(0x801E046Cu) != 0x24844CECu ||
        U32(0x801E0534u) != 0x0C078FF2u) {
        return;
    }
    uint32_t t1 = (uint32_t)s_menu_tab1;
    uint32_t t2 = (uint32_t)s_menu_tab2;
    /* Patch Mode Select init (0x801e0450) */
    patch_lui_addiu(0x801E0468u, 4u, t1);
    U32(0x801E0474u) = 0x24050005u; /* li a1, 5 */
    patch_lui_addiu(0x801E0478u, 4u, t2);
    U32(0x801E0480u) = 0x24050004u; /* li a1, 4 */
    /* Patch Mode Select per-frame tick (0x801e04f4) */
    U32(0x801E0518u) = 0x24100005u; /* li s0, 5 */
    patch_lui_addiu(0x801E051Cu, 17u, t2);
    U32(0x801E0528u) = 0x24100004u; /* li s0, 4 */
    patch_lui_addiu(0x801E052Cu, 17u, t1);
    U32(0x801E0534u) = JAL(msh_menu_pad_hook);
    /* Remap cursor dispatch & return-to-menu cursor indices:
     *   2 = ACHIEVEMENTS, 3 = EX OPTIONS, 4 = OPTION MODE (was 2), 5 = BACK UP (was 3) */
    U32(0x801E0644u) = 0x24020004u; /* li v0, 4 (OPTION MODE) */
    U32(0x801E064Cu) = 0x24020005u; /* li v0, 5 (BACK UP) */
    U32(0x801E0C3Cu) = 0x24020004u; /* li v0, 4 (return from OPTION MODE) */
    U32(0x801E1184u) = 0x24020005u; /* li v0, 5 (return from BACK UP) */
    U32(0x801E11D0u) = 0x24020005u; /* li v0, 5 (return from BACK UP) */
    psx_flush_cache();
}

/* ================================================================ Live Arcade Frames ON/OFF (AF01) */

static void apply_arcade_frames(uint8_t want_arcade) {
    uint32_t target = want_arcade ? 1u : 2u;
    for (int slot = 0; slot < 2; slot++) {
        uint32_t s0_va = U32(0x80078E20u + (uint32_t)slot * 4u);
        uint32_t s1_va = U32(0x800790F8u + (uint32_t)slot * 4u);
        if ((s0_va & 0xFF000003u) != 0x80000000u || (s1_va & 0xFF000003u) != 0x80000000u) continue;
        if (s1_va <= s0_va + 32u || (s1_va - s0_va) > 0x20000u) continue;
        volatile uint32_t *foot = (volatile uint32_t *)(s1_va - 16u);
        if (foot[0] != 0x31304641u) continue; /* 'AF01' */
        if (foot[3] == target) continue;
        uint32_t tab_off = foot[1];
        uint32_t cnt     = foot[2];
        if (cnt > 512u || tab_off + cnt * 6u > (s1_va - s0_va - 16u)) continue;
        volatile uint16_t *tab = (volatile uint16_t *)(s0_va + tab_off);
        for (uint32_t i = 0u; i < cnt; i++) {
            uint16_t pos = tab[i * 3u + 0u];
            uint16_t hw  = tab[i * 3u + (want_arcade ? 2u : 1u)];
            *(volatile uint16_t *)(s0_va + pos) = hw;
        }
        foot[3] = target;
    }
}

/* ================================================================ Port Contract */

void port_orig_putdispenv(psx_dispenv_t *env) {
    ((void (*)(psx_dispenv_t *))ORIG_PUTDISPENV)(env);
}

void port_orig_drawsync(int mode) {
    ((void (*)(int))ORIG_DRAWSYNC)(mode);
}

uint32_t port_vblank_count(void) {
    return ++s_vblanks;
}

uint16_t port_read_pad(void) {
    return (uint16_t)(~U16(PAD1_ADDR));
}

uint8_t port_native_menu_active(void) {
    return s_native_mode;
}

uint8_t port_wants_osd(void) {
    return s_charsel_vis;
}

void port_draw_osd(int dw, int dh) {
    (void)dh;
    if (!s_charsel_vis) return;
    uint16_t c1 = U16(P1_SEL_CHR_ADDR);
    uint16_t c2 = U16(P2_SEL_CHR_ADDR);
    int doom_sel   = (c1 == 0x14u || c2 == 0x14u);
    int thanos_sel = (c1 == 0x16u || c2 == 0x16u);
    osd_box(6, 211, 66, 12, doom_sel ? 0x30D0FFu : 0xFFAA40u);
    osd_text(11, 214, "< DR.DOOM", doom_sel ? 0x40F0FFu : 0xFFFFFFu);
    osd_box(dw - 68, 211, 62, 12, thanos_sel ? 0x30D0FFu : 0xFFAA40u);
    osd_text(dw - 63, 214, "THANOS >", thanos_sel ? 0x40F0FFu : 0xFFFFFFu);
}

void port_tick(uint8_t hidden_on, uint8_t inf_super_on, uint8_t ach_enabled, uint8_t arcade_frames_on) {
    ovl_patch_main_menu();

    /* Reset native menu flag if OPT.BIN was unloaded */
    if (s_native_mode && U32(0x801E0534u) != JAL(msh_menu_pad_hook)) {
        s_native_mode = 0u;
    }

    /* Live Arcade Frames ON/OFF patcher for P1 & P2 sec[0] */
    apply_arcade_frames(arcade_frames_on);

    /* Real MSH PS1 hidden character unlock flags (Dr. Doom + Thanos; Anita has no USA PL0C.CDX) */
    *(volatile int16_t *)0x800B79A8u = hidden_on ? 1 : 0;
    *(volatile int16_t *)0x800B79AAu = hidden_on ? 1 : 0;
    *(volatile int16_t *)0x800B79ACu = hidden_on ? 1 : 0;

    volatile uint16_t *p1_hp  = (volatile uint16_t *)P1_HP_ADDR;
    volatile uint16_t *p2_hp  = (volatile uint16_t *)P2_HP_ADDR;
    volatile uint16_t *p1_sup = (volatile uint16_t *)P1_SUP_ADDR;
    volatile uint16_t *p2_sup = (volatile uint16_t *)P2_SUP_ADDR;
    uint8_t  active_players   = *(volatile uint8_t *)ACTIVE_PLR_ADDR;
    uint16_t hp1 = *p1_hp;
    uint16_t hp2 = *p2_hp;
    int in_battle = (hp1 <= 144u && hp2 <= 144u && (hp1 > 0u || hp2 > 0u));

    /* Patch SELECT.BIN's D-pad grid transition table @ 0x801D04D4 when on Character Select! */
    s_charsel_vis = 0u;
    if (!in_battle && U32(0x801C23D8u) == 0x3C03801Du && U32(0x801C23DCu) == 0x246304D4u) {
        volatile uint16_t *gt = (volatile uint16_t *)0x801D04D4u;
        const uint16_t (*src)[4] = hidden_on ? s_grid_hidden : s_grid_stock;
        for (int i = 0; i < 12; i++) {
            for (int j = 0; j < 4; j++) gt[i * 4 + j] = src[i][j];
        }
        if (hidden_on && U16(0x800B9786u) == 0u && active_players != 0u) {
            s_charsel_vis = 1u;
        }
    }

    if (inf_super_on && in_battle && active_players != 0u) {
        *p1_sup = 144u;
        *p2_sup = 144u;
    }

    /* Never trigger achievements during Attract/Demo mode (active_players == 0) */
    if (!ach_enabled || !in_battle || (active_players & 1u) == 0u) {
        s_in_round = 0u;
        s_prev_p2_hp = hp2;
        return;
    }

    if (hp1 == 144u && hp2 == 144u) s_in_round = 1u;

    if (s_in_round) {
        if (hp2 < s_prev_p2_hp && s_prev_p2_hp <= 144u) ex_ach_unlock(0);
        if (*p1_sup >= 144u) ex_ach_unlock(1);
        if (hp2 <= 94u) ex_ach_unlock(2);
        if (hp2 == 0u && s_prev_p2_hp > 0u && hp1 > 0u) {
            s_in_round = 0u;
            ex_ach_unlock(3);
            if (hp1 == 144u) ex_ach_unlock(4);
            if (hp1 < 25u)   ex_ach_unlock(5);
            uint16_t cid = U16(P1_SEL_CHR_ADDR);
            if (cid <= 0x16u && (cid & 1u) == 0u) {
                ex_ach_unlock((uint8_t)(6u + (cid >> 1)));
            }
        }
    }
    s_prev_p2_hp = hp2;
}
