"""Guard: a CPU tag caller starts a tag attack only while its ally targets the same enemy (CPU or human ally).

tag_rush_cpu.ready_code: the ally must be locked on to the caller's victim; a CPU ally whose AI picked another enemy
does not make the CPU caller ready. (A HUMAN caller's CPU partner is another rule: tag_team_rush.tick_code lets it join
on the inviter's target.)
"""
import unittest

import tag_team_rush as tag
from test_tag_rush_cpu import machine, ready
from test_tag_team_rush_guest import ACTORS


class CpuCallerAllyTargetTests(unittest.TestCase):
    def test_cpu_ally_locked_on_another_enemy_is_not_ready(self):
        c = machine(); c.w(ACTORS[0]+2376, 62)
        c.w(tag.core.TABLE+8, 3)                      # the CPU ally's AI picked the other enemy
        self.assertEqual(ready(c), 0)

    def test_cpu_ally_on_the_same_enemy_is_ready(self):
        c = machine(); c.w(ACTORS[0]+2376, 62)
        self.assertEqual(ready(c), 1)

    def test_human_ally_must_share_the_target(self):
        c = machine(cpu=(0,)); c.w(ACTORS[0]+2376, 62)
        c.w(tag.core.TABLE+8, 3)
        self.assertEqual(ready(c), 0)
        c = machine(cpu=(0,)); c.w(ACTORS[0]+2376, 62)
        self.assertEqual(ready(c), 1)

    def test_unfull_ally_meter_refuses(self):
        c = machine(); c.w(ACTORS[0]+2376, 62)
        c.w(tag.METERS+2*tag.METER_STRIDE+tag.T['charge'], 0)     # same enemy, but the ally's meter is not full
        self.assertEqual(ready(c), 0)


if __name__ == '__main__':
    unittest.main()
