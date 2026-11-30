/* msh_port.c: Marvel Super Heroes (PS1, SLUS_002.57 / MSH.EXE) EX Options + Built-in Achievements port. */
#include "ex_ach.h"

#define ORIG_PUTDISPENV 0x8005EE04u
#define ORIG_DRAWSYNC   0x8005E310u
#define PAD1_ADDR       0x8007F73Au  /* raw InitPAD buffer (~pad1, exact PAD_* bit order!) */
#define ACTIVE_PLR_ADDR 0x800932B1u  /* bit 0 = P1 human, bit 1 = P2 human, 0 = Attract/Demo */
#define P1_HP_ADDR      0x800921E4u
#define P2_HP_ADDR      0x80092414u
#define P1_SUP_ADDR     0x800921E8u
#define P2_SUP_ADDR     0x80092418u
#define P1_SEL_CHR_ADDR 0x800B7BB2u  /* P1 character select ID (0x14=Doom, 0x16=Thanos, 0x18=Anita) */

#define U32(a) (*(volatile uint32_t *)(a))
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
    { "UNSTOPPABLE!",   "WIN AS JUGGERNAUT",          10 },
    { "MAGNETIC FURY",  "WIN AS MAGNETO",             10 },
    { "CHAOS LORD",     "WIN AS SHUMA-GORATH",        10 },
    { "DARK HEART",     "WIN AS BLACKHEART",          10 },
    { "LATVERIA KING",  "WIN AS DR. DOOM (SELECT)",   15 },
    { "MAD TITAN",      "WIN AS THANOS (SEL+RIGHT)",  15 },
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

static uint32_t s_vblanks;
static uint16_t s_prev_p2_hp;
static uint8_t  s_in_round;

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

static void msh_menu_pad_hook(void) {
    if (ex_ach_is_open()) {
        *(volatile uint16_t *)0x801E53E8u = 0u;
        *(volatile uint16_t *)0x801E53ECu = 0u;
        *(volatile uint16_t *)0x801E53F0u = 0u;
        *(volatile uint16_t *)0x801E53F4u = 0u;
        return;
    }
    ((void (*)(void))0x801E3FC8u)();
    uint16_t f0 = *(volatile uint16_t *)0x801E53F0u;
    uint16_t f4 = *(volatile uint16_t *)0x801E53F4u;
    if ((f0 & 0x0100u) || (f4 & 0x0003u)) {
        int16_t cur = *(volatile int16_t *)0x801E53E0u;
        if (cur == 2 || cur == 3) {
            ((void (*)(int))0x80023750u)(100);
            *(volatile uint16_t *)0x801E53F0u = 0u;
            *(volatile uint16_t *)0x801E53F4u = 0u;
            ex_ach_open((cur == 2) ? 2u : 1u);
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
    return (uint16_t)(~(*(volatile uint16_t *)PAD1_ADDR));
}

void port_tick(uint8_t hidden_on, uint8_t inf_super_on, uint8_t ach_enabled) {
    ovl_patch_main_menu();

    volatile uint16_t *p1_hp  = (volatile uint16_t *)P1_HP_ADDR;
    volatile uint16_t *p2_hp  = (volatile uint16_t *)P2_HP_ADDR;
    volatile uint16_t *p1_sup = (volatile uint16_t *)P1_SUP_ADDR;
    volatile uint16_t *p2_sup = (volatile uint16_t *)P2_SUP_ADDR;
    uint8_t  active_players   = *(volatile uint8_t *)ACTIVE_PLR_ADDR;
    uint16_t hp1 = *p1_hp;
    uint16_t hp2 = *p2_hp;
    int in_battle = (hp1 <= 144u && hp2 <= 144u && (hp1 > 0u || hp2 > 0u));

    /* Safe SELECT-only hidden character unlock (NEVER hijacks L1/R1 Heavy Punch/Kick!):
     *   Hold SELECT        = Dr. Doom (0x14)
     *   Hold SELECT + RIGHT = Thanos   (0x16)
     *   Hold SELECT + UP    = Anita    (0x18)
     */
    if (hidden_on && !in_battle && active_players != 0u && !ex_ach_is_open()) {
        uint16_t pad = port_read_pad();
        if (pad & PAD_SELECT) {
            volatile uint8_t *sel = (volatile uint8_t *)P1_SEL_CHR_ADDR;
            if (pad & PAD_RIGHT)   *sel = 0x16u; /* Thanos */
            else if (pad & PAD_UP) *sel = 0x18u; /* Anita */
            else                   *sel = 0x14u; /* Dr. Doom */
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
            uint8_t cid = *(volatile uint8_t *)P1_SEL_CHR_ADDR;
            static const uint8_t cmap[][2] = {
                {0x00,6},{0x02,7},{0x04,8},{0x06,9},{0x08,10},{0x0A,11},
                {0x0C,12},{0x0E,13},{0x10,14},{0x12,15},{0x14,16},{0x16,17}
            };
            for (unsigned i = 0; i < sizeof(cmap)/2; i++) {
                if (cmap[i][0] == cid) { ex_ach_unlock(cmap[i][1]); break; }
            }
        }
    }
    s_prev_p2_hp = hp2;
}
