"""The approved full nelson (tag_plan_nelson): the cue row's body pick and the per-tick chest attach against a Python
reference, the attach table per tick rate, and the plan loader / baked data agreement."""
import math
import random
import struct
import unittest

import tag_plan as P
import tag_plan_compile as compiled
import tag_plan_engine as engine
import tag_plan_json as loader
import tag_plan_nelson as nelson
import tag_plan_nelson_data as data
import tag_plan_providers as providers
import tag_rush_scene as scene
from native_map import A
from test_tag_rush_camera import run
from test_tag_rush_scene import fixture

HOLDER, HELD, NODES, RECORD, TABLE, BODIES, TRACK = 0x01400000, 0x01440000, 0x01480000, 0x014C0000, 0x014C1000, 0x014C2000, 0x014C3000
RETURN_ONE = struct.pack('<3I', 0x24020001, 0x03E00008, 0)            # li v0, 1; jr ra; nop


def rotation(seed):
    r = random.Random(seed); q = [r.uniform(-1, 1) for _ in range(4)]; n = math.sqrt(sum(v*v for v in q))
    return matrix([v/n for v in q])


def matrix(q):
    x, y, z, w = q
    return [[1-2*(y*y+z*z), 2*(x*y-z*w), 2*(x*z+y*w)], [2*(x*y+z*w), 1-2*(x*x+z*z), 2*(y*z-x*w)],
            [2*(x*z-y*w), 2*(y*z+x*w), 1-2*(x*x+y*y)]]


def mm(a, b): return [[sum(a[i][k]*b[k][j] for k in range(3)) for j in range(3)] for i in range(3)]
def tr(a): return [[a[j][i] for j in range(3)] for i in range(3)]
def mv(a, v): return [sum(a[i][k]*v[k] for k in range(3)) for i in range(3)]


def node(c, model, bone, at, rot, pos, quat=(0., 0., 0., 1.), scale=1.):
    """A posed node: rows 16 / 32 / 48 = the bone's axes in the world (the columns of `rot`), 64 = its position."""
    c.w(model+3436+4*bone, at)
    for j in range(3): c.write(at+16+16*j, struct.pack('<4f', *(rot[i][j]*scale for i in range(3)), 0.))
    c.write(at+64, struct.pack('<4f', *pos, 1.)); c.write(at+160, struct.pack('<4f', *quat))


class AttachTests(unittest.TestCase):
    def setUp(self):
        c = self.c = fixture()
        for at, code in nelson.pieces(): c.write(at, code)
        for at in (engine.ROOT, A(0x24E2B0), A(0x24E3F8)): c.write(at, RETURN_ONE)
        c.write(engine.STATE, bytes(engine.STATE_SIZE)); c.w(engine.STATE+engine.E['magic'], engine.MAGIC)
        c.w(scene.ROWS+0*scene.STRIDE+scene.R['model'], HOLDER); c.w(scene.ROWS+2*scene.STRIDE+scene.R['model'], HELD)

    def state(self, name): return self.c.u(engine.STATE+engine.E['nel']+nelson.N[name])
    def shift(self): return struct.unpack('<3f', self.c.read(engine.STATE+engine.E['grip']+engine.GRIP['x'], 12))

    def record(self, classes=2, bodies=((1, (.5, -.25, 2.)), (0, (0., 0., 0.)), (7, (1., 1., 1.)))):
        c = self.c
        rows = b''.join(struct.pack('<4I', 0x02000000+16*i, 0x02100000+16*i, TABLE+0x400*i, 0) for i in range(classes))
        body = b''.join(struct.pack('<I3f', k, *trim) for k, trim in bodies)+struct.pack('<I3f', 0, 0., 0., 0.)
        c.write(BODIES, body)
        c.write(RECORD, struct.pack('<8I', 42, 162, classes, 2, TRACK+8, TRACK+0x100+8, BODIES, len(bodies))+rows)
        c.write(TRACK, bytes(0x200))
        cue = RECORD+0x800; c.write(cue, struct.pack('<8I', 60, compiled.VERB['nelson'], 0, RECORD, 0, 0, 0, 0))
        return cue

    def start(self, character):
        c = self.c; cue = self.record(); c.w(scene.ROWS+2*scene.STRIDE+scene.R['character'], character)
        c.r[4] = cue; run(c, nelson.START)

    def test_the_cue_row_takes_the_victims_body_row_and_points_both_segments_at_its_class(self):
        self.start(0); c = self.c
        self.assertEqual(self.state('cls'), 1); self.assertEqual(self.state('table'), TABLE+0x400)
        self.assertEqual((c.u(TRACK+8), c.u(TRACK+0x100+8)), (0x02000010, 0x02100010))
        self.assertEqual(struct.unpack('<3f', c.read(engine.STATE+engine.E['nel']+nelson.N['dx'], 12)), (.5, -.25, 2.))
        self.assertEqual((self.state('start'), self.state('count'), self.state('on')), (42, 162, 2))
        G = engine.STATE+engine.E['grip']
        self.assertEqual((c.u(G+engine.GRIP['by']), c.u(G+engine.GRIP['on']), c.u(G+engine.GRIP['until'])), (0, nelson.GRIP_ON, 0x7FFFFFFF))

    def test_an_unknown_roster_id_or_class_falls_back_to_the_first_class_untrimmed(self):
        self.start(150)                                    # past the table: the default row
        self.assertEqual((self.state('cls'), self.state('table')), (0, TABLE))
        self.assertEqual(self.c.u(TRACK+8), 0x02000000)
        self.setUp(); self.start(2)                        # a class the record does not hold
        self.assertEqual((self.state('cls'), self.state('table')), (0, TABLE))

    def test_gripstep_leaves_the_attach_shift_alone(self):
        self.start(0); c = self.c; c.write(engine.GRIPSTEP, engine.gripstep_code())
        c.write(engine.STATE+engine.E['grip']+engine.GRIP['x'], struct.pack('<3f', 1., 2., 3.))
        c.w(scene.STATE+scene.S['ticks'], 500)
        for bone in (17, 21, 35): node(c, HOLDER, bone, NODES+bone*0x100, rotation(1), (1., 2., 3.))
        c.r[4:6] = [0, HOLDER]; run(c, engine.GRIPSTEP)
        self.assertEqual(self.shift(), (1., 2., 3.))

    def attach(self, tick, row, trim=(0., 0., 0.), scale=1., seed=5, old=(0., 0., 0.)):
        """One STEP: returns (victim chest rotation, position, holder bone 0 rotation, position, his local quaternion
        before and after)."""
        c = self.c; r = random.Random(seed)
        rv, r0 = rotation(seed), rotation(seed+1); pv = [r.uniform(-50, 50) for _ in range(3)]; p0 = [r.uniform(-50, 50) for _ in range(3)]
        q = [r.uniform(-1, 1) for _ in range(4)]; n = math.sqrt(sum(v*v for v in q)); q = [v/n for v in q]
        node(c, HELD, 17, NODES, rv, pv, scale=scale); node(c, HOLDER, 0, NODES+0x400, r0, p0, q)
        N = engine.STATE+engine.E['nel']; G = engine.STATE+engine.E['grip']
        c.w(N+nelson.N['table'], TABLE); c.w(N+nelson.N['start'], 42); c.w(N+nelson.N['count'], 162); c.w(N+nelson.N['on'], 2)
        c.write(N+nelson.N['dx'], struct.pack('<3f', *trim)); c.w(G+engine.GRIP['by'], 0)
        c.write(G+engine.GRIP['x'], struct.pack('<3f', *old))
        c.write(TABLE+(tick-42)*nelson.ATTACH_ROW, struct.pack('<12f', *row))
        c.w(scene.STATE+scene.S['ticks'], tick); run(c, nelson.STEP)
        return rv, pv, r0, p0, q, struct.unpack('<4f', c.read(NODES+0x400+160, 16))

    def test_the_holders_bone_0_lands_on_the_rows_place_in_the_victims_chest_frame(self):
        for seed, scale in ((5, 1.), (9, 1.), (14, 1.35)):
            self.setUp(); rel = rotation(seed+40); pos = (1.5, -2.25, 3.)
            row = (*pos, *(rel[i][0] for i in range(3)), *(rel[i][1] for i in range(3)), *(rel[i][2] for i in range(3)))
            rv, pv, r0, p0, q, q2 = self.attach(100, row, trim=(.25, 0., -.5), scale=scale, seed=seed, old=(2., -1., .5))
            self.assertEqual(self.c.r[2], 1)
            want = [pv[i]+mv(rv, [pos[0]+.25, pos[1], pos[2]-.5])[i] for i in range(3)]
            got = [p0[i]+self.shift()[i]-(2., -1., .5)[i] for i in range(3)]         # ROOT adds the shift's change
            for a, b in zip(got, want): self.assertAlmostEqual(a, b, places=3)
            # the new local rotation = the old one turned, in the bone's frame, from its present axes to the wanted ones
            turn = mm(tr(r0), mm(rv, rel)); want_local = mm(matrix(q), turn); got_local = matrix(q2)
            for i in range(3):
                for j in range(3): self.assertAlmostEqual(got_local[i][j], want_local[i][j], places=4)

    def test_nothing_moves_outside_the_window_or_without_a_nelson(self):
        row = (1., 2., 3., 1., 0., 0., 0., 1., 0., 0., 0., 1.)
        for tick in (41, 204, 900):
            self.setUp(); *_, q, q2 = self.attach(tick, row, old=(4., 5., 6.))
            self.assertEqual(self.shift(), (4., 5., 6.)); self.assertEqual(self.c.r[2], 1)
            for a, b in zip(q, q2): self.assertAlmostEqual(a, b, places=6)
        self.setUp(); c = self.c; node(c, HELD, 17, NODES, rotation(1), (0., 0., 0.)); c.w(scene.STATE+scene.S['ticks'], 100)
        run(c, nelson.STEP); self.assertEqual((c.r[2], self.shift()), (1, (0., 0., 0.)))

    def test_a_broken_measurement_skips_the_tick(self):
        row = (1., 2., 3., 1., 0., 0., 0., 1., 0., 0., 0., 1.)
        self.setUp(); *_, q, q2 = self.attach(100, (float('nan'),)+row[1:], old=(1., 1., 1.))
        self.assertEqual(self.shift(), (1., 1., 1.)); self.assertEqual(self.c.r[2], 1)
        self.setUp(); self.attach(100, (5000.,)+row[1:], old=(1., 1., 1.)); self.assertEqual(self.shift(), (1., 1., 1.))

    def test_a_failed_placement_cancels_the_scene(self):
        self.c.write(engine.ROOT, struct.pack('<3I', 0x24020000, 0x03E00008, 0))
        self.attach(100, (1., 2., 3., 1., 0., 0., 0., 1., 0., 0., 0., 1.)); self.assertEqual(self.c.r[2], 0)


class DataTests(unittest.TestCase):
    def test_the_attach_table_is_the_baked_rows_at_30_hz_and_stays_orthonormal_at_25(self):
        raw = data.ATTACH[0]; t0 = 2*data.CUE[0]
        first = compiled.ticks(t0, 30); count = compiled.ticks(2*data.CUE[1], 30)-first
        self.assertEqual(compiled.attach_table(raw, first, count, 30, t0), raw)
        first = compiled.ticks(t0, 25); count = compiled.ticks(2*data.CUE[1], 25)-first
        table = compiled.attach_table(raw, first, count, 25, t0); self.assertEqual(len(table), 48*count)
        for at in range(0, len(table), 48):
            row = struct.unpack_from('<12f', table, at); cols = [row[3:6], row[6:9], row[9:12]]
            for i in range(3):
                for j in range(3):
                    self.assertAlmostEqual(sum(a*b for a, b in zip(cols[i], cols[j])), float(i == j), places=4)

    def test_the_baked_data_is_consistent(self):
        self.assertEqual(len(data.HOLDER), len(data.ATTACH)); self.assertEqual(len(data.HOLDER), len(data.CLASSES))
        for raw in data.ATTACH: self.assertEqual(len(raw), 48*(data.CUE[1]-data.CUE[0]))
        for cls, trim in data.BODIES:
            self.assertTrue(0 <= cls < len(data.HOLDER)); self.assertEqual(len(trim), 3)
        for index, character in enumerate(data.CLASSES): self.assertEqual(data.BODIES[character], (index, (0., 0., 0.)))
        self.assertEqual(providers.source('nelson', providers.NELSON_HOLDER), (data.HOLDER_CHARACTER, 1200, None, 'nelson'))
        self.assertEqual(providers.source('nelson', providers.NELSON_VICTIM), (data.REFERENCE, 1210, None, 'nelson'))
        self.assertIsNone(providers.source('nelson', providers.NELSON_HOLDER+len(data.HOLDER)))
        for raw in data.HOLDER+(data.VICTIM,):
            decoded = compiled.condition(raw, 0); self.assertLessEqual(len(decoded), compiled.MAX_CLIP)

    def test_the_plans_carry_the_nelson(self):
        import tag_plans
        for name in ('early_goku_piccolo', 'early_goku_piccolo_piccolo_lead'):
            plan, _ = tag_plans.load(name)
            cue, = [c for c in plan.cues if c.verb == 'nelson']
            self.assertEqual((cue.role, cue.args), (P.LEAD, (2*data.CUE[0], 2*data.CUE[1], P.VICTIM)))
            self.assertEqual(cue.at, 2*data.CUE[0]-P.NELSON_LEAD)
            for actor, ident in ((plan.actors[P.LEAD], providers.NELSON_HOLDER), (plan.actors[P.VICTIM], providers.NELSON_VICTIM)):
                seg, = [s for s in actor.clips if s.provider == 'nelson']
                self.assertEqual(seg.anim, ident); self.assertGreater(seg.at, cue.at)
            self.assertFalse([c for c in plan.cues if c.verb == 'grip'])


if __name__ == '__main__': unittest.main()
