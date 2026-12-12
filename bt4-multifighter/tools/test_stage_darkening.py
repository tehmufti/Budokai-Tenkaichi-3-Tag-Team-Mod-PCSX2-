"""Darkening during special attacks off: the stage tint entry skips only the dark start."""
import struct
import unittest

try:
    from test_guest_loading_screen import LoadingCpu
    from prototype import elf_reader, ROOT
    from native_map import elf_path
    NATIVE = elf_reader(elf_path(ROOT))[2]
except FileNotFoundError:
    raise unittest.SkipTest('Guest instruction tests need local disc-derived native headers')
import stage_darkening as sd


def machine():
    c = LoadingCpu({'segments': []})
    c.write(sd.WRAP, sd.wrap_code(NATIVE(sd.ENTRY, 8))); c.write(sd.CONTROL, struct.pack('<2I', sd.MAGIC, 0)+NATIVE(sd.ENTRY, 8))
    c.write(sd.ENTRY, sd.jump(sd.WRAP))
    return c


def start(c, slot, direction):
    c.r[29] = 0x1FFFF00; c.r[31] = 0xFEED0000; c.r[4], c.r[5] = slot, direction
    return c.run(sd.ENTRY, stops=(0xFEED0000, sd.ENTRY+8))


class DarkeningTests(unittest.TestCase):
    def test_the_native_entry_is_the_known_prologue(self):
        self.assertTrue(sd.prologue_ok(NATIVE(sd.ENTRY, 8)))

    def test_only_the_dark_start_is_skipped(self):
        c = machine()
        self.assertEqual(start(c, 0, 0), 0xFEED0000)
        self.assertEqual(start(c, 7, 0), 0xFEED0000)                 # folded to slot 0 natively
        self.assertEqual(c.u(sd.CONTROL+4), 2)
        for slot, direction in ((0, 1), (1, 0), (3, 0), (1, 1)):
            c = machine()
            self.assertEqual(start(c, slot, direction), sd.ENTRY+8)
            self.assertEqual(c.r[29], 0x1FFFF00-0xC0)
            self.assertEqual(c.r[2] & 0xFFFFFFFF, 0x2F0000)
            self.assertEqual(c.u(sd.CONTROL+4), 0)

    def test_install_only_when_off(self):
        ram = bytearray(0x8000000)
        ram[sd.ENTRY:sd.ENTRY+8] = NATIVE(sd.ENTRY, 8)
        self.assertEqual(sd.build_memory(ram, {})['blocks'], [])
        manifest = sd.build_memory(ram, {'special_darkening': False})
        for b in manifest['blocks']:
            data = bytes.fromhex(b['data_hex']); ram[b['address']:b['address']+len(data)] = data
        sd.validate_memory(ram)
        self.assertEqual(sd.build_memory(ram, {'special_darkening': False})['blocks'], [])
        ram[sd.WRAP] ^= 1
        with self.assertRaises(ValueError):
            sd.build_memory(ram, {'special_darkening': False})


if __name__ == '__main__':
    unittest.main()
