"""Royal Rumble: rules, roster plan, story mission, the guest program (interpreted MIPS over a synthetic match),
the HUD texts, the host service and the menu entry."""
import contextlib
import json
import struct
import unittest

import rumble_data as data
import rumble_mode as mode
import rumble_runtime as rr
import gauntlet_runtime as rt
import story_missions
import story_runtime as story
import fresh_team_combat as core
import team_participation as part
import guest_killfeed as feed
import tournament_ringout as ring
from native_map import A, ACTOR_HZ, GP, GPO
from test_gauntlet import Guest, MANAGER, ACTOR, MODEL, HP

PICK = [(3, 0, '00' * 16)]          # P1's (or the CPU-only first) pick: Goku (End)


def plan(**rules):
    humans = rules.pop('humans', 0)
    picks = rules.pop('picks', PICK)
    seed = rules.pop('seed', 7)
    setup = mode.Setup(dict(data.DEFAULTS, **rules), humans, seed=seed)
    run = mode.run_plan(setup, picks)
    return mode.normalised(json.loads(json.dumps(run)))


# ---------------------------------------------------------------- rules and plan
class RulesTests(unittest.TestCase):
    def test_defaults_and_mod_settings(self):
        r = data.rules({'rumble_entry_seconds': 45, 'rumble_min_field': 3, 'rumble_elimination': 'ringout'})
        self.assertEqual((r['entry'], r['min_field'], r['elimination'], r['variant']), (45, 3, 'ringout', 'ffa'))
        self.assertEqual(data.rules()['entry'], 30)
        with self.assertRaises(data.RumbleError):
            data.rules(entrants=31)
        with self.assertRaises(data.RumbleError):
            data.rules(entrants=8, start=9)
        with self.assertRaises(data.RumbleError):
            mode.Setup(data.DEFAULTS, humans=5)              # at most 4 players in Royal Rumble

    def test_random_picks_are_distinct_seeded_and_exclude(self):
        a = data.pick(20, 5, exclude={3})
        self.assertEqual(a, data.pick(20, 5, exclude={3}))
        self.assertEqual(len({c for c, _ in a}), 20)
        self.assertNotIn(3, {c for c, _ in a})
        self.assertNotEqual(a, data.pick(20, 6, exclude={3}))
        with self.assertRaises(data.RumbleError):
            data.pick(5, 1, selectable={1, 2})
        with self.assertRaises(data.RumbleError):
            data.rules(participants=[{'character': 3, 'costume': 0}, {'character': 3, 'costume': 1}])

    def test_ffa_multi_player_and_custom_participants(self):
        # 4P FFA uses sequential left seats (0, 2, 4, 6); explicit participants pre-fill without taking select picks.
        setup = mode.Setup(dict(data.DEFAULTS, variant='ffa', entrants=12, start=4,
                                  participants=[None, 'random', {'character': 50, 'costume': 2}] + [None]*9),
                           humans=4, seed=9)
        self.assertEqual(mode.caps_for(setup), (2, 0))
        run = mode.run_plan(setup, [(3, 0, ''), (34, 1, '')])
        self.assertEqual(run['seats'], [0, 2, 4, 6])
        self.assertEqual(run['humans_mask'], 0b01010101)
        import rumble_picker as rp                                              # costume 2, or 50's last one
        self.assertEqual((run['entrants'][0]['character'], run['entrants'][2]['character'], run['entrants'][2]['costume']),
                         (3, 50, rp.effective_costume(50, 2)))
        self.assertEqual(len({e['character'] for e in run['entrants']}), 12)
        # Two teams with split player_teams preserves custom assignments on both sides.
        tsetup = mode.Setup(dict(data.DEFAULTS, variant='teams', entrants=10, start=2,
                                   player_teams=[0, 1, 0, 0]), humans=2, seed=11)
        self.assertEqual(mode.caps_for(tsetup), (1, 1))
        trun = mode.run_plan(tsetup, [(3, 0, '')], [(34, 0, '')])
        self.assertEqual(trun['seats'], [0, 1])
        self.assertEqual((trun['entrants'][0]['slot'], trun['entrants'][1]['slot']), (0, 1))
        summary = mode.active_summary(trun)
        self.assertEqual((summary['variant'], len(summary['entrants'])), ('teams', 10))

    def test_ffa_plan(self):
        run = plan(entrants=12, start=4)
        self.assertEqual(len(run['entrants']), 12)
        self.assertEqual(run['entrants'][0]['character'], 3)
        starters = [e for e in run['entrants'] if e['state'] == rr.IN]
        self.assertEqual(sorted(e['slot'] for e in starters), [0, 1, 2, 3])
        self.assertEqual(run['slot_entrant'], {e['slot']: run['entrants'].index(e) for e in starters})
        ready = [e for e in run['entrants'] if e['state'] == rr.READY]
        self.assertTrue(ready)
        self.assertEqual([run['entrants'].index(e) for e in ready], list(range(4, 4 + len(ready))))   # in order
        extras = {(e['character'], e['costume']) for e in starters + ready if e['slot'] >= 2}
        self.assertLessEqual(len(extras), mode.RECORD_BUDGET)
        self.assertLessEqual(len(extras) + min(len(run['recyclable']), 12 - len(starters + ready)), mode.EXTRA_RECORDS)
        full = plan(entrants=30, start=4)
        fixed = {(e['character'], e['costume']) for e in full['entrants']
                 if e['state'] in (rr.IN, rr.READY) and e['slot'] >= 2}
        self.assertEqual(len(full['recyclable']), 8)
        self.assertLessEqual(len(fixed) + len(full['recyclable']) + 2, 12)
        self.assertEqual(run['recyclable'], list(range(2, 10)))
        big = plan(entrants=30, start=8)                          # six different extras at the start
        d = len({(e['character'], e['costume']) for e in big['entrants'] if e.get('slot', 0) >= 2})
        self.assertEqual(d + len(big['recyclable']), mode.EXTRA_RECORDS)
        self.assertTrue(all(big['slots'][p]['state'] == rt.ACTIVE for p in set(range(2, 10)) - set(big['recyclable'])))
        self.assertEqual(set(run['slots']), set(range(10)))
        for p, row in run['slots'].items():
            if row['state'] == rt.VANISHED:
                self.assertIn(p, run['copies'])
        self.assertEqual(run['humans_mask'], 0)

    def test_teams_plan_with_two_players(self):
        run = plan(variant='teams', entrants=10, start=4, humans=2, picks=[(3, 0, ''), (34, 1, '')])
        e = run['entrants']
        self.assertEqual((e[0]['slot'], e[1]['slot']), (0, 2))                  # the players' Team 1 seats
        self.assertEqual(run['humans_mask'], 0b101)
        for x in e:
            if 'slot' in x:
                self.assertEqual(x['slot'] & 1, x['team'])                     # a slot's native side = its team
        teams = [x['team'] for x in e]
        self.assertLessEqual(abs(teams.count(0) - teams.count(1)), 1)
        self.assertIn(1, {x['slot'] for x in e if x['state'] == rr.IN})     # the other leader starts

    def test_mission_validates_and_holds_both_sides(self):
        for rules in (dict(entrants=12, start=4), dict(variant='teams', entrants=8, start=2),
                      dict(entrants=30, start=8)):
            run = plan(**rules)
            doc = story_missions.validate(mode.mission(run, data.family()))
            self.assertTrue(mode.is_rumble(doc))
            reserves = [f for f in doc['fighters'] if f['reserve']]
            self.assertTrue({f['team'] for f in reserves} == {1, 2})          # a pending entrance on both sides
            self.assertTrue(all(f['slot'] > 1 for f in reserves))
            self.assertEqual(len(doc['fighters']), 10)

    def test_settings_for(self):
        run = plan(elimination='ringout')
        self.assertTrue(mode.settings_for({'revive_enabled': True}, run)['tournament_ring_outs'])
        self.assertFalse(mode.settings_for({'revive_enabled': True}, run)['revive_enabled'])
        self.assertFalse(mode.settings_for({}, plan())['tournament_ring_outs'])
        teams = plan(variant='teams')
        self.assertTrue(mode.settings_for({'revive_enabled': True}, teams)['revive_enabled'])

    def test_team_select_records(self):
        run = plan(entrants=12, start=4)
        lookup = {c: (c, 0, c) for c in range(256)}
        original = bytes(range(48))
        left = mode.side_records(run, 0, lookup, {0: original})
        right = mode.side_records(run, 1, lookup, {})
        self.assertEqual(left[:48], original)                                   # the player's own pick is kept
        for side, blob in ((0, left), (1, right)):
            for i in range(5):
                p = 2 * i + side
                if p == 0:
                    continue
                row = run['slots'][p]
                want = run['copies'][p]['character'] if row['state'] == rt.VANISHED else run['entrants'][row['index']]['character']
                self.assertEqual(struct.unpack_from('<I', blob, i * 48 + 28)[0], want)


# ---------------------------------------------------------------- the guest program
class World:
    def __init__(self, run):
        segments = [dict(address=p, data_hex=d.hex()) for p, d in rr.code_blocks()]
        self.m = Guest(dict(segments=segments)); m = self.m
        self.m.instruction_budget = 600000
        self.calls = []
        count = 10
        m.w(core.MODE, 1); m.w(core.MODE + 4, count); m.w(core.MODE + 8, MANAGER); m.w(core.MODE + 12, count)
        m.w(MANAGER, 2); m.w(GP + GPO(-22364), MANAGER)
        for i in range(count):
            a, mo = ACTOR(i), MODEL(i)
            m.w(core.POINTERS + 4 * i, a); m.w(a, i); m.w(a + 8, i & 1); m.w(a + 12, i)
            m.w(core.MODELS + 4 * i, mo); m.w(mo + 4, 1); m.w(mo + 8, 1); m.w(mo + 12, 100 + i); m.w(mo + 16, i)
            m.w(a + 0x994, 0); m.w(a + 0x998, 1); m.w(a + 0x948, 11); m.w(a + 0x94C, 0xFFFFFFFF)
            active = run['slots'][i]['state'] == rt.ACTIVE
            m.w(HP(i), 40000 if active else 0); m.w(HP(i) + 4, 40000)
            m.w(a + 0x1278, 1)
        m.w(story.CONTROL, story.MAGIC); m.w(story.CONTROL + 4, MANAGER)
        m.w(feed.CONTROL, 1); m.w(feed.CONTROL + 8, count)
        rc, rows, strings = rr.tables(run)
        timing = dict(vanish=1, release=0.5, banner=1, board=1, stun=1)
        run = dict(run, timing=timing, entry_seconds=run['entry_seconds'])
        rc, rows, strings = rr.tables(run)
        m.write(rr.RC, rc); m.write(rr.ENTRANTS, rows); m.write(rr.STRINGS, strings)
        c = rt.CONTROL
        values = dict(magic=rt.MAGIC, manager=MANAGER, count=count, cleanup=0, gate_mask=0x3FC, waves=1,
                      participants=0x3FF, player_mask=0x3FF, vanish=ACTOR_HZ, release=ACTOR_HZ // 2,
                      order_count=count, spectate=int(run['humans'] == 0))
        for k, v in values.items():
            m.w(c + rt.C[k], v)
        for p, row in run['slots'].items():
            for k, v in row.items():
                m.w(rt.SLOTS + p * rt.SLOT_STRIDE + rt.S[k], v)
        for address, name in ((story.ARRIVAL, 'arrival'), (A(0x1BB478), 'difficulty'), (A(0x1E0290), 'action'),
                              (A(0x23FF78), 'ground')):
            m.callbacks[address] = self.stub(name)
        self.levels = (6, 13, 21, 29, 99) if data.family() == 'bt4' else (0, 6, 13, 21, 29)
        m.callbacks[A(0x261738)] = lambda vm: vm.r.__setitem__(2, self.levels[vm.r[4]])

    def stub(self, name):
        def call(m):
            self.calls.append((name, m.r[4], m.r[5])); m.r[2] = 1
        return call

    def update(self, n=1):
        for _ in range(n):
            self.m.r[29] = 0x2000000 - 0x100; self.m.r[31] = 0xFEED0000
            self.m.run(rt.UPDATE)

    def rc(self, key):
        return self.m.u(rr.RC + rr.R[key])

    def entrant(self, k, key):
        return self.m.u(rr.ENTRANTS + k * rr.ENTRANT_STRIDE + rr.E[key])

    def slot(self, p, key):
        return self.m.u(rt.SLOTS + p * rt.SLOT_STRIDE + rt.S[key])

    def ko(self, p, killer=None):
        self.m.w(HP(p), 0)
        if killer is not None:
            ev = feed.EVENTS
            for off in range(0, 32 * (feed.MAX_EVENTS - 1)):
                pass
            self.m.w(ev, self.m.u(feed.CONTROL + 12)); self.m.w(ev + 12, p); self.m.w(ev + 16, killer)
            self.m.w(ev + 28, 1)

    def fight(self):
        self.m.w(story.CONTROL + 12, 1); self.update()

    def load(self, k, p):
        """The host made entrant k READY in hidden slot p (as rumble_mode.Service.ready)."""
        row = rt.SLOTS + rt.SLOT_STRIDE * p
        self.m.w(row + rt.S['state'], rt.READY); self.m.w(row + rt.S['index'], k)
        self.m.w(rr.ENTRANTS + k * rr.ENTRANT_STRIDE + rr.E['slot'], p)
        self.m.w(rr.ENTRANTS + k * rr.ENTRANT_STRIDE + rr.E['state'], rr.READY)


def no_preloads(run):
    for e in run['entrants']:
        if e['state'] == rr.READY:
            e['state'] = rr.QUEUED; run['slots'][e.pop('slot')]['state'] = rt.VANISHED
    return run


def until(w, condition, limit):
    for _ in range(limit):
        if condition():
            return True
        w.update()
    return condition()


class GuestTests(unittest.TestCase):
    def test_costume_survives_the_background_queue(self):
        run = no_preloads(plan(entrants=30, start=4))
        e = run['entrants'][4]
        e['character'], e['costume'] = 3, 1
        w = World(run)
        w.fight()
        p = FakePine(w.m)
        service = mode.Service(log=lambda *_: None)
        worker = FakeWorker()
        calls = []
        worker.recycle = lambda p, slot, cid, costume, tag: calls.append((cid, costume, tag)) or True
        for slot in range(4, 10):
            w.m.w(rt.GATES + 4 * slot, rt.GATE_MAGIC | 1)
        service.tick(p, worker)
        self.assertEqual(calls, [(3, 1, 4)])

    def test_hidden_replacement_retries_retirement_before_releasing_the_slot(self):
        import gauntlet_reload as gr
        from unittest.mock import patch, Mock
        w = gr.GauntletWorker(progress=lambda *args: None)
        owned = {'physical': 7}
        w.retained[7] = [owned]
        job = w.job = dict(physical=7, phase='retire-next', started=0, timings=[], character=11, costume=0)
        p = Mock()
        with (patch.object(w, '_view', return_value=(None, None)) as view,
              patch.object(gr, 'owner_pairs', return_value=()),
              patch.object(gr.retire, 'capture', side_effect=ValueError('physical IDs temporarily aliased'))):
            self.assertIsNone(w._retire_next(p, job))
            self.assertEqual(job['phase'], 'retire-next')
            self.assertIsNone(w._step(p, job))
            self.assertEqual(view.call_count, 1)
            # A durable refusal must eventually yield the slot, keeping the bundle.
            for _ in range(20):
                job['retry_at'] = 0
                if w._step(p, job):
                    break
            self.assertEqual(job['phase'], 'done')
            self.assertEqual(w.retained[7], [owned])
            self.assertEqual(view.call_count, 13)
            self.assertFalse(p.write.called)

    def test_rumble_reserves_the_loader_for_the_remaining_entrants(self):
        import rumble_runtime as rr
        import gauntlet_reload as gr
        from unittest.mock import patch
        p = bytearray(0x8000000)
        def write(at, value):
            struct.pack_into('<I', p, at, value)
        w = gr.GauntletWorker(progress=lambda *args: None)
        with patch.object(gr.base, 'candidate', return_value=1) as choose:
            w._new_candidate(p)
            self.assertEqual(choose.call_args.kwargs, {})
            write(rr.RC, rr.MAGIC)
            write(rt.CONTROL, rt.MAGIC)
            write(rr.RC + rr.R['count'], 30)
            for i in range(30):
                state = rr.ENTRANTS + i * rr.ENTRANT_STRIDE + rr.E['state']
                write(state, rr.IN if i < 29 else rr.QUEUED)
            w._new_candidate(p)
            self.assertEqual(choose.call_args.kwargs, {'costumes': False})
            write(state, rr.READY)
            w._new_candidate(p)
            self.assertEqual(choose.call_args.kwargs, {})

    def test_com_levels_match_for_starters_and_later_fighters(self):
        for setting in range(5):
            run = plan(entrants=12, start=4, cpu=setting, min_field=5)
            w = World(run)
            wanted = w.levels[setting]
            m = w.m
            m.callbacks[A(0x1BB3E0)] = w.stub('behavior')
            m.callbacks[A(0x1BB478)] = w.stub('difficulty')
            for kind in ('royal-rumble', 'fighter-gauntlet'):
                doc = dict(source=dict(kind=kind), fighters=[])
                m.write(story.CPU_INIT, story.cpu_init([(2, ACTOR(2), HP(2)-0x40, setting, 0)], doc))
                m.r[29] = 0x2000000 - 0x100
                m.r[31] = 0xFEED0000
                m.run(story.CPU_INIT)
                self.assertEqual(m.u(HP(2)-8), wanted)
                self.assertIn(('difficulty', 0, wanted), w.calls)
                w.calls.clear()
            p = next(e['slot'] for e in run['entrants'] if e['state'] == rr.READY)
            w.fight()
            self.assertTrue(until(w, lambda: w.slot(p, 'state') == rt.ACTIVE, 5))
            self.assertEqual(m.u(HP(p)-8), wanted)
            self.assertIn(('difficulty', p & 1, wanted), w.calls)

    def test_entries_on_the_clock_in_roster_order(self):
        run = plan(entrants=12, start=4, entry=10)
        w = World(run)
        w.update(3); self.assertEqual(w.rc('state'), rr.INIT)                   # nothing before "Fight!"
        w.fight(); self.assertEqual(w.rc('state'), rr.FIGHT)
        self.assertEqual(w.rc('alive'), 4); self.assertEqual(w.rc('left'), 8)
        first = next(k for k, e in enumerate(run['entrants']) if e['state'] == rr.READY)
        p = run['entrants'][first]['slot']
        w.update(10 * ACTOR_HZ - 3); self.assertEqual(w.entrant(first, 'state'), rr.READY)
        self.assertTrue(until(w, lambda: w.entrant(first, 'state') == rr.IN, 5))
        self.assertIn(('arrival', ACTOR(p), MODEL(p)), w.calls)
        self.assertEqual(w.m.u(rr.RC + rr.R['slot_entrant'] + 4 * p), first)
        self.assertEqual(w.slot(p, 'state'), rt.ACTIVE); self.assertEqual(w.rc('entered'), 1)
        self.assertEqual(w.m.u(ACTOR(p) + 0x94C), 11)                            # stands at once
        self.assertEqual(w.rc('last_in'), first)
        # Its CPU flag comes back after `release`.
        self.assertEqual(w.m.u(ACTOR(p) + 0x1278), 0)
        w.m.w(HP(p), 40000)
        w.update(ACTOR_HZ); self.assertEqual(w.m.u(ACTOR(p) + 0x1278), 1)
        import team_start_gate
        self.assertEqual(w.m.u(team_start_gate.CONTROL + 0x40 + 4 * p), 1)

    def test_minimum_field_brings_the_next_entrant_at_once(self):
        run = plan(entrants=12, start=4, entry=90, min_field=4)
        w = World(run); w.fight()
        first = next(k for k, e in enumerate(run['entrants']) if e['state'] == rr.READY)
        w.ko(3); w.update(2)
        self.assertEqual(w.entrant(first, 'state'), rr.IN)                       # 3 standing < 4: now
        self.assertEqual(w.rc('waiting'), 0)

    def test_nothing_ready_waits(self):
        run = no_preloads(plan(entrants=12, start=4, entry=10))
        w = World(run); w.fight(); w.update(10 * ACTOR_HZ + 2)
        self.assertGreater(w.rc('waiting'), 0); self.assertEqual(w.rc('entered'), 0)
        w.load(4, 5); w.update(2)
        self.assertEqual(w.entrant(4, 'state'), rr.IN); self.assertEqual(w.rc('waiting'), 0)

    def test_elimination_credit_place_and_removal(self):
        run = plan(entrants=12, start=4)
        w = World(run); w.fight()
        killer = run['slot_entrant'][1]; victim = run['slot_entrant'][2]
        w.ko(2, killer=1); w.update()
        self.assertEqual(w.entrant(victim, 'state'), rr.OUT)
        self.assertEqual(w.entrant(victim, 'place'), 12)
        self.assertEqual(w.entrant(victim, 'killer'), killer)
        self.assertEqual(w.entrant(killer, 'elims'), 1)
        self.assertEqual(w.slot(2, 'state'), rt.KO)
        self.assertEqual(w.m.u(rr.RC + rr.R['order']) & 0xFF, victim)
        w.update(ACTOR_HZ + 1)
        self.assertEqual(w.slot(2, 'state'), rt.VANISHED)
        self.assertTrue(w.m.u(part.CONSUMED) & (1 << 2))                        # an extra is consumed
        self.assertEqual(w.m.u(rr.RC + rr.R['slot_entrant'] + 8), 0xFFFFFFFF)
        # A leader is hidden by the story instead.
        w.ko(0); w.update(ACTOR_HZ + 2)
        self.assertTrue(w.m.u(story.CONTROL + 112) & 1)
        # An old event never credits a later death of the same slot's next fighter; unknown killers credit nobody.
        w.ko(3); w.update()
        self.assertEqual(w.entrant(run['slot_entrant'][3], 'killer'), 0xFFFFFFFF)

    def test_ffa_ends_with_the_last_one_standing(self):
        run = plan(entrants=8, start=4, entry=10)
        w = World(run); w.fight()
        # Everyone enters (loaded slots), and all but slot 1 go down.
        for _ in range(8):
            for p in range(10):
                if w.slot(p, 'state') == rt.VANISHED:
                    k = next((k for k in range(8) if w.entrant(k, 'state') == rr.QUEUED), None)
                    if k is not None:
                        w.load(k, p)
            w.update(10 * ACTOR_HZ + 2)
            for p in range(10):
                if p != 1 and w.slot(p, 'state') == rt.ACTIVE:
                    w.ko(p)
            w.update()
            if w.rc('state') != rr.FIGHT:
                break
            w.update(ACTOR_HZ + 2)
        self.assertEqual(w.rc('state'), rr.BOARD)
        winner = run['slot_entrant'][1]
        self.assertEqual(w.rc('winner'), winner); self.assertEqual(w.entrant(winner, 'place'), 1)
        self.assertEqual(w.m.u(story.CONTROL + 96), 0)                           # the board first
        w.update(ACTOR_HZ + 1)
        self.assertEqual(w.rc('state'), rr.WON); self.assertEqual(w.m.u(story.CONTROL + 96), 2)   # side 1 + 1
        self.assertEqual(sorted(w.entrant(k, 'place') for k in range(8)), list(range(1, 9)))

    def test_teams_end_when_one_team_has_nobody_left(self):
        run = plan(variant='teams', entrants=8, start=4)
        for e in run['entrants']:
            if e['state'] == rr.READY:
                e['state'] = rr.SKIPPED; run['slots'][e.pop('slot')]['state'] = rt.VANISHED
            elif e['state'] == rr.QUEUED:
                e['state'] = rr.SKIPPED
        w = World(run); w.fight()
        for p in (1, 3):
            w.ko(p)
        w.update()
        self.assertEqual(w.rc('state'), rr.BOARD)
        self.assertEqual(w.rc('winner_side'), 0)
        standing = [run['slot_entrant'][p] for p in (0, 2)]
        self.assertEqual(sorted(w.entrant(k, 'place') for k in standing), [1, 1])     # the team shares first place
        d = Draw.__new__(Draw); d.__dict__.update(w.__dict__)
        w.m.w(GP + GPO(-22176), Draw.VIEW_OBJ); w.m.w(Draw.VIEW_OBJ + 516, 640); w.m.w(Draw.VIEW_OBJ + 524, 448)
        texts = []
        w.m.callbacks[feed.TEXT] = lambda m_: texts.append(m_.read(m_.r[4], 64).split(b'\0')[0].decode())
        w.m.r[29] = 0x2000000 - 0x100; w.m.r[31] = 0xFEED0000; w.m.run(rr.BODY)
        self.assertEqual(texts[0], 'TEAM 1 WINS')
        self.assertEqual(len([t for t in texts if t.startswith('1. ')]), 2)

    def test_ring_outs_only_stuns_a_ko_and_ends_at_the_third(self):
        run = plan(entrants=12, start=4, elimination='ringout')
        w = World(run); w.fight()
        e = run['slot_entrant'][2]
        for n in range(1, 3):
            w.ko(2); w.update()
            self.assertEqual(w.slot(2, 'state'), rt.ACTIVE); self.assertEqual(w.entrant(e, 'state'), rr.IN)
            self.assertEqual(w.rc('alive'), 4)                                    # a stunned fighter is still in
            w.update(ACTOR_HZ + 1)
            self.assertEqual(w.m.u(HP(2)), 2500); self.assertEqual(w.m.u(ACTOR(2) + 0x964), 91)
            w.m.w(ACTOR(2) + 0x964, 0); w.update()
        w.ko(2); w.update()
        self.assertEqual(w.entrant(e, 'state'), rr.OUT)                          # the third KO eliminates

    def test_a_ring_out_eliminates_at_once_and_is_cleared_for_the_next_fighter(self):
        run = no_preloads(plan(entrants=12, start=4, elimination='ringout', min_field=4))
        w = World(run)
        w.m.w(ring.CONTROL, ring.MAGIC)
        w.fight()
        e = run['slot_entrant'][3]
        w.m.w(ring.CONTROL + ring.F['eliminated'], 1 << 3); w.ko(3); w.update()
        self.assertEqual(w.entrant(e, 'state'), rr.OUT); self.assertEqual(w.rc('ringout'), 1)
        w.update(ACTOR_HZ + 2)
        w.load(11, 3); w.update(2)
        self.assertEqual(w.entrant(11, 'state'), rr.IN)
        self.assertEqual(w.m.u(ring.CONTROL + ring.F['eliminated']) & (1 << 3), 0)

    def test_spectating_starts_when_the_players_are_out(self):
        run = plan(entrants=12, start=4, humans=1)
        w = World(run); w.fight()
        self.assertEqual(w.m.u(rt.CONTROL + rt.C['spectate']), 0)
        w.ko(0); w.update()
        self.assertEqual(w.m.u(rt.CONTROL + rt.C['spectate']), 1)


# ---------------------------------------------------------------- the HUD
class Draw(World):
    VIEW_OBJ = 0x00980000

    def __init__(self, run):
        super().__init__(run)
        m = self.m
        m.w(GP + GPO(-22176), self.VIEW_OBJ)
        m.w(self.VIEW_OBJ + 512, 0); m.w(self.VIEW_OBJ + 516, 640); m.w(self.VIEW_OBJ + 520, 0); m.w(self.VIEW_OBJ + 524, 448)
        self.texts = []

        def text(m_):
            self.texts.append(m_.read(m_.r[4], 64).split(b'\0')[0].decode())
        m.callbacks[feed.TEXT] = text
        import native_hud_style as style
        m.callbacks[style.NTEXT_SCALED] = text

    def draw(self):
        self.texts.clear()
        self.m.r[29] = 0x2000000 - 0x100; self.m.r[31] = 0xFEED0000
        self.m.run(rr.BODY)
        return list(self.texts)


class HudTests(unittest.TestCase):
    def test_entry_line_banners_and_board(self):
        run = plan(entrants=12, start=4, entry=30)
        w = Draw(run); w.fight()
        lines = w.draw()
        self.assertEqual(lines[0], 'NEXT ENTRANT 30 - 8 LEFT')
        w.ko(2, killer=1); w.update()
        name = rt.text(run['entrants'][run['slot_entrant'][2]]['name'])[:24]
        self.assertIn(name + ' IS OUT!', w.draw())
        first = next(k for k, e in enumerate(run['entrants']) if e['state'] == rr.READY)
        w.update(30 * ACTOR_HZ + 2)
        self.assertIn(rt.text(run['entrants'][first]['name'])[:24] + ' ENTERS!', w.draw())
        # The board: the winner, the header, then the finishing order with eliminations.
        w.m.w(rr.RC + rr.R['state'], rr.BOARD); w.m.w(rr.RC + rr.R['winner'], run['slot_entrant'][1])
        board = w.draw()
        winner = rt.text(run['entrants'][run['slot_entrant'][1]]['name'])[:24]
        self.assertEqual(board[0], 'WINNER: ' + winner)
        self.assertEqual(board[1], 'FINISH ORDER - ELIMINATIONS')
        self.assertEqual(board[2], '1. ' + winner + ' - 1')
        self.assertEqual(board[3], '12. ' + name + ' - 0')

    def test_the_view_entry_keeps_the_gauntlet_prologue(self):
        self.assertEqual(rr.draw_code(None, rr.VIEW)[:16], rt.draw_code(None, rt.VIEW)[:16])

    def test_blocks_fit_and_do_not_overlap(self):
        spans = sorted((p, p + len(d)) for p, d in rr.code_blocks())
        self.assertTrue(all(a[1] <= b[0] for a, b in zip(spans, spans[1:])))
        self.assertTrue(all(rr.BASE <= a and b <= rr.END for a, b in spans))

    def test_spanish_texts(self):
        import localization
        for value in list(rr.TEXTS.values())[:-1] + [mode.TITLE, mode.INTRO, mode.NOTE_FFA, mode.NOTE_TEAMS,
                                                     mode.NOTE_RINGOUT, mode.SAY_ENTERS, mode.SAY_OUT, mode.SAY_WINNER,
                                                     mode.SAY_TABLE, mode.SAY_LOADED, mode.SAY_ARMED, mode.SAY_CHOSEN,
                                                     *mode.ROW_LABELS.values(), *mode.VARIANT_LABELS.values(),
                                                     *mode.ELIMINATION_LABELS.values()]:
            if value.startswith('TEAM '):
                self.assertNotEqual(localization.tr(value, {'language': 'es'}), value); continue
            if value:
                self.assertIn(value, localization.ES, value)
        for key in data.SETTING_KEYS.values():
            import feature_preferences as fp
            self.assertIn(fp.OPTIONS[key][5], localization.ES)
        es = rr.tables(plan(), {'language': 'es'})[2]
        self.assertIn(b'SIGUIENTE EN ', es)


# ---------------------------------------------------------------- host service
class FakePine:
    def __init__(self, m):
        self.m = m

    def read_u32(self, address):
        return self.m.u(address)

    def read(self, address, length):
        return self.m.read(address, length)

    def write_u32(self, address, value):
        self.m.w(address, value)

    def write(self, address, data):
        self.m.write(address, data)


class FakeWorker:
    def __init__(self):
        self.job = None; self.form_job = None; self.loads = []

    def recycle(self, p, physical, character, costume=0, tag=None):
        self.loads.append((physical, character, tag)); self.job = dict(physical=physical, tag=tag, phase='done', seconds=1.0)
        return True

    def step(self, p):
        job, self.job = self.job, None
        return job


class ServiceTests(unittest.TestCase):
    def test_the_next_queued_entrant_loads_into_a_free_gated_slot_of_its_team(self):
        run = plan(variant='teams', entrants=12, start=4)
        w = World(run); w.fight()
        pine = FakePine(w.m)
        service = mode.Service(log=lambda *_: None); worker = FakeWorker()
        queued = [k for k, e in enumerate(run['entrants']) if e['state'] == rr.QUEUED]
        service.tick(pine, worker)
        self.assertEqual(worker.loads, [])                                       # no slot is gated free yet
        free = [p for p in range(2, 10) if run['slots'][p]['state'] == rt.VANISHED]
        team = run['entrants'][queued[0]]['team']
        target = next(p for p in range(2, 10) if p & 1 == team and run['slots'][p]['state'] == rt.VANISHED) if \
            any(p & 1 == team for p in free) else None
        for p in free:
            w.m.w(rt.GATES + 4 * p, rt.GATE_MAGIC | 1)
        service.tick(pine, worker)
        self.assertTrue(worker.loads)
        physical, character, k = worker.loads[0]
        self.assertEqual(k, next(q for q in queued if any(p & 1 == run['entrants'][q]['team'] for p in free)))
        self.assertEqual(physical & 1, run['entrants'][k]['team'])
        self.assertEqual(w.entrant(k, 'state'), rr.READY); self.assertEqual(w.entrant(k, 'slot'), physical)
        self.assertEqual(w.slot(physical, 'state'), rt.READY); self.assertEqual(w.slot(physical, 'index'), k)
        self.assertIsNotNone(target)

    def test_running_out_of_records_waits_instead_of_skipping_everyone(self):
        run = plan(entrants=12, start=4)
        w = World(run); w.fight()
        pine = FakePine(w.m); service = mode.Service(log=lambda *_: None)
        worker = FakeWorker()
        worker.recycle = lambda p, physical, character, costume=0, tag=None: (
            setattr(worker, 'job', dict(physical=physical, tag=tag, phase='failed', reason='io: job ended with status 130'))
            or True)
        for p in range(2, 10):
            if run['slots'][p]['state'] == rt.VANISHED:
                w.m.w(rt.GATES + 4 * p, rt.GATE_MAGIC | 1)
        for _ in range(5):
            service.tick(pine, worker)
        skipped = [k for k in range(12) if w.entrant(k, 'state') == rr.SKIPPED]
        self.assertEqual(skipped, [])                                            # one failure, then a pause
        self.assertGreater(service.retry_at, 0)

    def test_the_result_table_lists_everyone(self):
        run = plan(entrants=8, start=4)
        w = World(run); w.fight()
        lines = []
        service = mode.Service(log=lines.append)
        pine = FakePine(w.m)
        service.tick(pine, None)
        w.ko(2, killer=1); w.update()
        service.tick(pine, None)
        self.assertTrue(any('is out (KO by' in line for line in lines))
        w.m.w(rr.RC + rr.R['state'], rr.BOARD); w.m.w(rr.RC + rr.R['winner'], run['slot_entrant'][1])
        service.tick(pine, None)
        self.assertEqual(sum('Royal Rumble result:' in line for line in lines), 8)


# ---------------------------------------------------------------- menu
class MenuTests(unittest.TestCase):
    def test_root_row_and_choice(self):
        import native_mode_menu as menu
        import native_menu_assets as assets
        self.assertEqual(menu.SELECTIONS[mode.CHOICE - 1], ('rumble', 0))
        self.assertEqual(menu.PAGES[0], (0, 1, 2, 3, 4, 5, 7, 6))               # Mod Settings stays the last row
        self.assertEqual(assets.DESCRIPTIONS[0][7], assets.RUMBLE_DESCRIPTION)
        import localization
        self.assertIn(assets.RUMBLE_DESCRIPTION, localization.ES)
        self.assertIn('Royal Rumble', localization.ES)

    def test_the_panel_draws_in_both_languages(self):
        panel = mode.Panel(None)
        for language in ('en', 'es'):
            panel.settings = {'language': language}
            for variant in data.VARIANTS:
                panel.rules = dict(data.DEFAULTS, variant=variant, elimination='ringout')
                image = panel.picture()
                self.assertEqual(image.size, (512, 448))
                self.assertLessEqual(len(image.getcolors(4096) or ()), 64)


# ---------------------------------------------------------------- participants board and portrait picker
class PickerTests(unittest.TestCase):
    from regional import RAW_ACCEPT as ACCEPT, RAW_BACK as BACK

    def panel(self, humans=1, **rules):
        panel = mode.Panel(None)
        panel.humans = humans
        panel.rules = dict(data.DEFAULTS, player_teams=[0, 0, 0, 0], participants=[None] * data.ENTRANTS[1])
        panel.rules.update(rules)
        panel.view_mode = 'participants'
        return panel

    def test_board_and_picker_draw_in_both_languages_as_one_texture(self):
        from PIL import Image
        import rumble_picker as rp
        roster = [cid for cid, _ in data.roster()]
        for language in ('en', 'es'):
            for variant, n, humans in (('ffa', 30, 1), ('teams', 12, 2), ('ffa', 8, 0)):
                panel = self.panel(humans, variant=variant, entrants=n)
                panel.settings = {'language': language}
                panel.rules['participants'][n - 1] = dict(character=roster[3], costume=2)
                panel.rules['participants'][1] = 'random'
                panel.part_idx = n - 1
                board = panel.picture()
                self.assertEqual(board.size, (512, 448))
                self.assertGreater(len(board.getcolors(1 << 16) or ()), 64)        # portraits keep their colours
                panel.open_picker()
                self.assertEqual(panel.view_mode, 'picker')
                self.assertEqual(panel.picker_items[panel.picker_cursor][0], roster[3])
                self.assertEqual(panel.picker_costume, 2)
                picker = panel.picture()
                for image in (board, picker):
                    packet = rp.texture_packet(image)
                    shown = rp.decoded(packet)
                    self.assertEqual(shown.size, (512, 448))
                    expected = image.quantize(256, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
                    self.assertEqual(shown.tobytes(), expected.convert('RGB').tobytes())

    def test_texture_packet_is_the_background_upload(self):
        import struct as st
        import loading_protocol as protocol
        import loading_texture_probe as gs
        import rumble_picker as rp
        from PIL import Image
        packet = rp.texture_packet(Image.new('RGB', (512, 448), rp.BG))
        self.assertEqual(len(packet) % 16, 0)
        self.assertLess(len(packet) + 16, protocol.CAPACITY)
        self.assertEqual(packet[:16 + 16 * len(protocol.SETUP)], gs.ad_block(protocol.SETUP))
        at = 16 + 16 * len(protocol.SETUP)
        bitblt = st.unpack_from('<Q', packet, at + 16)[0]
        self.assertEqual(gs.decode_bitbltbuf(bitblt)['dbp'], protocol.BG_TBP)
        self.assertEqual(gs.decode_bitbltbuf(bitblt)['dpsm'], gs.PSMT8)
        tag = st.unpack_from('<Q', packet, len(packet) - 64)[0]
        self.assertTrue(tag & (1 << 15))                                         # EOP on the sprite
        self.assertIn(st.pack('<2Q', protocol.BG_TEX0, gs.TEX0_1), packet)

    def test_board_keys(self):
        import rumble_picker as rp
        panel = self.panel(1, entrants=30)
        cols = rp.board_layout(30)[0]
        self.assertEqual(rp.board_input(panel, rp.RIGHT), None)
        self.assertEqual(panel.part_idx, 1)
        rp.board_input(panel, rp.DOWN)
        self.assertEqual(panel.part_idx, 1 + cols)
        rp.board_input(panel, rp.LEFT); rp.board_input(panel, rp.UP)
        self.assertEqual(panel.part_idx, 0)
        rp.board_input(panel, rp.LEFT)
        self.assertEqual(panel.part_idx, 29)                                     # wraps to the last entrant
        panel.rules['participants'][29] = dict(character=0, costume=3)                # four costumes
        rp.board_input(panel, rp.R1)
        self.assertEqual(panel.rules['participants'][29]['costume'], 0)
        rp.board_input(panel, rp.L1)
        self.assertEqual(panel.rules['participants'][29]['costume'], 3)
        self.assertEqual(rp.board_input(panel, self.ACCEPT), 'open')
        self.assertEqual(rp.board_input(panel, self.BACK), 'back')
        rp.board_input(panel, rp.SQUARE)
        self.assertEqual(panel.rules['participants'], [None] * data.ENTRANTS[1])

    def test_picker_sets_fighter_costume_and_refuses_a_taken_fighter(self):
        import rumble_picker as rp
        roster = [cid for cid, _ in data.roster()]
        panel = self.panel(1, entrants=12)
        panel.part_idx = 0
        panel.open_picker()
        self.assertEqual([k for k, _ in panel.picker_items[:2]], ['pick', 'random'])
        self.assertEqual(panel.picker_cursor, 0)                                 # P1's entrant: Pick in Select
        rp.picker_input(panel, rp.RIGHT); rp.picker_input(panel, rp.RIGHT)
        rp.picker_input(panel, rp.R1); rp.picker_input(panel, rp.R1)
        self.assertEqual(rp.picker_input(panel, self.ACCEPT), 'set')
        self.assertEqual(panel.rules['participants'][0], dict(character=roster[0], costume=2))
        panel.part_idx = 1
        panel.open_picker()                                                     # starts next to the last set
        self.assertEqual(panel.picker_items[panel.picker_cursor][0], roster[1])
        rp.picker_input(panel, rp.LEFT)
        self.assertIsNone(rp.picker_input(panel, self.ACCEPT))                  # roster[0] is entrant #01's
        self.assertIsNone(panel.rules['participants'][1])
        rp.picker_input(panel, rp.DOWN)
        self.assertEqual(panel.picker_cursor, panel.picker_items.index((roster[0], dict(data.roster())[roster[0]]))
                         + rp.PICK_COLS)
        rp.picker_input(panel, rp.R2)
        self.assertGreaterEqual(panel.picker_top, 1)
        row = panel.picker_cursor // rp.PICK_COLS
        self.assertTrue(panel.picker_top <= row < panel.picker_top + rp.PICK_ROWS)
        self.assertEqual(rp.picker_input(panel, self.BACK), 'back')
        panel.open_picker()
        panel.picker_cursor = 0
        self.assertEqual(rp.picker_input(panel, self.ACCEPT), 'set')
        self.assertEqual(panel.rules['participants'][1], 'random')               # a CPU entrant: Random first
        data.validate(dict(panel.rules))                                         # no duplicate fighter

    def test_panel_flow_board_picker_and_back(self):
        roster = [cid for cid, _ in data.roster()]
        panel = self.panel(0, entrants=8)
        panel.open_picker()
        self.assertEqual(panel.picker_items[0][0], 'random')                     # no Pick in Select for a CPU
        panel.picker_cursor = 1 + 5
        import rumble_picker as rp
        self.assertEqual(rp.picker_input(panel, self.ACCEPT), 'set')
        self.assertEqual(panel.rules['participants'][0], dict(character=roster[5], costume=0))

    def test_board_teams_match_the_run_plan(self):
        import rumble_picker as rp
        for humans, teams_, n in ((0, [0, 0, 0, 0], 9), (1, [1, 0, 0, 0], 10), (2, [0, 1, 0, 0], 12),
                                  (3, [1, 1, 0, 0], 13)):
            rules = dict(data.DEFAULTS, variant='teams', entrants=n, start=4, player_teams=teams_,
                         participants=[None] * data.ENTRANTS[1])
            picks = [(3, 0, ''), (34, 1, ''), (50, 0, '')][:max(1, humans)]
            setup = mode.Setup(rules, humans, seed=5)
            seats_ = mode.seats('teams', humans, teams_) or (0,)
            left = [pk for k, pk in enumerate(picks) if seats_[k] & 1 == 0]
            right = [pk for k, pk in enumerate(picks) if seats_[k] & 1]
            run = mode.run_plan(setup, left, right)
            self.assertEqual(rp.entrant_teams(rules, humans), [e['team'] for e in run['entrants']])
        self.assertIsNone(rp.entrant_teams(dict(data.DEFAULTS, variant='ffa'), 1))

    def test_costumes_are_the_ones_the_disc_has(self):
        import rumble_picker as rp
        self.assertEqual(len(rp.BT3_COSTUMES), 161)
        self.assertTrue(set(rp.BT3_COSTUMES) <= set('234'))
        if data.family() != 'bt3':
            import bt4_resources
            from unittest import mock
            for count, offered in ((9, 4), (2, 2), (1, 1)):                    # saved participants keep 0..3
                with mock.patch.object(bt4_resources, 'costume_count', return_value=count):
                    self.assertEqual(rp.costume_count(5), offered)
            return
        self.assertEqual([rp.costume_count(c) for c in (0, 3, 21, 22, 79)], [4, 3, 2, 2, 2])
        roster = [cid for cid, _ in data.roster()]
        two = next(c for c in roster if rp.costume_count(c) == 2)
        panel = self.panel(0, entrants=8)
        panel.open_picker()
        panel.picker_cursor = [k for k, _ in panel.picker_items].index(two)
        for _ in range(3):
            rp.picker_input(panel, rp.R1)
        self.assertEqual(panel.picker_costume, 1)                               # 0 -> 1 -> 0 -> 1: two costumes
        panel.picker_costume = 3                                                # chosen on a four-costume fighter
        self.assertEqual(rp.picker_input(panel, self.ACCEPT), 'set')
        self.assertEqual(panel.rules['participants'][0], dict(character=two, costume=1))   # its last costume
        panel.rules['participants'][0]['costume'] = 3                           # an old saved choice
        panel.part_idx = 0
        rp.board_input(panel, rp.R1)
        self.assertEqual(panel.rules['participants'][0]['costume'], 1)
        rp.board_input(panel, rp.R1)
        self.assertEqual(panel.rules['participants'][0]['costume'], 0)

    def test_an_old_saved_costume_the_fighter_lacks_is_its_last_one_in_the_run(self):
        # The old list picker saved costume 1-4 for everyone; an empty costume slot never finishes loading (hang).
        # run_plan gives such an entrant its last existing costume (Team Select records are the game's own choice).
        import rumble_picker as rp
        from unittest import mock
        two, four = (22, 0) if data.family() == 'bt3' else (34, 3)
        patches = []
        if data.family() != 'bt3':
            import bt4_resources
            real = bt4_resources.costume_count
            patches.append(mock.patch.object(bt4_resources, 'costume_count',
                                             side_effect=lambda c: 2 if c == two else 4 if c == four else real(c)))
        with contextlib.ExitStack() as stack:
            for p in patches:
                stack.enter_context(p)
            self.assertEqual((rp.costume_count(two), rp.costume_count(four)), (2, 4))
            parts = [{'character': two, 'costume': 3}, None, {'character': four, 'costume': 3}] + [None] * 9
            run = plan(entrants=12, start=4, participants=parts)                          # CPU only
            got = {e['character']: e['costume'] for e in run['entrants']}
            self.assertEqual((got[two], got[four]), (1, 3))
            parts = [{'character': two, 'costume': 2}] + [None] * 7 + [{'character': four, 'costume': 2}] + [None] * 3
            run = plan(humans=1, entrants=12, start=4, participants=parts)                 # P1's saved entrant
            got = {e['character']: (e['costume'], e['human']) for e in run['entrants']}
            self.assertEqual((got[two], got[four]), ((1, 0), (2, None)))

    def test_picker_texts_in_spanish(self):
        import localization
        import rumble_picker as rp
        for text in rp.TEXTS:
            self.assertIn(text, localization.ES, text)


if __name__ == '__main__':
    unittest.main()
