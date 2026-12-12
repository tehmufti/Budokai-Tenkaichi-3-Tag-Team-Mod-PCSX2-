"""CPU Tag Attacks (tag_team_rush_cpu_attacks): On keeps today's install byte for byte; Answer players only installs no
CPU decision hooks (no CPU starts a tag attack) while a CPU teammate still accepts a player's call; Off also stops CPU
accepts, and two players still team up. The guest accept loop runs in the offline interpreter."""
import unittest
from unittest.mock import patch

import localization
import mod_settings
import tag_team_rush as tag
import tag_rush_install as install
import tag_rush_scene as scene
from test_tag_team_rush_guest import machine, frame, meter, LIMIT
import test_tag_rush_install as install_tests
from test_tag_rush_install import fixture, complete_plan, apply, OPTIONS

ON, ANSWER, OFF = tag.CPU_MODES


def accept_machine(mode, cpu):
    c = machine(cpu=cpu)
    c.write(tag.TICK, tag.tick_code(None, cpu_accept=tag.cpu_answers({tag.CPU_KEY: mode})))
    return c


class SettingTests(unittest.TestCase):
    def test_the_option_follows_the_master_switch_on_the_tag_page(self):
        page = dict(mod_settings.GROUPS)['Tag-team rush']
        self.assertEqual(page[:2], ('tag_team_rush_enabled', tag.CPU_KEY))
        default, kind, values, _, group, label = mod_settings.ui_fields()[tag.CPU_KEY]
        self.assertEqual((default, kind, values, group, label), (ON, 'choice', tag.CPU_MODES, 'Tag-team rush', 'CPU Tag Attacks'))
        self.assertEqual(mod_settings.validate_settings({})[tag.CPU_KEY], ON)
        for mode in tag.CPU_MODES:
            self.assertEqual(mod_settings.validate_settings({tag.CPU_KEY: mode})[tag.CPU_KEY], mode)
        with self.assertRaises(ValueError): mod_settings.validate_settings({tag.CPU_KEY: 'sometimes'})
        import ingame_settings
        self.assertEqual(ingame_settings.DEPENDS[tag.CPU_KEY], ('tag_team_rush_enabled', True))

    def test_label_and_values_in_both_languages(self):
        self.assertEqual(localization.tr('CPU Tag Attacks', {'language': 'es'}), 'Ataques en equipo de la CPU')
        self.assertEqual([localization.value_label(m, {'language': 'en'}) for m in tag.CPU_MODES],
                         ['On', 'Answer players only', 'Off'])
        self.assertEqual([localization.value_label(m, {'language': 'es'}) for m in tag.CPU_MODES],
                         ['Activado', 'Solo responder a jugadores', 'Desactivado'])
        note = mod_settings.notes['Tag-team rush']
        self.assertIn('CPU Tag Attacks', note)
        self.assertIn('Ataques en equipo de la CPU', localization.tr(note, {'language': 'es'}))

    def test_modes_decide_calls_accepts_and_the_install_hash(self):
        self.assertEqual([(tag.cpu_calls({tag.CPU_KEY: m}), tag.cpu_answers({tag.CPU_KEY: m}), tag.cpu_config_items({tag.CPU_KEY: m}))
                          for m in tag.CPU_MODES],
                         [(True, True, {}), (False, True, {tag.CPU_KEY: ANSWER}), (False, False, {tag.CPU_KEY: OFF})])
        self.assertEqual((tag.cpu_mode({}), tag.cpu_mode(None)), (ON, ON))

    def test_on_keeps_todays_tick_bytes(self):
        self.assertEqual(tag.tick_code(), tag.tick_code(None, cpu_accept=True))
        off = tag.tick_code(None, cpu_accept=False)
        self.assertEqual(len(off), len(tag.tick_code()))
        self.assertEqual(sum(a != b for a, b in zip(off, tag.tick_code())), 1)   # one branch target


class AcceptTests(unittest.TestCase):
    def test_cpu_teammate_answers_a_player_with_on_and_answer_only(self):
        for mode in (ON, ANSWER):
            with self.subTest(mode=mode):
                c = accept_machine(mode, (2,)); frame(c, [0]); frame(c)
                self.assertEqual(c.calls, [(0, 2, 1)])

    def test_off_cpu_teammate_never_answers(self):
        c = accept_machine(OFF, (2,)); frame(c, [0])
        for _ in range(20): frame(c)
        self.assertEqual(c.calls, [])
        self.assertEqual(c.u(meter(0, 'inviter')), 0)          # the player's offer waits, as with an unready partner
        self.assertEqual((c.u(meter(0)), c.u(meter(2))), (LIMIT, LIMIT))

    def test_two_players_still_team_up_with_every_mode(self):
        for mode in tag.CPU_MODES:
            with self.subTest(mode=mode):
                c = accept_machine(mode, ()); frame(c, [0]); frame(c, [2])
                self.assertEqual(c.calls, [(0, 2, 1)])


class InstallTests(unittest.TestCase):
    setUp, build = install_tests.TagInstallTests.setUp, install_tests.TagInstallTests.build

    def mode_build(self, ram, mode):
        return install.build_memory(ram, {**OPTIONS, tag.CPU_KEY: mode}, source='test capture', iso='unused.iso',
                                    enable_scene=True)

    def test_modes_install_the_cpu_hooks_and_accept_loop_they_need(self):
        hooks = {address: patched for address, _, patched in install.cpu_tags.hooks()}
        with patch.object(scene, 'installation', return_value=complete_plan()):
            today = self.build(fixture())['blocks']
            for mode in tag.CPU_MODES:
                with self.subTest(mode=mode):
                    ram = fixture(); plan = self.mode_build(ram, mode)
                    blocks = {b['address']: bytes.fromhex(b['data_hex']) for b in plan['blocks']}
                    if mode == ON: self.assertEqual(plan['blocks'], today)
                    else: self.assertNotEqual(plan['blocks'], today)
                    self.assertEqual({a for a in hooks if a in blocks}, set(hooks) if mode == ON else set())
                    self.assertEqual(blocks[tag.TICK], tag.tick_code(None, cpu_accept=mode != OFF))
                    apply(ram, plan)
                    self.assertEqual(self.mode_build(ram, mode)['blocks'], [])       # a repeated install keeps it
                    for address, patched in hooks.items():
                        self.assertEqual(ram[address:address+len(patched)] == patched, mode == ON)
                    other = OFF if mode != OFF else ON
                    with self.assertRaisesRegex(ValueError, 'prepare a new match'): self.mode_build(ram, other)



if __name__ == '__main__':
    unittest.main()
