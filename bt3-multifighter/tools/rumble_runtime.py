"""Royal Rumble guest program: entrants arrive one after another into one continuous match.

Built on the Fighter Gauntlet's guest machinery, in its reservation (a match is either a gauntlet or a rumble): the
gauntlet's TICK/UPDATE chain, slot GATES, COPIER/RUNNER (unheld reload jobs), ADMIT (story ARRIVAL spawn, stand up,
HP and CPU level), PLACE (arc placement), AURA and WATCH are installed unchanged. This module adds:

- RUMBLE (at the gauntlet's WAVE entry, called by its UPDATE every unpaused update):
  - INIT until the story clock starts ("Fight!"), then every participant's start mark is recorded (bodies of the
    eliminated are parked there) and the entry clock starts;
  - FIGHT: each slot's fighter is tracked. HP 0 eliminates (KO rules) unless the rules are "ring-outs only" and the
    fighter was not ringed out (tournament_ringout's per-fighter bit): then it is stunned and stands up again with a
    quarter bar after STUN seconds (the native get-up request teammate_revive uses), and is eliminated at its
    stun_limit-th KO. An elimination is credited to the killer the kill feed attributed (guest_killfeed EVENTS, only
    events newer than the victim's entry). The body is removed after `vanish` (a leader hidden by the story, an extra
    consumed), so the host can load the next entrant into that slot;
  - entries: the next READY entrant (lowest roster index) is admitted when the entry clock runs out or the field is
    smaller than min_field; the clock restarts at each entry;
  - the end: FFA when nobody is left to enter and at most one fighter stands; teams when only one team has a fighter
    standing or still to enter. A BOARD (the result board, `board` updates) comes first, then the story's forced
    result word names the winner's native side and the native result follows.
- the draw (chained in front of the story's world draw, and per view in split screen as the gauntlet's VIEW):
  "NEXT ENTRANT ss - n LEFT", "NAME ENTERS!", "NAME IS OUT!", the board (winner and finishing order with each
  fighter's eliminations), the watched fighter's name when spectating.

Everything the program needs is in guest RAM (RC, ENTRANTS, the gauntlet SLOTS rows); the host only loads fighters
into free slots (rumble_mode.Service) and marks them READY. PINE never writes code.
"""
import struct

from native_map import A, ACTOR_HZ, CRC, SERIAL
from prototype import Assembler
import fresh_team_combat as core
import guest_killfeed as feed
import team_participation as part
import gauntlet_runtime as rt

BASE, END = rt.BASE, rt.END
CONTROL, SLOTS, S = rt.CONTROL, rt.SLOTS, rt.S
RUMBLE = rt.WAVE                      # called by the gauntlet's UPDATE (C['waves'] != 0)
FIND = rt.FIND                        # lowest READY entrant -> v0 entrant, v1 slot
DRAW, VIEW = rt.DRAW, rt.VIEW         # world draw wrapper / per-view extension entry (same addresses as the gauntlet)
RC = BASE + 0x10000                   # rumble control (the gauntlet's wave table region: a rumble has no waves)
ENTRANTS = RC + 0x200                 # 32 x 32 bytes
LINES = RC + 0x800                    # composed HUD lines, 16 x 64 bytes
STRINGS = rt.STRINGS                  # texts and names
BODY = BASE + 0x12000                 # the HUD body (one view), called by DRAW and VIEW
MAGIC = 0x31424D52                    # 'RMB1'
MAX_ENTRANTS, ENTRANT_STRIDE, LINE_STRIDE = 32, 32, 64
QUEUED, READY, IN, OUT, SKIPPED = range(5)
INIT, FIGHT, BOARD, WON = range(4)
FFA, TEAMS = 0, 1
KO_ONLY, KO_RINGOUT, RINGOUT_ONLY = range(3)
ELIMINATIONS = ('ko', 'ko_ringout', 'ringout')
NO_TEAM = 0xFF
R = dict(magic=0, count=4, variant=8, elimination=12, state=16, next_entry=20, entry_ticks=24, min_field=28,
         stun_ticks=32, stun_hp=36, stun_limit=40, entered=44, out_count=48, alive=52, left=56, last_in=60,
         in_until=64, last_out=68, out_until=72, board_until=76, winner=80, winner_side=84, humans=88, waiting=92,
         banner=96, board=100, alive_mask=104, team_mask=108, ringout=112, spectating=116, stuns_total=120,
         credited=124, t_next=128, t_left=132, t_field=136, t_enters=140, t_out=144, t_winner=148, t_board=152,
         t_ringout=156, t_loading=160, t_elims=164, draws=168, t_team1=172, t_team2=176, slot_entrant=192, stuns=240, stun_tick=288,
         feed_at=336, order=384)
E = dict(character=0, team=4, state=8, slot=12, elims=16, name=20, place=24, killer=28)
# The existing control block has room for one costume byte per queued entrant.
COSTUMES = 0x1C0
assert R['order'] + MAX_ENTRANTS <= COSTUMES and COSTUMES + MAX_ENTRANTS <= 0x200
BOARD_LINES = 9
DEFAULT_TIMING = dict(vanish=5, release=2.5, banner=3, board=6, stun=4)
STUN_LIMIT = 3
SAVE = tuple(range(16, 24)) + (30, 31)
WHITE, GOLD, RED, DIM = rt.WHITE, rt.GOLD, rt.RED, 0x80A0A0A0
assert RC + R['order'] + MAX_ENTRANTS <= ENTRANTS and ENTRANTS + MAX_ENTRANTS * ENTRANT_STRIDE <= LINES
assert LINES + 16 * LINE_STRIDE <= BODY and RUMBLE + 0x3800 == FIND


def frame(a, size=0x80):
    a.addiu(29, 29, -size)
    for i, r in enumerate(SAVE):
        a.i(63, r, 29, i * 8)


def unframe(a, size=0x80):
    for i, r in enumerate(SAVE):
        a.i(55, r, 29, i * 8)
    a.addiu(29, 29, size)
    a.jr()


def emit_bit(a, out, index):
    """out = 1 << index (sllv)."""
    a.addiu(out, 0, 1); a.r(4, out, index, out)


def emit_entrant(a, out, index_reg):
    """out = ENTRANTS + index * 32 (t0)."""
    a.r(0, out, 0, index_reg, 5); a.li(8, ENTRANTS); a.r(0x21, out, out, 8)


def emit_slot_entrant(a, out, physical_reg):
    """out = RC.slot_entrant[physical] (t0)."""
    a.r(0, 8, 0, physical_reg, 2); a.r(0x21, 8, 8, 22); a.lw(out, 8, R['slot_entrant'])


def emit_aura(a):
    """End the auras of physical s1's model (gauntlet AURA), when the run installed it."""
    tag = f'au{len(a.words)}'
    a.lw(8, 16, rt.C['cleanup']); a.branch(4, 8, 0, tag)
    a.r(0, 9, 0, 17, 2); a.li(8, core.POINTERS); a.r(0x21, 8, 8, 9); a.lw(8, 8); a.lw(4, 8, 12)
    a.call(rt.AURA)
    a.lw(8, 16, rt.C['cleanups']); a.r(0x21, 8, 8, 2); a.sw(8, 16, rt.C['cleanups'])
    a.label(tag)


def emit_park(a, fail):
    """Put physical s1's body (bit s7, slot row s4) back on its recorded start mark (t0..t4)."""
    a.lw(8, 16, rt.C['homes']); a.r(0x24, 8, 8, 23); a.branch(4, 8, 0, fail)
    a.r(0, 9, 0, 17, 2); a.li(8, core.POINTERS); a.r(0x21, 8, 8, 9); a.lw(10, 8)
    a.lw(11, 10, 12); a.i(11, 8, 11, 12); a.branch(4, 8, 0, fail)
    a.r(0, 11, 0, 11, 2); a.li(8, core.MODELS); a.r(0x21, 8, 8, 11); a.lw(11, 8)
    a.branch(4, 11, 0, fail)
    for k in (0, 4, 8):
        a.lw(12, 20, S['home'] + k); a.sw(12, 10, 0x10 + k); a.sw(12, 10, 0x100 + k); a.sw(12, 11, 2416 + k)
        a.sw(0, 10, 0x30 + k)


# ---------------------------------------------------------------- the state machine
def rumble_code():
    import extra_specials as specials
    import quad_controller
    import quad_lifecycle
    import spectator_switch as spec
    import spectator_takeover as takeover
    import story_runtime as story
    import tournament_ringout as ring
    a = Assembler(RUMBLE); frame(a)
    a.li(16, CONTROL); a.li(22, RC)
    a.lw(8, 22); a.li(9, MAGIC); a.branch(5, 8, 9, 'done')
    a.lw(8, 22, R['state'])
    a.addiu(9, 0, WON); a.branch(4, 8, 9, 'done')
    a.addiu(9, 0, BOARD); a.branch(4, 8, 9, 'board')
    a.branch(5, 8, 0, 'fight')
    # INIT: wait for "Fight!" (the story clock), record every participant's start mark, start the entry clock.
    a.li(8, story.CONTROL + 12); a.lw(8, 8); a.branch(4, 8, 0, 'done')
    a.move(17, 0); a.move(19, 0)
    a.label('home_loop')
    emit_bit(a, 23, 17); a.lw(8, 16, rt.C['participants']); a.r(0x24, 8, 8, 23); a.branch(4, 8, 0, 'home_next')
    rt.emit_body(a, 17, 'home_next', actor=21, model=10)
    a.r(0, 9, 0, 17, 6); a.li(8, SLOTS); a.r(0x21, 20, 8, 9)
    for k in (0, 4, 8):
        a.lw(12, 10, 2416 + k); a.sw(12, 20, S['home'] + k)
    a.r(0x25, 19, 19, 23)
    a.label('home_next'); a.addiu(17, 17, 1); a.i(11, 8, 17, 12); a.branch(5, 8, 0, 'home_loop')
    a.sw(19, 16, rt.C['homes'])
    a.lw(8, 16, rt.C['tick']); a.lw(9, 22, R['entry_ticks']); a.r(0x21, 9, 8, 9); a.sw(9, 22, R['next_entry'])
    a.addiu(8, 0, FIGHT); a.sw(8, 22, R['state'])
    a.jump('fight')
    # BOARD: the result board shows, then the story's forced result names the winner's side.
    a.label('board')
    a.lw(8, 16, rt.C['tick']); a.lw(9, 22, R['board_until']); a.r(0x2B, 8, 8, 9); a.branch(5, 8, 0, 'done')
    a.lw(8, 22, R['winner_side']); a.addiu(8, 8, 1); a.li(9, story.CONTROL + 96); a.sw(8, 9)
    a.addiu(8, 0, WON); a.sw(8, 22, R['state'])
    a.jump('done')

    # FIGHT ------------------------------------------------------------------------------------------------------
    a.label('fight')
    a.sw(0, 22, R['alive']); a.sw(0, 22, R['alive_mask']); a.sw(0, 22, R['team_mask'])
    a.move(17, 0)
    a.label('slot_loop')
    a.lw(8, 16, rt.C['count']); a.r(0x2B, 8, 17, 8); a.branch(4, 8, 0, 'slots_done')
    emit_bit(a, 23, 17)
    a.r(0, 9, 0, 17, 6); a.li(8, SLOTS); a.r(0x21, 20, 8, 9)                       # s4 slot row
    a.lw(8, 20, S['state'])
    a.addiu(9, 0, rt.ACTIVE); a.branch(4, 8, 9, 'active')
    a.addiu(9, 0, rt.KO); a.branch(4, 8, 9, 'knocked')
    a.addiu(9, 0, rt.VANISHED); a.branch(4, 8, 9, 'vanished')
    a.jump('slot_next')

    # ACTIVE: alive, stunned, or eliminated now.
    a.label('active')
    rt.emit_hp_row(a, 17, 'slot_next')                                                # s2 actor, s5 HP row
    a.lw(8, 21); a.branch(6, 8, 0, 'down')
    # Standing. A stun ended by the native get-up is over.
    a.r(0, 9, 0, 17, 2); a.r(0x21, 9, 9, 22); a.sw(0, 9, R['stun_tick'])
    a.label('counted')
    a.lw(8, 22, R['alive']); a.addiu(8, 8, 1); a.sw(8, 22, R['alive'])
    a.lw(8, 22, R['alive_mask']); a.r(0x25, 8, 8, 23); a.sw(8, 22, R['alive_mask'])
    emit_slot_entrant(a, 19, 17)
    a.i(11, 8, 19, MAX_ENTRANTS); a.branch(4, 8, 0, 'release')
    emit_entrant(a, 9, 19); a.lw(9, 9, E['team']); a.i(11, 8, 9, 2); a.branch(4, 8, 0, 'release')
    emit_bit(a, 10, 9); a.lw(8, 22, R['team_mask']); a.r(0x25, 8, 8, 10); a.sw(8, 22, R['team_mask'])
    # A fighter admitted mid-match: taunt once it stands idle, then its CPU flag back after `release`.
    a.label('release')
    a.lw(8, 21); a.branch(6, 8, 0, 'slot_next')                                        # a stunned body: no
    a.lw(8, 20, S['admitted']); a.branch(4, 8, 0, 'slot_next')
    a.lw(8, 16, rt.C['tick']); a.lw(9, 20, S['admitted']); a.r(0x23, 8, 8, 9); a.lw(9, 16, rt.C['release'])
    a.r(0x2B, 8, 8, 9); a.branch(5, 8, 0, 'taunt')
    a.addiu(8, 0, 1); rt.emit_cpu(a, 17, 8, 18); a.sw(0, 20, S['admitted']); a.jump('slot_next')
    a.label('taunt')
    a.lw(8, 20, S['taunted']); a.branch(5, 8, 0, 'slot_next')
    a.lw(8, 18, 0x948)
    for value in (11, 15, 17):
        a.addiu(9, 0, value); a.branch(4, 8, 9, 'idle')
    a.jump('slot_next')
    a.label('idle'); a.lw(8, 18, 0x94C); a.addiu(9, 0, -1); a.branch(5, 8, 9, 'slot_next')
    a.addiu(8, 0, 1); a.sw(8, 20, S['taunted'])
    a.move(4, 18); a.addiu(5, 0, 67); a.call(A(0x1E0290))
    a.jump('slot_next')

    # HP 0: a ring-out (tournament_ringout's bit for this fighter) or a KO.
    a.label('down')
    a.sw(0, 22, R['ringout'])
    a.li(8, ring.CONTROL); a.lw(9, 8); a.li(10, ring.MAGIC); a.branch(5, 9, 10, 'not_ringed')
    a.lw(9, 8, ring.F['eliminated']); a.r(0x24, 9, 9, 23); a.branch(4, 9, 0, 'not_ringed')
    a.addiu(9, 0, 1); a.sw(9, 22, R['ringout']); a.jump('eliminate')
    a.label('not_ringed')
    a.lw(8, 22, R['elimination']); a.addiu(9, 0, RINGOUT_ONLY); a.branch(5, 8, 9, 'eliminate')
    # Ring-outs only: a KO stuns. First update of this KO: count it (the stun_limit-th one eliminates).
    a.r(0, 19, 0, 17, 2); a.r(0x21, 19, 19, 22)                                       # s3 = RC + 4p
    a.lw(8, 19, R['stun_tick']); a.branch(5, 8, 0, 'stunned')
    a.lw(8, 19, R['stuns']); a.addiu(8, 8, 1); a.sw(8, 19, R['stuns'])
    a.lw(9, 22, R['stuns_total']); a.addiu(9, 9, 1); a.sw(9, 22, R['stuns_total'])
    a.lw(9, 22, R['stun_limit']); a.r(0x2B, 9, 8, 9); a.branch(4, 9, 0, 'eliminate')
    a.lw(8, 16, rt.C['tick']); a.sw(8, 19, R['stun_tick']); a.jump('counted')
    a.label('stunned')
    a.lw(9, 16, rt.C['tick']); a.r(0x23, 9, 9, 8); a.lw(10, 22, R['stun_ticks']); a.r(0x2B, 9, 9, 10)
    a.branch(5, 9, 0, 'counted')
    # The stun is over: a quarter bar (never above the maximum) and the native get-up request.
    a.lw(8, 22, R['stun_hp']); a.lw(9, 21, 4); a.r(0x2B, 10, 9, 8); a.branch(4, 10, 0, 'stun_hp')
    a.move(8, 9)
    a.label('stun_hp'); a.sw(8, 21)
    a.addiu(8, 0, 91); a.sw(8, 18, 0x964)
    a.lw(8, 16, rt.C['tick']); a.sw(8, 19, R['stun_tick'])                             # until it stands
    a.jump('counted')

    # Eliminated: the slot's fighter is out; credit its killer; the body goes after `vanish`.
    a.label('eliminate')
    a.addiu(8, 0, rt.KO); a.sw(8, 20, S['state']); a.lw(8, 16, rt.C['tick']); a.sw(8, 20, S['ko_tick'])
    a.r(0, 9, 0, 17, 2); a.r(0x21, 9, 9, 22); a.sw(0, 9, R['stun_tick'])
    emit_slot_entrant(a, 19, 17)
    a.i(11, 8, 19, MAX_ENTRANTS); a.branch(4, 8, 0, 'slot_next')
    emit_entrant(a, 21, 19)                                                           # s5 = its entrant row
    a.addiu(8, 0, OUT); a.sw(8, 21, E['state'])
    a.lw(8, 22, R['out_count']); a.addiu(8, 8, 1); a.sw(8, 22, R['out_count'])
    a.li(9, RC + R['order'] - 1); a.r(0x21, 9, 9, 8); a.i(40, 19, 9, 0)              # order[out_count - 1]
    a.lw(9, 22, R['count']); a.r(0x23, 9, 9, 8); a.addiu(9, 9, 1); a.sw(9, 21, E['place'])
    a.addiu(8, 0, -1); a.sw(8, 21, E['killer'])
    a.sw(19, 22, R['last_out']); a.lw(8, 16, rt.C['tick']); a.lw(9, 22, R['banner']); a.r(0x21, 8, 8, 9)
    a.sw(8, 22, R['out_until'])
    # The newest kill-feed event for this fighter, newer than its entry: its attributed killer.
    a.li(8, feed.CONTROL); a.lw(9, 8); a.branch(4, 9, 0, 'slot_next')
    a.li(12, feed.EVENTS); a.move(13, 0)
    a.label('event_loop')
    a.lw(8, 12, 28); a.branch(4, 8, 0, 'event_next')
    a.lw(8, 12, 12); a.branch(5, 8, 17, 'event_next')
    a.r(0, 9, 0, 17, 2); a.r(0x21, 9, 9, 22); a.lw(9, 9, R['feed_at']); a.lw(8, 12); a.r(0x2B, 8, 8, 9)
    a.branch(5, 8, 0, 'event_next')
    a.lw(10, 12, 16); a.branch(4, 10, 17, 'slot_next')
    a.lw(8, 16, rt.C['count']); a.r(0x2B, 8, 10, 8); a.branch(4, 8, 0, 'slot_next')
    emit_slot_entrant(a, 11, 10)
    a.i(11, 8, 11, MAX_ENTRANTS); a.branch(4, 8, 0, 'slot_next')
    a.sw(11, 21, E['killer'])
    emit_entrant(a, 9, 11); a.lw(8, 9, E['elims']); a.addiu(8, 8, 1); a.sw(8, 9, E['elims'])
    a.lw(8, 22, R['credited']); a.addiu(8, 8, 1); a.sw(8, 22, R['credited'])
    a.jump('slot_next')
    a.label('event_next'); a.addiu(12, 12, 32); a.addiu(13, 13, 1); a.i(11, 8, 13, feed.MAX_EVENTS)
    a.branch(5, 8, 0, 'event_loop')
    a.jump('slot_next')

    # KO: after `vanish` updates the body is removed (a leader hidden by the story, an extra consumed) and parked.
    a.label('knocked')
    a.lw(8, 16, rt.C['tick']); a.lw(9, 20, S['ko_tick']); a.r(0x23, 8, 8, 9); a.lw(9, 16, rt.C['vanish'])
    a.r(0x2B, 8, 8, 9); a.branch(5, 8, 0, 'slot_next')
    a.i(11, 8, 17, 2); a.branch(4, 8, 0, 'remove_extra')
    a.li(8, story.CONTROL + 112); a.lw(9, 8); a.r(0x25, 9, 9, 23); a.sw(9, 8); a.jump('removed')
    a.label('remove_extra')
    a.li(8, part.CONSUMED); a.lw(9, 8); a.r(0x25, 9, 9, 23); a.sw(9, 8)
    a.li(8, specials.CONTROL); a.lw(9, 8); a.branch(4, 9, 0, 'no_extra_hum')
    a.lw(9, 8, 20); a.r(0x27, 10, 23, 0); a.r(0x24, 9, 9, 10); a.sw(9, 8, 20)
    a.label('no_extra_hum')
    a.li(8, quad_controller.CONTROL); a.lw(9, 8); a.li(10, quad_controller.MAGIC); a.branch(5, 9, 10, 'no_quad_pad')
    for seat in range(4):
        skip = f'qp_next_{seat}'
        a.lw(9, 8, 0x40 + 4 * seat); a.branch(5, 9, 17, skip)
        a.addiu(9, 0, -1); a.sw(9, 8, 0x40 + 4 * seat)
        a.label(skip)
    a.label('no_quad_pad')
    a.li(8, quad_lifecycle.CONTROL); a.lw(9, 8, quad_lifecycle.F['human_ports']); a.branch(4, 9, 0, 'no_quad_life')
    for seat in range(4):
        skip = f'ql_next_{seat}'
        a.lw(9, 8, quad_lifecycle.F['owned'] + 4 * seat); a.branch(5, 9, 17, skip)
        a.addiu(9, 0, -1); a.sw(9, 8, quad_lifecycle.F['owned'] + 4 * seat)
        a.sw(0, 8, quad_lifecycle.F['held'] + 4 * seat); a.sw(0, 8, quad_lifecycle.F['watching'] + 4 * seat)
        a.label(skip)
    a.label('no_quad_life')
    a.li(8, spec.CONTROL); a.lw(9, 8); a.li(10, spec.MAGIC); a.branch(5, 9, 10, 'no_takeover')
    a.lw(9, 8, takeover.F['version']); a.addiu(10, 0, takeover.VERSION); a.branch(5, 9, 10, 'no_takeover')
    for port in range(2):
        skip = f'tk_next_{port}'
        a.lw(9, 8, takeover.F['owned'] + 4 * port); a.branch(5, 9, 17, skip)
        a.addiu(9, 0, -1); a.sw(9, 8, takeover.F['owned'] + 4 * port)
        a.sw(0, 8, takeover.F['held'] + 4 * port); a.sw(0, 8, takeover.F['watching'] + 4 * port)
        a.label(skip)
    a.label('no_takeover')
    a.label('removed')
    a.addiu(8, 0, rt.VANISHED); a.sw(8, 20, S['state'])
    a.r(0, 9, 0, 17, 2); a.r(0x21, 9, 9, 22); a.addiu(8, 0, -1); a.sw(8, 9, R['slot_entrant'])
    emit_aura(a)
    emit_park(a, 'slot_next')
    a.jump('slot_next')
    # A vanished body stays gone: its auras end again; a (still simulated) hidden leader stays at its start mark.
    a.label('vanished')
    emit_aura(a)
    a.i(11, 8, 17, 2); a.branch(4, 8, 0, 'slot_next')
    emit_park(a, 'slot_next')
    a.label('slot_next'); a.addiu(17, 17, 1); a.jump('slot_loop')

    a.label('slots_done')
    a.li(16, CONTROL); a.li(22, RC)
    # Entrants still to come (queued or loaded) and the teams they belong to.
    a.move(17, 0); a.move(19, 0); a.move(20, 0)                                        # s3 left, s4 their teams
    a.label('left_loop')
    a.lw(8, 22, R['count']); a.r(0x2B, 8, 17, 8); a.branch(4, 8, 0, 'left_done')
    emit_entrant(a, 9, 17); a.lw(8, 9, E['state'])
    a.i(11, 10, 8, IN); a.branch(4, 10, 0, 'left_next')                                 # QUEUED / READY
    a.addiu(19, 19, 1)
    a.lw(8, 9, E['team']); a.i(11, 10, 8, 2); a.branch(4, 10, 0, 'left_next')
    emit_bit(a, 10, 8); a.r(0x25, 20, 20, 10)
    a.label('left_next'); a.addiu(17, 17, 1); a.jump('left_loop')
    a.label('left_done')
    a.sw(19, 22, R['left'])
    # PLACE sets an entrant on an arc facing the fighters standing now.
    a.lw(8, 22, R['alive_mask']); a.sw(8, 16, rt.C['player_mask'])
    # Spectating: the watch switch (L1/R1) once no player's fighter stands (single-screen only).
    a.lw(8, 22, R['humans']); a.branch(4, 8, 0, 'watch_set')
    a.addiu(9, 8, -1); a.r(0x24, 9, 9, 8); a.branch(5, 9, 0, 'win_check')
    a.lw(9, 22, R['alive_mask']); a.r(0x24, 9, 9, 8); a.branch(5, 9, 0, 'win_check')
    a.label('watch_set')
    a.addiu(8, 0, 1); a.sw(8, 16, rt.C['spectate']); a.sw(8, 22, R['spectating'])
    # The end.
    a.label('win_check')
    a.lw(8, 22, R['variant']); a.addiu(9, 0, TEAMS); a.branch(4, 8, 9, 'teams_end')
    a.branch(5, 19, 0, 'entry')
    a.lw(8, 22, R['alive']); a.i(11, 8, 8, 2); a.branch(4, 8, 0, 'entry')
    a.jump('the_end')
    a.label('teams_end')
    a.lw(8, 22, R['team_mask']); a.r(0x25, 8, 8, 20)                                 # teams still in
    a.addiu(9, 8, -1); a.r(0x24, 9, 9, 8); a.branch(5, 9, 0, 'entry')                  # two or more
    a.label('the_end')
    # Winner: the first standing fighter (FFA: the only one); nobody standing: the last one out.
    a.lw(19, 22, R['last_out']); a.move(17, 0); a.lw(20, 22, R['last_out'])
    a.label('winner_loop')
    a.lw(8, 16, rt.C['count']); a.r(0x2B, 8, 17, 8); a.branch(4, 8, 0, 'winner_known')
    emit_bit(a, 9, 17); a.lw(8, 22, R['alive_mask']); a.r(0x24, 8, 8, 9); a.branch(4, 8, 0, 'winner_next')
    emit_slot_entrant(a, 19, 17); a.jump('winner_known')
    a.label('winner_next'); a.addiu(17, 17, 1); a.jump('winner_loop')
    a.label('winner_known')
    a.sw(19, 22, R['winner'])
    a.i(11, 8, 19, MAX_ENTRANTS); a.branch(4, 8, 0, 'side_known')
    emit_entrant(a, 9, 19); a.addiu(8, 0, 1); a.sw(8, 9, E['place'])
    a.lw(8, 9, E['slot']); a.i(12, 8, 8, 1); a.sw(8, 22, R['winner_side'])
    a.label('side_known')
    # Two teams: the winner's standing teammates share first place and follow the winner on the board.
    a.lw(8, 22, R['variant']); a.addiu(9, 0, TEAMS); a.branch(5, 8, 9, 'board_start')
    a.move(17, 0)
    a.label('mates')
    a.lw(8, 16, rt.C['count']); a.r(0x2B, 8, 17, 8); a.branch(4, 8, 0, 'board_start')
    emit_bit(a, 9, 17); a.lw(8, 22, R['alive_mask']); a.r(0x24, 8, 8, 9); a.branch(4, 8, 0, 'mates_next')
    emit_slot_entrant(a, 20, 17); a.i(11, 8, 20, MAX_ENTRANTS); a.branch(4, 8, 0, 'mates_next')
    a.lw(8, 22, R['winner']); a.branch(4, 20, 8, 'mates_next')
    emit_entrant(a, 9, 20); a.addiu(8, 0, 1); a.sw(8, 9, E['place'])
    a.lw(8, 22, R['out_count']); a.addiu(8, 8, 1); a.sw(8, 22, R['out_count'])
    a.li(9, RC + R['order'] - 1); a.r(0x21, 9, 9, 8); a.i(40, 20, 9, 0)
    a.label('mates_next'); a.addiu(17, 17, 1); a.jump('mates')
    a.label('board_start')
    a.lw(8, 16, rt.C['tick']); a.lw(9, 22, R['board']); a.r(0x21, 8, 8, 9); a.sw(8, 22, R['board_until'])
    a.addiu(8, 0, BOARD); a.sw(8, 22, R['state'])
    a.jump('done')

    # Entries: on the clock, or at once below the minimum field; the lowest READY entrant.
    a.label('entry')
    a.lw(8, 22, R['left']); a.branch(4, 8, 0, 'done')
    a.lw(8, 22, R['alive']); a.lw(9, 22, R['min_field']); a.r(0x2B, 8, 8, 9); a.branch(5, 8, 0, 'due')
    a.lw(8, 16, rt.C['tick']); a.lw(9, 22, R['next_entry']); a.r(0x2B, 8, 8, 9); a.branch(5, 8, 0, 'done')
    a.label('due')
    a.call(FIND); a.li(16, CONTROL); a.li(22, RC)
    a.branch(1, 2, 0, 'none_ready')                                                   # v0 < 0
    a.move(19, 2); a.move(17, 3)                                                      # s3 entrant, s1 slot
    # A recycled slot keeps no ring-out from its previous fighter (tournament_ringout re-zeroes that HP).
    a.li(8, ring.CONTROL); a.lw(9, 8); a.li(10, ring.MAGIC); a.branch(5, 9, 10, 'admit')
    emit_bit(a, 10, 17); a.r(0x27, 10, 10, 0)
    a.lw(9, 8, ring.F['eliminated']); a.r(0x24, 9, 9, 10); a.sw(9, 8, ring.F['eliminated'])
    a.lw(9, 8, ring.F['final']); a.r(0x24, 9, 9, 10); a.sw(9, 8, ring.F['final'])
    a.label('admit')
    a.move(4, 17); a.call(rt.ADMIT); a.li(16, CONTROL); a.li(22, RC)
    a.branch(4, 2, 0, 'done')                                                         # refused: next update
    emit_entrant(a, 9, 19); a.addiu(8, 0, IN); a.sw(8, 9, E['state'])
    a.r(0, 9, 0, 17, 2); a.r(0x21, 9, 9, 22)
    a.sw(19, 9, R['slot_entrant']); a.sw(0, 9, R['stuns']); a.sw(0, 9, R['stun_tick'])
    a.li(8, feed.CONTROL + 12); a.lw(8, 8); a.sw(8, 9, R['feed_at'])
    a.lw(8, 22, R['entered']); a.addiu(8, 8, 1); a.sw(8, 22, R['entered'])
    a.lw(8, 16, rt.C['tick']); a.lw(9, 22, R['entry_ticks']); a.r(0x21, 9, 8, 9); a.sw(9, 22, R['next_entry'])
    a.lw(9, 22, R['banner']); a.r(0x21, 9, 8, 9); a.sw(9, 22, R['in_until']); a.sw(19, 22, R['last_in'])
    a.sw(0, 22, R['waiting'])
    a.jump('done')
    a.label('none_ready')
    a.lw(8, 22, R['waiting']); a.addiu(8, 8, 1); a.sw(8, 22, R['waiting'])
    a.label('done'); unframe(a)
    data = a.finish(); assert len(data) <= FIND - RUMBLE, len(data)
    return data


def find_code():
    """FIND: the lowest-index READY entrant whose slot is READY: v0 entrant, v1 slot; else v0 -1 (leaf, t0..t5)."""
    a = Assembler(FIND)
    a.li(12, RC); a.lw(13, 12, R['count']); a.move(9, 0); a.li(8, ENTRANTS)
    a.label('loop'); a.r(0x2B, 10, 9, 13); a.branch(4, 10, 0, 'none')
    a.lw(10, 8, E['state']); a.addiu(11, 0, READY); a.branch(5, 10, 11, 'next')
    a.lw(3, 8, E['slot']); a.i(11, 10, 3, 12); a.branch(4, 10, 0, 'next')
    a.r(0, 10, 0, 3, 6); a.li(11, SLOTS); a.r(0x21, 10, 10, 11); a.lw(10, 10, S['state'])
    a.addiu(11, 0, rt.READY); a.branch(5, 10, 11, 'next')
    a.move(2, 9); a.jr()
    a.label('next'); a.addiu(8, 8, ENTRANT_STRIDE); a.addiu(9, 9, 1); a.jump('loop')
    a.label('none'); a.addiu(2, 0, -1); a.jr()
    data = a.finish(); assert len(data) <= rt.COUNT - FIND; return data


# ---------------------------------------------------------------- the HUD
def emit_append(a, dst, src):
    """Append the string at src (clobbered) to dst (advanced, kept terminated). t0."""
    tag = f'ap{len(a.words)}'
    a.label(tag + 'loop'); a.i(36, 8, src, 0); a.branch(4, 8, 0, tag + 'end')
    a.i(40, 8, dst, 0); a.addiu(dst, dst, 1); a.addiu(src, src, 1); a.jump(tag + 'loop')
    a.label(tag + 'end'); a.i(40, 0, dst, 0)


def emit_number(a, dst, value):
    """Append the decimal digits of value (0..999, clobbered) to dst (advanced, terminated). t0..t3."""
    tag = f'nu{len(a.words)}'
    a.move(11, 0)
    a.addiu(9, 0, 100); a.r(0x2B, 10, value, 9); a.branch(5, 10, 0, tag + 'tens')
    a.r(0x1B, 0, value, 9); a.r(0x12, 10, 0); a.r(0x10, value, 0)
    a.addiu(10, 10, 48); a.i(40, 10, dst, 0); a.addiu(dst, dst, 1); a.addiu(11, 0, 1)
    a.label(tag + 'tens')
    a.addiu(9, 0, 10); a.r(0x1B, 0, value, 9); a.r(0x12, 10, 0); a.r(0x10, value, 0)
    a.branch(5, 10, 0, tag + 'tens_digit'); a.branch(4, 11, 0, tag + 'ones')
    a.label(tag + 'tens_digit'); a.addiu(10, 10, 48); a.i(40, 10, dst, 0); a.addiu(dst, dst, 1)
    a.label(tag + 'ones'); a.addiu(10, value, 48); a.i(40, 10, dst, 0); a.addiu(dst, dst, 1); a.i(40, 0, dst, 0)


def emit_text(a, dst, string_ptr_offset):
    """Append the RC text pointer at string_ptr_offset (t0, t4)."""
    a.lw(12, 22, string_ptr_offset); emit_append(a, dst, 12)


def emit_line(a, index):
    """s4 (20) = LINES + index * LINE_STRIDE (t0)."""
    a.li(20, LINES + index * LINE_STRIDE)


def emit_y(a, out, pixels):
    """out = GS y of `pixels` below the view top (s3)."""
    from native_map import Y_ORIGIN
    from regional import screen_y
    a.addiu(8, 19, Y_ORIGIN + screen_y(pixels)); a.r(0, out, 0, 8, 4)


def body_code():
    """BODY: the HUD of the view being drawn (gp-22176), centred. s0 CONTROL, s6 RC, s2 centre x, s3 view top,
    s7 native font installed; s4 line buffer, s1/s5 loop values, fp entrant row."""
    a = Assembler(BODY); size = 0x60
    frame(a, size)
    a.li(16, CONTROL); a.li(22, RC)
    a.lw(8, 22); a.li(9, MAGIC); a.branch(5, 8, 9, 'done')
    a.lw(8, 16, rt.C['manager']); a.lw(9, 28, -22364); a.branch(5, 8, 9, 'done')
    a.lw(17, 28, -22176); a.branch(4, 17, 0, 'done')                                  # the view
    a.lw(8, 17, 512); a.lw(9, 17, 516); a.r(0x21, 8, 8, 9); a.r(3, 8, 0, 8, 1)
    a.addiu(8, 8, 1792); a.r(0, 18, 0, 8, 4)                                          # s2 centre x
    a.lw(19, 17, 520)                                                                 # s3 view top
    import native_hud_style as style
    a.li(8, style.CONTROL); a.lw(8, 8); a.li(9, style.MAGIC); a.r(0x26, 23, 8, 9); a.i(11, 23, 23, 1)
    a.lw(8, 22, R['draws']); a.addiu(8, 8, 1); a.sw(8, 22, R['draws'])
    a.lw(8, 22, R['state'])
    a.addiu(9, 0, FIGHT); a.branch(4, 8, 9, 'fight')
    a.addiu(9, 0, BOARD); a.branch(4, 8, 9, 'board')
    a.jump('done')

    # FIGHT: the entry line, the entrance and elimination banners, the watched fighter.
    a.label('fight')
    emit_line(a, 0)
    a.lw(8, 22, R['left']); a.branch(4, 8, 0, 'field_line')
    emit_text(a, 20, R['t_next'])
    a.lw(8, 22, R['next_entry']); a.lw(9, 16, rt.C['tick']); a.r(0x23, 21, 8, 9)       # s5 updates left
    a.branch(7, 21, 0, 'seconds')
    emit_text(a, 20, R['t_loading']); a.jump('left_count')
    a.label('seconds')
    a.addiu(8, 21, ACTOR_HZ - 1); a.addiu(9, 0, ACTOR_HZ); a.r(0x1B, 0, 8, 9); a.r(0x12, 21, 0)
    emit_number(a, 20, 21)
    a.label('left_count')
    a.addiu(8, 0, 32); a.i(40, 8, 20, 0); a.addiu(8, 0, 45); a.i(40, 8, 20, 1)
    a.addiu(8, 0, 32); a.i(40, 8, 20, 2); a.addiu(20, 20, 3)
    a.lw(21, 22, R['left']); emit_number(a, 20, 21); emit_text(a, 20, R['t_left'])
    a.jump('line0')
    a.label('field_line')
    emit_text(a, 20, R['t_field']); a.lw(21, 22, R['alive']); emit_number(a, 20, 21)
    a.label('line0')
    emit_y(a, 21, 40); a.li(4, LINES); rt.emit_centered(a, 4, 18, 21, 9, WHITE, 23)
    # NAME ENTERS!
    a.lw(8, 22, R['in_until']); a.lw(9, 16, rt.C['tick']); a.r(0x2B, 8, 9, 8); a.branch(4, 8, 0, 'out_banner')
    a.lw(8, 22, R['last_in']); a.i(11, 9, 8, MAX_ENTRANTS); a.branch(4, 9, 0, 'out_banner')
    emit_entrant(a, 30, 8)
    emit_line(a, 1); a.lw(12, 30, E['name']); emit_append(a, 20, 12); emit_text(a, 20, R['t_enters'])
    emit_y(a, 21, 96); a.li(4, LINES + LINE_STRIDE); rt.emit_centered(a, 4, 18, 21, 14, GOLD, 23)
    # NAME IS OUT! / NAME RING OUT!
    a.label('out_banner')
    a.lw(8, 22, R['out_until']); a.lw(9, 16, rt.C['tick']); a.r(0x2B, 8, 9, 8); a.branch(4, 8, 0, 'watched')
    a.lw(8, 22, R['last_out']); a.i(11, 9, 8, MAX_ENTRANTS); a.branch(4, 9, 0, 'watched')
    emit_entrant(a, 30, 8)
    emit_line(a, 2); a.lw(12, 30, E['name']); emit_append(a, 20, 12)
    a.lw(8, 22, R['ringout']); a.branch(5, 8, 0, 'ringed')
    emit_text(a, 20, R['t_out']); a.jump('out_text')
    a.label('ringed'); emit_text(a, 20, R['t_ringout'])
    a.label('out_text')
    emit_y(a, 21, 124); a.li(4, LINES + 2 * LINE_STRIDE); rt.emit_centered(a, 4, 18, 21, 12, RED, 23)
    # Spectating: the watched fighter's name (bottom centre).
    a.label('watched')
    a.lw(8, 16, rt.C['spectate']); a.branch(4, 8, 0, 'done')
    a.lw(9, 16, rt.C['watched']); a.branch(4, 9, 0, 'done')
    a.addiu(9, 9, -1); a.i(11, 8, 9, 12); a.branch(4, 8, 0, 'done')
    emit_slot_entrant(a, 8, 9); a.i(11, 9, 8, MAX_ENTRANTS); a.branch(4, 9, 0, 'done')
    emit_entrant(a, 30, 8); a.lw(4, 30, E['name']); a.branch(4, 4, 0, 'done')
    from native_map import Y_ORIGIN
    from regional import screen_y
    a.lw(8, 17, 524); a.addiu(8, 8, Y_ORIGIN - screen_y(64)); a.r(0, 21, 0, 8, 4)
    rt.emit_centered(a, 4, 18, 21, 10, WHITE, 23)
    a.jump('done')

    # BOARD: the winner, then the finishing order (winner first, then the last ones out) with eliminations.
    a.label('board')
    emit_line(a, 0)
    a.lw(8, 22, R['variant']); a.addiu(9, 0, TEAMS); a.branch(5, 8, 9, 'board_fighter')
    a.lw(8, 22, R['winner_side']); a.r(0, 8, 0, 8, 2); a.r(0x21, 8, 8, 22); a.lw(12, 8, R['t_team1'])
    emit_append(a, 20, 12); a.jump('board_title')
    a.label('board_fighter')
    emit_text(a, 20, R['t_winner'])
    a.lw(8, 22, R['winner']); a.i(11, 9, 8, MAX_ENTRANTS); a.branch(4, 9, 0, 'board_title')
    emit_entrant(a, 30, 8); a.lw(12, 30, E['name']); emit_append(a, 20, 12)
    a.label('board_title')
    emit_y(a, 21, 56); a.li(4, LINES); rt.emit_centered(a, 4, 18, 21, 18, GOLD, 23)
    emit_line(a, 1); emit_text(a, 20, R['t_board'])
    emit_y(a, 21, 88); a.li(4, LINES + LINE_STRIDE); rt.emit_centered(a, 4, 18, 21, 9, DIM, 23)
    # s5 = the next position in the elimination order, read backwards (the last one out first); the winner once.
    a.lw(21, 22, R['out_count']); a.addiu(21, 21, -1)
    for k in range(BOARD_LINES):
        row = f'row{k}'
        if k == 0:
            a.lw(8, 22, R['winner'])
        else:
            a.label(row + 'scan')
            a.branch(1, 21, 0, 'done')                                                   # nobody more
            a.li(9, RC + R['order']); a.r(0x21, 9, 9, 21); a.i(36, 8, 9, 0); a.addiu(21, 21, -1)
            a.lw(9, 22, R['winner']); a.branch(4, 8, 9, row + 'scan')
        a.i(11, 9, 8, MAX_ENTRANTS); a.branch(4, 9, 0, 'done')
        emit_entrant(a, 30, 8)
        a.li(20, LINES + (2 + k) * LINE_STRIDE)
        a.lw(17, 30, E['place']); a.branch(5, 17, 0, row + 'place'); a.addiu(17, 0, k + 1)
        a.label(row + 'place')
        emit_number(a, 20, 17); a.addiu(8, 0, 46); a.i(40, 8, 20, 0); a.addiu(8, 0, 32); a.i(40, 8, 20, 1)
        a.addiu(20, 20, 2)
        a.lw(12, 30, E['name']); emit_append(a, 20, 12)
        a.addiu(8, 0, 32); a.i(40, 8, 20, 0); a.addiu(8, 0, 45); a.i(40, 8, 20, 1); a.addiu(8, 0, 32)
        a.i(40, 8, 20, 2); a.addiu(20, 20, 3)
        a.lw(17, 30, E['elims']); emit_number(a, 20, 17); emit_text(a, 20, R['t_elims'])
        emit_y(a, 17, 112 + 22 * k); a.li(4, LINES + (2 + k) * LINE_STRIDE)
        rt.emit_centered(a, 4, 18, 17, 12 if k == 0 else 11, GOLD if k == 0 else WHITE, 23)
    a.label('done'); unframe(a, size)
    data = a.finish(); assert len(data) <= 0x3000, len(data)
    return data


def draw_code(story_draw, at=DRAW):
    """DRAW (story_draw: in front of the story's world draw) and VIEW (None: the per-view extension entry of the
    multi-view renderer). Same frame and first words as the gauntlet's, so viewport_hud keeps recognising the
    installed VIEW (gauntlet_runtime.hud_extension). A VIEW call inside the world hook's own chain draws nothing."""
    a = Assembler(at); a.addiu(29, 29, -rt.DRAW_FRAME)
    for i, r in enumerate(rt.ALL):
        a.i(63, r, 29, i * 8)
    a.li(8, CONTROL)
    if story_draw is None:
        a.lw(9, 8, rt.C['view_calls']); a.addiu(9, 9, 1); a.sw(9, 8, rt.C['view_calls'])
        a.lw(9, 8, rt.C['in_world']); a.branch(5, 9, 0, 'quiet')
    else:
        a.lw(9, 8, rt.C['draw_calls']); a.addiu(9, 9, 1); a.sw(9, 8, rt.C['draw_calls'])
        a.addiu(9, 0, 1); a.sw(9, 8, rt.C['in_world'])
        a.call(story_draw)
        a.i(63, 2, 29, 0x1C0)
        a.li(8, CONTROL); a.sw(0, 8, rt.C['in_world'])
    a.call(BODY)
    a.label('quiet')
    for i, r in enumerate(rt.ALL):
        a.i(55, r, 29, i * 8)
    if story_draw is not None:
        a.i(55, 2, 29, 0x1C0)
    a.addiu(29, 29, rt.DRAW_FRAME); a.jr()
    data = a.finish(); assert len(data) <= 0x1000, len(data); return data


def code_blocks(story_draw=None):
    import story_runtime as story
    return [(rt.TICK, rt.tick_code()), (rt.UPDATE, rt.update_code()), (RUMBLE, rumble_code()), (FIND, find_code()),
            (rt.ADMIT, rt.admit_code()), (rt.WATCH, rt.watch_code()), (rt.COPIER, rt.copier_code()),
            (rt.RUNNER, rt.runner_code()), (DRAW, draw_code(story_draw or story.DRAW)), (VIEW, draw_code(None, VIEW)),
            (rt.AURA, rt.aura_code()), (rt.PLACE, rt.place_code()), (BODY, body_code())]


# ---------------------------------------------------------------- tables
TEXTS = dict(t_next='NEXT ENTRANT ', t_left=' LEFT', t_field='FIELD ', t_enters=' ENTERS!', t_out=' IS OUT!',
             t_winner='WINNER: ', t_board='FINISH ORDER - ELIMINATIONS', t_ringout=' RING OUT!',
             t_loading='LOADING', t_elims='', t_team1='TEAM 1 WINS', t_team2='TEAM 2 WINS')


def tables(run, settings=None):
    """(RC bytes, ENTRANTS bytes, STRINGS bytes) of a rumble run (rumble_mode.run_plan)."""
    import localization
    strings = bytearray()

    def string(value, limit=40):
        at = STRINGS + len(strings)
        strings.extend(rt.text(value)[:limit].encode('ascii') + bytes(1))
        while len(strings) % 4:
            strings.append(0)
        return at
    entrants = run['entrants']
    if not 2 <= len(entrants) <= MAX_ENTRANTS:
        raise ValueError(f'A rumble needs 2..{MAX_ENTRANTS} entrants')
    rc = bytearray(0x200)
    timing = dict(DEFAULT_TIMING, **run.get('timing', {}))
    ticks = lambda seconds: max(1, round(seconds * ACTOR_HZ))
    struct.pack_into('<4I', rc, 0, MAGIC, len(entrants), FFA if run['variant'] == 'ffa' else TEAMS,
                     ELIMINATIONS.index(run['elimination']))
    values = dict(state=INIT, entry_ticks=ticks(run['entry_seconds']), min_field=run['min_field'],
                  stun_ticks=ticks(timing['stun']), stun_hp=run.get('stun_hp', 2500),
                  stun_limit=run.get('stun_limit', STUN_LIMIT), humans=run['humans_mask'],
                  banner=ticks(timing['banner']), board=ticks(timing['board']),
                  last_in=0xFFFFFFFF, last_out=0xFFFFFFFF, winner=0xFFFFFFFF)
    for key, value in values.items():
        struct.pack_into('<I', rc, R[key], value & 0xFFFFFFFF)
    for key, english in TEXTS.items():
        struct.pack_into('<I', rc, R[key], string(localization.tr(english, settings)))
    for p in range(12):
        struct.pack_into('<i', rc, R['slot_entrant'] + 4 * p, int(run['slot_entrant'].get(p, -1)))
    rows = bytearray(MAX_ENTRANTS * ENTRANT_STRIDE)
    for k, e in enumerate(entrants):
        rc[COSTUMES + k] = e.get('costume', 0)
        team = NO_TEAM if run['variant'] == 'ffa' else e['team']
        struct.pack_into('<8I', rows, k * ENTRANT_STRIDE, e['character'], team, e['state'],
                         e.get('slot', -1) & 0xFFFFFFFF, 0, string(e['name'], 24), 0, 0xFFFFFFFF)
    if len(strings) > rt.PACKET - STRINGS:
        raise ValueError('Rumble texts exceed their reservation')
    return bytes(rc), bytes(rows), bytes(strings)


def build_memory(ram, run, source='<prepared>', settings=None):
    """The rumble guest program for this captured match (story runtime installed first, like the gauntlet)."""
    import story_runtime as story
    if len(ram) != 0x8000000:
        raise ValueError('Requires 128 MiB EE RAM')
    if any(ram[BASE:END]):
        raise ValueError('Royal Rumble reservation occupied')
    u = lambda p: struct.unpack_from('<I', ram, p)[0]
    manager, count = u(core.ACTORS), u(core.MODE + 4)
    if u(core.MODE) != 1 or u(core.MODE + 8) != manager or u(core.MODE + 12) != count:
        raise ValueError('Royal Rumble requires a captured active match')
    call = u(feed.TICK_CALL)
    if call >> 26 != 3:
        raise ValueError('Per-update call changed')
    previous = (call & 0x3FFFFFF) << 2
    if previous == rt.TICK:
        raise ValueError('Royal Rumble already chained')
    if u(story.CONTROL) != story.MAGIC:
        raise ValueError('Royal Rumble runs on the story runtime; install it first')
    world = bytes(ram[feed.WORLD:feed.WORLD + 8])
    if world != rt.jump(story.DRAW):
        raise ValueError('Royal Rumble needs the story world draw hook')
    control = bytearray(0x200)
    struct.pack_into('<5I', control, 0, rt.MAGIC, manager, count, 2, previous)
    timing = dict(DEFAULT_TIMING, **run.get('timing', {}))
    present = sum(1 << p for p in range(count))
    recyclable = run.get('recyclable', range(2, count))
    values = dict(cleanup=rt.AURA, gate_mask=sum(1 << p for p in recyclable if 2 <= p < count), waves=1, participants=present,
                  player_mask=present, vanish=max(1, round(timing['vanish'] * ACTOR_HZ)),
                  release=max(1, round(timing['release'] * ACTOR_HZ)), order_count=count,
                  spectate=int(run['humans'] == 0), state=rt.FIGHT)
    for key, value in values.items():
        struct.pack_into('<I', control, rt.C[key], value)
    slots = bytearray(12 * rt.SLOT_STRIDE)
    for p, row in run['slots'].items():
        for key, value in row.items():
            struct.pack_into('<I', slots, int(p) * rt.SLOT_STRIDE + S[key], value & 0xFFFFFFFF)
    rc, rows, strings = tables(run, settings)
    blocks = code_blocks() + [(RC, rc), (ENTRANTS, rows), (STRINGS, strings), (CONTROL, bytes(control)),
                              (rt.GATES, bytes(48)), (SLOTS, bytes(slots)), (rt.ORDER, bytes(range(count))),
                              (feed.TICK_CALL, struct.pack('<I', (3 << 26) | (rt.TICK >> 2))),
                              (feed.WORLD, rt.jump(DRAW)), (rt.TIME_LIMIT, bytes(4))]
    # Split screen (two to four players): the per-view renderer calls VIEW for each view.
    blocks += rt.hud_patch(ram)
    spans = sorted((p, p + len(d)) for p, d in blocks)
    if any(end > begin for (_, end), (begin, _) in zip(spans, spans[1:])):
        raise ValueError('Royal Rumble sections overlap')
    return dict(serial=SERIAL, crc=CRC, source=str(source),
                blocks=[dict(address=p, expected_hex=ram[p:p + len(d)].hex(), data_hex=d.hex()) for p, d in blocks])


def guest_active(p):
    """A rumble program runs in this match (read from guest RAM)."""
    return p.read_u32(RC) == MAGIC and p.read_u32(CONTROL) == rt.MAGIC


def dependency_override(ram, address, expected):
    """battle_modes.validate_memory (a Fight Again of a free-for-all rumble): the native result hook was taken over
    by the story's result wrapper, which chains FFA_DEFEAT. Recognised only while this rumble and its story run."""
    import story_runtime as story
    import team_defeat as defeat
    if address != defeat.ENTRY or len(ram) < END:
        return expected
    u = lambda p: struct.unpack_from('<I', ram, p)[0]
    if u(RC) != MAGIC or u(CONTROL) != rt.MAGIC or u(story.CONTROL) != story.MAGIC:
        return expected
    wrapped = rt.jump(story.RESULT)
    return wrapped if bytes(ram[address:address + 8]) == wrapped else expected
