"""Plan format, the JSON schema loader and the plan compiler; no disc, no emulator."""
import json
import math
import os
import struct
import unittest
from unittest.mock import patch

import tag_plan as P
import tag_plan_compile as C
import tag_plan_json as J
import tag_plans
from test_tag_plan_engine import demo_plan, fake_clip


def schema_plan(**changes):
    """A small plan in the JSON schema (30 fps clock)."""
    data = {
        'name': 'sample', 'fps': 30, 'frames': 90, 'ground_y': 160, 'title': 'ignored', 'cast': {'lead': 3},
        'fighters': [
            {'role': 'victim', 'blend': 3, 'segments': [[175, 0, 22, 11], {'anim': 162, 'start': 0, 'end': 14, 'duration': 9, 'blend': 2},
                                                           {'anim': 198, 'start': 0, 'end': 19, 'duration': 70, 'loop': True}],
             'root': [{'t': 0, 'pos': [0, 0, 0], 'yaw': 0}, {'t': 40, 'pos': [0, -30, -60], 'yaw': 0, 'ease': 'out'},
                      {'t': 80, 'pos': [0, 'floor', -90], 'yaw': 0, 'ease': 'in'}]},
            {'role': 'lead', 'segments': [{'anim': 94, 'start': 4, 'end': 16, 'contact_at': 0, 'blend': 0, 'duration': 4},
                                          {'anim': 55, 'start': 0, 'end': 'end', 'contact_at': 7, 'contact_fit': True, 'duration': 9},
                                          {'anim': 'flight_idle', 'start': 0, 'end': 30, 'duration': 30},
                                          {'anim': 'beam_charge', 'start': 0, 'end': 24, 'duration': 24},
                                          {'anim': 'beam_fire', 'start': 0, 'end': 30, 'duration': 23}],
             'root': [{'t': 0, 'pos': [0, 0, 10], 'yaw': 180}, {'t': 20, 'pos': [0, 0, 4], 'yaw': 170, 'ease': 'smooth'},
                      {'t': 30, 'pos': [20, -10, 40], 'yaw': -170, 'cut': True}]},
            {'role': 'partner', 'segments': [{'anim': 13, 'start': 0, 'end': 36, 'duration': 36},
                                             {'anim': 57, 'bank': 101, 'start': 0, 'end': 12, 'contact_at': 6, 'duration': 12},
                                             {'anim': 'victory', 'start': 0, 'end': 60, 'duration': 42, 'pose': True}],
             'root': [{'t': 0, 'pos': [-38, -14, 70], 'yaw': 150}]}],
        'camera': [{'t': 0, 'eye': {'mid': ['lead', 'victim'], 'offset': [44, -8, 6]}, 'look': {'mid': ['lead', 'victim']}, 'fov': 40},
                   {'t': 30, 'eye': {'actor': 'lead', 'offset': [26, -10, 22]}, 'look': {'actor': 'victim', 'bone': 3}, 'ease': 'smooth'},
                   {'t': 30, 'eye': [60, -30, 40], 'look': {'actor': 'victim'}, 'cut': True, 'closeup': True, 'roll': 10}],
        'cues': [{'cue': 'hit', 't': 0, 'by': 'lead', 'bone': 15, 'on': 'victim', 'share': 0, 'heavy': True},
                 {'cue': 'hit', 't': 11, 'by': 'lead', 'bone': 21, 'on': 'victim', 'share': 40},
                 {'cue': 'hitstop', 't': 11, 'frames': 3}, {'cue': 'shake', 't': 11, 'strength': 2.5, 'frames': 8},
                 {'cue': 'sfx', 't': 12, 'id': 30}, {'cue': 'voice', 't': 20, 'role': 'lead', 'kind': 'shout'},
                 {'cue': 'aura', 'role': 'lead', 't0': 40, 't1': 80, 'color': [120, 180, 255]},
                 {'cue': 'vanish', 'role': 'partner', 't': 30, 'mode': 'out'}, {'cue': 'vanish', 'role': 'partner', 't': 36, 'mode': 'in'},
                 {'cue': 'beam', 'role': 'lead', 'charge': 44, 'fire': 67, 'stop': 88, 'scale': [1.0, 1.5], 'from_bone': 31,
                  'to': {'actor': 'victim', 'bone': 17}},
                 {'cue': 'burst', 't': 84, 'at': {'actor': 'victim', 'bone': 17}, 'radius': 40, 'share': 60},
                 {'cue': 'flash', 't': 84, 'frames': 15, 'color': '#FFF0C0', 'peak': 0.8}, {'cue': 'crash', 't': 86, 'role': 'victim'},
                 {'cue': 'sparkle', 't': 1}],
        'captions': [{'t0': 0, 't1': 30, 'text': 'beat 1'}]}
    data.update(changes)
    return data


class SchemaTests(unittest.TestCase):
    def test_the_30_fps_clock_becomes_source_frames_and_segments_run_back_to_back(self):
        plan, warnings = J.load(schema_plan())
        self.assertEqual(plan.frames, 180)
        lead, partner, victim = plan.actors
        self.assertEqual([s.at for s in lead.clips], [0, 8, 26, 86, 134])
        self.assertEqual([(s.kind, s.anim) for s in lead.clips], [('own', 94), ('own', 55), ('own', 395), ('own', 'beam_charge'), ('own', 'beam_fire')])
        self.assertEqual(lead.clips[2].fallback, 38)            # flight idle: the non-flyers' own clip, else the hover
        strike = lead.clips[1]
        self.assertEqual((strike.start, strike.end, strike.duration, strike.contact, strike.fit), (0., None, 18., 14., P.VICTIM))
        self.assertEqual((lead.clips[0].contact, lead.clips[0].blend, strike.blend), (0., 0, 8))
        self.assertEqual([(s.kind, s.bank, s.anim) for s in partner.clips], [('own', None, 13), ('donor', 101, 57), ('own', None, 386)])
        self.assertEqual([s.kind for s in victim.clips], ['own']*3)          # "common" clips play from the victim's own bank
        self.assertEqual((victim.clips[0].blend, victim.clips[1].blend, victim.clips[2].blend, victim.clips[2].loop), (0, 4, 6, True))
        self.assertFalse(plan.yaw_wrap)
        # everything the game cannot do yet is said, nothing is guessed
        for text in ('fov', 'heavy', 'aura "color"', "unknown cue 'sparkle'"):
            self.assertTrue(any(text in w for w in warnings), text)
        self.assertEqual(len(warnings), 4)

    def test_roots_follow_the_schema_rules(self):
        plan, _ = J.load(schema_plan())
        x, y, z, yaw, pitch, roll, floor = plan.root(P.LEAD, 20.)       # t = 10, half of a smooth move
        self.assertAlmostEqual(z, 7.); self.assertAlmostEqual(math.degrees(yaw), 175.)
        self.assertAlmostEqual(plan.root(P.LEAD, 59.9)[2], 4., places=2)  # a cut key holds the key before it...
        self.assertEqual(plan.root(P.LEAD, 60.)[:3], (20., -10., 40.))    # ...and teleports on its frame
        self.assertAlmostEqual(math.degrees(plan.root(P.LEAD, 60.)[3]), -170.)
        # "floor": the height becomes a weight on the real terrain, eased in
        self.assertEqual(plan.root(P.VICTIM, 160.)[6], 1.); self.assertEqual(plan.root(P.VICTIM, 160.)[1], 0.)
        half = plan.root(P.VICTIM, 120.)
        self.assertAlmostEqual(half[6], .25); self.assertAlmostEqual(half[1], -30.*.75)
        self.assertAlmostEqual(plan.position(P.VICTIM, 160.)[1], 160.)   # the nominal floor for offline checks
        self.assertEqual(plan.root(P.PARTNER, 100.)[:3], (-38., -14., 70.))

    def test_two_root_keys_on_one_frame_are_a_jump_on_that_frame(self):
        data = schema_plan()
        victim = data['fighters'][0]; assert victim['role'] == 'victim'
        victim['root'] = [{'t': 0, 'pos': [0, 0, 0], 'yaw': 0}, {'t': 20, 'pos': [0, 0, -10], 'yaw': 0},
                          {'t': 20, 'pos': [0, -6, -14], 'yaw': 0}, {'t': 40, 'pos': [0, -6, -34], 'yaw': 0}]
        plan, warnings = J.load(data); plan.validate()
        self.assertTrue(any('two root keys on t 20' in text for text in warnings))
        self.assertAlmostEqual(plan.root(P.VICTIM, 20.)[2], -5.)             # half way to the first of the two
        self.assertAlmostEqual(plan.root(P.VICTIM, 39.9)[2], -10., places=1)
        self.assertEqual(plan.root(P.VICTIM, 40.)[:3], (0., -6., -14.))        # the jump
        self.assertAlmostEqual(plan.root(P.VICTIM, 60.)[2], -24.)

    def test_camera_points_are_tracked_bones_plus_a_fixed_part(self):
        plan, _ = J.load(schema_plan())
        (eye, eye_bones), (look, look_bones), roll, fit = plan.camera_at(0.)
        self.assertEqual(eye, (44., -8., 6.)); self.assertEqual(eye_bones, {(0, 17): .5, (2, 17): .5})
        self.assertEqual(look_bones, {(0, 17): .5, (2, 17): .5}); self.assertEqual((roll, fit), (0., 1.))
        (eye, eye_bones), (look, look_bones), roll, fit = plan.camera_at(30.)     # half way, smooth
        self.assertAlmostEqual(eye_bones[0, 17], .75); self.assertAlmostEqual(eye_bones[2, 17], .25)
        self.assertAlmostEqual(look_bones[2, 3], .5)
        (eye, eye_bones), (look, look_bones), roll, fit = plan.camera_at(60.)     # the cut key on the same frame wins
        self.assertEqual((eye, eye_bones, look_bones), ((60., -30., 40.), {}, {(2, 17): 1.}))
        self.assertAlmostEqual(math.degrees(roll), 10.); self.assertEqual(fit, 0.)

    def test_voice_cues_name_lines_per_disc_and_keep_fighters_from_spamming(self):
        def voices(cues, **changes):
            data = schema_plan(**changes); data['cues'] = [c for c in data['cues'] if c['cue'] != 'voice']+cues
            plan, warnings = J.load(data)
            return [(c.at, c.role, c.args) for c in plan.cues if c.verb == 'voice'], [w for w in warnings if 'voice' in w]
        call = {'bt3': {'3': 91, '22': 92}, 'bt4': {'22': 91}}
        cues = [{'cue': 'voice', 't': 0, 'role': 'lead', 'kind': 'exert', 'line': 78},
                {'cue': 'voice', 't': 20, 'role': 'partner', 'kind': 'shout', 'line': 80, 'named': call},
                {'cue': 'voice', 't': 40, 'role': 'victim', 'kind': 'exert', 'named': {'bt4': {'5': 83}}}]
        for disc, named in (('bt3', ((3, 91), (22, 92))), ('bt4', ((22, 91),))):
            with patch.object(J, 'DISC', disc):
                got, warned = voices(cues)
            self.assertEqual(got[:2], [(0, 0, (0, 78, (), 0)), (40, 1, (1, 80, named, 0))]); self.assertFalse(warned)
            # a call this disc's cast does not have and no line: no cue at all (no talking face either)
            self.assertEqual(len(got), 2 if disc == 'bt3' else 3)
        # one fighter within 1.5 s, the same line twice in a row, two lines starting together: left out
        got, warned = voices([{'cue': 'voice', 't': 0, 'role': 'lead', 'line': 78},
                              {'cue': 'voice', 't': 30, 'role': 'lead', 'line': 79},
                              {'cue': 'voice', 't': 50, 'role': 'lead', 'line': 78},
                              {'cue': 'voice', 't': 60, 'role': 'partner', 'line': 69},
                              {'cue': 'voice', 't': 100, 'role': 'lead', 'line': 79},
                              {'cue': 'voice', 't': 105, 'role': 'partner', 'line': 70}], frames=240)
        self.assertEqual([(at, line) for at, _, (_, line, _, _) in got], [(0, 78), (120, 69), (200, 79)])
        self.assertEqual(len(warned), 3)
        with self.assertRaises(P.PlanError): P.voice(0, 'lead', 0, 30)                 # not a character voice line
        with self.assertRaises(P.PlanError): P.voice(0, 'lead', 1, 0, ((3, 97),))     # not a technique call

    def test_cues_map_to_the_player_verbs(self):
        plan, _ = J.load(schema_plan())
        by_verb = {}
        for cue in plan.cues: by_verb.setdefault(cue.verb, []).append(cue)
        self.assertEqual([(c.at, c.role, c.args) for c in by_verb['hit']], [(0, 0, (15, 0.)), (22, 0, (21, 40.))])
        self.assertEqual(by_verb['hitstop'][0].args, (6,)); self.assertEqual(by_verb['shake'][0].args, (2.5, 16))
        self.assertEqual(by_verb['voice'][0].args, (1, 80, (), 0))     # an older cue: the generic shout line
        self.assertEqual([(c.at, c.args[0]) for c in by_verb['fx']],
                         [(60, 'vanish_out'), (72, 'vanish_in'), (80, 'aura_on'), (88, 'aura_on'), (134, 'aura_on'),
                          (150, 'aura_on'), (160, 'aura_off'), (172, 'crash')])
        # the charged beam's aura flare: the burst start at the charge, the peak at the fire, the calm 16 frames on
        self.assertEqual([c.args[2] for c in by_verb['fx'] if c.args[0] == 'aura_on'], [0, 1, 3, 4])
        self.assertEqual([(c.verb, c.at) for c in plan.cues if c.verb.startswith('beam')],
                         [('beam_charge', 88), ('beam_scale', 88), ('beam_aim', 88), ('beam_fire', 134), ('beam_scale', 134),
                          ('beam_stop', 176)])
        aim = next(c for c in plan.cues if c.verb == 'beam_aim')
        # from_bone alone no longer picks the clip's marker: the beam starts at the hands (automatic muzzle)
        self.assertEqual(aim.args, ((P.VICTIM, 17, (0., 0., 0.)), 0, False, P.MUZZLE['auto'], 46))
        burst = next(c for c in plan.cues if c.verb == 'burst')
        self.assertEqual(burst.args, (60., 40., (P.VICTIM, 17, (0., 0., 0.))))
        self.assertEqual(by_verb['flash'][0].args, (0xFFF0C0, .8, 30, None))
        self.assertEqual(plan.damage_shares(), ((22, 4000), (168, 10000)))

    def test_a_segment_that_starts_at_the_end_holds_the_last_frame(self):
        data = schema_plan(); data['fighters'][1]['segments'][2] = {'anim': 55, 'start': 'end', 'end': 'end', 'duration': 30}
        plan, _ = J.load(data)
        held = plan.actors[P.LEAD].clips[2]
        self.assertEqual((held.anim, held.start, held.end, held.duration), (55, P.CLIP_END, None, 60.))
        self.assertEqual([s.at for s in plan.actors[P.LEAD].clips], [0, 8, 26, 86, 134])
        data['fighters'][1]['segments'][2]['end'] = 10
        with self.assertRaisesRegex(P.PlanError, 'holds the last frame'): J.load(data)

    def test_refusals(self):
        for change, message in ((dict(fps=60), '30 fps'), (dict(frames=45.5, cues=[{'cue': 'burst', 't': 10, 'share': 100}]), 'even number')):
            with self.assertRaisesRegex(P.PlanError, message): J.load(schema_plan(**change))
        broken = schema_plan(); broken['fighters'][1]['segments'][2] = {'anim': 'special:1199', 'duration': 30, 'end': 30}
        with self.assertRaisesRegex(P.PlanError, 'no provider clip'): J.load(broken)
        broken = schema_plan(); broken['fighters'][1]['segments'][2] = {'anim': 55, 'end': 'hit2+4', 'start': 'hit+1', 'duration': 30}
        with self.assertRaisesRegex(P.PlanError, 'different hits'): J.load(broken)
        broken = schema_plan(); broken['fighters'][1]['segments'][1].pop('contact_at')
        with self.assertRaisesRegex(P.PlanError, 'contact_fit needs contact_at'): J.load(broken)
        broken = schema_plan(); broken['cues'].append({'cue': 'sfx', 't': 3, 'id': 99})
        with self.assertRaisesRegex(P.PlanError, 'not been reviewed'): J.load(broken)
        broken = schema_plan(); broken['cues'] = [c for c in broken['cues'] if c['cue'] not in ('hit', 'burst')]
        with self.assertRaisesRegex(P.PlanError, 'damage share'): J.load(broken)
        with self.assertRaisesRegex(P.PlanError, 'inside what it looks at'):
            J.load(schema_plan(camera=[{'t': 0, 'eye': {'actor': 'victim'}, 'look': {'actor': 'victim'}}]))


class CompileTests(unittest.TestCase):
    def build(self, plan, hz=30, variant=1):
        return C.build(None, {variant: plan}, base=0x06E29000, end=0x06E60000, hz=hz, clip_reader=fake_clip,
                       donor_models={3: 0x06D26000}, skeleton_reader=lambda character: {'rows': (), 'height': .9})

    def read(self, pack, address, size):
        base, data = pack['blocks'][0]
        return data[address-base:address-base+size]

    def test_tables_are_sampled_on_the_actor_tick(self):
        plan, _ = J.load(schema_plan())
        for hz, ticks in ((30, 90), (25, 75)):
            pack = self.build(plan, hz); info = pack['plans']['1']
            self.assertEqual((info['frames'], info['ticks']), (180, ticks))
            record = self.read(pack, info['address'], C.PLAN_SIZE)
            magic, frames, total, samples, flags = struct.unpack_from('<5I', record)
            self.assertEqual((magic, frames, total, samples), (C.PLAN_MAGIC, 180, ticks, ticks+1))
            roots = struct.unpack_from('<3I', record, C.P['roots'])
            row = struct.unpack('<3f4H', self.read(pack, roots[P.VICTIM]+C.ROOT_ROW*(ticks//2), C.ROOT_ROW))
            x, y, z, yaw, pitch, roll, floor = plan.root(P.VICTIM, (ticks//2)*60./hz)
            for a, b in zip(row[:3], (x, y, z)): self.assertAlmostEqual(a, b, places=4)
            self.assertAlmostEqual(row[3]*C.ANGLE_UNIT-math.pi, yaw, places=3)
            self.assertAlmostEqual(row[6]*C.WEIGHT_UNIT, floor, places=4)
            header = struct.unpack_from('<4I', pack['blocks'][0][1])
            self.assertEqual(header, (C.MAGIC, C.REVISION, hz, C.SLOTS))
            self.assertEqual(struct.unpack_from('<I', pack['blocks'][0][1], C.H['plans']+4)[0], info['address'])
            camera = struct.unpack_from('<I', record, C.P['camera'])[0]
            first = self.read(pack, camera, C.CAMERA_ROW)
            self.assertEqual(struct.unpack_from('<3f', first, C.CR['eye']), (44., -8., 6.))
            self.assertEqual(struct.unpack_from('<6H', first, C.CR['eye_bones']),
                             (0 | 17 << 8, 16384, 2 | 17 << 8, 16384, C.NO_BONE, 0))
            self.assertEqual(struct.unpack_from('<3H', first, C.CR['cos']), (65534, 32767, 32768))

    def test_segment_rows_carry_time_mapping_stand_ins_and_fits(self):
        plan, _ = J.load(schema_plan()); pack = self.build(plan); info = pack['plans']['1']
        record = self.read(pack, info['address'], C.PLAN_SIZE)
        tracks = struct.unpack_from('<3I', record, C.P['tracks']); counts = struct.unpack_from('<3I', record, C.P['counts'])
        self.assertEqual(counts, (7, 3, 3))                       # two own strikes each bring a donor stand-in row
        def row(role, index): return self.read(pack, tracks[role]+C.SEGMENT_ROW*index, C.SEGMENT_ROW)
        def field(data, name, kind='I'): return struct.unpack_from('<'+kind, data, C.G[name])[0]
        strike, stand_in = row(0, 2), row(0, 3)
        self.assertEqual((field(strike, 'at'), field(strike, 'kind'), field(strike, 'a')), (8, C.OWN, 55))
        self.assertEqual(field(strike, 'flags'), C.CONTACT | C.FIT | P.VICTIM << 8)
        self.assertEqual((field(strike, 'end', 'f'), field(strike, 'duration', 'f'), field(strike, 'contact', 'f')), (-1., 18., 14.))
        self.assertEqual((field(strike, 'atc'), field(strike, 'rel0'), field(strike, 'rel1')), (22, 26, 86))
        self.assertEqual((field(stand_in, 'kind'), field(stand_in, 'flags')), (C.DONOR, C.CONTACT | C.FIT | C.FALLBACK | P.VICTIM << 8))
        self.assertEqual((field(stand_in, 'hit', 'f'), field(stand_in, 'end', 'f'), field(stand_in, 'bone')), (7., 30., 35))
        self.assertEqual(field(stand_in, 'b'), 0x06D26000)           # the bind model another pack already holds
        self.assertEqual(field(row(0, 0), 'flags'), C.CONTACT)       # contact_at 0: the segment starts on the hit frame
        alias = row(0, 5)
        self.assertEqual((field(alias, 'flags'), field(alias, 'alias', 'i')), (C.ALIAS, -2))
        self.assertAlmostEqual(field(row(2, 1), 'rate', 'f'), 60./(4*30))
        self.assertEqual(field(row(2, 2), 'flags'), C.LOOP)
        donor = row(1, 1)
        self.assertEqual((field(donor, 'kind'), field(donor, 'flags')), (C.DONOR, C.CONTACT))
        # each donor animation is packed once, pinned: root bone at the donor bind, body bone height only
        self.assertEqual(sorted((c['character'], c['animation']) for c in pack['clips']), [(3, 55), (3, 94), (101, 57)])
        from model_animations import AnimationClip, decompress_animation
        clip = pack['clips'][0]
        decoded = AnimationClip.from_decoded(0, decompress_animation(self.read(pack, clip['address'], clip['size'])))
        tracks_by_bone = {t.bone_id: t for t in decoded.tracks}
        self.assertEqual({k.translation for k in tracks_by_bone[0].keys}, {(0., 0., 0.)})
        self.assertEqual({k.translation[0::2] for k in tracks_by_bone[2].keys}, {(0., 0.)})
        self.assertEqual(decoded.flags >> 8, 0)                       # no gameplay events travel with the pose

    def test_cue_rows_and_flash_tables(self):
        plan, _ = J.load(schema_plan()); pack = self.build(plan, hz=25); info = pack['plans']['1']
        record = self.read(pack, info['address'], C.PLAN_SIZE)
        cues, count = struct.unpack_from('<2I', record, C.P['cues'])
        rows = [struct.unpack('<8I', self.read(pack, cues+C.CUE_ROW*i, C.CUE_ROW)) for i in range(count)]
        self.assertEqual([r[0] for r in rows], sorted(r[0] for r in rows))
        flash = next(r for r in rows if r[1] == C.VERB['flash'])
        self.assertEqual(flash[3], C.gs_color(0xFFF0C0)); self.assertEqual(flash[5], C.ticks(30, 25))
        table = self.read(pack, flash[4], flash[5]+1)
        self.assertEqual(max(table), round(128*.8)); self.assertEqual(table[-1], 0)
        charge = next(r for r in rows if r[1] == C.VERB['beam_charge'])
        self.assertEqual(charge[3], C.ticks(176-88, 25))
        self.assertEqual(info['damage_rows'], [[0, 22, 4000], [0, 168, 10000]])
        self.assertEqual(C.flash_alphas(.25, 36, None, 30)[:5], bytes((0, 5, 16, 27, 32)))

    def test_python_plans_compile_too_and_the_pack_is_reproducible(self):
        plan = demo_plan()
        first, second = self.build(plan), self.build(plan)
        self.assertEqual(first['sha256'], second['sha256']); self.assertEqual(first['blocks'], second['blocks'])
        self.assertNotEqual(self.build(demo_plan(ground_y=150.))['sha256'], first['sha256'])
        with self.assertRaisesRegex(C.CompileError, 'reservation'):
            C.build(None, {1: plan}, base=0x06E29000, end=0x06E29400, hz=30, clip_reader=fake_clip,
                    skeleton_reader=lambda character: {'rows': (), 'height': .9})

    def test_limbs_and_attach_compile_into_pack(self):
        data = schema_plan()
        data['fighters'][0]['segments'][0] = {'anim': 175, 'start': 0, 'end': 22, 'duration': 11, 'limbs': {'3': [17, [0, 1, 0]]}}
        data['cues'].append({'cue': 'attach', 't0': 2, 't1': 10, 'role': 'victim', 'bone': 21, 'to': 'lead', 'at': 45})
        plan, _ = J.load(data)
        self.assertEqual(plan.actors[P.VICTIM].clips[0].limbs, ((3, 17, (0., 1., 0.)),))
        pack = self.build(plan, hz=30)
        record = self.read(pack, pack['plans']['1']['address'], C.PLAN_SIZE)
        limbs_root = struct.unpack_from('<I', record, C.P['limbs'])[0]
        self.assertNotEqual(limbs_root, 0)
        self.assertNotEqual(struct.unpack('<3I', self.read(pack, limbs_root, 12))[P.VICTIM], 0)
        cues, count = struct.unpack_from('<2I', record, C.P['cues'])
        rows = [struct.unpack('<8I', self.read(pack, cues+C.CUE_ROW*i, C.CUE_ROW)) for i in range(count)]
        attach = next(r for r in rows if r[1] == C.VERB['attach'])
        rec = struct.unpack('<8I3f', self.read(pack, attach[3], 44))
        self.assertEqual((attach[2], rec[4], rec[5], rec[6], rec[1]), (P.VICTIM, P.LEAD, 21, 45, 10))


class SwitchTests(unittest.TestCase):
    def test_no_plan_is_active_unless_the_switch_names_one(self):
        with patch.dict(os.environ, {tag_plans.ENV: 'none'}):
            import tag_rush_assets as assets
            import tag_rush_choreography as choreography
            self.assertEqual(tag_plans.active(), {})
            # (a disc with paired variants lists them after these five)
            self.assertEqual([len(assets.timeline(name)) for name in choreography.VARIANTS][:5], [6, 9, 8, 8, 5])
            self.assertEqual(len(choreography.records('two_melee')), 9)
            self.assertIsNone(tag_plans.build('unused.iso'))

    def test_the_environment_switch_turns_one_variant_into_a_plan_phase(self):
        import tag_rush_assets as assets
        import tag_rush_choreography as choreography
        with patch.dict(os.environ, {tag_plans.ENV: 'two_melee=showreel'}):
            self.assertEqual(tag_plans.active(), {'two_melee': 'showreel'})
            plan = tag_plans.active_plan('two_melee')
            phases = assets.timeline('two_melee')
            self.assertEqual(len(phases), 1)
            self.assertEqual((phases[0].source_frames, phases[0].roles), (plan.frames, (None, None, None)))
            self.assertTrue(phases[0].flags & assets.PLAN and phases[0].flags & assets.CUSTOM_FINISHER)
            self.assertEqual(choreography.records('two_melee'), [(1, 1, 0, 0, choreography.ZERO, choreography.ZERO, choreography.ZERO)])
            self.assertEqual(choreography.phase_contacts('two_melee', 0), ())
            self.assertEqual(len(assets.timeline('two_ki')), 6)           # every other variant keeps its phases
            self.assertEqual(assets.native_placements('two_melee', phases), ((0., 0., 0., 0.),))
            signature = tag_plans.signature()
        with patch.dict(os.environ, {tag_plans.ENV: 'none'}): self.assertNotEqual(tag_plans.signature(), signature)
        with patch.dict(os.environ, {tag_plans.ENV: 'nonsense'}):
            with self.assertRaises(ValueError): tag_plans.active()

    def test_every_plan_file_in_the_tree_loads(self):
        for path in sorted(tag_plans.FOLDER.glob('*.json')):
            with self.subTest(path.name):
                plan, warnings = tag_plans.load(path.stem)
                self.assertGreaterEqual(plan.frames, 120)
                for hz in (30, 25): self.assertEqual(len(C.root_table(plan, 0, hz)), C.ROOT_ROW*C.samples(plan, hz))


if __name__ == '__main__': unittest.main()
