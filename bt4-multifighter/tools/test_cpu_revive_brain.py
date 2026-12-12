"""F12: CPU initiative (chance, delay, determinism), the "revive me" / "send a teammate" orders and their texts.

Guest code runs in the revival fixture of test_battle_rules (teammate_revive + cpu_revive + cpu_revive_brain).
"""
import struct
import unittest

import cpu_revive as drive
import cpu_revive_brain as brain
from input_script import RECORDS
import test_battle_rules

FIX = test_battle_rules.CpuReviveTests()


def machine(**kw):
    kw.setdefault('prompt', True)
    return FIX.machine(**kw)


def port(c, p=0):
    return dict(zip(brain.P, struct.unpack('<6I', c.read(brain.PORTS + brain.PORT*p, 24))))


def press(c, h, mask, p=0):
    c.w(RECORDS + 448*p + 328, mask); h.tick(c)
    c.w(RECORDS + 448*p + 328, 0); h.tick(c)


def call(c, entry, *args):
    for i, v in enumerate(args): c.r[4+i] = v
    c.r[31] = 0xFEED0000; c.run(entry)
    return c.r[2]


class Initiative(unittest.TestCase):
    def test_off_means_orders_only(self):
        c, h = machine(settings={'cpu_revive_initiative': 'off'})
        h.tick(c, 400)
        self.assertEqual(c.u(drive.ASSIGN + 8), 0)

    def test_a_random_first_delay_then_rolls_deterministic_per_seed(self):
        def first(seed, setting='often'):
            c, h = machine(settings={'cpu_revive_initiative': setting}, seed=seed)
            for t in range(1, 900):
                h.tick(c)
                if c.u(drive.ASSIGN + 8): return t
            return None
        a, b = first(7), first(7)
        self.assertEqual(a, b)                                     # same seed: same decision, same update
        self.assertIsNotNone(a)
        self.assertGreaterEqual(a, brain.TUNING['delay_min']*30)  # never at once
        times = {first(s) for s in range(1, 9)}
        self.assertGreater(len(times), 2)                          # different seeds: different moments

    def test_once_per_fall_a_teammate_may_not_mean_to_go_at_all(self):
        def goes(seed):
            c, h = machine(settings={'cpu_revive_initiative': 'sometimes'}, seed=seed)
            for i in range(len(c.actors)): c.w(c.actors[i] + 0x9A4 + 0x38, 0)      # every CPU Very Easy
            h.tick(c, 600)
            return c.u(drive.ASSIGN + 8) != 0
        outcomes = [goes(s) for s in range(1, 13)]
        self.assertIn(True, outcomes); self.assertIn(False, outcomes)
        self.assertEqual(outcomes[:4], [goes(s) for s in range(1, 5)])          # per seed: the same decision

    def test_the_chance_follows_level_health_distance_and_the_player(self):
        c, h = machine()
        helper, corpse = c.actors[2], c.actors[4]
        level = lambda v: c.w(helper + 0x9A4 + 0x38, v)
        level(0); low = call(c, brain.CHANCE, 2, 4)
        level(29); high = call(c, brain.CHANCE, 2, 4)
        self.assertGreater(high, low)
        c.w(helper + 0x9E4, 12000); hurt = call(c, brain.CHANCE, 2, 4)
        self.assertLess(hurt, high)
        c.w(helper + 0x9E4, 30000)
        c.fw(helper + 16, 100.); near = call(c, brain.CHANCE, 2, 4)
        c.fw(helper + 16, 2000.); far = call(c, brain.CHANCE, 2, 4)
        self.assertGreater(near, far)
        c.w(corpse + 0x1278, 1); cpu_body = call(c, brain.CHANCE, 2, 4)
        c.w(corpse + 0x1278, 0); player_body = call(c, brain.CHANCE, 2, 4)
        self.assertEqual(player_body - cpu_body, brain.TUNING['player_bonus'])
        self.assertLessEqual(max(low, high, near, far), brain.TUNING['cap'])

    def test_tuning_table_lands_in_guest_words(self):
        data = brain.tune_bytes({})
        self.assertEqual(struct.unpack_from('<i', data, brain.TN['base_often'])[0], brain.TUNING['base_often'])
        self.assertAlmostEqual(struct.unpack_from('<f', data, brain.TN['near'])[0], brain.TUNING['near']**2)
        self.assertEqual(struct.unpack_from('<I', data, brain.TN['initiative'])[0], 1)   # sometimes


class Orders(unittest.TestCase):
    def test_send_a_teammate_prompts_and_orders_the_nearest(self):
        c, h = machine(settings={'cpu_revive_initiative': 'off'})
        c.w(drive.core.TABLE, 4)                                   # the living player locks on the fallen ally
        c.fw(c.actors[2] + 16, 600.)
        h.tick(c)
        self.assertEqual((port(c)['kind'], port(c)['who']), (2, 2))
        press(c, h, 0x0001)                                        # Select
        self.assertEqual(c.u(drive.ASSIGN + 8), 5)
        self.assertEqual(port(c)['feedback'], 1)

    def test_send_a_teammate_near_a_fallen_ally_without_locking_on(self):
        # the native lock-on cycle has no allies: a fallen teammate near the player is enough
        for gap, kind in ((500., 2), (2000., 0)):
            c, h = machine(settings={'cpu_revive_initiative': 'off'})
            c.w(drive.core.TABLE, 1)                                   # locked on the enemy
            c.fw(c.actors[4] + 16, 0.); c.fw(c.actors[0] + 16, gap)
            h.tick(c)
            self.assertEqual(port(c)['kind'], kind, gap)
        press(c, h, 0x0001)
        self.assertEqual(c.u(drive.ASSIGN + 8), 0)                     # too far: no order either

    def test_assigned_seats_give_player_two_its_own_prompt(self):
        # 2-4 players assigned in Player Setup: port 1 drives physical 0 here (the seat table), port 0 none
        import quad_controller as seats
        import spectator_switch as spec
        c, h = machine(settings={'cpu_revive_initiative': 'off'})
        manager = c.u(spec.CONTROL + spec.FIELDS['manager'])
        c.write(seats.CONTROL, struct.pack('<4I', seats.MAGIC, manager, 6, 1))
        c.write(seats.CONTROL + 0x40, struct.pack('<4I', 0xFFFFFFFF, 0, 0xFFFFFFFF, 0xFFFFFFFF))
        c.w(drive.core.TABLE, 1)
        c.fw(c.actors[4] + 16, 0.); c.fw(c.actors[0] + 16, 300.)
        h.tick(c)
        self.assertEqual((port(c, 0)['kind'], port(c, 1)['kind'], port(c, 1)['who']), (0, 2, 2))
        press(c, h, 0x0001, p=1)
        self.assertEqual(c.u(drive.ASSIGN + 8), 5)

    def test_no_prompt_without_an_able_cpu(self):
        c, h = machine(settings={'cpu_revive_initiative': 'off'}, stocks=1000)
        c.w(drive.core.TABLE, 4); h.tick(c)
        self.assertEqual(port(c)['kind'], 0)

    def spectating(self, subject, **kw):
        c, h = machine(settings=dict({'cpu_revive_initiative': 'off'}, **kw.pop('settings', {})), human=4, corpse=4, **kw)
        c.fw(c.actors[4] + 16, 0.)                                 # the fallen player lies where the fixture put it
        import spectator_switch as spec, spectator_takeover as takeover
        c.w(spec.CONTROL + takeover.F['owned'], 4); c.w(spec.CONTROL + takeover.F['watching'], 1)
        c.w(spec.CONTROL + takeover.F['view_side'], 0); c.w(spec.CONTROL + spec.FIELDS['lock'], subject + 1)
        return c, h

    def test_revive_me_on_an_able_teammate_only(self):
        c, h = self.spectating(2); h.tick(c)
        self.assertEqual((port(c)['kind'], port(c)['who']), (1, 2))
        press(c, h, 0x0001)
        self.assertEqual(c.u(drive.ASSIGN + 8), 5)
        c, h = self.spectating(1); h.tick(c)                       # an enemy
        self.assertEqual(port(c)['kind'], 0)
        c, h = self.spectating(2, stocks=1000); h.tick(c)          # cannot pay
        self.assertEqual(port(c)['kind'], 0)

    def test_orders_keep_the_safety_rule_and_buttons_are_remappable(self):
        c, h = self.spectating(2, enemy_at=30.); h.tick(c)        # an enemy at the body
        press(c, h, 0x0001)
        self.assertEqual((c.u(drive.ASSIGN + 8), port(c)['feedback']), (0, 2))
        c, h = self.spectating(2, settings={'revive_request_button': 'triangle'}); h.tick(c)
        press(c, h, 0x0001)
        self.assertEqual(c.u(drive.ASSIGN + 8), 0)                 # Select does nothing now
        press(c, h, 0x1000)
        self.assertEqual(c.u(drive.ASSIGN + 8), 5)

    def test_texts_both_languages(self):
        en = brain.texts({'revive_request_button': 'triangle'})
        self.assertIn(b'PRESS TRIANGLE: ASK ', en); self.assertIn(b' TO REVIVE YOU', en)
        self.assertIn(b'PRESS SELECT: SEND A TEAMMATE', en)
        es = brain.texts({'language': 'es'})
        self.assertIn(b'PULSA SELECT: PIDE A ', es); self.assertIn(b' NO PUEDE AHORA', es)


if __name__ == '__main__':
    unittest.main()
