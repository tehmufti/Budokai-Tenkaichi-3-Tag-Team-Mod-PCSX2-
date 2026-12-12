"""Darken the scene during special attacks: on (the game's own behaviour) or off, one setting for the whole match.

What darkens the scene (notes FEATURES-hud.md, F5d): only the game's stage tint, slot 0 of gStgTint (A(0x31C4A0)), a
black wash whose colours come from the stage file. Two native callers start it, both through StgTint_Start(slot, dir,
seconds) at A(0x247AF8) with slot 0 and dir 0: BtlFx_UpdateStageFx when any fighter raises fx request 0x12 (specials,
blasts and ultimates; requests 0x10/0x11), and EftRushShot_Update when a rush ultimate connects. dir 1 fades it out;
the stage draws it once for every view (StgFx_DrawPre -> StgTint_DrawBack), so it is one tint for the whole screen and
every split view. The mod's shared ultimate cameras, special pause and the tag attack scene never start or draw it
(the tag scene's only overlay is its own white finish flash).

With the setting off (special_darkening False) the entry of StgTint_Start gets an 8-byte jump to WRAP, which returns
at once for a dark start (dir 0 on slot 0, or on a slot number the native code folds to 0) and otherwise runs the two
displaced native instructions and continues. A tint that never starts keeps StgTint_IsOn(0) false and its colour word
clear, so effects that read the tint stay consistent. Fade-outs (dir 1) of an inactive slot are already ignored by the
native code. The other tint slots (the white transformation flash, slot 1) are untouched. With the setting on (the
default) nothing is installed. It is part of the prepared match, so every player of a match (split screen and online
peers, who share the host's prepared match) sees the same.
"""
import struct

from prototype import Assembler
from native_map import A

BASE, END = 0x06F96000, 0x06F97000
WRAP, CONTROL = BASE, BASE+0x100
MAGIC = 0x53444B31          # 'SDK1'
KEY = 'special_darkening'
ENTRY = A(0x247AF8)          # StgTint_Start
# The two displaced native instructions, read from the match's own RAM: addiu sp,sp,-0xC0 and a lui into v0 (both
# position independent; the lui's page is the disc's own and is replayed unchanged).
FIRST, LUI_V0 = 0x27BDFF40, 0x3C02
SLOTS = 4


def jump(target):
    return struct.pack('<2I', (2 << 26) | (target >> 2), 0)


def prologue_ok(words):
    first, second = struct.unpack('<2I', bytes(words))
    return first == FIRST and second >> 16 == LUI_V0


def wrap_code(prologue):
    a = Assembler(WRAP)
    a.branch(5, 5, 0, 'native')                                   # dir != 0: fades and other requests
    a.branch(4, 4, 0, 'dark')                                     # slot 0
    a.i(11, 8, 4, SLOTS); a.branch(5, 8, 0, 'native')             # slots 1..3 are other tints
    a.label('dark')
    a.li(8, CONTROL); a.lw(9, 8, 4); a.addiu(9, 9, 1); a.sw(9, 8, 4)
    a.jr()
    a.label('native')
    for word in struct.unpack('<2I', bytes(prologue)): a.emit(word)
    a.jump(ENTRY+8)
    data = a.finish(); assert len(data) <= CONTROL-WRAP; return data


def wanted_off(settings):
    import mod_settings
    options = mod_settings.validate_settings({} if settings is None else settings)
    return not options[KEY]


def build_memory(ram, settings=None, source='<prepared>'):
    u = lambda p: struct.unpack_from('<I', ram, p)[0]
    if len(ram) != 0x8000000:
        return dict(blocks=[], skipped='no captured 128 MiB RAM')
    if u(CONTROL) == MAGIC:
        validate_memory(ram)
        return dict(blocks=[], status='SPECIAL ATTACK DARKENING OFF (already installed)')
    if not wanted_off(settings):
        return dict(blocks=[], status='SPECIAL ATTACK DARKENING ON (game default)')
    prologue = bytes(ram[ENTRY:ENTRY+8])
    if not prologue_ok(prologue):
        return dict(blocks=[], skipped='the stage tint entry is not the known native code')
    if any(ram[BASE:END]): raise ValueError('Stage darkening reservation occupied')
    control = struct.pack('<2I', MAGIC, 0)+prologue
    pieces = [(WRAP, wrap_code(prologue)), (CONTROL, control), (ENTRY, jump(WRAP))]
    return dict(source=str(source), control=CONTROL, status='SPECIAL ATTACK DARKENING OFF',
                blocks=[dict(address=p, expected_hex=bytes(ram[p:p+len(d)]).hex(), data_hex=d.hex()) for p, d in pieces])


def validate_memory(ram):
    prologue = bytes(ram[CONTROL+8:CONTROL+16])
    if struct.unpack_from('<I', ram, CONTROL)[0] != MAGIC or not prologue_ok(prologue):
        raise ValueError('Stage darkening executable changed')
    code = wrap_code(prologue)
    if bytes(ram[WRAP:WRAP+len(code)]) != code:
        raise ValueError('Stage darkening executable changed')
    if bytes(ram[ENTRY:ENTRY+8]) != jump(WRAP):
        raise ValueError('Stage darkening hook changed')
