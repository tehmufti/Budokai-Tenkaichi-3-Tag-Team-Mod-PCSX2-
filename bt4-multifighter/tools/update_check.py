"""Play's update check: is a newer Tag Team Mod release published on the mod's GitHub releases page?

One plain HTTPS GET of the PUBLIC releases list of the mod's repository (no account, no token). It sends a generic
client name and nothing else about the player: no paths, no user or machine name, no installed files. It gives up
after 3 seconds and stays silent when offline or on any error, so Play never waits on it for long.

Off when:
  - Mod Settings > Launch options > "Check for updates (restart)" (check_for_updates) is off;
  - the environment variable TTM_NO_UPDATE_CHECK is set (test runs and rigs set it);
  - this is not a player installation (a developer folder has no release.json beside game/).

Tests never reach the network: check() takes the fetcher as an argument, and only main() passes the real one.
Run: python tools/update_check.py [--prompt]   (--prompt: offer to open the download page for a few seconds)
"""
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPOSITORY = 'tehmufti/Budokai-Tenkaichi-3-Tag-Team-Mod-PCSX2-'
# The list, not /releases/latest: every release of the mod is a prerelease, and /latest skips prereleases.
API = f'https://api.github.com/repos/{REPOSITORY}/releases?per_page=5'
RELEASES_PAGE = f'https://github.com/{REPOSITORY}/releases'
USER_AGENT = 'TagTeamMod-update-check'
TIMEOUT = 3.0
SETTING = 'check_for_updates'
DISABLE_ENV = 'TTM_NO_UPDATE_CHECK'
PROMPT_SECONDS = 8

TEXT = {
    'en': {
        'newer': 'A newer Tag Team Mod release is available: {latest} (this installation: {installed}).',
        'how': 'Download its updater from {url}; it keeps your memory cards and settings.',
        'prompt': 'Press U within {seconds} seconds to open the download page, or any other key to continue.',
        'opened': 'Opened the download page. The game starts now.',
        'off': 'Turn this check off in {settings} > Launch options (restart).',
    },
    'es': {
        'newer': 'Hay una versión más reciente del Tag Team Mod: {latest} (esta instalación: {installed}).',
        'how': 'Descarga su actualizador desde {url}; conserva tus tarjetas de memoria y tus ajustes.',
        'prompt': 'Pulsa U antes de {seconds} segundos para abrir la página de descarga, u otra tecla para seguir.',
        'opened': 'Se ha abierto la página de descarga. El juego empieza ahora.',
        'off': 'Puedes desactivar esta comprobación en {settings} > Opciones de inicio (reiniciar).',
    },
}


def text(key, language='en', **values):
    table = TEXT.get(language, TEXT['en'])
    return table.get(key, TEXT['en'][key]).format(**values)


def version_key(value):
    """'0.1.0-beta.14.7' or the tag 'v0.1.0-beta.14.7' -> (0, 1, 0, 14, 7); None for anything else."""
    match = re.fullmatch(r'v?(\d+)\.(\d+)\.(\d+)-beta\.(\d+)(?:\.(\d+))?', str(value or '').strip())
    return tuple(int(part or 0) for part in match.groups()) if match else None


def installed_version(root=None):
    """The release this player installation runs (<installation>/release.json), None in a developer folder."""
    root = Path(root or ROOT)
    if not (root / 'player-install.json').is_file():
        return None
    try:
        release = json.loads((root.parent / 'release.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    version = release.get('version') if isinstance(release, dict) else None
    return version if version_key(version) else None


def enabled(settings, environ=None):
    environ = os.environ if environ is None else environ
    if environ.get(DISABLE_ENV):
        return False
    return not (isinstance(settings, dict) and settings.get(SETTING) is False)


def latest(releases):
    """The newest published release of the list (GitHub returns the newest first): (version, page) or None."""
    if not isinstance(releases, list):
        return None
    for release in releases:
        if not isinstance(release, dict) or release.get('draft'):
            continue
        tag = str(release.get('tag_name') or '')
        if version_key(tag):
            page = release.get('html_url')
            if not (isinstance(page, str) and page.startswith('https://github.com/' + REPOSITORY + '/')):
                page = RELEASES_PAGE
            return tag.lstrip('v'), page
        return None   # the newest release has a name this check does not understand: say nothing
    return None


def fetch_releases(url=API, timeout=TIMEOUT):
    """The real fetcher (main() only). A generic client name and the API's media type; no other header."""
    import urllib.request
    request = urllib.request.Request(url, headers={'User-Agent': USER_AGENT,
                                                   'Accept': 'application/vnd.github+json'})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        if getattr(response, 'status', 200) != 200:
            return None
        return json.loads(response.read(1 << 20).decode('utf-8'))


def check(settings=None, *, fetch, root=None, environ=None):
    """{'installed', 'latest', 'url'} when a newer release is published, else None. Never raises."""
    try:
        if not enabled(settings, environ):
            return None
        installed = installed_version(root)
        if installed is None:
            return None
        found = latest(fetch(API, TIMEOUT))
        if found is None:
            return None
        version, page = found
        if version_key(version) <= version_key(installed):
            return None
        return dict(installed=installed, latest=version, url=page)
    except Exception:  # noqa: BLE001 - offline, a time-out, a proxy, an API change: Play goes on silently
        return None


def notice(result, language='en', settings_name='Mod settings'):
    return [text('newer', language, **result), text('how', language, url=result['url']),
            text('off', language, settings=settings_name)]


def wait_for_key(seconds, kbhit=None, getch=None, clock=None, sleep=None):
    """The key pressed within `seconds` (lower case), or None. Windows console only; elsewhere None at once."""
    import time
    if kbhit is None:
        try:
            import msvcrt
        except ImportError:
            return None
        if not sys.stdin or not sys.stdin.isatty():
            return None
        kbhit, getch = msvcrt.kbhit, msvcrt.getwch
    clock, sleep = clock or time.monotonic, sleep or time.sleep
    end = clock() + seconds
    while clock() < end:
        if kbhit():
            try:
                return str(getch()).lower()
            except Exception:  # noqa: BLE001
                return None
        sleep(0.05)
    return None


def offer(result, language='en', settings_name='Mod settings', say=print, key=None, open_page=None):
    """Show the notice; on Windows, open the download page when the player presses U (the default is to go on)."""
    for line in notice(result, language, settings_name):
        say(line)
    key = wait_for_key if key is None else key
    say(text('prompt', language, seconds=PROMPT_SECONDS))
    if key(PROMPT_SECONDS) == 'u':
        if open_page is None:
            import webbrowser
            open_page = webbrowser.open
        try:
            open_page(result['url'])
            say(text('opened', language))
        except Exception:  # noqa: BLE001
            pass
        return True
    return False


def load_settings():
    try:
        import mod_settings
        return mod_settings.load_settings()
    except Exception:  # noqa: BLE001
        return {}


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors='backslashreplace')
        except (AttributeError, ValueError, OSError):
            pass
    settings = load_settings()
    result = check(settings, fetch=fetch_releases)
    if result is None:
        return 0
    language = settings.get('language') if settings.get('language') in TEXT else 'en'
    try:
        import localization
        settings_name = localization.entry('mod_settings')
    except Exception:  # noqa: BLE001
        settings_name = 'Mod settings'
    if '--prompt' in argv and os.name == 'nt':
        offer(result, language, settings_name)
    else:
        for line in notice(result, language, settings_name):
            print(line, flush=True)
    return 0


if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    raise SystemExit(main())
