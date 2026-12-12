"""Online match files of kit 2.0.

Every match is made on the spot by the host's private installation copy (kit_prepare_auto) from the lobby's spec:
there are no saved or bundled matches. The copy's playable checkpoint (the mod's own: the prepared match held just
before its intro, its start request set, playable without the mod's watcher) is converted (kit_prepare) and gets
netplay_core layout 4 and netplay_view layout 4 (build_netplay):
  * lockstep from the first update after the load (start_state ANY): the intro, the fight, the K.O. and the win quote
    all run in lockstep (the voice gate makes the intro's and the win quote's voice-stream waits agreed);
  * DECIDED when the director reaches the result menu (END_STATE, state 6); from then on every pad reads neutral
    (OPT_NEUTRAL_END): the game waits in its result menu and the kit runs Retry / Return to lobby;
  * the slot mask of the match's players (none: slot 0, which the host then feeds with neutral input); kit 2.1: slot
    s plays the fighter of physical index s (netplay_core SEATS / RESOLVE, OPT_SEATS), any of the ten;
  * the committed input delay and stall limit (legacy callers: delay 1 / five minutes). Cached arenas with other
    validated controls are retimed by netplay_state() using guarded CONTROL.delay / .max_stall writes.
That file travels (SHA-256 checked) and both PCs keep it in states/ (the host by its inputs, a guest by SHA-256).
Each PC then plays its own PER-MACHINE copy (machine_copy): netplay_core local_slot / self_feed (its player slot, or
none: a spectator), netplay_view's watched side (a spectator's choice) and its own display settings
(kit_settings.LOCAL), every word guarded and never hashed. The first match starts PCSX2 with that copy; Retry and
every later match PINE-load a copy into the running PCSX2 (save slot 241) and attach late.
"""
import hashlib
import json
import shutil
import struct
import threading
import time
import zlib
from pathlib import Path

import kit_paths
import kit_state
from kit_codes import KitError
from kit_ident import sha256_file

BUILT_DELAY, BUILT_MAX_STALL = 1, 18000
DEFAULT_MAX_STALL = 18000                    # vblanks (5 minutes) a game waits for the other PCs before it gives up
MADE_KEEP = 12                               # made matches kept in matches/ (newest)
QUEUE_CONTROL = 0x07367000                   # selected_resource_queue.CONTROL: +0 installed, +4 status (5 = done)
REMATCH_SLOT = 241
_STATE_LOCKS = {}
_STATE_LOCKS_GUARD = threading.Lock()


def _state_lock(output):
    """One process-local owner per immutable cache output, including its .part."""
    key = Path(output).resolve()
    with _STATE_LOCKS_GUARD:
        lock = _STATE_LOCKS.get(key)
        if lock is None:
            lock = _STATE_LOCKS[key] = threading.Lock()
        return lock


def queue_problem(words):
    """None when the mod's selected-resource queue is idle in a state ({address: u32} of QUEUE_CONTROL, +4)."""
    installed, status = words[QUEUE_CONTROL], words[QUEUE_CONTROL + 4]
    if installed and status != 5:
        return (f'the mod is still loading the extra fighters\' models in this save (resource queue status {status}, '
                'not 5)')
    return None


def control_words():
    import netplay_core as nc
    return nc.CONTROL + nc.F['delay'], nc.CONTROL + nc.F['max_stall']


def transport_controls(controls=None):
    """A separate, immutable transport snapshot; never part of native arena identity."""
    controls = dict(delay=BUILT_DELAY, max_stall=BUILT_MAX_STALL) if controls is None else controls
    if type(controls) is not dict or set(controls) != {'delay', 'max_stall'} or \
            type(controls.get('delay')) is not int or not 1 <= controls['delay'] <= 30 or \
            type(controls.get('max_stall')) is not int or not 60 <= controls['max_stall'] <= 216000:
        raise KitError('TTM-NET-17', what='Input delay / stall limit must be whole numbers in range 1–30 / 60–216000.')
    return dict(controls)


def prepared_controls(meta):
    """Bind newly recorded controls to the full archive hash; old caches retain legacy guards."""
    if meta.get('controls') is None:
        return None
    return dict(transport_controls(meta['controls']), sha256=meta['netplay_sha256'])


def _control_guard_words():
    import netplay_core as nc
    return {nc.CONTROL + nc.F[name]: value for name, value in
            (('magic', nc.MAGIC), ('layout', nc.LAYOUT), ('mode', nc.LOCKSTEP))}


def _validate_control_words(words, expected):
    for address, value in _control_guard_words().items():
        if words.get(address) != value:
            raise ValueError(f'the netplay core control guard changed at {address:#010x}')
    delay_word, stall_word = control_words()
    if (words[delay_word], words[stall_word]) != (expected['delay'], expected['max_stall']):
        raise ValueError('the archive does not hold its recorded netplay delay / stall limit')
    problem = queue_problem(words)
    if problem:
        raise ValueError(problem)


def squad_rows(spec):
    """The extra hash rows of a match: three to five teams add their team table (netplay_state_hash.squad_rows);
    any team match with revive on adds teammate revive's control and the ten fighters' rows (two teams included:
    every PC must agree on who is channelling, the progress and the recovery); a two-team Team Battle with fusion
    on adds the online fusion's control and rows. Tag rules add the shared director and fighter state."""
    spec = spec or {}
    import netplay_state_hash as nh
    rows = list(nh.squad_rows()) if spec.get('team_count') else []
    if (spec.get('team_count') or spec.get('mode') == 'teams') and revive_on(spec):
        rows += list(nh.revive_rows())
    import netplay_fusion
    if netplay_fusion.wanted(spec) and netplay_fusion.supported():
        rows += netplay_fusion.hash_rows()
    if team_tags(spec):
        rows += tag_rows(spec)
    return rows


def team_tags(spec):
    # A 1v1 uses the free-for-all engine. Three to five teams also use that engine but do have a team table.
    if not spec or spec.get('type', 'versus') != 'versus' or spec.get('mode') != 'teams':
        return False
    if not spec.get('teams'):
        return False
    if spec.get('team_count'):
        if sum(map(len, spec['teams'])) <= spec['team_count']:
            return False                         # one fighter per team
    elif max(map(len, spec['teams'])) < 2:
        return False
    import kit_settings
    return bool(kit_settings.gameplay_expand(spec.get('gameplay')).get('tag_team_rush_enabled'))


def tag_rows(spec):
    '''Only simulation state. Exclude the chosen view, meter visibility, prompt layout, draw buffers and audio.'''
    import netplay_state_hash as nh
    import kit_settings
    import tag_team_rush as tag
    import tag_rush_approach as approach
    import tag_rush_bootstrap as boot
    import tag_options as opts
    import tag_chase as chase
    import netplay_core as nc

    def direct(start, words, name):
        return nh.DIRECT, 6, start, 0, words, name

    rows = [direct(boot.STATE, 8, 'tag readiness'),
            direct(tag.CONTROL, tag.C['end_site'] // 4, 'tag roles, consent, timing and damage'),
            direct(tag.METERS, nc.SLOTS * tag.METER_STRIDE // 4, 'tag charge and invitations'),
            direct(tag.INPUT_BUFFERS, nc.SLOTS * tag.INPUT_BUFFER_STRIDE // 4, 'buffered tag requests'),
            direct(approach.STATE, approach.S['sound_pending'] // 4, 'rush contact'),
            direct(tag.MEMBERS_SAVE, 8, 'tag scene clock and phase'),
            direct(opts.CONTROL + opts.C['rng'], 11, 'tag choice and pending costs'),
            direct(opts.ROWS, nc.SLOTS * opts.ROW_STRIDE // 4, 'tag inputs and retry latches')]
    if kit_settings.gameplay_expand(spec.get('gameplay')).get(chase.KEY):
        rows += [direct(chase.CH + chase.S_BASE, 29, 'chase partners, turn, timing and finisher'),
                 direct(chase.CH + chase.PREV, nc.SLOTS, 'chase launch edges')]
    return rows


def admit_team_tags(ram, spec):
    '''Arm only the current host-built payload. Never install into a running match or accept a stale selector.'''
    import kit_settings
    u = lambda address: struct.unpack_from('<I', ram, address)[0]
    if not team_tags(spec):
        if u(kit_settings.TAG) == kit_settings.TAG_MAGIC:
            raise ValueError('Unexpected tag attack state in a match without tag attacks')
        return []
    import tag_team_rush as tag
    import tag_rush_bootstrap as boot
    import tag_rush_camera as camera
    import tag_rush_cpu as cpu
    import tag_rush_hud as hud
    import tag_chase as chase
    import tag_options as opts
    from fresh_team_combat import MODE
    import netplay_hud
    import viewport_hud
    import netplay_core as nc
    rules = kit_settings.match_settings(spec.get('gameplay'), spec.get('services'), None)
    count, manager = u(MODE + 4), u(MODE + 8)
    expected = tag.control_bytes(manager, count, rules)
    if (boot.ONLINE, boot.ONLINE_MAGIC, netplay_hud.SUBJECT, netplay_hud.CONTROL, netplay_hud.MAGIC) != (
            kit_settings.TAG_ONLINE, kit_settings.TAG_ONLINE_MAGIC, boot.HUD_SUBJECT, boot.HUD_CONTROL, boot.HUD_MAGIC):
        raise ValueError('Tag online layout changed')
    if (nc.CONTROL, nc.MAGIC, nc.LOCKSTEP, nc.LAYOUT, nc.F['mode'], nc.F['layout'], nc.F['options'], nc.OPT_SEATS) != (
            boot.NETPLAY_CONTROL, boot.NETPLAY_MAGIC, 2, 4, 8, 0x74, 0xF8, 16):
        raise ValueError('Tag input routing changed')
    for field in ('magic', 'manager', 'count', 'enabled', 'shared', 'damage', 'charge_ticks', 'training',
                  'keep_meter_on_miss', 'sacrifice_enabled', 'sacrifice_multiplier'):
        off = tag.C[field]
        if u(tag.CONTROL + off) != struct.unpack_from('<I', expected, off)[0]:
            raise ValueError('The tag attack setup does not match the room (' + field + ')')
    if (u(boot.STATE), u(boot.STATE+4), u(boot.STATE+8), u(boot.ONLINE)) != (boot.MAGIC, manager, count, 0):
        raise ValueError('Unexpected tag bootstrap state')
    if u(viewport_hud.CONTROL) != viewport_hud.MAGIC or u(hud.SHOW) != 1:
        raise ValueError('The tag attack HUD is missing')
    if u(opts.CONTROL) != opts.MAGIC or u(opts.CONTROL + opts.C['second']) != int(rules[opts.SECOND_KEY]):
        raise ValueError('The tag attack controls do not match the room')
    for p, native, enabled in cpu.hooks():
        data = enabled if tag.cpu_calls(rules) else native
        if ram[p:p+len(data)] != data:
            raise ValueError('The CPU tag rule does not match the room')
    if (u(chase.CH) == chase.MAGIC) != chase.on(rules):
        raise ValueError('The Team Chase rule does not match the room')
    if chase.on(rules) and ram[chase.CH:chase.CH+chase.S_BASE] != chase.record_bytes(rules)[:chase.S_BASE]:
        raise ValueError('The Team Chase settings do not match the room')
    for address, data in ((camera.QUERY, camera.query_code()), (boot.CODE, boot.code(beam_audio=True))):
        if ram[address:address+len(data)] != data:
            raise ValueError('The prepared tag programs are out of date')
    return [(boot.ONLINE, struct.pack('<I', boot.ONLINE_MAGIC))] + retire_tag_packet(ram)


def retire_tag_packet(ram):
    '''Reclaim only acknowledged staging bytes in the future netplay area.

    A tag animation pack can take over 3 MiB. The final transaction's temporary
    before/after images then extend into the future lockstep area. These are
    copies. The installed plans live elsewhere. Verify the transport and the
    exact packet layout before clearing that slice of the private checkpoint.
    '''
    import native_preparation as prep
    import netplay_core as core
    start, end = core.BASE, core.END
    if not any(ram[start:end]):
        return []
    def bad():
        raise ValueError('The online reservation is not an acknowledged tag preparation packet')
    if not prep.PACKET <= start < end <= prep.PACKET + prep.CAPACITY or not prep.captured_transport(ram):
        bad()
    magic, req, ack, status, hold, quiet, manager, count, size, last = struct.unpack_from('<10I', ram, prep.CONTROL)
    if (magic not in (0, prep.MAGIC) or not req or req != ack or status != 1 or
            not 0 < count <= prep.MAX_BLOCKS or last != count-1 or
            not end-prep.PACKET <= size <= prep.CAPACITY):
        bad()
    offset = count * prep.RECORD_SIZE
    for i in range(count):
        dst, length, before, after = struct.unpack_from('<4I', ram, prep.PACKET+i*prep.RECORD_SIZE)
        if (length == 0 or not 0x30000 <= dst < dst+length <= prep.PACKET or
                before != ((offset+3) & ~3) or after != ((before+length+3) & ~3) or after+length > size):
            bad()
        offset = after + length
        if prep.PACKET+before < end and start < prep.PACKET+offset:
            if ram[dst:dst+length] != ram[prep.PACKET+after:prep.PACKET+offset]:
                bad()
    if offset != size:
        bad()
    return [(start, bytes(end-start))]


def revive_on(spec):
    """The room's setting revive_enabled (the host's gameplay rules travel in the spec)."""
    import kit_settings
    return bool(kit_settings.gameplay_expand((spec or {}).get('gameplay')).get('revive_enabled'))


def current_table(spec=None):
    """(bytes, sha256) of the kit's hash TABLE (data/hash-table.json; kit 2.1 inside an installation: built from the
    installation's own modules, which every PC of a room shares). spec: a match with three to five teams adds
    its team table rows."""
    if kit_paths.INTEGRATED or kit_paths.ADAPTER != 'bt3-usa' or squad_rows(spec):
        import netplay_core as nc
        import netplay_state_hash as nh
        import netplay_view as nv
        table = nh.table_bytes(rows=nc.table_rows('lean', list(nv.hash_rows()) + squad_rows(spec)))
        return table, hashlib.sha256(table).hexdigest()
    data = json.loads((kit_paths.NETPLAY / 'data' / 'hash-table.json').read_text(encoding='utf-8'))
    table = bytes.fromhex(data['hex'])
    if hashlib.sha256(table).hexdigest() != data['sha256']:
        raise KitError('TTM-NET-25', what='netplay/data/hash-table.json is damaged.')
    return table, data['sha256']


def core_options(mask, max_stall=BUILT_MAX_STALL, *, controls=None, spec=None):
    """netplay_core options of every kit 2.0 match (see the module text)."""
    import netplay_core as nc
    import netplay_view as nv
    controls = transport_controls(dict(delay=BUILT_DELAY, max_stall=max_stall) if controls is None else controls)
    options = nc.OPT_NEUTRAL_END | nc.OPT_VOICE | nc.OPT_SCHED | nc.OPT_SEATS      # layout 4: ten slots
    return dict(mode=nc.LOCKSTEP, delay=controls['delay'], max_stall=controls['max_stall'], profile='lean', start_state=nc.ANY,
                after_state=nc.ANY, end_rule=nc.END_STATE, end_state=nc.RESULT_MENU, mask=mask or 1, options=options,
                extra_rows=list(nv.hash_rows()) + squad_rows(spec))


def _combined_manifest(original, prefix_manifest, prefix_ram, manifest, *, with_proof=False):
    """Combine two individually validated, sequential edits against the source.

    Core/view edits may replace bytes already written by preparation. Each
    stage retains its own guards; the final archive then guards the original
    bytes across the union of their ranges, and writes the final bytes once.
    """
    import patch_state
    final_ram, proof = patch_state.patch_memory(prefix_ram, manifest)
    _, prefix = patch_state.load_manifest(prefix_manifest)
    _, final = patch_state.load_manifest(manifest)
    ranges = sorted((a, a + len(data)) for a, _, data, _ in prefix + final)
    merged = []
    for start, end in ranges:
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    combined = dict(serial=manifest['serial'], crc=manifest['crc'],
                ram_sha256=prefix_manifest['ram_sha256'],
                blocks=[dict(address=start, expected_hex=bytes(original[start:end]).hex(),
                             data_hex=bytes(final_ram[start:end]).hex()) for start, end in merged])
    return (combined, final_ram, proof['patched_ram_sha256']) if with_proof else combined


def _bind_verified_output(report, expected_ram_sha, output):
    """Bind in-memory checks to patch_state's complete reopened archive proof."""
    if (report.get('patched_ram_sha256') != expected_ram_sha or
            report.get('status') != 'Offline copy patched and archive-verified; not loaded into the emulator'):
        raise ValueError('The reopened archive proof differs from the guarded final RAM')
    expected_file_sha = report.get('output_sha256')
    if (not isinstance(expected_file_sha, str) or len(expected_file_sha) != 64 or
            sha256_file(output) != expected_file_sha):
        raise ValueError('The reopened archive changed before its final checks')
    return expected_file_sha


def build_netplay(base, out, mask, spec=None, *, prefix_blocks=None, source_ram=None, controls=None,
                  include_words=False):
    """Install netplay_core (layout 4) and netplay_view into a single-view match savestate (patch_state, guarded
    blocks). Needs the mod modules' packages (numpy, Pillow; zstandard for a PCSX2-compressed source): the host runs
    it with its installation copy's Python. Optional preparation blocks are
    validated first in memory, then combined with the netplay guards so only
    one fully verified archive is written. source_ram is the caller's already
    read source image; its full hash must still match the source archive.
    include_words adds small verification data, never retaining decoded RAM."""
    import netplay_core as nc
    import netplay_view as nv
    import patch_state
    from camera_snapshot import read_ram
    out = Path(out)
    patch_state.OUTPUT_ROOT = out.parent
    controls = transport_controls(controls)
    options = core_options(mask, controls=controls, spec=spec)
    ram = read_ram(base) if source_ram is None else source_ram
    original = ram
    prefix_manifest = None
    prefix_blocks = list(prefix_blocks or ()) + admit_team_tags(ram, spec)
    if prefix_blocks:
        prefix_manifest = dict(serial=patch_state.SERIAL, crc=patch_state.CRC,
            blocks=[dict(address=a, expected_hex=bytes(ram[a:a + len(data)]).hex(),
                         data_hex=bytes(data).hex()) for a, data in prefix_blocks])
        ram, prefix_report = patch_state.patch_memory(ram, prefix_manifest)
        prefix_manifest['ram_sha256'] = prefix_report['source_ram_sha256']
    manifest = nc.build_memory(ram, **options)
    view_blocks = nv.build_memory(ram)['blocks']
    from netplay_finish import blocks as finish_blocks
    extra = finish_blocks(ram, spec, view_blocks) if spec is not None else []
    import netplay_fusion
    # the online team fusion: after netplay_core (its PAD goes in front of netplay_core's RESOLVE)
    extra += netplay_fusion.blocks(ram, spec, manifest['blocks'], view_blocks + extra) if spec is not None else []
    manifest['blocks'] = view_blocks + extra + manifest['blocks']
    if prefix_manifest is not None:
        manifest, built, expected_ram_sha = _combined_manifest(original, prefix_manifest, ram, manifest,
                                                              with_proof=True)
    elif source_ram is not None:
        # A cached image must not silently guard a different on-disk source.
        import state128
        manifest['ram_sha256'] = state128.digest(original)
    if prefix_manifest is None:
        built, proof = patch_state.patch_memory(ram, manifest)
        expected_ram_sha = proof['patched_ram_sha256']
    if out.exists():
        out.unlink()
    report = patch_state.patch(base, manifest, out)
    output_sha = _bind_verified_output(report, expected_ram_sha, out)
    table, table_sha = current_table(spec)
    if built[nc.TABLE:nc.TABLE + len(table)] != table:
        raise ValueError('the built hash table is not the kit\'s (data/hash-table.json): the kit and its mod modules '
                         'disagree')
    import struct
    addresses = list(_control_guard_words()) + list(control_words()) + [QUEUE_CONTROL, QUEUE_CONTROL + 4]
    _validate_control_words({a: struct.unpack_from('<I', built, a)[0] for a in addresses}, controls)
    result = dict(state=str(out), sha256=output_sha, changed_bytes=report['changed_bytes'],
                mask=options['mask'], options=options['options'], table_sha256=table_sha, controls=controls,
                archive_proof=dict(schema=1, writer='python-zipfile-deflate-1', zlib=zlib.ZLIB_RUNTIME_VERSION,
                                   sha256=output_sha, size=out.stat().st_size))
    if include_words:
        import kit_verify
        result['verified_words'] = kit_verify.words(kit_verify.BytesRam(built))
    if sha256_file(out) != output_sha:
        raise ValueError('The reopened archive changed during its final checks')
    return result


def netplay_state(base, delay, max_stall=DEFAULT_MAX_STALL, states=None, say=print, *, base_controls=None):
    """dict(state, state_sha256, size, delay, max_stall) of a made match at that input delay (made or reused)."""
    desired = transport_controls(dict(delay=delay, max_stall=max_stall))
    base = Path(base)
    if not base.is_file():
        raise KitError('TTM-NET-25', what=f'{base} is missing.')
    base_sha = sha256_file(base)
    if base_controls is None:
        expected = transport_controls()
    elif type(base_controls) is dict:
        expected = transport_controls({k: v for k, v in base_controls.items() if k != 'sha256'})
    else:
        expected = None
    if expected is None or (base_controls is not None and base_controls.get('sha256') != base_sha):
        raise KitError('TTM-NET-23', what='The recorded netplay controls do not belong to this match archive.',
                       fix='Start the match again.')
    key = hashlib.sha256(f'{base_sha}:{delay}:{max_stall}:v2'.encode()).hexdigest()[:20]
    states = Path(states or kit_paths.STATES)
    states.mkdir(parents=True, exist_ok=True)
    out, meta_path = states / f'host-{key}.p2s', states / f'host-{key}.json'
    # Start can commit while the exact lobby download is being built. Both
    # workers must not truncate the same archive/.part or publish half a cache.
    # The second owner rechecks the completed hash after acquiring this lock.
    with _state_lock(out):
        return _netplay_state_locked(base, base_sha, desired, expected, out, meta_path, say)


def _netplay_state_locked(base, base_sha, desired, expected, out, meta_path, say):
    delay, max_stall = desired['delay'], desired['max_stall']
    if out.is_file() and meta_path.is_file():
        try:
            meta = json.loads(meta_path.read_text(encoding='utf-8'))
            if meta.get('state_sha256') == sha256_file(out) and meta.get('base_sha256') == base_sha and \
                    type(meta.get('delay')) is int and meta['delay'] == delay and \
                    type(meta.get('max_stall')) is int and meta['max_stall'] == max_stall and \
                    meta.get('size') == out.stat().st_size and \
                    meta.get('base_controls', transport_controls()) == expected:
                return meta
        except (OSError, ValueError):
            pass
    started = time.time()
    delay_word, stall_word = control_words()
    try:
        archive = kit_state.StateArchive(base) if desired != expected else None
        if archive is not None and archive.source_sha256 != base_sha:
            raise ValueError('the match archive changed before its controls were read')
        addresses = list(_control_guard_words()) + [delay_word, stall_word, QUEUE_CONTROL, QUEUE_CONTROL + 4]
        have = archive.words(addresses) if archive is not None else kit_state.read_words(base, addresses)
        _validate_control_words(have, expected)
        words = {}
        if delay != expected['delay']:
            words[delay_word] = (expected['delay'], delay)
        if max_stall != expected['max_stall']:
            words[stall_word] = (expected['max_stall'], max_stall)
        if words:
            say(f'Making the match file for input delay {delay}...')
            sha = kit_state.patch_words(base, out, words, archive=archive)
        else:
            shutil.copyfile(base, out)
            sha = sha256_file(out)
            if sha != base_sha:
                raise ValueError('the match archive changed while copying its final controls')
    except (OSError, ValueError) as error:
        raise KitError('TTM-NET-23', what=f'The match file for input delay {delay} could not be made from {base.name}: '
                                          f'{error}', fix='Start the match again.') from None
    meta = dict(state=str(out), state_sha256=sha, size=out.stat().st_size, delay=delay, max_stall=max_stall,
                base=str(base), base_sha256=base_sha, base_controls=expected, seconds=round(time.time() - started, 1))
    meta_path.write_text(json.dumps(meta, indent=1), encoding='utf-8')
    return meta


def machine_words(state, slot, watch=None, local=None, sealed=None, *, memory=None):
    """({address: (old, new)}) of a PC's own copy: netplay_core local_slot / self_feed (slot None: a spectator),
    sched_sealed (the host's copy: NO_SEAL; a guest's: below the first frame the host can schedule), netplay_view's
    watched side (None: by the slot) and this PC's display settings (kit_settings.LOCAL)."""
    import kit_settings
    import netplay_core as nc
    import netplay_view as nv
    targets = {nc.CONTROL + nc.F['local_slot']: nc.NO_SLOT if slot is None else slot,
               nc.CONTROL + nc.F['self_feed']: 0 if slot is None else 1,
               nv.CONTROL + nv.F['watch']: nv.NO_WATCH if watch is None else watch}
    if sealed is not None:
        targets[nc.CONTROL + nc.F['sched_sealed']] = sealed & 0xFFFFFFFF
    memory = kit_state.read_memory(state) if memory is None else memory
    if len(memory) != kit_state.EE_SIZE:
        raise ValueError(f'{Path(state).name} has no 128 MiB eeMemory.bin')
    u = lambda a: int.from_bytes(memory[a:a + 4], 'little')
    for address, data in kit_settings.local_blocks(u, local or {}):
        targets[address] = int.from_bytes(data, 'little')
    return {a: (u(a), v) for a, v in targets.items() if u(a) != v}


def machine_copy(state, target, slot, watch=None, local=None, sealed=None):
    """Write this PC's per-machine copy of a match (or of a resync / join state) to `target`; returns its path."""
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    archive = kit_state.StateArchive(state)
    words = machine_words(state, slot, watch, local, sealed, memory=archive.memory)
    tmp = target.with_name(target.name + '.build')
    if words:
        kit_state.patch_words(state, tmp, words, archive=archive)
    else:
        shutil.copyfile(state, tmp)
    tmp.replace(target)
    return target


def paused_machine_copy(state, target, slot, watch, local, sealed, *, state_sha, delay, mask, snapshot=None):
    """Copy an authenticated initial archive unchanged; return guarded paused-VM edits.

    This is only for a Windows VM that is guaranteed to remain paused until
    apply_paused_machine completes. Running/resync/Linux states use machine_copy.
    The archive remains immutable and reusable; every reload reapplies its plan.
    """
    import kit_verify
    import netplay_core as nc
    if snapshot is not None:
        if type(snapshot) is not kit_state.VerifiedMemory:
            raise ValueError('Invalid decoded memory proof')
        memory = snapshot.read(state, state_sha)
    else:
        archive = kit_state.StateArchive(state)
        if archive.source_sha256 != state_sha:
            raise ValueError('the initial machine archive does not have the agreed full SHA')
        memory = archive.memory
    core = {nc.CONTROL + nc.F[name]: value for name, value in (
        ('magic', nc.MAGIC), ('layout', nc.LAYOUT), ('enable', 1), ('mode', nc.LOCKSTEP),
        ('state', nc.ARMED), ('frame', 0), ('delay', delay), ('mask', mask or 1))}
    if {a: struct.unpack_from('<I', memory, a)[0] for a in core} != core:
        raise ValueError('the initial archive is not an armed frame-zero lockstep match')
    guards = machine_words(state, slot, watch, local, sealed, memory=memory)
    static = kit_verify.words(kit_verify.BytesRam(memory), static=True)
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.is_file() or sha256_file(target) != state_sha:
        tmp = target.with_name(target.name + '.common.part')
        try:
            shutil.copyfile(state, tmp)
            if sha256_file(tmp) != state_sha or sha256_file(state) != state_sha:
                raise ValueError('the initial archive changed while making its common copy')
            tmp.replace(target)
        finally:
            tmp.unlink(missing_ok=True)
    elif sha256_file(state) != state_sha:
        raise ValueError('the initial archive changed after its machine plan was read')
    return dict(path=str(target), sha=state_sha, core=core, guards=guards, static=static)


def apply_paused_machine(link, plan, *, current=lambda: True):
    """Apply one fully guarded plan before any update; never fall back after writes."""
    def check_owner():
        if not current() or link.status() != 'paused':
            raise ValueError('the owned initial VM is no longer paused or current')

    def read_words(addresses):
        return {a: struct.unpack('<I', raw)[0] for a, raw in
                zip(addresses, link.read_ranges([(a, 4) for a in addresses]))}

    import kit_verify
    check_owner()
    core = plan['core']
    before = {a: old for a, (old, _) in plan['guards'].items()}
    if read_words(core) != core or read_words(before) != before:
        raise ValueError('the loaded frame-zero machine-word guard changed')
    if kit_verify.words(link, static=True) != plan['static']:
        raise ValueError('the loaded common archive static words differ')
    check_owner()
    link.write_ranges([(a, struct.pack('<I', new)) for a, (_, new) in sorted(plan['guards'].items())])
    after = {a: new for a, (_, new) in plan['guards'].items()}
    check_owner()
    if read_words(after) != after or read_words(core) != core:
        raise ValueError('the paused machine-word writes or frame-zero readback differ')
    if kit_verify.words(link, static=True) != plan['static']:
        raise ValueError('the paused machine-word writes changed native static words')
    check_owner()


def made_folder(spec_sha):
    return kit_paths.MATCHES / f'spec-{spec_sha[:16]}'


def made_match(spec_sha, options=None):
    """The match this kit's copy made earlier for that spec (and the same test options), else None."""
    folder = made_folder(spec_sha)
    try:
        meta = json.loads((folder / 'match.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    path = folder / 'netplay.p2s'
    if meta.get('spec_sha') != spec_sha or (meta.get('options') or None) != (options or None) or not path.is_file():
        return None
    if meta.get('kit') != _kit_version() or meta.get('netplay_sha256') != sha256_file(path):
        return None
    try:
        prepared_controls(meta)
    except (KeyError, KitError):
        # A malformed local receipt cannot authorize controls or break Start.
        # Older receipts without this field still use the legacy guard tuple.
        return None
    meta['folder'] = str(folder)
    meta['file'] = str(path)
    return meta


def _kit_version():
    import kit_ident
    return kit_ident.KIT_VERSION


def prune_made(keep=MADE_KEEP, spare=()):
    """Remove the oldest made matches beyond `keep` (never those in `spare`)."""
    folder = kit_paths.MATCHES
    if not folder.is_dir():
        return []
    made = sorted((p for p in folder.glob('spec-*') if p.is_dir()), key=lambda p: p.stat().st_mtime, reverse=True)
    removed = []
    for path in made[keep:]:
        if str(path) in spare or path.name in spare:
            continue
        shutil.rmtree(path, ignore_errors=True)
        removed.append(path.name)
    return removed


STATES_KEEP = 6                              # match states (and their wire forms) kept per kind
STATES_YOUNG = 600.0                         # seconds: a file this young may still be in use


def prune_states(states=None, keep=STATES_KEEP, spare=(), now=None):
    """Remove the oldest match states beyond `keep` of each kind (received 'recv-*.p2s', made 'host-*.p2s' with
    their .json, compact 'wire/*.wire' with their .json) and stale partial files; never a file whose name holds
    a text of `spare` (the running match's SHA-256 prefixes) or that changed in the last 10 minutes. Every one
    of them can be made or fetched again; the folder used to grow by 15-40 MB per match for ever."""
    import time
    states = Path(states or kit_paths.STATES)
    now = time.time() if now is None else now
    removed = []
    if not states.is_dir():
        return removed

    def old_enough(path):
        try:
            return now - path.stat().st_mtime > STATES_YOUNG
        except OSError:
            return False

    def drop(path):
        try:
            path.unlink()
            removed.append(path.name)
        except OSError:
            pass
    groups = (sorted(states.glob('recv-*.p2s')), sorted(states.glob('host-*.p2s')),
              sorted((states / 'wire').glob('*.wire')) if (states / 'wire').is_dir() else [])
    for files in groups:
        try:
            files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        except OSError:
            continue
        for path in files[keep:]:
            if any(text and text in path.name for text in spare) or not old_enough(path):
                continue
            drop(path)
            side = path.with_suffix('.json')
            if side.is_file():
                drop(side)
    for pattern in ('*.part', '*.decoded', 'wire/*.part', 'wire/*.tmp'):
        for path in states.glob(pattern):
            if path.is_file() and now - path.stat().st_mtime > 86400:
                drop(path)
    return removed


def ensure_elf(iso):
    """Use the chosen disc's executable; a reviewed identity is required before extraction."""
    from kit_adapter import identity
    from kit_ident import Iso9660
    from native_map import elf_path
    import prototype
    adapter, _, serial = identity(iso)
    if adapter != kit_paths.ADAPTER:
        raise KitError('TTM-NET-20', what='Game adapter differs from this online session; reopen Play online.')
    target = elf_path(prototype.ROOT)
    with Iso9660(iso) as disc:
        data = disc.read('/' + serial + ';1', 16 << 20)
    if not target.is_file() or target.read_bytes() != data:
        # Installed copies are immutable. Setup already extracted this exact file.
        if kit_paths.INTEGRATED:
            raise KitError('TTM-NET-25', what='The installation executable does not match its ISO. Run Check installation.')
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    return target


def received_path(sha, states=None):
    return Path(states or kit_paths.STATES) / f'recv-{sha[:20]}.p2s'


def have_state(sha, states=None):
    """A state this PC already has with that SHA-256 (received earlier, or made here as host)."""
    states = Path(states or kit_paths.STATES)
    path = received_path(sha, states)
    if path.is_file() and sha256_file(path) == sha:
        return path
    if states.is_dir():
        for meta_path in states.glob('host-*.json'):
            try:
                meta = json.loads(meta_path.read_text(encoding='utf-8'))
            except (OSError, ValueError):
                continue
            if meta.get('state_sha256') == sha and Path(meta['state']).is_file() and \
                    sha256_file(meta['state']) == sha:
                return Path(meta['state'])
    return None
