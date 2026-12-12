"""Tag attack plans: the data one scene is written in, and its reference evaluators.

A plan describes one whole tag attack, from the dash contact to the hand-back, on one clock. The guest
player (tag_plan_engine) samples it on the disc's actor tick (30 Hz; 25 Hz on the European disc);
tag_plan_compile turns a plan into the tables that player reads. Authors write plans as JSON files
(PLAN-SCHEMA, loaded by tag_plan_json); the classes below are what such a file becomes, and can also be
built directly from Python. Nothing here touches a disc or the emulator.

Clock: this module counts SOURCE FRAMES, 60 per second (the unit of clip frames and of today's tables);
the JSON schema's `t` is 30 per second, so frame = 2*t. A native clip plays 2 clip frames per 30 Hz update,
that is one clip frame per source frame.

Space (the game's own): X/Z horizontal, Y DOWN (up is negative), a fighter's root is at its feet. Positions
are relative to the scene anchor: the victim's spot at the dash contact, staged `ground_y` above the terrain
under it. +Z points from the victim toward the lead; at frame 0 the victim is at the origin facing +Z and
the lead about 8 units in front of it with yaw 180. Yaw 0 faces +Z, facing = (sin yaw, 0, cos yaw); degrees.

Roles: 0 lead (the fighter whose dash connected), 1 partner, 2 victim.
"""
from dataclasses import dataclass
import math
import struct

FPS = 60
LEAD, PARTNER, VICTIM = 0, 1, 2
ROLE_NAMES = ('lead', 'partner', 'victim')
ROLES = {name: index for index, name in enumerate(ROLE_NAMES)}
MAX_FRAMES = 1800            # 30 s; the damage scheduler refuses a phase clock above 1000 ticks
MAX_BEAM_FRAMES = 590        # a private emitter lives at most ten seconds
DEFAULT_BLEND = 8            # source frames (the schema's default of 4 output frames)
DEFAULT_GROUND = 160.        # the stage floor below the anchor, in plan units
# Own-bank animations by name, for plans written in Python: (id, loops). Any id 0..413 may be given as a
# number instead. Clips whose root bone travels are usable too: a locked root removes that travel.
OWN = {
    'stand': (0, True), 'hover': (38, True), 'dash': (25, True), 'dash_stop': (26, False),
    'ascend': (43, True), 'descend': (44, True), 'land': (45, False), 'rise': (47, True), 'dive': (50, True),
    'charge_start': (52, False), 'charge': (53, True), 'power_up': (54, False),
    'win': (386, False), 'win_hold': (387, True), 'clash': (364, True), 'vanish': (246, False),
}
# The fighter's own beam technique, whatever slot its reviewed profile uses (tag_rush_pose_profiles): the
# offsets are from its firing-loop clip. A fighter with only the generic clash stance holds that stance.
BEAM_ALIASES = {'beam_start': -3, 'beam_charge': -2, 'beam_release': -1, 'beam_windup': -1, 'beam_fire': 0,
                'beam_end': 3,
                # The same technique block's aim-down layers (+14): the "aimdown:" provider of the schema.
                'aimdown:start': 11, 'aimdown:charge': 12, 'aimdown:release': 13, 'aimdown:fire': 14}
# Clip providers that become donor clips (tag_plan_providers): 'special' = the Goku + Piccolo hold clips,
# 'android' = Android 17's paired clips and 18's helper poses with contact events.
PROVIDERS = ('special', 'android')
# Own-bank ids the plan schema names (the same in every bank).
SIMPLE_NAMES = {'flight_idle': 38, 'victory': 386, 'charge': 53, 'charge_start': 52}
# contact_fit: the striking limb ends this far from the target, bodies stay this far apart, and the root
# is never shifted further than the cap (the offline animatic's numbers).
FIT_GAP, FIT_BODY_GAP, FIT_CAP = 3., 5.5, 14.
# Striking limb end by the hit event's body-part mask bit (measured offline, previz/MOVES.md).
NODE_LIMB = {0x80: 21, 0x100: 21, 0x400: 35, 0x800: 35, 0x1000: 35, 0x4: 11, 0x8: 11, 0x10: 11, 0x2: 15, 0x20: 15}
# Reviewed donors for an own-bank strike whose own clip cannot be used: Goku (End), then Android 17.
STRIKE_DONORS = (3, 101)
# Nominal heights of bones above the root for a donor-sized fighter, used where a tracked point has to be
# known offline (checks, the pack's extent) and for more than two tracked bones in one camera sample.
BONE_HEIGHT = {0: 0., 1: 0., 2: -6.7, 3: -6.7, 17: -9., 47: -11.5}
DEFAULT_BONE_HEIGHT = -9.
PARTS = {'root': 0, 'hip': 3, 'chest': 17, 'head': 47, 'right_hand': 31, 'left_hand': 45}
EASES = ('linear', 'smooth', 'in', 'out', 'hold')
REVIEWED_SOUNDS = (21, 24, 30, 31, 51, 71, 73)   # tag_rush_audio: bank 0 ids that passed review
FX_VERBS = ('aura_on', 'aura_off', 'vanish_out', 'vanish_in', 'burst', 'crash', 'voice_shout', 'trail',
            'dash_on', 'dash_off', 'blast')
QUIET = 59                   # a hit's bone: no spark (a ki blast's pop: the hit sound and the damage share only)
ENDINGS = ('fall', 'slam', 'stand', 'down')
FLOOR = 'floor'
# A clip `start` at or above this means "the clip's last frame" (a held end pose), whatever its length.
CLIP_END = 1e6


class PlanError(ValueError):
    """The plan cannot be played as written."""


def _role(value):
    index = ROLES.get(value, value)
    if type(index) is not int or not 0 <= index < 3: raise PlanError(f'Unknown role {value!r}')
    return index


def _point(value, what='point'):
    if (not isinstance(value, (tuple, list)) or len(value) != 3
            or not all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in value)):
        raise PlanError(f'Invalid {what}: {value!r}')
    return tuple(float(v) for v in value)


def ease(name, u):
    u = max(0., min(1., u))
    if name == 'linear': return u
    if name == 'smooth': return u*u*(3.-2.*u)
    if name == 'in': return u*u
    if name == 'out': return 1.-(1.-u)*(1.-u)
    if name == 'hold': return 0. if u < 1. else 1.
    raise PlanError(f'Unknown easing {name!r}')


def up(height):
    """A height above the anchor as the game's Y (down is positive)."""
    return -float(height)


# ------------------------------------------------------------------------------------------ clip segments

@dataclass(frozen=True)
class Segment:
    """One stretch of a fighter's pose track, from plan frame `at` to the next segment.

    kind 'own': animation `anim` of the fighter's OWN bank (a number, or a BEAM_ALIASES name);
    kind 'donor': animation `anim` of character `bank`'s bank, retargeted.
    The clip runs from source frame `start` to `end` (None = its last frame) over `duration` plan frames,
    then holds; without a duration it runs at `speed` clip frames per plan frame. `contact`: plan frames
    after `at` on which the clip's own first hit event must land (wind-up before it, follow-through after).
    loop: wrap inside start..end instead of holding. blend: plan frames of cross-fade from the pose shown
    before (0 = snap). lock_root: remove the clip's own root-bone travel (the root keys move fighters).
    fallback: own only, the own animation shown when this one is missing (then the fighter's idle).
    fit: with contact, the role whose body the striking limb must reach: the root is shifted so the limb
    ends FIT_GAP from it at the contact, eased in over the wind-up and out over the next segment."""
    at: int
    kind: str
    anim: object
    bank: int = None
    start: float = 0.
    end: float = None
    duration: float = None
    contact: float = None
    speed: float = 1.
    loop: bool = False
    blend: int = DEFAULT_BLEND
    lock_root: bool = True
    fallback: int = None
    mesh_entry: int = None
    fit: int = None
    # flip: the body turned 180 deg about the root while this clip plays (clips authored facing backwards).
    # hit: K (1-based) when `start` / `end` count from the clip's K-th hit event ("hitK+N" frame names);
    # rel_start / rel_end say which of the two are such offsets. provider: a derived donor clip's source.
    flip: bool = False
    hit: int = 0
    rel_start: bool = False
    rel_end: bool = False
    provider: str = None
    limbs: tuple = ()


def own(at, anim, *, start=0., end=None, duration=None, contact=None, speed=1., loop=None,
        blend=DEFAULT_BLEND, lock_root=True, fallback=None, fit=None):
    """The actor's own bank animation: a name from OWN, SIMPLE_NAMES or BEAM_ALIASES, or an id."""
    loops = False
    if isinstance(anim, str) and anim in OWN: anim, loops = OWN[anim]
    elif isinstance(anim, str) and anim in SIMPLE_NAMES: anim = SIMPLE_NAMES[anim]
    elif isinstance(anim, str) and anim not in BEAM_ALIASES: raise PlanError(f'Unknown own animation {anim!r}')
    if isinstance(fallback, str): fallback = OWN[fallback][0]
    return Segment(int(at), 'own', anim, None, float(start), None if end is None else float(end),
                   None if duration is None else float(duration), None if contact is None else float(contact),
                   float(speed), loops if loop is None else bool(loop), int(blend), bool(lock_root), fallback,
                   None, None if fit is None else _role(fit))


def donor(at, bank, anim, *, start=0., end=None, duration=None, contact=None, speed=1., loop=False,
          blend=DEFAULT_BLEND, lock_root=True, mesh_entry=None, fit=None):
    """A clip of another fighter's bank (it must pass the topology rules), retargeted to the actor."""
    return Segment(int(at), 'donor', int(anim), int(bank), float(start), None if end is None else float(end),
                   None if duration is None else float(duration), None if contact is None else float(contact),
                   float(speed), bool(loop), int(blend), bool(lock_root), None, mesh_entry,
                   None if fit is None else _role(fit))


def hold(at, kind_segment, frame):
    """The same clip as `kind_segment`, frozen on one source frame."""
    s = kind_segment
    return Segment(int(at), s.kind, s.anim, s.bank, float(frame), float(frame), None, None, 0., False,
                   s.blend, s.lock_root, s.fallback, s.mesh_entry)


# ------------------------------------------------------------------------------------------ roots

@dataclass(frozen=True)
class Key:
    """A root keyframe. pos = (x, y, z); y may be FLOOR (the terrain under that x/z). The move INTO this
    key uses its `ease`; `arc` lifts the path by that many units half way; cut=True teleports on this
    frame instead. yaw in degrees, face(...) to keep turning toward something, None = as the key before.
    pitch/roll in degrees tilt the whole body. floor 0..1: the share of a numeric y measured from the terrain under
    the fighter instead of the anchor (1: y is the height above the real ground there, e.g. a flip over a slope)."""
    at: int
    pos: tuple
    yaw: object = None
    pitch: float = 0.
    roll: float = 0.
    ease: str = 'linear'
    arc: float = 0.
    cut: bool = False
    floor: float = 0.


@dataclass(frozen=True)
class Face:
    target: object
    offset: float = 0.


def face(target, offset=0.):
    """Turn toward a role or a point, every sample."""
    return Face(_point(target) if isinstance(target, (tuple, list)) else _role(target), float(offset))


def key(at, pos, yaw=None, *, pitch=0., roll=0., ease='linear', arc=0., cut=False, floor=0.):
    x, y, z = pos
    if y != FLOOR: y = float(y)
    _point((x, 0. if y == FLOOR else y, z), 'root position')
    floor = float(floor)
    if not 0. <= floor <= 1.: raise PlanError('A root key\'s floor share is 0..1')
    return Key(int(at), (float(x), y, float(z)), yaw, float(pitch), float(roll), ease, float(arc), bool(cut), floor)


@dataclass(frozen=True)
class Actor:
    clips: tuple
    root: tuple

    def __post_init__(self):
        object.__setattr__(self, 'clips', tuple(_flat(self.clips)))
        object.__setattr__(self, 'root', tuple(self.root))


# ------------------------------------------------------------------------------------------ camera

@dataclass(frozen=True)
class Track:
    """A point that follows a fighter's bone as it is posed in the game, plus `offset` in anchor axes
    (rel=True: the offset turns with the fighter's authored yaw instead)."""
    role: int
    bone: int = 17
    offset: tuple = (0., 0., 0.)
    rel: bool = False


@dataclass(frozen=True)
class Mid:
    a: object
    b: object
    t: float = .5
    offset: tuple = (0., 0., 0.)


def at(role, offset=(0., 0., 0.), *, bone='chest', rel=False):
    bone = PARTS.get(bone, bone)
    if type(bone) is not int or not 0 <= bone <= 58: raise PlanError(f'Unknown bone {bone!r}')
    return Track(_role(role), bone, _point(offset, 'offset'), bool(rel))


def mid(a, b, t=.5, offset=(0., 0., 0.)):
    """A point between two points or fighters (role names are accepted), plus `offset`."""
    def spec(value): return at(value) if isinstance(value, (str, int)) else value
    return Mid(spec(a), spec(b), float(t), _point(offset, 'offset'))


NATIVE_LENS = 40.          # the game's battle camera field of view, degrees
DOLLY_RANGE = (.3, 2.5)    # a lens dolly moves the eye at most this much nearer / farther (as the native PC player)


@dataclass(frozen=True)
class Cam:
    """A camera keyframe: the eye and what it looks at (points, at(...) or mid(...)). The move INTO this
    key uses its `ease`; cut=True jumps instead. roll in degrees. fit: how far a half-width split view may
    pull back to keep the shot's width (1 = wide shot, 0 = keep a close-up close). lens: the key's field of view
    in degrees, played as a dolly along the line to the look point (0 = the native lens, no dolly)."""
    at: int
    eye: object
    look: object
    roll: float = 0.
    fit: float = 1.
    ease: str = 'linear'
    cut: bool = False
    lens: float = 0.


def cam(at, eye, look, *, roll=0., fit=1., ease='smooth'):
    return Cam(int(at), eye, look, float(roll), float(fit), ease, False)


def cut(at, eye, look, *, roll=0., fit=1.):
    return Cam(int(at), eye, look, float(roll), float(fit), 'linear', True)


# ------------------------------------------------------------------------------------------ cues

@dataclass(frozen=True)
class Cue:
    at: int
    verb: str
    role: int = VICTIM
    args: tuple = ()


def hit(at, role, bone=31, share=0.):
    """Impact spark at the attacker's bone, the hit sound, and `share` of the damage budget (the shares
    of all hits and the burst are normalised)."""
    return Cue(int(at), 'hit', _role(role), (int(bone), float(share)))


def sfx(at, sound, role=VICTIM):
    return Cue(int(at), 'sfx', _role(role), (int(sound),))


def voice(at, role, kind=0, line=0, named=(), character=0):
    """One of the fighter's own voice lines (the game's character voice files, line 40..99 of the shared voice table).
    kind: the face it goes with (0 exertion, 1 shout). line: the line played (0: none). named: ((character, line),
    ...): a technique's own call (lines 83..92), played instead of `line` when the speaker is one of these characters.
    character: the speaker when it is not the role's own fighter (a fusion standing in for the lead; 0 = own)."""
    line, character = int(line), int(character)
    if line and not 40 <= line <= 99: raise PlanError(f'voice line {line} is not a character voice line (40..99)')
    named = tuple((int(c), int(n)) for c, n in named)
    for c, n in named:
        if not 0 <= c < 255 or not 83 <= n <= 92: raise PlanError(f'invalid technique call {(c, n)!r}')
    if not 0 <= character < 255: raise PlanError(f'invalid voice character {character}')
    return Cue(int(at), 'voice', _role(role), (int(kind), line, named, character))


# Charge glow placement (beam_charge argument): from the pose (the palms' midpoint when they are together, else the
# right palm), right palm, left palm, both palms, between the palms, none.
GLOW_AUTO, GLOW_RIGHT, GLOW_LEFT, GLOW_BOTH, GLOW_MID, GLOW_NONE = range(6)


def rgb(color):
    """(r, g, b) 0..255 -> the guest's colour word r | g << 8 | b << 16 (0 = none given)."""
    if color is None: return 0
    r, g, b = (int(v) for v in color)
    if not all(0 <= v <= 255 for v in (r, g, b)): raise PlanError(f'Invalid colour {color!r}')
    return r | g << 8 | b << 16 or 0x010101


def beam(role, charge_at, fire_at, stop_at, scale=1., color=None, glow=GLOW_AUTO, size=0., own=False, ended_at=None):
    """One private beam from an attacker's posed hand (or mouth) to the victim's chest. charge_at None =
    no charge glow. scale: a number or [(frame, scale), ...] keys (linear in between). color: (r, g, b) of the beam
    and its charge glow (None: the fighter's profile colour). glow: where the charge glow sits (GLOW_*), size: its
    final radius (0: grows with the beam's scale like the animatic's). own: the beam's own look (its own charge
    emitter instead of the plan's glow, no plan colour). ended_at: the beam is only asked to end at stop_at and plays
    its own end until ended_at, where it is ended at once (None: ended at once at stop_at). Returns cues."""
    role = _role(role)
    if role == VICTIM: raise PlanError('Beams run from an attacker to the victim')
    if glow not in range(6) or not 0. <= float(size) <= 40.: raise PlanError('Invalid charge glow')
    cues = []; word = 0 if own else rgb(color); mine = (1,) if own else ()
    if ended_at is not None and not int(stop_at) < int(ended_at): raise PlanError('A beam ends after its stop')
    if charge_at is not None:
        cues.append(Cue(int(charge_at), 'beam_charge', role, (int(stop_at), int(fire_at), word, int(glow), float(size))+mine))
    cues.append(Cue(int(fire_at), 'beam_fire', role, (int(stop_at), charge_at is not None, word)+mine))
    if ended_at is None: cues.append(Cue(int(stop_at), 'beam_stop', role))
    else: cues.extend((Cue(int(stop_at), 'beam_stop', role, (1,)), Cue(int(ended_at), 'beam_stop', role)))
    keys = [(int(fire_at), float(scale))] if isinstance(scale, (int, float)) else [(int(f), float(s)) for f, s in scale]
    if not keys or keys != sorted(keys) or any(not .05 <= s <= 4. for _, s in keys):
        raise PlanError('Beam scale keys must be in frame order, each 0.05..4')
    first = int(charge_at if charge_at is not None else fire_at)
    cues.append(Cue(min(first, keys[0][0]), 'beam_scale', role, (keys[0][1], keys[0][1], 0)))
    for (f0, s0), (f1, s1) in zip(keys, keys[1:]):
        cues.append(Cue(f0, 'beam_scale', role, (s0, s1, f1-f0)))
    return cues


NO_ROLE = 3                  # a target spec that is a fixed point of the scene, not a fighter's bone
# Beam muzzles at the hands (beam_aim from_bone values 1..6; 31 / 45 / 54 are the clip's bone markers):
MUZZLE = dict(right=1, left=2, mid=3, tips=4, tips_left=5, auto=6)


def target(spec, default_bone=17):
    """A point spec (Track, or a fixed point in anchor axes) as (role or NO_ROLE, bone, offset)."""
    if spec is None: return (VICTIM, default_bone, (0., 0., 0.))
    if isinstance(spec, Track): return (spec.role, spec.bone, tuple(spec.offset))
    return (NO_ROLE, 0, _point(spec, 'target point'))


def burst(at, share=0., role=VICTIM, radius=0., where=None):
    """The finishing explosion with its share of the damage budget: at `where` (a target spec; default the
    chest of `role`), sized by `radius` (0 = the effect's default size)."""
    spot = target(where) if where is not None else (_role(role), 17, (0., 0., 0.))
    return Cue(int(at), 'burst', spot[0] if spot[0] != NO_ROLE else VICTIM, (float(share), float(radius), spot))


def beam_aim(at, role, aim, travel=12, through=False, from_bone=None, fire=None):
    """Where a beam of `role` points from its fire on: the tip reaches `aim` (a target spec) in `travel`
    source frames (0 = at once) and, with `through`, keeps going to twice that length. from_bone: the
    muzzle: MUZZLE values 1..6 (a point at the hands from the posed fingers), or the clip's bone marker 31 / 45 / 54;
    None = the effect's own choice of marker."""
    role = _role(role)
    if role == VICTIM: raise PlanError('Beams run from an attacker')
    delay = 0 if fire is None else int(fire)-int(at)
    if delay < 0: raise PlanError('A beam aim is set before its beam fires')
    return Cue(int(at), 'beam_aim', role, (target(aim), int(travel), bool(through), from_bone, delay))


def beam_muzzle(at, role, where):
    """From `at` on, the beam (or charge glow) of `role` starts at `where` (a target spec) instead of a hand."""
    role = _role(role)
    if role == VICTIM: raise PlanError('Beams run from an attacker')
    return Cue(int(at), 'beam_muzzle', role, (target(where),))


SOFT = 1 << 24               # sphere core word flag: no opaque core (a glow the fighters stay visible through)


def sphere(t0, t1, at, radius, color=(170, 220, 255), core=(235, 250, 255), glow=2.2, soft=False, blast=None):
    """A glowing ball (the Spirit Bomb, energy blasts, a held or thrown ball) from t0 to t1: `at` = [(frame, target
    spec), ...] linear between the evaluated points (before the first key at the first, after the last at the last);
    `radius` = [(frame, plan units), ...] linear. The plan player draws it as a world-space additive billboard: a core
    of 0.82 radius in `core`, a halo out to `glow` x radius in `color`. soft: never the opaque core big spheres
    get (coloured auras, a comet's glow, streaks). blast: the attacker whose energy blast a two-key ball from its
    bone to another point is: the game then flies that fighter's own ki blast along it (the fx verb `blast`) and
    draws the ball only where it cannot."""
    if blast is not None and (_role(blast) == VICTIM or len(at) != 2): raise PlanError('A blast leaves an attacker and has two keys')
    keys = tuple((int(f), target(spec)) for f, spec in at); radii = tuple((int(f), float(v)) for f, v in radius)
    if not keys or not radii or not int(t0) < int(t1): raise PlanError('A sphere needs a place, a size and a time')
    if any(b[0] < a[0] for a, b in zip(keys, keys[1:])) or any(b[0] < a[0] for a, b in zip(radii, radii[1:])):
        raise PlanError('Sphere keys must be in frame order')
    if any(not 0. <= v <= 400. for _, v in radii) or not 1. <= float(glow) <= 4.: raise PlanError('Invalid sphere size')
    return Cue(int(t0), 'sphere', VICTIM if blast is None else _role(blast),
               (int(t1), keys, radii, rgb(color), rgb(core) | (SOFT if soft else 0), float(glow)))


def hold_cue(t0, by, on, t1):
    """These two bodies may touch from t0 to t1 (grabs): the overlap guard leaves that pair alone."""
    a, b = _role(by), _role(on)
    if a == b: raise PlanError('A hold names two different fighters')
    return Cue(int(t0), 'hold', a, (b, int(t1)))


EXPRESSIONS = ('clip', 'shout', 'strain', 'pain', 'dazed', 'defeated', 'smile', 'surprised', 'talk', 'lip', 'neutral')


def expression(t0, role, expr, t1):
    """An explicit facial expression for a fighter from t0 to t1 (overrides the default rules)."""
    if expr not in EXPRESSIONS: raise PlanError(f'Unknown expression {expr!r}')
    return Cue(int(t0), 'face_cue', _role(role), (expr, int(t1)))


def look(t0, role, where, t1):
    """The fighter's head turns toward `where` (a target spec) from t0 to t1, eased and limited."""
    return Cue(int(t0), 'look', _role(role), (target(where), int(t1)))


def trail(t0, role, t1):
    """Dash trails behind a fast fighter from t0 to t1 (the game's own body trails; needs the effect verbs)."""
    return Cue(int(t0), 'trail', _role(role), (int(t1),))


def grip(t0, by, on, t1):
    """`by` holds `on` (a full nelson): from t0 to t1 the holder is moved so his clasped hands sit at the back of
    the held fighter's neck, whatever their sizes."""
    a, b = _role(by), _role(on)
    if a == b: raise PlanError('A grip names two different fighters')
    return Cue(int(t0), 'grip', a, (int(t1), b))


NELSON_LEAD = 24        # source frames before t0 at which the `nelson` cue row runs (body class picked, clips set)


def nelson(t0, holder, victim, t1):
    """The approved full nelson: from t0 to t1 `holder` rides `victim`'s chest (his root is placed from the held
    fighter's live chest bone every tick, by the table baked from the offline solver for the victim's body class);
    after t1 the last offset stays. The cue row runs NELSON_LEAD source frames early: it measures the victim and
    points both `nelson:` segments at that class's clips before they start."""
    a, b = _role(holder), _role(victim)
    if a == b: raise PlanError('A nelson names two different fighters')
    return Cue(max(0, int(t0)-NELSON_LEAD), 'nelson', a, (int(t0), int(t1), b))


def attach_cue(t0, role, to, bone, at_bone, t1, ease_in=2, release=8, offset=(0., 0., 0.)):
    """Pin `role`'s bone `bone` onto `to`'s bone `at_bone` (127 = hands midpoint) during t0..t1."""
    a, b = _role(role), _role(to)
    if a == b: raise PlanError('An attach cue names two different fighters')
    return Cue(int(t0), 'attach', a, (b, int(bone), int(at_bone), int(t1), int(ease_in), int(release), _point(offset, 'offset')))


def weapon(t0, role, t1):
    """A weapon user's weapon stays drawn from t0 to t1 (the next clip after the window puts it away, natively)."""
    return Cue(int(t0), 'weapon', _role(role), (int(t1),))


def shake(at, strength, frames):
    """Shake the scene camera: `strength` units at first, fading out over `frames`."""
    return Cue(int(at), 'shake', VICTIM, (float(strength), int(frames)))


def hitstop(at, frames):
    """Freeze poses, roots and the camera path for `frames` (sound, beams, shake and flashes go on)."""
    return Cue(int(at), 'hitstop', VICTIM, (int(frames),))


def flash(at, color=0xFFFFFF, peak=.25, frames=36, rise=None):
    """A full-view flash of 0xRRGGBB in every view that shows the scene."""
    return Cue(int(at), 'flash', VICTIM, (int(color), float(peak), int(frames), None if rise is None else int(rise)))


def fx(at, name, role=VICTIM, a1=0, a2=0, a3=0):
    """Call an effect verb of tag_fx_verbs for that fighter. A verb that is not installed, or refuses,
    is skipped; the scene goes on."""
    if name not in FX_VERBS: raise PlanError(f'Unknown effect verb {name!r}')
    return Cue(int(at), 'fx', _role(role), (name, a1, a2, a3))


def aura(at, role, on=True, level=0.):
    """The fighter's own ki aura on or off. level: 0 = the verb's default strength, else up to 2."""
    if not 0. <= level <= 2.: raise PlanError('An aura level lies in 0..2')
    return fx(at, 'aura_on' if on else 'aura_off', role, struct.unpack('<I', struct.pack('<f', level))[0] if on else 0)


def vanish(at, role, out=True): return fx(at, 'vanish_out' if out else 'vanish_in', role)
def crash(at, role=VICTIM): return fx(at, 'crash', role)


# ------------------------------------------------------------------------------------------ the plan

def _flat(items):
    out = []
    for item in items:
        if isinstance(item, (list, tuple)) and not isinstance(item, (Segment, Key, Cam, Cue)): out.extend(_flat(item))
        else: out.append(item)
    return out


@dataclass(frozen=True)
class Plan:
    """name; frames (source frames, even); actors: lead, partner, victim; camera keys; cues.
    ground_y: where the stage floor is below the anchor (the scene is staged that far above the terrain
    under the anchor; a FLOOR key and the clamps always use the real terrain). clearance: how far above
    the terrain every root stays, except on its way to or from a FLOOR key.
    ending: 'fall' hands a hurt victim to the game's own fall, 'slam' to its slam-into-the-ground fall,
    'stand' to its idle, 'down' (a victim already lying on the ground) to its lying action at rest;
    attackers always return to their own idle."""
    name: str
    frames: int
    actors: tuple
    camera: tuple
    cues: tuple = ()
    ground_y: float = DEFAULT_GROUND
    clearance: float = 0.
    ending: str = 'fall'
    revision: int = 1
    yaw_wrap: bool = True        # False: yaw keys interpolate as plain numbers (the JSON schema's rule)
    fusion_chara: int = 0
    fusion_start: int = 0
    fusion_end: int = 0

    def __post_init__(self):
        object.__setattr__(self, 'actors', tuple(self.actors))
        object.__setattr__(self, 'camera', tuple(sorted(_flat(self.camera), key=lambda k: k.at)))
        object.__setattr__(self, 'cues', tuple(sorted(_flat(self.cues), key=lambda c: c.at)))
        self.validate()

    # -------------------------------------------------------------------------------------- checks
    def validate(self):
        if type(self.frames) is not int or self.frames % 2 or not 12 <= self.frames <= MAX_FRAMES:
            raise PlanError(f'A plan lasts an even number of source frames, 12..{MAX_FRAMES}')
        if len(self.actors) != 3 or not all(isinstance(a, Actor) for a in self.actors):
            raise PlanError('A plan has exactly three actors: lead, partner, victim')
        if self.ending not in ENDINGS: raise PlanError('Unknown ending')
        if not (0. <= self.ground_y <= 600. and 0. <= self.clearance <= self.ground_y):
            raise PlanError('ground_y is 0..600 units and the clearance at most that')
        if self.fusion_chara:
            if type(self.fusion_chara) is not int or not 0 < self.fusion_chara < 250:
                raise PlanError('Invalid fusion character')
            if not (0 <= self.fusion_start < self.fusion_end <= self.frames):
                raise PlanError('Invalid fusion window')
        for role, actor in enumerate(self.actors):
            who = ROLE_NAMES[role]
            if not actor.clips or actor.clips[0].at != 0: raise PlanError(f'{who}: the first clip starts at frame 0')
            for a, b in zip(actor.clips, actor.clips[1:]):
                if not a.at < b.at: raise PlanError(f'{who}: clip segments must be in frame order (frame {b.at})')
            for index, seg in enumerate(actor.clips):
                where = f'{who}: clip at frame {seg.at}'
                if not isinstance(seg, Segment) or not 0 <= seg.at < self.frames: raise PlanError(f'{where}: outside the plan')
                if seg.kind not in ('donor', 'own') or not 0 <= seg.blend <= 120: raise PlanError(f'{where}: invalid kind or blend')
                if seg.kind == 'own':
                    if isinstance(seg.anim, str):
                        if seg.anim not in BEAM_ALIASES: raise PlanError(f'{where}: unknown own animation {seg.anim!r}')
                        if role == VICTIM: raise PlanError(f'{where}: the victim has no beam pose')
                    elif type(seg.anim) is not int or not 0 <= seg.anim < 414: raise PlanError(f'{where}: own ids are 0..413')
                elif type(seg.anim) is not int or type(seg.bank) is not int or seg.bank < 0:
                    raise PlanError(f'{where}: a donor clip names a character and an animation')
                values = [seg.start, seg.speed]+[v for v in (seg.end, seg.duration, seg.contact) if v is not None]
                if not all(math.isfinite(v) for v in values) or (seg.start < 0 and not seg.rel_start) or abs(seg.speed) > 16.:
                    raise PlanError(f'{where}: invalid timing')
                if seg.end is not None and seg.end < 0 and not seg.rel_end: raise PlanError(f'{where}: invalid end frame')
                if (seg.rel_start or seg.rel_end) and not 1 <= seg.hit <= 8: raise PlanError(f'{where}: "hitK" counts 1..8')
                if seg.duration is not None and seg.duration <= 0: raise PlanError(f'{where}: a duration is positive')
                if seg.contact is not None:
                    if seg.duration is None or not 0 <= seg.contact <= seg.duration or seg.loop:
                        raise PlanError(f'{where}: contact needs a duration and lies inside it')
                    if isinstance(seg.anim, str): raise PlanError(f'{where}: a beam pose has no contact')
                if seg.loop and seg.end is not None and seg.end <= seg.start: raise PlanError(f'{where}: a loop runs forwards')
                if seg.fit is not None and (seg.contact is None or seg.fit == role or not 0 <= seg.fit < 3):
                    raise PlanError(f'{where}: a fitted strike has a contact and reaches another fighter')
            if not actor.root or actor.root[0].at != 0: raise PlanError(f'{who}: the first root key is at frame 0')
            previous = None
            for k in actor.root:
                if not isinstance(k, Key) or not 0 <= k.at <= self.frames or k.ease not in EASES:
                    raise PlanError(f'{who}: invalid root key at frame {getattr(k, "at", "?")}')
                if previous is not None and not (previous.at < k.at or previous.at == k.at and k.cut):
                    raise PlanError(f'{who}: root keys must be in frame order (frame {k.at})')
                if isinstance(k.yaw, Face) and k.yaw.target == role: raise PlanError(f'{who}: cannot face itself')
                if not (k.yaw is None or isinstance(k.yaw, (Face, int, float))): raise PlanError(f'{who}: invalid yaw')
                if k.pos[1] != FLOOR and not math.isfinite(k.pos[1]): raise PlanError(f'{who}: invalid height')
                previous = k
            if actor.root[0].yaw is None: raise PlanError(f'{who}: the first root key needs a yaw')
        if not self.camera or self.camera[0].at != 0: raise PlanError('The first camera key is at frame 0')
        for a, b in zip(self.camera, self.camera[1:]):
            if a.at == b.at and not b.cut: raise PlanError(f'Two camera keys on frame {b.at} (the second must be a cut)')
        for c in self.camera:
            if not isinstance(c, Cam) or not 0 <= c.at <= self.frames or c.ease not in EASES or not 0. <= c.fit <= 1.:
                raise PlanError('Invalid camera key')
            for spec in (c.eye, c.look): self._check_point(spec)
        beams = {0: [], 1: []}
        for cue in self.cues:
            if not isinstance(cue, Cue) or not (0 <= cue.at < self.frames or cue.verb == 'beam_stop' and cue.at == self.frames):
                raise PlanError(f'Cue outside the plan: {cue!r}')
            if cue.verb == 'sfx' and cue.args[0] not in REVIEWED_SOUNDS:
                raise PlanError(f'Sound {cue.args[0]} has not been reviewed for tag attacks')
            if cue.verb == 'hit' and (cue.role == VICTIM or not 0 <= cue.args[0] <= QUIET or not 0. <= cue.args[1]):
                raise PlanError('A hit names an attacker, one of its bones (0..58, or QUIET) and a share')
            if cue.verb == 'burst' and not 0. <= cue.args[0]: raise PlanError('Invalid burst share')
            if cue.verb == 'shake' and not (0. < cue.args[0] <= 40. and 1 <= cue.args[1] <= 600): raise PlanError('Invalid shake')
            if cue.verb == 'hitstop' and not 1 <= cue.args[0] <= 60: raise PlanError('A hitstop lasts 1..60 source frames')
            if cue.verb == 'flash':
                color, peak, frames, rise = cue.args
                if not (0 <= color <= 0xFFFFFF and 0. < peak <= 1. and 2 <= frames <= 600 and (rise is None or 0 <= rise < frames)):
                    raise PlanError('Invalid flash')
            if cue.verb == 'hold' and not (cue.role != cue.args[0] and 0 <= cue.args[0] < 3 and cue.at <= cue.args[1] <= self.frames):
                raise PlanError('A hold names two fighters and ends after it starts')
            if cue.verb in ('face_cue', 'look') and not cue.at < cue.args[1] <= self.frames:
                raise PlanError(f'A {cue.verb} window ends after it starts, inside the plan')
            if cue.verb in ('trail', 'weapon', 'grip') and not cue.at < cue.args[0] <= self.frames:
                raise PlanError('A trail ends after it starts, inside the plan')
            if cue.verb == 'nelson' and not (cue.at <= cue.args[0] < cue.args[1] <= self.frames and 0 <= cue.args[2] < 3
                                             and cue.args[2] != cue.role):
                raise PlanError('A nelson names two fighters and ends after it starts, inside the plan')
            if cue.verb == 'sphere':
                if not cue.at < cue.args[0] <= self.frames: raise PlanError('A sphere ends after it starts, inside the plan')
                for _, spot in cue.args[1]:
                    if not 0 <= spot[0] <= NO_ROLE or not 0 <= spot[1] <= 58: raise PlanError('Invalid sphere point')
            if cue.verb == 'beam_aim':
                spot, travel, _, bone, _ = cue.args
                if cue.role == VICTIM or not 0 <= travel <= 600 or (bone if bone is None else bone & 0xFF) not in (None, 31, 45, 54, *MUZZLE.values()) or not 0 <= spot[1] <= 58:
                    raise PlanError('Invalid beam aim')
            if cue.verb in ('beam_charge', 'beam_fire', 'beam_stop'): beams[cue.role].append(cue)
        for role, rows in beams.items():
            live = None
            for cue in rows:
                if cue.verb == 'beam_stop': live = None; continue
                stop = cue.args[0]
                if cue.verb == 'beam_charge' or (cue.verb == 'beam_fire' and not cue.args[1]):
                    if live is not None: raise PlanError(f'{ROLE_NAMES[role]}: one beam at a time')
                    if not cue.at < stop <= self.frames or stop-cue.at > MAX_BEAM_FRAMES:
                        raise PlanError(f'A beam lasts at most {MAX_BEAM_FRAMES} source frames, inside the plan')
                    live = stop
                elif live != stop: raise PlanError('A beam fires between its charge and its stop')
        if sum(1 for c in self.cues if c.verb == 'burst') > 4: raise PlanError('At most four bursts per plan')
        if not self.damage_shares(): raise PlanError('A plan needs at least one hit or a burst with a damage share')
        if sum(1 for c in self.cues if c.verb == 'hitstop') > 32: raise PlanError('Too many hitstops')
        for frame in range(0, self.frames+1, 2): self.camera_nominal(frame)

    def _check_point(self, spec):
        if isinstance(spec, Track):
            if not 0 <= spec.role < 3 or not 0 <= spec.bone <= 58: raise PlanError('Invalid tracked point')
        elif isinstance(spec, Mid):
            self._check_point(spec.a); self._check_point(spec.b)
        else: _point(spec, 'camera point')

    # -------------------------------------------------------------------------------------- roots
    def _span(self, keys, frame):
        """(key a, key b or None, eased fraction): the keys around `frame`; a cut key holds a until it."""
        index = 0
        for i, k in enumerate(keys):
            if k.at <= frame: index = i
        a = keys[index]
        if index+1 == len(keys): return a, None, 0.
        b = keys[index+1]
        if getattr(b, 'cut', False): return a, None, 0.
        return a, b, ease(b.ease, (frame-a.at)/(b.at-a.at))

    def root(self, role, frame):
        """(x, y, z, yaw, pitch, roll, floor weight); angles in radians. The world height is
        y scaled + floor weight * (terrain under the fighter, measured from the anchor)."""
        keys = self.actors[role].root; a, b, e = self._span(keys, frame)
        def part(k): return (k.pos[0], 0. if k.pos[1] == FLOOR else k.pos[1], k.pos[2], 1. if k.pos[1] == FLOOR else k.floor)
        x, y, z, w = part(a)
        yaw = self._yaw(role, keys, a, frame); pitch, roll = math.radians(a.pitch), math.radians(a.roll)
        if b is not None:
            bx, by, bz, bw = part(b)
            x += (bx-x)*e; y += (by-y)*e; z += (bz-z)*e; w += (bw-w)*e
            y -= b.arc*4.*e*(1.-e)
            other = self._yaw(role, keys, b, frame)
            yaw += (((other-yaw+math.pi) % (2*math.pi)-math.pi) if self.yaw_wrap else other-yaw)*e
            pitch += (math.radians(b.pitch)-pitch)*e; roll += (math.radians(b.roll)-roll)*e
        return (x, y, z, (yaw+math.pi) % (2*math.pi)-math.pi, pitch, roll, w)

    def _yaw(self, role, keys, k, frame):
        index = next(i for i, other in enumerate(keys) if other is k)
        while keys[index].yaw is None: index -= 1
        rule = keys[index].yaw
        if not isinstance(rule, Face): return math.radians(rule)
        own = self.position(role, frame)
        target = rule.target if isinstance(rule.target, tuple) else self.position(rule.target, frame)
        dx, dz = target[0]-own[0], target[2]-own[2]
        if dx*dx+dz*dz < 1e-6: return math.radians(rule.offset)
        return math.atan2(dx, dz)+math.radians(rule.offset)

    def position(self, role, frame):
        """The root on that frame over the nominal stage floor (FLOOR = ground_y)."""
        keys = self.actors[role].root; a, b, e = self._span(keys, frame)
        def point(k): return (k.pos[0], self.ground_y if k.pos[1] == FLOOR else k.pos[1]+k.floor*self.ground_y, k.pos[2])
        p = point(a)
        if b is None: return p
        q = point(b)
        return (p[0]+(q[0]-p[0])*e, p[1]+(q[1]-p[1])*e-b.arc*4.*e*(1.-e), p[2]+(q[2]-p[2])*e)

    # -------------------------------------------------------------------------------------- camera
    def _terms(self, spec, frame):
        """A point as (fixed part xyz, {(role, bone): weight}): the fixed part is an anchor position for
        the share that tracks nothing and an offset for the tracked share."""
        if isinstance(spec, Track):
            ox, oy, oz = spec.offset
            if spec.rel:
                yaw = self.root(spec.role, frame)[3]; c, s = math.cos(yaw), math.sin(yaw)
                ox, oz = ox*c+oz*s, oz*c-ox*s
            return (ox, oy, oz), {(spec.role, spec.bone): 1.}
        if isinstance(spec, Mid):
            (a, wa), (b, wb) = self._terms(spec.a, frame), self._terms(spec.b, frame)
            return self._mix(a, wa, b, wb, spec.t, spec.offset)
        return _point(spec), {}

    @staticmethod
    def _mix(a, wa, b, wb, t, offset=(0., 0., 0.)):
        fixed = tuple(p*(1.-t)+q*t+o for p, q, o in zip(a, b, offset)); weights = {}
        for source, scale in ((wa, 1.-t), (wb, t)):
            for bone, weight in source.items():
                if weight*scale: weights[bone] = weights.get(bone, 0.)+weight*scale
        return fixed, weights

    def camera_at(self, frame):
        """((eye fixed, eye weights), (look fixed, look weights), roll in radians, fit)."""
        a, b, e = self._span(self.camera, frame)
        eye, look, roll, fit = self._terms(a.eye, frame), self._terms(a.look, frame), math.radians(a.roll), a.fit
        if b is not None:
            eye = self._mix(*eye, *self._terms(b.eye, frame), e)
            look = self._mix(*look, *self._terms(b.look, frame), e)
            roll += (math.radians(b.roll)-roll)*e; fit += (b.fit-fit)*e
        return eye, look, roll, fit

    def lens_at(self, frame):
        """The camera's field of view at `frame` in degrees (NATIVE_LENS where a key gives none), as the native
        PC player takes it: key a's lens, eased toward key b's when b gives one."""
        a, b, e = self._span(self.camera, frame)
        fov = a.lens if a.lens > 1. else NATIVE_LENS
        if b is not None and b.lens > 1.: fov += (b.lens-fov)*e
        return fov

    def dolly_at(self, frame):
        """How far the eye moves along its line to the look point so the subject keeps the size the key's lens
        gives it on the game's own lens: tan(fov / 2) / tan(NATIVE_LENS / 2), within DOLLY_RANGE; 0 for a plan
        without lenses (its camera is played as authored)."""
        if not any(k.lens > 1. for k in self.camera): return 0.
        k = math.tan(math.radians(self.lens_at(frame))/2.)/math.tan(math.radians(NATIVE_LENS)/2.)
        return min(DOLLY_RANGE[1], max(DOLLY_RANGE[0], k))

    def nominal(self, terms, frame):
        """Where such a point is for donor-sized fighters standing upright over the nominal floor."""
        fixed, weights = terms; point = list(fixed)
        for (role, bone), weight in weights.items():
            x, y, z = self.position(role, frame)
            for axis, value in enumerate((x, y+BONE_HEIGHT.get(bone, DEFAULT_BONE_HEIGHT), z)): point[axis] += weight*value
        return tuple(point)

    def camera_nominal(self, frame):
        eye, look, roll, fit = self.camera_at(frame)
        eye, look = self.nominal(eye, frame), self.nominal(look, frame)
        if math.dist(eye, look) < 1.: raise PlanError(f'Frame {frame}: the camera is inside what it looks at')
        return eye, look, roll, fit

    # -------------------------------------------------------------------------------------- other
    def segment(self, role, frame):
        return max((s for s in self.actors[role].clips if s.at <= frame), key=lambda s: s.at)

    def damage_shares(self):
        """((frame, cumulative weight of 10000), ...): hits and the burst in frame order, normalised."""
        merged = {}
        for c in self.cues:
            if c.verb == 'hit': merged[c.at] = merged.get(c.at, 0.)+c.args[1]
            elif c.verb == 'burst': merged[c.at] = merged.get(c.at, 0.)+c.args[0]
        rows = [(f, s) for f, s in sorted(merged.items()) if s > 0.]
        total = sum(s for _, s in rows)
        if total <= 0.: return ()
        out, running = [], 0.
        for frame, share in rows:
            running += share; out.append((frame, min(10000, int(round(10000*running/total)))))
        out[-1] = (out[-1][0], 10000)
        return tuple(out)

    def hidden(self, role, frame):
        """Whether the fighter is vanished (between a vanish out and its vanish in) on that frame."""
        state = False
        for cue in self.cues:
            if cue.at > frame: break
            if cue.verb == 'fx' and cue.role == role and cue.args[0] in ('vanish_out', 'vanish_in'):
                state = cue.args[0] == 'vanish_out'
        return state

    def extent(self):
        """(largest horizontal distance of any root from the anchor, highest rise above it). A vanished fighter's
        parking spot does not count: it is not seen, and the arena fit must not shrink the scene for it."""
        radius = high = 0.
        for role in range(3):
            for frame in range(0, self.frames+1, 2):
                if self.hidden(role, frame): continue
                x, y, z = self.position(role, frame)
                radius = max(radius, math.hypot(x, z)); high = max(high, -y)
        return radius, high
