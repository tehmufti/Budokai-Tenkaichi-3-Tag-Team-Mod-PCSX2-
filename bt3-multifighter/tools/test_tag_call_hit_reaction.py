"""The call rule: a tag attack may take its victim out of a hit reaction, unless another team's hit caused it.

Runs the emitted victim checks: VICTIM_PREFLIGHT (may the scene borrow this victim), the three victim copies of the
consent check (the coordinator's, the buffered chord's, the CPU caller's) and HIT_SOURCE (who hit the victim last,
from the lock-on threat hit log). Nothing else that makes a target busy is admitted, and no attacker check changed.
"""
import struct
import unittest

import battle_mode_policy as policy
import guest_killfeed as feed
import lockon_threat as threat
import tag_rush_cpu as cpu_tags
import tag_rush_safety as safety
import tag_team_rush as tag
import test_squads_tag as squads
import test_tag_rush_safety as preflight
import test_tag_team_rush_guest as guest
from native_map import ACTOR_HZ, FLAG
from test_tag_team_rush_guest import ACTORS, MANAGER, frame, run

# a call may begin out of: hit stun 189 / 192..202, heavy stagger 203 / 204, launched upward 206, pushed back 207..209,
# dizzy 211 / 224, knocked back 212 (the table) and, as before, blown away 213 / 214 / 223 (launched flight)
REACTIONS = frozenset((189, *range(192, 205), 206, 207, 208, 209, 211, 212, 224))
ADMITTED = REACTIONS | frozenset((213, 214, 223))
# the technical check also takes the fall a knock-back turns into at the dash's contact (as before)
START = ADMITTED | {217}
# the knock-down chain, where the native rush cannot connect: ground bounce, falling, hitting the ground, a wall
DOWN = (205, 217, 218, 219, 220, 221, 222, 231, 232, 233)
# grabs and throws, the knock-out collapse, recoveries, lying down, getting up, out of ki, member change, forms,
# clashes, rush supers and their victims
BUSY = (0, 5, 10, 180, 181, 182, 183, 184, 185, 186, 187, 188, 190, 191, 210, 215, 216, 225, 226, 227, 228, 229, 230,
        234, 235, 236, 249, 250, 260, 261, 285, 303, 308, 311, 314)
WINDOW = safety.HIT_SOURCE_SECONDS*ACTOR_HZ          # game updates
JAL = struct.pack('<I', 0x0C000000 | (safety.HIT_SOURCE >> 2))


def hit_log(c, victim, attacker, age=0, now=5000, manager=MANAGER, magic=threat.MAGIC):
    """The lock-on threat hit log as HITLOG leaves it: LAST[victim] = attacker, update + 1, health lost."""
    c.w(threat.CONTROL, magic); c.w(threat.CONTROL+4, manager); c.w(feed.CONTROL+12, now)
    c.write(threat.LAST+victim*threat.LAST_STRIDE, struct.pack('<4I', attacker & 0xFFFFFFFF, now+1-age, 600, 0))


def consent(c, victim=1, caller=0, entry=None, cpu=False):
    """Run a victim copy as its callers do: a0 the victim, s1 (the CPU copy: s0) a fighter of the calling team."""
    entry = entry or tag.VICTIM_ELIGIBLE
    c.r[4] = victim; c.r[16] = c.r[17] = 0x7FFFFFFF; c.r[16 if cpu else 17] = caller
    c.r[12] = 0x12345678
    run(c, entry)
    return c.r[2] != 0


def cpu_copy(c):
    c.write(cpu_tags.VICTIM_ELIGIBLE, tag.eligible_code(cpu_tags.VICTIM_ELIGIBLE, ai_alias=True, victim=True))
    return c


class RuleTests(unittest.TestCase):
    def test_the_ranges_are_the_listed_hit_reactions(self):
        listed = {a for first, last in safety.HIT_REACTIONS for a in range(first, last+1)}
        self.assertEqual(listed, set(REACTIONS))
        self.assertFalse(listed & set(safety.LAUNCHED_ACTIONS), 'launched flight keeps its own admission')
        self.assertFalse(listed & set(BUSY)); self.assertFalse(listed & set(DOWN))
        start = {a for first, last in safety.START_REACTIONS for a in range(first, last+1)}
        self.assertEqual(start, set(START))
        self.assertFalse(any(11 <= a < 180 for a in listed), 'no ordinary action is a hit reaction')

    def test_preflight_admits_a_victim_in_every_hit_reaction_and_no_attacker(self):
        c = preflight.machine(); actor = preflight.ACTOR
        for action in range(0, 330):
            c.w(actor+2376, action); before = c.read(actor, 0x1600)
            c.r[4] = actor; preflight.run(c, safety.VICTIM_PREFLIGHT)
            self.assertEqual(c.r[2], int(11 <= action < 180 or action in START), action)
            c.r[4] = actor; preflight.run(c, safety.PREFLIGHT)
            self.assertEqual(c.r[2], int(11 <= action < 180), action)
            self.assertEqual(c.read(actor, 0x1600), before, 'the checks write nothing to the fighter')
        for action in BUSY + tuple(a for a in DOWN if a != 217):
            c.w(actor+2376, action); c.r[4] = actor; preflight.run(c, safety.VICTIM_PREFLIGHT)
            self.assertEqual(c.r[2], 0, action)

    def test_preflight_keeps_every_other_guard_in_a_hit_reaction(self):
        actor = preflight.ACTOR
        for action in (193, 199, 204, 206, 207, 208, 211, 212, 217, 224):
            cases = [(2380, 11), (2380, 193), (2380, 216), (2388, 261), (2392, 11), (2396, 11), (2400, 11),
                     (3480, 1), (3500, 1), (3512, 1), (4896, 1), (0x9E4, 0)]
            for off, value in cases:
                c = preflight.machine(); c.w(actor+2376, action); c.w(actor+off, value)
                c.r[4] = actor; preflight.run(c, safety.VICTIM_PREFLIGHT)
                self.assertEqual(c.r[2], 0, (action, hex(off), value))
            for original in (0x94, 0xB, 0xBE, 0x125, 0x126, 0x135):
                for bank in (0x1085, 0x10AD):
                    c = preflight.machine(); c.w(actor+2376, action); flag = FLAG(original)
                    c.write(actor+bank+(flag >> 3), bytes([1 << (flag & 7)]))
                    c.r[4] = actor; preflight.run(c, safety.VICTIM_PREFLIGHT)
                    self.assertEqual(c.r[2], 0, (action, original, bank))
            # its own fall is not a pending hit, and its stun countdown goes on after the scene
            c = preflight.machine(); c.w(actor+2376, action); c.w(actor+2380, 217); c.w(actor+0xFE0, 90)
            c.r[4] = actor; preflight.run(c, safety.VICTIM_PREFLIGHT)
            self.assertEqual(c.r[2], 1, action)

    def test_preflight_names_the_refusing_check(self):
        actor = preflight.ACTOR
        for action, off, value, code in ((216, None, None, 9), (193, 2380, 11, 10), (11, 2380, 217, 11), (193, 2388, 11, 12),
                                         (193, 3500, 1, 13), (11, 0xFE0, 5, 13), (193, 4896, 2, 8)):
            c = preflight.machine(); c.w(actor+2376, action)
            if off: c.w(actor+off, value)
            c.r[4] = actor; preflight.run(c, safety.VICTIM_PREFLIGHT)
            self.assertEqual(c.r[2], 0)
            self.assertEqual((c.u(safety.STATE+0xF8), c.u(safety.STATE+0xFC)), (code << 16 | action, actor), (action, off))

    def test_every_victim_copy_admits_a_hit_reaction_and_keeps_the_other_guards(self):
        for name, entry, cpu in (('coordinator', tag.VICTIM_ELIGIBLE, False), ('buffered', tag.BUFFER_TARGET, False),
                                 ('cpu', cpu_tags.VICTIM_ELIGIBLE, True)):
            c = cpu_copy(guest.machine())
            for action in range(0, 330):
                c.w(ACTORS[1]+2376, action)
                self.assertEqual(consent(c, entry=entry, cpu=cpu), 11 <= action < 180 or action in ADMITTED, (name, action))
                self.assertEqual(c.r[4], 1, 'a0 kept'); self.assertEqual(c.r[31], 0xFEED0000, 'returned to its caller')
            # An ordinary action and launched flight keep the pending-transition guards of before; in a hit reaction
            # the next hit being dispatched does not withdraw the call (VICTIM_PREFLIGHT makes the start wait).
            for action, pending_refuses in ((11, True), (120, True), (213, True), (193, False), (212, False), (206, False)):
                c.w(ACTORS[1]+2376, action)
                self.assertEqual(c.r[2] if consent(c, entry=entry, cpu=cpu) else 0, ACTORS[1], (name, action))
                for off in (3480, 3500, 3512):
                    c.w(ACTORS[1]+off, 1)
                    self.assertEqual(consent(c, entry=entry, cpu=cpu), not pending_refuses, (name, action, off))
                    c.w(ACTORS[1]+off, 0)
                if entry != tag.BUFFER_TARGET:                     # the buffered copy tests flags, not the queue
                    for off in tag.actors.ACTION_FIELDS[1:]:
                        c.w(ACTORS[1]+off, 193)
                        self.assertEqual(consent(c, entry=entry, cpu=cpu), not pending_refuses, (name, action, off))
                        c.w(ACTORS[1]+off, 0xFFFFFFFF)
                c.w(ACTORS[1]+0x9E4, 0); self.assertFalse(consent(c, entry=entry, cpu=cpu), (name, action, 'knocked out'))
                c.w(ACTORS[1]+0x9E4, 30000)
                self.assertTrue(consent(c, entry=entry, cpu=cpu), (name, action))

    def test_the_buffered_copy_returns_the_victim_model(self):
        c = guest.machine(); c.w(ACTORS[1]+2376, 212)
        self.assertTrue(consent(c, entry=tag.BUFFER_TARGET))
        self.assertEqual((c.r[2], c.r[3]), (ACTORS[1], guest.MODELS[1]), 'v0 actor, v1 model: t4 survives the hit check')

    def test_only_the_victim_copies_call_the_hit_check(self):
        self.assertNotIn(JAL, tag.eligible_code())
        self.assertNotIn(JAL, tag.eligible_code(cpu_tags.ELIGIBLE, ai_alias=True))
        self.assertNotIn(JAL, safety.preflight_code())
        self.assertNotIn(JAL, tag.tick_code()); self.assertNotIn(JAL, tag.buffer_input_code())
        for code in (tag.eligible_code(tag.VICTIM_ELIGIBLE, victim=True),
                     tag.eligible_code(tag.BUFFER_TARGET, victim=True, buffered=True),
                     tag.eligible_code(cpu_tags.VICTIM_ELIGIBLE, ai_alias=True, victim=True)):
            self.assertEqual(code.count(JAL), 1)
        pieces = dict(safety.pieces(preflight.JUMP(preflight.OLD_CONTACT)))
        self.assertIn(safety.HIT_SOURCE, pieces)
        self.assertLessEqual(safety.DASH_GUARD+len(pieces[safety.DASH_GUARD]), safety.HIT_SOURCE)
        self.assertLessEqual(safety.HIT_SOURCE+len(pieces[safety.HIT_SOURCE]), safety.CONTROL)

    def test_the_team_director_program_is_not_longer(self):
        with squads.team_build((2, 2, 2)):
            self.assertLessEqual(len(tag.tick_code()), tag.BUFFER_INPUT-tag.TICK)
            self.assertNotIn(JAL, tag.tick_code())


class HitSourceTests(unittest.TestCase):
    """Two teams (rows 0, 2, 4 against 1, 3, 5): caller 0, victim 1."""
    def test_without_a_hit_log_every_hit_reaction_is_the_callers(self):
        c = guest.machine(); c.w(ACTORS[1]+2376, 193)
        self.assertTrue(consent(c))
        hit_log(c, 1, 3, magic=0)                                   # the log is not installed
        self.assertTrue(consent(c))
        hit_log(c, 1, 3, manager=MANAGER+0x100)                     # another battle's log
        self.assertTrue(consent(c))

    def test_a_hit_of_the_calling_team_admits_and_one_of_another_team_refuses(self):
        for action in (189, 193, 204, 206, 208, 211, 212, 224):
            c = guest.machine(); c.w(ACTORS[1]+2376, action)
            for attacker, expected in ((0, True), (2, True), (4, True), (3, False), (5, False)):
                hit_log(c, 1, attacker)
                self.assertEqual(consent(c), expected, (action, attacker))
            hit_log(c, 1, -1, age=5001)                             # nobody attributed yet (when = 0)
            self.assertTrue(consent(c), action)

    def test_the_knock_down_chain_is_refused_whoever_hit(self):
        # ground bounce, falling, hitting the ground or a wall: the dash's native rush cannot connect there
        for name, entry, cpu in (('coordinator', tag.VICTIM_ELIGIBLE, False), ('buffered', tag.BUFFER_TARGET, False),
                                 ('cpu', cpu_tags.VICTIM_ELIGIBLE, True)):
            for action in DOWN + (216, 225, 229):
                c = cpu_copy(guest.machine()); c.w(ACTORS[1]+2376, action)
                self.assertFalse(consent(c, entry=entry, cpu=cpu), (name, action, 'no log'))
                hit_log(c, 1, 2)
                self.assertFalse(consent(c, entry=entry, cpu=cpu), (name, action, 'the teammate hit'))

    def test_the_other_team_s_hit_refuses_for_three_seconds(self):
        c = guest.machine(); c.w(ACTORS[1]+2376, 212)
        for age, expected in ((0, False), (1, False), (WINDOW, False), (WINDOW+1, True), (4000, True)):
            hit_log(c, 1, 3, age=age)
            self.assertEqual(consent(c), expected, age)

    def test_launched_flight_and_ordinary_actions_do_not_ask_who_hit(self):
        for action in (*safety.LAUNCHED_ACTIONS, 11, 55, 120):
            c = guest.machine(); c.w(ACTORS[1]+2376, action); hit_log(c, 1, 3)
            self.assertTrue(consent(c), action)                     # as before the call rule

    def test_the_calling_team_is_read_from_the_copy_s_own_register(self):
        c = cpu_copy(guest.machine()); c.w(ACTORS[1]+2376, 193); hit_log(c, 1, 2)
        for entry, cpu in ((tag.VICTIM_ELIGIBLE, False), (tag.BUFFER_TARGET, False), (cpu_tags.VICTIM_ELIGIBLE, True)):
            self.assertTrue(consent(c, caller=0, entry=entry, cpu=cpu))        # hit by the caller's teammate
            self.assertTrue(consent(c, caller=4, entry=entry, cpu=cpu))
            self.assertFalse(consent(c, victim=1, caller=3, entry=entry, cpu=cpu), 'a caller of the other team')
            self.assertTrue(consent(c, caller=policy.ENGINE_ACTORS, entry=entry, cpu=cpu), 'no fighter: nothing to compare')

    def test_a_refused_victim_is_target_busy_and_a_teammates_victim_starts(self):
        # A human call through the real coordinator: CPU teammate 2, enemy 1 in hit stun.
        c = guest.machine(cpu=(2,)); c.w(ACTORS[1]+2376, 193); hit_log(c, 1, 2)
        for _ in range(6): frame(c, [0])
        self.assertEqual(c.calls, [(0, 2, 1)])
        c = guest.machine(cpu=(2,)); c.w(ACTORS[1]+2376, 193); hit_log(c, 1, 3)
        for _ in range(6): frame(c, [0])
        self.assertEqual(c.calls, [])
        c.w(ACTORS[1]+2376, 216); hit_log(c, 1, 2)                  # lying down after the teammate's hit: still busy
        for _ in range(6): frame(c, [0])
        self.assertEqual(c.calls, [])


class OfferTests(unittest.TestCase):
    """Through the real coordinator: human caller 0, human teammate 2 (it has to press too), enemy 1."""
    def inviter(self, c): return c.u(guest.meter(0, 'inviter'))

    def test_the_next_hit_does_not_withdraw_an_open_offer_and_a_busy_state_does(self):
        c = guest.machine(); c.w(ACTORS[1]+2376, 193)
        for _ in range(3): frame(c, [0])
        self.assertEqual(self.inviter(c), 0, 'the offer is open on a victim in hit stun')
        c.w(ACTORS[1]+3500, 1); c.w(ACTORS[1]+2380, 194)            # the teammate's next hit is being dispatched
        for _ in range(4): frame(c, [0])
        self.assertEqual((self.inviter(c), c.calls), (0, []), 'still open')
        frame(c, [0, 2])                                            # the teammate presses during that frame: not yet
        self.assertEqual(c.calls, [])
        c.w(ACTORS[1]+3500, 0); c.w(ACTORS[1]+2380, 0xFFFFFFFF); c.w(ACTORS[1]+2376, 194)
        for _ in range(3): frame(c, [0, 2])
        self.assertEqual(c.calls, [(0, 2, 1)], 'starts on the first frame without a pending hit')
        c = guest.machine(); c.w(ACTORS[1]+2376, 193)
        for _ in range(3): frame(c, [0])
        c.w(ACTORS[1]+2376, 216)                                    # the victim lies down: busy, the offer is withdrawn
        frame(c, [0])
        self.assertEqual((self.inviter(c), c.calls), (0xFFFFFFFF, []))

    def test_a_pending_hit_still_withdraws_the_offer_on_a_standing_victim(self):
        c = guest.machine()                                         # as before the call rule
        for _ in range(3): frame(c, [0])
        self.assertEqual(self.inviter(c), 0)
        c.w(ACTORS[1]+3500, 1); frame(c, [0])
        self.assertEqual(self.inviter(c), 0xFFFFFFFF)


class TeamTests(unittest.TestCase):
    """Five teams of two: team_of = 0 1 0 1 2 3 2 3 4 4 (the team table, not the native row, says who is a teammate)."""
    def machine(self, **kw):
        c = squads.machine(squads.FIVE, **kw)
        self.assertEqual(list(c.squads.team_of[:10]), [0, 1, 0, 1, 2, 3, 2, 3, 4, 4])
        return c

    def test_another_team_s_hit_refuses_whatever_its_row(self):
        c = cpu_copy(self.machine()); c.w(ACTORS[1]+2376, 193)
        for entry, cpu in ((tag.VICTIM_ELIGIBLE, False), (tag.BUFFER_TARGET, False), (cpu_tags.VICTIM_ELIGIBLE, True)):
            # caller 0 (team 1 with fighter 2): fighter 4 shares its native row but is of team 3
            for attacker, expected in ((0, True), (2, True), (3, False), (4, False), (5, False), (6, False), (8, False), (9, False)):
                hit_log(c, 1, attacker)
                self.assertEqual(consent(c, victim=1, caller=0, entry=entry, cpu=cpu), expected, attacker)
            # the split pair 8 + 9 (team 5) calls on the same victim: its own hits admit, on either row
            for attacker, expected in ((8, True), (9, True), (0, False), (2, False), (3, False), (4, False)):
                hit_log(c, 1, attacker)
                self.assertEqual(consent(c, victim=1, caller=9, entry=entry, cpu=cpu), expected, attacker)

    def test_a_call_in_a_match_of_several_teams(self):
        c = self.machine(targets={0: 1, 2: 1}); c.w(ACTORS[1]+2376, 212); hit_log(c, 1, 2)
        self.assertEqual(squads.rounds(c, [0]), [(0, 2, 1)])
        c = self.machine(targets={0: 1, 2: 1}); c.w(ACTORS[1]+2376, 212); hit_log(c, 1, 4)
        self.assertEqual(squads.rounds(c, [0], 10), [])
        hit_log(c, 1, 4, age=WINDOW+1)                              # an old hit: the reaction is the callers' by now
        self.assertEqual(squads.rounds(c, [0], 10), [(0, 2, 1)])


if __name__ == '__main__':
    unittest.main()
