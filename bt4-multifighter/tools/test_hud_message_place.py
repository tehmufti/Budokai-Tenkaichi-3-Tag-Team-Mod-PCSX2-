"""Mod messages under the health bar: the placement program in the interpreter, and the call scan."""
import struct
import unittest

try:
    from test_guest_loading_screen import LoadingCpu
except FileNotFoundError:
    raise unittest.SkipTest('Guest instruction tests need local disc-derived native headers')
import guest_killfeed as feed
import hud_message_place as hmp
import native_hud_style as style
import teammate_revive as revive
import coop_fusion as coop
from native_map import GP
from regional import Y_ORIGIN

VIEW = 0x1900000
FULL, LEFT, RIGHT = (0, 511, 0, 447), (0, 254, 0, 447), (257, 511, 0, 447)
TEXT_RA, PIECE_RA, GAUGE_RA = revive.DRAW+0x108, coop.DRAW+0x208, revive.DRAW+0x208


def gs_x(x): return (x+1792)*16
def gs_y(y): return (y+Y_ORIGIN)*16


def machine(ras=(TEXT_RA, PIECE_RA, GAUGE_RA), enabled=1):
    c = LoadingCpu({'segments': []}); c.r[28] = GP
    for k, (name, kind) in enumerate(((None, 0), (None, 0)) + hmp.HELPERS):
        target = (style.NTEXT, style.NTEXT_SMALL)[k] if k < 2 else style.helper(name)
        c.write(hmp.stub_address(k), hmp.stub(k, kind, target))
    c.write(hmp.PLACE, hmp.place_code())
    c.write(hmp.CONTROL, hmp.control_block(len(ras), enabled))
    c.write(hmp.RAS, b''.join(struct.pack('<I', p) for p in ras))
    c.w(GP-22176, VIEW)
    view(c, FULL)
    return c


def view(c, rect):
    for k, v in enumerate(rect): c.w(VIEW+512+4*k, v)


def text(c, ra, x, y, small=False):
    target = style.NTEXT_SMALL if small else style.NTEXT
    c.r[29] = 0x1FFFF00; c.r[31] = ra; c.r[4] = 0x1234; c.r[5] = gs_x(x); c.r[6] = gs_y(y); c.r[7] = 0x80A0FFFF
    saved = list(c.r[8:24])
    assert c.run(hmp.stub_address(1 if small else 0), stops=(target,)) == target
    assert c.r[29] == 0x1FFFF00 and c.r[31] == ra and c.r[8:24] == saved and c.r[4] == 0x1234 and c.r[7] == 0x80A0FFFF
    return c.r[5]//16-1792, c.r[6]//16-Y_ORIGIN


def gauge(c, ra, x, y, w=120, h=3):
    target = style.helper('revive_gauge')
    c.r[29] = 0x1FFFF00; c.r[31] = ra
    c.r[4], c.r[5], c.r[6], c.r[7] = gs_x(x), gs_y(y), gs_x(x+w), gs_y(y+h)
    assert c.run(hmp.stub_address(3), stops=(target,)) == target
    return tuple(v//16-o for v, o in zip(c.r[4:8], (1792, Y_ORIGIN, 1792, Y_ORIGIN)))


class PlacementTests(unittest.TestCase):
    def test_full_view_messages_stack_under_the_tag_meter(self):
        c = machine()
        fx, fy, _, _ = hmp.anchors()
        self.assertEqual(text(c, TEXT_RA, 8, 411), (fx, fy))                  # the revival prompt, bottom left before
        self.assertEqual(gauge(c, GAUGE_RA, 8, 422), (fx, fy+11, fx+120, fy+14))   # its gauge keeps its offset
        self.assertEqual(text(c, PIECE_RA, 10, 204), (fx, fy+23))             # another message: the next line
        self.assertEqual(text(c, PIECE_RA, 10, 217), (fx, fy+36))             # its second line keeps its spacing
        self.assertEqual(c.u(hmp.CONTROL+hmp.F['moved']), 4)

    def test_other_text_and_the_usual_setting_are_untouched(self):
        c = machine()
        self.assertEqual(text(c, 0x07413500, 8, 106), (8, 106))               # the kill feed's own call
        c = machine(enabled=0)
        self.assertEqual(text(c, TEXT_RA, 8, 411), (8, 411))

    def test_split_views_use_their_own_panel_band_and_a_new_pass_per_view(self):
        c = machine()
        _, _, sx, sy = hmp.anchors()
        view(c, LEFT)
        self.assertEqual(text(c, TEXT_RA, 8, 411), (sx, sy))
        view(c, RIGHT)
        self.assertEqual(text(c, TEXT_RA, 265, 411), (257+sx, sy))
        self.assertEqual(text(c, PIECE_RA, 267, 204), (257+sx, sy+12))
        view(c, LEFT)                                                          # the next frame's left view
        self.assertEqual(text(c, TEXT_RA, 8, 411), (sx, sy))

    def test_a_new_frame_of_the_same_view_starts_again_at_the_top(self):
        c = machine()
        fx, fy, _, _ = hmp.anchors()
        text(c, TEXT_RA, 8, 411); text(c, PIECE_RA, 10, 204)
        c.count += 5000000                                                     # one frame later
        self.assertEqual(text(c, PIECE_RA, 10, 204), (fx, fy))


class ScanTests(unittest.TestCase):
    def ram(self):
        ram = bytearray(0x8000000)
        ram[feed.TEXT:feed.TEXT+8] = hmp.jump(style.NTEXT); ram[feed.SMALL_TEXT:feed.SMALL_TEXT+8] = hmp.jump(style.NTEXT_SMALL)
        ram[revive.DRAW+0x100:revive.DRAW+0x104] = hmp.jal(feed.TEXT)
        ram[revive.DRAW+0x200:revive.DRAW+0x204] = hmp.jal(style.helper('revive_gauge'))
        ram[coop.DRAW+0x40:coop.DRAW+0x44] = hmp.jal(feed.TEXT)
        ram[0x07413400:0x07413404] = hmp.jal(feed.TEXT)                       # the kill feed: not a message
        return ram

    def test_scan_finds_message_calls_and_gauge_helpers_only(self):
        ram = self.ram()
        stubs, ras, patches = hmp.plan(ram)
        self.assertEqual(sorted(ras), sorted([revive.DRAW+0x108, revive.DRAW+0x208, coop.DRAW+0x48]))
        self.assertIn((revive.DRAW+0x200, hmp.jal(hmp.stub_address(3))), patches)
        self.assertIn((feed.TEXT, hmp.jump(hmp.stub_address(0))), patches)

    def test_install_validate_and_the_default(self):
        ram = self.ram()
        self.assertEqual(hmp.build_memory(ram, {})['blocks'], [])
        manifest = hmp.build_memory(ram, {'hud_message_position': 'under_health_bar'})
        for b in manifest['blocks']:
            data = bytes.fromhex(b['data_hex']); ram[b['address']:b['address']+len(data)] = data
        hmp.validate_memory(ram)
        self.assertEqual(hmp.build_memory(ram, {'hud_message_position': 'under_health_bar'})['blocks'], [])
        ram3 = self.ram(); ram3[feed.SMALL_TEXT:feed.SMALL_TEXT+8] = bytes(8)     # one or two views: no SMALL_TEXT
        stubs, ras, patches = hmp.plan(ram3)
        self.assertNotIn(feed.SMALL_TEXT, dict(patches))
        self.assertIn(feed.TEXT, dict(patches))
        ram2 = self.ram(); ram2[feed.TEXT:feed.TEXT+8] = bytes(8)
        self.assertIn('skipped', hmp.build_memory(ram2, {'hud_message_position': 'under_health_bar'}))


if __name__ == '__main__':
    unittest.main()
