"""CPU fighters revive fallen teammates under the players' revival rules (setting cpu_revive_teammates).

The revival itself stays teammate_revive's: its TICK (image version 8) lets an ASSIGNED CPU helper channel exactly
as a player does (same radius, channel time, blast stock cost, admitted actions, interruption by an unguarded hit,
the same commit). This module only decides who goes and takes them there, once per battle update from that TICK:

- A corpse is a teammate in the native KO (action 216, no health) that revival has not started to get up.
- One helper per corpse: a CPU teammate (CPU flag 1, an extra fighter: physical 2 and up, so no leader reads a pad
  while held) with at least 30 % health and enough blast stocks, the nearest one. Nobody goes while a living enemy
  stands within DANGER units of the corpse.
- The helper's target becomes the corpse (the mod's target table and the native AI descriptor, as the dynamic
  targeting does; revive_targeting admits that pair and ffa_targeting leaves assigned helpers alone). The native AI
  does not walk to a knocked-out opponent (live Dec 1: it stood still), so the helper is held (CPU input off, as
  the start gate holds fighters) and travels STEP units per update to the body, then stands inside the radius
  while the revival channel runs.
- It lets go when the corpse gets up (or vanishes), when the helper is hit on the way or while channelling, falls
  below 30 %, or after GIVE_UP seconds; a helper that gave up waits COOLDOWN seconds before it is chosen again.
  Letting go restores the CPU flag and the target it had.

Nothing is installed while the setting is off (or revival is off): teammate_revive keeps its version 6 image.
Two teams and co-op only (the revival TICK of three to five teams keeps human channelling only).
"""
import math
import struct
from prototype import Assembler
from native_map import A, ACTOR_HZ, CRC, SERIAL
import battle_mode_policy as policy
import fresh_team_combat as core

# Inside revive_targeting's reservation (0x06961000..0x06964000), after its CONTROL (0x06962000, 16 bytes).
BASE, END = 0x06962100, 0x06964000
PLAN, CONTROL, ASSIGN, ROWS = BASE, BASE+0x1800, BASE+0x1900, BASE+0x1940
MAGIC, VERSION = 0x43525631, 1
KEY = 'cpu_revive_teammates'
ROW = 64
R = dict(state=0, timer=4, cooldown=8, saved_target=12, saved_cpu=16, hp=20, d2=24, best=28, stall=32, rise=36,
         mask=40, ax=44, ay=48, episodes=52)
C = dict(magic=0, manager=4, count=8, version=12, give_up=16, cooldown=20, danger2=24, assigned=28, released=32,
         arrive2=36, step=40, progress=44, stall_limit=48, rise_updates=52, walk_mask=56, dash_mask=60,
         dash_from2=64, rise_mask=68, fall_mask=72, height=76, stick_x=80, stick_y=84, height_up=88, episodes=92)
IDLE, APPROACH, HOLD = 0, 1, 2
DANGER = 120.0              # world units around the corpse that must be free of living enemies
STEP = 6.0                  # (version 1 only: no longer used)
ARRIVE = 0.8                # it stops inside this part of the revival radius (a step away from the body)
GIVE_UP_SECONDS, COOLDOWN_SECONDS = 15.0, 8.0
# The controls the plan gives a travelling helper, in the CPU input format the native decoder reads (+0x127C:
# logical buttons, +0x1280 / +0x1284: stick x / y, -1..1). Measured live from the game's own AI (probe_input).
# Logical bits as the native button table maps a pad (actor +0x578, the same for every fighter; probe Dec 1):
# Up 0x10, Cross 0x2 (dash with a direction), R1 0x800 (rise), R2 0x1000 (descend). A player holding Up + Cross
# dashes straight at the lock target (action 15), R1 climbs (actions 18/20). The AI itself drives with these
# digital bits and leaves the stick at 0.
WALK_MASK, DASH_MASK, RISE_MASK, FALL_MASK = 0x10, 0x12, 0x800, 0x1000
STICK_X, STICK_Y = 0.0, 0.0
DASH_FROM = 8.0             # dash while farther than this many revival radii (a released dash coasts ~160 units)
HEIGHT = 60.0               # a body this much lower / higher: descend / ascend on the way
STALL_SECONDS, RISE_SECONDS = 1.0, 1.0
DASH_ACTION = 15            # the native dash (Up + Cross), seen live
CLIMBS = 2                 # at most this many climbs over an obstacle per trip; then it keeps trying until GIVE_UP
INPUT_WORDS = (0x127C, 0x1280, 0x1284)   # the CPU flag's three input words, zero while held (team_start_gate)
assert ROWS + ROW*policy.ENGINE_ACTORS <= END


def enabled(settings):
    import mod_settings
    options = mod_settings.validate_settings(settings or {})
    return bool(options[mod_settings.REVIVE_KEY] and options[KEY])


def emit_assigned(a, out, index, temp=8):
    """out = ASSIGN[index] (corpse + 1, 0 = none). Clobbers temp only."""
    a.r(0, temp, 0, index, 2); a.li(out, ASSIGN); a.r(0x21, out, out, temp); a.lw(out, out)


ROW_SHIFT = ROW.bit_length() - 1
assert 1 << ROW_SHIFT == ROW


def row(a, out, index, temp=8):
    a.r(0, temp, 0, index, ROW_SHIFT); a.li(out, ROWS); a.r(0x21, out, out, temp)


def distance2(a, first, second):
    """f0 = squared world distance of two actors (actor +16/+20/+24). f1/f2 scratch."""
    a.emit((17 << 26) | (4 << 21) | (0 << 16) | (0 << 11))                  # mtc1 zero,f0
    for off in (16, 20, 24):
        a.i(49, 1, first, off); a.i(49, 2, second, off)
        a.emit((17 << 26) | (16 << 21) | (2 << 16) | (1 << 11) | (1 << 6) | 1)   # sub.s f1,f1,f2
        a.emit((17 << 26) | (16 << 21) | (1 << 16) | (1 << 11) | (1 << 6) | 2)   # mul.s f1,f1,f1
        a.emit((17 << 26) | (16 << 21) | (1 << 16) | (0 << 11) | (0 << 6) | 0)   # add.s f0,f0,f1


def within(a, base, offset, fail):
    """Branch to fail unless f0 <= the float at base+offset (NaN fails)."""
    a.i(49, 2, base, offset)
    a.emit((17 << 26) | (16 << 21) | (2 << 16) | (0 << 11) | 0x36)           # c.ole.s f0,f2
    a.branch(17, 8, 0, fail)                                                  # bc1f


def set_target(a, helper, target):
    """The mod's target table and the native AI descriptor of `helper` point at `target` (ffa_targeting's pair)."""
    import fresh_team_ai as ai
    a.r(0, 8, 0, helper, 2); a.li(9, core.TABLE); a.r(0x21, 8, 8, 9); a.sw(target, 8)
    a.r(0, 8, 0, helper, 6); a.li(9, ai.DESCRIPTORS[0]); a.r(0x21, 8, 8, 9)
    a.r(0, 9, 0, target, 6); a.li(10, ai.DESCRIPTORS[0]); a.r(0x21, 9, 9, 10); a.sw(9, 8, 24)


def plan_code():
    """Called by teammate_revive.TICK (version 8) once per active update, after its own gates passed."""
    import teammate_revive as revive
    a = Assembler(PLAN); revive.save(a)
    a.li(16, CONTROL); a.lw(8, 16, C['magic']); a.li(9, MAGIC); a.branch(5, 8, 9, 'done')
    a.lw(8, 16, C['manager']); a.lw(9, 28, -22364); a.branch(5, 8, 9, 'done')
    a.lw(17, 16, C['count']); a.li(8, core.MODE); a.lw(8, 8, 4); a.branch(5, 8, 17, 'done')
    a.li(8, revive.CONTROL); a.lw(8, 8, 12); a.i(11, 9, 8, 3); a.branch(4, 9, 0, 'done')
    if policy.emitted_squads() is None:
        a.addiu(9, 0, policy.FFA); a.branch(4, 8, 9, 'done')                 # free-for-all: no teammates
    # health drops (for "hit just now") and the players' order buttons, then the helpers (cpu_revive_brain)
    import cpu_revive_brain as brain
    a.call(brain.HITS); a.call(brain.ORDERS)

    # ---- every assigned helper: keep it on its way, hold it in reach, or let go -------------------------------------
    a.move(18, 0)
    a.label('helper')
    row(a, 19, 18)
    a.lw(8, 19, R['cooldown']); a.branch(4, 8, 0, 'cooled'); a.addiu(8, 8, -1); a.sw(8, 19, R['cooldown'])
    a.label('cooled')
    emit_assigned(a, 30, 18); a.branch(4, 30, 0, 'helper_next'); a.addiu(30, 30, -1)   # fp = corpse
    a.move(4, 18); a.call(revive.ACTOR); a.branch(4, 2, 0, 'release_cool')
    a.move(20, 2); a.move(21, 3)
    a.lw(8, 21); a.branch(6, 8, 0, 'release_cool')                            # the helper fell
    a.move(4, 30); a.call(revive.ACTOR); a.branch(4, 2, 0, 'release')
    a.move(22, 2); a.move(23, 3)
    a.lw(8, 23); a.branch(7, 8, 0, 'release')                                 # up again: done (or someone else)
    a.lw(8, 22, 0x948); a.addiu(9, 0, 216); a.branch(5, 8, 9, 'release')
    a.r(0, 8, 0, 30, 6); a.li(9, revive.ROWS); a.r(0x21, 8, 8, 9); a.lw(8, 8, revive.F['recovering'])
    a.branch(5, 8, 0, 'release')
    a.lw(8, 19, R['timer']); a.addiu(8, 8, 1); a.sw(8, 19, R['timer'])
    a.lw(9, 16, C['give_up']); a.r(0x2B, 9, 9, 8); a.branch(5, 9, 0, 'release_cool')
    a.lw(8, 19, R['state']); a.addiu(9, 0, HOLD); a.branch(4, 8, 9, 'holding')
    # approach: still healthy enough and not hit on the way; travel to the body, stop inside half the radius
    a.lw(8, 21); a.lw(9, 21, 4); a.addiu(10, 0, 10); a.r(0x18, 0, 8, 10); a.r(0x12, 8, 0)    # mult; mflo
    a.addiu(10, 0, 3); a.r(0x18, 0, 9, 10); a.r(0x12, 9, 0); a.r(0x2A, 8, 8, 9); a.branch(5, 8, 0, 'release_cool')
    a.lw(8, 21); a.lw(9, 19, R['hp']); a.r(0x2A, 8, 8, 9); a.branch(5, 8, 0, 'release_cool')   # hit on the way
    a.lw(8, 21); a.sw(8, 19, R['hp'])
    set_target(a, 18, 30)
    distance2(a, 20, 22); a.li(9, CONTROL); within(a, 9, C['arrive2'], 'travel')
    a.addiu(8, 0, HOLD); a.sw(8, 19, R['state'])
    a.sw(0, 19, R['mask']); a.sw(0, 19, R['ax']); a.sw(0, 19, R['ay']); a.jump('publish')
    a.label('travel')
    # Steer with the controls a player has: the stick toward the lock target (the body) and the dash button while
    # far; no progress for STALL updates (a wall, a rock): rise over it for RISE updates; a body far below or above:
    # descend / ascend. Every animation, sound, aura and collision is the game's own movement.
    # t4 = stalled (no 10 % progress for STALL updates), t5 = far (dash), then the height class decides.
    a.move(12, 0)
    a.i(57, 0, 19, R['d2']); a.lw(8, 19, R['best']); a.branch(4, 8, 0, 'progress')   # first update: baseline
    a.i(49, 1, 19, R['best']); a.i(49, 2, 9, C['progress'])
    a.emit((17 << 26) | (16 << 21) | (2 << 16) | (1 << 11) | (1 << 6) | 2)   # mul.s f1,f1,f2 (best * 0.9)
    a.emit((17 << 26) | (16 << 21) | (1 << 16) | (0 << 11) | 0x34)            # c.olt.s f0,f1
    a.branch(17, 8, 1, 'progress')                                            # bc1t: nearer
    a.lw(8, 19, R['stall']); a.addiu(8, 8, 1); a.sw(8, 19, R['stall'])
    a.lw(10, 9, C['stall_limit']); a.r(0x2A, 10, 8, 10); a.branch(5, 10, 0, 'steer')
    a.addiu(12, 0, 1); a.sw(0, 19, R['stall'])                                 # stalled: a wall, a rock, a body
    a.label('progress'); a.i(57, 0, 19, R['best']); a.sw(0, 19, R['stall'])
    a.label('steer')
    a.move(13, 0)
    a.lw(8, 9, C['dash_from2']); a.emit((17 << 26) | (4 << 21) | (8 << 16) | (2 << 11))   # mtc1 t0,f2
    a.emit((17 << 26) | (16 << 21) | (2 << 16) | (0 << 11) | 0x36)            # c.ole.s f0,f2
    a.branch(17, 8, 1, 'near'); a.addiu(13, 0, 1)                            # far
    a.label('near')
    a.lw(8, 19, R['rise']); a.branch(4, 8, 0, 'height'); a.addiu(8, 8, -1); a.sw(8, 19, R['rise'])
    a.lw(11, 9, C['walk_mask']); a.lw(10, 9, C['rise_mask']); a.r(0x25, 11, 11, 10); a.jump('stick')   # climbing
    a.label('height')                                     # y grows downward: body lower = its y larger
    a.i(49, 1, 22, 20); a.i(49, 2, 20, 20)
    a.emit((17 << 26) | (16 << 21) | (2 << 16) | (1 << 11) | (1 << 6) | 1)   # sub.s f1,f1,f2 (dy)
    a.i(49, 2, 9, C['height'])
    a.emit((17 << 26) | (16 << 21) | (1 << 16) | (2 << 11) | 0x34)            # c.olt.s f2,f1 (dy > h)
    a.branch(17, 8, 0, 'not_below')
    # high above the body: descend (dashing too while far: a dash homes on the lock target, height included)
    a.lw(11, 9, C['fall_mask']); a.branch(4, 13, 0, 'stick'); a.lw(10, 9, C['dash_mask']); a.r(0x25, 11, 11, 10)
    a.jump('stick')
    a.label('not_below')
    a.i(49, 2, 9, C['height_up'])                                             # -HEIGHT
    a.emit((17 << 26) | (16 << 21) | (2 << 16) | (1 << 11) | 0x34)            # c.olt.s f1,f2 (dy < -h)
    a.branch(17, 8, 0, 'level')
    a.lw(11, 9, C['rise_mask']); a.branch(4, 13, 0, 'stick'); a.lw(10, 9, C['dash_mask']); a.r(0x25, 11, 11, 10)
    a.jump('stick')
    a.label('level')                                      # about level: dash or walk; blocked: climb over it
    a.lw(11, 9, C['walk_mask']); a.branch(4, 13, 0, 'level_ready'); a.lw(11, 9, C['dash_mask'])
    a.label('level_ready'); a.branch(4, 12, 0, 'stick')
    a.lw(8, 19, R['episodes']); a.lw(10, 9, C['episodes']); a.r(0x2A, 10, 8, 10); a.branch(4, 10, 0, 'stick')
    a.addiu(8, 8, 1); a.sw(8, 19, R['episodes']); a.lw(8, 9, C['rise_updates']); a.sw(8, 19, R['rise'])
    a.lw(11, 9, C['walk_mask']); a.lw(10, 9, C['rise_mask']); a.r(0x25, 11, 11, 10)
    a.label('stick')
    # A dash keeps homing on its target after the button is let go: near the body, brake first (no input) and walk
    # the last steps once it has stopped, so it stops beside the body, not on it.
    a.branch(5, 13, 0, 'store'); a.lw(8, 20, 0x948); a.addiu(10, 0, DASH_ACTION); a.branch(5, 8, 10, 'store')
    a.move(11, 0)
    a.label('store')
    a.sw(11, 19, R['mask']); a.lw(8, 9, C['stick_x']); a.sw(8, 19, R['ax']); a.lw(8, 9, C['stick_y'])
    a.sw(8, 19, R['ay'])
    a.label('publish')                                   # the words the input decoder reads this update
    a.lw(8, 19, R['mask']); a.sw(8, 20, 0x127C); a.lw(8, 19, R['ax']); a.sw(8, 20, 0x1280)
    a.lw(8, 19, R['ay']); a.sw(8, 20, 0x1284)
    a.jump('helper_next')
    a.label('holding')
    a.lw(8, 21); a.lw(9, 19, R['hp']); a.r(0x2A, 8, 8, 9); a.branch(5, 8, 0, 'release_cool')   # hit while channelling
    a.lw(8, 21); a.sw(8, 19, R['hp'])
    set_target(a, 18, 30)
    for off in INPUT_WORDS: a.sw(0, 20, off)            # stands still, facing its lock target
    distance2(a, 20, 22); a.li(9, revive.CONTROL); within(a, 9, revive.CFG['radius_squared'], 'unhold')
    a.jump('helper_next')
    a.label('unhold')                                                          # the body slid away: travel again
    a.addiu(8, 0, APPROACH); a.sw(8, 19, R['state']); a.sw(0, 19, R['best']); a.jump('helper_next')
    a.label('release_cool')
    a.lw(8, 16, C['cooldown']); a.sw(8, 19, R['cooldown'])
    a.label('release')
    a.move(4, 18); a.call(RELEASE)
    a.label('helper_next'); a.addiu(18, 18, 1); a.branch(5, 18, 17, 'helper')

    # ---- every fallen teammate without a helper: initiative (cpu_revive_brain)
    import cpu_revive_brain as brain
    a.call(brain.INITIATIVE)
    a.label('done'); revive.restore(a); a.jr()
    data = a.finish(); assert PLAN+len(data) <= RELEASE, hex(len(data)); return data


RELEASE = BASE+0x1400


def release_code():
    """a0 helper: give the CPU flag and its target back, clear the assignment. t0..t3, a1 only."""
    import teammate_revive as revive
    import fresh_team_ai as ai
    a = Assembler(RELEASE)
    a.r(0, 8, 0, 4, ROW_SHIFT); a.li(9, ROWS); a.r(0x21, 9, 9, 8)            # t1 row
    a.r(0, 8, 0, 4, 2); a.li(10, core.POINTERS); a.r(0x21, 10, 10, 8); a.lw(10, 10)   # t2 actor
    a.lw(8, 9, R['state']); a.branch(4, 8, 0, 'flag_kept')
    a.branch(4, 10, 0, 'flag_kept')
    for off in INPUT_WORDS: a.sw(0, 10, off)                                  # neutral: its AI decides again
    a.label('flag_kept')
    a.lw(8, 9, R['state']); a.branch(4, 8, 0, 'target_kept')
    a.lw(5, 9, R['saved_target']); a.li(8, CONTROL); a.lw(8, 8, C['count']); a.r(0x2B, 8, 5, 8)
    a.branch(4, 8, 0, 'target_kept')
    a.r(0, 8, 0, 4, 2); a.li(11, core.TABLE); a.r(0x21, 8, 8, 11); a.sw(5, 8)
    a.r(0, 8, 0, 4, 6); a.li(11, ai.DESCRIPTORS[0]); a.r(0x21, 8, 8, 11)
    a.r(0, 11, 0, 5, 6); a.li(5, ai.DESCRIPTORS[0]); a.r(0x21, 11, 11, 5); a.sw(11, 8, 24)
    a.label('target_kept')
    for field in ('state', 'timer', 'hp', 'mask', 'ax', 'ay'): a.sw(0, 9, R[field])
    a.r(0, 8, 0, 4, 2); a.li(11, ASSIGN); a.r(0x21, 8, 8, 11); a.sw(0, 8)
    a.li(8, CONTROL); a.lw(11, 8, C['released']); a.addiu(11, 11, 1); a.sw(11, 8, C['released'])
    a.jr()
    data = a.finish(); assert RELEASE+len(data) <= WRITE, hex(len(data)); return data


WRITE = BASE+0x1500
AI_OUTPUT = A(0x208198)       # native: AI logical role a0, logical buttons a1, stick f12/f13 -> actor +0x127C..+0x1284


def write_code():
    """Hook on the native AI output writer: while a helper is on its way (or channelling), what its AI decides is
    replaced by the plan's controls; every other fighter and every other moment passes through untouched."""
    from native_map import A
    a = Assembler(WRITE); a.addiu(29, 29, -0x60)
    for i, r in enumerate((2, 3, 4, 5, 8, 9, 10, 11, 31)): a.i(63, r, 29, 8*i)
    a.li(8, CONTROL); a.lw(9, 8, C['magic']); a.li(10, MAGIC); a.branch(5, 9, 10, 'native')
    a.lw(9, 8, C['manager']); a.lw(10, 28, -22364); a.branch(5, 9, 10, 'native')
    a.lw(9, 8, C['assigned']); a.lw(10, 8, C['released']); a.branch(4, 9, 10, 'native')   # nobody travelling
    a.call(A(0x1DC1A0)); a.branch(4, 2, 0, 'native')                       # the logical role's actor
    a.li(8, CONTROL); a.lw(11, 8, C['count']); a.move(9, 0)
    a.label('scan'); a.r(0, 10, 0, 9, 2); a.li(8, core.POINTERS); a.r(0x21, 8, 8, 10); a.lw(8, 8)
    a.branch(5, 8, 2, 'next')
    a.r(0, 10, 0, 9, ROW_SHIFT); a.li(8, ROWS); a.r(0x21, 8, 8, 10); a.lw(10, 8, R['state']); a.branch(4, 10, 0, 'native')
    a.lw(5, 8, R['mask']); a.i(63, 5, 29, 24)                                 # a1 (restored below)
    a.i(49, 12, 8, R['ax']); a.i(49, 13, 8, R['ay']); a.jump('native')
    a.label('next'); a.addiu(9, 9, 1); a.branch(5, 9, 11, 'scan')
    a.label('native')
    for i, r in enumerate((2, 3, 4, 5, 8, 9, 10, 11, 31)): a.i(55, r, 29, 8*i)
    a.addiu(29, 29, 0x60)
    from prototype import ROOT, elf_reader
    from native_map import elf_path
    for word in struct.unpack('<2I', elf_reader(elf_path(ROOT))[2](AI_OUTPUT, 8)): a.emit(word)
    a.jump(AI_OUTPUT + 8)
    data = a.finish(); assert WRITE+len(data) <= CONTROL, hex(len(data)); return data


def control_bytes(manager, count, radius=40.0):
    control = bytearray(0x100)
    struct.pack_into('<4I', control, 0, MAGIC, manager, count, VERSION)
    struct.pack_into('<2If', control, C['give_up'], math.ceil(GIVE_UP_SECONDS*ACTOR_HZ),
                     math.ceil(COOLDOWN_SECONDS*ACTOR_HZ), DANGER*DANGER)
    struct.pack_into('<2f', control, C['arrive2'], (radius*ARRIVE)**2, STEP)
    struct.pack_into('<f3I', control, C['progress'], 0.9, math.ceil(STALL_SECONDS*ACTOR_HZ),
                     math.ceil(RISE_SECONDS*ACTOR_HZ), WALK_MASK)
    struct.pack_into('<If2If2f', control, C['dash_mask'], DASH_MASK, (radius*DASH_FROM)**2, RISE_MASK, FALL_MASK,
                     HEIGHT, STICK_X, STICK_Y)
    struct.pack_into('<fI', control, C['height_up'], -HEIGHT, CLIMBS)
    return bytes(control)


def hook():
    from native_map import A
    return (AI_OUTPUT, struct.pack('<2I', (2 << 26) | (WRITE >> 2), 0))


def pieces(manager, count, radius=40.0):
    return [(PLAN, plan_code()), (RELEASE, release_code()), (WRITE, write_code()),
            (CONTROL, control_bytes(manager, count, radius)),
            (ASSIGN, bytes(4*policy.ENGINE_ACTORS)), (ROWS, bytes(ROW*policy.ENGINE_ACTORS)), hook()]


def build_memory(ram, settings=None, source='<prepared>', seed=None):
    """After teammate_revive (version 8), revive_targeting and ffa_targeting (their helper variants), and the
    viewport HUD (the prompts). seed: the initiative's xorshift seed (default: random per match; a shared prepared
    match would pass one seed for every PC)."""
    import random
    import teammate_revive as revive
    import cpu_revive_brain as brain
    import ffa_targeting as ffa
    if not enabled(settings):
        return dict(source=str(source), blocks=[], status='CPU REVIVAL OFF')
    if len(ram) != 0x8000000:
        raise ValueError('CPU revival requires 128 MiB captured RAM')
    u = lambda p: struct.unpack_from('<I', ram, p)[0]
    if u(revive.CONTROL) != revive.MAGIC:
        return dict(source=str(source), blocks=[], status='CPU REVIVAL: NO REVIVAL IN THIS MATCH')
    squads = policy.emitted_squads() is not None
    if u(revive.CONTROL+12) not in (policy.TEAMS, policy.COOP) and not (squads and u(revive.CONTROL+12) == policy.FFA):
        return dict(source=str(source), blocks=[], status='CPU REVIVAL: NO TEAMMATES IN THIS MODE')
    if u(revive.CONTROL+24) != revive.HELPERS_VERSION:
        raise ValueError('CPU revival needs the revival image that admits helpers')
    manager, count = u(core.ACTORS), u(core.MODE+4)
    if (u(revive.CONTROL+4), u(revive.CONTROL+8)) != (manager, count):
        raise ValueError('CPU revival belongs to another match')
    radius = struct.unpack_from('<f', ram, revive.CONTROL + revive.CFG['radius'])[0]
    built = pieces(manager, count, radius)
    if u(CONTROL) == MAGIC:
        if any(ram[p:p+len(d)] != d for p, d in built[:3] + built[-1:]):
            raise ValueError('CPU revival installation changed')
        return dict(source=str(source), blocks=[], status='CPU REVIVAL VERIFIED', control=CONTROL)
    if any(ram[BASE:END]) or any(ram[brain.BASE:brain.END]):
        raise ValueError('CPU revival reservation occupied')
    from prototype import ROOT, elf_reader
    from native_map import elf_path
    site, _ = hook()
    if ram[site:site+8] != elf_reader(elf_path(ROOT))[2](site, 8):
        return dict(source=str(source), blocks=[], status='CPU REVIVAL: THE AI OUTPUT WRITER IS ALREADY HOOKED')
    control = bytearray(dict(built)[CONTROL])
    struct.pack_into('<I', control, brain.C_SEED, (seed if seed is not None else random.getrandbits(32)) or 1)
    built = [(p, bytes(control) if p == CONTROL else d) for p, d in built] + brain.pieces(settings)
    # The dynamic targeting must leave travelling helpers alone: its helper variant (the two-team composition asks
    # for it; three to five teams get it here, in place of their own copy's plain APPLY).
    name = ffa.installed_mode(ram)
    if name is not None and not ffa.installed_helpers(ram, name):
        plain, helped = ffa.apply_code(name), ffa.apply_code(name, True)
        if any(ram[ffa.APPLY+len(plain):ffa.APPLY+len(helped)]): raise ValueError('Dynamic targeting tail occupied')
        built.append((ffa.APPLY, helped))
    image = bytearray(ram)
    for p, d in built: image[p:p+len(d)] = d
    built += brain.hud_patch(image)
    return dict(serial=SERIAL, crc=CRC, source=str(source), control=CONTROL, status='CPU TEAMMATES REVIVE',
                blocks=[dict(address=p, expected_hex=ram[p:p+len(d)].hex(), data_hex=d.hex()) for p, d in built])