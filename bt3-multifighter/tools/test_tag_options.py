"""Tag attack options (tag_options.py): defaults change nothing; the emitted guest code pays, refuses, chooses the
side and refunds as the F10 design says (executed in the offline interpreter). The team chase: test_tag_chase."""
import hashlib
import struct
import unittest

import mod_settings
import localization
import tag_options as opt
import tag_chase as chase
import tag_team_rush as tag
from test_tag_team_rush_guest import machine, frame, meter, ACTORS, MODELS, PADS, LIMIT, MANAGER

# Digests of the programs the options touch, built at the defaults: recorded from the engine tree
# (trees/engine3-final, the engine phase 3 snapshot the options are integrated on). A default match must keep exactly these bytes.
# input / tick / hud / hud_off re-recorded for 2c (the held chord is retried; the refusal line is drawn with the options off).
# cpu re-recorded for the call rule (its copy of the victim check admits a victim in a hit reaction; tag-callrule).
# tick / approach / scene re-recorded for E.3 (caller action 55 admitted directly without excluding animation clip 54);
# scene also folds tag-sbc2 (nelson + sacrifice variants) and tag-fx2 (BLASTCUE, BALL rim/holds, BT4 color/effect updates),
# plus post-feedback beam stops/caps, Spirit Bomb cerulean core/Fresnel rim, Goku sacrifice hit timing, limbs, attach, and Crimson Relay.
# scene re-recorded for the plan voice lines (tag_rush_voices SAY plays the line and speaker the plan names).
# CPU rechecks lockstep admission. HUD resolves the player or spectator being followed.
GOLDEN = {
    'BT3': dict(input='46d82a440e7c3eb93e0afb612ac515cceed3b122d802f037ec4d01aca1f7b73a',
                tick='f5f1fe0dd9a9ab17a24555d95419e01b1ccb9d0874749dce8efa2debba03f231',
                cpu='eeb02cb2d320fe85c823c1d883e45b29e552cde675d740d00f0282d63529d95f',
                approach='fa29f615e979f6055de062ebdf5547a0f6e1c7c5ff359ea4204a14a6e5692200',
                scene='6a71b35b8a0fb3340aef2244632dbc99cd8e8239e944b6f51fe038bd25f3455d',
                hud='805c083c07fcccb49ea20dd8d1f641dec555b4285185fd1e9f34699b127acb44',
                hud_off='967860d684a002ffb7b07e003137818bbd2339467167ba6aa9ab2b1e8bedaf02'),
    'BT4': dict(input='46d82a440e7c3eb93e0afb612ac515cceed3b122d802f037ec4d01aca1f7b73a',
                tick='f5f1fe0dd9a9ab17a24555d95419e01b1ccb9d0874749dce8efa2debba03f231',
                cpu='eeb02cb2d320fe85c823c1d883e45b29e552cde675d740d00f0282d63529d95f',
                approach='fa29f615e979f6055de062ebdf5547a0f6e1c7c5ff359ea4204a14a6e5692200',
                scene='efe3bad4505c6b8c0bc429c045117aa39a3cdc991931a3663caa8213cc727a9a',
                hud='5fd0273bb9648e776187375f228e9ab94d8a52667f52b758b33a1d932ecccd95',
                hud_off='967860d684a002ffb7b07e003137818bbd2339467167ba6aa9ab2b1e8bedaf02'),
}
STOCK, KI_BAR = 100000, 20000
NAMES = {i: {'name': f'Fighter {i} (Form)', 'base_name': f'Fighter {i} (Form)'} for i in range(256)}


def digest(blocks):
    return hashlib.sha256(b''.join(p.to_bytes(4, 'little')+bytes(b) for p, b in blocks)).hexdigest()


def programs(settings=None):
    import tag_rush_cpu as cpu
    import tag_rush_approach as approach
    import tag_rush_scene as scene
    import tag_rush_hud as hud
    h = opt.hooks(settings)
    return dict(input=digest([(tag.INPUT, tag.input_code(h))]), tick=digest([(tag.TICK, tag.tick_code(h))]),
                cpu=digest(cpu.pieces(h)), approach=digest(approach.pieces(h)), scene=digest(scene.pieces(h)),
                hud=digest(hud.pieces(settings)), hud_off=digest(hud.pieces({**(settings or {}), 'tag_team_rush_show_meter': False})))


class DefaultTests(unittest.TestCase):
    def test_defaults_install_nothing_and_keep_the_install_hash(self):
        defaults = mod_settings.validate_settings({})
        self.assertEqual({k: defaults[k] for k in opt.KEYS}, {**opt.DEFAULTS, **chase.DEFAULTS})
        self.assertIsNone(opt.hooks(defaults))
        # 2c: with every option at its default only the call retry and the refusal line are installed.
        self.assertEqual(opt.pieces(MANAGER, 4, defaults, names=NAMES), opt.note_pieces(MANAGER, 4, defaults))
        self.assertEqual(opt.config_items(defaults), {})

    def test_default_programs_are_byte_identical_to_the_engine_tree(self):
        self.assertEqual(programs(mod_settings.validate_settings({})), GOLDEN[mod_settings.ADAPTER])

    def test_each_option_reaches_only_the_programs_it_needs(self):
        base = programs()
        # The approach is part of the scene's pieces, so the cost (START_PAY) reaches both.
        for key, value, changed in ((opt.COST_KEY, 'plus_two_stocks', {'input', 'tick', 'cpu', 'approach', 'scene', 'hud', 'hud_off'}),
                                    (opt.SECOND_KEY, True, {'input', 'tick', 'scene', 'hud', 'hud_off'}),
                                    (opt.CHASE_KEY, True, {'input', 'tick', 'hud', 'hud_off'})):
            with self.subTest(key=key):
                now = programs({key: value})
                self.assertEqual({k for k in base if base[k] != now[k]}, changed)

    def test_settings_are_on_the_tag_page_in_both_languages(self):
        page = dict(mod_settings.GROUPS)['Tag-team rush']
        fields = mod_settings.ui_fields()
        for key in opt.KEYS:
            self.assertIn(key, page)
            label = fields[key][5]
            self.assertNotEqual(localization.tr(label, {'language': 'es'}), label)
        for value in ('meter_only', 'plus_one_stock', 'plus_two_stocks', 'plus_two_ki', *chase.METER_MODES):
            self.assertNotEqual(localization.value_label(value, {'language': 'en'}),
                                localization.value_label(value, {'language': 'es'}))
        saved = mod_settings.validate_settings({opt.COST_KEY: 'plus_two_ki', opt.SECOND_KEY: True, opt.CHASE_KEY: True})
        self.assertEqual([saved[k] for k in opt.KEYS], ['plus_two_ki', True, True, 3, 'chase_cost', False])
        with self.assertRaises(ValueError): mod_settings.validate_settings({opt.COST_KEY: "free"})

    def test_the_removed_follow_up_is_dropped_from_an_old_saved_file(self):
        old = {'tag_team_rush_follow_up': True}
        saved = mod_settings.validate_settings(dict(old))
        self.assertNotIn('tag_team_rush_follow_up', saved)
        self.assertNotIn('tag_team_rush_follow_up', mod_settings.DEFAULTS)
        self.assertFalse(opt.active(saved)); self.assertFalse(opt.active(old))
        self.assertEqual(opt.config_items(old), {})
        self.assertEqual(programs(saved), GOLDEN[mod_settings.ADAPTER])

    def test_guest_texts_fit_and_are_spanish(self):
        for cost in opt.COSTS.values():
            english = opt.strings({'language': 'en'}, cost); spanish = opt.strings({'language': 'es'}, cost)
            self.assertNotEqual(english, spanish)
        self.assertIn(b'NECESITAS 2 RESERVAS', opt.strings({'language': 'es'}, opt.COSTS['plus_two_stocks']))
        self.assertIn(b'NEED 2 KI BARS', opt.strings({'language': 'en'}, opt.COSTS['plus_two_ki']))

    def test_reservation_is_free_and_inside_its_range(self):
        import native_preparation as prep
        import loading_protocol as loading
        for lo, hi in list(prep.protected_ranges())+[(p, p+loading.CAPACITY) for p in loading.BUFFERS]:
            self.assertTrue(hi <= opt.BASE or opt.END <= lo)
        blocks = opt.pieces(MANAGER, 4, {opt.COST_KEY: 'plus_one_stock', opt.SECOND_KEY: True, opt.CHASE_KEY: True},
                            names=NAMES)
        self.assertTrue(all(opt.BASE <= p < p+len(b) <= opt.END for p, b in blocks))


class InstallTests(unittest.TestCase):
    def test_install_keeps_the_options_runtime_state_out_of_its_immutable_check(self):
        import tag_rush_install as install
        parts = list(install._immutable_parts([(opt.BASE, bytes(opt.END-opt.BASE))], opt.mutable_ranges(), opt.mutable_ranges()))
        self.assertTrue(all(not (lo < p+len(b) and p < hi) for p, b in parts for lo, hi in opt.mutable_ranges()))


class RetryTests(unittest.TestCase):
    def test_held_chord_retry_survives_offer_open_then_withdrawal(self):
        c = machine(cpu=(2,))
        c.w(ACTORS[2]+2376, 213)                                    # partner busy: offer stays open
        frame(c, [0]); frame(c, [0])
        self.assertEqual(c.u(meter(0, 'inviter')), 0)
        self.assertGreater(row(c, 0, 'retry'), 0)
        c.w(ACTORS[1]+2376, 216); frame(c, [0])                     # victim goes busy: offer withdrawn while chord held
        self.assertEqual(c.u(meter(0, 'inviter')), 0xFFFFFFFF)
        self.assertGreater(row(c, 0, 'retry'), 0)
        c.r[4] = 0; c.r[31] = 0xFEED0000; c.run(opt.RETRY_STEP)
        self.assertEqual(c.r[2], 1, 'RETRY_STEP re-issues while chord stays held')
        c.w(ACTORS[1]+2376, 11); c.w(ACTORS[2]+2376, 11)
        frame(c, [0]); frame(c, [0])
        self.assertEqual(c.calls, [(0, 2, 1)])
        frame(c, [0])
        self.assertEqual(row(c, 0, 'retry'), 0, 'dash/scene clears retry')

    def test_retry_expiry_and_release_with_open_offer_do_not_flash_refusal(self):
        c = machine(cpu=(2,))
        c.w(ACTORS[2]+2376, 213)
        frame(c, [0])
        self.assertEqual(c.u(meter(0, 'inviter')), 0)
        c.w(opt.ROWS+opt.R['why'], opt.K_BUSY)
        c.w(tag.CONTROL+tag.C['clock'], row(c, 0, 'retry'))         # clock == R['retry']: window expired while open
        c.r[4] = 0; c.r[31] = 0xFEED0000; c.run(opt.RETRY_STEP)
        self.assertEqual((c.r[2], row(c, 0, 'retry'), row(c, 0, 'msg_ticks')), (0, 0, 0))
        c = machine(cpu=(2,))
        c.w(ACTORS[2]+2376, 213)
        frame(c, [0])
        c.w(opt.ROWS+opt.R['why'], opt.K_BUSY)
        frame(c)                                                    # chord released while offer is open -> RETRY_END
        self.assertEqual((row(c, 0, 'retry'), row(c, 0, 'msg_ticks')), (0, 0))
        c = machine(cpu=(2,))
        c.w(ACTORS[1]+2376, 216)
        frame(c, [0])
        c.w(opt.ROWS+opt.R['why'], opt.K_BUSY)
        c.w(tag.CONTROL+tag.C['clock'], row(c, 0, 'retry'))         # expired with no open offer -> RETRY_END flashes
        c.r[4] = 0; c.r[31] = 0xFEED0000; c.run(opt.RETRY_STEP)
        self.assertEqual((c.r[2], row(c, 0, 'retry'), row(c, 0, 'msg_kind')), (0, 0, opt.K_BUSY))
        self.assertGreater(row(c, 0, 'msg_ticks'), 0)


def option_machine(settings, count=4, cpu=(2,), chars=(3, 114, 34, 114), stocks=None, ki=None):
    c = machine(count=count, cpu=cpu)
    plain = c.extra_instruction

    def extra(ins, pc):                        # EE sqrt.s reads ft (the interpreter has no sqrt)
        if ins >> 26 == 17 and (ins >> 21) & 31 == 16 and ins & 63 == 4:
            c.set_number((ins >> 6) & 31, max(0.0, c.number((ins >> 16) & 31))**0.5); return None
        return plain(ins, pc)
    c.extra_instruction = extra
    h = opt.hooks(settings)
    c.write(tag.INPUT, tag.input_code(h)); c.write(tag.TICK, tag.tick_code(h))
    for p, b in opt.pieces(MANAGER, count, settings, names=NAMES, fx_ready=False): c.write(p, b)
    stocks = stocks or [5*STOCK]*count; ki = ki or [100000]*count
    for i in range(count):
        c.w(MODELS[i]+12, chars[i]); c.w(ACTORS[i]+0x9E4+0x14, stocks[i]); c.w(ACTORS[i]+0x9E4+0x18, 7*STOCK)
        c.w(ACTORS[i]+0x9E4+0x0C, ki[i]); c.w(ACTORS[i]+0x9E4+0x10, 100000)
    c.requests = []; c.damage = []
    c.callbacks[chase.REQUEST] = lambda m: m.requests.append((ACTORS.index(m.r[4]), m.r[5]))
    for native in (chase.FACING, chase.SECTOR, chase.SET_ROOT, chase.ROOT_SYNC, chase.MODEL_SPHERES, *chase.MODEL_REFRESH):
        c.callbacks[native] = lambda m: None
    return c


def row(c, index, field):
    return c.u(opt.ROWS+index*opt.ROW_STRIDE+opt.R[field])


class CostTests(unittest.TestCase):
    def test_caller_who_cannot_pay_is_refused_with_its_own_red_line(self):
        c = option_machine({opt.COST_KEY: 'plus_two_stocks'}, stocks=[STOCK, 0, 5*STOCK, 0])
        frame(c, [0]); frame(c); frame(c)
        self.assertEqual(c.calls, [])
        self.assertEqual(c.u(meter(0, 'inviter')), 0xFFFFFFFF)
        self.assertEqual((row(c, 0, 'msg_kind'), row(c, 0, 'msg_ticks') > 0), (1, True))

    def test_ready_teammate_who_cannot_pay_names_it(self):
        c = option_machine({opt.COST_KEY: 'plus_two_ki'}, ki=[100000, 0, 20000, 0])
        frame(c, [0]); frame(c)
        self.assertEqual(c.calls, [])
        self.assertEqual((row(c, 0, 'msg_kind'), row(c, 0, 'msg_char')), (2, 34))

    def test_teammate_without_a_full_meter_leaves_the_offer_waiting_as_today(self):
        c = option_machine({opt.COST_KEY: 'plus_two_stocks'}, stocks=[5*STOCK, 0, 0, 0])
        c.w(meter(2), 0)
        frame(c, [0])
        self.assertEqual(c.u(meter(0, 'inviter')), 0)
        self.assertEqual(row(c, 0, 'msg_ticks'), 0)

    def test_both_can_pay_the_attack_starts_and_contact_pays_what_each_has(self):
        c = option_machine({opt.COST_KEY: 'plus_two_stocks'}, stocks=[5*STOCK, 0, 3*STOCK, 0])
        frame(c, [0]); frame(c)
        self.assertEqual(c.calls, [(0, 2, 1)])
        # Contact: START admits, both pay (the partner spent a stock meanwhile: it pays what it has).
        c.w(ACTORS[2]+0x9E4+0x14, STOCK)
        c.callbacks[tag.START] = lambda m: m.r.__setitem__(2, 1)
        c.r[4], c.r[5], c.r[6] = 0, 2, 1; c.r[31] = 0xFEED0000; c.run(opt.START_PAY)
        self.assertEqual(c.r[2], 1)
        self.assertEqual((c.u(ACTORS[0]+0x9E4+0x14), c.u(ACTORS[2]+0x9E4+0x14)), (3*STOCK, 0))
        # A cancelled scene refunds both (the director refunds the meters the same way).
        c.w(tag.CONTROL+tag.C['cancelled'], c.u(tag.CONTROL+tag.C['cancelled'])+1)
        c.w(tag.CONTROL+tag.C['active'], 0); frame(c)
        self.assertEqual((c.u(ACTORS[0]+0x9E4+0x14), c.u(ACTORS[2]+0x9E4+0x14)), (5*STOCK, STOCK))
        self.assertEqual(c.u(opt.CONTROL+opt.C['refunds']), 1)

    def test_a_refused_start_pays_nothing(self):
        c = option_machine({opt.COST_KEY: 'plus_one_stock'})
        c.callbacks[tag.START] = lambda m: m.r.__setitem__(2, 0)
        c.r[4], c.r[5], c.r[6] = 0, 2, 1; c.r[31] = 0xFEED0000; c.run(opt.START_PAY)
        self.assertEqual((c.r[2], c.u(ACTORS[0]+0x9E4+0x14)), (0, 5*STOCK))

    def test_cpu_ready_check_needs_the_cost(self):
        import tag_rush_cpu as cpu
        c = option_machine({opt.COST_KEY: 'plus_one_stock'}, stocks=[0, 0, 0, 0])
        c.callbacks[cpu.ELIGIBLE] = lambda m: (m.r.__setitem__(2, ACTORS[m.r[4]]), m.r.__setitem__(3, 1))
        for stocks, expected in ((0, 0), (STOCK, ACTORS[2])):
            c.w(ACTORS[2]+0x9E4+0x14, stocks)
            c.r[4] = 2; c.r[31] = 0xFEED0000; c.run(opt.CPU_ELIGIBLE)
            self.assertEqual(c.r[2], expected)


def chord(c, index, buttons):
    for off in tag.PRESS_WORDS: c.w(PADS[index]+off, buttons)


class SecondInputTests(unittest.TestCase):
    def test_right_calls_with_a_full_meter_and_records_the_side(self):
        c = option_machine({opt.SECOND_KEY: True})
        frame(c, extra={0: tag.CHORD_BUTTONS | 0x20})
        self.assertEqual(c.u(meter(0, 'inviter')), 0)
        self.assertEqual(row(c, 0, 'offer_side'), 1)
        self.assertEqual(c.u(PADS[0]+328) & (0x1000 | 0x20), 0, 'Triangle and Right are consumed')
        frame(c, extra={0: tag.CHORD_BUTTONS})
        frame(c)
        self.assertEqual(c.calls, [(0, 2, 1)])

    def test_right_falls_through_to_the_native_super_without_a_full_meter(self):
        c = option_machine({opt.SECOND_KEY: True})
        c.w(meter(0), 0)
        frame(c, extra={0: tag.CHORD_BUTTONS | 0x20})
        self.assertEqual(c.u(PADS[0]+328), tag.CHORD_BUTTONS | 0x20, 'nothing consumed')
        self.assertEqual(c.u(meter(0, 'inviter')), 0xFFFFFFFF)

    def test_left_keeps_todays_chord_and_side(self):
        c = option_machine({opt.SECOND_KEY: True})
        frame(c, [0])
        self.assertEqual((c.u(meter(0, 'inviter')), row(c, 0, 'offer_side')), (0, 0))

    def select(self, c, dasher_char, partner_char, side, generic=0):
        c.w(opt.ROWS+0*opt.ROW_STRIDE+opt.R['offer_side'], side)
        c.r[16] = 0; c.r[20] = generic; c.r[4], c.r[5] = dasher_char, partner_char; c.r[31] = 0xFEED0000
        c.run(opt.SELECT); return c.r[2]

    @unittest.skipUnless(mod_settings.ADAPTER == 'BT3', 'BT3 pair plans')
    def test_select_left_signature_right_second_attack_or_generic(self):
        import tag_rush_choreography as ch
        import tag_plans
        c = option_machine({opt.SECOND_KEY: True})
        v = ch.VARIANTS.index
        active = tag_plans.active()
        if 'final_kamehameha' in active and 'team_spirit_bomb' in active:
            self.assertEqual(self.select(c, 3, 34, 0) & 0xFF, v('final_kamehameha'))
            self.assertEqual(self.select(c, 3, 34, 1) & 0xFF, v('team_spirit_bomb'))
            self.assertEqual(self.select(c, 3, 22, 0), 0, 'Left: no pair, today\'s rules')
            self.assertEqual(self.select(c, 22, 3, 1) & 0xFF, v('team_spirit_bomb_partner_lead'))
            # Goku (Mid) 1 + Vegeta 34: no Team Spirit Bomb; Right gives the generic attack, Left today's rules
            self.assertEqual(self.select(c, 1, 34, 1, generic=0), 0x10000, 'Right: the generic attack')
            self.assertEqual(self.select(c, 34, 1, 1, generic=0), 0x10000, 'Right: the generic attack')
            self.assertEqual(self.select(c, 1, 34, 0), 0, 'Left: no pair, today\'s rules')
        if 'final_kamehameha' in active and 'ssj3_ssj2_assault' in active:      # the newly approved pair 6 + 36
            self.assertEqual(self.select(c, 6, 36, 0) & 0xFF, v('final_kamehameha'))
            self.assertIn(self.select(c, 6, 36, 1) & 0xFF, (v('ssj3_ssj2_assault'), v('ssj3_ssj2_assault_goku_lead')))
            self.assertIn(self.select(c, 36, 6, 1) & 0xFF, (v('ssj3_ssj2_assault'), v('ssj3_ssj2_assault_goku_lead')))
        if 'gohan_krillin' in active:
            self.assertEqual(self.select(c, 13, 25, 0) & 0xFF, v('gohan_krillin'))
            self.assertEqual(self.select(c, 13, 25, 1, generic=1), 0x10001, 'Right: the generic attack')
        if 'ssg_relay' in active:
            self.assertEqual(self.select(c, 59, 68, 0) & 0xFF, v('ssg_relay'))
            self.assertEqual(self.select(c, 68, 59, 0) & 0xFF, v('ssg_relay'))

    def test_right_plans_are_table_driven(self):
        rows = opt.pair_rows()
        import tag_rush_choreography as ch
        for d, p, variant, flags in rows:
            name = ch.VARIANTS[variant]
            right = any(name.startswith(x) for x in opt.RIGHT_PLANS)
            self.assertEqual(bool(flags & opt.RIGHT_SIDE), right, name)
        self.assertIn('ssj3_ssj2_assault', opt.RIGHT_PLANS)


if __name__ == '__main__':
    unittest.main()
