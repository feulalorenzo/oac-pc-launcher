"""Creature del mondo, prese dalle tabelle originali del client (creature_spawns, creature_proto,
creature_appearance). Tipo oggetto 0x40a: con 0x94 il client 4.2.5 crea una creatura (libGame 0x2c1120)
e ne legge i dati con 0x2c3afc (stesso formato della 1.3, ma 31 + 20 campi invece di 30 + 20)."""
import math
import struct

import creaturedb
import tables

CREATURE_TYPE = 0x40a
TEAM_MONSTER = 1   # +0x378: il client considera ostile chi ha una squadra diversa dalla propria (eroe = 0)
TEAM_FRIEND = 0    # stessa squadra dell'eroe: nome non rosso, non attaccabile
# creature_proto col 6: 1 = personaggio amichevole (NPC, guardie, istruttori), 0 = mostro, 2 = neutrale
FRIENDLY = 1
NPC_TELEPORTER = 0x2000000
BOSS_RANK = 4
SOLO_BOSS_HP, SOLO_BOSS_DMG = 0.25, 0.15

_proto = {r[0]: r for r in tables.load("creature_proto")[1]}
_appearance = {r[0]: r for r in tables.load("creature_appearance")[1]}
_spawns = tables.load("creature_spawns")[1]


def fl(x):
    return struct.unpack("<I", struct.pack("<f", x))[0]


class Creature:
    def __init__(self, row, legend=False):
        self.id = row[0]
        # creature_spawns col 35: versione leggendaria del mostro (dungeon in modalità Legend, dungeon.py)
        self.base_entry = row[1]
        self.has_legend = bool(len(row) > 35 and row[35])
        self.legend = bool(legend and self.has_legend)
        self.entry = row[35] if self.legend else row[1]
        self.map = row[2]
        self.pos = (row[3], row[4], row[5])
        self.home = self.pos           # punto di spawn: lì torna quando smette di inseguire
        self.facing = row[6]
        p = _proto.get(self.entry)
        self.level = p[4] if p else 1
        self.max_hp = (p[7] + p[8]) // 2 if p and p[8] else 50
        self.hp = self.max_hp
        self.scale = p[10] if p and p[10] > 0 else 1.0   # creature_proto col 10
        self.attack_ms = p[12] if p and p[12] else 2000   # col 12: tempo tra due attacchi
        self.dmg = (p[14], p[15]) if p and p[15] else (2, 4)   # col 14/15: danno min/max
        # the oac-global database gives the damage of a hit for each monster (about col 14/15 x the
        # attack time in s: the table holds damage per second); without it, the same rule
        _db = creaturedb.DB.get(self.entry)
        if _db and _db["damage"]:
            self.dmg = _db["damage"]
        elif p and p[15]:
            k = self.attack_ms / 1000
            self.dmg = (max(1, int(p[14] * k)), max(1, int(p[15] * k)))
        # col 51: tipo di mostro (0 combattente, 1 incantatore, 2 agile: ladri, assassini, arcieri),
        # usato da combat.py per le sue abilità (nel client non c'è un elenco di abilità dei mostri)
        self.mob_class = p[51] if p else 0
        # col 3: rango (2 elite, 4 boss, 5 boss del mondo). I boss del client sono pensati per un
        # gruppo: per giocare da soli vita e danno si riducono (SOLO_BOSS_HP / SOLO_BOSS_DMG)
        self.rank = p[3] if p else 0
        if self.rank >= BOSS_RANK:
            self.max_hp = max(1, int(self.max_hp * SOLO_BOSS_HP))
            self.dmg = (max(1, int(self.dmg[0] * SOLO_BOSS_DMG)), max(1, int(self.dmg[1] * SOLO_BOSS_DMG)))
            self.hp = self.max_hp
        self.temp = False          # rinforzo evocato da un boss (bosses.py): non ricompare
        self.dead = False
        self.friendly = bool(p and p[6] == FRIENDLY)
        self.aggressive = bool(p and p[6] == 0)   # i mostri attaccano da soli, i neutrali (2) no
        self.returning = False                    # sta tornando a casa: non si riaggancia
        self.team = TEAM_FRIEND if self.friendly else TEAM_MONSTER
        # creature_proto col 11: flag dell'NPC (+0x6fc), letti dal client al clic (0x14008a410):
        # 1 = dialogo (C->S 0x60c; con una quest disponibile prima una scelta quest/dialogo),
        # 4 = mercante, 0x2000000 = Teleporter (mappa dei teletrasporti, vedi teleport.py)
        self.npc_flags = p[11] if p and self.friendly else 0
        self.menu = p[56] if p and isinstance(p[56], int) else 0   # col 56: testo del dialogo (String_Menu)
        self.quest_status = 0     # icona sopra la testa (SMSG_QUEST_STATUS)
        a = _appearance.get(self.entry)
        self.name_id = a[1] if a else 0
        self.subtitle_id = a[2] if a else 0     # es. "Warrior Trainer"
        # id di visualizzazione (creaturedisplayinfo): colonna 5 di creature_appearance. La colonna 6
        # contiene spesso modelli generici (8, 355, 364) che per molti NPC non si vedono: solo di riserva
        self.display = (a[5] or a[6]) if a else 0

    @property
    def guid(self):
        return (CREATURE_TYPE << 32) | self.id

    def data(self):
        """Dati dopo l'id oggetto nel pacchetto 0x94 (libGame 0x2c3afc)."""
        f = [0] * 0x34
        f[0] = CREATURE_TYPE
        f[1] = self.entry
        f[3] = self.level
        f[6] = self.display      # aspetto grafico: con 0 il modello non viene creato
        f[7], f[8] = self.hp, self.max_hp
        f[19] = fl(3.0)
        f[21] = fl(3.0)
        f[51] = fl(self.scale)   # scala del modello (1.3: campo 50; qui spostato di uno, da verificare)
        x, y, z = self.pos
        o = self.facing
        d = struct.pack("<IQ6fI", self.map, 0, x, y, z, math.sin(o), 0.0, -math.cos(o), 0)  # 0x2c6cb0
        d += struct.pack("<31I", *f[1:32])
        d += bytes([0, 0, 0]) + struct.pack("<II", self.team, 0)     # u8, u8, u8, u32 squadra, voci
        d += struct.pack("<20I", *f[32:0x34])                # campi 0x20..0x33
        d += struct.pack("<II", self.name_id, self.subtitle_id)   # nome e sottotitolo (id testo)
        d += struct.pack("<I4f", self.entry, x, y, z, o)    # id creatura, posizione di partenza (+0x6b8)
        d += struct.pack("<I6f", self.team, x, y, z, x, y, z)   # squadra, posizione attuale e destinazione
        d += struct.pack("<III", 0, 0, self.npc_flags)      # (+0x70c), variante aspetto, flag NPC (+0x658)
        # u8 (+0x704), u8 (+0x710), u32 (+0x6c4), u8, u8 (+0x705: nella 1.3 con 0 resta invisibile)
        d += struct.pack("<BBIBB", 0, 0, 0, 0, 1)
        return d


_live = {}   # id spawn -> Creature: lo stato (vita, morte) resta tra una ricerca e l'altra
SKIP_SPAWNS = set()   # spawn gestiti da altri moduli (wildmounts.py)
EXTRA = []            # funzioni mappa -> creature in più (si muovono: si guarda la posizione attuale)


def creature(spawn_id):
    return _live.get((spawn_id, False))


def creatures_near(map_id, pos, radius, legend=False):
    x0, _, z0 = pos
    r2 = radius * radius
    out = []
    for r in _spawns:
        if r[2] == map_id and (r[3] - x0) ** 2 + (r[5] - z0) ** 2 <= r2 and r[0] not in SKIP_SPAWNS:
            leg = bool(legend and r[35])
            c = _live.get((r[0], leg))
            if c is None:
                c = _live[(r[0], leg)] = Creature(r, leg)
            if not c.dead:
                out.append(c)
    for fn in EXTRA:
        out += [c for c in fn(map_id) if (c.pos[0] - x0) ** 2 + (c.pos[2] - z0) ** 2 <= r2]
    return out
