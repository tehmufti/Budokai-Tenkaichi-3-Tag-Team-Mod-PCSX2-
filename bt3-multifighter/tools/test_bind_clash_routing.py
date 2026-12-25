"""Execute the actual guest programs across character and controller slots."""
import struct
import unittest

import clash_sequence as clash
import extra_throws as throws
from guest_policy_fixture import ACTORS, MANAGER, CINE
from native_map import A, FLAG
from test_concurrent_cinematic_progress import machine, run


def bind_machine(slot):
    c = machine()
    for address, data in throws.pieces():
        c.write(address, data)
    for control in (throws.CONTROL, throws.contact.CONTROL):
        c.write(control, struct.pack('<4I', 1, MANAGER, len(ACTORS), 1))
    for idx in (2, 5):
        c.write(ACTORS[idx] + 3732, struct.pack('<3I', 2, 5, slot))
    c.w(CINE + 812, 0)
    return c


class HoldTests(unittest.TestCase):
    def test_only_the_scripted_pair_can_hit_either_member(self):
        for slot in (2, 3, 4):
            c = bind_machine(slot)
            for field in throws.ACTION_FIELDS:
                c.w(ACTORS[5]+field, 0x131 + slot)
                for src, dst, result in ((2, 5, 0), (5, 2, 0), (0, 5, 1), (1, 2, 1), (0, 1, 0)):
                    c.r[4], c.r[5] = ACTORS[src], ACTORS[dst]
                    self.assertEqual(run(c, throws.CONTACT), result, (slot, field, src, dst))
                    self.assertEqual((c.r[4], c.r[5]), (ACTORS[src], ACTORS[dst]))
                c.w(ACTORS[5]+field, 11)
                c.w(ACTORS[5]+2384, 0x131 + slot)
                self.assertEqual(run(c, throws.CONTACT), 0)
                c.r[4] = ACTORS[5]
                self.assertEqual(run(c, throws.PAIRED_LOOKUP), 0)

    def test_same_update_capture_and_release(self):
        for reaction in (29, 30):
            for bank in (0x1085, 0x10AD):
                c = bind_machine(2)
                c.w(ACTORS[5]+4016, reaction)
                c.r[4] = ACTORS[2]
                self.assertEqual(run(c, throws.PAIRED_LOOKUP), 0)
                flag = FLAG(0x73)
                c.write(ACTORS[2]+bank+flag//8, bytes([1 << (flag%8)]))
                self.assertEqual(run(c, throws.PAIRED_LOOKUP), ACTORS[5])
                c.r[4] = ACTORS[5]
                self.assertEqual(run(c, throws.PAIRED_LOOKUP), ACTORS[2])
                c.w(ACTORS[5]+4016, 0)
                self.assertEqual(run(c, throws.PAIRED_LOOKUP), 0)

    def test_no_catch_from_stale_records_or_attacker_alone(self):
        c = bind_machine(3)
        c.r[4] = ACTORS[2]
        c.w(ACTORS[2]+2376, 299)
        self.assertEqual(run(c, throws.PAIRED_LOOKUP), 0)
        c.w(ACTORS[5]+2376, 308)
        self.assertEqual(run(c, throws.PAIRED_LOOKUP), ACTORS[5])
        for off, invalid, original in ((3740, 4, 3), (3736, 1, 5), (3732, 0, 2)):
            c.w(ACTORS[2]+off, invalid)
            self.assertEqual(run(c, throws.PAIRED_LOOKUP), 0)
            c.w(ACTORS[2]+off, original)


class PromptTests(unittest.TestCase):
    def test_charge_row_is_replaced_on_its_own_panel_only(self):
        hud = 0x1920000
        for side in (0, 1):
            c = machine()
            c.w(A(0x2FEB60), hud)
            c.w(MANAGER+64, 1)
            c.write(clash.CONTROL, struct.pack('<4I', clash.MAGIC, MANAGER, 1, CINE))
            c.w(CINE+16, 1)
            c.w(clash.ROWS, ACTORS[4])
            c.write(clash.FIND, clash.find_code())
            c.write(clash.PROMPT, clash.prompt_code())
            c.callbacks[A(0x1DC210)] = lambda cpu: cpu.r.__setitem__(2, ACTORS[4])
            c.callbacks[A(0x20B418)] = lambda cpu: cpu.r.__setitem__(2, cpu.r[5]-27+8)
            panel = hud+4*side
            other = hud+4*(1-side)
            out = 0x1930000
            for p in (panel, other):
                for off in (0xE0, 0xE8, 0x120, 0x1F8):
                    c.w(p+off, 1)
            for key in (1, 0, 2, 3):
                c.w(clash.ROWS+8, key)
                c.r[4:8] = [side, out, out+4, out+8]
                self.assertEqual(run(c, clash.PROMPT), 1)
                self.assertEqual(c.read(out, 12), struct.pack('<3I', key+8, 2, 0))
                self.assertEqual(c.u(panel+0x18), 6)
                self.assertEqual(c.u(panel+0xC0), key+4)
                self.assertEqual(c.u(panel+0x80), key)
                self.assertEqual(c.u(hud+0x8C+24*side), 1)
                self.assertEqual(c.u(other+0x18), 0)
                for off, value in ((0xE0, 0), (0xE8, -1), (0x120, 0), (0x1F8, -1)):
                    self.assertEqual(c.u(panel+off), value & 0xffffffff)
                    self.assertEqual(c.u(other+off), 1)
            c.w(clash.CONTROL+8, 0)
            c.w(panel+0xE8, 4)
            c.r[31] = 0xFEED0000
            self.assertEqual(c.run(clash.PROMPT, (clash.OLD_PROMPT,)), clash.OLD_PROMPT)
            self.assertEqual(c.u(panel+0xE8), 4)


if __name__ == '__main__':
    unittest.main()
