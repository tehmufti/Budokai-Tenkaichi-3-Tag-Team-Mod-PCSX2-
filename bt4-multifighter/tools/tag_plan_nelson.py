"""The approved full nelson of the tag plan player (the `nelson` cue; Special Beam Cannon rework).

The hold is solved offline (tag_plan_nelson_data: the previz solver run per body class) and played back so that
the holder cannot drift on the held fighter:

  START  the cue row (it runs some frames before the hold): the victim's roster id picks its body row (class and
         a position trim, both fitted offline for that skeleton); the two `nelson:` segments are pointed at that
         class's clips; the holder's root shift (the player's E['grip'] block) is handed to STEP.
  STEP   every tick after all three poses (from SEPARATE's exit): the holder's bone 0 is put where the baked row
         of this tick has it RELATIVE TO THE VICTIM'S LIVE CHEST (bone 17): the position through the root shift ROOT
         adds, the orientation by turning bone 0 in its own frame; then the holder is posed again. The holder's
         arms are part of his clip, so they keep their place on the victim to the frame. After the window the last
         shift stays (the fall keeps the pair together), the orientation returns to the plan's root keys.

Record (plan pack; tag_plan_compile.nelson_record): start tick, row count, class count, victim role, the address
of the holder / victim segment row's clip word, body table, body count, then per class: holder clip, victim clip,
attach table, 0. Body row: class, trim x, y, z (chest axes); one more row after the last roster id serves any
other id. Attach row: 12 floats, position then the three columns of the relative rotation (chest axes).
"""
from prototype import Assembler
from native_map import A
import beam_struggle as fp
import fusion_partner_lifecycle as full
import tag_team_rush as tag
import tag_plan_compile as compiled

STEP_OFFSET = 0x400                      # STEP sits this far above START
N = dict(table=0, start=4, count=8, on=12, dx=16, dy=20, dz=24, cls=28)     # the player's state block E['nel']
REC = dict(start=0, count=4, classes=8, victim=12, holder_row=16, victim_row=20, bodies=24, body_count=28, rows=32)
CLASS_ROW, BODY_ROW, ATTACH_ROW = 16, 16, 48
GRIP_ON = 0x100                          # E['grip'].on while the attach owns the shift: GRIPSTEP leaves it alone
SHIFT_LIMIT = 80.                        # a shift beyond this on any axis is a broken measurement: the tick is skipped


def addresses():
    """(START, STEP, END): tag_plan_engine.NELSON up to the end of the plan player's second code range. Read when
    asked: tag_plan_engine imports this module."""
    import tag_plan_engine as engine
    return engine.NELSON, engine.NELSON+STEP_OFFSET, engine.CODE2_END


def __getattr__(name):
    if name in ('START', 'STEP', 'END', 'BASE'):
        start, step, end = addresses(); return dict(START=start, BASE=start, STEP=step, END=end)[name]
    raise AttributeError(name)


def start_code():
    """a0 the cue row. Leaf; t0..t7, t8, t9."""
    START, STEP, END = addresses()
    import tag_plan_engine as engine
    import tag_rush_scene as scene
    E, Q, R, GRIP = engine.E, compiled.Q, scene.R, engine.GRIP
    NEL, G = E['nel'], E['grip']
    assert scene.STRIDE == 512
    a = Assembler(START); a.li(24, engine.STATE)
    a.lw(8, 4, Q['a']); full.pointer(a, 8, 64, 'done', temp=9, test=10)              # t0: the record
    a.lw(11, 4, Q['role']); a.i(11, 9, 11, 3); a.branch(4, 9, 0, 'done')             # t3: the holder's role
    a.lw(12, 8, REC['victim']); a.i(11, 9, 12, 3); a.branch(4, 9, 0, 'done')         # t4: the victim's role
    # the victim's roster id -> its body row (an id outside the table takes the row after the last one)
    a.r(0, 13, 0, 12, 9); a.li(9, scene.ROWS); a.r(0x21, 13, 13, 9); a.lw(13, 13, R['character'])
    a.lw(14, 8, REC['body_count']); a.r(0x2B, 9, 13, 14); a.branch(5, 9, 0, 'known'); a.move(13, 14)
    a.label('known'); a.r(0, 13, 0, 13, 4); a.lw(9, 8, REC['bodies']); a.r(0x21, 13, 13, 9)
    full.pointer(a, 13, BODY_ROW, 'done', temp=9, test=10)                           # t5: the body row
    a.lw(14, 13, 0); a.lw(9, 8, REC['classes']); a.r(0x2B, 10, 14, 9); a.branch(5, 10, 0, 'class_ok'); a.move(14, 0)
    a.label('class_ok'); a.sw(14, 24, NEL+N['cls'])
    a.r(0, 14, 0, 14, 4); a.r(0x21, 14, 14, 8); a.addiu(14, 14, REC['rows'])         # t6: the class row
    # both segments play this class's clips (they have not started yet: the cue runs early)
    for field, word, skip in ((REC['holder_row'], 0, 'no_holder'), (REC['victim_row'], 4, 'no_victim')):
        a.lw(9, 8, field); a.branch(4, 9, 0, skip); full.pointer(a, 9, 4, 'done', temp=10, test=15)
        a.lw(10, 14, word); a.branch(4, 10, 0, skip); a.sw(10, 9, 0)
        a.label(skip)
    a.lw(9, 8, REC['start']); a.sw(9, 24, NEL+N['start']); a.lw(9, 8, REC['count']); a.sw(9, 24, NEL+N['count'])
    a.sw(12, 24, NEL+N['on'])
    for k, name in ((4, 'dx'), (8, 'dy'), (12, 'dz')): a.lw(9, 13, k); a.sw(9, 24, NEL+N[name])
    # the holder's root shift belongs to STEP from here on
    a.sw(11, 24, G+GRIP['by']); a.li(9, GRIP_ON); a.sw(9, 24, G+GRIP['on']); a.li(9, 0x7FFFFFFF); a.sw(9, 24, G+GRIP['until'])
    for k in ('x', 'y', 'z'): a.sw(0, 24, G+GRIP[k])
    a.lw(9, 14, 8); a.sw(9, 24, NEL+N['table'])
    a.label('done'); a.jr()
    data = a.finish(); assert START+len(data) <= STEP, len(data); return data


def step_code():
    """No arguments -> v0 1 (0: the holder could not be placed again, the scene is cancelled). A tick whose
    measurement is not usable (a missing node, a non-finite number, a degenerate axis) is skipped."""
    START, STEP, END = addresses()
    import tag_plan_engine as engine
    import tag_rush_scene as scene
    import tag_rush_full_nelson_native as native
    E, R, S, GRIP = engine.E, scene.R, scene.S, engine.GRIP
    NEL, G = E['nel'], E['grip']
    lf, sf, add, sub, mul, const, lt, bt = engine.lf, engine.sf, engine.add, engine.sub, engine.mul, engine.const, engine.lt, engine.bt
    a = Assembler(STEP); tag.save(a); a.addiu(29, 29, -0x2000); m = native.Math(a)
    AX, AY, AZ, P17, P0, TP, SH, W, D0, D1, D2, QD, L, L2 = (m.slot() for _ in range(14))
    ROW = m.slot(); m.slot(); m.slot()                                              # 48 bytes: this tick's row
    a.li(16, engine.STATE); a.li(17, scene.STATE)
    a.lw(8, 16, E['magic']); a.li(9, engine.MAGIC); a.branch(5, 8, 9, 'out')
    a.lw(18, 16, NEL+N['table']); a.branch(4, 18, 0, 'out')
    a.lw(8, 17, S['ticks']); a.lw(9, 16, NEL+N['start']); a.r(0x2B, 10, 8, 9); a.branch(5, 10, 0, 'out')
    a.r(0x23, 8, 8, 9); a.lw(9, 16, NEL+N['count']); a.r(0x2B, 10, 8, 9); a.branch(4, 10, 0, 'out')   # after the window
    a.r(0, 9, 0, 8, 5); a.r(0, 8, 0, 8, 4); a.r(0x21, 8, 8, 9); a.r(0x21, 18, 18, 8)                   # row = table + 48 k
    full.pointer(a, 18, ATTACH_ROW, 'out')
    a.lw(19, 16, G+GRIP['by']); a.i(11, 8, 19, 3); a.branch(4, 8, 0, 'out')          # s3: the holder's role
    a.lw(9, 16, NEL+N['on']); a.i(11, 8, 9, 3); a.branch(4, 8, 0, 'out')
    a.r(0, 8, 0, 19, 9); a.li(10, scene.ROWS); a.r(0x21, 20, 8, 10)                  # s4: the holder's capture row
    a.r(0, 8, 0, 9, 9); a.r(0x21, 8, 8, 10); a.lw(22, 8, R['model'])                 # s6: the victim's model
    a.lw(21, 20, R['model'])                                                        # s5: the holder's model
    for model in (21, 22): full.pointer(a, model, 0x1700, 'out')
    a.lw(23, 22, 3436+4*17); full.pointer(a, 23, 176, 'out')                         # s7: the victim's chest node
    a.lw(30, 21, 3436); full.pointer(a, 30, 176, 'out')                              # fp: the holder's bone 0 node
    scene.finite(a, 23, tuple(16+16*j+4*i for j in range(3) for i in range(3))+(64, 68, 72), 'out')
    scene.finite(a, 30, tuple(16+16*j+4*i for j in range(3) for i in range(3))+(64, 68, 72, 160, 164, 168, 172), 'out')
    scene.finite(a, 18, tuple(range(0, ATTACH_ROW, 4)), 'out')
    # the chest's axes (unit: a scaled model keeps its matrix rows scaled) and origin; the holder's bone 0
    for j, axis in enumerate((AX, AY, AZ)): m.point(axis, 22, 17, offset=16+16*j); m.unit(axis, axis)
    m.point(P17, 22, 17); m.point(P0, 21, 0)
    for i in range(12): lf(a, 0, 18, 4*i); m.store(ROW+4*i)
    for i, name in enumerate(('dx', 'dy', 'dz')): m.load(ROW+4*i); lf(a, 1, 16, NEL+N[name]); add(a, 0, 0, 1); m.store(ROW+4*i)

    def chest(out, at):
        """out = the chest-frame vector at `at`, in world axes."""
        for i in range(3):
            m.load(at, 0); m.load(AX+4*i, 1); mul(a, 2, 0, 1)
            m.load(at+4, 0); m.load(AY+4*i, 1); mul(a, 0, 0, 1); add(a, 2, 2, 0)
            m.load(at+8, 0); m.load(AZ+4*i, 1); mul(a, 0, 0, 1); add(a, 2, 2, 0)
            m.store(out+4*i, 2)
    # where bone 0 belongs, and the root shift that puts it there (ROOT adds the shift)
    chest(TP, ROW); m.vec(TP, TP, P17, 0)
    for i, axis in enumerate(('x', 'y', 'z')):
        m.load(TP+4*i); m.load(P0+4*i, 1); sub(a, 0, 0, 1); lf(a, 1, 16, G+GRIP[axis]); add(a, 0, 0, 1); m.store(SH+4*i)
        const(a, 1, SHIFT_LIMIT); lt(a, 1, 0); bt(a, 'out'); const(a, 1, -SHIFT_LIMIT); lt(a, 0, 1); bt(a, 'out')
    # bone 0's wanted axes, seen from its present frame -> the turn in its own frame, on top of the clip's pose
    for k, column in enumerate((D0, D1, D2)):
        chest(W, ROW+12+12*k); m.local(column, 21, 0, W); m.unit(column, column)
    m.framequat(QD, (D0, D1, D2))
    for i in range(4): a.i(49, 0, 30, 160+4*i); m.store(L+4*i)
    m.qmul(L2, L, QD); m.unit(L2, L2, 4)
    scene.finite(a, 29, tuple(L2+4*i for i in range(4))+tuple(SH+4*i for i in range(3)), 'out')
    for i, axis in enumerate(('x', 'y', 'z')): m.load(SH+4*i); sf(a, 0, 16, G+GRIP[axis])
    for i in range(4): m.load(L2+4*i); a.i(57, 0, 30, 160+4*i)
    a.move(4, 19); a.move(5, 20); a.call(engine.ROOT); a.branch(4, 2, 0, 'fail')
    a.move(4, 21); a.call(A(0x24E2B0)); a.move(4, 21); a.call(A(0x24E3F8))
    a.label('out'); a.li(2, 1); a.jump('done')
    m.helpers()
    a.label('no'); a.li(2, 1); a.jump('done')
    a.label('fail'); a.move(2, 0)
    a.label('done'); a.addiu(29, 29, 0x2000); tag.restore(a, 2); a.jr()
    data = a.finish(); assert STEP+len(data) <= END, len(data); return data


def pieces():
    START, STEP, END = addresses()
    return [(START, start_code()), (STEP, step_code())]
