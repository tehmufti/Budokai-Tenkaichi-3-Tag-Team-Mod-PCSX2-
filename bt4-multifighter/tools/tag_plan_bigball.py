"""Big glowing balls of a plan (the Spirit Bomb, a large thrown energy ball), drawn by the plan player's HUD pass.

A plan sphere whose largest radius is BIG_FROM or more is drawn here instead of by the small-ball drawer
(tag_plan_engine.draw_ball_code). Its screen size comes from the view's world2screen matrix (the sphere's world radius
across the view direction at the centre's depth), so it keeps its world size in every shot and never shrinks when an
axis point leaves the screen. The look is built from layers (one GS strip each, a table row per layer): a wide
additive glow, an opaque body with a radial gradient (the core colour in the centre to the ball's colour at the edge,
no dark rim), moving additive wisps (a twisted ring whose strength follows the angle and time), a bright thin halo at
the limb and a soft core bloom. Then the effects of the style:

  bomb   (largest radius BOMB_FROM or more, the Spirit Bomb): while it is gathered (before the throw) thin light
         streaks rise from below into the ball, each with a bright dash running up it.
  plasma (a smaller big ball, a thrown energy ball): energy converging on it while it is gathered, crackling arcs
         round it, slow rotating flare needles, a trail behind it once thrown, and at the end of its keys an impact:
         the ball swells and fades into a white-blue flash with a shock ring (IMPACT ticks; the ball lives that much
         longer than its cue).

Sphere ball fields reused by big spheres (tag_plan_engine.BALL): size/bone/fire = world velocity per tick (balls
step), t0 = throw tick | start tick << 16, rim = the largest radius (float); the core word's bits 25 / 26 = big /
bomb (sphere start). Addresses come from tag_plan_engine (BIGBALL, BIGFX); this module holds no address literal.
"""
import math
import struct

BIG_BIT, BOMB_BIT = 1 << 25, 1 << 26
BIG_FROM, BOMB_FROM = 4.5, 20.
SEG = 64                                    # ring segments of a layer (a power of two: index & 63)
IMPACT_FRAMES, FADE_FRAMES = 12, 5          # plan frames at 30 per second
# layer row (12 words): flags, inner / outer radius (x R), inner colour, inner alpha, outer colour, outer alpha,
# wave k (angular frequency), wave speed (index steps per tick), twist (inner index offset), wave depth (float), 0.
ADD, GATHER, IMPACT = 1, 2, 4
ROW = 48
# palette: 0 the ball's colour .. 4 its core colour (quarter steps between)
COLOR, P1, P2, P3, CORE = range(5)
BOMB_LAYERS = (
    # wide soft glow that lights the sky round the bomb, a brighter glow just outside the limb
    (ADD, .80, 2.25, P2, 64, COLOR, 0, 0, 0, 0, 0.),
    (ADD, .90, 1.32, P3, 74, P1, 0, 0, 0, 0, 0.),
    # opaque body: near white in the centre to sky blue at the edge, a soft edge, no outline
    (0, 0., .26, CORE, 126, P3, 126, 0, 0, 0, 0.),
    (0, .26, .56, P3, 126, P2, 125, 0, 0, 0, 0.),
    (0, .56, .86, P2, 125, P1, 124, 0, 0, 0, 0.),
    (0, .86, .965, P1, 124, COLOR, 122, 0, 0, 0, 0.),
    (0, .965, 1.02, COLOR, 122, P1, 0, 0, 0, 0, 0.),
    # wispy cloud streaks moving over the surface (two twisted rings turning opposite ways)
    (ADD, .18, .96, CORE, 22, P3, 26, 5, 1, 9, 1.),
    (ADD, .40, .99, P3, 16, P2, 30, 3, -1, -7, .95),
    (ADD, .10, .70, CORE, 18, CORE, 0, 7, 2, 12, 1.),
    # bright thin halo at the limb
    (ADD, .93, 1.0, P2, 0, CORE, 96, 0, 0, 0, 0.),
    (ADD, 1.0, 1.06, CORE, 96, P2, 0, 0, 0, 0, 0.),
    # soft core bloom
    (ADD, 0., .45, CORE, 30, P3, 0, 0, 0, 0, 0.),
)
PLASMA_LAYERS = (
    (ADD, .75, 2.7, P2, 76, COLOR, 0, 0, 0, 0, 0.),
    (ADD, .90, 1.45, P3, 84, P1, 0, 0, 0, 0, 0.),
    # opaque body: blinding white core, electric blue edge
    (0, 0., .20, CORE, 128, CORE, 128, 0, 0, 0, 0.),
    (0, .20, .42, CORE, 128, P2, 127, 0, 0, 0, 0.),
    (0, .42, .74, P2, 127, P1, 126, 0, 0, 0, 0.),
    (0, .74, .96, P1, 126, COLOR, 124, 0, 0, 0, 0.),
    (0, .96, 1.04, COLOR, 124, COLOR, 0, 0, 0, 0, 0.),
    # plasma swirl
    (ADD, .25, 1.0, P3, 24, P2, 56, 4, 3, 12, 1.),
    (ADD, .45, 1.02, P2, 16, P1, 60, 7, -4, -10, 1.),
    (ADD, .90, 1.0, P2, 0, CORE, 84, 0, 0, 0, 0.),
    (ADD, 1.0, 1.09, CORE, 84, P2, 0, 0, 0, 0, 0.),
    (ADD, 0., .40, CORE, 96, CORE, 0, 0, 0, 0, 0.),
    # impact: a white-blue flash and a shock ring
    (ADD | IMPACT, 0., 1.5, CORE, 128, P2, 0, 0, 0, 0, 0.),
    (ADD | IMPACT, 1.05, 1.22, P2, 0, CORE, 120, 0, 0, 0, 0.),
    (ADD | IMPACT, 1.22, 1.42, CORE, 120, P1, 0, 0, 0, 0, 0.),
)
IMPACT_GROW, IMPACT_RING = 1.3, 3.2         # radius x (1 + g p) of the ball / of the impact layers
STREAKS, GATHERS, ARCS, ARC_STEPS, NEEDLES = 12, 10, 6, 4, 8
R_LIMIT, C_LIMIT = 40000., 300000.          # 12.4 screen units: radius and centre kept inside these
MIN_WIDTH = 18.                             # 12.4 units (about one pixel)


def ticks_of(frames, hz):
    return max(1, round(frames*hz/30.))


def layer_rows(rows):
    out = struct.pack('<I', len(rows))+bytes(12)
    for f, ri, ro, ci, ai, co, ao, k, sp, tw, d in rows:
        out += struct.pack('<I2f4I3if', f, ri, ro, ci, ai, co, ao, k, sp, tw, d)+bytes(4)
    return out


def trig_table():
    return b''.join(struct.pack('<2f', math.cos(2*math.pi*i/SEG), math.sin(2*math.pi*i/SEG)) for i in range(SEG))


def data():
    """BIGFX data: the trig table, then the two layer tables (offsets TRIG, BOMB, PLASMA)."""
    trig = trig_table(); bomb = layer_rows(BOMB_LAYERS); plasma = layer_rows(PLASMA_LAYERS)
    return trig+bomb+plasma, dict(trig=0, bomb=len(trig), plasma=len(trig)+len(bomb))


# Frame slots (above tag.save's area, below 0x400)
CX, CY, RX, RY, XMIN, XMAX, YMIN, YMAX = 0x2A0, 0x2A4, 0x2A8, 0x2AC, 0x2B0, 0x2B4, 0x2B8, 0x2BC
GA, TK, FL, TH, PP, IMP, RF, PW = 0x2C0, 0x2C4, 0x2C8, 0x2CC, 0x2D0, 0x2D4, 0x2D8, 0x2DC
PAL = 0x2E0                                 # 5 words
LRS, LAS, LROW = 0x2F8, 0x2FC, 0x300        # layer radius scale, alpha scale, row pointer
LAI, LAO, LRI, LRO = 0x304, 0x308, 0x30C, 0x310
SPX, SPY, SQX, SQY, SWP, SWQ = 0x340, 0x344, 0x348, 0x34C, 0x350, 0x354
TMP = 0x360                                 # 16 bytes of scratch (open, pv)
PATH, ANG = 0x320, 0x318                    # a streak's bottom and top; an arc's start angle
WORLD = 0x370                               # 16 bytes: a world point
RA_FX, RA_SEG, RA_IO = 0x3F4, 0x3F8, 0x3FC


def bigball_code(base, fx_base, data_base):
    """a0 ball (tag_plan_engine.BALL), a1 the view's rect (XMIN..YMAX, 12.4) -> the big ball drawn. The code is two
    blocks: the main routine at `base`, the effects and the data at `fx_base` (returns (main, fx))."""
    import tag_plan_engine as E
    import tag_rush_scene as scene
    import tag_team_rush as tag
    import fusion_partner_lifecycle as full
    import beam_struggle as fp
    from native_map import A, ACTOR_HZ
    from prototype import Assembler
    from tag_plan_engine import lf, sf, add, sub, mul, div, sqrt, mov, lt, bt, bf, itof
    B = E.BALL
    blob, offs = data()
    impact, fade = ticks_of(IMPACT_FRAMES, ACTOR_HZ), ticks_of(FADE_FRAMES, ACTOR_HZ)
    TRIG, BOMBT, PLASMAT = data_base+offs['trig'], data_base+offs['bomb'], data_base+offs['plasma']
    pool = []                                  # float constants after the tables, read off fp (= TRIG)

    def const(a, f, value, temp=8):
        bits = struct.unpack('<I', struct.pack('<f', value))[0]
        if bits not in pool: pool.append(bits)
        lf(a, f, 30, len(blob)+4*pool.index(bits))

    def ftoi(a, r, f, scratch=0):
        fp.fop(a, 0x24, scratch, f); fp.mfc1(a, r, scratch)

    def word64(a, lo, hi, off, ptr=21):
        a.li(8, lo & 0xFFFFFFFF); a.sw(8, ptr, off); a.li(8, hi & 0xFFFFFFFF); a.sw(8, ptr, off+4)

    # ------------------------------------------------------------------ main routine
    def main_code(L):
        a = Assembler(base); tag.save(a); a.move(18, 4)
        for k, slot in enumerate((XMIN, XMAX, YMIN, YMAX)): a.lw(8, 5, 4*k); a.sw(8, 29, slot)
        a.li(16, E.STATE); a.li(17, scene.STATE); a.li(30, TRIG)
        a.lw(8, 17, scene.S['ticks']); a.sw(8, 29, TK)
        # the maker's own Spirit Bomb plays this ball (tag_plan_realbomb): nothing drawn
        a.lw(8, 18, B['core']); a.li(9, 1 << 27); a.r(0x24, 9, 8, 9); a.branch(5, 9, 0, 'done')
        a.lw(8, 18, B['core']); a.r(2, 8, 0, 8, 25); a.i(12, 8, 8, 3); a.sw(8, 29, FL)
        lf(a, 0, 18, B['r']); const(a, 1, .05); lt(a, 1, 0); bf(a, 'done')
        lf(a, 0, 18, B['alpha']); const(a, 1, .02); lt(a, 1, 0); bf(a, 'done')
        const(a, 1, 128.); mul(a, 0, 0, 1); ftoi(a, 8, 0); a.sw(8, 29, GA)
        # the view's world2screen matrix
        a.lw(22, 28, -22176); full.pointer(a, 22, 0x300, 'done'); a.addiu(22, 22, 0x140)
        for k, off in ((0, 'x'), (4, 'y'), (8, 'z')): a.lw(8, 18, B[off]); a.sw(8, 29, WORLD+k)
        # plasma held at a hand: lifted onto it (0.85 r - 5.5 up, world -y), blended back to the path over the throw
        a.lw(8, 29, FL); a.i(12, 8, 8, 2); a.branch(4, 8, 0, 'no_lift')
        lf(a, 0, 18, B['r']); const(a, 1, .85); mul(a, 0, 0, 1); const(a, 1, 5.5); sub(a, 0, 0, 1)
        const(a, 1, 0.); lt(a, 0, 1); bt(a, 'no_lift')
        a.lw(8, 18, B['t0']); a.i(12, 8, 8, 0xFFFF); a.branch(4, 8, 0, 'lifted')
        a.lw(9, 29, TK); a.r(0x23, 9, 9, 8); a.r(0x2A, 10, 9, 0); a.branch(5, 10, 0, 'lifted')
        itof(a, 2, 9); const(a, 3, 1./fade); mul(a, 2, 2, 3); const(a, 3, 1.); sub(a, 2, 3, 2); lt(a, 2, 1); bt(a, 'no_lift')
        mul(a, 0, 0, 2)
        a.label('lifted'); lf(a, 1, 29, WORLD+4); sub(a, 1, 1, 0); sf(a, 1, 29, WORLD+4)
        a.label('no_lift')
        a.call(L['project']); a.branch(4, 2, 0, 'done')
        sf(a, 7, 29, CX); sf(a, 8, 29, CY); sf(a, 9, 29, PW)
        # lateral scale of the view: |row - (row.w) w / |w|^2| for the x and y rows
        lf(a, 10, 22, 12); lf(a, 11, 22, 28); lf(a, 12, 22, 44)
        mul(a, 13, 10, 10); mul(a, 14, 11, 11); add(a, 13, 13, 14); mul(a, 14, 12, 12); add(a, 13, 13, 14)   # bb
        const(a, 14, 1e-12); lt(a, 13, 14); bt(a, 'done')
        for col, slot in ((0, RX), (4, RY)):
            lf(a, 4, 22, col); lf(a, 5, 22, 16+col); lf(a, 6, 22, 32+col)
            mul(a, 15, 4, 10); mul(a, 16, 5, 11); add(a, 15, 15, 16); mul(a, 16, 6, 12); add(a, 15, 15, 16)    # ab
            mul(a, 16, 4, 4); mul(a, 17, 5, 5); add(a, 16, 16, 17); mul(a, 17, 6, 6); add(a, 16, 16, 17)      # aa
            mul(a, 15, 15, 15); div(a, 15, 15, 13); sub(a, 16, 16, 15)
            const(a, 17, 0.); lt(a, 16, 17); bf(a, f'lat{col}'); mov(a, 16, 17)
            a.label(f'lat{col}'); sqrt(a, 16, 16)
            lf(a, 17, 18, B['r']); mul(a, 16, 16, 17); const(a, 17, 16.); mul(a, 16, 16, 17); div(a, 16, 16, 9)
            const(a, 17, R_LIMIT); lt(a, 17, 16); bf(a, f'lim{col}'); mov(a, 16, 17)
            a.label(f'lim{col}'); sf(a, 16, 29, slot)
        # plasma: a slight pulse of the size
        a.lw(8, 29, FL); a.i(12, 8, 8, 2); a.branch(5, 8, 0, 'no_pulse')
        a.lw(8, 29, TK); a.r(0, 8, 0, 8, 3); a.addiu(8, 8, 0); a.i(12, 8, 8, SEG-1); a.r(0, 8, 0, 8, 3); a.r(0x21, 8, 8, 30)
        lf(a, 0, 8, 0); const(a, 1, .035); mul(a, 0, 0, 1); const(a, 1, 1.); add(a, 0, 0, 1)
        for slot in (RX, RY): lf(a, 1, 29, slot); mul(a, 1, 1, 0); sf(a, 1, 29, slot)
        a.label('no_pulse')
        # FX radius factor: the size the ball will reach (largest radius / radius in force), at most 6
        lf(a, 0, 18, B['rim']); lf(a, 1, 18, B['r']); div(a, 0, 0, 1); const(a, 1, 1.); lt(a, 0, 1); bf(a, 'rf_lo'); mov(a, 0, 1)
        a.label('rf_lo'); const(a, 1, 6.); lt(a, 1, 0); bf(a, 'rf_hi'); mov(a, 0, 1)
        a.label('rf_hi'); sf(a, 0, 29, RF)
        # thrown (tick of the throw has come), impact (a plasma ball past its cue's end)
        a.sw(0, 29, TH); a.lw(8, 18, B['t0']); a.i(12, 8, 8, 0xFFFF); a.branch(4, 8, 0, 'no_throw')
        a.lw(9, 29, TK); a.r(0x2A, 10, 9, 8); a.branch(5, 10, 0, 'no_throw'); a.li(8, 1); a.sw(8, 29, TH)
        a.label('no_throw')
        a.sw(0, 29, IMP); a.sw(0, 29, PP)
        a.lw(8, 29, FL); a.i(12, 8, 8, 2); a.branch(5, 8, 0, 'no_impact')
        a.lw(9, 18, B['src']); a.lw(9, 9, 0); a.lw(10, 29, TK); a.r(0x2A, 11, 10, 9); a.branch(5, 11, 0, 'no_impact')
        a.r(0x23, 10, 10, 9); itof(a, 0, 10); const(a, 1, 1./impact); mul(a, 0, 0, 1); const(a, 1, .999); lt(a, 0, 1); bt(a, 'pp_ok')
        mov(a, 0, 1)
        a.label('pp_ok'); sf(a, 0, 29, PP); a.li(8, 1); a.sw(8, 29, IMP)
        a.label('no_impact')
        # on the screen at all? (centre within C_LIMIT and the glow's box overlapping the rect)
        lf(a, 0, 29, RX); lf(a, 1, 29, RY); lt(a, 0, 1); bf(a, 'ext'); mov(a, 0, 1)
        a.label('ext'); const(a, 1, 2.7*(1.+IMPACT_RING)); mul(a, 0, 0, 1)
        for cslot, lo, hi in ((CX, XMIN, XMAX), (CY, YMIN, YMAX)):
            lf(a, 2, 29, cslot); const(a, 3, C_LIMIT); lt(a, 3, 2); bt(a, 'done'); const(a, 3, -C_LIMIT); lt(a, 2, 3); bt(a, 'done')
            add(a, 3, 2, 0); a.lw(8, 29, lo); itof(a, 4, 8); lt(a, 3, 4); bt(a, 'done')
            sub(a, 3, 2, 0); a.lw(8, 29, hi); itof(a, 4, 8); lt(a, 4, 3); bt(a, 'done')
        # palette: colour .. core in quarters
        a.lw(12, 18, B['color']); a.lw(13, 18, B['core']); a.li(14, 0)
        a.label('pal')
        a.move(15, 0)
        for sh in (0, 8, 16):
            a.r(2, 8, 0, 12, sh); a.i(12, 8, 8, 255); a.r(2, 9, 0, 13, sh); a.i(12, 9, 9, 255)
            a.li(10, 4); a.r(0x23, 10, 10, 14); fp.mult(a, 8, 10); fp.mflo(a, 8); fp.mult(a, 9, 14); fp.mflo(a, 9)
            a.r(0x21, 8, 8, 9); a.r(2, 8, 0, 8, 2); a.r(0, 8, 0, 8, sh); a.r(0x25, 15, 15, 8)
        a.r(0, 8, 0, 14, 2); a.r(0x21, 8, 8, 29); a.sw(15, 8, PAL); a.addiu(14, 14, 1); a.li(8, 5); a.branch(5, 14, 8, 'pal')
        # trail under the body (plasma, thrown, before the impact)
        a.lw(8, 29, FL); a.i(12, 8, 8, 2); a.branch(5, 8, 0, 'no_trail')
        a.lw(8, 29, TH); a.branch(4, 8, 0, 'no_trail'); a.lw(8, 29, IMP); a.branch(5, 8, 0, 'no_trail')
        a.call(L['trail'])
        a.label('no_trail')
        # layers
        a.li(19, PLASMAT); a.lw(8, 29, FL); a.i(12, 8, 8, 2); a.branch(4, 8, 0, 'tab'); a.li(19, BOMBT)
        a.label('tab'); a.lw(23, 19, 0); a.addiu(19, 19, 16)
        a.label('layer'); a.branch(4, 23, 0, 'layers_done')
        a.lw(9, 19, 0)
        a.lw(10, 29, TH); a.lw(11, 29, IMP); a.r(0x25, 10, 10, 11)
        a.i(12, 8, 9, GATHER); a.branch(4, 8, 0, 'lg'); a.branch(5, 10, 0, 'next_layer')
        a.label('lg'); a.i(12, 8, 9, IMPACT); a.branch(4, 8, 0, 'li'); a.branch(4, 11, 0, 'next_layer')
        a.label('li')
        # radius / alpha scale of this layer
        const(a, 0, 1.); sf(a, 0, 29, LRS); sf(a, 0, 29, LAS); a.branch(4, 11, 0, 'scaled')
        lf(a, 1, 29, PP); const(a, 2, 1.); sub(a, 3, 2, 1)                     # 1 - p
        a.i(12, 8, 9, IMPACT); a.branch(4, 8, 0, 'grow_body')
        const(a, 4, IMPACT_RING); mul(a, 4, 4, 1); add(a, 4, 4, 2); sf(a, 4, 29, LRS); sf(a, 3, 29, LAS); a.jump('scaled')
        a.label('grow_body'); const(a, 4, IMPACT_GROW); mul(a, 4, 4, 1); add(a, 4, 4, 2); sf(a, 4, 29, LRS)
        mul(a, 3, 3, 3); sf(a, 3, 29, LAS)
        a.label('scaled')
        for woff, slot in ((16, LAI), (24, LAO)):
            a.lw(8, 19, woff); itof(a, 0, 8); lf(a, 1, 29, LAS); mul(a, 0, 0, 1); sf(a, 0, 29, slot)
        for woff, slot in ((4, LRI), (8, LRO)):
            lf(a, 0, 19, woff); lf(a, 1, 29, LRS); mul(a, 0, 0, 1); sf(a, 0, 29, slot)
        a.li(4, 0x4C); a.li(5, 2*(SEG+1)); a.li(6, 0x44); a.i(12, 8, 9, ADD); a.branch(4, 8, 0, 'blend'); a.li(6, 0x48)
        a.label('blend'); a.call(L['open'])
        a.move(20, 0)
        a.label('ring')
        for side, (cw, aslot, rslot) in enumerate(((12, LAI, LRI), (20, LAO, LRO))):
            # index: inner i + twist, outer i
            a.move(6, 20)
            if side == 0: a.lw(8, 19, 36); a.r(0x21, 6, 6, 8)
            # alpha with the wave: a (1 - d + d (.5 + .5 cos(k idx + speed ticks)))
            lf(a, 0, 29, aslot); lf(a, 2, 19, 40); const(a, 3, 0.); lt(a, 3, 2); bf(a, f'flat{side}')
            a.lw(8, 19, 28); fp.mult(a, 8, 6); fp.mflo(a, 8); a.lw(9, 19, 32); a.lw(10, 29, TK); fp.mult(a, 9, 10); fp.mflo(a, 9)
            a.r(0x21, 8, 8, 9); a.i(12, 8, 8, SEG-1); a.r(0, 8, 0, 8, 3); a.r(0x21, 8, 8, 30); lf(a, 1, 8, 0)
            const(a, 3, .5); mul(a, 1, 1, 3); add(a, 1, 1, 3); mul(a, 1, 1, 2); const(a, 3, 1.); sub(a, 3, 3, 2); add(a, 1, 1, 3)
            mul(a, 0, 0, 1)
            a.label(f'flat{side}'); ftoi(a, 5, 0)
            a.lw(8, 19, cw); a.r(0, 8, 0, 8, 2); a.r(0x21, 8, 8, 29); a.lw(4, 8, PAL)
            lf(a, 14, 29, rslot); a.call(L['rv'])
        a.addiu(20, 20, 1); a.li(8, SEG+1); a.branch(5, 20, 8, 'ring')
        a.call(L['close'])
        a.label('next_layer'); a.addiu(19, 19, ROW); a.addiu(23, 23, -1); a.jump('layer')
        a.label('layers_done')
        a.call(L['after'])
        a.lw(9, 16, E.E['diag']+4); a.addiu(9, 9, 1); a.sw(9, 16, E.E['diag']+4)
        a.label('done'); tag.restore(a); a.jr()
        return a.finish()

    # ------------------------------------------------------------------ effects (own frame-less entries)
    b = Assembler(fx_base)
    # The effect routines run on the main routine's frame and registers (s2 ball, s5 packet, s6 matrix, fp trig).
    # They save ra themselves.
    def enter(name):
        b.label(name); b.sw(31, 29, RA_FX)
    def leave():
        b.lw(31, 29, RA_FX); b.jr()
    F = 0
    # ---- trail: the ball's centre to where it was TRAIL ticks ago (world velocity)
    enter('trail')
    lf(b, 0, 18, B['size']); lf(b, 1, 18, B['bone']); lf(b, 2, 18, B['fire'])
    mul(b, 3, 0, 0); mul(b, 4, 1, 1); add(b, 3, 3, 4); mul(b, 4, 2, 2); add(b, 3, 3, 4); const(b, 4, .09); lt(b, 3, 4); bt(b, 'tr_out')
    const(b, 4, 6.)
    for k, (fr, off) in enumerate(((0, 'x'), (1, 'y'), (2, 'z'))):
        lf(b, 5, 18, B[off]); mul(b, 6, fr, 4); sub(b, 5, 5, 6); sf(b, 5, 29, F+WORLD+4*k)
    b.branch(1, 0, 17, 'project'); b.branch(4, 2, 0, 'tr_out')
    lf(b, 0, 29, F+CX); sub(b, 7, 7, 0); lf(b, 0, 29, F+CY); sub(b, 8, 8, 0); sf(b, 7, 29, F+SQX); sf(b, 8, 29, F+SQY)
    b.li(4, 0x4B); b.li(5, 12); b.li(6, 0x48); b.branch(1, 0, 17, 'open')
    for wp, wq, cp, ap, cq, aq in ((.95, .22, P1, 84, COLOR, 0), (.5, .08, CORE, 104, P3, 0)):
        const(b, 0, 0.); sf(b, 0, 29, F+SPX); sf(b, 0, 29, F+SPY)
        lf(b, 0, 29, F+RX); const(b, 1, wp); mul(b, 1, 1, 0); sf(b, 1, 29, F+SWP); const(b, 1, wq); mul(b, 1, 1, 0); sf(b, 1, 29, F+SWQ)
        b.lw(24, 29, F+PAL+4*cp); b.li(25, ap); b.lw(6, 29, F+PAL+4*cq); b.li(7, aq); b.branch(1, 0, 17, 'seg')
    b.branch(1, 0, 17, 'close')
    b.label('tr_out'); leave()
    # ---- after the layers: bomb streaks / plasma gather, arcs, needles
    enter('after')
    b.lw(8, 29, F+FL); b.i(12, 8, 8, 2); b.branch(4, 8, 0, 'plasma')
    b.lw(8, 29, F+TH); b.lw(9, 29, F+IMP); b.r(0x25, 8, 8, 9); b.branch(5, 8, 0, 'after_out')
    # bomb: streaks rising into the ball
    b.li(4, 0x4B); b.li(5, 12*STREAKS); b.li(6, 0x48); b.branch(1, 0, 17, 'open')
    b.move(23, 0)
    b.label('streak')
    b.li(8, 7); fp.mult(b, 23, 8); fp.mflo(b, 4); b.addiu(4, 4, 3); b.branch(1, 0, 17, 'rnd')
    const(b, 1, 2.); mul(b, 0, 0, 1); const(b, 1, 1.); sub(b, 0, 0, 1); const(b, 1, 2.5); mul(b, 20, 0, 1)        # f20 = x (R)
    lf(b, 1, 29, F+RX); lf(b, 2, 29, F+RY)
    const(b, 3, .55); mul(b, 3, 3, 20); mul(b, 3, 3, 1); sf(b, 3, 29, F+SQX)                                   # top
    const(b, 3, .64); mul(b, 3, 3, 2); sf(b, 3, 29, F+SQY)
    mul(b, 4, 20, 1); sf(b, 4, 29, F+SPX); const(b, 5, 5.); mul(b, 5, 5, 2); sf(b, 5, 29, F+SPY)            # bottom
    # keep the bottom on the screen: shorten along the line to the rect's lower edge
    b.lw(8, 29, F+YMAX); itof(b, 6, 8); lf(b, 7, 29, F+CY); sub(b, 6, 6, 7); sub(b, 6, 6, 3); sub(b, 7, 5, 3)
    const(b, 8, 1.); lt(b, 8, 7); bf(b, 'st_keep'); div(b, 6, 6, 7); lt(b, 6, 8); bf(b, 'st_keep')
    const(b, 8, .2); lt(b, 6, 8); bf(b, 'st_t'); mov(b, 6, 8)
    b.label('st_t'); lf(b, 7, 29, F+SQX); sub(b, 4, 4, 7); mul(b, 4, 4, 6); add(b, 4, 4, 7); sf(b, 4, 29, F+SPX)
    sub(b, 5, 5, 3); mul(b, 5, 5, 6); add(b, 5, 5, 3); sf(b, 5, 29, F+SPY)
    b.label('st_keep')
    for k, slot in enumerate((SPX, SPY, SQX, SQY)): lf(b, 0, 29, F+slot); sf(b, 0, 29, F+PATH+4*k)
    # the shaft (faint, flickering)
    b.lw(8, 29, F+TK); b.i(12, 9, 23, 3); b.addiu(9, 9, 3); fp.mult(b, 8, 9); fp.mflo(b, 8); b.li(9, 11); fp.mult(b, 23, 9); fp.mflo(b, 9)
    b.r(0x21, 8, 8, 9); b.i(12, 8, 8, SEG-1); b.r(0, 8, 0, 8, 3); b.r(0x21, 8, 8, 30); lf(b, 0, 8, 0)
    const(b, 1, .45); mul(b, 0, 0, 1); const(b, 1, .55); add(b, 0, 0, 1); const(b, 1, 44.); mul(b, 0, 0, 1); ftoi(b, 7, 0)
    lf(b, 0, 29, F+RX); const(b, 1, .1); mul(b, 1, 1, 0); sf(b, 1, 29, F+SWP); const(b, 1, .02); mul(b, 1, 1, 0); sf(b, 1, 29, F+SWQ)
    b.lw(24, 29, F+PAL+4*P3); b.li(25, 0); b.lw(6, 29, F+PAL+4*CORE); b.branch(1, 0, 17, 'seg')
    # the dash running up it
    b.lw(8, 29, F+TK); b.r(0, 8, 0, 8, 2); b.li(9, 21); fp.mult(b, 23, 9); fp.mflo(b, 9); b.r(0x21, 8, 8, 9); b.i(12, 8, 8, SEG-1)
    itof(b, 0, 8); const(b, 1, 1./SEG); mul(b, 20, 0, 1); const(b, 1, .2); add(b, 21, 20, 1); const(b, 1, 1.); lt(b, 21, 1); bt(b, 'st_u1')
    mov(b, 21, 1)
    b.label('st_u1')
    for u, slotx, sloty in ((20, SPX, SPY), (21, SQX, SQY)):
        for k, slot in ((0, slotx), (1, sloty)):
            lf(b, 0, 29, F+PATH+4*k); lf(b, 1, 29, F+PATH+8+4*k); sub(b, 1, 1, 0); mul(b, 1, 1, u); add(b, 1, 1, 0); sf(b, 1, 29, F+slot)
    lf(b, 0, 29, F+RX); const(b, 1, .034); mul(b, 1, 1, 0); sf(b, 1, 29, F+SWP); const(b, 1, .016); mul(b, 1, 1, 0); sf(b, 1, 29, F+SWQ)
    b.lw(24, 29, F+PAL+4*P3); b.li(25, 0); b.lw(6, 29, F+PAL+4*CORE); b.li(7, 118); b.branch(1, 0, 17, 'seg')
    b.addiu(23, 23, 1); b.li(8, STREAKS); b.branch(5, 23, 8, 'streak')
    b.branch(1, 0, 17, 'close'); b.jump('after_out')
    # plasma
    b.label('plasma')
    b.lw(8, 29, F+TH); b.lw(9, 29, F+IMP); b.r(0x25, 8, 8, 9); b.branch(5, 8, 0, 'arcs')
    # energy converging on the ball while it is gathered
    b.li(4, 0x4B); b.li(5, 6*GATHERS); b.li(6, 0x48); b.branch(1, 0, 17, 'open')
    b.move(23, 0)
    b.label('gather')
    b.li(8, 6); fp.mult(b, 23, 8); fp.mflo(b, 8); b.lw(9, 29, F+TK); b.r(0x21, 8, 8, 9); b.r(0x21, 8, 8, 9); b.i(12, 20, 8, SEG-1)   # angle
    b.lw(9, 29, F+TK); b.r(0, 9, 0, 9, 2); b.li(10, 19); fp.mult(b, 23, 10); fp.mflo(b, 10); b.r(0x21, 9, 9, 10); b.i(12, 9, 9, SEG-1)
    itof(b, 20, 9); const(b, 1, 1./SEG); mul(b, 20, 20, 1)                                   # u (0..1)
    lf(b, 21, 29, F+RF); const(b, 1, 1.); sub(b, 2, 1, 20); const(b, 3, 2.1); mul(b, 2, 2, 3); const(b, 3, 1.1); add(b, 2, 2, 3)
    mul(b, 2, 2, 21)                                                                        # outer radius (R)
    const(b, 3, .55); mul(b, 3, 3, 21); sub(b, 3, 2, 3)                                      # inner radius
    b.r(0, 8, 0, 20, 3); b.r(0x21, 8, 8, 30); lf(b, 4, 8, 0); lf(b, 5, 8, 4); lf(b, 6, 29, F+RX); lf(b, 7, 29, F+RY)
    mul(b, 8, 4, 6); mul(b, 9, 5, 7)
    mul(b, 10, 8, 2); sf(b, 10, 29, F+SPX); mul(b, 10, 9, 2); sf(b, 10, 29, F+SPY)
    mul(b, 10, 8, 3); sf(b, 10, 29, F+SQX); mul(b, 10, 9, 3); sf(b, 10, 29, F+SQY)
    mul(b, 10, 6, 21); const(b, 1, .05); mul(b, 1, 1, 10); sf(b, 1, 29, F+SWP); const(b, 1, .022); mul(b, 1, 1, 10); sf(b, 1, 29, F+SWQ)
    const(b, 1, 130.); mul(b, 1, 1, 20); ftoi(b, 7, 1)
    b.lw(24, 29, F+PAL+4*P3); b.li(25, 0); b.lw(6, 29, F+PAL+4*CORE); b.branch(1, 0, 17, 'seg')
    b.addiu(23, 23, 1); b.li(8, GATHERS); b.branch(5, 23, 8, 'gather')
    b.branch(1, 0, 17, 'close')
    # crackling arcs round the ball (new shapes every two ticks)
    b.label('arcs')
    b.li(4, 0x4B); b.li(5, 6*ARCS*ARC_STEPS); b.li(6, 0x48); b.branch(1, 0, 17, 'open')
    b.move(23, 0)
    b.label('arc')
    b.lw(8, 29, F+TK); b.r(2, 8, 0, 8, 1); b.li(9, 31); fp.mult(b, 8, 9); fp.mflo(b, 8); b.li(9, 97); fp.mult(b, 23, 9); fp.mflo(b, 9)
    b.r(0x21, 19, 8, 9)                                                                     # s3 seed
    b.move(4, 19); b.branch(1, 0, 17, 'rnd'); const(b, 1, float(SEG)); mul(b, 0, 0, 1); sf(b, 0, 29, F+ANG)   # start angle
    b.move(20, 0)                                                                           # s4 point k
    b.label('arc_step')
    # point k: angle a0 + 2.2 k + jitter, radius .93 + .13 k + jitter -> SQ (then a segment from the last point)
    b.li(10, 5); fp.mult(b, 20, 10); fp.mflo(b, 10); b.r(0x21, 4, 19, 10); b.addiu(4, 4, 1); b.branch(1, 0, 17, 'rnd')
    const(b, 1, .5); sub(b, 21, 0, 1)
    b.li(10, 5); fp.mult(b, 20, 10); fp.mflo(b, 10); b.r(0x21, 4, 19, 10); b.addiu(4, 4, 2); b.branch(1, 0, 17, 'rnd')
    const(b, 1, .5); sub(b, 22, 0, 1)
    itof(b, 1, 20); const(b, 2, 1.6); mul(b, 2, 2, 1); lf(b, 3, 29, F+ANG); add(b, 2, 2, 3); const(b, 3, 2.0); mul(b, 3, 3, 21); add(b, 2, 2, 3)
    ftoi(b, 8, 2); b.i(12, 8, 8, SEG-1); b.r(0, 8, 0, 8, 3); b.r(0x21, 8, 8, 30); lf(b, 4, 8, 0); lf(b, 5, 8, 4)
    const(b, 2, .045); mul(b, 2, 2, 1); const(b, 3, .97); add(b, 2, 2, 3); const(b, 3, .16); mul(b, 3, 3, 22); add(b, 2, 2, 3)
    lf(b, 3, 29, F+LRS); mul(b, 2, 2, 3)
    lf(b, 6, 29, F+RX); mul(b, 6, 6, 2); mul(b, 4, 4, 6); sf(b, 4, 29, F+SQX)
    lf(b, 6, 29, F+RY); mul(b, 6, 6, 2); mul(b, 5, 5, 6); sf(b, 5, 29, F+SQY)
    b.branch(4, 20, 0, 'arc_first')
    lf(b, 0, 29, F+RX); const(b, 1, .026); mul(b, 1, 1, 0); sf(b, 1, 29, F+SWP); const(b, 1, .018); mul(b, 1, 1, 0); sf(b, 1, 29, F+SWQ)
    # strength: 140 .. 40 along the arc, x (1 - p) in the impact
    b.li(8, 20); fp.mult(b, 20, 8); fp.mflo(b, 8); b.li(25, 140); b.r(0x23, 25, 25, 8); b.addiu(7, 25, -20)
    b.lw(8, 29, F+IMP); b.branch(4, 8, 0, 'arc_a')
    lf(b, 0, 29, F+PP); const(b, 1, 1.); sub(b, 0, 1, 0)
    itof(b, 1, 25); mul(b, 1, 1, 0); ftoi(b, 25, 1); itof(b, 1, 7); mul(b, 1, 1, 0); ftoi(b, 7, 1)
    b.label('arc_a')
    b.lw(24, 29, F+PAL+4*CORE); b.lw(6, 29, F+PAL+4*P3); b.branch(1, 0, 17, 'seg')
    b.label('arc_first'); lf(b, 0, 29, F+SQX); sf(b, 0, 29, F+SPX); lf(b, 0, 29, F+SQY); sf(b, 0, 29, F+SPY)
    b.addiu(20, 20, 1); b.li(8, ARC_STEPS+1); b.branch(5, 20, 8, 'arc_step')
    b.addiu(23, 23, 1); b.li(8, ARCS); b.branch(5, 23, 8, 'arc')
    b.branch(1, 0, 17, 'close')
    # slow rotating flare needles from the core
    b.li(4, 0x4B); b.li(5, 6*NEEDLES); b.li(6, 0x48); b.branch(1, 0, 17, 'open')
    b.move(23, 0)
    b.label('needle')
    b.r(0, 8, 0, 23, 3); b.lw(9, 29, F+TK); b.r(0x21, 8, 8, 9); b.i(12, 8, 8, SEG-1); b.r(0, 8, 0, 8, 3); b.r(0x21, 8, 8, 30)
    lf(b, 4, 8, 0); lf(b, 5, 8, 4)
    b.li(8, 5); fp.mult(b, 9, 8); fp.mflo(b, 8); b.li(9, 23); fp.mult(b, 23, 9); fp.mflo(b, 9); b.r(0x21, 8, 8, 9)
    b.i(12, 8, 8, SEG-1); b.r(0, 8, 0, 8, 3); b.r(0x21, 8, 8, 30); lf(b, 0, 8, 0)
    const(b, 1, .35); mul(b, 0, 0, 1); const(b, 1, 1.45); add(b, 0, 0, 1); lf(b, 1, 29, F+LRS); mul(b, 0, 0, 1)   # length (R)
    lf(b, 6, 29, F+RX); mul(b, 6, 6, 0); mul(b, 6, 6, 4); sf(b, 6, 29, F+SQX)
    lf(b, 6, 29, F+RY); mul(b, 6, 6, 0); mul(b, 6, 6, 5); sf(b, 6, 29, F+SQY)
    const(b, 0, 0.); sf(b, 0, 29, F+SPX); sf(b, 0, 29, F+SPY)
    lf(b, 0, 29, F+RX); const(b, 1, .07); mul(b, 1, 1, 0); sf(b, 1, 29, F+SWP); const(b, 1, 0.); sf(b, 1, 29, F+SWQ)
    b.li(25, 46); b.lw(8, 29, F+IMP); b.branch(4, 8, 0, 'nd_a')
    lf(b, 0, 29, F+PP); const(b, 1, 1.); sub(b, 0, 1, 0); const(b, 1, 96.); mul(b, 0, 0, 1); ftoi(b, 25, 0)
    b.label('nd_a')
    b.lw(24, 29, F+PAL+4*CORE); b.lw(6, 29, F+PAL+4*P2); b.li(7, 0); b.branch(1, 0, 17, 'seg')
    b.addiu(23, 23, 1); b.li(8, NEEDLES); b.branch(5, 23, 8, 'needle')
    b.branch(1, 0, 17, 'close')
    b.label('after_out'); leave()
    # local copies of the shared subroutines for the effects (they read the main frame F further up)
    shared_subroutines(b, A, fp, lf, sf, add, sub, mul, div, sqrt, mov, lt, bt, bf, itof, const, ftoi, word64)
    fx = b.finish(); main = main_code(dict(b.labels))
    return main, fx, blob+b''.join(struct.pack('<I', v) for v in pool)


def shared_subroutines(a, A, fp, lf, sf, add, sub, mul, div, sqrt, mov, lt, bt, bf, itof, const, ftoi, word64,
                       suffix='', frame=0):
    """pv, rv, open, close, seg, rnd, project (with `suffix` on every label; `frame` = offset of the main frame's
    slots from the stack pointer where these run). Registers: s2 ball, s5 packet, s6 matrix, fp trig table."""
    F, s = frame, suffix
    # project: WORLD -> f7, f8 = screen x, y (12.4 units, float), f9 = w; v0 = 0 when behind the eye
    a.label('project'+s)
    for k in range(3): lf(a, 4+k, 29, F+WORLD+4*k)
    for out, col in ((7, 0), (8, 4), (9, 12)):
        lf(a, out, 22, col); mul(a, out, out, 4)
        for row, fin in ((16, 5), (32, 6)): lf(a, 10, 22, row+col); mul(a, 10, 10, fin); add(a, out, out, 10)
        lf(a, 10, 22, 48+col); add(a, out, out, 10)
    a.move(2, 0); const(a, 10, 1.); lt(a, 9, 10); bt(a, 'proj_no'+s)
    const(a, 10, 16.); div(a, 10, 10, 9); mul(a, 7, 7, 10); mul(a, 8, 8, 10); a.li(2, 1)
    a.label('proj_no'+s); a.jr()
    # rnd: a0 seed -> f0 in [0, 1) (t0, t1)
    a.label('rnd'+s)
    a.li(9, 0x9E3779B1); fp.mult(a, 4, 9); fp.mflo(a, 8); a.r(2, 9, 0, 8, 15); a.r(0x26, 8, 8, 9)
    a.li(9, 0x85EBCA6B); fp.mult(a, 8, 9); fp.mflo(a, 8); a.r(2, 8, 0, 8, 13); a.i(12, 8, 8, 0xFFFF)
    itof(a, 0, 8); const(a, 1, 1./65536.); mul(a, 0, 0, 1); a.jr()
    # rv: a0 colour, a1 alpha, a2 index, f14 radius scale -> pv at that point of the ring
    a.label('rv'+s)
    a.i(12, 8, 6, SEG-1); a.r(0, 8, 0, 8, 3); a.r(0x21, 8, 8, 30); lf(a, 0, 8, 0); lf(a, 1, 8, 4)
    lf(a, 2, 29, F+RX); mul(a, 2, 2, 14); mul(a, 12, 0, 2); lf(a, 2, 29, F+RY); mul(a, 2, 2, 14); mul(a, 13, 1, 2)
    # pv: a0 colour, a1 alpha (x GA / 128), f12, f13 offset from the centre -> one vertex (t0..t3, f0)
    a.label('pv'+s)
    a.lw(8, 29, F+GA); fp.mult(a, 5, 8); fp.mflo(a, 9); a.r(3, 9, 0, 9, 7)
    a.branch(1, 9, 0, 'pv_neg'+s); a.i(11, 8, 9, 256); a.branch(5, 8, 0, 'pv_a'+s); a.li(9, 255); a.jump('pv_a'+s)
    a.label('pv_neg'+s); a.move(9, 0)
    a.label('pv_a'+s); a.r(0, 9, 0, 9, 24); a.li(8, 0xFFFFFF); a.r(0x24, 8, 4, 8); a.r(0x25, 8, 8, 9); a.sw(8, 21, 0)
    a.li(8, 0x3F800000); a.sw(8, 21, 4)
    for coord, (centre, off, lo, hi) in enumerate(((CX, 12, XMIN, XMAX), (CY, 13, YMIN, YMAX))):
        lf(a, 0, 29, F+centre); add(a, 0, 0, off); ftoi(a, 10, 0)
        a.lw(11, 29, F+lo); a.r(0x2A, 8, 10, 11); a.branch(4, 8, 0, f'pv_lo{coord}'+s); a.move(10, 11)
        a.label(f'pv_lo{coord}'+s); a.lw(11, 29, F+hi); a.r(0x2A, 8, 11, 10); a.branch(4, 8, 0, f'pv_hi{coord}'+s); a.move(10, 11)
        a.label(f'pv_hi{coord}'+s); a.i(12, 10, 10, 0xFFFF); a.sw(10, 29, F+TMP+8+4*coord)
    a.lw(8, 29, F+TMP+8); a.lw(9, 29, F+TMP+12); a.r(0, 9, 0, 9, 16); a.r(0x25, 8, 8, 9); a.sw(8, 21, 8); a.sw(0, 21, 12)
    a.addiu(21, 21, 16); a.jr()
    # open: a0 prim, a1 vertex count, a2 alpha mode -> s5 a packet with its header and one REGLIST tag (EOP)
    a.label('open'+s)
    a.sw(31, 29, F+RA_IO); a.sw(4, 29, F+TMP); a.sw(5, 29, F+TMP+4); a.sw(6, 29, F+TMP+8)
    a.call(A(0x100878)); a.move(21, 2)
    a.li(8, 2); a.sw(8, 21, 0); a.li(8, 1 << 28); a.sw(8, 21, 4); a.li(8, 0xE); a.sw(8, 21, 8); a.sw(0, 21, 12)
    a.lw(8, 29, F+TMP+8); a.sw(8, 21, 16); a.sw(0, 21, 20); a.li(8, 0x42); a.sw(8, 21, 24); a.sw(0, 21, 28)
    a.li(8, 0x30000); a.sw(8, 21, 32); a.sw(0, 21, 36); a.li(8, 0x47); a.sw(8, 21, 40); a.sw(0, 21, 44)
    a.addiu(21, 21, 48)
    a.li(8, 1); a.sw(8, 21, 0); a.li(8, 1 << 28); a.sw(8, 21, 4); a.li(8, 0xE); a.sw(8, 21, 8); a.sw(0, 21, 12)
    a.lw(8, 29, F+TMP); a.sw(8, 21, 16); a.sw(0, 21, 20); a.sw(0, 21, 24); a.sw(0, 21, 28)
    a.lw(8, 29, F+TMP+4); a.li(9, 0x8000); a.r(0x25, 8, 8, 9); a.sw(8, 21, 32); a.li(8, (1 << 26 | 2 << 28)); a.sw(8, 21, 36)
    a.li(8, 0x51); a.sw(8, 21, 40); a.sw(0, 21, 44); a.addiu(21, 21, 48)
    a.lw(31, 29, F+RA_IO); a.jr()
    a.label('close'+s)
    a.sw(31, 29, F+RA_IO); a.move(4, 21); a.call(A(0x100890)); a.lw(31, 29, F+RA_IO); a.jr()
    # seg: SP -> SQ with half widths SWP / SWQ; t8 / t9 colour / alpha at SP, a2 / a3 at SQ -> 6 vertices
    a.label('seg'+s)
    a.sw(31, 29, F+RA_SEG)
    lf(a, 0, 29, F+SQX); lf(a, 1, 29, F+SPX); sub(a, 20, 0, 1); lf(a, 0, 29, F+SQY); lf(a, 1, 29, F+SPY); sub(a, 21, 0, 1)
    mul(a, 0, 20, 20); mul(a, 1, 21, 21); add(a, 0, 0, 1); const(a, 1, 1.); lt(a, 0, 1); bf(a, 'seg_len'+s); mov(a, 0, 1)
    a.label('seg_len'+s); sqrt(a, 0, 0); fp.fop(a, 7, 21, 21); div(a, 22, 21, 0); div(a, 23, 20, 0)   # n = (-dy, dx) / L
    for w in ('SWP', 'SWQ'):
        slot = SWP if w == 'SWP' else SWQ
        lf(a, 0, 29, F+slot); const(a, 1, MIN_WIDTH); lt(a, 0, 1); bf(a, f'seg_w{w}'+s)
        const(a, 2, 0.); lt(a, 2, 0); bf(a, f'seg_w{w}'+s); sf(a, 1, 29, F+slot)
        a.label(f'seg_w{w}'+s)
    for end, sign in (('P', 1.), ('P', -1.), ('Q', 1.), ('P', -1.), ('Q', 1.), ('Q', -1.)):
        px, py, wslot = (SPX, SPY, SWP) if end == 'P' else (SQX, SQY, SWQ)
        lf(a, 1, 29, F+wslot); const(a, 2, sign); mul(a, 1, 1, 2)
        lf(a, 12, 29, F+px); mul(a, 2, 22, 1); add(a, 12, 12, 2); lf(a, 13, 29, F+py); mul(a, 2, 23, 1); add(a, 13, 13, 2)
        if end == 'P': a.move(4, 24); a.move(5, 25)
        else: a.move(4, 6); a.move(5, 7)
        a.branch(1, 0, 17, 'pv'+s)
    a.lw(31, 29, F+RA_SEG); a.jr()
