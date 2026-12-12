"""Plain loading screen: the same picture and gauge, no moving lights."""
import struct
import time
import unittest

import loading_protocol as protocol
import loading_style

PLAN = dict(slices=[], lights=dict(fade=dict(color=(0, 0, 0, 128), frames=24), ribbons=['r'], sparks={'regions': []},
                                   orbs=['o', 'o'], ticks=['t'], sheens=['s'], dots={'count': 3}, gauge={'g': 1}))


class LoadingStyleTests(unittest.TestCase):
    def tearDown(self):
        loading_style._cache[:] = ['animated', 0.0]

    def test_plain_keeps_the_fade_and_gauge_only(self):
        plain = loading_style.applied(PLAN, 'plain')
        self.assertEqual(set(plain['lights']), {'fade', 'gauge'})
        self.assertIs(loading_style.applied(PLAN, 'animated'), PLAN)
        self.assertEqual(loading_style.applied(dict(PLAN, lights=None), 'plain')['lights'], None)

    def test_the_real_descriptor_loses_every_moving_light(self):
        try:
            import loading_art_v4 as art
            import guest_loading_screen as guest
            layers = art.compose([dict(side=0, fighters=[dict(character_id=0)]), dict(side=1, fighters=[dict(character_id=21)])],
                                 40, 'LOADING YOUR FIGHTERS', mode='teams', humans=1)
        except (FileNotFoundError, OSError) as error:
            self.skipTest(f'loading artwork needs local files: {error}')
        flags = {}
        for style in loading_style.STYLES:
            loading_style._cache[:] = [style, time.monotonic()+600]
            descriptor = guest.descriptor_for(layers, 40)
            flags[style] = struct.unpack_from('<I', descriptor, protocol.FLAGS)[0]
        moving = protocol.FLAG_RIBBONS | protocol.FLAG_STORM | protocol.FLAG_TICKS | protocol.FLAG_SHEENS | protocol.FLAG_DOTS
        self.assertTrue(flags['animated'] & moving)
        self.assertFalse(flags['plain'] & moving)
        self.assertTrue(flags['plain'] & protocol.FLAG_GAUGE)

    def test_setting_default_is_animated(self):
        import mod_settings
        self.assertEqual(mod_settings.validate_settings({})[loading_style.KEY], 'animated')


if __name__ == '__main__':
    unittest.main()
