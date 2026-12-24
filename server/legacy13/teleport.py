"""Teleport: "Teleporter" NPCs (map of the destinations), passages between maps, dungeons.

Tables: teleport_spot (id, name, map, x, y, z, orientation, hidden), t_bus_route (id, from, to,
price in copper, ?): the links that the Teleporter's map draws.

Passages on foot and dungeons: invisible zones (type 102 objects), the server checks the hero's
position (see TRIGGERS).

Packets (worked out from OrderAndChaos.exe):
  NPC flag 0x2000000 (creature_proto col 11, field +0x6fc of the creature): on a click the client opens
                     the teleport map (0x1401a03a0)
  C->S 0x15d         u32 starting point, u32 destination (click on a destination of the map)
  S->C 0x15e         u32, u32 destination, u32 price (0x1401108e0 -> 0x14019c600): confirmation
  C->S 0x15f         u32 start, u32 destination (Yes in the confirmation, 0x1401109e0)
  NPC dialog          C->S 0x60c u64 npc -> S->C 0x60d u64 npc, u32 menu (String_Menu, creature_proto
                     col 56); option with script=N: C->S 0x60e u64 npc, u32 N, u32 2; if the menu has
                     <teleport=N,topzone,x,y,z,o,moneytype,moneycount> the server teleports
  S->C 0x02d         u64 hero, u16 map, 3 floats: moves the hero. Another map: the client loads it
                     and answers 0x02e. Same map (0x1400e2b30 -> 0x1400e1380): it answers 0x02e
                     at once. In both cases the server sends again the hero (with the new position),
                     creatures and objects. (0x159 u64 + 3 floats moves the other objects, not the hero.)
"""
import re
import struct

import objects
import tables
from common import log

SPOTS = {r[0]: r for r in tables.load("teleport_spot")[1]}
MENUS = {r[0]: r[1] for r in tables.load("String_Menu_en")[1]}
ZONE_MAP = {r[0]: r[3] for r in tables.load("zones")[1]}     # zone -> map (zones col 3)
_TAG = re.compile(r"teleport=([^]*)")


def menu_teleports(menu):
    """Tags <teleport=N,topzone=Z,x=..,y=..,z=..,o=..,moneytype=..,moneycount=..> in the text of an NPC
    menu (String_Menu): {N: {key: value}}. The option <link_menu=-1,...,script=N> uses them."""
    out = {}
    for m in _TAG.finditer(MENUS.get(menu, "")):
        kv = dict(part.split("=", 1) for part in ("teleport=" + m.group(1)).split(",") if "=" in part)
        try:
            out[int(kv["teleport"])] = {k: float(v) for k, v in kv.items()}
        except (KeyError, ValueError):
            pass
    return out
ROUTES = {}      # point -> {near point: price} (t_bus_route: only the links between neighbouring stops)
for _r in tables.load("t_bus_route")[1]:
    ROUTES.setdefault(_r[1], {})[_r[2]] = _r[3]
    ROUTES.setdefault(_r[2], {})[_r[1]] = _r[3]


def route_price(src, dst):
    """Price of the trip: the Teleporter's map lets you choose any destination, even a
    far one; the price is the sum of the stops along the cheapest route (None if not connected)."""
    import heapq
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


# Passages on foot (type 102 objects of staticobject_proto: invisible zones). The client sends
# nothing when the hero enters them: the original server decided the destinations and they are not in the
# tables. Worked out from the names: object proto -> arrival point (teleport_spot).
TRIGGERS = {
    181: 35, 180: 36,            # High Forest "to main city" <-> city "to highforest"
    206: 43, 205: 44,            # Swamp Eye: dungeon entrance / exit
    209: 46, 208: 45,            # Knahswahs
    220: 48, 219: 49,            # Eristar Temple (219 also from the throne)
    284: 53, 285: 54,            # Sailen: The Lower City
    307: 60, 306: 61,            # Sailen: The Palace
    308: 62, 309: 63,            # Sailen Palace: well <-> path
    332: 65, 331: 64,            # Caligula Skygarden: towards the king / away from the king
    350: 77,                     # Eidolon's Horizon -> map
    338: 75, 336: 74, 337: 72,   # Eidolon's Horizon: scene 2 -> boss / scene 1
    364: 71, 365: 73,            # Eidolon's Horizon: back to scene 2
}
TRIGGER_RADIUS = 6.0       # metres (x/z plane); the hero stops against the portal at ~4.5 m from the centre
TRIGGER_HEIGHT = 8.0
_TRIGGER_SPAWNS = [(r[2], (r[3], r[4], r[5]), r[1]) for r in objects._SPAWNS if r[1] in TRIGGERS]


def trigger_at(map_id, pos):
    x, y, z = pos
    for m, (tx, ty, tz), proto in _TRIGGER_SPAWNS:
        if m == map_id and (tx - x) ** 2 + (tz - z) ** 2 <= TRIGGER_RADIUS ** 2 and abs(ty - y) <= TRIGGER_HEIGHT:
            return proto
    return None


class Teleport:
    def __init__(self, s):
        self.s = s
        self.armed = False      # a passage triggers only after the hero has left all of them

    def on_move(self):
        """Called at every position of the hero (the client sends it every 0.5 s while walking)."""
        c = self.s.hero
        proto = trigger_at(c.get("map", 1), tuple(c["pos"]))
        if proto is None:
            self.armed = True
            return
        if not self.armed:
            return
        spot = SPOTS[TRIGGERS[proto]]
        log(f"passage {proto} -> {spot[1]} (map {spot[2]})")
        self.go(spot[2], spot[3:6], spot[6])

    def on_ask(self, src, dst):
        price = route_price(src, dst)
        log(f"teleport {src} -> {dst}: price {price}")
        if price is None:
            return
        self.s.send(0x15e, struct.pack("<III", src, dst, price))

    def on_confirm(self, src, dst):
        price = route_price(src, dst)
        spot = SPOTS.get(dst)
        c = self.s.hero
        if price is None or spot is None:
            log(f"teleport {src} -> {dst}: no such route")
            return
        if c.get("money", 0) < price:
            log(f"teleport {src} -> {dst}: not enough money")
            return
        self.s.give_money(-price)
        self.go(spot[2], spot[3:6], spot[6])
        log(f"teleport to {spot[1]} (map {spot[2]}), paid {price} copper")

    def on_menu_script(self, npc, script):
        """C->S 0x60e: option <link_menu=-1,...,script=N> of an NPC's dialog."""
        cr = self.s.creatures.get(npc)
        if cr is None:
            return
        t = menu_teleports(cr.menu).get(script)
        if t is None:
            log(f"NPC dialog {cr.entry}: action {script} not handled (menu {cr.menu})")
            return
        price = int(t.get("moneycount", 0))
        if self.s.hero.get("money", 0) < price:
            log(f"teleport from the dialog: not enough money ({price} copper)")
            return
        if price:
            self.s.give_money(-price)
        map_id = ZONE_MAP.get(int(t.get("topzone", 0)), self.s.hero.get("map", 1))
        log(f"teleport from the dialog of {cr.entry}: map {map_id} {t.get('x')},{t.get('y')},{t.get('z')}, {price} copper")
        self.go(map_id, (t.get("x", 0.0), t.get("y", 0.0), t.get("z", 0.0)), t.get("o", 0.0))

    def go(self, map_id, pos, facing=0.0):
        """Takes the hero to pos on map map_id."""
        c = self.s.hero
        x, y, z = pos
        import dungeon
        map_id = dungeon.target_map(c, map_id)      # legendary Swamp Eye: map 16
        old_map = c.get("map", 1)
        c["map"], c["pos"], c["facing"] = map_id, [x, y, z], facing
        self.armed = False
        # same map: the client answers 0x02e at once (0x1400e1380) and the server sends hero and world again
        for g in list(self.s.creatures):
            self.s.send(0x10c, struct.pack("<Q", g))
        self.s.creatures = {}
        self.s.map_loading = True       # until 0x02e the client's positions are the old ones
        self.s.send(0x02d, struct.pack("<QH3f", self.s.hero_guid, map_id, x, y, z))
        self.s.save()
