"""Clip providers of the tag plan schema ("anim": "<provider>:<id>"), as donor clips of the plan pack.

  special:1100..1104  the Goku + Piccolo full-nelson holder clips (Goku (Early)), phases close in / secure / hold /
                      take aim / fire; special:1110..1114 the victim's side of the same phases.
  android:352..361    Android 17's two-person ultimate (17's half 352-356, the victim's half 357-361; bank 101)
  android:414..416    Android 18's helper poses (uncompressed entries 29..31 of her mesh package; 54 tracks)
  vbarrage:150        Vegeta (second form) 36's throw clip 150 with only the strike events of its barrage
                      (source 62..111: contacts 66, 74, ... 106) kept, so `contact_at` lists count from the barrage
                      (previz providers_ssa)
  nelson:holder       the approved full nelson (Special Beam Cannon rework): the holder's solved pose, one clip per
  nelson:victim       body class (ids 1200 + class; the plan player picks the class of the real victim when the
                      `nelson` cue runs), and the held fighter's clip (id 1210). Baked data: tag_plan_nelson_data.

What the game plays is what the offline animatic plays (previz providers_special / providers_android):
- special: the mod's private crops of Spopovich's matched clips (tag_rush_special_pair.read_sources/_crop),
  retargeted with the native rule and grip-fitted with tag_rush_authored_hold.motion. The grip depends on the pair
  (holder / victim shoulder ratio); a plan pack is built before the cast is known, so the clips are fitted ONCE for
  the holder Goku (Early) and a normal-sized victim (Tien, the animatic's default pair). The holder clip is baked onto
  Goku (Early)'s skeleton, the victim clip onto Tien's; the player retargets each onto the real fighter at run time.
  The template root offsets ride in bone 0, so those segments play with lock_root false on a shared root.
- android: the disc's clips with ONLY the event table changed: strike bits cleared and one strike event (0x8) per
  contact of CONTACTS, so contact_at / hit cues line up with the disc's impacts.
"""
import struct

SPECIAL_HOLDER = tuple(range(1100, 1105))
SPECIAL_VICTIM = tuple(range(1110, 1115))
SPECIAL_PAIR = (0, 27)              # holder Goku (Early), the victim the grip is fitted for (Tien)
ANDROID_17, ANDROID_18 = 101, 102
ANDROID_CLIPS = tuple(range(352, 362))
HELPER = {414: 29, 415: 30, 416: 31}
HIT_BIT = 0x8
RIGHT_ARM, LEFT_ARM, RIGHT_LEG, LEFT_LEG = 0x80, 0x400, 0x4, 0x2
CONTACTS = {352: ((19, LEFT_ARM),), 354: ((72, RIGHT_ARM), (85, LEFT_ARM)), 414: ((58, LEFT_LEG), (95, LEFT_ARM)),
            355: ((44, LEFT_ARM),), 415: ((59, LEFT_ARM),)}
VBARRAGE = (36, 150, (62, 111))     # donor, clip, the window whose strike events are kept
NELSON_HOLDER, NELSON_VICTIM = 1200, 1210   # nelson:holder (+ body class), nelson:victim
NAMES = {('nelson', 'holder'): NELSON_HOLDER, ('nelson', 'victim'): NELSON_VICTIM}   # ids a plan may write as words
_cache = {}


def nelson_classes():
    import tag_plan_nelson_data as nelson
    return len(nelson.HOLDER)


def source(prefix, number):
    """(bank character, animation, mesh entry, provider) of a provider clip, or None."""
    if prefix == 'special':
        if number in SPECIAL_HOLDER: return SPECIAL_PAIR[0], number, None, 'special'
        if number in SPECIAL_VICTIM: return SPECIAL_PAIR[1], number, None, 'special'
    elif prefix == 'android':
        if number in ANDROID_CLIPS: return ANDROID_17, number, None, 'android'
        if number in HELPER: return ANDROID_18, number, HELPER[number], 'android'
    elif prefix == 'vbarrage':
        if number == VBARRAGE[1]: return VBARRAGE[0], number, None, 'vbarrage'
    elif prefix == 'nelson':
        import tag_plan_nelson_data as nelson
        if NELSON_HOLDER <= number < NELSON_HOLDER+len(nelson.HOLDER): return nelson.HOLDER_CHARACTER, number, None, 'nelson'
        if number == NELSON_VICTIM: return nelson.REFERENCE, number, None, 'nelson'
    return None


def with_contacts(raw, contacts):
    """Clip bytes with every strike bit cleared and one strike record appended per (frame, body-part mask)."""
    from model_animations import BONE_COUNT
    raw = bytearray(raw); flags = struct.unpack_from('<H', raw)[0]; count = flags >> 8
    for i in range(count):
        mask = struct.unpack_from('<Q', raw, 148+16*i)[0]; struct.pack_into('<Q', raw, 148+16*i, mask & ~HIT_BIT)
    if not contacts: return bytes(raw)
    add = b''.join(struct.pack('<QII', HIT_BIT, int(f), int(node)) for f, node in contacts); at = 148+16*count
    for bone in range(BONE_COUNT):
        off = struct.unpack_from('<H', raw, 6+2*bone)[0]
        if off:
            if off*4 < at: raise ValueError('bone channel inside the event table')
            struct.pack_into('<H', raw, 6+2*bone, off+len(add)//4)
    struct.pack_into('<H', raw, 0, (flags & 0xFF) | ((count+len(contacts)) << 8))
    return bytes(raw[:at]+add+raw[at:])


def _skeleton(iso, char):
    key = ('skel', str(iso), int(char))
    if key not in _cache:
        import tag_rush_assets as assets
        sk = assets.read_skeleton(iso, int(char)); rows = {}
        for r in sk['rows']: rows.setdefault(r['bone'], r)
        _cache[key] = (float(sk['height']), {b: tuple(r['translation']) for b, r in rows.items()})
    return _cache[key]


def _span(iso, char):
    _, bind = _skeleton(iso, char)
    return abs(bind[33][0]-bind[19][0])


def _crops(iso):
    key = ('crops', str(iso))
    if key not in _cache:
        import tag_rush_assets as assets
        import tag_rush_special_pair as special
        clips = special.read_sources(iso); binding = assets.read_skeleton(iso, special.DONOR)
        bind2 = next(row['translation'] for row in binding['rows'] if row['bone'] == 2)
        reference = clips[356].evaluate(24)[2].translation
        shift = tuple(a-b for a, b in zip(reference, bind2)); out = {}
        for index, (lead, victim, start, stop, frames) in enumerate(special.SEGMENTS):
            roles = (None, 2) if index == 0 else (0, 2)
            out[1100+index] = special._crop(clips[lead], start, stop, frames, shift, role=roles[0], phase=index)
            out[1110+index] = special._crop(clips[victim], start, stop, frames, role=roles[1], phase=index)
        _cache[key] = out
    return _cache[key]


def _fitted(iso, clip_id):
    """The special clip retargeted onto its pair character and grip-fitted (previz providers_special.fitted)."""
    import tag_rush_special_pair as special
    import tag_rush_authored_hold as authored
    import tag_rush_full_nelson as ik
    from model_animations import AnimationClip, BoneTransform
    from tag_rush_choreography import _encode
    holder, victim = SPECIAL_PAIR; is_holder = clip_id in SPECIAL_HOLDER
    phase = clip_id-(1100 if is_holder else 1110); raw = _crops(iso)
    clip = AnimationClip.from_decoded(0, raw[clip_id]); basis_clip = AnimationClip.from_decoded(0, raw[1100+phase])
    char = holder if is_holder else victim
    h_donor, db = _skeleton(iso, special.DONOR); h_cast, tb = _skeleton(iso, char)
    ratio = _span(iso, victim)/_span(iso, holder)
    prefix = sum(s[4] for s in special.SEGMENTS[:phase]); frames = special.SEGMENTS[phase][4]
    role = 'holder' if is_holder else 'victim'; tracks = {}
    for f in range(frames+1):
        pose = clip.evaluate(f); sel = authored.motion(ratio, prefix+f)['actors'][role]
        for bone, t in pose.items():
            xyz = t.translation
            if xyz is not None and bone in db and bone in tb:
                d = [xyz[0]-db[bone][0], (xyz[1]-db[bone][1])*h_cast/h_donor, xyz[2]-db[bone][2]]
                xyz = tuple(d[i]+tb[bone][i] for i in range(3))
            rot = sel['rotations'].get(bone, t.rotation)
            if bone == 0:
                b0 = basis_clip.evaluate(f)[0].rotation; off = ik.rotate(ik.qnorm(b0), sel['root_translation'])
                xyz = tuple(tb.get(0, (0., 0., 0.))[i]+off[i] for i in range(3))
            tracks.setdefault(bone, []).append((f, BoneTransform(xyz, rot)))
        for bone, q in sel['rotations'].items():
            if bone not in pose: tracks.setdefault(bone, []).append((f, BoneTransform(None, q)))
    out = _encode(frames, tracks); AnimationClip.from_decoded(0, out)
    return out


def read(iso, provider, character, animation, mesh_entry=None):
    """The decoded clip a provider serves (native decoded layout), for tag_plan_compile."""
    key = (str(iso), provider, character, animation, mesh_entry)
    if key in _cache: return _cache[key]
    import model_assets as model
    import model_animations as animations
    if provider == 'special':
        out = _fitted(iso, animation)
    elif provider == 'android':
        import tag_rush_assets as assets
        if mesh_entry is not None: raw = bytes(model.package_entry(assets._mesh_package(iso, character), mesh_entry))
        else: raw = animations.decompress_animation(model.package_entry(model.read_animation_bank(iso, character), animation+1))
        out = with_contacts(raw, CONTACTS.get(animation, ()))
    elif provider == 'vbarrage':
        raw = animations.decompress_animation(model.package_entry(model.read_animation_bank(iso, character), animation+1))
        count = struct.unpack_from('<H', raw)[0] >> 8; lo, hi = VBARRAGE[2]; hits = []
        for i in range(count):
            mask, frame, node = struct.unpack_from('<QII', raw, 148+16*i)
            if mask & HIT_BIT and lo <= frame <= hi: hits.append((frame, node))
        out = with_contacts(raw, hits)
    elif provider == 'nelson':
        import tag_plan_nelson_data as nelson
        out = nelson.VICTIM if animation == NELSON_VICTIM else nelson.HOLDER[animation-NELSON_HOLDER]
    else: raise ValueError(f'Unknown clip provider {provider!r}')
    animations.AnimationClip.from_decoded(animation, out)
    _cache[key] = out
    return out
