"""Two per-player control options that run once per lock-on update of every living human.

lockon_select's INPUT2 calls ENTRY at its start (only when one of these options is on, so a match without them keeps
the earlier INPUT2 bytes); the arguments are lock-off INPUT's: a0 actor, a1 the routed held pad word, a2 physical.

- Keep my target until it is defeated (lockon_keep_target). Every manual target change goes through the lock-on
  queue's safe point and moves one of its counters (the queue's per-fighter switch count, lockon_select's steps /
  aims / KO retargets, lockon_threat's applied attacker switches). A change of this human's target-table entry that
  moved none of them came from an automatic writer (a throw or counter that rebinds both fighters, a pairing, a scene
  that hands the table back); while the kept target is still a living enemy it is written back, on the first update the
  human stands in an ordinary action (1..67: idle, movement, guard, charge), never in the middle of a throw, clash or
  hit. A defeated or missing kept target ends the keep (the after-KO rule or the game's own choice then stands), and an
  unlocked human keeps nothing. With the option on, the automatic attacker switch ('Tap, or automatic when hit') works
  as 'Tap during a warning' (lockon_threat.effective): tapping still switches.
- Taunt button (taunt_button). Select, Select + Up or Select + Down, pressed with no other button, plays the fighter's
  own taunt: native action 67, the one the game itself starts after a few idle seconds (no damage, ki or meter change).
  It starts only from standing, walking or dashing actions (11, 15, 17) with no action request pending; any new button
  press while taunting (the chord again, or any attack, guard or move button) asks for the ordinary stance (action 11)
  so the fighter can act at once. Taunts never start during a cinematic or for a defeated fighter.
"""
import struct

from prototype import Assembler
from native_map import A
import fresh_team_combat as core

BASE, END = 0x06F97000, 0x06F99000
ENTRY, CONTROL, ROWS = BASE, BASE+0x1000, BASE+0x1100
MAGIC = 0x50585431          # 'PXT1'
ROW = 16                    # per physical fighter
KEPT, SIG, PREV, TAUNTING = 0, 4, 8, 12
FIELDS = dict(magic=0, manager=4, keep=8, chord=12, restored=16, accepted=20, taunts=24, cancels=28, waits=32)
KEEP_KEY, TAUNT_KEY = 'lockon_keep_target', 'taunt_button'
SELECT, UP, DOWN = 0x1, 0x10, 0x40
CHORDS = {'off': 0, 'select': SELECT, 'select_up': SELECT | UP, 'select_down': SELECT | DOWN}
BUTTONS = 0xFFFF            # the sixteen pad buttons of the held word (the right-stick bits above them are not buttons)
TAUNT, STANCE = 67, 11
TAUNT_FROM = (11, 15, 17)
REQUEST = A(0x1E0290)       # native action request: a0 actor, a1 action
SAVED = tuple(range(16, 24))+(31,)
FRAME = 0x60


def options_of(settings):
    import mod_settings
    options = mod_settings.validate_settings({} if settings is None else settings)
    return dict(keep=int(bool(options[KEEP_KEY])), chord=CHORDS[options[TAUNT_KEY]])


def wanted(settings):
    values = options_of(settings)
    return bool(values['keep'] or values['chord'])


def _signature(a, index, dest):
    """dest = sum of every manual-switch counter this human can move (t0/t1 scratch)."""
    import lockon_queue as queue
    import lockon_select as sel
    import lockon_threat as threat
    a.li(8, queue.CONTROL+queue.FIELDS['per_actor']); a.r(0, 9, 0, index, 2); a.r(0x21, 8, 8, 9); a.lw(dest, 8)
    a.li(8, sel.CONTROL)
    for name in ('steps', 'aims', 'ko'):
        a.lw(9, 8, sel.FIELDS[name]); a.r(0x21, dest, dest, 9)
    a.li(8, threat.CONTROL); a.lw(9, 8); a.li(10, threat.MAGIC); a.branch(5, 9, 10, 'sig_done')
    a.lw(9, 8, threat.FIELDS['applied']); a.r(0x21, dest, dest, 9)
    a.label('sig_done')


def entry_code():
    import lockoff_target as off
    import lockon_select as sel
    a = Assembler(ENTRY)
    a.addiu(29, 29, -FRAME)
    for k, r in enumerate(SAVED): a.i(63, r, 29, 8*k)
    a.move(16, 4); a.move(17, 5); a.move(18, 6)
    a.li(21, CONTROL); a.lw(8, 21); a.li(9, MAGIC); a.branch(5, 8, 9, 'return')
    a.lw(8, 21, FIELDS['manager']); a.lw(9, 28, -22364); a.branch(5, 8, 9, 'return')
    core.gate(a, 'return')                                            # t2 = active count
    a.r(0x2B, 8, 18, 10); a.branch(4, 8, 0, 'return')
    a.r(0, 8, 0, 18, 4); a.li(19, ROWS); a.r(0x21, 19, 19, 8)           # s3 own row
    a.lw(20, 16, 0x948)                                               # s4 current action
    # ---- taunt ------------------------------------------------------------------------------------------------
    a.lw(22, 21, FIELDS['chord']); a.branch(4, 22, 0, 'keep')
    a.lw(8, 19, PREV); a.sw(17, 19, PREV)
    a.r(0x27, 8, 8, 0); a.r(0x24, 23, 17, 8); a.i(12, 23, 23, BUTTONS)  # s7 new presses (buttons only)
    a.lw(8, 19, TAUNTING); a.branch(4, 8, 0, 'maybe_start')
    a.addiu(9, 0, TAUNT); a.branch(4, 20, 9, 'taunting')
    a.sw(0, 19, TAUNTING); a.jump('keep')                              # it ended (finished or interrupted)
    a.label('taunting'); a.branch(4, 23, 0, 'keep')
    a.lw(8, 16, 0x94C); a.addiu(9, 0, -1); a.branch(5, 8, 9, 'keep')   # something else is already requested
    a.move(4, 16); a.addiu(5, 0, STANCE); a.call(REQUEST)
    a.sw(0, 19, TAUNTING)
    a.lw(8, 21, FIELDS['cancels']); a.addiu(8, 8, 1); a.sw(8, 21, FIELDS['cancels']); a.jump('keep')
    a.label('maybe_start')
    a.r(0x24, 8, 23, 22); a.branch(4, 8, 0, 'keep')                   # no new press of the chord
    a.i(12, 8, 17, BUTTONS); a.r(0x24, 9, 8, 22); a.branch(5, 9, 22, 'keep')   # not the whole chord held
    a.r(0x27, 9, 22, 0); a.r(0x24, 9, 8, 9); a.branch(5, 9, 0, 'keep')         # another button held too
    for k, act in enumerate(TAUNT_FROM):
        a.addiu(9, 0, act); a.branch(4, 20, 9, 'can_taunt')
    a.jump('keep')
    a.label('can_taunt')
    a.lw(8, 16, 0x94C); a.addiu(9, 0, -1); a.branch(5, 8, 9, 'keep')
    sel.emit_health(a, 16, 'keep')
    a.move(4, 16); a.addiu(5, 0, TAUNT); a.call(REQUEST)
    a.addiu(8, 0, 1); a.sw(8, 19, TAUNTING)
    a.lw(8, 21, FIELDS['taunts']); a.addiu(8, 8, 1); a.sw(8, 21, FIELDS['taunts'])
    # ---- keep the target ----------------------------------------------------------------------------------------
    a.label('keep')
    a.lw(8, 21, FIELDS['keep']); a.branch(4, 8, 0, 'return')
    _signature(a, 18, 22)                                             # s6 manual-switch signature
    a.li(8, core.TABLE); a.r(0, 9, 0, 18, 2); a.r(0x21, 8, 8, 9); a.lw(23, 8)   # s7 table entry now
    sel.emit_row(a, 18, 9, off.ROWS, 5); a.lw(8, 9, off.OFF); a.branch(5, 8, 0, 'forget')
    a.lw(8, 19, KEPT); a.branch(4, 8, 0, 'adopt')
    a.lw(9, 19, SIG); a.branch(5, 9, 22, 'adopt')                      # a manual change: the new target is kept
    a.addiu(8, 8, -1); a.branch(4, 8, 23, 'return')
    a.move(15, 8)                                                     # t7 kept target
    core.gate(a, 'return')
    a.r(0x2B, 9, 15, 10); a.branch(4, 9, 0, 'adopt')
    sel.emit_candidate(a, 15, 18, 13, 14, 'adopt', 'kept', revive_targets=False)
    # A living enemy is still there: write it back once this human stands in an ordinary action.
    a.addiu(9, 20, -1); a.i(11, 9, 9, TAUNT); a.branch(5, 9, 0, 'restore')
    a.lw(8, 21, FIELDS['waits']); a.addiu(8, 8, 1); a.sw(8, 21, FIELDS['waits']); a.jump('return')
    a.label('restore')
    a.li(8, core.TABLE); a.r(0, 9, 0, 18, 2); a.r(0x21, 8, 8, 9); a.sw(15, 8)
    a.lw(8, 21, FIELDS['restored']); a.addiu(8, 8, 1); a.sw(8, 21, FIELDS['restored']); a.jump('return')
    a.label('forget'); a.sw(0, 19, KEPT); a.sw(22, 19, SIG); a.jump('return')
    a.label('adopt')
    a.lw(8, 19, KEPT); a.branch(4, 8, 0, 'adopted')
    a.lw(9, 19, SIG); a.branch(5, 9, 22, 'adopted')
    a.lw(8, 21, FIELDS['accepted']); a.addiu(8, 8, 1); a.sw(8, 21, FIELDS['accepted'])
    a.label('adopted')
    a.addiu(8, 23, 1); a.sw(8, 19, KEPT); a.sw(22, 19, SIG)
    a.label('return')
    for k, r in enumerate(SAVED): a.i(55, r, 29, 8*k)
    a.addiu(29, 29, FRAME); a.jr()
    data = a.finish(); assert len(data) <= CONTROL-ENTRY, hex(len(data)); return data


def control_block(manager, settings):
    values = options_of(settings)
    c = bytearray(0x100)
    struct.pack_into('<4I', c, 0, MAGIC, manager, values['keep'], values['chord'])
    return bytes(c)


def pieces(manager, settings):
    import battle_mode_policy as modes
    return [(ENTRY, entry_code()), (CONTROL, control_block(manager, settings)), (ROWS, bytes(ROW*modes.ENGINE_ACTORS))]


def validate_memory(ram):
    u = lambda p: struct.unpack_from('<I', ram, p)[0]
    if u(CONTROL) != MAGIC or u(CONTROL+4) != u(core.ACTORS):
        raise ValueError('Player control options belong to another capture')
    code = entry_code()
    if bytes(ram[ENTRY:ENTRY+len(code)]) != code: raise ValueError('Player control options executable changed')
    if u(CONTROL+FIELDS['keep']) not in (0, 1) or u(CONTROL+FIELDS['chord']) not in CHORDS.values():
        raise ValueError('Player control options changed')
