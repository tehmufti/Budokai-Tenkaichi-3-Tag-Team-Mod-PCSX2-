"""multiplayer_fusion on the online kit's seats (netplay=True), in the offline interpreter.

An online room seats its players in netplay_core's SEAT_CONTROL (slot s plays fighter seats[s] while bit s of the
slot mask is set; the kit uses slot = fighter). Pad records: slots 0/1 the native port records, 2..9 SEAT_PADS.
"""
import struct
import unittest

import multiplayer_fusion as f
from test_multiplayer_fusion import run, commit
from test_fusion_partner_lifecycle import machine as native_machine

RESOLVER = 0x07B25800                               # netplay_core RESOLVE (the continuation of the online PAD)
KILLFEED = 0x07413400                               # the kill-feed draw the online DRAW calls first
RESOLVED = 0x123400


def pad(slot):
    return f.pads.RECORDS + slot * f.pads.RECORD_STRIDE if slot < 2 else f.NETPLAY_PADS + (slot - 2) * f.NETPLAY_STRIDE


def machine(side=0, slot=1, humans=(0, 2), local=0, mode=0):
    """humans: the fighters players sit on (slot = fighter, as the kit seats them)."""
    c = native_machine(side, slot)
    for p, b in f.program(f.pads.FRAME, RESOLVER, netplay=True, draw_previous=KILLFEED):
        c.write(p, b)
    c.write(f.fusion.SYNC, f.fusion.sync_code())
    c.write(f.feed.ROW, f.feed.row_code())
    c.write(f.CONTROL, struct.pack('<10I', f.MAGIC, c.manager, 6, mode, 0, 0, f.NETPLAY_MARK, f.pads.FRAME, RESOLVER,
                                   KILLFEED))
    c.write(f.NETPLAY_TEXT, f.netplay_text_data())
    c.w(f.NETPLAY_CONTROL + f.NETPLAY_MASK, sum(1 << h for h in humans))
    c.w(f.NETPLAY_CONTROL + f.NETPLAY_LOCAL, local)
    c.write(f.NETPLAY_SEATS, struct.pack('<2I', 0x4E505354, 1))
    for s in range(f.NETPLAY_SLOTS):
        c.w(f.NETPLAY_SEATS + 16 + 4 * s, s if s in humans else 0xFFFFFFFF)
    c.battle = 0x1802000; c.w(0x2FEB38, c.battle); c.w(c.battle, 3); c.w(c.battle + 260, 0x2C6070)
    c.w(0x3337C0, 1)
    for i, actor in enumerate(c.actors):
        c.w(actor + 0x1278, int(i not in humans))
        for off in (2380, 2388, 2392, 2396, 2400):
            c.w(actor + off, -1)
    c.callbacks[f.pads.FRAME] = lambda q: None
    c.callbacks[RESOLVER] = lambda q: q.r.__setitem__(2, RESOLVED)
    c.callbacks[KILLFEED] = lambda q: None
    return c


def request(c, fighter, variant=0):
    c.r[4:9] = [c.actors[fighter], variant, 1, 0, 0x1600000]
    c.w(pad(fighter) + 328, 0x84); run(c, f.BEGIN)


def accept(c, fighter):
    c.w(pad(fighter) + 328, 4); run(c, f.TICK)


class NetplayFusionTests(unittest.TestCase):
    def test_constants_are_netplay_cores(self):
        try:
            import netplay_core as nc
        except ImportError:
            self.skipTest('netplay_core is not in this tree')
        self.assertEqual((f.NETPLAY_CONTROL, f.NETPLAY_MASK, f.NETPLAY_LOCAL),
                         (nc.CONTROL, nc.F['mask'], nc.F['local_slot']))
        self.assertEqual((f.NETPLAY_SEATS, f.NETPLAY_PADS, f.NETPLAY_SLOTS, f.NETPLAY_STRIDE),
                         (nc.SEAT_CONTROL, nc.SEAT_PADS, nc.SLOTS, nc.RECORD_STRIDE))
        self.assertEqual(f.pads.RECORDS, nc.natives().records)
        self.assertEqual(RESOLVER, nc.RESOLVE_CODE)

    def test_either_player_asks_and_only_the_other_ones_r3_consents(self):
        for side in (0, 1):
            for initiator, other in ((side + 2, side), (side, side + 2)):
                with self.subTest(side=side, initiator=initiator):
                    c = machine(side, humans=(side, side + 2)); record = f.ROWS + side * 64
                    request(c, initiator)
                    self.assertEqual(c.u(record), 1)
                    self.assertEqual((c.u(record + f.F['initiator']), c.u(record + f.F['recipient'])),
                                     (initiator, other))
                    self.assertNotEqual(c.u(c.source + 2388), 241)
                    accept(c, initiator)                              # the asker's own R3 is not consent
                    self.assertEqual(c.u(record), 1)
                    c.w(pad(initiator) + 328, 0)
                    accept(c, other)
                    self.assertEqual(c.u(record), 2)
                    self.assertEqual(c.u(c.source + 2388), 241)
                    commit(c)
                    self.assertEqual(c.u(record), 3)
                    self.assertEqual(c.u(f.part.CONSUMED), 1 << (side + 2))

    def test_a_seat_beyond_four_is_a_player(self):
        """Ten slots online: a player on slot 4 (fighter 4) is asked like any other."""
        c = machine(0, slot=2, humans=(0, 4)); request(c, 0)
        self.assertEqual(c.u(f.ROWS + f.F['recipient']), 4)
        accept(c, 4); self.assertEqual(c.u(f.ROWS), 2)

    def test_a_cpu_or_a_player_who_left_needs_no_answer(self):
        for humans in ((0,), (0, 2)):
            c = machine(0, humans=humans)
            if humans == (0, 2):
                c.w(f.NETPLAY_CONTROL + f.NETPLAY_MASK, 0b1)          # slot 2 left: its fighter is a CPU now
            request(c, 0)
            self.assertNotEqual(c.u(f.ROWS), 1, humans)               # no consent request for a CPU partner

    def test_pending_request_needs_a_fresh_edge_and_expires(self):
        c = machine(0); c.w(pad(2) + 328, 4); request(c, 0); run(c, f.TICK)
        self.assertEqual(c.u(f.ROWS), 1)
        c.w(f.CONTROL + 16, 120); run(c, f.TICK); self.assertEqual(c.u(f.ROWS), 0)
        self.assertNotEqual(c.u(c.source + 2388), 241)

    def test_fused_controls_alternate_between_the_two_slots_records(self):
        c = machine(1, humans=(1, 3)); request(c, 3); accept(c, 1); commit(c)
        epoch = c.u(f.ROWS + 64 + f.F['epoch'])
        for clock, owner in ((0, 1), (599, 1), (600, 3), (1200, 1)):
            c.w(f.CONTROL + 16, epoch + clock); c.r[4] = c.source; run(c, f.PAD)
            self.assertEqual(c.r[2], pad(owner), clock)
        c.r[4] = c.actors[0]; run(c, f.PAD); self.assertEqual(c.r[2], RESOLVED)   # anyone else: netplay RESOLVE
        c.w(f.CONTROL + 12, 2); c.r[4] = c.source; run(c, f.PAD); self.assertEqual(c.r[2], pad(1))

    def test_the_clock_runs_with_the_exported_preparation_quiet_word(self):
        """An online match keeps native_preparation's quiet word 1 with its magic cleared (exported while held):
        the clock and consent still run; while the preparation is armed the word holds them as offline."""
        import native_preparation as native
        c = machine(0); c.w(native.CONTROL, 0); c.w(native.CONTROL + 16, 1)
        request(c, 2); run(c, f.TICK)
        self.assertEqual(c.u(f.CONTROL + 16), 1)
        c.w(pad(2) + 328, 0); accept(c, 0); self.assertEqual(c.u(f.ROWS), 2)
        c = machine(0); c.w(native.CONTROL, native.MAGIC); c.w(native.CONTROL + 16, 1)
        request(c, 2); accept(c, 0)
        self.assertEqual((c.u(f.CONTROL + 16), c.u(f.ROWS)), (0, 1))
        for address, value in ((0x3337C0, 0), (0x333700, 1), (0x3337B8, 0x100)):
            c = machine(0); c.w(native.CONTROL + 16, 1); c.w(address, value); run(c, f.TICK)
            self.assertEqual(c.u(f.CONTROL + 16), 0, hex(address))

    def test_no_shared_view_online(self):
        c = machine(0); request(c, 2); accept(c, 0); commit(c)
        run(c, f.SHARED); self.assertEqual(c.r[2], 0)

    def lines(self, c):
        calls = []
        c.callbacks[f.feed.TEXT] = lambda m: calls.append(m.read(m.r[4], 64).split(b'\0')[0].decode())
        run(c, f.DRAW)
        return calls

    def test_each_pc_draws_only_its_own_slots_lines(self):
        c = machine(0, humans=(0, 2))
        camera = 0x1950000; c.w(c.r[28] - 22176, camera)
        request(c, 2)
        for local, want in ((0, ['FUSION - TAP R3 TO ACCEPT']), (2, ['FUSION ASKED - WAITING FOR TEAMMATE']),
                            (1, []), (0xFFFFFFFF, [])):
            c.w(f.NETPLAY_CONTROL + f.NETPLAY_LOCAL, local)
            self.assertEqual(self.lines(c), want, local)
        c.w(f.NETPLAY_CONTROL + f.NETPLAY_LOCAL, 0); c.w(pad(2) + 328, 0); accept(c, 0); commit(c)
        epoch = c.u(f.ROWS + f.F['epoch'])
        for clock, local, want in ((0, 0, ['FUSED - YOU HAVE CONTROL']), (0, 2, ['FUSED - TEAMMATE HAS CONTROL']),
                                   (450, 0, ['FUSED - YOU HAVE CONTROL', 'TEAMMATE TAKES CONTROL IN 5']),
                                   (599, 2, ['FUSED - TEAMMATE HAS CONTROL', 'YOU TAKE CONTROL IN 1']),
                                   (600, 2, ['FUSED - YOU HAVE CONTROL']), (0, 1, [])):
            c.w(f.CONTROL + 16, epoch + clock); c.w(f.NETPLAY_CONTROL + f.NETPLAY_LOCAL, local)
            self.assertEqual(self.lines(c), want, (clock, local))

    def test_installed_program_reads_the_online_continuations(self):
        ram = bytearray(0x8000000)
        struct.pack_into('<10I', ram, f.CONTROL, f.MAGIC, 0, 6, 0, 0, 0, f.NETPLAY_MARK, 0x07123400, RESOLVER, KILLFEED)
        self.assertEqual(f.installed_program(ram), f.program(0x07123400, RESOLVER, netplay=True, draw_previous=KILLFEED))
        struct.pack_into('<I', ram, f.CONTROL + 24, 0)
        self.assertEqual(f.installed_program(ram), f.program(f.pads.FRAME, f.pads.PAD))

    def test_offline_emissions_are_unchanged_by_the_online_variant(self):
        offline, online = dict(f.program(f.pads.FRAME, f.pads.PAD)), dict(f.program(f.pads.FRAME, RESOLVER,
                                                                                   netplay=True, draw_previous=KILLFEED))
        self.assertEqual(sorted(offline), sorted(online))
        same = [p for p in offline if offline[p] == online[p]]
        self.assertEqual(sorted(same), sorted([f.GATE, f.ELIGIBILITY, f.COMMIT, f.FOLLOW, f.PRESENTATION, f.CINEMATIC]))
        self.assertEqual(len(f.netplay_text_data()), 64 * len(f.NETPLAY_LABELS))
        self.assertLessEqual(f.NETPLAY_TEXT + 64 * len(f.NETPLAY_LABELS), f.END)
        self.assertGreaterEqual(f.NETPLAY_TEXT, f.TEXT + len(f.text_data()))
        spanish = f.netplay_text_data(dict(language='es'))
        self.assertTrue(spanish.startswith(b'FUSION - ACEPTA CON R3\0'))


if __name__ == '__main__':
    unittest.main()
