"""Phase 3g: beam muzzles at the hands (tag_plan_engine.HANDPOINT against a Python reference on posed bone matrices,
the loader's `muzzle` names), soft glows (sphere `soft`), and the deep tint of a plan's beam colour."""
import math
import random
import struct
import unittest

import tag_plan as P
import tag_plan_engine as engine
import tag_plan_json
from test_tag_rush_camera import run
from test_tag_rush_scene import fixture

MODEL, MATRICES, OUT, AIM = 0x01400000, 0x01410000, 0x01420000, 0x01420040


def pose(c, points):
    """Bone b's world point (its matrix + 64) = points[b]; every other bone at the origin."""
    for b in range(60):
        p = MATRICES+b*128
        c.w(MODEL+3436+4*b, p)
        c.write(p+64, struct.pack('<3f', *points.get(b, (0., 0., 0.))))


def reference(points, mode, aim=None):
    centre = lambda first: tuple(sum(points[b][k] for b in range(first, first+9))/9 for k in range(3))
    R, L = centre(22), centre(36)
    if mode == 1: return R
    if mode == 2: return L
    mid = tuple((a+b)/2 for a, b in zip(R, L))
    if mode == 3: return mid
    if mode in (4, 5):
        first, wrist = (22, 21) if mode == 4 else (36, 35)
        return max((points[b] for b in range(first, first+9)), key=lambda p: math.dist(p, points[wrist]))
    if math.dist(R, L) < engine.HAND_TOGETHER*math.dist(R, points[21]): return mid
    if aim is None: return R
    return L if math.dist(L, aim) < math.dist(R, aim) else R


def hands(rng, apart):
    """Two posed hands: wrists 21 / 35, fingers 22..30 / 36..44 within 2 units of their wrist."""
    points = {}
    for wrist, first, x in ((21, 22, -apart/2), (35, 36, apart/2)):
        w = (x, -15.+rng.uniform(-1, 1), rng.uniform(-1, 1)); points[wrist] = w
        for b in range(first, first+9):
            points[b] = tuple(v+rng.uniform(-1., 1.)+(1.5 if k == 2 else 0.) for k, v in enumerate(w))
    points[31], points[45] = (40., 40., 40.), (-40., 40., 40.)      # clip markers far away: never used
    return points


class HandPointTests(unittest.TestCase):
    def setUp(self):
        self.c = fixture(); self.c.write(engine.HANDPOINT, engine.handpoint_code())

    def call(self, mode, aim=None):
        c = self.c; c.write(OUT, bytes(16))
        if aim is not None: c.write(AIM, struct.pack('<3f', *aim))
        c.r[4:8] = [MODEL, mode, OUT, AIM if aim is not None else 0]; run(c, engine.HANDPOINT)
        return c.r[2], struct.unpack('<4f', c.read(OUT, 16))

    def test_every_mode_matches_the_reference(self):
        rng = random.Random(7)
        for apart in (1.5, 3., 9., 14.):
            for _ in range(3):
                points = hands(rng, apart); pose(self.c, points)
                for mode in range(1, 7):
                    for aim in (None, (-30., -15., 20.), (30., -15., 20.)):
                        ok, got = self.call(mode, aim)
                        want = reference(points, mode, aim)
                        self.assertEqual(ok, 1)
                        self.assertLess(math.dist(got[:3], want), 1e-3, (apart, mode, aim, got, want))
                        self.assertEqual(got[3], 1.)

    def test_unknown_mode_or_unposed_model_is_refused(self):
        pose(self.c, hands(random.Random(1), 3.))
        self.assertEqual(self.call(0)[0], 0); self.assertEqual(self.call(7)[0], 0)
        self.c.w(MODEL+3436+4*25, 0)
        for mode in (1, 3, 4, 6): self.assertEqual(self.call(mode)[0], 0, mode)
        self.assertEqual(self.call(2)[0], 1)          # the left hand does not need finger 25


class MuzzleNameTests(unittest.TestCase):
    def beam(self, **extra):
        """The muzzle codes of two_ki's beams with `extra` written into each beam row."""
        import json
        import tag_plans
        plan = json.loads(tag_plans.path('two_ki').read_text(encoding='utf-8'))
        for row in plan['cues']:
            if row['cue'] == 'beam':
                row.pop('from_bone', None); row.update(extra)
        plan_obj, _ = tag_plan_json.load(plan)
        return sorted(set(c.args[3] for c in plan_obj.cues if c.verb == 'beam_aim'))

    def test_names(self):
        self.assertEqual(self.beam(), [P.MUZZLE['auto']])
        for name in P.MUZZLE: self.assertEqual(self.beam(muzzle=name), [P.MUZZLE[name]])
        self.assertEqual(self.beam(muzzle='marker', from_bone=45), [45])
        self.assertEqual(self.beam(from_bone=31), [P.MUZZLE['auto']])     # from_bone alone no longer picks a marker
        with self.assertRaises(P.PlanError): self.beam(muzzle='elbow')


class SoftGlowTests(unittest.TestCase):
    def test_soft_flag_rides_in_the_core_word(self):
        hard = P.sphere(0, 10, [(0, P.Track(0, 17, (0., 0., 0.)))], [(0, 3.)], (165, 75, 255), (50, 25, 85))
        soft = P.sphere(0, 10, [(0, P.Track(0, 17, (0., 0., 0.)))], [(0, 3.)], (165, 75, 255), (50, 25, 85), soft=True)
        self.assertEqual(soft.args[4], hard.args[4] | P.SOFT)
        self.assertEqual(hard.args[4] & P.SOFT, 0)

    def test_the_purple_comet_glows_fit_the_ball_slots(self):
        """Never more than engine.BALL_SLOTS glows at once (the comet has no beams, so no charge glows)."""
        import tag_plans
        for name in ('purple_comet', 'ssj4_final'):
            plan, _ = tag_plans.load(name)
            spheres = [(c.at, c.args[0]) for c in plan.cues if c.verb == 'sphere']
            glows = [c.at for c in plan.cues if c.verb == 'beam_charge']
            for t in range(plan.frames):
                live = sum(1 for a, b in spheres if a <= t < b) + sum(1 for a in glows if a <= t)
                self.assertLessEqual(live, engine.BALL_SLOTS, (name, t))


class DeepTintTests(unittest.TestCase):
    def test_a_plan_colour_tints_the_white_core(self):
        import tag_rush_colors as colors
        import tag_rush_effects as fx
        from test_tag_rush_colors import configured
        c = configured()
        c.write(engine.STATE, struct.pack('<I', engine.MAGIC)); c.w(engine.STATE+engine.E['color'], 220 | 28 << 8 | 24 << 16)
        c.r[4] = fx.ROWS; run(c, colors.APPLY)
        out = c.read(colors.STORAGE+colors.PALETTE+96, 12)
        white = tuple(out[:3]); grey = tuple(out[4:7]); sat = tuple(out[8:11])
        deep = lambda mn, ch: tuple((mn*180+127)//255 + (ch*k+127)//255 for k in (220, 28, 24))
        self.assertEqual(white, deep(255, 0))             # (255,255,255) keeps bright white core (180)
        self.assertEqual(grey, deep(50, 0))
        self.assertEqual(sat, deep(20, 200))
        self.assertGreater(sat[0], 3*sat[1])
        c.w(engine.STATE+engine.E['color'], 0); c.r[4] = fx.ROWS; run(c, colors.APPLY)
        self.assertEqual(c.read(colors.STORAGE+colors.PALETTE+96, 3), bytes((255, 255, 255)))   # profile colour: as before


class WeaponTests(unittest.TestCase):
    def test_weapon_cue_compiles_to_its_window(self):
        import tag_plan_compile as compiled
        cue = P.weapon(0, 'lead', 92)
        self.assertEqual((cue.verb, cue.role, cue.args), ('weapon', 0, (92,)))
        self.assertEqual(compiled.VERB['weapon'], 21)
        self.assertEqual(engine.T['weapon'], 112)
        self.assertLessEqual(engine.T['weapon']+4, 1 << engine.ROLE_SHIFT)


if __name__ == '__main__':
    unittest.main()
