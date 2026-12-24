"""Attributes tab of the Character window.

  C->S 0x108 u32 hero, u32 ...   the client asks for the statistics (on opening the tab, then every 0.1 s)
  S->C 0x109 68 x u32/float      0x1400e37c0 -> 0x140082030: copied to +0x8de8 of the hero

Positions (index = byte / 4), from page 0x14018e6b0.. and from tabs 0x140192d10 (melee),
0x140194140 (ranged), 0x140195160 (magic), 0x140191630 (defence). Chances are fractions
(the client multiplies by 100), speeds are in milliseconds.
   0 mana/morale recovery      1 life recovery every 8 s
   2 strength  3 agility  4 stamina  5 wisdom  6 armour
   7 8 9  main hand: min, max damage, ms      12 off hand present (0 = no), 13 14 15 same
  19 attack power  20 f dps    21 hit  22 f % hit  23 critical  24 f % critical  25 f total dps
  26 27 28 ranged: min, max, ms   34 power  35 f dps  32 f % hit  36 critical  37 f %  38 f total dps
  39..44 magic damage bonus (by school)  45 healing  46 hit  48 f %  47 critical  49 f %
  50 f physical reduction   51 52 53 dodge/parry/block  55 56 57 f %  54 block value
  58..63 resistances   64 resilience  65 f   66 67 ?
"""
import struct

import combat
import equipment

FLOATS = {20, 22, 24, 25, 32, 35, 37, 38, 48, 49, 50, 55, 56, 57, 65}
CRIT = 0.15             # combat.Combat.hit
HIT = 1.0               # the hero never misses


def values(c):
    st = equipment.stats(c)
    v = [0] * 68
    mx = combat.hero_max_hp(c)
    v[1] = 4 * max(1, mx // 20)                  # 5% every 2 s out of combat
    v[2], v[3], v[4], v[5] = st[equipment.STR], st[equipment.AGI], st[equipment.STA], st[equipment.WIS]
    v[6] = st["armor"]
    lo, hi = (st["min"], st["max"]) if st["max"] else combat.UNARMED
    ms = combat.attack_ms(c)
    ap = combat.attack_power(c, st)
    v[7], v[8], v[9] = lo, hi, int(ms)
    v[19] = ap
    dps = ((lo + hi) / 2 + ap) * (1 + CRIT * 0.5) / (ms / 1000)
    v[20] = v[25] = dps
    v[22], v[24] = HIT, CRIT
    v[32], v[37] = HIT, CRIT
    v[34] = ap
    r = equipment.ranged(c)
    if r:
        rlo, rhi, rms = r
        rms = rms or combat.HERO_ATTACK_MS
        v[26], v[27], v[28] = rlo, rhi, rms
        v[35] = v[38] = ((rlo + rhi) / 2 + ap) * (1 + CRIT * 0.5) / (rms / 1000)
    v[45] = st[equipment.WIS]
    v[48], v[49] = HIT, CRIT
    v[50] = 1 - combat.armor_factor(c, c.get("level", 1))
    return v


def packet(c):
    return b"".join(struct.pack("<f" if i in FLOATS else "<I", float(x) if i in FLOATS else int(x) & 0xffffffff)
                    for i, x in enumerate(values(c)))
