"""Fusion between two players of one team in an online Team Battle (any seats, both must agree).

Offline, two humans of a team fuse through the mod's multiplayer_fusion: either one asks with the native fusion
input (R3 + a direction), the other taps R3 within four seconds, and the fused fighter's controls follow the Fusion
setting (swap every 20 s by default). Its seats are the local four-player controller's, which an online match does
not have, so online only the native leader path ran (the host's leader could take a teammate without asking; no
guest could start one). The kit now installs the same program built on netplay_core's seats (multiplayer_fusion
netplay=True), after netplay_core:
  * the pad resolver: the fusion's PAD runs first and hands every actor that is not the body of a fused pair to
    netplay_core's RESOLVE (the resolver block netplay_core wrote now jumps to PAD);
  * the actor frame chain, the native fusion eligibility / begin / commit entries and the kill-feed draw call (the
    prompt and the control captions, drawn by each PC for its own input slot only), as the offline install does.
Its control word block and the per-team rows (request, consent, owner clock) are lockstep state: hash_rows() adds
them to the match's hash table. A CPU partner keeps the ordinary native fusion (no question), as offline. Rooms of
three to five teams are not changed: offline a player's fighter is never a fusion partner there either.
"""
import struct

from netplay_state_hash import DIRECT


def wanted(spec):
    """A two-team Team Battle with the room's fusion rule on."""
    if not spec or spec.get('mode') != 'teams' or spec.get('team_count'):
        return False
    import kit_settings
    return bool(kit_settings.gameplay_expand(spec.get('gameplay')).get('fusion_enabled'))


def hash_rows(fighters=10):
    """The fusion control (magic, capture, count, control mode, clock, hidden captions, online mark and the three
    continuations) and, per team row, status, partner, variant, initiator, recipient, last answer pad, expiry, owner
    clock epoch, result, the two seats."""
    import multiplayer_fusion as multi
    rows = [(DIRECT, 6, multi.CONTROL, 0, 10, 'online fusion control')]
    rows += [(DIRECT, 6, multi.ROWS + multi.STRIDE * i, 0, 11, f'online fusion row {i}') for i in range(fighters)]
    return rows


def supported():
    import multiplayer_fusion as multi
    return hasattr(multi, 'netplay_memory')


def blocks(ram, spec, core_blocks, other_blocks=()):
    """The install's guarded blocks; rewrites netplay_core's resolver block in core_blocks to jump to PAD.
    [] when the room does not want it or the installation's mod modules cannot build it."""
    if not wanted(spec) or not supported():
        return []
    import kit_settings
    import multiplayer_fusion as multi
    import netplay_core as nc
    resolver = nc.natives().resolver
    row = next((b for b in core_blocks if b['address'] == resolver), None)
    if row is None or row['data_hex'] != struct.pack('<2I', (2 << 26) | (nc.RESOLVE_CODE >> 2), 0).hex():
        raise ValueError('Online fusion: the netplay pad resolver hook is not the expected one')
    settings = kit_settings.match_settings(spec.get('gameplay') or {}, spec.get('services') or {}, 'en')
    built = multi.netplay_memory(ram, settings, nc.RESOLVE_CODE)
    out = built['blocks']
    if not out:
        return []
    taken = [(b['address'], b['address'] + len(bytes.fromhex(b['data_hex'])))
             for b in list(core_blocks) + list(other_blocks) if b is not row]
    for b in out:
        start, end = b['address'], b['address'] + len(bytes.fromhex(b['data_hex']))
        if any(start < e and s < end for s, e in taken):
            raise ValueError(f'Online fusion block {start:#010x} overlaps another online block')
    row['data_hex'] = built['resolver_hook'].hex()
    return out
