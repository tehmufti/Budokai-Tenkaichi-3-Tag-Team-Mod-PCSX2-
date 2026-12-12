"""Keep my target until it is defeated, and the taunt button: player_extras through lockon_select's INPUT2."""
import struct
import unittest

try:
    import test_lockon_select as fx
except FileNotFoundError:
    raise unittest.SkipTest('Lock-on instruction tests need local disc-derived native headers')
import fresh_team_combat as core
import lockon_select as sel
import lockon_threat as threat
import mod_settings
import player_extras as px

SELECT, UP, DOWN, CROSS = 0x1, 0x10, 0x40, 0x4000


def make(keep=True, chord='select', **kw):
    c = fx.make(**kw)
    for p, b in sel.programs(extra=True): c.write(p, b)
    c.w(sel.CONTROL+sel.FIELDS['extra'], 1)
    settings = dict(lockon_keep_target=keep, taunt_button=chord)
    for p, b in px.pieces(fx.MANAGER, settings): c.write(p, b)
    for i in range(12): c.w(fx.ACTORS[i]+0x94C, 0xFFFFFFFF)
    return c


def actions(c):
    return [call for call in c.calls if call[0] == 'action']


class TauntTests(unittest.TestCase):
    def test_select_alone_plays_the_idle_taunt_and_any_new_press_cancels_it(self):
        c = make(keep=False)
        fx.press(c, 0); fx.press(c, SELECT)
        self.assertEqual(actions(c), [('action', fx.ACTORS[0], 67)])
        c.w(fx.ACTORS[0]+0x948, 67)
        fx.press(c, SELECT); fx.press(c, 0)
        self.assertEqual(len(actions(c)), 1)                     # held, then released: no new press
        fx.press(c, CROSS)
        self.assertEqual(actions(c)[-1], ('action', fx.ACTORS[0], 11))
        self.assertEqual(c.u(px.CONTROL+px.FIELDS['taunts']), 1)
        self.assertEqual(c.u(px.CONTROL+px.FIELDS['cancels']), 1)

    def test_the_chord_needs_exactly_its_buttons_and_a_neutral_fighter(self):
        c = make(keep=False, chord='select_up')
        fx.press(c, SELECT); fx.press(c, 0)
        self.assertEqual(actions(c), [])                          # Select alone is not Select + Up
        fx.press(c, SELECT | UP | CROSS); fx.press(c, 0)
        self.assertEqual(actions(c), [])                          # another button held too
        c.w(fx.ACTORS[0]+0x948, 100); fx.press(c, SELECT | UP); fx.press(c, 0)
        self.assertEqual(actions(c), [])                          # attacking: no taunt
        c.w(fx.ACTORS[0]+0x948, 15); c.w(fx.ACTORS[0]+0x94C, 70); fx.press(c, SELECT | UP); fx.press(c, 0)
        self.assertEqual(actions(c), [])                          # an action request is pending
        c.w(fx.ACTORS[0]+0x94C, 0xFFFFFFFF); c.w(fx.ACTORS[0]+0x9E4, 0); fx.press(c, SELECT | UP); fx.press(c, 0)
        self.assertEqual(actions(c), [])                          # defeated
        c.w(fx.ACTORS[0]+0x9E4, 1000); fx.press(c, SELECT | UP)
        self.assertEqual(actions(c), [('action', fx.ACTORS[0], 67)])

    def test_off_means_the_earlier_lockon_bytes(self):
        self.assertFalse(px.wanted(mod_settings.validate_settings({})))
        self.assertEqual(dict(sel.programs())[sel.INPUT2], sel.input_code())
        self.assertNotEqual(dict(sel.programs(extra=True))[sel.INPUT2], sel.input_code())
        self.assertTrue(px.wanted({'taunt_button': 'select_down'}))
        self.assertTrue(px.wanted({'lockon_keep_target': True}))


class KeepTargetTests(unittest.TestCase):
    def test_an_automatic_rebind_is_undone_once_the_fighter_stands_again(self):
        c = make(chord='off')
        fx.press(c, 0, 2)
        self.assertEqual(fx.target(c), 1)
        c.w(core.TABLE, 3)                                        # a throw rebinds the victim to its thrower
        c.w(fx.ACTORS[0]+0x948, 200)                              # still in the throw: wait
        fx.press(c, 0)
        self.assertEqual(fx.target(c), 3)
        self.assertEqual(c.u(px.CONTROL+px.FIELDS['waits']), 1)
        c.w(fx.ACTORS[0]+0x948, 11)
        fx.press(c, 0)
        self.assertEqual(fx.target(c), 1)
        self.assertEqual(c.u(px.CONTROL+px.FIELDS['restored']), 1)

    def test_manual_switches_are_kept_and_a_defeated_target_releases_the_keep(self):
        c = make(chord='off')
        fx.press(c, 0, 2)
        new = fx.tap(c)                                           # the switch button: a manual change
        self.assertNotEqual(new, 1)
        fx.press(c, 0, 2)
        self.assertEqual(fx.target(c), new)
        self.assertEqual(c.u(px.CONTROL+px.FIELDS['restored']), 0)
        c.w(fx.ACTORS[new]+0x9E4, 0)                              # the kept target is defeated
        other = 5 if new != 5 else 3
        c.w(core.TABLE, other)
        fx.press(c, 0, 2)
        self.assertEqual(fx.target(c), other)
        self.assertEqual(c.u(px.CONTROL+px.FIELDS['accepted']), 1)

    def test_off_never_writes_the_table(self):
        c = make(keep=False, chord='off')
        fx.press(c, 0, 2); c.w(core.TABLE, 3); fx.press(c, 0, 3)
        self.assertEqual(fx.target(c), 3)

    def test_the_automatic_attacker_switch_becomes_a_tap_while_keeping(self):
        self.assertEqual(threat.effective({'lockon_attacker_switch': 'when_hit'})['switch'], threat.SWITCH['when_hit'])
        self.assertEqual(threat.effective({'lockon_attacker_switch': 'when_hit', 'lockon_keep_target': True})['switch'],
                         threat.SWITCH['tap_during_warning'])
        self.assertEqual(threat.effective({'lockon_attacker_switch': 'never', 'lockon_keep_target': True})['switch'],
                         threat.SWITCH['never'])


class InstallTests(unittest.TestCase):
    def test_control_and_validation(self):
        ram = bytearray(px.END+0x100)
        struct.pack_into('<I', ram, core.ACTORS, fx.MANAGER)
        for p, b in px.pieces(fx.MANAGER, {'lockon_keep_target': True, 'taunt_button': 'select'}):
            ram[p:p+len(b)] = b
        px.validate_memory(ram)
        self.assertEqual(struct.unpack_from('<4I', ram, px.CONTROL), (px.MAGIC, fx.MANAGER, 1, px.SELECT))
        ram[px.ENTRY+4] ^= 1
        with self.assertRaisesRegex(ValueError, 'executable changed'):
            px.validate_memory(ram)


if __name__ == '__main__':
    unittest.main()
