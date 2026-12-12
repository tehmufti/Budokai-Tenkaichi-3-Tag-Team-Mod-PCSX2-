"""Run the disc's AI wait step and battle-end scan against the installed getters."""
# Native execution tests use only the developer's own extracted executable.
from pathlib import Path as _TestPath
import unittest as _TestUnit
from native_map import elf_path as _test_elf_path
if not _test_elf_path(_TestPath(__file__).resolve().parents[1]).is_file():
    raise _TestUnit.SkipTest('An extracted game executable is required for native tag tests')

import struct
import unittest

import fresh_team_combat as core
from native_map import A, FLAG
from test_grab_attach import Cpu, MANAGER, NATIVE_CODE
from prototype import ROOT, elf_reader
import battle_mode_policy as modes


class CpuWaitTest(unittest.TestCase):
    def setUp(self):
        self.c = c = Cpu({'segments': []})
        native = elf_reader(core.elf_path(ROOT))[-1]
        self.scan = A(0x207090)
        # The middle of the three calls to the scan in the AI sequencer is
        # BtlAiStep_Countdown. Exercise the original delay slots too.
        ai = native(A(0x1B4220), 0x2500)
        call = struct.pack('<I', (3 << 26) | self.scan >> 2)
        calls = [n for n in range(0, len(ai), 4) if ai[n:n+4] == call]
        self.assertEqual(len(calls), 3)
        self.step = A(0x1B4220) + calls[1] - 12
        c.write(self.step, native(self.step, 60))
        c.write(self.scan, native(self.scan, 0x68))
        for p, n in NATIVE_CODE:
            c.write(p, native(p, n))
        self.n = modes.emitted_actors()
        self.actors = [0x01800000 + 0x1600*i for i in range(self.n)]
        for p, b, _ in core.program():
            if p in (core.COUNT, core.PHYSICAL, A(0x1DC168), A(0x1DC178)):
                c.write(p, b)
        c.w(core.ACTORS, MANAGER)
        c.w(MANAGER, 2)
        c.w(MANAGER+4, self.actors[0])
        c.write(core.MODE, struct.pack('<4I', 1, self.n, MANAGER, self.n))
        for i, actor in enumerate(self.actors):
            c.w(core.POINTERS+4*i, actor)
            c.w(actor, i)

    def busy(self, i, pulse=False):
        n = FLAG(0x128)
        bank = 0x10AD if pulse else 0x1085
        self.c.write(self.actors[i]+bank+(n >> 3), bytes([1 << (n & 7)]))

    def pair(self, a, b):
        self.c.write(core.PAIR, struct.pack('<6I', 1, 1, self.actors[a], self.actors[b], a, b))

    def step_once(self, expected):
        work = 0x02000000
        self.c.w(work+0x7C, 1)
        self.c.call(self.step, registers={4: work})
        self.assertEqual((self.c.r[2], self.c.u(work+0x7C)), (expected, 1-expected))

    def test_background_special_does_not_stall_another_pair(self):
        self.busy(self.n-1)
        self.pair(0, 1)
        self.step_once(1)
        self.pair(2, 4)
        self.step_once(1)
        self.c.call(A(0x1DC168))
        self.assertEqual(self.c.r[2], self.n)

    def test_own_or_target_special_still_holds_timers(self):
        self.busy(self.n-1)
        self.pair(2, self.n-1)
        self.step_once(0)
        self.pair(self.n-1, 0)
        self.step_once(0)

    def test_pulsed_special_during_crowded_match(self):
        self.busy(3, pulse=True)
        self.pair(2, 4)
        self.step_once(1)
        self.pair(2, 3)
        self.step_once(0)
        self.pair(3, 4)
        self.step_once(0)

    def test_end_of_battle_still_waits_for_everyone(self):
        self.busy(self.n-1)
        self.pair(0, 1)
        self.c.w(core.PAIR+4, 0)
        self.c.call(self.scan)
        self.assertEqual(self.c.r[2], 1)
        self.c.w(core.MODE, 0)
        self.c.call(self.scan)
        self.assertEqual(self.c.r[2], 0)
