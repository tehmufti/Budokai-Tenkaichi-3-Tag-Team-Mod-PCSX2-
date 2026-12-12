"""The player's guide (player_guide.py) and Play's welcome step (play_launcher.Launcher.welcome): offline only."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import feature_preferences
import mod_settings
import play_launcher
import player_guide as g


def text_of(sections):
    return '\n'.join(heading + '\n' + '\n'.join(lines) for heading, lines in sections)


NAMES = {'play': 'Play.cmd', 'mod_settings': 'Mod settings.cmd', 'play_online': 'Play online.cmd'}


class GuideTextTests(unittest.TestCase):
    def defaults(self, **changes):
        return dict(mod_settings.DEFAULTS, **changes)

    def test_it_names_the_buttons_the_settings_use(self):
        text = text_of(g.guide_sections(self.defaults(menu_toggle_button='r1', lockon_switch_button='l3',
                                                      lockon_hold_seconds=0.0, lockoff_button='l3',
                                                      lockoff_hold_seconds=0.5), 'en', NAMES))
        self.assertIn('press R1 to open Modded Modes', text)
        self.assertIn('Switch target: tap L3.', text)
        self.assertIn('Lock off: hold L3 for 0.5 s', text)
        held = text_of(g.guide_sections(self.defaults(lockon_switch_button='square', lockon_hold_seconds=0.5), 'en', NAMES))
        self.assertIn('hold Square for 0.5 s', held)
        self.assertIn('press L2 + Square to take it over', held)

    def test_the_tag_attack_input_and_the_settings_places_are_named(self):
        text = text_of(g.guide_sections(self.defaults(), 'en', NAMES))
        self.assertIn('Charge Ki + Triangle + Left', text)
        self.assertIn('Modded Modes > Mod Settings', text)
        self.assertIn('Mod settings.cmd > Guide', text)
        self.assertIn('[TTM-CHECK-10]', text)

    def test_switched_off_features_are_left_out(self):
        on = text_of(g.guide_sections(self.defaults(revive_enabled=True, revive_stock_cost=3, revive_channel_seconds=3.0),
                                      'en', NAMES))
        self.assertIn('for 3 s. It costs 3 blast stocks', on)
        off = text_of(g.guide_sections(self.defaults(revive_enabled=False, tag_team_rush_enabled=False,
                                                     fusion_enabled=False, spectator_takeover_enabled=False,
                                                     lockoff_enabled=False), 'en', NAMES))
        for word in ('Revive', 'Tag attack', 'Fusion', 'Takeover', 'Lock off'):
            self.assertNotIn(word, off)
        menus_off = text_of(g.guide_sections(self.defaults(native_mode_menu_enabled=False), 'en', NAMES))
        self.assertIn('Modded Modes are turned off', menus_off)

    def test_every_text_has_both_languages_and_spanish_differs(self):
        for key, (english, spanish) in g.T.items():
            with self.subTest(key=key):
                self.assertTrue(english and spanish)
                self.assertEqual(sorted(_fields(english)), sorted(_fields(spanish)), key)
        settings = self.defaults(revive_enabled=True)
        for build in (lambda lang: g.guide_sections(settings, lang, NAMES), lambda lang: g.online_sections(lang, NAMES)):
            english, spanish = text_of(build('en')), text_of(build('es'))
            self.assertNotEqual(english, spanish)
            self.assertNotIn('{', english + spanish)

    def test_the_online_walkthrough_matches_the_lobby(self):
        text = text_of(g.online_sections('en', NAMES))
        for part in ('"Open a room"', '"Join a room"', '"Play this fighter"', 'READY', 'Play online.cmd',
                     'port 47400 for BOTH TCP and UDP', 'TTM-NET-10/11'):
            self.assertIn(part, text)
        spanish = text_of(g.online_sections('es', NAMES))
        for part in ('"Abrir una sala"', '"Unirse a una sala"', '"Jugar con este luchador"', 'LISTO'):
            self.assertIn(part, spanish)

    def test_the_lobby_labels_quoted_by_the_walkthrough_still_exist(self):
        kit = Path(__file__).resolve().parents[1]/'online'/'netplay'/'kit_text.py'
        if not kit.is_file():
            self.skipTest('no online kit in this tree')
        source = kit.read_text(encoding='utf-8')
        for label in ("'Open a room'", "'Join a room'", "'Play this fighter'", "'READY'", "'Abrir una sala'",
                      "'Unirse a una sala'", "'Jugar con este luchador'", "'LISTO'"):
            self.assertIn(label, source)


def _fields(text):
    import string
    return [name for _, name, _, _ in string.Formatter().parse(text) if name]


class FirstRunTests(unittest.TestCase):
    def test_shown_once_the_marker_is_kept_by_later_saves_and_restore_defaults_leaves_it(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'mod-settings.json'
            path.write_text(json.dumps({'version': 2, 'language': 'es'}), encoding='utf-8')
            self.assertTrue(g.first_run_due(mod_settings.load_settings(path)))
            g.mark_shown(path)
            self.assertFalse(g.first_run_due(mod_settings.load_settings(path)))
            mod_settings.save_settings({'fast_disc_loading': False}, path)
            mod_settings.save_settings(mod_settings.default_settings(), path)
            saved = mod_settings.load_settings(path)
            self.assertIs(saved[g.MARKER], True)
            self.assertEqual(saved['language'], 'es')
            self.assertNotIn(g.MARKER, mod_settings.DEFAULTS)

    def test_first_run_marks_before_the_window_and_never_opens_twice(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'mod-settings.json'
            path.write_text(json.dumps({'version': 2}), encoding='utf-8')
            shown = []
            with mock.patch.object(mod_settings, 'SETTINGS_PATH', path), \
                 mock.patch.object(g, 'show', lambda **kw: shown.append(kw['page'])):
                self.assertEqual(g.main(['--first-run']), 0)
                self.assertEqual(g.main(['--first-run']), 0)
            self.assertEqual(shown, ['guide'])

    def test_a_window_that_cannot_open_does_not_fail(self):
        with mock.patch.object(g, 'show', side_effect=RuntimeError('no display')), \
             mock.patch.object(g, 'load_settings', return_value={g.MARKER: True}):
            self.assertEqual(g.main(['--page', 'online']), 0)


class SettingTests(unittest.TestCase):
    def test_check_for_updates_is_a_launch_option_on_by_default(self):
        default, kind, _, _, group, label = feature_preferences.OPTIONS['check_for_updates']
        self.assertEqual((default, kind, group), (True, 'bool', 'Launch options (restart)'))
        self.assertIn('check_for_updates', feature_preferences.RESTART_KEYS)
        self.assertIn('check_for_updates', dict(mod_settings.GROUPS)['Launch options (restart)'])
        import localization
        self.assertNotEqual(localization.tr(label, {'language': 'es'}), label)


class WelcomeTests(unittest.TestCase):
    def launcher(self, root):
        run = play_launcher.Launcher.__new__(play_launcher.Launcher)
        run.root, run.tools, run.python, run.env = root, root/'tools', 'python', {}
        run.lines, run.spawned = [], []
        run.say = lambda text='', color=None, error=False: run.lines.append(text)
        run.spawn = lambda command, out, err, cwd=None: run.spawned.append(command)
        return run

    def project(self, folder, settings):
        root = Path(folder)/'game'
        (root/'tools').mkdir(parents=True)
        (root/'player-install.json').write_text('{}', encoding='utf-8')
        (Path(folder)/'release.json').write_text(json.dumps({'version': '0.1.0-beta.14.7'}), encoding='utf-8')
        (root/'mod-settings.json').write_text(json.dumps(dict(settings, version=2)), encoding='utf-8')
        return root

    def test_a_launcher_a_test_builds_never_fetches_or_opens_the_guide(self):
        self.assertIsNone(play_launcher.Launcher.update_fetch)
        self.assertFalse(play_launcher.Launcher.first_run_guide)

    def test_welcome_reports_a_newer_release_and_starts_the_guide_once(self):
        with tempfile.TemporaryDirectory() as folder:
            run = self.launcher(self.project(folder, {}))
            calls = []
            run.update_fetch = lambda url, timeout: calls.append(url) or [
                {'tag_name': 'v0.1.0-beta.14.8', 'html_url': 'https://github.com/' + 'x'}]
            run.first_run_guide = True
            run.welcome()
            self.assertEqual(len(calls), 1)
            self.assertIn('0.1.0-beta.14.8', run.lines[0])
            self.assertEqual(len(run.spawned), 1)
            self.assertEqual(Path(run.spawned[0][1]).name, 'player_guide.py')
            self.assertEqual(run.spawned[0][2:], ['--first-run'])

    def test_welcome_respects_the_setting_and_the_marker(self):
        with tempfile.TemporaryDirectory() as folder:
            run = self.launcher(self.project(folder, {'check_for_updates': False, g.MARKER: True}))
            run.update_fetch = mock.Mock(side_effect=AssertionError('no request when off'))
            run.first_run_guide = True
            run.welcome()
            self.assertEqual((run.lines, run.spawned), ([], []))

    def test_the_emulator_closes_with_its_game(self):
        run = play_launcher.Launcher.__new__(play_launcher.Launcher)
        run.emulator_path = 'pcsx2-qt'
        self.assertEqual(run.emulator_command('game.iso'), ['pcsx2-qt', '-portable', '-batch', '-fastboot', '--', 'game.iso'])


if __name__ == '__main__':
    unittest.main()
