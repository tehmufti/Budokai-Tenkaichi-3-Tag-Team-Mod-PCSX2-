"""The game's own Spirit Bomb / Big Bang Attack in a plan's big sphere cue (Dec 6).

A plan sphere big enough for the Spirit Bomb look (tag_plan_bigball.BOMB_BIT) is played as the maker's OWN ultimate
effect instead of a drawn ball, when the maker's technique slot 4 is a "rush shot" (effect type 9: Goku (End) 3's
Super Spirit Bomb). Any other big sphere (the thrown energy ball) is played as the maker's own Big Bang Attack when
his technique slot 2 is that blast (effect type 0, id BIG_BANG: Vegeta (second form) SSJ2 36 in the rivals' scene):
START at the sphere's start, EVT_40 + FIRE at the throw, the technique's own hit parts (EftEmit_MarkKind6, what the
post-update does when the blast hits) and END at the sphere's end tick; at that hit also the technique's own impact
explosion (IMPACT: what EftHit_SpawnTechImpact 12F328 spawns for a technique's hit record, EftImpact_SpawnBlast
with the definition's impactFx / impactScale, rise 0.5, the maker's object id; no hit record, so no damage).
Before the item is allocated, any effect still running in the maker's technique slots 0..4 (an earlier technique
caught in its charge by the tag call) is ended (SWEEP). Live (probe of the normal move, notes/DEC6-BALLS-PCSX2.md): the
ultimate starts one item task of class 0x2C39A0 under the slot's manager task (class 0x2C3988), the owner's
animation events drive it (2 = gather, 4 = throw, 8 = end, 0x400 = abort), its particles gather on the owner's own
effect nodes, and after the throw the projectile flies from the start node at the definition's speed.

Here the same item is allocated in the same child list (task class RB_CLASS: the native callbacks, update and
term wrapped), with a private copy of the slot record and of its definition:
  - definition flags bit 0 cleared (no hit record: no gameplay collision, damage stays the tag director's), homing
    0, byte +4 (kind) 0 (its term callback would set the fighter's held flag 0xA8), flag 0x400000 set and 0x200
    cleared (no screen flash, no stage blur: both only after a rush connects, which a posed fighter never does);
  - every update the item's flags get "camera cut started / stopped" (0x180000), so the technique's camera cut is
    never started; the owner's event word is replaced by the plan's event only around the native update;
  - after the throw the projectile follows the plan ball's centre (its velocity is set to the step to it);
  - the blast (Big Bang) is held at the maker's hands (ANCHOR): its emitter nodes are, every update, the palms'
    midpoint (both hands) or the throwing palm, moved out from the chest by LIFT ball radii; the throw starts there
    and its offset from the plan ball fades out over the flight.
Size, look, gathering particles and timing of each part are the game's own (drawSize = the definition's size).
The drawn ball (tag_plan_bigball) is skipped while this item lives (NATIVE_BIT in the ball's core word).
"""
import struct
from prototype import Assembler
from native_map import A
import tag_team_rush as tag
import fusion_partner_lifecycle as full

# Reservation: the last 8 KB of the plan engine's second range (tag_plan_engine.REALBOMB;
# plan tables stop below it). 0x06F30000 was used first: free on BT3 but inside BT4's tag_rush_blue_native data.
END = 0x067D0000                                 # tag_plan_engine.END2
BASE = END-0x2000                               # tag_plan_engine.REALBOMB (asserted there)
SPAWN, UPDATE, DTOR, STOP = BASE, BASE+0x780, BASE+0xF80, BASE+0x1240
CLASS, EXTRA, STATE = BASE+0x1520, BASE+0x1560, BASE+0x1D00   # STATE uses < 0x220 of its 0x300
IMPACT, SWEEP = EXTRA, EXTRA+0x240             # the technique's impact explosion; leftovers in the maker's slots
ANCHOR = EXTRA+0x3C0                            # the blast held at the maker's hands, thrown from there
MAGIC = 0x52424D31                               # 'RBM1'
S = dict(magic=0, node=4, body=8, ball=12, src=16, model=20, model_id=24, stage=28, ticks=32, refused=36,
         stop_calls=40, last_bits=44, manager=48, count=52, spawned=56, type=60, slot=64, impact=68, hits=72,
         booms=76, boom_id=80, swept=84, swept_mask=88, hand=92, rel=96, dx=100, tx=112, hx=124, cx=136)
PALM, OTHER_PALM, CHEST = 31, 45, 17            # the throwing hand, the other hand, the chest (model bones)
LIFT = 0.5                                      # the ball's centre this many ball radii out from the hands
TOGETHER, APART = 3., 5.                        # palm distances: the hands met (both hold it), then parted (one)
SLOT_COPY, DEF_COPY = 0x100, 0x180              # private EftHSlot (0x50) and EftShotParam (0x8C) copies
SLOT, SLOT_SIZE, DEF_SIZE, WORK_SIZE = 4, 0x50, 0x8C, 0xAC0
NATIVE_BIT = 1 << 27                            # ball core word: the maker's own effect plays this ball
EFFECT_TYPE = 9                                 # rush shot (Goku (End) 3's Super Spirit Bomb, id 0x2E8)
BLAST_TYPE = 0                                  # blast (Vegeta 36's Big Bang Attack, id 0x14E, technique slot 2)
BALL_SLOT, BIG_BANG = 2, 0x14E                  # the thrown big ball: Big Bang Attack (same id on BT3 and BT4)
BLAST_SHIFT = 0x30                              # EftBlast head/vel = EftRushShotWork pos/vel + 0x30
BLAST_ARG = 0x90                                # EftBlast src (EftRushShotWork arg is at 0x60)
BLAST_WORK = 0x5C0
BLAST_EMIT, BLAST_SET = 0x94, 0x5B0             # EftBlast emitter state / its manager's emitter set pointer
BLAST_HIT = 0x2000                              # EftBlast flag the post-update sets on a hit
BLAST_RELEASE = 0x40                            # technique event the normal Big Bang raises with its FIRE
BLAST_GRACE = 150                               # updates after END before a blast still alive is retired
STAGES = dict(gather=1, held=2, throw=3, flying=4, end=5, ended=6, hit=7)
HIT_TICKS = 10                                  # plan ticks from a blast's hit parts to its END (normal move ~0.32 s)
BITS = {1: 2, 3: 4, 5: 8}                       # stage -> owner event of that frame
FLAG_CAMERA = 0x180000                          # EFT_RUSHSHOT_SENT | SENT2
END_GRACE = 4                                   # updates after the end event before the item is retired
W = dict(pos=0x30, vel=0x50, flags=0x584)       # EftRushShotWork


def MGR_CLASS(): return A(0x2C3988)
def INIT(): return A(0x15BDB8)
def TERM(): return A(0x15BF08)
def NATIVE_UPDATE(): return A(0x15BFB8)
def POST(): return A(0x15C488)
def RESET(): return A(0x15C5A0)
def NOP(): return A(0x15C5E8)
def RECORD_OF(): return A(0x14B8E0)             # EftShot_GetSlot(chr, slot)
def ALLOCATE(): return A(0x1AD7B8)              # BtlTaskList_AddTail(list, class, arg)
def RETIRE(): return A(0x1ADA58)
def BLAST_MGR(): return A(0x2C38C8)             # effect type 0, "blast" (eft_j.c EftBlast_*)
def BLAST_UPDATE(): return A(0x155C60)
def BLAST_INIT(): return A(0x155A70)
def BLAST_TERM(): return A(0x155C10)
def BLAST_POST(): return A(0x1561F8)
def BLAST_RESET(): return A(0x156340)
def BLAST_DRAW(): return A(0x156388)
def MARK_HIT(): return A(0x150CC8)              # EftEmit_MarkKind6(set, emit): a blast's hit parts
def SPAWN_BLAST(): return A(0x187BE0)           # EftImpact_SpawnBlast(&arg, f12 scale, f13 rise)
def SHOT_CLASS(): return A(0x2C3700)            # gEftShotClass: rows {manager class, item class, 0} by type + 1
GP_IMPACT, GP_IMPACT_LIST = -22516, -22512      # gEftImpact (+0 counts, blast sets at +0x12C8 + 800 k), its task list
IMPACT_SIZE, IMPACT_SETS = 11208, 0x12C8
IMPACT_ARG = 0                                  # the 0x30-byte EftImpactArg at the bottom of the routines' own frame
IMPACT_RISE = 0x3F000000                        # 0.5f: what EftHit_SpawnTechImpact passes for a fighter hit
BLAST_HEAD, BLAST_VEL = 0x60, 0x80              # EftBlast work: the projectile head and its velocity
CLASS0 = CLASS+0x20                             # the blast item's class record
def TINT(): return A(0x247AF8)                  # StgTint_Start(slot, dir, seconds): the stage's special darkening
TINT_SECONDS = 0x3E4CCCCD                       # 0.2f, as the native callers


def _tint(a, direction):
    """The game's own special darkening (slot 0) in (0) or out (1), as BtlFx_UpdateStageFx / EftRushShot do; the
    'Darken the scene during special attacks' setting still applies (stage_darkening wraps this entry)."""
    a.li(8, TINT_SECONDS); a.emit((17 << 26) | (4 << 21) | (8 << 16) | (12 << 11))   # mtc1 t0, f12
    a.move(4, 0); a.li(5, direction); a.call(TINT())


def _copy(a, src, dst, size, label):
    a.li(10, size)
    a.label(label); a.lw(11, src); a.sw(11, dst); a.addiu(src, src, 4); a.addiu(dst, dst, 4)
    a.addiu(10, 10, -4); a.branch(5, 10, 0, label)


def _ball_live(a, fail):
    """s1 = STATE: the plan ball this item plays is still that sphere's ball (kind 1, same record)."""
    import tag_plan_engine as E
    a.lw(8, 17, S['ball']); full.pointer(a, 8, E.BALL_SIZE, fail, temp=9, test=10)
    a.lw(9, 8, E.BALL['kind']); a.li(10, 1); a.branch(5, 9, 10, fail)
    a.lw(9, 8, E.BALL['src']); a.lw(10, 17, S['src']); a.branch(5, 9, 10, fail)


def spawn_code():
    """a0 a plan ball (kind 1, big, just started), a1 its sphere record -> v0 1 when the maker's own item now plays
    it (the ball's core word gets NATIVE_BIT); 0 = nothing allocated, draw the ball. A Spirit Bomb ball (BOMB_BIT):
    slot 4, a rush shot; another big ball: slot 2, the blast BIG_BANG."""
    import tag_plan_engine as E
    import tag_rush_scene as scene
    import tag_plan_bigball as bigball
    a = Assembler(SPAWN); tag.save(a); a.move(18, 4); a.move(19, 5); a.li(17, STATE)
    a.lw(8, 17, S['magic']); a.li(9, MAGIC); a.branch(5, 8, 9, 'free')
    a.lw(8, 17, S['node']); a.branch(5, 8, 0, 'no')                  # one at a time
    a.label('free')
    a.lw(8, 18, E.BALL['core']); a.li(9, bigball.BOMB_BIT); a.r(0x24, 8, 8, 9)
    a.li(16, SLOT); a.branch(5, 8, 0, 'slot_chosen'); a.li(16, BALL_SLOT)
    a.label('slot_chosen')
    # the maker: the fighter of the sphere's first position key
    a.lw(8, 19, 24); full.pointer(a, 8, 20, 'no', temp=9, test=10); a.lw(8, 8, 4); a.i(12, 8, 8, 255)
    a.i(11, 9, 8, 3); a.branch(4, 9, 0, 'no')
    a.r(0, 8, 0, 8, 9); a.li(9, scene.ROWS); a.r(0x21, 8, 8, 9)
    a.lw(23, 8, scene.R['model']); full.pointer(a, 23, 0x1700, 'no')
    a.lw(22, 23, 16); a.i(11, 9, 22, 12); a.branch(4, 9, 0, 'no')
    # that slot: slot 4 a rush shot, slot 2 the Big Bang blast, with a pack and a manager task
    a.move(4, 22); a.move(5, 16); a.call(RECORD_OF()); a.move(20, 2); full.pointer(a, 20, SLOT_SIZE, 'no')
    a.lw(8, 20, 0x1C); a.branch(4, 8, 0, 'no')
    a.lw(21, 20, 0x24); full.pointer(a, 21, DEF_SIZE, 'no')
    a.i(32, 30, 21, 0xD); a.li(9, SLOT); a.branch(5, 16, 9, 'want_blast')
    a.li(9, EFFECT_TYPE); a.branch(5, 30, 9, 'no'); a.jump('typed')
    a.label('want_blast'); a.branch(5, 30, 0, 'no')
    a.i(37, 8, 21, 0); a.li(9, BIG_BANG); a.branch(5, 8, 9, 'no')
    a.label('typed')
    a.lw(24, 20, 0x28); full.pointer(a, 24, 64, 'no')
    a.lw(8, 24, 40); a.li(9, MGR_CLASS()); a.branch(5, 30, 0, 'mgr_class'); a.li(9, BLAST_MGR())
    a.label('mgr_class'); a.branch(5, 8, 9, 'no')
    a.lw(25, 24, 0x24); full.pointer(a, 25, 24, 'no'); a.lw(8, 25); a.branch(5, 8, 24, 'no')
    # an earlier technique of the maker still running in his slots ends first (its events are his, as ours)
    a.move(4, 22); a.call(SWEEP)
    # private copies; the copy's definition pointer is the private definition
    a.move(8, 20); a.li(9, STATE+SLOT_COPY); _copy(a, 8, 9, SLOT_SIZE, 'copy_slot')
    a.move(8, 21); a.li(9, STATE+DEF_COPY); _copy(a, 8, 9, DEF_SIZE, 'copy_def')
    a.li(8, STATE+DEF_COPY); a.sw(8, 17, SLOT_COPY+0x24); a.sw(22, 17, SLOT_COPY+0x20); a.sw(22, 17, SLOT_COPY)
    a.sw(16, 17, SLOT_COPY+4)
    a.lw(8, 17, DEF_COPY+0x3C); a.li(9, 0xFFFFFDFE); a.r(0x24, 8, 8, 9); a.li(9, 0x400000); a.r(0x25, 8, 8, 9)
    a.sw(8, 17, DEF_COPY+0x3C)
    a.sw(0, 17, DEF_COPY+0x38); a.i(40, 0, 17, DEF_COPY+4)
    # receipts before the allocation (the constructor runs inside it)
    for key in ('magic', 'node', 'body', 'ticks', 'stop_calls', 'last_bits', 'hits', 'booms', 'boom_id', 'hand', 'rel'):
        a.sw(0, 17, S[key])
    for k in range(3): a.sw(0, 17, S['dx']+4*k)
    a.sw(16, 17, S['slot']); a.lw(8, 19, 0); a.sw(8, 17, S['impact'])      # the sphere's end tick
    a.sw(18, 17, S['ball']); a.sw(19, 17, S['src']); a.sw(23, 17, S['model']); a.sw(22, 17, S['model_id'])
    a.li(8, tag.CONTROL); a.lw(9, 8, tag.C['manager']); a.sw(9, 17, S['manager'])
    a.lw(9, 8, tag.C['count']); a.sw(9, 17, S['count'])
    a.li(8, STAGES['gather']); a.sw(8, 17, S['stage']); a.sw(30, 17, S['type'])
    a.li(5, CLASS); a.branch(5, 30, 0, 'alloc'); a.li(5, CLASS0)
    a.label('alloc'); a.move(4, 25); a.li(6, STATE+SLOT_COPY); a.call(ALLOCATE()); a.move(24, 2)
    a.branch(4, 24, 0, 'refused')
    full.pointer(a, 24, 64, 'refused'); a.lw(8, 24, 40)
    a.li(9, CLASS); a.branch(5, 30, 0, 'class_ok'); a.li(9, CLASS0)
    a.label('class_ok'); a.branch(5, 8, 9, 'refused')
    a.lw(25, 24, 56); full.pointer(a, 25, BLAST_WORK, 'orphan')
    a.addiu(10, 25, 0x60); a.branch(5, 30, 0, 'arg_at'); a.addiu(10, 25, BLAST_ARG)
    a.label('arg_at'); a.lw(8, 10); a.li(9, STATE+SLOT_COPY); a.branch(5, 8, 9, 'orphan')
    a.sw(24, 17, S['node']); a.sw(25, 17, S['body']); a.li(8, MAGIC); a.sw(8, 17, S['magic'])
    a.lw(8, 17, S['spawned']); a.addiu(8, 8, 1); a.sw(8, 17, S['spawned'])
    a.lw(8, 18, E.BALL['core']); a.li(9, NATIVE_BIT); a.r(0x25, 8, 8, 9); a.sw(8, 18, E.BALL['core'])
    _tint(a, 0)
    a.li(2, 1); a.jump('done')
    a.label('orphan'); a.move(4, 24); a.call(RETIRE())
    a.label('refused'); a.lw(8, 17, S['refused']); a.addiu(8, 8, 1); a.sw(8, 17, S['refused'])
    a.label('no'); a.move(2, 0)
    a.label('done'); tag.restore(a, 2); a.jr()
    data = a.finish(); assert SPAWN+len(data) <= UPDATE, len(data); return data


def update_code():
    """Class update a0 node: the plan's stage -> the owner's event for this frame, the flight to the ball's centre,
    then the native update with the event in the owner's row (restored after)."""
    import tag_plan_engine as E
    import tag_rush_scene as scene
    import opponent_events as events
    from tag_plan_engine import lf, sf, sub
    a = Assembler(UPDATE); tag.save(a); a.move(16, 4); a.li(17, STATE)
    a.lw(8, 17, S['magic']); a.li(9, MAGIC); a.branch(5, 8, 9, 'orphan')
    a.lw(8, 17, S['node']); a.branch(5, 8, 16, 'orphan')
    a.lw(18, 16, 56); a.lw(8, 17, S['body']); a.branch(5, 8, 18, 'orphan')
    full.pointer(a, 18, BLAST_WORK, 'orphan'); a.lw(30, 17, S['type'])
    a.lw(8, 17, S['manager']); a.lw(9, 28, -22364); a.branch(5, 8, 9, 'orphan')
    a.lw(8, 17, S['count']); a.li(9, tag.CONTROL); a.lw(9, 9, tag.C['count']); a.branch(5, 8, 9, 'orphan')
    a.lw(22, 17, S['model']); full.pointer(a, 22, 0x1700, 'orphan')
    a.lw(8, 22, 16); a.lw(9, 17, S['model_id']); a.branch(5, 8, 9, 'orphan')
    # the plan player stopped (scene end, cancel: its state word cleared): retired now
    a.li(8, E.STATE); a.lw(8, 8, E.E['magic']); a.li(9, E.MAGIC); a.branch(5, 8, 9, 'orphan')
    a.lw(8, 17, S['ticks']); a.addiu(8, 8, 1); a.sw(8, 17, S['ticks'])
    # stage from the plan: the ball gone -> end; the throw tick reached -> throw
    a.lw(19, 17, S['stage'])
    a.li(9, STAGES['end']); a.r(0x2A, 9, 19, 9); a.branch(4, 9, 0, 'staged')   # end / ended stay
    _ball_live(a, 'gone')
    a.lw(8, 17, S['ball']); a.lw(9, 8, E.BALL['t0']); a.i(12, 9, 9, 0xFFFF); a.branch(4, 9, 0, 'staged')
    a.li(10, scene.STATE); a.lw(10, 10, scene.S['ticks']); a.r(0x2A, 11, 10, 9); a.branch(5, 11, 0, 'staged')
    a.li(9, STAGES['throw']); a.r(0x2A, 9, 19, 9); a.branch(4, 9, 0, 'staged')
    a.li(19, STAGES['throw']); a.jump('staged')
    a.label('gone'); a.li(19, STAGES['end'])
    a.label('staged')
    # the blast reaches the sphere's end tick in flight: its own hit parts (as its post-update on a hit), stopped
    # there, then END HIT_TICKS later (the item ends itself after its emitters' end frames)
    a.branch(5, 30, 0, 'no_hit')
    a.li(10, scene.STATE); a.lw(10, 10, scene.S['ticks']); a.lw(11, 17, S['impact'])
    a.li(9, STAGES['hit']); a.branch(5, 19, 9, 'not_hit_stage')
    a.addiu(11, 11, HIT_TICKS); a.r(0x2A, 12, 10, 11); a.branch(5, 12, 0, 'no_hit')
    a.li(19, STAGES['end']); a.jump('no_hit')
    a.label('not_hit_stage'); a.li(9, STAGES['flying']); a.branch(5, 19, 9, 'no_hit')
    a.r(0x2A, 12, 10, 11); a.branch(5, 12, 0, 'no_hit')
    a.move(4, 18); a.call(IMPACT)                   # (reads the head and the last step's direction)
    a.lw(8, 18, 0); a.li(9, BLAST_HIT); a.r(0x25, 8, 8, 9); a.sw(8, 18, 0)
    for k in range(3): a.sw(0, 18, BLAST_SHIFT+W['vel']+4*k)
    a.lw(4, 18, BLAST_SET); full.pointer(a, 4, 0x140, 'hit_done', temp=9, test=10)
    a.addiu(5, 18, BLAST_EMIT); a.call(MARK_HIT())
    a.lw(8, 17, S['hits']); a.addiu(8, 8, 1); a.sw(8, 17, S['hits'])
    a.label('hit_done'); a.li(19, STAGES['hit'])
    a.label('no_hit')
    a.move(20, 0)
    for stage, bits in BITS.items():
        a.li(9, stage); a.branch(5, 19, 9, f'not{stage}'); a.li(20, bits); a.label(f'not{stage}')
    a.branch(5, 30, 0, 'released'); a.li(9, STAGES['throw']); a.branch(5, 19, 9, 'released')
    a.li(20, BITS[STAGES['throw']] | BLAST_RELEASE)
    a.label('released')
    # no camera cut of the technique, ever (rush shot only: the blast has no camera cut)
    a.branch(4, 30, 0, 'no_cam')
    a.lw(8, 18, W['flags']); a.li(9, FLAG_CAMERA); a.r(0x25, 8, 8, 9); a.sw(8, 18, W['flags'])
    a.label('no_cam')
    # the blast: held at the hands (gather .. throw), and its flight target (ANCHOR)
    a.branch(5, 30, 0, 'anchored'); a.addiu(9, 19, -1); a.i(11, 9, 9, 4); a.branch(4, 9, 0, 'anchored')
    a.move(4, 18); a.move(5, 19); a.call(ANCHOR)
    a.label('anchored')
    # in flight: the step to the ball's centre (the blast: to ANCHOR's target) this frame
    a.li(9, STAGES['flying']); a.branch(5, 19, 9, 'row')
    _ball_live(a, 'row')
    a.lw(8, 17, S['ball']); a.move(24, 18); a.branch(5, 30, 0, 'step'); a.addiu(24, 18, BLAST_SHIFT)
    a.addiu(8, 17, S['tx']-E.BALL['x'])
    a.label('step')
    for k, off in enumerate(('x', 'y', 'z')):
        lf(a, 0, 8, E.BALL[off]); lf(a, 1, 24, W['pos']+4*k); sub(a, 0, 0, 1); sf(a, 0, 24, W['vel']+4*k)
    # the owner's event word, only around the native update
    a.label('row'); a.lw(8, 28, -22644); full.pointer(a, 8, 12, 'orphan', temp=9, test=10)
    a.lw(21, 8, 4); full.pointer(a, 21, 16*12, 'orphan', temp=9, test=10)
    a.lw(9, 17, S['model_id']); a.i(11, 10, 9, 2); a.branch(5, 10, 0, 'row_ready')
    a.li(10, events.ROWS); a.branch(5, 21, 10, 'orphan')
    a.label('row_ready'); a.r(0, 9, 0, 9, 4); a.r(0x21, 21, 21, 9)
    a.lw(23, 21); a.sw(20, 21); a.sw(20, 17, S['last_bits'])
    a.move(4, 16); a.branch(4, 30, 0, 'blast_update'); a.call(NATIVE_UPDATE()); a.jump('updated')
    a.label('blast_update'); a.call(BLAST_UPDATE())
    a.label('updated'); a.sw(23, 21)
    a.lw(8, 17, S['node']); a.branch(5, 8, 16, 'done')                # retired inside: the term cleared it
    # next stage
    a.li(9, STAGES['gather']); a.branch(5, 19, 9, 'not_gather'); a.li(19, STAGES['held']); a.jump('store')
    a.label('not_gather'); a.li(9, STAGES['throw']); a.branch(5, 19, 9, 'not_throw'); a.li(19, STAGES['flying']); a.jump('store')
    a.label('not_throw'); a.li(9, STAGES['end']); a.branch(5, 19, 9, 'not_end'); a.li(19, STAGES['ended'])
    a.sw(0, 17, S['stop_calls']); a.jump('store')
    a.label('not_end'); a.li(9, STAGES['ended']); a.branch(5, 19, 9, 'store')
    a.lw(8, 17, S['stop_calls']); a.addiu(8, 8, 1); a.sw(8, 17, S['stop_calls'])
    a.li(10, END_GRACE); a.branch(5, 30, 0, 'grace'); a.li(10, BLAST_GRACE)
    a.label('grace'); a.r(0x2A, 9, 8, 10); a.branch(5, 9, 0, 'store')
    a.move(4, 16); a.call(RETIRE())
    a.label('store'); a.sw(19, 17, S['stage']); a.jump('done')
    a.label('orphan'); a.move(4, 16); a.call(RETIRE())
    a.label('done'); tag.restore(a); a.jr()
    data = a.finish(); assert UPDATE+len(data) <= DTOR, len(data); return data


def dtor_code():
    """Class term a0 node: the native term (particles, models), then this item's receipt."""
    a = Assembler(DTOR); tag.save(a); a.move(16, 4); a.li(17, STATE)
    a.lw(8, 16, 40); a.li(9, CLASS0); a.move(4, 16); a.branch(4, 8, 9, 'blast_term'); a.call(TERM()); a.jump('termed')
    a.label('blast_term'); a.call(BLAST_TERM())
    a.label('termed')
    a.lw(8, 17, S['node']); a.branch(5, 8, 16, 'done')
    a.sw(0, 17, S['node']); a.sw(0, 17, S['body']); a.li(8, STAGES['ended']); a.sw(8, 17, S['stage'])
    _tint(a, 1)
    a.label('done'); tag.restore(a); a.jr()
    data = a.finish(); assert DTOR+len(data) <= STOP, len(data); return data


def stop_code():
    """A live item retired now (its term ends every particle); for tools and tests (the update retires it by itself
    once the plan player stops). No arguments."""
    a = Assembler(STOP); tag.save(a); a.li(17, STATE)
    a.lw(8, 17, S['magic']); a.li(9, MAGIC); a.branch(5, 8, 9, 'done')
    a.lw(16, 17, S['node']); a.branch(4, 16, 0, 'done')
    full.pointer(a, 16, 64, 'stale'); a.lw(8, 16, 40); a.li(9, CLASS); a.branch(4, 8, 9, 'live')
    a.li(9, CLASS0); a.branch(5, 8, 9, 'stale')
    a.label('live')
    a.lw(8, 16, 56); a.lw(9, 17, S['body']); a.branch(5, 8, 9, 'stale')
    a.move(4, 16); a.call(RETIRE()); a.jump('done')
    a.label('stale'); a.sw(0, 17, S['node']); a.sw(0, 17, S['body'])
    a.label('done'); tag.restore(a); a.jr()
    data = a.finish(); assert STOP+len(data) <= CLASS, len(data); return data


KEPT = (16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 31)   # IMPACT / SWEEP: called with the caller's state live in these


def _enter(a):
    a.addiu(29, 29, -0x60)
    for k, r in enumerate(KEPT): a.sw(r, 29, 0x30+4*k)


def _leave(a):
    for k, r in enumerate(KEPT): a.lw(r, 29, 0x30+4*k)
    a.addiu(29, 29, 0x60); a.jr()


def impact_code():
    """a0 the blast's work: the technique's own impact explosion where its head is, as EftHit_SpawnTechImpact does
    for a hit record on a fighter: EftImpact_SpawnBlast({head, direction back along the flight, impactFx, the
    maker's object id}, impactScale (<= 0: 1), 0.5). A visual task only (no hit record, damage, shake or stage
    write). Receipt: booms += 1 when the pool took it, boom_id = the impact id. Nothing when the definition has no
    impactFx or the impact pool / its blast sets are not live."""
    from tag_plan_engine import lf, sf, mul, add, sqrt, div, lt, bt, const
    a = Assembler(IMPACT); _enter(a); a.move(16, 4); a.li(17, STATE)
    a.i(33, 21, 17, DEF_COPY+0x40); a.r(0x2A, 8, 21, 0); a.branch(5, 8, 0, 'no')           # lh impactFx; < 0: none
    a.i(11, 8, 21, 13); a.branch(4, 8, 0, 'no')                                            # a blast id 0..12
    a.lw(8, 28, GP_IMPACT_LIST); a.branch(4, 8, 0, 'no')
    a.lw(18, 28, GP_IMPACT); full.pointer(a, 18, IMPACT_SIZE, 'no', temp=9, test=10)
    a.addiu(11, 18, IMPACT_SETS); a.li(12, 8)
    a.label('sets'); a.lw(13, 11); a.branch(4, 13, 0, 'no')
    a.addiu(11, 11, 800); a.addiu(12, 12, -1); a.branch(5, 12, 0, 'sets')
    for k in range(3): a.lw(8, 16, BLAST_HEAD+4*k); a.sw(8, 29, IMPACT_ARG+4*k)
    a.li(8, 0x3F800000); a.sw(8, 29, IMPACT_ARG+12)
    # direction: back along the last step (the hit record's prevPos - pos), straight down when there was none
    for k in range(3): lf(a, k, 16, BLAST_VEL+4*k)
    mul(a, 3, 0, 0); mul(a, 4, 1, 1); add(a, 3, 3, 4); mul(a, 4, 2, 2); add(a, 3, 3, 4)
    const(a, 4, 1e-6); lt(a, 4, 3); bt(a, 'moving')
    const(a, 0, 0.); const(a, 1, 1.); const(a, 2, 0.); a.jump('dir')
    a.label('moving'); sqrt(a, 3, 3); const(a, 4, -1.); div(a, 4, 4, 3)
    for k in range(3): mul(a, k, k, 4)
    a.label('dir')
    for k in range(3): sf(a, k, 29, IMPACT_ARG+0x10+4*k)
    a.sw(0, 29, IMPACT_ARG+0x1C); a.sw(21, 29, IMPACT_ARG+0x20)
    a.lw(8, 17, S['model_id']); a.sw(8, 29, IMPACT_ARG+0x24); a.sw(0, 29, IMPACT_ARG+0x28); a.sw(0, 29, IMPACT_ARG+0x2C)
    lf(a, 12, 17, DEF_COPY+0x50); const(a, 4, 0.); lt(a, 4, 12); bt(a, 'scaled'); const(a, 12, 1.)
    a.label('scaled'); a.li(8, IMPACT_RISE); a.emit((17 << 26) | (4 << 21) | (8 << 16) | (13 << 11))   # mtc1 t0, f13
    a.addiu(4, 29, IMPACT_ARG); a.call(SPAWN_BLAST()); a.branch(4, 2, 0, 'no')
    a.lw(8, 17, S['booms']); a.addiu(8, 8, 1); a.sw(8, 17, S['booms']); a.sw(21, 17, S['boom_id'])
    a.label('no'); _leave(a)
    data = a.finish(); assert IMPACT+len(data) <= SWEEP, len(data); return data


def sweep_code():
    """a0 the maker's character index: every live item task under his technique slot groups 0..4 (task class =
    gEftShotClass[type + 1] item class of that slot's definition) is ended (BtlTask_SetDead; the groups and the
    slots stay). The technique events are per fighter, so an earlier technique caught in its charge by the tag call
    would otherwise be started, fired and ended by the scene's own ball. Receipt: swept = count, swept_mask = slots."""
    a = Assembler(SWEEP); _enter(a); a.move(16, 4); a.li(17, STATE); a.move(19, 0); a.move(20, 0); a.move(21, 0)
    a.label('slot'); a.move(4, 16); a.move(5, 21); a.call(RECORD_OF()); a.move(22, 2)
    a.branch(4, 22, 0, 'next'); a.lw(8, 22, 0x24); a.branch(4, 8, 0, 'next')
    a.i(32, 8, 8, 0xD); a.addiu(8, 8, 1); a.i(11, 9, 8, 11); a.branch(4, 9, 0, 'next')       # row type + 1, 0..10
    a.r(0, 9, 0, 8, 3); a.r(0, 10, 0, 8, 2); a.r(0x21, 9, 9, 10); a.li(10, SHOT_CLASS()+4); a.r(0x21, 9, 9, 10)
    a.lw(23, 9); a.branch(4, 23, 0, 'next')
    a.lw(8, 22, 0x28); a.branch(4, 8, 0, 'next'); a.lw(8, 8, 0x24); a.branch(4, 8, 0, 'next')
    a.lw(18, 8, 4); a.li(24, 16)                                                           # head; at most 16 tasks
    a.label('task'); a.branch(4, 18, 0, 'next')
    a.lw(25, 18, 0x30); a.lw(8, 18, 0x28); a.branch(5, 8, 23, 'skip')
    a.move(4, 18); a.call(RETIRE()); a.addiu(19, 19, 1)
    a.li(8, 1); a.r(4, 8, 21, 8); a.r(0x25, 20, 20, 8)                                     # sllv: mask |= 1 << slot
    a.label('skip'); a.move(18, 25); a.addiu(24, 24, -1); a.branch(5, 24, 0, 'task')
    a.label('next'); a.addiu(21, 21, 1); a.i(11, 8, 21, 5); a.branch(5, 8, 0, 'slot')
    a.sw(19, 17, S['swept']); a.sw(20, 17, S['swept_mask'])
    _leave(a)
    data = a.finish(); assert SWEEP+len(data) <= STATE, len(data); return data


def anchor_code():
    """a0 the blast's work, a1 its stage (gather .. flying), the plan ball live. The anchor: both palms' midpoint
    while the hands hold the ball together (until they part after having met), the throwing palm after that and
    from the throw on. The ball's centre: the anchor moved LIFT ball radii away from the chest (it rests on the
    palms, outside the body). Every emitter node slot of the blast is that centre (slots frozen: the native node
    pass leaves them alone), so the charge gathers there and the FIRE starts from it (muzzle = slot 1). At the
    throw the offset from the plan ball is kept (rel, dx); in flight the target (tx) is the plan ball plus that
    offset fading out by the sphere's end tick, so the throw leaves the hand without a jump and joins the plan's
    path. Receipts: hand (mode 0 / 1 both hands, 2 one), hx = the anchor, cx = the centre."""
    import tag_plan_engine as E
    import tag_rush_scene as scene
    from tag_plan_engine import lf, sf, add, sub, mul, div, sqrt, lt, bt, bf, const, itof
    a = Assembler(ANCHOR); _enter(a); a.move(16, 4); a.move(23, 5); a.li(17, STATE)
    a.lw(22, 17, S['model'])
    for reg, bone in ((18, PALM), (19, OTHER_PALM), (20, CHEST)):
        a.lw(reg, 22, 3436+4*bone); a.li(9, 0x100000); a.r(0x23, 8, reg, 9)
        a.li(9, 0x7F00000); a.r(0x2B, 9, 8, 9); a.branch(4, 9, 0, 'done')
    for k in range(3):
        lf(a, k, 18, 64+4*k); lf(a, 3+k, 19, 64+4*k); lf(a, 6+k, 20, 64+4*k)
    sub(a, 9, 0, 3); mul(a, 10, 9, 9); sub(a, 9, 1, 4); mul(a, 9, 9, 9); add(a, 10, 10, 9)
    sub(a, 9, 2, 5); mul(a, 9, 9, 9); add(a, 10, 10, 9)                                 # f10 = palm distance^2
    a.lw(21, 17, S['hand']); a.i(10, 9, 23, STAGES['throw']); a.branch(5, 9, 0, 'charge')
    a.li(21, 2); a.jump('moded')
    a.label('charge'); a.li(9, 1); a.branch(5, 21, 0, 'met')
    const(a, 11, TOGETHER*TOGETHER); lt(a, 10, 11); bf(a, 'moded'); a.li(21, 1); a.jump('moded')
    a.label('met'); a.branch(5, 21, 9, 'moded')
    const(a, 11, APART*APART); lt(a, 11, 10); bf(a, 'moded'); a.li(21, 2)
    a.label('moded'); a.sw(21, 17, S['hand']); a.li(9, 2); a.branch(4, 21, 9, 'one')
    const(a, 11, .5)
    for k in range(3): add(a, k, k, 3+k); mul(a, k, k, 11)
    a.label('one')
    for k in range(3): sf(a, k, 17, S['hx']+4*k); sub(a, 6+k, k, 6+k)
    mul(a, 9, 6, 6); mul(a, 10, 7, 7); add(a, 9, 9, 10); mul(a, 10, 8, 8); add(a, 9, 9, 10)
    const(a, 10, 1e-6); lt(a, 10, 9); bt(a, 'away')
    const(a, 6, 0.); const(a, 7, -1.); const(a, 8, 0.); const(a, 9, 1.); a.jump('lift')
    a.label('away'); sqrt(a, 9, 9)
    a.label('lift'); a.lw(24, 17, S['ball']); lf(a, 10, 24, E.BALL['r']); const(a, 11, LIFT); mul(a, 10, 10, 11)
    div(a, 10, 10, 9)
    for k in range(3): mul(a, 6+k, 6+k, 10); add(a, k, k, 6+k); sf(a, k, 17, S['cx']+4*k)
    # every node slot (n[6][2] and c[6]: 18 nodes of 0x20, position at +0x10), the slots resolved and frozen
    a.addiu(8, 16, 0x380); a.li(10, 18); a.li(9, 0x3F800000)
    a.label('nodes'); sf(a, 0, 8, 0); sf(a, 1, 8, 4); sf(a, 2, 8, 8); a.sw(9, 8, 12)
    a.addiu(8, 8, 0x20); a.addiu(10, 10, -1); a.branch(5, 10, 0, 'nodes')
    a.lw(8, 16, 0x360); a.i(13, 8, 8, 0x1555); a.sw(8, 16, 0x360)
    # the throw: the offset from the plan ball; in flight: the target
    a.li(10, scene.STATE); a.lw(10, 10, scene.S['ticks'])
    a.li(9, STAGES['throw']); a.branch(5, 23, 9, 'flight')
    a.sw(10, 17, S['rel'])
    for k in range(3): lf(a, 3, 24, E.BALL['x']+4*k); sub(a, 3, k, 3); sf(a, 3, 17, S['dx']+4*k)
    a.jump('done')
    a.label('flight'); a.li(9, STAGES['flying']); a.branch(5, 23, 9, 'done')
    a.lw(11, 17, S['rel']); a.lw(12, 17, S['impact']); a.r(0x23, 10, 10, 11); a.r(0x23, 12, 12, 11)
    a.r(0x2A, 9, 10, 0); a.branch(4, 9, 0, 'elapsed'); a.move(10, 0)
    a.label('elapsed'); const(a, 4, 0.); a.r(0x2A, 9, 10, 12); a.branch(4, 9, 0, 'faded')
    itof(a, 5, 10); itof(a, 6, 12); div(a, 5, 5, 6); const(a, 4, 1.); sub(a, 4, 4, 5)
    a.label('faded')
    for k in range(3):
        lf(a, 5, 24, E.BALL['x']+4*k); lf(a, 6, 17, S['dx']+4*k); mul(a, 6, 6, 4); add(a, 5, 5, 6)
        sf(a, 5, 17, S['tx']+4*k)
    a.label('done'); _leave(a)
    data = a.finish(); assert ANCHOR+len(data) <= STATE, len(data); return data


def pieces():
    cls = struct.pack('<6I', UPDATE, INIT(), DTOR, POST(), RESET(), NOP())
    cls0 = struct.pack('<6I', UPDATE, BLAST_INIT(), DTOR, BLAST_POST(), BLAST_RESET(), BLAST_DRAW())
    return [(SPAWN, spawn_code()), (UPDATE, update_code()), (DTOR, dtor_code()), (STOP, stop_code()),
            (CLASS, cls), (CLASS0, cls0), (IMPACT, impact_code()), (SWEEP, sweep_code()), (ANCHOR, anchor_code()),
            (STATE, struct.pack('<I', MAGIC)+bytes(END-STATE-4))]


def mutable_ranges():
    return [(STATE, END)]
