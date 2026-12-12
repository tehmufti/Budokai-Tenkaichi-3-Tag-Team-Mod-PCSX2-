"""Portable and unusual installations: memory cards of every PCSX2 kind are imported, the ISO is found again after a
portable folder moves (RetroBat-style), and Play.cmd runs from a folder with spaces and non-ASCII letters."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import install_player as ip

CARD = b'Sony PS2 Memory Card Format 1.2.0.0' + bytes(64)
TOOLS = HERE.parent / 'bt3-multifighter' / 'tools'


def old_installation(root):
    cards = ip.data_folder(Path(root) / 'game/runtime28') / 'memcards'
    cards.mkdir(parents=True)
    return cards


class MemoryCardImportTests(unittest.TestCase):
    def test_file_folder_and_renamed_cards_are_copied_and_other_files_are_not(self):
        with tempfile.TemporaryDirectory() as folder:
            old, new = Path(folder) / 'old', Path(folder) / 'new'
            cards = old_installation(old)
            (cards / 'Mcd001.ps2').write_bytes(CARD)
            card = cards / 'Mcd002.ps2'
            (card / 'BASLUS-21678DBZT3').mkdir(parents=True)
            (card / '_pcsx2_superblock').write_bytes(b'superblock')
            (card / 'BASLUS-21678DBZT3' / 'BASLUS-21678DBZT3').write_bytes(b'save' * 4096)
            (cards / 'Shared.mcd').write_bytes(CARD)
            (cards / 'notes.bin').write_bytes(b'not a card')
            (cards / 'backup').mkdir()
            (new / 'game').mkdir(parents=True)
            (new / 'game/player-install.json').write_text('{}', encoding='utf-8')
            copied, skipped = ip.import_previous(old, new)
            self.assertEqual(copied, ['Mcd001.ps2', 'Mcd002.ps2', 'Shared.mcd'])
            target = ip.data_folder(new / 'game/runtime28') / 'memcards'
            self.assertEqual((target / 'Mcd002.ps2' / 'BASLUS-21678DBZT3' / 'BASLUS-21678DBZT3').read_bytes(),
                             b'save' * 4096)
            self.assertFalse((target / 'notes.bin').exists())
            self.assertFalse((target / 'backup').exists())
            # A second import keeps what the new installation already has.
            copied, skipped = ip.import_previous(old, new)
            self.assertEqual((copied, skipped[:3]), ([], ['Mcd001.ps2', 'Mcd002.ps2', 'Shared.mcd']))

    def test_an_empty_or_missing_memcards_folder_imports_nothing(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(ip.memory_cards(Path(folder) / 'missing'), [])
            (Path(folder) / 'Mcd001.ps2').write_bytes(b'')
            self.assertEqual([p.name for p in ip.memory_cards(folder)], ['Mcd001.ps2'])


class PortableIsoTests(unittest.TestCase):
    def test_the_iso_location_is_relative_and_found_after_the_whole_folder_moves(self):
        if not (TOOLS / 'game_profile.py').is_file():
            self.skipTest('no bt3-multifighter tools beside the installer')
        sys.path.insert(0, str(TOOLS))
        import game_profile
        with tempfile.TemporaryDirectory() as folder:
            first = Path(folder) / 'RetroBat ñ' / 'roms' / 'ps2'
            game = first / 'Tag Team Mod' / 'game'
            game.mkdir(parents=True)
            iso = first / 'Budokai Tenkaichi 3.iso'
            iso.write_bytes(b'iso')
            ip.write_iso_location(game, iso, 'AB' * 32)
            record = json.loads((game / 'iso-location.json').read_text(encoding='utf-8'))
            self.assertEqual(record['relative'], '../../Budokai Tenkaichi 3.iso')
            self.assertEqual(record['sha256'], 'ab' * 32)
            moved = Path(folder) / 'Other drive' / 'RetroBat ñ'
            moved.parent.mkdir()
            shutil.move(str(Path(folder) / 'RetroBat ñ'), str(moved))
            game = moved / 'roms' / 'ps2' / 'Tag Team Mod' / 'game'
            location = json.loads((game / 'iso-location.json').read_text(encoding='utf-8'))
            self.assertFalse(Path(location['path']).exists())
            self.assertEqual(Path(game_profile.located(location, game)),
                             (moved / 'roms' / 'ps2' / 'Budokai Tenkaichi 3.iso').resolve())
            # The resolver itself: the installed profile's own (now stale) path gives way to the relative location.
            profile = dict(iso=str(iso), iso_sha256='ab' * 32)
            with unittest.mock.patch.object(game_profile, '_folder_of', return_value=game):
                self.assertEqual(Path(game_profile.iso_path(profile)).name, 'Budokai Tenkaichi 3.iso')
                self.assertTrue(Path(game_profile.iso_path(profile)).is_file())


@unittest.skipUnless(os.name == 'nt', 'Windows launchers')
class LauncherPathTests(unittest.TestCase):
    def test_play_cmd_runs_from_a_folder_with_spaces_and_non_ascii_letters(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / 'Juegos de Peña' / 'Tag Team Mod 14 ñ é'
            (root / 'game').mkdir(parents=True)
            (root / 'Play.cmd').write_text(ip.windows_scripts('es')['Play.cmd'], encoding='ascii')
            (root / 'game' / 'launch-autopilot.ps1').write_text(
                "param([string]$RuntimeProfile)\r\n"
                "Set-Content -LiteralPath (Join-Path $PSScriptRoot 'seen.txt') -Value ($PSScriptRoot + '|' + "
                "$RuntimeProfile) -Encoding UTF8\r\nexit 0\r\n", encoding='utf-8-sig')
            result = subprocess.run(['cmd.exe', '/d', '/c', 'call', str(root / 'Play.cmd')], cwd=folder,
                                    stdin=subprocess.DEVNULL, capture_output=True, timeout=120)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            seen = (root / 'game' / 'seen.txt').read_text(encoding='utf-8-sig').strip()
            self.assertEqual(seen, str(root / 'game') + '|runtime28')


import unittest.mock  # noqa: E402

if __name__ == '__main__':
    unittest.main()
