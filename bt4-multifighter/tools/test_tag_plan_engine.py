"""The plan player executed in the offline interpreter: a whole plan-driven scene, no emulator."""
import math
import struct
import unittest
from unittest.mock import patch

import tag_plan as P
import tag_plan_compile as C
import tag_plan_engine as E
import tag_plans
import tag_rush_assets as assets
import tag_rush_audio as audio
import tag_rush_damage as damage_schedule
import tag_rush_effects as effects
import tag_rush_safety as safety
import tag_rush_scene as scene
import tag_rush_staging as staging
import tag_rush_voices as voices
import tag_team_rush as tag
from test_tag_rush_camera import run
from test_tag_rush_scene import fixture, start

VARIANT = 1                      # two_melee: both attackers are non-ki in the fixture below
RECORDS = assets.BASE+0x4000
DONORS = 0x06D25000
FLOOR_Y = 190.
OWN_LENGTHS = {38: 59, 25: 9, 55: 11, 76: 34, 175: 112, 198: 19, 386: 181, 53: 39, 37: 30}
HITS = {55: (6, 0x80), 76: (9, 0x400)}          # animation: (hit frame, body-part mask)
ROLE_MODELS = (0, 2, 1)          # start() passes requester 0, partner 2, victim 1
# Where the fixture's fake skeleton has its bones, relative to the root. It does not turn with the root:
# the hands are fixed on the side on which the lead finds the victim in the demo plan.
BONES = {0: (0., 0., 0.), 2: (0., -7., 0.), 3: (0., -7., 0.), 17: (0., -9., 0.), 47: (0., -12., 0.),
         21: (2.6, -9., 3.1), 35: (2.2, -8., 3.4), 31: (2.6, -9., 3.1), 45: (2.2, -8., 3.4), 52: (0., -9., 1.)}


def demo_plan(frames=240, **changes):
    lead = P.Actor([P.own(0, 'hover', blend=0), P.own(48, 55, duration=24, contact=12), P.own(72, 'hover')],
                   [P.key(0, (0, 0, 10), 180.), P.key(60, (0, 0, 8), 180., ease='smooth'),
                    P.key(200, (20, -30, 60), P.face('victim'), ease='smooth')])
    partner = P.Actor([P.own(0, 'dash', blend=0), P.own(100, 'win', duration=120.)],
                      [P.key(0, (-60, -20, -80), P.face('victim')), P.key(90, (-40, 0, 30), P.face('victim'), ease='out')])
    victim = P.Actor([P.own(0, 175, end=22., duration=22., blend=0), P.own(60, 175, start=22., end=60., duration=40.),
                      P.own(120, 198, loop=True)],
                     [P.key(0, (0, 0, 0), 0.), P.key(60, (0, 0, 0), 0.), P.key(120, (0, -40, -90), 0., ease='out', arc=10.),
                      P.key(200, (0, P.FLOOR, -120), 0., ease='in')])
    camera = [P.cut(0, (60, -15, 30), P.at('victim')), P.cam(100, (40, -20, 10), P.mid('lead', 'victim'), roll=12.),
              P.cut(120, P.at('lead', (0, -4, 30)), P.at('lead'), fit=0.), P.cam(240, (0, -60, 120), P.at('victim'))]
    cues = [P.hit(60, 'lead', 21, .4), P.shake(60, 2., 12), P.hitstop(60, 6), P.flash(60, 0xFFEE88, .5, 24),
            P.sfx(70, 30), P.voice(80, 'partner', line=78), P.fx(20, 'aura_on', 'lead'),
            P.beam('lead', 100, 130, 200, [(130, 1.), (180, 1.5)]), P.burst(190, .6)]
    values = dict(name='demo', frames=frames, actors=(lead, partner, victim), camera=camera, cues=cues, ground_y=160.)
    values.update(changes)
    return P.Plan(**values)


def plan_fixture(plan, hz=30, floor=FLOOR_Y, hits=HITS, missing=()):
    """The scene fixture with variant 1 turned into a one-phase plan and its pack installed."""
    with patch.object(E, 'ACTOR_HZ', hz): c = fixture(ki=(False, False), hz=hz)
    pack = C.build(None, {VARIANT: plan}, base=E.DATA, end=E.END, hz=hz, donor_models={3: 0x06D26000, 101: 0x06D26000},
                   clip_reader=fake_clip, skeleton_reader=lambda character: {'rows': (), 'height': .9})
    for address, data in pack['blocks']: c.write(address, data)
    base = assets.BASE+VARIANT*0x200; flags = tag_plans.phase(plan).flags
    c.write(base, struct.pack('<16I', plan.frames, 0, 0, 0, 0, 0, 0, flags, 0, 0, 0, *(plan.frames,)*3, 60, DONORS))
    c.w(scene.TABLE+8*VARIANT+4, 1)
    table = bytearray(8*5)
    for variant in range(5): struct.pack_into('<2I', table, 8*variant, RECORDS+0x100+variant*0x400, 1 if variant == VARIANT else 5)
    c.write(RECORDS, bytes(table)); c.write(RECORDS+0x100+VARIANT*0x400, struct.pack('<4I12f', 1, 1, 0, 0, *[0.]*12))
    c.w(tag.CONTROL+staging.TABLE_OFFSET, RECORDS)
    c.pack = pack; c.hz = hz; c.plan = plan
    c.roots = []; c.blends = []; c.sounds = []; c.impacts = []; c.cameras = []; c.own = []; c.said = []
    c.charges = []; c.ignites = []; c.queries = []; c.decodes = []; c.retargets = []
    for index in range(4):
        model = c.models[index]
        for anim, length in OWN_LENGTHS.items():
            if (index, anim) in missing: continue
            pointer = 0x3A00000+index*0x2000+anim*4; c.w(model+192+anim*4, pointer); c.w(pointer, 256)
            clip = 0x3C00000+index*0x40000+anim*0x200
            hit = hits.get(anim)
            c.write(clip, struct.pack('<HH', (1 if hit else 0) << 8, length))
            if hit: c.write(clip+148, struct.pack('<QII', C.HIT_EVENT, hit[0], hit[1]))
        # the native part chain: bone 0 then bone 2, with bind translations
        header = c.u(model+68)
        c.write(header+48, struct.pack('<3f', 0., -.01, 0.)); c.write(header+64+48, struct.pack('<3f', 0., -6.7, -.5))
        for bone in (0, 21, 35, 47):
            point = 0x3800000+index*0x1000+0x800+bone*0x100; c.w(model+3436+4*bone, point)
    def pose(m):
        model = m.r[4]; x, y, z, _ = struct.unpack('<4f', m.read(model+2384, 16))
        for bone, (dx, dy, dz) in BONES.items():
            m.write(m.u(model+3436+4*bone)+64, struct.pack('<4f', x+dx, y+dy, z+dz, 1.))
    c.callbacks[scene.A(0x24E3F8)] = pose
    def own_pose(m):
        actor, anim = m.r[4], m.r[5]; index = m.u(actor+12); model = m.models[index]
        m.own.append((index, anim, round(m.number(12), 4)))
        m.fw(model+3192, 0.); m.fw(model+2884, float(OWN_LENGTHS.get(anim, 30)))
        m.fw(model+3204, 1. if m.number(12) > 0 else 0.); m.w(actor+2420, anim)
        m.w(model+2880, 0x3C00000+index*0x40000+anim*0x200)
    c.callbacks[scene.A(0x1C3E60)] = own_pose
    def cache(m): m.blends.append((m.models.index(m.r[4]), round(m.number(12), 4))); m.fw(m.r[4]+3204, 1.)
    c.callbacks[scene.A(0x24C668)] = cache
    def decode(m): m.decodes.append((m.models.index(m.r[4]), m.u(m.r[4]+192))); m.w(m.r[4]+2880, 0x3F00000); m.fw(m.r[4]+2884, 40.)
    c.callbacks[scene.A(0x24D038)] = decode
    c.callbacks[scene.A(0x24BBE8)] = lambda m: m.retargets.append(m.r[6])
    c.callbacks[scene.A(0x11F588)] = lambda m: m.set_number(0, math.sin(m.number(12)))
    c.callbacks[scene.A(0x11F620)] = lambda m: m.set_number(0, math.cos(m.number(12)))
    c.callbacks[scene.A(0x28F740)] = lambda m: m.set_number(0, math.atan2(m.number(12), m.number(13)))
    # a beam row's hard stop: no private beam node is owned here, no native beam is alive
    c.rowstops = []
    def owned(m): c.rowstops.append(m.r[4]); m.r[2] = 0
    c.callbacks[effects.OWNED] = owned
    import tag_rush_special_beam as sbc
    c.callbacks[sbc.NATIVE_STOP] = lambda m: m.r.__setitem__(2, 0)
    # the game's camera trace against stage objects: an empty stage (no hit)
    def trace(m): m.r[2] = 0
    c.callbacks[scene.A(0x23EC48)] = trace
    c.faces = []
    c.callbacks[scene.A(0x24F5D8)] = lambda m: m.faces.append((m.u(scene.STATE+scene.S['ticks']), m.models.index(m.r[4]), 'mouth', m.r[5]))
    c.callbacks[scene.A(0x24F568)] = lambda m: m.faces.append((m.u(scene.STATE+scene.S['ticks']), m.models.index(m.r[4]), 'eye', m.r[5]))
    def query(m):
        m.queries.append((m.fr(m.r[4]), m.fr(m.r[4]+8)))
        m.r[2] = 0 if floor is None else 1
        for reg in range(20): m.set_number(reg, 777.)
        if floor is not None: m.set_number(0, floor)
    c.callbacks[safety.QUERY] = query
    place = c.callbacks[scene.A(0x1D7418)]
    def set_root(m):
        m.roots.append((m.u(scene.STATE+scene.S['ticks']), m.u(m.r[4]+12), struct.unpack('<3f', m.read(m.r[5], 12)),
                        struct.unpack('<3f', m.read(m.r[6], 12))))
        place(m)
    c.callbacks[scene.A(0x1D7418)] = set_root
    c.callbacks[effects.IMPACT] = lambda m: m.impacts.append((m.u(scene.STATE+scene.S['ticks']), m.r[4], m.r[5]))
    def charge(m): m.charges.append((m.u(scene.STATE+scene.S['ticks']), m.r[4], m.r[5])); m.r[2] = 1
    c.callbacks[effects.CHARGE_SPAWN] = charge
    def ignite(m): m.ignites.append((m.u(scene.STATE+scene.S['ticks']), m.r[4])); m.r[2] = 1
    c.callbacks[effects.IGNITE] = ignite
    def sound(m): m.sounds.append((m.u(scene.STATE+scene.S['ticks']), m.r[5], m.r[6], m.number(12), m.number(13))); m.r[2] = 1
    c.callbacks[audio.SOUND] = sound
    def say(m): m.said.append((m.u(scene.STATE+scene.S['ticks']), m.r[4], m.r[5], m.r[6])); m.r[2] = 1
    c.callbacks[voices.SAY] = say
    c.callbacks[scene.A(0x1202A0)] = lambda m: m.cameras.append((m.u(scene.STATE+scene.S['ticks']), struct.unpack('<16f', m.read(m.r[5], 64))))
    for address in (0x121408, 0x120230, 0x23E598): c.callbacks[scene.A(address)] = lambda m: None
    return c


def fake_clip(iso, character, animation, mesh_entry=None):
    """A donor clip with the native layout: 41 rotation tracks, a travelling root and a hit event."""
    from model_animations import BoneTransform
    import tag_rush_choreography as choreography
    tracks = {bone: [(0, BoneTransform(None, (0., 0., 0., 1.)))] for bone in range(3, 45)}
    tracks[0] = [(0, BoneTransform((0., 0., 0.), (0., 0., 0., 1.))), (30, BoneTransform((0., 0., -9.), (0., 0., 0., 1.)))]
    tracks[2] = [(0, BoneTransform((1., -6., 2.), (0., 0., 0., 1.))), (30, BoneTransform((1., -7., 2.), (0., 0., 0., 1.)))]
    raw = bytearray(choreography._encode(30, tracks))
    # one hit event at frame 7; the pose data moves down by one record
    body = raw[148:]; offsets = list(struct.unpack_from('<71H', raw, 6))
    struct.pack_into('<71H', raw, 6, *(o+4 if o else 0 for o in offsets)); struct.pack_into('<H', raw, 0, 1 << 8)
    return bytes(raw[:148])+struct.pack('<QII', C.HIT_EVENT, 7, 0x400)+bytes(body)


def u(c, key): return c.u(E.STATE+E.E[key])
def f(c, key): return c.fr(E.STATE+E.E[key])
def ticks(c): return c.u(scene.STATE+scene.S['ticks'])
def active(c): return c.u(tag.CONTROL+tag.C['active'])


def play(c, limit=2000):
    """Run the scene to its end; return the number of director steps."""
    start(c); steps = 0
    while active(c) == 1 and steps < limit: run(c, scene.STEP); steps += 1
    return steps


def world(c, plan, role, frame, floor=FLOOR_Y):
    """Reference of ROOT: where the plan puts that role's root on a frame."""
    x, y, z, yaw, pitch, roll, w = plan.root(role, frame)
    ox, oy, oz = (c.fr(scene.STATE+scene.S['origin']+4*k) for k in range(3))
    kxz, ky, cos, sin = f(c, 'kxz'), f(c, 'ky'), f(c, 'cos'), f(c, 'sin')
    ground = floor if floor is not None else oy+plan.ground_y*ky
    wy = oy*(1.-w)+y*ky+w*ground
    if floor is not None: wy = min(wy, floor-plan.clearance*ky*(1.-w))
    return (ox+kxz*(x*cos+z*sin), wy, oz+kxz*(z*cos-x*sin)), (pitch, f(c, 'yaw')+yaw, roll)


class PlanSceneTests(unittest.TestCase):
    def test_standing_camera_pose_hands_off_to_mash_recovery(self):
        for hz in (30, 25):
            c = plan_fixture(demo_plan(ending='stand'), hz=hz)
            play(c)
            body = c.actors[1]
            self.assertEqual(c.u(body+2376), 217)
            self.assertEqual(c.u(body+0x1000), 4)
            self.assertEqual(c.u(body+0xA0C), 1)

    def test_a_plan_plays_from_contact_to_hand_back_on_both_tick_rates(self):
        for hz in (30, 25):
            with self.subTest(hz=hz):
                plan = demo_plan(); c = plan_fixture(plan, hz=hz)
                steps = play(c)
                self.assertEqual(c.u(tag.CONTROL+tag.C['start_check']), 0x100)
                self.assertEqual((c.u(tag.CONTROL+tag.C['completed']), c.u(tag.CONTROL+tag.C['cancelled'])), (1, 0),
                                 (c.u(tag.CONTROL+tag.C['end_check']), u(c, 'error')))
                total, frozen = C.ticks(plan.frames, hz), C.ticks(6, hz)
                self.assertEqual(steps, total+frozen)              # every tick (the first inside START), the frozen ones, one finish
                self.assertEqual(u(c, 'magic'), 0)
                # a plan's damage portions tell the native entry not to halve them on a lying victim's clip
                self.assertEqual([flags for _, _, flags in c.damage], [damage_schedule.FINAL_FLAGS | damage_schedule.PLAN_HIT])
                # each fighter is placed once per running tick (the overlap guard may place attackers again)
                for model in ROLE_MODELS:
                    seen = sorted({tick for tick, index, _, _ in c.roots if index == model})
                    self.assertEqual(seen, list(range(1, total+1)))
                # the plan clock holds for the hitstop: the director stepped but the tick did not move
                contact = C.ticks(60, hz)
                self.assertEqual(sum(1 for tick, _ in c.cameras if tick == contact), frozen+1)

    def test_roots_follow_the_plan_in_the_arena_over_the_terrain(self):
        plan = demo_plan(); c = plan_fixture(plan); start(c)
        self.assertEqual(u(c, 'magic'), E.MAGIC)
        self.assertAlmostEqual(f(c, 'spatial'), 1.); self.assertAlmostEqual(f(c, 'yaw'), .7+math.pi, places=5)
        # the anchor is staged ground_y above the terrain under it
        self.assertAlmostEqual(c.fr(scene.STATE+scene.S['origin']+4), FLOOR_Y-160., places=3)
        while active(c) == 1: run(c, scene.STEP)
        placed = {}
        for tick, index, position, rotation in c.roots: placed.setdefault((tick, index), (position, rotation))
        for role, model in enumerate(ROLE_MODELS):
            for tick in (1, 15, 30, 31, 45, 60, 90, 100, 120):
                expected, facing = world(c, plan, role, tick*2.)
                position, rotation = placed[tick, model]
                for a, b in zip(position, expected): self.assertAlmostEqual(a, b, places=2, msg=(role, tick))
                if role == 0 and 42 < tick <= 108:
                    # the facing window opens 8 frames before the beam's charge and eases out 8 after its stop;
                    # from the charge to the stop the lead faces the victim, whatever yaw the plan gave
                    if not 50 < tick <= 100: continue
                    victim = placed[tick, ROLE_MODELS[2]][0]
                    toward = math.atan2(victim[0]-position[0], victim[2]-position[2])
                    turn = (rotation[1]-toward+math.pi) % (2*math.pi)-math.pi
                    self.assertLess(abs(turn), .05, (tick, rotation[1], toward))
                    continue
                # angles are placed wrapped into -pi..pi (the VU0 rotation holds within one turn)
                for a, b in zip(rotation, facing): self.assertAlmostEqual((a-b+math.pi) % (2*math.pi)-math.pi, 0., places=3, msg=(role, tick))
        # the victim ends on the real terrain, the lead keeps its last authored facing at the hand-back
        final = [row for row in c.roots if row[1] == 1][-1]
        self.assertAlmostEqual(final[2][1], FLOOR_Y, places=3)
        lead = scene.ROWS
        self.assertEqual(c.u(lead+E.END_FACING), E.MAGIC)
        self.assertAlmostEqual(c.fr(lead+E.END_ROTATION+4), world(c, plan, 0, 240.)[1][1], places=3)

    def test_no_terrain_answer_keeps_the_contact_altitude_and_the_nominal_floor(self):
        plan = demo_plan(); c = plan_fixture(plan, floor=None); start(c)
        self.assertAlmostEqual(c.fr(scene.STATE+scene.S['origin']+4), -10., places=3)   # the victim's own altitude
        while active(c) == 1: run(c, scene.STEP)
        self.assertEqual(c.u(tag.CONTROL+tag.C['completed']), 1)
        final = [row for row in c.roots if row[1] == 1][-1]
        self.assertAlmostEqual(final[2][1], -10.+160., places=3)

    def test_a_wide_plan_slides_the_anchor_inward_and_a_huge_one_shrinks(self):
        plan = demo_plan(); c = plan_fixture(plan)
        c.write(c.models[1]+2384, struct.pack('<4f', 700., -10., 0., 1.))     # the victim near the wall
        start(c)
        radius = plan.extent()[0]
        ox, oz = c.fr(scene.STATE+scene.S['origin']), c.fr(scene.STATE+scene.S['origin']+8)
        self.assertLessEqual(math.hypot(ox, oz)+radius, 1000.-E.ARENA_MARGIN+.01)
        self.assertAlmostEqual(f(c, 'spatial'), 1.)
        far = P.Actor(plan.actors[2].clips, [P.key(0, (0, 0, 0), 0.), P.key(200, (0, 0, -1500), 0.)])
        c = plan_fixture(demo_plan(actors=(plan.actors[0], plan.actors[1], far))); start(c)
        self.assertAlmostEqual(f(c, 'spatial'), max(E.MIN_SPATIAL, (1000.-E.ARENA_MARGIN)/1500.), places=4)   # never below 0.7
        self.assertEqual(c.fr(scene.STATE+scene.S['origin']), 0.)

    def test_segments_cross_fade_and_map_time_as_the_plan_says(self):
        plan = demo_plan(); c = plan_fixture(plan); start(c)
        frames = {}
        while active(c) == 1:
            run(c, scene.STEP)
            for index in range(3): frames.setdefault((ticks(c), index), c.fr(c.models[index]+3192))
        # lead: hover from 0, the strike 55 at 48 with its own hit frame 6 on plan frame 60, hover again at 72
        self.assertEqual([row for row in c.own if row[0] == 0][:3], [(0, 38, 0.), (0, 55, round(8/60, 4)), (0, 38, round(8/60, 4))])
        self.assertAlmostEqual(frames[24, 0], 0., places=4)             # the wind-up starts
        self.assertAlmostEqual(frames[27, 0], 3., places=4)             # half way to the hit frame
        self.assertAlmostEqual(frames[30, 0], 6., places=4)             # contact: the clip's own hit event
        self.assertAlmostEqual(frames[33, 0], 6.+(11.-6.)*.5, places=4)  # follow-through to the clip's end
        self.assertAlmostEqual(frames[36, 0], 0., places=4)             # hover from its first frame
        self.assertAlmostEqual(frames[40, 0], 8., places=4)
        # victim: linear retime 22..60 over 40 plan frames, then a looping fall
        self.assertAlmostEqual(frames[40, 1], 22.+38.*(20./40.), places=3)
        self.assertAlmostEqual(frames[60+15, 1], (30.) % 19., places=3)
        # the partner's one-shot holds its end; its dash loop wrapped inside the 9-frame clip
        self.assertAlmostEqual(frames[120, 2], 181., places=3)
        self.assertAlmostEqual(frames[20, 2], 40. % 9., places=3)
        # own clips start through the animation helper with the plan's blend; nothing was decoded for them
        self.assertEqual(c.decodes, [])
        self.assertAlmostEqual(c.fr(c.models[0]+3208), 60./(8*30), places=5)

    def test_a_start_at_the_clip_end_holds_the_last_whole_frame(self):
        plan = demo_plan(); lead = plan.actors[0]
        held = P.Actor([lead.clips[0], lead.clips[1], P.own(72, 55, start=P.CLIP_END, duration=60.), P.own(132, 'hover')], lead.root)
        c = plan_fixture(demo_plan(actors=(held, plan.actors[1], plan.actors[2]))); start(c)
        frames = {}
        while active(c) == 1:
            run(c, scene.STEP); frames.setdefault(ticks(c), c.fr(c.models[0]+3192))
        # the 11-frame strike: its end pose is frame 10, creeping to (never reaching) the length
        self.assertAlmostEqual(frames[36], 10., places=4)
        self.assertAlmostEqual(frames[51], 10.+15./30., places=4)
        self.assertLess(max(frames[tick] for tick in range(36, 66)), 11.)
        self.assertAlmostEqual(frames[66], 0., places=4)                # the hover that follows starts over

    def test_cues_fire_once_on_their_frame(self):
        plan = demo_plan(); c = plan_fixture(plan); steps = play(c)
        self.assertEqual(c.impacts, [(30, 0, 21)])
        self.assertEqual([(tick, sound) for tick, _, sound, _, _ in c.sounds], [(30, 73), (35, 30), (95, 71)])
        self.assertEqual(c.said, [(40, 1, 78, 0)])
        # the charge glow is the plan player's own ball (no native charge emitter); the beam fires fresh
        self.assertEqual(c.charges, []); self.assertEqual(c.ignites, [])
        self.assertEqual(c.beams, [(0, 35)])          # role 0, fire (frame 130) to stop (frame 200)
        self.assertEqual(c.u(scene.STATE+scene.S['exploded']), 1)
        # flash receipt: this scene's request, the plan's color and alpha table
        w = effects.CONTROL
        self.assertEqual(c.u(w+effects.W['magic']), effects.WHITE_MAGIC)
        self.assertEqual(c.u(w+effects.W['color']), C.gs_color(0xFFEE88))
        table, count = c.u(w+effects.W['table']), c.u(w+effects.W['ticks'])
        self.assertEqual(count, 12); self.assertEqual(max(c.read(table, count+1)), 64)
        self.assertEqual(c.u(w+effects.W['start']), 29)        # the scene's running tick count when the cue fired
        # the beam scale ramp ended on its target; the frozen ticks were added to the live emitter budgets
        # (a plan scale above 1 is compiled to the game's width: tag_plan_compile.beam_width(1.5) = 1.225)
        self.assertAlmostEqual(c.fr(E.STATE+E.E['scale']), 1.225, places=4)

    def test_own_look_beam_starts_its_own_charge_and_plays_its_own_end(self):
        """A beam in its own look starts its own charge emitter at the charge and ignites that emitter at the fire
        (no plan glow, no plan colour, no fresh beam); with its own end the stop only asks the native beam to end
        (one request) and the plan ends it at once at ended_at (STOP_FORCE requests)."""
        import tag_rush_special_beam as sbc
        cues = [P.hit(60, 'lead', 21, .4), *P.beam('lead', 100, 130, 200, 1., color=(255, 205, 65), own=True, ended_at=214)]
        plan = demo_plan(cues=cues); c = plan_fixture(plan)
        stops = []
        c.callbacks[sbc.NATIVE_STOP] = lambda m: (stops.append(ticks(m)), m.r.__setitem__(2, 0))
        start(c); c.w(effects.ROWS+effects.R['native'], 1)          # role 0's row runs the native beam
        steps = 0
        while active(c) == 1 and steps < 2000: run(c, scene.STEP); steps += 1
        self.assertEqual(c.charges, [(50, 0, 50)])          # tick 50 (frame 100), role 0, lifetime to the stop
        self.assertEqual(c.ignites, [(65, effects.ROWS)])    # the fire (frame 130) ignites the charged row
        self.assertEqual(c.beams, [])
        self.assertEqual(u(c, 'color'), 0)
        self.assertEqual(stops[:7], [100]+[107]*sbc.STOP_FORCE)
        # an ordinary beam keeps the plan's glow and its stop at once
        plan = demo_plan(); c = plan_fixture(plan); stops = []
        c.callbacks[sbc.NATIVE_STOP] = lambda m: (stops.append(ticks(m)), m.r.__setitem__(2, 0))
        start(c); c.w(effects.ROWS+effects.R['native'], 1)
        steps = 0
        while active(c) == 1 and steps < 2000: run(c, scene.STEP); steps += 1
        self.assertEqual(c.charges, []); self.assertEqual(stops[:6], [100]*sbc.STOP_FORCE)

    def test_voice_cues_play_their_line_or_the_speakers_own_technique_call(self):
        """A voice cue's line goes through SAY. A technique call listed for the speaker wins: the fighter's own
        through voice_shout (slot, part; retried a short while when refused), a stand-in speaker's (a fusion)
        through SAY with that character; a call the speaker does not have falls back to the line, or silence."""
        shout = 0x0FF00000
        named = tuple((character, 85+2*character) for character in range(4))     # whoever stands in the lead
        cues = [P.voice(20, 'lead', 1, 80, named), P.voice(60, 'partner', 0, 78), P.voice(100, 'lead', 1, 0, ((9, 91),)),
                P.voice(140, 'lead', 1, 70, ((9, 92),), 9), P.voice(180, 'partner', 1, 79, ((9, 85),)),
                P.voice(220, 'partner', 1, 0, tuple((character, 92) for character in range(4))), P.hit(60, 'lead', 21, .4)]
        c = plan_fixture(demo_plan(cues=cues)); c.shouts = []; refuse = [1, 1]
        c.w(E.VERBS+4*E.VERB_NAMES.index('voice_shout'), shout)
        def call(m):
            m.shouts.append((ticks(m), m.r[4], m.r[5], m.r[6])); m.r[2] = 0 if refuse and refuse.pop() else 1
        c.callbacks[shout] = call
        play(c)
        lead = c.u(scene.ROWS+scene.R['character']); actors = [c.u(scene.ROWS+role*scene.STRIDE+scene.R['actor']) for role in range(3)]
        # the lead's own call (slot 1 + lead character, part 0): refused at its cue and by the retry in the same
        # step (the other voice still plays), taken by the retry on the next tick
        self.assertEqual(c.shouts, [(10, actors[0], lead+1, 0), (10, actors[0], lead+1, 0), (11, actors[0], lead+1, 0),
                                    (110, actors[1], 4, 1)])
        # the partner's line; the stand-in speaker 9's call; the partner's fallback line (no call for him)
        self.assertEqual(c.said, [(30, 1, 78, 0), (70, 0, 92, 9), (90, 1, 79, 0)])

    def test_hitstop_freezes_poses_and_roots_but_not_the_shake(self):
        plan = demo_plan(); c = plan_fixture(plan); start(c)
        while ticks(c) < 30: run(c, scene.STEP)
        self.assertEqual(u(c, 'freeze'), 3)
        placed, eyes = len(c.roots), []
        frame = c.fr(c.models[0]+3192)
        for _ in range(3):
            run(c, scene.STEP)
            self.assertEqual(ticks(c), 30); self.assertEqual(len(c.roots), placed)
            self.assertEqual(c.fr(c.models[0]+3192), frame)
            eyes.append(c.cameras[-1][1][12:15])
        self.assertEqual(len(set(eyes)), 3)                       # the camera keeps shaking
        run(c, scene.STEP); self.assertEqual(ticks(c), 31); self.assertGreater(len(c.roots), placed)

    def test_camera_tracks_posed_bones_with_roll(self):
        plan = demo_plan(); c = plan_fixture(plan); start(c)
        while ticks(c) < 20: run(c, scene.STEP)
        tick, matrix = c.cameras[-1]
        right, down, forward, eye = matrix[0:3], matrix[4:7], matrix[8:11], matrix[12:15]
        # an orthonormal basis looking at the posed chests (bone 17): the victim's, easing toward the pair's middle
        chest = lambda index: struct.unpack('<3f', c.read(c.u(c.models[index]+3436+4*17)+64, 12))
        e = P.ease('smooth', 40./100.)
        look = tuple(v*(1.-e/2.)+l*(e/2.) for v, l in zip(chest(1), chest(0)))
        distance = math.dist(eye, look)
        for a, b in zip(forward, ((p-q)/distance for p, q in zip(look, eye))): self.assertAlmostEqual(a, b, places=3)
        for a, b in ((right, down), (right, forward), (down, forward)):
            self.assertAlmostEqual(sum(x*y for x, y in zip(a, b)), 0., places=4)
        self.assertAlmostEqual(sum(x*x for x in right), 1., places=4)
        # a roll tilts the right axis out of the horizontal plane
        self.assertNotAlmostEqual(right[1], 0., places=3)
        for a, b in zip(struct.unpack('<3f', c.read(scene.STATE+scene.S['focus'], 12)), look): self.assertAlmostEqual(a, b, places=3)
        # a close-up keeps a split view from pulling back
        while ticks(c) < 60: run(c, scene.STEP)
        self.assertAlmostEqual(f(c, 'fit'), 0., places=5)
        c.r[4] = scene.STATE+scene.S['focus']; c.set_number(3, 55.); run(c, scene.camera.FIT_WEIGHT)
        self.assertAlmostEqual(c.number(0), 0., places=5); self.assertEqual(c.number(3), 55.)

    def test_the_eye_stays_above_the_real_terrain_and_a_fixed_look_rises_with_it(self):
        # authored 10 units under the plan's floor (ground_y 160), looking at a fixed point, then at the victim
        low = [P.cut(0, (60, 170, 30), (0, 150, 0)), P.cut(60, (60, 170, 30), P.at('victim'))]
        c = plan_fixture(demo_plan(camera=low)); start(c)
        shots = {}; chests = {}
        while active(c) == 1 and ticks(c) < 40:
            run(c, scene.STEP); shots.setdefault(ticks(c), c.cameras[-1][1])
            chests.setdefault(ticks(c), struct.unpack('<3f', c.read(c.u(c.models[1]+3436+4*17)+64, 12)))
        ox, oy, oz = (c.fr(scene.STATE+scene.S['origin']+4*k) for k in range(3))
        cos, sin = f(c, 'cos'), f(c, 'sin')
        place = lambda x, y, z: (ox+x*cos+z*sin, oy+y, oz+z*cos-x*sin)
        eye = place(60, 170, 30); self.assertAlmostEqual(eye[1], FLOOR_Y+10., places=3)
        lifted = (eye[0], FLOOR_Y-E.EYE_CLEARANCE, eye[2]); rise = lifted[1]-eye[1]
        matrix = shots[10]
        for a, b in zip(matrix[12:15], lifted): self.assertAlmostEqual(a, b, places=3)
        look = place(0, 150, 0); look = (look[0], look[1]+rise, look[2]); distance = math.dist(lifted, look)
        for a, b in zip(matrix[8:11], ((p-q)/distance for p, q in zip(look, lifted))): self.assertAlmostEqual(a, b, places=3)
        # a tracked look-at point is where the body is: only the eye moves
        matrix = shots[35]
        for a, b in zip(matrix[12:15], lifted): self.assertAlmostEqual(a, b, places=3)
        chest = chests[35]; distance = math.dist(lifted, chest)
        for a, b in zip(matrix[8:11], ((p-q)/distance for p, q in zip(chest, lifted))): self.assertAlmostEqual(a, b, places=3)
        # no terrain answer: the shot is used as authored
        c = plan_fixture(demo_plan(camera=low), floor=None); start(c)
        while ticks(c) < 10: run(c, scene.STEP)
        oy = c.fr(scene.STATE+scene.S['origin']+4)
        self.assertAlmostEqual(c.cameras[-1][1][13], oy+170., places=3)

    def test_an_own_strike_without_a_hit_event_uses_the_reviewed_donor(self):
        plan = demo_plan()
        for name, changes in (('no event', dict(hits={})), ('no clip', dict(missing=((0, 55),)))):
            with self.subTest(name):
                c = plan_fixture(plan, **changes); steps = play(c)
                self.assertEqual(c.u(tag.CONTROL+tag.C['completed']), 1, u(c, 'error'))
                clip = c.pack['clips'][0]
                self.assertEqual((clip['character'], clip['animation']), (3, 55))
                self.assertEqual(c.decodes, [(0, clip['address'])])
                self.assertEqual(c.retargets, [0x06D26000])

    def test_a_missing_own_animation_falls_back_to_its_named_stand_in_then_to_the_idle(self):
        plan = demo_plan(); c = plan_fixture(plan, missing=((2, 386),)); play(c)
        self.assertEqual(c.u(tag.CONTROL+tag.C['completed']), 1)
        self.assertEqual([anim for index, anim, _ in c.own if index == 2][:2], [25, 0])  # the captured idle of the fixture

    def test_start_refuses_a_plan_variant_without_its_pack(self):
        c = plan_fixture(demo_plan()); c.w(E.DATA+C.H['hz'], 25)
        start(c)
        self.assertEqual(active(c), 0); self.assertEqual(c.u(tag.CONTROL+tag.C['start_check']), 0x65)

    def test_a_cancelled_plan_stops_and_refunds(self):
        c = plan_fixture(demo_plan()); start(c)
        for _ in range(20): run(c, scene.STEP)
        c.w(c.actors[1]+0x9E4, 0)                                 # the victim is no longer a live target
        run(c, scene.STEP)
        self.assertEqual(active(c), 0); self.assertEqual(c.u(tag.CONTROL+tag.C['cancelled']), 1)
        self.assertEqual(u(c, 'magic'), 0)


class ContactFitTests(unittest.TestCase):
    def fitted(self, **changes):
        plan = demo_plan()
        lead = P.Actor([plan.actors[0].clips[0], P.own(48, 55, duration=24, contact=12, fit='victim'), plan.actors[0].clips[2]],
                       plan.actors[0].root)
        return demo_plan(actors=(lead, plan.actors[1], plan.actors[2]), **changes)

    def reference(self, c, plan, limb):
        """The shift FITSOLVE must store, from the same arithmetic in Python (static fake skeleton)."""
        rootc, target = world(c, plan, 0, 60.)[0], world(c, plan, 2, 60.)[0]
        lp = [r+o for r, o in zip(rootc, BONES[limb])]
        q = min(([t+o for t, o in zip(target, BONES[bone])] for bone in (17, 3, 47)), key=lambda point: math.dist(point, lp))
        d = math.dist(q, lp); shift = [(a-b)*(d-P.FIT_GAP)/d for a, b in zip(q, lp)]
        m = [r+o+s-t-o2 for r, o, s, t, o2 in zip(rootc, BONES[17], shift, target, BONES[17])]
        distance = math.hypot(*m)
        if distance < P.FIT_BODY_GAP and math.hypot(m[0], m[2]) > .01:
            push = (P.FIT_BODY_GAP-distance+.2)/math.hypot(m[0], m[2]); shift[0] += m[0]*push; shift[2] += m[2]*push
        n = math.hypot(*shift)
        if n > P.FIT_CAP: shift = [v*P.FIT_CAP/n for v in shift]
        return shift

    def test_a_fitted_strike_shifts_the_root_so_the_limb_reaches_the_target(self):
        for mask, limb in ((0x80, 21), (0x400, 35)):
            with self.subTest(limb=limb):
                plan = self.fitted(); c = plan_fixture(plan, hits={55: (6, mask)}); start(c)
                placed = {}
                while active(c) == 1:
                    run(c, scene.STEP)
                    for tick, index, position, _ in c.roots: placed.setdefault((tick, index), position)
                state = E.STATE+E.E['role']
                shift = struct.unpack('<3f', c.read(state+E.T['fit_shift'], 12))
                for a, b in zip(shift, self.reference(c, plan, limb)): self.assertAlmostEqual(a, b, places=3)
                self.assertGreater(math.hypot(*shift), .3)
                def offset(tick): return [a-b for a, b in zip(placed[tick, 0], world(c, plan, 0, tick*2.)[0])]
                for a in offset(23): self.assertAlmostEqual(a, 0., places=3)                  # before the wind-up
                for a, b in zip(offset(27), shift): self.assertAlmostEqual(a, b*.5, places=3)  # half way in (smooth)
                for tick in (30, 33, 36):
                    for a, b in zip(offset(tick), shift): self.assertAlmostEqual(a, b, places=3)  # from the contact on
                for a, b in zip(offset(40), shift): self.assertAlmostEqual(a, b*.5, places=3)  # given back over 72..88
                for a in offset(45): self.assertAlmostEqual(a, 0., places=3)
                # the limb really ends near the target, and the spark is at the limb the hit event names
                limb_at = [r+o for r, o in zip(placed[30, 0], BONES[limb])]
                torso = [[r+o for r, o in zip(placed[30, 1], BONES[bone])] for bone in (17, 3, 47)]
                self.assertLess(min(math.dist(limb_at, point) for point in torso), 6.5)
                self.assertEqual(c.impacts, [(30, 0, limb)])
                self.assertEqual(c.u(tag.CONTROL+tag.C['completed']), 1)

    def test_the_fit_keeps_bodies_apart_and_is_capped(self):
        plan = self.fitted(); c = plan_fixture(plan); start(c)
        while ticks(c) < 26: run(c, scene.STEP)
        state = E.STATE+E.E['role']
        shift = struct.unpack('<3f', c.read(state+E.T['fit_shift'], 12))
        self.assertLessEqual(math.hypot(*shift), P.FIT_CAP+1e-3)
        rootc, target = world(c, plan, 0, 60.)[0], world(c, plan, 2, 60.)[0]
        chests = math.dist([r+o+s for r, o, s in zip(rootc, BONES[17], shift)], [t+o for t, o in zip(target, BONES[17])])
        self.assertGreaterEqual(chests, P.FIT_BODY_GAP-1e-2)

    def test_chained_fits_hand_the_shift_over(self):
        plan = demo_plan()
        lead = P.Actor([plan.actors[0].clips[0], P.own(48, 55, duration=24, contact=12, fit='victim'),
                        P.own(72, 76, end=34., duration=24, contact=8, fit='victim'), P.own(96, 'hover')], plan.actors[0].root)
        plan = demo_plan(actors=(lead, plan.actors[1], plan.actors[2])); c = plan_fixture(plan); start(c)
        state = E.STATE+E.E['role']
        while ticks(c) < 34: run(c, scene.STEP)
        self.assertEqual(c.u(state+E.T['fit_rel1']), 0)                       # held: the next strike is fitted too
        first = struct.unpack('<3f', c.read(state+E.T['fit_shift'], 12))
        while ticks(c) < 38: run(c, scene.STEP)
        self.assertEqual(struct.unpack('<3f', c.read(state+E.T['fit_prev'], 12)), first)
        self.assertEqual((c.u(state+E.T['fit_rel0']), c.u(state+E.T['fit_rel1'])), (96, 112))
        while active(c) == 1: run(c, scene.STEP)
        self.assertEqual(c.u(state+E.T['fit_on']), 0)
        self.assertEqual(c.u(tag.CONTROL+tag.C['completed']), 1)


class LeafTests(unittest.TestCase):
    def test_layout_and_tables(self):
        pieces = E.pieces()
        self.assertEqual(pieces[0][0], E.BASE); self.assertLessEqual(pieces[-1][0]+len(pieces[-1][1]), E.DATA)
        self.assertEqual(E.BLASTCUE, E.CODE2+0xB000)
        self.assertLessEqual(E.GRIPSTEP+len(E.gripstep_code()), E.BLASTCUE)
        self.assertLessEqual(E.BLASTCUE+len(E.blastcue_code()), E.CODE2+0xC000)
        self.assertEqual(len(E.verb_table()), 4*len(E.VERB_NAMES)); self.assertEqual(len(E.noise_table()), 128)
        self.assertEqual(E.FLAG, assets.PLAN)
        self.assertFalse(E.FLAG & (assets.HOLD_HELPER | assets.BEAM_LEAD | assets.BEAM_PARTNER | assets.FINISHER |
                                   assets.CUSTOM_FINISHER | assets.OWN_CLASH_POSE | assets.SLAM_DOWN | assets.CHARGE_BEAM | 0x100 | 0x200))


if __name__ == '__main__': unittest.main()
