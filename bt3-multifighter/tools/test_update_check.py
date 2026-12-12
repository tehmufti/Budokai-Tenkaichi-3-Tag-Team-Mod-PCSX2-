"""Play's update check (update_check.py): never the network here; every fetch is a fake."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import update_check as u


def installation(root, version='0.1.0-beta.14.7'):
    """<root>/release.json and <root>/game/player-install.json, as install_player writes them."""
    game = Path(root)/'game'
    game.mkdir()
    (game/'player-install.json').write_text('{"schema": 1}', encoding='utf-8')
    (Path(root)/'release.json').write_text(json.dumps(dict(version=version, version_epoch=2)), encoding='utf-8')
    return game


def release(tag, draft=False, page=None):
    return dict(tag_name=tag, draft=draft, prerelease=True,
                html_url=page or f'https://github.com/{u.REPOSITORY}/releases/tag/{tag}')


class Fetch:
    def __init__(self, payload=None, error=None):
        self.payload, self.error, self.calls = payload, error, []

    def __call__(self, url, timeout):
        self.calls.append((url, timeout))
        if self.error:
            raise self.error
        return self.payload


class UpdateCheckTests(unittest.TestCase):
    def check(self, fetch, settings=None, version='0.1.0-beta.14.7', environ=None):
        with tempfile.TemporaryDirectory() as folder:
            game = installation(folder, version)
            return u.check(settings or {}, fetch=fetch, root=game, environ=environ or {})

    def test_a_newer_published_release_is_reported_with_its_page(self):
        fetch = Fetch([release('v0.1.0-beta.14.8'), release('v0.1.0-beta.14.7')])
        result = self.check(fetch)
        self.assertEqual(result['latest'], '0.1.0-beta.14.8')
        self.assertEqual(result['installed'], '0.1.0-beta.14.7')
        self.assertTrue(result['url'].endswith('/releases/tag/v0.1.0-beta.14.8'))

    def test_the_request_is_the_public_list_with_a_three_second_limit_and_nothing_personal(self):
        fetch = Fetch([release('v0.1.0-beta.14.7')])
        self.assertIsNone(self.check(fetch))
        (url, timeout), = fetch.calls
        self.assertEqual(url, f'https://api.github.com/repos/{u.REPOSITORY}/releases?per_page=5')
        self.assertEqual(timeout, 3.0)
        # The real fetcher sends a generic client name and the API media type, nothing else.
        captured = {}

        class Response:
            status = 200
            def read(self, size): return b'[]'
            def __enter__(self): return self
            def __exit__(self, *exc): return False

        def urlopen(request, timeout):
            captured.update(headers=dict(request.header_items()), url=request.full_url, timeout=timeout)
            return Response()
        with mock.patch('urllib.request.urlopen', urlopen):
            self.assertEqual(u.fetch_releases(), [])
        self.assertEqual(captured['headers'], {'User-agent': 'TagTeamMod-update-check',
                                               'Accept': 'application/vnd.github+json'})
        self.assertEqual(captured['timeout'], 3.0)
        self.assertNotIn('?', captured['url'].split('releases', 1)[0])

    def test_same_older_draft_or_unknown_releases_say_nothing(self):
        for payload in ([release('v0.1.0-beta.14.7')], [release('v0.1.0-beta.14.6')],
                        [release('v0.1.0-beta.15.0', draft=True), release('v0.1.0-beta.14.7')],
                        [release('nightly')], [], {'message': 'API rate limit exceeded'}, None):
            with self.subTest(payload=payload):
                self.assertIsNone(self.check(Fetch(payload)))

    def test_offline_and_every_error_are_silent(self):
        for error in (OSError('offline'), TimeoutError(), ValueError('bad json'), RuntimeError('proxy')):
            with self.subTest(error=error):
                self.assertIsNone(self.check(Fetch(error=error)))

    def test_the_setting_and_the_environment_switch_it_off_without_a_request(self):
        for settings, environ in (({'check_for_updates': False}, {}), ({}, {'TTM_NO_UPDATE_CHECK': '1'})):
            with self.subTest(settings=settings, environ=environ):
                fetch = Fetch([release('v0.1.0-beta.99')])
                self.assertIsNone(self.check(fetch, settings, environ=environ))
                self.assertEqual(fetch.calls, [])

    def test_a_developer_folder_never_asks(self):
        fetch = Fetch([release('v0.1.0-beta.99')])
        with tempfile.TemporaryDirectory() as folder:
            self.assertIsNone(u.check({}, fetch=fetch, root=Path(folder), environ={}))
        self.assertEqual(fetch.calls, [])

    def test_a_foreign_page_is_replaced_by_the_releases_page(self):
        result = self.check(Fetch([release('v0.1.0-beta.15', page='https://example.invalid/x')]))
        self.assertEqual(result['url'], u.RELEASES_PAGE)

    def test_versions_compare_numerically(self):
        self.assertLess(u.version_key('0.1.0-beta.14.9'), u.version_key('v0.1.0-beta.14.10'))
        self.assertLess(u.version_key('0.1.0-beta.14'), u.version_key('0.1.0-beta.14.1'))
        self.assertIsNone(u.version_key('latest'))

    def test_the_offer_opens_the_page_only_on_u_in_both_languages(self):
        result = dict(installed='0.1.0-beta.14.7', latest='0.1.0-beta.14.8', url=u.RELEASES_PAGE)
        for language in ('en', 'es'):
            for key, opened in (('u', True), ('x', False), (None, False)):
                with self.subTest(language=language, key=key):
                    lines, pages = [], []
                    self.assertEqual(u.offer(result, language, 'Mod settings.cmd', lines.append,
                                             key=lambda seconds: key, open_page=pages.append), opened)
                    self.assertEqual(pages, [u.RELEASES_PAGE] if opened else [])
                    self.assertIn('0.1.0-beta.14.8', lines[0])
                    self.assertIn('Mod settings.cmd', ' '.join(lines))
        self.assertNotEqual(u.notice(result, 'es')[0], u.notice(result, 'en')[0])

    def test_the_key_wait_ends_after_its_time(self):
        now = [0.0]
        self.assertIsNone(u.wait_for_key(1, kbhit=lambda: False, getch=None, clock=lambda: now[0],
                                         sleep=lambda s: now.__setitem__(0, now[0] + s)))
        self.assertEqual(u.wait_for_key(1, kbhit=lambda: True, getch=lambda: 'U'), 'u')


if __name__ == '__main__':
    unittest.main()
