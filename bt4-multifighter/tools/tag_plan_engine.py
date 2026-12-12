"""The plan player: guest code that performs a compiled tag attack plan (tag_plan_compile).

A plan-driven variant is one phase of the ordinary tag scene (tag_rush_scene) whose descriptor carries
FLAG. The scene keeps consent, the start checks, cancellation and refunds, pause, camera routing and the
hand-back; by that flag it hands the presentation to the routines below:

  CHECK     start check: is there a valid plan for this variant on this disc's tick rate?
  ENTER     phase entry: place the scene in the arena and over the terrain, reset the player
  CLOCK     before the scene clock advances: hold it during a hitstop
  POSE      per fighter and tick: pick the clip segment, cross-fade into it, set its frame, place the root
  SEPARATE  after the three poses: push overlapping bodies apart
  CAMERA    the sampled camera: tracked bones, look-at with roll, shake; writes the private scene camera
  CUES      the cue schedule: hits, sounds, voices, beams, burst, shake, hitstop, flash, effect verbs
  STOP      scene end or cancel: stop every effect verb, release the player

Own-bank animations are played with the game's own animation helpers (no clip data in the pack); donor
clips are decoded and retargeted as the old endings do. Joins use the model's native pose blend, started
on the pose that is on screen. One clock: the scene's phase ticks (frame = ticks*60/ACTOR_HZ).
"""
import math
import struct

from native_map import A, ACTOR_HZ
from prototype import Assembler
import beam_struggle as fp
import fusion_partner_lifecycle as full
import tag_team_rush as tag
import tag_plan as plan_format
import tag_plan_compile as compiled
import tag_plan_nelson as nelson_attach
import tag_plan_bigball as bigball
import tag_plan_realbomb as realbomb
from tag_plan_compile import H, P, G, Q, RR, CR

BASE, END = 0x06E20000, 0x06E60000
CHECK, ENTER, CLOCK, POSE, ROOT = BASE, BASE+0x200, BASE+0x1000, BASE+0x1100, BASE+0x3000
SEPARATE, CAMERA, CUES, FIT = BASE+0x4000, BASE+0x5000, BASE+0x6200, BASE+0x7500
PLACEAT, FITSOLVE = BASE+0x7580, BASE+0x7800
FRONT, FRONT_END = BASE+0x2200, BASE+0x2800     # in the room after POSE
GROUNDCLAMP, GROUNDCLAMP_END = FRONT_END, ROOT   # attackers' bodies kept above the real terrain (after SEPARATE)
BODY_TABLE, NOISE, VERBS = BASE+0x8C00, BASE+0x8C80, BASE+0x8D00
SPOT, BEAMGEO, SELECT, PAIRS, PAIRS_END = BASE+0x9000, BASE+0x9400, BASE+0x9C00, BASE+0xA000, BASE+0xB000
FACE_TABLE, STOP, STOP_END = BASE+0xB000, BASE+0xB100, BASE+0xB800
STATE = BASE+0xB800
HEAD, HEAD_END = BASE+0xC000, BASE+0xE000
CODE_END = DATA = BASE+0xE000
# The second plan data range (tables spill into it once DATA..END is full). Free in both trees: the team menu
# block ends at 0x06660000 and BT4's model metadata starts at 0x067D0000 (notes/ENGINE2.md, reservations).
# The first 64 KB of the second range hold code that did not fit at BASE (the glowing balls).
CODE2, CODE2_END = 0x06680000, 0x06690000
NELSON = CODE2+0xC000                    # tag_plan_nelson's two routines, up to CODE2_END (nothing else is up there)
BALLS_STEP, GLOW_START, SPHERE_START, BALLS_DRAW, BALL_TABLE = CODE2, CODE2+0x1000, CODE2+0x1800, CODE2+0x2000, CODE2+0x3800
ROLE_MDL, ROLE_ID = CODE2+0x0800, CODE2+0x0B00
FUS_STEP, FUS_ENTER = CODE2+0xF700, CODE2+0x5700   # FUS_STEP after LIMBS_APPLY (BIGBALL owns 0x2C00..)
FUS_STOP, FUS_FX = CODE2+0x4A00, CODE2+0x3A00      # free gaps after CAMCLEAR / BALL_TABLE (BIGDATA owns 0xB400..)
REPAIR_GRP = CODE2+0x0880                          # between ROLE_MDL and ROLE_ID
FUSION_SCRATCH = 0x06660000     # 0x1A0C0-byte runtime-only charaWork for fusion BtlObj (never emitted statically)
ROWSTOP, CAMCLEAR, ANCHORCLEAR = CODE2+0x4000, CODE2+0x4400, CODE2+0x5000
HANDPOINT = CODE2+0x6000     # a point at the shooter's hands (beam muzzles, charge glows)
MUZZLEBONE = CODE2+0x6800    # the bone a plan beam's native context binds to (52, moved to the muzzle)
MUZZLE_BONE = 52             # a non-drawable contact marker of every rig
GRIPSTEP = CODE2+0x7000      # a full nelson's holder fitted to the held fighter (grip cue)
ATTACH_STEP = CODE2+0x7600   # attach cue (pin role's bone onto holder's bone)
DRAW_BALL = CODE2+0x8600     # single glowing ball / plasma Spirit Bomb / beam-tip cap drawer
BLASTCUE = CODE2+0xB000      # a sphere cue that is an energy blast: the shooter's own ki blast (fx verb `blast`)
BIGBALL = CODE2+0x2C00       # a big plan sphere (Spirit Bomb, thrown energy ball): tag_plan_bigball's main routine
BIGFX = CODE2+0x9E00         # tag_plan_bigball's effects and shared routines (after DRAW_BALL, before BLASTCUE)
BIGDATA = CODE2+0xB400       # tag_plan_bigball's tables (after BLASTCUE, before NELSON)
LIMBS_APPLY = CODE2+0xE000   # per-segment skeleton limb direction overrides (after NELSON)
GLOW_SLOT = GLOW_START+0x400
DATA2, END2 = 0x06690000, 0x067D0000
REALBOMB = END2-0x2000       # the last 8 KB of the second range: tag_plan_realbomb (the maker's own Spirit Bomb)
DATA3, END3 = 0x06280000, 0x06400000
RANGES = ((DATA, END), (DATA2, REALBOMB), (DATA3, END3))
assert (realbomb.BASE, realbomb.END) == (REALBOMB, END2)
FLAG = 0x400                # phase descriptor flag: this phase is a plan
LOOK_ROTATIONS = 0xD20      # BtlObj look block: node-2 quaternion, node 0x2E / 0x2F targets and weights (bobj_a.h)
MAGIC = 0x32455054          # 'TPE2'
ANCHOR_TURN = math.pi       # plan +Z points from the victim back toward the lead (the schema's contact convention)
ARENA_MARGIN = 130.         # plan roots stay this far inside the arena radius
MIN_SPATIAL = .7            # a plan wider / taller than the arena is shrunk at most this far (after sliding it)
CEILING_MARGIN = 20.
EYE_CLEARANCE = 5.          # the scene camera stays this far above the real terrain under it
TRACE_KEEP, TRACE_GAP = 25., 3.   # a stage object nearer the subject than this is ignored; the eye stops this short
BODY_CLEARANCE = 6.        # the eye stays this far from any fighter's pelvis, chest and head
LENS_NEAR = 5.             # a lens dolly never brings the eye nearer the look point than this (the native player's 5)
STAGE = A(0x2FEBE0)         # gBtlStage: +0x44 destructible object count, +0x48 the 0x50-byte objects
OBSTACLE_MAX, OBSTACLE_MARGIN, OBSTACLES = 260., 3., 128   # stage object spheres up to this radius are obstacles
ANCHOR_CLEAR, ANCHOR_PUSH, ANCHOR_PASSES = 40., 100., 3   # a scene starts at least this far outside a stage object's sphere (moved <= PUSH)
# Scene-row words the player owns (the same offsets as BT4's paired-beam director).
SEP, END_ROTATION, END_FACING = 448, 480, 496
E = dict(magic=0, plan=4, freeze=8, cursor=12, shake_left=16, shake_total=20, shake_strength=24, spatial=28,
         sin=32, cos=36, kxz=40, ky=44, fit=48, error=52, held=56, yaw=60,
         scale=64,          # + role*16: current, target, step per tick, ticks left
         beam=96,           # + role*4: 0 none, 2 charging, 1 firing (tag_rush_beam_audio follows it)
         role=112,          # + role*128: see T
         point=496, scratch=512,
         hold=544,          # (unused: SEPARATE reads the hold cues from the cue table)
         trail=556,         # + role*4: dash trails until this tick
         face=568,          # + role*4: tick a beam's facing started (0: none)
         aim=576,           # + role*32: see AIM
         spot=640,          # 16 bytes: a resolved target point
         look=656,          # + role*32: see LOOK
         voice=752,         # + role*8: a refused technique call retried until this tick, its line - TECH_LINE
         muzzle=768,        # + role*16: a beam's muzzle spot (word | MUZZLE_SET, offset xyz), see beam_muzzle
         front=800,         # + role*4: the pose's visible front relative to the root (radians), see FRONT
         facespot=816,      # + role*16: the facing window's target (spot word, offset xyz), from the facing cue
         faceoff=848,       # + role*4: tick the facing window started to ease out (0: not closing)
         color=864,         # + role*4: the beam colour the plan gives (r | g << 8 | b << 16; 0 = the fighter's own)
         balls=880,         # BALL_SLOTS glowing balls, see BALL
         diag=1392,
         grip=1408,         # 32 bytes: a `grip` cue in force (GRIP), or the nelson attach's root shift
         nel=1440,          # 32 bytes: a `nelson` cue in force (tag_plan_nelson.N)
         attach=1472,       # 72 bytes: an `attach` cue in force (AT)
         fus_rec=1544, fus_slot=1548, fus_id=1552, fus_obj=1556, fus_on=1560, fus_aura=1564)
# diag: draw passes with a ball, balls sent, charge glows started, spheres started
# A glowing ball: kind (0 free, 1 a sphere of the plan, 2 a charge glow), its source (sphere record / role), the
# world centre and radius in force, colour and core colour words, halo size (x radius, float), strength 0..1,
# start / end ticks; charge glows also keep their final size (float), bone (31, 45, 0 = between the palms, 255 =
# from the pose) and the tick the beam fires.
BALL = dict(kind=0, src=4, x=8, y=12, z=16, r=20, color=24, core=28, glow=32, alpha=36, t0=40, t1=44, size=48,
            bone=52, fire=56, rim=60)
# A big sphere (tag_plan_bigball) also keeps: size / bone / fire = its world velocity per tick, t0 = throw tick |
# start tick << 16, rim = its largest radius (float), core bits 25 / 26 = big / bomb style.
BALL_SIZE, BALL_SLOTS = 64, 8
CHARGE_SIZE, CHARGE_HALO, GLOW_FADE = 3., 2.5, max(1, round(6*ACTOR_HZ/30.))
BALL_SEGMENTS = 48
# Big spheres (largest radius >= tag_plan_bigball.BIG_FROM) are drawn by tag_plan_bigball (BIGBALL / BIGFX).
AT = dict(t0=0, t1=4, ease=8, rel=12, to=16, bone=20, at=24, active=28,
          ox=32, oy=36, oz=40, role=44, rx=48, ry=52, rz=56, sx=60, sy=64, sz=68)
GOLD = 255 | 180 << 8 | 32 << 16
# Per role: the segment being played and its time mapping, the terrain under the fighter, and the contact
# fit in force (the shift before it, its own shift, wind-up start, contact, release window; plan frames).
T = dict(seg=0, kind=4, loaded=8, flags=12, f0=16, v1=20, tmid=24, fmid=28, v2=32, lo=36, hi=40,
         floor_x=44, floor_z=48, floor_y=52, floor_state=56, at=60,
         fit_prev=64, fit_shift=76, fit_at0=88, fit_atc=92, fit_rel0=96, fit_rel1=100, bone=104, fit_on=108,
         weapon=112,        # weapon: the tick a `weapon` cue's window ends (0: none)
         gc_lift=116, gc_clear=120, gc_worst=124)   # GROUNDCLAMP record: lift this tick, clearance after it, worst depth
ROLE_SHIFT = 7
STATE_SIZE = 0x660
MUZZLE_SET = 0x80000000
VOICE_RETRY = ACTOR_HZ//2   # a refused technique call is tried again every tick for this long (later it would
                            # no longer go with its technique, so it is dropped)
TECH_LINE = 0x53            # the first technique call line (slot 0); slot s = TECH_LINE + 2*s (+1 second part)
# A head look per role (24 bytes): target word, offset xyz, last tick, first tick.
LOOK = dict(spot=0, ox=4, oy=8, oz=12, until=16, since=20, yaw=24, pitch=28)   # yaw/pitch: the turn in force
# Per attacker: the beam's target and travel (from a beam_aim cue). spot = role | bone << 8 (role 3 = a fixed point)
# with the muzzle bone << 16; offset in anchor axes; travel / delay ticks; through; set: 1 when the row is in force.
AIM = dict(spot=0, ox=4, oy=8, oz=12, travel=16, fire=20, through=24, set=28)
FACE_TICKS = max(1, round(8*ACTOR_HZ/30.))   # a beam's facing eases in / out over 8 plan frames (previz FACE_EASE)
FACE_STEEP = math.radians(75.)  # a target steeper than this above / below: the plan's yaw and pitch stay
PITCH_MIN, PITCH_SHARE, PITCH_AUTHORED = math.radians(20.), .6, math.radians(30.)   # lean toward a raised / lowered target
CHEST_HEIGHT = 12.          # the chest above the root (plan units, height-scaled): where the elevation is measured from
FRONT_BACK, FRONT_TWIST, FRONT_STEP = math.radians(150.), math.radians(80.), math.radians(6.)
TURN = 2*math.pi
NONE = 0xFFFFFFFF
ALIAS_MARK = 0x10000
# Body sampling for the overlap guard: pelvis, chest, head, knees, ankles, elbows, wrists (bone, radius at
# model scale 1), as BT4's paired scenes use.
BODY = ((2, 2.8), (17, 3.), (47, 2.4), (10, 1.4), (14, 1.4), (11, 1.2), (15, 1.2), (20, 1.2), (34, 1.2), (21, 1.), (35, 1.))
CLEARANCE, SEPARATION_DECAY, SEPARATION_LIMIT = .35, .97, 24.
# Against the victim only the torso counts (pelvis, chest, head), a little slimmer: a striking limb is
# meant to reach it, and a fitted strike keeps the chests FIT_BODY_GAP apart.
TORSO_BONES, TORSO_SCALE = 3, .85
VERB_NAMES = plan_format.FX_VERBS+('stop_all',)
# Diagnostics: tag CONTROL end_check values of the gates below.
CHECKS = dict(enter=20, pose=21, separate=22, cues=23, camera=24)
ERRORS = dict(plan=1, bounds=2, segment=3, retarget=4, root=5, camera=6, beam=7)


def lf(a, f, base, off): a.i(49, f, base, off)
def sf(a, f, base, off): a.i(57, f, base, off)
def add(a, d, s, t): fp.fop(a, 0, d, s, t)
def sub(a, d, s, t): fp.fop(a, 1, d, s, t)
def mul(a, d, s, t): fp.fop(a, 2, d, s, t)
def div(a, d, s, t): fp.fop(a, 3, d, s, t)
def sqrt(a, d, s): fp.fop(a, 4, d, s, s)          # the EE reads Ft
def mov(a, d, s): fp.fop(a, 6, d, s)
def lt(a, s, t): fp.fop(a, 0x34, 0, s, t)         # condition = f[s] < f[t]
def le(a, s, t): fp.fop(a, 0x36, 0, s, t)
def bt(a, label): a.branch(17, 8, 1, label)
def bf(a, label): a.branch(17, 8, 0, label)
def itof(a, f, r): fp.mtc1(a, r, f); fp.cvt_s_w(a, f, f)
def const(a, f, value, temp=8): fp.fconst(a, f, value, temp=temp)
def lhu(a, rt, rs, off): a.i(37, rt, rs, off)


def lf16(a, f, base, off, unit, bias=0., scratch=9, temp=8):
    """f = the unsigned 16-bit table field * unit - bias. FPR `scratch` and GPR `temp` are lost."""
    lhu(a, temp, base, off); itof(a, f, temp); const(a, scratch, unit, temp=temp); mul(a, f, f, scratch)
    if bias: const(a, scratch, bias, temp=temp); sub(a, f, f, scratch)


def lf_angle(a, f, base, off, scratch=9, temp=8): lf16(a, f, base, off, compiled.ANGLE_UNIT, math.pi, scratch, temp)
def lf_weight(a, f, base, off, scratch=9, temp=8): lf16(a, f, base, off, compiled.WEIGHT_UNIT, 0., scratch, temp)


def fail(a, name):
    """Record why the player gave up (diagnostics only); t0/t1."""
    a.li(8, STATE); a.li(9, ERRORS[name]); a.sw(9, 8, E['error'])


def verb_table():
    """Entry addresses of the effect verbs, in VERB_NAMES order; 0 = not installed (the cue is skipped)."""
    try: import tag_fx_verbs
    except ImportError: verbs = {}
    else: verbs = dict(tag_fx_verbs.VERBS)
    return struct.pack('<%dI' % len(VERB_NAMES), *(verbs.get(name, 0) for name in VERB_NAMES))


def noise_table():
    """Sixteen fixed unit offsets for the camera shake (deterministic, no random source)."""
    rows = []
    for index in range(16):
        angle = index*2.399963          # the golden angle spreads consecutive ticks apart
        radius = 1. if index % 2 == 0 else .6
        rows.append(struct.pack('<2f', radius*math.cos(angle), radius*math.sin(angle)))
    return b''.join(rows)


def body_table():
    return b''.join(struct.pack('<If', bone, radius) for bone, radius in BODY)




def emit_lock(a, model, state, done):
    """After a pose is sampled: a locked root. The clip moves the body, never the fighter. Donor clips were
    pinned when packed; an own clip is pinned here: bone 0 to its bind translation, bone 2 keeps only its
    height. t0..t4; defines `done` at its end."""
    a.lw(8, state, T['kind']); a.li(9, compiled.OWN); a.branch(5, 8, 9, done)
    a.lw(8, state, T['flags']); a.i(12, 8, 8, compiled.FREE_ROOT); a.branch(5, 8, 0, done)
    a.lw(10, model, 3436); full.pointer(a, 10, 160, done, temp=8, test=9)
    a.lw(11, model, 68); full.pointer(a, 11, 64, done, temp=8, test=9)
    for off in (0, 4, 8): a.lw(8, 11, 48+off); a.sw(8, 10, 144+off)
    a.li(12, 8)
    a.label(done+'_part'); lhu(a, 8, 11, 10); a.li(9, 2); a.branch(4, 8, 9, done+'_body')
    lhu(a, 8, 11, 6); a.branch(5, 8, 0, done); a.lw(8, 11); a.i(11, 9, 8, 64); a.branch(5, 9, 0, done)
    a.r(0x21, 11, 11, 8); full.pointer(a, 11, 64, done, temp=8, test=9)
    a.addiu(12, 12, -1); a.branch(5, 12, 0, done+'_part'); a.jump(done)
    a.label(done+'_body'); a.lw(10, model, 3436+4*2); full.pointer(a, 10, 160, done, temp=8, test=9)
    for off in (0, 8): a.lw(8, 11, 48+off); a.sw(8, 10, 144+off)
    a.label(done)


def emit_smooth(a, f, t1, t2):
    """f = f*f*(3-2f); FPRs t1, t2 and GPR t0."""
    mul(a, t1, f, f); const(a, t2, 2.); mul(a, t2, t2, f); const(a, f, 3.); sub(a, t2, f, t2); mul(a, f, t1, t2)


def emit_fit_offset(a, st, s_reg, out, name):
    """The contact-fit root shift in force on this tick -> three floats at sp+out.

    It eases in from the shift before it over the wind-up, holds from the contact, and is given back over
    the release window (rel1 0 = held until the next fitted strike takes over). t0..t3, f6..f9, f15..f17."""
    import tag_rush_scene as scene
    S = scene.S
    for reg in (15, 16, 17): const(a, reg, 0.)
    a.lw(8, st, T['fit_on']); a.branch(4, 8, 0, name+'_set')
    a.lw(9, s_reg, S['ticks']); a.li(8, 60); a.r(0x19, 0, 9, 8); a.r(0x12, 9, 0, 0)
    a.lw(10, st, T['fit_atc']); a.li(8, ACTOR_HZ); a.r(0x19, 0, 10, 8); a.r(0x12, 10, 0, 0)
    a.r(0x2B, 8, 9, 10); a.branch(4, 8, 0, name+'_after')
    a.lw(11, st, T['fit_at0']); a.li(8, ACTOR_HZ); a.r(0x19, 0, 11, 8); a.r(0x12, 11, 0, 0)
    const(a, 6, 1.); a.r(0x2B, 8, 11, 10); a.branch(4, 8, 0, name+'_in')
    const(a, 6, 0.); a.r(0x2B, 8, 11, 9); a.branch(4, 8, 0, name+'_in')
    a.r(0x23, 8, 9, 11); itof(a, 6, 8); a.r(0x23, 8, 10, 11); itof(a, 7, 8); div(a, 6, 6, 7); emit_smooth(a, 6, 7, 8)
    a.label(name+'_in')
    for k, reg in enumerate((15, 16, 17)):
        lf(a, 7, st, T['fit_prev']+4*k); lf(a, 8, st, T['fit_shift']+4*k); sub(a, 8, 8, 7); mul(a, 8, 8, 6); add(a, reg, 7, 8)
    a.jump(name+'_set')
    a.label(name+'_after'); a.lw(11, st, T['fit_rel1']); a.branch(4, 11, 0, name+'_hold')
    a.lw(10, st, T['fit_rel0']); a.li(8, ACTOR_HZ); a.r(0x19, 0, 10, 8); a.r(0x12, 10, 0, 0)
    a.r(0x2B, 8, 9, 10); a.branch(5, 8, 0, name+'_hold')
    a.li(8, ACTOR_HZ); a.r(0x19, 0, 11, 8); a.r(0x12, 11, 0, 0)
    a.r(0x2B, 8, 9, 11); a.branch(5, 8, 0, name+'_out')
    a.sw(0, st, T['fit_on']); a.jump(name+'_set')
    a.label(name+'_out'); a.r(0x23, 8, 9, 10); itof(a, 6, 8); a.r(0x23, 8, 11, 10); itof(a, 7, 8); div(a, 6, 6, 7)
    emit_smooth(a, 6, 7, 8); const(a, 7, 1.); sub(a, 6, 7, 6)
    for k, reg in enumerate((15, 16, 17)): lf(a, 7, st, T['fit_shift']+4*k); mul(a, reg, 7, 6)
    a.jump(name+'_set')
    a.label(name+'_hold')
    for k, reg in enumerate((15, 16, 17)): lf(a, reg, st, T['fit_shift']+4*k)
    a.label(name+'_set')
    for k, reg in enumerate((15, 16, 17)): sf(a, reg, 29, out+4*k)


def place_at_code():
    """a0 role, a1 tick, a2 out -> out = that role's root on that tick (x, y, z in the world, yaw), as ROOT
    places it apart from the terrain clamps and a contact fit. Leaf: t0..t7 and f0..f7 only."""
    import tag_rush_scene as scene
    S = scene.S
    a = Assembler(PLACEAT); a.li(8, STATE); a.li(9, scene.STATE); a.lw(10, 8, E['plan'])
    a.lw(11, 10, P['samples']); a.r(0x2B, 12, 5, 11); a.branch(5, 12, 0, 'inside'); a.addiu(5, 11, -1)
    a.label('inside'); a.r(0, 11, 0, 5, 4); a.r(0, 12, 0, 5, 2); a.r(0x21, 11, 11, 12)
    a.r(0, 12, 0, 4, 2); a.r(0x21, 12, 12, 10); a.lw(12, 12, P['roots'])
    a.r(0x21, 11, 11, 12)
    a.r(0, 12, 0, 4, 9); a.li(13, scene.ROWS); a.r(0x21, 12, 12, 13)
    a.r(0, 13, 0, 4, ROLE_SHIFT); a.r(0x21, 13, 13, 8); a.addiu(13, 13, E['role'])
    lf(a, 0, 11, RR['x']); lf(a, 2, 11, RR['z']); lf(a, 3, 8, E['kxz']); mul(a, 0, 0, 3); mul(a, 2, 2, 3)
    lf(a, 4, 8, E['cos']); lf(a, 5, 8, E['sin'])
    mul(a, 6, 0, 4); mul(a, 7, 2, 5); add(a, 6, 6, 7); lf(a, 7, 9, S['origin']); add(a, 6, 6, 7)
    lf(a, 7, 12, SEP); add(a, 6, 6, 7); sf(a, 6, 6, 0)
    mul(a, 6, 2, 4); mul(a, 7, 0, 5); sub(a, 6, 6, 7); lf(a, 7, 9, S['origin']+8); add(a, 6, 6, 7)
    lf(a, 7, 12, SEP+8); add(a, 6, 6, 7); sf(a, 6, 6, 8)
    lf(a, 0, 8, E['ky']); lf(a, 1, 9, S['origin']+4); lf_weight(a, 2, 11, RR['floor'], scratch=3, temp=14)
    lf(a, 3, 10, P['ground']); mul(a, 3, 3, 0); add(a, 3, 3, 1)
    a.lw(14, 13, T['floor_state']); a.li(15, 1); a.branch(5, 14, 15, 'floor'); lf(a, 3, 13, T['floor_y'])
    a.label('floor'); const(a, 4, 1., temp=14); sub(a, 4, 4, 2); mul(a, 4, 4, 1)
    lf(a, 5, 11, RR['y']); mul(a, 5, 5, 0); add(a, 4, 4, 5); mul(a, 5, 2, 3); add(a, 4, 4, 5); sf(a, 4, 6, 4)
    lf_angle(a, 0, 11, RR['yaw'], scratch=2, temp=14); lf(a, 1, 8, E['yaw']); add(a, 0, 0, 1); sf(a, 0, 6, 12)
    a.jr()
    data = a.finish(); assert PLACEAT+len(data) <= FITSOLVE, len(data); return data


def fit_solve_code():
    """a0 role, a1 its capture row, a2 the entered strike's segment row. A fitted strike: measure the
    striking limb on the real posed model at the clip's hit frame, find where both fighters' roots are
    on the contact frame, and store the root shift that ends the limb FIT_GAP from the target's torso
    with the chests at least FIT_BODY_GAP apart, at most FIT_CAP long. A fit that cannot be solved is
    left out (the strike plays where the root keys put it)."""
    import tag_rush_scene as scene
    S, R = scene.S, scene.R
    REACH, CHEST, ROOTC, TARGET, PREV, LP, MINE, QV, THEIRS, SAVE, TRIG, SHIFT, GAPV = range(0x300, 0x3D0, 0x10)
    a = Assembler(FITSOLVE); tag.save(a); a.move(20, 4); a.move(21, 5); a.move(19, 6); a.li(16, STATE); a.li(17, scene.STATE)
    a.lw(8, 16, E['magic']); a.li(9, MAGIC); a.branch(5, 8, 9, 'done')
    a.lw(18, 16, E['plan']); a.lw(22, 21, R['actor'])
    a.move(4, 20); a.call(ROLE_MDL); a.move(23, 2)
    a.r(0, 8, 0, 20, ROLE_SHIFT); a.r(0x21, 30, 16, 8); a.addiu(30, 30, E['role'])
    emit_fit_offset(a, 30, 17, PREV, 'now')
    # The limb end and the chest at the hit frame, on the real posed model (the blend left out).
    a.lw(8, 23, 3192); a.sw(8, 29, SAVE); a.lw(8, 23, 3204); a.sw(8, 29, SAVE+4)
    a.lw(8, 30, T['fmid']); a.sw(8, 23, 3192); a.sw(0, 23, 3204)
    a.move(4, 23); a.call(A(0x24C958)); emit_lock(a, 23, 30, 'probe')
    a.move(4, 23); a.call(A(0x24E2B0)); a.move(4, 23); a.call(A(0x24E3F8))
    a.lw(8, 29, SAVE); a.sw(8, 23, 3192); a.lw(8, 29, SAVE+4); a.sw(8, 23, 3204)
    a.lw(8, 30, T['bone']); a.branch(5, 8, 0, 'limb'); a.li(8, 21)
    a.label('limb'); a.i(11, 9, 8, 59); a.branch(4, 9, 0, 'done')
    a.r(0, 8, 0, 8, 2); a.r(0x21, 8, 8, 23); a.lw(10, 8, 3436); full.pointer(a, 10, 80, 'done', temp=8, test=9)
    a.lw(11, 23, 3436+4*17); full.pointer(a, 11, 80, 'done', temp=8, test=9)
    for k in range(3):
        lf(a, 1, 23, 2384+4*k); lf(a, 0, 10, 64+4*k); sub(a, 0, 0, 1); sf(a, 0, 29, REACH+4*k)
        lf(a, 0, 11, 64+4*k); sub(a, 0, 0, 1); sf(a, 0, 29, CHEST+4*k)
    scene.finite(a, 29, (REACH, REACH+4, REACH+8, CHEST, CHEST+4, CHEST+8), 'done')
    # Into the fighter's own root space: undo its present yaw.
    lf(a, 12, 23, 2404); a.call(A(0x11F588)); sf(a, 0, 29, TRIG)
    lf(a, 12, 23, 2404); a.call(A(0x11F620)); sf(a, 0, 29, TRIG+4)
    lf(a, 4, 29, TRIG+4); lf(a, 5, 29, TRIG)
    for vec in (REACH, CHEST):
        lf(a, 0, 29, vec); lf(a, 2, 29, vec+8)
        mul(a, 6, 0, 4); mul(a, 7, 2, 5); sub(a, 6, 6, 7); sf(a, 6, 29, vec)
        mul(a, 6, 2, 4); mul(a, 7, 0, 5); add(a, 6, 6, 7); sf(a, 6, 29, vec+8)
    # Both roots on the contact frame.
    a.lw(8, 19, G['atc']); a.li(9, ACTOR_HZ); a.r(0x19, 0, 8, 9); a.r(0x12, 8, 0, 0)
    a.li(9, 60); a.r(0x1B, 0, 8, 9); a.r(0x12, 8, 0, 0); a.sw(8, 29, SAVE+8)
    a.move(4, 20); a.move(5, 8); a.addiu(6, 29, ROOTC); a.call(PLACEAT)
    a.lw(8, 30, T['flags']); a.r(2, 8, 0, 8, 8); a.i(12, 8, 8, 3); a.i(11, 9, 8, 3); a.branch(4, 9, 0, 'done')
    a.branch(4, 8, 20, 'done'); a.sw(8, 29, SAVE+12)
    a.move(4, 8); a.lw(5, 29, SAVE+8); a.addiu(6, 29, TARGET); a.call(PLACEAT)
    lf(a, 12, 29, ROOTC+12); a.call(A(0x11F588)); sf(a, 0, 29, TRIG)
    lf(a, 12, 29, ROOTC+12); a.call(A(0x11F620)); sf(a, 0, 29, TRIG+4)
    lf(a, 4, 29, TRIG+4); lf(a, 5, 29, TRIG)
    for vec, out, shifted in ((REACH, LP, True), (CHEST, MINE, False)):
        lf(a, 0, 29, vec); lf(a, 1, 29, vec+4); lf(a, 2, 29, vec+8)
        mul(a, 6, 0, 4); mul(a, 7, 2, 5); add(a, 6, 6, 7); lf(a, 7, 29, ROOTC); add(a, 6, 6, 7)
        if shifted: lf(a, 7, 29, PREV); add(a, 6, 6, 7)
        sf(a, 6, 29, out)
        lf(a, 7, 29, ROOTC+4); add(a, 6, 1, 7)
        if shifted: lf(a, 7, 29, PREV+4); add(a, 6, 6, 7)
        sf(a, 6, 29, out+4)
        mul(a, 6, 2, 4); mul(a, 7, 0, 5); sub(a, 6, 6, 7); lf(a, 7, 29, ROOTC+8); add(a, 6, 6, 7)
        if shifted: lf(a, 7, 29, PREV+8); add(a, 6, 6, 7)
        sf(a, 6, 29, out+8)
    # The target's torso (chest, pelvis, head as posed now) carried to its root on the contact frame;
    # the point nearest to the limb end is the one to reach.
    a.lw(4, 29, SAVE+12); a.call(ROLE_MDL); a.move(25, 2)
    full.pointer(a, 25, 0x1700, 'done', temp=8, test=9)
    for off in (0, 4, 8): a.lw(8, 29, TARGET+off); a.sw(8, 29, THEIRS+off)
    const(a, 10, 1e18); a.move(24, 0)
    for index, bone in enumerate((17, 3, 47)):
        skip = f'torso{index}'
        a.lw(10, 25, 3436+4*bone); a.i(12, 9, 10, 3); a.branch(5, 9, 0, skip)
        a.li(9, 0x100000); a.r(0x2B, 9, 10, 9); a.branch(5, 9, 0, skip)
        const(a, 9, 0.)
        for k in range(3):
            lf(a, 0, 10, 64+4*k); lf(a, 1, 25, 2384+4*k); sub(a, 0, 0, 1); lf(a, 1, 29, TARGET+4*k); add(a, 0, 0, 1)
            sf(a, 0, 29, GAPV+4*k); lf(a, 1, 29, LP+4*k); sub(a, 1, 0, 1); mul(a, 1, 1, 1); add(a, 9, 9, 1)
        if bone == 17:
            for off in (0, 4, 8): a.lw(8, 29, GAPV+off); a.sw(8, 29, THEIRS+off)
        lt(a, 9, 10); bf(a, skip); mov(a, 10, 9); a.li(24, 1)
        for off in (0, 4, 8): a.lw(8, 29, GAPV+off); a.sw(8, 29, QV+off)
        a.label(skip)
    a.branch(4, 24, 0, 'done')
    # shift = the shift in force + (q - limb) * (1 - gap/distance)
    sqrt(a, 10, 10); const(a, 0, .001); lt(a, 10, 0); bt(a, 'done')
    const(a, 0, plan_format.FIT_GAP); sub(a, 0, 10, 0); div(a, 0, 0, 10)
    for k in range(3):
        lf(a, 1, 29, QV+4*k); lf(a, 2, 29, LP+4*k); sub(a, 1, 1, 2); mul(a, 1, 1, 0)
        lf(a, 2, 29, PREV+4*k); add(a, 1, 1, 2); sf(a, 1, 29, SHIFT+4*k)
    # The bodies: chest to chest at least the body gap, pushed apart horizontally.
    const(a, 9, 0.)
    for k in range(3):
        lf(a, 0, 29, MINE+4*k); lf(a, 1, 29, SHIFT+4*k); add(a, 0, 0, 1); lf(a, 1, 29, THEIRS+4*k); sub(a, 0, 0, 1)
        sf(a, 0, 29, GAPV+4*k); mul(a, 1, 0, 0); add(a, 9, 9, 1)
    sqrt(a, 9, 9); const(a, 0, plan_format.FIT_BODY_GAP); lt(a, 9, 0); bf(a, 'apart')
    lf(a, 1, 29, GAPV); lf(a, 2, 29, GAPV+8); mul(a, 3, 1, 1); mul(a, 4, 2, 2); add(a, 3, 3, 4); sqrt(a, 3, 3)
    const(a, 4, .01); lt(a, 3, 4); bt(a, 'apart')
    sub(a, 0, 0, 9); const(a, 4, .2); add(a, 0, 0, 4); div(a, 0, 0, 3)
    lf(a, 4, 29, SHIFT); mul(a, 5, 1, 0); add(a, 4, 4, 5); sf(a, 4, 29, SHIFT)
    lf(a, 4, 29, SHIFT+8); mul(a, 5, 2, 0); add(a, 4, 4, 5); sf(a, 4, 29, SHIFT+8)
    a.label('apart'); const(a, 9, 0.)
    for k in range(3): lf(a, 0, 29, SHIFT+4*k); mul(a, 1, 0, 0); add(a, 9, 9, 1)
    sqrt(a, 9, 9); const(a, 0, plan_format.FIT_CAP); lt(a, 0, 9); bf(a, 'capped'); div(a, 0, 0, 9)
    for k in range(3): lf(a, 1, 29, SHIFT+4*k); mul(a, 1, 1, 0); sf(a, 1, 29, SHIFT+4*k)
    a.label('capped'); scene.finite(a, 29, (SHIFT, SHIFT+4, SHIFT+8), 'done')
    for off in (0, 4, 8):
        a.lw(8, 29, PREV+off); a.sw(8, 30, T['fit_prev']+off); a.lw(8, 29, SHIFT+off); a.sw(8, 30, T['fit_shift']+off)
    for row, state in (('at', 'fit_at0'), ('atc', 'fit_atc'), ('rel0', 'fit_rel0'), ('rel1', 'fit_rel1')):
        a.lw(8, 19, G[row]); a.sw(8, 30, T[state])
    a.li(8, 1); a.sw(8, 30, T['fit_on'])
    a.label('done'); tag.restore(a); a.jr()
    data = a.finish(); assert FITSOLVE+len(data) <= BODY_TABLE, len(data); return data


def check_code():
    """a0 variant -> v0 its plan record, or 0. Leaf; t0..t3 only."""
    a = Assembler(CHECK); a.move(2, 0)
    a.i(11, 8, 4, compiled.SLOTS); a.branch(4, 8, 0, 'done')
    a.li(8, DATA)
    for off, value in ((H['magic'], compiled.MAGIC), (H['revision'], compiled.REVISION), (H['hz'], ACTOR_HZ),
                       (H['slots'], compiled.SLOTS)):
        a.lw(9, 8, off); a.li(10, value); a.branch(5, 9, 10, 'done')
    a.r(0, 9, 0, 4, 2); a.r(0x21, 9, 9, 8); a.lw(9, 9, H['plans']); a.branch(4, 9, 0, 'done')
    a.i(12, 10, 9, 15); a.branch(5, 10, 0, 'done')
    a.li(10, DATA+compiled.HEADER_SIZE); a.r(0x2B, 11, 9, 10); a.branch(5, 11, 0, 'second')
    a.li(10, END-compiled.PLAN_SIZE); a.r(0x2B, 11, 10, 9); a.branch(4, 11, 0, 'inside')
    a.label('second'); a.li(10, DATA2); a.r(0x2B, 11, 9, 10); a.branch(5, 11, 0, 'third')
    a.li(10, END2-compiled.PLAN_SIZE); a.r(0x2B, 11, 10, 9); a.branch(4, 11, 0, 'inside')
    a.label('third'); a.li(10, DATA3); a.r(0x2B, 11, 9, 10); a.branch(5, 11, 0, 'done')
    a.li(10, END3-compiled.PLAN_SIZE); a.r(0x2B, 11, 10, 9); a.branch(5, 11, 0, 'done')
    a.label('inside')
    a.lw(10, 9, P['magic']); a.li(11, compiled.PLAN_MAGIC); a.branch(5, 10, 11, 'done')
    a.lw(10, 9, P['ticks']); a.addiu(11, 10, -1); a.i(11, 11, 11, 1000); a.branch(4, 11, 0, 'done')
    a.lw(11, 9, P['samples']); a.addiu(10, 10, 1); a.branch(5, 10, 11, 'done')
    a.move(2, 9)
    a.label('done'); a.jr()
    data = a.finish(); assert CHECK+len(data) <= ENTER; return data


def floor_query(a, vector, top, saved=0x3C0):
    """v0 = valid, f0 = terrain Y under the X/Z of the vector at sp+`vector`; f12 = `top` (an FPR holding
    the arena ceiling). The native query globals are kept. t0 scratch; every caller-saved FPR is lost."""
    import tag_rush_safety as safety
    assert len(fp.terrain.QUERY_GLOBALS) <= 8
    for i, off in enumerate(fp.terrain.QUERY_GLOBALS): a.lw(8, 28, off); a.sw(8, 29, saved+4*i)
    mov(a, 12, top); a.addiu(4, 29, vector); a.call(safety.QUERY)
    for i, off in enumerate(fp.terrain.QUERY_GLOBALS): a.lw(8, 29, saved+4*i); a.sw(8, 28, off)


def bounds(a, out, label):
    """out = the live arena bounds (radius, top Y, bottom Y), or branch to label."""
    import arena_bounds
    import tag_rush_scene as scene
    a.li(8, arena_bounds.STAGE); a.lw(out, 8); full.pointer(a, out, 68, label)
    a.lw(out, out, 64); full.pointer(a, out, 12, label); scene.finite(a, out, (0, 4, 8), label)


def enter_code():
    """No arguments -> v0 success (0 cancels the scene). Phase entry of a plan."""
    import tag_rush_scene as scene
    S, R = scene.S, scene.R
    a = Assembler(ENTER); tag.save(a); a.li(16, STATE); a.li(17, scene.STATE)
    a.move(8, 16); a.li(9, STATE_SIZE//4)
    a.label('zero'); a.sw(0, 8, 0); a.addiu(8, 8, 4); a.addiu(9, 9, -1); a.branch(5, 9, 0, 'zero')
    a.lw(8, 17); a.li(9, scene.SCENE_MAGIC); a.branch(5, 8, 9, 'no_plan')
    a.li(8, tag.CONTROL); a.lw(4, 8, tag.C['variant']); a.call(CHECK); a.branch(4, 2, 0, 'no_plan')
    a.move(18, 2); a.sw(18, 16, E['plan'])
    bounds(a, 19, 'no_bounds')
    scene.finite(a, 17, (S['origin'], S['origin']+4, S['origin']+8, S['rotation']+4, S['uniform_scale'],
                         S['height_scale']), 'no_bounds')
    # A scene that starts under or against a stage object (a tree) is moved sideways clear of it first.
    a.call(ANCHORCLEAR)
    # Horizontal fit: the plan's whole travel must lie inside the arena. Slide the anchor toward the
    # centre first; only a plan wider than the arena itself is shrunk.
    lf(a, 0, 19, 0); const(a, 1, ARENA_MARGIN); sub(a, 0, 0, 1)
    const(a, 1, 40.); lt(a, 0, 1); bt(a, 'no_bounds')
    lf(a, 2, 18, P['radius']); lf(a, 3, 17, S['uniform_scale']); mul(a, 2, 2, 3)
    const(a, 4, 1.)
    le(a, 2, 0); bt(a, 'fits')
    div(a, 4, 0, 2); const(a, 5, MIN_SPATIAL); lt(a, 4, 5); bf(a, 'centre'); mov(a, 4, 5)
    a.label('centre'); a.sw(0, 17, S['origin']); a.sw(0, 17, S['origin']+8); a.jump('spatial')
    a.label('fits'); sub(a, 5, 0, 2)
    lf(a, 6, 17, S['origin']); lf(a, 7, 17, S['origin']+8)
    mul(a, 8, 6, 6); mul(a, 9, 7, 7); add(a, 8, 8, 9); mul(a, 9, 5, 5)
    le(a, 8, 9); bt(a, 'spatial')
    sqrt(a, 8, 8); div(a, 9, 5, 8); mul(a, 6, 6, 9); mul(a, 7, 7, 9)
    sf(a, 6, 17, S['origin']); sf(a, 7, 17, S['origin']+8)
    a.label('spatial'); sf(a, 4, 16, E['spatial']); mul(a, 4, 4, 3); sf(a, 4, 16, E['kxz'])
    a.lw(8, 17, S['height_scale']); a.sw(8, 16, E['ky'])
    # Plan axes: +Z from the victim back toward the lead.
    lf(a, 0, 17, S['rotation']+4); const(a, 1, ANCHOR_TURN); add(a, 0, 0, 1); sf(a, 0, 16, E['yaw'])
    lf(a, 12, 16, E['yaw']); a.call(A(0x11F588)); sf(a, 0, 16, E['sin'])
    lf(a, 12, 16, E['yaw']); a.call(A(0x11F620)); sf(a, 0, 16, E['cos'])
    # Vertical: the anchor sits ground_y above the terrain under it (kept below the arena ceiling); with
    # no terrain answer the scene keeps the altitude of the contact.
    for off in range(0, 16, 4): a.lw(8, 17, S['origin']+off); a.sw(8, 29, 0x300+off)
    lf(a, 20, 19, 4); floor_query(a, 0x300, 20)
    a.move(20, 2); mov(a, 21, 0)
    lf(a, 1, 17, S['origin']+4); lf(a, 2, 16, E['ky'])
    a.branch(5, 20, 0, 'grounded')
    # START's anchor is 40 units (height-scaled) above the victim's root: plan Y 0 is the root itself.
    const(a, 4, 40.); mul(a, 4, 4, 2); add(a, 1, 1, 4); a.jump('ceiling')
    a.label('grounded')
    # Too little room between the terrain and the ceiling for the plan's floor, highest point and margin: every
    # height is scaled down together (not below MIN_SPATIAL) instead of single fighters being clamped.
    lf(a, 4, 18, P['ground']); lf(a, 5, 18, P['high']); add(a, 4, 4, 5); const(a, 5, CEILING_MARGIN); add(a, 4, 4, 5)
    mul(a, 6, 4, 2); lf(a, 3, 19, 4); sub(a, 7, 21, 3); lt(a, 7, 6); bf(a, 'roomy')
    div(a, 8, 7, 4); const(a, 9, MIN_SPATIAL); mul(a, 9, 9, 2); lt(a, 8, 9); bf(a, 'ky_new'); mov(a, 8, 9)
    a.label('ky_new'); mov(a, 2, 8); sf(a, 2, 16, E['ky'])
    a.label('roomy'); lf(a, 4, 18, P['ground']); mul(a, 4, 4, 2); sub(a, 1, 21, 4)
    a.label('ceiling'); lf(a, 3, 19, 4); lf(a, 4, 18, P['high']); const(a, 5, CEILING_MARGIN)
    add(a, 4, 4, 5); mul(a, 4, 4, 2); add(a, 3, 3, 4)
    lt(a, 1, 3); bf(a, 'height'); mov(a, 1, 3)
    a.label('height'); sf(a, 1, 17, S['origin']+4)
    for role in range(3):
        a.li(8, scene.ROWS+role*scene.STRIDE)
        for off in (SEP, SEP+4, SEP+8, END_FACING): a.sw(0, 8, off)
        a.li(9, 1); a.sw(9, 8, R['borrowed'])
        a.li(9, NONE); a.sw(9, 16, E['role']+(role << ROLE_SHIFT)+T['seg']); a.sw(9, 16, E['role']+(role << ROLE_SHIFT)+T['kind'])
    a.li(8, 0x3F800000)
    for role in range(2): a.sw(8, 16, E['scale']+16*role); a.sw(8, 16, E['scale']+16*role+4)
    a.sw(8, 16, E['fit'])
    a.li(8, MAGIC); a.sw(8, 16, E['magic']); a.call(FUS_ENTER); a.li(2, 1); a.jump('done')
    a.label('no_plan'); fail(a, 'plan'); a.move(2, 0); a.jump('done')
    a.label('no_bounds'); fail(a, 'bounds'); a.move(2, 0)
    a.label('done'); tag.restore(a, 2); a.jr()
    data = a.finish(); assert ENTER+len(data) <= CLOCK, len(data); return data


def clock_code():
    """-> v0 = 1 advance the scene clock, 0 hold it (a hitstop tick). Leaf; t0..t2."""
    a = Assembler(CLOCK); a.li(8, STATE); a.sw(0, 8, E['held']); a.li(2, 1)
    a.lw(9, 8, E['magic']); a.li(10, MAGIC); a.branch(5, 9, 10, 'done')
    a.lw(9, 8, E['freeze']); a.branch(4, 9, 0, 'done')
    a.addiu(9, 9, -1); a.sw(9, 8, E['freeze']); a.li(9, 1); a.sw(9, 8, E['held']); a.move(2, 0)
    a.label('done'); a.jr()
    data = a.finish(); assert CLOCK+len(data) <= POSE; return data


def own_valid(a, anim_slot, model, bad):
    """Fall through when the own animation id at sp+anim_slot can be played by the animation helper."""
    a.lw(4, 29, anim_slot); a.i(11, 8, 4, 414); a.branch(4, 8, 0, bad)
    a.r(0, 8, 0, 4, 2); a.r(0x21, 8, 8, model); a.lw(9, 8, 192); full.pointer(a, 9, 8, bad, temp=10, test=11)
    a.lw(8, 9); a.addiu(8, 8, -32); a.li(10, 49152-32+1); a.r(0x2B, 8, 8, 10); a.branch(4, 8, 0, bad)
    # Clips that decode against the opponent (table flag 0x20000000) are never played on their own.
    a.call(A(0x1C4650)); a.li(8, 0x20000000); a.r(0x24, 8, 8, 2); a.branch(5, 8, 0, bad)


def pose_code():
    """a0 role, a1 its capture row -> v0 success (0 cancels the scene)."""
    import tag_rush_scene as scene
    import tag_rush_native_pose as native_pose
    import tag_rush_retarget as retarget
    S, R = scene.S, scene.R
    ENTERED, T60, MARK, MARKV, ANIM, FLAGS, CUR, COUNT, TRACK = range(0x300, 0x324, 4)
    a = Assembler(POSE); tag.save(a); a.move(20, 4); a.move(21, 5); a.li(16, STATE); a.li(17, scene.STATE)
    a.lw(8, 16, E['magic']); a.li(9, MAGIC); a.branch(5, 8, 9, 'no_segment')
    a.lw(8, 16, E['held']); a.branch(5, 8, 0, 'yes')
    a.branch(5, 20, 0, 'pose_mdl'); a.call(FUS_STEP)
    a.label('pose_mdl')
    a.lw(18, 16, E['plan']); a.lw(22, 21, R['actor']); a.move(4, 20); a.call(ROLE_MDL); a.move(23, 2)
    a.r(0, 8, 0, 20, ROLE_SHIFT); a.r(0x21, 30, 16, 8); a.addiu(30, 30, E['role'])
    a.r(0, 8, 0, 20, 2); a.r(0x21, 8, 8, 18); a.lw(9, 8, P['tracks']); a.sw(9, 29, TRACK)
    a.lw(9, 8, P['counts']); a.sw(9, 29, COUNT)
    a.lw(8, 17, S['ticks']); a.li(9, 60); a.r(0x19, 0, 8, 9); a.r(0x12, 8, 0, 0); a.sw(8, 29, T60)
    a.sw(0, 29, ENTERED); a.lw(12, 30, T['seg'])
    # The segment whose start has been reached; a strike's donor stand-in row is never entered by time.
    a.label('seek'); a.addiu(13, 12, 1)
    a.label('skip'); a.lw(9, 29, COUNT); a.r(0x2A, 10, 13, 9); a.branch(4, 10, 0, 'sought')
    a.r(0, 10, 0, 13, 6); a.r(0, 11, 0, 13, 4); a.r(0x21, 10, 10, 11); a.lw(11, 29, TRACK); a.r(0x21, 10, 10, 11)
    a.lw(11, 10, G['flags']); a.i(12, 11, 11, compiled.FALLBACK); a.branch(4, 11, 0, 'due')
    a.addiu(13, 13, 1); a.jump('skip')
    a.label('due'); a.lw(11, 10, G['at']); a.li(9, ACTOR_HZ); a.r(0x19, 0, 11, 9); a.r(0x12, 11, 0, 0)
    a.lw(9, 29, T60); a.r(0x2B, 9, 9, 11); a.branch(5, 9, 0, 'sought')
    a.move(12, 13); a.li(9, 1); a.sw(9, 29, ENTERED); a.jump('seek')
    a.label('sought'); a.branch(1, 12, 0, 'no_segment')
    a.sw(12, 29, CUR); a.r(0, 8, 0, 12, 6); a.r(0, 9, 0, 12, 4); a.r(0x21, 8, 8, 9); a.lw(19, 29, TRACK); a.r(0x21, 19, 19, 8)
    a.lw(8, 29, ENTERED); a.branch(4, 8, 0, 'advance')

    # ---------------------------------------------------------------- entering segment s3
    a.sw(12, 30, T['seg']); a.lw(8, 19, G['flags']); a.sw(8, 29, FLAGS)
    a.lw(8, 19, G['kind']); a.li(9, compiled.OWN); a.branch(4, 8, 9, 'own')
    a.label('donor')
    # Cross-fade from the pose on screen: cache it before the new clip is decoded.
    a.lw(8, 19, G['rate']); a.branch(4, 8, 0, 'donor_cut')
    a.move(4, 23); lf(a, 12, 19, G['seconds']); a.call(A(0x24C668))
    a.lw(8, 19, G['rate']); a.sw(8, 23, 3208); a.jump('donor_blend_set')
    a.label('donor_cut'); a.sw(0, 23, 3204); a.sw(0, 23, 3208)
    a.label('donor_blend_set')
    a.lw(8, 30, T['kind']); a.branch(5, 8, 0, 'donor_load')
    a.lw(8, 30, T['loaded']); a.lw(9, 19, G['a']); a.branch(4, 8, 9, 'donor_ready')
    a.label('donor_load'); a.lw(25, 19, G['a']); full.pointer(a, 25, 8, 'no_segment')
    a.sw(25, 21, R['loaded_clip']); a.sw(25, 23, 192)
    # Suppress the recipient's automatic self-retarget while decoding, as the phase loader does.
    a.lw(10, 23, 5728); a.li(9, 98344); a.r(0x21, 10, 10, 9); a.lw(8, 10)
    a.sw(10, 29, MARK); a.sw(8, 29, MARKV); a.sw(0, 10)
    a.move(4, 23); a.move(5, 0); a.move(6, 0); a.li(7, 1); a.call(A(0x24D038))
    a.lw(10, 29, MARK); a.lw(8, 29, MARKV); a.sw(8, 10)
    a.lw(4, 23, 2880); a.move(5, 23); a.lw(6, 19, G['b']); a.move(7, 0); a.move(8, 0); a.call(retarget.RETARGET)
    a.branch(4, 2, 0, 'no_retarget')
    a.sw(0, 23, 3212); a.sw(0, 22, 2420); a.sw(0, 21, native_pose.ACTIVE)
    a.label('donor_ready'); a.sw(0, 30, T['kind']); a.lw(8, 19, G['a']); a.sw(8, 30, T['loaded'])
    a.lw(8, 19, G['flags']); a.i(12, 8, 8, compiled.CONTACT); a.branch(4, 8, 0, 'donor_timing')
    a.lw(8, 19, G['bone']); a.sw(8, 30, T['bone'])
    a.label('donor_timing')
    lf(a, 20, 19, G['start']); lf(a, 21, 19, G['end']); lf(a, 22, 19, G['hit']); a.jump('timing')

    a.label('own'); a.lw(8, 29, FLAGS); a.i(12, 9, 8, compiled.ALIAS); a.branch(4, 9, 0, 'own_plain')
    # The fighter's own beam pose, whatever slot its reviewed profile names.
    a.move(4, 23); a.call(native_pose.SELECT); a.branch(1, 2, 0, 'own_idle')
    a.sw(2, 21, native_pose.FIRE_CLIP); a.sw(3, 21, native_pose.BANK)
    a.li(8, 364); a.branch(4, 2, 8, 'alias_ready'); a.lw(8, 19, G['alias']); a.r(0x21, 2, 2, 8)
    a.label('alias_ready'); a.sw(2, 29, ANIM)
    a.lw(8, 21, R['clip0']); a.sw(8, 23, 192); a.sw(8, 21, R['loaded_clip'])
    a.li(9, ALIAS_MARK); a.r(0x25, 9, 9, 2)
    a.lw(8, 30, T['kind']); a.li(10, compiled.OWN); a.branch(5, 8, 10, 'alias_play')
    a.lw(8, 30, T['loaded']); a.branch(4, 8, 9, 'own_same')
    a.label('alias_play'); a.move(4, 21); a.lw(5, 29, ANIM); a.call(native_pose.PLAY); a.branch(4, 2, 0, 'own_idle')
    a.li(8, 1); a.sw(8, 21, native_pose.ACTIVE)
    a.lw(8, 29, ANIM); a.li(9, ALIAS_MARK); a.r(0x25, 8, 8, 9); a.sw(8, 30, T['loaded']); a.jump('own_blend')
    a.label('own_plain'); a.lw(8, 19, G['a']); a.sw(8, 29, ANIM)
    own_valid(a, ANIM, 23, 'own_second')
    a.label('own_play')
    a.lw(8, 30, T['kind']); a.li(10, compiled.OWN); a.branch(5, 8, 10, 'own_start')
    a.lw(8, 30, T['loaded']); a.lw(9, 29, ANIM); a.branch(4, 8, 9, 'own_same')
    a.label('own_start'); a.lw(8, 21, R['clip0']); a.sw(8, 23, 192); a.sw(8, 21, R['loaded_clip'])
    a.move(4, 22); a.lw(5, 29, ANIM); lf(a, 12, 19, G['seconds']); a.call(A(0x1C3E60))
    a.sw(0, 21, native_pose.ACTIVE); a.lw(8, 29, ANIM); a.sw(8, 30, T['loaded'])
    a.label('own_blend')
    # The animation helper started its own blend on a 30 Hz divisor; keep the plan's rate (or a snap).
    a.lw(8, 19, G['rate']); a.sw(8, 23, 3208); a.branch(5, 8, 0, 'own_ready'); a.sw(0, 23, 3204); a.jump('own_ready')
    a.label('own_same'); a.lw(8, 19, G['rate']); a.branch(4, 8, 0, 'own_ready')
    a.move(4, 23); lf(a, 12, 19, G['seconds']); a.call(A(0x24C668)); a.lw(8, 19, G['rate']); a.sw(8, 23, 3208)
    a.label('own_ready'); a.li(8, compiled.OWN); a.sw(8, 30, T['kind']); a.sw(0, 23, 3200)
    lf(a, 23, 23, 2884); lf(a, 20, 19, G['start']); lf(a, 21, 19, G['end']); const(a, 22, 0.)
    a.lw(8, 29, FLAGS); a.i(12, 9, 8, compiled.CONTACT | compiled.HIT_START | compiled.HIT_END)
    a.branch(4, 9, 0, 'own_clamp')
    # The clip's own k-th strike-contact event (bit 0x8 of a 16-byte event record after the header; k = 1 unless
    # the row counts its range from a later hit).
    a.lw(13, 19, G['k']); a.branch(5, 13, 0, 'own_k'); a.li(13, 1)
    a.label('own_k')
    a.lw(10, 23, 2880); full.pointer(a, 10, 148, 'own_no_hit', temp=8, test=9)
    lhu(a, 11, 10, 0); a.r(2, 11, 0, 11, 8); a.addiu(10, 10, 148); a.i(11, 9, 11, 65); a.branch(4, 9, 0, 'own_no_hit')
    a.label('event'); a.branch(4, 11, 0, 'own_no_hit')
    a.lw(8, 10, 0); a.i(12, 8, 8, compiled.HIT_EVENT); a.branch(4, 8, 0, 'event_next')
    a.addiu(13, 13, -1); a.branch(4, 13, 0, 'event_found')
    a.label('event_next'); a.addiu(10, 10, 16); a.addiu(11, 11, -1); a.jump('event')
    a.label('event_found'); a.lw(8, 10, 8); itof(a, 22, 8)
    # The striking limb end, by the event's body-part mask.
    a.lw(9, 10, 12); a.move(12, 0)
    for limb, bits in compiled.LIMB_BITS:
        a.i(12, 8, 9, bits); a.branch(4, 8, 0, f'limb{limb}'); a.li(12, limb); a.jump('limb_known')
        a.label(f'limb{limb}')
    a.label('limb_known'); a.sw(12, 30, T['bone'])
    # "hit+N" ranges count from that hit.
    a.lw(8, 29, FLAGS); a.i(12, 9, 8, compiled.HIT_START); a.branch(4, 9, 0, 'own_rel_end'); add(a, 20, 20, 22)
    a.label('own_rel_end'); a.i(12, 9, 8, compiled.HIT_END); a.branch(4, 9, 0, 'own_clamp'); add(a, 21, 21, 22)
    a.label('own_clamp'); const(a, 0, 0.)
    a.lw(8, 29, FLAGS); a.i(12, 9, 8, compiled.HIT_END); a.branch(5, 9, 0, 'own_end')
    lt(a, 21, 0); bf(a, 'own_end'); mov(a, 21, 23)
    a.label('own_end'); lt(a, 23, 21); bf(a, 'own_end_low'); mov(a, 21, 23)
    a.label('own_end_low'); lt(a, 21, 0); bf(a, 'own_end_inside'); mov(a, 21, 0)
    # A start beyond the clip is its end pose (the last whole frame, so the range never reaches the length).
    a.label('own_end_inside'); lt(a, 20, 0); bf(a, 'own_start_low'); mov(a, 20, 0)
    a.label('own_start_low'); lt(a, 23, 20); bf(a, 'own_start_inside')
    const(a, 0, 1.); sub(a, 20, 23, 0); const(a, 0, 0.); lt(a, 20, 0); bf(a, 'own_start_inside'); mov(a, 20, 0)
    a.label('own_start_inside')
    a.lw(8, 29, FLAGS); a.i(12, 9, 8, compiled.CONTACT); a.branch(4, 9, 0, 'timing')
    lt(a, 22, 20); bt(a, 'own_no_hit'); lt(a, 21, 22); bt(a, 'own_no_hit'); a.jump('timing')
    # No usable hit event (or no such clip): the reviewed donor stand-in packed after this row, if any.
    a.label('own_second'); a.lw(8, 29, FLAGS); a.i(12, 9, 8, compiled.CONTACT); a.branch(4, 9, 0, 'own_other')
    a.li(8, NONE); a.sw(8, 29, ANIM); a.jump('own_no_hit')
    a.label('own_other'); a.lw(8, 19, G['fallback']); a.sw(8, 29, ANIM); own_valid(a, ANIM, 23, 'own_idle'); a.jump('own_play')
    # Nothing playable: the fighter's captured idle loops in its place.
    a.label('own_idle'); a.lw(8, 21, R['idle_animation']); a.sw(8, 29, ANIM)
    a.li(8, compiled.LOOP | compiled.SPEED); a.sw(8, 29, FLAGS)
    a.jump('own_play')
    a.label('own_no_hit'); a.lw(12, 29, CUR); a.addiu(12, 12, 1); a.lw(9, 29, COUNT)
    a.r(0x2A, 10, 12, 9); a.branch(4, 10, 0, 'own_unwarped')
    a.addiu(10, 19, compiled.SEGMENT_ROW); a.lw(11, 10, G['flags']); a.i(12, 9, 11, compiled.FALLBACK)
    a.branch(4, 9, 0, 'own_unwarped')
    a.move(19, 10); a.sw(11, 29, FLAGS); a.jump('donor')
    a.label('own_unwarped'); a.lw(8, 29, FLAGS); a.li(9, compiled.CONTACT | compiled.HIT_START | compiled.HIT_END)
    a.r(0x27, 9, 9, 0); a.r(0x24, 8, 8, 9); a.sw(8, 29, FLAGS)
    # An own clip that could not be started at all: its idle stands in.
    a.lw(8, 29, ANIM); a.li(9, NONE); a.branch(4, 8, 9, 'own_idle')
    # Without its hit a "hit+N" range is the whole clip.
    a.label('own_reload'); lf(a, 23, 23, 2884); lf(a, 20, 19, G['start']); lf(a, 21, 19, G['end'])
    a.lw(8, 19, G['flags']); a.i(12, 9, 8, compiled.HIT_START); a.branch(4, 9, 0, 'unwarped_start'); const(a, 20, 0.)
    a.label('unwarped_start'); a.i(12, 9, 8, compiled.HIT_END); a.branch(4, 9, 0, 'unwarped_open'); mov(a, 21, 23)
    a.label('unwarped_open'); const(a, 0, 0.); lt(a, 21, 0); bf(a, 'unwarped_end'); mov(a, 21, 23)
    a.label('unwarped_end'); const(a, 22, 0.)

    # ---------------------------------------------------------------- time mapping of the entered segment
    # f20 start, f21 end, f22 hit (clip frames). Stored: frame = f0 + v1*tau until tmid, then fmid + v2*(tau-tmid).
    a.label('timing'); lf(a, 24, 19, G['duration']); lf(a, 25, 19, G['contact']); const(a, 26, 0.)
    lt(a, 21, 20); bt(a, 'backwards'); sf(a, 20, 30, T['lo']); sf(a, 21, 30, T['hi']); a.jump('range_set')
    a.label('backwards'); sf(a, 21, 30, T['lo']); sf(a, 20, 30, T['hi'])
    a.label('range_set'); const(a, 27, 1e9)       # (loads through t0)
    a.lw(8, 29, FLAGS); a.sw(8, 30, T['flags']); a.lw(9, 19, G['at']); a.sw(9, 30, T['at'])
    a.i(12, 9, 8, compiled.SPEED); a.branch(4, 9, 0, 'timed')
    lf(a, 0, 19, G['speed']); sf(a, 20, 30, T['f0']); sf(a, 0, 30, T['v1']); sf(a, 27, 30, T['tmid'])
    sf(a, 20, 30, T['fmid']); sf(a, 0, 30, T['v2']); a.jump('mapped_time')
    a.label('timed'); a.i(12, 9, 8, compiled.CONTACT); a.branch(4, 9, 0, 'linear')
    le(a, 25, 26); bf(a, 'warped')
    # contact 0: the segment begins on the hit frame.
    sub(a, 0, 21, 22); le(a, 24, 26); bt(a, 'instant'); div(a, 0, 0, 24); a.jump('instant_set')
    a.label('instant'); mov(a, 0, 26)
    a.label('instant_set'); sf(a, 22, 30, T['f0']); sf(a, 26, 30, T['v1']); sf(a, 26, 30, T['tmid'])
    sf(a, 22, 30, T['fmid']); sf(a, 0, 30, T['v2']); a.jump('mapped_time')
    a.label('warped'); sub(a, 0, 22, 20); div(a, 0, 0, 25); sub(a, 1, 24, 25); sub(a, 2, 21, 22)
    le(a, 1, 26); bt(a, 'no_follow'); div(a, 2, 2, 1); a.jump('warped_set')
    a.label('no_follow'); mov(a, 2, 26)
    a.label('warped_set'); sf(a, 20, 30, T['f0']); sf(a, 0, 30, T['v1']); sf(a, 25, 30, T['tmid'])
    sf(a, 22, 30, T['fmid']); sf(a, 2, 30, T['v2']); a.jump('mapped_time')
    a.label('linear'); sub(a, 0, 21, 20); le(a, 24, 26); bt(a, 'still'); div(a, 0, 0, 24); a.jump('linear_set')
    a.label('still'); mov(a, 0, 26)
    a.label('linear_set'); sf(a, 20, 30, T['f0']); sf(a, 0, 30, T['v1'])
    a.i(12, 9, 8, compiled.LOOP); a.branch(5, 9, 0, 'looping')
    sf(a, 24, 30, T['tmid']); sf(a, 21, 30, T['fmid']); sf(a, 26, 30, T['v2']); a.jump('mapped_time')
    a.label('looping'); sf(a, 27, 30, T['tmid']); sf(a, 20, 30, T['fmid']); sf(a, 0, 30, T['v2'])
    # A fitted strike: solve its root shift now that the clip and its hit frame are known.
    a.label('mapped_time'); a.lw(8, 30, T['flags']); a.i(12, 9, 8, compiled.FIT); a.branch(4, 9, 0, 'advance')
    a.i(12, 9, 8, compiled.CONTACT); a.branch(4, 9, 0, 'advance')
    a.move(4, 20); a.move(5, 21); a.move(6, 19); a.call(FITSOLVE)

    # ---------------------------------------------------------------- every tick
    a.label('advance')
    a.lw(8, 29, T60); a.lw(9, 30, T['at']); a.li(10, ACTOR_HZ); a.r(0x19, 0, 9, 10); a.r(0x12, 9, 0, 0)
    a.r(0x23, 8, 8, 9); a.branch(1, 8, 0, 'no_segment')
    itof(a, 0, 8); const(a, 1, 1./ACTOR_HZ); mul(a, 0, 0, 1)
    lf(a, 1, 30, T['tmid']); le(a, 0, 1); bf(a, 'second')
    lf(a, 2, 30, T['v1']); mul(a, 2, 2, 0); lf(a, 3, 30, T['f0']); add(a, 2, 2, 3); a.jump('mapped')
    a.label('second'); sub(a, 0, 0, 1); lf(a, 2, 30, T['v2']); mul(a, 2, 2, 0); lf(a, 3, 30, T['fmid']); add(a, 2, 2, 3)
    a.label('mapped'); lf(a, 4, 30, T['lo']); lf(a, 5, 30, T['hi'])
    a.lw(8, 30, T['flags']); a.i(12, 8, 8, compiled.LOOP); a.branch(4, 8, 0, 'clamp')
    sub(a, 6, 5, 4); const(a, 7, .5); lt(a, 6, 7); bt(a, 'clamp'); a.li(9, 512)
    a.label('wrap_down'); lt(a, 2, 5); bt(a, 'wrap_up'); sub(a, 2, 2, 6); a.addiu(9, 9, -1); a.branch(5, 9, 0, 'wrap_down')
    a.label('wrap_up'); le(a, 4, 2); bt(a, 'clamp'); add(a, 2, 2, 6); a.addiu(9, 9, -1); a.branch(7, 9, 0, 'wrap_up')
    a.label('clamp'); lt(a, 5, 2); bf(a, 'above'); mov(a, 2, 5)
    a.label('above'); lt(a, 2, 4); bf(a, 'framed'); mov(a, 2, 4)
    a.label('framed'); a.lw(8, 23, 3192); a.sw(8, 23, 3196); sf(a, 2, 23, 3192); a.sw(0, 23, 3200)
    lf(a, 0, 23, 3204); lf(a, 1, 23, 3208); sub(a, 0, 0, 1); const(a, 1, 0.); lt(a, 0, 1); bf(a, 'blended'); mov(a, 0, 1)
    a.label('blended'); sf(a, 0, 23, 3204)
    a.move(4, 20); a.move(5, 21); a.call(ROOT); a.branch(4, 2, 0, 'no')
    # A weapon user striking with a hand: the weapon is drawn for the strike.
    a.i(11, 8, 20, 2); a.branch(4, 8, 0, 'weapon_done')
    # ... and through a `weapon` cue's window; when it ends the weapon is put away once (the plan plays its clips
    # itself, so no native clip start sheathes it)
    a.lw(8, 30, T['weapon']); a.branch(4, 8, 0, 'weapon_contact')
    a.li(9, scene.STATE); a.lw(9, 9, S['ticks']); a.r(0x2B, 9, 9, 8); a.branch(5, 9, 0, 'weapon_hand')
    a.sw(0, 30, T['weapon']); a.lw(11, 23, 0xA40); a.li(10, 0xFFFFFF9F); a.r(0x24, 11, 11, 10); a.sw(11, 23, 0xA40)
    a.jump('weapon_done')
    a.label('weapon_contact')
    a.lw(8, 30, T['flags']); a.i(12, 8, 8, compiled.CONTACT); a.branch(4, 8, 0, 'weapon_done')
    a.lw(8, 30, T['bone']); a.li(9, 21); a.branch(4, 8, 9, 'weapon_hand'); a.li(9, 35); a.branch(5, 8, 9, 'weapon_done')
    a.label('weapon_hand'); a.lw(9, 23, 2332); full.pointer(a, 9, 0x20, 'weapon_done', temp=10, test=11)
    a.lw(9, 9, 0x10)
    a.lw(11, 23, 0xA40); a.i(12, 10, 9, 0x40); a.branch(4, 10, 0, 'weapon_b'); a.i(13, 11, 11, 0x20)
    a.label('weapon_b'); a.i(12, 10, 9, 0x80); a.branch(4, 10, 0, 'weapon_set'); a.i(13, 11, 11, 0x40)
    a.label('weapon_set'); a.sw(11, 23, 0xA40)
    a.label('weapon_done')
    # The plan owns the pose: no second motion layer mixed in (obj+0xC8C), no look rotations other modules left on
    # the body / neck / head (obj+0xD20: node 2 quaternion, node 0x2E / 0x2F weights).
    a.sw(0, 23, 3212); a.li(8, 0x3F800000)
    for off in (0, 4, 8): a.sw(0, 23, LOOK_ROTATIONS+off)
    a.sw(8, 23, LOOK_ROTATIONS+12); a.sw(0, 23, LOOK_ROTATIONS+0x30); a.sw(0, 23, LOOK_ROTATIONS+0x34)
    a.move(4, 23); a.call(A(0x24C958))
    emit_lock(a, 23, 30, 'matrices')
    a.move(4, 23); a.call(A(0x24E2B0)); a.move(4, 23); a.call(A(0x24E3F8))
    # Optional per-segment bone direction overrides (limbs), then head look, then final matrices.
    a.move(4, 20); a.move(5, 21); a.call(LIMBS_APPLY)
    a.move(4, 20); a.move(5, 21); a.call(HEAD); a.branch(4, 2, 0, 'yes')
    a.move(4, 23); a.call(A(0x24E2B0)); a.move(4, 23); a.call(A(0x24E3F8))
    a.label('yes'); a.li(2, 1); a.jump('done')
    a.label('no_retarget'); fail(a, 'retarget'); a.move(2, 0); a.jump('done')
    a.label('no_segment'); fail(a, 'segment')
    a.label('no'); a.move(2, 0)
    a.label('done'); tag.restore(a, 2); a.jr()
    data = a.finish(); assert POSE+len(data) <= FRONT, len(data); return data


def front_code():
    """a0 role, a1 its capture row -> E['front'] of the role: how far the posed body's VISIBLE front (perpendicular
    to the spine 3->17 and the shoulder line 32->18, as the animatic measures it) is turned from the root's yaw, as the
    facing rule must compensate it (PLAN-SCHEMA, "Facing and charge fixes"): turned more than FRONT_BACK = authored
    backwards (half a turn); more than FRONT_TWIST = a twisted pose (a Kamehameha charge), turned just enough that
    the chest is FRONT_TWIST from the target and the head takes the rest; else none. A flip is taken at once, smaller
    changes follow by at most FRONT_STEP a tick. A front pointing mostly up or down keeps the last value. The
    matrices are the ones on screen (the previous tick's pose with the yaw at model+2404)."""
    import tag_rush_scene as scene
    R = scene.R
    a = Assembler(FRONT); tag.save(a); a.move(20, 4); a.move(21, 5); a.li(16, STATE)
    a.move(4, 20); a.call(ROLE_MDL); a.move(23, 2); full.pointer(a, 23, 0x1700, 'done')
    for bone in (3, 17, 18, 32):
        a.lw(9, 23, 3436+4*bone); full.pointer(a, 9, 80, 'done', temp=10, test=11)
    for (top, bottom), regs in (((17, 3), (0, 1, 2)), ((18, 32), (3, 4, 5))):
        a.lw(9, 23, 3436+4*top); a.lw(10, 23, 3436+4*bottom)
        for k, reg in zip((0, 4, 8), regs): lf(a, reg, 9, 64+k); lf(a, 6, 10, 64+k); sub(a, reg, reg, 6)
    mul(a, 12, 1, 5); mul(a, 6, 2, 4); sub(a, 12, 12, 6)      # x of spine x shoulders
    mul(a, 7, 2, 3); mul(a, 6, 0, 5); sub(a, 7, 7, 6)         # y
    mul(a, 13, 0, 4); mul(a, 6, 1, 3); sub(a, 13, 13, 6)      # z
    mul(a, 0, 12, 12); mul(a, 1, 13, 13); add(a, 0, 0, 1); const(a, 2, 1e-6); lt(a, 0, 2); bt(a, 'done')
    mul(a, 1, 7, 7); const(a, 2, 1./3.); mul(a, 1, 1, 2); lt(a, 0, 1); bt(a, 'done')     # more than 60 deg off level
    a.call(A(0x28F740)); lf(a, 1, 23, 2404); sub(a, 0, 0, 1)
    const(a, 4, math.pi); const(a, 5, TURN)
    a.label('w_high'); lt(a, 4, 0); bf(a, 'w_low'); sub(a, 0, 0, 5); a.jump('w_high')
    a.label('w_low'); const(a, 6, -math.pi); lt(a, 0, 6); bf(a, 'w_done'); add(a, 0, 0, 5); a.jump('w_low')
    a.label('w_done'); const(a, 1, 0.); mov(a, 2, 0); lt(a, 0, 1); bf(a, 'abs'); sub(a, 2, 1, 0)
    # f0 = turn of the pose, f2 = its size; f3 = the offset the facing rule must take
    a.label('abs'); const(a, 3, math.pi); const(a, 4, FRONT_BACK); lt(a, 4, 2); bt(a, 'smooth')
    const(a, 3, 0.); const(a, 4, FRONT_TWIST); lt(a, 4, 2); bf(a, 'smooth')
    sub(a, 3, 0, 4); const(a, 1, 0.); lt(a, 0, 1); bf(a, 'smooth'); add(a, 3, 0, 4)
    # smoothing against the value in force
    a.label('smooth'); a.r(0, 8, 0, 20, 2); a.r(0x21, 8, 8, 16); lf(a, 1, 8, E['front'])
    sub(a, 0, 3, 1); const(a, 4, math.pi); const(a, 5, TURN)
    a.label('d_high'); lt(a, 4, 0); bf(a, 'd_low'); sub(a, 0, 0, 5); a.jump('d_high')
    a.label('d_low'); const(a, 6, -math.pi); lt(a, 0, 6); bf(a, 'd_done'); add(a, 0, 0, 5); a.jump('d_low')
    a.label('d_done'); const(a, 4, math.pi/2); lt(a, 4, 0); bt(a, 'take'); const(a, 4, -math.pi/2); lt(a, 0, 4); bt(a, 'take')
    const(a, 4, FRONT_STEP); lt(a, 4, 0); bf(a, 'step_hi'); mov(a, 0, 4)
    a.label('step_hi'); const(a, 4, -FRONT_STEP); lt(a, 0, 4); bf(a, 'step_lo'); mov(a, 0, 4)
    a.label('step_lo'); add(a, 3, 1, 0)
    a.label('take'); a.r(0, 8, 0, 20, 2); a.r(0x21, 8, 8, 16); sf(a, 3, 8, E['front'])
    a.label('done'); tag.restore(a); a.jr()
    data = a.finish(); assert FRONT+len(data) <= FRONT_END, len(data); return data


GRIP = dict(until=0, by=4, on=8, x=16, y=20, z=24)       # E['grip']: a `grip` cue in force (see gripstep_code)
GRIP_GAIN, GRIP_LIMIT, GRIP_EASE = .35, 14., .85
GRIP_NECK, GRIP_BACK = 1.52, -.46   # Goku (Early) on Raditz / Tien as fitted: hands half a head above the head, forward
GRIP_AT = 0x380                                          # ROOT stack: this tick's grip shift (x, y, z)


def emit_grip(a):
    """ROOT: the grip shift in force for this fighter -> sp+GRIP_AT (zero unless it is an open grip's holder)."""
    for k in (0, 4, 8): a.sw(0, 29, GRIP_AT+k)
    a.lw(8, 16, E['grip']+GRIP['by']); a.branch(5, 8, 20, 'grip_done')
    a.move(4, 20); a.move(5, 23); a.call(GRIPSTEP)
    for k, axis in ((0, 'x'), (4, 'y'), (8, 'z')): a.lw(8, 16, E['grip']+GRIP[axis]); a.sw(8, 29, GRIP_AT+k)
    a.label('grip_done')
    a.lw(8, 16, E['attach']+AT['active']); a.branch(4, 8, 0, 'attach_done')
    a.lw(8, 16, E['attach']+AT['role']); a.branch(5, 8, 20, 'attach_done')
    for k, axis in ((0, 'sx'), (4, 'sy'), (8, 'sz')):
        lf(a, 0, 29, GRIP_AT+k); lf(a, 1, 16, E['attach']+AT[axis]); add(a, 0, 0, 1); sf(a, 0, 29, GRIP_AT+k)
    a.label('attach_done')


def gripstep_code():
    """a0 the holder's role, a1 his model. While the grip is open: move the stored shift GRIP_GAIN of the way toward
    putting the point between his wrists (21 / 35) where the fitted hold has it on a normal-sized victim: head 47 +
    GRIP_NECK - 1 head lengths further along chest 17 -> head, and GRIP_BACK head lengths toward the holder (negative:
    forward, over the bowed head), each axis within GRIP_LIMIT;
    after the window: ease it back to 0. Both bodies' last matrices. Leaf: t0..t9, f0..f9."""
    import tag_rush_scene as scene
    S, R = scene.S, scene.R
    G = E['grip']
    a = Assembler(GRIPSTEP); a.li(24, STATE); a.li(25, scene.STATE)
    a.lw(9, 24, G+GRIP['until']); a.lw(10, 25, S['ticks']); a.r(0x2B, 11, 10, 9); a.branch(5, 11, 0, 'live')
    const(a, 1, GRIP_EASE)
    for k in ('x', 'y', 'z'): lf(a, 0, 24, G+GRIP[k]); mul(a, 0, 0, 1); sf(a, 0, 24, G+GRIP[k])
    a.jump('done')
    a.label('live')
    a.lw(10, 5, 3436+4*21); full.pointer(a, 10, 80, 'done', temp=8, test=9)
    a.lw(11, 5, 3436+4*35); full.pointer(a, 11, 80, 'done', temp=8, test=9)
    a.lw(15, 5, 3436+4*17); full.pointer(a, 15, 80, 'done', temp=8, test=9)
    a.lw(12, 24, G+GRIP['on']); a.i(11, 8, 12, 3); a.branch(4, 8, 0, 'done')
    a.branch(5, 12, 0, 'grip_own')
    a.lw(8, 24, E['fus_on']); a.branch(4, 8, 0, 'grip_own')
    a.lw(12, 24, E['fus_obj']); a.jump('grip_mdl')
    a.label('grip_own')
    a.r(0, 12, 0, 12, 9); a.li(8, scene.ROWS); a.r(0x21, 12, 12, 8); a.lw(12, 12, R['model'])
    a.label('grip_mdl')
    full.pointer(a, 12, 0x1700, 'done', temp=8, test=9)
    a.lw(13, 12, 3436+4*17); full.pointer(a, 13, 80, 'done', temp=8, test=9)
    a.lw(14, 12, 3436+4*47); full.pointer(a, 14, 80, 'done', temp=8, test=9)
    const(a, 6, 0.)
    for k in (0, 4, 8): lf(a, 0, 14, 64+k); lf(a, 1, 13, 64+k); sub(a, 0, 0, 1); mul(a, 0, 0, 0); add(a, 6, 6, 0)
    sqrt(a, 6, 6)
    lf(a, 7, 15, 64); lf(a, 1, 13, 64); sub(a, 7, 7, 1); lf(a, 8, 15, 72); lf(a, 1, 13, 72); sub(a, 8, 8, 1)
    mul(a, 0, 7, 7); mul(a, 1, 8, 8); add(a, 0, 0, 1); const(a, 1, 1e-4); lt(a, 0, 1); bt(a, 'done')
    sqrt(a, 0, 0); const(a, 1, GRIP_BACK); mul(a, 1, 1, 6); div(a, 1, 1, 0); mul(a, 7, 7, 1); mul(a, 8, 8, 1)
    const(a, 9, GRIP_NECK)
    for k, axis in ((0, 'x'), (4, 'y'), (8, 'z')):
        lf(a, 0, 14, 64+k); lf(a, 1, 13, 64+k); sub(a, 0, 0, 1); mul(a, 0, 0, 9); add(a, 0, 0, 1)
        if axis == 'x': add(a, 0, 0, 7)
        if axis == 'z': add(a, 0, 0, 8)
        lf(a, 1, 10, 64+k); lf(a, 2, 11, 64+k); add(a, 1, 1, 2); const(a, 2, .5); mul(a, 1, 1, 2); sub(a, 0, 0, 1)
        const(a, 2, GRIP_GAIN); mul(a, 0, 0, 2); lf(a, 1, 24, G+GRIP[axis]); add(a, 0, 0, 1)
        const(a, 2, GRIP_LIMIT); lt(a, 2, 0); bf(a, f'hi_{axis}'); mov(a, 0, 2)
        a.label(f'hi_{axis}'); const(a, 2, -GRIP_LIMIT); lt(a, 0, 2); bf(a, f'lo_{axis}'); mov(a, 0, 2)
        a.label(f'lo_{axis}'); sf(a, 0, 24, G+GRIP[axis])
    a.label('done'); a.jr()
    data = a.finish(); assert GRIPSTEP+len(data) <= CODE2_END, len(data); return data


# GROUNDCLAMP: the root clamp keeps only the root over the terrain; a body the plan tilts or lifts (a flip, a dive)
# can still swing a head or a hand into rising ground. Bones checked against the terrain under each of them, with the
# extra reach of the part around the joint (units).
CLAMP_BONES = ((3, 0.), (10, 0.), (11, 0.), (14, 0.), (15, 0.), (17, 0.), (21, 0.), (35, 0.), (31, 2.), (45, 2.),
               (47, 4.))
CLAMP_TILT = .1             # |root pitch| or |roll| above this (radians), or
CLAMP_AIR = 2.              # the root this far above the terrain under it: the body is checked
CLAMP_BAND = 30.            # a bone this far above the terrain under the root is not asked about (no query)
CLAMP_NONE = 1000.          # gc_clear when nothing was checked (upright on the ground: the root clamp holds)
CLAMP_TABLE = GROUNDCLAMP_END-0x80   # (bone, reach) pairs of CLAMP_BONES


def groundclamp_code():
    """a0 role, a1 its capture row -> v0 1. For an attacker (role 0 / 1) whose root the plan tilts or lifts: every
    bone of CLAMP_BONES whose joint (+ its reach) is under the real terrain below it lifts the whole fighter by the
    deepest such depth (placement + matrices again, the pose and limb overrides kept). Upright fighters standing on
    the ground are left to the root clamp. Records lift / clearance after / worst depth in the role's T block."""
    import tag_rush_scene as scene
    R = scene.R
    Q, POS, ROT, PEN = 0x300, 0x310, 0x320, 0x330
    a = Assembler(GROUNDCLAMP); tag.save(a); a.move(20, 4); a.move(21, 5); a.li(16, STATE)
    a.lw(8, 16, E['magic']); a.li(9, MAGIC); a.branch(5, 8, 9, 'done')
    # a fusion standing in (tag attack fusion): the kids are hidden and the fused body is placed on its own
    a.lw(8, 16, E['fus_on']); a.branch(5, 8, 0, 'done')
    a.i(11, 8, 20, 2); a.branch(4, 8, 0, 'done')
    a.r(0, 8, 0, 20, ROLE_SHIFT); a.r(0x21, 30, 16, 8); a.addiu(30, 30, E['role'])
    a.lw(22, 21, R['actor']); full.pointer(a, 22, 0x1600, 'done')
    a.lw(23, 21, R['model']); full.pointer(a, 23, 0x1700, 'done')
    scene.finite(a, 23, (2384, 2388, 2392, 2400, 2408), 'done')
    bounds(a, 19, 'done')
    # tilted or off the ground?
    const(a, 2, CLAMP_TILT)
    for off in (2400, 2408):
        lf(a, 0, 23, off); fp.fop(a, 5, 0, 0); lt(a, 2, 0); bt(a, 'check')
    a.lw(8, 30, T['floor_state']); a.li(9, 1); a.branch(5, 8, 9, 'upright')
    lf(a, 0, 30, T['floor_y']); lf(a, 1, 23, 2388); sub(a, 0, 0, 1); const(a, 2, CLAMP_AIR); lt(a, 2, 0); bt(a, 'check')
    a.label('upright'); a.sw(0, 30, T['gc_lift']); const(a, 0, CLAMP_NONE); sf(a, 0, 30, T['gc_clear']); a.jump('done')
    a.label('check')
    const(a, 0, -CLAMP_NONE); sf(a, 0, 29, PEN)
    a.li(18, CLAMP_TABLE); a.li(20, len(CLAMP_BONES))
    a.label('bone'); a.lw(8, 18, 0); a.r(0, 8, 0, 8, 2); a.r(0x21, 8, 8, 23); a.lw(17, 8, 3436)
    full.pointer(a, 17, 80, 'next')
    scene.finite(a, 17, (64, 68, 72), 'next')
    # far above the ground under the root: not asked
    a.lw(8, 30, T['floor_state']); a.li(9, 1); a.branch(5, 8, 9, 'ask')
    lf(a, 0, 30, T['floor_y']); lf(a, 1, 17, 68); sub(a, 0, 0, 1); const(a, 2, CLAMP_BAND); lt(a, 2, 0); bt(a, 'next')
    a.label('ask')
    for k in (0, 4, 8): a.lw(8, 17, 64+k); a.sw(8, 29, Q+k)
    a.li(8, 0x3F800000); a.sw(8, 29, Q+12)
    lf(a, 20, 19, 4); floor_query(a, Q, 20); a.branch(4, 2, 0, 'next')
    # depth under the terrain (Y down): joint + reach - terrain
    lf(a, 1, 17, 68); lf(a, 2, 18, 4); add(a, 1, 1, 2); sub(a, 1, 1, 0)
    lf(a, 2, 29, PEN); lt(a, 2, 1); bf(a, 'next'); sf(a, 1, 29, PEN)
    a.label('next'); a.addiu(18, 18, 8); a.addiu(20, 20, -1); a.branch(5, 20, 0, 'bone')
    lf(a, 1, 29, PEN); const(a, 2, -CLAMP_NONE+1.); lt(a, 1, 2); bf(a, 'checked')
    a.sw(0, 30, T['gc_lift']); const(a, 0, CLAMP_NONE); sf(a, 0, 30, T['gc_clear']); a.jump('done')
    a.label('checked')
    lf(a, 2, 30, T['gc_worst']); lt(a, 2, 1); bf(a, 'worst_kept'); sf(a, 1, 30, T['gc_worst'])
    a.label('worst_kept')
    const(a, 2, 0.); lt(a, 2, 1); bt(a, 'lift')
    a.sw(0, 30, T['gc_lift']); fp.fop(a, 7, 1, 1); sf(a, 1, 30, T['gc_clear']); a.jump('done')
    a.label('lift'); sf(a, 1, 30, T['gc_lift']); a.sw(0, 30, T['gc_clear'])
    for k in (0, 4, 8): a.lw(8, 23, 2384+k); a.sw(8, 29, POS+k); a.lw(8, 23, 2400+k); a.sw(8, 29, ROT+k)
    a.li(8, 0x3F800000); a.sw(8, 29, POS+12); a.sw(8, 29, ROT+12)
    lf(a, 0, 29, POS+4); sub(a, 0, 0, 1); sf(a, 0, 29, POS+4)
    a.move(4, 22); a.addiu(5, 29, POS); a.addiu(6, 29, ROT); a.lw(7, 23, 2596); a.call(A(0x1D7418))
    a.move(4, 23); a.call(A(0x24E2B0)); a.move(4, 23); a.call(A(0x24E3F8))
    a.label('done'); a.li(2, 1); tag.restore(a, 2); a.jr()
    data = a.finish(); assert GROUNDCLAMP+len(data) <= CLAMP_TABLE, len(data); return data


def clamp_table():
    return b''.join(struct.pack('<If', bone, reach) for bone, reach in CLAMP_BONES)


def root_code():
    """a0 role, a1 its capture row -> v0 placed. The sampled root, scaled into the arena, over the
    terrain and under the ceiling, plus the overlap guard's push. Called again by SEPARATE."""
    import tag_rush_scene as scene
    S, R = scene.S, scene.R
    POS, ROT, FIT_AT, FACE_AT, FACE_W, FACE_UP, FACE_FLAT = 0x300, 0x310, 0x320, 0x330, 0x340, 0x344, 0x348
    a = Assembler(ROOT); tag.save(a); a.move(20, 4); a.move(21, 5); a.li(16, STATE); a.li(17, scene.STATE)
    a.lw(8, 16, E['magic']); a.li(9, MAGIC); a.branch(5, 8, 9, 'no')
    a.i(11, 8, 20, 3); a.branch(4, 8, 0, 'no')
    a.lw(18, 16, E['plan']); a.lw(22, 21, R['actor']); a.move(4, 20); a.call(ROLE_MDL); a.move(23, 2)
    a.r(0, 8, 0, 20, ROLE_SHIFT); a.r(0x21, 30, 16, 8); a.addiu(30, 30, E['role'])
    bounds(a, 19, 'no')
    emit_fit_offset(a, 30, 17, FIT_AT, 'fit')
    emit_grip(a)
    a.lw(8, 17, S['ticks']); a.lw(9, 18, P['samples']); a.r(0x2B, 10, 8, 9); a.branch(5, 10, 0, 'sample'); a.addiu(8, 9, -1)
    a.label('sample'); a.r(0, 10, 0, 8, 4); a.r(0, 8, 0, 8, 2); a.r(0x21, 8, 8, 10)
    a.r(0, 9, 0, 20, 2); a.r(0x21, 9, 9, 18); a.lw(24, 9, P['roots'])
    a.r(0x21, 24, 24, 8)
    lf(a, 0, 24, RR['x']); lf(a, 2, 24, RR['z']); lf(a, 3, 16, E['kxz']); mul(a, 0, 0, 3); mul(a, 2, 2, 3)
    lf(a, 4, 16, E['cos']); lf(a, 5, 16, E['sin'])
    mul(a, 6, 0, 4); mul(a, 7, 2, 5); add(a, 6, 6, 7); lf(a, 7, 17, S['origin']); add(a, 6, 6, 7)
    lf(a, 7, 21, SEP); add(a, 6, 6, 7); lf(a, 7, 29, FIT_AT); add(a, 6, 6, 7); lf(a, 7, 29, GRIP_AT); add(a, 6, 6, 7)
    sf(a, 6, 29, POS)
    mul(a, 6, 2, 4); mul(a, 7, 0, 5); sub(a, 6, 6, 7); lf(a, 7, 17, S['origin']+8); add(a, 6, 6, 7)
    lf(a, 7, 21, SEP+8); add(a, 6, 6, 7); lf(a, 7, 29, FIT_AT+8); add(a, 6, 6, 7); lf(a, 7, 29, GRIP_AT+8); add(a, 6, 6, 7)
    sf(a, 6, 29, POS+8)
    a.sw(0, 29, POS+4); a.li(8, 0x3F800000); a.sw(8, 29, POS+12)
    # The terrain under this spot: asked again only when the fighter has moved.
    a.lw(8, 30, T['floor_state']); a.branch(4, 8, 0, 'ask')
    a.lw(8, 29, POS); a.lw(9, 30, T['floor_x']); a.branch(5, 8, 9, 'ask')
    a.lw(8, 29, POS+8); a.lw(9, 30, T['floor_z']); a.branch(4, 8, 9, 'floor_known')
    a.label('ask'); lf(a, 20, 19, 4); floor_query(a, POS, 20)
    a.li(8, 2); a.branch(4, 2, 0, 'floor_state'); sf(a, 0, 30, T['floor_y']); a.li(8, 1)
    a.label('floor_state'); a.sw(8, 30, T['floor_state'])
    a.lw(8, 29, POS); a.sw(8, 30, T['floor_x']); a.lw(8, 29, POS+8); a.sw(8, 30, T['floor_z'])
    a.label('floor_known'); a.lw(24, 30, T['floor_state'])
    # Reload the sample: the query lost every temporary.
    a.lw(8, 17, S['ticks']); a.lw(9, 18, P['samples']); a.r(0x2B, 10, 8, 9); a.branch(5, 10, 0, 'sample2'); a.addiu(8, 9, -1)
    a.label('sample2'); a.r(0, 10, 0, 8, 4); a.r(0, 8, 0, 8, 2); a.r(0x21, 8, 8, 10)
    a.r(0, 9, 0, 20, 2); a.r(0x21, 9, 9, 18); a.lw(25, 9, P['roots'])
    a.r(0x21, 25, 25, 8)
    lf(a, 10, 16, E['ky']); lf(a, 11, 17, S['origin']+4); lf_weight(a, 12, 25, RR['floor'])
    # f13 = the terrain here (or where the plan expects it when nothing answered)
    lf(a, 13, 18, P['ground']); mul(a, 13, 13, 10); add(a, 13, 13, 11)
    a.li(8, 1); a.branch(5, 24, 8, 'floor_ready'); lf(a, 13, 30, T['floor_y'])
    a.label('floor_ready')
    const(a, 14, 1.); sub(a, 14, 14, 12)
    mul(a, 0, 11, 14); lf(a, 1, 25, RR['y']); mul(a, 1, 1, 10); add(a, 0, 0, 1); mul(a, 1, 12, 13); add(a, 0, 0, 1)
    lf(a, 1, 29, FIT_AT+4); add(a, 0, 0, 1); lf(a, 1, 29, GRIP_AT+4); add(a, 0, 0, 1)
    # Stay above the terrain (the plan's clearance fades out toward a floor key) and under the ceiling.
    # While an attach cue actively pins this role to its holder's limb, let it track the limb without terrain pushback.
    a.lw(8, 16, E['attach']+AT['active']); a.branch(4, 8, 0, 'root_clear')
    a.lw(9, 16, E['attach']+AT['role']); a.branch(4, 9, 20, 'ceiling')
    a.label('root_clear')
    a.li(8, 1); a.branch(5, 24, 8, 'ceiling')
    lf(a, 1, 18, P['clearance']); mul(a, 1, 1, 10); mul(a, 1, 1, 14); sub(a, 1, 13, 1)
    lt(a, 1, 0); bf(a, 'ceiling'); mov(a, 0, 1)
    a.label('ceiling'); lf(a, 2, 19, 4); const(a, 3, CEILING_MARGIN); mul(a, 3, 3, 10); add(a, 2, 2, 3)
    a.li(8, 1); a.branch(5, 24, 8, 'under'); lt(a, 1, 2); bt(a, 'placed')
    a.label('under'); lt(a, 0, 2); bf(a, 'placed'); mov(a, 0, 2)
    a.label('placed'); sf(a, 0, 29, POS+4)
    lf_angle(a, 0, 25, RR['pitch']); sf(a, 0, 29, ROT); lf_angle(a, 0, 25, RR['roll']); sf(a, 0, 29, ROT+8)
    lf_angle(a, 0, 25, RR['yaw']); lf(a, 1, 16, E['yaw']); add(a, 0, 0, 1)
    # A clip authored facing backwards plays turned half a turn about the root.
    a.lw(8, 30, T['flags']); a.i(12, 8, 8, compiled.FLIP); a.branch(4, 8, 0, 'unflipped')
    const(a, 1, math.pi); add(a, 0, 0, 1)
    a.label('unflipped'); sf(a, 0, 29, ROT+4)
    a.li(8, 0x3F800000); a.sw(8, 29, ROT+12)
    # Beams imply facing (PLAN-SCHEMA "Facing and charge fixes", as the animatic does it): from 8 frames before a
    # beam's charge (the facing cue) to 8 frames after its stop the firing fighter's VISIBLE front turns toward the
    # beam's target, eased in and out; the plan's yaw is only where the turn starts. A target steeper than
    # FACE_STEEP keeps the plan's yaw and pitch; one 20..75 deg above / below also gets a lean toward it.
    a.i(11, 8, 20, 2); a.branch(4, 8, 0, 'faced')
    a.r(0, 8, 0, 20, 2); a.r(0x21, 8, 8, 16); a.lw(9, 8, E['face']); a.branch(4, 9, 0, 'faced')
    a.lw(10, 17, S['ticks']); a.r(0x23, 10, 10, 9); a.addiu(10, 10, 1); itof(a, 2, 10); const(a, 3, 1./FACE_TICKS); mul(a, 2, 2, 3)
    a.r(0, 8, 0, 20, 2); a.r(0x21, 8, 8, 16); a.lw(9, 8, E['faceoff']); a.branch(4, 9, 0, 'face_in')
    a.lw(10, 17, S['ticks']); a.r(0x23, 10, 10, 9); a.addiu(10, 10, 1); itof(a, 4, 10); mul(a, 4, 4, 3)
    const(a, 3, 1.); sub(a, 4, 3, 4); const(a, 3, 0.); lt(a, 3, 4); bt(a, 'face_out')
    # eased out: the window is closed, the measured front forgotten
    a.r(0, 8, 0, 20, 2); a.r(0x21, 8, 8, 16); a.sw(0, 8, E['face']); a.sw(0, 8, E['faceoff']); a.sw(0, 8, E['front']); a.jump('faced')
    a.label('face_out'); lt(a, 4, 2); bf(a, 'face_in'); mov(a, 2, 4)
    a.label('face_in'); const(a, 3, 1.); lt(a, 3, 2); bf(a, 'face_w'); mov(a, 2, 3)
    a.label('face_w'); emit_smooth(a, 2, 3, 4); sf(a, 2, 29, FACE_W)
    a.r(0, 9, 0, 20, 4); a.r(0x21, 9, 9, 16); a.lw(4, 9, E['facespot']); a.addiu(5, 9, E['facespot']+4)
    a.branch(5, 4, 0, 'face_spot')
    a.r(0, 9, 0, 20, 5); a.r(0x21, 9, 9, 16); a.lw(10, 9, E['aim']+AIM['set']); a.li(4, VICTIM_CHEST); a.move(5, 0)
    a.branch(4, 10, 0, 'face_spot'); a.lw(4, 9, E['aim']+AIM['spot']); a.li(8, 0xFFFF); a.r(0x24, 4, 4, 8)
    a.addiu(5, 9, E['aim']+AIM['ox'])
    a.label('face_spot'); a.addiu(6, 29, FACE_AT); a.call(SPOT); a.branch(4, 2, 0, 'faced')
    lf(a, 12, 29, FACE_AT); lf(a, 0, 29, POS); sub(a, 12, 12, 0)
    lf(a, 13, 29, FACE_AT+8); lf(a, 0, 29, POS+8); sub(a, 13, 13, 0)
    mul(a, 0, 12, 12); mul(a, 1, 13, 13); add(a, 0, 0, 1); const(a, 1, 1.); lt(a, 0, 1); bt(a, 'faced')
    # the target's height over the chest (Y is down: + = above)
    lf(a, 1, 29, POS+4); lf(a, 2, 16, E['ky']); const(a, 3, CHEST_HEIGHT); mul(a, 2, 2, 3); sub(a, 1, 1, 2)
    lf(a, 2, 29, FACE_AT+4); sub(a, 14, 1, 2); sf(a, 14, 29, FACE_UP)
    # steeper than FACE_STEEP: the horizontal heading means nothing; the plan's yaw and pitch stay
    mul(a, 1, 14, 14); const(a, 2, 1./math.tan(FACE_STEEP)**2); mul(a, 1, 1, 2); lt(a, 0, 1); bt(a, 'faced')
    sqrt(a, 15, 0); sf(a, 15, 29, FACE_FLAT)
    a.call(A(0x28F740)); sf(a, 0, 29, FACE_AT+12)
    # "Facing" is the pose's VISIBLE front (FRONT measures it every tick of the window, charge and fire poses alike).
    a.move(4, 20); a.move(5, 21); a.call(FRONT)
    a.r(0, 8, 0, 20, 2); a.r(0x21, 8, 8, 16); lf(a, 1, 8, E['front'])
    lf(a, 0, 29, FACE_AT+12); sub(a, 0, 0, 1); sf(a, 0, 29, FACE_AT+12)
    # a lean toward a raised / lowered target, unless the plan pitches the fighter itself
    lf(a, 12, 29, FACE_UP); lf(a, 13, 29, FACE_FLAT); a.call(A(0x28F740))
    const(a, 1, 0.); mov(a, 3, 0); lt(a, 0, 1); bf(a, 'elev_abs'); sub(a, 3, 1, 0)
    a.label('elev_abs'); const(a, 4, PITCH_MIN); lt(a, 3, 4); bt(a, 'pitched')
    lf(a, 5, 29, ROT); mov(a, 6, 5); lt(a, 5, 1); bf(a, 'pitch_abs'); sub(a, 6, 1, 5)
    a.label('pitch_abs'); const(a, 4, PITCH_AUTHORED); lt(a, 4, 6); bt(a, 'pitched')
    const(a, 4, -PITCH_SHARE); mul(a, 0, 0, 4); sub(a, 0, 0, 5); lf(a, 2, 29, FACE_W); mul(a, 0, 0, 2)
    add(a, 5, 5, 0); sf(a, 5, 29, ROT)
    a.label('pitched'); lf(a, 2, 29, FACE_W)
    a.label('face_weight'); lf(a, 0, 29, FACE_AT+12); lf(a, 1, 29, ROT+4); sub(a, 0, 0, 1)
    const(a, 4, math.pi); const(a, 5, TURN)
    a.label('face_wrap_high'); lt(a, 4, 0); bf(a, 'face_wrap_low'); sub(a, 0, 0, 5); a.jump('face_wrap_high')
    a.label('face_wrap_low'); sub(a, 6, 0, 0); sub(a, 6, 6, 4); lt(a, 0, 6); bf(a, 'face_turn'); add(a, 0, 0, 5); a.jump('face_wrap_low')
    a.label('face_turn'); mul(a, 0, 0, 2); add(a, 1, 1, 0); sf(a, 1, 29, ROT+4)
    a.label('faced')
    # Angles into -pi..pi: the object matrix is built with the VU0 rotation, whose sine / cosine only hold within one
    # turn (a yaw of 8 rad drew the body mirrored while model+2404 read right).
    scene.finite(a, 29, (POS, POS+4, POS+8, ROT, ROT+4, ROT+8), 'no')
    for k in (0, 4, 8):
        lf(a, 0, 29, ROT+k); const(a, 4, math.pi); const(a, 5, TURN); a.li(9, 8)
        a.label(f'wrap_hi{k}'); lt(a, 4, 0); bf(a, f'wrap_lo{k}'); sub(a, 0, 0, 5); a.addiu(9, 9, -1); a.branch(5, 9, 0, f'wrap_hi{k}')
        a.label(f'wrap_lo{k}'); const(a, 6, -math.pi); lt(a, 0, 6); bf(a, f'wrapped{k}'); add(a, 0, 0, 5); a.addiu(9, 9, -1)
        a.branch(5, 9, 0, f'wrap_lo{k}')
        a.label(f'wrapped{k}'); sf(a, 0, 29, ROT+k)
    a.branch(5, 20, 0, 'root_actor')
    a.lw(8, 16, E['fus_on']); a.branch(4, 8, 0, 'root_actor')
    a.move(4, 23); a.addiu(5, 29, POS); a.addiu(6, 29, ROT); a.call(A(0x1D3128)); a.jump('root_placed')
    a.label('root_actor')
    a.move(4, 22); a.addiu(5, 29, POS); a.addiu(6, 29, ROT); a.lw(7, 23, 2596); a.call(A(0x1D7418))
    a.label('root_placed')
    # The hand-back keeps this facing instead of the one from before the scene.
    a.sw(0, 21, END_ROTATION); a.lw(8, 29, ROT+4); a.sw(8, 21, END_ROTATION+4); a.sw(0, 21, END_ROTATION+8)
    a.li(8, 0x3F800000); a.sw(8, 21, END_ROTATION+12); a.li(8, MAGIC); a.sw(8, 21, END_FACING)
    a.li(2, 1); a.jump('done')
    a.label('no'); fail(a, 'root'); a.move(2, 0)
    a.label('done'); tag.restore(a, 2); a.jr()
    data = a.finish(); assert ROOT+len(data) <= SEPARATE, len(data); return data


VICTIM_CHEST = plan_format.VICTIM | 17 << 8


HEAD_BONES = ((17, .15), (46, .35), (47, .5))     # upper spine, neck, head: shares of the turn
HEAD_BONE = 47
HEAD_YAW, HEAD_PITCH = math.radians(45.), math.radians(25.)
HEAD_MARGIN = math.radians(15.)  # further round than the limit + this: the look eases off instead of holding
HEAD_STEP = math.radians(4.)     # the turn changes by at most this much per tick (no flips, eased across cuts)


def head_code():
    """a0 role, a1 its capture row -> v0 1 when the neck was turned (the caller rebuilds the matrices).

    After the pose is sampled: the look turns toward a `look` target or, while the fighter charges or fires a beam,
    toward that beam's target. The wanted turn (relative to the body's facing) is limited to HEAD_YAW sideways and
    HEAD_PITCH up / down; a target further round than the limit + HEAD_MARGIN gives no turn at all (the look eases
    off). The turn in force follows the wanted one by at most HEAD_STEP per tick, so it eases in and out, never flips
    sides in one frame and rides through body turns, vanishes and cuts. It is spread over the upper spine, the neck and
    the head (HEAD_BONES), each bone turned by its share in its own frame, on top of the clip's pose."""
    import tag_rush_scene as scene
    import tag_rush_full_nelson_native as nelson
    S, R = scene.S, scene.R
    a = Assembler(HEAD); tag.save(a); a.addiu(29, 29, -0x2000); m = nelson.Math(a)
    TGT, D, F, C, U, V, Q, L, L2, ANG, WANT, SAVE, REF = (m.slot() for _ in range(13))
    a.move(20, 4); a.move(21, 5); a.li(16, STATE); a.li(17, scene.STATE)
    a.lw(8, 16, E['magic']); a.li(9, MAGIC); a.branch(5, 8, 9, 'no')
    a.i(11, 8, 20, 3); a.branch(4, 8, 0, 'no')
    a.move(4, 20); a.call(ROLE_MDL); a.move(22, 2); full.pointer(a, 22, 0x1700, 'no')
    # the body's visible front: the root's yaw plus the pose's own turn while a facing window measures it
    lf(a, 0, 22, 2404); a.i(11, 8, 20, 2); a.branch(4, 8, 0, 'ref_set')
    a.r(0, 8, 0, 20, 2); a.r(0x21, 8, 8, 16); lf(a, 1, 8, E['front']); add(a, 0, 0, 1)
    a.label('ref_set'); m.store(REF)
    a.lw(23, 22, 3436+4*HEAD_BONE); full.pointer(a, 23, 176, 'no')
    a.r(0, 24, 0, 20, 5); a.r(0x21, 24, 24, 16); a.addiu(24, 24, E['look'])
    m.constant(WANT, 0.); m.constant(WANT+4, 0.)
    # which target: a look window, else the beam being charged / fired, else none (the turn eases back to 0)
    a.lw(9, 24, LOOK['until']); a.lw(10, 17, S['ticks']); a.r(0x2B, 11, 10, 9); a.branch(4, 11, 0, 'beam_target')
    a.lw(4, 24, LOOK['spot']); a.li(8, 0xFFFF); a.r(0x24, 4, 4, 8); a.addiu(5, 24, LOOK['ox']); a.jump('resolve')
    a.label('beam_target'); a.i(11, 8, 20, 2); a.branch(4, 8, 0, 'smooth')
    a.r(0, 8, 0, 20, 2); a.r(0x21, 8, 8, 16); a.lw(9, 8, E['face']); a.branch(4, 9, 0, 'smooth')
    a.r(0, 9, 0, 20, 4); a.r(0x21, 9, 9, 16); a.lw(4, 9, E['facespot']); a.addiu(5, 9, E['facespot']+4)
    a.branch(5, 4, 0, 'resolve')
    a.r(0, 9, 0, 20, 5); a.r(0x21, 9, 9, 16); a.lw(10, 9, E['aim']+AIM['set']); a.li(4, VICTIM_CHEST); a.move(5, 0)
    a.branch(4, 10, 0, 'resolve'); a.lw(4, 9, E['aim']+AIM['spot']); a.li(8, 0xFFFF); a.r(0x24, 4, 4, 8)
    a.addiu(5, 9, E['aim']+AIM['ox'])
    a.label('resolve'); a.addiu(6, 29, TGT); a.call(SPOT); a.branch(4, 2, 0, 'smooth')
    for i in range(3): m.load(TGT+4*i); a.i(49, 1, 23, 64+4*i); sub(a, 0, 0, 1); m.store(D+4*i)
    # wanted heading relative to the facing (wrapped) and pitch (up is -Y)
    m.load(D, 12); m.load(D+8, 13); a.call(A(0x28F740)); m.load(REF, 1); sub(a, 0, 0, 1)
    const(a, 4, math.pi); const(a, 5, TURN)
    a.label('hw_high'); lt(a, 4, 0); bf(a, 'hw_low'); sub(a, 0, 0, 5); a.jump('hw_high')
    a.label('hw_low'); const(a, 6, -math.pi); lt(a, 0, 6); bf(a, 'hw_done'); add(a, 0, 0, 5); a.jump('hw_low')
    a.label('hw_done'); m.store(ANG)
    m.load(D, 0); mul(a, 0, 0, 0); m.load(D+8, 1); mul(a, 1, 1, 1); add(a, 0, 0, 1); sqrt(a, 13, 0)
    m.load(D+4, 0); const(a, 1, 0.); sub(a, 12, 1, 0); a.call(A(0x28F740)); m.store(ANG+4)
    # beyond the limit + margin: no turn; else clamp to the limit
    for k, limit in ((0, HEAD_YAW), (4, HEAD_PITCH)):
        m.load(ANG+k); const(a, 1, limit+HEAD_MARGIN); lt(a, 1, 0); bt(a, 'smooth')
        const(a, 1, -(limit+HEAD_MARGIN)); lt(a, 0, 1); bt(a, 'smooth')
        const(a, 1, limit); lt(a, 1, 0); bf(a, f'cl_hi{k}'); mov(a, 0, 1)
        a.label(f'cl_hi{k}'); const(a, 1, -limit); lt(a, 0, 1); bf(a, f'cl_lo{k}'); mov(a, 0, 1)
        a.label(f'cl_lo{k}'); m.store(WANT+k)
    # the turn in force follows the wanted one by at most HEAD_STEP per tick
    a.label('smooth'); a.li(8, 0)
    for k, off in ((0, LOOK['yaw']), (4, LOOK['pitch'])):
        lf(a, 0, 24, off); m.load(WANT+k, 1); sub(a, 1, 1, 0)
        const(a, 2, HEAD_STEP); lt(a, 2, 1); bf(a, f'st_hi{k}'); mov(a, 1, 2)
        a.label(f'st_hi{k}'); const(a, 2, -HEAD_STEP); lt(a, 1, 2); bf(a, f'st_lo{k}'); mov(a, 1, 2)
        a.label(f'st_lo{k}'); add(a, 0, 0, 1); sf(a, 0, 24, off)
        # (still turned when |value| > 0.001)
        const(a, 1, .001); lt(a, 1, 0); bf(a, f'neg{k}'); a.li(8, 1)
        a.label(f'neg{k}'); const(a, 1, -.001); lt(a, 0, 1); bf(a, f'zero{k}'); a.li(8, 1)
        a.label(f'zero{k}')
    a.branch(4, 8, 0, 'no')
    # body facing F; per bone: the direction turned by its share, in the bone's own frame, on top of the clip
    m.load(REF, 12); a.call(A(0x11F588)); m.store(F)
    m.load(REF, 12); a.call(A(0x11F620)); m.store(F+8); m.constant(F+4, 0.); m.constant(F+12, 0.)
    for bone, share in HEAD_BONES:
        nxt = f'bone{bone}'
        a.lw(25, 22, 3436+4*bone); full.pointer(a, 25, 176, nxt, temp=8, test=9)
        lf(a, 0, 24, LOOK['yaw']); const(a, 1, share); mul(a, 0, 0, 1); m.load(REF, 1); add(a, 0, 0, 1); m.store(ANG)
        lf(a, 0, 24, LOOK['pitch']); const(a, 1, share); mul(a, 0, 0, 1); m.store(ANG+4)
        m.load(ANG+4, 12); a.call(A(0x11F588)); const(a, 1, 0.); sub(a, 0, 1, 0); m.store(C+4)
        m.load(ANG+4, 12); a.call(A(0x11F620)); m.store(ANG+8)
        m.load(ANG, 12); a.call(A(0x11F588)); m.load(ANG+8, 1); mul(a, 0, 0, 1); m.store(C)
        m.load(ANG, 12); a.call(A(0x11F620)); m.load(ANG+8, 1); mul(a, 0, 0, 1); m.store(C+8); m.constant(C+12, 0.)
        m.local(U, 22, bone, F); m.constant(U+12, 0.); m.local(V, 22, bone, C); m.constant(V+12, 0.)
        m.fromto(Q, U, V)
        a.lw(25, 22, 3436+4*bone)
        for i in range(4): a.i(49, 0, 25, 160+4*i); m.store(L+4*i)
        m.qmul(L2, L, Q)
        scene.finite(a, 29, tuple(L2+4*i for i in range(4)), nxt)
        a.lw(25, 22, 3436+4*bone)
        for i in range(4): m.load(L2+4*i); a.i(57, 0, 25, 160+4*i)
        a.label(nxt)
    a.li(2, 1); a.jump('done')
    m.helpers()
    a.label('no'); a.move(2, 0)
    a.label('done'); a.addiu(29, 29, 0x2000); tag.restore(a, 2); a.jr()
    data = a.finish(); assert HEAD+len(data) <= HEAD_END, len(data); return data


def spot_code():
    """a0 target word (role | bone << 8; role 3 = a fixed point of the scene), a1 its offset (three floats in
    plan units, anchor axes) or 0, a2 out -> out = the world point (x, y, z, 1), v0 = 1 (0: no such point).
    A fighter's bone is where the posed model has it now."""
    import tag_rush_scene as scene
    S, R = scene.S, scene.R
    a = Assembler(SPOT); tag.save(a); a.move(20, 4); a.move(21, 5); a.move(22, 6); a.li(16, STATE); a.li(17, scene.STATE)
    a.i(12, 8, 20, 255); a.i(11, 9, 8, 3); a.branch(4, 9, 0, 'fixed')
    a.move(4, 8); a.call(ROLE_ID); a.move(4, 2)
    a.r(2, 5, 0, 20, 8); a.i(12, 5, 5, 255); a.i(11, 9, 5, 59); a.branch(4, 9, 0, 'no')
    a.move(6, 22); a.call(A(0x2058E0)); a.jump('offset')
    a.label('fixed'); a.li(9, 3); a.branch(5, 8, 9, 'no')
    for off in (0, 4, 8): a.lw(8, 17, S['origin']+off); a.sw(8, 22, off)
    a.label('offset'); a.li(8, 0x3F800000); a.sw(8, 22, 12); a.branch(4, 21, 0, 'checked')
    lf(a, 0, 21, 0); lf(a, 1, 21, 4); lf(a, 2, 21, 8); lf(a, 3, 16, E['kxz']); lf(a, 4, 16, E['cos']); lf(a, 5, 16, E['sin'])
    mul(a, 6, 0, 4); mul(a, 7, 2, 5); add(a, 6, 6, 7); mul(a, 6, 6, 3); lf(a, 7, 22, 0); add(a, 7, 7, 6); sf(a, 7, 22, 0)
    mul(a, 6, 2, 4); mul(a, 7, 0, 5); sub(a, 6, 6, 7); mul(a, 6, 6, 3); lf(a, 7, 22, 8); add(a, 7, 7, 6); sf(a, 7, 22, 8)
    lf(a, 6, 16, E['ky']); mul(a, 6, 1, 6); lf(a, 7, 22, 4); add(a, 7, 7, 6); sf(a, 7, 22, 4)
    a.label('checked'); scene.finite(a, 22, (0, 4, 8), 'no'); a.li(2, 1); a.jump('done')
    a.label('no'); a.move(2, 0)
    a.label('done'); tag.restore(a, 2); a.jr()
    data = a.finish(); assert SPOT+len(data) <= BEAMGEO, len(data); return data


def beam_geometry_code():
    """tag_rush_effects' beam geometry, while a plan plays: a0 the effect row, a1 its muzzle point, a2 its end
    point (both four floats, already the posed hand and the victim's chest). A beam_aim row of that role moves
    the muzzle to its bone and the end toward the aim: the tip reaches it `travel` ticks after the fire and, with
    `through`, goes on to twice that length. Returns nothing; leaves both points alone without a row."""
    import tag_rush_scene as scene
    import tag_rush_effects as effects
    S = scene.S
    AIMED = 0x300
    a = Assembler(BEAMGEO); tag.save(a); a.move(20, 4); a.move(21, 5); a.move(22, 6); a.li(16, STATE); a.li(17, scene.STATE)
    a.lw(8, 16, E['magic']); a.li(9, MAGIC); a.branch(5, 8, 9, 'done')
    a.li(9, effects.ROWS); a.r(0x23, 9, 20, 9); a.r(2, 18, 0, 9, 12); a.i(11, 9, 18, 2); a.branch(4, 9, 0, 'done')
    # A muzzle spot (the Spirit Bomb substitute): the beam / glow starts there.
    a.r(0, 8, 0, 18, 4); a.r(0x21, 8, 8, 16); a.addiu(8, 8, E['muzzle']); a.lw(4, 8, 0); a.branch(4, 4, 0, 'no_spot')
    a.li(9, 0xFFFF); a.r(0x24, 4, 4, 9); a.addiu(5, 8, 4); a.addiu(6, 29, AIMED); a.call(SPOT); a.branch(4, 2, 0, 'no_spot')
    for off in (0, 4, 8): a.lw(8, 29, AIMED+off); a.sw(8, 21, off)
    a.label('no_spot')
    a.r(0, 19, 0, 18, 5); a.r(0x21, 19, 19, 16); a.addiu(19, 19, E['aim'])
    a.lw(8, 19, AIM['set']); a.branch(4, 8, 0, 'done')
    # The muzzle the plan names: a point at the hands (modes 1..6, HANDPOINT) or a bone marker (31 / 45 / 54).
    a.lw(8, 19, AIM['spot']); a.r(2, 8, 0, 8, 16); a.i(12, 8, 8, 255); a.branch(4, 8, 0, 'muzzle_done')
    a.addiu(9, 8, -1); a.i(11, 9, 9, 6); a.branch(4, 9, 0, 'marker')
    a.lw(9, 19, AIM['spot']); a.r(2, 9, 0, 9, 24); a.i(12, 9, 9, 1); a.move(4, 18); a.branch(4, 9, 0, 'hands_own')
    a.move(4, 0)
    a.label('hands_own'); a.move(5, 8); a.call(ROLE_MDL); a.move(4, 2)
    full.pointer(a, 4, 0x1700, 'muzzle_done', temp=9, test=10); a.addiu(6, 29, AIMED); a.move(7, 22); a.call(HANDPOINT)
    a.branch(4, 2, 0, 'muzzle_done')
    # the native context of this beam is bound to bone 52 (MUZZLEBONE): put that bone on the muzzle point
    a.r(0, 4, 0, 18, 9); a.li(9, scene.ROWS); a.r(0x21, 4, 4, 9); a.lw(4, 4, scene.R['model'])
    a.lw(10, 4, 3436+4*MUZZLE_BONE); full.pointer(a, 10, 80, 'muzzle_point', temp=8, test=9)
    for off in (0, 4, 8): a.lw(8, 29, AIMED+off); a.sw(8, 10, 64+off)
    a.jump('muzzle_point')
    a.label('marker')
    a.move(5, 8); a.move(4, 18); a.call(ROLE_ID); a.move(4, 2)
    a.addiu(6, 29, AIMED); a.call(A(0x2058E0))
    a.label('muzzle_point')
    scene.finite(a, 29, (AIMED, AIMED+4, AIMED+8), 'muzzle_done')
    for off in (0, 4, 8): a.lw(8, 29, AIMED+off); a.sw(8, 21, off)
    a.label('muzzle_done')
    a.lw(4, 19, AIM['spot']); a.li(9, 0xFFFF); a.r(0x24, 4, 4, 9); a.addiu(5, 19, AIM['ox']); a.addiu(6, 29, AIMED)
    a.call(SPOT); a.branch(4, 2, 0, 'done')
    # u = (ticks since the fire + 1) / travel, at least a sliver (the charge sits at the muzzle), at most 1 (2 through)
    const(a, 0, 1.)
    a.lw(8, 19, AIM['travel']); a.branch(4, 8, 0, 'reach')
    a.lw(9, 17, S['ticks']); a.lw(10, 19, AIM['fire']); a.r(0x23, 9, 9, 10); a.addiu(9, 9, 1)
    itof(a, 0, 9); itof(a, 1, 8); div(a, 0, 0, 1)
    const(a, 1, .05); lt(a, 0, 1); bf(a, 'reach_low'); mov(a, 0, 1)
    a.label('reach_low'); const(a, 1, 1.); a.lw(8, 19, AIM['through']); a.branch(4, 8, 0, 'reach_cap'); const(a, 1, 2.)
    a.label('reach_cap'); lt(a, 1, 0); bf(a, 'reach_inset'); mov(a, 0, 1)
    a.label('reach_inset')
    a.lw(8, 19, AIM['through']); a.branch(5, 8, 0, 'reach')
    fp.fconst(a, 1, 0.)
    for off in (0, 4, 8):
        lf(a, 2, 29, AIMED+off); lf(a, 3, 21, off); sub(a, 2, 2, 3); mul(a, 2, 2, 2); add(a, 1, 1, 2)
    const(a, 2, 1e-4); lt(a, 1, 2); bt(a, 'reach')
    sqrt(a, 1, 1); const(a, 2, .20); mul(a, 2, 2, 1)
    lf(a, 3, 16, E['kxz']); const(a, 4, 3.5); mul(a, 3, 3, 4)
    lt(a, 3, 2); bf(a, 'inset_min'); mov(a, 2, 3)
    a.label('inset_min'); sub(a, 2, 1, 2); div(a, 2, 2, 1)
    lt(a, 2, 0); bf(a, 'reach'); mov(a, 0, 2)
    a.label('reach')
    for off in (0, 4, 8):
        lf(a, 1, 29, AIMED+off); lf(a, 2, 21, off); sub(a, 1, 1, 2); mul(a, 1, 1, 0); add(a, 1, 1, 2); sf(a, 1, 22, off)
    a.label('done'); tag.restore(a); a.jr()
    data = a.finish(); assert BEAMGEO+len(data) <= SELECT, len(data); return data


# Pair attacks (tag_plans.PAIRS): PAIRS+0 entry count, +4 the Team Spirit Bomb switch (nonzero = that pair is
# offered; a second input sets it, default off), +8 the last selection (diagnostics), entries from +16:
# 16-bit dasher character, partner character (ANY matches all), variant, flags (1 swap the two attacker rows so the plan's lead
# is the partner, 2 only while the switch is on).
PAIR_COUNT, PAIR_SWITCH, PAIR_LAST, PAIR_ROWS = PAIRS, PAIRS+4, PAIRS+8, PAIRS+16
SWAP, NEEDS_SWITCH = 1, 2
ANY = 0xFFFF                # a character field that matches every fighter


def select_code():
    """a0 the dashing fighter's character, a1 its partner's -> v0 = variant | swap << 8 | 1 << 16 of the first
    matching pair row, or 0. Leaf; t0..t4."""
    a = Assembler(SELECT); a.move(2, 0); a.li(8, PAIR_COUNT); a.lw(9, 8); a.li(8, PAIR_ROWS)
    a.i(11, 10, 9, (PAIRS_END-PAIR_ROWS)//8+1); a.branch(4, 10, 0, 'done')
    a.label('row'); a.branch(4, 9, 0, 'done')
    a.li(12, ANY)
    lhu(a, 10, 8, 0); a.branch(4, 10, 4, 'lead_ok'); a.branch(5, 10, 12, 'next')
    a.label('lead_ok'); lhu(a, 10, 8, 2); a.branch(4, 10, 5, 'partner_ok'); a.branch(5, 10, 12, 'next')
    a.label('partner_ok')
    lhu(a, 11, 8, 6); a.i(12, 12, 11, NEEDS_SWITCH); a.branch(4, 12, 0, 'take')
    a.li(12, PAIR_SWITCH); a.lw(12, 12); a.branch(4, 12, 0, 'next')
    a.label('take'); lhu(a, 10, 8, 4); a.i(12, 11, 11, SWAP); a.r(0, 11, 0, 11, 8); a.r(0x25, 2, 10, 11)
    a.li(12, 0x10000); a.r(0x25, 2, 2, 12); a.li(12, PAIR_LAST); a.sw(2, 12); a.jump('done')
    a.label('next'); a.addiu(8, 8, 8); a.addiu(9, 9, -1); a.jump('row')
    a.label('done'); a.jr()
    data = a.finish(); assert SELECT+len(data) <= PAIRS, len(data); return data


def pair_table(rows=None, switch=None):
    """The pair rows of the active plans (tag_plans.pair_rows) and the switch's starting value."""
    import tag_plans
    if rows is None: rows = tag_plans.pair_rows()
    if switch is None: switch = tag_plans.spirit_bomb_switch()
    data = struct.pack('<4I', len(rows), int(bool(switch)), 0, 0)
    data += b''.join(struct.pack('<4H', *row) for row in rows)
    assert PAIR_ROWS+8*len(rows) <= PAIRS_END, len(rows)
    return data


def separate_code():
    """After all three poses: push overlapping bodies apart, then re-pose (BT4's paired-scene guard).

    The two attackers are sampled at eleven bones each, with per-bone radii scaled by the live model scale,
    and share their push. Against the victim only the torsos are compared (limbs are meant to connect) and
    the attacker alone moves. The push persists, decays slowly when clear and never exceeds
    SEPARATION_LIMIT. v0 success (0 cancels the scene)."""
    import tag_rush_scene as scene
    a = Assembler(SEPARATE); tag.save(a)
    a.li(8, STATE); a.lw(9, 8, E['magic']); a.li(10, MAGIC); a.branch(5, 9, 10, 'no')
    a.lw(9, 8, E['held']); a.branch(5, 9, 0, 'yes')
    a.sw(0, 29, 0x370)
    # The holds in force on this tick (grabs, formations): a mask of the pairs the guard leaves alone.
    a.sw(0, 29, 0x378); a.lw(9, 8, E['plan']); a.lw(10, 9, P['cues']); a.lw(11, 9, P['cue_count'])
    a.li(12, scene.STATE); a.lw(12, 12, scene.S['ticks']); a.li(13, 60); a.r(0x19, 0, 12, 13); a.r(0x12, 13, 0, 0)
    a.label('holds'); a.branch(4, 11, 0, 'iterate')
    a.lw(14, 10, Q['verb']); a.li(15, compiled.VERB['hold']); a.branch(4, 14, 15, 'hold_cue')
    a.li(15, compiled.VERB['attach']); a.branch(5, 14, 15, 'hold_next')
    a.lw(8, 10, Q['a']); full.pointer(a, 8, 32, 'hold_next', temp=14, test=15)
    a.lw(14, 8, AT['t0']); a.r(0x2B, 15, 12, 14); a.branch(5, 15, 0, 'hold_next')
    a.lw(14, 8, AT['t1']); a.lw(15, 8, AT['rel']); a.r(0x21, 14, 14, 15)
    a.r(0x2B, 15, 12, 14); a.branch(4, 15, 0, 'hold_next')
    a.lw(14, 10, Q['role']); a.lw(15, 8, AT['to']); a.jump('hold_mask')
    a.label('hold_cue')
    a.lw(14, 10, Q['at']); a.li(15, ACTOR_HZ); a.r(0x19, 0, 14, 15); a.r(0x12, 14, 0, 0)
    a.r(0x2B, 15, 13, 14); a.branch(5, 15, 0, 'hold_next')
    a.lw(14, 10, Q['b']); a.r(0x2B, 15, 12, 14); a.branch(4, 15, 0, 'hold_next')
    a.lw(14, 10, Q['role']); a.lw(15, 10, Q['a'])
    a.label('hold_mask')
    a.r(0x21, 14, 14, 15); a.addiu(14, 14, -1)
    a.i(11, 15, 14, 3); a.branch(4, 15, 0, 'hold_next')
    a.li(15, 1); a.r(4, 15, 14, 15); a.lw(14, 29, 0x378); a.r(0x25, 14, 14, 15); a.sw(14, 29, 0x378)
    a.label('hold_next'); a.addiu(10, 10, compiled.CUE_ROW); a.addiu(11, 11, -1); a.jump('holds')
    a.label('iterate'); a.sw(0, 29, 0x374)
    for pair, (first, second, share) in enumerate(((0, 1, .5), (0, 2, 1.), (1, 2, 1.))):
        name = f'{first}{second}'; torso = second == 2; count = TORSO_BONES if torso else len(BODY)
        # A hold (grab, formation) lets this pair touch until its last tick.
        a.lw(9, 29, 0x378); a.i(12, 9, 9, 1 << pair); a.branch(5, 9, 0, 'pair_done'+name)
        if 1 in (first, second):
            a.li(8, STATE); a.lw(8, 8, E['fus_on']); a.branch(5, 8, 0, 'pair_done'+name)
        a.li(4, first); a.call(ROLE_MDL); a.move(20, 2)
        a.li(4, second); a.call(ROLE_MDL); a.move(21, 2)
        const(a, 10, -1e9)
        a.li(18, BODY_TABLE); a.li(22, count)
        a.label('outer'+name); a.lw(8, 18); a.r(0, 8, 0, 8, 2); a.r(0x21, 8, 8, 20); a.lw(8, 8, 3436)
        a.branch(4, 8, 0, 'outer_next'+name)
        full.pointer(a, 8, 80, 'no', temp=10, test=9); lf(a, 0, 8, 64); lf(a, 1, 8, 68); lf(a, 2, 8, 72)
        lf(a, 3, 18, 4); lf(a, 4, 20, 2592); mul(a, 3, 3, 4)
        if torso: const(a, 4, TORSO_SCALE); mul(a, 3, 3, 4)
        a.li(19, BODY_TABLE); a.li(23, count)
        a.label('inner'+name); a.lw(8, 19); a.r(0, 8, 0, 8, 2); a.r(0x21, 8, 8, 21); a.lw(8, 8, 3436)
        a.branch(4, 8, 0, 'shallow'+name)
        full.pointer(a, 8, 80, 'no', temp=10, test=9)
        const(a, 9, 0., temp=10)
        for k, off in enumerate((64, 68, 72)):
            lf(a, 5, 8, off); sub(a, 5, k, 5); mul(a, 5, 5, 5); add(a, 9, 9, 5)
        sqrt(a, 9, 9)
        lf(a, 6, 19, 4); lf(a, 7, 21, 2592); mul(a, 6, 6, 7)
        if torso: const(a, 7, TORSO_SCALE); mul(a, 6, 6, 7)
        add(a, 6, 6, 3)
        const(a, 7, CLEARANCE); add(a, 6, 6, 7); sub(a, 6, 6, 9)
        lt(a, 10, 6); bf(a, 'shallow'+name); mov(a, 10, 6)
        a.label('shallow'+name)
        a.addiu(19, 19, 8); a.addiu(23, 23, -1); a.branch(5, 23, 0, 'inner'+name)
        a.label('outer_next'+name)
        a.addiu(18, 18, 8); a.addiu(22, 22, -1); a.branch(5, 22, 0, 'outer'+name)
        const(a, 0, 0.); lt(a, 0, 10); bf(a, 'pair_done'+name)
        # Horizontal direction from the second root to the first.
        lf(a, 0, 20, 2384); lf(a, 1, 21, 2384); sub(a, 0, 0, 1)
        lf(a, 2, 20, 2392); lf(a, 1, 21, 2392); sub(a, 2, 2, 1)
        mul(a, 3, 0, 0); mul(a, 4, 2, 2); add(a, 3, 3, 4); sqrt(a, 3, 3)
        const(a, 4, .01); lt(a, 3, 4); bf(a, 'direction'+name)
        # Coincident roots: separate along the plan's X axis.
        a.li(8, STATE); lf(a, 0, 8, E['cos']); lf(a, 4, 8, E['sin']); const(a, 2, 0.); sub(a, 2, 2, 4); const(a, 3, 1.)
        a.label('direction'+name)
        div(a, 0, 0, 3); div(a, 2, 2, 3)
        const(a, 4, share); mul(a, 10, 10, 4)
        a.li(16, scene.ROWS+first*scene.STRIDE)
        for k, axis in ((0, 0), (8, 2)):
            lf(a, 5, 16, SEP+k); mul(a, 6, axis, 10); add(a, 5, 5, 6); sf(a, 5, 16, SEP+k)
            if share < 1:
                a.li(17, scene.ROWS+second*scene.STRIDE)
                lf(a, 5, 17, SEP+k); sub(a, 5, 5, 6); sf(a, 5, 17, SEP+k)
        a.li(8, 1); a.sw(8, 29, 0x374)
        a.label('pair_done'+name)
    for role in range(2):
        a.li(16, scene.ROWS+role*scene.STRIDE); const(a, 2, SEPARATION_LIMIT); const(a, 3, -SEPARATION_LIMIT)
        for k in (0, 8):
            lf(a, 0, 16, SEP+k); lt(a, 0, 3); bf(a, f'low{role}{k}'); mov(a, 0, 3)
            a.label(f'low{role}{k}'); lt(a, 2, 0); bf(a, f'high{role}{k}'); mov(a, 0, 2)
            a.label(f'high{role}{k}'); sf(a, 0, 16, SEP+k)
    a.lw(8, 29, 0x374); a.branch(4, 8, 0, 'clear')
    for role in range(2):
        if role == 1:
            a.li(8, STATE); a.lw(8, 8, E['fus_on']); a.branch(5, 8, 0, 'sep_skip1')
        a.li(4, role); a.li(5, scene.ROWS+role*scene.STRIDE); a.call(ROOT); a.branch(4, 2, 0, 'no')
        a.li(4, role); a.call(ROLE_MDL); a.move(16, 2); a.move(4, 16); a.call(A(0x24E2B0))
        a.move(4, 16); a.call(A(0x24E3F8))
        if role == 1: a.label('sep_skip1')
    a.lw(8, 29, 0x370); a.addiu(8, 8, 1); a.sw(8, 29, 0x370); a.li(9, 2); a.branch(5, 8, 9, 'iterate')
    a.jump('yes')
    a.label('clear'); a.lw(8, 29, 0x370); a.branch(5, 8, 0, 'yes')
    const(a, 1, SEPARATION_DECAY)
    for role in range(2):
        a.li(16, scene.ROWS+role*scene.STRIDE)
        for k in (0, 8): lf(a, 0, 16, SEP+k); mul(a, 0, 0, 1); sf(a, 0, 16, SEP+k)
    # The attackers' bodies over the real terrain (a flip over rising ground), before anything reads their bones.
    a.label('yes')
    for role in range(2): a.li(4, role); a.li(5, scene.ROWS+role*scene.STRIDE); a.call(GROUNDCLAMP)
    # A nelson or attach in force: place the tied fighter from the other's live bones on this very tick.
    a.call(nelson_attach.STEP); a.branch(4, 2, 0, 'no')
    a.call(ATTACH_STEP); a.branch(4, 2, 0, 'no')
    a.li(2, 1); a.jump('done')
    a.label('no'); a.move(2, 0)
    a.label('done'); tag.restore(a, 2); a.jr()
    data = a.finish(); assert SEPARATE+len(data) <= CAMERA, len(data); return data


def camera_code():
    """No arguments -> v0 success. The sampled camera written to the private scene camera."""
    import tag_rush_scene as scene
    import tag_rush_camera as camera
    S, R = scene.S, scene.R
    EYE, LOOK, M, LOOK_FIXED = 0x300, 0x310, 0x320, 0x3B0
    a = Assembler(CAMERA); tag.save(a); a.li(16, STATE); a.li(17, scene.STATE)
    a.lw(8, 16, E['magic']); a.li(9, MAGIC); a.branch(5, 8, 9, 'no')
    a.lw(18, 16, E['plan'])
    a.lw(8, 17, S['ticks']); a.lw(9, 18, P['samples']); a.r(0x2B, 10, 8, 9); a.branch(5, 10, 0, 'sample'); a.addiu(8, 9, -1)
    a.label('sample'); a.li(9, compiled.CAMERA_ROW); a.r(0x19, 0, 8, 9); a.r(0x12, 8, 0, 0)
    a.lw(19, 18, P['camera']); a.r(0x21, 19, 19, 8)
    lf_weight(a, 0, 19, CR['fit']); sf(a, 0, 16, E['fit'])
    lf(a, 20, 16, E['kxz']); lf(a, 21, 16, E['ky']); lf(a, 22, 16, E['cos']); lf(a, 23, 16, E['sin'])
    for name, fixed, bones_at, out in (('eye', CR['eye'], CR['eye_bones'], EYE), ('look', CR['look'], CR['look_bones'], LOOK)):
        # f0..f2 = the tracked bones' weighted sum, f3 = their total weight
        for reg in range(4): const(a, reg, 0.)
        for k in range(compiled.TRACKED):
            nxt = f'{name}_bone{k}'
            lhu(a, 8, 19, bones_at+4*k); a.li(9, compiled.NO_BONE); a.branch(4, 8, 9, nxt)
            a.i(12, 9, 8, 255); a.i(11, 10, 9, 3); a.branch(4, 10, 0, nxt)
            a.r(2, 13, 0, 8, 8); a.move(4, 9); a.call(ROLE_MDL); a.move(11, 2)
            a.i(11, 10, 13, 59); a.branch(4, 10, 0, nxt)
            a.r(0, 8, 0, 13, 2); a.r(0x21, 8, 8, 11); a.lw(12, 8, 3436)
            # A fighter without that bone is followed at its root.
            a.i(12, 10, 12, 3); a.branch(5, 10, 0, nxt+'_root'); a.li(10, 0x100000); a.r(0x2B, 10, 12, 10)
            a.branch(5, 10, 0, nxt+'_root'); a.addiu(12, 12, 64); a.jump(nxt+'_point')
            a.label(nxt+'_root'); a.addiu(12, 11, 2384)
            a.label(nxt+'_point'); lf_weight(a, 4, 19, bones_at+4*k+2, scratch=5)
            for axis in range(3): lf(a, 5, 12, 4*axis); mul(a, 5, 5, 4); add(a, axis, axis, 5)
            add(a, 3, 3, 4)
            a.label(nxt)
        const(a, 4, 1.); sub(a, 3, 4, 3)
        lf(a, 5, 19, fixed); mul(a, 5, 5, 20); lf(a, 6, 19, fixed+8); mul(a, 6, 6, 20)
        mul(a, 7, 5, 22); mul(a, 8, 6, 23); add(a, 7, 7, 8); lf(a, 8, 17, S['origin']); mul(a, 8, 8, 3)
        add(a, 7, 7, 8); add(a, 0, 0, 7); sf(a, 0, 29, out)
        lf(a, 7, 19, fixed+4); mul(a, 7, 7, 21); lf(a, 8, 17, S['origin']+4); mul(a, 8, 8, 3)
        add(a, 7, 7, 8); add(a, 1, 1, 7); sf(a, 1, 29, out+4)
        mul(a, 7, 6, 22); mul(a, 8, 5, 23); sub(a, 7, 7, 8); lf(a, 8, 17, S['origin']+8); mul(a, 8, 8, 3)
        add(a, 7, 7, 8); add(a, 2, 2, 7); sf(a, 2, 29, out+8)
    # A plan with lenses ("lens": "dolly"): the key's field of view is played as the native player plays it, the eye
    # moved along its line to the look point (f0..f2 here) by the sampled factor, never nearer than LENS_NEAR to it.
    # f3 (the look point's fixed share) is kept.
    lhu(a, 8, 19, CR['lens']); a.branch(4, 8, 0, 'lens_done')
    lf16(a, 4, 19, CR['lens'], 1./4096.)
    for f, off in enumerate((0, 4, 8)): lf(a, 5+f, 29, EYE+off); sub(a, 5+f, 5+f, f)
    mul(a, 8, 5, 5); mul(a, 9, 6, 6); add(a, 8, 8, 9); mul(a, 9, 7, 7); add(a, 8, 8, 9); sqrt(a, 8, 8)
    mul(a, 9, 8, 4); const(a, 10, LENS_NEAR); lt(a, 9, 10); bf(a, 'lens_k'); div(a, 4, 10, 8)
    a.label('lens_k')
    for f, off in enumerate((0, 4, 8)): mul(a, 5+f, 5+f, 4); add(a, 5+f, 5+f, f); sf(a, 5+f, 29, EYE+off)
    a.label('lens_done')
    scene.finite(a, 29, (EYE, EYE+4, EYE+8, LOOK, LOOK+4, LOOK+8), 'no')
    # The eye never sinks under the real terrain: a plan's floor is nominal, this arena's ground is not.
    # The fixed part of the look-at point rises by the same amount (the shot keeps its framing); its
    # tracked part already follows the real bodies. No terrain answer: the shot is used as authored.
    sf(a, 3, 29, LOOK_FIXED)
    bounds(a, 25, 'eye_clear'); lf(a, 20, 25, 4); floor_query(a, EYE, 20); a.branch(4, 2, 0, 'eye_clear')
    const(a, 1, EYE_CLEARANCE); sub(a, 0, 0, 1); lf(a, 2, 29, EYE+4); lt(a, 0, 2); bf(a, 'eye_clear')
    sf(a, 0, 29, EYE+4); sub(a, 0, 0, 2); lf(a, 1, 29, LOOK_FIXED); mul(a, 0, 0, 1)
    lf(a, 1, 29, LOOK+4); add(a, 1, 1, 0); sf(a, 1, 29, LOOK+4)
    a.label('eye_clear')
    # A stage object (tree, rock, wall) between the subject and the eye: the eye comes forward to just short of it
    # (the game's own camera trace, radius 2). Hits within TRACE_KEEP of the subject are left alone (the ground under
    # a low shot, the subject's own spot).
    TRACE = 0x3D0
    a.li(8, 0x3F800000); a.sw(8, 29, EYE+12); a.sw(8, 29, LOOK+12)
    a.addiu(4, 29, TRACE); a.addiu(5, 29, LOOK); a.addiu(6, 29, EYE); a.addiu(7, 29, TRACE+16); a.addiu(8, 29, TRACE+20)
    a.call(A(0x23EC48)); a.branch(4, 2, 0, 'eye_free')
    scene.finite(a, 29, (TRACE, TRACE+4, TRACE+8), 'eye_free')
    for f, off in enumerate((0, 4, 8)): lf(a, f, 29, TRACE+off); lf(a, 3, 29, LOOK+off); sub(a, f, f, 3)
    mul(a, 3, 0, 0); mul(a, 4, 1, 1); add(a, 3, 3, 4); mul(a, 4, 2, 2); add(a, 3, 3, 4); sqrt(a, 3, 3)
    const(a, 4, TRACE_KEEP); lt(a, 3, 4); bt(a, 'eye_free')
    const(a, 4, TRACE_GAP); sub(a, 4, 3, 4); div(a, 4, 4, 3)
    for f, off in enumerate((0, 4, 8)): mul(a, f, f, 4); lf(a, 5, 29, LOOK+off); add(a, f, f, 5); sf(a, f, 29, EYE+off)
    a.label('eye_free')
    # Stage objects (tree canopies are not in that collision): the eye comes in front of the first one's sphere.
    a.addiu(4, 29, LOOK); a.addiu(5, 29, EYE); a.call(CAMCLEAR)
    # Never inside a body: the eye is pushed out of a sphere round each fighter's pelvis, chest and head.
    a.li(20, 0)
    a.label('body_role'); a.li(8, 1); a.branch(5, 20, 8, 'body_mdl')
    a.lw(8, 16, E['fus_on']); a.branch(5, 8, 0, 'body_next_role')
    a.label('body_mdl'); a.move(4, 20); a.call(ROLE_MDL); a.move(21, 2)
    full.pointer(a, 21, 0x1700, 'body_next_role'); a.li(22, 0)
    a.label('body_bone'); a.li(8, (47 << 16) | (17 << 8) | 3); a.r(0, 9, 0, 22, 3); a.r(6, 8, 9, 8); a.i(12, 8, 8, 255)
    a.r(0, 8, 0, 8, 2); a.r(0x21, 8, 8, 21); a.lw(10, 8, 3436); full.pointer(a, 10, 80, 'body_next_bone', temp=11, test=12)
    for f, off in enumerate((0, 4, 8)): lf(a, f, 29, EYE+off); lf(a, 3, 10, 64+off); sub(a, f, f, 3)
    mul(a, 3, 0, 0); mul(a, 4, 1, 1); add(a, 3, 3, 4); mul(a, 4, 2, 2); add(a, 3, 3, 4)
    const(a, 4, BODY_CLEARANCE*BODY_CLEARANCE, temp=11); lt(a, 3, 4); bf(a, 'body_next_bone')
    const(a, 4, .0001, temp=11); lt(a, 3, 4); bt(a, 'body_next_bone')
    sqrt(a, 3, 3); const(a, 4, BODY_CLEARANCE, temp=11); div(a, 4, 4, 3)
    for f, off in enumerate((0, 4, 8)): mul(a, f, f, 4); lf(a, 5, 10, 64+off); add(a, f, f, 5); sf(a, f, 29, EYE+off)
    a.label('body_next_bone'); a.addiu(22, 22, 1); a.li(8, 3); a.branch(5, 22, 8, 'body_bone')
    a.label('body_next_role'); a.addiu(20, 20, 1); a.li(8, 3); a.branch(5, 20, 8, 'body_role')
    # forward = (look-eye)/length; right = (forward.z, 0, -forward.x) normalised; down = forward x right.
    for f, off in enumerate((0, 4, 8)): lf(a, f, 29, LOOK+off); lf(a, 3, 29, EYE+off); sub(a, f, f, 3)
    mul(a, 3, 0, 0); mul(a, 4, 1, 1); add(a, 3, 3, 4); mul(a, 4, 2, 2); add(a, 3, 3, 4); sqrt(a, 3, 3)
    const(a, 4, .001); lt(a, 3, 4); bt(a, 'no')
    for f in range(3): div(a, f, f, 3)
    mul(a, 3, 0, 0); mul(a, 4, 2, 2); add(a, 3, 3, 4); sqrt(a, 3, 3)
    const(a, 4, .001); lt(a, 3, 4); bt(a, 'no')
    div(a, 4, 2, 3); div(a, 5, 0, 3); const(a, 6, 0.); sub(a, 5, 6, 5)       # right = (f4, 0, f5)
    mul(a, 6, 1, 5)                                                          # down.x = Fy*Rz
    mul(a, 7, 2, 4); mul(a, 8, 0, 5); sub(a, 7, 7, 8)                        # down.y = Fz*Rx - Fx*Rz
    mul(a, 8, 1, 4); const(a, 9, 0.); sub(a, 8, 9, 8)                        # down.z = -Fy*Rx
    # roll: right' = right*cos + down*sin, down' = down*cos - right*sin
    lf16(a, 10, 19, CR['cos'], compiled.TRIG_UNIT, 1., scratch=12); lf16(a, 11, 19, CR['sin'], compiled.TRIG_UNIT, 1., scratch=12)
    for index, (rv, dv) in enumerate(((4, 6), (None, 7), (5, 8))):
        if rv is None: const(a, 12, 0.)
        else: mov(a, 12, rv)
        mul(a, 13, 12, 10); mul(a, 14, dv, 11); add(a, 13, 13, 14); sf(a, 13, 29, M+4*index)
        mul(a, 13, dv, 10); mul(a, 14, 12, 11); sub(a, 13, 13, 14); sf(a, 13, 29, M+16+4*index)
        sf(a, index, 29, M+32+4*index)
    for off in (12, 28, 44): a.sw(0, 29, M+off)
    # Shake: a fading offset along the rolled right/down axes; runs on through a hitstop.
    a.lw(8, 16, E['shake_left']); a.branch(4, 8, 0, 'steady')
    a.addiu(9, 8, -1); a.sw(9, 16, E['shake_left'])
    itof(a, 0, 8); a.lw(9, 16, E['shake_total']); a.branch(4, 9, 0, 'steady'); itof(a, 1, 9); div(a, 0, 0, 1)
    lf(a, 1, 16, E['shake_strength']); mul(a, 0, 0, 1)
    a.i(12, 8, 8, 15); a.r(0, 8, 0, 8, 3); a.li(9, NOISE); a.r(0x21, 9, 9, 8); lf(a, 1, 9, 0); lf(a, 2, 9, 4)
    mul(a, 1, 1, 0); mul(a, 2, 2, 0)
    for off in (0, 4, 8):
        lf(a, 3, 29, M+off); mul(a, 3, 3, 1); lf(a, 4, 29, M+16+off); mul(a, 4, 4, 2); add(a, 3, 3, 4)
        lf(a, 4, 29, EYE+off); add(a, 4, 4, 3); sf(a, 4, 29, EYE+off)
    a.label('steady')
    for off in (0, 4, 8): a.lw(8, 29, EYE+off); a.sw(8, 29, M+48+off)
    a.li(8, 0x3F800000); a.sw(8, 29, M+60)
    # Split-view fitting needs the shot's world focus.
    for off in (0, 4, 8): a.lw(8, 29, LOOK+off); a.sw(8, 17, S['focus']+off)
    a.li(8, 0x3F800000); a.sw(8, 17, S['focus']+12)
    a.lw(20, 28, -22180); a.lw(21, 28, -22176); a.lw(22, 28, -22172)
    full.pointer(a, 21, 832, 'no'); full.pointer(a, 22, 0xC44, 'no'); a.lw(23, 22, 0xC40)
    a.li(24, camera.CAMERA)
    for off in range(0, 16, 4): a.lw(8, 29, M+48+off); a.sw(8, 24, 720+off)
    a.addiu(4, 24, 64); a.addiu(5, 29, M); a.call(A(0x1202A0))
    a.li(4, camera.CAMERA+64); a.call(A(0x121408))
    a.li(4, camera.CAMERA); a.addiu(5, 4, 64); a.call(A(0x120230))
    a.li(4, camera.CAMERA); a.addiu(5, 4, 720); a.call(A(0x23E598))
    a.move(4, 21); a.li(5, 1); a.call(A(0x23E6A0))
    a.sw(20, 28, -22180); a.sw(21, 28, -22176); a.sw(23, 22, 0xC40)
    a.li(2, 1); a.jump('done')
    a.label('no'); fail(a, 'camera'); a.move(2, 0)
    a.label('done'); tag.restore(a, 2); a.jr()
    data = a.finish(); assert CAMERA+len(data) <= CUES, len(data); return data


def cues_code():
    """No arguments -> v0 success. Runs every cue whose frame has been reached, then the beam update."""
    import tag_rush_scene as scene
    import tag_rush_effects as effects
    import tag_rush_audio as audio
    import tag_rush_voices as voices
    S, R = scene.S, scene.R
    VEC = 0x300
    a = Assembler(CUES); tag.save(a); a.li(16, STATE); a.li(17, scene.STATE)
    a.lw(8, 16, E['magic']); a.li(9, MAGIC); a.branch(5, 8, 9, 'no')
    a.lw(18, 16, E['plan'])
    # Beam scale ramps follow the scene clock.
    a.lw(8, 16, E['held']); a.branch(5, 8, 0, 'schedule')
    for role in range(2):
        base = E['scale']+16*role; done = f'ramp{role}'
        a.lw(8, 16, base+12); a.branch(4, 8, 0, done); a.addiu(8, 8, -1); a.sw(8, 16, base+12)
        lf(a, 0, 16, base); lf(a, 1, 16, base+8); add(a, 0, 0, 1); a.branch(5, 8, 0, done+'_set'); lf(a, 0, 16, base+4)
        a.label(done+'_set'); sf(a, 0, 16, base)
        a.label(done)
    a.label('schedule')
    a.lw(8, 17, S['ticks']); a.li(9, 60); a.r(0x19, 0, 8, 9); a.r(0x12, 20, 0, 0)
    a.label('next'); a.lw(21, 16, E['cursor']); a.lw(8, 18, P['cue_count']); a.r(0x2B, 9, 21, 8); a.branch(4, 9, 0, 'update')
    a.r(0, 8, 0, 21, 5); a.lw(19, 18, P['cues']); a.r(0x21, 19, 19, 8)
    a.lw(8, 19, Q['at']); a.li(9, ACTOR_HZ); a.r(0x19, 0, 8, 9); a.r(0x12, 8, 0, 0)
    a.r(0x2B, 9, 20, 8); a.branch(5, 9, 0, 'update')
    a.addiu(21, 21, 1); a.sw(21, 16, E['cursor'])
    # s6 = that role's capture row, s7 = its actor, fp = its model
    a.lw(8, 19, Q['role']); a.i(11, 9, 8, 3); a.branch(4, 9, 0, 'next')
    a.r(0, 8, 0, 8, 9); a.li(9, scene.ROWS); a.r(0x21, 22, 8, 9); a.lw(23, 22, R['actor'])
    a.lw(4, 19, Q['role']); a.call(ROLE_MDL); a.move(30, 2)
    a.lw(8, 19, Q['verb'])
    for name in ('hit', 'sfx', 'voice', 'beam_charge', 'beam_fire', 'beam_stop', 'beam_scale', 'burst', 'shake',
                 'hitstop', 'flash', 'fx', 'hold', 'trail', 'beam_aim', 'face', 'look', 'beam_muzzle', 'facing',
                 'sphere', 'weapon', 'grip', 'nelson', 'attach'):
        a.li(9, compiled.VERB[name]); a.branch(4, 8, 9, name)
    a.jump('next')

    def sound(sound_reg_loader, bone=3):
        """Queue a positional bank-0 sound at the cue role's bone."""
        a.lw(4, 19, Q['role']); a.call(ROLE_ID); a.move(4, 2); a.li(5, bone); a.addiu(6, 29, VEC); a.call(A(0x2058E0))
        sound_reg_loader(); a.addiu(4, 29, VEC); a.move(5, 0); const(a, 12, 200.); const(a, 13, 1500.); a.call(audio.SOUND)

    # The spark is at the limb the strike's own hit event names; the plan's bone is the stand-in.
    a.label('hit'); a.lw(4, 19, Q['role']); a.lw(5, 19, Q['a'])
    # a quiet hit (a ki blast's pop): the sound only, no spark at the shooter
    a.addiu(8, 0, plan_format.QUIET); a.branch(4, 5, 8, 'hit_quiet')
    a.r(0, 8, 0, 4, ROLE_SHIFT); a.r(0x21, 8, 8, 16); a.lw(8, 8, E['role']+T['bone']); a.branch(4, 8, 0, 'hit_bone'); a.move(5, 8)
    a.label('hit_bone'); a.call(effects.IMPACT)
    a.label('hit_quiet'); sound(lambda: a.li(6, compiled.HIT_SOUND)); a.jump('next')
    a.label('sfx')
    def chosen():
        # Sound 51 has the native alternate 11 for models whose parameter flags carry 0x8000.
        a.lw(6, 19, Q['a']); a.li(8, 51); a.branch(5, 6, 8, 'sfx_ready')
        a.lw(10, 30, 2332); a.branch(4, 10, 0, 'sfx_ready'); a.lw(9, 10, 16); a.i(12, 9, 9, 0x8000)
        a.branch(4, 9, 0, 'sfx_ready'); a.li(6, 11)
        a.label('sfx_ready')
    sound(chosen); a.jump('next')
    # A voice line (tag_plan_compile: a the line, b the speaker when not the role's own fighter, c its technique
    # calls). The speaker: b, else the role's captured character. A technique call listed for the speaker wins:
    # with the fighter's own voice through voice_shout (its lip track; retried a little while the other voice still
    # plays), a fusion's through SAY with its own character. Else the line, if any, through SAY.
    a.label('voice')
    a.lw(9, 19, Q['b']); a.branch(5, 9, 0, 'voice_who'); a.lw(9, 22, R['character'])
    a.label('voice_who')
    a.lw(8, 19, Q['c']); a.branch(4, 8, 0, 'voice_line')
    a.label('voice_scan')
    a.i(36, 10, 8, 0); a.addiu(11, 0, 0xFF); a.branch(4, 10, 11, 'voice_line')
    a.i(36, 12, 8, 1); a.addiu(8, 8, 2); a.branch(5, 10, 9, 'voice_scan')
    a.lw(10, 19, Q['b']); a.branch(5, 10, 0, 'voice_say')
    a.li(8, VERBS+4*VERB_NAMES.index('voice_shout')); a.lw(25, 8); a.branch(4, 25, 0, 'voice_say')
    a.addiu(13, 12, -TECH_LINE)
    a.lw(8, 19, Q['role']); a.r(0, 8, 0, 8, 3); a.r(0x21, 8, 8, 16); a.sw(13, 8, E['voice']+4)
    a.move(4, 23); a.r(2, 5, 0, 13, 1); a.i(12, 6, 13, 1); a.move(7, 0); a.r(9, 31, 25); a.emit(0)
    a.branch(5, 2, 0, 'next')
    # Refused (the other fighter's line still plays: the verb never interrupts): try again every tick for a
    # short while instead of losing the call.
    a.lw(8, 19, Q['role']); a.r(0, 8, 0, 8, 3); a.r(0x21, 8, 8, 16); a.lw(9, 17, S['ticks'])
    a.addiu(9, 9, VOICE_RETRY); a.sw(9, 8, E['voice']); a.jump('next')
    a.label('voice_say'); a.move(5, 12); a.jump('voice_play')
    a.label('voice_line'); a.lw(5, 19, Q['a']); a.branch(4, 5, 0, 'next')
    a.label('voice_play'); a.lw(4, 19, Q['role']); a.lw(6, 19, Q['b']); a.call(voices.SAY); a.jump('next')
    a.label('beam_charge'); a.lw(4, 19, Q['role']); a.i(11, 8, 4, 2); a.branch(4, 8, 0, 'next')
    a.r(0, 8, 0, 4, 2); a.r(0x21, 8, 8, 16); a.lw(9, 19, Q['c']); a.sw(9, 8, E['color'])
    if compiled.NATIVE_CHARGE:
        a.lw(5, 19, Q['a']); a.call(effects.CHARGE_SPAWN); a.branch(4, 2, 0, 'no_beam')
    else:
        # a beam in its own look: its own charge emitter (the fire ignites it); every other beam: the plan's glow
        a.lw(8, 19, Q['d']); a.i(12, 8, 8, compiled.OWN_CHARGE); a.branch(4, 8, 0, 'charge_glow')
        a.lw(5, 19, Q['a']); a.call(effects.CHARGE_SPAWN); a.branch(4, 2, 0, 'no_beam'); a.jump('charge_set')
        a.label('charge_glow')
        a.lw(5, 19, Q['b']); a.lw(6, 19, Q['d']); a.lw(7, 19, Q['e']); a.call(GLOW_START)
        a.label('charge_set')
    a.lw(8, 19, Q['role']); a.r(0, 8, 0, 8, 2); a.r(0x21, 8, 8, 16); a.li(9, 2); a.sw(9, 8, E['beam'])
    a.lw(9, 8, E['face']); a.branch(5, 9, 0, 'next'); a.lw(9, 17, S['ticks']); a.addiu(9, 9, 1); a.sw(9, 8, E['face'])
    a.jump('next')
    # A facing window opens (8 frames before the charge): its target, the ease in from now.
    a.label('facing'); a.lw(8, 19, Q['role']); a.i(11, 9, 8, 2); a.branch(4, 9, 0, 'next')
    a.r(0, 9, 0, 8, 4); a.r(0x21, 9, 9, 16); a.addiu(9, 9, E['facespot'])
    a.lw(10, 19, Q['e']); a.li(11, 0xFFFF); a.r(0x24, 10, 10, 11); a.sw(10, 9, 0)
    for k in range(3): a.lw(10, 19, Q['b']+4*k); a.sw(10, 9, 4+4*k)
    a.r(0, 8, 0, 8, 2); a.r(0x21, 8, 8, 16); a.sw(0, 8, E['faceoff'])
    a.lw(9, 8, E['face']); a.branch(5, 9, 0, 'next'); a.sw(0, 8, E['front'])
    a.lw(9, 17, S['ticks']); a.addiu(9, 9, 1); a.sw(9, 8, E['face']); a.jump('next')
    a.label('beam_fire'); a.lw(4, 19, Q['role']); a.i(11, 8, 4, 2); a.branch(4, 8, 0, 'next')
    a.lw(9, 19, Q['c']); a.branch(4, 9, 0, 'fire_color'); a.r(0, 8, 0, 4, 2); a.r(0x21, 8, 8, 16); a.sw(9, 8, E['color'])
    a.label('fire_color')
    a.lw(8, 19, Q['b']); a.branch(4, 8, 0, 'fire_new')
    a.r(0, 4, 0, 4, 12); a.li(8, effects.ROWS); a.r(0x21, 4, 4, 8); a.call(effects.IGNITE); a.jump('fired')
    a.label('fire_new'); a.lw(5, 19, Q['a']); a.call(effects.SPAWN)
    a.label('fired'); a.branch(4, 2, 0, 'no_beam')
    a.lw(8, 19, Q['role']); a.r(0, 8, 0, 8, 2); a.r(0x21, 8, 8, 16); a.li(9, 1); a.sw(9, 8, E['beam'])
    a.lw(9, 8, E['face']); a.branch(5, 9, 0, 'next'); a.lw(9, 17, S['ticks']); a.addiu(9, 9, 1); a.sw(9, 8, E['face'])
    a.jump('next')
    a.label('beam_stop'); a.lw(8, 19, Q['role']); a.i(11, 9, 8, 2); a.branch(4, 9, 0, 'next')
    # A hard stop of this beam (texture references dropped, node retired) before anything else uploads textures.
    a.r(0, 9, 0, 8, 12); a.li(10, effects.ROWS); a.r(0x21, 9, 9, 10); a.move(4, 9); a.lw(5, 19, Q['a']); a.call(ROWSTOP)
    a.r(0, 8, 0, 8, 2); a.r(0x21, 8, 8, 16); a.sw(0, 8, E['beam'])
    # the facing eases out over FACE_TICKS (ROOT closes the window)
    a.lw(9, 8, E['face']); a.branch(4, 9, 0, 'stop_aim'); a.lw(9, 17, S['ticks']); a.addiu(9, 9, 1); a.sw(9, 8, E['faceoff'])
    a.label('stop_aim')
    a.lw(8, 19, Q['role']); a.r(0, 8, 0, 8, 5); a.r(0x21, 8, 8, 16); a.sw(0, 8, E['aim']+AIM['set'])
    a.lw(8, 19, Q['role']); a.r(0, 8, 0, 8, 4); a.r(0x21, 8, 8, 16); a.sw(0, 8, E['muzzle']); a.jump('next')
    a.label('beam_scale'); a.lw(8, 19, Q['role']); a.i(11, 9, 8, 2); a.branch(4, 9, 0, 'next')
    a.r(0, 8, 0, 8, 4); a.r(0x21, 8, 8, 16)
    a.lw(9, 19, Q['a']); a.sw(9, 8, E['scale']); a.lw(9, 19, Q['b']); a.sw(9, 8, E['scale']+4)
    a.lw(9, 19, Q['c']); a.sw(9, 8, E['scale']+12); a.branch(5, 9, 0, 'scale_step')
    a.lw(9, 19, Q['b']); a.sw(9, 8, E['scale']); a.jump('next')
    a.label('scale_step'); lf(a, 0, 19, Q['b']); lf(a, 1, 19, Q['a']); sub(a, 0, 0, 1); itof(a, 1, 9); div(a, 0, 0, 1)
    sf(a, 0, 8, E['scale']+8); a.jump('next')
    a.label('burst'); a.li(8, 1); a.sw(8, 17, S['exploded'])
    # Where the plan puts it (a fighter's bone or a fixed point, plus an offset), sized by its radius.
    a.lw(4, 19, Q['e']); a.li(9, 0xFFFF); a.r(0x24, 4, 4, 9); a.addiu(5, 19, Q['b']); a.addiu(6, 16, E['point'])
    a.call(SPOT); a.branch(5, 2, 0, 'burst_point')
    a.lw(4, 19, Q['role']); a.call(ROLE_ID); a.move(4, 2); a.li(5, 17); a.addiu(6, 16, E['point']); a.call(A(0x2058E0))
    a.li(8, 0x3F800000); a.sw(8, 16, E['point']+12)
    a.label('burst_point')
    a.addiu(4, 16, E['point']); a.move(5, 0); a.li(6, compiled.BURST_SOUND); const(a, 12, 200.); const(a, 13, 1500.)
    a.call(audio.SOUND)
    a.li(8, VERBS+4*VERB_NAMES.index('burst')); a.lw(25, 8); a.branch(4, 25, 0, 'next')
    a.move(4, 23); a.addiu(5, 16, E['point']); a.lw(6, 19, Q['a']); a.lw(7, 19, Q['e']); a.r(2, 7, 0, 7, 16)
    a.r(9, 31, 25); a.emit(0)
    a.jump('next')
    a.label('sphere'); a.lw(8, 19, Q['b']); a.branch(4, 8, 0, 'sphere_draw')
    a.move(4, 19); a.move(5, 23); a.call(BLASTCUE); a.branch(5, 2, 0, 'next')
    a.label('sphere_draw'); a.lw(4, 19, Q['a']); a.call(SPHERE_START); a.jump('next')
    # Holds are read by SEPARATE from the cue table itself (they must hold from their first tick on).
    a.label('hold'); a.jump('next')
    # A facial expression: the held mouth modes are left through the rest mode first.
    a.label('face'); a.lw(8, 19, Q['a']); a.i(11, 9, 8, len(compiled.FACE_CODES)); a.branch(4, 9, 0, 'next')
    full.pointer(a, 30, 0x1700, 'next', temp=9, test=10)
    a.r(0, 8, 0, 8, 2); a.li(9, FACE_TABLE); a.r(0x21, 8, 8, 9); a.lw(8, 8); a.sw(8, 29, VEC+16)
    a.i(12, 9, 8, 0xFF); a.li(10, 0xFF); a.branch(4, 9, 10, 'face_eye')
    a.move(4, 30); a.move(5, 0); a.move(6, 0); a.call(A(0x24F5D8))
    a.lw(5, 29, VEC+16); a.i(12, 5, 5, 0xFF); a.branch(4, 5, 0, 'face_eye')
    a.move(4, 30); a.move(6, 0); a.call(A(0x24F5D8))
    a.label('face_eye'); a.lw(5, 29, VEC+16); a.r(2, 5, 0, 5, 8); a.i(12, 5, 5, 0xFF)
    a.move(4, 30); a.call(A(0x24F568)); a.jump('next')
    a.label('look'); a.lw(8, 19, Q['role']); a.i(11, 9, 8, 3); a.branch(4, 9, 0, 'next')
    a.r(0, 8, 0, 8, 5); a.r(0x21, 8, 8, 16); a.addiu(8, 8, E['look'])
    for k, off in enumerate((Q['e'], Q['b'], Q['c'], Q['d'], Q['a'])): a.lw(9, 19, off); a.sw(9, 8, 4*k)
    a.lw(9, 17, S['ticks']); a.sw(9, 8, 20); a.jump('next')
    a.label('grip'); a.li(8, E['grip']); a.r(0x21, 8, 8, 16); a.lw(9, 19, Q['a']); a.sw(9, 8, GRIP['until'])
    a.lw(9, 19, Q['role']); a.sw(9, 8, GRIP['by']); a.lw(9, 19, Q['b']); a.sw(9, 8, GRIP['on']); a.jump('next')
    # The approved full nelson: the victim's body class is picked, the hold's clips set (tag_plan_nelson).
    a.label('nelson'); a.move(4, 19); a.call(nelson_attach.START); a.jump('next')
    a.label('attach')
    a.lw(8, 19, Q['a']); full.pointer(a, 8, 44, 'next', temp=9, test=10)
    a.lw(9, 19, Q['role']); a.i(11, 10, 9, 3); a.branch(4, 10, 0, 'next')
    for off in range(0, 44, 4): a.lw(10, 8, off); a.sw(10, 16, E['attach']+off)
    a.sw(9, 16, E['attach']+AT['role']); a.li(10, 1); a.sw(10, 16, E['attach']+AT['active'])
    for off in ('rx', 'ry', 'rz', 'sx', 'sy', 'sz'): a.sw(0, 16, E['attach']+AT[off])
    a.jump('next')
    a.label('weapon'); a.lw(8, 19, Q['role']); a.r(0, 8, 0, 8, ROLE_SHIFT); a.r(0x21, 8, 8, 16); a.lw(9, 19, Q['a'])
    a.sw(9, 8, E['role']+T['weapon']); a.jump('next')
    a.label('trail'); a.lw(8, 19, Q['role']); a.r(0, 8, 0, 8, 2); a.r(0x21, 8, 8, 16); a.lw(9, 19, Q['a'])
    a.sw(9, 8, E['trail']); a.jump('next')
    a.label('beam_aim'); a.lw(8, 19, Q['role']); a.i(11, 9, 8, 2); a.branch(4, 9, 0, 'next')
    a.r(0, 8, 0, 8, 5); a.r(0x21, 8, 8, 16); a.addiu(8, 8, E['aim'])
    a.lw(9, 19, Q['e']); a.sw(9, 8, AIM['spot'])
    for k, off in enumerate(('ox', 'oy', 'oz')): a.lw(9, 19, Q['b']+4*k); a.sw(9, 8, AIM[off])
    a.lw(9, 19, Q['a']); a.i(12, 10, 9, 0xFFF); a.sw(10, 8, AIM['travel'])
    a.r(2, 10, 0, 9, 12); a.i(12, 10, 10, 0xFFF); a.lw(11, 17, S['ticks']); a.r(0x21, 10, 10, 11); a.sw(10, 8, AIM['fire'])
    a.r(2, 10, 0, 9, 24); a.i(12, 10, 10, 1); a.sw(10, 8, AIM['through'])
    a.li(9, 1); a.sw(9, 8, AIM['set']); a.jump('next')
    a.label('beam_muzzle'); a.lw(8, 19, Q['role']); a.i(11, 9, 8, 2); a.branch(4, 9, 0, 'next')
    a.r(0, 8, 0, 8, 4); a.r(0x21, 8, 8, 16); a.addiu(8, 8, E['muzzle'])
    a.lw(9, 19, Q['e']); a.li(10, MUZZLE_SET); a.r(0x25, 9, 9, 10); a.sw(9, 8, 0)
    for k in range(3): a.lw(9, 19, Q['b']+4*k); a.sw(9, 8, 4+4*k)
    a.jump('next')
    a.label('shake'); a.lw(8, 19, Q['a']); a.sw(8, 16, E['shake_strength'])
    a.lw(8, 19, Q['b']); a.sw(8, 16, E['shake_left']); a.sw(8, 16, E['shake_total']); a.jump('next')
    a.label('hitstop'); a.lw(8, 19, Q['a']); a.sw(8, 16, E['freeze'])
    # Live beams keep their length: the frozen ticks are added to their budgets.
    for role in range(2):
        a.li(9, effects.ROWS+role*effects.STRIDE); a.lw(10, 9, effects.R['ticks']); a.branch(4, 10, 0, f'budget{role}')
        a.r(0x21, 10, 10, 8); a.sw(10, 9, effects.R['ticks'])
        a.label(f'budget{role}')
    a.jump('next')
    a.label('flash')
    # One per-view fade in every view that shows the scene (tag_rush_effects draws it from this receipt).
    a.li(24, effects.CONTROL); a.li(25, tag.CONTROL); a.sw(0, 24, effects.W['magic'])
    for off, key in ((effects.W['manager'], 'manager'), (effects.W['count'], 'count'), (effects.W['request'], 'start_requests')):
        a.lw(8, 25, tag.C[key]); a.sw(8, 24, off)
    a.lw(8, 17, S['descriptor']); a.sw(8, 24, effects.W['descriptor'])
    effects.white_clock(a, 9, 17); a.sw(9, 24, effects.W['start'])
    a.lw(8, 19, Q['a']); a.sw(8, 24, effects.W['color']); a.lw(8, 19, Q['b']); a.sw(8, 24, effects.W['table'])
    a.lw(8, 19, Q['c']); a.sw(8, 24, effects.W['ticks'])
    a.li(8, effects.WHITE_MAGIC); a.sw(8, 24, effects.W['magic']); a.jump('next')
    a.label('fx')
    a.lw(8, 19, Q['role']); a.branch(5, 8, 0, 'fx_actor')
    a.lw(8, 16, E['fus_on']); a.branch(4, 8, 0, 'fx_actor')
    a.lw(4, 19, Q['a']); a.lw(5, 19, Q['b']); a.lw(6, 19, Q['c']); a.call(FUS_FX)
    a.branch(5, 2, 0, 'next')
    a.label('fx_actor')
    a.lw(8, 19, Q['a']); a.i(11, 9, 8, len(plan_format.FX_VERBS)); a.branch(4, 9, 0, 'next')
    a.r(0, 8, 0, 8, 2); a.li(9, VERBS); a.r(0x21, 8, 8, 9); a.lw(25, 8); a.branch(4, 25, 0, 'next')
    a.move(4, 23); a.lw(5, 19, Q['b']); a.lw(6, 19, Q['c']); a.lw(7, 19, Q['d'])
    # A crash with no point of its own: its dust goes where the fighter meets the terrain now (the player's terrain
    # record under the live placement), not to the actor's native ground point (stale while a plan moves the body).
    a.lw(8, 19, Q['a']); a.addiu(9, 0, plan_format.FX_VERBS.index('crash')); a.branch(5, 8, 9, 'fx_call')
    a.branch(5, 5, 0, 'fx_call')
    a.lw(8, 19, Q['role']); a.r(0, 8, 0, 8, ROLE_SHIFT); a.r(0x21, 8, 8, 16)
    a.lw(9, 8, E['role']+T['floor_state']); a.addiu(10, 0, 1); a.branch(5, 9, 10, 'fx_call')
    for field, off in (('floor_x', 0), ('floor_y', 4), ('floor_z', 8)): a.lw(9, 8, E['role']+T[field]); a.sw(9, 16, E['point']+off)
    a.li(9, 0x3F800000); a.sw(9, 16, E['point']+12); a.addiu(5, 16, E['point'])
    a.label('fx_call'); a.r(9, 31, 25); a.emit(0)
    a.jump('next')
    # Dash trails: a batch every second tick while a trail window is open (not during a hitstop).
    a.label('update')
    for role in range(3):
        skip = f'voice{role}'
        a.lw(9, 16, E['voice']+8*role); a.branch(4, 9, 0, skip)
        a.lw(8, 17, S['ticks']); a.r(0x2B, 10, 9, 8); a.branch(4, 10, 0, skip+'_try')
        a.sw(0, 16, E['voice']+8*role); a.jump(skip)
        a.label(skip+'_try'); a.li(8, VERBS+4*VERB_NAMES.index('voice_shout')); a.lw(25, 8); a.branch(4, 25, 0, skip)
        a.li(8, scene.ROWS+role*scene.STRIDE); a.lw(4, 8, R['actor']); a.lw(13, 16, E['voice']+8*role+4)
        a.r(2, 5, 0, 13, 1); a.i(12, 6, 13, 1); a.move(7, 0); a.r(9, 31, 25); a.emit(0)
        a.branch(4, 2, 0, skip); a.sw(0, 16, E['voice']+8*role)
        a.label(skip)
    a.lw(8, 16, E['held']); a.branch(5, 8, 0, 'trails_done')
    a.lw(8, 17, S['ticks']); a.i(12, 9, 8, 1); a.branch(5, 9, 0, 'trails_done')
    a.li(8, VERBS+4*VERB_NAMES.index('trail')); a.lw(25, 8); a.branch(4, 25, 0, 'trails_done')
    for role in range(3):
        if role == 1:
            a.lw(8, 16, E['fus_on']); a.branch(5, 8, 0, f'trail{role}')
        a.lw(9, 16, E['trail']+4*role); a.lw(8, 17, S['ticks']); a.r(0x2B, 9, 8, 9); a.branch(4, 9, 0, f'trail{role}')
        if role == 0:
            a.lw(8, 16, E['fus_on']); a.branch(4, 8, 0, 'trail0_actor')
            a.li(4, plan_format.FX_VERBS.index('trail')); a.move(5, 0); a.move(6, 0); a.call(FUS_FX); a.jump(f'trail{role}')
            a.label('trail0_actor')
        a.li(8, scene.ROWS+role*scene.STRIDE); a.lw(4, 8, R['actor']); a.move(5, 0); a.move(6, 0); a.move(7, 0)
        a.li(8, VERBS+4*VERB_NAMES.index('trail')); a.lw(25, 8); a.r(9, 31, 25); a.emit(0)
        a.label(f'trail{role}')
    a.label('trails_done'); a.call(BALLS_STEP); a.call(effects.UPDATE); a.li(2, 1); a.jump('done')
    a.label('no_beam'); fail(a, 'beam')
    a.label('no'); a.move(2, 0)
    a.label('done'); tag.restore(a, 2); a.jr()
    data = a.finish(); assert CUES+len(data) <= FIT, len(data); return data


def stop_code():
    """Scene end or cancel: every effect verb is stopped, the player released. No arguments."""
    a = Assembler(STOP); tag.save(a); a.li(16, STATE)
    a.lw(8, 16, E['magic']); a.li(9, MAGIC); a.branch(5, 8, 9, 'done')
    a.sw(0, 16, E['magic']); a.sw(0, 16, E['beam']); a.sw(0, 16, E['beam']+4); a.call(FUS_STOP)
    for k in range(BALL_SLOTS): a.sw(0, 16, E['balls']+k*BALL_SIZE+BALL['kind'])
    # No beam outlives the scene: both effect rows hard-stopped before the hand-back.
    import tag_rush_effects as effects
    for role in range(2): a.li(4, effects.ROWS+(role << 12)); a.move(5, 0); a.call(ROWSTOP)
    # Every face back to the game's own handling: mouth at rest, the native blink.
    import tag_rush_scene as scene
    for role in range(3):
        a.li(8, scene.ROWS+role*scene.STRIDE); a.lw(17, 8, scene.R['model'])
        full.pointer(a, 17, 0x1700, f'face_done{role}', temp=9, test=10)
        a.move(4, 17); a.move(5, 0); a.move(6, 0); a.call(A(0x24F5D8))
        a.move(4, 17); a.li(5, 9); a.call(A(0x24F568))
        a.label(f'face_done{role}')
    a.li(8, VERBS+4*VERB_NAMES.index('stop_all')); a.lw(25, 8); a.branch(4, 25, 0, 'done')
    a.move(4, 0); a.move(5, 0); a.move(6, 0); a.move(7, 0); a.r(9, 31, 25); a.emit(0)
    a.label('done'); tag.restore(a); a.jr()
    data = a.finish(); assert STOP+len(data) <= STOP_END, len(data); return data


def fit_code():
    """-> f0 = how far a half-width view may pull back for this camera sample. Leaf; t0..t2."""
    a = Assembler(FIT); const(a, 0, 1.)
    a.li(8, STATE); a.lw(9, 8, E['magic']); a.li(10, MAGIC); a.branch(5, 9, 10, 'done')
    lf(a, 0, 8, E['fit'])
    a.label('done'); a.jr()
    data = a.finish(); assert FIT+len(data) <= PLACEAT; return data


def emit_beam_scale(a, row, body, label, force=False):
    """tag_rush_effects: while a plan plays, the private beam of this effect row uses the plan's scale
    once it fires. t0..t2; defines `label` at its end."""
    import tag_rush_effects as effects
    a.li(8, STATE); a.lw(9, 8, E['magic']); a.li(10, MAGIC); a.branch(5, 9, 10, label)
    if not force: a.lw(9, row, effects.R['ignited']); a.branch(4, 9, 0, label)
    a.li(9, effects.ROWS); a.r(0x23, 9, row, 9); a.r(2, 9, 0, 9, 12); a.i(11, 10, 9, 2); a.branch(4, 10, 0, label)
    a.r(0, 9, 0, 9, 4); a.r(0x21, 8, 8, 9); a.lw(9, 8, E['scale']); a.branch(4, 9, 0, label)
    a.sw(9, body, 1420)
    a.label(label)


def rowstop_code():
    """a0 one of the private beam rows (tag_rush_effects.ROWS + role * STRIDE), a1 1 = only its own end asked for
    -> that beam stopped now: a native Special Beam Cannon row gets its native end request (a1 1: once, so the beam
    plays its own end; a1 0: retired now); a private beam has its per-frame texture references dropped (14D460) and
    its node terminated and retired, exactly as tag_rush_effects STOP does for both rows at the end."""
    import tag_rush_effects as effects
    try: import tag_rush_special_beam as sbc
    except ImportError: sbc = None
    a = Assembler(ROWSTOP); tag.save(a); a.move(16, 4); a.move(17, 5)
    a.sw(0, 16, effects.R['ticks'])
    if sbc is not None and hasattr(sbc, 'NATIVE_STOP'):
        a.lw(8, 16, effects.R['native']); a.branch(4, 8, 0, 'private')
        a.branch(4, 17, 0, 'native_now')
        a.call(sbc.NATIVE_STOP); a.jump('done')
        a.label('native_now')
        # The native end event keeps drawing the beam; asked STOP_FORCE times it is retired now.
        for _ in range(sbc.STOP_FORCE): a.call(sbc.NATIVE_STOP)
        a.jump('done')
    a.label('private'); a.move(4, 16); a.call(effects.OWNED); a.branch(4, 2, 0, 'done')
    a.addiu(4, 16, effects.DESC); a.call(A(0x14D460))
    a.lw(4, 16, effects.R['node']); a.call(effects.TERMINATE)
    a.lw(4, 16, effects.R['node']); a.call(effects.HARD_RETIRE)
    a.li(8, 1); a.sw(8, 16, effects.R['stopping'])
    a.label('done'); tag.restore(a); a.jr()
    data = a.finish(); assert ROWSTOP+len(data) <= CAMCLEAR, len(data); return data


def stage_objects(a, fail, body):
    """Loop over the whole destructible stage objects: s4 = object, f12..f14 = sphere centre, f15 = radius, inside
    body(); skips broken ones and spheres outside 1..OBSTACLE_MAX. t0..t3 lost."""
    a.li(8, STAGE); a.lw(8, 8); full.pointer(a, 8, 0x50, fail, temp=9, test=10)
    a.lw(21, 8, 0x44); a.i(11, 9, 21, OBSTACLES+1); a.branch(4, 9, 0, fail); a.branch(4, 21, 0, fail)
    a.lw(20, 8, 0x48); full.pointer(a, 20, 0x50, fail, temp=9, test=10)
    a.label('obj'); a.lw(8, 20, 0); a.i(12, 8, 8, 1); a.branch(5, 8, 0, 'obj_next')
    a.lw(9, 20, 0x0C); full.pointer(a, 9, 0x20, 'obj_next', temp=10, test=11)
    lf(a, 15, 9, 0x0C); const(a, 16, 1.); lt(a, 15, 16); bt(a, 'obj_next')
    const(a, 16, OBSTACLE_MAX); lt(a, 16, 15); bt(a, 'obj_next')
    lf(a, 12, 9, 0x10); lf(a, 13, 9, 0x14); lf(a, 14, 9, 0x18)
    body()
    a.label('obj_next'); a.addiu(20, 20, 0x50); a.addiu(21, 21, -1); a.branch(5, 21, 0, 'obj')


def camclear_code():
    """a0 the subject point, a1 the eye (both x, y, z) -> the eye moved along the line toward the subject to just in
    front of the first stage-object sphere that line passes through (not closer than TRACE_KEEP to the subject; a
    subject inside a sphere is left to ANCHORCLEAR)."""
    a = Assembler(CAMCLEAR); tag.save(a); a.move(16, 4); a.move(17, 5)
    for k, f in enumerate((20, 21, 22)): lf(a, f, 17, 4*k); lf(a, 0, 16, 4*k); sub(a, f, f, 0)
    mul(a, 23, 20, 20); mul(a, 0, 21, 21); add(a, 23, 23, 0); mul(a, 0, 22, 22); add(a, 23, 23, 0)
    const(a, 0, 1.); lt(a, 23, 0); bt(a, 'done')
    const(a, 24, 2.)
    def body():
        # w = centre - subject; s = w.d / |d|^2 clamped; q = subject + s d; miss when |centre - q| > r + margin
        for k, (f, df) in enumerate(((1, 20), (2, 21), (3, 22))): lf(a, f, 16, 4*k)
        sub(a, 4, 12, 1); sub(a, 5, 13, 2); sub(a, 6, 14, 3)
        mul(a, 7, 4, 4); mul(a, 8, 5, 5); add(a, 7, 7, 8); mul(a, 8, 6, 6); add(a, 7, 7, 8)       # |w|^2
        const(a, 9, OBSTACLE_MARGIN); add(a, 9, 9, 15); mul(a, 9, 9, 9)                         # (r + margin)^2
        lt(a, 7, 9); bt(a, 'obj_next')                                                          # subject inside
        mul(a, 10, 4, 20); mul(a, 8, 5, 21); add(a, 10, 10, 8); mul(a, 8, 6, 22); add(a, 10, 10, 8)
        div(a, 10, 10, 23); const(a, 8, 0.); lt(a, 10, 8); bt(a, 'obj_next')
        const(a, 8, 1.); lt(a, 8, 10); bf(a, 'cc_s'); mov(a, 10, 8)
        a.label('cc_s')
        mul(a, 8, 20, 10); sub(a, 4, 4, 8); mul(a, 8, 21, 10); sub(a, 5, 5, 8); mul(a, 8, 22, 10); sub(a, 6, 6, 8)
        mul(a, 7, 4, 4); mul(a, 8, 5, 5); add(a, 7, 7, 8); mul(a, 8, 6, 6); add(a, 7, 7, 8)       # |centre - q|^2
        lt(a, 7, 9); bf(a, 'obj_next')
        sub(a, 7, 9, 7); sqrt(a, 7, 7); sqrt(a, 8, 23); div(a, 7, 7, 8); sub(a, 10, 10, 7)        # entry fraction
        lt(a, 10, 24); bf(a, 'obj_next'); mov(a, 24, 10)
    stage_objects(a, 'decide', body)
    a.label('decide'); const(a, 0, 1.); lt(a, 24, 0); bf(a, 'done')
    sqrt(a, 1, 23); mul(a, 1, 1, 24); const(a, 2, TRACE_KEEP); lt(a, 1, 2); bt(a, 'done')
    for k, f in enumerate((20, 21, 22)): mul(a, 0, f, 24); lf(a, 1, 16, 4*k); add(a, 0, 0, 1); sf(a, 0, 17, 4*k)
    a.label('done'); tag.restore(a); a.jr()
    data = a.finish(); assert CAMCLEAR+len(data) <= ANCHORCLEAR, len(data); return data


def anchorclear_code():
    """No arguments (ENTER, before the arena fit): the scene anchor (tag_rush_scene S['origin']) is pushed sideways out
    of every stage-object sphere it starts within ANCHOR_CLEAR of (summed, at most ANCHOR_PUSH)."""
    import tag_rush_scene as scene
    S = scene.S
    a = Assembler(ANCHORCLEAR); tag.save(a); a.addiu(29, 29, -0x40); a.li(17, scene.STATE); a.li(22, ANCHOR_PASSES)
    const(a, 25, ANCHOR_PUSH)                                  # what is left of the total move
    # Test points relative to the anchor: the anchor itself and each fighter's starting position (sp+16*k, x and z).
    a.sw(0, 29, 0); a.sw(0, 29, 4)
    for role in range(3):
        a.sw(0, 29, 16*(role+1)); a.sw(0, 29, 16*(role+1)+4)
        a.li(8, scene.ROWS+role*scene.STRIDE); a.lw(9, 8, scene.R['model'])
        full.pointer(a, 9, 0x1700, f'ac_role{role}', temp=10, test=11)
        for k, off in enumerate((0, 8)):
            lf(a, 0, 9, 2416+off); lf(a, 1, 17, S['origin']+off); sub(a, 0, 0, 1)
            const(a, 1, 400.); fp.fop(a, 5, 2, 0); lt(a, 1, 2); bt(a, f'ac_role{role}')     # far away: not a start position
            sf(a, 0, 29, 16*(role+1)+4*k)
        a.label(f'ac_role{role}')
    a.label('pass'); const(a, 20, 0.); const(a, 21, 0.); a.li(23, 0)
    a.label('point'); a.r(0, 8, 0, 23, 4); a.r(0x21, 8, 8, 29)
    lf(a, 28, 8, 0); lf(a, 0, 17, S['origin']); add(a, 28, 28, 0)
    lf(a, 29, 8, 4); lf(a, 0, 17, S['origin']+8); add(a, 29, 29, 0)
    def body():
        mov(a, 1, 28); mov(a, 3, 29); sub(a, 4, 1, 12); sub(a, 6, 3, 14)
        mul(a, 7, 4, 4); mul(a, 8, 6, 6); add(a, 7, 7, 8); const(a, 9, ANCHOR_CLEAR); add(a, 9, 9, 15)
        mul(a, 8, 9, 9); lt(a, 7, 8); bf(a, 'obj_next')
        const(a, 8, .01); lt(a, 7, 8); bf(a, 'ac_dir'); const(a, 4, 1.); const(a, 6, 0.); const(a, 7, 1.)
        a.label('ac_dir'); sqrt(a, 7, 7); sub(a, 9, 9, 7); div(a, 9, 9, 7)
        mul(a, 4, 4, 9); add(a, 20, 20, 4); mul(a, 6, 6, 9); add(a, 21, 21, 6)
    stage_objects(a, 'point_next', body)
    a.label('point_next'); a.addiu(23, 23, 1); a.li(8, 4); a.branch(5, 23, 8, 'point')
    a.label('apply'); mul(a, 0, 20, 20); mul(a, 1, 21, 21); add(a, 0, 0, 1); const(a, 1, .01); lt(a, 0, 1); bt(a, 'done')
    sqrt(a, 0, 0); mov(a, 1, 25); lt(a, 1, 0); bf(a, 'ac_cap'); div(a, 1, 1, 0); mul(a, 20, 20, 1); mul(a, 21, 21, 1)
    mov(a, 0, 25)
    a.label('ac_cap'); sub(a, 25, 25, 0)
    lf(a, 0, 17, S['origin']); add(a, 0, 0, 20); sf(a, 0, 17, S['origin'])
    lf(a, 0, 17, S['origin']+8); add(a, 0, 0, 21); sf(a, 0, 17, S['origin']+8)
    const(a, 0, .5); lt(a, 25, 0); bt(a, 'done')
    a.addiu(22, 22, -1); a.branch(5, 22, 0, 'pass')
    a.label('done'); a.addiu(29, 29, 0x40); tag.restore(a); a.jr()
    data = a.finish(); assert ANCHORCLEAR+len(data) <= ANCHORCLEAR+0x800, len(data); return data


def ball_slot_free(a, fail):
    """s2 := a free ball slot (else jump to fail). t0, t1."""
    a.addiu(18, 16, E['balls']); a.li(8, BALL_SLOTS)
    a.label('free_seek'); a.lw(9, 18, BALL['kind']); a.branch(4, 9, 0, 'free_found')
    a.addiu(18, 18, BALL_SIZE); a.addiu(8, 8, -1); a.branch(5, 8, 0, 'free_seek'); a.jump(fail)
    a.label('free_found')


def sphere_start_code():
    """a0 sphere record (tag_plan_compile: end tick, key counts, colour, core, halo, key pointers) -> a ball slot."""
    import tag_rush_scene as scene
    a = Assembler(SPHERE_START); tag.save(a); a.move(20, 4); a.li(16, STATE); a.move(30, 0)
    full.pointer(a, 20, compiled.SPHERE_HEADER, 'done')
    ball_slot_free(a, 'done')
    for off in range(0, BALL_SIZE, 4): a.sw(0, 18, off)
    a.sw(20, 18, BALL['src']); a.lw(8, 20, 0); a.sw(8, 18, BALL['t1']); a.lw(9, 16, E['diag']+12); a.addiu(9, 9, 1); a.sw(9, 16, E['diag']+12)
    for src, dst in ((12, 'color'), (16, 'core'), (20, 'glow')): a.lw(8, 20, src); a.sw(8, 18, BALL[dst])
    # kind 1 a sphere, 3 a soft one (tag_plan.SOFT in its core word: never the opaque core)
    a.li(8, 0x3F800000); a.sw(8, 18, BALL['alpha']); a.lw(9, 20, 16); a.r(2, 9, 0, 9, 24); a.i(12, 9, 9, 1)
    a.li(8, 1); a.branch(4, 9, 0, 'kind'); a.li(8, 3)
    a.label('kind'); a.sw(8, 18, BALL['kind']); a.li(9, 1); a.branch(5, 8, 9, 'done')
    # a big sphere (tag_plan_bigball): its largest radius, style bits, throw and start ticks
    bits = lambda v: struct.unpack('<I', struct.pack('<f', v))[0]
    a.li(17, scene.STATE); a.lw(21, 20, 28); a.lw(22, 20, 8); a.move(23, 0)
    a.label('rmax'); a.branch(4, 22, 0, 'rmax_done'); a.lw(9, 21, 4); a.r(0x2A, 10, 23, 9); a.branch(4, 10, 0, 'rmax_next')
    a.move(23, 9)
    a.label('rmax_next'); a.addiu(21, 21, 8); a.addiu(22, 22, -1); a.jump('rmax')
    a.label('rmax_done'); a.sw(23, 18, BALL['rim'])
    a.li(9, bits(bigball.BIG_FROM)); a.r(0x2A, 10, 23, 9); a.branch(5, 10, 0, 'done')
    a.lw(11, 18, BALL['core']); a.li(9, bigball.BIG_BIT); a.r(0x25, 11, 11, 9)
    a.li(9, bits(bigball.BOMB_FROM)); a.r(0x2A, 10, 23, 9); a.branch(5, 10, 0, 'plasma')
    a.li(9, bigball.BOMB_BIT); a.r(0x25, 11, 11, 9); a.li(30, 1); a.jump('styled')
    a.label('plasma'); a.lw(9, 18, BALL['t1']); a.addiu(9, 9, bigball.ticks_of(bigball.IMPACT_FRAMES, ACTOR_HZ))
    a.sw(9, 18, BALL['t1'])
    a.label('styled'); a.sw(11, 18, BALL['core'])
    # the throw: the tick of the last position key on the first key's fighter, when a later key leaves him
    a.lw(21, 20, 24); a.lw(22, 20, 4); a.lw(12, 21, 4); a.i(12, 12, 12, 255); a.move(13, 0); a.move(14, 0)
    a.label('thr'); a.branch(4, 22, 0, 'thr_done'); a.lw(9, 21, 4); a.i(12, 9, 9, 255); a.branch(4, 9, 12, 'thr_own')
    a.move(14, 13); a.jump('thr_done')
    a.label('thr_own'); a.lw(13, 21, 0); a.addiu(21, 21, 20); a.addiu(22, 22, -1); a.jump('thr')
    a.label('thr_done'); a.lw(9, 17, scene.S['ticks']); a.r(0, 9, 0, 9, 16); a.i(12, 14, 14, 0xFFFF); a.r(0x25, 9, 9, 14)
    a.sw(9, 18, BALL['t0'])
    # a big ball: the maker's own (tag_plan_realbomb: Spirit Bomb / Big Bang Attack); drawn only when that cannot start
    a.move(4, 18); a.move(5, 20); a.call(realbomb.SPAWN)
    a.label('done'); tag.restore(a); a.jr()
    data = a.finish(); assert SPHERE_START+len(data) <= BALLS_DRAW, len(data); return data


def glow_start_code():
    """a0 role, a1 ticks until the beam fires, a2 placement (tag_plan.GLOW_*), a3 final size (float bits, 0 =
    CHARGE_SIZE) -> one or two charge-glow balls in the beam's colour (the plan's, else the fighter's profile
    colour from tag_rush_colors, else gold)."""
    import tag_rush_scene as scene
    import tag_rush_colors as colors
    S, R = scene.S, scene.R
    a = Assembler(GLOW_START); tag.save(a); a.move(20, 4); a.move(21, 5); a.move(22, 6); a.move(23, 7)
    a.li(16, STATE); a.li(17, scene.STATE)
    a.r(0, 8, 0, 20, 2); a.r(0x21, 8, 8, 16); a.lw(24, 8, E['color']); a.branch(5, 24, 0, 'colored')
    a.li(24, GOLD)
    a.move(4, 20); a.call(ROLE_MDL); a.move(9, 2)
    full.pointer(a, 9, 0x1700, 'colored', temp=10, test=11)
    a.lw(9, 9, 12); a.i(11, 10, 9, 256); a.branch(4, 10, 0, 'colored')
    a.r(0, 9, 0, 9, 2); a.li(10, colors.COLORS); a.r(0x21, 9, 9, 10); a.lw(9, 9); a.branch(4, 9, 0, 'colored'); a.move(24, 9)
    a.label('colored')
    # the core: half way to white
    a.li(9, 0xFEFEFE); a.r(0x24, 25, 24, 9); a.r(2, 25, 0, 25, 1); a.li(9, 0x7F7F7F); a.r(0x21, 25, 25, 9)
    a.branch(5, 23, 0, 'sized'); a.li(23, struct.unpack('<I', struct.pack('<f', CHARGE_SIZE))[0])
    a.label('sized')
    a.li(30, 255); a.branch(4, 22, 0, 'one')
    a.li(9, 1); a.li(30, 31); a.branch(4, 22, 9, 'one')
    a.li(9, 2); a.li(30, 45); a.branch(4, 22, 9, 'one')
    a.li(9, 4); a.li(30, 0); a.branch(4, 22, 9, 'one')
    a.li(9, 3); a.branch(5, 22, 9, 'done')
    a.li(30, 31); a.call(GLOW_SLOT); a.li(30, 45)
    a.label('one'); a.call(GLOW_SLOT)
    a.label('done'); tag.restore(a); a.jr()
    data = a.finish(); assert GLOW_START+len(data) <= GLOW_SLOT, len(data)
    # GLOW_START+0x300: the slot itself (s0 state, s4 role, s5 ticks to fire, s7 size, t8 colour, t9 core, fp bone)
    b = Assembler(GLOW_SLOT); b.addiu(29, 29, -16); b.sw(31, 29, 0); b.sw(18, 29, 4)
    ball_slot_free(b, 'full')
    for off in range(0, BALL_SIZE, 4): b.sw(0, 18, off)
    b.sw(20, 18, BALL['src']); b.sw(24, 18, BALL['color']); b.sw(25, 18, BALL['core']); b.sw(23, 18, BALL['size'])
    b.sw(30, 18, BALL['bone']); b.li(8, struct.unpack('<I', struct.pack('<f', CHARGE_HALO))[0]); b.sw(8, 18, BALL['glow'])
    b.li(8, 0x3F800000); b.sw(8, 18, BALL['alpha'])
    b.lw(8, 17, S['ticks']); b.sw(8, 18, BALL['t0']); b.r(0x21, 9, 8, 21); b.sw(9, 18, BALL['fire'])
    b.addiu(9, 9, GLOW_FADE); b.sw(9, 18, BALL['t1']); b.li(8, 2); b.sw(8, 18, BALL['kind'])
    b.lw(9, 16, E['diag']+8); b.addiu(9, 9, 1); b.sw(9, 16, E['diag']+8)
    b.label('full'); b.lw(31, 29, 0); b.lw(18, 29, 4); b.addiu(29, 29, 16); b.jr()
    tail = b.finish(); assert GLOW_SLOT+len(tail) <= SPHERE_START, len(tail)
    return data+bytes(GLOW_SLOT-GLOW_START-len(data))+tail


def balls_step_code():
    """Every tick (after the cue schedule): each ball's centre, radius and strength. A sphere follows its keys
    (linear between the evaluated points); a charge glow sits on its bones (or the beam's muzzle spot) and grows
    from a third of its size to its size until the beam fires, then fades over GLOW_FADE ticks."""
    import tag_rush_scene as scene
    S, R = scene.S, scene.R
    P0, P1 = 0x300, 0x310
    a = Assembler(BALLS_STEP); tag.save(a); a.li(16, STATE); a.li(17, scene.STATE)
    a.lw(8, 16, E['magic']); a.li(9, MAGIC); a.branch(5, 8, 9, 'done')
    a.addiu(18, 16, E['balls']); a.li(19, BALL_SLOTS)
    a.label('slot'); a.lw(8, 18, BALL['kind']); a.branch(4, 8, 0, 'next')
    a.lw(9, 17, S['ticks']); a.lw(10, 18, BALL['t1']); a.r(0x2B, 11, 9, 10); a.branch(5, 11, 0, 'live')
    a.sw(0, 18, BALL['kind']); a.sw(0, 18, BALL['r']); a.jump('next')
    a.label('live'); a.li(9, 2); a.branch(4, 8, 9, 'glow')
    # ---- a sphere: the key in force (the last one whose tick has come; the first before it)
    a.lw(20, 18, BALL['src'])
    for name, count_off, keys_off, stride in (('p', 4, 24, 20), ('r', 8, 28, 8)):
        a.lw(21, 20, keys_off); a.lw(22, 20, count_off); a.lw(9, 17, S['ticks']); a.move(23, 21); a.addiu(10, 22, -1)
        a.label(f'{name}_find'); a.branch(4, 10, 0, f'{name}_found')
        a.lw(11, 23, stride); a.r(0x2A, 12, 9, 11); a.branch(5, 12, 0, f'{name}_found')
        a.addiu(23, 23, stride); a.addiu(10, 10, -1); a.jump(f'{name}_find')
        a.label(f'{name}_found'); a.sw(10, 29, 0x330)
        if name == 'p':
            a.lw(4, 23, 4); a.addiu(5, 23, 8); a.addiu(6, 29, P0); a.call(SPOT); a.branch(4, 2, 0, 'hide')
        else:
            lf(a, 20, 23, 4)
        a.lw(10, 29, 0x330); a.branch(4, 10, 0, f'{name}_one')
        a.lw(9, 17, S['ticks']); a.lw(11, 23, 0); a.r(0x2A, 12, 9, 11); a.branch(5, 12, 0, f'{name}_one')
        a.r(0x23, 9, 9, 11); itof(a, 21, 9); a.lw(12, 23, stride); a.r(0x23, 12, 12, 11); itof(a, 22, 12)
        div(a, 21, 21, 22)
        if name == 'p':
            a.lw(4, 23, stride+4); a.addiu(5, 23, stride+8); a.addiu(6, 29, P1); a.call(SPOT); a.branch(4, 2, 0, 'hide')
            for k in (0, 4, 8):
                lf(a, 1, 29, P0+k); lf(a, 2, 29, P1+k); sub(a, 2, 2, 1); mul(a, 2, 2, 21); add(a, 1, 1, 2); sf(a, 1, 29, P0+k)
        else:
            lf(a, 1, 23, stride+4); sub(a, 1, 1, 20); mul(a, 1, 1, 21); add(a, 20, 20, 1)
        a.label(f'{name}_one')
        if name == 'p':
            # world velocity per tick (zero on the first placed tick, tag_plan_bigball's trail)
            a.lw(9, 18, BALL['r']); a.branch(4, 9, 0, 'v_zero')
            for k, (off, vel) in enumerate((('x', 'size'), ('y', 'bone'), ('z', 'fire'))):
                lf(a, 1, 29, P0+4*k); lf(a, 2, 18, BALL[off]); sub(a, 1, 1, 2); sf(a, 1, 18, BALL[vel])
            a.jump('v_done')
            a.label('v_zero'); a.sw(0, 18, BALL['size']); a.sw(0, 18, BALL['bone']); a.sw(0, 18, BALL['fire'])
            a.label('v_done')
            for k, off in ((0, 'x'), (4, 'y'), (8, 'z')): a.lw(8, 29, P0+k); a.sw(8, 18, BALL[off])
        else:
            sf(a, 20, 18, BALL['r'])
        a.lw(20, 18, BALL['src'])
    # a big sphere fades in over its first ticks
    a.lw(8, 18, BALL['core']); a.li(9, bigball.BIG_BIT); a.r(0x24, 8, 8, 9); a.branch(4, 8, 0, 'next')
    a.lw(9, 17, S['ticks']); a.lw(10, 18, BALL['t0']); a.r(2, 10, 0, 10, 16); a.r(0x23, 9, 9, 10); a.addiu(9, 9, 1)
    itof(a, 0, 9); const(a, 1, 1./bigball.ticks_of(bigball.FADE_FRAMES, ACTOR_HZ)); mul(a, 0, 0, 1)
    const(a, 1, 1.); lt(a, 0, 1); bt(a, 'fade_ok'); mov(a, 0, 1)
    a.label('fade_ok'); sf(a, 0, 18, BALL['alpha'])
    a.jump('next')
    # ---- a charge glow: on its bones, or the beam's muzzle spot when one is set
    a.label('glow'); a.lw(20, 18, BALL['src'])
    # a "fusion_hands" beam (aim spot bit 24): its charge glow on the fusion's hands too (role 0's model, as BEAMGEO)
    a.move(4, 20); a.r(0, 9, 0, 20, 5); a.r(0x21, 9, 9, 16); a.lw(9, 9, E['aim']+AIM['spot']); a.r(2, 9, 0, 9, 24)
    a.i(12, 9, 9, 1); a.branch(4, 9, 0, 'glow_mdl'); a.move(4, 0)
    a.label('glow_mdl'); a.call(ROLE_MDL); a.move(22, 2)
    full.pointer(a, 22, 0x1700, 'hide')
    a.r(0, 9, 0, 20, 4); a.r(0x21, 9, 9, 16); a.lw(4, 9, E['muzzle']); a.li(10, MUZZLE_SET); a.r(0x24, 11, 4, 10)
    a.branch(4, 11, 0, 'bones')
    a.li(10, 0xFFFF); a.r(0x24, 4, 4, 10); a.addiu(5, 9, E['muzzle']+4); a.addiu(6, 29, P0); a.call(SPOT)
    a.branch(4, 2, 0, 'hide'); a.jump('placed')
    # On the hands (HANDPOINT): 31 the right hand, 45 the left, 0 between them; automatic (255) = the mode of the
    # role's beam muzzle, else HANDPOINT's automatic choice toward the victim's chest.
    a.label('bones'); a.lw(8, 18, BALL['bone'])
    a.addiu(5, 0, 1); a.li(9, 31); a.branch(4, 8, 9, 'hand_mode')
    a.addiu(5, 0, 2); a.li(9, 45); a.branch(4, 8, 9, 'hand_mode')
    a.addiu(5, 0, 3); a.branch(4, 8, 0, 'hand_mode')
    a.r(0, 9, 0, 20, 5); a.r(0x21, 9, 9, 16); a.lw(9, 9, E['aim']+AIM['spot']); a.r(2, 9, 0, 9, 16); a.i(12, 9, 9, 255)
    a.addiu(5, 0, 6); a.addiu(10, 9, -1); a.i(11, 10, 10, 6); a.branch(4, 10, 0, 'hand_mode'); a.move(5, 9)
    a.label('hand_mode'); a.move(7, 0)
    a.li(9, scene.ROWS+2*scene.STRIDE); a.lw(9, 9, R['model']); a.branch(4, 9, 0, 'hand_call')
    a.lw(10, 9, 3436+4*17); full.pointer(a, 10, 80, 'hand_call', temp=11, test=12); a.addiu(7, 10, 64)
    a.label('hand_call'); a.move(4, 22); a.addiu(6, 29, P0); a.call(HANDPOINT); a.branch(4, 2, 0, 'hide')
    a.label('placed')
    for k, off in ((0, 'x'), (4, 'y'), (8, 'z')): a.lw(8, 29, P0+k); a.sw(8, 18, BALL[off])
    # size: a third, growing to the whole until the beam fires; strength fades after it fired
    a.lw(9, 17, S['ticks']); a.lw(10, 18, BALL['t0']); a.lw(11, 18, BALL['fire'])
    a.r(0x23, 12, 9, 10); itof(a, 0, 12); a.r(0x23, 12, 11, 10); itof(a, 1, 12); const(a, 2, 1., temp=12)
    lt(a, 1, 2); bf(a, 'span'); mov(a, 1, 2)
    a.label('span'); div(a, 0, 0, 1); lt(a, 2, 0); bf(a, 'prog'); mov(a, 0, 2)
    a.label('prog'); const(a, 3, 2./3., temp=12); mul(a, 0, 0, 3); const(a, 3, 1./3., temp=12); add(a, 0, 0, 3)
    lf(a, 3, 18, BALL['size']); mul(a, 0, 0, 3); sf(a, 0, 18, BALL['r'])
    a.lw(9, 17, S['ticks']); a.lw(11, 18, BALL['fire']); a.r(0x2A, 12, 9, 11); a.branch(5, 12, 0, 'next')
    a.r(0x23, 12, 9, 11); a.addiu(12, 12, 1); itof(a, 0, 12); const(a, 1, 1./GLOW_FADE, temp=12); mul(a, 0, 0, 1)
    sub(a, 0, 2, 0); const(a, 1, 0., temp=12); lt(a, 0, 1); bf(a, 'faded'); mov(a, 0, 1)
    a.label('faded'); sf(a, 0, 18, BALL['alpha']); a.jump('next')
    a.label('hide'); a.sw(0, 18, BALL['r'])
    a.label('next'); a.addiu(18, 18, BALL_SIZE); a.addiu(19, 19, -1); a.branch(5, 19, 0, 'slot')
    a.label('done'); tag.restore(a); a.jr()
    data = a.finish(); assert BALLS_STEP+len(data) <= GLOW_START, len(data); return data


def ball_table():
    """cos, sin of BALL_SEGMENTS+1 directions round the circle (the last closes it)."""
    return b''.join(struct.pack('<2f', math.cos(2*math.pi*i/BALL_SEGMENTS), math.sin(2*math.pi*i/BALL_SEGMENTS))
                    for i in range(BALL_SEGMENTS+1))


def balls_draw_code():
    """Every view's HUD pass (tag_rush_hud): draws active spheres, charge glows, and rounded plasma tip caps on firing
    non-piercing beams through DRAW_BALL (CODE2+0x9800)."""
    import tag_rush_scene as scene
    import tag_rush_colors as colors
    import tag_rush_effects as effects
    import tag_rush_special_beam as sbc
    from regional import Y_ORIGIN
    XMIN, XMAX, YMIN, YMAX = 0x330, 0x334, 0x338, 0x33C
    CAP = 0x380
    a = Assembler(BALLS_DRAW); tag.save(a); a.li(16, STATE); a.li(17, scene.STATE)
    a.lw(8, 16, E['magic']); a.li(9, MAGIC); a.branch(5, 8, 9, 'done')
    a.lw(8, 17); a.li(9, scene.SCENE_MAGIC); a.branch(5, 8, 9, 'done')
    a.lw(8, 17, scene.S['cancelled']); a.branch(5, 8, 0, 'done')
    # any ball or firing non-piercing beam at all?
    a.addiu(18, 16, E['balls']); a.li(20, BALL_SLOTS)
    a.label('any'); a.lw(8, 18, BALL['kind']); a.branch(5, 8, 0, 'some')
    a.addiu(18, 18, BALL_SIZE); a.addiu(20, 20, -1); a.branch(5, 20, 0, 'any')
    for role in range(2):
        a.lw(8, 16, E['beam']+4*role); a.li(9, 1); a.branch(5, 8, 9, f'nob{role}')
        a.lw(8, 16, E['aim']+32*role+AIM['set']); a.branch(4, 8, 0, f'nob{role}')
        a.lw(8, 16, E['aim']+32*role+AIM['through']); a.branch(4, 8, 0, 'some')
        a.label(f'nob{role}')
    a.jump('done')
    a.label('some'); a.lw(9, 16, E['diag']+0); a.addiu(9, 9, 1); a.sw(9, 16, E['diag']+0)
    a.lw(19, 28, -22176); full.pointer(a, 19, 0x300, 'done')
    for off, upper in ((512, 512), (516, 512), (520, 512), (524, 512)):
        a.lw(8, 19, off); a.i(11, 9, 8, upper); a.branch(4, 9, 0, 'done')
    for (lo, hi) in ((512, 516), (520, 524)):
        a.lw(8, 19, lo); a.lw(9, 19, hi); a.r(0x2B, 8, 8, 9); a.branch(4, 8, 0, 'done')
    for off, origin, slot in ((512, 1792, XMIN), (516, 1793, XMAX), (520, Y_ORIGIN, YMIN), (524, Y_ORIGIN+1, YMAX)):
        a.lw(8, 19, off); a.addiu(8, 8, origin); a.r(0, 8, 0, 8, 4); a.sw(8, 29, slot)
    a.call(A(0x120AB0)); a.addiu(4, 19, 320); a.call(A(0x120B80))
    # 1. Plan spheres and charge glows
    a.addiu(18, 16, E['balls']); a.li(20, BALL_SLOTS)
    a.label('ball'); a.lw(8, 18, BALL['kind']); a.branch(4, 8, 0, 'next_ball')
    a.move(4, 18); a.addiu(5, 29, XMIN); a.call(DRAW_BALL)
    a.label('next_ball'); a.addiu(18, 18, BALL_SIZE); a.addiu(20, 20, -1); a.branch(5, 20, 0, 'ball')
    # 2. Plasma tip caps on firing non-piercing beams (rounds off flat ribbon cut-offs at target/head)
    a.li(8, 0x3F800000); a.sw(8, 29, CAP+BALL['alpha'])
    a.lw(8, 16, E['beam']); a.lw(9, 16, E['beam']+4); a.li(10, 1)
    const(a, 0, .95); a.branch(5, 8, 10, 'one_cap'); a.branch(5, 9, 10, 'one_cap'); const(a, 0, .88)
    a.label('one_cap'); sf(a, 0, 29, CAP+BALL['alpha'])
    for role in range(2):
        nxt = f'cap_next{role}'
        a.lw(8, 16, E['beam']+4*role); a.li(9, 1); a.branch(5, 8, 9, nxt)
        a.lw(8, 16, E['aim']+32*role+AIM['set']); a.branch(4, 8, 0, nxt)
        a.lw(8, 16, E['aim']+32*role+AIM['through']); a.branch(5, 8, 0, nxt)
        for off in range(0, BALL_SIZE, 4):
            if off != BALL['alpha']: a.sw(0, 29, CAP+off)
        a.li(8, 3); a.sw(8, 29, CAP+BALL['kind'])
        const(a, 0, 1.45); sf(a, 0, 29, CAP+BALL['glow'])
        # live endpoint: SBC body+0x60 when native beam is active in firing/end stage, else fx.TARGET
        a.li(21, effects.ROWS+role*effects.STRIDE)
        a.li(22, sbc.NSTATE+role*sbc.NSTATE_STRIDE)
        a.lw(8, 22, sbc.N['magic']); a.li(9, sbc.NMAGIC); a.branch(5, 8, 9, f'cap_fx{role}')
        a.lw(8, 22, sbc.N['node']); a.branch(4, 8, 0, f'cap_fx{role}')
        a.lw(8, 22, sbc.N['stage']); a.i(11, 9, 8, 5); a.branch(5, 9, 0, f'cap_fx{role}')
        a.i(11, 9, 8, 8); a.branch(4, 9, 0, f'cap_fx{role}')
        a.lw(23, 22, sbc.N['body']); full.pointer(a, 23, 0x80, f'cap_fx{role}', temp=8, test=9)
        for off, bfield in ((0, 'x'), (4, 'y'), (8, 'z')): a.lw(8, 23, 0x60+off); a.sw(8, 29, CAP+BALL[bfield])
        a.jump(f'cap_col{role}')
        a.label(f'cap_fx{role}')
        for off, bfield in ((0, 'x'), (4, 'y'), (8, 'z')): a.lw(8, 21, effects.TARGET+off); a.sw(8, 29, CAP+BALL[bfield])
        a.label(f'cap_col{role}')
        a.lw(24, 16, E['color']+4*role); a.branch(5, 24, 0, f'cap_cready{role}')
        a.li(24, 0xFFCC88)
        a.li(4, role); a.call(ROLE_MDL); a.move(8, 2); full.pointer(a, 8, 0x1700, f'cap_cready{role}', temp=9, test=10)
        a.lw(8, 8, 12); a.i(11, 9, 8, 256); a.branch(4, 9, 0, f'cap_cready{role}')
        a.r(0, 8, 0, 8, 2); a.li(9, colors.COLORS); a.r(0x21, 8, 8, 9); a.lw(8, 8); a.branch(4, 8, 0, f'cap_cready{role}')
        a.move(24, 8)
        a.label(f'cap_cready{role}')
        a.sw(24, 29, CAP+BALL['color'])
        a.li(9, 0xFEFEFE); a.r(0x24, 25, 24, 9); a.r(2, 25, 0, 25, 1); a.li(9, 0x7F7F7F); a.r(0x21, 25, 25, 9)
        a.sw(25, 29, CAP+BALL['core'])
        lf(a, 0, 16, E['scale']+16*role); const(a, 1, 0.); lt(a, 1, 0); bt(a, f'cap_scok{role}'); const(a, 0, 1.)
        # Below plan scale 1 the cap follows the scale itself (a beam a plan holds thin keeps a small tip); from 1 up
        # it grows by 45 % of the scale's growth as before.
        a.label(f'cap_scok{role}'); const(a, 1, 1.); lt(a, 0, 1); bt(a, f'cap_thin{role}')
        const(a, 1, .45); mul(a, 0, 0, 1); const(a, 1, .55); add(a, 0, 0, 1)
        a.label(f'cap_thin{role}')
        const(a, 1, 12.5); mul(a, 0, 0, 1); lf(a, 1, 16, E['kxz']); mul(a, 0, 0, 1); sf(a, 0, 29, CAP+BALL['r'])
        a.addiu(4, 29, CAP); a.addiu(5, 29, XMIN); a.call(DRAW_BALL)
        a.label(nxt)
    a.call(A(0x120AC8))
    a.label('done'); tag.restore(a); a.jr()
    data = a.finish(); assert BALLS_DRAW+len(data) <= BIGBALL, len(data); return data


def draw_ball_code():
    """a0 ball struct (BALL_SIZE), a1 rect ptr (XMIN..YMAX) -> projects and emits GS packets for one ball.
    A big sphere (core word bit tag_plan_bigball.BIG_BIT) is drawn by tag_plan_bigball (BIGBALL)."""
    import tag_rush_scene as scene
    import tag_plan_bigball as bigball
    import itertools
    PROJ, PIN, CX, CY, RMAX, XMIN, XMAX, YMIN, YMAX, AC, AR, AH = (0x300, 0x310, 0x320, 0x324, 0x328, 0x330, 0x334,
                                                                0x338, 0x33C, 0x340, 0x344, 0x348)
    AO, AB, AL, AD = 0x360, 0x364, 0x368, 0x370
    a = Assembler(DRAW_BALL); tag.save(a); a.move(18, 4); a.move(19, 5); a.li(16, STATE); a.li(17, scene.STATE)
    for k, slot in enumerate((XMIN, XMAX, YMIN, YMAX)): a.lw(8, 19, 4*k); a.sw(8, 29, slot)
    a.lw(8, 18, BALL['kind']); a.branch(4, 8, 0, 'done')
    a.li(9, 1); a.branch(5, 8, 9, 'not_big'); a.lw(9, 18, BALL['core']); a.li(10, bigball.BIG_BIT); a.r(0x24, 9, 9, 10)
    a.branch(4, 9, 0, 'not_big'); a.move(4, 18); a.move(5, 19); a.call(BIGBALL); a.jump('done')
    a.label('not_big')
    lf(a, 0, 18, BALL['r']); const(a, 1, .05); lt(a, 1, 0); bf(a, 'done')
    lf(a, 0, 18, BALL['alpha']); const(a, 1, .02); lt(a, 1, 0); bf(a, 'done')
    def project(fail_lbl, check_screen=False):
        a.addiu(4, 29, PROJ); a.addiu(5, 29, PIN); a.call(A(0x1210D8)); a.branch(4, 2, 0, fail_lbl)
        a.lw(8, 29, PROJ+12); a.branch(6, 8, 0, fail_lbl); a.lw(8, 29, PROJ+8); a.branch(1, 8, 0, fail_lbl)
        if check_screen:
            for poff in (0, 4):
                a.lw(8, 29, PROJ+poff); a.li(9, 0x40000); a.r(0x2A, 10, 9, 8); a.branch(5, 10, 0, fail_lbl)
                a.li(9, -0x40000); a.r(0x2A, 10, 8, 9); a.branch(5, 10, 0, fail_lbl)
    for k, off in ((0, 'x'), (4, 'y'), (8, 'z')): a.lw(8, 18, BALL[off]); a.sw(8, 29, PIN+k)
    a.li(8, 0x3F800000); a.sw(8, 29, PIN+12)
    project('done', check_screen=True)
    a.lw(8, 29, PROJ); a.sw(8, 29, CX); a.lw(8, 29, PROJ+4); a.sw(8, 29, CY); a.sw(0, 29, RMAX)
    for axis in range(3):
        for k, off in ((0, 'x'), (4, 'y'), (8, 'z')): a.lw(8, 18, BALL[off]); a.sw(8, 29, PIN+k)
        lf(a, 0, 18, BALL[('x', 'y', 'z')[axis]]); lf(a, 1, 18, BALL['r']); add(a, 0, 0, 1); sf(a, 0, 29, PIN+4*axis)
        project(f'axis{axis}')
        a.lw(8, 29, PROJ); a.lw(9, 29, CX); a.r(0x23, 8, 8, 9); fp.mult(a, 8, 8); fp.mflo(a, 10)
        a.lw(8, 29, PROJ+4); a.lw(9, 29, CY); a.r(0x23, 8, 8, 9); fp.mult(a, 8, 8); fp.mflo(a, 11)
        a.r(0x21, 10, 10, 11); a.lw(9, 29, RMAX); a.r(0x2A, 11, 9, 10); a.branch(4, 11, 0, f'axis{axis}'); a.sw(10, 29, RMAX)
        a.label(f'axis{axis}')
    a.lw(8, 29, RMAX); a.i(10, 9, 8, 64); a.branch(5, 9, 0, 'done')
    itof(a, 20, 8); sqrt(a, 20, 20); const(a, 1, 16.*1024.); lt(a, 1, 20); bf(a, 'radius'); mov(a, 20, 1)
    a.label('radius')
    # Viewport bounding box overlap check so off-screen centers still render cleanly when their sphere overlaps the frame
    lf(a, 0, 18, BALL['glow']); const(a, 1, 1.); lt(a, 0, 1); bf(a, 'gok'); mov(a, 0, 1)
    a.label('gok'); mul(a, 0, 20, 0); fp.fop(a, 0x24, 0, 0); fp.mfc1(a, 12, 0)
    for cslot, lo_s, hi_s in ((CX, XMIN, XMAX), (CY, YMIN, YMAX)):
        a.lw(8, 29, cslot); a.r(0x21, 9, 8, 12); a.lw(10, 29, lo_s); a.r(0x2A, 11, 9, 10); a.branch(5, 11, 0, 'done')
        a.r(0x23, 9, 8, 12); a.lw(10, 29, hi_s); a.r(0x2A, 11, 10, 9); a.branch(5, 11, 0, 'done')
    for slot, base in ((AC, 128.), (AR, 108.), (AH, 88.)):
        lf(a, 0, 18, BALL['alpha']); const(a, 1, base); mul(a, 0, 0, 1); fp.fop(a, 0x24, 0, 0); fp.mfc1(a, 8, 0)
        a.sw(8, 29, slot)
    a.lw(8, 29, AH); a.sw(8, 29, AB)
    a.lw(8, 29, AH); a.sw(8, 29, AL)
    counter = itertools.count()
    def word(value, off):
        a.li(8, value & 0xFFFFFFFF); a.sw(8, 21, off)
    def tag_word(count, prim, last):
        for k, value in enumerate((1 | 1 << 60, 0xE, prim, 0)):
            word(value & 0xFFFFFFFF, 8*k); word(value >> 32, 8*k+4)
        a.addiu(21, 21, 32)
        lo = count | (0x8000 if last else 0) | 1 << 58 | 2 << 60
        word(lo & 0xFFFFFFFF, 0); word(lo >> 32, 4); word(0x51, 8); word(0, 12); a.addiu(21, 21, 16)
    def vertex(color_off, alpha_slot, radius_scale, index_reg, ripple_amp=0.0):
        a.li(4, BALL[color_off])
        a.li(5, alpha_slot) if alpha_slot else a.move(5, 0)
        a.move(6, index_reg) if index_reg else a.move(6, 0)
        if radius_scale is not None:
            const(a, 22, float(radius_scale), temp=8) if radius_scale else fp.fconst(a, 22, 0.)
        const(a, 13, float(ripple_amp), temp=8) if ripple_amp else fp.fconst(a, 13, 0.)
        a.branch(1, 0, 17, 'vtx_sub')
    a.lw(23, 17, scene.S['ticks']); a.sw(23, 29, 0x36C)
    # Charge glow (kind 2): pulsing hot core, 8 counter-rotating lens-flare needles, and 2 inward-converging rings
    a.label('no_opaque')
    a.lw(8, 18, BALL['kind']); a.li(9, 2); a.branch(5, 8, 9, 'std_ball')
    sf(a, 20, 29, 0x358); a.call(A(0x100878)); a.move(21, 2); lf(a, 20, 29, 0x358)
    for k, value in enumerate((2 | 1 << 60, 0xE, 0x48, 0x42, 0x30000, 0x47)):
        word(value & 0xFFFFFFFF, 8*k); word(value >> 32, 8*k+4)
    a.addiu(21, 21, 48)
    tag_word(BALL_SEGMENTS+2, 0x4D, False)
    vertex('core', AC, 0., 0)
    a.move(22, 0)
    a.label('cfan'); vertex('core', AR, .34, 22); a.addiu(22, 22, 1); a.li(8, BALL_SEGMENTS+1); a.branch(5, 22, 8, 'cfan')
    tag_word(2*(BALL_SEGMENTS+1), 0x4C, False)
    a.move(22, 0)
    a.label('cbody'); vertex('core', AR, .34, 22); vertex('color', AB, .64, 22)
    a.addiu(22, 22, 1); a.li(8, BALL_SEGMENTS+1); a.branch(5, 22, 8, 'cbody')
    tag_word(2*(BALL_SEGMENTS+1), 0x4C, False)
    a.move(22, 0)
    a.label('cring'); vertex('color', AH, .64, 22); vertex('color', None, 1.30, 22)
    a.addiu(22, 22, 1); a.li(8, BALL_SEGMENTS+1); a.branch(5, 22, 8, 'cring')
    # 8 counter-rotating starburst flare needles (24 vertices)
    tag_word(24, 0x43, False)
    a.lw(23, 29, 0x36C); a.r(2, 15, 0, 23, 1); a.li(8, BALL_SEGMENTS); a.r(0x1B, 0, 15, 8); a.r(0x10, 15, 0, 0)
    a.li(14, 8)
    a.label('cflare')
    a.addiu(13, 15, 47); a.li(8, BALL_SEGMENTS); a.r(0x1B, 0, 13, 8); a.r(0x10, 13, 0, 0)
    const(a, 22, .14); vertex('core', AC, None, 13)
    a.addiu(13, 15, 1); a.li(8, BALL_SEGMENTS); a.r(0x1B, 0, 13, 8); a.r(0x10, 13, 0, 0)
    vertex('core', AC, None, 13)
    a.i(12, 8, 14, 1); const(a, 22, 2.15); a.branch(4, 8, 0, 'cfl_l'); const(a, 22, 1.42)
    a.label('cfl_l'); vertex('color', None, None, 15)
    a.addiu(15, 15, 6); a.li(8, BALL_SEGMENTS); a.r(0x1B, 0, 15, 8); a.r(0x10, 15, 0, 0)
    a.addiu(14, 14, -1); a.branch(5, 14, 0, 'cflare')
    # 2 inward-converging energy rings (17 pairs each = 34 vertices per ring)
    a.li(24, 0)
    a.label('cring_k')
    a.li(8, 12); a.r(0x18, 0, 24, 8); a.r(0x12, 8, 0, 0); a.lw(9, 29, 0x36C); a.r(0x21, 8, 8, 9)
    a.li(9, 24); a.r(0x1B, 0, 8, 9); a.r(0x10, 8, 0, 0)
    itof(a, 0, 8); const(a, 1, 1./24.); mul(a, 0, 0, 1); const(a, 1, 1.); sub(a, 0, 1, 0)
    const(a, 1, 1.50); mul(a, 1, 1, 0); const(a, 2, .35); add(a, 22, 1, 2)
    const(a, 1, 1.); sub(a, 1, 1, 0); mul(a, 1, 1, 0); const(a, 2, 4.); mul(a, 1, 1, 2)
    lf(a, 2, 18, BALL['alpha']); mul(a, 1, 1, 2); const(a, 2, 76.); mul(a, 1, 1, 2)
    fp.fop(a, 0x24, 1, 1); fp.mfc1(a, 8, 1); a.sw(8, 29, AL)
    a.li(8, 1); a.branch(4, 24, 8, 'cring_last')
    tag_word(34, 0x4C, False); a.jump('cring_v')
    a.label('cring_last')
    tag_word(34, 0x4C, True)
    a.label('cring_v')
    a.move(15, 0)
    a.label('cring_i')
    sf(a, 22, 29, 0x35C); const(a, 1, .80); mul(a, 22, 22, 1); vertex('color', AL, None, 15)
    lf(a, 22, 29, 0x35C); const(a, 1, 1.18); mul(a, 22, 22, 1); vertex('core', None, None, 15)
    lf(a, 22, 29, 0x35C)
    a.addiu(15, 15, 3); a.li(8, BALL_SEGMENTS+3); a.branch(5, 15, 8, 'cring_i')
    a.addiu(24, 24, 1); a.li(8, 2); a.branch(5, 24, 8, 'cring_k')
    a.move(4, 21); a.call(A(0x100890)); a.lw(9, 16, E['diag']+4); a.addiu(9, 9, 1); a.sw(9, 16, E['diag']+4)
    a.jump('done')
    # Standard additive glow / soft sphere / beam-tip cap
    a.label('std_ball')
    sf(a, 20, 29, 0x358); a.call(A(0x100878)); a.move(21, 2); lf(a, 20, 29, 0x358)
    for k, value in enumerate((2 | 1 << 60, 0xE, 0x48, 0x42, 0x30000, 0x47)):
        word(value & 0xFFFFFFFF, 8*k); word(value >> 32, 8*k+4)
    a.addiu(21, 21, 48)
    tag_word(BALL_SEGMENTS+2, 0x4D, False)
    vertex('core', AC, 0., 0)
    a.move(22, 0)
    a.label('fan'); vertex('core', AR, .45, 22); a.addiu(22, 22, 1); a.li(8, BALL_SEGMENTS+1); a.branch(5, 22, 8, 'fan')
    tag_word(2*(BALL_SEGMENTS+1), 0x4C, False)
    a.move(22, 0)
    a.label('body'); vertex('core', AR, .45, 22); vertex('color', AB, .9, 22)
    a.addiu(22, 22, 1); a.li(8, BALL_SEGMENTS+1); a.branch(5, 22, 8, 'body')
    tag_word(2*(BALL_SEGMENTS+1), 0x4C, True)
    lf(a, 0, 18, BALL['glow']); const(a, 1, 1./.9); mul(a, 0, 0, 1); sf(a, 0, 29, 0x35C)
    a.move(22, 0)
    a.label('ring'); vertex('color', AH, .9, 22)
    lf(a, 21, 29, 0x35C); mov(a, 23, 20); mul(a, 20, 20, 21); vertex('color', None, .9, 22); mov(a, 20, 23)
    a.addiu(22, 22, 1); a.li(8, BALL_SEGMENTS+1); a.branch(5, 22, 8, 'ring')
    a.move(4, 21); a.call(A(0x100890)); a.lw(9, 16, E['diag']+4); a.addiu(9, 9, 1); a.sw(9, 16, E['diag']+4)
    a.label('done'); tag.restore(a); a.jr()
    # Local vertex helper: r4 color offset, r5 sp alpha slot (0 = alpha 0), r6 table idx, f22 scale, f13 ripple amp.
    a.label('vtx_sub')
    a.r(0x21, 8, 18, 4); a.lw(8, 8); a.li(9, 0xFFFFFF); a.r(0x24, 8, 8, 9)
    a.move(9, 0); a.branch(4, 5, 0, 'vtx_a'); a.r(0x21, 9, 29, 5); a.lw(9, 9)
    a.label('vtx_a'); a.r(0, 9, 0, 9, 24); a.r(0x25, 8, 8, 9); a.sw(8, 21, 0); a.li(8, 0x3F800000); a.sw(8, 21, 4)
    mov(a, 1, 22); fp.fconst(a, 0, 0.); lt(a, 0, 13); bf(a, 'vtx_rip_done')
    a.r(0, 8, 0, 6, 1); a.r(0x21, 8, 8, 6); a.lw(9, 29, 0x36C); a.r(0x21, 8, 8, 9)
    a.li(9, BALL_SEGMENTS); a.r(0x1B, 0, 8, 9); a.r(0x10, 8, 0, 0)
    a.r(0, 8, 0, 8, 3); a.li(9, BALL_TABLE); a.r(0x21, 8, 8, 9); lf(a, 3, 8, 4)
    mul(a, 3, 3, 13); add(a, 1, 1, 3)
    a.label('vtx_rip_done')
    for coord, (centre, low, high, toff) in enumerate(((CX, XMIN, XMAX, 0), (CY, YMIN, YMAX, 4))):
        a.lw(10, 29, centre)
        a.r(0, 9, 0, 6, 3); a.li(11, BALL_TABLE); a.r(0x21, 9, 9, 11); lf(a, 0, 9, toff)
        mul(a, 3, 1, 20); mul(a, 0, 0, 3); fp.fop(a, 0x24, 0, 0); fp.mfc1(a, 11, 0); a.r(0x21, 10, 10, 11)
        a.lw(11, 29, low); a.r(0x2A, 12, 10, 11); a.branch(4, 12, 0, f'vlo{coord}')
        a.move(10, 11); a.label(f'vlo{coord}')
        a.lw(11, 29, high); a.r(0x2A, 12, 11, 10); a.branch(4, 12, 0, f'vhi{coord}')
        a.move(10, 11); a.label(f'vhi{coord}')
        a.i(12, 10, 10, 0xFFFF); a.sw(10, 29, 0x350+4*coord)
    a.lw(8, 29, 0x350); a.lw(9, 29, 0x354); a.r(0, 9, 0, 9, 16); a.r(0x25, 8, 8, 9); a.sw(8, 21, 8); a.sw(0, 21, 12)
    a.addiu(21, 21, 16); a.jr()
    data = a.finish(); assert DRAW_BALL+len(data) <= BIGFX, len(data); return data


def limbs_apply_code():
    """a0 role, a1 capture row -> applies per-segment bone direction overrides in skeleton order. v0 = 1."""
    import tag_rush_scene as scene
    import tag_rush_full_nelson_native as native
    R = scene.R
    a = Assembler(LIMBS_APPLY); tag.save(a); a.addiu(29, 29, -0x2000); m = native.Math(a)
    AX, AY, AZ, CUR, WANT, U, V, Q, L, L2 = (m.slot() for _ in range(10))
    a.move(20, 4); a.move(21, 5); a.li(16, STATE)
    a.lw(8, 16, E['magic']); a.li(9, MAGIC); a.branch(5, 8, 9, 'no')
    a.i(11, 8, 20, 3); a.branch(4, 8, 0, 'no')
    a.lw(18, 16, E['plan']); full.pointer(a, 18, compiled.PLAN_SIZE, 'no')
    # (the pointer checks get their own temporaries: with the defaults (t0, t1) they overwrote the pointer in t0)
    a.lw(8, 18, P['limbs']); full.pointer(a, 8, 12, 'no', temp=10, test=11)
    a.r(0, 9, 0, 20, 2); a.r(0x21, 8, 8, 9); a.lw(8, 8); full.pointer(a, 8, 4, 'no', temp=10, test=11)
    a.r(0, 9, 0, 20, ROLE_SHIFT); a.r(0x21, 9, 16, 9); a.lw(9, 9, E['role']+T['seg'])
    a.i(11, 10, 9, 256); a.branch(4, 10, 0, 'no')
    a.r(0, 9, 0, 9, 2); a.r(0x21, 8, 8, 9); a.lw(19, 8); full.pointer(a, 19, 4, 'no')
    a.lw(22, 19, 0); a.i(11, 8, 22, 25); a.branch(4, 8, 0, 'no'); a.branch(6, 22, 0, 'no')
    a.move(4, 20); a.call(ROLE_MDL); a.move(23, 2); full.pointer(a, 23, 0x1700, 'no')
    a.lw(24, 23, 3436); full.pointer(a, 24, 176, 'no')
    scene.finite(a, 24, tuple(16+16*j+4*i for j in range(3) for i in range(3)), 'no')
    for j, ax in enumerate((AX, AY, AZ)):
        for i in range(3): a.i(49, 0, 24, 16+16*j+4*i); m.store(ax+4*i)
        m.unit(ax, ax)
    a.addiu(25, 19, 4)
    a.label('limb_loop'); a.branch(4, 22, 0, 'limb_done')
    a.lw(18, 25, 0); a.i(11, 8, 18, 59); a.branch(4, 8, 0, 'limb_next')
    a.lw(19, 25, 4); a.i(11, 8, 19, 59); a.branch(4, 8, 0, 'limb_next')
    a.r(0, 8, 0, 18, 2); a.r(0x21, 8, 23, 8); a.lw(14, 8, 3436); full.pointer(a, 14, 176, 'limb_next', temp=10, test=11)
    a.r(0, 8, 0, 19, 2); a.r(0x21, 8, 23, 8); a.lw(15, 8, 3436); full.pointer(a, 15, 176, 'limb_next', temp=10, test=11)
    for nd in (14, 15):
        scene.finite(a, nd, (16, 20, 24, 32, 36, 40, 48, 52, 56, 64, 68, 72, 160, 164, 168, 172), 'limb_next')
    for i in range(3): a.i(49, 0, 15, 64+4*i); a.i(49, 1, 14, 64+4*i); sub(a, 0, 0, 1); m.store(CUR+4*i)
    m.dot(Q, CUR, CUR); m.load(Q); const(a, 1, 1e-6); lt(a, 0, 1); bt(a, 'limb_next')
    for c in range(3):
        lf(a, 0, 25, 8); m.load(AX+4*c, 1); mul(a, 2, 0, 1)
        lf(a, 0, 25, 12); m.load(AY+4*c, 1); mul(a, 0, 0, 1); add(a, 2, 2, 0)
        lf(a, 0, 25, 16); m.load(AZ+4*c, 1); mul(a, 0, 0, 1); add(a, 2, 2, 0)
        m.store(WANT+4*c, 2)
    for local_slot, world_slot in ((U, CUR), (V, WANT)):
        a.r(0, 8, 0, 18, 2); a.r(0x21, 8, 23, 8); a.lw(14, 8, 3436)
        for i in range(3):
            fp.fconst(a, 2, 0.)
            for j in range(3):
                a.i(49, 0, 14, 16+i*16+j*4); m.load(world_slot+j*4, 1); mul(a, 0, 0, 1); add(a, 2, 2, 0)
            m.store(local_slot+i*4, 2)
    m.fromto(Q, U, V)
    a.r(0, 8, 0, 18, 2); a.r(0x21, 8, 23, 8); a.lw(14, 8, 3436)
    for i in range(4): a.i(49, 0, 14, 160+4*i); m.store(L+4*i)
    m.qmul(L2, L, Q); m.unit(L2, L2, 4)
    scene.finite(a, 29, tuple(L2+4*i for i in range(4)), 'limb_next')
    a.r(0, 8, 0, 18, 2); a.r(0x21, 8, 23, 8); a.lw(14, 8, 3436)
    for i in range(4): m.load(L2+4*i); a.i(57, 0, 14, 160+4*i)
    a.move(4, 23); a.call(A(0x24E2B0)); a.move(4, 23); a.call(A(0x24E3F8))
    a.label('limb_next'); a.addiu(25, 25, 20); a.addiu(22, 22, -1); a.jump('limb_loop')
    a.label('limb_done'); a.jump('no')         # (not into the helpers below)
    m.helpers()
    a.label('no'); a.li(2, 1); a.addiu(29, 29, 0x2000); tag.restore(a, 2); a.jr()
    data = a.finish(); assert LIMBS_APPLY+len(data) <= CODE2_END, len(data); return data


def attach_step_code():
    """No args -> v0 1 (0 cancels scene if ROOT fails). Positions attached role relative to holder bone."""
    import tag_rush_scene as scene
    S, R = scene.S, scene.R
    HP, OWN, W = 0x300, 0x310, 0x320
    a = Assembler(ATTACH_STEP); tag.save(a); a.li(16, STATE); a.li(17, scene.STATE)
    a.lw(8, 16, E['magic']); a.li(9, MAGIC); a.branch(5, 8, 9, 'ok')
    a.lw(8, 16, E['attach']+AT['active']); a.branch(4, 8, 0, 'ok')
    a.lw(18, 17, S['ticks']); a.lw(9, 16, E['attach']+AT['t0']); a.r(0x2B, 10, 18, 9); a.branch(5, 10, 0, 'ok')
    a.lw(10, 16, E['attach']+AT['t1']); a.lw(11, 16, E['attach']+AT['rel']); a.r(0x21, 12, 10, 11)
    a.r(0x2B, 13, 18, 12); a.branch(5, 13, 0, 'active')
    a.sw(0, 16, E['attach']+AT['active'])
    for ax in ('sx', 'sy', 'sz'): a.sw(0, 16, E['attach']+AT[ax])
    a.jump('repose')
    a.label('active')
    a.lw(19, 16, E['attach']+AT['role']); a.i(11, 9, 19, 3); a.branch(4, 9, 0, 'ok')
    a.lw(20, 16, E['attach']+AT['to']); a.i(11, 9, 20, 3); a.branch(4, 9, 0, 'ok')
    a.move(4, 19); a.call(ROLE_MDL); a.move(22, 2); full.pointer(a, 22, 0x1700, 'ok', temp=9, test=10)
    # ease_in weight = min(1., (min(ticks, t1) - t0 + 1) / ease). The tick lives in s2: the pointer checks and the
    # float constants use t0 / t1 as temporaries (with the tick in t0 the window tests read an address).
    a.lw(18, 17, S['ticks'])
    a.lw(9, 16, E['attach']+AT['t0']); a.lw(10, 16, E['attach']+AT['t1'])
    a.r(0x2B, 11, 10, 18); a.branch(5, 11, 0, 'past_t1'); a.move(12, 18); a.jump('win_t')
    a.label('past_t1'); a.move(12, 10)
    a.label('win_t'); a.r(0x23, 12, 12, 9); a.addiu(12, 12, 1); itof(a, 0, 12)
    a.lw(13, 16, E['attach']+AT['ease']); itof(a, 1, 13); div(a, 0, 0, 1); const(a, 1, 1.); lt(a, 1, 0); bf(a, 'w_ok'); mov(a, 0, 1)
    a.label('w_ok')
    # after t1: the shift found last is faded out over `release`
    a.lw(10, 16, E['attach']+AT['t1']); a.r(0x2B, 11, 10, 18); a.branch(5, 11, 0, 'rel_w')
    sf(a, 0, 29, W)
    # ticks <= t1: compute raw shift from holder's bone -> attached's bone
    a.move(4, 20); a.call(ROLE_MDL); a.move(23, 2); full.pointer(a, 23, 0x1700, 'ok', temp=9, test=10)
    a.lw(9, 16, E['attach']+AT['at']); a.li(10, 127); a.branch(4, 9, 10, 'at_hands')
    a.i(11, 10, 9, 59); a.branch(4, 10, 0, 'ok')
    a.r(0, 9, 0, 9, 2); a.r(0x21, 9, 23, 9); a.lw(9, 9, 3436); full.pointer(a, 9, 80, 'ok', temp=10, test=11)
    for k in (0, 4, 8): a.lw(10, 9, 64+k); a.sw(10, 29, HP+k)
    a.jump('hp_ready')
    a.label('at_hands')
    a.lw(9, 23, 3436+4*31); full.pointer(a, 9, 80, 'ok', temp=11, test=12)
    a.lw(10, 23, 3436+4*45); full.pointer(a, 10, 80, 'ok', temp=11, test=12)
    const(a, 2, .5)
    for k in (0, 4, 8): lf(a, 0, 9, 64+k); lf(a, 1, 10, 64+k); add(a, 0, 0, 1); mul(a, 0, 0, 2); sf(a, 0, 29, HP+k)
    a.label('hp_ready')
    lf(a, 0, 16, E['attach']+AT['ox']); lf(a, 2, 16, E['attach']+AT['oz'])
    lf(a, 3, 16, E['kxz']); mul(a, 0, 0, 3); mul(a, 2, 2, 3)
    lf(a, 4, 16, E['cos']); lf(a, 5, 16, E['sin'])
    mul(a, 6, 0, 4); mul(a, 7, 2, 5); add(a, 6, 6, 7); lf(a, 1, 29, HP); add(a, 1, 1, 6); sf(a, 1, 29, HP)
    mul(a, 6, 2, 4); mul(a, 7, 0, 5); sub(a, 6, 6, 7); lf(a, 1, 29, HP+8); add(a, 1, 1, 6); sf(a, 1, 29, HP+8)
    lf(a, 0, 16, E['attach']+AT['oy']); lf(a, 3, 16, E['ky']); mul(a, 0, 0, 3); lf(a, 1, 29, HP+4); add(a, 1, 1, 0); sf(a, 1, 29, HP+4)
    a.lw(9, 16, E['attach']+AT['bone']); a.i(11, 10, 9, 59); a.branch(4, 10, 0, 'ok')
    a.r(0, 9, 0, 9, 2); a.r(0x21, 9, 22, 9); a.lw(9, 9, 3436); full.pointer(a, 9, 80, 'ok', temp=10, test=11)
    for k, rname, sname in ((0, 'rx', 'sx'), (4, 'ry', 'sy'), (8, 'rz', 'sz')):
        lf(a, 0, 29, HP+k); lf(a, 1, 9, 64+k); sub(a, 0, 0, 1); lf(a, 1, 16, E['attach']+AT[sname]); add(a, 0, 0, 1)
        const(a, 1, 250.); lt(a, 1, 0); bf(a, f'ahi{k}'); mov(a, 0, 1)
        a.label(f'ahi{k}'); const(a, 1, -250.); lt(a, 0, 1); bf(a, f'alo{k}'); mov(a, 0, 1)
        a.label(f'alo{k}'); sf(a, 0, 16, E['attach']+AT[rname])
    a.jump('apply_shift')
    a.label('rel_w')
    a.r(0x23, 11, 18, 10); itof(a, 1, 11); a.lw(12, 16, E['attach']+AT['rel']); itof(a, 2, 12); div(a, 1, 1, 2)
    const(a, 2, 1.); sub(a, 1, 2, 1); const(a, 2, 0.); lt(a, 1, 2); bf(a, 'rel_ok'); mov(a, 1, 2)
    a.label('rel_ok'); mul(a, 0, 0, 1); sf(a, 0, 29, W)
    a.label('apply_shift')
    scene.finite(a, 16, tuple(E['attach']+AT[r] for r in ('rx', 'ry', 'rz')), 'ok')
    lf(a, 1, 29, W)
    for rname, sname in (('rx', 'sx'), ('ry', 'sy'), ('rz', 'sz')):
        lf(a, 0, 16, E['attach']+AT[rname]); mul(a, 0, 0, 1); sf(a, 0, 16, E['attach']+AT[sname])
    a.label('repose')
    a.lw(19, 16, E['attach']+AT['role']); a.i(11, 9, 19, 3); a.branch(4, 9, 0, 'ok')
    a.r(0, 9, 0, 19, 9); a.li(11, scene.ROWS); a.r(0x21, 21, 9, 11)
    a.move(4, 19); a.call(ROLE_MDL); a.move(22, 2); full.pointer(a, 22, 0x1700, 'ok', temp=9, test=10)
    a.move(4, 19); a.move(5, 21); a.call(ROOT); a.branch(4, 2, 0, 'no')
    a.move(4, 22); a.call(A(0x24E2B0)); a.move(4, 22); a.call(A(0x24E3F8))
    a.label('ok'); a.li(2, 1); a.jump('done')
    a.label('no'); a.move(2, 0)
    a.label('done'); tag.restore(a, 2); a.jr()
    data = a.finish(); assert ATTACH_STEP+len(data) <= DRAW_BALL, len(data); return data


def blastcue_code():
    """a0 = a sphere cue whose `b` word names an energy blast (the shooter's bone | flight ticks << 8; c, d, e: the
    offset its target is taken with), a1 = the shooter's actor -> v0 = 1 when the fighter's own ki blast flies instead
    of the drawn ball (the fx verb `blast`, aimed at the last key's point), 0 = the ball is to be drawn."""
    VEC = 0x300
    a = Assembler(BLASTCUE); tag.save(a); a.move(19, 4); a.move(23, 5); a.move(2, 0)
    a.li(8, VERBS+4*VERB_NAMES.index('blast')); a.lw(25, 8); a.branch(4, 25, 0, 'done')
    a.lw(20, 19, Q['a']); full.pointer(a, 20, compiled.SPHERE_HEADER, 'none')
    a.lw(8, 20, 4); a.addiu(9, 0, 2); a.branch(5, 8, 9, 'none')
    a.lw(22, 20, 24); full.pointer(a, 22, 40, 'none')
    a.lw(4, 22, 24); a.addiu(5, 19, Q['c']); a.addiu(6, 29, VEC); a.call(SPOT); a.branch(4, 2, 0, 'none')
    a.li(8, VERBS+4*VERB_NAMES.index('blast')); a.lw(25, 8)
    a.move(4, 23); a.lw(5, 19, Q['b']); a.addiu(6, 29, VEC); a.move(7, 0); a.r(9, 31, 25); a.emit(0)
    a.jump('done')
    a.label('none'); a.move(2, 0)
    a.label('done'); tag.restore(a, 2); a.jr()
    data = a.finish(); assert BLASTCUE+len(data) <= CODE2+0xC000, len(data); return data


# ------------------------------------------------------------------------------------------ hands
HAND_TOGETHER = 4.          # finger centres closer than this many wrist-to-finger-centre lengths: one two-handed pose


def handpoint_code():
    """a0 posed model, a1 mode (tag_plan.MUZZLE: 1 right hand, 2 left hand, 3 between the hands, 4 right fingertip,
    5 left fingertip, 6 automatic), a2 16 bytes out, a3 the aim point (12 bytes) or 0 -> v0 1 when placed. The hands
    are the posed fingers (centre of bones 22..30 / 36..44 from the model's bone matrices); the clip's palm markers
    31 / 45 are not used (beam clips move them ahead of or beside the hand). Leaf: t0..t9, f0..f12."""
    a = Assembler(HANDPOINT); a.move(2, 0)

    def centre(first, fx, label):
        const(a, fx, 0.); mov(a, fx+1, fx); mov(a, fx+2, fx)
        a.addiu(24, 4, 3436+4*first); a.addiu(25, 0, 9)
        a.label(label); a.lw(10, 24, 0); full.pointer(a, 10, 80, 'no', temp=8, test=9)
        for k in range(3): lf(a, 0, 10, 64+4*k); add(a, fx+k, fx+k, 0)
        a.addiu(24, 24, 4); a.addiu(25, 25, -1); a.branch(5, 25, 0, label)
        const(a, 0, 1./9.)
        for k in range(3): mul(a, fx+k, fx+k, 0)

    def wrist(bone, fw):
        a.lw(10, 4, 3436+4*bone); full.pointer(a, 10, 80, 'no', temp=8, test=9)
        for k in range(3): lf(a, fw+k, 10, 64+4*k)

    def dist2(out, p, q):
        """f[out] = |f[p..p+2] - f[q..q+2]|^2 (f0 lost)"""
        sub(a, out, p, q); mul(a, out, out, out)
        for k in (1, 2): sub(a, 0, p+k, q+k); mul(a, 0, 0, 0); add(a, out, out, 0)

    def tips(first, wrist_bone, label):
        wrist(wrist_bone, 7); const(a, 10, -1.)
        a.addiu(24, 4, 3436+4*first); a.addiu(25, 0, 9)
        a.label(label); a.lw(10, 24, 0); full.pointer(a, 10, 80, 'no', temp=8, test=9)
        for k in range(3): lf(a, 4+k, 10, 64+4*k)
        dist2(11, 4, 7); lt(a, 10, 11); bf(a, label+'_skip'); mov(a, 10, 11)
        for k in range(3): mov(a, 1+k, 4+k)
        a.label(label+'_skip'); a.addiu(24, 24, 4); a.addiu(25, 25, -1); a.branch(5, 25, 0, label)
        a.jump('store')

    for mode in (1, 2, 3, 4, 5): a.addiu(8, 0, mode); a.branch(4, 5, 8, f'mode{mode}')
    a.addiu(8, 0, 6); a.branch(5, 5, 8, 'no')
    # automatic: between the hands when they are close, else the hand nearer the aim point
    centre(22, 1, 'auto_r'); centre(36, 4, 'auto_l')
    dist2(11, 1, 4)                                         # f11 = |R - L|^2
    wrist(21, 7); dist2(12, 1, 7)                           # f12 = |R - wrist|^2
    const(a, 0, HAND_TOGETHER*HAND_TOGETHER); mul(a, 12, 12, 0)
    lt(a, 11, 12); bt(a, 'between')
    a.branch(4, 7, 0, 'store')                              # no aim point: the right hand
    for k in range(3): a.i(49, 7+k, 7, 4*k)                 # f7..f9 = aim
    dist2(11, 1, 7); dist2(12, 4, 7); lt(a, 12, 11); bf(a, 'store')
    for k in range(3): mov(a, 1+k, 4+k)
    a.jump('store')
    a.label('mode1'); centre(22, 1, 'm1'); a.jump('store')
    a.label('mode2'); centre(36, 1, 'm2'); a.jump('store')
    a.label('mode3'); centre(22, 1, 'm3r'); centre(36, 4, 'm3l')
    a.label('between'); const(a, 0, .5)
    for k in range(3): add(a, 1+k, 1+k, 4+k); mul(a, 1+k, 1+k, 0)
    a.jump('store')
    a.label('mode4'); tips(22, 21, 'm4')
    a.label('mode5'); tips(36, 35, 'm5')
    a.label('store')
    for k in range(3): sf(a, 1+k, 6, 4*k)
    a.li(8, 0x3F800000); a.sw(8, 6, 12); a.addiu(2, 0, 1)
    a.label('no'); a.jr()
    data = a.finish(); assert HANDPOINT+len(data) <= CODE2_END, len(data); return data


def muzzlebone_code():
    """a0 effect row (tag_rush_effects.ROWS + role * STRIDE) -> v0 = 52 while the plan player gives that role's beam
    a hand muzzle (beam_aim modes 1..6), else 0. The effect then binds its native context to bone 52, which BEAMGEO
    moves to the muzzle point every update. Leaf: t0..t4."""
    import tag_rush_effects as effects
    a = Assembler(MUZZLEBONE); a.move(2, 0)
    a.li(8, STATE); a.lw(9, 8, E['magic']); a.li(10, MAGIC); a.branch(5, 9, 10, 'no')
    a.li(9, effects.ROWS); a.r(0x23, 9, 4, 9); a.r(2, 9, 0, 9, 12); a.i(11, 10, 9, 2); a.branch(4, 10, 0, 'no')
    a.r(0, 9, 0, 9, 5); a.r(0x21, 9, 9, 8); a.lw(10, 9, E['aim']+AIM['set']); a.branch(4, 10, 0, 'no')
    a.lw(10, 9, E['aim']+AIM['spot']); a.r(2, 10, 0, 10, 16); a.i(12, 10, 10, 255)
    a.addiu(10, 10, -1); a.i(11, 10, 10, 6); a.branch(4, 10, 0, 'no')
    a.addiu(2, 0, MUZZLE_BONE)
    a.label('no'); a.jr()
    data = a.finish(); assert MUZZLEBONE+len(data) <= CODE2_END, len(data); return data


def role_mdl_code():
    """a0 role -> v0 effective model ptr (fus_obj when role == 0 and fus_on != 0). Leaf; clobbers v0, t0, t1."""
    import tag_rush_scene as scene
    a = Assembler(ROLE_MDL)
    a.branch(5, 4, 0, 'own')
    a.li(8, STATE); a.lw(9, 8, E['magic']); a.li(2, MAGIC); a.branch(5, 9, 2, 'own')
    a.lw(9, 8, E['fus_on']); a.branch(4, 9, 0, 'own')
    a.lw(2, 8, E['fus_obj']); a.branch(5, 2, 0, 'done')
    a.label('own')
    a.r(0, 8, 0, 4, 9); a.li(9, scene.ROWS); a.r(0x21, 8, 8, 9); a.lw(2, 8, scene.R['model'])
    a.label('done'); a.jr()
    data = a.finish(); assert ROLE_MDL+len(data) <= ROLE_ID, len(data); return data


def role_id_code():
    """a0 role -> v0 effective BtlObj id (fus_id when role == 0 and fus_on != 0). Leaf; clobbers v0, t0, t1."""
    import tag_rush_scene as scene
    a = Assembler(ROLE_ID)
    a.branch(5, 4, 0, 'own')
    a.li(8, STATE); a.lw(9, 8, E['magic']); a.li(2, MAGIC); a.branch(5, 9, 2, 'own')
    a.lw(9, 8, E['fus_on']); a.branch(4, 9, 0, 'own')
    a.lw(2, 8, E['fus_id']); a.r(0x2A, 9, 2, 0); a.branch(4, 9, 0, 'done')
    a.label('own')
    a.r(0, 8, 0, 4, 9); a.li(9, scene.ROWS); a.r(0x21, 8, 8, 9); a.lw(2, 8, scene.R['model_id'])
    a.label('done'); a.jr()
    data = a.finish(); assert ROLE_ID+len(data) <= GLOW_START, len(data); return data


def repair_grp_code():
    """a0 pool -> v0 = 1 after re-marking live models' texture groups in pool+439156 if any group in 0..14 is free, else 0. Leaf."""
    import fresh_team_combat as core
    a = Assembler(REPAIR_GRP)
    a.li(8, 439156); a.r(0x21, 8, 4, 8); a.lw(9, 8)
    a.li(10, core.MODELS); a.addiu(11, 10, 48)
    a.label('gscan')
    a.lw(12, 10)
    full.pointer(a, 12, 0x1670, 'gnext', temp=13, test=14)
    a.lw(13, 12, 4); a.addiu(14, 0, 1); a.branch(5, 13, 14, 'gnext')
    a.lw(13, 12, 64)
    full.pointer(a, 13, 64, 'gnext', temp=14, test=15)
    a.lw(13, 13, 40); a.i(11, 14, 13, 15); a.branch(4, 14, 0, 'gnext')
    a.addiu(14, 0, 1); a.r(4, 14, 13, 14); a.r(0x25, 9, 9, 14)
    a.label('gnext')
    a.addiu(10, 10, 4); a.branch(5, 10, 11, 'gscan')
    a.sw(9, 8); a.i(12, 9, 9, 0x7FFF); a.li(10, 0x7FFF); a.r(0x2A, 2, 9, 10)
    a.jr()
    data = a.finish(); assert REPAIR_GRP+len(data) <= ROLE_ID, len(data); return data


def _emit_alloc_zero(a, size_reg_or_imm, align, out_reg, fail_lbl):
    """Allocate `size` bytes (align, HEAP_1) and zero them -> out_reg. Clobbers a0..a3, v0, t0..t7."""
    if isinstance(size_reg_or_imm, str):
        a.lw(4, 16, E['scratch'] + 16)
    else:
        a.li(4, size_reg_or_imm)
    a.li(5, align); a.move(6, 0); a.li(7, 1); a.call(A(0x2554D8))
    a.branch(4, 2, 0, fail_lbl); a.move(out_reg, 2)
    a.move(4, out_reg); a.move(5, 0)
    if isinstance(size_reg_or_imm, str):
        a.lw(6, 16, E['scratch'] + 16)
    else:
        a.li(6, size_reg_or_imm)
    a.call(A(0x2A9ACC))


def fus_enter_code():
    """No args (STATE.plan ready): clear fusion state and queue non-spinning HEAP_1 load for plan.fusion."""
    a = Assembler(FUS_ENTER); tag.save(a); a.li(16, STATE)
    for k in ('fus_rec', 'fus_obj', 'fus_on', 'fus_aura'): a.sw(0, 16, E[k])
    a.addiu(8, 0, -1); a.sw(8, 16, E['fus_slot']); a.sw(8, 16, E['fus_id'])
    a.lw(18, 16, E['plan']); full.pointer(a, 18, compiled.PLAN_SIZE, 'done')
    a.lw(19, 18, P['fusion']); a.branch(4, 19, 0, 'done'); full.pointer(a, 19, 20, 'done')
    a.sw(19, 16, E['fus_rec'])
    a.li(8, A(0x2FEC44)); a.lw(20, 8); full.pointer(a, 20, 0x6B740, 'fail')
    a.li(8, 69128); a.r(0x21, 8, 20, 8); a.lw(8, 8); a.branch(6, 8, 0, 'fail')
    a.move(4, 20); a.call(REPAIR_GRP); a.branch(4, 2, 0, 'fail')
    a.li(8, A(0x31E77C)); lhu(a, 8, 8, 0); a.branch(5, 8, 0, 'fail')
    a.li(8, A(0x31E768)); a.lw(9, 8, 0); a.branch(4, 9, 0, 'fail')
    a.lw(9, 8, 8); a.branch(4, 9, 0, 'fail')
    a.li(17, 439276); a.r(0x21, 17, 20, 17); a.li(9, 12)
    a.label('res_scan'); a.lw(10, 17, 48); a.i(12, 10, 10, 1); a.branch(4, 10, 0, 'res_ok')
    a.addiu(17, 17, 56); a.addiu(9, 9, -1); a.branch(5, 9, 0, 'res_scan'); a.jump('fail')
    a.label('res_ok')
    for off in (0, 16, 32):
        a.lw(8, 17, off); a.branch(5, 8, 0, 'fail')
    a.lw(4, 19, 0); a.call(A(0x2654D8)); a.branch(4, 2, 0, 'fail'); a.move(18, 2)
    a.move(4, 18); a.call(A(0x26B5E8)); a.move(21, 2)
    a.move(4, 18); a.call(A(0x26AA40))
    a.branch(6, 21, 0, 'fail'); a.i(11, 8, 21, 4097); a.branch(4, 8, 0, 'fail')
    a.r(0, 22, 0, 21, 11)
    # p70 list (pool + 397776)
    a.li(8, 397776); a.r(0x21, 18, 20, 8); a.lw(9, 18, 8); a.branch(5, 9, 0, 'p70_ok')
    _emit_alloc_zero(a, 0x70, 64, 23, 'fail')
    a.move(4, 18); a.move(5, 23); a.call(A(0x255CF0)); a.label('p70_ok')
    # p3 shader list (pool + 439072): node(0x2040) -> +8240: hdr(192) -> (+0: pkt0 0x6E10, +4: pkt1 0x6E10)
    a.li(8, 439072); a.r(0x21, 18, 20, 8); a.lw(9, 18, 8); a.branch(5, 9, 0, 'p3_ok')
    _emit_alloc_zero(a, 0x2040, 64, 23, 'fail'); a.sw(23, 16, E['scratch'] + 0)
    _emit_alloc_zero(a, 192, 32, 30, 'fail')
    for idx in (0, 1):
        _emit_alloc_zero(a, 0x6E10, 64, 23, 'fail'); a.sw(23, 30, 4 * idx)
    a.lw(8, 16, E['scratch'] + 0); a.sw(30, 8, 8240)
    a.move(4, 18); a.move(5, 8); a.call(A(0x255CF0)); a.label('p3_ok')
    # pe0 draw nodes (pool + 397312): ensure >= 96 nodes in one contiguous HEAP_1 block
    a.li(8, 397312); a.r(0x21, 18, 20, 8); a.lw(9, 18, 8); a.i(11, 10, 9, 96); a.branch(4, 10, 0, 'pe0_ok')
    _emit_alloc_zero(a, 96 * 0xE0, 64, 23, 'fail')
    a.li(30, 96)
    a.label('pe0_loop')
    a.move(4, 18); a.move(5, 23); a.call(A(0x255CF0))
    a.addiu(23, 23, 0xE0); a.addiu(30, 30, -1); a.branch(5, 30, 0, 'pe0_loop'); a.label('pe0_ok')
    # HEAP_1 mesh buffer -> pop free job -> BtlRes_AllocSlot -> populate & submit to PENDING_JOBS
    a.move(4, 22); a.li(5, 64); a.move(6, 0); a.li(7, 1); a.call(A(0x2554D8))
    a.branch(4, 2, 0, 'fail'); a.move(23, 2)
    a.li(4, A(0x31E768)); a.call(A(0x255BD8)); a.branch(4, 2, 0, 'free_buf'); a.move(18, 2)
    a.call(A(0x24B238)); a.branch(5, 2, 17, 'ret_job')
    a.lw(8, 19, 0)
    a.sw(23, 17, 0); a.sw(22, 17, 4); a.sw(8, 17, 8); a.sw(0, 17, 12)
    a.sw(0, 17, 16); a.sw(0, 17, 20); a.addiu(9, 0, -1); a.sw(9, 17, 24); a.sw(0, 17, 28)
    a.sw(0, 17, 32); a.sw(0, 17, 36); a.sw(9, 17, 40); a.sw(0, 17, 44)
    a.li(9, 3); a.sw(9, 17, 48); a.lw(9, 17, 52); a.sw(9, 16, E['fus_slot'])
    a.sw(0, 18, 8); a.sw(8, 18, 12); a.sw(21, 18, 16); a.sw(23, 18, 20)
    a.li(4, A(0x31E774)); a.move(5, 18); a.call(A(0x255978)); a.jump('done')
    a.label('ret_job'); a.li(4, A(0x31E768)); a.move(5, 18); a.call(A(0x255978))
    a.label('free_buf'); a.move(4, 23); a.call(A(0x255508))
    a.label('fail'); a.sw(0, 16, E['fus_rec'])
    a.label('done'); tag.restore(a); a.jr()
    data = a.finish(); assert FUS_ENTER+len(data) <= HANDPOINT, len(data); return data


def fus_step_code():
    """No args (once per tick in POSE for role 0): finish BtlObj creation and toggle fusion at [t0, t1)."""
    import tag_rush_scene as scene
    a = Assembler(FUS_STEP); tag.save(a); a.li(16, STATE); a.li(17, scene.STATE)
    a.lw(18, 16, E['fus_rec']); a.branch(4, 18, 0, 'done'); full.pointer(a, 18, 20, 'done')
    a.lw(8, 16, E['fus_id']); a.r(0x2A, 9, 8, 0); a.branch(4, 9, 0, 'window')
    a.lw(8, 16, E['fus_slot']); a.branch(1, 8, 0, 'done')
    a.li(8, A(0x31E760)); a.lw(9, 8, 0); a.branch(5, 9, 0, 'poll_io')
    a.li(8, A(0x31E77C)); lhu(a, 9, 8, 0); a.branch(4, 9, 0, 'load_chk')
    a.label('poll_io')
    a.call(A(0x265298))
    a.li(8, A(0x31E760)); a.lw(9, 8, 0); a.branch(5, 9, 0, 'done')
    a.li(8, A(0x31E77C)); lhu(a, 9, 8, 0); a.branch(5, 9, 0, 'done')
    a.label('load_chk')
    a.lw(4, 16, E['fus_slot']); a.call(A(0x24B910)); a.move(19, 2); full.pointer(a, 19, 56, 'done')
    a.lw(10, 19, 0); full.pointer(a, 10, 16, 'done')
    a.li(8, A(0x2FEC44)); a.lw(20, 8); full.pointer(a, 20, 0x6B740, 'create_fail')
    a.li(8, 69128); a.r(0x21, 8, 20, 8); a.lw(8, 8); a.branch(6, 8, 0, 'create_fail')
    a.move(4, 20); a.call(REPAIR_GRP); a.branch(4, 2, 0, 'create_fail')
    a.li(4, 2); a.move(5, 19); a.move(6, 0); a.call(A(0x249AB8))
    a.branch(1, 2, 0, 'create_fail'); a.move(21, 2)
    a.move(4, 21); a.call(A(0x2499B0)); a.move(22, 2); full.pointer(a, 22, 0x1670, 'destroy_fail')
    a.lw(8, 22, 5728); a.branch(5, 8, 0, 'has_work')
    a.li(4, FUSION_SCRATCH); a.move(5, 0); a.li(6, 0x1A0C0); a.call(A(0x2A9ACC))
    a.li(8, FUSION_SCRATCH); a.sw(8, 22, 5728)
    a.label('has_work')
    a.lw(10, 18, 16); full.pointer(a, 10, 0x920, 'skip_donor')
    for off in (24, 2332):
        a.lw(8, 22, off); a.branch(5, 8, 0, f'has_p{off}')
        a.lw(8, 10, off); a.sw(8, 22, off)
        a.label(f'has_p{off}')
    a.label('skip_donor')
    a.lw(8, 18, 4); a.sw(8, 22, 12)
    a.li(8, 0x3F800000); a.sw(8, 22, 2592)
    a.li(8, 1); a.sw(8, 22, 3184); a.sw(0, 22, 8)
    a.sw(21, 16, E['fus_id']); a.sw(22, 16, E['fus_obj']); a.jump('window')
    a.label('destroy_fail'); a.move(4, 21); a.call(A(0x249B58))
    a.label('create_fail'); a.lw(4, 16, E['fus_slot']); a.branch(1, 4, 0, 'clr_slot'); a.call(A(0x24B8A0))
    a.label('clr_slot'); a.addiu(8, 0, -1); a.sw(8, 16, E['fus_slot']); a.sw(0, 16, E['fus_rec']); a.jump('done')
    a.label('window')
    a.lw(21, 16, E['fus_id']); a.r(0x2A, 8, 21, 0); a.branch(5, 8, 0, 'done')
    a.lw(22, 16, E['fus_obj']); full.pointer(a, 22, 0x1670, 'done')
    a.lw(8, 17, scene.S['ticks']); a.lw(9, 18, 8); a.lw(10, 18, 12); a.move(19, 0)
    a.r(0x2B, 11, 8, 9); a.branch(5, 11, 0, 'chk_want')
    a.r(0x2B, 11, 8, 10); a.branch(4, 11, 0, 'chk_want')
    a.li(19, 1)
    a.label('chk_want'); a.lw(8, 16, E['fus_on']); a.branch(4, 8, 19, 'done')
    a.branch(4, 19, 0, 'exit_fus')
    a.li(8, VERBS+4*VERB_NAMES.index('vanish_out')); a.lw(25, 8); a.branch(4, 25, 0, 'vout_skip')
    for role in (0, 1):
        a.li(8, scene.ROWS+role*scene.STRIDE); a.lw(4, 8, scene.R['actor'])
        a.li(5, 3); a.move(6, 0); a.move(7, 0); a.r(9, 31, 25); a.emit(0)
    a.label('vout_skip')
    a.li(8, VERBS+4*VERB_NAMES.index('aura_off')); a.lw(25, 8); a.branch(4, 25, 0, 'aoff_skip')
    for role in (0, 1):
        a.li(8, scene.ROWS+role*scene.STRIDE); a.lw(4, 8, scene.R['actor'])
        a.li(5, 1); a.move(6, 0); a.move(7, 0); a.r(9, 31, 25); a.emit(0)
    a.label('aoff_skip')
    a.li(8, 1); a.sw(8, 22, 8); a.sw(8, 16, E['fus_on'])
    a.li(9, NONE); a.sw(9, 16, E['role']+T['kind'])
    a.sw(0, 22, 3204); a.sw(0, 22, 3208); a.jump('done')
    a.label('exit_fus')
    a.sw(0, 22, 8); a.sw(0, 16, E['fus_on'])
    a.lw(8, 16, E['fus_aura']); a.branch(4, 8, 0, 'aura_clr')
    a.lw(8, 28, -22640); a.branch(4, 8, 0, 'aura_clr')
    a.move(4, 21); a.li(5, 7); a.call(A(0x165418))
    a.label('aura_clr'); a.sw(0, 16, E['fus_aura'])
    a.move(4, 22); a.move(5, 0); a.move(6, 0); a.call(A(0x24F5D8))
    a.li(8, VERBS+4*VERB_NAMES.index('vanish_in')); a.lw(25, 8); a.branch(4, 25, 0, 'vin_skip')
    for role in (0, 1):
        a.li(8, scene.ROWS+role*scene.STRIDE); a.lw(4, 8, scene.R['actor'])
        a.li(5, 1); a.move(6, 0); a.move(7, 0); a.r(9, 31, 25); a.emit(0)
    a.label('vin_skip'); a.li(9, NONE)
    for role in (0, 1):
        a.sw(9, 16, E['role']+(role << ROLE_SHIFT)+T['kind'])
        a.li(8, scene.ROWS+role*scene.STRIDE); a.lw(10, 8, scene.R['model']); full.pointer(a, 10, 0x1700, f'rst_m{role}')
        a.sw(0, 10, 3204); a.sw(0, 10, 3208); a.label(f'rst_m{role}')
    a.label('done')
    # While the fusion is on, both hidden kids (rows 0 and 1) keep the fusion's bone points (as on native, where the
    # root follows the fusion): their models are not posed while hidden, so effects bound to their own nodes (a real
    # beam's muzzle burst, tag_fx_verbs fused_fx_code; the beam's owner is the hidden lead or the hidden partner)
    # drew where they were hidden. Bone 52 stays BEAMGEO's muzzle point.
    a.lw(8, 16, E['fus_on']); a.branch(4, 8, 0, 'follow_done')
    a.lw(12, 16, E['fus_obj']); full.pointer(a, 12, 0x1670, 'follow_done', temp=8, test=9)
    a.move(15, 0)
    a.label('follow_row')
    a.li(8, scene.ROWS); a.r(0x21, 8, 8, 15); a.lw(13, 8, scene.R['model'])
    full.pointer(a, 13, 0x1700, 'follow_row_next', temp=8, test=9)
    a.branch(4, 12, 13, 'follow_row_next'); a.move(14, 0)
    a.label('follow')
    a.addiu(8, 0, 4*MUZZLE_BONE); a.branch(4, 14, 8, 'follow_next')
    a.r(0x21, 8, 12, 14); a.lw(10, 8, 3436); a.branch(4, 10, 0, 'follow_next')
    a.r(0x21, 8, 13, 14); a.lw(11, 8, 3436); a.branch(4, 11, 0, 'follow_next')
    for off in (64, 68, 72): a.lw(8, 10, off); a.sw(8, 11, off)
    a.label('follow_next'); a.addiu(14, 14, 4); a.addiu(8, 0, 4*60); a.branch(5, 14, 8, 'follow')
    a.label('follow_row_next'); a.addiu(15, 15, scene.STRIDE); a.addiu(8, 0, 2*scene.STRIDE)
    a.branch(5, 15, 8, 'follow_row')
    a.label('follow_done')
    tag.restore(a); a.jr()
    data = a.finish(); assert FUS_STEP+len(data) <= CODE2_END, len(data); return data


def fus_stop_code():
    """No args: destroy fusion BtlObj, free resource slot if IO idle, and clear fusion state."""
    a = Assembler(FUS_STOP); tag.save(a); a.li(16, STATE)
    a.lw(8, 16, E['fus_id']); a.r(0x2A, 9, 8, 0); a.branch(5, 9, 0, 'free_slot')
    a.move(21, 8)
    a.lw(8, 16, E['fus_aura']); a.branch(4, 8, 0, 'destroy')
    a.lw(8, 28, -22640); a.branch(4, 8, 0, 'destroy')
    a.move(4, 21); a.li(5, 7); a.call(A(0x165418))
    a.label('destroy'); a.move(4, 21); a.call(A(0x249B58))
    a.label('free_slot'); a.lw(4, 16, E['fus_slot']); a.r(0x2A, 8, 4, 0); a.branch(5, 8, 0, 'clr')
    a.li(8, A(0x31E760)); a.lw(9, 8, 0); a.branch(5, 9, 0, 'clr')
    a.li(8, A(0x31E77C)); lhu(a, 9, 8, 0); a.branch(5, 9, 0, 'clr')
    a.call(A(0x24B8A0))
    a.label('clr')
    for k in ('fus_rec', 'fus_obj', 'fus_on', 'fus_aura'): a.sw(0, 16, E[k])
    a.addiu(8, 0, -1); a.sw(8, 16, E['fus_slot']); a.sw(8, 16, E['fus_id'])
    tag.restore(a); a.jr()
    data = a.finish(); assert FUS_STOP+len(data) <= ANCHORCLEAR, len(data); return data


def fus_fx_code():
    """a0 fx_index, a1 b, a2 c -> v0 = 1 handled on fusion object, 0 fall through to VERBS."""
    import tag_fx_verbs as fx
    import tag_rush_audio as audio
    VEC = 0x300
    a = Assembler(FUS_FX); tag.save(a); a.move(20, 4); a.move(21, 5); a.move(22, 6); a.li(16, STATE)
    a.lw(23, 16, E['fus_id']); a.r(0x2A, 8, 23, 0); a.branch(5, 8, 0, 'no')
    a.lw(24, 16, E['fus_obj']); full.pointer(a, 24, 0x1670, 'no')
    for name in ('aura_on', 'aura_off', 'vanish_out', 'vanish_in', 'dash_on', 'dash_off', 'trail'):
        a.li(8, plan_format.FX_VERBS.index(name)); a.branch(4, 20, 8, name)
    a.jump('no')
    a.label('aura_on')
    a.lw(8, 28, -22640); a.branch(4, 8, 0, 'yes')
    a.move(4, 23); a.move(5, 0); a.call(A(0x165418))
    a.branch(5, 21, 0, 'lvl'); a.li(21, 0x3F800000)
    a.label('lvl'); a.move(4, 23); fp.mtc1(a, 21, 12); a.call(A(0x165180))
    a.i(12, 8, 22, 2); a.branch(4, 8, 0, 'f1'); a.li(5, 4); a.jump('fcmd')
    a.label('f1'); a.i(12, 8, 22, 1); a.branch(4, 8, 0, 'f4'); a.li(5, 2); a.jump('fcmd')
    a.label('f4'); a.i(12, 8, 22, 4); a.branch(4, 8, 0, 'aset'); a.li(5, 3)
    a.label('fcmd'); a.move(4, 23); a.call(A(0x165418))
    a.label('aset'); a.li(8, 1); a.sw(8, 16, E['fus_aura']); a.jump('yes')
    a.label('aura_off')
    a.lw(8, 28, -22640); a.branch(4, 8, 0, 'aclr')
    a.i(12, 8, 21, 1); a.li(5, 1); a.branch(4, 8, 0, 'acmd'); a.li(5, 7)
    a.label('acmd'); a.move(4, 23); a.call(A(0x165418))
    a.label('aclr'); a.sw(0, 16, E['fus_aura']); a.jump('yes')
    a.label('vanish_out')
    a.sw(0, 24, 8)
    a.i(12, 8, 21, 1); a.branch(5, 8, 0, 'vo_snd')
    a.lw(8, 28, -20672); a.branch(4, 8, 0, 'vo_snd')
    a.move(4, 23); a.move(5, 0); a.call(A(0x180A00))
    a.label('vo_snd'); a.i(12, 8, 21, 2); a.branch(5, 8, 0, 'yes')
    a.label('van_snd'); a.move(4, 23); a.li(5, 3); a.addiu(6, 29, VEC); a.call(A(0x2058E0))
    a.addiu(4, 29, VEC); a.move(5, 0); a.li(6, fx.VANISH_SOUND); const(a, 12, 200.); const(a, 13, 1500.); a.call(audio.SOUND)
    a.jump('yes')
    a.label('vanish_in')
    a.li(8, 1); a.sw(8, 24, 8)
    a.i(12, 8, 21, 1); a.branch(5, 8, 0, 'vi_snd')
    a.lw(8, 28, -20672); a.branch(4, 8, 0, 'vi_snd')
    a.move(4, 23); a.li(5, 1); a.call(A(0x180A00))
    a.label('vi_snd'); a.i(12, 8, 21, 2); a.branch(5, 8, 0, 'van_snd'); a.jump('yes')
    a.label('dash_on'); a.move(4, 24); a.li(5, 6); a.li(6, 1); a.call(A(0x2500E8)); a.jump('yes')
    a.label('dash_off'); a.move(4, 24); a.li(5, 6); a.move(6, 0); a.call(A(0x2500E8)); a.jump('yes')
    a.label('trail')
    if fx.BODY_TRAILS is not None: a.move(4, 23); a.call(fx.BODY_TRAILS)
    a.label('yes'); a.li(2, 1); a.jump('done')
    a.label('no'); a.move(2, 0)
    a.label('done'); tag.restore(a); a.jr()
    data = a.finish(); assert FUS_FX+len(data) <= ROWSTOP, len(data); return data


def pieces():
    out = [(CHECK, check_code()), (ENTER, enter_code()), (CLOCK, clock_code()), (POSE, pose_code()), (FRONT, front_code()),
           (GROUNDCLAMP, groundclamp_code()), (CLAMP_TABLE, clamp_table()), (ROOT, root_code()), (SEPARATE, separate_code()), (CAMERA, camera_code()), (CUES, cues_code()),
           (FIT, fit_code()), (PLACEAT, place_at_code()), (FITSOLVE, fit_solve_code()),
           (BODY_TABLE, body_table()), (NOISE, noise_table()),
           (VERBS, verb_table()), (SPOT, spot_code()), (BEAMGEO, beam_geometry_code()), (SELECT, select_code()),
           (PAIRS, pair_table()), (FACE_TABLE, compiled.face_table()), (STOP, stop_code()),
           (STATE, bytes(STATE_SIZE)), (HEAD, head_code())]
    for (p, b), (q, _) in zip(out, out[1:]): assert p+len(b) <= q, (hex(p), len(b), hex(q))
    assert out[-1][0]+len(out[-1][1]) <= CODE_END <= DATA
    big = bigball.bigball_code(BIGBALL, BIGFX, BIGDATA)
    second = [(BALLS_STEP, balls_step_code()), (ROLE_MDL, role_mdl_code()), (REPAIR_GRP, repair_grp_code()),
              (ROLE_ID, role_id_code()),
              (GLOW_START, glow_start_code()), (SPHERE_START, sphere_start_code()),
              (BALLS_DRAW, balls_draw_code()), (BIGBALL, big[0]),
              (BALL_TABLE, ball_table()), (FUS_FX, fus_fx_code()), (ROWSTOP, rowstop_code()), (CAMCLEAR, camclear_code()),
              (FUS_STOP, fus_stop_code()), (ANCHORCLEAR, anchorclear_code()), (FUS_ENTER, fus_enter_code()), (HANDPOINT, handpoint_code()), (MUZZLEBONE, muzzlebone_code()), (GRIPSTEP, gripstep_code()),
              (ATTACH_STEP, attach_step_code()), (DRAW_BALL, draw_ball_code()), (BIGFX, big[1]),
              (BLASTCUE, blastcue_code()), (BIGDATA, big[2])]
    second += nelson_attach.pieces()
    second.append((LIMBS_APPLY, limbs_apply_code()))
    second.append((FUS_STEP, fus_step_code()))
    for (p, b), (q, _) in zip(second, second[1:]): assert p+len(b) <= q, (hex(p), len(b), hex(q))
    assert second[-1][0]+len(second[-1][1]) <= CODE2_END <= DATA2
    return out+second
