"""The online lobby's per-PC display choices (resolution, window size) and its How to play online page."""
import ast
import sys
import unittest
from pathlib import Path

NETPLAY = Path(__file__).resolve().parents[1]/'online'/'netplay'


@unittest.skipUnless((NETPLAY/'kit_controller.py').is_file(), 'no online kit in this tree')
class DisplayChoiceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(NETPLAY))
        import kit_text, kit_win
        import kit_controller
        cls.text, cls.win, cls.controller = kit_text, kit_win, kit_controller

    def test_every_choice_has_a_label_in_both_languages(self):
        for field, values in (('resolution', self.text.RESOLUTIONS), ('window', self.text.WINDOW_SIZES)):
            for value in values:
                for language in ('en', 'es'):
                    key = f'adv.{field}.{value}'
                    with self.subTest(key=key, language=language):
                        self.assertIn(key, self.text.TEXT)
                        self.assertTrue(self.text.TEXT[key][language])
        for key in ('s1.help', 'help.close', 'adv.resolution', 'adv.window'):
            self.assertNotEqual(self.text.t(key, 'en'), self.text.t(key, 'es'))

    def test_the_resolution_and_renderer_become_pcsx2_ini_keys_and_default_leaves_them(self):
        extra = self.controller.display_extra
        self.assertEqual(extra({}), [])
        self.assertEqual(extra({'resolution': 'default', 'renderer': 'default'}), [])
        self.assertEqual(extra({'resolution': '3'}), [('EmuCore/GS', 'upscale_multiplier', '3')])
        self.assertEqual(extra({'resolution': '2', 'renderer': 'vulkan'}),
                         [('EmuCore/GS', 'Renderer', '14'), ('EmuCore/GS', 'upscale_multiplier', '2')])
        self.assertEqual(extra({'resolution': '99'}), [])

    def test_the_window_size_is_parsed_and_kept_inside_the_work_area(self):
        size = self.controller.window_size
        self.assertIsNone(size({}))
        self.assertIsNone(size({'window_size': 'default'}))
        self.assertIsNone(size({'window_size': '123x45'}))
        self.assertEqual(size({'window_size': '1280x960'}), (1280, 960))
        rect = self.win.window_rect
        self.assertEqual(rect(1920, 1040, size=(1280, 960)), (1280, 960))
        self.assertEqual(rect(1366, 728, size=(1920, 1080)), (1366, 728))
        self.assertEqual(rect(1920, 1040), (1178, 884))   # the automatic 4:3 size, unchanged

    def test_the_settings_are_saved_and_offered_to_the_lobby(self):
        self.assertIn('resolution', self.controller.SETTINGS_KEYS)
        self.assertIn('window_size', self.controller.SETTINGS_KEYS)
        source = (NETPLAY/'kit_controller.py').read_text(encoding='utf-8')
        self.assertIn("resolution=self.cfg.get('resolution') or 'default'", source)
        self.assertIn('em.window_size = window_size(self.cfg)', source)

    def test_the_lobby_source_compiles_and_has_the_help_button(self):
        source = (NETPLAY/'kit_lobby_ui.py').read_text(encoding='utf-8')
        ast.parse(source)
        self.assertIn("self.T('s1.help'), self.show_online_help", source)
        self.assertIn("fields['window_size']", source)


    def test_the_online_lobby_finds_a_moved_portable_iso_like_play(self):
        import json, shutil, tempfile
        import kit_install
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder) / 'RetroBat'
            game = base / 'roms' / 'ps2' / 'TTM' / 'game'
            game.mkdir(parents=True)
            (base / 'roms' / 'ps2' / 'bt3.iso').write_bytes(b'iso')
            (game / 'iso-location.json').write_text(json.dumps(dict(
                path=str(Path(folder) / 'old' / 'bt3.iso'), relative='../../bt3.iso', sha256='ab' * 32)), encoding='utf-8')
            moved = Path(folder) / 'E' / 'RetroBat'
            moved.parent.mkdir()
            shutil.move(str(base), str(moved))
            game = moved / 'roms' / 'ps2' / 'TTM' / 'game'
            found = kit_install.iso_of(dict(iso='C:/gone/bt3.iso', iso_sha256='AB' * 32), game)
            self.assertEqual(Path(found), (moved / 'roms' / 'ps2' / 'bt3.iso').resolve())
            self.assertEqual(kit_install.iso_of(dict(iso='C:/gone/bt3.iso', iso_sha256='cd' * 32), game), 'C:/gone/bt3.iso')

if __name__ == '__main__':
    unittest.main()
