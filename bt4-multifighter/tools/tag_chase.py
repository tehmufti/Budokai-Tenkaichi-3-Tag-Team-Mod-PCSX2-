"""Team chase: the PSP Tag Team chain after a blow that sends an enemy flying (tag_team_rush_chase, off by default).

A melee blow blows an enemy away (the game's own launch); a free teammate of the attacker chases it and hits it on,
then the attacker, in turns (`tag_team_rush_chase_links` chases, 3), and the next turn is the team finisher: the
other fighter knocks the enemy up, the turn's fighter spikes it into the ground. A CPU goes by itself; a human gets a
prompt in his own view (Cross for a chase, Triangle for the finisher) and may press already while his teammate
chases. Every dash, blow, reaction and point of damage is the game's own: the chain only requests the fighters'
native actions (the homing dash, the homing strikes, the vanishing strikes when no dash is possible) through the
game's action request, starts the dash in its flying animation (the game's dash out of a smash), marks the chaser
as "in a Dragon Homing chain" so its strike uses the game's blow-away hit, and helps the dash keep up with the
flying enemy. A blow landed when the game says the chaser's attack connected. The enemy keeps every native way out.

Guest memory: the tail of the tag options' reservation (tag_options.TABLES_END .. END), nothing else:
  CH    0x06FAC000  0x400  the record: settings and tunables (G), state (S), counters (T), each fighter's last action
  CSTR  0x06FAC400  0x100  the two prompt strings
  TICK  0x06FAC800 0x1800  the chain, once a frame (called from tag_options.INPUT)
  OPEN  0x06FAE000  0xC00  a0 launched fighter -> v0 1 when a chain opened
  STEP  0x06FAEC00  0x600  a0 fighter, a1 enemy, a2 stop distance, a3 speed (float bits): carried along its dash
  DRAW  0x06FAF200  0x600  a0 subject, a1 x, a2 y, a3 nonzero for a CPU, t0 the view -> v0 1 when it drew the prompt
(0x06FAF800 .. 0x06FB0000 stays free.)
Installed only with the option on (tag_options.pieces). Online, the host chooses the chase rules.
"""
import os
import struct

from prototype import Assembler
from native_map import A, FLAG, ACTOR_HZ
from regional import Y_ORIGIN, screen_y
import fresh_team_combat as core
import battle_mode_policy as modes
import fusion_partner_lifecycle as full
import extra_throws as actors
import tag_team_rush as tag
import tag_options as opt

LARGE_HUD_KEY = opt.CHASE_LARGE_HUD_KEY
KEY, LINKS_KEY, METER_KEY = opt.CHASE_KEY, opt.CHASE_LINKS_KEY, opt.CHASE_METER_KEY
DEFAULTS = {KEY: False, LINKS_KEY: 3, METER_KEY: 'chase_cost', LARGE_HUD_KEY: False}
METER_MODES = ('chase_no_change', 'chase_gain', 'chase_cost')       # the record's meter word: 0, 1, 2
LINKS_MIN, LINKS_MAX = 1, 8
GAIN_PERCENT, COST_PERCENT = 8, 25                                  # of a full tag meter

CH = opt.TABLES_END
CSTR, TICK, OPEN, STEP, DRAW, CHASE_END = CH+0x400, CH+0x800, CH+0x2000, CH+0x2C00, CH+0x3200, CH+0x3800
MAGIC = 0x43485332              # 'CHS2'
MAX_FIGHTERS = 16
REQUEST = A(0x1E0290)           # the game's action request (fighter, action)
FACING, SECTOR, SET_ROOT, ROOT_SYNC = A(0x241F10), A(0x23FF78), A(0x1D7418), A(0x1D70E8)
MODEL_REFRESH, MODEL_SPHERES = (A(0x24E2B0), A(0x24E3F8)), A(0x24DC58)
TEST_FLAG, PLAY = A(0x1DAC78), A(0x1C3E60)      # the game's actor-flag test (fighter, flag); play an animation (fighter, id, blend)
HEIGHT = A(0x1E0510)                            # the game's height of a fighter above the ground under it (f0)
CONNECTED = FLAG(0x5B)                          # the game raises it on a fighter whose attack connected
DASH_MOTION = 0x19                              # the homing dash's flying animation (0x18 is its start-up from standing)
CROSS, TRIANGLE = 0x4000, 0x1000
ACTION, HOMING = 2376, 0xD68    # fighter: current action; the Dragon Homing counter (> 0: strikes blow away)
# Native actions the chain asks for.
DASH = 0x19                                                     # homing dash at the target (the aura dash)
STRIKE_LEFT, STRIKE_RIGHT, STRIKE_UP, STRIKE_DOWN, STRIKE = 0x6B, 0x6C, 0x6D, 0x6E, 0x6F      # homing strikes
VANISH_LEFT, VANISH_RIGHT, VANISH_UP, VANISH_DOWN = 0x5A, 0x5B, 0x5C, 0x5D                    # vanishing strikes
MELEE_FIRST, MELEE_END = 0x44, 0xAE          # the opener is in one of the game's melee attacks (rush .. before ki)
FREE_FIRST, FREE_END = 0x0B, 0x44            # a CPU teammate joins from these (standing, moving, guarding, charging)
HURT_FIRST = 0xBD                            # from here on a fighter is being hit, down, changing or in a technique
LAUNCH = (0xD5, 0xD6, 0xDF)                  # blown away
HURT = (*range(0xBD, 0xD7), 0xD9, 0xDF, 0xE0, *range(0xE6, 0xEA))    # hit reactions off the ground, wall hits
GROUND = (0xD8, *range(0xDA, 0xDF), *range(0xE1, 0xE6))              # lying, the floor crash, getting up
END_REASONS = {1: 'missed prompt', 2: 'enemy recovered', 3: 'enemy on the ground', 4: 'chaser hit or down',
               5: 'blow missed', 6: 'finisher missed', 7: 'finished', 8: 'fighter gone / tag scene'}
EARLY_TRIES = 3
_f = lambda v: struct.unpack('<I', struct.pack('<f', v))[0]


def _bitmap(actions):
    words = [0]*8
    for action in actions: words[action >> 5] |= 1 << (action & 31)
    return words


# The record. G: written at install (every word a tunable the rig may change), S: the running chain, T: counters.
TUNABLES = (
    ('magic', MAGIC), ('links', 3), ('meter_mode', 1),
    ('gain_q16', round(GAIN_PERCENT*65536/100)), ('cost_q16', round(COST_PERCENT*65536/100)),
    ('open_range', _f(1500.0)),          # the teammate must be this near the launched enemy
    ('dash_max', _f(1500.0)),            # nearer than this he dashes (aura); farther he uses the vanishing strike
    ('reach', _f(60.0)),                 # the strike is asked for inside this distance
    ('standoff', _f(170.0)),             # the next fighter, following along, keeps this distance
    ('carry', _f(28.0)),                 # units a frame the dash is helped along
    ('carry_stop', _f(45.0)),            # never carried nearer than this
    ('strike_carry', _f(20.0)),          # the same help during the strike itself, so its wind-up keeps up (0 = none)
    ('carry_from', 1),                   # frames of dash before the help starts
    ('approach', 0),                     # 0 by distance, 1 always dash, 2 always the vanishing strike, 3 strike at once
    ('dash_act', DASH), ('dash_grace', 4), ('dash_timeout', round(1.6*ACTOR_HZ)),
    ('dash_skip', 1),                    # 1: the dash starts in its flying animation (the game's dash out of a smash)
    ('cpu_first_delay', round(0.1*ACTOR_HZ)), ('cpu_delay', 2),
    ('window_first', round(1.1*ACTOR_HZ)), ('window', round(0.8*ACTOR_HZ)),
    ('strike_timeout', round(0.4*ACTOR_HZ)),     # a homing strike connects at once or not at all: then he dashes again
    ('vanish_timeout', round(1.9*ACTOR_HZ)),     # a vanishing strike lands about 1.4 s after it is asked for
    ('retries', 2), ('cooldown', round(1.5*ACTOR_HZ)),
    ('landed_by', 2),                    # bit 0: the enemy lost health; bit 1: the game's "attack connected" flag
    ('cut', 1),                          # the Dragon Homing camera cut on a strike: bit 0 a human's, bit 1 a CPU's
    ('center', 0),                       # centered prompt height (/256) when tag_team_rush_chase_large_hud is on; 0 = off
    ('center_units', 0),                 # native HUD font size (10 when larger HUD is on, 0 = caption line)
    ('w_chase', 3),                      # bit 0: a CPU follows along during the other's chase; bit 1: a human may press early
    ('fin_mode', 1),                     # 0 the spike alone, 1 the other fighter sets it up first
    ('fin_setup', STRIKE_UP), ('fin_spike', STRIKE_DOWN),          # by dash: homing strikes up, then down
    ('fin_setup_v', VANISH_UP), ('fin_spike_v', VANISH_DOWN),      # the same by vanishing strike (no dash possible)
    ('fin_crash_ticks', round(2.0*ACTOR_HZ)),
    ('burst_scale', _f(1.2)), ('burst_flags', 1 | 16), ('crash_scale', _f(0.8)), ('crash_flags', 1 | 2),
    # An enemy nearer the ground than `low` is knocked UP by the chase (low_strike), so the chain leaves the floor.
    ('low', _f(100.0)), ('low_strike', STRIKE_UP),
    ('ground_grace', 4),                 # frames in a row the enemy must be out of its hit reaction before the chain ends
    ('flash', 4),                        # the prompt changes colour every `flash` frames
    # A CPU answers a CPU's launch with chance_base + chance_per x its AI level percent (the game's AI level: Very
    # Easy 0, Easy 6, Normal 13, Hard 21, Very Hard 29; BT4 6 .. 99): 40 / 52 / 66 / 82 / 98 %.
    ('chance_base', 40), ('chance_per', 2),
)
G = {name: 4*i for i, (name, _) in enumerate(TUNABLES)}
TABLE_WORDS = (('strikes', (STRIKE,)*8), ('vanish', (VANISH_RIGHT, VANISH_LEFT)*4),
               ('launch', _bitmap(LAUNCH)), ('hurt', _bitmap(HURT)), ('ground', _bitmap(GROUND)))
_at = 4*len(TUNABLES)
for _name, _words in TABLE_WORDS: G[_name] = _at; _at += 4*len(_words)
assert _at <= 0x180
S_BASE, T_BASE, PREV = 0x180, 0x240, 0x340
S = {name: S_BASE+4*i for i, name in enumerate((
    'state', 'victim', 'a', 'b', 'turn', 'other', 'links', 'ticks', 'window', 'act', 'victim_hp', 'fin', 'retry',
    'early', 'early_req', 'cooldown', 'reason', 'kind', 'cpu_wait', 'lost', 'skipped', 'want', 'dashed',
    'lab_cmd', 'lab_idx', 'lab_act', 'lab_d68', 'lab_target', 'grounded'))}
T = {name: T_BASE+4*i for i, name in enumerate((
    'launches', 'no_opener', 'no_partner', 'no_meter', 'declined', 'opened', 'fin_go', 'fin_set', 'fin_landed',
    'crash', 'fallback', 'retried', 'carried', 'meter_added', 'paid', 'fin_skip', 'by_flag', 'by_health'))}
assert max(T.values()) < T_BASE+0x60
T['go'], T['landed'], T['ends'] = T_BASE+0x60, T_BASE+0x80, T_BASE+0xA0      # 8 words, 8 words, 16 words
assert max(S.values()) < T_BASE and T['ends']+64 <= PREV and PREV+4*MAX_FIGHTERS <= 0x400
S_CHASE, S_FINISH = 0, 1
TEXTS = {S_CHASE: 'CROSS: CHASE', S_FINISH: 'TRIANGLE: TEAM FINISH'}
STRING_STRIDE = 48
BAR_WIDTH = 64


# ------------------------------------------------------------------------------------------------- settings
def options(settings):
    """The chase's three values (validated settings or a partial dict; missing keys take their defaults)."""
    settings = settings or {}
    out = {k: settings.get(k, v) for k, v in DEFAULTS.items()}
    if not isinstance(out[KEY], bool): raise ValueError('Team chase must be on or off')
    if not isinstance(out[LARGE_HUD_KEY], bool): raise ValueError('Team chase larger prompt must be on or off')
    links = out[LINKS_KEY]
    if isinstance(links, bool) or not isinstance(links, int) or not LINKS_MIN <= links <= LINKS_MAX:
        raise ValueError('Team chase links out of range')
    if out[METER_KEY] not in METER_MODES: raise ValueError('Unknown team chase meter rule')
    return out


def on(settings):
    return options(settings)[KEY] is True


def config_items(settings):
    """What belongs in the tag install's settings hash: nothing while the chase is off."""
    o = options(settings)
    return dict(o) if o[KEY] else {}


def record_bytes(settings):
    o = options(settings)
    data = bytearray(0x400)
    values = dict(TUNABLES)
    values.update(links=o[LINKS_KEY], meter_mode=METER_MODES.index(o[METER_KEY]),
                  center=62 if o[LARGE_HUD_KEY] else 0, center_units=10 if o[LARGE_HUD_KEY] else 0)
    for name, value in values.items(): struct.pack_into('<I', data, G[name], value & 0xFFFFFFFF)
    for name, words in TABLE_WORDS: struct.pack_into(f'<{len(words)}I', data, G[name], *words)
    return bytes(data)


def strings(settings):
    """The prompts in their language (localization.guest); with the tag meter hidden the classic caption has no ':'."""
    import localization
    import tag_rush_hud as thud
    classic = not thud.shows_meter(settings)
    out = bytearray(STRING_STRIDE*len(TEXTS))
    for index, text in TEXTS.items():
        data = localization.guest(text, settings)
        if classic: data = data.replace(b': ', b' - ').replace(b':', b' -')
        if len(data) > opt.LINE_LIMIT_CLASSIC: raise ValueError('Team chase text too long: '+text)
        out[index*STRING_STRIDE:index*STRING_STRIDE+len(data)] = data
    return bytes(out)


def pieces(settings):
    """Every block of the chase (only called with the option on)."""
    blocks = [(CH, record_bytes(settings)), (CSTR, strings(settings).ljust(TICK-CSTR, b'\0')), (TICK, tick_code()),
              (OPEN, open_code()), (STEP, step_code()), (DRAW, draw_code(settings))]
    for (p, b), (q, _) in zip(blocks, blocks[1:]): assert p+len(b) <= q, (hex(p), len(b), hex(q))
    assert blocks[-1][0]+len(blocks[-1][1]) <= CHASE_END <= opt.END
    return blocks


def mutable_ranges():
    """The record (the rig tunes it live; the chain writes its state and counters)."""
    return [(CH+4, CH+0x400)]


# ------------------------------------------------------------------------------------------------- emit helpers
def _bit(a, table, reg, out):
    """out = 1 when action `reg` is in the record's bitmap `table`. t0. (s7 = CH)"""
    assert reg not in (8, out) and out != 8
    name = f'bit{a.pc:x}'
    a.move(out, 0); a.i(11, 8, reg, 256); a.branch(4, 8, 0, name)
    a.r(2, 8, 0, reg, 5); a.r(0, 8, 0, 8, 2); a.r(0x21, 8, 8, 23); a.lw(8, 8, G[table])
    a.r(6, 8, reg, 8); a.i(12, out, 8, 1)
    a.label(name)


def _inc(a, offset):
    a.lw(8, 23, offset); a.addiu(8, 8, 1); a.sw(8, 23, offset)


def _inc_at(a, offset, index):
    """Counter word `index` (0..7 kept) of the table at `offset`. t0, t1."""
    name = f'inc{a.pc:x}'
    a.move(9, index); a.i(11, 8, 9, 8); a.branch(5, 8, 0, name); a.li(9, 7)
    a.label(name); a.r(0, 8, 0, 9, 2); a.r(0x21, 8, 8, 23); a.lw(9, 8, offset); a.addiu(9, 9, 1); a.sw(9, 8, offset)


def _dist(a, x, y):
    """f3 = the distance between actors x and y. f0, f1, t0."""
    import beam_struggle as fp
    fp.fconst(a, 3, 0.0)
    for off in (16, 20, 24):
        a.i(49, 0, x, off); a.i(49, 1, y, off); fp.fop(a, 1, 0, 0, 1); fp.fop(a, 2, 0, 0, 0); fp.fop(a, 0, 3, 3, 0)
    fp.fop(a, 4, 3, 3, 3)


def _aim(a, index, victim):
    """The fighter's target becomes the enemy (the tag attacks' own way of aiming a partner). t0, t1."""
    a.r(0, 8, 0, index, 2); a.li(9, core.TABLE); a.r(0x21, 8, 8, 9); a.sw(victim, 8)


def _pressed(a, index):
    """t0 = the buttons this fighter pressed this frame (the options' pad snapshot). t1, t2."""
    opt._row(a, index, 10); a.lw(8, 10, opt.R['held']); a.lw(9, 10, opt.R['prev_held']); a.r(0x27, 9, 9, 0)
    a.r(0x24, 8, 8, 9)


def _link_action(a, table):
    """a1 = this link's action from a record table (the eighth entry for anything later). t0, t1."""
    name = f'la{a.pc:x}'
    a.lw(8, 23, S['links']); a.i(11, 9, 8, 8); a.branch(5, 9, 0, name); a.li(8, 7)
    a.label(name); a.r(0, 8, 0, 8, 2); a.r(0x21, 8, 8, 23); a.lw(5, 8, G[table])


def _other_team(a, x, y, same):
    """Branch to `same` when x and y are on one team. t0, t1."""
    if modes.emitted_squads() is not None: modes.emit_other_team(a, x, y, same)
    else: a.r(0x26, 8, x, y); a.i(12, 8, 8, 1); a.branch(4, 8, 0, same)


def _swap_roles(a):
    """The turn's fighter and the other one change places (the record and the registers). t0."""
    a.sw(18, 23, S['turn']); a.sw(17, 23, S['other'])
    a.move(8, 17); a.move(17, 18); a.move(18, 8); a.move(8, 22); a.move(22, 20); a.move(20, 8)


def _ask_dash(a, actor, index):
    """The game's homing dash for this fighter; its start-up may be skipped once it runs (_skip_start). t0, t1."""
    a.lw(8, 23, S['skipped']); a.li(9, 1); a.r(4, 9, index, 9); a.r(0x27, 9, 9, 0); a.r(0x24, 8, 8, 9); a.sw(8, 23, S['skipped'])
    a.move(4, actor); a.lw(5, 23, G['dash_act']); a.call(REQUEST)


def _skip_start(a, actor, index):
    """Once per dash (dash_skip): the running dash goes straight to its flying animation, as the game's own dash out
    of a smash does, instead of the half second of start-up it has from standing. t0-t2; a0, a1, f12."""
    import beam_struggle as fp
    name = f'sk{a.pc:x}'
    a.lw(8, 23, G['dash_skip']); a.branch(4, 8, 0, name)
    a.lw(8, 23, S['skipped']); a.li(9, 1); a.r(4, 9, index, 9); a.r(0x24, 10, 8, 9); a.branch(5, 10, 0, name)
    a.r(0x25, 8, 8, 9); a.sw(8, 23, S['skipped'])
    a.move(4, actor); a.li(5, DASH_MOTION); fp.fconst(a, 12, 0.15); a.call(PLAY)
    a.label(name)


# ------------------------------------------------------------------------------------------------- the chain
def tick_code(lab=None):
    """Once a frame. Watches every fighter's action for a launch (OPEN decides), then runs the chain:
    1 turn (CPU reaction / the human's prompt), 2 dash (carried; inside reach the strike), 3 strike (the game's hit
    must connect), 5 the crash after the finisher. The finisher is two more blows by the same machinery: the other
    fighter's set-up (fin 1, the roles swapped), then the turn fighter's spike (fin 2). s7 = CH, s0/s3 enemy
    (index/actor), s1/s6 the fighter whose blow it is, s2/s4 the other one."""
    import beam_struggle as fp
    import tag_fx_verbs as fx
    if lab is None: lab = bool(os.environ.get('TAG_CHASE_LAB'))
    a = Assembler(TICK); tag.save(a)
    opt._paused(a, 'done')
    a.li(23, CH); a.lw(8, 23, G['magic']); a.li(9, MAGIC); a.branch(5, 8, 9, 'done')
    if lab:      # rig only (TAG_CHASE_LAB): one requested action for one fighter, set through data words
        a.lw(8, 23, S['lab_cmd']); a.branch(4, 8, 0, 'lab_done'); a.sw(0, 23, S['lab_cmd'])
        a.lw(16, 23, S['lab_idx']); a.i(11, 8, 16, MAX_FIGHTERS); a.branch(4, 8, 0, 'lab_done')
        opt._actor(a, 16, 19, 'lab_done')
        a.lw(8, 23, S['lab_d68']); a.sw(8, 19, HOMING)
        a.lw(12, 23, S['lab_target']); a.branch(1, 12, 0, 'lab_aimed'); _aim(a, 16, 12)
        a.label('lab_aimed'); a.move(4, 19); a.lw(5, 23, S['lab_act']); a.call(REQUEST)
        a.label('lab_done')
    a.lw(8, 23, S['cooldown']); a.branch(6, 8, 0, 'cool'); a.addiu(8, 8, -1); a.sw(8, 23, S['cooldown'])
    a.label('cool')
    # ---- every fighter's action: a launch may open a chain
    a.move(16, 0); a.li(8, tag.CONTROL); a.lw(17, 8, tag.C['count'])
    a.label('scan'); a.branch(4, 16, 17, 'scanned'); a.i(11, 8, 16, MAX_FIGHTERS); a.branch(4, 8, 0, 'scanned')
    opt._actor(a, 16, 19, 'scan_next')
    a.lw(20, 19, ACTION); a.r(0, 8, 0, 16, 2); a.r(0x21, 8, 8, 23); a.lw(21, 8, PREV); a.sw(20, 8, PREV)
    a.lw(8, 23, S['state']); a.branch(5, 8, 0, 'scan_next')
    a.lw(8, 23, S['cooldown']); a.branch(7, 8, 0, 'scan_next')
    _bit(a, 'launch', 20, 10); a.branch(4, 10, 0, 'scan_next')
    _bit(a, 'launch', 21, 10); a.branch(5, 10, 0, 'scan_next')
    _inc(a, T['launches'])
    a.move(4, 16); a.call(OPEN); a.branch(5, 2, 0, 'done')
    a.label('scan_next'); a.addiu(16, 16, 1); a.jump('scan')
    a.label('scanned')
    a.lw(8, 23, S['state']); a.branch(4, 8, 0, 'done')
    a.li(8, tag.CONTROL); a.lw(9, 8, tag.C['active']); a.branch(5, 9, 0, 'end_gone')
    a.lw(9, 8, tag.C['approaching']); a.branch(5, 9, 0, 'end_gone')
    a.lw(16, 23, S['victim']); opt._actor(a, 16, 19, 'end_gone')
    a.lw(17, 23, S['turn']); opt._actor(a, 17, 22, 'end_gone')
    a.lw(18, 23, S['other']); opt._actor(a, 18, 20, 'end_gone')
    # Cross and Triangle of the two fighters belong to the chain while it runs.
    for index, name in ((17, 'pad_turn'), (18, 'pad_other')):
        opt._row(a, index, 10); a.lw(9, 10, opt.R['pad']); a.branch(4, 9, 0, name)
        a.li(10, ~(CROSS | TRIANGLE))
        for off in tag.PRESS_WORDS: a.lw(8, 9, off); a.r(0x24, 8, 8, 10); a.sw(8, 9, off)
        a.label(name)
    a.lw(8, 23, S['state']); a.li(9, 5); a.branch(4, 8, 9, 'fin_crash')
    # The enemy must still be in a hit reaction off the ground (out of it for more than ground_grace frames in a
    # row ends the chain: a blow that lifts it off a wall or the floor passes through a ground action for a frame);
    # the fighter whose blow it is alive and not being hit.
    a.lw(13, 19, ACTION); _bit(a, 'hurt', 13, 11); a.branch(4, 11, 0, 'enemy_out')
    a.sw(0, 23, S['grounded']); a.jump('enemy_ok')
    a.label('enemy_out'); a.lw(8, 23, S['grounded']); a.addiu(8, 8, 1); a.sw(8, 23, S['grounded'])
    a.lw(9, 23, G['ground_grace']); a.r(0x2A, 10, 9, 8); a.branch(4, 10, 0, 'enemy_ok')
    _bit(a, 'ground', 13, 11); a.branch(5, 11, 0, 'end_landed'); a.jump('end_escaped')
    a.label('enemy_ok')
    a.lw(13, 22, ACTION); a.i(11, 8, 13, HURT_FIRST); a.branch(4, 8, 0, 'end_busy')
    opt._hp(a, 22, 12, 'end_gone'); a.branch(6, 12, 0, 'end_busy')
    a.lw(8, 23, S['state']); a.li(9, 1); a.branch(4, 8, 9, 'turn')
    # ---- during a blow the other fighter gets ready: a CPU follows along, a human may press early ("W chase");
    # in the finisher the spiker comes along by himself during the set-up
    a.lw(8, 23, S['fin']); a.li(9, 2); a.branch(4, 8, 9, 'early_done')
    a.li(9, 1); a.branch(5, 8, 9, 'early_link')
    a.li(21, 1); a.jump('early_run')
    a.label('early_link')
    a.lw(13, 23, S['links']); a.addiu(13, 13, 1); a.lw(9, 23, G['links']); a.r(0x2A, 21, 13, 9)   # s5 1: he chases next
    a.lw(8, 23, S['early']); a.li(9, 1); a.r(4, 9, 18, 9); a.r(0x24, 8, 8, 9); a.branch(5, 8, 0, 'early_run')
    a.lw(8, 20, 0x1278); a.branch(5, 8, 0, 'early_cpu')
    a.lw(8, 23, G['w_chase']); a.i(12, 8, 8, 2); a.branch(4, 8, 0, 'early_done')
    _pressed(a, 18)
    a.branch(4, 21, 0, 'early_tri'); a.i(12, 8, 8, CROSS); a.jump('early_key')
    a.label('early_tri'); a.i(12, 8, 8, TRIANGLE)
    a.label('early_key'); a.branch(4, 8, 0, 'early_done'); a.jump('early_set')
    a.label('early_cpu'); a.lw(8, 23, G['w_chase']); a.i(12, 8, 8, 1); a.branch(4, 8, 0, 'early_done')
    a.label('early_set'); a.lw(8, 23, S['early']); a.li(9, 1); a.r(4, 9, 18, 9); a.r(0x25, 8, 8, 9); a.sw(8, 23, S['early'])
    a.sw(0, 23, S['early_req'])
    a.label('early_run'); a.branch(4, 21, 0, 'early_done')
    a.lw(8, 20, ACTION); a.lw(9, 23, G['dash_act']); a.branch(4, 8, 9, 'early_carry')
    a.addiu(9, 8, -FREE_FIRST); a.i(11, 9, 9, FREE_END-FREE_FIRST); a.branch(4, 9, 0, 'early_done')
    a.lw(8, 23, S['early_req']); a.i(10, 9, 8, EARLY_TRIES); a.branch(4, 9, 0, 'early_done')
    a.addiu(8, 8, 1); a.sw(8, 23, S['early_req'])
    _dist(a, 20, 19); a.i(49, 4, 23, G['standoff']); fp.fop(a, 0x36, 0, 3, 4); a.branch(17, 8, 1, 'early_done')
    _aim(a, 18, 16); _ask_dash(a, 20, 18); a.jump('early_done')
    a.label('early_carry'); _skip_start(a, 20, 18)
    a.move(4, 20); a.move(5, 19); a.lw(6, 23, G['standoff']); a.lw(7, 23, G['carry']); a.call(STEP)
    a.label('early_done')
    a.lw(8, 23, S['state']); a.li(9, 2); a.branch(4, 8, 9, 'dash'); a.jump('strike')
    # ---- 1: the turn. A CPU goes after its reaction time; a human on his button, inside the window.
    a.label('turn')
    a.lw(8, 22, 0x1278); a.branch(5, 8, 0, 'cpu_turn')
    a.lw(8, 23, S['early']); a.li(9, 1); a.r(4, 9, 17, 9); a.r(0x24, 8, 8, 9); a.branch(5, 8, 0, 'go')
    a.lw(8, 23, S['ticks']); a.branch(6, 8, 0, 'end_missed'); a.addiu(8, 8, -1); a.sw(8, 23, S['ticks'])
    _pressed(a, 17)
    a.lw(9, 23, S['links']); a.lw(10, 23, G['links']); a.r(0x2A, 9, 9, 10); a.branch(4, 9, 0, 'turn_tri')
    a.i(12, 8, 8, CROSS); a.jump('turn_key')
    a.label('turn_tri'); a.i(12, 8, 8, TRIANGLE)
    a.label('turn_key'); a.branch(4, 8, 0, 'done'); a.jump('go')
    a.label('cpu_turn'); a.lw(8, 23, S['act']); a.addiu(8, 8, 1); a.sw(8, 23, S['act'])
    a.lw(9, 23, S['cpu_wait']); a.r(0x2A, 10, 8, 9); a.branch(5, 10, 0, 'done')
    # ---- go: a chase, or the finisher (the other fighter's set-up first: the roles swap until it has landed)
    a.label('go')
    a.sw(0, 23, S['retry'])
    a.lw(21, 23, S['links']); a.lw(9, 23, G['links']); a.r(0x2A, 8, 21, 9); a.branch(4, 8, 0, 'fin_go')
    _inc_at(a, T['go'], 21); a.jump('approach')
    a.label('fin_go'); _inc(a, T['fin_go']); a.sw(0, 23, S['early_req'])
    a.lw(8, 23, S['early']); a.li(9, 1); a.r(4, 9, 17, 9); a.r(0x27, 9, 9, 0); a.r(0x24, 8, 8, 9); a.sw(8, 23, S['early'])
    a.li(8, 2); a.sw(8, 23, S['fin']); a.lw(9, 23, G['fin_mode']); a.branch(4, 9, 0, 'approach')
    a.li(8, 1); a.sw(8, 23, S['fin']); _swap_roles(a)
    # ---- approach: aim at the enemy; inside reach the strike, else the dash, else (too far) the vanishing strike
    a.label('approach')
    a.lw(8, 23, S['early']); a.li(9, 1); a.r(4, 9, 17, 9); a.r(0x27, 9, 9, 0); a.r(0x24, 8, 8, 9); a.sw(8, 23, S['early'])
    _aim(a, 17, 16)
    a.sw(0, 23, S['act']); a.sw(0, 23, S['lost']); a.sw(0, 23, S['dashed'])
    _dist(a, 22, 19)
    a.lw(8, 23, G['approach']); a.li(9, 3); a.branch(4, 8, 9, 'strike_now')
    a.i(49, 4, 23, G['reach']); fp.fop(a, 0x36, 0, 3, 4); a.branch(17, 8, 1, 'strike_now')
    a.li(9, 2); a.branch(4, 8, 9, 'vanish'); a.li(9, 1); a.branch(4, 8, 9, 'dash_ask')
    a.i(49, 4, 23, G['dash_max']); fp.fop(a, 0x36, 0, 3, 4); a.branch(17, 8, 0, 'vanish')
    a.label('dash_ask'); a.lw(8, 22, ACTION); a.lw(9, 23, G['dash_act']); a.branch(4, 8, 9, 'dash_on')
    _ask_dash(a, 22, 17)
    a.label('dash_on'); a.li(8, 2); a.sw(8, 23, S['state']); a.jump('done')
    a.label('vanish'); a.li(8, 1); a.sw(8, 23, S['kind'])
    a.lw(8, 23, S['fin']); a.branch(4, 8, 0, 'vanish_link')
    a.li(9, 1); a.lw(5, 23, G['fin_setup_v']); a.branch(4, 8, 9, 'request')
    a.lw(5, 23, G['fin_spike_v']); a.jump('request')
    a.label('vanish_link'); _link_action(a, 'vanish'); a.jump('request')
    a.label('strike_now'); a.sw(0, 23, S['kind'])
    a.lw(8, 23, S['fin']); a.branch(4, 8, 0, 'strike_link')
    a.li(9, 1); a.lw(5, 23, G['fin_setup']); a.branch(4, 8, 9, 'request')
    a.lw(5, 23, G['fin_spike']); a.jump('request')
    a.label('strike_link'); _link_action(a, 'strikes'); a.sw(5, 29, 0x2A0)
    a.move(4, 19); a.call(HEIGHT)
    a.lw(5, 29, 0x2A0); a.i(49, 4, 23, G['low']); fp.fop(a, 0x34, 0, 0, 4); a.branch(17, 8, 0, 'request')
    a.lw(5, 23, G['low_strike'])
    # The strike starts with the homing counter at 0 when its camera cut is not wanted (a CPU's blow must not take
    # a human's view away from his own fighter); the counter is 1 again from the next frame, before the hit.
    a.label('request'); a.sw(5, 23, S['want'])
    a.lw(8, 22, 0x1278); a.lw(9, 23, G['cut']); a.branch(4, 8, 0, 'cut_rule'); a.r(2, 9, 0, 9, 1)
    a.label('cut_rule'); a.i(12, 9, 9, 1); a.sw(9, 22, HOMING); a.move(4, 22); a.call(REQUEST)
    a.label('striking'); a.li(8, 3); a.sw(8, 23, S['state']); a.sw(0, 23, S['act'])
    opt._hp(a, 19, 12, 'end_gone'); a.sw(12, 23, S['victim_hp']); a.jump('done')
    # ---- 2: the dash. Inside reach the strike; a dash that never starts or runs out becomes the vanishing strike;
    # a fighter that strikes by itself out of its running dash (a human on Square, a CPU's own decision) is in its strike.
    a.label('dash')
    a.li(8, 1); a.sw(8, 22, HOMING)
    a.lw(8, 23, S['act']); a.addiu(8, 8, 1); a.sw(8, 23, S['act'])
    a.lw(8, 23, S['dashed']); a.branch(4, 8, 0, 'dash_dist')
    a.lw(9, 22, ACTION); a.addiu(10, 9, -MELEE_FIRST); a.i(11, 10, 10, MELEE_END-MELEE_FIRST); a.branch(4, 10, 0, 'dash_dist')
    a.sw(9, 23, S['want']); a.sw(0, 23, S['kind']); a.jump('striking')
    a.label('dash_dist')
    _dist(a, 22, 19); a.i(49, 4, 23, G['reach']); fp.fop(a, 0x36, 0, 3, 4); a.branch(17, 8, 1, 'strike_now')
    a.lw(9, 22, ACTION); a.lw(10, 23, G['dash_act']); a.branch(4, 9, 10, 'dash_in')
    a.lw(8, 23, S['lost']); a.addiu(8, 8, 1); a.sw(8, 23, S['lost'])
    a.lw(9, 23, G['dash_grace']); a.r(0x2A, 10, 8, 9); a.branch(5, 10, 0, 'done')
    a.label('dash_fail'); _inc(a, T['fallback']); a.jump('vanish')
    a.label('dash_in'); a.sw(0, 23, S['lost']); a.li(8, 1); a.sw(8, 23, S['dashed'])
    _skip_start(a, 22, 17)
    a.lw(8, 23, S['act']); a.lw(9, 23, G['dash_timeout']); a.r(0x2A, 10, 8, 9); a.branch(4, 10, 0, 'dash_fail')
    a.lw(9, 23, G['carry_from']); a.r(0x2A, 10, 8, 9); a.branch(5, 10, 0, 'done')
    a.move(4, 22); a.move(5, 19); a.lw(6, 23, G['carry_stop']); a.lw(7, 23, G['carry']); a.call(STEP)
    _inc(a, T['carried']); a.jump('done')
    # ---- 3: the strike. It landed when the game says the fighter's attack connected (in the action that was asked
    # for), or when the enemy lost health since it was asked for. A homing strike that misses: he dashes again.
    a.label('strike')
    a.li(8, 1); a.sw(8, 22, HOMING)
    a.lw(8, 23, S['act']); a.addiu(8, 8, 1); a.sw(8, 23, S['act'])
    a.lw(13, 23, G['landed_by']); a.i(12, 8, 13, 2); a.branch(4, 8, 0, 'by_health')
    a.lw(8, 22, ACTION); a.lw(9, 23, S['want']); a.branch(5, 8, 9, 'by_health')
    a.move(4, 22); a.li(5, CONNECTED); a.call(TEST_FLAG); a.branch(4, 2, 0, 'by_health')
    _inc(a, T['by_flag']); opt._hp(a, 19, 12, 'end_gone'); a.jump('landed')
    a.label('by_health'); opt._hp(a, 19, 12, 'end_gone')
    a.lw(13, 23, G['landed_by']); a.i(12, 8, 13, 1); a.branch(4, 8, 0, 'not_yet')
    a.lw(9, 23, S['victim_hp']); a.r(0x2A, 10, 12, 9); a.branch(4, 10, 0, 'not_yet')
    _inc(a, T['by_health']); a.jump('landed')
    a.label('not_yet'); a.sw(12, 23, S['victim_hp'])
    a.lw(8, 23, S['kind']); a.branch(5, 8, 0, 'strike_wait')
    a.lw(8, 23, G['strike_carry']); a.branch(4, 8, 0, 'strike_wait')
    a.move(4, 22); a.move(5, 19); a.lw(6, 23, G['carry_stop']); a.lw(7, 23, G['strike_carry']); a.call(STEP)
    a.label('strike_wait')
    a.lw(8, 23, S['act']); a.lw(9, 23, G['strike_timeout']); a.lw(10, 23, S['kind']); a.branch(4, 10, 0, 'strike_cmp')
    a.lw(9, 23, G['vanish_timeout'])
    a.label('strike_cmp'); a.r(0x2A, 10, 8, 9); a.branch(5, 10, 0, 'done')
    a.lw(8, 23, S['kind']); a.branch(5, 8, 0, 'gave_up')
    a.lw(8, 23, S['retry']); a.lw(9, 23, G['retries']); a.r(0x2A, 10, 8, 9); a.branch(4, 10, 0, 'gave_up')
    a.addiu(8, 8, 1); a.sw(8, 23, S['retry']); _inc(a, T['retried']); a.jump('approach')
    a.label('gave_up'); a.lw(8, 23, S['fin']); a.branch(4, 8, 0, 'end_blow')
    a.li(9, 1); a.branch(5, 8, 9, 'end_fin_missed')
    _inc(a, T['fin_skip']); a.jump('fin_next')                           # the set-up never landed: the spike anyway
    a.label('landed'); a.sw(12, 23, S['victim_hp'])
    a.lw(8, 23, S['fin']); a.branch(4, 8, 0, 'link_landed')
    a.li(9, 1); a.branch(5, 8, 9, 'fin_final')
    _inc(a, T['fin_set'])
    a.label('fin_next'); _swap_roles(a); a.li(8, 2); a.sw(8, 23, S['fin']); a.sw(0, 23, S['retry']); a.jump('approach')
    a.label('fin_final'); _inc(a, T['fin_landed'])
    a.li(8, 3); a.sw(8, 23, S['fin']); a.li(8, 5); a.sw(8, 23, S['state']); a.sw(0, 23, S['act'])
    a.li(8, opt.CONTROL); a.lw(9, 8, opt.C['fx']); a.branch(4, 9, 0, 'done')
    a.move(4, 19); a.move(5, 0); a.lw(6, 23, G['burst_scale']); a.lw(7, 23, G['burst_flags']); a.call(fx.BURST)
    a.jump('done')
    a.label('link_landed')
    a.lw(21, 23, S['links']); _inc_at(a, T['landed'], 21); a.addiu(21, 21, 1); a.sw(21, 23, S['links'])
    a.lw(8, 23, G['meter_mode']); a.li(9, 1); a.branch(5, 8, 9, 'no_gain')
    a.li(8, tag.CONTROL); a.lw(9, 8, tag.C['charge_ticks']); a.lw(10, 23, G['gain_q16']); a.r(0x18, 0, 9, 10)
    a.r(0x12, 11, 0, 0); a.r(2, 11, 0, 11, 16)
    opt._meter(a, 17, 13); a.lw(12, 13, tag.T['charge']); a.r(0x21, 12, 12, 11)
    a.r(0x2A, 10, 9, 12); a.branch(4, 10, 0, 'gain_ok'); a.move(12, 9)
    a.label('gain_ok'); a.sw(12, 13, tag.T['charge'])
    a.lw(8, 23, T['meter_added']); a.r(0x21, 8, 8, 11); a.sw(8, 23, T['meter_added'])
    a.label('no_gain')
    a.sw(18, 23, S['turn']); a.sw(17, 23, S['other'])
    a.li(8, 1); a.sw(8, 23, S['state']); a.sw(0, 23, S['act'])
    a.lw(8, 23, G['window']); a.sw(8, 23, S['ticks']); a.sw(8, 23, S['window'])
    a.lw(8, 23, G['cpu_delay']); a.sw(8, 23, S['cpu_wait']); a.jump('done')
    # ---- 5: after the spike: the enemy's crash into the ground (dust and the heavy landing), then the chain is over
    a.label('fin_crash'); a.lw(8, 23, S['act']); a.addiu(8, 8, 1); a.sw(8, 23, S['act'])
    a.lw(13, 19, ACTION)
    _bit(a, 'ground', 13, 11); a.branch(5, 11, 0, 'crashed')
    _bit(a, 'hurt', 13, 11); a.branch(4, 11, 0, 'end_finished')
    a.lw(8, 23, S['act']); a.lw(9, 23, G['fin_crash_ticks']); a.r(0x2A, 10, 8, 9); a.branch(5, 10, 0, 'done')
    a.jump('end_finished')
    a.label('crashed'); _inc(a, T['crash'])
    a.li(8, opt.CONTROL); a.lw(9, 8, opt.C['fx']); a.branch(4, 9, 0, 'end_finished')
    a.move(4, 19); a.move(5, 0); a.lw(6, 23, G['crash_scale']); a.lw(7, 23, G['crash_flags']); a.call(fx.CRASH)
    a.jump('end_finished')
    # ---- ends
    for reason, name in ((1, 'end_missed'), (2, 'end_escaped'), (3, 'end_landed'), (4, 'end_busy'), (5, 'end_blow'),
                         (6, 'end_fin_missed'), (7, 'end_finished'), (8, 'end_gone')):
        a.label(name); a.li(21, reason); a.jump('end')
    a.label('end'); a.sw(21, 23, S['reason'])
    a.r(0, 8, 0, 21, 2); a.r(0x21, 8, 8, 23); a.lw(9, 8, T['ends']); a.addiu(9, 9, 1); a.sw(9, 8, T['ends'])
    a.sw(0, 23, S['state']); a.sw(0, 23, S['fin']); a.sw(0, 23, S['early']); a.sw(0, 23, S['want'])
    a.lw(8, 23, G['cooldown']); a.sw(8, 23, S['cooldown'])
    a.label('done'); opt._ret(a)
    opt._epilogue(a)
    data = a.finish(); assert TICK+len(data) <= OPEN, hex(len(data)); return data


def open_code():
    """a0 launched fighter -> v0 1 when a chain opened. The opener: the nearest enemy of the launched fighter that
    targets it from one of the game's melee attacks. The partner: the opener's nearest living teammate within
    open_range that is free (a CPU standing, moving, guarding or charging; a human not being hit). A CPU partner
    always answers a human's launch; a CPU's launch by its AI level (chance_base + chance_per x level percent). With the meter
    rule 'chase_cost' the opener pays a quarter of a tag meter, or there is no chain."""
    import beam_struggle as fp
    a = Assembler(OPEN); tag.save(a); a.move(16, 4); a.li(23, CH)
    a.li(8, tag.CONTROL); a.lw(9, 8, tag.C['active']); a.branch(5, 9, 0, 'no')
    a.lw(9, 8, tag.C['approaching']); a.branch(5, 9, 0, 'no')
    opt._actor(a, 16, 19, 'no')
    a.li(8, tag.CONTROL); a.lw(30, 8, tag.C['count'])
    # the opener
    a.move(17, 0); a.addiu(18, 0, -1); fp.fconst(a, 10, 1.0e9)
    a.label('op'); a.branch(4, 17, 30, 'op_done'); a.branch(4, 17, 16, 'op_next')
    _other_team(a, 17, 16, 'op_next')
    opt._actor(a, 17, 20, 'op_next')
    a.r(0, 8, 0, 17, 2); a.li(9, core.TABLE); a.r(0x21, 8, 8, 9); a.lw(8, 8); a.branch(5, 8, 16, 'op_next')
    a.lw(8, 20, ACTION); a.addiu(8, 8, -MELEE_FIRST); a.i(11, 8, 8, MELEE_END-MELEE_FIRST); a.branch(4, 8, 0, 'op_next')
    opt._hp(a, 20, 12, 'op_next'); a.branch(6, 12, 0, 'op_next')
    _dist(a, 20, 19); fp.fop(a, 0x34, 0, 3, 10); a.branch(17, 8, 0, 'op_next'); fp.fop(a, 6, 10, 3); a.move(18, 17)
    a.label('op_next'); a.addiu(17, 17, 1); a.jump('op')
    a.label('op_done'); a.branch(1, 18, 1, 'has_opener'); _inc(a, T['no_opener']); a.jump('no')
    a.label('has_opener'); opt._actor(a, 18, 21, 'no')
    # the cost rule: the opener's tag meter must hold the price
    a.lw(8, 23, G['meter_mode']); a.li(9, 2); a.branch(5, 8, 9, 'can_pay')
    a.li(8, tag.CONTROL); a.lw(9, 8, tag.C['charge_ticks']); a.lw(10, 23, G['cost_q16']); a.r(0x18, 0, 9, 10)
    a.r(0x12, 11, 0, 0); a.r(2, 11, 0, 11, 16)
    opt._meter(a, 18, 13); a.lw(12, 13, tag.T['charge']); a.r(0x2A, 10, 12, 11); a.branch(4, 10, 0, 'can_pay')
    _inc(a, T['no_meter']); a.jump('no')
    a.label('can_pay')
    # the partner
    a.move(17, 0); a.addiu(22, 0, -1); a.i(49, 10, 23, G['open_range'])
    a.label('pa'); a.branch(4, 17, 30, 'pa_done'); a.branch(4, 17, 18, 'pa_next'); a.branch(4, 17, 16, 'pa_next')
    opt._same_team(a, 17, 18, 'pa_next')
    opt._actor(a, 17, 20, 'pa_next')
    opt._hp(a, 20, 12, 'pa_next'); a.branch(6, 12, 0, 'pa_next')
    a.lw(10, 20, ACTION); a.lw(8, 20, 0x1278); a.branch(4, 8, 0, 'pa_human')
    a.addiu(8, 10, -FREE_FIRST); a.i(11, 8, 8, FREE_END-FREE_FIRST); a.branch(4, 8, 0, 'pa_next'); a.jump('pa_range')
    a.label('pa_human'); a.i(11, 8, 10, HURT_FIRST); a.branch(4, 8, 0, 'pa_next')
    a.r(0, 8, 0, 17, 2); a.li(9, core.TABLE); a.r(0x21, 8, 8, 9); a.lw(8, 8); a.branch(5, 8, 16, 'pa_next')
    a.label('pa_range'); _dist(a, 20, 19); fp.fop(a, 0x34, 0, 3, 10); a.branch(17, 8, 0, 'pa_next')
    fp.fop(a, 6, 10, 3); a.move(22, 17)
    a.label('pa_next'); a.addiu(17, 17, 1); a.jump('pa')
    a.label('pa_done'); a.branch(1, 22, 1, 'has_partner'); _inc(a, T['no_partner']); a.jump('no')
    a.label('has_partner'); opt._actor(a, 22, 20, 'no')
    # a CPU answers a CPU's launch by its level
    a.lw(8, 20, 0x1278); a.branch(4, 8, 0, 'answer'); a.lw(8, 21, 0x1278); a.branch(4, 8, 0, 'answer')
    a.lw(8, 20, 0x994); a.li(9, 164); a.r(0x18, 0, 8, 9); a.r(0x12, 8, 0, 0); a.r(0x21, 8, 8, 20); a.lw(10, 8, 0x9A4+0x38)
    a.branch(1, 10, 1, 'lvl_pos'); a.move(10, 0)
    a.label('lvl_pos'); a.i(11, 11, 10, 100); a.branch(5, 11, 0, 'lvl_ok'); a.li(10, 99)
    a.label('lvl_ok'); a.lw(9, 23, G['chance_per']); a.r(0x18, 0, 10, 9); a.r(0x12, 13, 0, 0)
    a.lw(9, 23, G['chance_base']); a.r(0x21, 13, 13, 9)
    opt._rand(a, 12, 100); a.r(0x2A, 11, 12, 13); a.branch(5, 11, 0, 'answer')
    _inc(a, T['declined']); a.jump('no')
    a.label('answer')
    a.lw(8, 23, G['meter_mode']); a.li(9, 2); a.branch(5, 8, 9, 'paid')
    a.li(8, tag.CONTROL); a.lw(9, 8, tag.C['charge_ticks']); a.lw(10, 23, G['cost_q16']); a.r(0x18, 0, 9, 10)
    a.r(0x12, 11, 0, 0); a.r(2, 11, 0, 11, 16)
    opt._meter(a, 18, 13); a.lw(12, 13, tag.T['charge']); a.r(0x23, 12, 12, 11); a.sw(12, 13, tag.T['charge'])
    a.lw(8, 23, T['paid']); a.r(0x21, 8, 8, 11); a.sw(8, 23, T['paid'])
    a.label('paid')
    a.sw(16, 23, S['victim']); a.sw(18, 23, S['a']); a.sw(22, 23, S['b']); a.sw(22, 23, S['turn']); a.sw(18, 23, S['other'])
    for name in ('links', 'fin', 'early', 'early_req', 'retry', 'act', 'lost', 'kind', 'want', 'grounded'): a.sw(0, 23, S[name])
    opt._hp(a, 19, 12, 'no'); a.sw(12, 23, S['victim_hp'])
    a.lw(8, 23, G['window_first']); a.sw(8, 23, S['ticks']); a.sw(8, 23, S['window'])
    a.lw(8, 23, G['cpu_first_delay']); a.sw(8, 23, S['cpu_wait'])
    a.li(8, 1); a.sw(8, 23, S['state']); _inc(a, T['opened'])
    a.li(2, 1); a.jump('_ret')
    a.label('no'); a.move(2, 0)
    opt._epilogue(a)
    data = a.finish(); assert OPEN+len(data) <= STEP, hex(len(data)); return data


def step_code():
    """a0 fighter, a1 enemy, a2 stop distance, a3 speed (float bits): the fighter moves `speed` units along the
    straight line to the enemy, never nearer than `stop`, facing it (native root setter with a fresh sector, model
    refresh, root sync: beam_struggle.place_code's commit). Nothing when it is already inside `stop`."""
    import beam_struggle as fp
    a = Assembler(STEP); tag.save(a); a.move(16, 4); a.move(17, 5); fp.mtc1(a, 6, 16); fp.mtc1(a, 7, 17)
    actors.model(a, 16, 18, 'done')
    for f, off in ((4, 16), (5, 20), (18, 24)):
        a.i(49, 2, 16, off); a.i(49, 3, 17, off); fp.fop(a, 1, f, 2, 3)                    # fighter - enemy
    fp.fop(a, 2, 6, 4, 4); fp.fop(a, 2, 7, 5, 5); fp.fop(a, 0, 6, 6, 7); fp.fop(a, 2, 7, 18, 18); fp.fop(a, 0, 6, 6, 7)
    fp.fconst(a, 7, 1.0); fp.fop(a, 0x34, 0, 6, 7); a.branch(17, 8, 1, 'done')
    fp.fop(a, 4, 6, 6, 6)                                                                 # f6 distance
    fp.fop(a, 0x36, 0, 6, 16); a.branch(17, 8, 1, 'done')
    fp.fop(a, 1, 7, 6, 17); fp.fop(a, 0x34, 0, 7, 16); a.branch(17, 8, 0, 'far'); fp.fop(a, 6, 7, 16)
    a.label('far'); fp.fop(a, 3, 7, 7, 6)                                                 # f7 = new / old
    for f, off, slot in ((4, 16, 0x300), (5, 20, 0x304), (18, 24, 0x308)):
        fp.fop(a, 2, 8, f, 7); a.i(49, 9, 17, off); fp.fop(a, 0, 8, 8, 9); a.i(57, 8, 29, slot)
    a.li(8, 0x3F800000); a.sw(8, 29, 0x30C)
    a.i(49, 12, 29, 0x300); a.i(49, 13, 29, 0x308); a.i(49, 14, 17, 16); a.i(49, 15, 17, 24); a.call(FACING)
    a.i(57, 0, 16, 0xA4)                                                                  # attacks steer by the facing
    a.sw(0, 29, 0x310); a.i(57, 0, 29, 0x314); a.sw(0, 29, 0x318); a.li(8, 0x3F800000); a.sw(8, 29, 0x31C)
    a.addiu(4, 0, -1); a.addiu(5, 29, 0x300); a.call(SECTOR); a.move(7, 2)
    a.move(4, 16); a.addiu(5, 29, 0x300); a.addiu(6, 29, 0x310); a.call(SET_ROOT)
    for fn in MODEL_REFRESH: a.move(4, 18); a.call(fn)
    a.move(4, 18); a.move(5, 0); a.call(MODEL_SPHERES); a.move(4, 16); a.call(ROOT_SYNC)
    a.addiu(8, 16, 16); a.addiu(9, 16, 256)
    a.label('copy'); a.lw(10, 8); a.sw(10, 8, 240); a.addiu(8, 8, 4); a.branch(5, 8, 9, 'copy')
    a.lw(12, 18, 4000); a.lw(13, 18, 4004)
    full.pointer(a, 12, 32, 'done'); full.pointer(a, 13, 32, 'done')
    for off in range(0, 32, 4): a.lw(10, 12, off); a.sw(10, 13, off)
    a.label('done'); opt._ret(a)
    opt._epilogue(a)
    data = a.finish(); assert STEP+len(data) <= DRAW, hex(len(data)); return data


def half_widths(settings):
    """Half the drawn width of each prompt in pixels (the caption's letters are about 5.5 wide)."""
    data = strings(settings)
    return {index: round(data[index*STRING_STRIDE:(index+1)*STRING_STRIDE].index(b'\0')*2.75) for index in TEXTS}


def draw_code(settings=None):
    """a0 subject (physical), a1 x, a2 y, a3 nonzero for a CPU subject -> v0 1 when it drew the prompt: in the human's
    own view, where the tag messages go. His turn: 'CROSS: CHASE' (the finisher: 'TRIANGLE: TEAM FINISH') and the
    window's draining bar. While the other fighter chases: the same line with a full bar (he may press already).
    t0 at entry: the view being drawn (tag_options.draw_code's s1), for the second copy in the middle of the view."""
    import native_hud_style as style
    half = half_widths(settings)
    a = Assembler(DRAW); tag.save(a); a.move(16, 4); a.move(17, 5); a.move(18, 6)
    a.lw(30, 29, full.OFFSETS[8])                                       # the caller's t0 (the save uses t0 itself)
    a.branch(5, 7, 0, 'none')
    a.li(23, CH); a.lw(8, 23, G['magic']); a.li(9, MAGIC); a.branch(5, 8, 9, 'none')
    a.lw(19, 23, S['state']); a.branch(4, 19, 0, 'none')
    a.lw(20, 23, S['links']); a.lw(8, 23, S['turn']); a.branch(5, 8, 16, 'waiting')
    a.li(9, 1); a.branch(5, 19, 9, 'none')
    a.lw(21, 23, S['ticks']); a.lw(22, 23, S['window']); a.jump('kind')
    a.label('waiting'); a.lw(8, 23, S['other']); a.branch(5, 8, 16, 'none')
    a.lw(8, 23, S['fin']); a.branch(5, 8, 0, 'none')
    a.addiu(8, 19, -2); a.i(11, 8, 8, 2); a.branch(4, 8, 0, 'none')
    a.lw(8, 23, G['w_chase']); a.i(12, 8, 8, 2); a.branch(4, 8, 0, 'none')
    a.lw(8, 23, S['early']); a.li(9, 1); a.r(4, 9, 16, 9); a.r(0x24, 8, 8, 9); a.branch(5, 8, 0, 'none')
    a.addiu(20, 20, 1); a.lw(22, 23, G['window']); a.move(21, 22)
    a.label('kind'); a.lw(9, 23, G['links']); a.r(0x2A, 8, 20, 9)
    a.li(19, CSTR+S_CHASE*STRING_STRIDE); a.li(20, half[S_CHASE]); a.branch(5, 8, 0, 'text')
    a.li(19, CSTR+S_FINISH*STRING_STRIDE); a.li(20, half[S_FINISH])
    a.label('text'); a.li(16, opt.WHITE)
    a.li(8, tag.CONTROL); a.lw(8, 8, tag.C['clock']); a.lw(9, 23, G['flash']); a.r(0x24, 8, 8, 9)
    a.branch(4, 8, 0, 'colour'); a.li(16, opt.GOLD)
    a.label('colour')
    # Only one prompt is drawn at a time: the larger centered prompt when enabled (with a valid view), else the column line.
    a.lw(10, 23, G['center']); a.branch(4, 10, 0, 'corner')
    full.pointer(a, 30, 832, 'corner')
    a.lw(8, 30, 512); a.lw(9, 30, 516); a.r(0x21, 8, 8, 9); a.r(3, 17, 0, 8, 1)
    a.lw(8, 30, 520); a.lw(9, 30, 524); a.r(0x23, 9, 9, 8); a.lw(10, 23, G['center'])
    a.r(0x18, 0, 9, 10); a.r(0x12, 9, 0, 0); a.r(3, 9, 0, 9, 8); a.r(0x21, 18, 8, 9)
    # the native HUD font, larger, when that style is installed (the width from its own metrics: advance x units)
    a.lw(8, 23, G['center_units']); a.branch(4, 8, 0, 'small')
    a.li(8, style.CONTROL); a.lw(8, 8); a.li(9, style.MAGIC); a.branch(5, 8, 9, 'small')
    a.move(20, 0); a.move(8, 19)
    a.label('wide'); a.i(36, 9, 8, 0); a.branch(4, 9, 0, 'wide_done')
    a.i(12, 9, 9, 127); a.r(0, 9, 0, 9, 4); a.li(10, style.METRICS); a.r(0x21, 9, 9, 10); a.i(36, 9, 9, 9)
    a.r(0x21, 20, 20, 9); a.addiu(8, 8, 1); a.jump('wide')
    a.label('wide_done'); a.lw(13, 23, G['center_units']); a.r(0x18, 0, 20, 13); a.r(0x12, 20, 0, 0); a.r(3, 20, 0, 20, 1)
    for dx, colour in ((1, opt.BLACK), (0, None)):
        a.move(4, 19); a.addiu(5, 17, 1792+dx); a.r(0, 5, 0, 5, 4); a.r(0x23, 5, 5, 20)
        a.addiu(6, 18, Y_ORIGIN+dx); a.r(0, 6, 0, 6, 4)
        if colour is None: a.move(7, 16)
        else: a.li(7, colour)
        a.lw(8, 23, G['center_units']); a.call(style.NTEXT_SCALED)
    a.lw(13, 23, G['center_units']); a.li(9, screen_y(opt.LINE_STEP)*43); a.r(0x18, 0, 13, 9); a.r(0x12, 9, 0, 0)
    a.r(3, 9, 0, 9, 8)                                                   # the line step at this size (x units / 6)
    a.addiu(4, 17, -BAR_WIDTH//2); a.r(0x21, 5, 18, 9); a.addiu(5, 5, 1); a.move(6, 21); a.move(7, 22); a.call(opt.BAR)
    a.jump('drawn')
    a.label('small')
    a.move(4, 19); a.r(0x23, 5, 17, 20); a.move(6, 18); a.move(7, 16); a.call(opt.LINE)
    a.addiu(4, 17, -BAR_WIDTH//2); a.addiu(5, 18, screen_y(opt.LINE_STEP)+1); a.move(6, 21); a.move(7, 22); a.call(opt.BAR)
    a.jump('drawn')
    a.label('corner')
    a.move(4, 19); a.move(5, 17); a.move(6, 18); a.move(7, 16); a.call(opt.LINE)
    a.move(4, 17); a.addiu(5, 18, screen_y(opt.LINE_STEP)+1); a.move(6, 21); a.move(7, 22); a.call(opt.BAR)
    a.label('drawn'); a.li(2, 1); a.jump('_ret')
    a.label('none'); a.move(2, 0)
    opt._epilogue(a)
    data = a.finish(); assert DRAW+len(data) <= CHASE_END, hex(len(data)); return data
