/* msh_port.c: Marvel Super Heroes (PS1, SLUS_002.57 / MSH.EXE) EX Options + Built-in Achievements port. */
#include "ex_ach.h"

#define ORIG_PUTDISPENV 0x8005EE04u
#define ORIG_DRAWSYNC   0x8005E310u
#define PAD1_ADDR       0x8007F73Au  /* raw InitPAD buffer (~pad1, exact PAD_* bit order!) */
#define P1_HP_ADDR      0x800921E4u
#define P2_HP_ADDR      0x80092414u
#define P1_SUP_ADDR     0x800921E8u
#define P2_SUP_ADDR     0x80092418u
#define P1_SEL_CHR_ADDR 0x800B7BB2u  /* P1 character select ID (0x14=Doom, 0x16=Thanos, 0x18=Anita) */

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
    { "MAD TITAN",      "WIN AS THANOS (L1)",         15 },
};
const uint8_t port_ach_count = (uint8_t)(sizeof(port_achs) / sizeof(port_achs[0]));

static uint32_t s_vblanks;
static uint16_t s_prev_p2_hp;
static uint8_t  s_in_round;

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
    volatile uint16_t *p1_hp  = (volatile uint16_t *)P1_HP_ADDR;
    volatile uint16_t *p2_hp  = (volatile uint16_t *)P2_HP_ADDR;
    volatile uint16_t *p1_sup = (volatile uint16_t *)P1_SUP_ADDR;
    volatile uint16_t *p2_sup = (volatile uint16_t *)P2_SUP_ADDR;
    uint16_t hp1 = *p1_hp;
    uint16_t hp2 = *p2_hp;
    int in_battle = (hp1 <= 144u && hp2 <= 144u && (hp1 > 0u || hp2 > 0u));

    /* Hidden Characters Unlocked (SELECT = Dr. Doom, L1 = Thanos, R1 = Anita on char select) */
    if (hidden_on && !in_battle) {
        uint16_t pad = port_read_pad();
        volatile uint8_t *sel = (volatile uint8_t *)P1_SEL_CHR_ADDR;
        if (pad & PAD_SELECT)      *sel = 0x14u; /* Dr. Doom */
        else if (pad & PAD_L1)     *sel = 0x16u; /* Thanos */
        else if (pad & PAD_R1)     *sel = 0x18u; /* Anita */
    }

    if (inf_super_on && in_battle) {
        *p1_sup = 144u;
        *p2_sup = 144u;
    }

    if (!ach_enabled || !in_battle) {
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
