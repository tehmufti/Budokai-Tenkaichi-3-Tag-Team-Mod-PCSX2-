"""Plan player, second stage: hit-relative clip ranges, flipped clips, holds, beam aim and facing, burst points,
trails, pair selection, the second data range and the clip providers (offline interpreter, no emulator)."""
import dataclasses
import math
import struct
import unittest

import tag_plan as P
import tag_plan_compile as C
import tag_plan_engine as E
import tag_plan_json as J
import tag_plan_providers as providers
import tag_rush_effects as effects
import tag_rush_scene as scene
import tag_team_rush as tag
from test_tag_rush_camera import run
from test_tag_rush_scene import start
from test_tag_plan_engine import demo_plan, plan_fixture, active, ticks, ROLE_MODELS, VARIANT, fake_clip


def frames_of(c, model_index):
    out = {}
    while active(c) == 1:
        run(c, scene.STEP); out.setdefault(ticks(c), c.fr(c.models[model_index]+3192))
    return out


class ClipRangeTests(unittest.TestCase):
    def test_an_end_counted_from_the_own_hit_is_resolved_on_entry(self):
        plan = demo_plan(); lead = plan.actors[0]
        strike = dataclasses.replace(P.own(48, 55, end=3., duration=24, contact=12), rel_end=True, hit=1)
        actor = P.Actor([lead.clips[0], strike, lead.clips[2]], lead.root)
        c = plan_fixture(demo_plan(actors=(actor, plan.actors[1], plan.actors[2]))); start(c)
        frames = frames_of(c, 0)
        self.assertAlmostEqual(frames[30], 6., places=4)            # contact on the clip's own hit frame 6
        self.assertAlmostEqual(frames[33], 6.+3.*.5, places=4)      # follow-through to hit+3 = 9, not the clip end 11
        self.assertAlmostEqual(frames[35], 6.+3.*(10/12), places=4)

    def test_a_hit_relative_range_without_a_hit_plays_the_whole_clip(self):
        plan = demo_plan(); lead = plan.actors[0]
        strike = dataclasses.replace(P.own(48, 38, end=3., duration=24), rel_end=True, hit=1)
        actor = P.Actor([lead.clips[0], strike, lead.clips[2]], lead.root)
        c = plan_fixture(demo_plan(actors=(actor, plan.actors[1], plan.actors[2]))); start(c)
        frames = frames_of(c, 0)
        self.assertAlmostEqual(frames[30], 59.*(12/24), places=3)    # hover 38 has no strike event: 0..59 linear

    def test_the_json_names_compile_to_row_flags(self):
        data = {'name': 'x', 'fps': 30, 'frames': 40, 'fighters': [
            {'role': 'lead', 'segments': [{'anim': 55, 'start': 0, 'end': 'hit2+4', 'contact_at': 3, 'duration': 10},
                                          {'anim': 'aimdown:fire', 'start': 0, 'end': 'end', 'duration': 30}],
             'root': [{'t': 0, 'pos': [0, 0, 8], 'yaw': 180}]},
            {'role': 'partner', 'segments': [[38, 0, 30, 40]], 'root': [{'t': 0, 'pos': [20, 0, 0], 'yaw': 0}]},
            {'role': 'victim', 'segments': [{'anim': 357, 'bank': 16, 'start': 0, 'end': 18, 'duration': 40, 'flip': True}],
             'root': [{'t': 0, 'pos': [0, 0, 0], 'yaw': 0}]}],
            'camera': [{'t': 0, 'eye': [40, -10, 0], 'look': {'actor': 'victim'}}],
            'cues': [{'cue': 'hit', 't': 3, 'by': 'lead', 'share': 100}]}
        plan, _ = J.load(data)
        strike, aim = plan.actors[0].clips
        self.assertEqual((strike.hit, strike.rel_start, strike.rel_end, strike.end), (2, False, True, 4.))
        self.assertEqual(aim.anim, 'aimdown:fire'); self.assertEqual(P.BEAM_ALIASES[aim.anim], 14)
        self.assertTrue(plan.actors[2].clips[0].flip)
        row = C.segment_row(0, C.OWN, 55, 0, 0., 4., 20., 6., 0., 1., 8, 30,
                            C.segment_flags(strike) | C.HIT_END | C.CONTACT, -1, 0, k=strike.hit)
        self.assertEqual(struct.unpack_from('<I', row, C.G['k'])[0], 2)
        self.assertEqual(len(row), C.SEGMENT_ROW)


class PlacementTests(unittest.TestCase):
    def test_a_flipped_clip_turns_the_body_half_a_turn(self):
        plan = demo_plan(); victim = plan.actors[2]
        flipped = P.Actor([victim.clips[0], dataclasses.replace(victim.clips[1], flip=True), victim.clips[2]], victim.root)
        c = plan_fixture(demo_plan(actors=(plan.actors[0], plan.actors[1], flipped))); start(c)
        while active(c) == 1: run(c, scene.STEP)
        placed = {}
        for tick, index, position, rotation in c.roots: placed.setdefault((tick, index), rotation[1])
        model = ROLE_MODELS[2]
        turn = (placed[45, model]-placed[20, model]) % (2*math.pi)          # same plan yaw on both ticks
        self.assertAlmostEqual(turn, math.pi, places=3)
        self.assertAlmostEqual((placed[70, model]-placed[20, model]+.1) % (2*math.pi), .1, places=3)

    def test_a_hold_lets_the_pair_touch(self):
        def overlapping(hold):
            plan = demo_plan(); lead = plan.actors[0]
            partner = P.Actor([P.own(0, 'hover', blend=0)], [P.key(0, (0, 0, 10), 180.)])
            cues = list(plan.cues)+([P.hold_cue(0, 'lead', 'partner', 240)] if hold else [])
            c = plan_fixture(demo_plan(actors=(lead, partner, plan.actors[2]), cues=cues)); start(c)
            for _ in range(10): run(c, scene.STEP)
            partner_row = scene.ROWS+scene.STRIDE
            return c.fr(partner_row+E.SEP), c.fr(partner_row+E.SEP+8), c.u(E.STATE+E.E['hold'])
        x, z, until = overlapping(True)
        self.assertEqual((x, z), (0., 0.))
        x, z, _ = overlapping(False)
        self.assertGreater(abs(x)+abs(z), .1)


class TargetTests(unittest.TestCase):
    def fixture(self):
        plan = demo_plan(); c = plan_fixture(plan); start(c); run(c, scene.STEP); return c

    def test_spot_resolves_a_bone_or_a_fixed_point_with_an_offset_in_anchor_axes(self):
        c = self.fixture(); out, offset = 0x3F80000, 0x3F80100
        c.write(offset, struct.pack('<3f', 10., -4., 0.))
        c.r[4], c.r[5], c.r[6] = P.VICTIM | 17 << 8, offset, out; run(c, E.SPOT)
        self.assertEqual(c.r[2], 1)
        victim = c.models[ROLE_MODELS[2]]
        chest = struct.unpack('<3f', c.read(c.u(victim+3436+4*17)+64, 12))
        kxz, ky, cos, sin = (c.fr(E.STATE+E.E[k]) for k in ('kxz', 'ky', 'cos', 'sin'))
        expected = (chest[0]+10.*cos*kxz, chest[1]-4.*ky, chest[2]-10.*sin*kxz)
        for got, want in zip(struct.unpack('<3f', c.read(out, 12)), expected): self.assertAlmostEqual(got, want, places=3)
        c.r[4], c.r[5], c.r[6] = E.plan_format.NO_ROLE, 0, out; run(c, E.SPOT)
        origin = [c.fr(scene.STATE+scene.S['origin']+4*k) for k in range(3)]
        for got, want in zip(struct.unpack('<3f', c.read(out, 12)), origin): self.assertAlmostEqual(got, want, places=4)
        c.r[4] = 7; run(c, E.SPOT); self.assertEqual(c.r[2], 0)

    def test_an_aimed_beam_grows_toward_its_target_and_goes_through(self):
        c = self.fixture(); row = effects.ROWS; aim = E.STATE+E.E['aim']
        c.write(aim, struct.pack('<I3f5I', P.VICTIM | 17 << 8, 0., 0., 0., 4, ticks(c), 1, 1, 0)[:32])
        c.w(aim+E.AIM['set'], 1)
        source, target = 0x3F80000, 0x3F80020
        victim = c.models[ROLE_MODELS[2]]
        chest = struct.unpack('<3f', c.read(c.u(victim+3436+4*17)+64, 12))
        muzzle = (chest[0]+40., chest[1], chest[2])
        def tip(after):
            c.w(scene.STATE+scene.S['ticks'], c.u(aim+E.AIM['fire'])+after)
            c.write(source, struct.pack('<4f', *muzzle, 1.)); c.write(target, struct.pack('<4f', 0., 0., 0., 1.))
            c.r[4], c.r[5], c.r[6] = row, source, target; run(c, E.BEAMGEO)
            return struct.unpack('<3f', c.read(target, 12))[0]
        self.assertAlmostEqual(tip(1), muzzle[0]-40.*.5, places=3)       # 2 of 4 travel ticks
        self.assertAlmostEqual(tip(3), chest[0], places=3)                # arrived
        self.assertAlmostEqual(tip(9), chest[0]-40., places=3)           # through: twice the length at most
        c.w(aim+E.AIM['set'], 0); self.assertAlmostEqual(tip(3), 0., places=3)  # no aim row: left alone

    def test_a_muzzle_spot_moves_the_beam_start_and_the_sphere_becomes_glow_and_beam(self):
        c = self.fixture(); source, target = 0x3F80000, 0x3F80020
        c.write(E.STATE+E.E['muzzle'], struct.pack('<I3f', P.NO_ROLE | E.MUZZLE_SET, 0., -78., 0.))
        c.write(source, struct.pack('<4f', 1., 2., 3., 1.)); c.write(target, struct.pack('<4f', 9., 9., 9., 1.))
        c.r[4], c.r[5], c.r[6] = effects.ROWS, source, target; run(c, E.BEAMGEO)
        origin = [c.fr(scene.STATE+scene.S['origin']+4*k) for k in range(3)]
        got = struct.unpack('<3f', c.read(source, 12))
        self.assertAlmostEqual(got[0], origin[0], places=3); self.assertAlmostEqual(got[2], origin[2], places=3)
        self.assertAlmostEqual(got[1], origin[1]-78.*c.fr(E.STATE+E.E['ky']), places=3)
        self.assertEqual(struct.unpack('<3f', c.read(target, 12)), (9., 9., 9.))        # no aim row: the end stays
        import tag_plans
        plan, notes = tag_plans.load('team_spirit_bomb') if (tag_plans.FOLDER/'team_spirit_bomb.json').exists() else (None, [])
        if plan is not None:
            # the Spirit Bomb is a ball of its own now (no beam substitute)
            self.assertEqual([c.verb for c in plan.cues if c.verb == 'sphere'], ['sphere'])
            self.assertFalse(any(c.verb.startswith('beam') for c in plan.cues))

    def test_burst_and_trail_cues_compile(self):
        plan = demo_plan(cues=[c for c in demo_plan().cues if c.verb != 'burst']+[P.burst(190, .6, radius=60., where=(0., 150., -52.)),
                                                            P.trail(20, 'partner', 80)])
        pack = C.build(None, {VARIANT: plan}, base=E.DATA, end=E.END, hz=30, donor_models={3: 0x06D26000, 101: 0x06D26000},
                       clip_reader=fake_clip, skeleton_reader=lambda ch: {'rows': (), 'height': .9})
        data = dict(pack['blocks'])[E.DATA]
        record = pack['plans'][str(VARIANT)]['address']-E.DATA
        cues, count = struct.unpack_from('<2I', data, record+C.P['cues'])
        rows = [struct.unpack_from('<8I', data, cues-E.DATA+32*i) for i in range(count)]
        burst = next(r for r in rows if r[1] == C.VERB['burst'])
        self.assertEqual(burst[7] & 0xFFFF, P.NO_ROLE); self.assertEqual(burst[7] >> 16, 0)
        self.assertAlmostEqual(struct.unpack('<f', struct.pack('<I', burst[3]))[0], 2.4, places=5)
        self.assertEqual(struct.unpack('<3f', struct.pack('<3I', *burst[4:7])), (0., 150., -52.))
        trail = next(r for r in rows if r[1] == C.VERB['trail'])
        self.assertEqual((trail[0], trail[2], trail[3]), (20, 1, 40))
        self.assertEqual(C.burst_look(7.), C.BURST_PIERCE); self.assertEqual(C.burst_look(0.), (0., 0))


class FaceTests(unittest.TestCase):
    def test_default_expression_rules_and_the_restore_at_the_end(self):
        plan = demo_plan(); rows = C.face_schedule(plan)
        lead = [(f, n) for f, role, n in rows if role == P.LEAD]
        self.assertEqual(lead[:2], [(48, 'shout'), (68, 'clip')])                  # strike 48..60, +8 after the contact
        self.assertIn((100, 'strain'), lead); self.assertIn((130, 'shout'), lead)  # charge, then the firing beam
        victim = [(f, n) for f, role, n in rows if role == P.VICTIM]
        self.assertIn((0, 'pain'), victim)                                         # its 175 stagger
        self.assertIn((120, 'dazed'), victim)                                      # 198 tumble
        partner = [(f, n) for f, role, n in rows if role == P.PARTNER]
        self.assertEqual(partner[:2], [(80, 'talk'), (120, 'clip')])               # the exertion line
        c = plan_fixture(plan); start(c)
        while active(c) == 1: run(c, scene.STEP)
        lead_model = 0
        self.assertIn((24, lead_model, 'mouth', 10), c.faces); self.assertIn((24, lead_model, 'eye', 2), c.faces)
        # every face goes back to the game's own handling at the hand-back
        last = {}
        for row in c.faces: last[row[1], row[2]] = row[3]
        for model in (0, 1, 2): self.assertEqual((last[model, 'mouth'], last[model, 'eye']), (0, 9))

    def test_a_cancel_restores_every_face(self):
        c = plan_fixture(demo_plan()); start(c)
        for _ in range(26): run(c, scene.STEP)                     # inside the lead's strike: shouting
        c.w(c.actors[1]+0x9E4, 0); run(c, scene.STEP)               # the victim is no longer a live target
        self.assertEqual(active(c), 0)
        last = {}
        for row in c.faces: last[row[1], row[2]] = row[3]
        for model in (0, 1, 2): self.assertEqual((last[model, 'mouth'], last[model, 'eye']), (0, 9))

    def test_a_face_cue_wins_and_the_names_are_known(self):
        plan = demo_plan(cues=list(demo_plan().cues)+[P.expression(50, 'lead', 'smile', 60)])
        self.assertIn((50, P.LEAD, 'smile'), C.face_schedule(plan))
        with self.assertRaises(P.PlanError): P.expression(0, 'lead', 'grin', 4)
        self.assertEqual(len(C.face_table()), 4*len(P.EXPRESSIONS))


class HeadTests(unittest.TestCase):
    def test_the_turn_is_spread_limited_eased_and_lets_go_beyond_the_limit(self):
        def run_look(where):
            plan = demo_plan(cues=list(demo_plan().cues)+[P.look(20, 'partner', where, 200)])
            c = plan_fixture(plan)
            for i, model in enumerate(c.models[:3]):
                for bone in (17, 46, 47):
                    node = c.u(model+3436+4*bone) or 0x3E00000+i*0x1000+bone*0x40
                    c.w(model+3436+4*bone, node)
                    c.write(node+16, struct.pack('<12f', 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0))
            start(c)
            partner = c.models[ROLE_MODELS[1]]; nodes = {b: c.u(partner+3436+4*b) for b in (17, 46, 47)}
            angles = {}
            while active(c) == 1 and ticks(c) < 60:
                for node in nodes.values(): c.write(node+160, struct.pack('<4f', 0., 0., 0., 1.))
                run(c, scene.STEP)
                if c.u(E.STATE+E.E['held']): continue                                  # a hitstop holds the pose
                angles[ticks(c)] = {b: 2*math.degrees(math.acos(max(-1., min(1., c.fr(n+172))))) for b, n in nodes.items()}
            return c, partner, nodes, angles
        c, partner, nodes, angles = run_look((60., -10., 30.))
        self.assertLess(angles[10][47], .01)                                         # before the look
        ticks_seen = sorted(angles)
        for a_, b_ in zip(ticks_seen, ticks_seen[1:]):                              # at most the step a tick
            if a_ > 10: self.assertLessEqual(abs(angles[b_][47]-angles[a_][47]), (b_-a_)*4.*.5+.05, a_)
        self.assertAlmostEqual(angles[50][46], angles[50][47]*.35/.5, delta=.6)     # spread: neck and head
        self.assertLessEqual(angles[59][47], 45.*.5+.05)
        # where it settles: the wanted turn limited to 45 / 25, or nothing beyond the limit + margin
        out = 0x3F80000; c.write(out+0x40, struct.pack('<3f', 60., -10., 30.))
        c.r[4], c.r[5], c.r[6] = P.NO_ROLE, out+0x40, out; run(c, E.SPOT)
        tx, ty, tz = struct.unpack('<3f', c.read(out, 12)); hx, hy, hz = struct.unpack('<3f', c.read(nodes[47]+64, 12))
        heading = math.degrees((math.atan2(tx-hx, tz-hz)-c.fr(partner+2404)+math.pi) % (2*math.pi)-math.pi)
        pitch = math.degrees(math.atan2(-(ty-hy), math.hypot(tx-hx, tz-hz)))
        if abs(heading) > 60. or abs(pitch) > 40.: h = p = 0.
        else: h, p = max(-45., min(45., heading)), max(-25., min(25., pitch))
        expected = .5*math.degrees(math.acos(math.cos(math.radians(h))*math.cos(math.radians(p))))
        self.assertAlmostEqual(angles[59][47], expected, delta=1.)
        # a target behind: the look lets go (no turn at all)
        _, _, _, behind = run_look(P.Track(P.LEAD, 17, (0., 0., 0.)))
        self.assertLess(max(behind[t][47] for t in range(40, 60)), 25.)


class SelectionTests(unittest.TestCase):
    def test_pair_rows_pick_a_variant_swap_and_wildcards_behind_the_switch(self):
        c = plan_fixture(demo_plan())
        rows = [(5, 6, 9, 0), (6, 5, 10, E.SWAP), (3, E.ANY, 17, E.NEEDS_SWITCH)]
        c.write(E.PAIRS, E.pair_table(rows, switch=False))
        def pick(a, b):
            c.r[4], c.r[5] = a, b; run(c, E.SELECT); return c.r[2]
        self.assertEqual(pick(5, 6), 9 | 1 << 16); self.assertEqual(pick(6, 5), 10 | 1 << 8 | 1 << 16)
        self.assertEqual(pick(3, 40), 0); self.assertEqual(pick(7, 8), 0)
        c.w(E.PAIR_SWITCH, 1); self.assertEqual(pick(3, 40), 17 | 1 << 16)

    def test_start_takes_the_pair_variant_and_swaps_the_attackers(self):
        import tag_plans
        if not tag_plans.PAIRS: self.skipTest('this disc selects its pairs with its own plug-in')
        c = plan_fixture(demo_plan())
        c.write(E.PAIRS, E.pair_table([(0, 2, VARIANT, E.SWAP)], switch=False))
        c.w(tag.CONTROL+tag.C['variant'], 0); start(c)
        self.assertEqual(c.u(tag.CONTROL+tag.C['variant']), VARIANT)
        self.assertEqual((c.u(scene.ROWS+scene.R['index']), c.u(scene.ROWS+scene.STRIDE+scene.R['index'])), (2, 0))

    def test_the_bt3_pairs_follow_the_choreography_table(self):
        import tag_plans
        import tag_rush_choreography as choreography
        if not tag_plans.PAIRS: self.skipTest('this disc has no plan pair rows')
        rows = tag_plans.pair_rows()
        def find(a, b): return [r for r in rows if r[0] == a and r[1] == b]
        names = choreography.VARIANTS
        self.assertEqual([(names[r[2]], r[3]) for r in find(16, 4)], [('father_son_kamehameha', 0)])
        self.assertEqual([(names[r[2]], r[3]) for r in find(4, 16)], [('father_son_kamehameha_goku_lead', E.SWAP)])
        self.assertEqual([(names[r[2]], r[3]) for r in find(25, 13)], [('gohan_krillin_krillin_lead', 0)])
        self.assertEqual([(names[r[2]], r[3]) for r in find(3, E.ANY)], [('team_spirit_bomb', E.NEEDS_SWITCH)])
        self.assertEqual([(names[r[2]], r[3]) for r in find(E.ANY, 3)],
                         [('team_spirit_bomb_partner_lead', E.NEEDS_SWITCH)])
        # Goku (Mid) 1 has no Team Spirit Bomb (scrapped): no row for him on either side
        self.assertEqual(find(1, E.ANY), []); self.assertEqual(find(E.ANY, 1), [])
        self.assertEqual([r for r in rows if names[r[2]].startswith('team_spirit_bomb') and 1 in r[:2]], [])
        self.assertEqual(find(55, 56), [])
        self.assertFalse(tag_plans.spirit_bomb_switch())
        self.assertEqual(choreography.VARIANTS[:5], ('two_ki', 'two_melee', 'mixed_ki_lead', 'mixed_ki_partner', 'early_goku_piccolo'))


class RoomTests(unittest.TestCase):
    def test_tables_spill_into_the_second_range_and_check_accepts_it(self):
        plans = {v: demo_plan(name=f'demo{v}') for v in (1, 2, 3)}
        small = (E.DATA, E.DATA+0x8000)
        pack = C.build(None, plans, base=small[0], end=small[1], hz=30, extra=[(E.DATA2, E.END2)],
                       donor_models={3: 0x06D26000, 101: 0x06D26000}, clip_reader=fake_clip,
                       skeleton_reader=lambda ch: {'rows': (), 'height': .9})
        self.assertEqual([lo for lo, _ in pack['blocks']], [E.DATA, E.DATA2])
        self.assertLessEqual(len(pack['blocks'][0][1]), 0x8000)
        c = plan_fixture(demo_plan())
        for lo, data in pack['blocks']: c.write(lo, data)
        for variant in (1, 2, 3):
            c.r[4] = variant; run(c, E.CHECK)
            self.assertEqual(c.r[2], pack['plans'][str(variant)]['address'])
        self.assertTrue(any(E.DATA2 <= pack['plans'][str(v)]['address'] < E.END2 for v in (1, 2, 3)))
        with self.assertRaisesRegex(C.CompileError, 'overlap'):
            C.build(None, plans, base=E.DATA, end=E.END, hz=30, extra=[(E.END-16, E.END+16)])

    def test_the_second_range_is_free_in_every_module(self):
        import re
        from pathlib import Path
        literal = re.compile(r'0x0?6[6-7][0-9A-Fa-f]{5}\b'); found = {}
        for path in sorted(Path(__file__).resolve().parent.glob('*.py')):
            if path.name.startswith('test_') or path.name == 'tag_plan_engine.py': continue
            for text in literal.findall(path.read_text(encoding='utf-8', errors='replace')):
                value = int(text, 16)
                if E.CODE2 <= value < E.END2: found.setdefault(path.name, set()).add(text)
        self.assertEqual(found, {})


class ProviderTests(unittest.TestCase):
    def test_android_clips_get_their_contact_events(self):
        from model_animations import BoneTransform
        import tag_rush_choreography as choreography
        tracks = {bone: [(0, BoneTransform(None, (0., 0., 0., 1.)))] for bone in range(0, 45)}
        raw = choreography._encode(100, tracks)
        out = providers.with_contacts(raw, providers.CONTACTS[354])
        self.assertEqual(C.first_hit_event(out), (72, providers.RIGHT_ARM))
        self.assertEqual(C.first_hit_event(out, 2), (85, providers.LEFT_ARM))
        self.assertIsNone(C.first_hit_event(out, 3))
        self.assertEqual(providers.source('android', 415), (102, 415, 30, 'android'))
        self.assertEqual(providers.source('special', 1112), (27, 1112, None, 'special'))
        self.assertIsNone(providers.source('android', 500))


if __name__ == '__main__':
    unittest.main()


class Engine3Tests(unittest.TestCase):
    """Phase 3: glowing balls (spheres, charge glows), the beam colour override, the camera trace."""
    def test_spheres_and_charge_glows_become_balls_that_never_outlive_the_scene(self):
        base = demo_plan()
        sphere = P.sphere(60, 120, [(60, P.Track(P.LEAD, 31, (0., -3., 0.))), (110, (0., -10., -30.))], [(60, 1.), (100, 4.)])
        beams = [c for c in base.cues if not c.verb.startswith('beam')]
        beams += P.beam('lead', 100, 130, 200, 1., color=(190, 110, 255), glow=P.GLOW_BOTH, size=2.)
        plan = demo_plan(cues=beams+[sphere])
        c = plan_fixture(plan); start(c); seen = {}; colors = set()
        while active(c) == 1:
            run(c, scene.STEP)
            for k in range(E.BALL_SLOTS):
                b = E.STATE+E.E['balls']+k*E.BALL_SIZE
                if c.u(b): seen.setdefault(c.u(b), []).append((ticks(c), c.fr(b+E.BALL['r']), c.u(b+E.BALL['bone'])))
                if c.u(b) == 2: colors.add(c.u(b+E.BALL['color']))
        self.assertIn(1, seen); self.assertIn(2, seen)
        radii = [r for _, r, _ in seen[1]]
        self.assertLess(radii[0], 1.5); self.assertAlmostEqual(max(radii), 4., places=3)
        self.assertEqual({bone for _, _, bone in seen[2]}, {31, 45})               # both palms glow
        self.assertEqual(colors, {190 | 110 << 8 | 255 << 16})                       # the plan's colour
        self.assertLessEqual(max(r for _, r, _ in seen[2]), 2.0001)                  # charge_size
        for k in range(E.BALL_SLOTS): self.assertEqual(c.u(E.STATE+E.E['balls']+k*E.BALL_SIZE), 0)

    def test_a_stage_object_between_subject_and_eye_brings_the_eye_forward(self):
        plan = demo_plan(); c = plan_fixture(plan)
        def trace(m):
            look = struct.unpack('<3f', m.read(m.r[5], 12)); eye = struct.unpack('<3f', m.read(m.r[6], 12))
            hit = tuple(l+(e-l)*.5 for l, e in zip(look, eye))
            if math.dist(look, eye) > 60.: m.write(m.r[4], struct.pack('<4f', *hit, 1.)); m.r[2] = 1
            else: m.r[2] = 0
            m.traced = (look, eye)
        c.callbacks[scene.A(0x23EC48)] = trace; start(c)
        while ticks(c) < 20: run(c, scene.STEP)
        look, eye = c.traced
        placed = c.cameras[-1][1][12:15]
        if math.dist(look, eye) > 60.: self.assertLess(math.dist(placed, look), .5*math.dist(look, eye)+.01)

    def test_a_tree_sphere_between_subject_and_eye_brings_the_eye_in_front_of_it(self):
        # tree canopies are not in the trace collision: only in the stage object's part[0] bounding sphere
        plan = demo_plan(); c = plan_fixture(plan); start(c)
        while ticks(c) < 20: run(c, scene.STEP)
        free = c.cameras[-1][1][12:15]
        stage, objs, part = c.u(scene.A(E.STAGE)), 0x01950100, 0x01950800
        centre = free                                                  # a canopy round the last eye position
        c.w(stage+0x44, 1); c.w(stage+0x48, objs)
        c.w(objs, 0); c.w(objs+0x0C, part); c.fw(part+0x0C, 8.)
        for k, v in enumerate(centre): c.fw(part+0x10+4*k, v)
        run(c, scene.STEP)
        moved = c.cameras[-1][1][12:15]
        self.assertGreater(math.dist(moved, free), 5.)                 # the eye left the canopy
        c.w(objs, 1); run(c, scene.STEP)                               # a broken tree is no obstacle
        self.assertLess(math.dist(c.cameras[-1][1][12:15], free), 5.)

    def test_a_scene_starting_under_a_tree_is_moved_clear_of_it(self):
        plain = plan_fixture(demo_plan()); start(plain)
        origin = struct.unpack('<3f', plain.read(scene.STATE+scene.S['origin'], 12))
        c = plan_fixture(demo_plan()); stage, objs, part = c.u(scene.A(E.STAGE)), 0x01950100, 0x01950800
        c.w(stage+0x44, 1); c.w(stage+0x48, objs); c.w(objs, 0); c.w(objs+0x0C, part); c.fw(part+0x0C, 60.)
        for k, v in enumerate((origin[0]+10., origin[1], origin[2])): c.fw(part+0x10+4*k, v)
        start(c); moved = struct.unpack('<3f', c.read(scene.STATE+scene.S['origin'], 12))
        self.assertAlmostEqual(moved[0], origin[0]-(60.+E.ANCHOR_CLEAR-10.), places=2)   # pushed away, clear by 40
        self.assertAlmostEqual(moved[2], origin[2], places=3)

    def test_no_beam_row_outlives_the_hand_back(self):
        c = plan_fixture(demo_plan()); start(c)
        while active(c) == 1: run(c, scene.STEP)
        import tag_rush_effects as effects
        self.assertTrue({effects.ROWS, effects.ROWS+effects.STRIDE} <= set(c.rowstops))

    def test_every_placed_angle_is_within_one_turn(self):
        # the object matrix is built with the VU0 rotation, which only holds within -pi..pi
        c = plan_fixture(demo_plan()); start(c)
        while active(c) == 1: run(c, scene.STEP)
        self.assertTrue(c.roots)
        for _, _, _, rotation in c.roots:
            for angle in rotation: self.assertLessEqual(abs(angle), math.pi+1e-4)
