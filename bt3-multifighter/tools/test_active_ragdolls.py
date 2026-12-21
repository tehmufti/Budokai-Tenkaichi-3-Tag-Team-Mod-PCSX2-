"""Exercise the offline setting and emitted render hooks without a game image."""
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch, Mock

import active_ragdolls as ar
import mod_settings
import native_map
from test_terrain_crossing_guard import ScalarMips


class Guest(ScalarMips):
    instruction_budget = 500000

    def __init__(self):
        super().__init__({'segments': []})
        self.r[28] = native_map.GP
        self.posts = []
        self.callbacks[ar.A(0x1E0290)] = lambda c: self.posts.append(('request', self.r[5]))
        self.callbacks[ar.IMPULSE] = lambda c: self.posts.append(('impulse', self.r[4]))
        self.write(ar.BEFORE, ar.before())
        self.write(ar.AFTER, ar.after())

    def extra_instruction(self, ins, pc):
        op, rs, rt, rd = ins >> 26, (ins >> 21) & 31, (ins >> 16) & 31, (ins >> 11) & 31
        if op in (30, 31, 37):  # LQ, SQ, LHU
            i = ins & 0xffff
            addr = self.r[rs] + i - (65536 if i >= 32768 else 0)
            if op != 37 and addr % 16:
                raise AssertionError(f'Unaligned quadword at {pc:#x}')
            if op == 31:
                self.write(addr, (self.r[rt] & ((1 << 128) - 1)).to_bytes(16, 'little'))
            else:
                self.r[rt] = int.from_bytes(self.read(addr, 2 if op == 37 else 16), 'little')
        elif op == 0 and (ins & 63) == 39:
            self.r[rd] = (~(self.r[rs] | self.r[rt])) & 0xffffffff
        else:
            return super().extra_instruction(ins, pc)

    def render(self):
        self.r[31] = 0xfeed0000
        if self.run(ar.BEFORE, stops=(ar.SPLIT,)) != ar.SPLIT:
            raise AssertionError('Native draw did not run')
        return self.u(ar.CONTROL + ar.READY)

    def sync(self):
        self.r[31] = 0xfeed0000
        if self.run(ar.AFTER, stops=(ar.SYNC_FUNC,)) != ar.SYNC_FUNC:
            raise AssertionError('Native frame sync did not run')


class RenderTests(unittest.TestCase):
    manager, battle, actor, model, mesh, node = range(0x1100000, 0x1700000, 0x100000)
    original = struct.pack('<32f', *range(32))
    applied = struct.pack('<32f', *range(32, 64))

    def setUp(self):
        c = self.c = Guest()
        c.write(ar.CONTROL, ar.words(ar.MAGIC, self.manager, 4, 1))
        c.w(ar.CONTROL + ar.TOKEN, 1)
        c.w(ar.core.ACTORS, self.manager)
        c.w(self.manager, 2)
        c.write(ar.core.MODE, ar.words(1, 4, self.manager, 4))
        c.write(ar.participation.CONTROL, ar.words(1, self.manager, 4, 1, 0))
        c.w(ar.A(0x3337C0), 1)
        c.w(ar.A(0x2FEB38), self.battle)
        c.w(self.battle, 3)
        c.w(ar.core.POINTERS, self.actor)
        c.w(ar.core.MODELS, self.model)
        c.w(self.model + 4, 1)
        c.w(self.model + 0x44, self.mesh)
        c.w(self.model + 0xd6c + 17*4, self.node)
        c.w(self.node + 8, 17)
        c.write(self.node + 16, self.original)
        c.write(self.mesh, struct.pack('<IHHHH', 64, 0, 1, 0, 17))
        c.w(self.actor + 0x948, 11)
        c.w(self.actor + 0x94c, -1)
        c.w(self.actor + 0x954, -1)
        c.w(self.actor + 0x9e4, 10000)
        c.w(self.actor + 0x9e8, 40000)
        flag = ar.FLAG(0xf)
        c.write(self.actor + 0x1085 + (flag >> 3), bytes([1 << (flag & 7)]))

    def reply(self, commands=0):
        c = self.c
        self.assertEqual(c.render(), 1)
        self.assertEqual(c.u(ar.INPUT), self.actor)
        c.sync()
        c.write(ar.OUTPUT, ar.words(self.actor, self.model, self.mesh, 11, 1, 0, 0xffffffff, commands))
        c.write(ar.OUTPUT + ar.POSE, self.applied)
        c.w(ar.CONTROL + ar.REPLY, 1)

    def test_restore_after_all_cameras_and_do_not_reuse_a_reply(self):
        self.reply()
        c = self.c
        self.assertEqual(c.render(), 2)
        self.assertEqual(c.u(ar.CONTROL + ar.APPLIED), 1)
        self.assertEqual(c.read(self.node + 16, 128), self.applied)
        c.sync()
        self.assertEqual(c.read(self.node + 16, 128), self.original)
        c.render()
        self.assertEqual(c.u(ar.CONTROL + ar.APPLIED), 1)
        self.assertEqual(c.read(self.node + 16, 128), self.original)
        c.sync()

    def test_dont_retarget_a_pose_after_swaps_death_warps_or_interruption(self):
        for address, value in ((self.actor + 0x948, 0xea), (self.actor + 0x94c, 12),
                               (self.actor + 0x9e4, 0), (self.model + 0xb48, 4),
                               (ar.OUTPUT + 8, self.mesh + 0x100), (ar.OUTPUT, self.actor + 4),
                               (ar.participation.CONTROL + 16, 1), (self.node + 8, 62),
                               (self.actor + 16, 0x42c80000)):
            with self.subTest(address=address):
                self.setUp()
                self.reply(1)
                self.c.w(address, value)
                self.c.render()
                self.assertEqual(self.c.read(self.node + 16, 128), self.original)
                self.assertFalse(self.c.posts)
                self.c.sync()

    def test_suspended_or_unowned_match_clears_pending_packets(self):
        for address, value in ((ar.CONTROL + ar.TOKEN, 0), (ar.ONLINE, ar.NET_MAGIC),
                               (ar.start.CONTROL, 1), (ar.A(0x3337B8), 0x8000), (self.battle, 4)):
            with self.subTest(address=address):
                self.setUp()
                self.reply(1)
                self.c.w(address, value)
                self.assertEqual(self.c.render(), 0)
                self.assertEqual(self.c.u(ar.CONTROL + ar.REPLY), 0)
                self.assertEqual(self.c.u(ar.CONTROL + ar.EPOCH), 1)
                self.assertFalse(self.c.posts)
                self.c.sync()

    def test_pause_and_hit_stop_cannot_move_fighters(self):
        self.reply(1)
        c = self.c
        c.w(ar.A(0x3337B8), 0x100)
        for _ in range(3):
            self.assertEqual(c.render(), 0)
            self.assertEqual(c.u(ar.CONTROL + ar.FRAME), 1)
            self.assertEqual(c.read(self.node + 16, 128), self.applied)
            c.sync()
        self.assertFalse(c.posts)
        c.w(ar.A(0x3337B8), 0)
        c.w(self.actor + 0x1320, 1)
        c.render()
        c.sync()
        self.assertFalse(c.posts)

    def test_knockdown_request_is_once_only(self):
        self.reply(1)
        for _ in range(3):
            self.c.render()
            self.c.sync()
        self.assertEqual(self.c.posts, [('request', 0xdb)])

    def test_no_unbounded_or_vertical_impulse(self):
        for velocity, ok in (((1, 0, 1), True), ((100, 0, 0), False),
                             ((0, 1, 0), False), ((0, 0, float('nan')), False)):
            with self.subTest(velocity=velocity):
                self.setUp()
                self.reply(2)
                self.c.write(ar.OUTPUT + 48, struct.pack('<3f', *velocity))
                self.c.render()
                self.c.sync()
                self.assertEqual(bool(self.c.posts), ok)


class SettingsTests(unittest.TestCase):
    def test_default_and_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'settings.json'
            self.assertIs(mod_settings.load_settings(path)[ar.KEY], False)
            self.assertIn(ar.KEY, mod_settings.MOVEMENT_KEYS)
            mod_settings.save_settings({ar.KEY: True}, path)
            self.assertIs(mod_settings.load_settings(path)[ar.KEY], True)
            mod_settings.save_settings({ar.KEY: False}, path)
            self.assertIs(mod_settings.load_settings(path)[ar.KEY], False)
        self.assertFalse(ar.build_memory(None)['blocks'])
        self.assertFalse(ar.build_memory(b'', {ar.KEY: True})['blocks'])

    def test_menu_switch_works_without_ground_running(self):
        import ingame_settings as menu
        for language in ('en', 'es'):
            with self.subTest(language=language):
                controller = menu.Controller()
                controller.values = mod_settings.validate_settings(
                    {'language': language, 'ground_running': False})
                controller.saved = controller.values.copy()
                controller.group = controller.groups.index('Movement')
                controller.view = 'page'
                controller.row = [key for key, _ in controller.fields()].index(ar.KEY)
                controller._press_page(menu.RIGHT, 0)
                self.assertEqual(controller.changes(), {ar.KEY: True})
                controller.picture()
                self.assertFalse(controller.trimmed)
                controller._press_page(menu.LEFT, 0)
                self.assertFalse(controller.changes())

    def test_one_on_one_uses_the_prepared_roster_only_when_needed(self):
        import autopilot
        from types import SimpleNamespace
        watcher = SimpleNamespace(battle_mode='teams', humans=1, diagnostic_settings={},
                                  mode_menu=SimpleNamespace(settings={ar.KEY: True}))
        with patch.object(autopilot.story_missions, 'pending_for', return_value=False):
            self.assertTrue(autopilot.Autopilot.include_singleton(watcher))
            self.assertTrue(ar.policy.prepare_singleton('teams', 1, watcher.mode_menu.settings))
            watcher.mode_menu.settings[ar.KEY] = False
            self.assertFalse(autopilot.Autopilot.include_singleton(watcher))
            self.assertFalse(ar.policy.prepare_singleton('teams', 1))
            for mode, humans in (('teams', 0), ('teams', 2), ('training', 1), ('ffa', 1)):
                self.assertTrue(ar.policy.prepare_singleton(mode, humans))

    def test_only_one_recheck_for_a_late_control_packet(self):
        svc = ar.Service(42, Mock())
        with patch.object(ar, 'attach', return_value=None) as at, patch('time.monotonic') as timer:
            for timer.return_value in (1., 1.1, 1.6, 2., 3.):
                svc.update(None, (100, 4, b''))
            self.assertEqual(at.call_count, 2)
            svc.update(None, (100, 4, b''), rewound=True)
            self.assertEqual(at.call_count, 3)


if __name__ == '__main__':
    unittest.main()
