"""Online revive admission (version 7): every fighter a live input slot of the room plays may channel a revive.

Runs the emitted TICK in the offline interpreter of test_teammate_revive. An online match holds netplay_core's
control (magic, slot mask) and seat table; the takeover table there names port 0 only (the host), as in a live
online room, so before version 7 a guest's fighter could never start a revive.
"""
import struct
import unittest

import teammate_revive as r
from test_teammate_revive import machine, tick, hp, stock, row


def online(c, seats, mask=None):
    """netplay_core layout 4 words of a room: seats[s] = the fighter slot s plays (None: no fighter)."""
    seats = list(seats) + [None] * (r.NETPLAY_SLOTS - len(seats))
    mask = sum(1 << s for s, f in enumerate(seats) if f is not None) if mask is None else mask
    c.w(r.NETPLAY_CONTROL, r.NETPLAY_MAGIC)
    c.w(r.NETPLAY_CONTROL + r.NETPLAY_MASK, mask)
    c.w(r.NETPLAY_SEATS, r.NETPLAY_SEAT_MAGIC)
    c.w(r.NETPLAY_SEATS + 4, 1)
    for s, f in enumerate(seats):
        c.w(r.NETPLAY_SEATS + 16 + 4 * s, 0xFFFFFFFF if f is None else f)
    # the takeover table of an online room: port 0 (the host's fighter 0) only
    c.w(r.spectator.CONTROL + r.takeover.F['human_ports'], 1)
    c.w(r.spectator.CONTROL + r.takeover.F['owned'], 0)
    c.w(r.spectator.CONTROL + r.takeover.F['owned'] + 4, 1)


class ReviveNetplaySeatTests(unittest.TestCase):
    def test_constants_are_netplay_cores(self):
        try:
            import netplay_core as nc
        except ImportError:                                  # the BT4 tools carry no netplay_core
            self.skipTest('netplay_core is not in this tree')
        self.assertEqual((r.NETPLAY_CONTROL, r.NETPLAY_MAGIC, r.NETPLAY_MASK),
                         (nc.CONTROL, nc.MAGIC, nc.F['mask']))
        self.assertEqual((r.NETPLAY_SEATS, r.NETPLAY_SEAT_MAGIC, r.NETPLAY_SLOTS),
                         (nc.SEAT_CONTROL, nc.SEAT_MAGIC, nc.SLOTS))
        self.assertEqual((nc.SF['enable'], nc.SF['seats']), (4, 16))

    def test_guest_seat_revives_the_host(self):
        """Slot 2 (a guest) plays fighter 2 and revives the host's fighter 0."""
        c = machine(source=2, corpse=0)
        online(c, [0, None, 2])
        tick(c, 4)
        self.assertEqual((hp(c, 0), stock(c, 2)), (20000, 100000))
        self.assertEqual(c.u(row(c, 0) + r.F['recovering']), 1)
        self.assertEqual(c.u(row(c, 2) + r.F['revives']), 1)

    def test_host_revives_a_guest_and_any_seat_counts(self):
        for source, corpse, seats in ((0, 2, [0, None, 2]), (4, 2, [0, 1, None, None, 4]),
                                      (3, 1, [None, 1, None, 3]), (5, 1, [None] * 5 + [5])):
            with self.subTest(source=source, corpse=corpse):
                c = machine(source=source, corpse=corpse)
                online(c, seats)
                tick(c, 4)
                self.assertEqual(hp(c, corpse), 20000)

    def test_slot_playing_another_fighter_number(self):
        """The seat table, not the slot number, names the fighter (slot 7 plays fighter 2)."""
        c = machine(source=2, corpse=0)
        online(c, [0, None, None, None, None, None, None, 2])
        tick(c, 4)
        self.assertEqual(hp(c, 0), 20000)

    def test_cpu_left_unseated_and_disabled_seats_never_channel(self):
        for case in ('unseated', 'left', 'cpu', 'seat_magic', 'disabled'):
            with self.subTest(case=case):
                c = machine(source=2, corpse=0)
                online(c, [0, None, 2])
                if case == 'unseated':
                    online(c, [0, None, None, 2], mask=0b1001)     # slot 3 plays fighter 3, not 2
                    c.w(r.NETPLAY_SEATS + 16 + 12, 3)
                if case == 'left':                                 # a leaver: mask bit cleared at a scheduled frame
                    c.w(r.NETPLAY_CONTROL + r.NETPLAY_MASK, 0b1)
                if case == 'cpu':
                    c.w(c.actors[2] + r.spectator.CPU_DRIVEN, 1)
                if case == 'seat_magic':
                    c.w(r.NETPLAY_SEATS, 0)
                if case == 'disabled':
                    c.w(r.NETPLAY_SEATS + 4, 0)
                tick(c, 8)
                self.assertEqual((hp(c, 0), stock(c, 2)), (0, 500000), case)
                self.assertEqual(c.u(row(c, 2) + r.F['progress']), 0, case)

    def test_online_ignores_the_two_seat_table(self):
        """Online the takeover table's port 0 does not make an unseated fighter human."""
        c = machine(source=2, corpse=0)
        online(c, [None, None, None, 3], mask=0b1000)
        c.w(r.spectator.CONTROL + r.takeover.F['owned'], 2)          # port 0 'owns' fighter 2
        tick(c, 8)
        self.assertEqual(hp(c, 0), 0)

    def test_offline_unchanged_without_netplay(self):
        """No netplay_core magic: the version 6 owner rules decide (port 0 owns the source)."""
        c = machine(source=2, corpse=0)
        tick(c, 4)
        self.assertEqual(hp(c, 0), 20000)
        c = machine(source=2, corpse=0)
        c.w(r.spectator.CONTROL + r.takeover.F['owned'], 4)
        tick(c, 8)
        self.assertEqual(hp(c, 0), 0)

    def test_version_seven_only_changes_the_tick_and_six_keeps_its_bytes(self):
        tails = (0x073A0000, r.fusion.CONTACT, r.feed.DAMAGE, 0x073C6400, r.camera.BODY)
        six, seven = dict(r.program(tails, 6)), dict(r.program(tails))
        self.assertEqual([p for p in seven if seven[p] != six[p]], [r.TICK])
        self.assertEqual(six[r.TICK], r.tick(netplay=False))
        self.assertEqual(seven[r.TICK], r.tick())
        self.assertLess(len(seven[r.TICK]), r.FRAME - r.TICK)
        quad = r.tick(quad_support=True)
        self.assertNotEqual(quad, r.tick(quad_support=True, netplay=False))


if __name__ == '__main__':
    unittest.main()
