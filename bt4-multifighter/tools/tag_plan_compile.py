"""Compile tag attack plans (tag_plan) into the guest tables the plan player reads.

One pack holds every plan-driven variant of a match: a header indexed by the variant enum, one record per
plan, its sampled root and camera tables (one row per actor tick of the selected disc: 30 Hz, or 25 Hz on
the European disc), its clip tracks and cue schedule, the conditioned donor clips (each source animation
once, whatever the number of segments or plans that use it) and the donor bind models for retargeting.
Own-bank segments need no clip data: the fighter's own animation bank is already in the match.

Everything is derived from the plan data and the selected disc; the installer rebuilds the pack and
compares it byte for byte before a match may use a cached copy (tag_rush_install.review_playtest_assets).
"""
import hashlib
import math
import struct

import tag_plan as plan_format

MAGIC = 0x324B5054          # 'TPK2'
PLAN_MAGIC = 0x4E4C5054     # 'TPLN'
REVISION = 5                # layout of everything below
SLOTS = 32                  # variant enum values the header can index
ROOT_ROW, CAMERA_ROW, SEGMENT_ROW, CUE_ROW = 20, 56, 80, 32
HEADER_SIZE = 16+4*SLOTS
# Header: magic, revision, actor Hz, slots, then one plan pointer per variant enum (0: not plan-driven).
H = dict(magic=0, revision=4, hz=8, slots=12, plans=16)
# Plan record.
P = dict(magic=0, frames=4, ticks=8, samples=12, flags=16, roots=20, camera=32, tracks=36, counts=48,
         cues=60, cue_count=64, radius=68, clearance=72, ground=76, high=80, digest=84, limbs=88, fusion=92)
PLAN_SIZE = 96
SLAM, STAND = 2, 4
# Root row: x, y, z (floats), then 16-bit yaw, pitch, roll and floor weight.
RR = dict(x=0, y=4, z=8, yaw=12, pitch=14, roll=16, floor=18)
# Camera row: per point a fixed part (floats) and three tracked bones (16-bit id = role | bone << 8 and
# 16-bit weight), then 16-bit cos and sin of the roll, the split-view fit and the lens dolly (factor * 4096, 0 = none).
CR = dict(eye=0, look=12, eye_bones=24, look_bones=36, cos=48, sin=50, fit=52, lens=54)
TRACKED = 3
# 16-bit fields: an angle is (radians + pi) * 32768 / pi; a weight is value * 32768; cos/sin are (value + 1) * 32767.
ANGLE_UNIT, WEIGHT_UNIT, TRIG_UNIT = math.pi/32768., 1./32768., 1./32767.


def angle16(radians):
    return int(round(((radians+math.pi) % (2*math.pi))/ANGLE_UNIT)) & 0xFFFF


def weight16(value):
    return max(0, min(32768, int(round(value/WEIGHT_UNIT))))


def trig16(value):
    return max(0, min(65534, int(round((value+1.)/TRIG_UNIT))))
NO_BONE = 0xFFFF
# Segment row.
G = dict(at=0, kind=4, a=8, b=12, start=16, end=20, duration=24, contact=28, hit=32, speed=36, rate=40,
         seconds=44, flags=48, fallback=52, alias=56, atc=60, rel0=64, rel1=68, bone=72, k=76)
DONOR, OWN = 0, 1
# FIT: a fitted strike (the target role is in flag bits 8..9); rel0..rel1 = the plan frames over which its
# root shift is given back (0, 0: the next strike is fitted too and takes it over).
LOOP, CONTACT, FREE_ROOT, FALLBACK, SPEED, ALIAS, FIT = 1, 2, 4, 8, 16, 32, 64
# FLIP: the body is turned half a turn about the root while the segment plays. HIT_START / HIT_END: an own
# clip's start / end field is an offset from its k-th strike event (row word k), resolved when it is entered.
FLIP, HIT_START, HIT_END = 0x400, 0x800, 0x1000
# Cue row: frame, verb, role, four arguments.
Q = dict(at=0, verb=4, role=8, a=12, b=16, c=20, d=24, e=28)
VERB = dict(hit=1, sfx=2, voice=3, beam_charge=4, beam_fire=5, beam_stop=6, beam_scale=7, burst=8,
            shake=9, hitstop=10, flash=11, fx=12, hold=13, beam_aim=14, trail=15, face=16, look=17, beam_muzzle=18,
            facing=19, sphere=20, weapon=21, grip=22,
            nelson=40, attach=41)      # (40+: clear of the numbers other work takes next)
# The native charge emitter is not started for plan beams: the plan player draws the charge glow itself (in the
# beam's colour, on charge_bones, sized by charge_size), and the beam fires as a fresh private beam.
NATIVE_CHARGE = False
# A beam in its own look ("look": "own") starts its own charge emitter all the same: beam_charge word d | OWN_CHARGE.
OWN_CHARGE = 0x100
SPHERE_HEADER = 32
# A beam's facing window opens this many source frames before its charge (or its fire without a charge): the body
# turns while it moves into position, as the animatic does it (FACE_EASE 8 frames).
FACE_LEAD = 16
# A target in a cue row: role (3 = a fixed point of the scene) | bone << 8 in one word, the offset (anchor
# axes, plan units) in three floats.
NO_ROLE = plan_format.NO_ROLE
# burst radius (plan units) -> explosion verb scale and flags: the reviewed double-beam look (blast set 2 + fire
# cloud + shock ring) scaled with the radius (two_ki's reviewed radius 40 = the verb's default 1.6); small radii
# take the reviewed pierce look (notes/FX.md section 9).
BURST_RADIUS_UNIT, BURST_SCALE_MIN, BURST_SCALE_MAX, PIERCE_RADIUS = 25., .8, 2.4, 15.
BURST_PIERCE = (.8, 1 | 4 | (1 << 8))
# The private beam's size (its body, head and flares scale together): a plan's scale is the animatic's, where 1 is
# a body about a torso wide; above 1 the game's beam grows by this share of the animatic's growth (the native head
# ball and origin flare would fill a close shot otherwise).
BEAM_WIDTH_SHARE = .45


def beam_width(scale):
    return scale if scale <= 1. else 1.+(scale-1.)*BEAM_WIDTH_SHARE


def blast_words(plan, keys, hz):
    """A sphere that is a fighter's energy blast (tag_plan.sphere blast=) -> its `b` word (the shooter's bone | the
    flight in ticks << 8, for the fx verb `blast`) and the offset its target point is taken with: the last key's own
    plus how far that fighter's root travels during the flight (the projectile is aimed once, as it leaves)."""
    (f0, (_, bone, _)), (f1, (role, _, offset)) = keys
    life = max(3, min(255, ticks(f1, hz)-ticks(f0, hz)+1))
    lead = (0., 0., 0.)
    if role < 3:
        p0, p1 = plan.position(role, f0), plan.position(role, f1); lead = tuple(b-a for a, b in zip(p0, p1))
    return bone | life << 8, tuple(f32(o+l) for o, l in zip(offset, lead))


# ------------------------------------------------------------------------------------------ faces
# Expression -> (mouth mode, eye frame) of the game's face (BtlObj_SetSubState / BtlObj_SetEyeFrame): mouth 0 rest,
# 9..12 the held shapes 5..8 that clips' face events use (10 also opens a jaw), 13 three talk patterns; 0xFF leaves
# the mouth alone (a voice line's lip sync); eye 9 = the native blink, 1 = shut, 2 = the clips' strained eyes. A
# model without that part keeps what it has (the native setters ignore a missing mouth; a missing eye frame shows
# the open eyes).
FACES = dict(clip=(0, 9), neutral=(0, 9), shout=(10, 2), strain=(9, 2), pain=(11, 2), dazed=(0, 1),
             defeated=(12, 1), smile=(5, 9), surprised=(10, 9), talk=(13, 9), lip=(0xFF, 2))
FACE_CODES = {name: index for index, name in enumerate(plan_format.EXPRESSIONS)}
VICTIM_FACES = dict(pain=(162, 163, 164, 165, 174, 175, 181, 182, 357, 358, 359, 360, 361),
                    dazed=(183, 195, 196, 198, 199, 218, 219),
                    defeated=(202, 203, 204, 205, 206, 207, 213, 214, 215, 216, 220, 221),
                    strain=tuple(range(1110, 1115)))
STRIKE_FACE_TAIL, HIT_FACE, VOICE_FACE, SHOUT_FACE = 8, 16, 40, 60     # source frames


def face_table():
    """One word per expression code: mouth | eye << 8."""
    return b''.join(struct.pack('<I', FACES[name][0] | FACES[name][1] << 8) for name in plan_format.EXPRESSIONS)


def face_schedule(plan):
    """The default expression rules of PLAN-SCHEMA ("Facial expressions"), evaluated on the plan clock: rows
    (source frame, role, expression) at every change. Priority: a face cue, a voice line, the victim's pain on a hit,
    a strike's shout, a firing beam's shout, a charge's strain, a hold's strain, the victim's clip class, else the
    clip's own face events ('clip')."""
    windows = {role: [] for role in range(3)}      # (priority, start, end, expression)
    for role, actor in enumerate(plan.actors):
        for index, seg in enumerate(actor.clips):
            end = actor.clips[index+1].at if index+1 < len(actor.clips) else plan.frames
            if role == plan_format.VICTIM:
                for name, ids in VICTIM_FACES.items():
                    if seg.anim in ids: windows[role].append((1, seg.at, end, name))
            elif seg.contact is not None:
                windows[role].append((5, seg.at, min(end, seg.at+int(seg.contact)+STRIKE_FACE_TAIL), 'shout'))
    charging = {}
    for cue in plan.cues:
        if cue.verb == 'face_cue': windows[cue.role].append((9, cue.at, cue.args[1], cue.args[0]))
        elif cue.verb == 'voice':
            windows[cue.role].append((8, cue.at, cue.at+(SHOUT_FACE if cue.args[0] else VOICE_FACE),
                                      'lip' if cue.args[0] else 'talk'))
        elif cue.verb == 'hit':
            windows[plan_format.VICTIM].append((7, cue.at, cue.at+HIT_FACE, 'pain'))
        elif cue.verb == 'burst':
            windows[plan_format.VICTIM].append((7, cue.at, cue.at+2*HIT_FACE, 'pain'))
        elif cue.verb == 'beam_charge': charging[cue.role] = cue.at
        elif cue.verb == 'beam_fire':
            if cue.role in charging: windows[cue.role].append((3, charging.pop(cue.role), cue.at, 'strain'))
            windows[cue.role].append((4, cue.at, cue.args[0], 'shout'))
        elif cue.verb == 'hold':
            for who in (cue.role, cue.args[0]): windows[who].append((2, cue.at, cue.args[1], 'strain'))
    rows = []
    for role in range(3):
        current = 'clip'
        for frame in range(0, plan.frames, 2):
            live = [w for w in windows[role] if w[1] <= frame < w[2]]
            name = max(live)[3] if live else 'clip'
            if name != current or (frame == 0 and name != 'clip'):
                rows.append((frame, role, name)); current = name
    return rows


def burst_look(radius):
    """(scale, flags) for the burst verb; (0, 0) = the verb's defaults."""
    if not radius: return 0., 0
    if radius < PIERCE_RADIUS: return BURST_PIERCE
    return max(BURST_SCALE_MIN, min(BURST_SCALE_MAX, radius/BURST_RADIUS_UNIT)), 0
FX_INDEX = {name: index for index, name in enumerate(plan_format.FX_VERBS)}
TRANSLATED = frozenset((0, 2, 31, 45, 52))
# Striking limb end by body-part mask bits, in the order the guest tests them (tag_plan.NODE_LIMB grouped).
LIMB_BITS = ((21, 0x180), (35, 0x1C00), (11, 0x1C), (15, 0x22))
LAST_BONE = 58
MAX_CLIP = 0xC000
HIT_EVENT = 0x8
HIT_SOUND, BURST_SOUND = 73, 71


class CompileError(ValueError):
    """A plan or one of its disc sources cannot be packed."""


def ticks(frames, hz):
    """Whole actor ticks that cover `frames` source frames."""
    return (int(frames)*hz+59)//60


def samples(plan, hz):
    return ticks(plan.frames, hz)+1


def f32(value):
    return struct.unpack('<I', struct.pack('<f', value))[0]


def sample_frame(plan, n, hz):
    return min(n*60./hz, float(plan.frames))


def root_table(plan, role, hz):
    """One row per tick. Row n is plan frame n*60/hz (the guest's tick n)."""
    out = bytearray()
    for n in range(samples(plan, hz)):
        x, y, z, yaw, pitch, roll, floor = plan.root(role, sample_frame(plan, n, hz))
        # roll: the object matrix turns by +roll about Z, the plan's (and the animatic's) roll + banks to the
        # fighter's own right, which is -roll there (parity check of final_kamehameha's barrel rolls)
        out += struct.pack('<3f4H', x, y, z, angle16(yaw), angle16(pitch), angle16(-roll), weight16(floor))
    return bytes(out)


def camera_terms(plan, frame, warnings=None):
    """(eye fixed, eye bones, look fixed, look bones, roll, fit) with at most TRACKED bones a point;
    further ones are replaced by where they nominally are."""
    eye, look, roll, fit = plan.camera_at(frame); out = []
    for fixed, weights in (eye, look):
        rows = sorted(weights.items(), key=lambda row: -abs(row[1])); fixed = list(fixed)
        for (role, bone), weight in rows[TRACKED:]:
            x, y, z = plan.position(role, frame)
            point = (x, y+plan_format.BONE_HEIGHT.get(bone, plan_format.DEFAULT_BONE_HEIGHT), z)
            for axis in range(3): fixed[axis] += weight*point[axis]
            if warnings is not None and 'camera' not in warnings:
                warnings['camera'] = (f'{plan.name}: a camera point follows more than three bones around frame '
                                      f'{int(frame)}; the extra ones use nominal positions')
        out += [tuple(fixed), tuple(rows[:TRACKED])]
    return (*out, roll, fit)


def camera_table(plan, hz, warnings=None):
    out = bytearray()
    for n in range(samples(plan, hz)):
        eye, eye_bones, look, look_bones, roll, fit = camera_terms(plan, sample_frame(plan, n, hz), warnings)
        def bones(rows):
            data = b''
            for index in range(TRACKED):
                if index < len(rows):
                    (role, bone), weight = rows[index]; data += struct.pack('<2H', role | bone << 8, weight16(weight))
                else: data += struct.pack('<2H', NO_BONE, 0)
            return data
        out += struct.pack('<6f', *eye, *look)+bones(eye_bones)+bones(look_bones)
        out += struct.pack('<4H', trig16(math.cos(roll)), trig16(math.sin(roll)), weight16(fit),
                           int(round(plan.dolly_at(sample_frame(plan, n, hz))*4096.)))
    return bytes(out)


def flash_alphas(peak, frames, rise, hz):
    """One GS alpha (128 = opaque) per tick of a flash; the last entry is 0."""
    count = ticks(frames, hz)
    up = max(1, (hz+7)//8) if rise is None else max(1, ticks(rise, hz)) if rise else 0
    up = min(up, max(0, count-1)); top = 128.*peak
    def smooth(t): return t*t*(3.-2.*t)
    table = []
    for t in range(count+1):
        if up and t <= up: value = top*smooth(t/up)
        else: value = top*(1.-smooth((t-up)/max(1, count-up)))
        table.append(max(0, min(128, int(round(value)))))
    table[-1] = 0
    return bytes(table)


def gs_color(rgb):
    """0xRRGGBB as the GS RGBAQ low word (red in the low byte), without alpha."""
    return ((rgb >> 16) & 255) | (rgb & 0xFF00) | ((rgb & 255) << 16)


# ------------------------------------------------------------------------------------------ donor clips

_SOURCES = {}


def read_source(iso, character, animation, mesh_entry=None):
    """The decoded native clip, as the disc has it."""
    import model_assets as model
    import model_animations as animations
    import tag_rush_assets as assets
    key = (str(iso), character, animation, mesh_entry)
    if key not in _SOURCES:
        try:
            if mesh_entry is not None:
                raw = bytes(model.package_entry(assets._mesh_package(iso, character), mesh_entry))
            else:
                raw = animations.decompress_animation(
                    model.package_entry(model.read_animation_bank(iso, character), animation+1))
            animations.AnimationClip.from_decoded(animation, raw)
        except (ValueError, IndexError, KeyError, struct.error) as error:
            raise CompileError(f'Plan donor clip {character}/{animation} is unavailable: {error}') from error
        _SOURCES[key] = bytes(raw)
    return _SOURCES[key]


def first_hit_event(raw, k=1):
    """(source frame, body-part mask) of the clip's k-th strike-contact event (bit 0x8), or None."""
    if len(raw) < 148: return None
    count = struct.unpack_from('<H', raw)[0] >> 8
    for index in range(count):
        if 148+16*index+16 > len(raw): return None
        mask, frame, nodes = struct.unpack_from('<QII', raw, 148+16*index)
        if mask & HIT_EVENT:
            k -= 1
            if k <= 0: return frame, nodes
    return None


def first_hit(raw):
    event = first_hit_event(raw)
    return None if event is None else event[0]


def striking_limb(nodes):
    """The limb end a hit event's body-part mask names (the first limb of NODE_LIMB's order that has a
    bit set, as the guest decides it), or 0."""
    for limb, bits in LIMB_BITS:
        if nodes & bits: return limb
    return 0


def condition(raw, animation, lock_root=True, binds=None):
    """A donor clip as the plan player decodes it: poses only.

    The motion root 1 and imported accessory joints above 58 are dropped; only the native contact/hand
    channels keep translations; the clip's gameplay events are not copied. With lock_root the clip never
    moves the fighter (the plan's root keys do): the root bone 0 stays at the donor's bind translation
    and the body bone 2 keeps only its height, as the offline animatic does. binds: {bone: bind xyz}."""
    from model_animations import AnimationClip, BoneTransform
    import tag_rush_choreography as choreography
    clip = AnimationClip.from_decoded(animation, raw)
    if len(clip.tracks) < 40 or not 1 <= clip.frame_count <= 2000:
        raise CompileError(f'Unreviewed donor clip {animation}: {clip.frame_count} frames, {len(clip.tracks)} tracks')
    tracks = {}
    for track in clip.tracks:
        bone = track.bone_id
        if bone == 1 or bone > LAST_BONE: continue
        keys = []
        for time, value in zip(track.times, track.keys):
            translation = value.translation
            if bone not in TRANSLATED: translation = None
            elif translation is not None and lock_root and bone in (0, 2):
                bind = tuple((binds or {}).get(bone, (0., 0., 0.)))
                translation = bind if bone == 0 else (bind[0], translation[1], bind[2])
            keys.append((time, BoneTransform(translation, value.rotation)))
        tracks[bone] = keys
    if 0 not in tracks or 2 not in tracks: raise CompileError(f'Donor clip {animation} has no root or body channel')
    data = choreography._encode(clip.frame_count, tracks)
    check = AnimationClip.from_decoded(animation, data)
    if check.frame_count != clip.frame_count or len(data) > MAX_CLIP:
        raise CompileError(f'Donor clip {animation} does not fit the native decode scratch')
    return data


def attach_table(raw, first, count, hz, t0):
    """A nelson attach table per actor tick: tag_plan_nelson_data.ATTACH rows are per plan frame from `t0`
    (source frames); tick n plays plan frame n*30/hz. Between two rows (25 Hz): the position is interpolated,
    the rotation's columns too and made orthonormal again."""
    rows = [struct.unpack_from('<12f', raw, at) for at in range(0, len(raw), 48)]; out = bytearray()
    for n in range(first, first+count):
        f = n*30./hz-t0/2.; i = max(0, min(len(rows)-1, int(math.floor(f)))); u = f-i
        if u < 1e-6 or i+1 >= len(rows): out += struct.pack('<12f', *rows[i]); continue
        row = [a+(b-a)*u for a, b in zip(rows[i], rows[i+1])]
        c0, c1 = row[3:6], row[6:9]
        n0 = math.sqrt(sum(v*v for v in c0)); c0 = [v/n0 for v in c0]
        d = sum(a*b for a, b in zip(c0, c1)); c1 = [b-d*a for a, b in zip(c0, c1)]
        n1 = math.sqrt(sum(v*v for v in c1)); c1 = [v/n1 for v in c1]
        c2 = [c0[1]*c1[2]-c0[2]*c1[1], c0[2]*c1[0]-c0[0]*c1[2], c0[0]*c1[1]-c0[1]*c1[0]]
        out += struct.pack('<12f', *row[:3], *c0, *c1, *c2)
    return bytes(out)


def donor_model(skeleton, address):
    """A data-only source model for native 24BBE8 (tag_rush_assets.pack_donor_bindings layout)."""
    rows = skeleton['rows']; model = bytearray(0x920); nodes = address+len(model); height = nodes+len(rows)*64
    struct.pack_into('<I', model, 24, address+0x100); struct.pack_into('<f', model, 0x174, skeleton['height'])
    struct.pack_into('<I', model, 68, nodes); struct.pack_into('<I', model, 2332, height)
    return bytes(model)+b''.join(row['header'] for row in rows)+struct.pack('<If6I', 0, skeleton['height'], 0, 0, 0, 0, 0, 0)


# ------------------------------------------------------------------------------------------ the pack

def plan_flags(plan):
    return SLAM if plan.ending == 'slam' else STAND if plan.ending == 'stand' else 0


def plan_digest(plan, hz):
    """A short identity of the compiled plan (tables only), for the record and for diagnostics."""
    digest = hashlib.sha256(repr((plan.name, plan.revision, plan.frames, hz)).encode())
    for role in range(3): digest.update(root_table(plan, role, hz))
    digest.update(camera_table(plan, hz)); digest.update(repr(plan.cues).encode())
    digest.update(repr([a.clips for a in plan.actors]).encode())
    return struct.unpack('<I', digest.digest()[:4])[0]


def damage_rows(plan):
    """((phase 0, source frame, cumulative weight of 10000), ...) for tag_rush_damage."""
    return tuple((0, frame, weight) for frame, weight in plan.damage_shares())


def segment_row(at, kind, a, b, start, end, duration, contact, hit, speed, blend, hz, flags, fallback, alias,
                release=(0, 0), bone=0, k=0):
    rate = 60./(blend*hz) if blend else 0.
    return struct.pack('<4I8f2Ii5I', at, kind, a, b, start, end, duration, contact, hit, speed, rate,
                       blend/60., flags, fallback & 0xFFFFFFFF, alias, at+int(round(contact)), *release, bone, k)


def segment_flags(seg):
    return (LOOP if seg.loop else 0) | (0 if seg.lock_root else FREE_ROOT) | (FLIP if seg.flip else 0)


def build(iso, plans, *, base, end, hz, donor_models=None, clip_reader=read_source, skeleton_reader=None,
          donor_ids=None, extra=(), provider_reader=None):
    """plans: {variant enum: Plan}. Returns the guest blocks and their description (JSON-safe apart from the
    block bytes). donor_models: {character: address} of bind models some other pack already holds.
    donor_ids: {id in the plan: id on this disc} for a disc that numbers its roster differently.
    extra: further (base, end) ranges the tables spill into once the one before is full (the header always sits
    at `base`). provider_reader(iso, provider, character, animation, mesh_entry): derived clips
    (tag_plan_providers.read by default)."""
    import tag_rush_assets as assets
    ranges = [(base, end)]+[tuple(r) for r in extra]
    for lo, hi in ranges:
        if type(lo) is not int or type(hi) is not int or lo % 16 or hi <= lo: raise CompileError('Invalid plan pack reservation')
    for (lo, hi), (lo2, hi2) in zip(sorted(ranges), sorted(ranges)[1:]):
        if lo2 < hi: raise CompileError('Plan pack ranges overlap')
    if hz not in (25, 30): raise CompileError('Plans are sampled at 25 or 30 Hz')
    if skeleton_reader is None: skeleton_reader = lambda character: assets.read_skeleton(iso, character)
    if provider_reader is None:
        def provider_reader(iso, provider, character, animation, mesh_entry):
            import tag_plan_providers
            return tag_plan_providers.read(iso, provider, character, animation, mesh_entry)
    donor_models = dict(donor_models or {}); donor_ids = dict(donor_ids or {})
    buffers = [bytearray(HEADER_SIZE)]+[bytearray() for _ in ranges[1:]]; cursor = [0]; warnings = {}
    data = buffers[0]
    struct.pack_into('<4I', data, 0, MAGIC, REVISION, hz, SLOTS)

    def put(blob, n=16):
        while True:
            buf = buffers[cursor[0]]; lo, hi = ranges[cursor[0]]
            pad = (-(lo+len(buf))) % n
            if lo+len(buf)+pad+len(blob) <= hi or cursor[0]+1 == len(ranges):
                buf.extend(bytes(pad)); address = lo+len(buf); buf.extend(blob); return address
            cursor[0] += 1

    clips, clip_rows, models = {}, [], {}
    def clip_pointer(character, animation, mesh_entry, lock_root, provider=None):
        character = donor_ids.get(character, character); source = (character, animation, mesh_entry, lock_root, provider)
        if source not in clips:
            if provider: raw = provider_reader(iso, provider, character, animation, mesh_entry)
            else: raw = clip_reader(iso, character, animation, mesh_entry)
            decoded = condition(raw, animation, lock_root, binds(character)); packed = assets.literal_pack(decoded)
            address = put(packed); frames = struct.unpack_from('<H', decoded, 2)[0]
            clips[source] = (address, frames, raw, character)
            clip_rows.append(dict(character=character, animation=animation, mesh_entry=mesh_entry, provider=provider,
                                  lock_root=lock_root, frames=frames, address=address, size=len(packed),
                                  decoded_sha256=hashlib.sha256(decoded).hexdigest()))
        return clips[source]
    skeletons = {}
    def skeleton(character):
        if character not in skeletons: skeletons[character] = skeleton_reader(character)
        return skeletons[character]
    def binds(character):
        out = {}
        for row in skeleton(character)['rows']: out.setdefault(row['bone'], row['translation'])
        return out
    def model_pointer(character):
        if character in donor_models: return donor_models[character]
        if character not in models:
            size = len(donor_model(skeleton(character), 0)); address = put(bytes(size))
            blob = donor_model(skeleton(character), address)
            for index, (lo, hi) in enumerate(ranges):
                if lo <= address < hi: buffers[index][address-lo:address-lo+len(blob)] = blob
            models[character] = address
        return models[character]

    def donor_segment(plan, who, seg, bank, extra_flags=0, optional=False, release=(0, 0)):
        """The row of a donor clip, or None when `optional` and that bank cannot stand in."""
        try:
            address, frames, raw, character = clip_pointer(bank, seg.anim, seg.mesh_entry, seg.lock_root,
                                                           None if optional else seg.provider)
        except (CompileError, assets.TagRushAssetError):
            if optional: return None
            raise
        hit, nodes = first_hit_event(raw) or (None, 0)
        last = float(frames) if seg.end is None else seg.end; start = seg.start
        if seg.rel_start or seg.rel_end:
            event = first_hit_event(raw, seg.hit)
            if event is None:
                if optional: return None
                raise CompileError(f'{plan.name}: {who} clip at {seg.at}: {bank}/{seg.anim} has no hit {seg.hit}')
            if seg.rel_start: start = max(0., min(float(frames), event[0]+seg.start))
            if seg.rel_end: last = max(0., min(float(frames), event[0]+seg.end))
        if start >= plan_format.CLIP_END: start = max(0., frames-1.)        # the held end pose
        # `flip` (clips authored facing backwards, the bank-16 victim clips) turns the body half a turn about the root,
        # donor clips included: the facing parity check (previz against the game's posed bones) measured the unflipped
        # donor victim 175-178 deg off the animatic for the whole flipped stretch (stage 2 had dropped it for donors).
        flags = extra_flags | segment_flags(seg)
        if not (0. <= start <= frames and 0. <= last <= frames):
            if optional: return None
            raise CompileError(f'{plan.name}: {who} clip at {seg.at} leaves its source ({bank}/{seg.anim} has {frames} frames)')
        contact = 0.
        if seg.contact is not None:
            if hit is None or not min(start, last) <= hit <= max(start, last):
                if optional: return None
                raise CompileError(f'{plan.name}: {who} clip at {seg.at}: {bank}/{seg.anim} has no hit event inside {start}..{last}')
            flags |= CONTACT; contact = seg.contact
            if seg.fit is not None: flags |= FIT | seg.fit << 8
        if seg.duration is None: flags |= SPEED
        return segment_row(seg.at, DONOR, address, model_pointer(character), start, last, seg.duration or 0.,
                           contact, float(hit or 0), seg.speed, seg.blend, hz, flags, -1, 0, release,
                           striking_limb(nodes))

    shared = {}
    def put_once(blob, n):
        """Tables several plans share (both dash orders of one attack) are stored once."""
        if blob not in shared: shared[blob] = put(blob, n)
        return shared[blob]

    def nelson_record(plan, cue, tracks, rows_of):
        """The record of a `nelson` cue (layout: tag_plan_nelson). Every body class's holder clip and attach
        table go into the pack; the cue row picks one when it runs."""
        import tag_plan_nelson as attach
        import tag_plan_nelson_data as nelson
        import tag_plan_providers as providers
        t0, t1, victim = cue.args; holder = cue.role
        if holder not in rows_of or victim not in rows_of:
            raise CompileError(f'{plan.name}: a nelson cue needs a nelson: segment on both of its fighters')
        for role in (holder, victim):
            if rows_of[role][1].at <= cue.at: raise CompileError(f'{plan.name}: the nelson cue runs after its segment starts')
        if t0 != 2*nelson.CUE[0] or t1 != 2*nelson.CUE[1]:
            raise CompileError(f'{plan.name}: the baked hold covers {nelson.CUE[0]}..{nelson.CUE[1]}')
        first = ticks(t0, hz); count = ticks(t1, hz)-first; class_rows = b''
        for index in range(len(nelson.HOLDER)):
            table = put_once(attach_table(nelson.ATTACH[index], first, count, hz, t0), 4)
            h = clip_pointer(nelson.HOLDER_CHARACTER, providers.NELSON_HOLDER+index, None, rows_of[holder][1].lock_root, 'nelson')[0]
            v = clip_pointer(nelson.REFERENCE, providers.NELSON_VICTIM, None, rows_of[victim][1].lock_root, 'nelson')[0]
            class_rows += struct.pack('<4I', h, v, table, 0)
        bodies = nelson.BODIES
        body_table = put_once(b''.join(struct.pack('<I3f', c, *trim) for c, trim in bodies)+struct.pack('<I3f', 0, 0., 0., 0.), 4)
        words = [tracks[role]+rows_of[role][0]*SEGMENT_ROW+G['a'] for role in (holder, victim)]
        head = struct.pack('<8I', first, count, len(nelson.HOLDER), victim, *words, body_table, len(bodies))
        assert len(head) == attach.REC['rows'] and attach.CLASS_ROW == 16 and attach.BODY_ROW == 16
        return put(head+class_rows, 16)

    info = {}
    for variant, plan in sorted(plans.items()):
        if type(variant) is not int or not 0 <= variant < SLOTS: raise CompileError('Variant outside the plan header')
        if not isinstance(plan, plan_format.Plan): raise CompileError('Not a plan')
        count = samples(plan, hz); total = count-1
        if total > 1000: raise CompileError(f'{plan.name}: longer than the scene clock allows at {hz} Hz')
        roots = [put(root_table(plan, role, hz)) for role in range(3)]
        camera = put(camera_table(plan, hz, warnings))
        tracks, counts, role_limbs = [], [], []; nelson_rows = {}
        for role, actor in enumerate(plan.actors):
            rows = []; who = plan_format.ROLE_NAMES[role]; clips_of = actor.clips
            seg_limbs = []
            for index, seg in enumerate(clips_of):
                limb_ptr = 0
                if getattr(seg, 'limbs', ()):
                    limb_blob = struct.pack('<I', len(seg.limbs))+b''.join(
                        struct.pack('<2I3f', int(b), int(ch), *v) for b, ch, v in seg.limbs)
                    limb_ptr = put_once(limb_blob, 4)
                # A fitted strike gives its root shift back over the next segment, unless that one is fitted too.
                release = (0, 0)
                if seg.fit is not None and not (index+1 < len(clips_of) and clips_of[index+1].fit is not None):
                    first = clips_of[index+1].at if index+1 < len(clips_of) else plan.frames
                    last = clips_of[index+2].at if index+2 < len(clips_of) else min(plan.frames, first+16)
                    release = (first, max(last, first+2))
                if seg.kind == 'donor':
                    if seg.provider == 'nelson': nelson_rows.setdefault(role, (len(rows), seg))
                    rows.append(donor_segment(plan, who, seg, seg.bank, release=release)); seg_limbs.append(limb_ptr); continue
                flags = segment_flags(seg) | (HIT_START if seg.rel_start else 0) | (HIT_END if seg.rel_end else 0)
                anim, alias = seg.anim, 0
                if isinstance(anim, str): anim, alias, flags = 0, plan_format.BEAM_ALIASES[anim], flags | ALIAS
                if seg.duration is None: flags |= SPEED
                if seg.contact is not None: flags |= CONTACT
                if seg.fit is not None: flags |= FIT | seg.fit << 8
                last = -1. if seg.end is None and not seg.rel_end else seg.end
                fallback = -1 if seg.fallback is None else seg.fallback
                rows.append(segment_row(seg.at, OWN, anim, 0, seg.start, last, seg.duration or 0.,
                                        seg.contact or 0., 0., seg.speed, seg.blend, hz, flags, fallback, alias, release,
                                        k=seg.hit))
                seg_limbs.append(limb_ptr)
                if seg.contact is not None:
                    # The reviewed stand-in for a fighter whose own clip has no usable hit event.
                    for bank in plan_format.STRIKE_DONORS:
                        row = donor_segment(plan, who, seg, bank, FALLBACK, optional=True, release=release)
                        if row is not None: rows.append(row); seg_limbs.append(limb_ptr); break
                    else:
                        warnings[f'strike {seg.anim}'] = (f'{plan.name}: no reviewed donor has a usable hit event for own '
                                                          f'strike {seg.anim} ({seg.start}..{seg.end}); a fighter without '
                                                          'one plays its clip without the contact warp')
            tracks.append(put(b''.join(rows))); counts.append(len(rows))
            role_limbs.append(put_once(struct.pack(f'<{len(seg_limbs)}I', *seg_limbs), 4) if any(seg_limbs) else 0)
        limbs_root = put_once(struct.pack('<3I', *role_limbs), 4) if any(role_limbs) else 0
        cues = bytearray()
        def spot_words(spot):
            role, bone, offset = spot
            return (role | bone << 8, *(f32(v) for v in offset))
        for cue in plan.cues:
            a = b = c = d = e = 0; args = cue.args
            if cue.verb in ('hit', 'sfx'): a = args[0]
            elif cue.verb == 'voice':
                # a: the line (0 none), b: the speaker when not the role's own fighter, c: its technique calls,
                # (character, line) byte pairs ending in 0xFF (tag_plan_engine 'voice')
                kind, a, named, b = args
                if named: c = put_once(bytes(v for pair in named for v in pair)+b'\xff', 4)
            elif cue.verb == 'beam_charge':
                a, b = ticks(args[0]-cue.at, hz), ticks(args[1]-cue.at, hz) if len(args) > 1 else 0
                if len(args) > 2: c, d, e = args[2], args[3], f32(args[4])
                if len(args) > 5 and args[5]: d |= OWN_CHARGE
            elif cue.verb == 'beam_fire':
                a, b = ticks(args[0]-cue.at, hz), int(args[1]) if NATIVE_CHARGE or args[3:4] == (1,) else 0
                if len(args) > 2: c = args[2]
            elif cue.verb == 'beam_stop' and cue.args: a = int(args[0])     # 1: the beam's own end is asked for
            elif cue.verb == 'sphere':
                t1, keys, radii, color, core, glow = args
                pos = b''.join(struct.pack('<5I', ticks(f, hz), *spot_words(spot)) for f, spot in keys)
                rad = b''.join(struct.pack('<If', ticks(f, hz), v) for f, v in radii)
                record = bytearray(SPHERE_HEADER+len(pos)+len(rad))
                struct.pack_into('<6I', record, 0, ticks(t1, hz), len(keys), len(radii), color, core, f32(glow))
                record[SPHERE_HEADER:] = pos+rad
                address = put(bytes(record))
                struct.pack_into('<2I', record, 24, address+SPHERE_HEADER, address+SPHERE_HEADER+len(pos))
                for index, (lo, hi) in enumerate(ranges):
                    if lo <= address < hi: buffers[index][address-lo:address-lo+len(record)] = record
                a = address
                if cue.role != plan_format.VICTIM and len(keys) == 2: b, (c, d, e) = blast_words(plan, keys, hz)
            elif cue.verb == 'beam_scale': a, b, c = f32(beam_width(args[0])), f32(beam_width(args[1])), ticks(args[2], hz)
            elif cue.verb == 'burst':
                scale, flags = burst_look(args[1]); e, b, c, d = spot_words(args[2])
                a = f32(scale) if scale else 0; e |= flags << 16
            elif cue.verb == 'shake': a, b = f32(args[0]), max(1, ticks(args[1], hz))
            elif cue.verb == 'hitstop': a = max(1, ticks(args[0], hz))
            elif cue.verb == 'flash':
                table = flash_alphas(args[1], args[2], args[3], hz)
                a, b, c = gs_color(args[0]), put(table, 4), len(table)-1
            elif cue.verb == 'fx': a, b, c, d = FX_INDEX[args[0]], *(int(v) & 0xFFFFFFFF for v in args[1:4])
            elif cue.verb == 'hold': a, b = args[0], ticks(args[1], hz)
            elif cue.verb in ('trail', 'weapon'): a = ticks(args[0], hz)
            elif cue.verb == 'grip': a, b = ticks(args[0], hz), args[1]
            elif cue.verb == 'attach':
                to_role, own_bone, at_bone, t1, ease_in, rel, off = args
                rec = struct.pack('<8I3f', ticks(cue.at, hz), ticks(t1, hz), max(1, ticks(ease_in, hz)),
                                  max(1, ticks(rel, hz)), to_role, own_bone, at_bone, 0, *off)
                a = put_once(rec, 4)
            elif cue.verb == 'nelson': a = nelson_record(plan, cue, tracks, nelson_rows)
            elif cue.verb == 'face_cue': continue           # folded into the expression schedule below
            elif cue.verb == 'beam_muzzle': e, b, c, d = spot_words(args[0])
            elif cue.verb == 'look':
                spot, until = args; e, b, c, d = spot_words(spot); a = ticks(until, hz)
            elif cue.verb == 'beam_aim':
                spot, travel, through, bone, delay = args
                e, b, c, d = spot_words(spot)
                a = min(4095, ticks(travel, hz)) | min(4095, ticks(delay, hz)) << 12 | int(through) << 24
                e |= (bone or 0) << 16
            elif cue.verb != 'beam_stop': raise CompileError(f'Unknown cue {cue.verb!r}')
            cues += struct.pack('<8I', cue.at, VERB[cue.verb], cue.role, a, b, c, d, e)
        # Facing windows: one per beam, FACE_LEAD before its charge (or fire), toward the beam's target.
        starts = {}
        for cue in plan.cues:
            if cue.verb == 'beam_charge': starts.setdefault(cue.role, []).append(cue.at)
            elif cue.verb == 'beam_fire' and not cue.args[1]: starts.setdefault(cue.role, []).append(cue.at)
        for role, frames in starts.items():
            for first in frames:
                aims = [c for c in plan.cues if c.verb == 'beam_aim' and c.role == role and first <= c.at <= first+c.args[4]]
                spot = aims[0].args[0] if aims and aims[0].args[0] is not None else plan_format.target(None)
                e, b, c, d = spot_words(spot)
                cues += struct.pack('<8I', max(0, first-FACE_LEAD), VERB['facing'], role, 0, b, c, d, e)
        # The facial expression schedule, merged into the cue rows in frame order.
        for frame, role, name in face_schedule(plan):
            cues += struct.pack('<8I', frame, VERB['face'], role, FACE_CODES[name], 0, 0, 0, 0)
        rows = sorted((bytes(cues[i:i+CUE_ROW]) for i in range(0, len(cues), CUE_ROW)), key=lambda row: struct.unpack_from('<I', row)[0])
        cues = b''.join(rows); cue_count = len(rows)
        cue_table = put(bytes(cues)) if cues else 0
        radius, high = plan.extent()
        record = bytearray(PLAN_SIZE)
        struct.pack_into('<5I', record, 0, PLAN_MAGIC, plan.frames, total, count, plan_flags(plan))
        struct.pack_into('<3I', record, P['roots'], *roots); struct.pack_into('<I', record, P['camera'], camera)
        struct.pack_into('<3I', record, P['tracks'], *tracks); struct.pack_into('<3I', record, P['counts'], *counts)
        struct.pack_into('<2I', record, P['cues'], cue_table, cue_count)
        struct.pack_into('<4f', record, P['radius'], radius, plan.clearance, plan.ground_y, high)
        fusion_ptr = 0
        if getattr(plan, 'fusion_chara', 0):
            try:
                import bt4_resources
            except ImportError:
                from native_map import FILE_ID
                mesh_file_id = FILE_ID(10 * plan.fusion_chara + 1424)
            else:
                try:
                    mesh_file_id = bt4_resources.request_files(plan.fusion_chara, 0, False)[0]
                except (ValueError, FileNotFoundError):
                    mesh_file_id = 5650 + 2 * plan.fusion_chara
            fusion_donor = model_pointer(plan.fusion_chara)
            fusion_ptr = put_once(struct.pack('<5I', mesh_file_id, plan.fusion_chara,
                                                ticks(plan.fusion_start, hz), ticks(plan.fusion_end, hz), fusion_donor), 4)
        struct.pack_into('<I', record, P['digest'], plan_digest(plan, hz))
        struct.pack_into('<I', record, P['limbs'], limbs_root)
        struct.pack_into('<I', record, P['fusion'], fusion_ptr)
        address = put(bytes(record)); struct.pack_into('<I', data, H['plans']+4*variant, address)
        info[str(variant)] = dict(name=plan.name, revision=plan.revision, address=address, frames=plan.frames,
                                  ticks=total, flags=plan_flags(plan), ending=plan.ending,
                                  damage_rows=[list(row) for row in damage_rows(plan)],
                                  digest=plan_digest(plan, hz))
    blocks = []
    for (lo, hi), buf in zip(ranges, buffers):
        buf.extend(bytes((-len(buf)) % 16))
        if lo+len(buf) > hi:
            raise CompileError(f'Plan pack needs {sum(len(b) for b in buffers)} bytes, its reservations hold '
                               f'{sum(h-l for l, h in ranges)}')
        if buf: blocks.append((lo, bytes(buf)))
    digest = hashlib.sha256()
    for lo, block in blocks: digest.update(struct.pack('<I', lo)); digest.update(block)
    return dict(blocks=blocks, plans=info, clips=clip_rows,
                donor_models={str(k): v for k, v in sorted(models.items())},
                warnings=sorted(warnings.values()), bytes_used=sum(len(b) for _, b in blocks),
                ranges=[[lo, hi, len(buf)] for (lo, hi), buf in zip(ranges, buffers)], revision=REVISION, hz=hz,
                sha256=digest.hexdigest(), reviewed=True)
