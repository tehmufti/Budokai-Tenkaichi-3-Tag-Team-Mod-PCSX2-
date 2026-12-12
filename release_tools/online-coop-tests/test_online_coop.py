"""Online revive and team fusion for every seat (C2e, C2d): what the kit builds into a match (no game, emulator or
network peer). The guest code itself is tested in the mod's tools (test_revive_netplay_seats,
test_multiplayer_fusion_netplay: the emitted MIPS run in the offline interpreter).

Run: python -m unittest discover -s release_tools/online-coop-tests -p 'test_*.py'
"""
import os
import struct
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
os.environ.setdefault('TTM_KIT_RUNTIME', tempfile.mkdtemp(prefix='ttm-coop-tests-'))
NETPLAY = ROOT / 'bt3-multifighter/online/netplay'
sys.path.insert(0, str(NETPLAY))
import kit_paths  # noqa: E402,F401
import kit_match  # noqa: E402
import kit_settings  # noqa: E402
import netplay_core as nc  # noqa: E402
import netplay_fusion  # noqa: E402
import netplay_state_hash as nh  # noqa: E402


def spec(teams=0, mode='teams', **gameplay):
    return dict(mode=mode, gameplay=gameplay, teams=[[3, 34], [10, 11]], **({'team_count': teams} if teams else {}))


class Rows(unittest.TestCase):
    def test_two_team_revive_rows_are_hashed(self):
        revive = list(nh.revive_rows())
        self.assertEqual(kit_match.squad_rows(spec(revive_enabled=True, fusion_enabled=False)), revive + kit_match.tag_rows(spec()))
        self.assertEqual(kit_match.squad_rows(spec(revive_enabled=False, fusion_enabled=False)), kit_match.tag_rows(spec()))
        self.assertEqual(kit_match.squad_rows(spec(mode='ffa', revive_enabled=True, fusion_enabled=True)), [])

    def test_two_team_fusion_rows_are_hashed(self):
        rows = kit_match.squad_rows(spec(revive_enabled=False, fusion_enabled=True))
        self.assertEqual(rows, netplay_fusion.hash_rows() + kit_match.tag_rows(spec()))
        both = kit_match.squad_rows(spec(revive_enabled=True, fusion_enabled=True))
        self.assertEqual(both, list(nh.revive_rows()) + netplay_fusion.hash_rows() + kit_match.tag_rows(spec()))
        self.assertEqual(netplay_fusion.DIRECT, nh.DIRECT)

    def test_three_to_five_teams_keep_their_rows_and_get_no_online_fusion(self):
        rows = kit_match.squad_rows(spec(3, revive_enabled=True, fusion_enabled=True))
        self.assertEqual(rows, list(nh.squad_rows()) + list(nh.revive_rows()) + kit_match.tag_rows(spec(3)))
        self.assertFalse(netplay_fusion.wanted(spec(3, fusion_enabled=True)))

    def test_fusion_rows_cover_the_lockstep_words_only(self):
        import multiplayer_fusion as multi
        rows = netplay_fusion.hash_rows()
        self.assertEqual(rows[0][2:5], (multi.CONTROL, 0, 10))
        for i, row in enumerate(rows[1:]):
            self.assertEqual(row[2:5], (multi.ROWS + multi.STRIDE * i, 0, 11))
        self.assertEqual(multi.F['partner_seat'], 40)                       # the last word of a row's 11
        self.assertLess(multi.MERGED, multi.CONTROL)                          # the merged pad is rebuilt, not state

    def test_the_table_is_built_and_fits(self):
        table, _ = kit_match.current_table(spec(revive_enabled=True, fusion_enabled=True))
        plain, _ = kit_match.current_table(spec(revive_enabled=False, fusion_enabled=False))
        self.assertGreaterEqual(len(table) - len(plain), 16 * (21 + 11))
        rows = nc.table_rows('lean', list(__import__('netplay_view').hash_rows()) +
                             kit_match.squad_rows(spec(revive_enabled=True, fusion_enabled=True)))
        self.assertLessEqual(len(nh.table_bytes(rows=rows)), nc.OUTGOING - nc.TABLE)


def capture():
    """A synthetic two-team match the online fusion installs into (only the words it reads)."""
    import multiplayer_fusion as multi
    from native_map import A
    ram = bytearray(0x8000000)
    u32 = lambda at, value: struct.pack_into('<I', ram, at, value)
    u32(multi.core.ACTORS, 0x1800000); u32(multi.core.MODE + 4, 4)
    u32(multi.fusion.CONTROL, 1)
    u32(A(0x1C2A28), (2 << 26) | (0x07123400 >> 2))
    for hook, target, size in ((multi.fusion.ELIGIBILITY_HOOK, multi.fusion.ELIGIBILITY, 8),
                               (multi.fusion.BEGIN_HOOK, multi.fusion.BEGIN, 8),
                               (multi.fusion.COMMIT_HOOK, multi.fusion.COMMIT, 4)):
        u32(hook, (2 << 26) | (target >> 2))
    u32(multi.draw_site(), (3 << 26) | (multi.feed.DRAW >> 2))
    resolver = nc.natives().resolver
    core = [dict(address=resolver, expected_hex=bytes(8).hex(),
                 data_hex=struct.pack('<2I', (2 << 26) | (nc.RESOLVE_CODE >> 2), 0).hex()),
            dict(address=nc.CONTROL, expected_hex='00' * 16, data_hex='11' * 16)]
    return ram, core


class Install(unittest.TestCase):
    def test_a_two_team_room_with_fusion_gets_the_seat_program_in_front_of_resolve(self):
        import multiplayer_fusion as multi
        ram, core = capture()
        out = netplay_fusion.blocks(ram, spec(fusion_enabled=True), core)
        at = {b['address']: bytes.fromhex(b['data_hex']) for b in out}
        self.assertEqual(struct.unpack_from('<10I', at[multi.CONTROL])[6:],
                         (multi.NETPLAY_MARK, 0x07123400, nc.RESOLVE_CODE, multi.feed.DRAW))
        self.assertEqual(at[multi.PAD], dict(multi.program(0x07123400, nc.RESOLVE_CODE, netplay=True,
                                                           draw_previous=multi.feed.DRAW))[multi.PAD])
        self.assertEqual(bytes.fromhex(core[0]['data_hex']), struct.pack('<2I', (2 << 26) | (multi.PAD >> 2), 0))
        self.assertEqual(at[multi.draw_site()], struct.pack('<I', (3 << 26) | (multi.DRAW >> 2)))
        # what the match holds is what installed_program re-emits
        image = bytearray(ram)
        for b in out:
            data = bytes.fromhex(b['data_hex']); image[b['address']:b['address'] + len(data)] = data
        for p, data in multi.installed_program(image):
            self.assertEqual(bytes(image[p:p + len(data)]), data, hex(p))

    def test_rooms_that_do_not_want_it_are_left_alone(self):
        ram, core = capture()
        before = [dict(b) for b in core]
        for s in (spec(fusion_enabled=False), spec(3, fusion_enabled=True), spec(mode='ffa', fusion_enabled=True),
                  None):
            self.assertEqual(netplay_fusion.blocks(ram, s, core), [])
            self.assertEqual(core, before)

    def test_fusion_off_in_the_match_or_a_foreign_chain_is_refused_or_skipped(self):
        import multiplayer_fusion as multi
        ram, core = capture()
        struct.pack_into('<I', ram, multi.fusion.DISABLED, 1)
        self.assertEqual(netplay_fusion.blocks(ram, spec(fusion_enabled=True), core), [])
        ram, core = capture()
        struct.pack_into('<I', ram, multi.fusion.BEGIN_HOOK, 0)
        with self.assertRaisesRegex(ValueError, 'Fusion entry chain changed'):
            netplay_fusion.blocks(ram, spec(fusion_enabled=True), core)
        ram, core = capture()
        core[0]['data_hex'] = bytes(8).hex()
        with self.assertRaisesRegex(ValueError, 'resolver hook'):
            netplay_fusion.blocks(ram, spec(fusion_enabled=True), core)

    def test_an_overlap_with_another_online_block_is_refused(self):
        import multiplayer_fusion as multi
        ram, core = capture()
        core.append(dict(address=multi.CONTROL, expected_hex='00', data_hex='01'))
        with self.assertRaisesRegex(ValueError, 'overlaps'):
            netplay_fusion.blocks(ram, spec(fusion_enabled=True), core)

    def test_timed_fusion_stays_a_locked_service(self):
        import kit_controller
        self.assertNotIn('fusion_timer', kit_controller.ALLOWED_SERVICES)
        self.assertEqual(kit_settings.SERVICES['fusion_timer'], {'fusion_duration_enabled': (True, False)})


if __name__ == '__main__':
    unittest.main()
