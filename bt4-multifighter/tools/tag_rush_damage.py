"""Disc-timed portions of one configured tag attack damage budget.

Every reviewed strike uses the ordinary attributed damage entry. Native flags
suppress per-call rounding/combo scaling and hold the victim above zero until
successful cleanup; the final one-point portion permits the normal KO path.
Cancellation never submits future portions or the reserved finishing point.
"""
import struct
from prototype import Assembler
from native_map import A, ACTOR_HZ
import tag_team_rush as tag
import tag_rush_camera as camera
import tag_rush_safety as safety
import tag_rush_recovery as recovery
from tag_rush_choreography import PLAN_ONLY

RESET,TICK,FINAL,APPLY = 0x06DAC000,0x06DAC800,0x06DAD100,0x06DAD800
# The schedule table starts right after APPLY's code (7.5 KB: every plan variant's rows across BT3 and BT4).
TABLE,STATE,END = 0x06DAE100,0x06DAFF00,0x06DB0000
MAGIC=0x54444831
from tag_rush_choreography import VARIANTS
SACRIFICE_VARIANTS = tuple(VARIANTS.index(n) for n in ('early_goku_piccolo','early_goku_piccolo_plan','early_goku_piccolo_plan_piccolo_lead') if n in VARIANTS)
C=dict(magic=0,manager=4,count=8,bank=12,cursor=16,budget=20,paid=24,
       loss=28,finalized=32,table=36,events=40,goku_bank=44,goku_loss=48,sacrifice=52)
SACRIFICE = 0x06E7C000
SACRIFICE_END = 0x06E80000
# ultimate, nonlethal, no combo reduction, no rounding; on BT4 also no defense (0x1): BT4 gives many fighters a
# damage-taken multiplier (character parameter +0x7C, x1.05 .. x1.14 measured), which would break the exact budget.
HIT_FLAGS=0x02000503
FINAL_FLAGS=(HIT_FLAGS & ~0x400)|8  # final continuation is not an extra combo hit
# Stage 3 part 3: the flags actually used come from BUDGETS (the damage scaling setting; default keeps 0x1).
# Per-match damage words (Stage 3 part 3; tag_rush_scene installs them from the settings): hit flags, final flags,
# then each variant's amount (0 = the general amount, tag_team_rush_damage).
BUDGETS=RESET+0x700
NO_DEFENSE=0x1
# variant -> the attack whose damage setting it uses (dash-order variants share their attack's value).
VARIANT_ATTACKS={'two_ki':'double_finish','two_melee':'double_trouble','mixed_ki_lead':'launch_and_blast',
                 'mixed_ki_partner':'launch_and_blast','early_goku_piccolo':'special_beam_cannon',
                 'early_goku_piccolo_plan':'special_beam_cannon','early_goku_piccolo_plan_piccolo_lead':'special_beam_cannon',
                 'father_son_kamehameha':'father_son_kamehameha','father_son_kamehameha_goku_lead':'father_son_kamehameha',
                 'gohan_krillin':'gohan_krillin','gohan_krillin_krillin_lead':'gohan_krillin','ssj4_final':'final_shine',
                 'final_kamehameha':'final_kamehameha','father_son_galick':'father_son_galick',
                 'super_galick_pair':'father_son_galick','blue_galick_kamehameha':'blue_galick',
                 'sadistic_dance':'accel_dance','sadistic_dance_18_lead':'accel_dance','accel_dance':'accel_dance',
                 'accel_dance_18_lead':'accel_dance','goten_trunks':'goten_trunks','team_spirit_bomb':'team_spirit_bomb',
                 'team_spirit_bomb_partner_lead':'team_spirit_bomb','purple_comet':'purple_comet',
                 'ssj3_ssj2_assault':'rivals','ssj3_ssj2_assault_goku_lead':'rivals','ssg_relay':'crimson_relay',
                 'gotenks_fusion':'goten_trunks','gotenks_fusion_trunks_lead':'goten_trunks'}


def budget_data(settings=None):
    """The BUDGETS words of these settings: 'same' (default) keeps the no-defense bit (every enemy takes the set
    amount), 'toughness' drops it (the game's own damage-taken multiplier applies); a variant's own amount or 0."""
    settings=settings or {}
    flags=HIT_FLAGS|NO_DEFENSE
    if settings.get('tag_team_rush_damage_scaling','same')=='toughness':flags&=~NO_DEFENSE
    final=(flags & ~0x400)|8
    amounts=[]
    for name in VARIANTS:
        attack=VARIANT_ATTACKS.get(name)
        value=settings.get('tag_team_rush_damage_'+attack,0) if attack else 0
        if type(value) is not int or not 0<=value<=100000:raise ValueError('Invalid tag attack damage')
        amounts.append(value)
    data=struct.pack(f'<{2+len(amounts)}I',flags,final,*amounts)
    assert BUDGETS+len(data)<=TICK
    return data
# The native damage entry halves a portion when the victim's current animation is one the game flags 0x800
# (lying or tumbling), unless the hit carries this bit. Old scenes show borrowed clips (animation id 0); a plan
# shows the victim's own hurt clips, so its portions carry the bit: the configured budget stays exact and
# the final one-point portion is never halved to nothing.
PLAN_HIT=0x80


def plan_flags(a,label):
    """a1 |= PLAN_HIT while the scene's phase is a plan. s1 = scene state; t0..t2."""
    import tag_rush_assets as assets
    import tag_rush_scene as scene
    import fusion_partner_lifecycle as full
    a.lw(10,17,scene.S['descriptor']);full.pointer(a,10,64,label);a.lw(10,10,28)
    a.i(12,10,10,assets.PLAN);a.branch(4,10,0,label);a.i(13,5,5,PLAN_HIT);a.label(label)


def schedules(pack=None):
    """(phase, elapsed-source-frame, cumulative weight/10000) per impact.

    Identical simultaneous donor impact cues describe one physical contact.
    The beam burst receives60%; all earlier contacts share40%. Melee variants
    share the complete budget among their actual contacts. Integer cumulative
    allocation keeps the configured total exact even for odd/small values.
    """
    if not pack or not pack.get('audio_cues'):return {n:() for n in VARIANTS}
    result={}
    for name in VARIANTS:
        phases=pack['variants'][name]['phases'];cues=pack['audio_cues'][name]
        if not phases and name in PLAN_ONLY:result[name]=();continue
        if len(phases)!=len(cues) or not 1<=len(phases)<=12:raise ValueError('Invalid tag damage phases')
        planned=pack['variants'][name].get('damage_rows')
        if planned is not None:
            # A plan-driven variant names its contacts and their shares itself (tag_plan hit/burst cues).
            rows=tuple((int(p),int(f),int(w)) for p,f,w in planned)
            if (not rows or len(rows)>64 or rows[-1][2]!=10000 or any(not 0<=p<len(phases) for p,_,_ in rows)
                    or any(not 0<=f<=phases[p]['source_frames'] for p,f,_ in rows)
                    or any(not (a[:2]<b[:2] and 0<a[2]<=b[2]) for a,b in zip(rows,rows[1:])) or not 0<rows[0][2]<=10000):
                raise ValueError('Invalid planned tag damage contacts')
            result[name]=rows;continue
        contacts=set();burst=None
        import tag_rush_assets as assets
        for phase,(row,events) in enumerate(zip(phases,cues)):
            duration=row['source_frames'];starts=row['starts'];ends=row['ends']
            for cue in events:
                if cue.get('sound_id')!=73:continue
                role,frame=cue.get('role'),cue.get('frame')
                if (cue.get('effect_kind')!=16 or type(role)is not int or not 0<=role<3
                        or type(frame)is not int or not starts[role]<=frame<=ends[role]):
                    raise ValueError('Unreviewed tag damage contact')
                elapsed=frame-starts[role]
                if not 0<=elapsed<=duration:raise ValueError('Invalid tag damage contact frame')
                contacts.add((phase,elapsed))
            if row['flags']&assets.FINISHER and row['flags']&(assets.BEAM_LEAD|assets.BEAM_PARTNER):
                if burst is not None:raise ValueError('Invalid tag damage beam finisher')
                import tag_rush_choreography as choreography
                frame=(row['burst_frame'] if 'burst_frame'in row else
                       choreography.beam_burst_frame(duration,custom=bool(row['flags']&assets.CUSTOM_FINISHER)))
                if type(frame)is not int or not 0<=frame<=duration:
                    raise ValueError('Tag beam burst falls outside its firing phase')
                burst=(phase,frame)
        if not contacts and not (name in ('early_goku_piccolo','blue_galick_kamehameha','super_galick_pair') and burst):
            raise ValueError('Tag attack has no reviewed damage contacts')
        if burst:
            contacts.discard(burst)
            if any(p>=burst for p in contacts):raise ValueError('Tag damage contact follows beam burst')
        ordered=sorted(contacts);weight=4000 if burst else 10000
        rows=[(p,f,(i+1)*weight//len(ordered)) for i,(p,f) in enumerate(ordered)]
        if burst:rows.append((*burst,10000))
        if len(rows)>64:raise ValueError('Too many tag damage contacts')
        result[name]=tuple(rows)
    return result


def table_data(pack=None):
    data=bytearray(8*len(VARIANTS))
    for variant,name in enumerate(VARIANTS):
        rows=schedules(pack)[name];struct.pack_into('<2I',data,variant*8,TABLE+len(data),len(rows))
        for phase,frame,weight in rows:data.extend(struct.pack('<4I',phase,frame,weight,0))
    if len(data)>STATE-TABLE:raise ValueError('Tag damage table exceeds reservation')
    return bytes(data)


def valid(a,fail):
    """Authenticate the whole captured scene and the victim's selected HP bank."""
    import tag_rush_scene as scene
    camera.emit_active(a,fail);a.li(16,STATE);a.li(17,scene.STATE)
    a.lw(9,16);a.li(10,MAGIC);a.branch(5,9,10,fail)
    for off in (4,8):a.lw(9,16,off);a.lw(10,8,off);a.branch(5,9,10,fail)
    a.lw(9,17);a.li(10,scene.SCENE_MAGIC);a.branch(5,9,10,fail)
    a.li(21,scene.ROWS+2*scene.STRIDE);scene.identity(a,21,fail,'damage_victim')
    a.lw(9,22,0x994);a.lw(10,16,C['bank']);a.branch(5,9,10,fail)
    recovery.hp_record(a,22,24,fail)


def reset_code():
    import tag_rush_scene as scene
    a=Assembler(RESET);tag.save(a);a.li(16,STATE);a.sw(0,16)
    camera.emit_active(a,'done');a.lw(9,8,tag.C['variant']);a.i(11,10,9,len(VARIANTS));a.branch(4,10,0,'done')
    a.r(0,9,0,9,3);a.li(10,TABLE);a.r(0x21,10,10,9);a.lw(11,10);a.lw(12,10,4)
    a.i(11,9,12,65);a.branch(4,9,0,'done');a.sw(11,16,C['table']);a.sw(12,16,C['events'])
    for off in (4,8):a.lw(9,8,off);a.sw(9,16,off)
    a.lw(9,8,tag.C['damage'])
    # Stage 3 part 3: this attack's own amount when it has one (BUDGETS word 2 + variant; 0 = the general amount).
    a.lw(10,8,tag.C['variant']);a.r(0,10,0,10,2);a.li(11,BUDGETS+8);a.r(0x21,11,11,10);a.lw(10,11)
    a.branch(4,10,0,'general_amount');a.move(9,10);a.label('general_amount')
    a.li(10,100000);a.r(0x2B,10,10,9);a.branch(5,10,0,'done');a.sw(9,16,C['budget'])
    a.sw(0,16,C['sacrifice']);a.sw(0,16,C['goku_loss'])
    a.lw(10,8,tag.C['variant'])
    for v in SACRIFICE_VARIANTS:a.li(11,v);a.branch(4,10,11,'check_sacrifice')
    a.jump('budget_ready');a.label('check_sacrifice')
    a.lw(10,8,tag.C['sacrifice_enabled']);a.li(11,1);a.branch(5,10,11,'capture_holder')
    a.lw(10,8,tag.C['sacrifice_multiplier']);a.addiu(11,10,-1000);a.i(11,11,11,4001);a.branch(4,11,0,'done')
    a.r(0x19,0,9,10);a.r(0x12,9,0,0);a.li(10,1000);a.r(0x1B,0,9,10);a.r(0x12,9,0,0)
    a.sw(9,16,C['budget']);a.li(9,1);a.sw(9,16,C['sacrifice'])
    # Capture the same holder even when he only falls and takes no damage.
    a.label('capture_holder');a.li(21,scene.ROWS);scene.identity(a,21,'done','reset_goku')
    a.lw(9,22,0x994);a.i(11,10,9,5);a.branch(4,10,0,'done');a.sw(9,16,C['goku_bank'])
    a.label('budget_ready')
    a.li(21,scene.ROWS+2*scene.STRIDE);scene.identity(a,21,'done','reset_victim')
    a.lw(9,22,0x994);a.i(11,10,9,5);a.branch(4,10,0,'done');a.sw(9,16,C['bank'])
    for field in ('cursor','paid','loss','finalized'):a.sw(0,16,C[field])
    a.li(9,MAGIC);a.sw(9,16)
    a.label('done');tag.restore(a);a.jr();data=a.finish();assert RESET+len(data)<=TICK;return data


def apply_code():
    """a0 raw portion,a1 hit flags -> v0 authenticated; records actual HP loss.

    Only the exact safety.DAMAGE native call supplies attack attribution. Its
    per-call latch is reset after reserving this event, before entering native
    scenario/defense/KO hooks. An interrupted/form-changing callback ends the
    scene instead of applying the remaining budget to another body.
    """
    import tag_rush_scene as scene
    a=Assembler(APPLY);tag.save(a);a.move(18,4);a.move(19,5);valid(a,'no')
    a.branch(6,18,0,'yes');a.lw(20,24);a.branch(6,20,0,'no')
    a.li(8,safety.DAMAGE_DONE);a.sw(0,8)
    a.move(4,22);a.move(5,18);a.move(6,19);a.call(safety.DAMAGE)
    a.branch(4,2,0,'no');valid(a,'no');a.lw(8,24);a.r(0x2B,9,8,20);a.branch(4,9,0,'yes')
    a.r(0x23,8,20,8);a.lw(9,16,C['loss']);a.r(0x21,9,9,8);a.sw(9,16,C['loss'])
    a.label('yes');a.move(4,18);a.move(5,19);a.call(SACRIFICE);a.jump('done');a.label('no');a.move(2,0)
    a.label('done');tag.restore(a,2);a.jr();data=a.finish();assert APPLY+len(data)<=TABLE;return data


def tick_code():
    import tag_rush_scene as scene
    a=Assembler(TICK);tag.save(a);valid(a,'no')
    a.li(8,A(0x333700));a.lw(8,8);a.branch(5,8,0,'yes')
    for field in ('retiring','cancelled'):a.lw(8,17,scene.S[field]);a.branch(5,8,0,'yes')
    a.lw(8,16,C['finalized']);a.branch(5,8,0,'yes')
    a.lw(18,17,scene.S['phase']);a.i(11,8,18,12);a.branch(4,8,0,'no')
    a.lw(19,17,scene.S['ticks']);a.i(11,8,19,1001);a.branch(4,8,0,'no')
    a.li(8,60);a.r(0x19,0,19,8);a.r(0x12,19,0,0)
    a.label('event');a.lw(20,16,C['cursor']);a.lw(8,16,C['events']);a.r(0x2B,8,20,8);a.branch(4,8,0,'yes')
    a.r(0,8,0,20,4);a.lw(25,16,C['table']);a.r(0x21,25,25,8)
    a.li(8,TABLE+8*len(VARIANTS));a.r(0x2B,9,25,8);a.branch(5,9,0,'no');a.li(8,STATE-16)
    a.r(0x2B,9,8,25);a.branch(5,9,0,'no')
    a.lw(8,25);a.r(0x2B,9,18,8);a.branch(5,9,0,'yes');a.branch(5,8,18,'due')
    a.lw(8,25,4);a.li(9,ACTOR_HZ);a.r(0x19,0,8,9);a.r(0x12,8,0,0)
    a.r(0x2B,9,19,8);a.branch(5,9,0,'yes')
    a.label('due');a.lw(8,25,8);a.i(11,9,8,10001);a.branch(4,9,0,'no')
    a.lw(9,16,C['budget']);a.branch(4,9,0,'zero');a.addiu(9,9,-1)
    # Split first so the largest500000HP sacrifice budget cannot overflow
    # the32-bit weight product at10000. All rounding remains integer-exact.
    a.li(10,10000);a.r(0x1B,0,9,10);a.r(0x12,11,0,0);a.r(0x10,12,0,0)
    a.r(0x19,0,11,8);a.r(0x12,24,0,0);a.r(0x19,0,12,8);a.r(0x12,12,0,0)
    a.r(0x1B,0,12,10);a.r(0x12,12,0,0);a.r(0x21,24,24,12);a.jump('amount')
    a.label('zero');a.move(24,0);a.label('amount');a.lw(9,16,C['paid']);a.r(0x2B,8,24,9);a.branch(5,8,0,'no')
    a.r(0x23,4,24,9);a.sw(24,16,C['paid']);a.addiu(20,20,1);a.sw(20,16,C['cursor'])
    # the hit flags of this match's damage scaling (BUDGETS word 0; a missing word keeps this disc's default)
    a.li(5,BUDGETS);a.lw(5,5);a.branch(5,5,0,'hit_flags_set');a.li(5,HIT_FLAGS|NO_DEFENSE);a.label('hit_flags_set')
    plan_flags(a,'hit_flags');a.call(APPLY);a.branch(4,2,0,'no');a.jump('event')
    a.label('yes');a.li(2,1);a.jump('done');a.label('no');a.move(2,0)
    a.label('done');tag.restore(a,2);a.jr();data=a.finish();assert TICK+len(data)<=FINAL;return data


def final_code():
    """Successful cleanup only; never charge unplayed events on cancellation."""
    import tag_rush_scene as scene
    a=Assembler(FINAL);tag.save(a);valid(a,'no')
    a.lw(8,17,scene.S['cancelled']);a.branch(5,8,0,'no');a.lw(8,16,C['finalized']);a.branch(5,8,0,'yes')
    a.lw(8,16,C['cursor']);a.lw(9,16,C['events']);a.branch(5,8,9,'no')
    a.li(8,1);a.sw(8,16,C['finalized']);a.lw(4,16,C['budget']);a.lw(9,16,C['paid'])
    a.r(0x2B,8,4,9);a.branch(5,8,0,'no');a.sw(4,16,C['paid']);a.r(0x23,4,4,9)
    a.li(5,BUDGETS+4);a.lw(5,5);a.branch(5,5,0,'final_flags_set');a.li(5,(FINAL_FLAGS|NO_DEFENSE));a.label('final_flags_set')
    plan_flags(a,'final_flags');a.call(APPLY);a.branch(4,2,0,'no')
    a.label('yes');a.li(2,1);a.jump('done');a.label('no');a.move(2,0)
    a.label('done');tag.restore(a,2);a.jr();data=a.finish();assert FINAL+len(data)<=APPLY;return data


def sacrifice_code():
    """Mirror a played special-pair portion to its exact captured Goku.

    The ordinary attributed native damage call owns HP, scenario conditions
    and KO. Never subtract HP directly or apply remaining damage on cancellation.
    """
    import tag_rush_scene as scene
    a=Assembler(SACRIFICE);tag.save(a);a.move(18,4);a.move(19,5)
    a.li(16,STATE);a.lw(8,16,C['sacrifice']);a.branch(4,8,0,'yes')
    a.lw(9,16,C['cursor']);a.lw(10,16,C['events']);a.branch(5,9,10,'yes')
    a.lw(9,16,C['finalized']);a.branch(5,9,0,'sac_portion')
    a.lw(18,16,C['budget']);a.addiu(18,18,-1)
    a.label('sac_portion')
    a.branch(6,18,0,'yes');camera.emit_active(a,'no')
    a.lw(9,8,tag.C['variant'])
    for v in SACRIFICE_VARIANTS:a.li(10,v);a.branch(4,9,10,'check_sacrifice')
    a.jump('no');a.label('check_sacrifice')
    a.lw(9,8,tag.C['sacrifice_enabled']);a.li(10,1);a.branch(5,9,10,'no')
    a.li(21,scene.ROWS);scene.identity(a,21,'no','sacrifice_goku')
    a.lw(8,23,12);a.branch(5,8,0,'no')
    a.lw(8,22,0x994);a.lw(9,16,C['goku_bank']);a.branch(5,8,9,'no')
    recovery.hp_record(a,22,24,'no');a.lw(20,24);a.branch(6,20,0,'yes')
    a.li(8,safety.DAMAGE_DONE);a.sw(0,8);a.move(4,22);a.move(5,18);a.move(6,19);a.call(safety.DAMAGE)
    a.branch(4,2,0,'no');scene.identity(a,21,'no','sacrifice_after')
    a.lw(8,22,0x994);a.lw(9,16,C['goku_bank']);a.branch(5,8,9,'no')
    recovery.hp_record(a,22,24,'no');a.lw(8,24);a.r(0x2B,9,8,20);a.branch(4,9,0,'yes')
    a.r(0x23,8,20,8);a.lw(9,16,C['goku_loss']);a.r(0x21,9,9,8);a.sw(9,16,C['goku_loss'])
    a.label('yes');a.li(2,1);a.jump('done');a.label('no');a.move(2,0)
    a.label('done');tag.restore(a,2);a.jr();data=a.finish();assert SACRIFICE+len(data)<=SACRIFICE_END;return data


def pieces():
    return [(RESET,reset_code()),(TICK,tick_code()),(FINAL,final_code()),(APPLY,apply_code()),
            (SACRIFICE,sacrifice_code()),(STATE,bytes(END-STATE))]
