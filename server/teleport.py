"""Moving the hero to another place (client 4.2.5).

  S->C 0x4d  u64 hero, u16 map, 3 float position (libGame 0x54d818). On the hero's own map the
             client moves it at once (0x54b230) and answers C->S 0x4e (map loaded) as after a real
             map load; on another map it loads that map first.
Graveyards: map_graveyard.tbl (id, x, height, z, facing, ?, map, ?), same columns as 1.3.

Teleporter NPCs (creature flag 0x2000000 at +0x658: the client opens the travel map itself,
libGame 0x2d39f8). Same flow as 1.3 0x15d..0x15f:
  C->S 0x22f (0x59846c)  u32 start, u32 destination: tap on a destination of the map
  S->C 0x230 (0x554f60)  u32 start, u32 destination, u32 price: the confirmation
  C->S 0x231 (0x598618)  u32 start, u32 destination: Yes
Tables teleport_spot (id, name, map, x, y, z, facing, hidden) and t_bus_route (id, from, to, copper
price, ...): the price is the cheapest sum of hops.
"""
import asyncio
import heapq
import math
import random
import re
import struct
import time

import characters
import chat
import tables
import trade
from common import log

GRAVEYARDS = tables.load("map_graveyard")[1]
SPOTS = {r[0]: r for r in tables.load("teleport_spot")[1]}
ROUTES = {}
for _r in tables.load("t_bus_route")[1]:
    ROUTES.setdefault(_r[1], {})[_r[2]] = _r[3]
    ROUTES.setdefault(_r[2], {})[_r[1]] = _r[3]


def route_price(src, dst):
    best, todo = {src: 0}, [(0, src)]
    while todo:
        cost, here = heapq.heappop(todo)
        if here == dst:
            return cost
        if cost > best[here]:
            continue
        for nxt, p in ROUTES.get(here, {}).items():
            if cost + p < best.get(nxt, float("inf")):
                best[nxt] = cost + p
                heapq.heappush(todo, (cost + p, nxt))
    return None


def travel_price(s, src, dst):
    """The route's price; 0 with a Teleport Pass in the bag ("All teleports ... are paid")."""
    import items
    price = route_price(src, dst)
    return 0 if price and items.has_pass(s) else price


def on_ask(s, src, dst):
    price = travel_price(s, src, dst)
    log(f"GS travel {src} -> {dst}: price {price}")
    if price is not None and dst in SPOTS:
        s.send(0x230, struct.pack("<III", src, dst, price))


def on_confirm(s, src, dst):
    import loot
    price, spot = travel_price(s, src, dst), SPOTS.get(dst)
    if price is None or spot is None:
        log(f"GS travel {src} -> {dst}: no route")
        return
    import exhaustion
    if exhaustion.closed(s, spot[2]):
        return
    if loot.money(s.hero) < price:
        log(f"GS travel {src} -> {dst}: needs {price} copper")
        chat.system(s, "You don't have enough money for this journey.")
        return
    loot.give_money(s, -price)
    log(f"GS travel to {spot[1]} (map {spot[2]}) for {price} copper")
    go(s, spot[2], spot[3:6])


def nearest_graveyard(map_id, pos):
    rows = [r for r in GRAVEYARDS if r[6] == map_id]
    if not rows:
        return None
    return min(rows, key=lambda r: (r[1] - pos[0]) ** 2 + (r[3] - pos[2]) ** 2)


def cemetery(c):
    """The graveyard for the hero where it is now; from a dungeon or a map without any, the nearest to the way out."""
    import dungeon
    here = c.get("map", 1)
    g = None if here in dungeon.DUNGEON_MAPS else nearest_graveyard(here, c.get("pos", [0, 0, 0]))
    if g is None:
        out = way_out(c)
        g = nearest_graveyard(out[2], out[3:6]) if out is not None else None
    return g


BREAK_AWAY_S = 600          # wiki, Tips and Tricks: "This will not work in combat and it has a 10min cooldown"
NOT_READY, NOT_HERE, IN_COMBAT = 0x200b, 0x201e, 0x20c9     # "Spell is not ready.", "You can't do this in the current
ALERT = 4                                                   # area.", "You can't do this while in combat."; the colour


def in_combat(s):
    """The line "You can't do this while in combat." on the screen."""
    s.send(0x834, struct.pack("<III", IN_COMBAT, ALERT, 4000), relay=False)


def break_away(s):
    """Options > Help > "Break Away" (C->S 0x513, empty): who is stuck goes to the nearest cemetery. The client checks
    nothing and expects no answer: a refusal is a line on the screen, over the menu (0x834, texts of the client)."""
    import arena
    import combat
    import gs
    c, f = s.hero, gs.fight(s)
    if arena.match_of(s) is not None:
        s.send(0x834, struct.pack("<III", NOT_HERE, ALERT, 4000), relay=False)
        return
    if leaving(s):
        return
    if f.dead:                  # as "Revive from cemetery", for who has no window to tap (our choice)
        gs.on_revive_cemetery(s, b"")
        return
    if f.fighting or time.monotonic() - f.last_hit < combat.PEACE_S:
        in_combat(s)
        return
    left = c.get("break_away", 0) + BREAK_AWAY_S - time.time()
    if 0 < left <= BREAK_AWAY_S:
        s.send(0x834, struct.pack("<III", NOT_READY, ALERT, 4000), relay=False)
        chat.system(s, f"Break Away can be used again in {math.ceil(left / 60)} min.")
        return
    g = cemetery(c)
    if g is None:
        return
    x, y, z = c["pos"]
    log(f"GS break away: {c['name']} from map {c.get('map', 1)} ({x:.1f}, {y:.1f}, {z:.1f}) to graveyard {g[0]}")
    c["break_away"] = int(time.time())
    characters.update(c["id"], break_away=c["break_away"])
    go(s, g[6], (g[1], g[2], g[3]))


def go(s, map_id, pos, then=None, arena=False):
    """Sends the hero to map_id/pos; then() runs when the client reports the place is loaded."""
    import arena as arenas
    import dungeon
    import exhaustion
    import instances
    import pets
    import mounts
    import players
    if arenas.match_of(s) is not None and not arena:
        log("GS teleport: not from an arena")
        return
    mounts.of(s).dismount("teleport")     # the client's hero arrives on foot
    pets.of(s).dismiss("teleport")
    if not arena and (dungeon.too_low(s, map_id) or exhaustion.closed(s, map_id)):
        return
    map_id, pos = dungeon.entry(s.hero, map_id, pos)
    c = s.hero
    same = map_id == c.get("map", 1)
    if not same:
        trade.leave(s)
        players.leave(s)             # back when the new map is loaded (gs.on_load_map_finish)
    c["map"], c["pos"] = instances.place(s, map_id), [float(v) for v in pos]
    characters.update(c["id"], map=int(map_id), pos=c["pos"])
    s.teleport_then, s.left = (same, then), time.monotonic()
    log(f"GS teleport to map {map_id} ({pos[0]:.1f}, {pos[1]:.1f}, {pos[2]:.1f})")
    if not same:                 # leaving the map (0x54da74): the client forgets its creatures and ground objects, which
        s.send(0x50, struct.pack("<QI", s.hero_guid, map_id))   # it otherwise keeps, and updates, for the whole session
    s.send(0x4d, struct.pack("<QH3f", s.hero_guid, map_id, *c["pos"]))


def leaving(s):
    """Has the hero been sent elsewhere, and the client has not answered yet? (at most a minute)"""
    return getattr(s, "teleport_then", None) is not None and time.monotonic() - getattr(s, "left", -1e9) < 60


def landing(s, settle):
    """Is the hero being moved, or there for less than settle seconds? (the client answers 0x4e a moment
    before its map is really ready)"""
    return getattr(s, "teleport_then", None) is not None or time.monotonic() - getattr(s, "landed", -1e9) < settle


def on_loaded(s):
    """C->S 0x4e after a teleport. True if it was a move on the same map (nothing else to send)."""
    pending = getattr(s, "teleport_then", None)
    if pending is None:
        return False
    s.teleport_then = None
    s.landed = time.monotonic()
    same, then = pending
    if not same:
        return False if then is None else (then() or False)
    if then is not None:
        then()
    return True


# --- NPC dialog menus (String_Menu): teleports offered as menu options --------------------------
# C->S 0x516 u64 npc (the speech-bubble button next to the target) -> S->C 0x517 u64 npc, u32 menu
# (creature_proto col 56; handler 0x55eca8 opens UImgr+0x338). An option <link_menu=-1,...,script=N>
# sends C->S 0x518 u64 npc, u32 N, u32; a <teleport=N,topzone,x,y,z,o,moneytype,moneycount> tag of
# the same menu says where it goes (1.3 0x60c / 0x60d / 0x60e). A menu with options is not shown at
# once: the client asks C->S 0x510 u64 npc and waits for S->C 0x511 u8 ok, u64 npc (on_menu_check).
PROTO = {r[0]: r for r in tables.load("creature_proto")[1]}
MENUS = {r[0]: r[1] for r in tables.load("String_Menu_en")[1]}
CHAT_MENU_ROWS = {r[0]: r for r in tables.load("chat_menu")[1]}
CHAT_MENU = {k: r[1] for k, r in CHAT_MENU_ROWS.items()}   # 4.2.5: proto menu -> String_Menu id
_GO_TO = re.compile(r"(?:take|teleport) you (?:to|back to) (?:the )?(?:town of |village of |city of )?([A-Z][\w']+)")
ZONE_MAP = {r[0]: r[3] for r in tables.load("zones")[1]}
_TAG = re.compile("\x12teleport=([^\x13]*)")


def menu_of(entry):
    p = PROTO.get(entry)
    return p[56] if p and isinstance(p[56], int) else 0


def menu_text(menu):
    """In 4.2.5 the proto's menu id goes through chat_menu (col 1) to String_Menu."""
    return MENUS.get(CHAT_MENU.get(menu, menu), "")


def spot_named_in(text, map_id):
    """Dialog teleporters of 4.2.5 have no <teleport> tag: "I can take you to the town of Silence"
    -> the teleport_spot whose name has the same root ("HF-Silent town")."""
    m = _GO_TO.search(text)
    if not m:
        return None
    root = m.group(1).lower()[:5]
    found = [r for r in SPOTS.values() if root in r[1].lower() and not r[7]]
    found.sort(key=lambda r: r[2] != map_id)
    return found[0] if found else None


def menu_teleports(menu):
    out = {}
    for m in _TAG.finditer(menu_text(menu)):
        kv = dict(part.split("=", 1) for part in ("teleport=" + m.group(1)).split(",") if "=" in part)
        try:
            out[int(kv["teleport"])] = {k: float(v) for k, v in kv.items()}
        except (KeyError, ValueError):
            pass
    return out


def on_talk(s, cr):
    menu = menu_of(cr.entry)
    log(f"GS NPC {cr.entry} talk: menu {menu}: {menu_text(menu)[:60]!r}")
    # the client looks the id up in String_Menu directly (0x4619d4 -> 0x81ce24)
    s.send(0x517, struct.pack("<QI", cr.guid, CHAT_MENU.get(menu, menu)))


_OPTION = re.compile("\x12link_menu=([^\x13]*)\x13([^\x12]*)")
# the "town center" teleport_spot rows of 4.2.5 ("Silence to Silence", "Cliffwatch to Silence"...):
# where a Teleport Master's "I am lost. Can you give me a ride to the town center?" leads
TOWN_CENTERS = [r for r in SPOTS.values() if 222 <= r[0] <= 253]


def option_text(menu, link=None, script=None):
    for m in _OPTION.finditer(menu_text(menu)):
        kv = dict(part.split("=", 1) for part in m.group(1).split(",")[1:] if "=" in part)
        target = m.group(1).split(",")[0]
        if (link is not None and target == str(link)) or (script is not None and kv.get("script") == str(script)):
            return m.group(2)
    return ""


_IF_QUEST = re.compile("\x12has_quest=(\\d+)\x13(.*?)\x12/has_quest\x13", re.S)


def answers(menu, n):
    """The quests the option n of a dialog is for (the client shows it only while they are in the log)."""
    return [int(q) for q, part in _IF_QUEST.findall(menu_text(menu)) for m in _OPTION.finditer(part)
            if str(n) in (m.group(1).split(",")[0], dict(x.split("=", 1) for x in m.group(1).split(",")[1:] if "=" in x).get("script"))]


def nearest(rows, map_id, pos):
    rows = [r for r in rows if r[2] == map_id]
    return min(rows, key=lambda r: (r[3] - pos[0]) ** 2 + (r[5] - pos[2]) ** 2) if rows else None


def set_base(s, cr):
    """Teleport Master: "OK, establish a base here": the hero's base becomes this town center."""
    spot = nearest(TOWN_CENTERS, s.hero.get("map", 1), cr.pos) or nearest(SPOTS.values(), s.hero.get("map", 1), cr.pos)
    if spot is None:
        return
    s.hero["base"] = spot[0]
    characters.update(s.hero["id"], base=spot[0])
    log(f"GS base set: {spot[1]}")


def on_menu_link(s, cr, link, page):
    """C->S 0x518 kind 1: a <link_menu=N> option whose page the client does not have. The page id
    is chat_menu col N of the NPC's menu; when String_Menu has it the server sends it (0x517),
    otherwise (4.2.5 Teleport Masters, page 3098) a "ride to the town center" is done here."""
    menu = menu_of(cr.entry)
    row = CHAT_MENU_ROWS.get(menu)
    target = row[link] if row and 0 < link < len(row) else 0
    if target and MENUS.get(target):
        s.send(0x517, struct.pack("<QI", cr.guid, target))
        return
    text = option_text(menu, link=link).lower()
    if "town center" in text:
        spot = nearest(TOWN_CENTERS, s.hero.get("map", 1), cr.pos)
        if spot is not None:
            log(f"GS NPC {cr.entry}: ride to the town center ({spot[1]})")
            go(s, spot[2], spot[3:6])
            return
    log(f"GS NPC {cr.entry}: link {link} (page {target}) not handled")


def on_menu_check(s, cr):
    """C->S 0x510 -> S->C 0x511 u8 ok, u64 npc (handler 0x55ed64 -> 0x4628b8): with ok = 1 and the
    same npc the client shows the menu it parsed from 0x517 (UImgr+0x338, 0x5f8e20)."""
    s.send(0x511, struct.pack("<BQ", 1, cr.guid))


TABLET_MENU, EXCITED, LIVING = 935, 7538, 11316     # chat_menu row of NPC 5095 (map 13), items
TABLET_SWAPS = {1: 1, 2: 5, 3: 10}                  # its options: that many of the ones for the others


def swap_tablets(s, script):
    import items
    n = TABLET_SWAPS.get(script)
    have = [x for x in items.carried(s.hero) if x["entry"] == EXCITED]
    if n is None or sum(x.get("count", 1) for x in have) < n:
        log(f"GS tablets: {n} Excited Tablets needed")
        return
    left = n
    for x in sorted(have, key=lambda x: x.get("count", 1)):
        k = min(left, x.get("count", 1))
        if k:
            items.take(s, x, k)
            left -= k
    if not items.give(s, LIVING, n):        # no room: they come back
        items.give(s, EXCITED, n)
        log("GS tablets: no room in the bag")


# Dialog options of NPCs that take the hero somewhere: (creature, script) -> teleport_spot. The tables have the
# question and the places, not which goes with which: matched by what they say.
RIDES = {
    (3159, 1): 68, (3171, 1): 66, (3171, 2): 68, (3250, 1): 68, (3250, 2): 67,      # Hanging Gardens: Sinskaald,
    (3251, 1): 66, (3251, 2): 67, (3158, 1): 66,                                    # Sandcliff, Peak Palace
    (3575, 1): 76,                          # Eidolon's Horizon
    (2469, 1): 34, (3607, 1): 80,           # out of the lava cave; to the camp at the Shadow Gate
    (3692, 1): 79, (3905, 1): 88,           # Greenmont -> Shadow Gate; to find Kran
    (4362, 1): 121,                         # out of The Insane in Arcadian
    (4848, 1): 134, (4797, 1): 135,         # Greenmont <-> Black Market
    (4753, 1): 122, (4757, 1): 122, (4758, 1): 122, (4802, 1): 122, (4803, 1): 122,     # Amusement Park
    (5038, 1): 175, (5206, 1): 202, (5947, 1): 194, (5966, 1): 194, (6173, 1): 201,     # the festivals
    (6581, 2): 190, (6546, 2): 190, (6621, 2): 190, (7458, 1): 190,
}


def on_menu_script(s, cr, script):
    import loot
    menu = menu_of(cr.entry)
    if menu == TABLET_MENU:
        swap_tablets(s, script)
        return
    ride = SPOTS.get(RIDES.get((cr.entry, script)))
    if ride is not None:
        log(f"GS NPC {cr.entry}: travel to {ride[1]}")
        go(s, ride[2], ride[3:6])
        return
    t = menu_teleports(menu).get(script)
    if t is None and "establish a base" in option_text(menu, script=script).lower():
        set_base(s, cr)
        return
    if t is None:
        spot = spot_named_in(menu_text(menu), s.hero.get("map", 1)) if script == 1 else None
        if spot is None:
            log(f"GS NPC {cr.entry}: action {script} not handled")
            return
        log(f"GS NPC {cr.entry}: travel to {spot[1]}")
        go(s, spot[2], spot[3:6])
        return
    import exhaustion
    map_id = ZONE_MAP.get(int(t.get("topzone", 0)), s.hero.get("map", 1))
    if exhaustion.closed(s, map_id):
        return
    price = int(t.get("moneycount", 0))
    if loot.money(s.hero) < price:
        log(f"GS teleport from dialog: needs {price} copper")
        chat.system(s, "You don't have enough money for this journey.")
        return
    if price:
        loot.give_money(s, -price)
    go(s, map_id, (t.get("x", 0.0), t.get("y", 0.0), t.get("z", 0.0)))


# --- Portals on the ground (staticobject_proto kind 102: invisible zones / glowing circles) ------
# The client sends nothing when the hero walks into one: the server watches the hero's position
# (0x223/0x224) as in 1.3. Where each portal leads is not in the tables; it comes from the name of the
# object (String_StaticObject: "map_to_Final_Seal_dungeon", "to_coral_2"...) and those of the teleport_spot
# rows: (map, object proto) -> teleport_spot, or several of them: one by chance.
PORTALS = {
    (1, 181): 35, (13, 180): 36,            # High Forest <-> Greenmont (main city)
    (1, 206): 43, (15, 205): 44,            # Swamp Eye: entrance / exit
    (1, 209): 46, (14, 208): 45,            # Knahswahs
    (4, 220): 48, (17, 219): 49,            # Eristar Temple (219 also from the throne)
    (4, 284): 53, (18, 285): 54,            # Sailen: The Lower City
    (4, 307): 60, (19, 306): 61,            # Sailen: The Palace
    (19, 308): 62, (19, 309): 63,           # Sailen Palace: well <-> path
    (20, 332): 65, (20, 331): 64,           # Caligula Skygarden: to the king / away from him
    (22, 350): 77,                          # Eidolon's Horizon -> map
    (22, 338): 75, (22, 336): 74, (22, 337): 72,
    (22, 364): 71, (22, 365): 73,
    (1, 462): 120, (1, 465): 120,           # Silence: The Insane in Arcadian (the circle by the town)
    (29, 462): 121,                         # ... and back to Silence
    (6, 435): 114, (25, 434): 115,          # Ziggurat
    (6, 437): 117,                          # Abyss
    (13, 522): 126,                         # Ruin of Vliya
    (1, 659): 152,                          # Flare Risen: Chasing Shadow
    (45, 1135): 331, (62, 1136): 332,       # Ghost dungeon
    (38, 930): 221, (50, 929): 220,         # New Land: Eve
    (50, 927): 218, (50, 928): 219,         # ... from a boss to the other
    (26, 444): 118, (26, 436): 116, (26, 445): 116,     # Abyss: to Mechanical Origin / out
    (4, 351): 76,                           # Eidolon's Horizon
    (1, 543): 132, (34, 544): 133, (34, 559): 133,      # Khalin's Rebirth
    (51, 982): 284, (53, 983): 285,         # Treasure Cave
    (51, 1047): 307, (55, 1048): 308, (55, 1063): 308,  # Reptilia's Trove
    (6, 1114): 322, (59, 1115): 323,        # Manaprism Laboratory
    (59, 1100): 319, (59, 1101): 318, (59, 1102): 317,  # ... its three doors
    (1, 678): 140, (38, 633): 141,          # High Forest <-> Flare Island
    (13, 1027): 288, (51, 1033): 303,       # Greenmont <-> Coral coast of the Dragonborn World
    (38, 1028): 289, (51, 1034): 304,       # Sanctuary <-> Coral coast
    (51, 1029): 295, (51, 1030): 296,       # Grey Market -> Sanctuary / Greenmont
    (51, 993): 286, (54, 1026): 287, (54, 994): 287,        # Sommen, the Altar of Failure
    (51, 1071): 309, (56, 1072): 310,       # The Distorted Demesne
    (51, 1085): 314, (58, 1086): 315,       # The Final Seal
    (13, 1131): 327, (61, 1132): 328,       # Return to the Manaprism Laboratory
    (61, 1133): 329,                        # ... to its second boss
    (6, 406): 99, (23, 407): 100,           # Under Realm <-> Polynia
    (23, 414): 101, (23, 415): 102,         # Moor <-> Generator's Temple
    (23, 498): 123, (31, 499): 124,         # Field trials
    (13, 524): 127, (33, 525): 128, (33, 535): 130, (33, 625): 128,     # Fate of Collapse
    (32, 523): 125, (32, 627): 125,         # Ruin of Vliya: out
    (4, 672): 162, (40, 673): 163, (40, 675): 163,      # Into the Darkness
    (40, 899): 211, (40, 900): 212,         # ... its hidden boss
    (4, 712): 165, (41, 713): 166, (41, 714): 166,      # Burn Out the Night
    (39, 653): 153, (39, 662): 153,         # Chasing Shadow: out
    (23, 737): 177, (42, 738): 178,         # Stardust Realm
    (42, 757): 191, (42, 758): 192,         # ... to Nigel, to Lu Yunfei
    (14, 746): 45, (19, 904): 61, (29, 477): 121,       # other ways out: Knahswahs, the Palace, Arcadian
    (25, 439): 115,                         # Ziggurat: out
    # Not here: 621 of the Ziggurat, kept shut by a hidden "T3_Boss_Teleport_Hider". It leads to an empty room whose way
    # back (626) hangs over the void; its boss, Emblemach, stands in the main hall (lostbosses.py)
    # places of the festivals
    (1, 541): 122, (51, 541): 122, (30, 545): 131,      # Amusement Park, and its paths
    (30, 612): 137, (30, 617): 122, (30, 618): 137, (30, 741): 182, (30, 742): 181, (46, 814): 197,
    (6, 655): 157, (37, 645): 155,          # Halloween: Ghost Castle
    (4, 855): 204, (48, 856): 205,          # Thanksgiving: the Oven
    (4, 1073): 311, (57, 1074): 312,        # Christmas: Frostwind Keep
    (1, 1083): 213, (49, 917): 217,         # Valley of Dreams
    (49, 922): (215,), (49, 913): (215,),   # ... the door of its altar (altar() says where it leads); 913 is walled in
    (1, 1095): 320, (60, 1096): 321,        # Easter: Bunny Battle
    (13, 943): 262, (52, 732): 190, (52, 947): (263, 264),              # Reverie
    (13, 731): 171, (43, 732): 190,         # Seven Pagoda, floor by floor
    (43, 750): 183, (43, 751): 184, (43, 752): 185, (43, 753): 186, (43, 754): 187, (43, 755): 188,
    (43, 756): 189, (43, 1123): (324, 325), (13, 1129): 326,
}
# teleport_spot 317 has the wrong sign: z = 353 is out of the laboratory
if 317 in SPOTS and SPOTS[317][5] > 0:
    SPOTS[317] = SPOTS[317][:5] + type(SPOTS[317])([-SPOTS[317][5]]) + SPOTS[317][6:]
# Not here: object 722, invisible, at the start of eight dungeons (29, 32, 33, 34, 39..42), a few steps from the arrival.
# It is no way out: in Fate of Collapse it stands in the middle of the only corridor.
# How near one must go (m on the x/z plane): staticobject_spawns col 15, the original value. It goes from 1 to 20: the gates
# of Greenmont have 20, their middle is behind the houses where nobody can walk. No teleport_spot lies inside one.
# Ours: 2.5 for the few without a value, and as the least (the position comes a few times a second).
PORTAL_RADIUS, PORTAL_RADIUS_MAX = 2.5, 20.0        # more: only the mushrooms of the Amusement Park (48), taken as 2.5
PORTAL_HEIGHT = 8.0
# Passages inside a dungeon that are not in teleport_spot: key -> (key, name, map, x, y, z).
# The rooms of the Treasure Cave are walled off: two zones face each other across every wall (their names:
# treasure_1l_to_2l, treasure_back_2l_to_1l...). Each one leads to the other; the height is that of the floor.
_CAVE = [((732.6, 12.6, -512.4), (724.5, 11.0, -511.8)), ((729.0, 11.2, -546.6), (724.2, 11.1, -550.5)),
         ((693.3, 11.1, -514.8), (686.4, 11.6, -514.2)), ((695.1, 11.1, -544.2), (685.5, 11.6, -547.5)),
         ((654.3, 11.6, -514.8), (646.2, 11.3, -517.2)), ((656.1, 11.7, -546.3), (645.3, 11.3, -549.0)),
         ((614.4, 11.3, -518.1), (609.6, 10.7, -528.0)), ((615.9, 11.3, -547.5), (609.0, 10.7, -540.3))]
PASSAGES = {}
for _n, (_a, _b) in enumerate(_CAVE):
    PASSAGES[f"cave{_n}"] = (f"cave{_n}", "Treasure Cave, next room", 53, *_b)
    PASSAGES[f"cave{_n}back"] = (f"cave{_n}back", "Treasure Cave, room before", 53, *_a)
# Eidolon's Horizon: a script of the original opened the way from the first part to the second (spots 71, left,
# and 73, right). Our estimate: it is where Healique stands, left and right of its place, once it has fallen.
HEALIQUE = 23230            # creature_spawns
_AFTER_HEALIQUE = {71: (-165.0, 73.6, 1412.3), 73: (-154.0, 73.6, 1412.3)}
for _n, _p in _AFTER_HEALIQUE.items():
    PASSAGES[f"healique{_n}"] = (f"healique{_n}", *SPOTS[_n][1:]) if _n in SPOTS else None


def leads_to(map_id, proto):
    """The teleport_spot ids a portal can lead to."""
    spot = PORTALS[(map_id, proto)]
    return spot if isinstance(spot, tuple) else (spot,)


# The ways into the places of the festivals: their lights shine only while the festival lasts (staticobject_proto col 19),
# those inside the places always. Out of season the way still works (our choice: else Seven Pagoda, the Amusement Park...
# would be shut most of the year) but, as nobody can see it, only for who stands still on it for a moment.
WORLD_MAPS = {1, 4, 6, 13, 51}
STAND_S = 3.0


def festival(map_id, proto):
    """The festival a way in belongs to, 0 if none."""
    import objects
    return objects._PROTO[proto][19] if map_id in WORLD_MAPS and proto in objects._PROTO else 0


def _portal_spawns():
    """[(map, position, where it leads, radius)]"""
    import objects
    import dungeon

    def radius(r):
        return max(r[15], PORTAL_RADIUS) if r[15] <= PORTAL_RADIUS_MAX else PORTAL_RADIUS
    objects.SHOWN.update(proto for m, proto in PORTALS if not festival(m, proto))
    found = [(r[2], (r[3], r[4], r[5]), PORTALS[(r[2], r[1])], radius(r)) for r in objects._SPAWNS
             if (r[2], r[1]) in PORTALS and set(leads_to(r[2], r[1])) <= SPOTS.keys()]
    for n, (a, b) in enumerate(_CAVE):
        found += [(53, a, f"cave{n}", PORTAL_RADIUS), (53, b, f"cave{n}back", PORTAL_RADIUS)]
    found += [(22, p, f"healique{n}", PORTAL_RADIUS) for n, p in _AFTER_HEALIQUE.items() if n in SPOTS]
    # the legendary copy of a dungeon has no objects of its own (map 16): the same way out
    return found + [(dungeon.LEGEND_MAP[m], *rest) for m, *rest in found if m in dungeon.LEGEND_MAP]


_PORTAL_SPAWNS = _portal_spawns()


def portal_at(map_id, pos):
    x, y, z = pos
    for m, (px, py, pz), spot, radius in _PORTAL_SPAWNS:
        if m == map_id and (px - x) ** 2 + (pz - z) ** 2 <= radius ** 2 and abs(py - y) <= PORTAL_HEIGHT:
            return spot
    return None


def shut_passage(s, spot):
    """The passages behind Healique work when it is dead, or for who has beaten it and is not fighting it."""
    if not str(spot).startswith("healique"):
        return False
    import bosses
    import dungeon
    import gs
    import world
    legend = dungeon.is_legend(s.hero, 22)
    cr = world.get(HEALIQUE, legend, s.hero.get("map", 1))
    if cr is None or cr.dead:
        return False
    beaten = s.hero.get("bosses_fallen", {}).get("22L" if legend else "22", ())
    return bosses.name(cr) not in beaten or cr.guid in gs.fight(s).aggro


# Valley of Dreams. In Normal mode there is only Wu Kong. In Legend the texts of three items say that each one, sacrificed
# at the heart altar, opens the way to one of the bosses; their spells carry the id of the zone before its door (922).
# Ours: the way stays open for three minutes (time of the zones in staticobject_proto) to the whole group.
VALLEY, ALTAR = 49, (215,)
OFFERINGS = {16718: (215, "Plentiful Mountain"), 16719: (214, "Blistering Mountain"), 16720: (216, "Boneyard")}
OPEN_S = 180
ALTAR_REACH = 10.0


def at_altar(c):
    """Near enough for a sacrifice: wider than the door (5 m), or who comes back while the way is still open would go
    through it again before a new sacrifice could turn it elsewhere."""
    if c.get("map", 1) != VALLEY:
        return False
    x, y, z = c.get("pos", (0, 0, 0))
    return any(m == VALLEY and spot == ALTAR and math.hypot(px - x, pz - z) <= ALTAR_REACH and abs(py - y) <= PORTAL_HEIGHT
               for m, (px, py, pz), spot, _ in _PORTAL_SPAWNS)


def sacrifice(fight, spell, on):
    """The use of one of the three items (itemfx.SCRIPTS)."""
    import dungeon
    import group
    s = fight.s
    if not at_altar(s.hero):
        chat.system(s, "This can only be sacrificed at the heart altar of the Valley of Dreams.")
        return False
    if not dungeon.is_legend(s.hero, VALLEY):
        chat.system(s, "The altar takes sacrifices only in Legend mode.")
        return False
    spot, place = OFFERINGS[spell]
    for x in group.mates(s):
        x.valley = (spot, time.monotonic() + OPEN_S)
        if x.hero.get("map", 1) == VALLEY:
            x.portal_armed = True
            chat.system(x, f"The path to the {place} is open: step through the door.")
    return "used up"


def altar(s):
    """Where the door of the altar leads this hero, None if it is shut."""
    import dungeon
    if not dungeon.is_legend(s.hero, VALLEY):
        return ALTAR[0]
    spot, until = getattr(s, "valley", (None, 0))
    if spot is not None and time.monotonic() < until:
        return spot
    chat.system(s, "The door is shut. Sacrifice a Tasty Peach, a Bloody Heart or a Nose Ring here to open it: Liu Yao, "
                   "by the entrance, trades them for Rattle-Drums.")
    return None


def unlit(map_id, pos):
    """Is this the way into a festival that is not on?"""
    import objects
    x, y, z = pos
    for r in objects._SPAWNS:
        if r[2] == map_id and (map_id, r[1]) in PORTALS and festival(map_id, r[1]) \
                and (r[3] - x) ** 2 + (r[5] - z) ** 2 <= max(r[15], PORTAL_RADIUS) ** 2 and abs(r[4] - y) <= PORTAL_HEIGHT:
            return not objects.festival_on(festival(map_id, r[1]), light=True)
    return False


async def stand_still(s, spot):
    """The hero is on an unlit way: it goes through if it stays there."""
    chat.system(s, f"The festival is not on, but the way is still here: stand still for {STAND_S:.0f} seconds to go through.")
    m, last, since = s.hero.get("map", 1), tuple(s.hero["pos"]), time.monotonic()
    while True:
        await asyncio.sleep(0.5)
        pos = tuple(s.hero["pos"])
        if s.hero.get("map", 1) != m or portal_at(m, pos) != spot or getattr(s, "teleport_then", None) is not None:
            return
        if math.dist(pos, last) > 0.5:
            last, since = pos, time.monotonic()
        elif time.monotonic() - since >= STAND_S:
            break
    through(s, spot)


def way_out(c):
    """Where the exit of the hero's dungeon leads; the hero's base for those with no exit of their own."""
    import dungeon
    here = c.get("map", 1)
    here = next((n for n, legend in dungeon.LEGEND_MAP.items() if legend == here), here)
    for m, proto in PORTALS:
        spot = leads_to(m, proto)[0]
        if m == here and spot in SPOTS and SPOTS[spot][2] not in dungeon.DUNGEON_MAPS:
            return SPOTS[spot]
    return SPOTS.get(c.get("base")) or (TOWN_CENTERS[0] if TOWN_CENTERS else None)


# Ruin of Vliya and others hang in the air: who falls lands on the land under the dungeon, with no way back. Original: the
# client leaves the camera where it is when the hero sinks into the clouds (0x2d907c) and only the revival (0x92) frees it:
# the fall kills. How deep is our choice. Who revives on the spot stands where it was before the fall (our choice too).
FALL_DEPTH = 20.0
_bottom = {}


def bottom(map_id):
    """The height under which a dungeon has nothing (None outside the dungeons)."""
    import dungeon
    if map_id not in dungeon.DUNGEON_MAPS:
        return None
    map_id = int(map_id)
    if map_id not in _bottom:
        import objects
        import world
        ys = [r[4] for r in world.spawns(map_id)] + [r[4] for r in objects._SPAWNS if r[2] == map_id]
        ys += [r[4] for r in SPOTS.values() if r[2] == map_id] + [dungeon.MAP_INFO[map_id][6]]
        _bottom[map_id] = min(ys) - FALL_DEPTH
    return _bottom[map_id]


def fallen(s):
    """Out of the bottom of a dungeon: the hero dies. Else remembers where it stands."""
    m, pos = s.hero.get("map", 1), tuple(s.hero["pos"])
    low = bottom(m)
    if low is None:
        s.stood = None
        return False
    if pos[1] < low:
        import gs
        if not gs.fight(s).dead:
            log(f"GS fell out of the dungeon, height {pos[1]:.0f}")
            gs.fight(s).set_hp(0)
            gs.fight(s).hero_died()
        return True
    now, stood = time.monotonic(), getattr(s, "stood", None)
    if stood is None or stood[0] != m:
        stood = s.stood = [m, None, None, pos, now]        # map, place to go back to, newer place, last position, when
    flat = math.hypot(pos[0] - stood[3][0], pos[2] - stood[3][2])
    if abs(pos[1] - stood[3][1]) <= max(0.3, flat) and now - stood[4] > 1.5:
        stood[1], stood[2], stood[4] = stood[2], pos, now
    stood[3] = pos
    return False


def lift(s, then):
    """A hero that revives where it fell out of a dungeon: first back up, then the rest. False: it is not down there."""
    import dungeon
    m, low = s.hero.get("map", 1), bottom(s.hero.get("map", 1))
    if low is None or s.hero["pos"][1] >= low:
        return False
    stood = getattr(s, "stood", None)
    back = (stood[1] or stood[2]) if stood is not None and stood[0] == m else None
    x, y, z = back or dungeon.MAP_INFO[m][5:8]
    go(s, m, (x, y + 0.3, z), then)
    return True


def on_move(s):
    """Every position of the hero: a portal fires only after the hero has been out of all of them
    (no ping-pong when it arrives on the exit circle of a dungeon, or logs in on one)."""
    c = s.hero
    if getattr(s, "teleport_then", None) is not None:
        s.portal_armed = False
        return
    if fallen(s):
        return
    spot = portal_at(c.get("map", 1), c.get("pos", (0, 0, 0)))
    if spot is None:
        s.portal_armed = True
        return
    if not getattr(s, "portal_armed", False):
        return
    if shut_passage(s, spot):
        s.portal_armed = False      # who fought there must step out and in again: time to loot
        return
    s.portal_armed = False
    if spot == ALTAR:
        spot = altar(s)
        if spot is None:
            return
    elif unlit(c.get("map", 1), c["pos"]):
        asyncio.ensure_future(stand_still(s, spot))
        return
    through(s, spot)


def through(s, spot):
    """The hero goes where a portal leads."""
    c = s.hero
    import exhaustion
    if isinstance(spot, tuple):
        spot = random.choice(spot)
    row = PASSAGES.get(spot) or SPOTS[spot]
    if row[2] == c.get("map", 1) and exhaustion.shut(c, row[2]):
        out = way_out(c)
        if out is not None:
            log("GS portal: exhausted, out of the dungeon")
            exhaustion.tell(s)
            row = out
    log(f"GS portal -> {row[1]} (map {row[2]})")
    go(s, row[2], row[3:6])
