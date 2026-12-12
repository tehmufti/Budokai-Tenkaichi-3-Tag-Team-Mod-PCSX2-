"""Stage 3 part 3: tag attack damage settings. The damage scaling ('same': every enemy takes the set amount, the
no-defense bit; 'toughness': the game's own multiplier) and one amount per attack (0 = the general amount) reach the
director's damage words (tag_rush_damage.BUDGETS), and the emitted scheduler pays exactly that amount."""
import unittest

import mod_settings
import localization
import tag_rush_damage as damage
import tag_rush_choreography as choreography
import tag_rush_safety as safety
import tag_rush_scene as scene
import tag_team_rush as tag
from test_tag_rush_scene import fixture, start
from test_tag_rush_camera import run
from test_tag_rush_damage import pack_fixture, at


def words(settings):
    data = damage.budget_data(mod_settings.validate_settings(settings))
    import struct
    return struct.unpack(f'<{len(data)//4}I', data)


def paid(settings, variant=0, hp=30000):
    """Total native damage of variant `variant` through RESET / TICK / FINAL with these settings' words installed."""
    c = fixture(ki=((True, True), (False, False), (True, False), (False, True))[variant])
    pack = pack_fixture(); c.write(damage.TABLE, damage.table_data(pack))
    c.write(damage.BUDGETS, damage.budget_data(mod_settings.validate_settings(settings)))
    if 'tag_team_rush_damage' in settings: c.w(tag.CONTROL+tag.C['damage'], settings['tag_team_rush_damage'])   # the general amount
    c.write(safety.DAMAGE, safety.damage_code()); c.callbacks.pop(safety.DAMAGE)
    c.native_damage = []

    def native(m):
        actor, amount, flags = m.r[4:7]; row = actor+0x9E4+164*m.u(actor+0x994)
        before = m.u(row); after = max(1 if flags & 0x400 else 0, before-amount)
        m.w(row, after); m.r[2] = before-after; m.native_damage.append((amount, flags))
    c.callbacks[scene.A(0x1CE630)] = native
    victim = c.actors[1]; c.w(victim+0x994, 0); c.w(victim+0x9E4, hp)
    start(c)
    for phase, frame, _ in damage.schedules(pack)[damage.VARIANTS[variant]]: at(c, phase, frame)
    run(c, damage.FINAL)
    return sum(a for a, _ in c.native_damage), {f for _, f in c.native_damage}


class SettingsTests(unittest.TestCase):
    def test_page_keys_defaults_and_both_languages(self):
        keys = dict(mod_settings.GROUPS)['Tag attack damage']
        self.assertEqual(keys, mod_settings.TAG_DAMAGE_KEYS)
        self.assertEqual(mod_settings.DEFAULTS[mod_settings.TAG_DAMAGE_SCALING_KEY], 'same')
        self.assertTrue(all(mod_settings.DEFAULTS[k] == 0 for k in mod_settings.TAG_ATTACK_DAMAGE_KEYS))
        self.assertEqual('tag_team_rush_damage_blue_galick' in keys, mod_settings.ADAPTER == 'BT4')
        self.assertEqual('tag_team_rush_damage_crimson_relay' in keys, mod_settings.ADAPTER == 'BT4')
        fields = mod_settings.ui_fields()
        for key in (mod_settings.TAG_DAMAGE_SCALING_KEY, *mod_settings.TAG_ATTACK_DAMAGE_KEYS):
            label = fields[key][5]
            es_label = localization.tr(label, {'language': 'es'})
            self.assertNotEqual(es_label, label, key)
            if key in mod_settings.TAG_ATTACK_DAMAGE_KEYS:
                self.assertIn('0 = general amount', label, key)
                self.assertIn('0 = cantidad general', es_label, key)
        self.assertNotEqual(localization.tr('Tag attack damage', {'language': 'es'}), 'Tag attack damage')
        self.assertNotEqual(mod_settings.help_note('Tag attack damage', {'language': 'en'}),
                            mod_settings.help_note('Tag attack damage', {'language': 'es'}))
        for value in ('same', 'toughness'):
            self.assertNotEqual(localization.value_label(value, {'language': 'en'}),
                                localization.value_label(value, {'language': 'es'}))

    def test_values_validate_like_the_general_amount(self):
        key = 'tag_team_rush_damage_special_beam_cannon'
        self.assertEqual(mod_settings.validate_settings({key: 20000})[key], 20000)
        for bad in (-500, 100500, 1.5, 'x'):
            with self.assertRaises(ValueError): mod_settings.validate_settings({key: bad})
        with self.assertRaises(ValueError): mod_settings.validate_settings({mod_settings.TAG_DAMAGE_SCALING_KEY: 'half'})

    def test_every_variant_of_this_disc_has_its_attack_setting(self):
        attacks = {k[len('tag_team_rush_damage_'):] for k in mod_settings.TAG_ATTACK_DAMAGE_KEYS}
        for name in choreography.VARIANTS:
            with self.subTest(variant=name):
                self.assertIn(damage.VARIANT_ATTACKS[name], attacks | {'father_son_galick'})


class BudgetTests(unittest.TestCase):
    def test_damage_words(self):
        w = words({})
        self.assertEqual(w[0], damage.HIT_FLAGS | damage.NO_DEFENSE)
        self.assertEqual(w[1], damage.FINAL_FLAGS | damage.NO_DEFENSE)
        self.assertEqual(w[2:], (0,)*len(damage.VARIANTS))
        w = words({'tag_team_rush_damage_scaling': 'toughness', 'tag_team_rush_damage_special_beam_cannon': 20000})
        self.assertEqual((w[0] & damage.NO_DEFENSE, w[1] & damage.NO_DEFENSE), (0, 0))
        for name, value in zip(damage.VARIANTS, w[2:]):
            self.assertEqual(value, 20000 if damage.VARIANT_ATTACKS[name] == 'special_beam_cannon' else 0, name)

    def test_general_amount_and_one_override(self):
        total, flags = paid({'tag_team_rush_damage': 12000})
        self.assertEqual(total, 12000)
        self.assertTrue(all(f & damage.NO_DEFENSE for f in flags), 'the same for everyone')
        total, _ = paid({'tag_team_rush_damage': 12000, 'tag_team_rush_damage_double_finish': 20000})
        self.assertEqual(total, 20000)
        total, _ = paid({'tag_team_rush_damage': 12000, 'tag_team_rush_damage_special_beam_cannon': 20000})
        self.assertEqual(total, 12000, 'another attack keeps the general amount')
        total, _ = paid({'tag_team_rush_damage_launch_and_blast': 9000}, variant=3)
        self.assertEqual(total, 9000, 'both dash orders of an attack share its amount')

    def test_scaling_on_toughness_drops_the_no_defense_bit(self):
        total, flags = paid({'tag_team_rush_damage_scaling': 'toughness'})
        self.assertEqual(total, 15000)
        self.assertFalse(any(f & damage.NO_DEFENSE for f in flags))


# The scheduler fixture is the old-variant one (plans off), as in test_tag_rush_damage.
import os as _plans_os
from unittest import mock as _plans_mock
_PLANS_OFF = _plans_mock.patch.dict(_plans_os.environ, {'TAGTEAM_TAG_PLANS': 'none'})


def setUpModule():
    _PLANS_OFF.start()


def tearDownModule():
    _PLANS_OFF.stop()


if __name__ == '__main__':
    unittest.main()
