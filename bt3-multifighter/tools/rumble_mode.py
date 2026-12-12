"""Royal Rumble (Modded Modes): setup panel, the Team Select writer, the run plan, arming and the match service.

Flow:
- Modded Modes root row "Royal Rumble" (choice CHOICE) opens the setup panel (the gauntlet's picture style): rules,
  players, entrants, start field, entry timer, minimum field, elimination, CPU level, participants, Continue.
  Participants opens the roster board of the entrants and its portrait picker (rumble_picker).
- Continue publishes the Player Setup receipt (every player on Team 1) and dispatches Team Battle (two teams) or
  Free-for-all. On the Team Select each player picks ONE fighter on Team 1 (CPU only: P1 picks the first entrant).
  When Team 1 is Done the mod writes both sides (five each: the start field, the next entrants loaded as hidden
  reserves, copies for the free slots), arms the story mission + the run and marks Team 2 Done: the arena select.
- fresh_team_trainer installs story_runtime, then rumble_runtime for that match. Fight Again replays the start.
- In the match the watcher calls Service.tick() every loop: the next entrants are loaded into free slots
  (gauntlet_reload.GauntletWorker, no combat hold) and marked READY; the guest does the rest.
"""
import json
import random
import struct
import time
from pathlib import Path

import gauntlet_data
import gauntlet_runtime as rt
import rumble_data as data
import rumble_runtime as runtime
from localization import tr
from native_map import JPN

CHOICE = 24                      # native_mode_menu.SELECTIONS index 23 + 1
# Test aid (the capture rig): every fighter's health in bars (1..4); unset = the native health.
HEALTH_ENV = 'TTM_RUMBLE_HEALTH'


def test_health():
    import os
    try:
        bars = int(os.environ.get(HEALTH_ENV, '0'))
    except ValueError:
        return 0
    return 10000 * bars if 1 <= bars <= 4 else 0
ROOT = Path(__file__).resolve().parents[1]
NEXT = ROOT / 'gauntlets' / 'next-rumble.json'
SELECT_SCENE, MAIN_MENU = 40, 4
# Resource records for the extras' bundles: 12 (handles 2..13). A bundle loaded at the Team Select is never retired
# (extra_reload_retire.receipt), each slot's first mid-match load takes a record for good, later loads of that slot
# retire the previous one, and one record is in transit during a load. So: distinct Team Select extras + recycled
# slots <= EXTRA_RECORDS. The plan preloads at most RECORD_BUDGET distinct extras and, when the start field alone
# has more, leaves that many start slots out of the recycling (their first fighter is their last).
# One record in transit and one spare in case retirement needs a later sweep.
EXTRA_RECORDS = 10
RECORD_BUDGET = 3
LEFT, RIGHT = 0, 1
DISPATCH = dict(teams={0: 8, 1: 1, 2: 7, 3: 17, 4: 12}, ffa={0: 5, 1: 2, 2: 3, 3: 18, 4: 13})

TITLE = 'ROYAL RUMBLE'
INTRO = 'Entrants keep arriving. The last one standing wins.'
ROW_LABELS = dict(variant='Rules', players='Players', player_teams='Player teams', entrants='Entrants',
                  start='Start field', entry='Entry timer', min_field='Minimum field',
                  elimination='Elimination', cpu='CPU level', participants='Participants')
VARIANT_LABELS = dict(ffa='Free-for-all', teams='Two teams')
ELIMINATION_LABELS = dict(ko='KO', ko_ringout='KO or ring-out', ringout='Ring-outs only')
CPU_ONLY = 'CPU only'
SECONDS = '{n} s'
CONTINUE_LABEL = 'Continue'
DEFAULT_PARTICIPANTS = 'Default ({n} pick / Random)'
CUSTOM_PARTICIPANTS = '{fixed} set / {rand} Random'
NOTE_FFA = 'Every fighter for themselves. Pick human or roster fighters, the rest are drawn at random.'
NOTE_TEAMS = 'Two teams; entrants alternate between them. Players pick their team split.'
NOTE_RINGOUT = 'Ring-outs only: a KO stuns. Without a ring, the third KO counts.'
NOTE_FFA_PLAYERS = 'Free-for-all allows CPU only or up to 4 players.'
FOOTER_P1_USA = 'Up/Down select · Left/Right change · Cross continue · Triangle back'
FOOTER_P1_JPN = 'Up/Down select · Left/Right change · Circle continue · Cross back'
FOOTER_P1 = FOOTER_P1_JPN if JPN else FOOTER_P1_USA
FOOTER_ALL = 'Everyone: START join · SELECT leave'
SAY_CHOSEN = 'Royal Rumble: {variant}, {entrants} entrants, {humans} player(s), {start} at the start, one every {entry} s.'
SAY_ARMED = 'Royal Rumble armed: {names} start; {left} more to come.'
SAY_ENTERS = 'Royal Rumble: {name} enters ({n} / {count}).'
SAY_OUT = 'Royal Rumble: {name} is out ({how}), place {place}.'
SAY_LOADED = 'Royal Rumble: {name} ready in slot {slot} ({seconds:.1f} s, the match kept running).'
SAY_LOAD_FAILED = 'Royal Rumble: {name} could not be loaded ({reason}); the rumble goes on without them.'
SAY_WINNER = 'Royal Rumble won by {name} ({elims} elimination(s)).'
SAY_TABLE = 'Royal Rumble result: {place}. {name} - {elims} elimination(s){by}'
SAY_RETRY = 'Royal Rumble: Fight Again - the rumble starts again.'
SAY_CANCELLED = 'Royal Rumble: setup left ({why}).'
SAY_RINGLESS = 'Royal Rumble: this arena has no known ring; a third KO eliminates.'


class Setup:
    def __init__(self, rules, humans=0, seed=None):
        self.rules = data.validate(rules)
        self.humans = humans
        self.seed = int(time.time() * 1000) & 0x7FFFFFFF if seed is None else seed
        if humans > data.MAX_HUMANS[self.rules['variant']]:
            raise data.RumbleError(NOTE_FFA_PLAYERS)

    def describe(self, settings=None):
        r = self.rules
        return tr(SAY_CHOSEN, settings, variant=tr(VARIANT_LABELS[r['variant']], settings), entrants=r['entrants'],
                  humans=self.humans, start=r['start'], entry=r['entry'])


# ---------------------------------------------------------------- the run plan
def seats(variant, humans, player_teams=None):
    """Physical seats of the players (FFA: human_seats order; two teams: team assignment rows)."""
    if humans == 0:
        return ()
    if variant == 'ffa':
        import battle_mode_policy
        return tuple(battle_mode_policy.human_seats('ffa', humans, 0x3FF))
    if humans == 1:
        return (0,)
    import team_assignment as ta
    teams_ = list(player_teams[:humans]) if player_teams else [0] * humans
    return ta.physical_seats(teams_)


def caps_for(setup):
    """(left_picks_needed, right_picks_needed) on the native Team Select."""
    r = setup.rules
    humans = setup.humans
    if humans == 0:
        return (0, 0)
    parts = list(r.get('participants') or []) + [None] * humans
    human_seats = seats(r['variant'], humans, r.get('player_teams'))
    left_cap = sum(1 for k, p in enumerate(human_seats) if (p & 1) == 0 and parts[k] is None)
    right_cap = sum(1 for k, p in enumerate(human_seats) if (p & 1) == 1 and parts[k] is None)
    return (left_cap, right_cap)


def run_plan(setup, picks, right_picks=(), selectable=None, names=None):
    """Everything the run needs. picks: Left Team Select records [(character, costume, items hex)] (and right_picks for Right)."""
    r = setup.rules
    variant, humans = r['variant'], setup.humans
    names = names or data.names()
    player_teams = list(r.get('player_teams') or [0, 0, 0, 0])[:4]
    parts = list(r.get('participants') or []) + [None] * r['entrants']
    left_list = list(picks or ())
    right_list = list(right_picks or ())
    human_seats = seats(variant, humans, player_teams)

    if humans == 0 and not isinstance(parts[0], dict) and parts[0] != 'random' and not left_list and selectable is None and names:
        pass

    def saved_costume(pk):
        # A saved choice past the fighter's own costumes (the old list offered 1-4 to everyone) is an empty slot on
        # the disc that never finishes loading: wear the fighter's last costume instead (the picker's own rule).
        import rumble_picker
        return rumble_picker.effective_costume(pk['character'], int(pk.get('costume', 0)))

    specs = []
    left_i = right_i = 0
    if humans == 0:
        p0 = parts[0]
        if isinstance(p0, dict):
            specs.append((p0['character'], saved_costume(p0), '', None, 0))
        elif p0 != 'random' and left_list:
            c, cos, items = left_list[0]
            specs.append((c, cos, items, None, 0))
        else:
            specs.append((None, 0, '', None, 0))
        fixed_start = 1
    else:
        for k in range(humans):
            p = human_seats[k]
            pk = parts[k]
            team = player_teams[k] if variant == 'teams' else 0
            if isinstance(pk, dict):
                specs.append((pk['character'], saved_costume(pk), '', k, team))
            elif pk == 'random':
                specs.append((None, 0, '', k, team))
            else:
                if (p & 1) == 0:
                    if left_i >= len(left_list):
                        raise ValueError('Team 1 needs every player fighter pick')
                    c, cos, items = left_list[left_i]; left_i += 1
                else:
                    if right_i >= len(right_list):
                        raise ValueError('Team 2 needs every player fighter pick')
                    c, cos, items = right_list[right_i]; right_i += 1
                specs.append((c, cos, items, k, team))
        fixed_start = humans

    picked_chars = {c for c, *_ in specs if c is not None}
    for k in range(fixed_start, r['entrants']):
        pk = parts[k]
        if isinstance(pk, dict) and pk['character'] not in picked_chars:
            specs.append((pk['character'], saved_costume(pk), '', None, None))
            picked_chars.add(pk['character'])
        else:
            specs.append((None, 0, '', None, None))

    need_random = sum(1 for c, *_ in specs if c is None)
    chosen_iter = iter(data.pick(need_random, setup.seed, picked_chars, selectable=selectable))
    counts = [sum(1 for _, _, _, _, t in specs[:humans] if t == 0),
              sum(1 for _, _, _, _, t in specs[:humans] if t == 1)]
    if humans == 0:
        counts[0] = 1
    entrants = []
    for k, (cid, cos, items, human_idx, team) in enumerate(specs):
        if cid is None:
            cid, cname = next(chosen_iter)
        else:
            cname = names.get(cid, f'Fighter {cid}')
        if team is None:
            team = 1 if counts[0] >= counts[1] else 0
            counts[team] += 1
        entry = dict(character=cid, costume=cos, name=cname, human=human_idx, team=team)
        if items:
            entry['record'] = items
        entrants.append(entry)
    for e in entrants:
        e['state'] = runtime.QUEUED
    free = {0: [0, 2, 4, 6, 8], 1: [1, 3, 5, 7, 9]}
    slot_of = {}

    def take(e, side):
        p = free[side].pop(0)
        e['slot'] = p
        slot_of[p] = e
        return p
    # The players' seats, then ensure leaders 0 and 1 (plus remaining start field up to start).
    for k, e in enumerate(entrants[:humans]):
        p = human_seats[k]
        free[p & 1].remove(p); e['slot'] = p; slot_of[p] = e
    need_leaders = int(0 not in slot_of) + int(1 not in slot_of)
    start = max(r['start'], len(slot_of) + need_leaders, 2)
    if 0 not in slot_of:
        pick0 = next((e for e in entrants if 'slot' not in e and (variant != 'teams' or e['team'] == 0)), entrants[0])
        take(pick0, 0)
    if 1 not in slot_of:
        pick1 = next((e for e in entrants if 'slot' not in e and (variant != 'teams' or e['team'] == 1)),
                     next(e for e in entrants if 'slot' not in e))
        take(pick1, 1)
    active = [e for e in entrants if 'slot' in e]
    for e in entrants:
        if len(active) >= start:
            break
        if 'slot' in e:
            continue
        if variant == 'teams':
            side = e['team']
        else:
            side = 0 if len(free[0]) >= len(free[1]) else 1
        if not free[side]:
            continue
        take(e, side); active.append(e)
    if 1 not in slot_of:
        raise ValueError('The start field needs a fighter on each native side')
    for e in active:
        e['state'] = runtime.IN

    def distinct():
        return len({(e['character'], e['costume']) for p, e in slot_of.items() if p >= 2})
    # The next entrants are loaded at the Team Select as hidden reserves while the record budget allows.
    preloaded = 0
    for e in entrants:
        if e['state'] != runtime.QUEUED:
            continue
        side = e['team'] if variant == 'teams' else (0 if len(free[0]) >= len(free[1]) else 1)
        if not free[side]:
            if variant == 'teams':
                continue
            side ^= 1
            if not free[side]:
                break
        p = free[side][0]
        slot_of[p] = e
        # For a long field, keep eight slots recyclable. Short queues
        # need fewer replacements and can still preload a third distinct body.
        if distinct() > (2 if len(entrants) > 12 else RECORD_BUDGET):
            del slot_of[p]
            break
        free[side].pop(0); e['slot'] = p; e['state'] = runtime.READY; preloaded += 1
    # Free slots: a copy of an extra already loaded (same bundle, no new resource record).
    copies = {}
    source = next((e for p, e in sorted(slot_of.items()) if p >= 2), None) or slot_of[0]
    for side in (0, 1):
        for p in free[side]:
            copies[p] = dict(character=source['character'], costume=source['costume'])
    slots = {}
    for p in range(data.SLOTS):
        if p in slot_of:
            e = slot_of[p]; index = entrants.index(e)
            state = rt.ACTIVE if e['state'] == runtime.IN else rt.READY
            slots[p] = dict(state=state, index=index, character=e['character'], hp=test_health(), damage=1000,
                            defense=1000, difficulty=r['cpu'])
        else:
            slots[p] = dict(state=rt.VANISHED, index=0, character=copies[p]['character'], hp=0, damage=1000,
                            defense=1000, difficulty=r['cpu'])
    extras = [p for p in range(2, data.SLOTS)]
    spare = EXTRA_RECORDS - distinct()
    fixed = []
    if spare < len(extras) and len(entrants) - len(slot_of) + distinct() > EXTRA_RECORDS:
        # Too many different extras at the start: the last start slots keep their first fighter only.
        starters_ = sorted((p for p, e in slot_of.items() if p >= 2 and e['state'] == runtime.IN), reverse=True)
        fixed = starters_[:len(extras) - spare]
    recyclable = [p for p in extras if p not in fixed]
    humans_mask = sum(1 << p for p in human_seats)
    run = dict(variant=variant, elimination=r['elimination'], entry_seconds=r['entry'], min_field=r['min_field'],
               cpu=r['cpu'], humans=humans, humans_mask=humans_mask, seats=list(human_seats), seed=setup.seed,
               entrants=[{k: v for k, v in e.items() if k != 'record'} for e in entrants],
               slots=slots, copies=copies,
               slot_entrant={p: entrants.index(e) for p, e in slot_of.items() if e['state'] == runtime.IN},
               preloaded=preloaded, recyclable=recyclable, rules=r)
    return run


def mission(run, game):
    """The story mission the rumble is built on: all ten slots as picked; the start field active, every other slot a
    reserve whose entrance never fires (the rumble admits them); no CPU transformations; an authored win condition
    that never comes true, so the story holds the native result until the rumble names the winner."""
    fighters, events = [], []
    starters = {e['slot'] for e in run['entrants'] if e['state'] == runtime.IN}
    for p in range(data.SLOTS):
        row = run['slots'][p]
        e = run['entrants'][row['index']] if row['state'] != rt.VANISHED else None
        character, costume = (e['character'], e['costume']) if e else (run['copies'][p]['character'], run['copies'][p]['costume'])
        f = dict(id=f'slot{p}', team=(p & 1) + 1, slot=p // 2 + 1, character=character, costume=costume,
                 reserve=p not in starters)
        if test_health() and p in starters:
            f['hp'] = test_health()
        if not (e and e.get('human') is not None):
            f['transformations'] = dict(enabled=False)
            if p in starters:
                f['difficulty'] = run['cpu']
        fighters.append(f)
        if f['reserve']:
            events.append(dict(id=f'reserve{p}', when=dict(type='time', seconds=86400),
                               actions=[dict(type='enter', fighter=f['id'], intro=False)], timeout_seconds=300))
    return dict(schema='tag-team-mission', version=1, game_family=game, player_team=1, player_selection=True,
                menus=dict(retry=True, character_select=True), cpu_profiles={}, id='royal-rumble',
                title='Royal Rumble', description='Generated by the Royal Rumble mode.', stage=None,
                defeat_grace_seconds=300, source=dict(kind='royal-rumble', variant=run['variant']),
                fighters=fighters, events=events, win_when=dict(type='time', seconds=86400), music=None)


def is_rumble(mission_doc):
    return bool(mission_doc) and (mission_doc.get('source') or {}).get('kind') == 'royal-rumble'


def arm(run, game=None):
    import atomic_files
    import story_missions
    game = game or data.family()
    doc = story_missions.validate(mission(run, game))
    story_missions.arm(doc)
    NEXT.parent.mkdir(parents=True, exist_ok=True)
    atomic_files.write_json(NEXT, dict(schema=1, mission=story_missions.digest(doc), run=run, armed=time.time()))
    return doc


def armed(mission_doc):
    """The armed run for this prepared story mission, or None."""
    import atomic_files
    import story_missions
    if not is_rumble(mission_doc):
        return None
    try:
        record = atomic_files.read_json(NEXT)
    except (FileNotFoundError, OSError, ValueError):
        return None
    if record.get('schema') != 1 or record.get('mission') != story_missions.digest(mission_doc):
        return None
    return normalised(record['run'])


def normalised(run):
    run['slots'] = {int(k): v for k, v in run['slots'].items()}
    run['copies'] = {int(k): v for k, v in run.get('copies', {}).items()}
    run['slot_entrant'] = {int(k): v for k, v in run['slot_entrant'].items()}
    return run


def consumed():
    try:
        NEXT.unlink()
    except OSError:
        pass


def disarm():
    import story_missions
    consumed()
    try:
        story_missions.disarm()
    except (OSError, AttributeError):
        pass


def settings_for(settings, run):
    """A rumble match's settings: ring-outs follow its elimination rule; no revive in a free-for-all."""
    out = dict(settings)
    out['tournament_ring_outs'] = run['elimination'] != 'ko'
    out['revive_enabled'] = bool(settings.get('revive_enabled')) and run['variant'] == 'teams'
    return out


# ---------------------------------------------------------------- Team Select: both sides from the run
def selector_lookup(p, obj):
    """{character: (grid, form, base)} of this disc's live Team Select table."""
    total = p.read_u32(obj + 0x9A8 + 4)
    if not 1 <= total <= 512:
        raise ValueError('Team Select character table has an invalid length')
    table = p.read_u32(obj + 0x9B0 + 4)
    rows = list(struct.iter_unpack('<9I', p.read(table, total * 36)))
    lookup = {}
    for grid, row in enumerate(rows):
        for form, cid in enumerate(row[2:2 + row[1]] if row[1] else (row[0],)):
            lookup.setdefault(cid, (grid, form, row[0]))
    return lookup


def side_records(run, side, lookup, originals):
    """5 x 48-byte Team Select records of one side (physical 2 * i + side); a player's own pick keeps its record."""
    blob = bytearray(5 * 48)
    for i in range(5):
        p = 2 * i + side
        if p in originals:
            blob[i * 48:(i + 1) * 48] = originals[p]
            continue
        row = run['slots'][p]
        if row['state'] == rt.VANISHED:
            character, costume = run['copies'][p]['character'], run['copies'][p]['costume']
        else:
            e = run['entrants'][row['index']]
            character, costume = e['character'], e['costume']
        if character not in lookup:
            raise ValueError(f"This disc's Team Select has no fighter {character}")
        grid, form, base = lookup[character]
        struct.pack_into('<8I', blob, i * 48, grid % 7, grid // 7, form, 0, base, 0, costume, character)
    return bytes(blob)


# ---------------------------------------------------------------- the setup panel
ROWS = ('variant', 'players', 'entrants', 'start', 'entry', 'min_field', 'elimination', 'cpu', 'participants', 'continue')
SETTING_H = 24


class Panel:
    def __init__(self, owner):
        self.owner = owner
        self.active = False; self.screen = None; self.row = 0
        self.rules = dict(data.DEFAULTS, player_teams=[0, 0, 0, 0], participants=[None] * data.ENTRANTS[1])
        self.humans = 1
        self.initialized = False; self.preserve = False
        # Views: 'main' (the setup rows), 'participants' (the roster board) and 'picker' (the portrait grid).
        self.view_mode = 'main'; self.part_idx = 0
        self.picker_items = []; self.picker_cursor = 0; self.picker_costume = 0
        self.picker_top = 0; self.picker_last = None
        self.hub = None; self.settings = {}; self.view = None; self.helper = None
        self.input_ready = False; self.drawn = None; self.drawn_at = 0.0; self.dirty = False; self.opened_at = None

    def active_rows(self):
        rows = ['variant', 'players']
        if self.rules['variant'] == 'teams' and self.humans >= 2:
            rows.append('player_teams')
        rows += ['entrants', 'start', 'entry', 'min_field', 'elimination', 'cpu', 'participants', 'continue']
        return rows

    def reset_rules(self):
        try:
            r = data.rules(self.settings)
        except data.RumbleError:
            r = dict(data.DEFAULTS)
        r['player_teams'] = list(self.rules.get('player_teams') or [0, 0, 0, 0])[:4]
        r['participants'] = list(self.rules.get('participants') or [None] * data.ENTRANTS[1])[:data.ENTRANTS[1]]
        r['participants'] += [None] * (data.ENTRANTS[1] - len(r['participants']))
        self.rules = r

    def setup(self):
        return Setup(self.rules, self.humans)

    def load_setup(self, setup):
        r = dict(setup.rules)
        r['player_teams'] = list(r.get('player_teams') or [0, 0, 0, 0])[:4]
        r['participants'] = list(r.get('participants') or [None] * data.ENTRANTS[1])[:data.ENTRANTS[1]]
        r['participants'] += [None] * (data.ENTRANTS[1] - len(r['participants']))
        self.rules = r; self.humans = setup.humans
        self.initialized = True; self.preserve = True

    def assignment_helper(self):
        import team_assignment
        if self.helper is None:
            self.helper = team_assignment.Controller()
        self.helper.view = self.view
        teams_ = list(self.rules.get('player_teams') or [0, 0, 0, 0])[:self.humans]
        self.helper.teams = teams_ if self.rules['variant'] == 'teams' else [0] * self.humans
        self.helper.choice = None
        self.helper.opened_at = self.opened_at
        return self.helper

    def open_hub(self):
        if self.hub is None or self.humans == 0:
            return
        try:
            self.hub.start()
            self.hub.open_setup(self.humans, self.rules['variant'] == 'teams',
                                mode=self.settings.get('controller_checkin'),
                                keep=self.settings.get('keep_controller_checkins'))
        except RuntimeError:
            pass

    def close_hub(self, commit):
        if self.hub is None:
            return
        try:
            self.hub.close_setup(commit)
        except RuntimeError:
            pass

    def ready(self):
        return self.humans < 2 or self.assignment_helper().ready()

    def _participants_summary(self, t):
        n = self.rules['entrants']
        parts = self.rules.get('participants') or []
        fixed = sum(1 for i in range(n) if i < len(parts) and isinstance(parts[i], dict))
        exp_rand = sum(1 for i in range(n) if i < len(parts) and parts[i] == 'random')
        picks = sum(1 for i in range(min(self.humans, n)) if i >= len(parts) or parts[i] is None)
        if fixed == 0 and exp_rand == 0:
            return t(DEFAULT_PARTICIPANTS, n=picks)
        return t(CUSTOM_PARTICIPANTS, fixed=fixed, rand=n - fixed - picks)

    def value(self, kind):
        t = lambda text, **v: tr(text, self.settings, **v)
        r = self.rules
        teams_ = r.get('player_teams') or [0, 0, 0, 0]
        return {'variant': lambda: t(VARIANT_LABELS[r['variant']]),
                'players': lambda: t(CPU_ONLY) if self.humans == 0 else str(self.humans),
                'player_teams': lambda: ' '.join(f'T{teams_[i] + 1}' for i in range(self.humans)),
                'entrants': lambda: str(r['entrants']), 'start': lambda: str(r['start']),
                'entry': lambda: t(SECONDS, n=r['entry']), 'min_field': lambda: str(r['min_field']),
                'elimination': lambda: t(ELIMINATION_LABELS[r['elimination']]),
                'cpu': lambda: t(data.LEVELS[r['cpu']]),
                'participants': lambda: self._participants_summary(t)}[kind]()

    def change(self, kind, step):
        r = self.rules
        cycle = lambda values, value: values[(values.index(value) + step) % len(values)]
        if kind == 'variant':
            r['variant'] = cycle(data.VARIANTS, r['variant'])
            self.humans = min(self.humans, data.MAX_HUMANS[r['variant']])
            self.close_hub(False); self.open_hub()
        elif kind == 'players':
            self.humans = (self.humans + step) % (data.MAX_HUMANS[r['variant']] + 1)
            self.close_hub(False); self.open_hub()
        elif kind == 'player_teams':
            teams_ = list(r.get('player_teams') or [0, 0, 0, 0])
            mask = sum((teams_[i] & 1) << i for i in range(self.humans))
            mask = (mask + step) % (1 << self.humans)
            for i in range(self.humans):
                teams_[i] = (mask >> i) & 1
            r['player_teams'] = teams_
        elif kind == 'entrants':
            r['entrants'] = data.clamp(r['entrants'] + step, data.ENTRANTS)
            r['start'] = min(r['start'], r['entrants'])
            self.part_idx = min(self.part_idx, r['entrants'] - 1)
        elif kind == 'start':
            r['start'] = data.clamp(r['start'] + step, (data.START[0], min(data.START[1], r['entrants'])))
        elif kind == 'entry':
            r['entry'] = cycle(data.entry_choices(), r['entry'])
        elif kind == 'min_field':
            r['min_field'] = data.clamp(r['min_field'] + step, data.MIN_FIELD)
        elif kind == 'elimination':
            r['elimination'] = cycle(data.ELIMINATIONS, r['elimination'])
        elif kind == 'cpu':
            r['cpu'] = (r['cpu'] + step) % len(data.LEVELS)

    def open_picker(self):
        import rumble_picker
        rumble_picker.open_picker(self)
        self.view_mode = 'picker'

    def note(self):
        if self.rules['elimination'] == 'ringout':
            return NOTE_RINGOUT
        return NOTE_FFA if self.rules['variant'] == 'ffa' else NOTE_TEAMS

    def _draw_main(self, im, d, ta, G, fonts, t):
        d.text((18, 10), t(TITLE), font=fonts.truetype('sans-bold', 22), fill=ta.GOLD)
        d.fontmode = '1'
        G._fit(d, (19, 36), t(INTRO), ta.TEXT, width=474)
        font = fonts.truetype('sans-bold', 12)
        rows = self.active_rows()
        h = 22 if len(rows) > 10 else SETTING_H
        y = 58
        for index, kind in enumerate(rows[:-1]):
            sel = self.row == index
            d.rounded_rectangle((14, y, 498, y + h - 3), radius=6, fill=ta.PANEL,
                                outline=ta.GOLD if sel else ta.EDGE, width=2)
            d.text((28, y + 3), t(ROW_LABELS[kind]), font=font, fill=ta.WHITE)
            G._value_chip(d, 498 - 12, y + 2, self.value(kind), font, sel, ta)
            y += h
        sel = self.row == len(rows) - 1
        d.rounded_rectangle((14, y + 1, 498, y + h), radius=6, fill=ta.GOLD if sel else ta.PANEL,
                            outline=ta.GOLD if sel else ta.EDGE, width=2)
        d.text((28, y + 4), t(CONTINUE_LABEL), font=fonts.truetype('sans-bold', 14),
               fill=(ta.BG if sel else ta.WHITE) if self.ready() else ta.DIM)
        if self.humans >= 2:
            seats_ = self.assignment_helper().seats()
            x = 200
            for n in range(self.humans):
                kind_, _, _ = seats_[n] if n < len(seats_) else ('default', '', None)
                color = {'empty': ta.GOLD, 'default': ta.DIM, 'pad': ta.GREEN, 'lost': ta.RED}.get(kind_, ta.DIM)
                if sel and color == ta.GOLD:
                    color = ta.BG
                d.ellipse((x, y + 8, x + 8, y + 16), fill=color)
                d.text((x + 11, y + 4), f'P{n + 1}', font=fonts.truetype('sans-bold', 12), fill=color)
                x += 52
        y += h + 6
        G._wrap(d, t(self.note()), y, fonts.truetype('sans', 11), ta.GOLD, lines=2, x=18, width=476)
        d.rectangle((0, 412, 511, 447), fill=ta.PANEL)
        d.line((0, 412, 511, 412), fill=ta.EDGE)
        G._fit(d, (14, 416), t(FOOTER_P1), ta.TEXT, width=484)
        G._fit(d, (14, 431), t(FOOTER_ALL), ta.GOLD, width=484)

    def picture(self):
        """The view as a 512x448 RGB picture: the setup rows in the panel palette (rectangles), the board and the
        picker in full colour (rumble_picker: one texture)."""
        from PIL import Image, ImageDraw
        import fonts
        import team_assignment as ta
        from gauntlet_mode import Panel as G
        import rumble_picker
        if self.view_mode == 'participants':
            return rumble_picker.board_picture(self.rules, self.humans, self.part_idx, self.settings,
                                               rumble_picker.game_font(),
                                               tr(VARIANT_LABELS[self.rules['variant']], self.settings))
        if self.view_mode == 'picker':
            return rumble_picker.picker_picture(self.rules, self.humans, self.part_idx, self.picker_items,
                                                self.picker_cursor, self.picker_costume, self.picker_top,
                                                self.settings, rumble_picker.game_font())
        t = lambda text, **values: tr(text, self.settings, **values)
        im = Image.new('RGB', (512, 448), ta.BG)
        d = ImageDraw.Draw(im)
        d.rectangle((0, 0, 511, 4), fill=ta.BAR)
        self._draw_main(im, d, ta, G, fonts, t)
        return im.quantize(palette=ta.palette(), dither=Image.Dither.NONE).convert('RGB')

    def tick(self, p):
        import team_assignment as ta
        wanted = (p.read_u32(ta.MENU) == ta.MAGIC and p.read_u32(ta.MENU + ta.STATE) == 1 and
                  p.read_u32(ta.MENU + ta.CHOICE) == CHOICE)
        if not wanted:
            if self.active:
                self.close(p)
            return False
        if not self.active:
            from guest_loading_screen import GuestLoadingScreen
            self.screen = GuestLoadingScreen()
            self.active = True; self.row = 0; self.view_mode = 'main'
            if not self.initialized or not self.preserve:
                self.reset_rules()
                self.initialized = True
            self.preserve = False
            self.humans = min(self.humans, data.MAX_HUMANS[self.rules['variant']])
            self.part_idx = min(self.part_idx, self.rules['entrants'] - 1)
            self.input_ready = False; self.drawn = None; self.dirty = True; self.opened_at = time.monotonic()
            self.open_hub()
            import rumble_picker
            rumble_picker.game_font(p, retry=True)           # the board's lettering (read once, kept)
        p.write_u32(ta.MENU + ta.LEASE, ta.HOST_LEASE)
        p.write_u32(ta.MENU + 16, ta.HOST_LEASE)
        now = time.monotonic()
        if self.hub is not None:
            try:
                self.view = self.hub.snapshot()
            except RuntimeError:
                self.view = None
        buttons = p.read_u32(ta.MENU + ta.BUTTONS)
        if buttons:
            p.write_u32(ta.MENU + ta.BUTTONS, 0)
        from regional import RAW_ACCEPT, RAW_BACK
        if not self.screen.presented(p):
            buttons = 0
        elif not self.input_ready:
            import mode_menu
            self.input_ready = p.read_u32(mode_menu.PAD + 0x150) == 0
            buttons = 0

        if self.view_mode == 'picker':
            import rumble_picker
            done = rumble_picker.picker_input(self, buttons) if buttons else None
            if done == 'back':
                self.view_mode = 'participants'
            elif done == 'set':
                self.view_mode = 'participants'
                self.part_idx = min(self.part_idx + 1, self.rules['entrants'] - 1)   # on to the next entrant
        elif self.view_mode == 'participants':
            import rumble_picker
            self.part_idx = min(self.part_idx, self.rules['entrants'] - 1)
            done = rumble_picker.board_input(self, buttons) if buttons else None
            if done == 'back':
                self.view_mode = 'main'
            elif done == 'open':
                self.open_picker()
        else:
            if buttons & RAW_BACK:
                p.write_u32(ta.MENU + ta.STATE, 0)
                p.write_u32(ta.MENU + ta.VALID, 0)
                self.close(p)
                return True
            rows = self.active_rows()
            self.row = min(self.row, len(rows) - 1)
            if buttons & 0x50:
                self.row = (self.row + (1 if buttons & 0x40 else -1)) % len(rows)
                self.dirty = True
            step = 1 if buttons & 0x20 else -1 if buttons & 0x80 else 0
            kind = rows[self.row]
            if kind == 'participants' and (step or (buttons & RAW_ACCEPT)):
                self.part_idx = min(self.part_idx, self.rules['entrants'] - 1)
                self.view_mode = 'participants'
                self.dirty = True
            elif step and kind != 'continue':
                self.change(kind, step)
                self.dirty = True
            elif (buttons & RAW_ACCEPT) and kind == 'player_teams':
                self.change('player_teams', 1)
                self.dirty = True
            elif (buttons & RAW_ACCEPT) and kind == 'continue' and self.ready():
                self.preserve = True
                setup = self.setup()
                self.close(p, commit=True)
                self.owner.begin(p, setup)
                return True

        parts_state = tuple((x['character'], x.get('costume', 0)) if isinstance(x, dict) else x
                            for x in self.rules['participants'][:self.rules['entrants']])
        state = (self.view_mode, self.row, self.part_idx, self.picker_cursor, self.picker_costume, self.picker_top,
                 self.rules['variant'], self.rules['entrants'], self.rules['start'], self.rules['entry'],
                 self.rules['min_field'], self.rules['elimination'], self.rules['cpu'],
                 tuple(self.rules['player_teams'][:4]), parts_state, self.humans,
                 tuple(self.assignment_helper().seats()) if self.humans >= 2 else (), self.ready())
        if state != self.drawn:
            self.dirty = True
        if self.dirty and now - self.drawn_at >= 0.25:
            if self.view_mode in ('participants', 'picker'):
                import rumble_picker
                rumble_picker.publish(self.screen, self.picture(), client=p)
            else:
                self.screen.show_picture(self.picture(), surface='menu', client=p)
            self.drawn, self.drawn_at, self.dirty = state, now, False
        else:
            self.screen.sync(client=p)
        return True

    def close(self, p, commit=False):
        import mode_menu
        import team_assignment as ta
        p.write_u32(ta.MENU + 28, p.read_u32(mode_menu.PAD + 0x150))
        if self.screen:
            self.screen.hide(client=p)
        if self.active:
            self.close_hub(commit)
        self.screen = None
        self.view_mode = 'main'
        self.active = False

    def shutdown(self):
        if self.active:
            self.close_hub(False)
        self.active = False


# ---------------------------------------------------------------- the controller (menus)
class Controller:
    """Owned by native_mode_menu.Controller (ticked with the gauntlet's)."""

    def __init__(self):
        self.panel = Panel(self)
        self.settings = {}
        self.log = lambda message: None
        self.setup = None
        self.stage = None
        self.run = None
        self.since = 0.0
        self.caps = (0, 0)
        self.saw_select = False
        self.saw_stage = False
        self.auto_skipped_select = False
        self.saved_sides = None
        self.want_reopen = False

    @property
    def pending(self):
        return self.stage is not None

    def _write_receipts(self, p, setup):
        import native_mode_menu as nmm
        import team_assignment as ta
        humans, variant = setup.humans, setup.rules['variant']
        player_teams = list(setup.rules.get('player_teams') or [0, 0, 0, 0])[:4]
        choice = DISPATCH[variant][humans]
        cap_left, cap_right = caps_for(setup)
        self.caps = (cap_left, cap_right)
        if variant == 'teams' and humans >= 2:
            seats_ = ta.physical_seats(player_teams[:humans])
            p.write(ta.MENU + ta.SEATS, struct.pack('<4I', *(seats_ + (0xFFFFFFFF,) * (4 - len(seats_)))))
        p.write_u32(ta.MENU + ta.HUMANS, humans)
        p.write_u32(ta.MENU + ta.VALID, int(variant == 'teams' and humans >= 2))
        p.write(nmm.CONTROL + nmm.RUMBLE_CAP_ROWS, struct.pack('<2B', cap_left, cap_right))
        p.write_u32(nmm.CONTROL + nmm.RUMBLE_CAP_VALID, choice if (cap_left or cap_right) else 0)
        return choice

    def begin(self, p, setup):
        import team_assignment as ta
        self.setup = setup
        self.stage = 'select'; self.since = time.monotonic(); self.run = None
        self.saw_select = False; self.saw_stage = False; self.saved_sides = None; self.want_reopen = False
        choice = self._write_receipts(p, setup)
        self.auto_skipped_select = self.caps == (0, 0)
        p.write_u32(ta.MENU + ta.CHOICE, choice)
        p.write_u32(ta.MENU + ta.STATE, 2)
        self.log(setup.describe(self.settings))

    def rearm_select(self, p, setup):
        """Re-apply Royal Rumble receipts & re-enter select stage when restoring Team Select after a match."""
        import team_assignment as ta
        self.setup = setup
        self.stage = 'select'; self.since = time.monotonic(); self.run = None
        self.saw_select = False; self.saw_stage = False; self.saved_sides = None; self.want_reopen = False
        choice = self._write_receipts(p, setup)
        self.auto_skipped_select = self.caps == (0, 0)
        p.write_u32(ta.MENU + ta.CHOICE, choice)
        disarm()

    def queue_reopen(self, setup=None):
        if setup is not None:
            self.setup = setup
            self.panel.load_setup(setup)
        self.stage = None; self.run = None
        self.want_reopen = True

    def scene(self, p):
        import mode_menu
        manager = p.read_u32(mode_menu.SCENE_MANAGER)
        if not 0x100000 <= manager < 0x1FFF000:
            return None
        return p.read_u32(manager + 0x18)

    def menu_tick(self, p):
        if self.want_reopen:
            import native_mode_menu as nmm
            import team_assignment as ta
            scene = self.scene(p)
            if scene == MAIN_MENU and p.read_u32(nmm.CONTROL) == nmm.MAGIC:
                if p.read_u32(ta.MENU + ta.STATE) == 0:
                    p.write_u32(nmm.CONTROL + nmm.RUMBLE_CAP_VALID, 0)
                    p.write_u32(ta.MENU + ta.VALID, 0)
                    p.write_u32(ta.MENU + ta.CHOICE, CHOICE)
                    p.write_u32(ta.MENU + ta.STATE, 1)
                    self.want_reopen = False
        if self.stage is not None:
            self.select_tick(p)
        return self.panel.tick(p)

    def _pre_mark_side(self, p, side_ptr, run_lookup_default):
        """When cap_left == 0 and cap_right > 0, mark left side Done cleanly so native advances to Right."""
        import tag_tournament as tt
        cid, cos, base = run_lookup_default
        grid, form, base_id = base
        blob = bytearray(5 * 48)
        struct.pack_into('<8I', blob, 0, grid % 7, grid // 7, form, 0, base_id, 0, cos, cid)
        p.write(side_ptr, bytes(blob))
        p.write_u32(side_ptr + tt.SEL_COUNT, 1)
        p.write_u32(side_ptr + tt.SEL_HOVER, 5)
        p.write_u32(side_ptr + tt.SEL_STATE, tt.SEL_DONE)

    def select_tick(self, p):
        import tag_tournament as tt
        scene = self.scene(p)
        cap_left, cap_right = self.caps
        if self.stage == 'select':
            if scene == MAIN_MENU and (self.saw_select or time.monotonic() - self.since > 8.0):
                self.cancel('the Team Select was left', reopen_panel=self.saw_select, p=p); return
            if scene != SELECT_SCENE:
                return
            state = tt.selection_state(p)
            if state is None:
                return
            self.saw_select = True
            obj, sides, stage_open = state
            (lcount, lstate, left), (rcount, rstate, right) = sides
            if stage_open:
                return
            if cap_left == 0 and cap_right > 0 and lstate != tt.SEL_DONE:
                if self.saved_sides is None:
                    self.saved_sides = (bytes(p.read(left, 240)), lcount, p.read_u32(left + tt.SEL_HOVER), lstate,
                                        bytes(p.read(right, 240)), rcount, p.read_u32(right + tt.SEL_HOVER), rstate)
                lookup = selector_lookup(p, obj)
                first_cid = next(iter(lookup))
                self._pre_mark_side(p, left, (first_cid, 0, lookup[first_cid]))
                return
            if cap_left == 0 and cap_right == 0:
                if lstate == tt.SEL_DONE and rstate == tt.SEL_DONE:
                    return
                left_picks, right_picks = [], []
            elif cap_left > 0 and cap_right == 0:
                if lstate != tt.SEL_DONE or rstate == tt.SEL_DONE:
                    return
                left_picks = [(c, k, bytes(items).hex()) for c, k, items in tt.read_selection(p, LEFT)][:cap_left]
                right_picks = []
            elif cap_left == 0 and cap_right > 0:
                if rstate != tt.SEL_DONE:
                    return
                left_picks = []
                right_picks = [(c, k, bytes(items).hex()) for c, k, items in tt.read_selection(p, RIGHT)][:cap_right]
            else:
                if lstate != tt.SEL_DONE or rstate != tt.SEL_DONE:
                    return
                left_picks = [(c, k, bytes(items).hex()) for c, k, items in tt.read_selection(p, LEFT)][:cap_left]
                right_picks = [(c, k, bytes(items).hex()) for c, k, items in tt.read_selection(p, RIGHT)][:cap_right]

            if self.saved_sides is None:
                self.saved_sides = (bytes(p.read(left, 240)), lcount, p.read_u32(left + tt.SEL_HOVER), lstate,
                                    bytes(p.read(right, 240)), rcount, p.read_u32(right + tt.SEL_HOVER), rstate)
            try:
                lookup = selector_lookup(p, obj)
                run = run_plan(self.setup, left_picks, right_picks, selectable=set(lookup))
                originals = {}
                human_seats = seats(run['variant'], run['humans'], self.setup.rules.get('player_teams'))
                parts = self.setup.rules.get('participants') or []
                for k, seat in enumerate(human_seats):
                    if k < len(parts) and parts[k] is not None:
                        continue
                    src = left if (seat & 1) == 0 else right
                    originals[seat] = p.read(src + (seat // 2) * 48, 48)
                left_blob = side_records(run, LEFT, lookup, originals)
                right_blob = side_records(run, RIGHT, lookup, originals)
            except ValueError as error:
                self.log(f'Royal Rumble: {error}')
                return
            p.write(left, left_blob)
            p.write_u32(left + tt.SEL_COUNT, 5)
            p.write_u32(left + tt.SEL_HOVER, 5)
            p.write_u32(left + tt.SEL_STATE, tt.SEL_DONE)
            p.write(right, right_blob)
            p.write_u32(right + tt.SEL_COUNT, 5)
            p.write_u32(right + tt.SEL_HOVER, 5)
            p.write_u32(right + tt.SEL_STATE, tt.SEL_DONE)
            arm(run)
            self.run = run; self.stage = 'armed'; self.since = time.monotonic(); self.saw_stage = False
            starters = [e['name'] for e in run['entrants'] if e['state'] == runtime.IN]
            self.log(tr(SAY_ARMED, self.settings, names=', '.join(starters), left=len(run['entrants']) - len(starters)))
            return
        if self.stage == 'armed':
            if scene == SELECT_SCENE:
                state = tt.selection_state(p)
                if state is not None:
                    _, (left_row, right_row), stage_open = state
                    lcount, lstate, left = left_row
                    rcount, rstate, right = right_row
                    if stage_open:
                        self.saw_stage = True
                    elif self.saw_stage and not stage_open:
                        disarm()
                        self.run = None; self.saw_stage = False
                        if self.auto_skipped_select:
                            import mode_menu
                            from regional import MENU_BACK
                            self.stage = None; self.want_reopen = True
                            if self.setup is not None:
                                self.panel.load_setup(self.setup)
                            p.write_u32(mode_menu.PAD + 0x18C, MENU_BACK)
                            return
                        if self.saved_sides is not None:
                            lb, lc, lh, ls, rb, rc_, rh, rs = self.saved_sides
                            p.write(left, lb); p.write_u32(left + tt.SEL_COUNT, lc)
                            p.write_u32(left + tt.SEL_HOVER, min(lh, 5))
                            p.write(right, rb); p.write_u32(right + tt.SEL_COUNT, rc_)
                            p.write_u32(right + tt.SEL_HOVER, min(rh, 5))
                            if cap_right == 0 and rstate == tt.SEL_DONE:
                                p.write_u32(right + tt.SEL_STATE, 6)
                            self.saved_sides = None
                        self.stage = 'select'; self.since = time.monotonic()
                        return
            if scene == MAIN_MENU and (self.saw_select or time.monotonic() - self.since > 8.0) and NEXT.exists():
                self.cancel('the arena select was left', reopen_panel=True, p=p)
            elif scene not in (MAIN_MENU, SELECT_SCENE) and not NEXT.exists():
                self.stage = None

    def cancel_quiet(self):
        disarm()
        self.stage = None; self.run = None; self.want_reopen = False

    def cancel(self, why, *, reopen_panel=False, p=None):
        disarm()
        self.stage = None; self.run = None
        if p is not None:
            import native_mode_menu as nmm
            p.write_u32(nmm.CONTROL + nmm.RUMBLE_CAP_VALID, 0)
        if reopen_panel and self.setup is not None:
            self.panel.load_setup(self.setup)
            self.want_reopen = True
        self.log(tr(SAY_CANCELLED, self.settings, why=why))


# ---------------------------------------------------------------- the match service (watcher, every loop)
STEP_BUDGET = 1.0
SWEEP_SECONDS = 5.0
LOAD_ATTEMPTS = 2
RECORD_RETRIES = 12


def guest_active(p):
    return runtime.guest_active(p)


def active_summary(run=None):
    """Full 8..30 entrant summary (from the given run dict or armed NEXT json) for the loading screen."""
    if run is None:
        if not NEXT.exists():
            return None
        try:
            import atomic_files
            rec = atomic_files.read_json(NEXT)
            run = normalised(rec['run']) if rec.get('run') else None
        except (FileNotFoundError, OSError, ValueError):
            run = None
    if not run:
        return None
    return dict(
        variant=run.get('variant', 'ffa'),
        elimination=run.get('elimination', 'ko'),
        humans=run.get('humans', 0),
        start=len(run.get('slot_entrant', {})),
        entry_seconds=run.get('entry_seconds', 30),
        min_field=run.get('min_field', 2),
        entrants=[dict(character=e['character'], costume=e.get('costume', 0), team=e.get('team', 0),
                       human=e.get('human'), name=e.get('name', '')) for e in run.get('entrants', ())],
    )


class Service:
    """Loads the next entrants into free slots (queue order) and reports the rumble; reads everything from RAM."""

    def __init__(self, log=print):
        self.log = log
        self.assigned = {}          # physical -> entrant being loaded
        self.failures = {}
        self.last_tick = 0
        self.seen = {}              # entrant -> state last reported
        self.reported_end = False
        self.started = time.time()
        self.events = []
        self.sweeps = {}
        self.retry_at = 0.0
        self.kept = 0

    def note(self, message):
        self.events.append((round(time.time() - self.started, 2), message))
        self.log(message)

    def rc(self, p):
        block = p.read(runtime.RC, 0x200)
        return {k: struct.unpack_from('<I', block, off)[0] for k, off in runtime.R.items()
                if off < 0x200 and k not in ('slot_entrant', 'stuns', 'stun_tick', 'feed_at', 'order')}

    def entrants(self, p, count):
        block = p.read(runtime.ENTRANTS, count * runtime.ENTRANT_STRIDE)
        out = []
        for k in range(count):
            values = struct.unpack_from('<8I', block, k * runtime.ENTRANT_STRIDE)
            out.append(dict(zip(runtime.E, values)))
        return out

    def slot(self, p, physical):
        row = p.read(rt.SLOTS + rt.SLOT_STRIDE * physical, rt.SLOT_STRIDE)
        return {k: struct.unpack_from('<I', row, off)[0] for k, off in rt.S.items()}

    def tick(self, p, worker):
        if not guest_active(p):
            return
        tick = p.read_u32(rt.CONTROL + rt.C['tick'])
        if tick < self.last_tick:
            self.assigned.clear(); self.failures.clear(); self.seen.clear(); self.reported_end = False
            self.note(tr(SAY_RETRY))
        self.last_tick = tick
        r = self.rc(p)
        entrants = self.entrants(p, r['count'])
        if not self.seen and r['elimination'] == runtime.RINGOUT_ONLY:
            from native_map import A
            stage = p.read_u32(A(0x331DC8) + 40)
            if stage not in data.RING_STAGES.get(data.family(), ()):
                self.note(tr(SAY_RINGLESS))
        self.report(p, r, entrants)
        if r['state'] in (runtime.BOARD, runtime.WON) or worker is None:
            return
        deadline = time.monotonic() + STEP_BUDGET
        while True:
            try:
                self.kept = worker.kept() if hasattr(worker, 'kept') else 0
                if worker.job is not None:
                    job = worker.step(p)
                    if job is not None:
                        self.finished(p, job)
                if worker.job is None and worker.form_job is None:
                    r = self.rc(p)
                    self.assign(p, r, self.entrants(p, r['count']), worker)
            except (OSError, ConnectionError):
                raise
            except Exception as error:  # noqa: BLE001 - a rumble load never holds or ends the match
                if type(error).__name__ == 'PineError':
                    raise
                job = worker.job
                if job is not None:
                    worker._fail(job, f'{type(error).__name__}: {error}')
                    self.finished(p, job)
                else:
                    self.note(f'Royal Rumble: {type(error).__name__}: {error}')
                return
            if worker.job is None or time.monotonic() > deadline:
                return
            time.sleep(0.01)

    def report(self, p, r, entrants):
        for k, e in enumerate(entrants):
            before = self.seen.get(k)
            if before == e['state']:
                continue
            self.seen[k] = e['state']
            if before is None:
                continue
            name = self.name(e['character'])
            if e['state'] == runtime.IN:
                self.note(tr(SAY_ENTERS, name=name, n=r['entered'], count=r['count']))
            elif e['state'] == runtime.OUT:
                how = 'ring-out' if r['ringout'] else 'KO'
                if e['killer'] < len(entrants):
                    how += ' by ' + self.name(entrants[e['killer']]['character'])
                self.note(tr(SAY_OUT, name=name, how=how, place=e['place']))
        if r['state'] in (runtime.BOARD, runtime.WON) and not self.reported_end:
            self.reported_end = True
            for line in self.table(r, entrants):
                self.note(line)

    def table(self, r, entrants):
        """The full result: every entrant by place, with eliminations and who eliminated them."""
        lines = []
        if r['winner'] < len(entrants):
            w = entrants[r['winner']]
            lines.append(tr(SAY_WINNER, name=self.name(w['character']), elims=w['elims']))
        ranked = sorted(range(len(entrants)), key=lambda k: (entrants[k]['place'] or 999, k))
        for k in ranked:
            e = entrants[k]
            by = ''
            if e['killer'] < len(entrants):
                by = ' (out by ' + self.name(entrants[e['killer']]['character']) + ')'
            lines.append(tr(SAY_TABLE, place=e['place'] or '-', name=self.name(e['character']), elims=e['elims'], by=by))
        return lines

    @staticmethod
    def name(character):
        import gauntlet_mode
        return gauntlet_mode.fighter_name(character)

    def free_slot(self, p, side=None):
        for physical in range(2, data.SLOTS):
            if physical in self.assigned or (side is not None and physical & 1 != side):
                continue
            s = self.slot(p, physical)
            if s['state'] == rt.VANISHED and p.read_u32(rt.GATES + 4 * physical):
                return physical, s
        return None, None

    def sweep(self, p, worker):
        retained = getattr(worker, 'retained', None)
        if not retained or not hasattr(worker, 'sweep'):
            return False
        now = time.monotonic()
        for physical in range(2, data.SLOTS):
            if physical in self.assigned or not retained.get(physical) or self.sweeps.get(physical, 0) > now:
                continue
            s = self.slot(p, physical)
            if s['state'] == rt.VANISHED and p.read_u32(rt.GATES + 4 * physical):
                self.sweeps[physical] = now + SWEEP_SECONDS
                if worker.sweep(p, physical):
                    return True
        return False

    def assign(self, p, r, entrants, worker):
        if self.sweep(p, worker) or time.monotonic() < self.retry_at:
            return
        busy = set(self.assigned.values())
        todo = [k for k, e in enumerate(entrants) if e['state'] == runtime.QUEUED and k not in busy]
        for k in todo:
            e = entrants[k]
            side = e['team'] if r['variant'] == runtime.TEAMS and e['team'] < 2 else None
            physical, s = self.free_slot(p, side)
            if physical is None:
                if side is None:
                    return
                continue                    # that team has no free slot: a later entrant of the other team may load
            import fresh_team_combat as core
            actor = p.read_u32(core.POINTERS + 4 * physical)
            model = p.read_u32(core.MODELS + 4 * p.read_u32(actor + 12))
            slot_row = actor + 0x9A4 + 164 * p.read_u32(actor + 0x994)
            costume = p.read(runtime.RC + runtime.COSTUMES + k, 1)[0]
            if p.read_u32(model + 12) == e['character'] and p.read_u32(slot_row + 4) == costume:
                self.ready(p, physical, k, e, 0.0)
                return
            if worker.recycle(p, physical, e['character'], costume, tag=k):
                self.assigned[physical] = k
            return

    def ready(self, p, physical, k, e, seconds):
        row = rt.SLOTS + rt.SLOT_STRIDE * physical
        p.write(row + rt.S['hp'], struct.pack('<4I', test_health(), 1000, 1000, self.cpu(p)))
        p.write(row + rt.S['wave'], struct.pack('<2I', 0, k))
        p.write_u32(row + rt.S['character'], e['character'])
        p.write_u32(row + rt.S['state'], rt.READY)
        entrant = runtime.ENTRANTS + runtime.ENTRANT_STRIDE * k
        p.write_u32(entrant + runtime.E['slot'], physical)
        p.write_u32(entrant + runtime.E['state'], runtime.READY)
        self.note(tr(SAY_LOADED, None, name=self.name(e['character']), slot=physical, seconds=seconds))

    def finished(self, p, job):
        physical = job['physical']
        k = self.assigned.pop(physical, job.get('tag'))
        if k is None:
            return
        r = self.rc(p)
        entrants = self.entrants(p, r['count'])
        e = entrants[k]
        if job['phase'] == 'done':
            self.ready(p, physical, k, e, job.get('seconds', 0.0))
            return
        self.failures[k] = self.failures.get(k, 0) + 1
        limit = LOAD_ATTEMPTS
        # A failed load never cascades into the next entrants: the next try waits.
        self.retry_at = time.monotonic() + 2.0
        if job.get('reason') == 'io: job ended with status 130':
            # The resource records ran out: wait for superseded bundles to be retired (sweep), then try again.
            limit = RECORD_RETRIES if self.kept else LOAD_ATTEMPTS + 1
            self.retry_at = time.monotonic() + (2.0 if self.kept else 5.0); self.sweeps.clear()
        if self.failures[k] >= limit:
            p.write_u32(runtime.ENTRANTS + runtime.ENTRANT_STRIDE * k + runtime.E['state'], runtime.SKIPPED)
            self.note(tr(SAY_LOAD_FAILED, None, name=self.name(e['character']), reason=job.get('reason', '?')))

    def cpu(self, p):
        """The run's CPU level (the start field's slot rows carry it)."""
        for physical in range(data.SLOTS):
            level = self.slot(p, physical)['difficulty']
            if level <= 4:
                return level
        return 2
