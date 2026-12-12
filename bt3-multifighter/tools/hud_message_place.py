"""Mod messages under your health bar (setting hud_message_position: 'usual' / 'under_health_bar').

The mod's in-battle messages are drawn by a handful of per-view programs, every one through the shared text entries
(guest_killfeed TEXT / SMALL_TEXT, re-pointed to the native HUD kit's NTEXT / NTEXT_SMALL) or, for the revival and
fusion gauges and the beam-assist caption, through three native HUD kit helpers:
  - co-op fusion request, owner and countdown (coop_fusion), the 3-4 player fusion lines (multiplayer_fusion),
  - the fusion time limit and its gauge (fusion_duration),
  - the takeover offer and confirmation (spectator_feedback),
  - the revival prompt and its channel gauge (teammate_revive),
  - the beam-assist caption and hint (beam_struggle).
With 'under_health_bar' this module moves exactly those calls, recognised by their return address (scanned from the
installed programs at preparation), and leaves every other text (kill feed, kill count, combo counters, labels above
fighters, tag meter label, mission text) where it was.

Placement, per view (the native viewport the HUD pass draws: gp-22176, +512 x0, +516 x1, +520 y0):
  - one full view: a column under the player's own status panel, starting just below the tag attack meter
    (tag_rush_hud FULL_X, FULL_LABEL + LABEL_GAP + 9 rows), left-aligned with the meter;
  - split views (2-4): under that view's own status panel (multiview_layout FUSION_Y, the band every split layout keeps
    free), 8 px from the view's left edge.
Messages stack in the order they are drawn: each one starts a new line 12 rows below the previous one. A call drawn up to
16 rows below the previous one in the same pass (the second line of a message, a gauge under its text, the pieces of
one line) keeps its offset from it, so multi-part messages keep their own layout. A new pass starts when the view
changes or 1.5 M EE cycles (about 5 ms) passed since the last moved call: views and frames never share a column.
Draw only: no fighter, camera, input or timer state is read for writing.
"""
import struct

from prototype import Assembler
from regional import Y_ORIGIN, screen_y

BASE, END = 0x06F94000, 0x06F96000   # free: the loading cover buffers fill 0x06A00000..0x06B00000;
# BT4's paired-beam data (tag_rush_blue_native, 0x06EE0000..0x06F357C0 at run time) rules out 0x06F1xxxx
STUBS = BASE                    # 0x20 bytes each: W_TEXT, W_SMALL, then one per helper
PLACE = BASE+0x100
CONTROL, RAS = BASE+0x1000, BASE+0x1100
MAX_RAS = 96
MAGIC = 0x484D5031              # 'HMP1'
KEY = 'hud_message_position'
POSITIONS = ('usual', 'under_health_bar')
F = dict(magic=0, enabled=4, count=8, key=12, stamp=16, next=20, last_oy=24, last_ny=28, dx=32, moved=36,
         full_x=40, full_y=44, split_x=48, split_y=52, found=56)
TEXT_KIND, RECT_KIND = 0, 1
INVALID = 0xFFFFFFFF
GAP = 1500*1000                 # EE cycles between two passes of the same view (a frame is about 4.9 M)
SAME = 16*16                    # GS units (16 rows): a call this close below the previous one belongs to it
LINE = 12*16                    # GS units between two messages
FULL_WIDTH = 400                # a viewport at least this wide is the one full view
SAVED = (8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19)
FRAME = 0x70
HELPERS = (('beam_caption', TEXT_KIND), ('revive_gauge', RECT_KIND), ('gauge120', RECT_KIND))


def anchors():
    """(full_x, full_y, split_x, split_y) in screen pixels relative to the view's top-left."""
    import tag_rush_hud as tag
    import multiview_layout
    return (tag.FULL_X, screen_y(tag.FULL_LABEL+tag.LABEL_GAP+9), 8, screen_y(multiview_layout.FUSION_Y))


def regions():
    """(start, end, helper names expected inside) of every program whose calls are messages."""
    import coop_fusion as coop
    import multiplayer_fusion as multi
    import fusion_duration as timer
    import spectator_feedback as feedback
    import teammate_revive as revive
    import beam_struggle as beam
    return ((coop.DRAW, coop.CONTACT, ()), (multi.DRAW, multi.ELIGIBILITY, ()),
            (timer.DRAW, timer.DRAW+0x1800, ('gauge120',)), (feedback.DRAW, feedback.PROBE, ()),
            (revive.DRAW, revive.TEXT, ('revive_gauge',)), (beam.DRAW, beam.ASSIST, ('beam_caption',)))


def jal(target):
    return struct.pack('<I', (3 << 26) | (target >> 2))


def jump(target):
    return struct.pack('<2I', (2 << 26) | (target >> 2), 0)


def stub_address(k):
    return STUBS + 0x20*k


def stub(k, kind, target):
    a = Assembler(stub_address(k))
    a.li(25, target); a.addiu(24, 0, kind); a.jump(PLACE)
    data = a.finish(); assert len(data) <= 0x20; return data


def place_code():
    """t8 kind (0 text: a1 x, a2 y; 1 rectangle: a0 x0, a1 y0, a2 x1, a3 y1, all GS 12.4), t9 the real routine,
    ra the caller's return address. Every register but t8/t9 and the moved arguments is preserved; ends jr t9."""
    a = Assembler(PLACE)
    a.addiu(29, 29, -FRAME)
    for k, r in enumerate(SAVED): a.i(63, r, 29, 8*k)
    a.li(16, CONTROL); a.lw(8, 16); a.li(9, MAGIC); a.branch(5, 8, 9, 'out')
    a.lw(8, 16, F['enabled']); a.branch(4, 8, 0, 'out')
    a.lw(9, 16, F['count']); a.li(10, RAS)
    a.label('find'); a.branch(4, 9, 0, 'out'); a.lw(11, 10); a.branch(4, 11, 31, 'found')
    a.addiu(10, 10, 4); a.addiu(9, 9, -1); a.jump('find')
    a.label('found')
    a.lw(8, 16, F['found']); a.addiu(8, 8, 1); a.sw(8, 16, F['found'])
    # The viewport record lives in the main or the extended heap (below the mod's reservations).
    a.lw(12, 28, -22176); a.li(9, 0x100000); a.r(0x2B, 9, 12, 9); a.branch(5, 9, 0, 'out')
    a.li(9, 0x6000000); a.r(0x2B, 9, 12, 9); a.branch(4, 9, 0, 'out')
    a.lw(13, 12, 512); a.lw(14, 12, 516); a.lw(15, 12, 520)              # t5 x0, t6 x1, t7 y0 (pixels)
    # A new pass: another view, or a long time since the last moved call.
    a.r(0, 9, 0, 13, 16); a.r(0x25, 9, 9, 15)                            # t1 view key
    a.emit((0x10 << 26) | (10 << 16) | (9 << 11))                       # mfc0 t2, Count
    a.lw(11, 16, F['key']); a.branch(5, 11, 9, 'new_pass')
    a.lw(11, 16, F['stamp']); a.r(0x23, 11, 10, 11); a.li(8, GAP); a.r(0x2B, 11, 8, 11); a.branch(4, 11, 0, 'same_pass')
    a.label('new_pass')
    a.sw(9, 16, F['key'])
    a.r(0x23, 8, 14, 13); a.i(11, 8, 8, FULL_WIDTH); a.branch(4, 8, 0, 'full')
    a.lw(8, 16, F['split_y']); a.jump('anchor_y')
    a.label('full'); a.lw(8, 16, F['full_y'])
    a.label('anchor_y'); a.r(0x21, 8, 8, 15); a.addiu(8, 8, Y_ORIGIN); a.r(0, 8, 0, 8, 4)
    a.sw(8, 16, F['next']); a.addiu(8, 0, -1); a.sw(8, 16, F['last_oy'])
    a.label('same_pass'); a.sw(10, 16, F['stamp'])
    # s1 original x, s2 original y.
    a.branch(5, 24, 0, 'rect_in'); a.move(17, 5); a.move(18, 6); a.jump('have_xy')
    a.label('rect_in'); a.move(17, 4); a.move(18, 5)
    a.label('have_xy')
    a.lw(9, 16, F['last_oy']); a.addiu(8, 0, -1); a.branch(4, 9, 8, 'new_block')
    a.r(0x23, 9, 18, 9); a.i(11, 8, 9, SAME+1); a.branch(4, 8, 0, 'new_block')
    a.lw(8, 16, F['last_ny']); a.r(0x21, 19, 8, 9)                      # s3 new y: same offset from the previous
    a.lw(8, 16, F['dx']); a.r(0x21, 8, 17, 8); a.jump('placed')         # t0 new x
    a.label('new_block')
    a.r(0x23, 8, 14, 13); a.i(11, 8, 8, FULL_WIDTH); a.branch(4, 8, 0, 'full_x')
    a.lw(8, 16, F['split_x']); a.jump('anchor_x')
    a.label('full_x'); a.lw(8, 16, F['full_x'])
    a.label('anchor_x'); a.r(0x21, 8, 8, 13); a.addiu(8, 8, 1792); a.r(0, 8, 0, 8, 4)   # t0 new x
    a.r(0x23, 9, 8, 17); a.sw(9, 16, F['dx'])
    a.lw(19, 16, F['next'])
    a.label('placed')
    a.sw(18, 16, F['last_oy']); a.sw(19, 16, F['last_ny'])
    a.addiu(9, 19, LINE); a.lw(10, 16, F['next']); a.r(0x2A, 11, 10, 9); a.branch(4, 11, 0, 'next_kept')
    a.sw(9, 16, F['next'])
    a.label('next_kept')
    a.r(0x23, 8, 8, 17); a.r(0x23, 9, 19, 18)                            # t0 dx, t1 dy of this call
    a.branch(5, 24, 0, 'rect_out')
    a.r(0x21, 5, 5, 8); a.r(0x21, 6, 6, 9); a.jump('moved')
    a.label('rect_out')
    a.r(0x21, 4, 4, 8); a.r(0x21, 5, 5, 9); a.r(0x21, 6, 6, 8); a.r(0x21, 7, 7, 9)
    a.label('moved'); a.lw(8, 16, F['moved']); a.addiu(8, 8, 1); a.sw(8, 16, F['moved'])
    a.label('out')
    for k, r in enumerate(SAVED): a.i(55, r, 29, 8*k)
    a.addiu(29, 29, FRAME)
    a.r(8, 0, 25); a.emit(0)                                             # jr t9
    data = a.finish(); assert len(data) <= CONTROL-PLACE; return data


def control_block(count, enabled=1):
    c = bytearray(0x100)
    fx, fy, sx, sy = anchors()
    struct.pack_into('<3I', c, 0, MAGIC, enabled, count)
    struct.pack_into('<I', c, F['last_oy'], INVALID)
    struct.pack_into('<4I', c, F['full_x'], fx, fy, sx, sy)
    return bytes(c)


def _u(ram, p):
    return struct.unpack_from('<I', ram, p)[0]


def plan(ram):
    """(stubs [(address, bytes)], return addresses, call patches [(address, bytes)]) for the installed programs, or a
    reason string when the native HUD kit's text entries are not installed in this match."""
    import guest_killfeed as feed
    import native_hud_style as style
    if bytes(ram[feed.TEXT:feed.TEXT+8]) != jump(style.NTEXT):
        return 'the native HUD kit does not draw the mod text in this match'
    stubs = [(stub_address(0), stub(0, TEXT_KIND, style.NTEXT)), (stub_address(1), stub(1, TEXT_KIND, style.NTEXT_SMALL))]
    patches = [(feed.TEXT, jump(stub_address(0)))]
    # SMALL_TEXT exists only in three- and four-view matches (four_player_mode); elsewhere its entry is empty.
    if bytes(ram[feed.SMALL_TEXT:feed.SMALL_TEXT+8]) == jump(style.NTEXT_SMALL):
        patches.append((feed.SMALL_TEXT, jump(stub_address(1))))
    helper_stub = {}
    for k, (name, kind) in enumerate(HELPERS):
        helper_stub[jal(style.helper(name))] = (stub_address(2+k), name)
        stubs.append((stub_address(2+k), stub(2+k, kind, style.helper(name))))
    texts = {jal(feed.TEXT), jal(feed.SMALL_TEXT)}
    ras = []
    for start, end, helpers in regions():
        for p in range(start, end, 4):
            word = bytes(ram[p:p+4])
            if word in texts:
                ras.append(p+8)
            elif word in helper_stub and helper_stub[word][1] in helpers:
                ras.append(p+8); patches.append((p, jal(helper_stub[word][0])))
    if len(ras) > MAX_RAS: raise ValueError('Too many mod message calls')
    return stubs, ras, patches


def wanted(settings):
    import mod_settings
    options = mod_settings.validate_settings({} if settings is None else settings)
    return options[KEY] == 'under_health_bar'


def program_blocks(stubs, ras):
    return stubs + [(PLACE, place_code()), (CONTROL, control_block(len(ras))),
                    (RAS, b''.join(struct.pack('<I', p) for p in ras))]


def build_memory(ram, settings=None, source='<prepared>'):
    """Installed after native_hud_style (the last builder): it moves the kit's own text entries."""
    if len(ram) != 0x8000000:
        return dict(blocks=[], skipped='no captured 128 MiB RAM')
    if _u(ram, CONTROL) == MAGIC:
        validate_memory(ram)
        return dict(blocks=[], status='MOD MESSAGES UNDER THE HEALTH BAR (already installed)')
    if not wanted(settings):
        return dict(blocks=[], status='MOD MESSAGES IN THEIR USUAL PLACES')
    found = plan(ram)
    if isinstance(found, str):
        return dict(blocks=[], skipped=found)
    stubs, ras, patches = found
    if any(ram[BASE:END]): raise ValueError('Mod message placement reservation occupied')
    pieces = program_blocks(stubs, ras) + patches
    return dict(source=str(source), control=CONTROL, status='MOD MESSAGES UNDER THE HEALTH BAR', calls=len(ras),
                blocks=[dict(address=p, expected_hex=bytes(ram[p:p+len(d)]).hex(), data_hex=bytes(d).hex())
                        for p, d in pieces])


def validate_memory(ram):
    import guest_killfeed as feed
    import native_hud_style as style
    if _u(ram, CONTROL) != MAGIC: raise ValueError('Mod message placement is not installed')
    count = _u(ram, CONTROL+F['count'])
    if count > MAX_RAS: raise ValueError('Mod message placement table changed')
    code = place_code()
    if bytes(ram[PLACE:PLACE+len(code)]) != code: raise ValueError('Mod message placement executable changed')
    if bytes(ram[feed.TEXT:feed.TEXT+8]) != jump(stub_address(0)) or \
            bytes(ram[feed.SMALL_TEXT:feed.SMALL_TEXT+8]) not in (jump(stub_address(1)), jump(style.NTEXT_SMALL), bytes(8)):
        raise ValueError('Mod message placement entries changed')
