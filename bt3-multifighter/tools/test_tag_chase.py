"""Team chase (tag_chase.py): the guest code in the interpreter, the settings, the default bytes."""
import struct
import unittest

import mod_settings
import localization
import tag_options as opt
import tag_chase as chase
import tag_team_rush as tag
from test_tag_options import option_machine, programs, GOLDEN
from test_tag_team_rush_guest import frame, meter, ACTORS, PADS, LIMIT

ON = {chase.KEY: True}
SMASH, FLIGHT, STAND, LYING, STAGGER = 75, 0xD5, 11, 0xD8, 0xC6
G, S, T = chase.G, chase.S, chase.T


def rec(c, offset): return c.u(chase.CH+offset)
def st(c, name): return rec(c, S[name])
def count(c, name, index=0): return rec(c, T[name]+4*index)
def tune(c, name, value): c.w(chase.CH+G[name], value)
def act(c, fighter, action): c.w(ACTORS[fighter]+chase.ACTION, action)
def hurt(c, fighter, damage): c.w(ACTORS[fighter]+0x9E4, c.u(ACTORS[fighter]+0x9E4)-damage)


def place(c, fighter, x, y=0.0, z=0.0):
    c.write(ACTORS[fighter]+16, struct.pack('<3f', x, y, z))


def chase_machine(settings=ON, **kw):
    c = option_machine(settings, **kw)
    for i, x in enumerate((0.0, 60.0, 300.0, 900.0)): place(c, i, x)
    c.connected = set(); c.played = []         # fighters whose attack "connected" (the game's flag); animations played
    c.callbacks[chase.TEST_FLAG] = lambda m: m.r.__setitem__(
        2, 1 if m.r[5] == chase.CONNECTED and ACTORS.index(m.r[4]) in m.connected else 0)
    c.callbacks[chase.PLAY] = lambda m: m.played.append((ACTORS.index(m.r[4]), m.r[5]))
    c.height = 1000.0                          # the enemy's height above the ground (the game's own measure)
    c.callbacks[chase.HEIGHT] = lambda m: m.set_number(0, m.height)
    return c


def timeouts(c, rounds=1, name='strike_timeout'):
    for _ in range(rounds*(rec(c, G[name])+1)): frame(c)


def launch(c, starter=0, victim=1, attack=SMASH):
    act(c, starter, attack); act(c, victim, STAND); frame(c)
    act(c, victim, FLIGHT); frame(c)


def wait_cpu(c, name='cpu_first_delay'):
    for _ in range(rec(c, G[name])+1): frame(c)


def land(c, chaser, victim=1, damage=600, strike=chase.STRIKE):
    """The chaser is in its strike, the game says it connected and takes health from the enemy, which flies on."""
    act(c, chaser, strike); c.connected.add(chaser); hurt(c, victim, damage); act(c, victim, STAGGER); frame(c)
    act(c, victim, FLIGHT); c.connected.discard(chaser)


class SettingsTests(unittest.TestCase):
    def test_off_installs_nothing_and_keeps_every_default_program(self):
        self.assertFalse(opt.active({}))
        self.assertEqual(opt.config_items({}), {})
        self.assertEqual(programs({}), GOLDEN[mod_settings.ADAPTER])
        off = dict(opt.pieces(0x1234, 4, {}, names={}))
        self.assertTrue(all(p+len(b) <= opt.TABLES_END for p, b in off.items()), 'nothing in the chase range')
        # links / meter alone change nothing while the chase is off
        self.assertEqual(opt.config_items({chase.LINKS_KEY: 5, chase.METER_KEY: 'chase_cost'}), {})
        self.assertFalse(opt.active({chase.LINKS_KEY: 5}))

    def test_on_installs_the_chase_inside_the_options_reservation(self):
        blocks = dict(opt.pieces(0x1234, 4, ON, names={}))
        for address in (chase.CH, chase.CSTR, chase.TICK, chase.OPEN, chase.STEP, chase.DRAW): self.assertIn(address, blocks)
        self.assertTrue(all(opt.BASE <= p and p+len(b) <= opt.END for p, b in blocks.items()))
        ordered = sorted(blocks.items())
        for (p, b), (q, _) in zip(ordered, ordered[1:]): self.assertLessEqual(p+len(b), q)
        self.assertEqual(opt.config_items(ON), {chase.KEY: True, chase.LINKS_KEY: 3, chase.METER_KEY: 'chase_cost',
                                               chase.LARGE_HUD_KEY: False})
        self.assertIn((chase.CH+4, chase.CH+0x400), opt.mutable_ranges())
        self.assertEqual(chase.tick_code(), chase.tick_code(lab=False), 'no rig hook in the shipped code')
        self.assertNotEqual(chase.tick_code(), chase.tick_code(lab=True))
        for bad in ({chase.KEY: 1}, {chase.KEY: True, chase.LINKS_KEY: 0}, {chase.KEY: True, chase.LINKS_KEY: 9},
                    {chase.KEY: True, chase.METER_KEY: True}):
            with self.assertRaises(ValueError): opt.active(bad)

    def test_record_carries_the_settings(self):
        data = chase.record_bytes({chase.KEY: True, chase.LINKS_KEY: 5, chase.METER_KEY: 'chase_cost'})
        word = lambda name: struct.unpack_from('<I', data, G[name])[0]
        self.assertEqual((word('magic'), word('links'), word('meter_mode')), (chase.MAGIC, 5, 2))
        self.assertEqual(struct.unpack_from('<8I', data, G['launch']), tuple(chase._bitmap(chase.LAUNCH)))

    def test_settings_rows_values_and_prompts_in_both_languages(self):
        page = dict(mod_settings.GROUPS)['Tag-team rush']; fields = mod_settings.ui_fields()
        for key, default in chase.DEFAULTS.items():
            self.assertIn(key, page); self.assertEqual(mod_settings.DEFAULTS[key], default)
            self.assertNotEqual(localization.tr(fields[key][5], {'language': 'es'}), fields[key][5])
        for value in chase.METER_MODES:
            self.assertNotEqual(localization.value_label(value, {'language': 'en'}),
                                localization.value_label(value, {'language': 'es'}))
        english, spanish = chase.strings({'language': 'en'}), chase.strings({'language': 'es'})
        self.assertIn(b'CROSS: CHASE\0', english); self.assertIn(b'TRIANGLE: TEAM FINISH\0', english)
        self.assertIn(b'CRUZ: PERSEGUIR\0', spanish); self.assertIn(b'TRIANGULO: REMATE EN EQUIPO\0', spanish)
        classic = chase.strings({'language': 'en', 'tag_team_rush_show_meter': False})
        self.assertIn(b'CROSS - CHASE\0', classic)
        with self.assertRaises(ValueError): mod_settings.validate_settings({chase.KEY: True, chase.LINKS_KEY: 99})
        with self.assertRaises(ValueError): mod_settings.validate_settings({chase.METER_KEY: 'free'})

    def test_online_shares_only_gameplay_rules(self):
        try:
            import sys, pathlib
            kit = pathlib.Path(__file__).resolve().parents[1]/'online'/'netplay'
            if not kit.exists(): self.skipTest('this disc has no online kit')
            sys.path.insert(0, str(kit)); import kit_settings
        finally:
            pass
        for key in chase.DEFAULTS:
            self.assertNotIn(key, kit_settings.NOT_APPLICABLE)
            self.assertEqual(key in kit_settings.GAMEPLAY, key != chase.LARGE_HUD_KEY)
        self.assertTrue(kit_settings.gameplay_expand(None)[chase.KEY])
        self.assertNotIn('tag_team_rush_follow_up', kit_settings.NOT_APPLICABLE)


class ChainTests(unittest.TestCase):
    def test_cpu_teammate_dashes_first_then_strikes_inside_reach(self):
        c = chase_machine({**ON, chase.METER_KEY: 'chase_gain'})
        launch(c)
        self.assertEqual((st(c, 'state'), st(c, 'victim'), st(c, 'turn'), st(c, 'other')), (1, 1, 2, 0))
        self.assertEqual((count(c, 'launches'), count(c, 'opened')), (1, 1))
        self.assertEqual(c.requests, [])
        wait_cpu(c)
        self.assertEqual(c.requests, [(2, chase.DASH)], 'the CPU teammate dashes after its reaction time')
        self.assertEqual(c.u(opt.core.TABLE+8), 1, 'aimed at the launched enemy')
        self.assertEqual(st(c, 'state'), 2)
        act(c, 2, chase.DASH); frame(c); frame(c); frame(c); frame(c)
        self.assertGreater(count(c, 'carried'), 0, 'the dash is helped along')
        self.assertEqual(c.played, [(2, chase.DASH_MOTION)], 'the start-up is skipped, once')
        self.assertEqual(c.u(ACTORS[2]+chase.HOMING), 1, 'marked as a Dragon Homing chase: the strike blows away')
        place(c, 2, 120.0); frame(c)
        self.assertEqual(c.requests[-1], (2, chase.STRIKE)); self.assertEqual(st(c, 'state'), 3)
        c.w(meter(2), LIMIT//2)
        land(c, 2)
        self.assertEqual((st(c, 'links'), count(c, 'landed', 0), st(c, 'state'), st(c, 'turn')), (1, 1, 1, 0))
        gain = (LIMIT*round(chase.GAIN_PERCENT*65536/100)) >> 16
        self.assertEqual(count(c, 'meter_added'), gain)
        self.assertIn(c.u(meter(2))-LIMIT//2-gain, (0, 1, 2), 'plus the native refill of a tick a frame')
        self.assertEqual(c.damage, [], 'no damage of ours')

    def test_teammate_beyond_the_dash_limit_uses_the_games_vanishing_strike(self):
        c = chase_machine()
        place(c, 2, 1200.0)
        launch(c); wait_cpu(c)
        self.assertEqual(c.requests, [(2, chase.DASH)], 'inside the dash limit (the opening range by default)')
        c = chase_machine()
        place(c, 2, 1200.0); c.write(chase.CH+G['dash_max'], struct.pack('<f', 520.0))
        launch(c); wait_cpu(c)
        self.assertEqual(c.requests, [(2, chase.VANISH_RIGHT)]); self.assertEqual((st(c, 'state'), st(c, 'kind')), (3, 1))
        timeouts(c)
        self.assertEqual(st(c, 'state'), 3, 'a vanishing strike gets its own, longer time')
        timeouts(c, name='vanish_timeout')
        self.assertEqual((st(c, 'state'), st(c, 'reason'), count(c, 'retried')), (0, 5, 0))

    def test_the_dash_start_can_be_left_alone(self):
        c = chase_machine(); tune(c, 'dash_skip', 0)
        launch(c); wait_cpu(c); act(c, 2, chase.DASH); frame(c); frame(c)
        self.assertEqual(c.played, [])

    def test_connected_flag_lands_the_blow_only_in_the_action_asked_for(self):
        c = chase_machine()
        launch(c); wait_cpu(c); place(c, 2, 100.0); frame(c)
        self.assertEqual((c.requests[-1], st(c, 'want')), ((2, chase.STRIKE), chase.STRIKE))
        c.connected.add(2); act(c, 2, chase.DASH); frame(c)
        self.assertEqual(st(c, 'links'), 0, 'the flag of an action before the strike does not count')
        act(c, 2, chase.STRIKE); frame(c)
        self.assertEqual((st(c, 'links'), count(c, 'by_flag'), count(c, 'by_health')), (1, 1, 0))
        c = chase_machine()
        launch(c); wait_cpu(c); place(c, 2, 100.0); frame(c)
        act(c, 2, chase.STRIKE); hurt(c, 1, 500); frame(c)
        self.assertEqual(st(c, 'links'), 0, 'health alone (a wall) is not a landed blow')
        c = chase_machine(); tune(c, 'landed_by', 3)
        launch(c); wait_cpu(c); place(c, 2, 100.0); frame(c)
        act(c, 2, chase.STRIKE); hurt(c, 1, 500); frame(c)
        self.assertEqual((st(c, 'links'), count(c, 'by_health')), (1, 1), 'the rig can count health too')

    def test_a_blow_that_lifts_the_enemy_off_a_wall_passes_through_a_ground_action(self):
        c = chase_machine(); c.height = 40.0
        launch(c); act(c, 1, 0xE7); wait_cpu(c); place(c, 2, 100.0); frame(c)
        self.assertEqual(c.requests[-1], (2, chase.STRIKE_UP), 'stuck to the wall: still chased')
        act(c, 1, 0xDB); frame(c); frame(c)
        self.assertEqual((st(c, 'state'), st(c, 'grounded')), (3, 2), 'a ground action for two frames: no end')
        land(c, 2, strike=chase.STRIKE_UP)
        self.assertEqual((st(c, 'state'), st(c, 'links'), st(c, 'grounded')), (1, 1, 0))

    def test_an_enemy_near_the_ground_is_knocked_up(self):
        c = chase_machine(); c.height = 40.0
        launch(c); wait_cpu(c); place(c, 2, 100.0); frame(c)
        self.assertEqual((c.requests[-1], st(c, 'want')), ((2, chase.STRIKE_UP), chase.STRIKE_UP))
        land(c, 2, strike=chase.STRIKE_UP); c.height = 400.0
        frame(c, extra={0: chase.CROSS})
        self.assertEqual(c.requests[-1], (0, chase.STRIKE), 'in the air: the straight strike')

    def test_a_cpus_strike_starts_without_the_camera_cut_a_humans_with_it(self):
        c = chase_machine()
        launch(c); wait_cpu(c); place(c, 2, 100.0); frame(c)
        self.assertEqual(c.u(ACTORS[2]+chase.HOMING), 0, 'the CPU strike enters with the counter at 0: no cut')
        act(c, 2, chase.STRIKE); frame(c)
        self.assertEqual(c.u(ACTORS[2]+chase.HOMING), 1, 'and hits as a Dragon Homing blow')
        land(c, 2); frame(c, extra={0: chase.CROSS})
        self.assertEqual((c.requests[-1], c.u(ACTORS[0]+chase.HOMING)), ((0, chase.STRIKE), 1), "a human's own cut stays")

    def test_a_strike_of_the_fighters_own_out_of_the_dash_is_the_blow(self):
        c = chase_machine()
        launch(c); wait_cpu(c)
        act(c, 2, SMASH); frame(c)
        self.assertEqual(st(c, 'state'), 2, 'not before the dash ran')
        act(c, 2, chase.DASH); frame(c); act(c, 2, chase.STRIKE_LEFT); frame(c)
        self.assertEqual((st(c, 'state'), st(c, 'want'), c.requests), (3, chase.STRIKE_LEFT, [(2, chase.DASH)]))
        c.connected.add(2); frame(c)
        self.assertEqual(st(c, 'links'), 1)

    def test_human_prompt_cross_then_the_button_is_swallowed(self):
        c = chase_machine()
        launch(c); wait_cpu(c); place(c, 2, 100.0); frame(c); land(c, 2)
        self.assertEqual((st(c, 'state'), st(c, 'turn')), (1, 0))
        frame(c, extra={0: chase.TRIANGLE})
        self.assertEqual(st(c, 'state'), 1, 'Triangle is not the chase button')
        frame(c, extra={0: 0}); frame(c, extra={0: chase.CROSS})
        self.assertEqual(c.requests[-1], (0, chase.STRIKE), 'in reach: the strike at once')
        self.assertEqual(c.u(PADS[0]+328) & chase.CROSS, 0, 'Cross swallowed: no native jump on top')
        self.assertEqual(count(c, 'go', 1), 1)

    def test_early_press_starts_the_follow_dash_and_goes_on_the_turn(self):
        c = chase_machine()
        place(c, 0, -300.0)
        launch(c); act(c, 0, STAND); wait_cpu(c)
        self.assertEqual(c.requests, [(2, chase.DASH)])
        act(c, 2, chase.DASH); frame(c, extra={0: chase.CROSS})
        self.assertEqual(st(c, 'early'), 1, 'pressed while the teammate chases')
        self.assertEqual(c.requests[-1], (0, chase.DASH), 'he follows along')
        act(c, 0, chase.DASH); place(c, 2, 100.0); frame(c, extra={0: 0}); land(c, 2)
        frame(c, extra={0: 0})
        self.assertEqual(st(c, 'state'), 2, 'his turn: no second press needed')
        self.assertEqual(st(c, 'early'), 0)

    def test_finisher_set_up_spike_and_crash(self):
        c = chase_machine({**ON, chase.LINKS_KEY: 1})
        launch(c); wait_cpu(c); place(c, 2, 100.0); frame(c); land(c, 2)
        frame(c, extra={0: chase.CROSS})
        self.assertEqual(st(c, 'state'), 1, 'Cross is not the finisher')
        place(c, 0, -400.0); act(c, 0, STAND)
        frame(c, extra={0: 0}); frame(c, extra={0: chase.TRIANGLE})
        self.assertEqual(c.requests[-1], (2, chase.STRIKE_UP), 'the teammate, next to the enemy, knocks it up')
        self.assertEqual((st(c, 'state'), st(c, 'fin'), st(c, 'turn'), st(c, 'other')), (3, 1, 2, 0))
        frame(c, extra={0: 0})
        self.assertEqual(c.requests[-1], (0, chase.DASH), 'the spiker comes along by himself meanwhile')
        act(c, 0, chase.DASH); act(c, 2, chase.STRIKE_UP); c.connected.add(2); frame(c)
        self.assertEqual((st(c, 'fin'), count(c, 'fin_set'), st(c, 'state'), st(c, 'turn')), (2, 1, 2, 0))
        place(c, 0, 0.0); c.connected.clear(); frame(c)
        self.assertEqual(c.requests[-1], (0, chase.STRIKE_DOWN), 'the spike')
        act(c, 0, chase.STRIKE_DOWN); c.connected.add(0); frame(c)
        self.assertEqual((st(c, 'fin'), st(c, 'state'), count(c, 'fin_landed')), (3, 5, 1))
        act(c, 1, 0xDD); frame(c)
        self.assertEqual((st(c, 'state'), st(c, 'reason'), count(c, 'crash'), count(c, 'ends', 7)), (0, 7, 1, 1))
        self.assertEqual(count(c, 'landed', 1), 0, 'the finisher blows are not counted as chases')

    def test_finisher_without_a_dash_uses_the_vanishing_strikes(self):
        c = chase_machine({**ON, chase.LINKS_KEY: 1}); tune(c, 'approach', 2)
        launch(c); wait_cpu(c)
        self.assertEqual(c.requests[-1], (2, chase.VANISH_RIGHT)); land(c, 2, strike=chase.VANISH_RIGHT)
        place(c, 0, -400.0); frame(c, extra={0: chase.TRIANGLE})
        self.assertEqual(c.requests[-1], (2, chase.VANISH_UP))
        act(c, 2, chase.VANISH_UP); c.connected.add(2); frame(c)
        self.assertEqual(c.requests[-1], (0, chase.VANISH_DOWN))

    def test_finisher_spike_alone(self):
        c = chase_machine({**ON, chase.LINKS_KEY: 1}); tune(c, 'fin_mode', 0)
        launch(c); wait_cpu(c); place(c, 2, 100.0); frame(c); land(c, 2)
        frame(c, extra={0: chase.TRIANGLE})
        self.assertEqual((c.requests[-1], st(c, 'fin'), st(c, 'turn')), ((0, chase.STRIKE_DOWN), 2, 0))

    def test_finisher_goes_on_without_the_set_up_and_can_miss(self):
        c = chase_machine({**ON, chase.LINKS_KEY: 1})
        launch(c); wait_cpu(c); place(c, 2, 100.0); frame(c); land(c, 2)
        frame(c, extra={0: chase.TRIANGLE})
        self.assertEqual(c.requests[-1], (2, chase.STRIKE_UP))
        timeouts(c, 3)
        self.assertEqual((c.requests[-1], count(c, 'fin_skip'), st(c, 'fin')), ((0, chase.STRIKE_DOWN), 1, 2))
        timeouts(c, 3)
        self.assertEqual((st(c, 'state'), st(c, 'reason'), count(c, 'fin_landed')), (0, 6, 0))

    def test_ends_missed_prompt_recovery_landing_and_a_blow_that_misses(self):
        c = chase_machine()
        launch(c); wait_cpu(c); place(c, 2, 100.0); frame(c); land(c, 2)
        for _ in range(rec(c, G['window'])+1): frame(c)
        self.assertEqual((st(c, 'state'), st(c, 'reason')), (0, 1), 'the prompt ran out')
        for action, reason in ((STAND, 2), (0xD7, 2), (LYING, 3), (0xDD, 3)):
            c = chase_machine(); launch(c); act(c, 1, action)
            for _ in range(rec(c, G['ground_grace'])): frame(c)
            self.assertNotEqual(st(c, 'state'), 0, 'inside the grace the chain goes on')
            frame(c)
            self.assertEqual((st(c, 'state'), st(c, 'reason')), (0, reason), hex(action))
        c = chase_machine(); launch(c); wait_cpu(c); place(c, 2, 100.0); frame(c)
        timeouts(c)
        self.assertEqual((c.requests[-1], count(c, 'retried')), ((2, chase.STRIKE), 1), 'in reach: the strike again')
        place(c, 1, 600.0); timeouts(c)
        self.assertEqual((c.requests[-1], count(c, 'retried')), ((2, chase.DASH), 2), 'the enemy flew on: he dashes again')
        act(c, 2, chase.DASH); frame(c); place(c, 2, 640.0); frame(c)
        self.assertEqual(c.requests[-1], (2, chase.STRIKE))
        timeouts(c)
        self.assertEqual((st(c, 'state'), st(c, 'reason'), count(c, 'retried')), (0, 5, 2))
        c = chase_machine(); launch(c); act(c, 2, STAGGER); frame(c)
        self.assertEqual((st(c, 'state'), st(c, 'reason')), (0, 4), 'the turn fighter is hit')

    def test_a_dash_that_never_starts_becomes_the_vanishing_strike(self):
        c = chase_machine(); launch(c); wait_cpu(c)
        for _ in range(rec(c, G['dash_grace'])+1): frame(c)
        self.assertEqual((c.requests[-1], count(c, 'fallback'), st(c, 'state')), ((2, chase.VANISH_RIGHT), 1, 3))

    def test_opening_rules(self):
        c = chase_machine(); launch(c, attack=0xAE)                    # a ki blast is not a melee launch
        self.assertEqual((st(c, 'state'), count(c, 'no_opener')), (0, 1))
        c = chase_machine(); act(c, 2, SMASH); launch(c)               # the CPU teammate is attacking
        self.assertEqual((st(c, 'state'), count(c, 'no_partner')), (0, 1))
        c = chase_machine(); place(c, 2, 5000.0); launch(c)            # too far
        self.assertEqual((st(c, 'state'), count(c, 'no_partner')), (0, 1))
        c = chase_machine(); c.w(ACTORS[2]+0x9E4, 0); launch(c)        # dead
        self.assertEqual(st(c, 'state'), 0)
        c = chase_machine(); c.w(tag.CONTROL+tag.C['active'], 1); launch(c)
        self.assertEqual(st(c, 'state'), 0, 'not during a tag attack')
        # a human teammate only gets the prompt when locked onto the launched enemy
        c = chase_machine(cpu=()); c.w(opt.core.TABLE+8, 3); launch(c)
        self.assertEqual((st(c, 'state'), count(c, 'no_partner')), (0, 1))
        c = chase_machine(cpu=()); c.w(opt.core.TABLE+8, 1); launch(c)
        self.assertEqual((st(c, 'state'), st(c, 'turn')), (1, 2))
        frame(c, extra={2: chase.CROSS})
        self.assertEqual(c.u(opt.core.TABLE+8), 1)
        # the chain's own blows and the cooldown open nothing new
        c = chase_machine(); launch(c); act(c, 1, STAND)
        for _ in range(rec(c, G['ground_grace'])+1): frame(c)
        self.assertEqual(st(c, 'reason'), 2)
        launch(c)
        self.assertEqual((st(c, 'state'), count(c, 'opened')), (0, 1), 'cooldown')
        for _ in range(rec(c, G['cooldown'])+1): frame(c)
        launch(c)
        self.assertEqual((st(c, 'state'), count(c, 'opened')), (1, 2))

    def test_cpu_opener_cpu_teammate_answers_by_level_and_a_human_always_gets_the_prompt(self):
        c = chase_machine(cpu=(0, 2))
        tune(c, 'chance_base', 0); tune(c, 'chance_per', 0)
        launch(c)
        self.assertEqual((st(c, 'state'), count(c, 'declined')), (0, 1))
        c = chase_machine(cpu=(0, 2)); tune(c, 'chance_base', 100)
        launch(c)
        self.assertEqual(st(c, 'state'), 1)
        c = chase_machine(cpu=(0, 2)); tune(c, 'chance_base', 0); tune(c, 'chance_per', 4)
        c.w(ACTORS[2]+0x9A4+0x38, 29)                                  # Very Hard: 116 %
        launch(c)
        self.assertEqual(st(c, 'state'), 1, 'by the AI level of the teammate')
        c = chase_machine(cpu=(0,))                                    # CPU opener, human teammate
        tune(c, 'chance_base', 0); tune(c, 'chance_per', 0)
        launch(c)
        self.assertEqual((st(c, 'state'), st(c, 'turn')), (1, 2))

    def test_meter_rules(self):
        cost = (LIMIT*round(chase.COST_PERCENT*65536/100)) >> 16
        c = chase_machine({**ON, chase.METER_KEY: 'chase_cost'}); c.w(meter(0), cost-4); launch(c)
        self.assertEqual((st(c, 'state'), count(c, 'no_meter')), (0, 1))
        c = chase_machine({**ON, chase.METER_KEY: 'chase_cost'}); c.w(meter(0), cost+3); launch(c)
        self.assertEqual((st(c, 'state'), count(c, 'paid')), (1, cost))
        self.assertIn(c.u(meter(0)), (3, 4, 5))
        wait_cpu(c); place(c, 2, 100.0); frame(c); land(c, 2)
        self.assertEqual(count(c, 'meter_added'), 0, 'the cost rule pays nothing back')
        c = chase_machine({**ON, chase.METER_KEY: 'chase_no_change'}); c.w(meter(2), 5)
        launch(c); wait_cpu(c); place(c, 2, 100.0); frame(c); land(c, 2)
        self.assertEqual(count(c, 'meter_added'), 0)

    def test_three_links_alternate_then_the_finisher_turn(self):
        c = chase_machine(cpu=(0, 2))
        tune(c, 'chance_base', 100); tune(c, 'w_chase', 0)
        place(c, 0, 100.0); place(c, 2, 100.0)
        launch(c); wait_cpu(c)
        order = []
        for link in range(3):
            who = st(c, 'turn'); order.append(who)
            self.assertEqual(c.requests[-1], (who, chase.STRIKE)); land(c, who); wait_cpu(c, 'cpu_delay')
        self.assertEqual(order, [2, 0, 2])
        self.assertEqual((st(c, 'state'), st(c, 'links'), st(c, 'fin')), (3, 3, 1), 'the fourth turn is the finisher')
        self.assertEqual(c.requests[-1], (2, chase.STRIKE_UP), "set up by the other fighter for the opener's spike")


class PromptTests(unittest.TestCase):
    VIEW = 0x3200000

    def draw(self, c, subject, cpu=0, view=None):
        lines, bars = [], []
        c.callbacks[opt.LINE] = lambda m: lines.append((m.r[4], m.r[5], m.r[6], m.r[7]))
        c.callbacks[opt.BAR] = lambda m: bars.append((m.r[4], m.r[5], m.r[6], m.r[7]))
        c.write(self.VIEW+512, struct.pack('<4i', 0, 640, 0, 448))
        c.r[4], c.r[5], c.r[6], c.r[7], c.r[8] = subject, 111, 84, cpu, self.VIEW if view is None else view
        c.run(chase.DRAW)
        return c.r[2], lines, bars

    def test_own_turn_prompt_in_the_message_column_by_default(self):
        c = chase_machine()
        launch(c); wait_cpu(c); place(c, 2, 100.0); frame(c); land(c, 2)
        self.assertEqual((st(c, 'state'), st(c, 'turn')), (1, 0))
        drew, lines, bars = self.draw(c, 0)
        text = chase.CSTR+chase.S_CHASE*chase.STRING_STRIDE
        self.assertEqual(drew, 1)
        self.assertEqual([l[:3] for l in lines], [(text, 111, 84)])
        self.assertEqual([b[0] for b in bars], [111])
        self.assertEqual({b[2:] for b in bars}, {(st(c, 'ticks'), st(c, 'window'))}, 'the window drains')
        self.assertEqual(self.draw(c, 2)[0], 0, "nothing in the CPU teammate's view")
        self.assertEqual(self.draw(c, 0, cpu=1)[0], 0)
        # Enabling center prompt without native HUD draws ONLY the single centered caption line (no double prompt)
        tune(c, 'center', 62)
        half = chase.half_widths(ON)[chase.S_CHASE]
        drew, lines, bars = self.draw(c, 0)
        self.assertEqual((drew, [l[:3] for l in lines], [b[0] for b in bars]),
                         (1, [(text, 320-half, 448*62 >> 8)], [320-chase.BAR_WIDTH//2]))
        drew, lines, bars = self.draw(c, 0, view=0)
        self.assertEqual((drew, len(lines), lines[0][:3]), (1, 1, (text, 111, 84)), 'without a view falls back to column line')

    def test_the_middle_prompt_replaces_column_when_larger_hud_enabled(self):
        import native_hud_style as style
        from regional import Y_ORIGIN
        c = chase_machine({**ON, chase.LARGE_HUD_KEY: True})
        launch(c); wait_cpu(c); place(c, 2, 100.0); frame(c); land(c, 2)
        c.w(style.CONTROL, style.MAGIC)
        self.assertEqual(rec(c, G['center']), 62)
        self.assertEqual(rec(c, G['center_units']), 10)
        text = chase.CSTR+chase.S_CHASE*chase.STRING_STRIDE
        for letter in set(b'CROSS: CHASE'): c.write(style.METRICS+16*letter+9, bytes([10]))     # each advances 10 atlas pixels
        native = []
        c.callbacks[style.NTEXT_SCALED] = lambda m: native.append((m.r[4], m.r[5], m.r[6], m.r[7], m.r[8]))
        drew, lines, bars = self.draw(c, 0)
        units = rec(c, G['center_units']); half = 12*10*units//2; y = 448*62 >> 8
        self.assertEqual((drew, len(lines), len(bars)), (1, 0, 1), 'only the larger center prompt is drawn, never both')
        self.assertEqual([n[:3]+n[4:] for n in native], [(text, ((320+1792+1) << 4)-half, (y+Y_ORIGIN+1) << 4, units),
                                                         (text, ((320+1792) << 4)-half, (y+Y_ORIGIN) << 4, units)])
        self.assertEqual(native[0][3], opt.BLACK); self.assertIn(native[1][3], (opt.WHITE, opt.GOLD))
        self.assertEqual(bars[0][:2], (320-chase.BAR_WIDTH//2, y+opt.LINE_STEP*units//6+1))
        tune(c, 'center_units', 0)
        self.assertEqual(len(self.draw(c, 0)[1]), 1, 'size 0: single centered caption line')

    def test_waiting_prompt_with_a_full_bar_then_triangle_for_the_finisher(self):
        c = chase_machine({**ON, chase.LINKS_KEY: 1}, cpu=())
        launch(c)
        self.assertEqual((st(c, 'state'), st(c, 'turn'), st(c, 'other')), (1, 2, 0))
        frame(c, extra={2: chase.CROSS}); act(c, 2, chase.DASH); frame(c)
        self.assertEqual(st(c, 'state'), 2)
        drew, lines, bars = self.draw(c, 0)
        finish = chase.CSTR+chase.S_FINISH*chase.STRING_STRIDE
        self.assertEqual((drew, lines[0][0], bars[0][2:]), (1, finish, (rec(c, G['window']), rec(c, G['window']))),
                         'his next turn is the finisher: Triangle, bar full while the teammate chases')
        self.assertEqual(self.draw(c, 2)[0], 0, 'the chaser has no prompt during his own chase')
        place(c, 2, 100.0); frame(c); land(c, 2)
        frame(c, extra={0: chase.TRIANGLE})
        self.assertEqual(st(c, 'fin'), 1)
        self.assertEqual((self.draw(c, 0)[0], self.draw(c, 2)[0]), (0, 0), 'no prompt during the finisher')


class TeamBuildTests(unittest.TestCase):
    def test_a_match_of_three_teams_reads_the_team_table(self):
        import battle_mode_policy as modes
        squads = modes.Squads((0, 1, 2, 0))        # fighter 3 is the opener's teammate, fighter 2 a third team
        with modes.building_squads(squads):
            blocks = dict(chase.pieces(ON))
        self.assertNotEqual(blocks[chase.OPEN], chase.open_code())
        self.assertEqual(blocks[chase.TICK], chase.tick_code(), 'the per-frame chain has no team test of its own')
        c = chase_machine()
        c.write(chase.OPEN, blocks[chase.OPEN])
        c.write(modes.SQUAD+modes.SQUAD_FIELDS['team_of'], bytes((0, 1, 2, 0)))
        c.w(opt.core.TABLE+12, 1)
        launch(c)
        self.assertEqual((st(c, 'state'), st(c, 'a'), st(c, 'turn')), (1, 0, 3), 'the teammate by the table, not by the row')
        # a third team's fighter that targets the same enemy from an attack is an enemy of it too: it may open
        c = chase_machine(); c.write(chase.OPEN, blocks[chase.OPEN])
        c.write(modes.SQUAD+modes.SQUAD_FIELDS['team_of'], bytes((0, 1, 2, 0)))
        c.w(opt.core.TABLE+8, 1); act(c, 2, SMASH); act(c, 0, STAND); act(c, 1, STAND); frame(c)
        act(c, 1, FLIGHT); frame(c)
        self.assertEqual((st(c, 'state'), count(c, 'no_partner')), (0, 1), 'fighter 2 has no teammate: no chain')


if __name__ == '__main__':
    unittest.main()
