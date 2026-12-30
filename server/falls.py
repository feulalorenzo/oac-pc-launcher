"""Damage from falling.

The client moves the hero and says how the fall ended: C->S 0x226 (45 bytes, players.MOVE_LEN), after the position u32, u8 1,
f32 speed, 3 f32 direction at the moment of the landing. Seen in the game: 5.5 straight down for a jump on the spot, 22.2 for
14 metres, that is a gravity of 17.3 m/s2: the height comes from there.

The damage was up to the original server. That fall damage was there is certain ("If the player dies due to fall damage, they
will have no choice but to revive at the nearest graveyard", wiki, "Death"; a spell "decreases Falling Damage by 80%"), its
numbers are not written anywhere: ours are those of the servers the game's packets come from (MaNGOS), where nothing happens up
to 14 m and all the life goes at 69, brought to this world's size: a jump is 0.78 m high here and 1.64 there, so half of each.
From 7 m on: 8% at 9 m, 26% at 14, 55% at 22, all of it from 35.
"""
import math
import random
import struct

import chat
import combat
import players
from common import log

LANDING = 0x226
GRAVITY = 17.3
SAFE_M, PER_M, LESS = 6.8, 0.036, 0.2426
SOFT, SOFT_PART = 2246, 0.2         # Blessing of the Mendel Tree: "Decreases Falling Damage by 80%"
SETTLE_S = 4.0              # after a loading the hero drops to the ground by itself
NO_REVIVE = "You died from a fall: you revive at the cemetery."


def height(p):
    """Metres of the fall that ends with this packet, 0 without one."""
    if len(p) != players.MOVE_LEN:
        return 0.0
    speed, _, down, _ = struct.unpack_from("<4f", p, 29)
    v = -speed * down
    return v * v / (2 * GRAVITY) if math.isfinite(v) and v > 0 else 0.0


def share(metres):
    """Part of the whole life that a fall takes."""
    return max(0.0, min(1.0, PER_M * metres - LESS))


def on_land(s, p):
    import arena
    import battlefield
    import duel
    import gs
    import teleport
    h = height(p)
    f = gs.fight(s)
    if h < SAFE_M or f.dead or teleport.landing(s, SETTLE_S) or arena.match_of(s) is not None \
            or battlefield.battle_of(s) is not None:
        return
    part = share(h)
    dmg = max(1, int(f.max_hp * part * (1 if part >= 1 else random.uniform(0.98, 1.02))))
    if SOFT in f.auras.active_buffs():
        dmg = max(1, int(dmg * SOFT_PART))
    d = duel.of(s)
    if d is not None and d.accepted:            # a duel ends before anybody dies
        dmg = min(dmg, f.hp - 1)
    dmg = min(dmg, f.hp)
    log(f"GS {s.hero['name']} falls {h:.1f} m: {dmg} (life {f.hp}/{f.max_hp})")
    if dmg <= 0:
        return
    me = f.hero_guid()
    s.send(0x13e, combat.melee_hit(me, me, dmg), quiet=True)
    f.set_hp(f.hp - dmg)
    f.interrupt("the hero fell")
    if f.dead:
        f.fell = True
        f.hero_died()


def on_revive_here(s):
    """True if the hero cannot revive on the spot: a fall killed it. The client has closed the window by itself at the tap on
    "Revive here": the hero goes to the cemetery at once, without paying."""
    import gs
    if not getattr(s.combat, "fell", False):
        return False
    log("GS revive here: not after a fall")
    chat.system(s, NO_REVIVE)
    gs.on_revive_cemetery(s, b"")
    return True
