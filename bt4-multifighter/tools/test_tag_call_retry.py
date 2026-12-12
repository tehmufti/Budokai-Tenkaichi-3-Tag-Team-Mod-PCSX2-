"""2c: a player's tag call is retried every frame while the chord stays held (tag_options.RETRY_TICKS), offered on
the first frame the rules pass, and a call that never gets its offer (or whose offer is withdrawn) leaves one short
refusal line in the caller's row: target busy / you are being hit / partner not ready. Runs the emitted director and
note routines in the offline interpreter (test_tag_team_rush_guest.machine)."""
import unittest

import tag_team_rush as tag
import tag_options as opt
from test_tag_team_rush_guest import machine, frame, meter, ACTORS, MANAGER, LIMIT

HIT_ACTION = 213          # a hit reaction: outside the caller's window (11..179)
BUSY_WORD = 3480          # one of the director's busy words: the victim is being hit


def row(c, i, field):
    return c.u(opt.ROWS+i*opt.ROW_STRIDE+opt.R[field])


def line(c, i):
    """(kind, ticks left) of fighter i's refusal line, or None."""
    ticks = row(c, i, 'msg_ticks')
    return (row(c, i, 'msg_kind'), ticks) if 0 < ticks < 0x80000000 else None


class RetryTests(unittest.TestCase):
    def test_held_chord_is_offered_on_the_first_eligible_frame(self):
        c = machine(cpu=(2,)); c.w(ACTORS[0]+2376, HIT_ACTION)
        for _ in range(20): frame(c, [0])
        self.assertEqual(c.calls, [])
        c.w(ACTORS[0]+2376, 11); frame(c, [0]); frame(c, [0])
        self.assertEqual(c.calls, [(0, 2, 1)])
        self.assertIsNone(line(c, 0))
        for _ in range(10): frame(c, [0])
        self.assertEqual(c.calls, [(0, 2, 1)], 'one call, one scene')

    def test_the_old_single_press_would_have_missed_it(self):
        # Same set-up, chord pressed once and released: nothing starts (today's rule), and the line says why.
        c = machine(cpu=(2,)); c.w(ACTORS[0]+2376, HIT_ACTION)
        frame(c, [0]); frame(c)
        c.w(ACTORS[0]+2376, 11)
        for _ in range(20): frame(c)
        self.assertEqual(c.calls, [])
        self.assertEqual(line(c, 0)[0], opt.K_HIT)

    def test_retry_ends_after_its_window(self):
        c = machine(cpu=(2,)); c.w(ACTORS[0]+2376, HIT_ACTION)
        for _ in range(opt.RETRY_TICKS+2): frame(c, [0])
        self.assertEqual(line(c, 0)[0], opt.K_HIT)
        for _ in range(tag.INPUT_BUFFER_TICKS+2): frame(c, [0])
        c.w(ACTORS[0]+2376, 11)
        for _ in range(10): frame(c, [0])
        self.assertEqual(c.calls, [], 'a chord held past the window does not call')
        self.assertEqual(c.u(meter(0)), LIMIT, 'the meter is not spent by a call that did not start')
        frame(c); frame(c, [0]); frame(c, [0])
        self.assertEqual(c.calls, [(0, 2, 1)], 'releasing and pressing again calls as today')

    def test_release_ends_the_retry(self):
        c = machine(cpu=(2,)); c.w(ACTORS[0]+2376, HIT_ACTION)
        for _ in range(5): frame(c, [0])
        frame(c)
        self.assertEqual(line(c, 0)[0], opt.K_HIT)
        self.assertEqual(row(c, 0, 'retry'), 0)
        c.w(ACTORS[0]+2376, 11)
        for _ in range(tag.INPUT_BUFFER_TICKS+5): frame(c)
        self.assertEqual(c.calls, [])

    def test_target_busy_line(self):
        c = machine(cpu=(2,)); c.w(ACTORS[1]+BUSY_WORD, 1)
        for _ in range(8): frame(c, [0])
        self.assertEqual(c.calls, [])
        c.w(ACTORS[1]+BUSY_WORD, 0); frame(c, [0]); frame(c, [0])
        self.assertEqual(c.calls, [(0, 2, 1)], 'offered as soon as the victim is free')
        c = machine(cpu=(2,)); c.w(ACTORS[1]+BUSY_WORD, 1)
        for _ in range(8): frame(c, [0])
        frame(c)
        self.assertEqual(line(c, 0)[0], opt.K_BUSY)

    def test_partner_not_ready_line_when_the_offer_lapses(self):
        c = machine(cpu=(2,)); c.w(ACTORS[2]+2376, HIT_ACTION)      # the CPU partner cannot join (it is being hit)
        frame(c, [0]); frame(c, [0])
        self.assertEqual(c.u(meter(0, 'inviter')), 0, 'the offer is made at once')
        self.assertGreater(row(c, 0, 'retry'), 0, 'held chord keeps retry alive while the offer is open')
        frame(c)
        self.assertEqual(row(c, 0, 'retry'), 0, 'releasing the chord clears retry')
        self.assertIsNone(line(c, 0))
        for _ in range(tag.REQUEST_SECONDS*tag.ACTOR_HZ+2): frame(c)
        self.assertEqual(c.u(meter(0, 'inviter')), 0xFFFFFFFF)
        self.assertEqual(line(c, 0)[0], opt.K_PARTNER)
        self.assertEqual(c.calls, [])

    def test_line_lasts_its_time_and_pauses_with_the_battle(self):
        c = machine(cpu=(2,)); c.w(ACTORS[0]+2376, HIT_ACTION)
        frame(c, [0]); frame(c)
        self.assertEqual(line(c, 0), (opt.K_HIT, opt.NOTE_TICKS-1))        # its first frame already counted
        c.w(MANAGER+628, 3); frame(c); frame(c)
        self.assertEqual(line(c, 0), (opt.K_HIT, opt.NOTE_TICKS-1), 'held while paused')
        c.w(MANAGER+628, 0)
        for _ in range(opt.NOTE_TICKS-1): frame(c)
        self.assertIsNone(line(c, 0))

    def test_cpu_callers_get_no_line(self):
        c = machine(cpu=(0, 2))
        c.r[4], c.r[5] = 0, opt.K_HIT; c.r[31] = 0xFEED0000; c.run(opt.NOTE_SET)
        self.assertIsNone(line(c, 0))
        c.r[4], c.r[5] = 1, opt.K_HIT; c.r[31] = 0xFEED0000; c.run(opt.NOTE_SET)
        self.assertEqual(line(c, 1)[0], opt.K_HIT)


class NoteInstallTests(unittest.TestCase):
    def test_defaults_install_the_notes_only(self):
        import mod_settings
        defaults = mod_settings.validate_settings({})
        self.assertIsNone(opt.hooks(defaults))
        blocks = opt.pieces(MANAGER, 4, defaults)
        self.assertEqual({p for p, _ in blocks}, {opt.CONTROL, opt.ROWS, opt.LINE_BUFFER, opt.LINE, opt.NOTE_SET,
                                                  opt.NOTE_WHY, opt.RETRY_ARM, opt.RETRY_STEP, opt.RETRY_END,
                                                  opt.NOTE_TICK, opt.NOTE_DRAW, opt.STRINGS})
        self.assertTrue(all(opt.BASE <= p and p+len(b) <= opt.END for p, b in blocks))
        spans = sorted((p, p+len(b)) for p, b in blocks)
        self.assertTrue(all(a[1] <= b[0] for a, b in zip(spans, spans[1:])))

    def test_lines_in_both_languages_fit_the_classic_caption(self):
        for lang, want in (('en', (b'TARGET BUSY', b'YOU ARE BEING HIT', b'PARTNER NOT READY')),
                           ('es', (b'OBJETIVO OCUPADO', b'TE ESTAN GOLPEANDO', b'COMPANERO NO LISTO'))):
            data = opt.strings({'language': lang}, None)
            for sid, text in zip((opt.S_BUSY, opt.S_HIT, opt.S_PARTNER), want):
                with self.subTest(lang=lang, text=text):
                    got = data[sid*opt.STRING_STRIDE:(sid+1)*opt.STRING_STRIDE].rstrip(b'\0')
                    self.assertEqual(got, text)
                    self.assertLessEqual(len(got), opt.LINE_LIMIT_CLASSIC)

    def test_hud_draws_the_notes_with_the_options_off(self):
        import struct
        import tag_rush_hud as hud
        def calls(code):
            words = struct.unpack(f'<{len(code)//4}I', code)
            return {(w & 0x3FFFFFF) << 2 for w in words if w >> 26 == 3}
        self.assertIn(opt.NOTE_DRAW, calls(hud.draw_code()))
        self.assertIn(opt.NOTE_DRAW, calls(hud.draw_code(meter=False)))
        opts = opt.hooks({opt.SECOND_KEY: True})
        self.assertNotIn(opt.NOTE_DRAW, calls(hud.draw_code(opts=opts)))
        self.assertIn(opt.DRAW, calls(hud.draw_code(opts=opts)))


if __name__ == '__main__':
    unittest.main()
