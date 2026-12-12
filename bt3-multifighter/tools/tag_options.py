"""Tag attack options: a cost on top of the meter, a second input (Right) and the team chase (tag_chase.py).

Settings, all off by default (tag_team_rush_cost 'meter_only', tag_team_rush_second_input False,
tag_team_rush_chase False). With every one at its default nothing of this module is installed beyond the call retry
and the refusal line, and every tag program keeps its bytes (the builders take `opts=None`). Online, only the prompt layout is local to each window.

Guest reservation 0x06FA0000 .. 0x06FB0000 (CONTROL, per-fighter ROWS, text buffers, code, then the tables; the team
chase owns the tail from 0x06FAC000, see tag_chase.py). The tag director's programs reach it only through call
targets they are given when an option is on (see `hooks`):
- tag_team_rush.tick_code: the offer's victim check -> OFFER (cost refusal, the caller's choice), the accept loop's
  ELIGIBLE -> ACCEPT (a partner who cannot pay does not accept).
- tag_team_rush.input_code: CHORD (Charge Ki + Triangle + Right), MASK (what a taken chord consumes), INPUT (per
  frame: pads, message timers, CPU choices, refunds, the team chase).
- tag_rush_cpu.ready_code: ELIGIBLE -> CPU_ELIGIBLE (a CPU calls or accepts only when it can pay).
- tag_rush_approach.tick_code: START -> START_PAY (the extra cost is paid when the dash connects, by what each has).
- tag_rush_scene.start_code: the plan engine's SELECT -> SELECT (Left / Right pair attack, table-driven).
- tag_rush_hud.draw_code: DRAW (messages, prompts, offer lines) and PIPS (the cost pips beside the label).
"""
import struct

from prototype import Assembler
from native_map import A, ACTOR_HZ
from regional import Y_ORIGIN, screen_y
import fresh_team_combat as core
import battle_mode_policy as modes
import fusion_partner_lifecycle as full
import extra_throws as actors
import tag_team_rush as tag

COST_KEY, SECOND_KEY = 'tag_team_rush_cost', 'tag_team_rush_second_input'
CHASE_KEY, CHASE_LINKS_KEY, CHASE_METER_KEY = 'tag_team_rush_chase', 'tag_team_rush_chase_links', 'tag_team_rush_chase_meter'
CHASE_LARGE_HUD_KEY = 'tag_team_rush_chase_large_hud'
# Every setting of this module (the tag install's settings hash takes them from config_items only).
KEYS = (COST_KEY, SECOND_KEY, CHASE_KEY, CHASE_LINKS_KEY, CHASE_METER_KEY, CHASE_LARGE_HUD_KEY)
DEFAULTS = {COST_KEY: 'meter_only', SECOND_KEY: False}
# cost value -> (gauge field of the active member, units, gauge per unit, unit word)
COSTS = {'meter_only': None, 'plus_one_stock': (0x14, 1, 100000, 'stock'),
         'plus_two_stocks': (0x14, 2, 100000, 'stock'), 'plus_two_ki': (0x0C, 2, 20000, 'ki')}

BASE, END = 0x06FA0000, 0x06FB0000
CONTROL, ROWS, ROWS_END, TEXT = BASE, BASE+0x100, BASE+0x500, BASE+0x600
LINE_BUFFER = TEXT+0x100
ROW_STRIDE = 64
CODE = BASE+0x1000
CAN, PAY, OFFER, ACCEPT, CPU_ELIGIBLE, START_PAY = (CODE+0x0000, CODE+0x0100, CODE+0x0200, CODE+0x0A00, CODE+0x0E00,
                                                   CODE+0x1200)
SELECT, CHORD, MASK, VARIANT_OF, FIRST_READY, COPY = (CODE+0x1600, CODE+0x1800, CODE+0x1E00, CODE+0x1F00, CODE+0x2700,
                                                     CODE+0x2D00)
SIDE = CODE+0x1E80
# The call retry and the refusal line (installed whenever tag attacks are on, also with every option at its default).
NOTE_DRAW, NOTE_SET, NOTE_WHY, RETRY_ARM, RETRY_STEP, RETRY_END, NOTE_TICK = (
    CODE+0x7600, CODE+0x7C80, CODE+0x7D40, CODE+0x7D80, CODE+0x7DE0, CODE+0x7EC0, CODE+0x7F60)
LINE, BAR, INPUT, DRAW, PIPS = CODE+0x2E00, CODE+0x3200, CODE+0x3600, CODE+0x5400, CODE+0x6600
DATA = BASE+0x9000
PAIRS = DATA                     # count, rows (u16 dasher, partner, variant, flags: 1 swap, 0x8000 the Right side)
VARNAMES = DATA+0x1000          # 64 words: attack name of each variant enum (0 = TAG ATTACK), their texts after
STRINGS = DATA+0x1500           # every fixed string, 48 bytes each
NAMES = DATA+0x1800             # character id -> 24-byte display name
TABLES_END = BASE+0xC000        # the team chase (tag_chase.py) owns TABLES_END .. END
NAME_STRIDE, STRING_STRIDE = 24, 48
MAX_CHARACTERS = 256
MAGIC = 0x544F5031              # 'TOP1'
RIGHT_SIDE, SWAP = 0x8000, 1
ANY = 0xFFFF
RIGHT_INPUT = 0x20 | 0x20000    # d-pad Right or the left stick's dominant Right (native 122A38 alias)
TRIANGLE, CHARGE = 0x1000, 0x100
C = dict(magic=0, manager=4, count=8, field=12, units=16, amount=20, unit=24, second=28, msg_ticks=36,
         rng=44, pending=48, pend_init=52, pend_part=56, pend_paid0=60, pend_paid1=64,
         pend_cancelled=68, pend_completed=72, refunds=76, paid=80, refused=84, unit_word=88, line_limit=120, special=92,
         names=96, variants=100, fx=104, selects=108, cpu_right=112, generic=116)
R = dict(side=0, offer_side=4, offer_stamp=8, msg_ticks=12, msg_kind=16, msg_char=20, held=24, prev_held=28,
         prev_action=32, seq_attacker=36, seq_hp=40, pad=44, human=48, retry=52, why=56)
# Fixed strings (index -> English text, translated by localization.guest at build time).
# (slots 0 and 1 are spare: the strings keep the addresses they always had)
S_JOIN, S_CALLING, S_CALLS, S_LEFT, S_RIGHT, S_SEP, S_NEED_OWN, S_NEEDS, S_UNKNOWN, S_P = range(2, 12)
# A player's call that could not start ("2c"): message kinds 3..5 (1 / 2 are the cost refusals) and their strings.
K_BUSY, K_HIT, K_PARTNER = 3, 4, 5
S_BUSY, S_HIT, S_PARTNER = 12, 13, 14
NOTE_TEXTS = {S_BUSY: 'TARGET BUSY', S_HIT: 'YOU ARE BEING HIT', S_PARTNER: 'PARTNER NOT READY'}
NOTE_TICKS = round(1.5*ACTOR_HZ)                    # how long a refusal line shows
RETRY_TICKS = round(1.5*ACTOR_HZ)                   # how long a held chord keeps asking
LINE_LIMIT_NATIVE, LINE_LIMIT_CLASSIC = 40, 31     # characters the native font / the classic caption draw
WHITE, PALE, RED, GOLD, BLACK = 0x80FFFFFF, 0x80A0FFFF, 0x803848FF, 0x8050D8FF, 0x80000000
LINE_STEP = 12
import mod_settings as _settings
if _settings.ADAPTER == 'BT4':
    FULL_X, MSG_ROW = 111, 84
else:
    FULL_X, MSG_ROW = 123, 56
SPLIT_X, SPLIT_ROW = 8, 70
PAD = A(0x1DC2A0)


# ------------------------------------------------------------------------------------------------- settings
def options(settings):
    """The cost and second-input values (validated settings or a partial dict; missing keys take their
    defaults). The team chase reads its own three keys (tag_chase.options)."""
    settings = settings or {}
    out = {k: settings.get(k, DEFAULTS[k]) for k in DEFAULTS}
    if out[COST_KEY] not in COSTS: raise ValueError('Unknown tag attack cost')
    return out


def active(settings):
    """True when any option differs from today's behaviour (only then is anything installed)."""
    o = options(settings)
    import tag_chase
    return o[COST_KEY] != 'meter_only' or o[SECOND_KEY] is True or tag_chase.on(settings)


def config_items(settings):
    """Option values that belong in the tag install's settings hash: none at their defaults (the hash stays today's)."""
    import tag_chase
    o = options(settings)
    return {**{k: v for k, v in o.items() if v != DEFAULTS[k]}, **tag_chase.config_items(settings)}


def hooks(settings):
    """None (defaults: today's programs) or the call targets the tag programs take."""
    if not active(settings): return None
    o = options(settings)
    return dict(cost=COSTS[o[COST_KEY]] is not None, second=o[SECOND_KEY] is True,
                OFFER=OFFER, ACCEPT=ACCEPT, CPU_ELIGIBLE=CPU_ELIGIBLE, START_PAY=START_PAY, SELECT=SELECT, SIDE=SIDE,
                CHORD=CHORD, MASK=MASK, INPUT=INPUT, DRAW=DRAW, PIPS=PIPS)


# ------------------------------------------------------------------------------------------------- emit helpers
def _ret(a, v0=2, v1=None):
    """Return through the routine's one epilogue (_epilogue) with v0 (and v1)."""
    if v1 is not None: a.i(31, v1, 29, full.OFFSETS[3])
    if v0 != 2: a.move(2, v0)
    a.jump('_ret')


def _epilogue(a):
    a.label('_ret'); tag.restore(a, 2); a.jr()


def _actor(a, idx, out, fail):
    """out = the registered actor of physical idx (bounded by the tag count). t0, t1."""
    assert out not in (8, 9) and idx not in (8, 9)
    a.li(8, tag.CONTROL); a.lw(8, 8, tag.C['count']); a.r(0x2B, 9, idx, 8); a.branch(4, 9, 0, fail)
    a.li(8, core.POINTERS); a.r(0, 9, 0, idx, 2); a.r(0x21, 8, 8, 9); a.lw(out, 8)
    full.pointer(a, out, 0x1600, fail); a.lw(8, out); a.branch(5, 8, idx, fail)


def _gauge(a, actor, out, fail):
    """out = the active member's gauge row (health +0, ki +0x0C, blast +0x14). t0, t1."""
    assert out not in (8, 9, actor)
    a.lw(8, actor, 0x994); a.i(11, 9, 8, 5); a.branch(4, 9, 0, fail)
    a.r(0, 9, 0, 8, 7); a.r(0, out, 0, 8, 5); a.r(0x21, 9, 9, out); a.r(0, out, 0, 8, 2); a.r(0x21, 9, 9, out)
    a.r(0x21, out, 9, actor); a.addiu(out, out, 0x9E4)


def _meter(a, idx, out):
    """out = this fighter's tag meter row. t0."""
    a.r(0, out, 0, idx, 5); a.li(8, tag.METERS); a.r(0x21, out, out, 8)


def _row(a, idx, out):
    assert out != 8
    a.r(0, out, 0, idx, 6); a.li(8, ROWS); a.r(0x21, out, out, 8)


def _full(a, idx, fail, scratch=10):
    """Branch to fail unless fighter idx's tag meter is full. t0..t2 (scratch)."""
    a.r(0, 9, 0, idx, 5); a.li(8, tag.METERS); a.r(0x21, 8, 8, 9); a.lw(9, 8, tag.T['charge'])
    a.li(8, tag.CONTROL); a.lw(scratch, 8, tag.C['charge_ticks']); a.r(0x2B, 9, 9, scratch); a.branch(5, 9, 0, fail)


def _same_team(a, x, y, fail):
    """Branch to fail unless x and y are on one team (x == y counts). t0, t1."""
    if modes.emitted_squads() is not None: modes.emit_same_team(a, x, y, fail)
    else: a.r(0x26, 8, x, y); a.i(12, 8, 8, 1); a.branch(5, 8, 0, fail)


def _gate(a, fail):
    core.gate(a, fail)
    a.li(8, CONTROL); a.lw(9, 8); a.li(10, MAGIC); a.branch(5, 9, 10, fail)
    a.lw(9, 8, C['manager']); a.lw(10, 28, -22364); a.branch(5, 9, 10, fail)
    a.li(8, tag.CONTROL); a.lw(9, 8); a.li(10, tag.MAGIC); a.branch(5, 9, 10, fail)
    a.lw(9, 8, tag.C['manager']); a.lw(10, 28, -22364); a.branch(5, 9, 10, fail)


def _paused(a, label):
    """Branch to label while the battle is paused. t0."""
    a.li(8, A(0x333700)); a.lw(8, 8); a.branch(5, 8, 0, label)
    a.lw(8, 28, -22364); a.lw(8, 8, 628); a.branch(5, 8, 0, label)


def _character(a, actor, out, fail):
    assert out not in (8, 9, 10) and actor not in (8, 9, 10)
    actors.model(a, actor, out, fail); a.lw(out, out, 12)


# ------------------------------------------------------------------------------------------------- cost
def can_code():
    """a0 physical -> v0 1 when this fighter can pay the extra cost (or there is none). Leaf: t0..t3."""
    a = Assembler(CAN)
    a.li(8, CONTROL); a.lw(9, 8, C['field']); a.branch(4, 9, 0, 'yes')
    a.li(8, tag.CONTROL); a.lw(8, 8, tag.C['count']); a.r(0x2B, 9, 4, 8); a.branch(4, 9, 0, 'no')
    a.li(8, core.POINTERS); a.r(0, 9, 0, 4, 2); a.r(0x21, 8, 8, 9); a.lw(11, 8)
    full.pointer(a, 11, 0x1600, 'no')
    a.lw(8, 11, 0x994); a.i(11, 9, 8, 5); a.branch(4, 9, 0, 'no')
    a.r(0, 9, 0, 8, 7); a.r(0, 10, 0, 8, 5); a.r(0x21, 9, 9, 10); a.r(0, 10, 0, 8, 2); a.r(0x21, 9, 9, 10)
    a.r(0x21, 11, 11, 9)
    a.li(8, CONTROL); a.lw(9, 8, C['field']); a.r(0x21, 11, 11, 9); a.lw(10, 11, 0x9E4)
    a.lw(9, 8, C['amount']); a.r(0x2A, 10, 10, 9); a.branch(5, 10, 0, 'no')
    a.label('yes'); a.li(2, 1); a.jr()
    a.label('no'); a.move(2, 0); a.jr()
    data = a.finish(); assert CAN+len(data) <= PAY; return data


def pay_code():
    """a0 physical -> v0 what it paid: the extra cost, or all it has when short (rechecked at contact). t0..t4."""
    a = Assembler(PAY); a.move(2, 0)
    a.li(8, CONTROL); a.lw(9, 8, C['field']); a.branch(4, 9, 0, 'done')
    a.li(8, tag.CONTROL); a.lw(8, 8, tag.C['count']); a.r(0x2B, 9, 4, 8); a.branch(4, 9, 0, 'done')
    a.li(8, core.POINTERS); a.r(0, 9, 0, 4, 2); a.r(0x21, 8, 8, 9); a.lw(11, 8)
    full.pointer(a, 11, 0x1600, 'done')
    a.lw(8, 11, 0x994); a.i(11, 9, 8, 5); a.branch(4, 9, 0, 'done')
    a.r(0, 9, 0, 8, 7); a.r(0, 10, 0, 8, 5); a.r(0x21, 9, 9, 10); a.r(0, 10, 0, 8, 2); a.r(0x21, 9, 9, 10)
    a.r(0x21, 11, 11, 9); a.li(8, CONTROL); a.lw(9, 8, C['field']); a.r(0x21, 11, 11, 9); a.addiu(11, 11, 0x9E4)
    a.lw(10, 11); a.branch(6, 10, 0, 'done')
    a.lw(2, 8, C['amount']); a.r(0x2A, 12, 10, 2); a.branch(4, 12, 0, 'enough'); a.move(2, 10)
    a.label('enough'); a.r(0x23, 10, 10, 2); a.sw(10, 11)
    a.lw(9, 8, C['paid']); a.addiu(9, 9, 1); a.sw(9, 8, C['paid'])
    a.label('done'); a.jr()
    data = a.finish(); assert PAY+len(data) <= OFFER; return data


def _message(a, idx, kind, char_reg=None):
    """Row idx: show message `kind` (1 own cost, 2 teammate's cost) for MSG ticks. t0, t1."""
    _row(a, idx, 9); a.li(8, CONTROL); a.lw(8, 8, C['msg_ticks']); a.sw(8, 9, R['msg_ticks'])
    a.li(8, kind); a.sw(8, 9, R['msg_kind'])
    if char_reg is not None: a.sw(char_reg, 9, R['msg_char'])
    a.li(9, CONTROL); a.lw(8, 9, C['refused']); a.addiu(8, 8, 1); a.sw(8, 9, C['refused'])


def offer_code():
    """In place of the coordinator's VICTIM_ELIGIBLE where a human request publishes an offer (s4 = the caller).

    v0 0 refuses the offer: the caller cannot pay (red 'NEED ...'), or teammates have a full meter and none of them
    can pay ('<NAME> NEEDS ...'). Teammates without a full meter leave the offer waiting as today. With the second
    input on, the caller's chord side goes with the offer."""
    a = Assembler(OFFER); tag.save(a); a.move(16, 20)
    a.call(tag.VICTIM_ELIGIBLE); a.branch(4, 2, 0, 'refuse'); a.sw(2, 29, 0x2A0)
    a.li(8, CONTROL); a.lw(9, 8, C['field']); a.branch(4, 9, 0, 'paid_ok')
    a.move(4, 16); a.call(CAN); a.branch(5, 2, 0, 'own_ok')
    _message(a, 16, 1); a.jump('refuse')
    a.label('own_ok')
    a.move(17, 0); a.li(18, -1); a.move(19, 0)       # s1 index, s2 first ready teammate, s3 one of them can pay
    a.li(8, tag.CONTROL); a.lw(20, 8, tag.C['count'])
    a.label('mate'); a.branch(4, 17, 20, 'mates_done'); a.branch(4, 17, 16, 'mate_next')
    _same_team(a, 16, 17, 'mate_next')
    _actor(a, 17, 21, 'mate_next'); _gauge(a, 21, 22, 'mate_next'); a.lw(8, 22); a.branch(6, 8, 0, 'mate_next')
    _full(a, 17, 'mate_next')
    a.branch(1, 18, 1, 'have_first'); a.move(18, 17)
    a.label('have_first'); a.move(4, 17); a.call(CAN); a.branch(4, 2, 0, 'mate_next'); a.li(19, 1)
    a.label('mate_next'); a.addiu(17, 17, 1); a.jump('mate')
    a.label('mates_done'); a.branch(1, 18, 1, 'some_ready'); a.jump('paid_ok')
    a.label('some_ready'); a.branch(5, 19, 0, 'paid_ok')
    _actor(a, 18, 21, 'refuse'); _character(a, 21, 22, 'refuse'); _message(a, 16, 2, 22); a.jump('refuse')
    a.label('paid_ok')
    a.li(8, CONTROL); a.lw(9, 8, C['second']); a.branch(4, 9, 0, 'accepted')
    _row(a, 16, 9); a.lw(8, 9, R['side']); a.sw(8, 9, R['offer_side'])
    a.label('accepted'); a.lw(2, 29, 0x2A0); _ret(a)
    a.label('refuse'); a.move(2, 0); _ret(a)
    _epilogue(a)
    data = a.finish(); assert OFFER+len(data) <= ACCEPT; return data


def accept_code(base=ACCEPT, target=tag.ELIGIBLE):
    """In place of an ELIGIBLE call: the same answer (v0 actor, v1 target), but 0 when this fighter cannot pay."""
    a = Assembler(base); tag.save(a); a.move(16, 4)
    a.call(target); a.move(17, 2); a.move(18, 3); a.branch(4, 2, 0, 'done')
    a.move(4, 16); a.call(CAN); a.branch(5, 2, 0, 'done'); a.move(17, 0); a.move(18, 0)
    a.label('done'); a.move(2, 17); _ret(a, 2, 18)
    _epilogue(a)
    data = a.finish(); assert base+len(data) <= base+0x400; return data


def start_pay_code():
    """In place of the approach's START call: START, and when it admits the scene both fighters pay the extra cost
    (what each still has if it fell short during the offer). The payment is recorded so a cancelled scene refunds it."""
    a = Assembler(START_PAY); tag.save(a); a.move(16, 4); a.move(17, 5)
    a.call(tag.START); a.sw(2, 29, 0x2A0); a.branch(4, 2, 0, 'done')
    a.li(8, CONTROL); a.lw(9, 8, C['field']); a.branch(4, 9, 0, 'done')
    a.move(4, 16); a.call(PAY); a.move(18, 2); a.move(4, 17); a.call(PAY); a.move(19, 2)
    a.li(8, CONTROL); a.sw(16, 8, C['pend_init']); a.sw(17, 8, C['pend_part'])
    a.sw(18, 8, C['pend_paid0']); a.sw(19, 8, C['pend_paid1'])
    a.li(9, tag.CONTROL); a.lw(10, 9, tag.C['cancelled']); a.sw(10, 8, C['pend_cancelled'])
    a.lw(10, 9, tag.C['completed']); a.sw(10, 8, C['pend_completed']); a.li(9, 1); a.sw(9, 8, C['pending'])
    a.label('done'); a.lw(2, 29, 0x2A0); _ret(a)
    _epilogue(a)
    data = a.finish(); assert START_PAY+len(data) <= SELECT; return data


# ------------------------------------------------------------------------------------------------- second input
def _lookup(a, side, fail_label, done_label):
    """a0 dasher character, a1 partner character, `side` register 0/1 -> v0 = variant | swap << 8 | 1 << 16 of the
    first pair row of that side (else fall through to fail_label with v0 0). t0..t4."""
    a.move(2, 0); a.li(8, PAIRS); a.lw(9, 8); a.addiu(8, 8, 4); a.li(12, ANY)
    tagname = f'look{a.pc:x}'
    a.label(tagname); a.branch(4, 9, 0, fail_label)
    a.i(37, 10, 8, 0); a.branch(4, 10, 4, tagname+'_l'); a.branch(5, 10, 12, tagname+'_n')
    a.label(tagname+'_l'); a.i(37, 10, 8, 2); a.branch(4, 10, 5, tagname+'_p'); a.branch(5, 10, 12, tagname+'_n')
    a.label(tagname+'_p'); a.i(37, 11, 8, 6); a.r(2, 10, 0, 11, 15); a.branch(5, 10, side, tagname+'_n')
    a.i(37, 10, 8, 4); a.i(12, 11, 11, SWAP); a.r(0, 11, 0, 11, 8); a.r(0x25, 2, 10, 11)
    a.li(11, 0x10000); a.r(0x25, 2, 2, 11); a.jump(done_label)
    a.label(tagname+'_n'); a.addiu(8, 8, 8); a.addiu(9, 9, -1); a.jump(tagname)


def select_code():
    """In place of the plan engine's SELECT in START (a0 dasher character, a1 partner's; s0 the dasher; s4 the generic
    variant START derived from the ki rule): the first pair row of the side the caller chose. Left (0): today's
    signature pair or nothing (then today's rules: special pair, generic). Right (1): the pair's second attack, else
    the generic variant itself (never the Left signature). The Team Spirit Bomb switch is not read. Leaf: t0..t4, a2."""
    a = Assembler(SELECT)
    a.move(6, 0); a.li(8, tag.CONTROL); a.lw(8, 8, tag.C['count']); a.r(0x2B, 8, 16, 8); a.branch(4, 8, 0, 'sided')
    a.r(0, 8, 0, 16, 6); a.li(9, ROWS); a.r(0x21, 8, 8, 9); a.lw(6, 8, R['offer_side'])
    a.label('sided'); a.li(8, CONTROL); a.lw(9, 8, C['selects']); a.addiu(9, 9, 1); a.sw(9, 8, C['selects'])
    _lookup(a, 6, 'none', 'done')
    a.label('none'); a.branch(4, 6, 0, 'done')
    a.i(12, 2, 20, 0xFF); a.li(8, 0x10000); a.r(0x25, 2, 2, 8)
    a.label('done'); a.jr()
    data = a.finish(); assert SELECT+len(data) <= CHORD; return data


def chord_code():
    """a0 physical, a1 held buttons (Charge Ki + Triangle already held) -> v0 1 when Right takes the tag chord: the
    second input is on, Left is not held, Right is, this fighter's meter is full and a living teammate's meter is
    full. Records the side (Left 0 / Right 1) the chord asks for. Otherwise v0 0: today's Left handling, or the
    native super (Right falls through)."""
    a = Assembler(CHORD); tag.save(a); a.move(16, 4); a.move(17, 5)
    a.li(8, tag.CONTROL); a.lw(8, 8, tag.C['count']); a.r(0x2B, 9, 16, 8); a.branch(4, 9, 0, 'no')
    _row(a, 16, 18)
    a.li(9, tag.LEFT_INPUT); a.r(0x24, 9, 17, 9); a.branch(4, 9, 0, 'not_left'); a.sw(0, 18, R['side']); a.jump('no')
    a.label('not_left'); a.li(9, RIGHT_INPUT); a.r(0x24, 9, 17, 9); a.branch(4, 9, 0, 'no')
    _full(a, 16, 'no')
    a.move(19, 0); a.li(8, tag.CONTROL); a.lw(20, 8, tag.C['count'])
    a.label('mate'); a.branch(4, 19, 20, 'no'); a.branch(4, 19, 16, 'next')
    _same_team(a, 16, 19, 'next'); _actor(a, 19, 21, 'next'); _gauge(a, 21, 22, 'next')
    a.lw(8, 22); a.branch(6, 8, 0, 'next'); _full(a, 19, 'next')
    a.li(8, 1); a.sw(8, 18, R['side']); a.li(2, 1); _ret(a)
    a.label('next'); a.addiu(19, 19, 1); a.jump('mate')
    a.label('no'); a.move(2, 0); _ret(a)
    _epilogue(a)
    data = a.finish(); assert CHORD+len(data) <= MASK; return data


def mask_code():
    """a0 physical, a1 its pad record -> v0 = the pad bits a consumed tag chord keeps (complement of the consumed
    ones): Triangle and Left as today, or Triangle and Right for a Right chord (whose stick axes are neutralised).
    Leaf: t0, t1."""
    a = Assembler(MASK); a.li(2, ~tag.CONSUME_INPUT)
    a.li(8, tag.CONTROL); a.lw(8, 8, tag.C['count']); a.r(0x2B, 9, 4, 8); a.branch(4, 9, 0, 'done')
    a.r(0, 8, 0, 4, 6); a.li(9, ROWS); a.r(0x21, 8, 8, 9); a.lw(8, 8, R['side']); a.branch(4, 8, 0, 'done')
    a.li(2, ~(TRIANGLE | RIGHT_INPUT))
    a.lw(8, 5, 328); a.li(9, 0x20000); a.r(0x24, 8, 8, 9); a.branch(4, 8, 0, 'done')
    a.sw(0, 5, 304); a.sw(0, 5, 308)
    a.label('done'); a.jr()
    data = a.finish(); assert MASK+len(data) <= SIDE; return data


def side_code():
    """In START (s0 the dasher): v0 the side its offer asked for (1 Right). BT4's START reads it before its own pair
    plug-in rows (no plan pair table there). Leaf: t0, t1."""
    a = Assembler(SIDE); a.move(2, 0)
    a.li(8, tag.CONTROL); a.lw(8, 8, tag.C['count']); a.r(0x2B, 8, 16, 8); a.branch(4, 8, 0, 'done')
    a.r(0, 8, 0, 16, 6); a.li(9, ROWS); a.r(0x21, 8, 8, 9); a.lw(2, 8, R['offer_side'])
    a.label('done'); a.jr()
    data = a.finish(); assert SIDE+len(data) <= VARIANT_OF; return data


def variant_of_code():
    """a0 dasher physical, a1 partner physical, a2 side -> v0 the variant enum START would choose (pair row of that
    side, the special pair for Left, else the generic ki rule), or -1 when a fighter is unknown."""
    a = Assembler(VARIANT_OF); tag.save(a); a.move(16, 4); a.move(17, 5); a.move(18, 6)
    _actor(a, 16, 19, 'no'); _actor(a, 17, 20, 'no'); _character(a, 19, 21, 'no'); _character(a, 20, 22, 'no')
    a.move(4, 21); a.move(5, 22); _lookup(a, 18, 'no_pair', 'pair')
    a.label('pair'); a.i(12, 2, 2, 0xFF); _ret(a)
    a.label('no_pair'); a.branch(5, 18, 0, 'generic')
    a.li(8, CONTROL); a.lw(9, 8, C['special']); a.branch(1, 9, 1, 'has_special'); a.jump('generic')
    a.label('has_special')
    for x, y, tag_ in ((21, 22, 'sp1'), (22, 21, 'sp2')):
        a.branch(5, x, 0, tag_); a.li(8, 22); a.branch(5, y, 8, tag_); a.jump('special'); a.label(tag_)
    a.jump('generic')
    a.label('special'); a.li(8, CONTROL); a.lw(2, 8, C['special']); _ret(a)
    # Generic: the admission byte's ki bit of each character (tag CONTROL+0x3A0 table, +0x3A4 its size).
    a.label('generic'); a.move(23, 0)
    for reg, bit in ((21, 1), (22, 2)):
        a.li(8, tag.CONTROL+0x3A0); a.lw(9, 8); a.lw(10, 8, 4); a.r(0x2B, 11, reg, 10); a.branch(4, 11, 0, f'k{bit}')
        a.branch(4, 9, 0, f'k{bit}'); a.r(0x21, 9, 9, reg); a.i(36, 9, 9, 0); a.i(12, 9, 9, 2); a.branch(4, 9, 0, f'k{bit}')
        a.i(13, 23, 23, bit); a.label(f'k{bit}')
    # 11 -> two_ki 0, 00 -> two_melee 1, 01 (dasher ki) -> mixed_ki_lead 2, 10 -> mixed_ki_partner 3.
    a.li(2, 1); a.branch(4, 23, 0, 'gen_done'); a.move(2, 0); a.li(8, 3); a.branch(4, 23, 8, 'gen_done')
    a.addiu(2, 23, 1)
    a.label('gen_done'); _ret(a)
    a.label('no'); a.li(2, -1); _ret(a)
    _epilogue(a)
    data = a.finish(); assert VARIANT_OF+len(data) <= FIRST_READY; return data


def first_ready_code():
    """a0 physical -> v0 its first living teammate with a full meter, else its first living teammate, else -1."""
    a = Assembler(FIRST_READY); tag.save(a); a.move(16, 4); a.li(18, -1)
    for full_pass in (True, False):
        p = 'f' if full_pass else 'a'
        a.move(17, 0); a.li(8, tag.CONTROL); a.lw(20, 8, tag.C['count'])
        a.label(p+'mate'); a.branch(4, 17, 20, p+'done'); a.branch(4, 17, 16, p+'next')
        _same_team(a, 16, 17, p+'next'); _actor(a, 17, 21, p+'next'); _gauge(a, 21, 22, p+'next')
        a.lw(8, 22); a.branch(6, 8, 0, p+'next')
        if full_pass: _full(a, 17, p+'next')
        a.move(2, 17); _ret(a)
        a.label(p+'next'); a.addiu(17, 17, 1); a.jump(p+'mate')
        a.label(p+'done')
    a.move(2, 18); _ret(a)
    _epilogue(a)
    data = a.finish(); assert FIRST_READY+len(data) <= COPY; return data


def copy_code():
    """a0 destination, a1 NUL-terminated source -> v0 the destination's new NUL (at most 47 characters copied). Leaf."""
    a = Assembler(COPY); a.move(2, 4); a.li(9, 47)
    a.label('next'); a.i(36, 8, 5, 0); a.i(40, 8, 2, 0); a.branch(4, 8, 0, 'done'); a.branch(4, 9, 0, 'cut')
    a.addiu(2, 2, 1); a.addiu(5, 5, 1); a.addiu(9, 9, -1); a.jump('next')
    a.label('cut'); a.i(40, 0, 2, 0)
    a.label('done'); a.jr()
    data = a.finish(); assert COPY+len(data) <= LINE; return data


# ------------------------------------------------------------------------------------------------- drawing
def line_code():
    """a0 text, a1 x, a2 y (logical pixels of the view's frame), a3 ABGR: a shadowed line in the tag caption's own
    renderer at 75% (tag_rush_hud.CAPTION; the native font when the native HUD style re-points it)."""
    import tag_rush_hud as hud
    a = Assembler(LINE); tag.save(a); a.move(16, 4); a.move(17, 5); a.move(18, 6); a.move(19, 7)
    # At most C line_limit characters (what the renderer draws: 40 native font, 31 classic caption), copied.
    a.li(8, CONTROL); a.lw(9, 8, C['line_limit']); a.li(10, LINE_BUFFER)
    a.label('copy'); a.branch(6, 9, 0, 'copied'); a.i(36, 11, 16, 0); a.i(40, 11, 10, 0); a.branch(4, 11, 0, 'copied')
    a.addiu(16, 16, 1); a.addiu(10, 10, 1); a.addiu(9, 9, -1); a.jump('copy')
    a.label('copied'); a.i(40, 0, 10, 0); a.li(16, LINE_BUFFER)
    for dx, color in ((1, BLACK), (0, None)):
        a.move(4, 16); a.addiu(5, 17, 1792+dx); a.r(0, 5, 0, 5, 4); a.addiu(6, 18, Y_ORIGIN+dx); a.r(0, 6, 0, 6, 4)
        if color is None: a.move(7, 19)
        else: a.li(7, color)
        a.li(8, 6); a.call(hud.CAPTION)
    _ret(a)
    _epilogue(a)
    data = a.finish(); assert LINE+len(data) <= BAR; return data


def bar_code(width=64):
    """a0 x, a1 y, a2 remaining, a3 total: a 3-pixel gold bar `width` wide draining with remaining / total."""
    import guest_healthbars as bars
    a = Assembler(BAR); tag.save(a); a.move(16, 4); a.move(17, 5); a.move(18, 6); a.move(19, 7)
    a.branch(6, 19, 0, 'done'); a.branch(1, 18, 1, 'pos'); a.move(18, 0)
    a.label('pos'); a.r(0x2A, 8, 19, 18); a.branch(4, 8, 0, 'clamped'); a.move(18, 19)
    a.label('clamped'); a.li(8, width); a.r(0x18, 0, 18, 8); a.r(0x12, 20, 0, 0); a.r(0x1A, 0, 20, 19); a.r(0x12, 20, 0, 0)
    for x0, y0, w, h, color in ((-1, -1, width+2, 5, BLACK), (0, 0, width, 3, 0x80403020), (0, 0, None, 3, GOLD)):
        if w is None: a.branch(4, 20, 0, 'done')
        a.addiu(4, 16, 1792+x0); a.r(0, 4, 0, 4, 4); a.addiu(5, 17, Y_ORIGIN+y0); a.r(0, 5, 0, 5, 4)
        if w is None: a.r(0x21, 6, 16, 20); a.addiu(6, 6, 1792)
        else: a.addiu(6, 16, 1792+x0+w)
        a.r(0, 6, 0, 6, 4); a.addiu(7, 17, Y_ORIGIN+y0+h); a.r(0, 7, 0, 7, 4); a.li(8, color); a.call(bars.RECT)
    a.label('done'); _ret(a)
    _epilogue(a)
    data = a.finish(); assert BAR+len(data) <= INPUT; return data


def _string(a, index, out):
    a.li(out, STRINGS+index*STRING_STRIDE)


def _name(a, char_reg, out):
    """out = the display name of character char_reg (UNKNOWN past the table). t0."""
    tagname = f'nm{a.pc:x}'
    a.li(8, CONTROL); a.lw(8, 8, C['names']); a.r(0x2B, 8, char_reg, 8); a.branch(5, 8, 0, tagname)
    _string(a, S_UNKNOWN, out); a.jump(tagname+'_d')
    a.label(tagname); a.li(8, NAME_STRIDE); a.r(0x18, 0, char_reg, 8); a.r(0x12, out, 0, 0)
    a.li(8, NAMES); a.r(0x21, out, out, 8)
    a.label(tagname+'_d')


def _attack(a, variant_reg, out):
    """out = the attack name of a variant enum. t0."""
    tagname = f'at{a.pc:x}'
    a.li(8, CONTROL); a.lw(8, 8, C['variants']); a.r(0x2B, 8, variant_reg, 8); a.branch(4, 8, 0, tagname)
    a.r(0, 8, 0, variant_reg, 2); a.li(out, VARNAMES); a.r(0x21, out, out, 8); a.lw(out, out)
    a.branch(5, out, 0, tagname+'_d')
    a.label(tagname); _string(a, S_UNKNOWN, out)
    a.label(tagname+'_d')


def draw_code(base=DRAW, notes_only=False, chase=False):
    """Per drawn view, from the tag meter's draw entry: the messages of the view's own fighter (its subject), in the
    mod's message column (one view: under the tag meter; split views: 8 px from the left edge, row 70):
    team chase prompt (chase: tag_chase.DRAW) > red refusal > (second input) own offer > a teammate's offer > the
    Left / Right hint."""
    import tag_rush_hud as thud
    import viewport_hud as hud
    import fresh_team_camera as camera
    a = Assembler(base); tag.save(a)
    _gate(a, 'done')
    a.lw(17, 28, -22176); full.pointer(a, 17, 832, 'done')
    a.move(23, 0)                                                       # s7 split slot (0 = one full view)
    # A network window always uses its full-screen left panel. Resolve the same subject as the status HUD.
    import tag_rush_bootstrap as boot
    a.li(19, camera.SUCCESSOR_CONTROL+8)
    a.lw(18, 19); boot.emit_viewer(a, 18)
    a.li(8, boot.ONLINE); a.lw(8, 8); a.li(9, boot.ONLINE_MAGIC); a.branch(4, 8, 9, 'local_panel')
    a.li(8, hud.CONTROL); a.lw(9, 8); a.li(10, hud.MAGIC); a.branch(5, 9, 10, 'subject')
    a.call(hud.ACTIVE); a.branch(4, 2, 0, 'subject')
    a.li(20, hud.VIEWS); a.move(21, 0)
    a.label('view')
    for off, desc in ((512, 4), (516, 8), (520, 12), (524, 16)):
        a.lw(8, 17, off); a.lw(9, 20, desc); a.branch(5, 8, 9, 'next_view')
    a.addiu(23, 21, 1); a.lw(19, 20, 20); a.jump('subject')
    a.label('next_view'); a.addiu(20, 20, hud.VIEW_STRIDE); a.addiu(21, 21, 1)
    a.li(8, hud.MAX_VIEWS); a.branch(5, 21, 8, 'view'); a.jump('done')
    a.label('subject'); a.lw(18, 19)
    a.label('local_panel'); _actor(a, 18, 22, 'done')
    # s5 x, s3 y of the first line.
    a.branch(5, 23, 0, 'split_xy')
    a.lw(19, 17, 520); a.addiu(19, 19, screen_y(MSG_ROW))
    a.lw(21, 17, 512); a.addiu(21, 21, FULL_X)
    a.li(8, boot.ONLINE); a.lw(8, 8); a.li(9, boot.ONLINE_MAGIC); a.branch(4, 8, 9, 'xy')
    a.i(12, 8, 18, 1); a.branch(4, 8, 0, 'xy')
    a.lw(21, 17, 516); a.addiu(21, 21, -FULL_X-200); a.jump('xy')
    a.label('split_xy'); a.lw(19, 17, 520); a.addiu(19, 19, screen_y(SPLIT_ROW)); a.lw(21, 17, 512); a.addiu(21, 21, SPLIT_X)
    a.label('xy'); a.lw(20, 22, 0x1278)                                # s4 nonzero: a CPU subject
    # 1. The team chase's prompt (its own routine draws it and answers 1).
    if notes_only: a.jump('messages')
    elif chase:
        import tag_chase
        a.move(4, 18); a.move(5, 21); a.move(6, 19); a.move(7, 20); a.move(8, 17); a.call(tag_chase.DRAW)
        a.branch(5, 2, 0, 'done')
    # 2. A refused call: the player's call that could not start (2c: target busy / being hit / partner not ready),
    # then the cost refusals.
    a.label('messages'); _row(a, 18, 16); a.lw(8, 16, R['msg_ticks']); a.branch(6, 8, 0, 'offers')
    a.lw(8, 16, R['msg_kind'])
    for kind, sid in ((K_BUSY, S_BUSY), (K_HIT, S_HIT), (K_PARTNER, S_PARTNER)):
        a.li(9, kind); a.branch(5, 8, 9, f'kind{kind}'); _string(a, sid, 4); a.jump('red'); a.label(f'kind{kind}')
    if notes_only:
        a.jump('done')
    else:
        a.li(9, 2); a.branch(4, 8, 9, 'mate_short')
        _string(a, S_NEED_OWN, 4); a.jump('red')
        a.label('mate_short'); a.li(4, TEXT); a.lw(9, 16, R['msg_char']); _name(a, 9, 5); a.call(COPY)
        a.move(4, 2); _string(a, S_NEEDS, 5); a.call(COPY); a.li(4, TEXT)
    a.label('red'); a.move(5, 21); a.move(6, 19); a.li(7, RED); a.call(LINE); a.jump('done')
    # 3. Second input: offers and the hint.
    a.label('offers')
    if notes_only:
        a.label('done'); _ret(a)
        _epilogue(a)
        data = a.finish(); assert base+len(data) <= NOTE_SET, hex(len(data)); return data
    a.li(8, CONTROL); a.lw(8, 8, C['second']); a.branch(4, 8, 0, 'done')
    a.li(8, tag.CONTROL); a.lw(9, 8, tag.C['active']); a.branch(5, 9, 0, 'done')
    a.lw(9, 8, tag.C['approaching']); a.branch(5, 9, 0, 'done')
    _meter(a, 18, 16); a.lw(8, 16, tag.T['inviter']); a.branch(5, 8, 18, 'mates')
    a.li(8, tag.CONTROL); a.lw(9, 8, tag.C['clock']); a.lw(10, 16, tag.T['expiry']); a.r(0x2B, 11, 9, 10)
    a.branch(4, 11, 0, 'mates')
    # Own offer: "CALLING <PARTNER>: <ATTACK>" and the offer's bar.
    a.move(4, 18); a.call(FIRST_READY); a.branch(1, 2, 0, 'done'); a.move(16, 2)
    a.move(4, 18); a.move(5, 16); _row(a, 18, 9); a.lw(6, 9, R['offer_side']); a.call(VARIANT_OF); a.sw(2, 29, 0x2A0)
    a.li(4, TEXT); _string(a, S_CALLING, 5); a.call(COPY); a.move(20, 2)
    _actor(a, 16, 12, 'done'); _character(a, 12, 13, 'done'); _name(a, 13, 5); a.move(4, 20); a.call(COPY)
    a.move(4, 2); _string(a, S_SEP, 5); a.call(COPY)
    a.li(4, TEXT); a.move(5, 21); a.move(6, 19); a.li(7, PALE); a.call(LINE)
    a.lw(9, 29, 0x2A0); _attack(a, 9, 4); a.move(5, 21); a.addiu(6, 19, screen_y(LINE_STEP)); a.li(7, WHITE); a.call(LINE)
    _meter(a, 18, 16); a.addiu(23, 19, 2*screen_y(LINE_STEP)+1); a.jump('offer_bar')
    # A teammate's offer (human subject): "P<n> CALLS: <ATTACK>" / "CHARGE KI + TRIANGLE + LEFT/RIGHT: JOIN".
    a.label('mates'); a.branch(5, 20, 0, 'done'); a.move(16, 0)
    a.label('mate'); a.li(8, tag.CONTROL); a.lw(8, 8, tag.C['count']); a.branch(4, 16, 8, 'hint')
    a.branch(4, 16, 18, 'mate_next'); _same_team(a, 16, 18, 'mate_next')
    _meter(a, 16, 9); a.lw(8, 9, tag.T['inviter']); a.branch(5, 8, 16, 'mate_next')
    a.li(8, tag.CONTROL); a.lw(10, 8, tag.C['clock']); a.lw(11, 9, tag.T['expiry']); a.r(0x2B, 11, 10, 11)
    a.branch(5, 11, 0, 'called')
    a.label('mate_next'); a.addiu(16, 16, 1); a.jump('mate')
    a.label('called')
    a.move(4, 16); a.move(5, 18); _row(a, 16, 9); a.lw(6, 9, R['offer_side']); a.call(VARIANT_OF); a.sw(2, 29, 0x2A0)
    _actor(a, 16, 22, 'done'); a.lw(8, 22, 0x1278); a.branch(5, 8, 0, 'cpu_caller')
    # Online seats include up to ten players. Use the fighter's name there, as for a CPU.
    a.li(8, boot.ONLINE); a.lw(8, 8); a.li(9, boot.ONLINE_MAGIC); a.branch(4, 8, 9, 'cpu_caller')
    # Player number: 1 + the humans before this physical slot.
    a.move(9, 0); a.li(10, 1)
    a.label('count'); a.branch(4, 9, 16, 'counted')
    a.li(8, core.POINTERS); a.r(0, 11, 0, 9, 2); a.r(0x21, 8, 8, 11); a.lw(11, 8); a.branch(4, 11, 0, 'count_next')
    a.lw(11, 11, 0x1278); a.branch(5, 11, 0, 'count_next'); a.addiu(10, 10, 1)
    a.label('count_next'); a.addiu(9, 9, 1); a.jump('count')
    a.label('counted'); a.li(4, TEXT); _string(a, S_P, 5); a.call(COPY); a.addiu(10, 10, 0x30); a.i(40, 10, 2, 0)
    a.i(40, 0, 2, 1); a.addiu(4, 2, 1); a.jump('caller_named')
    a.label('cpu_caller'); _character(a, 22, 13, 'done'); _name(a, 13, 5); a.li(4, TEXT); a.call(COPY); a.move(4, 2)
    a.label('caller_named'); _string(a, S_CALLS, 5); a.call(COPY)
    a.li(4, TEXT); a.move(5, 21); a.move(6, 19); a.li(7, PALE); a.call(LINE)
    a.lw(9, 29, 0x2A0); _attack(a, 9, 4); a.move(5, 21); a.addiu(6, 19, screen_y(LINE_STEP)); a.li(7, WHITE); a.call(LINE)
    _string(a, S_JOIN, 4); a.move(5, 21); a.addiu(6, 19, 2*screen_y(LINE_STEP)); a.li(7, PALE); a.call(LINE)
    _meter(a, 16, 16); a.addiu(23, 19, 3*screen_y(LINE_STEP)+1)
    a.label('offer_bar')
    a.li(8, tag.CONTROL); a.lw(9, 8, tag.C['clock']); a.lw(6, 16, tag.T['expiry']); a.r(0x23, 6, 6, 9)
    a.move(4, 21); a.move(5, 23); a.li(7, tag.REQUEST_SECONDS*ACTOR_HZ); a.call(BAR); a.jump('done')
    # The hint: Charge Ki held (Triangle not), meter full, a teammate: what Left and Right call.
    a.label('hint'); _row(a, 18, 16); a.lw(8, 16, R['held']); a.i(12, 9, 8, CHARGE); a.branch(4, 9, 0, 'done')
    a.i(12, 9, 8, TRIANGLE); a.branch(5, 9, 0, 'done')
    _full(a, 18, 'done')
    a.move(4, 18); a.call(FIRST_READY); a.branch(1, 2, 0, 'done'); a.move(16, 2)
    for side, sid, dy in ((0, S_LEFT, 0), (1, S_RIGHT, screen_y(LINE_STEP))):
        a.move(4, 18); a.move(5, 16); a.li(6, side); a.call(VARIANT_OF); a.sw(2, 29, 0x2A0)
        a.li(4, TEXT); _string(a, sid, 5); a.call(COPY); a.move(20, 2)
        a.lw(9, 29, 0x2A0); _attack(a, 9, 5); a.move(4, 20); a.call(COPY)
        a.li(4, TEXT); a.move(5, 21); a.addiu(6, 19, dy); a.li(7, PALE); a.call(LINE)
    a.label('done'); _ret(a)
    _epilogue(a)
    data = a.finish(); assert base+len(data) <= PIPS, hex(len(data)); return data


NAVY, CREAM, TEAL, TEAL_LIGHT, KI_YELLOW, KI_LIGHT = 0x80281E14, 0x80B2ECFA, 0x80BEAA1E, 0x80F0EB96, 0x8030E0FF, 0x80A0FFFF
DIM_RIM, DIM_CORE, DIM_LIGHT = 0x80706C68, 0x80585450, 0x80807C78


def pip_shape(kind, size):
    """Rectangles (x0, y0, x1, y1, lit colour, dimmed colour) of one pip `size` px tall, drawn in order.
    stock: a round badge (navy edge, cream rim, teal core, a light spot); ki: a slanted ki bar (three steps)."""
    s = size
    if kind == 'ki':
        w, third = max(4, s*5//12), s//3
        out = []
        for k, (y0, y1) in enumerate(((0, third), (third, 2*third), (2*third, s))):
            x = 2-k
            out.append((x-1, y0-1 if k == 0 else y0, x+w+1, y1+1 if k == 2 else y1, NAVY, NAVY))
        for k, (y0, y1) in enumerate(((0, third), (third, 2*third), (2*third, s))):
            x = 2-k
            out.append((x, y0, x+w, y1, KI_YELLOW, DIM_CORE))
        out.append((2, 0, 2+w, 1, KI_LIGHT, DIM_LIGHT))
        return out
    c = max(1, s//6)
    return [(c, 0, s-c, s, NAVY, NAVY), (0, c, s, s-c, NAVY, NAVY),
            (c+1, 1, s-c-1, s-1, CREAM, DIM_RIM), (1, c+1, s-1, s-c-1, CREAM, DIM_RIM),
            (c+1, c+1, s-c-1, s-c-1, TEAL, DIM_CORE), (c+2, c+2, c+2+max(2, s//4), c+2+max(1, s//6), TEAL_LIGHT, DIM_LIGHT)]


PIP_BIG, PIP_SMALL = 12, 9          # full view / a split panel's smaller label (label units below 6)


def pips_code(kind='stock'):
    """From the tag meter's draw, right after its label (s5 meter x, s3 label y, s2 the subject; a0 its stack with
    METER_W and UNITS): one pip per unit of the extra cost right of the meter, lit while the subject has it, dimmed
    if not. 12 px tall beside a full-size label, 9 px beside a split panel's smaller one."""
    import guest_healthbars as bars
    import tag_rush_hud as thud
    a = Assembler(PIPS); tag.save(a); a.move(16, 4)
    a.li(8, CONTROL); a.lw(9, 8); a.li(10, MAGIC); a.branch(5, 9, 10, 'done'); a.lw(9, 8, C['field']); a.branch(4, 9, 0, 'done')
    a.move(20, 18); _actor(a, 20, 22, 'done'); _gauge(a, 22, 23, 'done')
    a.li(8, CONTROL); a.lw(9, 8, C['field']); a.r(0x21, 9, 9, 23); a.lw(23, 9)       # s7 what the subject has
    a.lw(17, 16, thud.METER_W); a.r(0x21, 17, 17, 21); a.addiu(17, 17, 4)           # s1 first pip x
    a.lw(9, 16, thud.UNITS); a.sw(9, 29, 0x2A4)
    a.move(20, 0)
    a.label('pip'); a.li(8, CONTROL); a.lw(9, 8, C['units']); a.branch(4, 20, 9, 'done')
    # Lit when the subject holds at least (pip + 1) units.
    a.lw(9, 8, C['unit']); a.addiu(10, 20, 1); a.r(0x18, 0, 9, 10); a.r(0x12, 10, 0, 0); a.r(0x2A, 10, 23, 10)
    a.sw(10, 29, 0x2A0)
    a.lw(9, 29, 0x2A4); a.i(10, 9, 9, 6); a.branch(5, 9, 0, 'small')
    for size, tagname in ((PIP_BIG, 'big'), (PIP_SMALL, 'small')):
        a.label(tagname)
        top = -(size-7)//2 - 1
        for n, (x0, y0, x1, y1, lit, dim) in enumerate(pip_shape(kind, size)):
            a.addiu(4, 17, 1792+x0); a.r(0, 4, 0, 4, 4); a.addiu(5, 19, Y_ORIGIN+top+y0); a.r(0, 5, 0, 5, 4)
            a.addiu(6, 17, 1792+x1); a.r(0, 6, 0, 6, 4); a.addiu(7, 19, Y_ORIGIN+top+y1); a.r(0, 7, 0, 7, 4)
            a.lw(9, 29, 0x2A0); a.li(8, lit)
            if lit != dim: a.branch(4, 9, 0, f'{tagname}{n}'); a.li(8, dim); a.label(f'{tagname}{n}')
            a.call(bars.RECT)
        step = size+3 if kind == 'stock' else size//2+5
        a.addiu(17, 17, step); a.addiu(20, 20, 1); a.jump('pip')
    a.label('done'); _ret(a)
    _epilogue(a)
    data = a.finish(); assert PIPS+len(data) <= NOTE_DRAW, hex(len(data)); return data


# ------------------------------------------------------------------------------------------------- per frame
def _rand(a, out, modulo):
    """out = a pseudo-random number 0..modulo-1 (CONTROL rng, an LCG). t0, t1."""
    assert out not in (8, 9)
    a.li(8, CONTROL); a.lw(9, 8, C['rng']); a.li(out, 1103515245); a.r(0x18, 0, 9, out); a.r(0x12, 9, 0, 0)
    a.addiu(9, 9, 12345); a.sw(9, 8, C['rng']); a.r(2, 9, 0, 9, 16); a.li(8, modulo); a.r(0x1B, 0, 9, 8); a.r(0x10, out, 0, 0)


def input_code(chase=False):
    """Frame start (end of the coordinator's input pass): pad snapshots, message timers, the choice of a CPU caller,
    refunds of a cancelled scene's extra cost, then the team chase (chase: tag_chase.TICK)."""
    import coop_controller
    a = Assembler(INPUT); tag.save(a)
    _gate(a, 'done')
    a.li(8, tag.CONTROL); a.lw(9, 8, tag.C['clock']); a.li(10, CONTROL); a.lw(11, 10, C['rng']); a.r(0x21, 11, 11, 9)
    a.sw(11, 10, C['rng'])
    a.move(16, 0); a.li(8, tag.CONTROL); a.lw(17, 8, tag.C['count'])
    a.label('row'); a.branch(4, 16, 17, 'rows_done'); _row(a, 16, 18)
    a.lw(8, 18, R['held']); a.sw(8, 18, R['prev_held']); a.sw(0, 18, R['held']); a.sw(0, 18, R['pad'])
    a.sw(0, 18, R['human'])
    _actor(a, 16, 19, 'row_next'); a.lw(8, 19, 0x1278); a.branch(5, 8, 0, 'cpu_row')
    a.li(8, 1); a.sw(8, 18, R['human'])
    a.move(4, 19); a.call(PAD); a.branch(4, 2, 0, 'timers'); a.li(8, coop_controller.MERGED); a.branch(4, 2, 8, 'timers')
    a.sw(2, 18, R['pad']); a.lw(8, 2, 328); a.sw(8, 18, R['held']); a.jump('timers')
    # A CPU's new offer: Left or Right at random (Left when both name the same attack).
    a.label('cpu_row'); a.li(8, CONTROL); a.lw(8, 8, C['second']); a.branch(4, 8, 0, 'timers')
    _meter(a, 16, 20); a.lw(8, 20, tag.T['inviter']); a.branch(5, 8, 16, 'timers')
    a.lw(8, 20, tag.T['expiry']); a.lw(9, 18, R['offer_stamp']); a.branch(4, 8, 9, 'timers'); a.sw(8, 18, R['offer_stamp'])
    a.sw(0, 18, R['offer_side'])
    a.move(4, 16); a.call(FIRST_READY); a.branch(1, 2, 0, 'timers'); a.move(21, 2)
    a.move(4, 16); a.move(5, 21); a.li(6, 0); a.call(VARIANT_OF); a.move(22, 2)
    a.move(4, 16); a.move(5, 21); a.li(6, 1); a.call(VARIANT_OF)
    _attack(a, 22, 22); _attack(a, 2, 23); a.branch(4, 22, 23, 'timers')
    _rand(a, 12, 2); a.sw(12, 18, R['offer_side'])
    a.li(8, CONTROL); a.lw(10, 8, C['cpu_right']); a.r(0x21, 10, 10, 12); a.sw(10, 8, C['cpu_right'])
    a.label('timers'); _paused(a, 'row_next')
    a.lw(8, 18, R['msg_ticks']); a.branch(6, 8, 0, 'row_next'); a.addiu(8, 8, -1); a.sw(8, 18, R['msg_ticks'])
    a.label('row_next'); a.addiu(16, 16, 1); a.jump('row')
    a.label('rows_done')
    # Refund: the scene the extra cost was paid for was cancelled (the director refunds the meters the same way).
    a.li(16, CONTROL); a.lw(8, 16, C['pending']); a.branch(4, 8, 0, 'refunded')
    a.li(9, tag.CONTROL); a.lw(10, 9, tag.C['completed']); a.lw(11, 16, C['pend_completed']); a.branch(4, 10, 11, 'not_completed')
    a.sw(0, 16, C['pending']); a.jump('refunded')
    a.label('not_completed'); a.lw(10, 9, tag.C['cancelled']); a.lw(11, 16, C['pend_cancelled']); a.branch(4, 10, 11, 'refunded')
    a.sw(0, 16, C['pending'])
    for who, paid in (('pend_init', 'pend_paid0'), ('pend_part', 'pend_paid1')):
        a.lw(17, 16, C[who]); _actor(a, 17, 18, f'refund_{who}'); _gauge(a, 18, 19, f'refund_{who}')
        a.lw(9, 16, C['field']); a.r(0x21, 19, 19, 9); a.lw(10, 19); a.lw(11, 16, C[paid]); a.r(0x21, 10, 10, 11)
        a.lw(11, 19, 4); a.r(0x2A, 12, 11, 10); a.branch(4, 12, 0, f'cap_{who}'); a.move(10, 11)
        a.label(f'cap_{who}'); a.sw(10, 19)
        a.label(f'refund_{who}')
    a.lw(8, 16, C['refunds']); a.addiu(8, 8, 1); a.sw(8, 16, C['refunds'])
    a.label('refunded')
    if chase:
        import tag_chase
        a.call(tag_chase.TICK)
    a.label('done'); _ret(a)
    _epilogue(a)
    data = a.finish(); assert INPUT+len(data) <= DRAW, hex(len(data)); return data


def _hp(a, actor, out, fail):
    _gauge(a, actor, 11, fail); a.lw(out, 11)


# ------------------------------------------------------------------------------------------------- tables
ATTACK_NAMES = {
    'two_ki': 'DOUBLE FINISH', 'two_melee': 'DOUBLE TROUBLE', 'mixed_ki_lead': 'LAUNCH AND BLAST',
    'mixed_ki_partner': 'LAUNCH AND BLAST', 'early_goku_piccolo': 'SPECIAL BEAM CANNON',
    'blue_galick_kamehameha': 'BLUE GALICK-KAMEHAMEHA', 'super_galick_pair': 'FATHER-SON GALICK GUN',
}
PREFIX_NAMES = (('early_goku_piccolo', 'SPECIAL BEAM CANNON'), ('father_son_kamehameha', 'FATHER-SON KAMEHAMEHA'),
                ('gohan_krillin', 'NAMEK TEAM-UP'), ('ssj4_final', 'FINAL SHINE KAMEHAMEHA'),
                ('final_kamehameha', 'FINAL KAMEHAMEHA'), ('father_son_galick', 'FATHER-SON GALICK GUN'),
                ('accel_dance', 'ACCEL DANCE'), ('sadistic_dance', 'ACCEL DANCE'), ('goten_trunks', 'MIRROR DUO'),
                ('purple_comet', 'PURPLE COMET'), ('team_spirit_bomb', 'TEAM SPIRIT BOMB'),
                ('ssj3_ssj2_assault', 'COOPERATION BETWEEN RIVALS'), ('cooperation_between_rivals', 'COOPERATION BETWEEN RIVALS'),
                ('bt4_blue_galick', 'BLUE GALICK-KAMEHAMEHA'), ('bt4_super_galick', 'FATHER-SON GALICK GUN'),
                ('ssg_relay', 'CRIMSON RELAY'), ('crimson_relay', 'CRIMSON RELAY'))
# Plans (by name prefix) that are a pair's SECOND attack: Charge Ki + Triangle + Right calls them.
RIGHT_PLANS = ('team_spirit_bomb', 'ssj3_ssj2_assault', 'cooperation_between_rivals')


def attack_name(variant, plan=None):
    if variant in ATTACK_NAMES: return ATTACK_NAMES[variant]
    for key in (variant, plan or ''):
        for prefix, name in PREFIX_NAMES:
            if key.startswith(prefix): return name
    return None


def pair_rows():
    """(dasher, partner, variant enum, flags) of every active pair plan, flag RIGHT_SIDE on a pair's second attack
    (a plan of RIGHT_PLANS, or a row the plan table keeps behind the Spirit Bomb switch). Built from tag_plans."""
    import tag_plans
    import tag_plan_engine as engine
    import tag_rush_choreography as choreography
    mapping = tag_plans.active(); out = []
    for dasher, partner, variant, flags in tag_plans.pair_rows():
        name = choreography.VARIANTS[variant]; plan = mapping.get(name, '')
        right = bool(flags & engine.NEEDS_SWITCH) or any(plan.startswith(p) or name.startswith(p) for p in RIGHT_PLANS)
        out.append((dasher, partner, variant, (flags & engine.SWAP) | (RIGHT_SIDE if right else 0)))
    try:
        import tag_rush_blue_native as blue        # BT4: its two pair variants are chosen by the plug-in's own rows
    except ImportError:
        return out
    for variant, leads, partners in zip(blue.VARIANTS, blue.LEADS, blue.PARTNERS):
        out += [(l, p, variant, 0) for l in leads for p in partners]+[(p, l, variant, 0) for l in leads for p in partners]
    return out


def _display_name(row):
    import unicodedata
    base = str(row.get('base_name') or row.get('name') or '')
    base = base.split(' (')[0].split(' - ')[0].strip()
    text = unicodedata.normalize('NFKD', base).encode('ascii', 'ignore').decode('ascii').upper()
    return text[:NAME_STRIDE-1]


def strings(settings, cost):
    """The fixed strings in their language (localization.guest)."""
    import localization
    field, units, _, word = cost if cost else (0, 0, 0, 'stock')
    if word == 'ki':
        own = f'NEED {units} KI BAR' + ('S' if units != 1 else ''); needs = f' NEEDS {units} KI BAR' + ('S' if units != 1 else '')
    else:
        own = f'NEED {units} BLAST STOCK' + ('S' if units != 1 else ''); needs = f' NEEDS {units} BLAST STOCK' + ('S' if units != 1 else '')
    import tag_rush_hud as thud
    classic = not thud.shows_meter(settings)
    texts = {S_JOIN: 'L2 + TRIANGLE + LEFT/RIGHT: JOIN' if classic else 'CHARGE KI + TRIANGLE + LEFT/RIGHT: JOIN',
             S_CALLING: 'CALLING ', S_CALLS: ' CALLS:',
             S_LEFT: 'LEFT: ', S_RIGHT: 'RIGHT: ', S_SEP: ':', S_NEED_OWN: own, S_NEEDS: needs, S_UNKNOWN: 'TAG ATTACK',
             S_P: 'P', **NOTE_TEXTS}
    out = bytearray(STRING_STRIDE*(max(texts)+1))
    lang = localization.language(settings)
    import tag_rush_hud as thud
    # With the tag meter hidden the native HUD style does not re-point the caption renderer: the classic compact
    # font has no ':' or '+' glyph (guest_killfeed.GLYPHS), so those lines read 'L2 TRIANGLE LEFT/RIGHT - JOIN'.
    classic = not thud.shows_meter(settings)
    for index, text in texts.items():
        data = localization.guest(text, settings)
        if classic: data = data.replace(b': ', b' - ').replace(b' + ', b' ').replace(b':', b' -')
        if index == S_P and lang == 'es': data = b'J'
        if len(data) >= STRING_STRIDE: raise ValueError('Tag option text too long: '+text)
        out[index*STRING_STRIDE:index*STRING_STRIDE+len(data)] = data
    return bytes(out)


def tables(settings, names=None):
    """(address, bytes) of the pair table, the attack names and the character names."""
    import localization
    import tag_plans
    import tag_rush_choreography as choreography
    rows = pair_rows()
    pairs = struct.pack('<I', len(rows)) + b''.join(struct.pack('<4H', *row) for row in rows)
    assert PAIRS+len(pairs) <= VARNAMES
    mapping = tag_plans.active()
    texts = {}
    words = []
    blob = bytearray()
    base = VARNAMES+0x100
    for variant in choreography.VARIANTS:
        name = attack_name(variant, mapping.get(variant))
        if name is None: words.append(0); continue
        if name not in texts:
            data = localization.guest(name, settings)+b'\0'
            texts[name] = base+len(blob); blob += data.ljust((len(data)+3) & ~3, b'\0')
        words.append(texts[name])
    assert len(words) <= 64 and VARNAMES+0x100+len(blob) <= STRINGS, len(blob)
    varnames = struct.pack(f'<{len(words)}I', *words)
    if names is None:
        import character_names
        names = character_names.character_table()
    count = min(MAX_CHARACTERS, max(names)+1 if names else 0)
    table = bytearray(NAME_STRIDE*count)
    for character, row in names.items():
        if 0 <= character < count:
            text = _display_name(row).encode('ascii', 'ignore')
            table[character*NAME_STRIDE:character*NAME_STRIDE+len(text)] = text
    assert NAMES+len(table) <= TABLES_END
    return [(PAIRS, pairs), (VARNAMES, varnames), (VARNAMES+0x100, bytes(blob)), (NAMES, bytes(table))], count, len(words)


def control_bytes(manager, count, settings, name_count, variant_count, fx_ready):
    import tag_rush_choreography as choreography
    import tag_rush_hud as thud
    o = options(settings); cost = COSTS[o[COST_KEY]]; shows = thud.shows_meter(settings)
    data = bytearray(0x100)
    special = choreography.VARIANTS.index('early_goku_piccolo') if 'early_goku_piccolo' in choreography.VARIANTS else -1
    vals = dict(magic=MAGIC, manager=manager, count=count, field=cost[0] if cost else 0, units=cost[1] if cost else 0,
                amount=cost[1]*cost[2] if cost else 0, unit=cost[2] if cost else 0, second=int(o[SECOND_KEY] is True),
                msg_ticks=2*ACTOR_HZ, rng=0x2545F491,
                special=special & 0xFFFFFFFF, names=name_count, line_limit=LINE_LIMIT_NATIVE if shows else LINE_LIMIT_CLASSIC, variants=variant_count, fx=int(bool(fx_ready)),
                unit_word=1 if cost and cost[3] == 'ki' else 0)
    for k, v in vals.items(): struct.pack_into('<I', data, C[k], v & 0xFFFFFFFF)
    return bytes(data)


def note_pieces(manager, count, settings, fx_ready=True):
    """The call retry and the refusal line (2c): what is installed whenever tag attacks are on, the options at
    their defaults (control word, per-fighter rows, the line buffer, LINE, the five small routines, the notes-only
    draw and the strings)."""
    o = options(settings)
    return [(CONTROL, control_bytes(manager, count, settings, 0, 0, fx_ready)), (ROWS, bytes(ROWS_END-ROWS)),
            (LINE_BUFFER, bytes(0x100)), (LINE, line_code())] + note_code_pieces() + [
            (NOTE_DRAW, draw_code(NOTE_DRAW, notes_only=True)), (STRINGS, strings(settings, COSTS[o[COST_KEY]]))]


def note_code_pieces():
    return [(NOTE_SET, note_set_code()), (NOTE_WHY, note_why_code()), (RETRY_ARM, retry_arm_code()),
            (RETRY_STEP, retry_step_code()), (RETRY_END, retry_end_code()), (NOTE_TICK, note_tick_code())]


def pieces(manager, count, settings, names=None, fx_ready=True):
    """Every block of the options' reservation; with every option at its default only note_pieces (2c)."""
    if not active(settings): return note_pieces(manager, count, settings, fx_ready)
    import tag_chase
    o = options(settings); chase = tag_chase.on(settings)
    data, name_count, variant_count = tables(settings, names)
    blocks = [(CONTROL, control_bytes(manager, count, settings, name_count, variant_count, fx_ready)),
              (ROWS, bytes(ROWS_END-ROWS)), (ROWS_END, bytes(TEXT-ROWS_END)), (TEXT, bytes(CODE-TEXT)),
              (CAN, can_code()), (PAY, pay_code()), (OFFER, offer_code()), (ACCEPT, accept_code()),
              (CPU_ELIGIBLE, accept_code(CPU_ELIGIBLE, _cpu_eligible())), (START_PAY, start_pay_code()),
              (SELECT, select_code()), (CHORD, chord_code()), (MASK, mask_code()), (SIDE, side_code()),
              (VARIANT_OF, variant_of_code()),
              (FIRST_READY, first_ready_code()), (COPY, copy_code()), (LINE, line_code()), (BAR, bar_code()),
              (INPUT, input_code(chase)), (DRAW, draw_code(chase=chase)), (PIPS, pips_code(COSTS[o[COST_KEY]][3] if COSTS[o[COST_KEY]] else 'stock')),
              (STRINGS, strings(settings, COSTS[o[COST_KEY]]))] + note_code_pieces() + data
    if chase: blocks += tag_chase.pieces(settings)
    blocks.sort()
    for (p, b), (q, _) in zip(blocks, blocks[1:]): assert p+len(b) <= q, (hex(p), len(b), hex(q))
    assert all(BASE <= p and p+len(b) <= END for p, b in blocks)
    return blocks


# ------------------------------------------------------------------------------------------------- 2c: retry, notes
def _bounded_row(a, fail):
    """t1 = the row of fighter a0 (a0 below the tag count). t0, t1."""
    a.li(8, tag.CONTROL); a.lw(8, 8, tag.C['count']); a.r(0x2B, 9, 4, 8); a.branch(4, 9, 0, fail)
    a.r(0, 9, 0, 4, 6); a.li(8, ROWS); a.r(0x21, 9, 9, 8)


def note_set_code():
    """a0 physical, a1 kind: a human fighter's refusal line for NOTE_TICKS. Leaf: t0..t2."""
    a = Assembler(NOTE_SET)
    a.li(8, tag.CONTROL); a.lw(8, 8, tag.C['count']); a.r(0x2B, 9, 4, 8); a.branch(4, 9, 0, 'no')
    a.li(8, core.POINTERS); a.r(0, 9, 0, 4, 2); a.r(0x21, 8, 8, 9); a.lw(10, 8)
    full.pointer(a, 10, 0x1600, 'no'); a.lw(8, 10, 0x1278); a.branch(5, 8, 0, 'no')
    _bounded_row(a, 'no'); a.li(8, NOTE_TICKS); a.sw(8, 9, R['msg_ticks']); a.sw(5, 9, R['msg_kind'])
    a.label('no'); a.jr()
    data = a.finish(); assert NOTE_SET+len(data) <= NOTE_WHY, len(data); return data


def note_why_code():
    """a0 physical, a1 kind: why fighter a0's retried call is not offered yet (kept only while it retries). Leaf."""
    a = Assembler(NOTE_WHY)
    _bounded_row(a, 'no'); a.lw(8, 9, R['retry']); a.branch(4, 8, 0, 'no'); a.sw(5, 9, R['why'])
    a.label('no'); a.jr()
    data = a.finish(); assert NOTE_WHY+len(data) <= RETRY_ARM, len(data); return data


def retry_arm_code():
    """a0 physical: a new press of the chord; keep asking for RETRY_TICKS of the director's clock. Leaf."""
    a = Assembler(RETRY_ARM)
    _bounded_row(a, 'no'); a.li(8, tag.CONTROL); a.lw(8, 8, tag.C['clock']); a.addiu(8, 8, RETRY_TICKS)
    a.sw(8, 9, R['retry']); a.sw(0, 9, R['why'])
    a.label('no'); a.jr()
    data = a.finish(); assert RETRY_ARM+len(data) <= RETRY_STEP, len(data); return data


def _retry_over(a, label):
    """Branch to label when the call has its answer: a scene or its dash runs, or fighter a0's own offer is open."""
    a.li(8, tag.CONTROL); a.lw(10, 8, tag.C['active']); a.branch(5, 10, 0, label)
    a.lw(10, 8, tag.C['approaching']); a.branch(5, 10, 0, label)
    a.r(0, 10, 0, 4, 5); a.li(8, tag.METERS); a.r(0x21, 10, 10, 8); a.lw(10, 10, tag.T['inviter']); a.branch(4, 10, 4, label)


def retry_step_code():
    """a0 physical, the chord still held -> v0 1: ask again this frame.

    An active scene/dash or an uncharged meter clears R['retry']. While the caller's own offer is open
    (T['inviter'] == a0) and the retry window has not expired, v0 0 keeps R['retry'] intact so a later withdrawal
    while the chord stays held still retries; once the window expires, an open offer clears R['retry'] without
    flashing RETRY_END, whereas no open offer jumps to RETRY_END. Leaf: t0..t3.
    """
    a = Assembler(RETRY_STEP)
    _bounded_row(a, 'zero')
    a.lw(11, 9, R['retry']); a.branch(4, 11, 0, 'zero')
    a.li(8, tag.CONTROL)
    a.lw(10, 8, tag.C['active']); a.branch(5, 10, 0, 'clear')
    a.lw(10, 8, tag.C['approaching']); a.branch(5, 10, 0, 'clear')
    off = tag.METERS - tag.CONTROL
    a.r(0, 10, 0, 4, 5); a.r(0x21, 10, 10, 8)
    a.lw(10, 10, off + tag.T['charge']); a.lw(8, 8, tag.C['charge_ticks'])
    a.r(0x2B, 10, 10, 8); a.branch(5, 10, 0, 'clear')
    a.li(8, tag.CONTROL)
    a.lw(10, 8, tag.C['clock']); a.r(0x2B, 11, 10, 11)
    a.r(0, 10, 0, 4, 5); a.r(0x21, 10, 10, 8)
    a.lw(10, 10, off + tag.T['inviter'])
    a.branch(5, 10, 4, 'not_open')
    a.branch(5, 11, 0, 'zero')
    a.label('clear'); a.sw(0, 9, R['retry'])                      # t1 still holds the row
    a.label('zero'); a.move(2, 0); a.jr()
    a.label('not_open'); a.branch(4, 11, 0, 'expired')
    a.li(2, 1); a.jr()
    a.label('expired'); a.jump(RETRY_END)
    data = a.finish(); assert RETRY_STEP+len(data) <= RETRY_END, len(data); return data


def retry_end_code():
    """a0 physical: the chord was released or the window ran out. Without an offer or a scene, the last reason
    the call was not offered becomes the fighter's refusal line. v0 0. Leaf: t0..t3."""
    a = Assembler(RETRY_END)
    _bounded_row(a, 'zero'); a.lw(11, 9, R['retry']); a.branch(4, 11, 0, 'zero'); a.sw(0, 9, R['retry'])
    _retry_over(a, 'zero')
    a.lw(11, 9, R['why']); a.branch(4, 11, 0, 'zero')                    # t1 still holds the row
    a.li(8, NOTE_TICKS); a.sw(8, 9, R['msg_ticks']); a.sw(11, 9, R['msg_kind'])
    a.label('zero'); a.move(2, 0); a.jr()
    data = a.finish(); assert RETRY_END+len(data) <= NOTE_TICK, len(data); return data


def note_tick_code():
    """Once per frame with every option at its default (the options' INPUT does it otherwise): the refusal lines'
    timers, held while the battle is paused. Leaf: t0..t3."""
    a = Assembler(NOTE_TICK)
    a.li(8, CONTROL); a.lw(9, 8); a.li(10, MAGIC); a.branch(5, 9, 10, 'done')
    a.li(8, A(0x333700)); a.lw(8, 8); a.branch(5, 8, 0, 'done')
    a.lw(8, 28, -22364); a.lw(8, 8, 628); a.branch(5, 8, 0, 'done')
    a.li(8, tag.CONTROL); a.lw(11, 8, tag.C['count']); a.li(9, ROWS)
    a.label('row'); a.branch(6, 11, 0, 'done'); a.lw(10, 9, R['msg_ticks']); a.branch(6, 10, 0, 'next')
    a.addiu(10, 10, -1); a.sw(10, 9, R['msg_ticks'])
    a.label('next'); a.addiu(9, 9, ROW_STRIDE); a.addiu(11, 11, -1); a.jump('row')
    a.label('done'); a.jr()
    data = a.finish(); assert NOTE_TICK+len(data) <= DATA, len(data); return data


def emit_notes_ready(a, fail):
    """Branch to fail unless the notes are installed (the options' control word). t0, t1."""
    a.li(8, CONTROL); a.lw(8, 8); a.li(9, MAGIC); a.branch(5, 8, 9, fail)


def _cpu_eligible():
    import tag_rush_cpu as cpu
    return cpu.ELIGIBLE


def mutable_ranges():
    """Runtime state (rows, text buffers, the control's counters, the team chase's record)."""
    import tag_chase
    return [(CONTROL+C['rng'], CONTROL+0x100), (ROWS, CODE), *tag_chase.mutable_ranges()]
