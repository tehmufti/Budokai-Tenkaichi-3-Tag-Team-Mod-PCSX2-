"""F7 (the host's input delay for the room) and C2f (stage pictures from every reviewed disc) of the online kit, without
a game, an emulator or a network peer.

Run: python -m unittest discover -s release_tools/online-delay-tests -p 'test_*.py'
Optional: TTM_TEST_BT4_ISO=<BT4 B14 REV2 image> also builds the BT4 catalog from the disc (read only).
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
os.environ.setdefault('TTM_KIT_RUNTIME', tempfile.mkdtemp(prefix='ttm-delay-tests-'))
NETPLAY = ROOT / 'bt3-multifighter/online/netplay'
sys.path.insert(0, str(NETPLAY))
import kit_paths  # noqa: E402,F401
import kit_catalog  # noqa: E402
import kit_controller  # noqa: E402
import kit_fight  # noqa: E402
import kit_ident  # noqa: E402
import kit_lobby  # noqa: E402
import kit_lobby_console  # noqa: E402
import kit_net  # noqa: E402
import kit_spec  # noqa: E402
import kit_text  # noqa: E402


def rtt(median, p95=None, low=None):
    return dict(samples=40, sent=40, min=low if low is not None else median, median=median,
                p95=p95 if p95 is not None else median, max=p95 or median)


class Room(unittest.TestCase):
    def test_choice_is_auto_or_one_to_twelve(self):
        self.assertEqual(kit_lobby.delay_choice('auto'), 'auto')
        for value in (1, 6, 12):
            self.assertEqual(kit_lobby.delay_choice(value), value)
        self.assertEqual(kit_lobby.delay_choice('7'), 7)
        for bad in (0, 13, -1, None, '', 'fast', True, False, 2.5, [3]):
            self.assertEqual(kit_lobby.delay_choice(bad), 'auto', bad)

    def test_a_new_room_is_on_auto_and_travels_in_the_snapshot(self):
        lobby = kit_lobby.Lobby('Host')
        self.assertEqual(lobby.room['input_delay'], 'auto')
        snap = lobby.snapshot()
        self.assertIsNone(kit_lobby.snapshot_problem(snap))
        guest = kit_lobby.Lobby.from_snapshot(snap)
        self.assertEqual(guest.room['input_delay'], 'auto')
        lobby.room['input_delay'] = 9
        lobby.delay_hint = 9
        guest.apply(lobby.snapshot())
        self.assertEqual((guest.room['input_delay'], guest.delay_hint), (9, 9))

    def test_a_guest_refuses_a_malformed_choice_and_takes_an_older_host_without_one(self):
        lobby = kit_lobby.Lobby('Host')
        for bad in (0, 13, '5', None, True):
            snap = lobby.snapshot()
            snap['room'] = dict(snap['room'], input_delay=bad)
            self.assertEqual(kit_lobby.snapshot_problem(snap), 'room.input_delay', bad)
        snap = lobby.snapshot()
        snap['room'] = {k: v for k, v in snap['room'].items() if k != 'input_delay'}
        self.assertIsNone(kit_lobby.snapshot_problem(snap))


class Stub:
    """Just what match_delay / cmd_input_delay read."""

    def __init__(self, choice='auto', rtts=(), host_delay=None, requests=(), host=True):
        self.lobby = kit_lobby.Lobby('Host')
        self.lobby.room['input_delay'] = choice
        self.members = {}
        for i, value in enumerate(rtts):
            ident = self.lobby.join(f'G{i}')
            self.members[ident] = dict(rtt=value, request_delay=requests[i] if i < len(requests) else None)
            self.lobby.match['teams'][1][0]['owner'] = ident if i == 0 else self.lobby.match['teams'][1][0]['owner']
        self.lobby.match['teams'][0][0]['owner'] = kit_lobby.HOST
        self.cfg = dict(delay=host_delay, room_delay=choice)
        self.role = 'host' if host else 'guest'
        self.saved = self.sent = 0

    def host_edit(self):
        return self.role == 'host' and self.lobby.phase == 'lobby'

    def save_settings(self):
        self.saved += 1

    def broadcast(self):
        self.sent += 1

    match_delay = kit_fight.FightMixin.match_delay
    cmd_input_delay = kit_controller.Controller.cmd_input_delay


class MatchDelay(unittest.TestCase):
    def test_a_chosen_delay_is_used_whatever_the_ping(self):
        for choice in (1, 4, 12):
            self.assertEqual(Stub(choice, rtts=[rtt(300, 400, 250)]).match_delay(), choice)
            self.assertEqual(Stub(choice, rtts=[rtt(5)], host_delay=9, requests=[11]).match_delay(), choice)

    def test_auto_is_the_measured_rule_of_before(self):
        far = rtt(160, 200, 150)
        self.assertEqual(Stub('auto', rtts=[far]).match_delay(), kit_net.pair_delay([far]))
        self.assertEqual(Stub('auto', rtts=[]).match_delay(), 1)
        # a player's own Advanced value still replaces the measurement on Auto (the rule kits 2.0-2.4 had)
        self.assertEqual(Stub('auto', rtts=[far], host_delay=2).match_delay(), 2)
        self.assertEqual(Stub('auto', rtts=[rtt(10)], requests=[6]).match_delay(), 6)


class HostCommand(unittest.TestCase):
    def test_the_host_sets_it_clears_ready_and_names_it(self):
        s = Stub('auto', rtts=[rtt(20)])
        guest = next(iter(s.members))
        s.lobby.members[guest]['ready'] = True
        s.cmd_input_delay(dict(value=6))
        self.assertEqual((s.lobby.room['input_delay'], s.cfg['room_delay']), (6, 6))
        self.assertFalse(s.lobby.members[guest]['ready'])
        self.assertEqual(s.lobby.notice['key'], 'notice.rule_changed')
        self.assertEqual(s.lobby.notice['args'], dict(rule='room.delay', value=6))
        self.assertEqual((s.saved, s.sent), (1, 1))
        s.cmd_input_delay(dict(value='auto'))
        self.assertEqual(s.lobby.room['input_delay'], 'auto')
        rev = s.lobby.rev
        s.cmd_input_delay(dict(value='auto'))                     # no change: nothing sent
        self.assertEqual(s.lobby.rev, rev)

    def test_bad_values_and_guests_change_nothing(self):
        s = Stub(3)
        s.cmd_input_delay(dict(value=40))
        self.assertEqual(s.lobby.room['input_delay'], 3)
        self.assertEqual(s.lobby.notice['code'], 'TTM-NET-17')
        g = Stub(3, host=False)
        g.cmd_input_delay(dict(value=8))
        self.assertEqual(g.lobby.room['input_delay'], 3)
        s.lobby.phase = 'fight'
        s.cmd_input_delay(dict(value=8))
        self.assertEqual(s.lobby.room['input_delay'], 3)

    def test_it_is_a_saved_setting_of_the_host(self):
        self.assertIn('room_delay', kit_controller.SETTINGS_KEYS)


class Console(unittest.TestCase):
    def test_delay_command(self):
        state = dict(lobby=dict(match=dict(teams=[[], []])), me=1)
        self.assertEqual(kit_lobby_console.command('delay 5', state), ('input_delay', dict(value=5)))
        self.assertEqual(kit_lobby_console.command('delay auto', state), ('input_delay', dict(value='auto')))
        self.assertEqual(kit_lobby_console.command('delay 0', state)[0], 'local')
        self.assertEqual(kit_lobby_console.command('delay 13', state)[0], 'local')


class Texts(unittest.TestCase):
    def test_both_languages(self):
        self.assertEqual(kit_text.check_texts(), [])
        self.assertEqual(kit_text.delay_label(3, 'en'), '3 (100 ms)')
        self.assertEqual(kit_text.delay_label('auto', 'es'), 'Automático (según el ping)')
        self.assertEqual([v for _, v in kit_text.delay_choices('en')], ['auto'] + list(range(1, 13)))
        line = kit_text.notice_text('notice.rule_changed', 'en', dict(rule='room.delay', value=4))
        self.assertEqual(line, 'The host changed Input delay to 4 (134 ms): press Ready again.')


class Protocol(unittest.TestCase):
    def test_older_kits_are_refused_at_the_preamble(self):
        self.assertEqual(kit_ident.PROTOCOL, 10)
        self.assertEqual(kit_ident.KIT_VERSION, kit_spec.KIT)
        found = kit_ident.compare(dict(protocol=10), dict(protocol=9))
        self.assertEqual(found[0][:2], ('TTM-NET-01', 'refuse'))


class StagePictures(unittest.TestCase):
    def test_the_picker_leaves_out_the_stages_the_map_select_does_not_offer(self):
        catalog = dict(characters=[], stages=[dict(id=0, name='A', thumb='', menu=True), dict(id=1, name='B', thumb=''),
                                              dict(id=2, name='C', thumb='', menu=False)], stage_grid=[2, 1, 0])
        self.assertEqual(kit_catalog.View(catalog).stage_order(), [1, 0])

    def test_the_no_stage_tile_is_the_repeated_picture(self):
        class Disc:
            def __init__(self, data):
                self.data = data

            def read(self, file_id):
                return self.data

        class Adapter:
            ui_text_file, stage_count = 451, 5
        import struct
        pictures = [b'a' * 8, b'X' * 8, b'b' * 8, b'X' * 8, b'X' * 8]

        def pack(parts, align=1):
            head = 4 * (len(parts) + 2)
            offsets, at = [], head
            for p in parts:
                offsets.append(at)
                at += len(p)
            offsets.append(at)
            return struct.pack('<I', len(parts)) + struct.pack(f'<{len(offsets)}I', *offsets) + b''.join(parts)
        menu = pack([b'm' * 8] * 45 + [pack(pictures)])
        bpe = struct.pack('<II', len(menu), len(menu)) + menu
        original = kit_catalog.unpack_bpe
        kit_catalog.unpack_bpe = lambda data: menu
        try:
            found, hidden = kit_catalog.stage_pictures(Disc(pack([b'h' * 8, bpe])), Adapter)
        finally:
            kit_catalog.unpack_bpe = original
        self.assertEqual(sorted(found), [0, 2])
        self.assertEqual(hidden, {1, 3, 4})

    @unittest.skipUnless(os.environ.get('TTM_TEST_BT4_ISO'), 'set TTM_TEST_BT4_ISO to build from a BT4 disc')
    def test_bt4_disc(self):
        sys.path.insert(0, str(ROOT))
        from iso_compatibility.disc import Disc
        from iso_compatibility.adapters import BY_NAME
        with Disc(os.environ['TTM_TEST_BT4_ISO']) as disc:
            found, hidden = kit_catalog.stage_pictures(disc, BY_NAME['bt4-b14-rev2-eng'])
        self.assertEqual(len(found) + len(hidden), 99)
        self.assertEqual(len(hidden), 32)
        self.assertTrue(set(range(37)) - {35, 36} <= set(found))


if __name__ == '__main__':
    unittest.main()
