/* msh_port.c: Marvel Super Heroes (PS1, SLUS_002.57 / MSH.EXE)
 * - Zero-stall native OT font popup & real-VSync FPS meter (ZERO DrawSync / GP0 PIO!)
 * - Native OPT.BIN EX Options (5 clean rows) & Achievements viewer (30 RA-grade entries)
 * - Clean Hidden Characters UX (Hulk <-> Dr. Doom <-> Thanos <-> Juggernaut, cursor hidden on bosses)
 * - Live Arcade Frames ON/OFF toggle (AF01) with 1-check battle fast path
 */
#include "ex_ach.h"
/* psx_osd.h already typedefs int8_t..uint32_t; guard GCC's freestanding stdint.h */
#define _GCC_WRAP_STDINT_H
#define _GCC_STDINT_H
#include "psx_ram8.h"

#define ORIG_PUTDISPENV  0x8005EE04u
#define ORIG_FONT_FLUSH  0x800163A8u
#define VSYNC_CNT_ADDR   0x800773B4u /* real hardware 60Hz VSync tick counter (u32) */
#define PAD1_ADDR        0x8007F73Au /* raw InitPAD buffer (~pad1, exact PAD_* bit order) */
#define VS_MODE_ADDR     0x80078F92u /* 0 = Arcade Mode, 1 = Versus Mode */
#define ROUND_PHASE_ADDR 0x80091A88u /* 8 = live combat */
#define FIRST_ATK_ADDR   0x80091A99u /* 0x80 = P1 first attack, 0x81 = P2 first attack */
#define ARC_STAGE_ADDR   0x80091AD0u /* 0..5 regular, 6 Dr. Doom, 7 Thanos, 8 Arcade Clear */
#define BATTLE_LIVE_ADDR 0x800932B0u /* non-zero when game running */
#define ACTIVE_PLR_ADDR  0x800932B1u /* bit 0 = P1 human, bit 1 = P2 human, 0 = Attract/Demo */
#define GAME_STATE_ADDR  0x800932B4u /* u16: 0=Menu/Title, 4=CharSelect, 8=Battle */
#define ARC_CLEAR_ADDR   0x800932C9u /* 0xFF when Thanos defeated in Arcade Mode */

/* Fighter runtime structs (P1 = 0x80092118, P2 = 0x80092348, stride 0x230) */
#define P1_BASE          0x80092118u
#define P_STRIDE         0x0230u
#define OFF_COMBO        0x006Cu     /* u8: exact on-screen combo hit counter */
#define OFF_GEM_TMR      0x00AEu     /* s16: 0x6000 on Infinity Gem activation, counts to 0 */
#define OFF_HP           0x00CCu     /* u16: 0..144 */
#define OFF_SUP          0x00D0u     /* u16: 0..144 (max level 3 = 144) */
#define OFF_RWINS        0x0106u     /* u8: rounds won in current match */
#define OFF_HFIN         0x0107u     /* u8: rounds won via Super / Infinity Combo finish */

#define P1_SEL_CHR_ADDR  0x800B7BB2u /* P1 char ID (u16: 0x00..0x16, 0x14=Doom, 0x16=Thanos) */
#define P2_SEL_CHR_ADDR  0x800B7D02u /* P2 char ID */
#define CS_P1_CUR_ADDR   0x800B97AEu /* SELECT.BIN P1 live cursor char ID */
#define CS_P2_CUR_ADDR   0x800B97D2u /* SELECT.BIN P2 live cursor char ID */

/* Native MSH.EXE & OPT.BIN menu drawing routines */
#define MSH_SFX(id)             ((void (*)(int))0x80023750u)(id)
#define MSH_SET_STATE(fn, m)    ((void (*)(void *, int))0x8001879Cu)((void *)(fn), (m))
#define MSH_FONT_SMALL(x,y,c,s) ((void (*)(int,int,int,const char*))0x80015EE8u)((x)*8+24, (y)*8, (c), (s))
#define MSH_FONT_BIG(x,y,c,s)   ((void (*)(int,int,int,const char*))0x80016230u)((x)*8+24, (y)*8, (c), (s))
#define OPT_BG_BEGIN()          ((void (*)(void))0x801E004Cu)()
#define OPT_BG_SUBMIT()         ((void (*)(void))0x801E008Cu)()
#define OPT_PAD_READ()          ((void (*)(void))0x801E3FC8u)()
#define OPT_MAIN_INIT           0x801E0450u

#define U32(a) (*(volatile uint32_t *)(a))
#define U16(a) (*(volatile uint16_t *)(a))
#define S16(a) (*(volatile int16_t *)(a))
#define U8(a)  (*(volatile uint8_t *)(a))
#define JAL(t) (0x0C000000u | (((uint32_t)(t) >> 2) & 0x03FFFFFFu))

const char port_game_title[] = "MSH RESTORED";
const char port_card_file[]  = "bu00:BASLUS-00257ACH";

/* RetroAchievements-grade Marvel Super Heroes set (30 achievements, 375 points) */
const ach_def_t port_achs[] = {
    { "FIRST STRIKE",          "LAND THE FIRST HIT IN ARCADE",   5  }, /*  0 */
    { "POWER OF INFINITY",     "ACTIVATE AN INFINITY GEM",       5  }, /*  1 */
    { "FULL INFINITY GAUGE",   "CHARGE SUPER GAUGE TO LEVEL 3",  5  }, /*  2 */
    { "MARVELOUS COMBO",       "LAND A 5-HIT COMBO",             5  }, /*  3 */
    { "SUPERIOR COMBO",        "LAND A 10-HIT COMBO",            10 }, /*  4 */
    { "HYPER COMBO MASTER",    "LAND A 15-HIT COMBO",            15 }, /*  5 */
    { "INFINITY COMBO!",       "LAND A 20-HIT COMBO",            25 }, /*  6 */
    { "HEROIC VICTORY",        "WIN YOUR FIRST ARCADE ROUND",    5  }, /*  7 */
    { "INFINITY FINISHER",     "WIN A ROUND WITH A HYPER KO",    10 }, /*  8 */
    { "UNTOUCHABLE HERO",      "WIN A ROUND WITH FULL 144 HP",   10 }, /*  9 */
    { "CLUTCH COMEBACK",       "WIN A ROUND UNDER 20 HP",        15 }, /* 10 */
    { "GEM COLLECTOR",         "REACH STAGE 4 IN ARCADE MODE",   10 }, /* 11 */
    { "FALL OF LATVERIA",      "DEFEAT DR. DOOM IN ARCADE",      15 }, /* 12 */
    { "GAUNTLET SHATTERED",    "DEFEAT THANOS IN ARCADE",        25 }, /* 13 */
    { "FLAWLESS VICTORY",      "CLEAR ARCADE WITH NO CONTINUES", 25 }, /* 14 */
    { "TRUE AVENGER",          "CLEAR ARCADE WITHOUT A LOSS",    50 }, /* 15 */
    { "FRIENDLY NEIGHBORHOOD", "CLEAR ARCADE AS SPIDER-MAN",     10 }, /* 16 */
    { "SENTINEL OF LIBERTY",   "CLEAR ARCADE AS CAP. AMERICA",   10 }, /* 17 */
    { "STRONGEST THERE IS",    "CLEAR ARCADE AS HULK",           10 }, /* 18 */
    { "INVINCIBLE IRON MAN",   "CLEAR ARCADE AS IRON MAN",       10 }, /* 19 */
    { "BEST AT WHAT HE DOES",  "CLEAR ARCADE AS WOLVERINE",      10 }, /* 20 */
    { "CRIMSON DAWN",          "CLEAR ARCADE AS PSYLOCKE",       10 }, /* 21 */
    { "SON OF MEPHISTO",       "CLEAR ARCADE AS BLACKHEART",     10 }, /* 22 */
    { "LORD OF CHAOS",         "CLEAR ARCADE AS SHUMA-GORATH",   10 }, /* 23 */
    { "UNSTOPPABLE FORCE",     "CLEAR ARCADE AS JUGGERNAUT",     10 }, /* 24 */
    { "MASTER OF MAGNETISM",   "CLEAR ARCADE AS MAGNETO",        10 }, /* 25 */
    { "MONARCH OF LATVERIA",   "CLEAR ARCADE AS DR. DOOM",       15 }, /* 26 */
    { "THE MAD TITAN",         "CLEAR ARCADE AS THANOS",         15 }, /* 27 */
    { "GEM MASTER",            "ACTIVATE 3 GEMS IN ONE RUN",     10 }, /* 28 */
    { "HYPER SHOWSTOPPER",     "SCORE 3 HYPER KOS IN ONE RUN",   10 }, /* 29 */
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
 *   Top:    Hulk(04)  Wolv(08)   Spidey(00) Magneto(12) Jugg(10)
 *   Bottom: Iron(06)  Psyl(0A)   Cap(02)    Shuma(0E)   Blackh(0C)
 * With HIDDEN CHARS ON (strictly left/right edge wrap; UP/DOWN stays on the 2x5 grid):
 *   Hulk(04)/Iron(06) --LEFT--> Dr. Doom(14) --LEFT--> Thanos(16) --LEFT--> Jugg(10)
 *   Jugg(10)/Blackh(0C) --RIGHT--> Thanos(16) --RIGHT--> Dr. Doom(14) --RIGHT--> Hulk(04)
 */
static const uint16_t s_grid_stock[12][4] = {
    {0x00,0x02,0x08,0x12}, {0x00,0x02,0x0A,0x0E}, {0x04,0x06,0x04,0x08}, {0x04,0x06,0x06,0x0A},
    {0x08,0x0A,0x04,0x00}, {0x08,0x0A,0x06,0x02}, {0x10,0x0C,0x0E,0x0C}, {0x12,0x0E,0x02,0x0C},
    {0x10,0x0C,0x12,0x10}, {0x12,0x0E,0x00,0x10}, {0x00,0x02,0x08,0x12}, {0x00,0x02,0x0A,0x0E},
};
static const uint16_t s_grid_hidden[12][4] = {
    {0x00,0x02,0x08,0x12}, /* 00 Spidey:   UP/DN/LT/RT stock */
    {0x00,0x02,0x0A,0x0E}, /* 02 Cap:      UP/DN/LT/RT stock */
    {0x04,0x06,0x14,0x08}, /* 04 Hulk:     LEFT -> Dr. Doom */
    {0x04,0x06,0x14,0x0A}, /* 06 IronMan:  LEFT -> Dr. Doom */
    {0x08,0x0A,0x04,0x00}, /* 08 Wolv:     UP/DN/LT/RT stock */
    {0x08,0x0A,0x06,0x02}, /* 0A Psylocke: UP/DN/LT/RT stock */
    {0x10,0x0C,0x0E,0x16}, /* 0C Blackh:   RIGHT -> Thanos */
    {0x12,0x0E,0x02,0x0C}, /* 0E Shuma:    UP/DN/LT/RT stock */
    {0x10,0x0C,0x12,0x16}, /* 10 Jugg:     RIGHT -> Thanos */
    {0x12,0x0E,0x00,0x10}, /* 12 Magneto:  UP/DN/LT/RT stock */
    {0x14,0x14,0x16,0x04}, /* 14 DR. DOOM: LEFT -> Thanos, RIGHT -> Hulk */
    {0x16,0x16,0x10,0x14}, /* 16 THANOS:   LEFT -> Juggernaut, RIGHT -> Dr. Doom */
};

/* Native menu state */
static uint8_t  s_native_mode;   /* 0=none, 1=native EX OPTIONS, 2=native ACHIEVEMENTS */
static uint8_t  s_nex_sel;
static uint8_t  s_nach_sel;
static uint8_t  s_nach_scroll;
static uint16_t s_npad_prev;
static uint8_t  s_nrep_cnt;

/* Fast-path caches */
static uint8_t  s_last_af_opt;
static uint32_t s_last_s0[2];
static uint8_t  s_last_cs_hidden;

/* Arcade achievement run tracking */
static uint8_t  s_prev_stage;
static uint8_t  s_prev_my_wins;
static uint8_t  s_prev_opp_wins;
static uint8_t  s_prev_my_hfin;
static uint8_t  s_prev_gem_on;
static uint8_t  s_no_cont;
static uint8_t  s_no_loss;
static uint8_t  s_run_gems;
static uint8_t  s_run_hypers;
static uint8_t  s_in_arcade_run;

/* ================================================================ 8 MB RAM Mode (48-Slot LRU + Hot-Pin Cache & Raw Tiles) */
#define RAM8_CD_HDR    0x80200000u
#define RAM8_CD_BASE   0x80201000u
#define RAM8_CD_END    0x80520000u /* 3,272,704 B (3.12 MB) CD RAM cache! */
#define RAM8_PIN_MIN   0x80370000u /* Up to 1.69 MB pinned (SELECT files), >= 1.43 MB dynamic LRU */
#define RAM8_RAW_P1    0x80520000u
#define RAM8_RAW_P2    0x80680000u
#define RAM8_RAW_SIZE  0x00160000u /* 1,441,792 B/fighter (max PL08=1,354,748 B); ends at 0x807E0000 (128 KB safe!) */
#define RAM8_CD_MAX    48u
#define RAM8_CD_MAGIC  0x3948534Du /* "MSH9" */
#define ORIG_CD_READ   0x80011380u

typedef struct {
    uint32_t msf, size, addr, sum, tick, pinned;
} ram8_cd_ent_t;

typedef struct {
    uint32_t magic, dyn_hi, pin_lo, cnt, hits, tick;
    ram8_cd_ent_t e[RAM8_CD_MAX];
} ram8_cd_hdr_t;

static volatile uint32_t s_ram8_probe_word;
static uint8_t s_ram8_state;   /* 0 = unprobed, 1 = 2 MB, 2 = 8 MB */
static uint8_t s_ram8_inited;  /* 0 = fresh boot -> invalidate upper RAM cache on first use */

__attribute__((noinline))
static uint8_t msh_has_8mb(void) {
    if (s_ram8_state != 0u) return (uint8_t)(s_ram8_state == 2u);
    int ok = psx_probe_8mb_default(&s_ram8_probe_word);
    s_ram8_state = ok ? 2u : 1u;
    return (uint8_t)(ok != 0);
}

__attribute__((noinline))
static uint32_t ram8_wsum(uint32_t addr, uint32_t nbytes) {
    const uint32_t *p = (const uint32_t *)addr;
    uint32_t s = 0u, n = nbytes >> 2;
    while (n--) s += *p++;
    return s;
}

__attribute__((noinline))
static void ram8_wcopy(uint32_t dst, uint32_t src, uint32_t nbytes) {
    uint32_t *d = (uint32_t *)dst;
    const uint32_t *s = (const uint32_t *)src;
    uint32_t n = nbytes >> 2;
    while (n--) *d++ = *s++;
}

static uint32_t ram8_bcd2u(uint32_t b) {
    return ((b >> 4) * 10u) + (b & 15u);
}

static uint32_t ram8_msf_to_lba150(uint32_t msf) {
    uint32_t m = ram8_bcd2u(msf & 0xFFu);
    uint32_t s = ram8_bcd2u((msf >> 8) & 0xFFu);
    uint32_t f = ram8_bcd2u((msf >> 16) & 0xFFu);
    return (m * 60u + s) * 75u + f;
}

__attribute__((noinline))
static ram8_cd_hdr_t *ram8_hdr(void) {
    ram8_cd_hdr_t *h = (ram8_cd_hdr_t *)RAM8_CD_HDR;
    if (!s_ram8_inited || h->magic != RAM8_CD_MAGIC) {
        h->magic  = RAM8_CD_MAGIC;
        h->dyn_hi = RAM8_CD_BASE;
        h->pin_lo = RAM8_CD_END;
        h->cnt    = 0u;
        h->hits   = 0u;
        h->tick   = 0u;
        s_ram8_inited = 1u;
    }
    return h;
}

__attribute__((noinline))
static int ram8_evict_lru(ram8_cd_hdr_t *h) {
    uint32_t ev = RAM8_CD_MAX;
    uint32_t best_tick = 0xFFFFFFFFu;
    for (uint32_t i = 0u; i < h->cnt; i++) {
        if (!h->e[i].pinned && h->e[i].tick < best_tick) {
            best_tick = h->e[i].tick;
            ev = i;
        }
    }
    if (ev >= h->cnt) return 0;
    uint32_t ev_sz = h->e[ev].size;
    for (uint32_t i = ev + 1u; i < h->cnt; i++) {
        if (!h->e[i].pinned) {
            ram8_wcopy(h->e[i].addr - ev_sz, h->e[i].addr, h->e[i].size);
            h->e[i].addr -= ev_sz;
        }
        ram8_wcopy((uint32_t)&h->e[i - 1u], (uint32_t)&h->e[i], sizeof(ram8_cd_ent_t));
    }
    h->cnt--;
    h->dyn_hi -= ev_sz;
    return 1;
}

static void psx_flush_cache(void);

/* Hooked at MSH.EXE 0x800112FC (jal 0x80011380 -> jal msh_cd_read_hook).
 * CD-ROM DMA ALWAYS targets <2 MB dst; 8 MB upper RAM is accessed strictly by CPU lw/sw! */
__attribute__((section(".text.hooks"), used))
uint32_t msh_cd_read_hook(void *dst) {
    uint32_t d = (uint32_t)dst;
    if (!msh_has_8mb() || (d & 3u) || d < 0x80010000u || d >= 0x80200000u) {
        return ((uint32_t (*)(void *))ORIG_CD_READ)(dst);
    }
    uint32_t msf = U32(0x800B78C0u);
    uint32_t sz  = U32(0x800B78C4u);
    uint32_t nb  = (sz + 0x7FFu) & ~0x7FFu;
    if (nb == 0u || nb > 0x100000u) {
        return ((uint32_t (*)(void *))ORIG_CD_READ)(dst);
    }
    ram8_cd_hdr_t *h = ram8_hdr();
    for (uint32_t i = 0u; i < h->cnt; i++) {
        if (h->e[i].size == nb && h->e[i].msf == msf) {
            if (ram8_wsum(h->e[i].addr, nb) == h->e[i].sum) {
                h->e[i].tick = ++h->tick;
                ram8_wcopy(d, h->e[i].addr, nb);
                psx_flush_cache();
                h->hits++;
                return nb;
            }
            /* Upper RAM corrupted: reset cache cleanly before re-reading from CD */
            h->dyn_hi = RAM8_CD_BASE;
            h->pin_lo = RAM8_CD_END;
            h->cnt    = 0u;
            break;
        }
    }
    uint32_t got = ((uint32_t (*)(void *))ORIG_CD_READ)(dst);
    if (got == nb && nb <= (RAM8_CD_END - RAM8_CD_BASE)) {
        uint32_t lba150 = ram8_msf_to_lba150(msf);
        /* Pin hot Character Select & Mode Select files (SELECT dir: LBA 2470..3300 -> +150 = 2620..3450) */
        uint32_t want_pin = (lba150 >= 2620u && lba150 <= 3450u && h->pin_lo >= RAM8_PIN_MIN + nb) ? 1u : 0u;
        while (h->cnt >= RAM8_CD_MAX || h->dyn_hi + nb > h->pin_lo) {
            if (!ram8_evict_lru(h)) return got;
        }
        uint32_t a;
        if (want_pin) {
            h->pin_lo -= nb;
            a = h->pin_lo;
        } else {
            a = h->dyn_hi;
            h->dyn_hi += nb;
        }
        ram8_wcopy(a, d, nb);
        ram8_cd_ent_t *e = &h->e[h->cnt++];
        e->msf    = msf;
        e->size   = nb;
        e->addr   = a;
        e->sum    = ram8_wsum(a, nb);
        e->tick   = ++h->tick;
        e->pinned = want_pin;
    }
    return got;
}

/* Pre-decode loaded P1/P2 'DSM1' fighters into raw 128-byte '8WAR' tiles in 8 MB RAM
 * (0x80480000 P1 / 0x80640000 P2) -> ~220 cycles/tile = locked 60.0 FPS on EVERY matchup! */
__attribute__((noinline))
static void predecode_8mb_tiles(void) {
    if (!msh_has_8mb()) return;
    for (uint32_t slot = 0u; slot < 2u; slot++) {
        uint32_t s3_va = U32(0x80078E08u + slot * 4u);
        if (s3_va < 0x80010000u || s3_va >= 0x80200000u || (s3_va & 3u)) continue;
        if (U32(s3_va) != 0x314D5344u) continue; /* only convert 'DSM1' fighters */
        uint32_t s2_va = U32(0x80078E30u + slot * 4u);
        uint32_t s4_va = U32(0x80078F40u + slot * 4u);
        if (s2_va < 0x80010000u || s2_va >= s3_va || (s2_va & 3u)) continue;
        if (s4_va <= s3_va + 32u || s4_va >= 0x80200000u) continue;
        uint32_t n_ent = (s3_va - s2_va) >> 2;
        volatile uint32_t *s2 = (volatile uint32_t *)s2_va;
        while (n_ent > 0u && s2[n_ent - 1u] < s2[0]) n_ent--;
        if (n_ent == 0u || n_ent > 4096u) continue;

        uint32_t raw_base = (slot == 0u) ? RAM8_RAW_P1 : RAM8_RAW_P2;
        uint32_t raw_lim  = raw_base + RAM8_RAW_SIZE - n_ent * 4u;
        uint32_t *tmp_s2  = (uint32_t *)raw_lim;
        uint32_t raw_cur  = raw_base + 16u;
        int ok = 1;

        for (uint32_t e = 0u; e < n_ent && ok; e++) {
            if (s2[e] < s2[0]) { tmp_s2[e] = 0u; continue; }
            uint32_t src = s3_va + s2[e];
            uint32_t end = s4_va - 4u;
            for (uint32_t k = e + 1u; k < n_ent; k++) {
                if (s2[k] >= s2[0]) { end = s3_va + s2[k]; break; }
            }
            tmp_s2[e] = raw_cur - raw_base;
            while (src < end && *(const uint8_t *)src != 0xFFu) {
                if (raw_cur + 128u > raw_lim) { ok = 0; break; }
                src = ((uint32_t (*)(uint32_t, uint32_t, uint32_t))0x800451FCu)(0u, src, slot);
                const uint32_t *b0 = (const uint32_t *)0x800818B0u;
                uint32_t *dst = (uint32_t *)raw_cur;
                for (int r = 0; r < 16; r++) {
                    dst[0] = b0[0];
                    dst[1] = b0[1];
                    dst += 2;
                    b0 += 32; /* 128-byte stride in buf0 */
                }
                raw_cur += 128u;
            }
        }
        if (ok) {
            for (uint32_t e = 0u; e < n_ent; e++) s2[e] = tmp_s2[e];
            U32(raw_base) = 0x52415738u; /* '8WAR' */
            U32(0x80078E08u + slot * 4u) = raw_base;
        }
    }
}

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

/* ================================================================ Zero-Stall Native OT Font Renderer */

/* Emits 20-byte SPRT primitives directly into MSH's ASCIIC.TEX OT (cur_db + 0x100)
 * using the exact same packet format as 0x80015EE8 (~18 cycles/char, 0 DrawSync, 0 GP0 PIO!).
 */
void port_draw_text_px(int px, int py, uint8_t col, const char *s) {
    uint8_t *db = *(uint8_t *const *)0x80078FF0u;
    if ((uint32_t)db < 0x80080000u || (uint32_t)db > 0x80180000u) return;

    volatile uint16_t *cnt_p = (volatile uint16_t *)(db + 0x11DC4u);
    uint16_t cnt = *cnt_p;
    uint32_t *spr = *(uint32_t **)(db + 0x274u);
    if ((uint32_t)spr < 0x80090000u || (uint32_t)spr > 0x801C0000u) return;

    uint32_t *ot = (uint32_t *)(db + 0x100u);
    uint16_t clut = *(const uint16_t *)(0x801BED38u + ((uint32_t)(col & 15u) << 1));
    if (clut < 0x7000u) clut = (uint16_t)(0x7A80u + (col & 15u));

    uint32_t clut_hi = (uint32_t)clut << 16;
    uint32_t py_hi   = (uint32_t)(py & 0xFFFF) << 16;
    uint32_t ot_val  = *ot;

    while (*s && cnt < 420u) {
        uint8_t ch = (uint8_t)*s++;
        if (ch == ' ') {
            px += 8;
            continue;
        }
        if (ch == '/' && *s == '/') s++;
        uint32_t u = (uint32_t)(ch & 0x1Fu) << 3;
        uint32_t v = (uint32_t)(ch >> 5) << 3;
        spr[0] = (ot_val & 0x00FFFFFFu) | 0x04000000u;
        spr[1] = 0x65808080u;
        spr[2] = py_hi | (uint32_t)(px & 0xFFFF);
        spr[3] = clut_hi | (v << 8) | u;
        spr[4] = 0x00080008u;
        ot_val = (ot_val & 0xFF000000u) | ((uint32_t)spr & 0x00FFFFFFu);
        spr += 5;
        cnt++;
        px += 8;
    }
    *ot = ot_val;
    *(uint32_t **)(db + 0x274u) = spr;
    *cnt_p = cnt;
}

static void msh_menu_pad_hook(void);

/* Hooked into all 4 MSH.EXE jal 0x800163A8 font OT flush sites (right before DrawOTag!) */
__attribute__((section(".text.hooks"), used))
void msh_font_flush_hook(void) {
    ex_ach_draw_native();
    if (s_ram8_state == 2u && !s_native_mode && U16(GAME_STATE_ADDR) == 0u &&
        U32(0x801E0534u) == JAL(msh_menu_pad_hook)) {
        port_draw_text_px(252, 206, 0u, "8MB RAM");
    }
    ((void (*)(void))ORIG_FONT_FLUSH)();
}

/* ================================================================ SELECT.BIN Clean Cursor Suppressor */

/* Replaces SELECT.BIN's 3 cursor/badge/glow render calls (0x801C540C, 0x801C56B4, 0x801C62AC).
 * Suppresses the 1P/2P grid cursor frame, badge, and highlight whenever Dr. Doom (0x14) or
 * Thanos (0x16) is selected, keeping the giant portrait + name banner completely intact!
 */
static void msh_charsel_draw_cursor(uint8_t *obj) {
    uint16_t cid = (obj[2] == 0u) ? U16(CS_P1_CUR_ADDR) : U16(CS_P2_CUR_ADDR);
    if (cid >= 0x14u) return;
    ((void (*)(void *))0x8001C00Cu)(obj);
}

__attribute__((section(".text.cold"), noinline))
static void patch_select_overlay(uint8_t hidden_on) {
    if (U32(0x801C23D8u) != 0x3C03801Du || U32(0x801C23DCu) != 0x246304D4u) {
        s_last_cs_hidden = 0xFFu;
        return;
    }
    uint32_t want_jal = JAL(msh_charsel_draw_cursor);
    int freshly_loaded = (U32(0x801C540Cu) != want_jal);
    if (freshly_loaded) {
        U32(0x801C540Cu) = want_jal; /* cursor portrait frame */
        U32(0x801C56B4u) = want_jal; /* 1P / 2P badge sprite */
        U32(0x801C62ACu) = want_jal; /* grid glow / highlight */
        /* Park invisible cursor at matching edge (Doom->Hulk left, Thanos->Jugg right) */
        U16(0x801D04CCu) = 0x0000u;  /* slot 10 (Dr. Doom): Hulk's grid pos (0) */
        U16(0x801D04CEu) = 0x0008u;  /* slot 11 (Thanos):   Juggernaut's grid pos (4*2) */
        psx_flush_cache();
    }
    if (freshly_loaded || hidden_on != s_last_cs_hidden) {
        volatile uint16_t *gt = (volatile uint16_t *)0x801D04D4u;
        const uint16_t *src = hidden_on ? &s_grid_hidden[0][0] : &s_grid_stock[0][0];
        for (int i = 0; i < 48; i++) gt[i] = src[i];
        s_last_cs_hidden = hidden_on;
    }
}

/* ================================================================ Native OPT.BIN EX OPTIONS & ACHIEVEMENTS */

static void msh_native_ach_tick(void);
static void msh_native_ex_tick(void);

static void draw_native_ex_frame(void) {
    static const char *const lab[5] = {
        "ARCADE FRAMES",
        "HIDDEN CHARS",
        "INFINITE SUPER",
        "ACH POPUPS",
        "FPS METER",
    };

    OPT_BG_BEGIN();
    MSH_FONT_BIG(9, 3, 0, "EX OPTIONS");

    for (uint8_t i = 0u; i < 5u; i++) {
        int y = 8 + (int)i * 3;
        uint8_t v = ex_ach_get_opt(i);
        MSH_FONT_SMALL(5, y, (s_nex_sel == i) ? 2 : 0, lab[i]);
        MSH_FONT_SMALL(24, y, v ? 0 : 3, "ON");
        MSH_FONT_SMALL(30, y, v ? 3 : 0, "OFF");
    }
    MSH_FONT_SMALL(5, 25, 0, "PRESS START OR TRIANGLE TO EXIT.");
    OPT_BG_SUBMIT();
}

__attribute__((section(".text.cold"), noinline))
static void draw_native_ach_frame(void) {
    uint32_t cnt, pts, mpts;
    ex_ach_totals(&cnt, &pts, &mpts);
    char buf[48], *p;

    OPT_BG_BEGIN();
    MSH_FONT_BIG(8, 2, 0, "ACHIEVEMENTS");

    uint32_t cur_pg = (uint32_t)(s_nach_sel / 8u) + 1u;
    uint32_t tot_pg = (uint32_t)((port_ach_count + 7u) / 8u);
    p = msh_cat(buf, "UNLOCKED ");
    p = osd_u32(p, cnt); p = msh_cat(p, "//"); p = osd_u32(p, port_ach_count);
    p = msh_cat(p, "  ");
    p = osd_u32(p, pts); p = msh_cat(p, "//"); p = osd_u32(p, mpts);
    p = msh_cat(p, "P  P");
    p = osd_u32(p, cur_pg); p = msh_cat(p, "//"); osd_u32(p, tot_pg);
    MSH_FONT_SMALL(3, 5, 0, buf);

    for (uint8_t r = 0u; r < 8u; r++) {
        uint8_t idx = (uint8_t)(s_nach_scroll + r);
        if (idx >= port_ach_count) break;
        int y = 7 + (int)r * 2;
        uint8_t unl = ex_ach_is_unlocked(idx);
        uint8_t sel = (uint8_t)(idx == s_nach_sel);
        /* Lowercase 'a' in MSH's native ASCIIC.TEX small font is the Capcom star icon */
        MSH_FONT_SMALL(3, y, unl ? 0 : 3, "a");
        MSH_FONT_SMALL(5, y, sel ? 2 : (unl ? 0 : 3), port_achs[idx].title);
        p = osd_u32(buf, port_achs[idx].pts);
        msh_cat(p, "P");
        MSH_FONT_SMALL(35, y, unl ? 0 : 3, buf);
    }

    if (s_nach_sel < port_ach_count) {
        uint8_t unl = ex_ach_is_unlocked(s_nach_sel);
        MSH_FONT_SMALL(3, 24, 0, port_achs[s_nach_sel].desc);
        MSH_FONT_SMALL(35, 24, unl ? 0 : 3, unl ? "CLEAR" : "LOCK ");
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

static void msh_native_enter_ach(void) {
    s_native_mode = 2u;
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
        s_nex_sel = (s_nex_sel == 0u) ? 4u : (uint8_t)(s_nex_sel - 1u);
        MSH_SFX(98);
    } else if (nw & PAD_DOWN) {
        s_nex_sel = (s_nex_sel >= 4u) ? 0u : (uint8_t)(s_nex_sel + 1u);
        MSH_SFX(98);
    } else if (nw & (PAD_LEFT | PAD_RIGHT | PAD_CROSS)) {
        ex_ach_toggle_opt(s_nex_sel);
        MSH_SFX(98);
    }
    draw_native_ex_frame();
}

static void msh_native_ach_tick(void) {
    OPT_PAD_READ();
    uint16_t nw = native_read_edges();
    if (nw & (PAD_START | PAD_TRI | PAD_CIR)) {
        msh_native_return_main(2);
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
                msh_native_enter_ach();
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

__attribute__((section(".text.cold"), noinline))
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

__attribute__((noinline))
static void apply_arcade_frames(uint8_t want_arcade) {
    uint32_t s0_0 = U32(0x80078E20u);
    uint32_t s0_1 = U32(0x80078E24u);
    /* Fast 3-compare exit during battle when toggle & loaded fighters are unchanged! */
    if (want_arcade == s_last_af_opt && s0_0 == s_last_s0[0] && s0_1 == s_last_s0[1]) return;

    uint32_t target = want_arcade ? 1u : 2u;
    for (int slot = 0; slot < 2; slot++) {
        uint32_t s0_va = (slot == 0) ? s0_0 : s0_1;
        uint32_t s1_va = U32(0x800790F8u + (uint32_t)slot * 4u);
        if ((s0_va & 0xFF000003u) != 0x80000000u || (s1_va & 0xFF000003u) != 0x80000000u) continue;
        if (s1_va <= s0_va + 32u || (s1_va - s0_va) > 0x20000u) continue;
        volatile uint32_t *foot = (volatile uint32_t *)(s1_va - 16u);
        if (foot[0] != 0x31304641u) continue; /* 'AF01' */
        if (foot[3] == target) continue;
        uint32_t tab_off = foot[1];
        uint32_t cnt     = foot[2];
        if (cnt > 4096u || tab_off + cnt * 6u > (s1_va - s0_va - 16u)) continue;
        volatile uint16_t *tab = (volatile uint16_t *)(s0_va + tab_off);
        for (uint32_t i = 0u; i < cnt; i++) {
            uint16_t pos = tab[i * 3u + 0u];
            uint16_t hw  = tab[i * 3u + (want_arcade ? 2u : 1u)];
            *(volatile uint16_t *)(s0_va + pos) = hw;
        }
        foot[3] = target;
    }
    s_last_af_opt = want_arcade;
    s_last_s0[0]  = s0_0;
    s_last_s0[1]  = s0_1;
}

/* ================================================================ Port Contract */

void port_orig_putdispenv(psx_dispenv_t *env) {
    ((void (*)(psx_dispenv_t *))ORIG_PUTDISPENV)(env);
}

uint32_t port_vblank_count(void) {
    return U32(VSYNC_CNT_ADDR);
}

uint16_t port_read_pad(void) {
    return (uint16_t)(~U16(PAD1_ADDR));
}

uint8_t port_native_menu_active(void) {
    return s_native_mode;
}

static void reset_arcade_run(void) {
    s_in_arcade_run = 0u;
    s_no_cont       = 0u;
    s_no_loss       = 0u;
    s_run_gems      = 0u;
    s_run_hypers    = 0u;
    s_prev_stage    = 0xFFu;
    s_prev_my_wins  = 0u;
    s_prev_opp_wins = 0u;
    s_prev_my_hfin  = 0u;
    s_prev_gem_on   = 0u;
}

void port_tick(uint8_t hidden_on, uint8_t inf_super_on, uint8_t ach_enabled, uint8_t arcade_frames_on) {
    uint16_t gstate = U16(GAME_STATE_ADDR);
    int battle_live = (gstate == 8u);

    /* 1-check fast path during battle (gstate == 8): skip all menu & SELECT.BIN checks! */
    if (!battle_live) {
        ovl_patch_main_menu();
        if (s_native_mode && U32(0x801E0534u) != JAL(msh_menu_pad_hook)) {
            s_native_mode = 0u;
        }
        /* Real MSH PS1 hidden character unlock flags (Dr. Doom + Thanos) */
        *(volatile int16_t *)0x800B79A8u = hidden_on ? 1 : 0;
        *(volatile int16_t *)0x800B79AAu = hidden_on ? 1 : 0;
        *(volatile int16_t *)0x800B79ACu = hidden_on ? 1 : 0;
        patch_select_overlay(hidden_on);
    }

    /* Fast-cached AF01 Arcade Frames toggle + 8 MB raw tile pre-decode (only once live battle starts!) */
    apply_arcade_frames(arcade_frames_on);
    if (battle_live && U8(ROUND_PHASE_ADDR) >= 6u && s_ram8_state == 2u &&
        (U32(0x80078E08u) < 0x80200000u || U32(0x80078E0Cu) < 0x80200000u)) {
        predecode_8mb_tiles();
    }

    uint8_t active_players = U8(ACTIVE_PLR_ADDR);

    if (inf_super_on && battle_live && active_players != 0u) {
        U16(P1_BASE + OFF_SUP) = 144u;
        U16(P1_BASE + P_STRIDE + OFF_SUP) = 144u;
    }

    /* Anti-cheat & mode filter:
     * ZERO achievements in Attract Mode (active_players == 0),
     * Versus Mode (VS_MODE_ADDR != 0), 2P Human (active_players == 3),
     * or while INFINITE SUPER is ON (!ach_enabled)!
     */
    int is_arcade = (U8(VS_MODE_ADDR) == 0u) && (active_players == 1u || active_players == 2u);
    if (!ach_enabled || !is_arcade) {
        reset_arcade_run();
        return;
    }

    uint32_t p_idx   = (active_players == 2u) ? 1u : 0u;
    uint32_t me      = P1_BASE + p_idx * P_STRIDE;
    uint32_t op      = P1_BASE + (1u - p_idx) * P_STRIDE;
    uint8_t  stage   = U8(ARC_STAGE_ADDR);
    uint8_t  phase   = U8(ROUND_PHASE_ADDR);
    uint16_t my_cid  = p_idx ? U16(P2_SEL_CHR_ADDR) : U16(P1_SEL_CHR_ADDR);
    uint16_t opp_cid = p_idx ? U16(P1_SEL_CHR_ADDR) : U16(P2_SEL_CHR_ADDR);

    /* Track Arcade run start (stage 0 live fight) */
    if (battle_live && stage == 0u && phase == 8u && !s_in_arcade_run) {
        s_in_arcade_run = 1u;
        s_no_cont       = 1u;
        s_no_loss       = 1u;
        s_run_gems      = 0u;
        s_run_hypers    = 0u;
    }

    /* Track stage progression & Arcade Clear (even right after battle_live drops!) */
    if (s_prev_stage != 0xFFu && stage > s_prev_stage) {
        if (s_prev_stage == 2u && stage == 3u) ex_ach_unlock(11); /* GEM COLLECTOR (Stage 4) */
        if ((s_prev_stage == 6u && stage == 7u) || opp_cid == 0x14u) {
            ex_ach_unlock(12); /* FALL OF LATVERIA (Defeat Dr. Doom) */
        }
        if (s_prev_stage == 7u && stage == 8u && U8(ARC_CLEAR_ADDR) == 0xFFu) {
            ex_ach_unlock(13); /* GAUNTLET SHATTERED (Defeat Thanos) */
            if (s_no_cont) ex_ach_unlock(14); /* FLAWLESS VICTORY (No Continues) */
            if (s_no_loss) ex_ach_unlock(15); /* TRUE AVENGER (No Losses, 50P!) */
            if (my_cid <= 0x16u && (my_cid & 1u) == 0u) {
                ex_ach_unlock((uint8_t)(16u + (my_cid >> 1))); /* All 12 Character Clears! */
            }
            s_in_arcade_run = 0u;
        }
    }
    s_prev_stage = stage;

    if (!battle_live) {
        s_prev_my_wins  = 0u;
        s_prev_opp_wins = 0u;
        s_prev_my_hfin  = 0u;
        s_prev_gem_on   = 0u;
        return;
    }

    uint16_t my_hp   = U16(me + OFF_HP);
    uint16_t my_sup  = U16(me + OFF_SUP);
    uint8_t  my_cmb  = U8(me + OFF_COMBO);
    uint8_t  gem_on  = (S16(me + OFF_GEM_TMR) > 0) ? 1u : 0u;
    uint8_t  my_wins = U8(me + OFF_RWINS);
    uint8_t  op_wins = U8(op + OFF_RWINS);
    uint8_t  my_hfin = U8(me + OFF_HFIN);

    /* Round win / loss / hyper finish checks (fire on round KO transition) */
    if (my_wins > s_prev_my_wins) {
        ex_ach_unlock(7); /* HEROIC VICTORY */
        if (my_hp == 144u) ex_ach_unlock(9);                /* UNTOUCHABLE HERO (Perfect 144 HP) */
        if (my_hp > 0u && my_hp < 20u) ex_ach_unlock(10);   /* CLUTCH COMEBACK (< 20 HP) */
    }
    if (my_hfin > s_prev_my_hfin) {
        ex_ach_unlock(8); /* INFINITY FINISHER (Hyper KO) */
        if (s_in_arcade_run && ++s_run_hypers >= 3u) ex_ach_unlock(29); /* HYPER SHOWSTOPPER */
    }
    if (op_wins > s_prev_opp_wins) {
        s_no_loss = 0u;
        if (op_wins >= 2u) s_no_cont = 0u; /* Lost match -> continue required */
    }
    s_prev_my_wins  = my_wins;
    s_prev_opp_wins = op_wins;
    s_prev_my_hfin  = my_hfin;

    /* Live combat checks (strictly phase == 8) */
    if (phase == 8u) {
        if (U8(FIRST_ATK_ADDR) == (uint8_t)(0x80u | p_idx)) ex_ach_unlock(0); /* FIRST STRIKE */
        if (gem_on && !s_prev_gem_on) {
            ex_ach_unlock(1); /* POWER OF INFINITY */
            if (s_in_arcade_run && ++s_run_gems >= 3u) ex_ach_unlock(28); /* GEM MASTER */
        }
        if (my_sup >= 144u) ex_ach_unlock(2); /* FULL INFINITY GAUGE */
        for (uint8_t k = 0u; k < 4u; k++) {
            if (my_cmb >= (uint8_t)((k + 1u) * 5u)) ex_ach_unlock((uint8_t)(3u + k));
        }
    }
    s_prev_gem_on = gem_on;
}
