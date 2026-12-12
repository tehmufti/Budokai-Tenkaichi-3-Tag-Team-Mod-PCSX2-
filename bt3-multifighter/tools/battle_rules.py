"""Battle rules (F4/F9): CPU level per side, health handicap per fighter, friendly fire. Settings in feature_preferences
(page 'Battle rules'); every default is the earlier behaviour and installs nothing.

- CPU level per side (cpu_level_allies / cpu_level_enemies). The per-CPU COM-level plate of Team Select
  (cpu_difficulty_select) already keeps one level per physical slot in LEVELS (level + 1, 0 = the options' COM
  level) and hands it to the native row filler before any AI loads. While Team Select runs, the watcher fills the
  EMPTY rows of that table with the side's level (service_select): every CPU without its own plate choice gets it,
  the plate opens on it, and a choice made on the plate still wins. Data words only, no guest code. "Your team" is
  every team with a player; CPU only: Team 1; free-for-all: every CPU is an opponent.
- Health handicap (health_player1..4, health_cpu_allies, health_cpu_enemies; 0.5x .. 3x). At match preparation
  every stat row (all forms) of the fighter gets its maximum and current health multiplied: data blocks only, like
  a scenario's authored health. Player Setup edits the players' rows with L1/R1 (team_assignment).
- Friendly fire (friendly_fire): multi_contact's contact predicate admits teammates (multi_contact.valid_code).

Scenarios, Fighter Gauntlet / Tower and the Tag Team Tournament keep their own levels and health.
"""
import struct
import mod_settings

LEVEL_KEYS = ('cpu_level_allies', 'cpu_level_enemies')
LEVELS = {'very_easy': 0, 'easy': 1, 'normal': 2, 'hard': 3, 'very_hard': 4}
PLAYER_HEALTH_KEYS = ('health_player1', 'health_player2', 'health_player3', 'health_player4')
CPU_HEALTH_KEYS = ('health_cpu_allies', 'health_cpu_enemies')
HEALTH_STEP, HEALTH_RANGE = 0.25, (0.5, 3.0)
MAX_HP = 1000000                       # the native cap (fusion_buffs, story_missions max_hp)
ROW, ROW_STRIDE, FORMS = 0x9A4, 164, 5  # stat rows: actor + 0x9A4 + 164 * form; +0x40 current, +0x44 maximum
# Team Select choice words (roster_selection_guard CHOICE = 1 + the row of native_mode_menu.SELECTIONS) -> where the
# humans sit, as cpu_difficulty_select.human reads them: co-op choices put every human on Team 1, free-for-all has no
# teams, the rest seat players on the first physical slots (physical < count). Tournament (22) and Gauntlet (23)
# keep their own levels.
COOP_CHOICES = (4, 11, 14, 16, 19, 21)
FFA_CHOICES = (2, 3, 5, 13, 18)
FIRST_SLOTS = {8: 0, 1: 1, 6: 1, 9: 1, 7: 2, 10: 2, 17: 3, 20: 3, 12: 4, 15: 4}
SELECT_SLOTS = 10


def options(settings):
    return mod_settings.validate_settings(dict(settings) if settings else {})


_saved = [None, None]


def saved_settings():
    """The saved settings file, read again only when it changed (the watcher's menus keep an older copy of some keys)."""
    from pathlib import Path
    try:
        stamp = Path(mod_settings.SETTINGS_PATH).stat().st_mtime_ns
    except OSError:
        stamp = None
    if _saved[0] != stamp or _saved[1] is None:
        try:
            _saved[1] = mod_settings.load_settings()
        except (OSError, ValueError):
            _saved[1] = dict(mod_settings.DEFAULTS)
        _saved[0] = stamp
    return _saved[1]


def human_sides(choice, seats=None):
    """Sides (0/1) holding a player for this Team Select, None for free-for-all, or False when unknown."""
    if seats:
        return {s & 1 for s in seats}
    if choice in COOP_CHOICES:
        return {0}
    if choice in FFA_CHOICES:
        return None
    if choice in FIRST_SLOTS:
        return {p & 1 for p in range(FIRST_SLOTS[choice])}
    return False


def side_levels(settings, sides):
    """(level of side 0, level of side 1), each 0..4 or None (the options' COM level)."""
    o = options(settings)
    allies, enemies = (LEVELS.get(o[k]) for k in LEVEL_KEYS)
    if sides is None:                                  # free-for-all: every CPU is an opponent
        return enemies, enemies
    mine = sides or {0}                                # CPU only: Team 1 counts as yours
    return tuple(allies if side in mine else enemies for side in (0, 1))


def select_levels(settings, choice, seats=None):
    """{physical slot: level + 1} the watcher writes into empty LEVELS rows at Team Select ({} = nothing)."""
    sides = human_sides(choice, seats)
    if sides is False:
        return {}
    levels = side_levels(settings, sides)
    return {p: levels[p & 1] + 1 for p in range(SELECT_SLOTS) if levels[p & 1] is not None}


def service_select(p, settings):
    """Team Select is on screen: fill the empty per-CPU level rows (PINE data writes only). Returns the rows written."""
    import cpu_difficulty_select as cpu
    import team_assignment as menu
    import tag_tournament
    import roster_selection_guard as guard
    o = options(saved_settings() if settings is None else settings)
    if all(o[k] == 'game_default' for k in LEVEL_KEYS):
        return {}
    if p.read_u32(cpu.CONTROL) != cpu.MAGIC or p.read_u32(guard.CONTROL) != guard.MAGIC:
        return {}
    if p.read_u32(tag_tournament.DRAFT) == tag_tournament.DRAFT_MAGIC:
        return {}                                      # the tournament's entrants keep their own levels
    # The committed selection (the word cpu_difficulty_select.human reads), not Player Setup's request word.
    choice = p.read_u32(guard.CONTROL + guard.CHOICE)
    seats = None
    if p.read_u32(menu.MENU + menu.VALID) == 1 and choice in menu.TEAM_CHOICES:
        humans = p.read_u32(menu.MENU + menu.HUMANS)
        if 1 <= humans <= 4:
            seats = [p.read_u32(menu.MENU + menu.SEATS + 4*i) for i in range(humans)]
    wanted = select_levels(o, choice, seats)
    current = struct.unpack('<%dI' % SELECT_SLOTS, p.read(cpu.LEVELS, 4*SELECT_SLOTS))
    written = {}
    for slot, value in wanted.items():
        if current[slot] == 0:
            p.write_u32(cpu.LEVELS + 4*slot, value); written[slot] = value
    return written


# ---------------------------------------------------------------- health handicap
def health_factors(settings, count, seats, battle_mode='teams', present=None, squads=None):
    """{physical: factor} for every present fighter whose factor is not 1. seats: the players' physical seats in
    player order (battle_mode_policy.human_seats)."""
    o = options(settings)
    seats = tuple(seats or ())
    present = (1 << count) - 1 if present is None else present
    if squads is not None:
        mine = {squads.team_of[s] for s in seats}
        allied = lambda i: squads.team_of[i] in mine
    elif battle_mode == 'ffa':
        allied = lambda i: False
    else:
        sides = {s & 1 for s in seats} or {0}
        allied = lambda i: (i & 1) in sides
    out = {}
    for i in range(count):
        if not present & (1 << i):
            continue
        if i in seats:
            factor = o[PLAYER_HEALTH_KEYS[seats.index(i)]] if seats.index(i) < 4 else 1.0
        else:
            factor = o['health_cpu_allies' if allied(i) else 'health_cpu_enemies']
        if factor != 1.0:
            out[i] = float(factor)
    return out


def scaled(value, factor):
    return max(1, min(MAX_HP, int(round(value * factor)))) if value > 0 else value


def health_blocks(ram, factors):
    """[(address, bytes)] scaling the maximum and current health of every form row of those fighters."""
    import fresh_team_combat as core
    u = lambda a: struct.unpack_from('<I', ram, a)[0]
    blocks = []
    for i, factor in sorted(factors.items()):
        actor = u(core.POINTERS + 4*i)
        if not 0x100000 <= actor < len(ram) - 0x1600 or u(actor) != i:
            raise ValueError(f'Health handicap: fighter {i} is not captured')
        forms = u(actor + 0x998)
        if not 1 <= forms <= FORMS:
            raise ValueError(f'Health handicap: fighter {i} has {forms} forms')
        for slot in range(forms):
            row = actor + ROW + ROW_STRIDE*slot
            current, maximum = u(row + 0x40), u(row + 0x44)
            if not 0 < maximum <= MAX_HP or current > maximum:
                continue
            new_max = scaled(maximum, factor)
            new_current = new_max if current == maximum else scaled(current, factor)
            blocks.append((row + 0x40, struct.pack('<2I', new_current, new_max)))
    return blocks


def build_memory(ram, settings=None, seats=(), battle_mode='teams', present=None, squads=None, mission=None,
                 source='<prepared>'):
    """The health handicap of this match (data blocks; nothing when every factor is 1 or a mission is armed)."""
    import fresh_team_combat as core
    if mission is not None:
        return dict(source=str(source), blocks=[], status='BATTLE RULES: THE MISSION KEEPS ITS OWN HEALTH')
    if len(ram) != 0x8000000:
        raise ValueError('Health handicap requires 128 MiB captured RAM')
    count = struct.unpack_from('<I', ram, core.MODE + 4)[0]
    factors = health_factors(settings, count, seats, battle_mode, present, squads)
    blocks = health_blocks(ram, factors)
    return dict(source=str(source), status='HEALTH HANDICAP' if blocks else 'HEALTH HANDICAP OFF',
                factors=factors,
                blocks=[dict(address=p, expected_hex=ram[p:p+len(d)].hex(), data_hex=d.hex()) for p, d in blocks])


# ---------------------------------------------------------------- Player Setup
def step_player_health(settings, player, direction):
    """The player's handicap one step up/down (Player Setup L1/R1), clamped to 0.5x .. 3x. Returns the new value."""
    key = PLAYER_HEALTH_KEYS[player]
    value = options(settings)[key] + direction*HEALTH_STEP
    return round(min(HEALTH_RANGE[1], max(HEALTH_RANGE[0], value)), 2)


def health_label(value):
    text = f'{value:.2f}'.rstrip('0').rstrip('.')
    return text if '.' in text else text + '.0'
