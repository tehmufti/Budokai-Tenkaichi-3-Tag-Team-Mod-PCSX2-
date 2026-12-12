"""Read a tag attack plan file (PLAN-SCHEMA v1, JSON) into a tag_plan.Plan.

The same file drives the offline animatic (previz) and the game. Its clock `t` is 30 per second; the plan
classes count source frames, 60 per second, so every time and duration is doubled here (clip frames are
left as written). What the game cannot do yet is reported as a warning and left out, never guessed:
load() returns (plan, [warnings]).

Extensions the game understands on top of the schema (the animatic ignores unknown fields):
  top level   "ending": "fall" | "slam" | "stand" | "down";  "clearance": units every root stays above the terrain
  segment     "loop": true (wrap inside start..end);  "anim": "beam_end" (the technique's closing clip)
  root key    "arc": units, "pitch"/"roll": degrees; "floor": 0..1 share of y measured from the terrain under the fighter
  camera key  "fit": 0..1 (split-view pull-back; "closeup": true means 0)
  voice cue   "line": the character voice line played (40..99 of the game's shared voice table; absent: none);
              "named": {"bt3": {character: line}, "bt4": {...}}: a technique's own call (83..92) for these characters
              of this disc, played instead of "line"; a "fusion" role speaks with the fusion's own character.
              Checked here (VOICE_GAP, VOICE_APART): one fighter speaks at most every 1.5 s and never the same line
              twice in a row, and two lines never start together
  sfx cue     "role": whose position the sound plays at (default the victim)
  aura cue    "powerup": {"t0", "full", "t1", "level", "burst"}: a charge to max power inside the aura's window (_powerup)
"""
import json
import math
import re
from pathlib import Path

import tag_plan as P

FPS = 30
# The disc of this tools folder (the BT4 folder alone carries its resource module): picks a voice cue's "named" set.
DISC = 'bt4' if (Path(__file__).resolve().parent/'bt4_resources.py').exists() else 'bt3'
VOICE_GAP = 45               # plan frames (1.5 s) at least between two lines of one fighter
VOICE_APART = 15             # plan frames at least between two lines of different fighters
LEGACY_EXERT = (78, 79)      # an older plan's exertion cue (no "line"): the dash kiai lines, by turns
LEGACY_SHOUT = 80            # an older plan's shout cue: the charged ki blast release shout
PREVIZ_ONLY = ('title', 'cast', 'captions', 'fps', 'name', 'frames', 'ground_y', 'fighters', 'camera', 'cues',
               'ending', 'clearance', 'revision', 'notes', 'disc', 'dashed', 'options', 'roles_note', 'lens')
# Airborne idle: fighters that cannot fly have their own (395); everybody else hovers (38).
FLIGHT_IDLE, HOVER = 395, 38
# Effects the plan files do not spell out (the game's own looks, see notes/FX2.md):
DASH_SHELL_MIN = 24          # an attacker's dash trail at least this long (source frames) also flares its aura
DASH_AURA_LEVEL = 1.6        # the aura's strength during such a dash (1.0 = the standing aura, 2.0 the most)
BLAST_RADIUS = 3.            # a two-key ball up to this size from an attacker's bone is its energy blast
FLARE_TAIL = 16              # a charged beam's aura flare settles this long after the beam left
# a ki blast's pop on a fighter: the game's own explosion (its size 1.0 for a blast) by the plan's radius; 0.7 of
# it for an ordinary pop (radius 5), so a volley seen from close leaves the fighter visible
POP_SCALE_UNIT, POP_SCALE_MIN, POP_SCALE_MAX = 7., .6, 1.3
POP_SCALE_AUTO = .7         # the pop of a flown blast the plan gives no small burst
POWERUP_STEP = 4            # source frames between two steps of a power-up's aura growth
# aura_on a2 bits (tag_fx_verbs): flare start / peak, and the game's own charge effect start / burst / end
FLARE, PEAK, CHARGE_ON, CHARGE_PEAK, CHARGE_OFF = 1, 2, 8, 16, 32


def _bits(value):
    import struct
    return struct.unpack('<I', struct.pack('<f', value))[0]


def _charge_flare(row, rows, plan_frames):
    """A charged beam of a fighter whose aura the plan shows: the aura flares up while it charges and peaks when the
    beam leaves, as the game does for its own charged blasts (fighter effect requests 7 / 8), then settles."""
    if row.get('charge') is None: return []
    charge, fire = _frames(row['charge']), _frames(row['fire'])
    for other in rows:
        if other.get('cue') != 'aura' or other.get('role') != row.get('role'): continue
        t0 = _frames(other['t0']); t1 = plan_frames if other.get('t1') is None else min(_frames(other['t1']), plan_frames)
        start = max(charge, t0+2)
        if start < fire and fire+FLARE_TAIL < t1:
            return [P.fx(start, 'aura_on', row['role'], 0, 1), P.fx(fire, 'aura_on', row['role'], 0, 3),
                    P.fx(fire+FLARE_TAIL, 'aura_on', row['role'], 0, 4)]
    return []


def _powerup(row, plan_frames):
    """aura "powerup": {"t0", "full", "t1", "level", "burst"}: the fighter charges to max power as the game shows it
    (fighter effect requests 7 / 8): from t0 its aura flares and grows step by step to `level` (default 2, the most)
    with the game's own charge effect round it (its form's colours); at `full` the aura peaks (the game's max-power
    aura); with "burst": true the charge effect also bursts (its burst emitters and one screen shock wave: their
    glow is the pack's own yellow even on non-gold forms, and with any aura flare in the next ~0.5 s it fills a
    close shot, so it is off by default); at t1 (optional) the charge effect fades out, the aura staying at
    `level` until the next aura cue. t0 < full < t1, all inside the aura cue's own window."""
    spec = row['powerup']
    if not isinstance(spec, dict) or spec.get('t0') is None or spec.get('full') is None:
        raise P.PlanError('aura "powerup" is {"t0": t, "full": t, "t1": t, "level": 1..2, "burst": false}')
    if not isinstance(spec.get('burst', False), bool): raise P.PlanError('A power-up "burst" is true or false')
    t0, full = _frames(spec['t0']), _frames(spec['full'])
    t1 = None if spec.get('t1') is None else _frames(spec['t1'])
    level = float(spec.get('level', 2.))
    a0 = _frames(row['t0']); a1 = plan_frames if row.get('t1') is None else min(_frames(row['t1']), plan_frames)
    if not 1. <= level <= 2.: raise P.PlanError('A power-up level lies in 1..2')
    if not a0 <= t0 < full < a1 or t1 is not None and not full < t1 <= a1:
        raise P.PlanError('A power-up runs t0 < full < t1 inside its aura cue')
    role = row['role']; steps = max(1, (full-t0)//POWERUP_STEP)
    cues = [P.fx(t0, 'aura_on', role, 0, FLARE | CHARGE_ON)]
    cues += [P.fx(t0+(full-t0)*k//steps, 'aura_on', role, _bits(1.+(level-1.)*k/steps), 0) for k in range(1, steps)]
    cues.append(P.fx(full, 'aura_on', role, _bits(level), PEAK | (CHARGE_PEAK if spec.get('burst') else 0)))
    if t1 is not None and t1 < plan_frames: cues.append(P.fx(t1, 'aura_on', role, _bits(level), CHARGE_OFF))
    return cues


def _frames(t):
    if isinstance(t, bool) or not isinstance(t, (int, float)): raise P.PlanError(f'Invalid time {t!r}')
    return int(round(2*t))


def _color(value):
    if value is None: return 0xFFFFFF
    if isinstance(value, str):
        text = value.lstrip('#')
        if len(text) != 6: raise P.PlanError(f'Invalid color {value!r}')
        return int(text, 16)
    if isinstance(value, (list, tuple)) and len(value) >= 3:
        rgb = [float(v) for v in value[:3]]
        if all(v <= 1. for v in rgb): rgb = [v*255. for v in rgb]
        r, g, b = (max(0, min(255, int(round(v)))) for v in rgb)
        return r << 16 | g << 8 | b
    if isinstance(value, int) and not isinstance(value, bool): return value & 0xFFFFFF
    raise P.PlanError(f'Invalid color {value!r}')


def _spec(value, warn):
    if isinstance(value, dict):
        offset = P._point(value.get('offset', (0., 0., 0.)), 'offset'); bone = int(value.get('bone', 17))
        if 'mid' in value:
            roles = [P._role(r) for r in value['mid']]
            if not roles: raise P.PlanError('An empty "mid"')
            point = P.Track(roles[0], bone)
            for count, role in enumerate(roles[1:], 2): point = P.Mid(point, P.Track(role, bone), 1./count)
            return P.Mid(point, point, 0., offset) if offset != (0., 0., 0.) or len(roles) == 1 else point
        if 'actor' not in value: raise P.PlanError(f'A tracked point names an "actor" or a "mid": {value!r}')
        return P.Track(P._role(value['actor']), bone, offset)
    return P._point(value, 'camera point')


HIT_FRAME = re.compile(r'hit(\d*)\s*(?:([+-])\s*(\d+(?:\.\d+)?))?')


def _hit_frame(value, where):
    """'hitK+N' -> (K, N); K defaults to 1, N to 0."""
    m = HIT_FRAME.fullmatch(value.strip())
    if not m: raise P.PlanError(f'{where}: frame {value!r} (a number, "end" or "hit+N")')
    k = int(m.group(1) or 1); n = float(m.group(3) or 0.)
    return k, -n if m.group(2) == '-' else n


def _provider(anim, role, where):
    """A derived clip of a registered provider -> (bank, anim, mesh entry, provider)."""
    import tag_plan_providers as providers
    prefix, _, ident = anim.partition(':')
    try: number = int(ident)
    except ValueError:
        number = providers.NAMES.get((prefix, ident))
        if number is None: raise P.PlanError(f'{where}: provider clip {anim!r} needs a number') from None
    found = providers.source(prefix, number)
    if found is None: raise P.PlanError(f'{where}: no provider clip {anim!r}')
    return found


def _segments(spec, role, plan_frames, warn, cast_chara=None):
    who = P.ROLE_NAMES[role]; blend = _frames(spec.get('blend', 4)); out = []; at = 0
    for index, raw in enumerate(spec.get('segments', ())):
        d = dict(zip(('anim', 'start', 'end', 'duration'), raw)) if isinstance(raw, (list, tuple)) else dict(raw)
        where = f'{who} segment {index}'
        bank = d.get('bank', 'own' if role != P.VICTIM else 'common'); anim = d['anim']
        start = d.get('start', 0); end = d.get('end', 'end')
        relative = {}; hit_k = 0
        for name, value in (('start', start), ('end', end)):
            if isinstance(value, str) and value != 'end':
                k, n = _hit_frame(value, where)
                if hit_k and k != hit_k: raise P.PlanError(f'{where}: start and end count from different hits')
                hit_k = k; relative[name] = n
        if 'start' in relative: start = relative['start']
        if 'end' in relative: end = relative['end']
        if start == 'end':
            # The clip's end pose, held for the whole segment.
            if end != 'end' or d.get('contact_at') is not None or d.get('loop'):
                raise P.PlanError(f'{where}: a segment that starts at "end" holds the last frame (no end, contact or loop)')
            start = P.CLIP_END
        end = None if end == 'end' else float(end)
        duration = d.get('duration')
        if not duration:
            if end is None: raise P.PlanError(f'{where}: a segment that runs to "end" needs a duration')
            duration = max(1, round(abs(end-float(start))))
        contact = d.get('contact_at'); fit = d.get('contact_fit'); fallback = d.get('fallback')
        if isinstance(contact, (list, tuple)):
            if not contact: contact = None
            else:
                if len(contact) > 1: warn(f'{where}: only the first hit of a multi-hit contact list is time-warped; '
                                          'the later hits follow the clip')
                contact = contact[0]
        if anim == 'flight_idle': anim, fallback = FLIGHT_IDLE, HOVER
        if fit is True: fit = 'victim'
        if fit in (False, None): fit = None
        elif contact is None: raise P.PlanError(f'{where}: contact_fit needs contact_at')
        else: fit = P._role(fit)
        if isinstance(anim, str) and anim in P.SIMPLE_NAMES: anim = P.SIMPLE_NAMES[anim]
        provider = mesh_entry = None
        if isinstance(anim, str) and anim.startswith('model:'):
            try: mesh_num = int(anim.split(':', 1)[1])
            except ValueError: raise P.PlanError(f'{where}: unknown animation {anim!r}') from None
            if bank in ('own', 'common'):
                bank = spec.get('character')
                if bank is None: bank = cast_chara
            if bank is None: raise P.PlanError(f'{where}: {anim!r} needs a character bank')
            anim, mesh_entry, provider = mesh_num, mesh_num - 385, None
        elif isinstance(anim, str) and ':' in anim and anim not in P.BEAM_ALIASES:
            bank, anim, mesh_entry, provider = _provider(anim, role, where)
        limbs_raw = d.get('limbs') or {}
        limbs = []
        for b_key, spec_val in sorted(limbs_raw.items(), key=lambda kv: int(kv[0])):
            bone = int(b_key); child = int(spec_val[0])
            vx, vy, vz = (float(x) for x in spec_val[1])
            n = math.sqrt(vx*vx + vy*vy + vz*vz)
            if n > 1e-6: limbs.append((bone, child, (vx/n, vy/n, vz/n)))
        common = dict(start=float(start), end=end, duration=float(_frames(duration)),
                      contact=None if contact is None else float(_frames(contact)), loop=bool(d.get('loop', False)),
                      blend=0 if index == 0 else _frames(d.get('blend', spec.get('blend', 4))) if 'blend' in d else blend,
                      lock_root=bool(d.get('lock_root', True)), fit=fit, flip=bool(d.get('flip', False)),
                      hit=hit_k, rel_start='start' in relative, rel_end='end' in relative, limbs=tuple(limbs))
        if at >= plan_frames:
            warn(f'{where} starts after the plan ends and is left out'); break
        if bank in ('own', 'common'):
            if isinstance(anim, str) and anim not in P.BEAM_ALIASES: raise P.PlanError(f'{where}: unknown animation {anim!r}')
            out.append(P.Segment(at, 'own', anim if isinstance(anim, str) else int(anim), None,
                                 fallback=fallback, **common))
        else:
            if isinstance(bank, bool) or not isinstance(bank, int): raise P.PlanError(f'{where}: unknown bank {bank!r}')
            out.append(P.Segment(at, 'donor', int(anim), bank, mesh_entry=mesh_entry, provider=provider, **common))
        at += _frames(duration)
    if not out: raise P.PlanError(f'{who}: no segments')
    return out


def _root(spec, role, warn):
    keys = []
    for k in spec.get('root', ()):
        pos = list(k.get('pos', (0., 0., 0.)))
        if k.get('y') == P.FLOOR: pos[1] = P.FLOOR
        keys.append(P.key(_frames(k['t']), pos, float(k.get('yaw', 0.)), pitch=k.get('pitch', 0.), roll=k.get('roll', 0.),
                          ease=k.get('ease', 'linear'), arc=k.get('arc', 0.), cut=bool(k.get('cut', False)),
                          floor=_floor_share(k.get('floor', 0.))))
    if not keys: raise P.PlanError(f'{P.ROLE_NAMES[role]}: no root keys')
    keys.sort(key=lambda k: k.at)
    if keys[0].at > 0:
        keys.insert(0, P.Key(0, keys[0].pos, keys[0].yaw, keys[0].pitch, keys[0].roll, floor=keys[0].floor))
    # Two keys on one frame without "cut": the fighter jumps from the first to the second on that frame.
    for index in range(1, len(keys)):
        k = keys[index]
        if k.at == keys[index-1].at and not k.cut:
            warn(f'{P.ROLE_NAMES[role]}: two root keys on t {k.at/2:g}; the second is taken as a jump on that frame')
            keys[index] = P.Key(k.at, k.pos, k.yaw, k.pitch, k.roll, k.ease, k.arc, True, k.floor)
    return keys


def _floor_share(value):
    """A root key's "floor": how much of its numeric y counts from the terrain under the fighter (0 = from the anchor,
    as before; 1 = the height above the real ground there; true = 1)."""
    if isinstance(value, bool): return 1. if value else 0.
    if not isinstance(value, (int, float)): raise P.PlanError(f'Invalid root key floor share {value!r}')
    return float(value)


def _camera(rows, warn, lens=False):
    """lens: the plan asks for "lens": "dolly" -- each key's "fov" is played as the native player plays it (a dolly
    along the line to the look point); without it "fov" is not applied."""
    keys = []
    for k in rows:
        if 'fov' in k and not lens: warn('camera "fov" is not applied in the game yet (the native lens is kept)')
        fit = float(k.get('fit', 0. if k.get('closeup') else 1.))
        keys.append(P.Cam(_frames(k['t']), _spec(k['eye'], warn), _spec(k['look'], warn), float(k.get('roll', 0.)),
                          fit, k.get('ease', 'linear'), bool(k.get('cut', False)),
                          lens=float(k.get('fov', 0.)) if lens else 0.))
    if not keys: raise P.PlanError('No camera keys')
    keys.sort(key=lambda k: k.at)
    if keys[0].at > 0:
        first = keys[0]; keys.insert(0, P.Cam(0, first.eye, first.look, first.roll, first.fit, lens=first.lens))
    return keys


def _own_glow(role, t0, t1, rows):
    """The plan itself draws a soft glow on that fighter between the source frames t0 and t1 (a comet's colour, a
    charge glow round the body): it has dressed that dash, the game's dash shell stays off."""
    for other in rows:
        if other.get('cue') != 'sphere' or not other.get('soft'): continue
        where = other.get('at')
        first = where[0][1] if isinstance(where, list) and where and isinstance(where[0], list) else where
        if not isinstance(first, dict) or first.get('actor') != role: continue
        if _frames(other['t0']) < t1 and _frames(other['t1']) > t0: return True
    return False


def _dash_aura(role, t0, t1, rows, plan_frames):
    """An attacker's dash from t0 to t1 (source frames): its own aura bursts up for the dash and settles after it
    (the form's own colour; the game's dash shell exists for its two native fighters only, so a tag partner
    could never have it, and from a scene's close camera it fills the picture white). After the dash the aura
    is as the plan has it: off if the plan had switched it off, else on at its normal strength."""
    cues = [P.fx(t0, 'aura_on', role, _bits(DASH_AURA_LEVEL), 1)]
    if t1 < plan_frames-2:
        shown, ended = False, False
        for other in rows:
            if other.get('cue') != 'aura' or other.get('role') != role: continue
            a0 = _frames(other['t0']); a1 = plan_frames if other.get('t1') is None else _frames(other['t1'])
            if a0 <= t1 < a1: shown = True
            elif a1 <= t1: ended = True
        cues.append(P.fx(t1, 'aura_off', role) if ended and not shown else P.fx(t1, 'aura_on', role, 0, 4))
    return cues


def _is_victim_chest(value):
    return value is None or isinstance(value, dict) and value.get('actor') == 'victim' and not any(value.get('offset', (0, 0, 0)))


def _cues(rows, plan_frames, warn):
    out = []; legacy = {}
    def at(t):
        frame = _frames(t)
        if frame >= plan_frames:
            warn(f'a cue at t {t} lies after the plan and was moved to its last frame'); frame = plan_frames-2
        return frame
    for row in rows:
        kind = row.get('cue')
        if kind == 'hit':
            if row.get('on', 'victim') != 'victim':
                warn('a hit on somebody other than the victim is left out'); continue
            if row.get('heavy'): warn('hit "heavy" has no separate look in the game yet (use hitstop and shake)')
            out.append(P.hit(at(row['t']), row['by'], int(row.get('bone', 31)), float(row.get('share', 0))))
        elif kind == 'sfx': out.append(P.sfx(at(row['t']), int(row['id']), row.get('role', 'victim')))
        elif kind == 'voice':
            name = row.get('kind', 'exert')
            if name not in ('exert', 'shout'): raise P.PlanError(f'Unknown voice kind {name!r}')
            if 'slot' in row: warn('voice "slot" is ignored: name the technique call per character ("named")')
            line = row.get('line')
            if line is None and 'named' not in row:
                # an older plan's cue: a generic line instead of the old fixed exertion / technique slot
                line = LEGACY_SHOUT if name == 'shout' else LEGACY_EXERT[legacy.get(row['role'], 0)]
                legacy[row['role']] = 1-legacy.get(row['role'], 0)
            named = (row.get('named') or {}).get(DISC) or {}
            if not line and not named: continue     # a call this disc's cast does not have: silence
            out.append(P.voice(at(row['t']), row['role'], 1 if name == 'shout' else 0, int(line or 0),
                               sorted((int(c), int(n)) for c, n in named.items()), int(row.get('speaker', 0))))
        elif kind == 'shake': out.append(P.shake(at(row['t']), float(row['strength']), max(1, _frames(row['frames']))))
        elif kind == 'hitstop': out.append(P.hitstop(at(row['t']), max(1, _frames(row['frames']))))
        elif kind == 'flash':
            if row.get('silhouette'): warn('flash "silhouette" is not applied in the game yet')
            out.append(P.flash(at(row['t']), _color(row.get('color')), float(row.get('peak', .25)),
                               max(2, _frames(row.get('frames', 18)))))
        elif kind == 'aura':
            if row.get('color') is not None:
                warn('aura "color": each fighter shows its own aura colour (character-keyed, so it follows the fighter '
                     'through a role swap); an arbitrary colour is not available')
            out.append(P.aura(at(row['t0']), row['role'], True))
            if row.get('powerup') is not None: out.extend(_powerup(row, plan_frames))
            if row.get('t1') is not None and _frames(row['t1']) < plan_frames: out.append(P.aura(at(row['t1']), row['role'], False))
        elif kind == 'vanish':
            mode = row.get('mode', 'out')
            if mode not in ('out', 'in'): raise P.PlanError(f'Unknown vanish mode {mode!r}')
            out.append(P.vanish(at(row['t']), row['role'], mode == 'out'))
        elif kind == 'beam':
            fire, stop = _frames(row['fire']), min(_frames(row['stop']), plan_frames)
            charge = None if row.get('charge') is None else _frames(row['charge'])
            scale = row.get('scale', 1.)
            if isinstance(scale, (list, tuple)):
                if len(scale) == 2 and all(isinstance(v, (int, float)) for v in scale): scale = [(fire, scale[0]), (stop-2, scale[1])]
                else: scale = [(_frames(t), s) for t, s in scale]
            # "look": "own": the beam's own charge emitter and colours (no plan glow, no plan colour); "end": "native":
            # at its stop the beam plays its own end (END_TAIL frames at most, inside the plan) instead of going at once
            own = row.get('look') == 'own'
            ended = min(stop+_frames(END_TAIL), plan_frames) if row.get('end') == 'native' and stop < plan_frames else None
            out.extend(P.beam(row['role'], charge, fire, stop, scale, color=None if own else row.get('color'),
                              glow=_glow(row.get('charge_bones'), warn), size=float(row.get('charge_size') or 0.),
                              own=own, ended_at=ended))
            out.extend(_charge_flare(row, rows, plan_frames))
            aim = row.get('aim'); bone = _muzzle(row, warn)
            # "fusion_hands": true: a hand muzzle on the fusion model's hands (a hidden kid's own beam, fired by the fusion)
            if row.get('fusion_hands') and bone in P.MUZZLE.values(): bone |= 0x100
            # "technique_slot": 2..4: the source fighter's own technique of that slot plays this beam (the real-beam
            # system's own-slot route, for this cue only): bits 25..27 of the aim spot word
            if row.get('technique_slot') is not None:
                if row['technique_slot'] not in (2, 3, 4) or bone is None:
                    raise P.PlanError('A beam technique_slot is 2, 3 or 4, on a beam with a muzzle')
                bone |= row['technique_slot'] << 9
            if aim is None and not _is_victim_chest(row.get('to')): aim, travel = row['to'], 0
            else: travel = _frames(row.get('travel', 6)) if aim is not None else 0
            if aim is not None or bone is not None:
                out.append(P.beam_aim(min(fire, charge if charge is not None else fire), row['role'],
                                      _target(aim, warn) if aim is not None else None, travel,
                                      bool(row.get('through', False)), None if bone is None else int(bone), fire))
        elif kind == 'burst' and row.get('small'):
            out.extend(_small_burst(row, rows, plan_frames, warn))
        elif kind == 'burst':
            radius = float(row.get('radius', 0.) or 0.)
            out.append(P.burst(at(row['t']), float(row.get('share', 0)), radius=radius,
                               where=None if row.get('at') is None else _target(row['at'], warn)))
        elif kind == 'crash' and row.get('dust'):
            # "dust": the size of the game's ground dust ring (1 = the default): from a low close camera the full
            # ring stands in front of the shot as a grey wall
            out.append(P.fx(at(row['t']), 'crash', row.get('role', 'victim'), 0, _bits(float(row['dust']))))
        elif kind == 'crash': out.append(P.crash(at(row['t']), row.get('role', 'victim')))
        elif kind == 'aura_off':
            # The fighter's own ki aura (a powered-up enemy's, which the plan never asked for) put out from `t` to the
            # end of the scene; "fade": true lets it die down instead of going at once.
            out.append(P.fx(at(row['t']), 'aura_off', row.get('role', 'victim'), 0 if row.get('fade') else 1))
        elif kind == 'hold':
            out.append(P.hold_cue(at(row['t0']), row['by'], row['on'], min(_frames(row['t1']), plan_frames)))
        elif kind == 'trail':
            if row.get('color') is not None: warn('trail "color": the game\'s body trails keep their native colour')
            t1 = min(_frames(row['t1']), plan_frames)
            if t1 > _frames(row['t0']):
                out.append(P.trail(at(row['t0']), row['role'], t1))
                # an attacker's dash: its own aura at burst strength round it
                if (P._role(row['role']) != P.VICTIM and t1-_frames(row['t0']) >= DASH_SHELL_MIN
                        and not _own_glow(row['role'], _frames(row['t0']), t1, rows)):
                    out.extend(_dash_aura(row['role'], at(row['t0']), t1, rows, plan_frames))
        elif kind == 'grip':
            t1 = min(_frames(row['t1']), plan_frames)
            if t1 > _frames(row['t0']): out.append(P.grip(at(row['t0']), row['by'], row['on'], t1))
        elif kind == 'attach':
            t1 = min(_frames(row['t1']), plan_frames)
            if t1 > _frames(row['t0']):
                at_spec = row.get('at', 17)
                at_bone = 127 if at_spec == 'hands' else int(at_spec)
                out.append(P.attach_cue(at(row['t0']), row['role'], row['to'], int(row['bone']), at_bone, t1,
                                        max(1, _frames(row.get('ease_in', 2))), max(1, _frames(row.get('release', 8))),
                                        P._point(row.get('offset', (0., 0., 0.)), 'offset')))
        elif kind == 'nelson':
            # The solver's own numbers (armpit, lock, retighten, peek, side) are baked into the provider's data
            # (tag_plan_nelson_data); the game needs the window and the two fighters.
            import tag_plan_nelson_data as nelson
            if (int(row['t0']), int(row['t1'])) != tuple(nelson.CUE):
                raise P.PlanError(f'cue "nelson" {row["t0"]}..{row["t1"]}: the baked hold covers {nelson.CUE[0]}..{nelson.CUE[1]} '
                                  '(bake it again for a new timing)')
            out.append(P.nelson(at(row['t0']), row['holder'], row['victim'], min(_frames(row['t1']), plan_frames)))
        elif kind == 'weapon':
            t1 = min(_frames(row['t1']), plan_frames)
            if t1 > _frames(row['t0']): out.append(P.weapon(at(row['t0']), row['role'], t1))
        elif kind == 'face':
            t1 = min(_frames(row['t1']), plan_frames)
            if t1 > _frames(row['t0']): out.append(P.expression(at(row['t0']), row['role'], row['expr'], t1))
        elif kind == 'look':
            t1 = min(_frames(row['t1']), plan_frames)
            if t1 > _frames(row['t0']): out.append(P.look(at(row['t0']), row['role'], _target(row['at'], warn), t1))
        elif kind == 'speedlines':
            warn('cue "speedlines" is left out: the native ray pool (4 tasks for the whole battle) is not used by plans')
        elif kind == 'sphere':
            out.extend(_sphere(row, plan_frames, warn, rows))
        elif kind == 'shockwave':
            out.extend(_shockwave(row, plan_frames, warn))
        else: warn(f'unknown cue {kind!r} is left out')
    voices = _voice_rules([c for c in out if c.verb == 'voice'], warn)
    return [c for c in out if c.verb != 'voice' or c in voices]


def _voice_rules(cues, warn):
    """No spam and no talking over each other: one fighter (role and speaker) at most every VOICE_GAP plan frames
    and never the same line twice in a row; two lines start at least VOICE_APART frames apart. A cue that breaks
    a rule is left out (with a warning); returns the cues kept."""
    last, kept = {}, []
    for cue in sorted(cues, key=lambda c: c.at):
        kind, line, named, speaker = cue.args
        who = (cue.role, speaker)
        lines = {line} | {n for _, n in named}
        if kept and cue.at - kept[-1].at < _frames(VOICE_APART):
            warn(f'voice line at t {cue.at/2:g} is left out: it would start with the one at t {kept[-1].at/2:g}')
            continue
        if who in last:
            at, previous = last[who]
            if cue.at - at < _frames(VOICE_GAP):
                warn(f'voice line at t {cue.at/2:g} is left out: the same fighter spoke at t {at/2:g} (1.5 s apart)')
                continue
            if previous & lines - {0}:
                warn(f'voice line at t {cue.at/2:g} is left out: the same line as at t {at/2:g}')
                continue
        last[who] = (cue.at, lines)
        kept.append(cue)
    return kept


def _muzzle(row, warn):
    """A beam's `muzzle`: where its first drawn point sits. "auto" (default): between the hands when they are
    together, else the hand nearer the target; "mid", "right", "left", "tips" (right fingertip), "tips_left";
    "marker": the clip's bone marker `from_bone` (31 / 45 / 54) as before."""
    name = row.get('muzzle', 'auto')
    if name == 'marker':
        bone = row.get('from_bone')
        if bone not in (None, 31, 45, 54): raise P.PlanError(f'Invalid beam marker {bone!r}')
        return bone
    if name not in P.MUZZLE: raise P.PlanError(f'Unknown beam muzzle {name!r}')
    return P.MUZZLE[name]


def _small_burst(row, rows, plan_frames, warn):
    """A small burst (`"small": true`: a ki blast popping on the enemy): its share as a quiet hit by the shooter (the
    hit sound, no melee spark: nothing strikes at the shooter's hand), the pop as the game's own ki blast explosion
    on the fighter it reaches (a soft sphere in its colour anywhere else). The plan's at most four big bursts stay
    free for finishers."""
    t = row['t']; share = float(row.get('share', 0)); radius = float(row.get('radius', 4.) or 4.)
    frames = max(3, int(row.get('frames', 9)))
    shooter = None
    for s in rows:
        keys = s.get('at') if s.get('cue') == 'sphere' else None
        if isinstance(keys, list) and keys and isinstance(keys[0], list) and keys[-1][0] == t:
            first = keys[0][1]
            if isinstance(first, dict) and first.get('actor') in ('lead', 'partner'): shooter = first['actor']
    if shooter is None:
        beams = [s.get('role') for s in rows if s.get('cue') == 'beam' and s.get('role') in ('lead', 'partner')]
        shooter = beams[0] if beams else 'partner'
    at = row.get('at') or {'actor': 'victim', 'bone': 17}
    color = row.get('color') or (255, 220, 140)
    core = tuple(min(255, int(c*.5+128)) for c in color)
    cues = [P.hit(_frames(t), shooter, P.QUIET, share)] if share else []
    t1 = min(_frames(t+frames), plan_frames)
    spot = P.target(_target(at, warn))
    if spot[0] != P.NO_ROLE and spot[1] == 17 and not any(spot[2]) and _frames(t) < plan_frames:
        scale = min(POP_SCALE_MAX, max(POP_SCALE_MIN, radius/POP_SCALE_UNIT))
        cues.append(P.fx(_frames(t), 'burst', spot[0], 0, _bits(scale), 1))
    elif _frames(t) < t1:
        cues.append(P.sphere(_frames(t), t1, [(_frames(t), _target(at, warn))],
                             [(_frames(t), radius*.12), (_frames(t+frames/3.), radius*.5), (t1, 0.)],
                             color, core, 2.4, soft=True))
    return cues


def _glow(bones, warn):
    """`charge_bones` of a beam -> where its charge glow sits (tag_plan.GLOW_*)."""
    if bones is None: return P.GLOW_AUTO
    names = sorted(str(b) for b in bones)
    table = {('31',): P.GLOW_RIGHT, ('45',): P.GLOW_LEFT, ('31', '45'): P.GLOW_BOTH, ('mid',): P.GLOW_MID, (): P.GLOW_NONE}
    if tuple(names) in table: return table[tuple(names)]
    warn(f'beam "charge_bones" {bones!r}: only the palms (31, 45) or "mid" glow in the game; the pose decides')
    return P.GLOW_AUTO


RING_DIM, RING_GLOW, RING_START = .5, 2.6, .2
END_TAIL = 30   # beam "end": "native": plan frames (30 a second) its own end may play after its stop, then it is ended
GROUND_REACH, GROUND_DIM = .4, .35   # a ground ring (no "air"): its glow reaches this share of the radius, dimmer


def _shockwave(row, plan_frames, warn):
    """An air ring. The plan player has no ring shape: the game shows one soft glowing ball (tag_plan.sphere,
    soft) whose halo grows from RING_START of `radius` to `radius` over `frames`, in the ring's colour dimmed by
    RING_DIM so that it reads as a pulse of light and not as a second explosion. It faces the camera: `normal`
    is not used."""
    t0 = _frames(row['t']); t1 = min(t0+max(2, _frames(row.get('frames', 10))), plan_frames)
    if not t0 < t1: return []
    warn('cue "shockwave" is drawn as a growing soft glow that faces the camera (no ring shape; "normal" is not used)')
    radius = float(row.get('radius', 10.))
    color = tuple(int(c*RING_DIM) for c in row.get('color', (255, 240, 160)))
    if not row.get('air'):
        # A ring along the ground: as a glow of its full radius it stands on the terrain as a lit dome, and from a
        # low close camera (inside it) it fills the picture as a flat-topped wall. It stays a low puff of light.
        radius *= GROUND_REACH; color = tuple(int(c*GROUND_DIM) for c in row.get('color', (255, 240, 160)))
    return [P.sphere(t0, t1, [(t0, _target(row['at'], warn))],
                     [(t0, radius*RING_START/RING_GLOW), (t1, radius/RING_GLOW)], color, color, RING_GLOW, soft=True)]


def _sphere(row, plan_frames, warn, rows):
    """A glowing ball, drawn by the plan player as itself (tag_plan.sphere): keys of points and sizes as written.
    A two-key ball from one fighter to another (an energy blast) also shakes the camera lightly on arrival; a small
    one from an attacker's bone is flown as that fighter's own ki blast (the ball is drawn only where the game
    cannot), and pops on the fighter it reaches unless the plan gives it a small burst of its own there."""
    at, radius = row.get('at'), row.get('radius', 10.)
    if isinstance(at, list) and at and isinstance(at[0], list) and len(at[0]) == 2 and (isinstance(at[0][1], dict) or isinstance(at[0][1], list)):
        keys = [(_frames(t), _target(spec, warn)) for t, spec in at]
    else:
        keys = [(_frames(row['t0']), _target(at, warn))]
    radii = [(_frames(t), float(v)) for t, v in radius] if isinstance(radius, list) else [(_frames(row['t0']), float(radius))]
    t0, t1 = _frames(row['t0']), min(_frames(row['t1']), plan_frames)
    if not t0 < t1: warn('cue "sphere" without a time is left out'); return []
    tracked = [spec for _, spec in at] if len(keys) == 2 and isinstance(at, list) and isinstance(at[0], list) else []
    thrown = len(tracked) == 2 and all(isinstance(s, dict) and 'actor' in s for s in tracked) and tracked[0]['actor'] != tracked[1]['actor']
    blast = None
    if (thrown and tracked[0]['actor'] in ('lead', 'partner') and not row.get('soft') and keys[0][0] == t0
            and keys[0][0] < keys[1][0] and max(v for _, v in radii) <= BLAST_RADIUS):
        blast = tracked[0]['actor']
    cues = [P.sphere(t0, t1, keys, radii, row.get('color', (170, 220, 255)), row.get('core', (235, 250, 255)),
                     float(row.get('glow', 2.2)), soft=bool(row.get('soft', False)), blast=blast)]
    if thrown:
        cues.append(P.shake(min(_frames(at[1][0]), plan_frames-2), .7, 6))
        popped = any(r.get('cue') == 'burst' and r.get('small') and r.get('t') == at[1][0] for r in rows)
        spot = P.target(keys[1][1])
        if blast and not popped and spot[0] != P.NO_ROLE and spot[1] == 17 and not any(spot[2]) and keys[1][0] < plan_frames:
            cues.append(P.fx(keys[1][0], 'burst', spot[0], 0, _bits(POP_SCALE_AUTO), 1))
    return cues


def _sphere_as_beam(row, plan_frames, warn, rows):
    """(Stage 2's substitute, kept for reference; not used.)"""
    keys = row.get('at') or []
    tracked = [(t, spec) for t, spec in keys if isinstance(spec, dict) and 'actor' in spec]
    fixed = [(t, spec) for t, spec in keys if not isinstance(spec, dict)]
    if len(keys) == 2 and len(tracked) == 2 and tracked[0][1]['actor'] != tracked[1][1]['actor']:
        return _blast(row, plan_frames, warn)
    if not tracked or not fixed:
        warn('cue "sphere" without a tracked and a free part is left out'); return []
    owner = tracked[0][1]['actor']
    if any(r.get('cue') == 'beam' and r.get('role') == owner for r in rows):
        warn('cue "sphere": its owner already fires a beam; the sphere is left out'); return []
    t0, throw, end = row.get('t0', tracked[0][0]), fixed[0][0], min(row.get('t1', keys[-1][0]), keys[-1][0])
    charge, fire, stop = _frames(t0), _frames(throw), min(_frames(end), plan_frames)
    if not charge < fire < stop: warn('cue "sphere" has no usable charge / throw / end'); return []
    warn('cue "sphere": the game substitutes the owner\'s charge glow over its head, then a beam from the detach point '
         'onto the victim (no ball, no size keys)')
    # where the free path comes closest to its lowest point: the travel of the beam's tip
    # the tip arrives where the free path turns straight down (the sphere reaching the victim)
    arrive = next(t for t, spec in fixed if abs(spec[2]-fixed[-1][1][2]) < 5. and abs(spec[0]-fixed[-1][1][0]) < 5.)
    travel = max(2, _frames(arrive) - fire)
    cues = P.beam(owner, charge, fire, stop, 1.5)
    cues.append(P.beam_muzzle(charge, owner, _target(tracked[0][1], warn)))
    cues.append(P.beam_muzzle(fire, owner, _target(fixed[0][1], warn)))
    cues.append(P.beam_aim(fire, owner, P.Track(P.VICTIM, 17, (0., 0., 0.)), travel, True, None, fire))
    return cues


def _blast(row, plan_frames, warn):
    """A small energy blast stand-in (a sphere travelling from an attacker's bone to another fighter) -> the closest
    private effect: a short beam of that attacker from that bone whose tip travels to the target in the sphere's time,
    then stops, with a light shake on arrival. The fighter's ordinary ki-blast projectile is not spawned."""
    (t0, src), (t1, dst) = row['at']
    owner = src['actor']; fire, stop = _frames(t0), min(_frames(row.get('t1', t1)), plan_frames)
    if P._role(owner) == P.VICTIM or not fire < stop: warn('a blast "sphere" without an attacker is left out'); return []
    warn('cue "sphere" (energy blast): a short beam of the owner from its bone to the target (no ki-blast projectile)')
    cues = P.beam(owner, None, fire, stop, .35)
    cues.append(P.beam_aim(fire, owner, _target(dst, warn), max(2, _frames(t1)-fire), False,
                           int(src.get('bone', 31)) if int(src.get('bone', 31)) in (31, 45, 54) else None, fire))
    cues.append(P.shake(min(_frames(t1), plan_frames-2), .7, 6))
    return cues


def _target(value, warn):
    """A beam aim / burst point: {"actor", "bone", "offset"}, {"mid": [...]} (its first fighter) or a fixed point."""
    if isinstance(value, dict):
        offset = P._point(value.get('offset', (0., 0., 0.)), 'offset')
        if 'actor' in value: return P.Track(P._role(value['actor']), int(value.get('bone', 17)), offset)
        if 'mid' in value and value['mid']:
            warn('a beam aim / burst point between fighters is taken at the first of them')
            return P.Track(P._role(value['mid'][0]), int(value.get('bone', 17)), offset)
        raise P.PlanError(f'Invalid target {value!r}')
    return P._point(value, 'target point')


def _rewrite_role(obj, src='fusion', dst='lead'):
    if isinstance(obj, dict): return {k: _rewrite_role(v, src, dst) for k, v in obj.items()}
    if isinstance(obj, list): return [_rewrite_role(v, src, dst) for v in obj]
    return dst if obj == src else obj


def _to_donor_seg(seg, chara, first=False):
    blend = 0 if first else seg.blend
    if seg.kind == 'donor':
        return P.Segment(seg.at, 'donor', seg.anim, seg.bank, seg.start, seg.end, seg.duration, seg.contact,
                         seg.speed, seg.loop, blend, seg.lock_root, None, seg.mesh_entry, seg.fit, seg.flip,
                         seg.hit, seg.rel_start, seg.rel_end, seg.provider, seg.limbs)
    if isinstance(seg.anim, str):
        raise P.PlanError(f'fusion segment at {seg.at}: beam alias {seg.anim!r} must be explicit on PS2')
    return P.Segment(seg.at, 'donor', int(seg.anim), chara, seg.start, seg.end, seg.duration, seg.contact,
                     seg.speed, seg.loop, blend, seg.lock_root, None, seg.mesh_entry, seg.fit, seg.flip,
                     seg.hit, seg.rel_start, seg.rel_end, seg.provider, seg.limbs)


def _splice_fusion(data, frames, by_role, cast, warn):
    """If the plan contains a `fusion` fighter, splice its window [t0, t1) into `lead` as donor segments and roots."""
    fus_specs = [f for f in data.get('fighters', ()) if f.get('role') == 'fusion']
    cues_raw = list(data.get('cues', ()))
    cam_raw = data.get('camera', ())
    if not fus_specs:
        return 0, 0, 0, cam_raw, cues_raw
    if len(fus_specs) > 1: raise P.PlanError('At most one fusion fighter is allowed')
    fus_spec = fus_specs[0]
    fus_chara = int(fus_spec.get('character') or (cast or {}).get('fusion') or 0)
    if not 0 < fus_chara < 250: raise P.PlanError('fusion fighter requires a valid character id in cast.fusion')
    swaps = [c for c in cues_raw if c.get('cue') == 'swap']
    if len(swaps) != 2: raise P.PlanError('A fusion plan requires two swap cues')
    t0, t1 = _frames(swaps[0]['t']), _frames(swaps[1]['t'])
    if not 0 <= t0 < t1 <= frames: raise P.PlanError('Invalid fusion swap window')
    # the fusion's lines are spoken with its own character's voice (the role becomes the lead's row below)
    cues_raw = [dict(c, speaker=fus_chara) if c.get('cue') == 'voice' and c.get('role') == 'fusion' else c
                for c in cues_raw]
    cues_raw = _rewrite_role([c for c in cues_raw if c.get('cue') != 'swap'])
    cam_raw = _rewrite_role(cam_raw)
    fus_segs = _segments(fus_spec, P.LEAD, frames, warn, fus_chara)
    fus_roots = _root(fus_spec, P.LEAD, warn)
    mid_segs = [_to_donor_seg(s, fus_chara, i == 0) for i, s in enumerate(s for s in fus_segs if t0 <= s.at < t1)]
    if not mid_segs: raise P.PlanError('fusion fighter has no segments in the swap window')
    lead_actor = by_role[P.LEAD]
    pre_segs = [s for s in lead_actor.clips if s.at < t0]
    post_segs = [P.Segment(s.at, s.kind, s.anim, s.bank, s.start, s.end, s.duration, s.contact, s.speed,
                           s.loop, 0 if i == 0 else s.blend, s.lock_root, s.fallback, s.mesh_entry, s.fit,
                           s.flip, s.hit, s.rel_start, s.rel_end, s.provider, s.limbs)
                 for i, s in enumerate(s for s in lead_actor.clips if s.at >= t1)]
    # Evaluate fusion root at t0/t1 if no explicit key sits there, keeping cut=True on entry and cut=False at exit.
    fus_dummy = P.Plan('_fus_tmp', frames, (P.Actor(fus_segs, fus_roots), lead_actor, by_role[P.VICTIM]),
                       (P.Cam(0, (0., 0., 10.), (0., 0., 0.)),), (P.hit(0, P.LEAD, P.QUIET, 1.),), yaw_wrap=False)

    def plain_yaw(frame):
        # Plan.root() wraps yaw into [-180, 180) while these keys interpolate as plain numbers (yaw_wrap=False): a
        # key yaw of 180 came back as -180 at the swap and the next 180 key turned the fusion a full circle.
        keys = fus_dummy.actors[P.LEAD].root; a, b, e = fus_dummy._span(keys, frame)
        yaw = fus_dummy._yaw(P.LEAD, keys, a, frame)
        if b is not None: yaw += (fus_dummy._yaw(P.LEAD, keys, b, frame)-yaw)*e
        return math.degrees(yaw)
    pre_roots = [k for k in lead_actor.root if k.at < t0]
    at_t0 = [k for k in fus_roots if k.at == t0]
    if at_t0:
        k = at_t0[-1]
        mid_first = P.Key(t0, k.pos, k.yaw, k.pitch, k.roll, k.ease, k.arc, True, k.floor)
    else:
        x, y, z, yaw, pitch, roll, w = fus_dummy.root(P.LEAD, float(t0))
        mid_first = P.Key(t0, (x, P.FLOOR if w > .5 else y, z), plain_yaw(float(t0)), math.degrees(pitch),
                          math.degrees(roll), 'linear', 0., True)
    mid_roots = [mid_first] + [k for k in fus_roots if t0 < k.at < t1]
    at_t1 = [k for k in fus_roots if k.at == t1]
    if at_t1:
        k = at_t1[0]
        mid_last = P.Key(t1, k.pos, k.yaw, k.pitch, k.roll, k.ease, k.arc, False, k.floor)
    else:
        x, y, z, yaw, pitch, roll, w = fus_dummy.root(P.LEAD, float(t1))
        mid_last = P.Key(t1, (x, P.FLOOR if w > .5 else y, z), plain_yaw(float(t1)), math.degrees(pitch),
                         math.degrees(roll), 'linear', 0., False)
    post_roots = []
    for i, k in enumerate(k for k in lead_actor.root if k.at >= t1):
        post_roots.append(P.Key(k.at, k.pos, k.yaw, k.pitch, k.roll, k.ease, k.arc, True, k.floor) if i == 0 else k)
    by_role[P.LEAD] = P.Actor(pre_segs + mid_segs + post_segs, pre_roots + mid_roots + [mid_last] + post_roots)
    return fus_chara, t0, t1, cam_raw, cues_raw


def load(source):
    """source: a path, JSON text or an already parsed dict. Returns (Plan, warnings)."""
    if isinstance(source, dict): data = source
    elif isinstance(source, (str, Path)) and Path(str(source)).suffix == '.json': data = json.loads(Path(source).read_text(encoding='utf-8'))
    else: data = json.loads(source)
    warnings = []
    def warn(text):
        if text not in warnings: warnings.append(text)
    if data.get('fps', FPS) != FPS: raise P.PlanError('Plan files use the 30 fps clock')
    frames = _frames(data['frames']); by_role = {}; cast = data.get('cast') or {}
    for spec in data.get('fighters', ()):
        role_name = spec.get('role')
        if role_name == 'fusion': continue
        role = P._role(role_name)
        if role in by_role: raise P.PlanError(f'Two fighters for role {role_name!r}')
        by_role[role] = P.Actor(_segments(spec, role, frames, warn, cast.get(role_name)), _root(spec, role, warn))
    if set(by_role) != {0, 1, 2}: raise P.PlanError('A plan has the fighters lead, partner and victim')
    fus_chara, fus_start, fus_end, cam_raw, cues_raw = _splice_fusion(data, frames, by_role, cast, warn)
    for key in data:
        if key not in PREVIZ_ONLY: warn(f'unknown top-level field {key!r} is ignored')
    lens = data.get('lens') == 'dolly'
    if 'lens' in data and not lens: warn(f'"lens": {data["lens"]!r} is not known (only "dolly")')
    plan = P.Plan(str(data.get('name', 'plan')), frames, [by_role[r] for r in range(3)],
                  _camera(cam_raw, warn, lens),
                  _cues(cues_raw, frames, warn), ground_y=float(data.get('ground_y', P.DEFAULT_GROUND)),
                  clearance=float(data.get('clearance', 0.)), ending=data.get('ending', 'fall'),
                  revision=int(data.get('revision', 1)), yaw_wrap=False,
                  fusion_chara=fus_chara, fusion_start=fus_start, fusion_end=fus_end)
    return plan, warnings
