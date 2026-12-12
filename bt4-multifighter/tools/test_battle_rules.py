"""Battle rules (F4/F9): CPU levels per side, health handicap, friendly fire, CPU revival and the Tower presets.

The guest programs run in the offline interpreter (the revival and contact fixtures of their own test modules).
"""
import math
import struct
import unittest
from unittest.mock import patch

import battle_rules as rules
import cpu_revive
import mod_settings


class FakePine:
    def __init__(self, words=None):
        self.mem = dict(words or {})
        self.writes = []

    def read_u32(self, address):
        return self.mem.get(address, 0)

    def read(self, address, size):
        return b''.join(struct.pack('<I', self.read_u32(address + i)) for i in range(0, size, 4))

    def write_u32(self, address, value):
        self.mem[address] = value; self.writes.append((address, value))


class SettingsTests(unittest.TestCase):
    def test_defaults_are_the_earlier_behaviour(self):
        o = mod_settings.validate_settings({})
        self.assertFalse(o['friendly_fire']); self.assertFalse(o['cpu_revive_teammates'])
        self.assertEqual((o['cpu_level_allies'], o['cpu_level_enemies']), ('game_default', 'game_default'))
        for key in rules.PLAYER_HEALTH_KEYS + rules.CPU_HEALTH_KEYS:
            self.assertEqual(o[key], 1.0)
        self.assertEqual(rules.select_levels(o, 1), {})
        self.assertEqual(rules.health_factors(o, 6, (0,)), {})

    def test_ranges_are_checked(self):
        for bad in ({'health_player1': 0.25}, {'health_cpu_enemies': 3.5}, {'cpu_level_allies': 'insane'}):
            with self.assertRaises(ValueError):
                mod_settings.validate_settings(bad)

    def test_pages(self):
        pages = dict(mod_settings.GROUPS)
        self.assertEqual(pages['Battle rules'][0], 'tournament_ring_outs')
        self.assertIn('friendly_fire', pages['Battle rules'])
        self.assertIn('cpu_revive_teammates', pages['Revival'])


class CpuLevelTests(unittest.TestCase):
    s = dict(cpu_level_allies='very_easy', cpu_level_enemies='very_hard')

    def test_sides_follow_the_humans(self):
        # 1 player (choice 1): Team 1 is yours.
        self.assertEqual(rules.select_levels(self.s, 1), {p: 1 if p % 2 == 0 else 5 for p in range(10)})
        # CPU only (8): Team 1 counts as yours.
        self.assertEqual(rules.select_levels(self.s, 8)[0], 1)
        # Versus (7, Team Battle 2 players): both teams hold a player.
        self.assertEqual(set(rules.select_levels(self.s, 7).values()), {1})
        # Modded Training, 1 player (9).
        self.assertEqual(rules.select_levels(self.s, 9)[1], 5)
        # Free-for-all with one or two players (2, 3): every CPU is an opponent.
        self.assertEqual(set(rules.select_levels(self.s, 2).values()), {5})
        # Co-op (4): humans on Team 1.
        self.assertEqual(rules.select_levels(self.s, 4)[1], 5)
        # Free-for-all (13): every CPU is an opponent.
        self.assertEqual(set(rules.select_levels(self.s, 13).values()), {5})
        # Player Setup seats: players 1 and 2 both on Team 2 (physical 1 and 3).
        levels = rules.select_levels(self.s, 7, seats=[1, 3])
        self.assertEqual((levels[0], levels[1]), (5, 1))
        self.assertEqual(rules.select_levels(self.s, 99), {})            # unknown selection: nothing

    def test_one_side_on_game_default_leaves_it_alone(self):
        levels = rules.select_levels(dict(cpu_level_enemies='hard'), 1)
        self.assertEqual(levels, {p: 4 for p in range(1, 10, 2)})

    def team_select(self, choice=1, levels=()):
        import cpu_difficulty_select as cpu, roster_selection_guard as guard
        words = {cpu.CONTROL: cpu.MAGIC, guard.CONTROL: guard.MAGIC, guard.CONTROL + guard.CHOICE: choice}
        for slot, value in levels:
            words[cpu.LEVELS + 4*slot] = value
        return FakePine(words)

    def test_service_fills_only_empty_rows(self):
        import cpu_difficulty_select as cpu
        p = self.team_select(levels=[(3, 3)])                            # a plate choice (Normal) on slot 3
        written = rules.service_select(p, self.s)
        self.assertNotIn(3, written)
        self.assertEqual(p.read_u32(cpu.LEVELS + 4*3), 3)
        self.assertEqual((p.read_u32(cpu.LEVELS), p.read_u32(cpu.LEVELS + 4)), (1, 5))
        self.assertEqual(rules.service_select(p, self.s), {})            # nothing left to fill
        self.assertTrue(all(cpu.LEVELS <= a < cpu.LEVELS + 40 for a, _ in p.writes))

    def test_service_writes_nothing_by_default_or_in_a_tournament_draft(self):
        import tag_tournament
        self.assertEqual(rules.service_select(self.team_select(), {}), {})
        p = self.team_select(); p.mem[tag_tournament.DRAFT] = tag_tournament.DRAFT_MAGIC
        self.assertEqual(rules.service_select(p, self.s), {})
        p = self.team_select(); p.mem.clear()
        self.assertEqual(rules.service_select(p, self.s), {})            # the boot program is not there

class HealthTests(unittest.TestCase):
    def ram(self, count=4, forms=2):
        import fresh_team_combat as core
        ram = bytearray(0x8000000)
        struct.pack_into('<I', ram, core.MODE + 4, count)
        for i in range(count):
            actor = 0x1900000 + 0x2000*i
            struct.pack_into('<I', ram, core.POINTERS + 4*i, actor); struct.pack_into('<I', ram, actor, i)
            struct.pack_into('<I', ram, actor + 0x998, forms)
            for slot in range(forms):
                row = actor + 0x9A4 + 164*slot
                struct.pack_into('<2I', ram, row + 0x40, 40000 + 10000*slot, 40000 + 10000*slot)
        return ram

    def test_factors_per_player_and_cpu_team(self):
        s = dict(health_player1=0.5, health_player2=3.0, health_cpu_allies=2.0, health_cpu_enemies=1.5)
        self.assertEqual(rules.health_factors(s, 6, (0,)), {0: 0.5, 2: 2.0, 4: 2.0, 1: 1.5, 3: 1.5, 5: 1.5})
        self.assertEqual(rules.health_factors(s, 4, (0, 1)), {0: 0.5, 1: 3.0, 2: 2.0, 3: 2.0})   # versus
        self.assertEqual(rules.health_factors(s, 4, (0,), present=0b0011), {0: 0.5, 1: 1.5})
        self.assertEqual(rules.health_factors(s, 4, (0,), battle_mode='ffa')[2], 1.5)

    def test_every_form_row_scales_and_the_cap_holds(self):
        ram = self.ram()
        out = rules.build_memory(ram, dict(health_player1=0.5, health_cpu_enemies=3.0), seats=(0,))
        rows = {b['address']: struct.unpack('<2I', bytes.fromhex(b['data_hex'])) for b in out['blocks']}
        actor0, actor1 = 0x1900000, 0x1902000
        self.assertEqual(rows[actor0 + 0x9A4 + 0x40], (20000, 20000))
        self.assertEqual(rows[actor0 + 0x9A4 + 164 + 0x40], (25000, 25000))
        self.assertEqual(rows[actor1 + 0x9A4 + 0x40], (120000, 120000))
        self.assertNotIn(0x1904000 + 0x9A4 + 0x40, rows)                  # CPU ally at 1x: untouched
        self.assertEqual(rules.scaled(900000, 3.0), rules.MAX_HP)
        self.assertEqual(rules.scaled(1, 0.5), 1)

    def test_missions_and_defaults_add_nothing(self):
        ram = self.ram()
        self.assertEqual(rules.build_memory(ram, {}, seats=(0,))['blocks'], [])
        self.assertEqual(rules.build_memory(ram, dict(health_player1=2.0), seats=(0,), mission={})['blocks'], [])

    def test_player_setup_steps(self):
        self.assertEqual(rules.step_player_health({}, 0, 1), 1.25)
        self.assertEqual(rules.step_player_health(dict(health_player2=3.0), 1, 1), 3.0)
        self.assertEqual(rules.step_player_health(dict(health_player3=0.5), 2, -1), 0.5)
        self.assertEqual([rules.health_label(v) for v in (1.0, 0.5, 1.25, 3.0)], ['1.0', '0.5', '1.25', '3.0'])


class PlayerSetupTests(unittest.TestCase):
    def test_rows_show_the_handicap_and_l1_r1_save_it(self):
        import team_assignment as ta
        c = ta.Controller(); c.choice = 7; c.teams = [0, 1]; c.row = 1
        with patch.object(rules, 'saved_settings', return_value=mod_settings.validate_settings({'health_player2': 1.5})):
            picture = c.picture()
        self.assertEqual(picture.size, (512, 448))
        saved = {}
        with patch.object(rules, 'saved_settings', return_value=mod_settings.validate_settings({'health_player2': 1.5})), \
             patch.object(mod_settings, 'save_settings', side_effect=lambda u: saved.update(u)):
            key = rules.PLAYER_HEALTH_KEYS[1]
            value = rules.step_player_health(rules.saved_settings(), 1, 1)
            mod_settings.save_settings({key: value})
        self.assertEqual(saved, {'health_player2': 1.75})
        import localization
        for text in ('HP x{value}', 'L1/R1 health'):
            self.assertIn(text, localization.ES)


class FriendlyFireTests(unittest.TestCase):
    def test_teammates_become_valid_contacts_only_when_on(self):
        import multi_contact as fix
        import test_multi_contact as harness
        from battle_mode_policy import building_for, LEGACY_TEAM_CAPACITY
        with building_for(LEGACY_TEAM_CAPACITY):
            c = harness.machine()
            A = harness.ACTORS
            plain = (harness.call(c, fix.VALID, A[0], A[1]), harness.call(c, fix.VALID, A[0], A[2]),
                     harness.call(c, fix.VALID, A[0], A[0]))
            for p, b in fix.pieces(friendly=True):
                c.write(p, b)
            friendly = (harness.call(c, fix.VALID, A[0], A[1]), harness.call(c, fix.VALID, A[0], A[2]),
                        harness.call(c, fix.VALID, A[0], A[0]))
        self.assertEqual(plain, (1, 0, 0))
        self.assertEqual(friendly, (1, 1, 0))

    def test_installed_pieces_recognise_both_images(self):
        import multi_contact as fix
        ram = bytearray(0x8000000)
        for p, b in fix.pieces(friendly=True):
            ram[p:p+len(b)] = b
        self.assertTrue(fix.installed_friendly(ram))
        self.assertNotEqual(dict(fix.pieces(True))[fix.VALID], dict(fix.pieces(False))[fix.VALID])
        # Only VALID differs: every other routine and hook keeps its bytes (vanish guard, beam struggle offsets).
        on, off = dict(fix.pieces(True)), dict(fix.pieces(False))
        self.assertEqual({p for p in on if on[p] != off[p]}, {fix.VALID})


class CpuReviveTests(unittest.TestCase):
    def machine(self, count=6, corpse=4, helper=2, human=0, stocks=500000, enemy_at=None, settings=None,
                prompt=False, seed=0x1234567):
        """A revival fixture with cpu_revive + cpu_revive_brain. Unless `prompt`, the initiative is made certain and
        immediate (first roll on the first update, chance 100 %) so the driving tests stay deterministic."""
        import test_teammate_revive as harness
        import cpu_revive_brain as brain
        r = harness.r
        c = harness.machine(count, human, corpse)
        settings = dict({'cpu_revive_initiative': 'often'}, **(settings or {}))
        for p, b in brain.pieces(settings):
            c.write(p, b)
        if not prompt:
            for key, value in (('delay_min', 1), ('delay_span', 1), ('roll', 1), ('base_often', 1000), ('cap', 1000)):
                c.w(brain.TUNE + brain.TN[key], value)
        # The R5900 FPU's SQRT.S (the fixture interpreter lacks it).
        native = c.extra_instruction

        def extra(ins, pc):
            if ins >> 26 == 17 and (ins >> 21) & 31 == 16 and ins & 63 == 4:
                c.set_number((ins >> 6) & 31, math.sqrt(max(0.0, c.number((ins >> 11) & 31)))); return None
            return native(ins, pc)
        c.extra_instruction = extra
        for p, b in r.program(harness.TAILS, r.HELPERS_VERSION):
            c.write(p, b)
        c.w(r.CONTROL + 24, r.HELPERS_VERSION)
        for p, b in cpu_revive.pieces(harness.MANAGER, count):
            c.write(p, b)
        for i, actor in enumerate(c.actors):
            c.w(actor + 0x1278, int(i != human))
        c.fw(c.actors[human] + 16, 3000.)                     # the player is far away: only the CPU can revive
        c.w(c.actors[helper] + 0x9F8, stocks)
        if enemy_at is not None:
            c.fw(c.actors[1] + 16, enemy_at)
        c.w(cpu_revive.CONTROL + brain.C_SEED, seed)
        c.helper, c.corpse_index = helper, corpse
        return c, harness

    def tick(self, c, harness, n=1):
        harness.tick(c, n)

    def test_the_nearest_able_cpu_goes_holds_channels_and_lets_go(self):
        c, h = self.machine()
        r, core = h.r, cpu_revive.core
        self.tick(c, h)
        self.assertEqual(c.u(cpu_revive.ASSIGN + 4*2), 5)                # helper 2 -> corpse 4
        self.assertEqual(c.u(core.TABLE + 8), 4)
        self.assertEqual(c.u(c.actors[2] + 0x1278), 1)                   # still a CPU fighter, its controls planned
        self.tick(c, h, 2)
        row = cpu_revive.ROWS + 2*cpu_revive.ROW
        self.assertEqual(c.u(row + cpu_revive.R['state']), cpu_revive.APPROACH)
        words = struct.unpack('<Iff', c.read(c.actors[2] + 0x127C, 12))
        self.assertEqual(words, (cpu_revive.DASH_MASK, cpu_revive.STICK_X, cpu_revive.STICK_Y))   # far: dash at it
        self.assertEqual(struct.unpack('<f', c.read(c.actors[2] + 16, 4))[0], 700.)                # the game moves it
        for x in (500., 300., 100., 60.):                                # the native dash brings it closer
            c.fw(c.actors[2] + 16, x); self.tick(c, h)
            self.assertEqual(c.u(row + cpu_revive.R['state']), cpu_revive.APPROACH)
        self.assertEqual(c.u(row + cpu_revive.R['mask']), cpu_revive.WALK_MASK)   # near: no dash, it slows down
        c.fw(c.actors[2] + 16, 18.); self.tick(c, h)                     # arrived: brakes, stands, channels
        self.assertEqual(c.u(row + cpu_revive.R['state']), cpu_revive.HOLD)
        self.assertEqual(struct.unpack('<Iff', c.read(c.actors[2] + 0x127C, 12)), (0, 0., 0.))
        for ticks in range(10):
            self.tick(c, h)
            if c.u(c.actors[4] + 0x9E4): break
        self.assertEqual(c.u(c.actors[4] + 0x9E4), 20000)                # revived with the set health
        self.assertEqual(c.u(c.actors[2] + 0x9F8), 500000 - 400000)      # the same blast stock cost
        self.assertEqual(c.u(r.ROWS + 4*r.STRIDE + r.F['recovering']), 1)
        self.tick(c, h)
        self.assertEqual(c.u(cpu_revive.ASSIGN + 8), 0)                  # let go
        self.assertEqual(c.u(c.actors[2] + 0x1278), 1)
        self.assertEqual(c.u(core.TABLE + 8), 3)                         # its earlier target

    def test_blocked_helpers_rise_and_bodies_below_make_them_descend(self):
        c, h = self.machine()
        row = cpu_revive.ROWS + 2*cpu_revive.ROW
        from native_map import ACTOR_HZ
        limit = math.ceil(cpu_revive.STALL_SECONDS*ACTOR_HZ)
        self.tick(c, h, limit + 3)                                       # no progress: a wall in the way
        self.assertGreater(c.u(row + cpu_revive.R['rise']), 0)
        self.assertEqual(c.u(row + cpu_revive.R['mask']), cpu_revive.WALK_MASK | cpu_revive.RISE_MASK)   # climbs over it
        c, h = self.machine()
        c.fw(c.actors[4] + 20, 200.)                                     # the body lies far below (y grows down)
        self.tick(c, h, 2)
        self.assertEqual(c.u(row + cpu_revive.R['mask']), cpu_revive.DASH_MASK | cpu_revive.FALL_MASK)

    def test_the_ai_output_of_a_travelling_helper_is_replaced_and_others_pass(self):
        from native_map import A
        c, h = self.machine()
        self.tick(c, h)                                                   # helper 2 assigned
        for p, b in [cpu_revive.hook()]:
            c.write(p, b)
        seen = []
        c.callbacks[A(0x1DC1A0)] = lambda m: m.r.__setitem__(2, c.actors[m.r[4]])
        c.callbacks[cpu_revive.AI_OUTPUT + 8] = lambda m: seen.append((m.r[5], round(m.number(12), 3),
                                                                           round(m.number(13), 3)))
        for role in (2, 1):
            c.r[4], c.r[5] = role, 0x224; c.set_number(12, 0.25); c.set_number(13, 0.5)
            c.r[31] = 0xFEED0000; c.r[29] -= 0x100; c.run(cpu_revive.WRITE); c.r[29] += 0x100
        row = cpu_revive.ROWS + 2*cpu_revive.ROW
        mask, ax, ay = struct.unpack('<Iff', c.read(row + cpu_revive.R['mask'], 12))
        self.assertEqual(seen[0], (mask, round(ax, 3), round(ay, 3)))      # the helper: the plan's controls
        self.assertEqual(seen[1], (0x224, 0.25, 0.5))                       # anyone else: its AI's own

    def test_nobody_goes_into_danger_or_without_stocks(self):
        c, h = self.machine(enemy_at=60.)                                # an enemy 60 units from the body
        self.tick(c, h, 3)
        self.assertEqual(c.u(cpu_revive.ASSIGN + 8), 0)
        c, h = self.machine(stocks=399999)
        self.tick(c, h, 3)
        self.assertEqual(c.u(cpu_revive.ASSIGN + 8), 0)

    def test_a_low_helper_stays_and_a_hit_releases_with_a_cooldown(self):
        c, h = self.machine()
        c.w(c.actors[2] + 0x9E4, 8000)                                   # under 30 %
        self.tick(c, h, 2)
        self.assertEqual(c.u(cpu_revive.ASSIGN + 8), 0)
        c, h = self.machine()
        self.tick(c, h); c.fw(c.actors[2] + 16, 20.); self.tick(c, h)
        c.w(c.actors[2] + 0x9E4, 25000)                                  # hit while held
        self.tick(c, h)
        self.assertEqual(c.u(cpu_revive.ASSIGN + 8), 0)
        self.assertEqual(c.u(c.actors[2] + 0x1278), 1)
        self.assertGreater(c.u(cpu_revive.ROWS + 2*cpu_revive.ROW + cpu_revive.R['cooldown']), 0)
        self.assertEqual(c.u(c.actors[4] + 0x9E4), 0)

    def test_without_the_planner_a_cpu_never_channels(self):
        import test_teammate_revive as harness
        c = harness.machine(6, 0, 4)
        for i, actor in enumerate(c.actors):
            c.w(actor + 0x1278, int(i != 0))
        c.fw(c.actors[0] + 16, 3000.); c.fw(c.actors[2] + 16, 20.)
        harness.tick(c, 8)
        self.assertEqual(c.u(c.actors[4] + 0x9E4), 0)

    def test_reservation_stays_clear_of_revival_targeting(self):
        import revive_targeting as t
        self.assertGreaterEqual(cpu_revive.BASE, t.CONTROL + 16)
        self.assertLessEqual(cpu_revive.ROWS + cpu_revive.ROW*12, cpu_revive.END)
        self.assertLessEqual(cpu_revive.END, t.END)
        self.assertLessEqual(cpu_revive.PLAN + len(cpu_revive.plan_code()), cpu_revive.RELEASE)

    def test_builds_only_when_on_and_after_the_helper_image(self):
        ram = bytearray(0x8000000)
        self.assertEqual(cpu_revive.build_memory(ram, {})['blocks'], [])
        self.assertEqual(cpu_revive.build_memory(ram, {'revive_enabled': True})['blocks'], [])
        self.assertFalse(cpu_revive.enabled({'cpu_revive_teammates': True}))   # revival itself is off
        self.assertTrue(cpu_revive.enabled({'cpu_revive_teammates': True, 'revive_enabled': True}))

    def test_multiview_keeps_the_helper_revival_tick(self):
        # 2-4 players (four_player_mode) swap the revival TICK for its quad variant: the version-8 image too
        import four_player_mode as four
        import teammate_revive as revive
        ram = bytearray(0x8000000)
        struct.pack_into('<2I', ram, revive.CONTROL, revive.MAGIC, 0)
        struct.pack_into('<I', ram, revive.CONTROL+24, revive.HELPERS_VERSION)
        found = {at: (old, new) for at, old, new in four.variants(ram)}
        self.assertEqual(found[revive.TICK], (revive.tick(helpers=True), revive.tick(quad_support=True, helpers=True)))

    def test_revival_targeting_admits_only_the_assigned_cpu(self):
        import revive_targeting as t
        plain, helpers = t.eligible_code(), t.eligible_code(helpers=True)
        self.assertNotEqual(plain, helpers)
        import ffa_targeting as f
        self.assertNotEqual(f.apply_code('teams'), f.apply_code('teams', True))
        ram = bytearray(0x8000000)
        for p, d in f.program('teams', True):
            ram[p:p+len(d)] = d
        self.assertTrue(f.installed_helpers(ram, 'teams'))
        for p, d in f.program('teams'):
            ram[p:p+len(d)] = d
        self.assertFalse(f.installed_helpers(ram, 'teams'))


class TowerTests(unittest.TestCase):
    def setUp(self):
        # A roster of every id (BT4 reads its names from the chosen disc, which tests do not have).
        import gauntlet_data as data
        roster = [dict(id=k, name=f'Fighter {k}', costumes=4) for k in range(256)]
        patcher = patch.object(data, 'default_roster', return_value=roster)
        patcher.start(); self.addCleanup(patcher.stop)
        import gauntlet_mode
        names = patch.object(gauntlet_mode, 'fighter_name', side_effect=lambda c: f'Fighter {c}')
        names.start(); self.addCleanup(names.stop)

    def test_presets_rise_to_a_boss_and_are_always_offered(self):
        import gauntlet_data as data
        library = data.load(path='does-not-exist.json')
        towers = [g for g in library['gauntlets'] if g['category'] == 'tower']
        self.assertEqual(len(towers), 2)
        for g in towers:
            self.assertEqual(g['kind'], 'tower')
            plan = data.plan(g)
            levels = [w['difficulty'] for w in plan]
            self.assertEqual(levels, sorted(levels)); self.assertEqual(levels[-1], 4)
            self.assertTrue(plan[-1]['buffed']); self.assertFalse(any(w['buffed'] for w in plan[:-1]))
            self.assertGreater(plan[-1]['enemies'][0]['extra_hp'], 0)
            self.assertTrue(plan[-1]['label'].startswith('BOSS'))
        self.assertEqual(len(next(g for g in towers if g['id'].startswith('tower_short'))['waves']), 3)

    def test_floor_wording(self):
        import gauntlet_data as data, gauntlet_mode as mode, gauntlet_runtime as runtime, localization
        library = data.load(path='does-not-exist.json')
        g = next(g for g in library['gauntlets'] if g['id'].startswith('tower_short'))
        run = dict(waves=mode.wave_rows(g, library['potara']), kind='tower', names={})
        _, strings, pointers = runtime.tables(run)
        self.assertIn(b'FLOOR 1 / 3', strings); self.assertIn(b'TOWER CLEARED', strings)
        self.assertIn(b'REACHED FLOOR 3 / 3', strings); self.assertNotIn(b'WAVE', strings)
        _, strings, _ = runtime.tables(dict(waves=mode.wave_rows(g, library['potara']), names={}))
        self.assertIn(b'GAUNTLET CLEARED', strings)
        items = {item[3]['id']: item for item in mode.picker_items(library) if item[3]}
        self.assertIn('3 floors - Boss', items[g['id']][1])
        for text in ('FLOOR {n} / {count}', 'REACHED FLOOR {n} / {count}', 'TOWER CLEARED', '{count} floors - Boss'):
            self.assertIn(text, localization.ES)


if __name__ == '__main__':
    unittest.main()
