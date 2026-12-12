"""Execute the emitted fx verbs offline: ABI, register preservation, native calls, refusals, the aura detour, stop_all,
the dash shell and the flown ki blast."""
import re
import struct
import unittest
from pathlib import Path
from native_map import A
import tag_fx_verbs as fx
import extra_voice
from test_tag_rush_scene import SceneCpu

MANAGER = 0x1900000
ACTOR, MODEL = 0x2200000, 0x2300000
AURA_POOL, IMPACT, IMPACT_LIST, SHOTFX, REQS, DUST, RING = (0x3400000, 0x3410000, 0x3420000, 0x3430000, 0x3430100,
                                                             0x3440000, 0x3450000)
POINT = 0x3460000
GLOW, CHARFX, RECORDS = 0x3480000, 0x3490000, 0x34A0000
COUNT = 4


class FxCpu(SceneCpu):
    instruction_budget = 200000

    def extra_instruction(self, ins, pc):
        if ins >> 26 == 33:                  # LH (the blast verb copies a 16-bit field of the fighter)
            address = (self.r[(ins >> 21) & 31]+((ins & 0xFFFF) ^ 0x8000)-0x8000) & 0xFFFFFFFF
            value = int.from_bytes(self.read(address, 2), 'little')
            self.r[(ins >> 16) & 31] = value | (0xFFFF0000 if value & 0x8000 else 0); return
        return super().extra_instruction(ins, pc)


def machine():
    c = FxCpu({'segments': [dict(address=p, data_hex=b.hex()) for p, b in fx.pieces()]})
    c.w(c.r[28]-22364, MANAGER); c.w(MANAGER, 2)
    c.write(fx.core.MODE, struct.pack('<4I', 1, COUNT, MANAGER, COUNT))
    c.actors, c.models = [], []
    for index in range(COUNT):
        actor, model = ACTOR+index*0x2000, MODEL+index*0x2000
        c.actors.append(actor); c.models.append(model)
        c.w(fx.core.POINTERS+4*index, actor); c.w(actor, index); c.w(actor+12, index+1)
        c.w(fx.core.MODELS+4*(index+1), model); c.w(model+16, index+1); c.w(model+4, 1); c.w(model+8, 1)
        c.w(model+12, 40+index)
        c.write(actor+0xC0, struct.pack('<4f', 10.0*index, 5.0, -3.0, 1.0))
    for off, value in ((fx.GP_AURA, AURA_POOL), (fx.GP_IMPACT, IMPACT), (fx.GP_IMPACT_LIST, IMPACT_LIST),
                       (fx.GP_SHOTFX, SHOTFX), (fx.GP_DUST, DUST), (fx.GP_SCREEN_RING, RING)):
        c.w(c.r[28]+off, value)
    for k in range(8): c.w(IMPACT+fx.BLAST_SET+800*k, 0x3470000+0x100*k)
    c.w(SHOTFX, REQS)
    c.w(extra_voice.CONTROL, extra_voice.MAGIC); c.w(extra_voice.CONTROL+4, MANAGER); c.w(extra_voice.CONTROL+8, COUNT)
    c.w(extra_voice.PLAY_ENTRY, (2 << 26) | (extra_voice.PLAY >> 2)); c.w(extra_voice.PLAY_ENTRY+4, 0)
    c.calls, c.flags, c.busy = [], {}, False
    c.shotfx_free = True

    def clobber(m):
        for r in (*range(3, 16), 24, 25): m.r[r] = 0xBAD00000+r
        for f in range(20): m.set_number(f, -777.0)

    def log(name, *values):
        c.calls.append((name, *values))

    def returning(fn):
        def run(m):
            value = fn(m); clobber(m); m.r[2] = value & 0xFFFFFFFF
        return run
    c.callbacks[fx.AURA_COMMAND] = returning(lambda m: log('aura', m.r[4], m.r[5]) or 1)
    c.callbacks[fx.AURA_LEVEL] = returning(lambda m: log('level', m.r[4], round(m.number(12), 4)) or 0)
    c.callbacks[fx.SHOTFX_START] = returning(lambda m: log('lines', m.r[4], m.r[5]) or int(c.shotfx_free))

    def set_held(m):
        log('hide', m.r[0]+m.r[4], m.r[5]); c.flags[(m.r[4], m.r[5])] = True; return 0

    def clear(m):
        log('show', m.r[4], m.r[5]); c.flags.pop((m.r[4], m.r[5]), None); return 0
    c.callbacks[fx.SET_HELD] = returning(set_held)
    c.callbacks[fx.CLEAR_FLAG] = returning(clear)
    c.callbacks[fx.TEST_FLAG] = returning(lambda m: 7 if c.flags.get((m.r[4], m.r[5])) else 0)

    def blast(m):
        arg = m.r[4]
        log('blast', struct.unpack('<4f', m.read(arg, 16)), struct.unpack('<4f', m.read(arg+16, 16)),
            *struct.unpack('<4i', m.read(arg+32, 16)), round(m.number(12), 4), round(m.number(13), 4))
        return 1
    c.callbacks[fx.SPAWN_BLAST] = returning(blast)
    c.callbacks[fx.SCREEN_RING] = returning(lambda m: log('ring', m.r[4], struct.unpack('<3f', m.read(m.r[5], 12)),
                                                         *(round(m.number(f), 4) for f in range(12, 17))) or 1)
    c.callbacks[fx.DUST_LAND] = returning(lambda m: log('dust', m.r[4], struct.unpack('<3f', m.read(m.r[5], 12)),
                                                       struct.unpack('<3f', m.read(m.r[6], 12)),
                                                       round(m.number(12), 4), round(m.number(13), 4)) or 0)
    c.callbacks[fx.DUST_BURST] = returning(lambda m: log('dustburst', m.r[4], round(m.number(12), 4),
                                                         round(m.number(13), 4)) or 0)

    def node(m):
        log('node', m.r[4], m.r[5]); m.write(m.r[6], struct.pack('<4f', 1.0, -50.0, 2.0, 0.0)); return 0
    c.callbacks[fx.NODE_POS] = returning(node)
    c.callbacks[fx.audio_queue.ENQUEUE] = returning(
        lambda m: log('sound', struct.unpack('<3f', m.read(m.r[4], 12)), m.r[5], m.r[6],
                      round(m.number(12), 1), round(m.number(13), 1)) or 1)
    c.callbacks[fx.VOICE] = returning(lambda m: log('voice', m.r[4], m.r[5], m.r[6], m.r[7], m.r[8]) or 0)
    c.callbacks[fx.VOICE_IDLE] = returning(lambda m: int(not c.busy))
    c.callbacks[fx.SUBSTATE] = returning(lambda m: log('mouth', m.r[4], m.r[5], m.r[6]) or 0)
    # the glow module (dash shell) with a row per fighter, the per-character effect lists, a tap ki blast record
    c.w(c.r[28]+fx.GP_GLOW, GLOW); c.w(GLOW, COUNT); c.w(c.r[28]+fx.GP_CHARFX, CHARFX)
    c.callbacks[fx.GLOW_REQUEST] = returning(lambda m: log('glow', m.r[4], m.r[5]) or 0)
    c.callbacks[fx.COLOR_MODE] = returning(lambda m: log('mode', m.r[4], m.r[5], m.r[6]) or 0)
    c.lists = True
    c.callbacks[fx.CHAR_LIST] = returning(lambda m: log('list', m.r[4], m.r[5]) or (0x34B0000 if c.lists else 0))

    def fire(m):
        raw = m.read(m.r[4], 0x50)
        log('fire', tuple(round(v, 4) for v in struct.unpack_from('<4f', raw, 0)), struct.unpack_from('<4H', raw, 0x10),
            raw[0x1A], raw[0x1B], struct.unpack_from('<H', raw, 0x1C)[0], round(struct.unpack_from('<f', raw, 0x20)[0], 4),
            struct.unpack_from('<2I', raw, 0x28), struct.unpack_from('<I', raw, 0x34)[0], m.r[4] % 8)
        return 1
    if fx.BLAST_FIRE is not None: c.callbacks[fx.BLAST_FIRE] = returning(fire)
    return c


def call(c, verb, a0=0, a1=0, a2=0, a3=0):
    """Run one verb with sentinel registers; returns (v0, registers that changed other than v0, fprs changed)."""
    sentinel = [0]+[0x51000000+r for r in range(1, 32)]
    sentinel[28], sentinel[29], sentinel[31] = c.r[28], 0x1F00000, 0xFEED0000
    c.r = list(sentinel); c.r[4], c.r[5], c.r[6], c.r[7] = a0, a1, a2, a3
    before = list(c.r)
    fprs = [0x40000000+f for f in range(32)]; c.f = list(fprs)
    c.calls = []
    stop = c.run(fx.VERBS[verb] if verb in fx.VERBS else verb)
    assert stop == 0xFEED0000
    changed = [r for r in range(1, 32) if r != 2 and (c.r[r] & 0xFFFFFFFF) != (before[r] & 0xFFFFFFFF)]
    fchanged = [f for f in range(32) if c.f[f] != fprs[f]]
    return c.r[2], changed, fchanged


def fbits(value):
    return struct.unpack('<I', struct.pack('<f', value))[0]


class AbiTests(unittest.TestCase):
    def test_every_verb_preserves_all_registers_and_returns(self):
        for verb in fx.VERBS:
            c = machine()
            v0, changed, fchanged = call(c, verb, c.actors[1])
            self.assertIn(v0, (0, 1), verb)
            self.assertEqual(changed, [], verb)
            self.assertEqual(fchanged, [], verb)

    def test_layout_stays_inside_the_fx_reservation(self):
        spans = sorted((p, p+len(b)) for p, b in fx.pieces())
        self.assertGreaterEqual(spans[0][0], 0x06E00000)
        self.assertLessEqual(spans[-1][1], 0x06E20000)
        self.assertEqual(set(fx.VERBS), {'aura_on', 'aura_off', 'vanish_out', 'vanish_in', 'burst', 'crash',
                                         'voice_shout', 'stop_all', 'trail', 'blast', 'dash_on', 'dash_off'})

    def test_no_other_module_names_an_address_in_the_fx_range(self):
        """0x06E00000..0x06E20000: only this module, and netplay_state_hash's developer probe (never installed by a
        launch path, online-only) whose 0x06E00000..0x06E60000 window predates it."""
        literal = re.compile(r'0x0?6[eE][01][0-9A-Fa-f]{4}\b')
        found = {}
        for path in sorted(Path(__file__).resolve().parent.glob('*.py')):
            if path.name.startswith('test_') or path.name == 'tag_fx_verbs.py': continue
            for text in literal.findall(path.read_text(encoding='utf-8', errors='replace')):
                found.setdefault(path.name, set()).add(int(text, 16))
        # The pose profiles' exclusive end is this range's start.
        self.assertEqual(found.pop('tag_rush_pose_profiles.py', {0x06E00000}), {0x06E00000})
        self.assertLessEqual(set(found), {'netplay_state_hash.py', 'netplay_core.py', 'netplay_frame.py'})
        import tag_rush_pose_profiles as profiles
        self.assertLessEqual(profiles.END, fx.BASE)

    def test_hook_site_holds_the_native_prologue(self):
        from prototype import elf_reader, ROOT
        from native_map import elf_path
        native = elf_reader(elf_path(ROOT))[2]
        inst = fx.installation(native)
        self.assertEqual(inst['hooks'][0][1], native(fx.UPDATE_AURA, 8))
        self.assertEqual(struct.unpack('<2I', native(fx.UPDATE_AURA, 8)), fx.NATIVE_HOOK_WORDS)


class RefusalTests(unittest.TestCase):
    def test_foreign_or_unloaded_actors_are_refused_without_native_calls(self):
        cases = {
            'null': lambda c: 0, 'misaligned': lambda c: c.actors[1]+2,
            'unregistered': lambda c: c.w(fx.core.POINTERS+4, 0) or c.actors[1],
            'index': lambda c: c.w(c.actors[1], 9) or c.actors[1],
            'model': lambda c: c.w(c.models[1]+8, 0) or c.actors[1],
            'object': lambda c: c.w(c.models[1]+16, 7) or c.actors[1],
            'manager': lambda c: c.w(c.r[28]-22364, 0x1880000) or c.actors[1],
        }
        for verb in fx.VERBS:
            if verb == 'stop_all': continue
            for name, make in cases.items():
                c = machine(); actor = make(c)
                v0, changed, _ = call(c, verb, actor)
                self.assertEqual((v0, changed), (0, []), (verb, name))
                self.assertEqual(c.calls, [], (verb, name))

    def test_pause_refuses_new_effects_but_never_the_aura_lease(self):
        for verb in ('vanish_out', 'burst', 'crash', 'voice_shout'):
            c = machine(); c.w(fx.PAUSED, 1)
            self.assertEqual(call(c, verb, c.actors[1])[0], 0, verb)
            self.assertEqual(c.calls, [], verb)
        c = machine(); c.w(fx.PAUSED, 1)
        self.assertEqual(call(c, 'aura_on', c.actors[1])[0], 1)

    def test_aura_level_must_be_finite_and_bounded(self):
        for level in (float('nan'), float('inf'), -1.0, 2.5):
            c = machine()
            self.assertEqual(call(c, 'aura_on', c.actors[0], fbits(level))[0], 0, level)
            self.assertEqual(c.calls, [])

    def test_missing_native_pools_refuse(self):
        c = machine(); c.w(c.r[28]+fx.GP_AURA, 0)
        self.assertEqual(call(c, 'aura_on', c.actors[0])[0], 0)
        c = machine(); c.w(c.r[28]+fx.GP_DUST, 0)
        self.assertEqual(call(c, 'crash', c.actors[0])[0], 0)
        c = machine()
        for off in (fx.GP_IMPACT, fx.GP_SCREEN_RING): c.w(c.r[28]+off, 0)
        self.assertEqual(call(c, 'burst', c.actors[0])[0], 0)
        self.assertEqual(c.calls, [('node', 1, 17)])

    def test_burst_rejects_non_finite_or_far_points(self):
        for bad in ((float('nan'), 0., 0.), (2e6, 0., 0.), (0., float('inf'), 0.)):
            c = machine(); c.write(POINT, struct.pack('<4f', *bad, 1.0))
            self.assertEqual(call(c, 'burst', c.actors[2], POINT)[0], 0, bad)
            self.assertEqual(c.calls, [])


class AuraTests(unittest.TestCase):
    def test_aura_on_starts_the_native_aura_at_the_leased_level(self):
        c = machine()
        self.assertEqual(call(c, 'aura_on', c.actors[2], fbits(0.75), 1)[0], 1)
        self.assertEqual(c.calls, [('aura', 3, 0), ('level', 3, 0.75), ('aura', 3, 2)])
        self.assertEqual(c.u(fx.STATE+fx.S['leases']), 1)
        call(c, 'aura_on', c.actors[2])
        self.assertEqual(c.calls, [('aura', 3, 0), ('level', 3, 1.0)])
        self.assertEqual(c.u(fx.STATE+fx.S['leases']), 1, 'a second call reuses the row')

    def test_detour_drives_leased_fighters_and_leaves_others_native(self):
        c = machine(); call(c, 'aura_on', c.actors[1], fbits(1.25))
        v0, changed, fchanged = self.detour(c, c.actors[1])
        self.assertEqual(c.calls, [('aura', 2, 0), ('level', 2, 1.25)])
        self.assertEqual((changed, fchanged), ([], []))
        # An unleased fighter reaches the native body with the displaced prologue executed.
        self.assertEqual(self.detour(c, c.actors[0], native=True), 'native')
        self.assertEqual(c.calls, [])

    def detour(self, c, actor, native=False):
        sentinel = [0]+[0x52000000+r for r in range(1, 32)]
        sentinel[28], sentinel[29], sentinel[31] = c.r[28], 0x1F00000, 0xFEED0000
        c.r = list(sentinel); c.r[4] = actor; c.r[16] = 0x5EED0010; c.f = [0x40000000+f for f in range(32)]
        before = list(c.r); fprs = list(c.f); c.calls = []
        stop = c.run(fx.HOOK, stops=(fx.UPDATE_AURA+8,))
        if stop == fx.UPDATE_AURA+8:
            self.assertTrue(native)
            self.assertEqual(c.r[29], 0x1F00000-32)
            self.assertEqual(c.u(c.r[29]), 0x5EED0010)
            self.assertEqual(c.r[4], actor)
            return 'native'
        self.assertFalse(native)
        changed = [r for r in range(1, 32) if r not in (2, 8, 9, 10) and c.r[r] != before[r]]
        return c.r[2], changed, [f for f in range(32) if c.f[f] != fprs[f]]

    def test_off_lease_keeps_the_aura_down_and_rows_expire(self):
        c = machine()
        self.assertEqual(call(c, 'aura_off', c.actors[0])[0], 1)
        self.assertEqual(c.calls, [('aura', 1, 1)])
        self.detour(c, c.actors[0]); self.assertEqual(c.calls, [('aura', 1, 1)])
        c = machine(); call(c, 'aura_on', c.actors[0], 0, 0, 3)
        for _ in range(2): self.detour(c, c.actors[0])
        self.detour(c, c.actors[0], native=True)
        self.assertEqual(c.calls, [('aura', 1, 1)], 'expiry fades the leased aura, then the native update runs')
        self.assertEqual(c.u(fx.STATE+fx.S['leases']), 0)
        self.assertEqual(self.detour(c, c.actors[0], native=True), 'native')

    def test_kill_option_and_flare_end(self):
        c = machine(); call(c, 'aura_on', c.actors[3], 0, 1)
        call(c, 'aura_off', c.actors[3], 1)
        self.assertEqual(c.calls, [('aura', 4, 3), ('aura', 4, 7)])

    def test_detour_is_inert_for_another_battle(self):
        c = machine(); call(c, 'aura_on', c.actors[1])
        c.w(c.r[28]-22364, 0x1880000)
        self.assertEqual(self.detour(c, c.actors[1], native=True), 'native')


class FlareTests(unittest.TestCase):
    def test_peak_and_calm_bits(self):
        c = machine()
        self.assertEqual(call(c, 'aura_on', c.actors[2], 0, 3)[0], 1)
        self.assertEqual(c.calls, [('aura', 3, 0), ('level', 3, 1.0), ('aura', 3, 4)], 'the peak wins over the start')
        call(c, 'aura_on', c.actors[2], 0, 4)
        self.assertEqual(c.calls, [('aura', 3, 0), ('level', 3, 1.0), ('aura', 3, 3)], 'the calm ends the flare')
        call(c, 'aura_on', c.actors[2], 0, 4)
        self.assertEqual(c.calls, [('aura', 3, 0), ('level', 3, 1.0)], 'nothing to calm twice')


class DashTests(unittest.TestCase):
    def test_shell_on_and_off_with_the_prior_colour_mode(self):
        for prior in (0, 1):
            c = machine(); c.w(c.models[1]+fx.COLOR_BITS, 0x40*prior)
            self.assertEqual(call(c, 'dash_on', c.actors[1])[0], 1)
            self.assertEqual(c.calls, [('glow', 1, 0), ('aura', 2, 6), ('mode', c.models[1], 6, 1)])
            self.assertEqual(call(c, 'dash_on', c.actors[1])[0], 1, 'a second call reuses the row')
            self.assertEqual(call(c, 'dash_off', c.actors[1])[0], 1)
            self.assertEqual(c.calls, [('glow', 1, 1), ('aura', 2, 5), ('mode', c.models[1], 6, prior)])
            self.assertEqual(call(c, 'dash_off', c.actors[1])[0], 0, 'no shell left'); self.assertEqual(c.calls, [])

    def test_remove_at_once_and_a_missing_glow_module(self):
        c = machine(); call(c, 'dash_on', c.actors[2])
        call(c, 'dash_off', c.actors[2], 1)
        self.assertEqual(c.calls, [('glow', 2, 2), ('aura', 3, 5), ('mode', c.models[2], 6, 0)])
        c = machine(); c.w(c.r[28]+fx.GP_GLOW, 0)
        self.assertEqual(call(c, 'dash_on', c.actors[2])[0], 0); self.assertEqual(c.calls, [])
        c = machine(); c.w(GLOW, 2)          # the module has rows for fighters 0 and 1 only
        self.assertEqual(call(c, 'dash_on', c.actors[2])[0], 0); self.assertEqual(c.calls, [])

    def test_stop_all_ends_a_shell_once(self):
        c = machine(); call(c, 'dash_on', c.actors[1])
        self.assertEqual(call(c, 'stop_all')[0], 1)
        self.assertEqual(c.calls, [('glow', 1, 1), ('aura', 2, 5), ('mode', c.models[1], 6, 0)])
        call(c, 'stop_all'); self.assertEqual(c.calls, [])


@unittest.skipIf(fx.BLAST_FIRE is None, 'this disc has no mapped ki blast launcher')
class BlastTests(unittest.TestCase):
    def fixture(self, kind=1, target=(1.0, -50.0, 102.0)):
        c = machine(); c.w(c.models[1]+fx.KI_RECORDS, RECORDS)
        c.write(RECORDS, bytes((0, 0, kind, 7))); c.w(RECORDS+0x28, fbits(2.5)); c.w(RECORDS+0x2C, 0x1234)
        c.write(c.models[1]+0xA24, struct.pack('<H', 0x55)); c.write(POINT, struct.pack('<4f', *target, 1.0))
        return c

    def test_the_fighters_own_blast_flies_the_whole_way_in_the_given_ticks(self):
        c = self.fixture()                   # the hand node reports (1, -50, 2): the point lies 100 units ahead
        self.assertEqual(call(c, 'blast', c.actors[1], 31 | 11 << 8, POINT)[0], 1)
        self.assertEqual(c.calls, [('list', 2, 2), ('node', 2, 31),
                                   ('fire', (0.0, 0.0, 1.0, 1.0), (2, 2, 31, 0x55), 1, 7, 11, 10.0, (fbits(2.5), 0x1234), 1, 0)])
        c = self.fixture(kind=0)
        call(c, 'blast', c.actors[1], 45 | 3 << 8, POINT)
        self.assertEqual(c.calls[0], ('list', 2, 1)); self.assertEqual(c.calls[2][3:7], (0, 7, 3, 50.0))

    def test_refusals_fire_nothing(self):
        for kind, argument, target in ((2, 31 | 11 << 8, (1.0, -50.0, 102.0)),       # a thrown object / disc record
                                       (1, 31 | 2 << 8, (1.0, -50.0, 102.0)),        # no room for a flight
                                       (1, 59 | 11 << 8, (1.0, -50.0, 102.0)),       # not a model node
                                       (1, 31 | 11 << 8, (1.0, -50.0, 2.5)),         # closer than one unit
                                       (1, 31 | 11 << 8, (1.0, -50.0, 9000.0)),      # out of any arena
                                       (1, 31 | 11 << 8, (float('nan'), 0.0, 0.0))):
            c = self.fixture(kind, target)
            self.assertEqual(call(c, 'blast', c.actors[1], argument, POINT)[0], 0, (kind, argument, target))
            self.assertNotIn('fire', [name for name, *_ in c.calls])
        c = self.fixture(); c.lists = False                # the fighter's effect pack has no such list
        self.assertEqual(call(c, 'blast', c.actors[1], 31 | 11 << 8, POINT)[0], 0)
        self.assertEqual(c.calls, [('list', 2, 2)])


class VanishTests(unittest.TestCase):
    def test_vanish_hides_with_lines_and_sound_then_appears(self):
        c = machine()
        self.assertEqual(call(c, 'vanish_out', c.actors[1])[0], 1)
        self.assertEqual(c.calls, [('hide', c.actors[1], fx.HIDE_FLAG), ('lines', 2, 0), ('node', 2, 3),
                                   ('sound', (1.0, -50.0, 2.0), 0, 0x20, 200.0, 1500.0)])
        self.assertEqual(c.u(fx.STATE+fx.S['hidden']), 1)
        self.assertEqual(call(c, 'vanish_in', c.actors[1])[0], 1)
        self.assertEqual(c.calls, [('show', c.actors[1], fx.HIDE_FLAG), ('lines', 2, 1)])
        self.assertFalse(c.flags)
        self.assertEqual(c.u(fx.STATE+fx.S['hidden']), 0)

    def test_options_and_a_busy_line_module(self):
        c = machine(); c.shotfx_free = False
        self.assertEqual(call(c, 'vanish_out', c.actors[0], 2)[0], 1)
        self.assertEqual(c.calls, [('hide', c.actors[0], fx.HIDE_FLAG), ('lines', 1, 0)])
        self.assertEqual(call(c, 'vanish_in', c.actors[0], 3)[0], 1)
        self.assertEqual(c.calls[0][0], 'show'); self.assertEqual(c.calls[-1][0], 'sound')
        self.assertNotIn('lines', [x[0] for x in c.calls])

    def test_prior_native_hide_is_kept(self):
        c = machine(); c.flags[(c.actors[2], fx.HIDE_FLAG)] = True
        call(c, 'vanish_out', c.actors[2], 3); call(c, 'vanish_in', c.actors[2], 1)
        self.assertNotIn('show', [x[0] for x in c.calls])
        self.assertTrue(c.flags[(c.actors[2], fx.HIDE_FLAG)])

    def test_vanish_in_without_a_hide_is_refused(self):
        c = machine(); self.assertEqual(call(c, 'vanish_in', c.actors[0])[0], 0)

    def test_detour_reasserts_and_expires_the_hide(self):
        c = machine(); call(c, 'vanish_out', c.actors[1], 3, 0, 2)
        AuraTests.detour(self, c, c.actors[1], native=True)
        self.assertEqual(c.calls, [('hide', c.actors[1], fx.HIDE_FLAG)])
        AuraTests.detour(self, c, c.actors[1], native=True)
        self.assertEqual(c.calls, [('show', c.actors[1], fx.HIDE_FLAG)])
        self.assertEqual(c.u(fx.STATE+fx.S['hidden']), 0)


class BurstTests(unittest.TestCase):
    def test_default_burst_at_a_world_point(self):
        c = machine(); c.write(POINT, struct.pack('<4f', 100.0, -40.0, 7.0, 0.0))
        self.assertEqual(call(c, 'burst', c.actors[2], POINT)[0], 1)
        pos = (100.0, -40.0, 7.0, 1.0); up = (0.0, -1.0, 0.0, 0.0)
        self.assertEqual(c.calls, [
            ('blast', pos, up, 2, 3, 0, 0, 1.6, 0.0),
            ('blast', pos, up, 1, 3, 0, 0, 1.2, 0.5),
            ('ring', 0, (100.0, -40.0, 7.0), 0.8, 16.0, 80.0, 12.8, 0.4)])

    def test_all_options_from_the_owner_torso(self):
        c = machine()
        self.assertEqual(call(c, 'burst', c.actors[1], 0, fbits(2.0), 31)[0], 1)
        names = [x[0] for x in c.calls]
        self.assertEqual(names, ['node', 'blast', 'blast', 'ring', 'dust', 'sound'])
        self.assertEqual(c.calls[0], ('node', 2, 17))
        self.assertEqual(c.calls[1][3], 0, 'explicit flags without an id use set 0')
        self.assertEqual(c.calls[4], ('dust', 2, (10.0, 5.0, -3.0), (0.0, -1.0, 0.0), 1.0, 2.0))
        self.assertEqual(c.calls[5], ('sound', (1.0, -50.0, 2.0), 0, 71, 200.0, 1500.0))

    def test_review_knob_selects_another_blast_set(self):
        c = machine(); c.write(POINT, struct.pack('<4f', 0.0, 0.0, 0.0, 0.0))
        self.assertEqual(call(c, 'burst', c.actors[0], POINT, 0, (11 << 8) | fx.ENERGY)[0], 1)
        self.assertEqual([x[3] for x in c.calls], [11])
        c = machine(); c.w(IMPACT+fx.BLAST_SET+800*7, 0)
        self.assertEqual(call(c, 'burst', c.actors[0], POINT, 0, (11 << 8) | fx.ENERGY)[0], 0)
        c = machine()
        self.assertEqual(call(c, 'burst', c.actors[0], POINT, 0, (13 << 8) | fx.ENERGY)[0], 0)
        self.assertEqual(c.calls, [])

    def test_burst_scale_bounds(self):
        for scale in (-1.0, 9.0, float('nan')):
            c = machine(); self.assertEqual(call(c, 'burst', c.actors[1], 0, fbits(scale))[0], 0, scale)


class CrashTests(unittest.TestCase):
    def test_crash_ring_at_own_ground_point_with_burst_and_sound(self):
        c = machine()
        self.assertEqual(call(c, 'crash', c.actors[3], 0, fbits(1.5), 3)[0], 1)
        self.assertEqual(c.calls, [('dust', 4, (30.0, 5.0, -3.0), (0.0, -1.0, 0.0), 1.0, 1.5),
                                   ('dustburst', 4, 1.5, 1.0), ('sound', (30.0, 5.0, -3.0), 0, 0x25, 200.0, 1500.0)])

    def test_crash_at_a_given_point(self):
        c = machine(); c.write(POINT, struct.pack('<4f', 1.0, 2.0, 3.0, 9.0))
        self.assertEqual(call(c, 'crash', c.actors[0], POINT)[0], 1)
        self.assertEqual(c.calls, [('dust', 1, (1.0, 2.0, 3.0), (0.0, -1.0, 0.0), 1.0, 1.0)])


class VoiceTests(unittest.TestCase):
    def test_technique_lines_per_slot_and_part(self):
        for slot, part, line in ((0, 0, 0x53), (2, 1, 0x58), (4, 0, 0x5B), (4, 1, 0x5C), (9, 0, 0x5B)):
            c = machine()
            self.assertEqual(call(c, 'voice_shout', c.actors[2], slot, part)[0], 1)
            self.assertEqual(c.calls, [('voice', 2, 42, line, 100, 0), ('mouth', c.models[2], 2, line)])
            self.assertEqual(line, fx.voice_line(min(slot, 4), part))

    def test_never_interrupts_and_needs_the_voice_arbiter(self):
        for kind in ('busy', 'arbiter', 'manager', 'count', 'hook', 'blocker', 'volume'):
            c = machine(); a3 = 0
            if kind == 'busy': c.busy = True
            elif kind == 'arbiter': c.w(extra_voice.CONTROL, 0)
            elif kind == 'manager': c.w(extra_voice.CONTROL+4, 0)
            elif kind == 'count': c.w(extra_voice.CONTROL+8, 6)
            elif kind == 'hook': c.w(extra_voice.PLAY_ENTRY, 0)
            elif kind == 'blocker': c.w(A(0x334788), 1)
            elif kind == 'volume': a3 = 200
            self.assertEqual(call(c, 'voice_shout', c.actors[0], 4, 0, a3)[0], 0, kind)
            self.assertNotIn('voice', [x[0] for x in c.calls], kind)


class StopAllTests(unittest.TestCase):
    def test_stop_all_leaves_nothing_behind(self):
        c = machine()
        call(c, 'aura_on', c.actors[0], 0, 1); call(c, 'aura_off', c.actors[1])
        c.flags[(c.actors[3], fx.HIDE_FLAG)] = True
        call(c, 'vanish_out', c.actors[2]); call(c, 'vanish_out', c.actors[3])
        c.write(REQS, struct.pack('<4I', 3, 1, 0, 0x21)); c.write(REQS+16, struct.pack('<4I', 9, 1, 0, 0x21))
        v0, changed, fchanged = call(c, 'stop_all')
        self.assertEqual((v0, changed, fchanged), (1, [], []))
        self.assertEqual(c.calls, [('aura', 1, 3), ('aura', 1, 1), ('show', c.actors[2], fx.HIDE_FLAG)])
        self.assertEqual(struct.unpack('<4I', c.read(REQS, 16))[3], 0, 'our pending line request is cleared')
        self.assertEqual(struct.unpack('<4I', c.read(REQS+16, 16))[3], 0x21, 'a foreign request is kept')
        self.assertTrue(c.flags[(c.actors[3], fx.HIDE_FLAG)], 'a hide the actor already had stays')
        for key in ('leases', 'hidden'): self.assertEqual(c.u(fx.STATE+fx.S[key]), 0)
        self.assertFalse(any(c.read(fx.ROWS, fx.LINES-fx.ROWS)))
        call(c, 'stop_all'); self.assertEqual(c.calls, [])
        self.assertEqual(AuraTests.detour(self, c, c.actors[0], native=True), 'native')

    def test_stop_all_after_the_battle_changed_makes_no_native_call(self):
        c = machine(); call(c, 'aura_on', c.actors[0]); call(c, 'vanish_out', c.actors[1])
        c.w(c.r[28]-22364, 0x1880000)
        self.assertEqual(call(c, 'stop_all')[0], 1); self.assertEqual(c.calls, [])
        self.assertEqual(c.u(fx.STATE), 0)

    def test_stop_all_skips_an_actor_slot_that_changed_owner(self):
        c = machine(); call(c, 'vanish_out', c.actors[1])
        c.w(c.actors[1]+12, 9)
        call(c, 'stop_all'); self.assertEqual(c.calls, [])


CHARGE_SLOTS = 0x34C0000


def charging(c):
    """The native charge effect entries logged; the per-fighter task slot table present."""
    c.w(c.r[28]+fx.GP_CHARGE_SLOT, CHARGE_SLOTS)

    def start(m):
        c.calls.append(('charge_start', m.u(m.r[4]))); clobber_all(m); m.r[2] = 1
    for entry, name in ((fx.CHARGE_BURST, 'charge_burst'), (fx.CHARGE_STOP, 'charge_stop')):
        c.callbacks[entry] = (lambda name: lambda m: (c.calls.append((name, m.r[4])), clobber_all(m), m.r.__setitem__(2, 1)))(name)
    c.callbacks[fx.CHARGE_START] = start
    return c


def clobber_all(m):
    for r in (*range(3, 16), 24, 25): m.r[r] = 0xBAD00000+r
    for f in range(20): m.set_number(f, -777.0)


class ChargeTests(unittest.TestCase):
    def charge_detour(self, c, actor):
        sentinel = [0]+[0x53000000+r for r in range(1, 32)]
        sentinel[28], sentinel[29], sentinel[31] = c.r[28], 0x1F00000, 0xFEED0000
        c.r = list(sentinel); c.r[4] = actor; before = list(c.r); c.calls = []
        stop = c.run(fx.CHARGE_HOOK, stops=(fx.UPDATE_CHARGE+8,))
        if stop == fx.UPDATE_CHARGE+8:
            self.assertEqual((c.r[29], c.r[5], c.r[4]), (0x1F00000-32, 7, actor), 'the displaced prologue ran')
            return 'native'
        self.assertEqual([r for r in range(1, 32) if r not in (8, 9, 10) and c.r[r] != before[r]], [])
        return 'skipped'

    def test_start_burst_end_drive_the_game_charge_effect(self):
        c = charging(machine())
        self.assertEqual(call(c, 'aura_on', c.actors[2], 0, 1 | fx.CHARGE_ON)[0], 1)
        self.assertEqual(c.calls, [('aura', 3, 0), ('level', 3, 1.0), ('aura', 3, 2), ('charge_start', 3)])
        self.assertEqual(self.charge_detour(c, c.actors[2]), 'skipped', 'the plan owns the effect')
        self.assertEqual(self.charge_detour(c, c.actors[1]), 'native', 'other fighters keep the native update')
        v0, changed, fchanged = call(c, 'aura_on', c.actors[2], fbits(2.0), 2 | fx.CHARGE_PEAK)
        self.assertEqual((v0, changed, fchanged), (1, [], []))
        self.assertEqual(c.calls, [('aura', 3, 0), ('level', 3, 2.0), ('aura', 3, 4), ('charge_burst', 3)])
        call(c, 'aura_on', c.actors[2], fbits(2.0), fx.CHARGE_OFF)
        self.assertEqual(c.calls, [('aura', 3, 0), ('level', 3, 2.0), ('charge_stop', 3)])
        self.assertEqual(self.charge_detour(c, c.actors[2]), 'native', 'an ended charge goes back to the native update')

    def test_no_slot_table_no_charge_calls_and_no_mark(self):
        c = machine()
        self.assertEqual(call(c, 'aura_on', c.actors[0], 0, fx.CHARGE_ON | fx.CHARGE_PEAK)[0], 1)
        self.assertEqual([x[0] for x in c.calls], ['aura', 'level'])
        self.assertEqual(self.charge_detour(c, c.actors[0]), 'native')

    def test_aura_off_and_stop_all_end_a_running_charge(self):
        c = charging(machine()); call(c, 'aura_on', c.actors[1], 0, fx.CHARGE_ON)
        call(c, 'aura_off', c.actors[1])
        self.assertEqual(c.calls, [('charge_stop', 2), ('aura', 2, 1)])
        self.assertEqual(self.charge_detour(c, c.actors[1]), 'native')
        c = charging(machine()); call(c, 'aura_on', c.actors[3], 0, fx.CHARGE_ON); call(c, 'aura_on', c.actors[0])
        self.assertEqual(call(c, 'stop_all')[0], 1)
        self.assertEqual(c.calls, [('charge_stop', 4), ('aura', 4, 1), ('aura', 1, 1)])
        self.assertEqual(self.charge_detour(c, c.actors[3]), 'native')

    def test_detour_is_inert_for_another_battle(self):
        c = charging(machine()); call(c, 'aura_on', c.actors[1], 0, fx.CHARGE_ON)
        c.w(c.r[28]-22364, 0x1880000)
        self.assertEqual(self.charge_detour(c, c.actors[1]), 'native')

    def test_charge_hook_site_holds_the_native_prologue(self):
        from prototype import elf_reader, ROOT
        from native_map import elf_path
        native = elf_reader(elf_path(ROOT))[2]
        site = [h for h in fx.hooks() if h[0] == fx.UPDATE_CHARGE]
        self.assertEqual(len(site), 1)
        self.assertEqual(site[0][1], native(fx.UPDATE_CHARGE, 8))
        self.assertEqual(struct.unpack('<2I', native(fx.UPDATE_CHARGE, 8)), fx.CHARGE_HOOK_WORDS)

    def test_plan_powerup_compiles_to_charge_bits(self):
        import tag_plan as P
        import tag_plan_json as J
        row = {'cue': 'aura', 'role': 'lead', 't0': 44, 't1': 353, 'powerup': {'t0': 48, 'full': 68, 't1': 69, 'level': 1.7}}
        bits = lambda cues: [(c.at, c.args[2]) for c in cues if c.args[2]]
        levels = [struct.unpack('<f', struct.pack('<I', c.args[1]))[0] for c in J._powerup(row, 714)]
        self.assertEqual(bits(J._powerup(row, 714)), [(96, J.FLARE | fx.CHARGE_ON), (136, J.PEAK), (138, fx.CHARGE_OFF)])
        self.assertEqual(levels[0], 0.)
        self.assertEqual(levels, sorted(levels)); self.assertAlmostEqual(levels[-1], 1.7, places=5)
        row['powerup']['burst'] = True
        self.assertEqual(bits(J._powerup(row, 714))[1], (136, J.PEAK | fx.CHARGE_PEAK))
        for bad in ({'t0': 40, 'full': 68}, {'t0': 48, 'full': 68, 't1': 68}, {'t0': 48, 'full': 68, 'level': 2.5},
                    {'t0': 48, 'full': 68, 'burst': 1}):
            row['powerup'] = bad
            with self.assertRaises(P.PlanError): J._powerup(row, 714)


if __name__ == '__main__':
    unittest.main()
