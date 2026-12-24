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
import heapq
import re
import struct
import time

import characters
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
        return
    loot.give_money(s, -price)
    log(f"GS travel to {spot[1]} (map {spot[2]}) for {price} copper")
    go(s, spot[2], spot[3:6])


def nearest_graveyard(map_id, pos):
    rows = [r for r in GRAVEYARDS if r[6] == map_id]
    if not rows:
        return None
    return min(rows, key=lambda r: (r[1] - pos[0]) ** 2 + (r[3] - pos[2]) ** 2)


def go(s, map_id, pos, then=None, arena=False):
    """Sends the hero to map_id/pos; then() runs when the client reports the place is loaded."""
    import arena as arenas
    import dungeon
    import exhaustion
    import pets
    import mounts
    import players
    if arenas.match_of(s) is not None and not arena:
        log("GS teleport: not from an arena")
        return
    mounts.of(s).cancel_cast("teleport")
    pets.of(s).dismiss("teleport")
    if not arena and exhaustion.closed(s, map_id):
        return
    map_id, pos = dungeon.entry(s.hero, map_id, pos)
    c = s.hero
    same = map_id == c.get("map", 1)
    if not same:
        trade.leave(s)
        players.leave(s)             # back when the new map is loaded (gs.on_load_map_finish)
    c["map"], c["pos"] = map_id, [float(v) for v in pos]
    characters.update(c["id"], map=map_id, pos=c["pos"])
    s.teleport_then = (same, then)
    log(f"GS teleport to map {map_id} ({pos[0]:.1f}, {pos[1]:.1f}, {pos[2]:.1f})")
    s.send(0x4d, struct.pack("<QH3f", s.hero_guid, map_id, *c["pos"]))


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
_GO_TO = re.compile(r"take you (?:to|back to) (?:the )?(?:town of |village of |city of )?([A-Z][\w']+)")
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


def on_menu_script(s, cr, script):
    import loot
    menu = menu_of(cr.entry)
    if menu == TABLET_MENU:
        swap_tablets(s, script)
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
        return
    if price:
        loot.give_money(s, -price)
    go(s, map_id, (t.get("x", 0.0), t.get("y", 0.0), t.get("z", 0.0)))


# --- Portals on the ground (staticobject_proto kind 102: invisible zones / glowing circles) ------
# The client sends nothing when the hero walks into one: the server watches the hero's position
# (0x223/0x224) as in 1.3. Where each portal leads is not in the tables; it comes from the names of
# the teleport_spot rows placed next to it: (map, object proto) -> teleport_spot.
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
    (29, 462): 121, (29, 722): 121,         # ... and back to Silence
    (6, 435): 114, (25, 434): 115,          # Ziggurat
    (6, 437): 117,                          # Abyss
    (13, 522): 126, (32, 722): 125,         # Ruin of Vliya
    (33, 722): 128,                         # Fate of Collapse -> Greenmont
    (34, 722): 133,                         # Khalin's Rebirth -> High Forest
    (1, 659): 152, (39, 722): 153,          # Flare Risen: Chasing Shadow
    (40, 722): 163, (41, 722): 166, (42, 722): 178,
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
}
# teleport_spot 317 has the wrong sign: z = 353 is out of the laboratory
if 317 in SPOTS and SPOTS[317][5] > 0:
    SPOTS[317] = SPOTS[317][:5] + type(SPOTS[317])([-SPOTS[317][5]]) + SPOTS[317][6:]
PORTAL_RADIUS = 4.0         # m on the x/z plane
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


def _portal_spawns():
    import objects
    import dungeon
    found = [(r[2], (r[3], r[4], r[5]), PORTALS[(r[2], r[1])]) for r in objects._SPAWNS
             if (r[2], r[1]) in PORTALS and PORTALS[(r[2], r[1])] in SPOTS]
    for n, (a, b) in enumerate(_CAVE):
        found += [(53, a, f"cave{n}"), (53, b, f"cave{n}back")]
    found += [(22, p, f"healique{n}") for n, p in _AFTER_HEALIQUE.items() if n in SPOTS]
    # the legendary copy of a dungeon has no objects of its own (map 16): the same way out
    return found + [(dungeon.LEGEND_MAP[m], pos, spot) for m, pos, spot in found if m in dungeon.LEGEND_MAP]


_PORTAL_SPAWNS = _portal_spawns()


def portal_at(map_id, pos):
    x, y, z = pos
    for m, (px, py, pz), spot in _PORTAL_SPAWNS:
        if m == map_id and (px - x) ** 2 + (pz - z) ** 2 <= PORTAL_RADIUS ** 2 and abs(py - y) <= PORTAL_HEIGHT:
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
    cr = world.get(HEALIQUE, legend)
    if cr is None or cr.dead:
        return False
    beaten = s.hero.get("bosses_fallen", {}).get("22L" if legend else "22", ())
    return bosses.name(cr) not in beaten or cr.guid in gs.fight(s).aggro


def way_out(c):
    """Where the exit of the hero's dungeon leads; the hero's base for those with no exit of their own."""
    import dungeon
    here = c.get("map", 1)
    here = next((n for n, legend in dungeon.LEGEND_MAP.items() if legend == here), here)
    for (m, _), spot in PORTALS.items():
        if m == here and spot in SPOTS and SPOTS[spot][2] not in dungeon.DUNGEON_MAPS:
            return SPOTS[spot]
    return SPOTS.get(c.get("base")) or (TOWN_CENTERS[0] if TOWN_CENTERS else None)


def on_move(s):
    """Every position of the hero: a portal fires only after the hero has been out of all of them
    (no ping-pong when it arrives on the exit circle of a dungeon, or logs in on one)."""
    c = s.hero
    if getattr(s, "teleport_then", None) is not None:
        s.portal_armed = False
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
    import exhaustion
    row = PASSAGES.get(spot) or SPOTS[spot]
    if row[2] == c.get("map", 1) and exhaustion.shut(c, row[2]):
        out = way_out(c)
        if out is not None:
            log("GS portal: exhausted, out of the dungeon")
            exhaustion.tell(s)
            row = out
    log(f"GS portal -> {row[1]} (map {row[2]})")
    go(s, row[2], row[3:6])
