"""Royal Rumble rules and roster plan (no emulator, no guest code).

A rumble is one match: a roster of entrants (the players' own picks first) arrives one after another, never more
than ten fighters loaded at once (the ten native slots), and the last fighter or team standing wins.

Rules (the setup panel's rows; Mod Settings give the defaults of three of them):
    variant      'ffa' (everyone for themselves) or 'teams' (two teams, entrants alternate)
    entrants     8..30 in the roster
    start        2..8 on the field at "Fight!"
    entry        10..90 seconds between two entrants (steps of 5)
    min_field    2..6: below this many fighters standing the next entrant comes at once
    elimination  'ko', 'ko_ringout' or 'ringout' (Tournament of Power: a KO only stuns)
    cpu          CPU level 0..4 (Very Easy .. Very Hard)
"""
import json
import random
from pathlib import Path

import gauntlet_data

VARIANTS = ('ffa', 'teams')
ELIMINATIONS = ('ko', 'ko_ringout', 'ringout')
ENTRANTS = (8, 30)
START = (2, 8)
ENTRY = (10, 90)
ENTRY_STEP = 5
MIN_FIELD = (2, 6)
LEVELS = gauntlet_data.LEVELS
SLOTS = 10                          # the native selection's five per side
DEFAULTS = dict(variant='ffa', entrants=12, start=4, entry=30, min_field=2, elimination='ko', cpu=2)
SETTING_KEYS = dict(entry='rumble_entry_seconds', min_field='rumble_min_field', elimination='rumble_elimination')
MAX_HUMANS = dict(ffa=4, teams=4)
# Stage ids (battle setup +40) with a ring: ring-outs can happen there. Elsewhere "ring-outs only" still ends,
# because a fighter's third KO eliminates it (rumble_runtime.STUN_LIMIT).
RING_STAGES = {}


class RumbleError(ValueError):
    pass


def family():
    return gauntlet_data.family()


def clamp(value, bounds):
    return max(bounds[0], min(bounds[1], int(value)))


def rules(settings=None, **overrides):
    """The rules dict: DEFAULTS, then the Mod Settings defaults, then explicit values; validated."""
    out = dict(DEFAULTS)
    settings = settings or {}
    for key, name in SETTING_KEYS.items():
        if name in settings:
            out[key] = settings[name]
    out.update(overrides)
    return validate(out)


def validate(r):
    if r.get('variant') not in VARIANTS:
        raise RumbleError('Unknown rumble rules')
    if r.get('elimination') not in ELIMINATIONS:
        raise RumbleError('Unknown elimination rule')
    for key, bounds in (('entrants', ENTRANTS), ('start', START), ('entry', ENTRY), ('min_field', MIN_FIELD),
                        ('cpu', (0, 4))):
        value = r.get(key)
        if type(value) is not int or not bounds[0] <= value <= bounds[1]:
            raise RumbleError(f'{key} must be a whole number {bounds[0]}..{bounds[1]}')
    if r['start'] > r['entrants']:
        raise RumbleError('The start field cannot be larger than the roster')
    out = dict(r)
    if 'player_teams' in out and out['player_teams'] is not None:
        raw_teams = list(out['player_teams'])
        if len(raw_teams) > 4:
            raise RumbleError('At most 4 player team assignments')
        teams = [int(t) for t in raw_teams] + [0] * (4 - len(raw_teams))
        if any(t not in (0, 1) for t in teams):
            raise RumbleError('Player teams must be Team 1 (0) or Team 2 (1)')
        out['player_teams'] = teams
    if 'participants' in out and out['participants'] is not None:
        raw_parts = list(out['participants'])
        if len(raw_parts) > ENTRANTS[1]:
            raise RumbleError(f'At most {ENTRANTS[1]} participants')
        parts = []
        seen_fixed = set()
        for idx, entry in enumerate(raw_parts):
            if entry is None or entry == 'random':
                parts.append(entry)
                continue
            if not isinstance(entry, dict) or 'character' not in entry:
                raise RumbleError('Invalid participant slot entry')
            cid = int(entry['character'])
            costume = int(entry.get('costume', 0))
            if cid < 0 or not 0 <= costume <= 3:
                raise RumbleError('Invalid participant fighter or costume')
            if idx < out['entrants']:
                if cid in seen_fixed:
                    raise RumbleError('Duplicate fixed fighter in Royal Rumble participants')
                seen_fixed.add(cid)
            parts.append({'character': cid, 'costume': costume})
        out['participants'] = parts
    return out


# ---------------------------------------------------------------- roster
def _bt3_base_rows():
    rows = json.loads((Path(__file__).resolve().parent / 'bt3_english_names.json').read_text(encoding='utf-8'))
    return [(r['character_id'], r['base_name']) for r in rows['characters'] if not r.get('form')]


def roster(game=None):
    """[(character, name)] the random picks come from: base forms on BT3 (no transformed duplicates), every
    selectable fighter on BT4."""
    game = game or family()
    if game == 'bt3':
        try:
            pool = _bt3_base_rows()
        except (OSError, ValueError, KeyError):
            pool = []
        if pool:
            return sorted(pool)
    return [(row['id'], row['name']) for row in gauntlet_data.default_roster(game)]


def names(game=None):
    return {row['id']: row['name'] for row in gauntlet_data.default_roster(game or family())}


def pick(count, seed, exclude=(), pool=None, selectable=None):
    """`count` distinct random fighters [(character, name)] (seeded), never one of `exclude`; `selectable`
    (a set of character ids, e.g. the disc's Team Select table) narrows the pool."""
    pool = list(pool if pool is not None else roster())
    taken = set(exclude)
    pool = [(c, n) for c, n in pool if c not in taken and (selectable is None or c in selectable)]
    if len(pool) < count:
        raise RumbleError('Not enough different fighters for this roster size')
    return random.Random(seed).sample(pool, count)


def entry_choices():
    return tuple(range(ENTRY[0], ENTRY[1] + 1, ENTRY_STEP))
