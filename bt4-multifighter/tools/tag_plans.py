"""Which tag attack variants are played from a plan, and their plan files.

THE SWITCH is ACTIVE below: {variant name (tag_rush_choreography.VARIANTS): plan name}. A variant listed
there is played by the plan player (tag_plan_engine) from tools/tag_plans/<plan name>.json; every other
variant keeps its old phases, clips and cameras untouched. The variant enum order never changes.

For a test run without editing this file, the environment variable TAGTEAM_TAG_PLANS overrides the switch:
"two_melee=showreel,two_ki=two_ki", or "none" for no plans at all.

Pair attacks are chosen by exact roster ids (PAIRS, before the generic ki / non-ki rule); only pairs whose
variant is in ACTIVE take part. The Team Spirit Bomb is never chosen automatically: it needs its switch
(SPIRIT_BOMB, the guest word tag_plan_engine.PAIR_SWITCH, which a second input may set at run time; the
environment variable TAGTEAM_TAG_SPIRIT_BOMB=1 turns it on for a test run).
"""
import hashlib
import json
import os
from pathlib import Path

HERE = Path(__file__).resolve().parent
FOLDER = HERE/'tag_plans'
ACTIVE = {
    'two_ki': 'two_ki', 'two_melee': 'two_melee', 'mixed_ki_lead': 'mixed_ki_lead', 'mixed_ki_partner': 'mixed_ki_partner',
    'blue_galick_kamehameha': 'bt4_blue_galick_kamehameha', 'super_galick_pair': 'bt4_super_galick_pair',
    # The BT3 disc's pair scenes, compiled against this disc's own banks. father_son_galick stays off: Trunks +
    # Vegeta play BT4's own super_galick_pair.
    'early_goku_piccolo_plan': 'early_goku_piccolo', 'early_goku_piccolo_plan_piccolo_lead': 'early_goku_piccolo_piccolo_lead',
    'father_son_kamehameha': 'father_son_kamehameha', 'father_son_kamehameha_goku_lead': 'father_son_kamehameha_goku_lead',
    'gohan_krillin': 'gohan_krillin', 'gohan_krillin_krillin_lead': 'gohan_krillin_krillin_lead',
    'ssj4_final': 'ssj4_final', 'final_kamehameha': 'final_kamehameha',
    'accel_dance': 'accel_dance', 'accel_dance_18_lead': 'accel_dance_18_lead',
    'goten_trunks': 'goten_trunks', 'team_spirit_bomb': 'team_spirit_bomb',
    'team_spirit_bomb_partner_lead': 'team_spirit_bomb_partner_lead', 'purple_comet': 'purple_comet',
    'ssj3_ssj2_assault': 'ssj3_ssj2_assault', 'ssj3_ssj2_assault_goku_lead': 'ssj3_ssj2_assault_goku_lead',
    'ssg_relay': 'ssg_relay',
    'gotenks_fusion': 'gotenks_fusion', 'gotenks_fusion_trunks_lead': 'gotenks_fusion_trunks_lead',
}
GOKU_END = 3
# BT4's two pair variants keep their plug-in's eligibility (forms, costumes) and role order (tag_rush_blue_native,
# checked first in START: Goku SSGSS 122 + Vegeta SSGSS 35 = the Blue pair, Trunks (DBS) 72/149/225/226 + Vegeta
# 31/32/33/35/36/68/113 = the Galick pair). The rows below are the BT3 disc's pair attacks with BT4 ids (the disc's
# character table): (variant when a fighter of `leads` dashed in, leads, partners, variant when a fighter of
# `partners` dashed in, whether that second variant swaps the rows, flags). BT4 ids differ from BT3 for Vegeta:
# 34 is Goku Black (Rose) and 35 Vegeta SSGSS on BT4; Vegeta's forms here are 31, 32, 33 (Super Vegeta), 36 (SSJ2),
# 37 (Majin) and 208 (SSJ3).
PAIRS = (
    # Cooperation Between Rivals: Goku (End) SSJ3 6 + Vegeta SSJ2 36, before the general Goku + Vegeta row.
    ('ssj3_ssj2_assault', (36,), (6,), 'ssj3_ssj2_assault_goku_lead', False, 0),
    ('early_goku_piccolo_plan', (0,), (22,), 'early_goku_piccolo_plan_piccolo_lead', True, 0),
    ('father_son_kamehameha', (14, 15, 16), (1, 2, 3, 4, 5, 6), 'father_son_kamehameha_goku_lead', True, 0),
    ('gohan_krillin', (13,), (25,), 'gohan_krillin_krillin_lead', False, 0),
    ('ssj4_final', (10,), (38,), 'ssj4_final', False, 0),
    # Crimson Relay: Goku (SSJ God) 59 + Vegeta (SSJ God) 68, before Final Kamehameha; Vegeta lead swaps roles so Goku still slams.
    ('ssg_relay', (59,), (68,), 'ssg_relay', True, 0),
    # Goku (End) base / SSJ / SSJ2 / SSJ3 / SSJ God 59 / Ultra Instinct 64 / UI Sign 220 + Vegeta's forms. Goku SSGSS
    # 122 and Vegeta's God forms 35 / 68 / 113 are left to the plug-in pairs and the generic attacks.
    ('final_kamehameha', (3, 4, 5, 6, 59, 64, 220), (31, 32, 33, 36, 37, 208), 'final_kamehameha', True, 0),
    ('accel_dance', (101,), (102,), 'accel_dance_18_lead', False, 0),
    ('gotenks_fusion', (47,), (45,), 'gotenks_fusion_trunks_lead', False, 0),
    ('goten_trunks', (46, 47), (44, 45), 'goten_trunks', False, 0),
    ('purple_comet', (88,), (89,), 'purple_comet', False, 0),
    # Goku (End) + anyone: only while the second input's switch is on (never selected automatically). Goku (Mid)
    # has no Team Spirit Bomb: he plays the general scenes like any fighter without a pair scene.
    ('team_spirit_bomb', (GOKU_END,), ('any',), 'team_spirit_bomb_partner_lead', False, 2),
)
SPIRIT_BOMB = False
SPIRIT_ENV = 'TAGTEAM_TAG_SPIRIT_BOMB'
ENV = 'TAGTEAM_TAG_PLANS'
_CACHE = {}


def active():
    """{variant name: plan name} in force for this process."""
    text = os.environ.get(ENV, '').strip()
    if not text: return dict(ACTIVE)
    if text.lower() == 'none': return {}
    out = {}
    for part in text.split(','):
        variant, _, name = part.partition('=')
        if not variant.strip() or not name.strip(): raise ValueError(f'{ENV}: expected variant=plan, got {part!r}')
        out[variant.strip()] = name.strip()
    return out


def path(name):
    if not name or any(c in name for c in '/\\.:'): raise ValueError(f'Invalid plan name {name!r}')
    return FOLDER/(name+'.json')


def load(name):
    """(Plan, warnings) of tools/tag_plans/<name>.json, read once per content."""
    import tag_plan_json
    raw = path(name).read_bytes(); key = (name, hashlib.sha256(raw).hexdigest())
    if key not in _CACHE: _CACHE[key] = tag_plan_json.load(json.loads(raw.decode('utf-8')))
    return _CACHE[key]


def active_plan(variant):
    """The Plan that plays this variant, or None when it keeps its old phases."""
    name = active().get(variant)
    return None if name is None else load(name)[0]


def spirit_bomb_switch():
    text = os.environ.get(SPIRIT_ENV, '').strip()
    return SPIRIT_BOMB if not text else text not in ('0', 'off', 'no', 'false')


def pair_rows():
    """(dasher, partner, variant enum, flags) rows of tag_plan_engine's pair table, for the active plans."""
    import tag_rush_choreography as choreography
    import tag_plan_engine as engine
    mapping = active(); rows = []
    def ids(group): return (engine.ANY,) if group == ('any',) else group
    for first, leads, partners, second, swap, flags in PAIRS:
        if first in mapping:
            variant = choreography.VARIANTS.index(first)
            rows += [(l, p, variant, flags) for l in ids(leads) for p in ids(partners)]
        if second in mapping:
            variant = choreography.VARIANTS.index(second)
            rows += [(p, l, variant, flags | (engine.SWAP if swap else 0)) for l in ids(leads) for p in ids(partners)]
    # Rows behind the switch first: when the second input asks for them they win over an automatic pair.
    return sorted(rows, key=lambda row: not row[3] & engine.NEEDS_SWITCH)


def by_enum():
    """{variant enum: Plan} for the plan pack."""
    import tag_rush_choreography as choreography
    mapping = active()
    unknown = set(mapping)-set(choreography.VARIANTS)
    if unknown: raise ValueError(f'Plans name unknown variants: {sorted(unknown)}')
    return {choreography.VARIANTS.index(variant): load(name)[0] for variant, name in mapping.items()}


def warnings():
    out = []
    for variant, name in sorted(active().items()):
        out += [f'{name}: {text}' for text in load(name)[1]]
    return out


def signature():
    """Identity of everything a plan pack is built from: the switch, the plan files and the plan modules."""
    record = {'active': sorted(active().items()), 'pairs': pair_rows(), 'spirit_bomb': spirit_bomb_switch()}
    for variant, name in sorted(active().items()): record['plan:'+name] = hashlib.sha256(path(name).read_bytes()).hexdigest()
    for module in ('tag_plan.py', 'tag_plan_json.py', 'tag_plan_compile.py', 'tag_plan_engine.py', 'tag_plans.py',
                   'tag_plan_providers.py'):
        record[module] = hashlib.sha256((HERE/module).read_bytes()).hexdigest()
    return hashlib.sha256(json.dumps(record, sort_keys=True).encode('utf-8')).hexdigest()


def phase(plan):
    """The single scene phase a plan occupies (tag_rush_assets.Phase)."""
    import tag_rush_assets as assets
    flags = assets.CUSTOM_FINISHER | assets.OWN_CLASH_POSE | assets.PLAN
    if plan.ending == 'slam': flags |= assets.FINISHER | assets.SLAM_DOWN
    if plan.ending == 'down':
        import tag_rush_recovery as recovery
        flags |= recovery.LIE_DOWN
    return assets.Phase(plan.name, plan.frames, (None, None, None), (plan.frames,)*3, flags)


def build(iso, donor_models=None):
    """The plan pack of the active plans (tag_plan_compile.build), or None when no variant uses a plan."""
    import tag_plan_compile
    import tag_plan_engine as engine
    from native_map import ACTOR_HZ
    plans = by_enum()
    if not plans: return None
    return tag_plan_compile.build(iso, plans, base=engine.DATA, end=engine.END, hz=ACTOR_HZ,
                                  donor_models=donor_models, extra=engine.RANGES[1:])


def main(argv=None):
    """Author's checks, offline.

    python tag_plans.py check [plan name | file.json ...]    load and validate plan files, list what the game leaves out
    python tag_plans.py pack variant=plan[,variant=plan...]  build the plan pack from the disc: size, donor clips, warnings
    """
    import sys
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] not in ('check', 'pack'):
        print(main.__doc__); return 2
    if args[0] == 'check':
        import tag_plan_json
        status = 0
        for item in args[1:] or sorted(p.stem for p in FOLDER.glob('*.json')):
            source = Path(item) if item.lower().endswith('.json') else path(item)
            try:
                plan, notes = tag_plan_json.load(source); plan.validate()
            except (ValueError, KeyError, TypeError, OSError) as error:
                print(f'{source.name}: REFUSED: {error!r}'); status = 1; continue
            radius, high = plan.extent()
            freeze = sum(c.args[0] for c in plan.cues if c.verb == 'hitstop')
            print(f'{source.name}: {plan.frames} source frames = {plan.frames/60:.2f} s (+{freeze/60:.2f} s of hitstop), '
                  f'ending {plan.ending}, radius {radius:.0f}, rise {high:.0f}')
            for role, actor in enumerate(plan.actors):
                own = sum(1 for s in actor.clips if s.kind == 'own'); fitted = sum(1 for s in actor.clips if s.fit is not None)
                print(f'    {("lead", "partner", "victim")[role]:8s}{len(actor.clips):3d} segments ({own} own, {len(actor.clips)-own} donor, '
                      f'{fitted} fitted strikes), {len(actor.root)} root keys')
            verbs = {}
            for cue in plan.cues: verbs[cue.verb] = verbs.get(cue.verb, 0)+1
            print(f'    camera {len(plan.camera)} keys; cues ' + ', '.join(f'{name} {count}' for name, count in sorted(verbs.items())))
            print('    damage (source frame: share of 10000) ' + ', '.join(f'{frame}: {share}' for frame, share in plan.damage_shares()))
            for text in notes: print(f'    warning: {text}')
        return status
    import tag_plan_engine as engine
    import tag_rush_install as install
    if len(args) > 1: os.environ[ENV] = args[1]
    iso = install.selected_iso(); pack = build(iso)
    if pack is None:
        print('no variant is plan-driven'); return 0
    room = sum(hi-lo for lo, hi in engine.RANGES)
    print(f'plan pack {pack["bytes_used"]} of {room} bytes ({100*pack["bytes_used"]/room:.0f} %), {iso.name}')
    for variant, row in sorted(pack['plans'].items(), key=lambda item: int(item[0])):
        print(f'    variant {variant}: {row["name"]}, {row["ticks"]} ticks, ending {row["ending"]}')
    for clip in pack['clips']: print(f'    donor clip {clip["character"]}/{clip["animation"]}: {clip["size"]} bytes, {clip["frames"]} frames')
    for text in list(pack['warnings'])+warnings(): print(f'    warning: {text}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
