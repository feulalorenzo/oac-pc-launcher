"""Abilità dell'eroe (client 4.2.5).

spell_new: col 0 id, col 1 insieme, col 3 nome, col 6 grado. character_class col 3..5: insiemi della
classe (due specializzazioni). spell_skillset_skills: col 1 insieme, col 2 abilità, col 3 1 = fa parte
dell'insieme, col 4 pulsante della barra (1..6, 0 = nessuno).
"""
import struct

import tables

AUTO_ATTACK = 5      # "Auto Attack(P)"
SWITCH_TARGET = 4    # "Swich Target(P)"
BASE_SPELLS = [AUTO_ATTACK, SWITCH_TARGET]

SPELLS = {r[0]: r for r in tables.load("spell_new")[1]}
_CLASS = {r[0]: r for r in tables.load("character_class")[1]}
_SETS = {}
for _r in tables.load("spell_skillset_skills")[1]:
    _SETS.setdefault(_r[1], []).append(_r)


def name(spell):
    r = SPELLS.get(spell)
    return r[3] if r else str(spell)


def spec_set(c):
    """Insieme della specializzazione scelta (per ora la prima della classe)."""
    cl = _CLASS.get(c.get("kind", 1))
    return cl[3] if cl else 0


def known(c):
    """Per ora solo le abilita' della barra: con tutto l'insieme (passive come "Warrior" o "Berserk(M)")
    il modello dell'eroe sparisce."""
    import talents
    out = BASE_SPELLS + [s for s in bar(c) if s and s not in BASE_SPELLS]
    out += [s for s in c.get("learned", []) if s in SPELLS and s not in out]          # mounts, permits
    import pets
    out += [s for s in pets.known(c) if s not in out]
    return out + [s for s in talents.active_spells(c) if s not in out]                # from talents


def bar(c):
    """6 pulsanti della barra: dalla colonna 4 di spell_skillset_skills (pulsante 1..6)."""
    slots = [0] * 6
    for r in _SETS.get(spec_set(c), []):
        if r[3] == 1 and 1 <= r[4] <= 6 and r[2] in SPELLS:
            slots[r[4] - 1] = r[2]
    saved = c.get("slots")
    return (list(saved) + [0] * 6)[:6] if saved else slots


TUTORIAL_OFF = (0xfffd, 0xfffe)


def tutorial_done(c):
    """Passi del tutorial gia' fatti (salvati da 0x50c) + tutorial spento: i suoi suggerimenti
    bloccano la ruota delle abilita' finche' non si arriva al passo 14."""
    return sorted(set(c.get("tutorial", [])) | set(TUTORIAL_OFF))


def spell_init(c):
    """0x246 (libGame 0x5567ac): u16 n + n u32 abilità conosciute; talenti (0x59b188): 3 x (u32 albero,
    u32 punti, u32 n + n u32), u32, u32 n + n u32; 0x59b780: u32 n + n u32, u32 n + n u8, u32 n + n u8;
    6 pulsanti (u32 abilità, u8, u16); 49 scorciatoie (u32, u8, u16)."""
    sp = known(c)
    import talents
    d = struct.pack("<H", len(sp)) + b"".join(struct.pack("<I", x) for x in sp)
    d += talents.block(c)
    # 0x59b780: u32 n + n u32 = passi del tutorial completati (insieme in eroe+0xa380, 0x2d9b64):
    #   id 1..N tutorial base, 0x100+i secondo elenco; 0xfffd spegne il tutorial base, 0xfffe il secondo
    #   (0x53c5a0). La ruota delle abilita' resta nascosta finche' il passo 0xe non e' fatto (0x3fa328).
    # u32 m + m u8 (a +0x1188c); u32 k + k u8: bit k della maschera globale 0x1624058 = parti
    # dell'interfaccia sbloccate (0x635e08).
    done = tutorial_done(c)
    d += struct.pack("<I", len(done)) + b"".join(struct.pack("<I", x) for x in done)
    d += struct.pack("<I", 16) + bytes([1]) * 16
    d += struct.pack("<I", 16) + bytes([1]) * 16
    d += b"".join(struct.pack("<IBH", x, 0, 0) for x in bar(c))
    d += struct.pack("<IBH", 0, 0, 0) * 49
    return d


def set_button(c, button, spell):
    """C->S 0x242 (0x59a558, from the spell book 0x368xxx): u32 button 0..5, u32 spell (0 = empty),
    u8, u16. The bar is saved and sent back at login (spell_init)."""
    if not 0 <= button < 6 or (spell and spell not in SPELLS):
        return False
    slots = bar(c)
    if spell:   # a spell sits on one button only
        slots = [0 if x == spell else x for x in slots]
    slots[button] = spell
    c["slots"] = slots
    import characters
    characters.update(c["id"], slots=slots)
    return True
