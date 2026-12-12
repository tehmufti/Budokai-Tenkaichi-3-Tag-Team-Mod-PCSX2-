"""Phase 3i: the redone Launch and Blast (mixed_ki_partner / mixed_ki_lead) loads in the game: its ki-blast pops
(`burst` with `small`) become a quiet hit by the shooter (sound and damage, no melee spark) plus the game's own ki
blast explosion on the fighter they reach (a soft coloured pop anywhere else), the six balls fly as the shooter's own
ki blasts, the finisher stays the one big burst, the damage shares still add up to the whole budget."""
import json
import struct
import unittest

import tag_plan as P
import tag_plan_json
import tag_plans


class MixedKiTests(unittest.TestCase):
    def test_both_files_load_with_one_big_burst_and_the_full_budget(self):
        for name in ('mixed_ki_partner', 'mixed_ki_lead'):
            raw = json.loads(tag_plans.path(name).read_text(encoding='utf-8'))
            small = [c for c in raw['cues'] if c['cue'] == 'burst' and c.get('small')]
            self.assertEqual(len(small), 6, name)
            plan, _ = tag_plan_json.load(raw)
            self.assertEqual(sum(1 for c in plan.cues if c.verb == 'burst'), 1, name)
            shares = sum(c.args[1] for c in plan.cues if c.verb == 'hit') + sum(c.args[0] for c in plan.cues if c.verb == 'burst')
            self.assertAlmostEqual(shares, sum(c.get('share', 0) for c in raw['cues'] if c['cue'] in ('hit', 'burst')))
            self.assertAlmostEqual(shares, 100.)
            pops = [c for c in plan.cues if c.verb == 'fx' and c.args[0] == 'burst']
            self.assertEqual(len(pops), 6, name)
            self.assertEqual({c.role for c in pops}, {P.VICTIM}, name)
            self.assertEqual(sum(1 for c in plan.cues if c.verb == 'hit' and c.args[0] == P.QUIET), 6, name)
            flown = [c for c in plan.cues if c.verb == 'sphere' and c.role != P.VICTIM]
            self.assertEqual(len(flown), 6, name)
            self.assertEqual(len({c.role for c in flown}), 1, name)

    def test_a_dash_flares_the_fighters_aura_unless_the_plan_dresses_it(self):
        def auras(name, role):
            plan, _ = tag_plan_json.load(json.loads(tag_plans.path(name).read_text(encoding='utf-8')))
            self.assertFalse([c for c in plan.cues if c.verb == 'fx' and c.args[0].startswith('dash_')], name)
            return [(c.at, c.args[0], c.args[2]) for c in sorted(plan.cues, key=lambda c: c.at)
                    if c.verb == 'fx' and c.args[0].startswith('aura_') and c.role == role]
        # trail 0.6 .. 1.33 s (frames 36 .. 80 of the 60 a second clock): burst, then calm; the plan's own aura later
        self.assertEqual(auras('mixed_ki_lead', P.LEAD)[:2], [(36, 'aura_on', 1), (80, 'aura_on', 4)])
        level = [c.args[1] for c in tag_plan_json._dash_aura('lead', 36, 80, [], 400)]
        self.assertEqual(level, [tag_plan_json._bits(tag_plan_json.DASH_AURA_LEVEL), 0])
        # an aura the plan switched off before the dash is off again after it
        rows = [{'cue': 'aura', 'role': 'lead', 't0': 2, 't1': 10}]
        self.assertEqual([c.args[0] for c in tag_plan_json._dash_aura('lead', 36, 80, rows, 400)], ['aura_on', 'aura_off'])
        rows = [{'cue': 'aura', 'role': 'lead', 't0': 2, 't1': 60}]
        self.assertEqual([c.args[0] for c in tag_plan_json._dash_aura('lead', 36, 80, rows, 400)], ['aura_on', 'aura_on'])
        # Burter and Jeice fly in their own blue and red glows: the plan's look stays
        self.assertEqual([x for x in auras('purple_comet', P.LEAD) if x[2]], [])
        rows = [{'cue': 'trail', 'role': 'lead', 't0': 10, 't1': 40},
                {'cue': 'sphere', 'soft': True, 't0': 0, 't1': 9, 'at': {'actor': 'lead', 'bone': 17}, 'radius': 3}]
        self.assertFalse(tag_plan_json._own_glow('lead', 20, 80, rows))        # the glow ended before the dash
        rows[1]['t1'] = 30
        self.assertTrue(tag_plan_json._own_glow('lead', 20, 80, rows))
        self.assertFalse(tag_plan_json._own_glow('partner', 20, 80, rows))
        rows[1]['soft'] = False
        self.assertFalse(tag_plan_json._own_glow('lead', 20, 80, rows))        # a solid ball is not a body glow

    def test_a_pop_is_credited_to_the_fighter_whose_ki_ball_arrives(self):
        rows = [{"cue": "sphere", "t0": 10, "t1": 15, "at": [[10, {"actor": "lead", "bone": 45}], [14, {"actor": "victim", "bone": 17}]]},
                {"cue": "burst", "t": 14, "share": 3, "small": True, "radius": 5, "frames": 9, "color": [160, 208, 255]}]
        out = tag_plan_json._small_burst(rows[1], rows, 400, lambda w: None)
        hit = [c for c in out if c.verb == 'hit'][0]
        self.assertEqual((hit.at, hit.role, hit.args), (28, P.LEAD, (P.QUIET, 3.)))
        pop = [c for c in out if c.verb == 'fx'][0]
        self.assertEqual((pop.at, pop.role, pop.args[0], pop.args[3]), (28, P.VICTIM, 'burst', 1))
        self.assertAlmostEqual(struct.unpack('<f', struct.pack('<I', pop.args[2]))[0], 5/7., places=5)
        # away from a fighter's chest the pop stays the soft coloured ball
        rows[1]['at'] = {'actor': 'victim', 'bone': 17, 'offset': [0, 4, 0]}
        out = tag_plan_json._small_burst(rows[1], rows, 400, lambda w: None)
        pop = [c for c in out if c.verb == 'sphere'][0]
        self.assertTrue(pop.args[4] & P.SOFT)


if __name__ == '__main__':
    unittest.main()
