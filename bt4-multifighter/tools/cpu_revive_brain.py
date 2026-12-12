"""Who goes to revive, and when (F12): CPU initiative, "revive me" and "send a teammate" orders, their prompts.

cpu_revive.py drives a helper with the game's own movement once it is ASSIGNED; this module decides the assignment:

- Initiative (setting cpu_revive_initiative: off / sometimes / often). A fallen teammate first waits a random delay;
  then, every ROLL seconds, each able CPU teammate rolls a per-mille chance (CHANCE) built from the TUNING table:
  its AI level, its own health, the distance to the body, enemies near the body, whether it was hit just now,
  whether it is winning its own fight, how long the teammate has been down, whether the fallen one is a player and
  how many of the team still stand. The nearest successful roller goes. Never two helpers for one body.
- "Revive me": a fallen player watching (spectating) an able CPU teammate sees "PRESS <button>: ASK <NAME> TO
  REVIVE YOU" in the takeover prompt's place; the button orders that CPU. Not shown for an enemy or a CPU that
  cannot (too hurt, too few stocks, just hit, busy with another body, cooling down after a failed try).
- "Send a teammate": a living player whose lock target is a fallen teammate sees "PRESS <button>: SEND A
  TEAMMATE" while at least one CPU teammate is able; the button orders the nearest able one.
- Orders skip the random delay and roll, never the safety rules (ABLE, enemies at the body): then the feedback is
  "<NAME> CANNOT RIGHT NOW"; otherwise "<NAME> IS COMING".

Randomness: one xorshift32 state in CONTROL (C['seed']), written at preparation. Offline the seed is random per
match; a shared prepared match (online) would carry one seed for every PC, so every PC rolls the same numbers as
long as the per-update call order is identical (it is: PLAN runs at one fixed point of the update). The order
buttons read the local pad records, so online would also need those presses delivered through the netplay input
path before it could be offered (offline only for now).

Players: pad ports 0 and 1 (full view and two-player split screen). Three or four players (quad pads) do not get
the prompts yet.
"""
import struct
from prototype import Assembler
from native_map import ACTOR_HZ
import battle_mode_policy as policy
import fresh_team_combat as core
import cpu_revive as drive

BASE, END = 0x06934000, 0x0693C000
ABLE, CORPSE_OK, DANGER, NEAREST = BASE, BASE+0x600, BASE+0x800, BASE+0xA00
ASSIGN, RANDOM, CHANCE, HITS = BASE+0xC00, BASE+0xE00, BASE+0x1000, BASE+0x1800
INITIATIVE, ORDERS, DRAW = BASE+0x1A00, BASE+0x2400, BASE+0x3000
TEXTS, PORTS, TUNE = BASE+0x5000, BASE+0x6000, BASE+0x6100
PORT = 32
P = dict(prev=0, kind=4, who=8, feedback=12, feedback_who=16, until=20)
INITIATIVES = ('off', 'sometimes', 'often')
KEY_INITIATIVE, KEY_ASK, KEY_SEND = 'cpu_revive_initiative', 'revive_request_button', 'revive_send_button'

# ---- the one tuning table (per-mille chances per roll; distances in world units; times in seconds) ----------------
TUNING = dict(
    base_sometimes=0, base_often=150,      # chance per roll before the factors
    level_per=10, level_cap=30,            # + per native AI level (0 Very Easy .. 29 Very Hard; capped)
    health_per=1,                          # + per health % above the 30 % floor (below it: never)
    near=300.0, near_bonus=40,             # body nearer than this: +
    far=1200.0, far_penalty=150,           # body farther than this: -
    enemy_zone=400.0, enemy_penalty=120,   # - per living enemy this close to the body (inside 120: nobody goes)
    hit_window=2.0, hit_penalty=400,       # it was hit this recently: -
    winning_bonus=40, losing_penalty=80,   # its own target lower / higher in health % than itself
    urgency_per_second=4, urgency_cap=120,  # + per second the teammate has been down
    player_bonus=60,                       # the fallen one is a human player
    standing_per=40, standing_full=3,      # + per teammate fewer than this still standing
    cap=900,                               # never surer than this per roll
    willing_bonus=250,                     # once per fall and teammate: will it go at all? (chance + this)
    roll=1.0,                              # seconds between rolls
    delay_min=2.0, delay_span=4.0,         # first roll after a random 2..6 s
    feedback=2.5,                          # feedback line seconds
    send_range=900.0,                      # "send a teammate": a fallen teammate this near the player
)
T_INT = ('base_sometimes', 'base_often', 'level_per', 'level_cap', 'health_per', 'near_bonus', 'far_penalty',
         'enemy_penalty', 'hit_penalty', 'winning_bonus', 'losing_penalty', 'urgency_per_second', 'urgency_cap',
         'player_bonus', 'standing_per', 'standing_full', 'cap', 'willing_bonus')
T_FLOAT = ('near', 'far', 'enemy_zone', 'send_range')           # stored squared
T_TICKS = ('hit_window', 'roll', 'delay_min', 'delay_span', 'feedback')
TN = {}
for _i, _k in enumerate(T_INT + T_FLOAT + T_TICKS + ('initiative', 'ask_mask', 'send_mask', 'hints')):
    TN[_k] = 4*_i
assert TUNE + 4*len(TN) <= BASE+0x6200

# this module's own per-fighter rows (32 bytes each)
BODIES, BODY = BASE+0x6200, 32
RD = dict(down=0, delay=4, seen_hp=8, hit_at=12, decided=16, willing=20)   # decided/willing: teammate bit masks
C_CLOCK, C_SEED, C_ROLLS, C_WINS, C_ORDERS = 96, 100, 104, 108, 112


def body(a, out, index, temp=8):
    a.r(0, temp, 0, index, 5); a.li(out, BODIES); a.r(0x21, out, out, temp)


def frame(a):
    a.addiu(29, 29, -0x60)
    for i, r in enumerate(tuple(range(16, 24)) + (30, 31)): a.i(63, r, 29, 8*i)


def unframe(a):
    for i, r in enumerate(tuple(range(16, 24)) + (30, 31)): a.i(55, r, 29, 8*i)
    a.addiu(29, 29, 0x60); a.jr()


def tune(a, out, key):
    a.li(out, TUNE); a.lw(out, out, TN[key])


def same_team(a, left, right, differ):
    """Branch to differ unless left/right are teammates. t0/t1 clobbered."""
    if policy.emitted_squads() is not None:
        policy.emit_same_team(a, left, right, differ)
    else:
        a.r(0x26, 8, left, right); a.i(12, 8, 8, 1); a.branch(5, 8, 0, differ)


def count(a, out):
    a.li(out, drive.CONTROL); a.lw(out, out, drive.C['count'])


def able_code():
    """a0 helper, a1 corpse -> v0 1 when this CPU teammate can go now (no randomness)."""
    import teammate_revive as revive
    a = Assembler(ABLE); frame(a); a.move(16, 4); a.move(17, 5)
    count(a, 18); a.r(0x2B, 8, 16, 18); a.branch(4, 8, 0, 'no'); a.i(11, 8, 16, 2); a.branch(5, 8, 0, 'no')
    a.branch(4, 16, 17, 'no')
    same_team(a, 16, 17, 'no')
    drive.emit_assigned(a, 8, 16, temp=9); a.branch(5, 8, 0, 'no')
    drive.row(a, 19, 16); a.lw(8, 19, drive.R['cooldown']); a.branch(5, 8, 0, 'no')
    body(a, 19, 16)
    a.move(4, 16); a.call(revive.ACTOR); a.branch(4, 2, 0, 'no'); a.move(20, 2); a.move(21, 3)
    a.lw(8, 20, 0x1278); a.addiu(9, 0, 1); a.branch(5, 8, 9, 'no')
    a.lw(8, 21); a.branch(6, 8, 0, 'no')
    a.lw(9, 21, 4); a.addiu(10, 0, 10); a.r(0x18, 0, 8, 10); a.r(0x12, 8, 0)
    a.addiu(10, 0, 3); a.r(0x18, 0, 9, 10); a.r(0x12, 9, 0); a.r(0x2A, 8, 8, 9); a.branch(5, 8, 0, 'no')
    a.lw(8, 21, 20); a.li(9, revive.CONTROL); a.lw(9, 9, 16); a.r(0x2B, 8, 8, 9); a.branch(5, 8, 0, 'no')
    # hit just now: not "able" (a player sees no prompt for a fighter being hit)
    a.lw(8, 19, RD['hit_at']); a.branch(4, 8, 0, 'yes')
    a.li(9, drive.CONTROL); a.lw(9, 9, C_CLOCK); a.r(0x23, 9, 9, 8); tune(a, 10, 'hit_window')
    a.r(0x2B, 9, 9, 10); a.branch(5, 9, 0, 'no')
    a.label('yes'); a.addiu(2, 0, 1); unframe(a)
    a.label('no'); a.move(2, 0); unframe(a)
    data = a.finish(); assert ABLE+len(data) <= CORPSE_OK, hex(len(data)); return data


def corpse_ok_code():
    """a0 physical -> v0 1: a teammate in the native KO, not getting up, nobody on the way to it."""
    import teammate_revive as revive
    a = Assembler(CORPSE_OK); frame(a); a.move(16, 4)
    count(a, 18); a.r(0x2B, 8, 16, 18); a.branch(4, 8, 0, 'no')
    a.move(4, 16); a.call(revive.ACTOR); a.branch(4, 2, 0, 'no')
    a.lw(8, 3); a.branch(7, 8, 0, 'no'); a.lw(8, 3, 4); a.branch(6, 8, 0, 'no')
    a.lw(8, 2, 0x948); a.addiu(9, 0, 216); a.branch(5, 8, 9, 'no')
    a.r(0, 8, 0, 16, 6); a.li(9, revive.ROWS); a.r(0x21, 8, 8, 9); a.lw(8, 8, revive.F['recovering'])
    a.branch(5, 8, 0, 'no')
    a.move(17, 0); a.addiu(19, 16, 1)
    a.label('scan'); drive.emit_assigned(a, 8, 17, temp=9); a.branch(4, 8, 19, 'no')
    a.addiu(17, 17, 1); a.branch(5, 17, 18, 'scan')
    a.addiu(2, 0, 1); unframe(a)
    a.label('no'); a.move(2, 0); unframe(a)
    data = a.finish(); assert CORPSE_OK+len(data) <= DANGER, hex(len(data)); return data


def danger_code():
    """a0 corpse -> v0 1 when a living enemy stands within cpu_revive.DANGER of it (nobody goes then)."""
    import teammate_revive as revive
    a = Assembler(DANGER); frame(a); a.move(16, 4); count(a, 18)
    a.move(4, 16); a.call(revive.ACTOR); a.branch(4, 2, 0, 'no'); a.move(20, 2)
    a.move(17, 0)
    a.label('enemy'); a.branch(4, 17, 16, 'next')
    same_team(a, 17, 16, 'other'); a.jump('next')
    a.label('other')
    a.move(4, 17); a.call(revive.ACTOR); a.branch(4, 2, 0, 'next'); a.lw(8, 3); a.branch(6, 8, 0, 'next')
    a.move(21, 2); drive.distance2(a, 21, 20); a.li(9, drive.CONTROL)
    drive.within(a, 9, drive.C['danger2'], 'next')
    a.addiu(2, 0, 1); unframe(a)
    a.label('next'); a.addiu(17, 17, 1); a.branch(5, 17, 18, 'enemy')
    a.label('no'); a.move(2, 0); unframe(a)
    data = a.finish(); assert DANGER+len(data) <= NEAREST, hex(len(data)); return data


def nearest_code():
    """a0 corpse -> v0 the nearest able CPU teammate or -1."""
    import teammate_revive as revive
    a = Assembler(NEAREST); frame(a); a.move(16, 4); count(a, 18)
    a.move(4, 16); a.call(revive.ACTOR); a.move(20, 2)
    a.addiu(30, 0, -1); a.addiu(17, 0, 2)
    a.label('candidate'); a.r(0x2B, 8, 17, 18); a.branch(4, 8, 0, 'done')
    a.move(4, 17); a.move(5, 16); a.call(ABLE); a.branch(4, 2, 0, 'next')
    a.move(4, 17); a.call(revive.ACTOR); a.move(21, 2); drive.distance2(a, 21, 20)
    a.branch(1, 30, 0, 'better')
    a.emit((17 << 26) | (16 << 21) | (3 << 16) | (0 << 11) | 0x34)            # c.olt.s f0,f3
    a.branch(17, 8, 0, 'next')
    a.label('better'); a.move(30, 17)
    a.emit((17 << 26) | (16 << 21) | (0 << 16) | (0 << 11) | (3 << 6) | 6)    # mov.s f3,f0
    a.label('next'); a.addiu(17, 17, 1); a.jump('candidate')
    a.label('done'); a.move(2, 30); unframe(a)
    data = a.finish(); assert NEAREST+len(data) <= ASSIGN, hex(len(data)); return data


def assign_code():
    """a0 helper, a1 corpse: the helper goes (cpu_revive drives it from the next update)."""
    import teammate_revive as revive
    a = Assembler(ASSIGN); frame(a); a.move(30, 4); a.move(22, 5)
    drive.row(a, 19, 30)
    a.r(0, 8, 0, 30, 2); a.li(9, core.TABLE); a.r(0x21, 8, 8, 9); a.lw(8, 8); a.sw(8, 19, drive.R['saved_target'])
    a.addiu(8, 0, drive.APPROACH); a.sw(8, 19, drive.R['state']); a.sw(0, 19, drive.R['timer'])
    a.r(0, 8, 0, 30, 2); a.li(9, drive.ASSIGN); a.r(0x21, 8, 8, 9); a.addiu(9, 22, 1); a.sw(9, 8)
    drive.set_target(a, 30, 22)
    for field in ('best', 'stall', 'rise', 'mask', 'ax', 'ay', 'episodes'): a.sw(0, 19, drive.R[field])
    a.move(4, 30); a.call(revive.ACTOR); a.lw(8, 3); a.sw(8, 19, drive.R['hp'])
    a.li(16, drive.CONTROL); a.lw(8, 16, drive.C['assigned']); a.addiu(8, 8, 1); a.sw(8, 16, drive.C['assigned'])
    unframe(a)
    data = a.finish(); assert ASSIGN+len(data) <= RANDOM, hex(len(data)); return data


def random_code():
    """v0 = next xorshift32 of CONTROL seed. t0, t1 only."""
    a = Assembler(RANDOM); a.li(8, drive.CONTROL); a.lw(2, 8, C_SEED)
    for shift, right in ((13, False), (17, True), (5, False)):
        a.r(2 if right else 0, 9, 0, 2, shift); a.r(0x26, 2, 2, 9)
    a.sw(2, 8, C_SEED); a.jr()
    data = a.finish(); assert RANDOM+len(data) <= CHANCE; return data


def percent(a, out, row):
    """out = health % of the HP row (current*100/max), 0 for an empty row. t0, t1."""
    label = f'pct{len(a.words)}'
    a.lw(8, row); a.lw(9, row, 4); a.move(out, 0); a.branch(6, 9, 0, label)
    a.addiu(out, 0, 100); a.r(0x18, 0, 8, out); a.r(0x12, 8, 0); a.r(0x1B, 0, 8, 9); a.r(0x12, out, 0)
    a.label(label)


def chance_code():
    """a0 helper, a1 corpse -> v0 per-mille chance for this roll (TUNING)."""
    import teammate_revive as revive
    a = Assembler(CHANCE); frame(a); a.move(16, 4); a.move(17, 5); count(a, 18)
    tune(a, 9, 'initiative'); tune(a, 30, 'base_sometimes')
    a.addiu(10, 0, 2); a.branch(5, 9, 10, 'base_ready'); tune(a, 30, 'base_often')
    a.label('base_ready')
    a.move(4, 16); a.call(revive.ACTOR); a.move(20, 2); a.move(21, 3)
    a.move(4, 17); a.call(revive.ACTOR); a.move(22, 2); a.move(23, 3)
    # AI level (stat row +0x38 of the current form), capped
    a.lw(8, 20, 0x994); a.r(0, 9, 0, 8, 7); a.r(0, 10, 0, 8, 5); a.r(0x21, 9, 9, 10); a.r(0, 10, 0, 8, 2)
    a.r(0x21, 9, 9, 10); a.r(0x21, 9, 9, 20); a.lw(8, 9, 0x9A4+0x38)
    tune(a, 9, 'level_cap'); a.r(0x2B, 10, 8, 9); a.branch(5, 10, 0, 'level_ok'); a.move(8, 9)
    a.label('level_ok'); tune(a, 9, 'level_per'); a.r(0x18, 0, 8, 9); a.r(0x12, 8, 0); a.r(0x21, 30, 30, 8)
    # health above the 30 % floor
    a.lw(8, 21); a.lw(9, 21, 4); a.addiu(10, 0, 100); a.r(0x18, 0, 8, 10); a.r(0x12, 8, 0)
    a.branch(6, 9, 0, 'health_done'); a.r(0x1B, 0, 8, 9); a.r(0x12, 19, 0)      # s3 = own health %
    a.addiu(8, 19, -30); tune(a, 9, 'health_per'); a.r(0x18, 0, 8, 9); a.r(0x12, 8, 0); a.r(0x21, 30, 30, 8)
    a.label('health_done')
    # distance to the body
    drive.distance2(a, 20, 22); a.li(9, TUNE)
    a.i(49, 2, 9, TN['near']); a.emit((17 << 26) | (16 << 21) | (2 << 16) | (0 << 11) | 0x34)   # c.olt.s f0,f2
    a.branch(17, 8, 0, 'not_near'); tune(a, 8, 'near_bonus'); a.r(0x21, 30, 30, 8)
    a.label('not_near'); a.li(9, TUNE)
    a.i(49, 2, 9, TN['far']); a.emit((17 << 26) | (16 << 21) | (0 << 16) | (2 << 11) | 0x34)   # c.olt.s f2,f0
    a.branch(17, 8, 0, 'not_far'); tune(a, 8, 'far_penalty'); a.r(0x23, 30, 30, 8)
    a.label('not_far')
    # enemies near the body, and how many of the team still stand
    a.move(23, 0); a.move(19, 0)                                              # s7 standing, s3 enemies
    a.addiu(21, 0, 0)
    a.label('other'); a.branch(4, 21, 17, 'other_next')
    same_team(a, 21, 17, 'enemy')
    a.move(4, 21); a.call(revive.ACTOR); a.branch(4, 2, 0, 'other_next'); a.lw(8, 3); a.branch(6, 8, 0, 'other_next')
    a.addiu(23, 23, 1); a.jump('other_next')
    a.label('enemy')
    a.move(4, 21); a.call(revive.ACTOR); a.branch(4, 2, 0, 'other_next'); a.lw(8, 3); a.branch(6, 8, 0, 'other_next')
    a.move(8, 2); drive.distance2(a, 8, 22); a.li(9, TUNE); drive.within(a, 9, TN['enemy_zone'], 'other_next')
    a.addiu(19, 19, 1)
    a.label('other_next'); a.addiu(21, 21, 1); a.branch(5, 21, 18, 'other')
    tune(a, 8, 'enemy_penalty'); a.r(0x18, 0, 8, 19); a.r(0x12, 8, 0); a.r(0x23, 30, 30, 8)
    tune(a, 8, 'standing_full'); a.r(0x23, 8, 8, 23); a.branch(6, 8, 0, 'standing_done')
    tune(a, 9, 'standing_per'); a.r(0x18, 0, 8, 9); a.r(0x12, 8, 0); a.r(0x21, 30, 30, 8)
    a.label('standing_done')
    # hit just now
    body(a, 19, 16); a.lw(8, 19, RD['hit_at']); a.branch(4, 8, 0, 'not_hit')
    a.li(9, drive.CONTROL); a.lw(9, 9, C_CLOCK); a.r(0x23, 9, 9, 8); tune(a, 10, 'hit_window')
    a.r(0x2B, 9, 9, 10); a.branch(4, 9, 0, 'not_hit'); tune(a, 8, 'hit_penalty'); a.r(0x23, 30, 30, 8)
    a.label('not_hit')
    # its own fight: the target's health % against its own
    a.r(0, 8, 0, 16, 2); a.li(9, core.TABLE); a.r(0x21, 8, 8, 9); a.lw(21, 8)
    a.r(0x2B, 8, 21, 18); a.branch(4, 8, 0, 'fight_done')
    a.move(4, 16); a.call(revive.ACTOR); percent(a, 19, 3)
    a.move(4, 21); a.call(revive.ACTOR); a.branch(4, 2, 0, 'fight_done'); percent(a, 21, 3)
    a.r(0x2A, 8, 21, 19); a.branch(4, 8, 0, 'losing'); tune(a, 8, 'winning_bonus'); a.r(0x21, 30, 30, 8)
    a.jump('fight_done')
    a.label('losing'); tune(a, 8, 'losing_penalty'); a.r(0x23, 30, 30, 8)
    a.label('fight_done')
    # urgency: seconds down
    body(a, 19, 17); a.lw(8, 19, RD['down']); tune(a, 9, 'urgency_per_second'); a.r(0x18, 0, 8, 9)
    a.r(0x12, 8, 0); a.addiu(9, 0, ACTOR_HZ); a.r(0x1B, 0, 8, 9); a.r(0x12, 8, 0)
    tune(a, 9, 'urgency_cap'); a.r(0x2B, 10, 8, 9); a.branch(5, 10, 0, 'urgency_ok'); a.move(8, 9)
    a.label('urgency_ok'); a.r(0x21, 30, 30, 8)
    # the fallen one is a player
    a.lw(8, 22, 0x1278); a.branch(5, 8, 0, 'cpu_body'); tune(a, 8, 'player_bonus'); a.r(0x21, 30, 30, 8)
    a.label('cpu_body')
    a.branch(1, 30, 0, 'zero'); tune(a, 8, 'cap'); a.r(0x2A, 9, 8, 30); a.branch(4, 9, 0, 'out'); a.move(30, 8)
    a.jump('out'); a.label('zero'); a.move(30, 0)
    a.label('out'); a.move(2, 30); unframe(a)
    data = a.finish(); assert CHANCE+len(data) <= HITS, hex(len(data)); return data


def hits_code():
    """Once per update: the clock, and every fighter's last health drop (for 'hit just now')."""
    import teammate_revive as revive
    a = Assembler(HITS); frame(a); count(a, 18)
    a.li(16, drive.CONTROL); a.lw(20, 16, C_CLOCK); a.addiu(20, 20, 1); a.sw(20, 16, C_CLOCK)
    a.move(17, 0)
    a.label('fighter'); a.move(4, 17); a.call(revive.ACTOR); a.branch(4, 2, 0, 'next')
    body(a, 19, 17); a.lw(8, 3); a.lw(9, 19, RD['seen_hp']); a.sw(8, 19, RD['seen_hp'])
    a.r(0x2A, 10, 8, 9); a.branch(4, 10, 0, 'next'); a.sw(20, 19, RD['hit_at'])
    a.label('next'); a.addiu(17, 17, 1); a.branch(5, 17, 18, 'fighter')
    unframe(a)
    data = a.finish(); assert HITS+len(data) <= INITIATIVE, hex(len(data)); return data


def initiative_code():
    """Once per update, after cpu_revive's helpers: every fallen teammate without a helper may get one."""
    import teammate_revive as revive
    a = Assembler(INITIATIVE); frame(a); count(a, 18); a.move(22, 0)
    a.label('corpse'); body(a, 19, 22)
    a.move(4, 22); a.call(CORPSE_OK); a.branch(5, 2, 0, 'down')
    for field in ('down', 'delay', 'decided', 'willing'): a.sw(0, 19, RD[field])
    a.jump('corpse_next')
    a.label('down')
    a.lw(8, 19, RD['down']); a.addiu(8, 8, 1); a.sw(8, 19, RD['down']); a.addiu(9, 0, 1)
    a.branch(5, 8, 9, 'delay_set')
    a.call(RANDOM); tune(a, 9, 'delay_span'); a.r(0x1B, 0, 2, 9); a.r(0x10, 8, 0)   # divu; mfhi
    tune(a, 9, 'delay_min'); a.r(0x21, 8, 8, 9); a.sw(8, 19, RD['delay'])
    a.label('delay_set')
    tune(a, 8, 'initiative'); a.branch(4, 8, 0, 'corpse_next')
    a.lw(8, 19, RD['down']); a.lw(9, 19, RD['delay']); a.r(0x23, 8, 8, 9); a.branch(1, 8, 0, 'corpse_next')
    tune(a, 9, 'roll'); a.r(0x1B, 0, 8, 9); a.r(0x10, 8, 0); a.branch(5, 8, 0, 'corpse_next')
    a.move(4, 22); a.call(DANGER); a.branch(5, 2, 0, 'corpse_next')
    # every able teammate rolls; the nearest success goes
    a.move(4, 22); a.call(revive.ACTOR); a.move(20, 2)
    a.addiu(30, 0, -1); a.addiu(17, 0, 2)
    a.label('candidate'); a.r(0x2B, 8, 17, 18); a.branch(4, 8, 0, 'chosen')
    a.move(4, 17); a.move(5, 22); a.call(ABLE); a.branch(4, 2, 0, 'candidate_next')
    # once per fall: does this teammate mean to go at all? (its chance now + willing_bonus, one roll)
    a.addiu(9, 0, 1); a.r(4, 9, 17, 9); a.lw(8, 19, RD['decided']); a.r(0x24, 10, 8, 9); a.branch(5, 10, 0, 'decided')
    a.r(0x25, 8, 8, 9); a.sw(8, 19, RD['decided'])
    a.move(4, 17); a.move(5, 22); a.call(CHANCE); tune(a, 9, 'willing_bonus'); a.r(0x21, 23, 2, 9)
    a.call(RANDOM); a.addiu(9, 0, 1000); a.r(0x1B, 0, 2, 9); a.r(0x10, 8, 0)
    a.r(0x2A, 8, 8, 23); a.branch(4, 8, 0, 'candidate_next')
    a.addiu(9, 0, 1); a.r(4, 9, 17, 9); a.lw(8, 19, RD['willing']); a.r(0x25, 8, 8, 9); a.sw(8, 19, RD['willing'])
    a.jump('willing')
    a.label('decided'); a.lw(8, 19, RD['willing']); a.r(0x24, 8, 8, 9); a.branch(4, 8, 0, 'candidate_next')
    a.label('willing')
    a.move(4, 17); a.move(5, 22); a.call(CHANCE); a.move(23, 2)
    a.li(8, drive.CONTROL); a.lw(9, 8, C_ROLLS); a.addiu(9, 9, 1); a.sw(9, 8, C_ROLLS)
    a.call(RANDOM); a.addiu(9, 0, 1000); a.r(0x1B, 0, 2, 9); a.r(0x10, 8, 0)
    a.r(0x2B, 8, 8, 23); a.branch(4, 8, 0, 'candidate_next')
    a.move(4, 17); a.call(revive.ACTOR); a.move(21, 2); drive.distance2(a, 21, 20)
    a.branch(1, 30, 0, 'better')
    a.emit((17 << 26) | (16 << 21) | (3 << 16) | (0 << 11) | 0x34)            # c.olt.s f0,f3
    a.branch(17, 8, 0, 'candidate_next')
    a.label('better'); a.move(30, 17)
    a.emit((17 << 26) | (16 << 21) | (0 << 16) | (0 << 11) | (3 << 6) | 6)    # mov.s f3,f0
    a.label('candidate_next'); a.addiu(17, 17, 1); a.jump('candidate')
    a.label('chosen'); a.branch(1, 30, 0, 'corpse_next')
    a.move(4, 30); a.move(5, 22); a.call(ASSIGN)
    a.li(8, drive.CONTROL); a.lw(9, 8, C_WINS); a.addiu(9, 9, 1); a.sw(9, 8, C_WINS)
    a.label('corpse_next'); a.addiu(22, 22, 1); a.branch(5, 22, 18, 'corpse')
    unframe(a)
    data = a.finish(); assert INITIATIVE+len(data) <= ORDERS, hex(len(data)); return data


def orders_code():
    """Once per update, before the helpers: the prompts each pad port may show, and the order buttons."""
    import spectator_switch as spec
    import spectator_takeover as takeover
    import teammate_revive as revive
    import quad_controller as seats
    from input_script import RECORDS, RECORD_STRIDE
    F = takeover.F
    a = Assembler(ORDERS); frame(a); count(a, 18)
    a.li(8, spec.CONTROL); a.lw(9, 8); a.li(10, spec.MAGIC); a.branch(5, 9, 10, 'done')
    a.lw(9, 8, spec.FIELDS['manager']); a.lw(10, 28, -22364); a.branch(5, 9, 10, 'done')
    a.move(16, 0)
    a.label('port')
    a.r(0, 8, 0, 16, 5); a.li(17, PORTS); a.r(0x21, 17, 17, 8); a.sw(0, 17, P['kind'])     # s1 port state
    a.r(0, 8, 0, 16, 2); a.li(19, spec.CONTROL); a.r(0x21, 19, 19, 8)                      # s3 seat words
    # whose body this port drives: the multi-view seat table when 2-4 players were assigned (any physical slot),
    # else the spectator seat (port 0 / port 1 = physical 0 / its opponent or co-op partner); sp+0x58 = 1 for the
    # seat table (its view side is the port)
    a.sw(0, 29, 0x58)
    a.li(8, seats.CONTROL); a.lw(9, 8); a.li(10, seats.MAGIC); a.branch(5, 9, 10, 'spectator_seat')
    a.lw(9, 8, 4); a.lw(10, 28, -22364); a.branch(5, 9, 10, 'spectator_seat')
    a.r(0, 9, 0, 16, 2); a.r(0x21, 9, 9, 8); a.lw(20, 9, 0x40); a.addiu(8, 0, 1); a.sw(8, 29, 0x58)
    a.jump('seat_ready')
    a.label('spectator_seat')
    a.li(8, spec.CONTROL); a.lw(8, 8, F['human_ports']); a.addiu(9, 0, 1); a.r(4, 9, 16, 9)
    a.r(0x24, 8, 8, 9); a.branch(4, 8, 0, 'port_next')
    a.lw(20, 19, F['owned'])
    a.label('seat_ready')
    # the pad: rising edges of this port's buttons
    a.r(0, 8, 0, 16, 6); a.r(0, 9, 0, 16, 7); a.r(0x21, 8, 8, 9); a.r(0, 9, 0, 16, 8); a.r(0x21, 8, 8, 9)
    a.li(9, RECORDS); a.r(0x21, 8, 8, 9); a.lw(21, 8, 328)
    a.lw(8, 17, P['prev']); a.sw(21, 17, P['prev']); a.r(0x27, 8, 8, 0); a.r(0x24, 21, 21, 8)  # s5 = edges
    a.r(0x2B, 8, 20, 18); a.branch(4, 8, 0, 'port_next')                                    # s4 = own body
    a.move(4, 20); a.call(revive.ACTOR); a.branch(4, 2, 0, 'port_next')
    a.lw(8, 3); a.branch(6, 8, 0, 'fallen')
    a.move(30, 2)                                                                             # fp = own actor
    # alive: its lock target when that is a fallen teammate (the native cycle has no allies, so only a pair move
    # or a mode that targets allies puts one there) ...
    a.r(0, 8, 0, 20, 2); a.li(9, core.TABLE); a.r(0x21, 8, 8, 9); a.lw(22, 8)
    a.r(0x2B, 8, 22, 18); a.branch(4, 8, 0, 'nearby'); a.branch(4, 22, 20, 'nearby')
    same_team(a, 22, 20, 'nearby')
    a.move(4, 22); a.call(CORPSE_OK); a.branch(5, 2, 0, 'send_body')
    # ... else the nearest fallen teammate within send_range of the player (sp+0x50: best squared distance)
    a.label('nearby'); a.li(9, TUNE); a.i(49, 0, 9, TN['send_range']); a.i(57, 0, 29, 0x50)
    a.addiu(22, 0, -1); a.move(23, 0)
    a.label('body'); a.branch(4, 23, 20, 'body_next')
    same_team(a, 23, 20, 'body_next')
    a.move(4, 23); a.call(CORPSE_OK); a.branch(4, 2, 0, 'body_next')
    a.move(4, 23); a.call(revive.ACTOR); a.branch(4, 2, 0, 'body_next'); a.move(8, 2); drive.distance2(a, 8, 30)
    a.i(49, 3, 29, 0x50); a.emit((17 << 26) | (16 << 21) | (3 << 16) | (0 << 11) | 0x34)     # c.olt.s f0,f3
    a.branch(17, 8, 0, 'body_next'); a.i(57, 0, 29, 0x50); a.move(22, 23)
    a.label('body_next'); a.addiu(23, 23, 1); a.branch(5, 23, 18, 'body')
    a.branch(1, 22, 0, 'port_next')
    a.label('send_body')
    a.move(4, 22); a.call(NEAREST); a.branch(1, 2, 0, 'port_next'); a.move(23, 2)
    a.addiu(8, 0, 2); a.sw(8, 17, P['kind']); a.sw(23, 17, P['who'])
    tune(a, 8, 'send_mask'); a.r(0x24, 8, 8, 21); a.branch(4, 8, 0, 'port_next'); a.jump('order')
    # fallen and spectating a fighter -> "ask <name> to revive you"
    a.label('fallen')
    a.lw(8, 29, 0x58); a.branch(4, 8, 0, 'spectator_view'); a.move(8, 16); a.jump('view_ready')
    a.label('spectator_view')
    a.lw(8, 19, F['watching']); a.branch(4, 8, 0, 'port_next')
    a.lw(8, 19, F['view_side'])
    a.label('view_ready'); a.i(11, 9, 8, 2); a.branch(4, 9, 0, 'port_next')
    a.r(0, 8, 0, 8, 2); a.li(9, spec.CONTROL); a.r(0x21, 9, 9, 8); a.lw(23, 9, spec.FIELDS['lock'])
    a.branch(5, 23, 0, 'chosen_subject')
    a.li(9, takeover.fresh.SUCCESSOR_CONTROL); a.r(0x21, 9, 9, 8); a.lw(23, 9, 8); a.jump('subject')
    a.label('chosen_subject'); a.addiu(23, 23, -1)
    a.label('subject'); a.r(0x2B, 8, 23, 18); a.branch(4, 8, 0, 'port_next')
    a.move(22, 20)
    a.move(4, 22); a.call(CORPSE_OK); a.branch(4, 2, 0, 'port_next')
    a.move(4, 23); a.move(5, 22); a.call(ABLE); a.branch(4, 2, 0, 'port_next')
    a.addiu(8, 0, 1); a.sw(8, 17, P['kind']); a.sw(23, 17, P['who'])
    tune(a, 8, 'ask_mask'); a.r(0x24, 8, 8, 21); a.branch(4, 8, 0, 'port_next')
    # an order: the safety rules still apply
    a.label('order')
    a.li(8, drive.CONTROL); a.lw(9, 8, C_ORDERS); a.addiu(9, 9, 1); a.sw(9, 8, C_ORDERS)
    a.sw(23, 17, P['feedback_who']); a.lw(8, 8, C_CLOCK); tune(a, 9, 'feedback'); a.r(0x21, 8, 8, 9)
    a.sw(8, 17, P['until']); a.sw(0, 17, P['kind'])
    a.move(4, 22); a.call(DANGER); a.branch(4, 2, 0, 'go')
    a.addiu(8, 0, 2); a.sw(8, 17, P['feedback']); a.jump('port_next')
    a.label('go'); a.move(4, 23); a.move(5, 22); a.call(ASSIGN); a.addiu(8, 0, 1); a.sw(8, 17, P['feedback'])
    a.label('port_next'); a.addiu(16, 16, 1); a.addiu(8, 0, 2); a.branch(5, 16, 8, 'port')
    a.label('done'); unframe(a)
    data = a.finish(); assert ORDERS+len(data) <= DRAW, hex(len(data)); return data


TEXT = dict(ask_pre=0, ask_post=64, send=128, coming=192, cannot=256)
TEXT_SLOT = 64


def texts(settings):
    """The guest strings of this match (language and buttons of the settings)."""
    import localization
    import mod_settings
    import input_binding
    o = mod_settings.validate_settings(dict(settings or {}))
    ask, send = (input_binding.LABELS[o[k]].upper() for k in (KEY_ASK, KEY_SEND))
    pieces = dict(ask_pre=localization.tr('PRESS {button}: ASK ', o, button=ask),
                  ask_post=localization.tr(' TO REVIVE YOU', o),
                  send=localization.tr('PRESS {button}: SEND A TEAMMATE', o, button=send),
                  coming=localization.tr(' IS COMING', o), cannot=localization.tr(' CANNOT RIGHT NOW', o))
    out = bytearray(TEXT_SLOT*len(TEXT))
    for key, off in TEXT.items():
        data = localization.guest(pieces[key], o)
        if len(data) >= TEXT_SLOT: raise ValueError(f'Revival order text too long: {pieces[key]}')
        out[off:off+len(data)] = data
    return bytes(out)


def draw_code():
    """Per-view HUD extension (viewport_hud): this view's port prompt and feedback line, above the takeover line."""
    import viewport_hud as hud
    import guest_killfeed as feed
    from regional import screen_y
    a = Assembler(DRAW); hud.save(a)

    def line(color):
        """t9 = the string at (s6, s7). Longer than the text packet (40 characters, and wider than a split view): it
        wraps at its last space within 40 into two lines, the first one line higher; s7 = the top line's y."""
        label = f'line{len(a.words)}'
        a.move(21, 25); a.move(9, 21); a.addiu(10, 0, feed.MAX_CHARS)
        a.label(label+'scan'); a.i(36, 8, 9, 0); a.branch(4, 8, 0, label+'one')
        a.addiu(9, 9, 1); a.addiu(10, 10, -1); a.branch(5, 10, 0, label+'scan')
        a.i(36, 8, 9, 0); a.branch(4, 8, 0, label+'one')
        a.label(label+'back'); a.addiu(9, 9, -1); a.branch(4, 9, 21, label+'one')
        a.i(36, 8, 9, 0); a.addiu(10, 0, 0x20); a.branch(5, 8, 10, label+'back')
        a.move(20, 9); a.i(40, 0, 20, 0)                                       # cut at the space
        a.addiu(23, 23, screen_y(-12)); a.move(25, 21); hud.text(a, 25, 22, 23, color)
        a.addiu(8, 0, 0x20); a.i(40, 8, 20, 0)                                 # put it back
        a.addiu(25, 20, 1); a.addiu(23, 23, -screen_y(-12)); hud.text(a, 25, 22, 23, color)
        a.addiu(23, 23, screen_y(-12)); a.jump(label)
        a.label(label+'one'); a.move(25, 21); hud.text(a, 25, 22, 23, color)
        a.label(label)
    a.li(8, drive.CONTROL); a.lw(9, 8); a.li(10, drive.MAGIC); a.branch(5, 9, 10, 'done')
    a.lw(9, 8, drive.C['manager']); a.lw(10, 28, -22364); a.branch(5, 9, 10, 'done')
    tune(a, 8, 'hints'); a.branch(4, 8, 0, 'done')
    a.lw(17, 28, -22176); drive_pointer(a, 17, 832, 'done')
    a.call(hud.ACTIVE); a.move(18, 0); a.branch(4, 2, 0, 'port')
    a.li(19, hud.VIEWS)
    a.label('view')
    a.lw(8, 19); a.branch(4, 8, 0, 'view_next')
    for native, descriptor in ((512, 4), (516, 8), (520, 12), (524, 16)):
        a.lw(8, 17, native); a.lw(9, 19, descriptor); a.branch(5, 8, 9, 'view_next')
    a.jump('port')
    a.label('view_next'); a.addiu(18, 18, 1); a.addiu(19, 19, hud.VIEW_STRIDE)
    a.addiu(8, 0, 2); a.branch(5, 18, 8, 'view'); a.jump('done')
    a.label('port')
    a.r(0, 8, 0, 18, 5); a.li(16, PORTS); a.r(0x21, 16, 16, 8)
    a.lw(22, 17, 512); a.addiu(22, 22, 8); a.lw(23, 17, 524); a.addiu(23, 23, screen_y(-34))
    a.lw(8, 16, P['kind']); a.addiu(9, 0, 2); a.branch(5, 8, 9, 'ask')
    a.li(25, TEXTS + TEXT['send']); line(0x80E0F0FF); a.jump('feedback')
    a.label('ask'); a.addiu(9, 0, 1); a.branch(5, 8, 9, 'feedback')
    a.lw(4, 16, P['who']); a.li(5, TEXTS + TEXT['ask_pre']); a.li(6, TEXTS + TEXT['ask_post']); a.call(COMPOSE)
    a.addiu(25, 29, 0x140); line(0x80E0F0FF)
    a.label('feedback')
    a.lw(8, 16, P['feedback']); a.branch(4, 8, 0, 'done')
    a.li(9, drive.CONTROL); a.lw(9, 9, C_CLOCK); a.lw(10, 16, P['until']); a.r(0x2B, 10, 9, 10)
    a.branch(5, 10, 0, 'feedback_on'); a.sw(0, 16, P['feedback']); a.jump('done')
    a.label('feedback_on'); a.addiu(23, 23, screen_y(-12))
    a.li(6, TEXTS + TEXT['coming']); a.addiu(9, 0, 1); a.branch(4, 8, 9, 'feedback_text')
    a.li(6, TEXTS + TEXT['cannot'])
    a.label('feedback_text'); a.lw(4, 16, P['feedback_who']); a.move(5, 0); a.call(COMPOSE)
    a.addiu(25, 29, 0x140); line(0x80A0FFFF)
    a.label('done'); hud.restore(a); a.jr()
    data = a.finish(); assert DRAW+len(data) <= COMPOSE, hex(len(data)); return data


COMPOSE = BASE+0x4000


def compose_code():
    """a0 physical, a1 prefix (or 0), a2 suffix -> the caller's frame buffer sp+0x140 (draw_code's frame):
    prefix + the fighter's name + suffix. The buffer lives in the caller's frame (viewport_hud.save, 0x200 bytes)."""
    import guest_killfeed as feed
    a = Assembler(COMPOSE); a.addiu(29, 29, -0x40)
    for i, r in enumerate((16, 17, 18, 31)): a.i(63, r, 29, 8*i)
    a.addiu(16, 29, 0x40+0x140); a.move(17, 5); a.move(18, 6)
    a.branch(4, 17, 0, 'name')
    a.label('prefix'); a.i(36, 8, 17, 0); a.branch(4, 8, 0, 'name'); a.i(40, 8, 16, 0)
    a.addiu(17, 17, 1); a.addiu(16, 16, 1); a.jump('prefix')
    a.label('name')
    a.r(0, 8, 0, 4, 2); a.li(9, core.POINTERS); a.r(0x21, 8, 8, 9); a.lw(4, 8); a.call(feed.ROW)
    a.branch(4, 2, 0, 'suffix'); a.i(11, 8, 3, 161); a.branch(4, 8, 0, 'suffix')
    a.r(0, 8, 0, 3, 7); a.li(9, feed.NAMES); a.r(0x21, 9, 8, 9); a.addiu(10, 0, 23)
    a.label('copy'); a.i(36, 8, 9, 0); a.branch(4, 8, 0, 'suffix')
    a.addiu(11, 0, 0x28); a.branch(4, 8, 11, 'trim')                     # "PICCOLO (EARLY)" -> "PICCOLO"
    a.i(40, 8, 16, 0)
    a.addiu(9, 9, 1); a.addiu(16, 16, 1); a.addiu(10, 10, -1); a.branch(5, 10, 0, 'copy')
    a.jump('suffix')
    a.label('trim'); a.i(36, 8, 16, -1); a.addiu(11, 0, 0x20); a.branch(5, 8, 11, 'suffix'); a.addiu(16, 16, -1)
    a.label('suffix'); a.i(36, 8, 18, 0); a.branch(4, 8, 0, 'end'); a.i(40, 8, 16, 0)
    a.addiu(18, 18, 1); a.addiu(16, 16, 1); a.jump('suffix')
    a.label('end'); a.i(40, 0, 16, 0)
    for i, r in enumerate((16, 17, 18, 31)): a.i(55, r, 29, 8*i)
    a.addiu(29, 29, 0x40); a.jr()
    data = a.finish(); assert COMPOSE+len(data) <= TEXTS, hex(len(data)); return data


def drive_pointer(a, reg, size, fail):
    a.i(12, 9, reg, 3); a.branch(5, 9, 0, fail)
    a.li(8, 0x100000); a.r(0x2B, 9, reg, 8); a.branch(5, 9, 0, fail)
    a.li(8, 0x8000000-size); a.r(0x2B, 9, 8, reg); a.branch(5, 9, 0, fail)


def tune_bytes(settings):
    import math
    import mod_settings
    import input_binding
    o = mod_settings.validate_settings(dict(settings or {}))
    out = bytearray(4*len(TN))
    for k in T_INT: struct.pack_into('<i', out, TN[k], TUNING[k])
    for k in T_FLOAT: struct.pack_into('<f', out, TN[k], TUNING[k]**2)
    for k in T_TICKS: struct.pack_into('<I', out, TN[k], max(1, math.ceil(TUNING[k]*ACTOR_HZ)))
    struct.pack_into('<4I', out, TN['initiative'], INITIATIVES.index(o[KEY_INITIATIVE]),
                     input_binding.MASKS[o[KEY_ASK]], input_binding.MASKS[o[KEY_SEND]], int(o['show_takeover_hints']))
    return bytes(out)


def pieces(settings=None):
    return [(ABLE, able_code()), (CORPSE_OK, corpse_ok_code()), (DANGER, danger_code()), (NEAREST, nearest_code()),
            (ASSIGN, assign_code()), (RANDOM, random_code()), (CHANCE, chance_code()), (HITS, hits_code()),
            (INITIATIVE, initiative_code()), (ORDERS, orders_code()), (DRAW, draw_code()),
            (COMPOSE, compose_code()), (TEXTS, texts(settings)), (PORTS, bytes(2*PORT)),
            (TUNE, tune_bytes(settings)), (BODIES, bytes(BODY*policy.ENGINE_ACTORS))]


def hud_extension(ram):
    """viewport_hud.HUD_EXTENSION_MODULES entry while installed: (control, magic, draw)."""
    if struct.unpack_from('<I', ram, drive.CONTROL)[0] != drive.MAGIC: return None
    if bytes(ram[DRAW:DRAW+16]) != draw_code()[:16]: return None
    return (drive.CONTROL, drive.MAGIC, DRAW)


def hud_patch(ram):
    """Compose DRAW into the installed viewport HUD wrapper or the quad renderer (as gauntlet_runtime.hud_patch)."""
    import viewport_hud as hud
    u = lambda p: struct.unpack_from('<I', ram, p)[0]
    if u(hud.CONTROL) != hud.MAGIC: return []
    entry = (drive.CONTROL, drive.MAGIC, DRAW)
    before = tuple(e for e in hud.hud_extensions(ram) if e != entry)
    after = hud.hud_extensions(ram, installing={'cpu_revive_brain': entry})
    previous = u(hud.CONTROL+16)
    import quad_viewports as quad
    if u(quad.CONTROL) == quad.MAGIC:
        # the multi-view renderer (Player Setup assignments, 2-4 players): as gauntlet_runtime.hud_patch, with
        # lockon_select's quad marker kept last and lockon_threat's marker links re-applied (prompts: ports 0/1)
        import lockon_select as sel
        import lockon_threat as threat
        from native_map import A
        if u(sel.CONTROL) == sel.MAGIC and u(sel.CONTROL + sel.FIELDS['quad']):
            marker = ((sel.CONTROL, sel.MAGIC, sel.QMARKER),)
            before, after = before + marker, after + marker
        marked = u(threat.CONTROL) == threat.MAGIC and bool(u(threat.CONTROL + threat.FIELDS['quad_sites']))

        def with_markers(code):
            if not marked: return code
            sites = threat.quad_sites(code, quad.DRAW, A(0x102708))
            if len(sites) != 2: raise ValueError('Unknown quad marker positions for the revival prompts')
            changed = bytearray(code)
            for site in sites: changed[site-quad.DRAW:site-quad.DRAW+4] = threat.jal(threat.QUAD_LINK)
            return bytes(changed)
        address, limit = quad.DRAW, quad.SELECT
        for extensions in (before, after):
            old = with_markers(quad.draw(extensions))
            if bytes(ram[address:address+len(old)]) == old: break
        else:
            raise ValueError('Unknown per-view renderer for the revival prompts')
        new = with_markers(quad.draw(after))
    else:
        address, limit = hud.CODE, hud.ACTIVE
        for extensions, kwargs in ((e, k) for e in (before, after) for k in (dict(deferred=True), dict(),
                                                                           dict(revival=False, deferred=True),
                                                                           dict(revival=False))):
            old = hud.wrapper(previous, extensions=extensions, **kwargs)
            if bytes(ram[address:address+len(old)]) == old:
                new = hud.wrapper(previous, extensions=after, **kwargs); break
        else:
            raise ValueError('Unknown viewport HUD wrapper for the revival prompts')
    if old == new: return []
    if len(new) > limit-address: raise ValueError('The revival prompts exceed the per-view renderer reservation')
    if any(ram[address+len(old):address+len(new)]): raise ValueError('The per-view renderer tail is occupied')
    return [(address, new)]
