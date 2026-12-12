"""Phase 3f: the full nelson's `grip` cue (tag_plan_engine.GRIPSTEP against a Python reference) and the Special Beam
Cannon plans' revision 3 shape."""
import math
import struct
import unittest

import tag_plan as P
import tag_plan_engine as engine
import tag_rush_scene as scene
from test_tag_rush_camera import run
from test_tag_rush_scene import fixture

HOLDER, HELD, MATRICES = 0x01400000, 0x01440000, 0x01480000


def pose(c, model, points, base):
    for b in range(60):
        c.w(model+3436+4*b, base+b*128)
        c.write(base+b*128+64, struct.pack('<3f', *points.get(b, (0., 0., 0.))))


def reference(h, v, old):
    head_chest = math.dist(v[47], v[17])
    back = [h[17][0]-v[17][0], 0., h[17][2]-v[17][2]]; n = math.hypot(back[0], back[2])
    back = [x*engine.GRIP_BACK*head_chest/n for x in back]
    target = [v[17][k]+engine.GRIP_NECK*(v[47][k]-v[17][k])+back[k] for k in range(3)]
    wrists = [(h[21][k]+h[35][k])/2 for k in range(3)]
    out = []
    for k in range(3):
        x = old[k]+engine.GRIP_GAIN*(target[k]-wrists[k])
        out.append(max(-engine.GRIP_LIMIT, min(engine.GRIP_LIMIT, x)))
    return out


class GripTests(unittest.TestCase):
    def setUp(self):
        c = self.c = fixture(); c.write(engine.GRIPSTEP, engine.gripstep_code())
        c.write(engine.STATE, bytes(engine.STATE_SIZE))
        c.w(scene.ROWS+2*scene.STRIDE+scene.R['model'], HELD)
        G = engine.E['grip']
        c.w(engine.STATE+G+engine.GRIP['by'], 0); c.w(engine.STATE+G+engine.GRIP['on'], 2)

    def offset(self):
        G = engine.E['grip']
        return struct.unpack('<3f', self.c.read(engine.STATE+G+engine.GRIP['x'], 12))

    def step(self, until):
        c = self.c; c.w(engine.STATE+engine.E['grip']+engine.GRIP['until'], until); c.w(scene.STATE+scene.S['ticks'], 10)
        c.r[4:6] = [0, HOLDER]; run(c, engine.GRIPSTEP)

    def test_a_taller_victim_lifts_the_holder_and_a_shorter_one_drops_him(self):
        h = {17: (0., -14., -8.), 21: (-1., -16., -2.), 35: (1., -16., -2.)}
        for head_y, sign in ((-26., -1), (-12., 1)):              # Y is down: -26 = a tall victim, -12 = a short one
            self.setUp(); pose(self.c, HOLDER, h, MATRICES); v = {17: (0., head_y+6., 0.), 47: (0., head_y, 0.)}
            pose(self.c, HELD, v, MATRICES+0x4000)
            self.step(100); got = self.offset(); want = reference(h, v, (0., 0., 0.))
            for k in range(3): self.assertAlmostEqual(got[k], want[k], places=4)
            self.assertEqual(math.copysign(1, got[1]), sign)

    def test_the_shift_is_limited_and_eases_out_after_the_window(self):
        h = {17: (0., -14., -8.), 21: (-1., 40., -2.), 35: (1., 40., -2.)}
        v = {17: (0., -20., 0.), 47: (0., -26., 0.)}
        pose(self.c, HOLDER, h, MATRICES); pose(self.c, HELD, v, MATRICES+0x4000)
        for _ in range(20): self.step(100)
        self.assertAlmostEqual(self.offset()[1], -engine.GRIP_LIMIT, places=4)
        self.step(5); self.assertAlmostEqual(self.offset()[1], -engine.GRIP_LIMIT*engine.GRIP_EASE, places=4)

    def test_cue_compiles(self):
        import tag_plan_compile as compiled
        cue = P.grip(48, 'lead', 'victim', 372)
        self.assertEqual((cue.verb, cue.role, cue.args), ('grip', 0, (372, 2)))
        self.assertEqual(compiled.VERB['grip'], 22)
        self.assertLessEqual(engine.E['grip']+32, engine.STATE_SIZE)
        self.assertLessEqual(engine.STATE+engine.STATE_SIZE, engine.HEAD)


class PlanTests(unittest.TestCase):
    def test_special_beam_cannon_plans(self):
        """The approved rework (plan revision 5, 298 frames): the hold is the `nelson` cue (tag_plan_nelson), the
        root-fit `grip` cue is no longer in these plans (its routine stays for any plan that asks for it); the
        damage is three blows and the pierce, 8 + 6 + 10 + 76."""
        import tag_plans
        for name in ('early_goku_piccolo', 'early_goku_piccolo_piccolo_lead'):
            plan, _ = tag_plans.load(name)
            self.assertEqual(plan.frames, 2*298)
            self.assertEqual([c for c in plan.cues if c.verb == 'grip'], [])
            holds = [c for c in plan.cues if c.verb == 'nelson']
            self.assertEqual([(c.at, c.role, c.args) for c in holds], [(60, 0, (84, 408, 2))])
            self.assertEqual([c.args[1] for c in plan.cues if c.verb == 'hit'], [8., 6., 10., 76.])


if __name__ == '__main__':
    unittest.main()
