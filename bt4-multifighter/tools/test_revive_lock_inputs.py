"""Locked on a fallen teammate: the player's inputs stay live even when the body is not revivable at that moment;
the revival prompt names its cost and turns red when it cannot be paid."""
import unittest

try:
    import test_revive_targeting as base
except (FileNotFoundError, unittest.SkipTest):
    raise unittest.SkipTest('Revival instruction tests need local disc-derived native headers')
import revive_targeting as rt
import teammate_revive as revive
import test_revive_target_fixture as target
from native_map import A


def flag_calls(c, viewer, candidate):
    calls = []
    c.callbacks[A(0x1DA9D0)] = lambda m: calls.append((m.r[4], m.r[5]))
    c.r[16] = target.ACTORS[candidate]; c.r[4:6] = [target.ACTORS[viewer], 0xB1]
    c.r[29] = 0x1FFFF00; c.r[31] = 0xFEED0000; c.run(rt.DEAD_TARGET)
    return calls


class FallenAllyInputTests(unittest.TestCase):
    def test_a_fallen_ally_never_blanks_the_viewers_input(self):
        # Still falling (not yet lying in 216), a hidden model, or a revival gate that is closed: not revivable now,
        # but a teammate all the same. An enemy KO still raises B1.
        for state in ('falling', 'hidden', 'gate'):
            c = base.machine(humans=(0, 1)); base.down(c, 2); base.down(c, 3)
            c.write(rt.DEAD_TARGET, rt.dead_target_code())
            if state == 'falling': c.w(target.ACTORS[2]+0x948, 200)
            if state == 'hidden': c.w(target.MODELS[2]+4, 0)
            if state == 'gate': c.w(revive.CONTROL, 0)
            self.assertEqual(flag_calls(c, 0, 2), [], state)
            self.assertEqual(flag_calls(c, 0, 3), [(target.ACTORS[0], 0xB1)], state)

    def test_without_the_installation_the_native_flag_stays(self):
        c = base.machine(humans=(0, 1)); base.down(c, 2)
        c.write(rt.DEAD_TARGET, rt.dead_target_code()); c.w(rt.CONTROL, 0)
        self.assertEqual(flag_calls(c, 0, 2), [(target.ACTORS[0], 0xB1)])


class PromptTests(unittest.TestCase):
    def test_prompt_texts_name_the_cost(self):
        self.assertEqual(revive.prompt_texts(4), ('GETTING UP', 'NEED 4 BLAST STOCKS TO REVIVE',
                                                  'REVIVING TEAMMATE (4 BLAST STOCKS)'))
        self.assertEqual(revive.prompt_texts(1)[1:], ('NEED 1 BLAST STOCK TO REVIVE', 'REVIVING TEAMMATE (1 BLAST STOCK)'))
        self.assertEqual(revive.prompt_texts(0)[2], 'REVIVING TEAMMATE')
        import localization
        for cost in range(0, 8):
            for text in revive.prompt_texts(cost):
                for language in ('en', 'es'):
                    self.assertLess(len(localization.slot(text, 64, language).rstrip(b'\0')), 41)
        self.assertEqual(localization.guest('NEED 2 BLAST STOCKS TO REVIVE', 'es'), b'NECESITAS 2 RESERVAS PARA REANIMAR')

    def test_the_unaffordable_prompt_is_red(self):
        code = revive.draw()
        words = [int.from_bytes(code[i:i+4], 'little') for i in range(0, len(code), 4)]
        for colour in revive.PROMPT_COLOURS:
            self.assertIn(0x3C070000 | (colour >> 16), words)            # lui a3, colour


if __name__ == '__main__':
    unittest.main()
