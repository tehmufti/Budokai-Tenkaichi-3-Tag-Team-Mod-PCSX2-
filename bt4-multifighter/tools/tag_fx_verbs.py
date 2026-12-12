"""Private native effects ("fx verbs") for scripted tag attacks: aura, vanish, burst, ground crash, attack shout.

Every verb is a guest routine with one ABI: a0 = actual actor pointer (the 0x1600-byte fighter), a1..a3 =
parameters, v0 = 1 done / 0 refused. All other registers (GPR, FPR, FCSR, HI/LO) are preserved. No verb blocks,
loads a file, allocates from a native arena or writes another fighter. A refused verb is cosmetic only: the
caller never cancels a scene because of it. STOP_ALL ends every lease and hide this module holds.

What each verb drives (USA addresses, every one through A(); decomp names in notes/FX.md):
  aura_on / aura_off  EftAura_Command 165418 (0 start, 1 stop, 2 burst start, 3 burst end, 7 kill) and
                      EftAura_SetLevel 165180. The fighter's own BtlFx_UpdateAura 1D02B8 would stop an aura
                      every update while ki is below half, so a scoped detour at its entry skips the native
                      update only for fighters this module leases (lease rows expire on their own).
  (charge)            aura_on a2 bits 3..5: the game's own ki charge effect EftCharge_Start 1762A8 / _Burst 176320
                      / _Stop 176368 (the fighter's effect pack entry 2, in its form's colours; the burst adds its
                      burst emitters and one screen shock wave), what fighter effect requests 7 / 8 drive when ki is
                      charged to max power. BtlFx_UpdateChargeFx 1D0478 would end it every update (request 7 is off
                      in a scene), so a second scoped detour skips that update for a lease that carries a charge.
  vanish_out / _in    EftShotFx_Start 180A00 kinds 0 (vanish column) / 1 (appear column), the native teleport
                      lines; the model is hidden with the held actor flag 0xB (1DA9D0 / 1DAA50), which native
                      1C0EB8 turns into the draw bit; sound 0x20 of the common bank (what native vanish plays).
  burst               EftImpact_SpawnBlast 187BE0 (blast impact sets 0 energy burst / 1 fire cloud, the
                      projectile explosion pool of 30), ScrWarp_Spawn 245740 (screen shock ring, 10 objects),
                      optional ground ring EftGndDust_SpawnLandingScaled 1974F8 and sound 71.
  crash               EftGndDust_SpawnLandingScaled 1974F8 (ring of dust at a ground point) and optionally
                      EftGndDust_SpawnBurst 197318 and sound 0x25 (native heavy landing). The real native
                      crash is the victim's own fall 217 -> ground bounce 0xCD; this verb is the add-on.
  dash_on / dash_off  EftGlow_Request 1714E8 (0 start, 1 fade out, 2 remove), EftAura_Command 6 / 5 (the aura
                      fades out under the shell and back in) and BtlObj_SetColorMode 2500E8 bit 6: the dash
                      shell of BtlFx_UpdatePowerUpLook (fighter effect requests 4 / 5), in the form's colours.
  blast               EftKiBlast_Fire 176E70 with the fighter's own ki blast record (object +0x924, kind 0) and
                      canHit 0: the projectile, its hand flash and trail as a picture, no hit records.
  voice_shout         Voice_PlayCharaEx 265E38 with the technique voice line 0x53 + 2*slot + part (what
                      BtlCharSnd_PlayTechSounds plays on a technique's voice events), lip sync through
                      BtlObj_SetSubState 24F5D8 (obj, 2, line), only when both character-voice streams are idle.
  (fused kids)        a detour at BtlScene_IsEffectHidden 12D298 answers "shown" for the two hidden kids' object
                      ids while a plan's fusion stands in for them, so their real beam draws from the fusion's hands.

Guest RAM 0x06E00000..0x06E20000 (see notes/FX.md for the reservation check).
"""
import struct
from native_map import A, ACTOR_HZ, FLAG
from prototype import Assembler
import fresh_team_combat as core
import fusion_partner_lifecycle as full
import beam_struggle as fp
import tag_team_rush as tag
import tag_rush_audio_queue as audio_queue
import extra_voice

BASE, END = 0x06E00000, 0x06E20000
AURA_ON, AURA_OFF = BASE+0x0000, BASE+0x1000
VANISH_OUT, VANISH_IN = BASE+0x2000, BASE+0x3000
BURST, CRASH = BASE+0x4000, BASE+0x5000
VOICE_SHOUT, STOP_ALL = BASE+0x6000, BASE+0x7000
HOOK = BASE+0x8000
CODE_END = BASE+0x9000
TRAIL, TRAIL_END = BASE+0xA000, BASE+0xB000
BLAST, DASH_ON, DASH_OFF, FX2_END = BASE+0xB000, BASE+0xC000, BASE+0xD000, BASE+0xE000
FUSED_FX, FUSED_FX_END = BASE+0xE000, BASE+0xE100   # fused kids' effect test detour (fused_fx_code)
CHARGE_HOOK, CHARGE_HOOK_END = BASE+0xE100, BASE+0xE200   # charge effect update detour (charge_hook_code)
STATE = BASE+0x1F000
VERBS = dict(aura_on=AURA_ON, aura_off=AURA_OFF, vanish_out=VANISH_OUT, vanish_in=VANISH_IN, burst=BURST,
             crash=CRASH, voice_shout=VOICE_SHOUT, stop_all=STOP_ALL, trail=TRAIL, blast=BLAST, dash_on=DASH_ON,
             dash_off=DASH_OFF)

MAGIC = 0x46585631
# State header. leases/hidden: live row counts (the detour's fast path reads only magic and these two).
S = dict(magic=0, manager=4, count=8, leases=12, hidden=16, accepted=20, refused=24, expired=28, skip=32, entries=36, served=40)
ROWS, ROW, NROWS = STATE+0x40, 32, 8           # aura lease rows
HIDE, HROW, NHIDE = STATE+0x140, 32, 8         # hidden actor rows
LINES, NLINES = STATE+0x240, 8                 # object ids we started vanish lines for (word each, -1 free)
DASH, DROW, NDASH = STATE+0x260, 16, 8         # fighters whose dash shell this module started
STATE_END = STATE+0x2E0
L = dict(actor=0, obj=4, mode=8, level=12, ticks=16, flare=20, charge=24)   # mode 1 on, 2 off; charge 1: ours
D = dict(actor=0, obj=4, prior=8, index=12)                      # prior: the colour mode bit 6 it had
H = dict(actor=0, obj=4, prior=8, ticks=12)

# Native entries (USA).
AURA_COMMAND, AURA_LEVEL = A(0x165418), A(0x165180)
UPDATE_AURA = A(0x1D02B8)
UPDATE_CHARGE = A(0x1D0478)               # BtlFx_UpdateChargeFx(fighter): requests 7 / 8 -> the charge effect
CHARGE_START, CHARGE_BURST, CHARGE_STOP = A(0x1762A8), A(0x176320), A(0x176368)   # (&objId), (objId), (objId)
SHOTFX_START = A(0x180A00)
SET_HELD, CLEAR_FLAG, TEST_FLAG = A(0x1DA9D0), A(0x1DAA50), A(0x1DAC78)
SPAWN_BLAST = A(0x187BE0)
DUST_LAND, DUST_BURST = A(0x1974F8), A(0x197318)
SCREEN_RING = A(0x245740)
NODE_POS = A(0x2058E0)
try: BODY_TRAILS = A(0x15EF18)            # EftSpdLine_SpawnBodyTrails(objId): native request 0xB's dash trails
except Exception: BODY_TRAILS = None      # not mapped on this disc (Europe / Japan): no trail verb, the cue is skipped
if BODY_TRAILS is None: del VERBS['trail']
GLOW_REQUEST, COLOR_MODE = A(0x1714E8), A(0x2500E8)
CHAR_LIST = A(0x1722C0)                   # EftChar_GetList(objId, kind): the fighter's own effect task lists
try: BLAST_FIRE = A(0x176E70)             # EftKiBlast_Fire(&EftRArg)
except Exception: BLAST_FIRE = None       # not mapped on this disc (Europe / Japan): no blast verb, the ball is drawn
if BLAST_FIRE is None: del VERBS['blast']
VOICE, VOICE_IDLE, SUBSTATE = A(0x265E38), A(0x265B48), A(0x24F5D8)
PAUSED = A(0x333700)
EFFECT_HIDDEN = A(0x12D298)               # BtlScene_IsEffectHidden(objId, kind): 1 = the owner's effect is culled
# gp-relative globals (USA $gp 0x304270; the assembler translates base-28 offsets per disc).
GP_AURA, GP_IMPACT, GP_IMPACT_LIST = -22640, -22516, -22512      # 0x2FEA00, 0x2FEA7C, 0x2FEA80
GP_SHOTFX, GP_DUST, GP_SCREEN_RING = -20672, -22480, -22124     # 0x2FF1B0, 0x2FEAA0, 0x2FEC04
GP_MANAGER = -22364
GP_GLOW, GP_CHARFX = -22584, -22568       # gEftGlow 0x2FEA38 (+0 fighter rows), gEftChar 0x2FEA48
GP_CHARGE_SLOT = -22472                   # gEftCharSlot 0x2FEAA8: the per-fighter effect task slots (charge: kind 0)
CHARGE_ON, CHARGE_PEAK, CHARGE_OFF = 8, 16, 32   # aura_on a2 bits: the game's charge effect start / burst / end
COLOR_BITS = 2868                         # BtlObj colour mode requests (bit 6: the powered-up look)
KI_RECORDS = 0x924                        # BtlObj: the fighter's 13 ki blast records of 0x34 bytes (kind 0 first)
IMPACT_SIZE = 11208                       # gEftImpact: two counters + 14 emitter sets of 800 bytes
BLAST_SET = 0x12C8                        # blast set 0 inside gEftImpact; set k at BLAST_SET + 800*k
HIDE_FLAG = FLAG(0xB)                     # native 1C0EB8 clears the object draw bit while it is up

ENERGY, FIRE, RING, GROUND, SOUND = 1, 2, 4, 8, 16
BURST_DEFAULT = ENERGY | FIRE | RING | (2 << 8)       # live review Dec 1: blast set id 2 = the big lasting fireball
# Live-reviewed presets (scale, flags): the end of a double beam, and a small Special Beam Cannon pierce.
BURST_DOUBLE_BEAM = (1.6, BURST_DEFAULT)
BURST_PIERCE = (0.8, ENERGY | RING | (1 << 8))
BURST_SCALE, FIRE_RATIO, FIRE_RISE = 1.6, 0.75, 0.5
RING_SECONDS, RING_RADIUS, RING_WIDTH, RING_SPEED, RING_JITTER = 0.8, 10.0, 50.0, 8.0, 0.4
VANISH_SOUND, CRASH_SOUND, BURST_SOUND = 0x20, 0x25, 71
SOUND_NEAR, SOUND_FAR = 200.0, 1500.0
TECH_VOICE_BASE = 0x53                    # slot 0..4 -> 0x53, 0x55, 0x57, 0x59, 0x5B (+1 second line)
LEASE_TICKS = 20*ACTOR_HZ                 # lease / hide expiry when nobody calls stop_all
MAX_COORDINATE_BITS = 0x49742400          # |coordinate| < 1e6, also rejects NaN and infinities
SCRATCH = 0x2A0                           # free part of tag.save's 0x400-byte frame
POS, DIR, ARG, GROUND_POS, UP = 0x300, 0x310, 0x300, 0x340, 0x350
BARG = 0x2A0                              # blast: its 0x50-byte launch block


def bits(value):
    return struct.unpack('<I', struct.pack('<f', value))[0]


# ------------------------------------------------------------------------------------------ shared pieces

def prepare(a):
    """s4 = active count (from core.gate in t2). Clears the tables when they belong to another battle."""
    a.li(21, STATE); a.lw(8, 21, S['magic']); a.li(9, MAGIC); a.branch(5, 8, 9, 'fresh')
    a.lw(8, 21, S['manager']); a.lw(9, 28, GP_MANAGER); a.branch(5, 8, 9, 'fresh')
    a.lw(8, 21, S['count']); a.branch(4, 8, 20, 'prepared')
    a.label('fresh')
    for off in range(0, STATE_END-STATE, 4): a.sw(0, 21, off)
    a.addiu(8, 0, -1)
    for i in range(NLINES): a.sw(8, 21, LINES-STATE+4*i)
    a.lw(8, 28, GP_MANAGER); a.sw(8, 21, S['manager']); a.sw(20, 21, S['count'])
    a.li(8, MAGIC); a.sw(8, 21, S['magic'])
    a.label('prepared')


def resolve(a, fail):
    """a0 actual actor -> s0 actor, s1 model, s2 index, s3 object id, s4 active count. t0..t2 scratch."""
    a.move(16, 4); core.gate(a, fail); a.move(20, 10)
    full.pointer(a, 16, 0x1600, fail)
    a.lw(18, 16); a.r(0x2B, 9, 18, 20); a.branch(4, 9, 0, fail)
    a.r(0, 8, 0, 18, 2); a.li(9, core.POINTERS); a.r(0x21, 8, 8, 9); a.lw(8, 8); a.branch(5, 8, 16, fail)
    a.lw(19, 16, 12); a.i(11, 9, 19, 12); a.branch(4, 9, 0, fail)
    a.r(0, 8, 0, 19, 2); a.li(9, core.MODELS); a.r(0x21, 8, 8, 9); a.lw(17, 8)
    full.pointer(a, 17, 0x1700, fail)
    a.lw(8, 17, 16); a.branch(5, 8, 19, fail)
    for off in (4, 8): a.lw(8, 17, off); a.addiu(9, 0, 1); a.branch(5, 8, 9, fail)


def not_paused(a, fail):
    a.li(8, PAUSED); a.lw(8, 8); a.branch(5, 8, 0, fail)


def finite_point(a, base, off, fail):
    for k in (0, 4, 8):
        a.lw(8, base, off+k); a.li(9, 0x7FFFFFFF); a.r(0x24, 8, 8, 9)
        a.li(9, MAX_COORDINATE_BITS); a.r(0x2B, 10, 8, 9); a.branch(4, 10, 0, fail)


def copy_point(a, source, soff, doff):
    for k in (0, 4, 8): a.lw(8, source, soff+k); a.sw(8, 29, doff+k)
    a.li(8, bits(1.0)); a.sw(8, 29, doff+12)


def find_row(a, table, stride, count, key_reg, out, found, free_label=None, prefix='row'):
    """out = row whose +0 equals key_reg (-> found); with free_label, first free row -> free_label (out set)."""
    a.li(out, table); a.move(10, 0); a.move(11, 0)
    a.label(prefix+'_scan'); a.lw(8, out); a.branch(4, 8, key_reg, found)
    if free_label:
        a.branch(5, 8, 0, prefix+'_next'); a.branch(5, 11, 0, prefix+'_next'); a.move(11, out)
    a.label(prefix+'_next'); a.addiu(out, out, stride); a.addiu(10, 10, 1)
    a.addiu(9, 0, count); a.branch(5, 10, 9, prefix+'_scan')
    if free_label:
        a.move(out, 11); a.branch(5, out, 0, free_label)


def bump(a, key):
    a.li(8, STATE); a.lw(9, 8, S[key]); a.addiu(9, 9, 1); a.sw(9, 8, S[key])


def finish(a, entry, limit):
    a.label('yes'); a.addiu(2, 0, 1); a.jump('done')
    a.label('no'); bump(a, 'refused'); a.move(2, 0)
    a.label('done'); tag.restore(a, result=2); a.jr()
    data = a.finish(); assert entry+len(data) <= limit, hex(entry+len(data)); return data


def sound(a, pos_off, sound_id):
    """Positional common-bank sound through the tag audio queue (delivered after the native frame clear)."""
    a.addiu(4, 29, pos_off); a.move(5, 0); a.addiu(6, 0, sound_id)
    fp.fconst(a, 12, SOUND_NEAR); fp.fconst(a, 13, SOUND_FAR); a.call(audio_queue.ENQUEUE)


# ------------------------------------------------------------------------------------------ aura

def aura_on_code():
    """a0 actor, a1 level (float bits, 0 = 1.0), a2 bit0 flare (burst start), bit1 the flare's peak (what the game
    shows when a charge is let go), bit2 calm (a running flare ends; nothing otherwise), bit3 the game's charge
    effect starts round the fighter, bit4 it bursts (max power), bit5 it ends (fades out), a3 lease ticks (0 =
    default)."""
    a = Assembler(AURA_ON); tag.save(a); a.move(22, 5); a.move(23, 6); a.move(30, 7)
    resolve(a, 'no'); prepare(a)
    a.lw(8, 28, GP_AURA); a.branch(4, 8, 0, 'no')
    # level: 0 -> 1.0; otherwise finite and 0 < level <= 2.
    a.branch(5, 22, 0, 'level_given'); a.li(22, bits(1.0))
    a.label('level_given'); a.li(9, 0x7F800000); a.r(0x24, 8, 22, 9); a.branch(4, 8, 9, 'no')
    fp.mtc1(a, 22, 0); fp.fconst(a, 1, 0.0); fp.fop(a, 0x36, 0, 0, 1); a.branch(17, 8, 1, 'no')
    fp.fconst(a, 1, 2.0); fp.fop(a, 0x34, 0, 1, 0); a.branch(17, 8, 1, 'no')
    find_row(a, ROWS, ROW, NROWS, 16, 21, 'have_row', 'new_row', 'lease')
    a.jump('no')
    a.label('new_row'); a.sw(16, 21, L['actor']); a.sw(19, 21, L['obj']); a.sw(0, 21, L['flare']); a.sw(0, 21, L['charge'])
    a.li(8, STATE); a.lw(9, 8, S['leases']); a.addiu(9, 9, 1); a.sw(9, 8, S['leases'])
    a.label('have_row'); a.sw(19, 21, L['obj']); a.addiu(8, 0, 1); a.sw(8, 21, L['mode'])
    a.sw(22, 21, L['level'])
    a.branch(5, 30, 0, 'ticks_given'); a.li(30, LEASE_TICKS)
    a.label('ticks_given'); a.sw(30, 21, L['ticks'])
    a.move(4, 19); a.move(5, 0); a.call(AURA_COMMAND)
    a.move(4, 19); fp.mtc1(a, 22, 12); a.call(AURA_LEVEL)
    a.i(12, 8, 23, 2); a.branch(4, 8, 0, 'no_peak')
    a.move(4, 19); a.addiu(5, 0, 4); a.call(AURA_COMMAND); a.addiu(8, 0, 1); a.sw(8, 21, L['flare']); a.jump('accepted')
    a.label('no_peak'); a.i(12, 8, 23, 1); a.branch(4, 8, 0, 'calm')
    a.move(4, 19); a.addiu(5, 0, 2); a.call(AURA_COMMAND); a.addiu(8, 0, 1); a.sw(8, 21, L['flare']); a.jump('accepted')
    a.label('calm'); a.i(12, 8, 23, 4); a.branch(4, 8, 0, 'accepted')
    a.lw(8, 21, L['flare']); a.branch(4, 8, 0, 'accepted')
    a.move(4, 19); a.addiu(5, 0, 3); a.call(AURA_COMMAND); a.sw(0, 21, L['flare'])
    a.label('accepted'); charge_requests(a); bump(a, 'accepted'); a.jump('yes')
    return finish(a, AURA_ON, AURA_OFF)


def charge_requests(a):
    """aura_on a2 (s7) bits 3..5 for the leased fighter (s3 object id, s5 its lease row). The charge effect lives in
    the fighter's own effect task slot (none for a fighter without one: the native calls then do nothing); the row's
    charge mark makes the charge detour hold the native update off while the plan owns the effect."""
    a.i(12, 8, 23, CHARGE_ON | CHARGE_PEAK | CHARGE_OFF); a.branch(4, 8, 0, 'charge_done')
    a.lw(8, 28, GP_CHARGE_SLOT); a.branch(4, 8, 0, 'charge_done')
    a.i(12, 8, 23, CHARGE_ON); a.branch(4, 8, 0, 'charge_peak')
    a.sw(19, 29, SCRATCH); a.addiu(4, 29, SCRATCH); a.call(CHARGE_START)
    a.addiu(8, 0, 1); a.sw(8, 21, L['charge'])
    a.label('charge_peak'); a.i(12, 8, 23, CHARGE_PEAK); a.branch(4, 8, 0, 'charge_off')
    a.move(4, 19); a.call(CHARGE_BURST)
    a.label('charge_off'); a.i(12, 8, 23, CHARGE_OFF); a.branch(4, 8, 0, 'charge_done')
    a.move(4, 19); a.call(CHARGE_STOP); a.sw(0, 21, L['charge'])
    a.label('charge_done')


def aura_off_code():
    """a0 actor, a1 bit0 kill at once (else the native fade-out), a3 lease ticks (0 = default).

    The fighter keeps an 'off' lease so its ki cannot bring the native aura back during the scene."""
    a = Assembler(AURA_OFF); tag.save(a); a.move(22, 5); a.move(30, 7)
    resolve(a, 'no'); prepare(a)
    a.lw(8, 28, GP_AURA); a.branch(4, 8, 0, 'no')
    find_row(a, ROWS, ROW, NROWS, 16, 21, 'have_row', 'new_row', 'lease')
    a.jump('no')
    a.label('new_row'); a.sw(16, 21, L['actor']); a.sw(0, 21, L['flare']); a.sw(0, 21, L['charge'])
    a.li(8, STATE); a.lw(9, 8, S['leases']); a.addiu(9, 9, 1); a.sw(9, 8, S['leases'])
    a.label('have_row'); a.sw(19, 21, L['obj']); a.addiu(8, 0, 2); a.sw(8, 21, L['mode'])
    # A charge effect the plan started ends with the aura.
    a.lw(8, 21, L['charge']); a.branch(4, 8, 0, 'no_charge'); a.sw(0, 21, L['charge'])
    a.lw(8, 28, GP_CHARGE_SLOT); a.branch(4, 8, 0, 'no_charge')
    a.move(4, 19); a.call(CHARGE_STOP)
    a.label('no_charge')
    a.branch(5, 30, 0, 'ticks_given'); a.li(30, LEASE_TICKS)
    a.label('ticks_given'); a.sw(30, 21, L['ticks'])
    a.lw(8, 21, L['flare']); a.branch(4, 8, 0, 'no_flare')
    a.move(4, 19); a.addiu(5, 0, 3); a.call(AURA_COMMAND); a.sw(0, 21, L['flare'])
    a.label('no_flare'); a.i(12, 8, 22, 1); a.addiu(5, 0, 1); a.branch(4, 8, 0, 'command')
    a.addiu(5, 0, 7)
    a.label('command'); a.move(4, 19); a.call(AURA_COMMAND)
    bump(a, 'accepted'); a.jump('yes')
    return finish(a, AURA_OFF, VANISH_OUT)


def hook_code():
    """Detour at BtlFx_UpdateAura (a0 fighter). Leased fighters: the lease drives the aura, native skipped.
    Hidden fighters: the hide flag is re-asserted. Rows expire after their tick budget. t0..t2 fast path."""
    a = Assembler(HOOK)
    a.li(8, STATE); a.lw(9, 8, S['magic']); a.li(10, MAGIC); a.branch(5, 9, 10, 'native')
    a.lw(9, 8, S['leases']); a.lw(10, 8, S['hidden']); a.r(0x25, 9, 9, 10); a.branch(4, 9, 0, 'native')
    a.lw(9, 8, S['manager']); a.lw(10, 28, GP_MANAGER); a.branch(5, 9, 10, 'native')
    tag.save(a); a.move(16, 4); a.move(23, 0)          # s7 = 1 when the native update is skipped
    bump(a, 'entries')                                  # diagnostics: detour entries / native updates replaced
    # Hidden row of this fighter: keep the flag up, count down.
    find_row(a, HIDE, HROW, NHIDE, 16, 21, 'hidden_row', prefix='hide'); a.jump('lease')
    a.label('hidden_row'); a.lw(8, 21, H['ticks']); a.addiu(8, 8, -1); a.sw(8, 21, H['ticks'])
    a.branch(6, 8, 0, 'hide_expired')
    a.move(4, 16); a.addiu(5, 0, HIDE_FLAG); a.call(SET_HELD); a.jump('lease')
    a.label('hide_expired'); a.lw(8, 21, H['prior']); a.branch(5, 8, 0, 'hide_release')
    a.move(4, 16); a.addiu(5, 0, HIDE_FLAG); a.call(CLEAR_FLAG)
    a.label('hide_release'); a.sw(0, 21, H['actor']); a.li(8, STATE); a.lw(9, 8, S['hidden'])
    a.addiu(9, 9, -1); a.sw(9, 8, S['hidden']); bump(a, 'expired')
    # Aura lease of this fighter.
    a.label('lease')
    find_row(a, ROWS, ROW, NROWS, 16, 21, 'lease_row', prefix='aura'); a.jump('leave')
    a.label('lease_row'); a.lw(8, 28, GP_AURA); a.branch(4, 8, 0, 'leave')
    a.lw(19, 21, L['obj']); a.lw(8, 16, 12); a.branch(5, 8, 19, 'release')
    a.lw(8, 21, L['ticks']); a.addiu(8, 8, -1); a.sw(8, 21, L['ticks']); a.branch(6, 8, 0, 'expire')
    a.addiu(23, 0, 1); a.lw(8, 21, L['mode']); a.addiu(9, 0, 1); a.branch(5, 8, 9, 'off')
    a.move(4, 19); a.move(5, 0); a.call(AURA_COMMAND)
    a.move(4, 19); a.i(49, 12, 21, L['level']); a.call(AURA_LEVEL); a.jump('leave')
    a.label('off'); a.move(4, 19); a.addiu(5, 0, 1); a.call(AURA_COMMAND); a.jump('leave')
    # Expired: stop an 'on' aura (native resumes next update), free the row, run the native update now.
    a.label('expire'); bump(a, 'expired'); a.lw(8, 21, L['mode']); a.addiu(9, 0, 1); a.branch(5, 8, 9, 'release')
    a.move(4, 19); a.addiu(5, 0, 1); a.call(AURA_COMMAND)
    a.label('release'); a.sw(0, 21, L['actor']); a.li(8, STATE); a.lw(9, 8, S['leases'])
    a.addiu(9, 9, -1); a.sw(9, 8, S['leases'])
    a.label('leave'); a.li(8, STATE); a.sw(23, 8, S['skip']); a.lw(9, 8, S['served']); a.r(0x21, 9, 9, 23)
    a.sw(9, 8, S['served']); tag.restore(a)
    a.li(8, STATE); a.lw(8, 8, S['skip']); a.branch(5, 8, 0, 'skip')
    a.label('native')
    a.emit(0x27BDFFE0); a.emit(0xFFB00000)             # displaced: addiu sp,sp,-32 ; sd s0,0(sp)
    a.jump(UPDATE_AURA+8)
    a.label('skip'); a.jr()
    data = a.finish(); assert HOOK+len(data) <= CODE_END; return data


NATIVE_HOOK_WORDS = (0x27BDFFE0, 0xFFB00000)
EFFECT_HIDDEN_WORDS = (0x27BDFFD0, 0xFFB10008)       # addiu sp,sp,-0x30 ; sd s1,8(sp)
CHARGE_HOOK_WORDS = (0x27BDFFE0, 0x24050007)         # addiu sp,sp,-0x20 ; addiu a1,zero,7


def charge_hook_code():
    """Detour at BtlFx_UpdateChargeFx (a0 fighter). A fighter whose lease row carries a charge effect this module
    started: the native update is skipped (with request 7 off it would end the effect every frame; the lease's own
    expiry or stop_all gives it back). Every other call: native. Leaf, t0..t2."""
    a = Assembler(CHARGE_HOOK)
    a.li(8, STATE); a.lw(9, 8, S['magic']); a.li(10, MAGIC); a.branch(5, 9, 10, 'native')
    a.lw(9, 8, S['leases']); a.branch(4, 9, 0, 'native')
    a.lw(9, 8, S['manager']); a.lw(10, 28, GP_MANAGER); a.branch(5, 9, 10, 'native')
    a.li(8, ROWS); a.move(10, 0)
    a.label('scan'); a.lw(9, 8, L['actor']); a.branch(5, 9, 4, 'next')
    a.lw(9, 8, L['charge']); a.branch(5, 9, 0, 'skip')
    a.label('next'); a.addiu(8, 8, ROW); a.addiu(10, 10, 1); a.addiu(9, 0, NROWS); a.branch(5, 10, 9, 'scan')
    a.label('native')
    a.emit(CHARGE_HOOK_WORDS[0]); a.emit(CHARGE_HOOK_WORDS[1])
    a.jump(UPDATE_CHARGE+8)
    a.label('skip'); a.jr()
    data = a.finish(); assert CHARGE_HOOK+len(data) <= CHARGE_HOOK_END, len(data); return data


def fused_fx_code():
    """Detour at BtlScene_IsEffectHidden (a0 objId, a1 kind). While the plan player's fusion is on (tag_plan_engine
    STATE fus_on) both kids of the scene (rows 0 and 1) are hidden (vanish_out: draw bit clear), and the native test
    culls their effects (measured: kind 1, the beam body, answered 1 for the beam's owner on every call of the cue;
    0 right after the split). The real beam the plan fires from Gotenks' hands is a kid's own technique, so for
    those two object ids the answer is 0 (shown) while the fusion stands in. Every other call: native. t0..t2."""
    import tag_plan_engine as engine
    import tag_rush_scene as scene
    a = Assembler(FUSED_FX)
    a.li(8, engine.STATE); a.lw(9, 8, engine.E['magic']); a.li(10, engine.MAGIC); a.branch(5, 9, 10, 'native')
    a.lw(9, 8, engine.E['fus_on']); a.branch(4, 9, 0, 'native')
    for role in (0, 1):
        a.li(8, scene.ROWS+role*scene.STRIDE); a.lw(9, 8, scene.R['model_id']); a.branch(4, 4, 9, 'shown')
    a.label('native')
    a.emit(EFFECT_HIDDEN_WORDS[0]); a.emit(EFFECT_HIDDEN_WORDS[1])
    a.jump(EFFECT_HIDDEN+8)
    a.label('shown'); a.move(2, 0); a.jr()
    data = a.finish(); assert FUSED_FX+len(data) <= FUSED_FX_END, len(data); return data


def hooks():
    """(address, native bytes, installed bytes) of the detours, in the tag installer's hook format: the aura update
    one first, then the fused kids' effect test, then the charge effect update."""
    return [(UPDATE_AURA, struct.pack('<2I', *NATIVE_HOOK_WORDS), struct.pack('<2I', (2 << 26) | (HOOK >> 2), 0)),
            (EFFECT_HIDDEN, struct.pack('<2I', *EFFECT_HIDDEN_WORDS), struct.pack('<2I', (2 << 26) | (FUSED_FX >> 2), 0)),
            (UPDATE_CHARGE, struct.pack('<2I', *CHARGE_HOOK_WORDS), struct.pack('<2I', (2 << 26) | (CHARGE_HOOK >> 2), 0))]


# ------------------------------------------------------------------------------------------ vanish

def vanish_out_code():
    """a0 actor, a1 bit0 no lines, bit1 no sound, a3 hide ticks (0 = default). Hides the model at once."""
    a = Assembler(VANISH_OUT); tag.save(a); a.move(22, 5); a.move(30, 7)
    resolve(a, 'no'); not_paused(a, 'no'); prepare(a)
    find_row(a, HIDE, HROW, NHIDE, 16, 21, 'have_row', 'new_row', 'hide')
    a.jump('no')
    a.label('new_row'); a.sw(16, 21, H['actor']); a.sw(19, 21, H['obj'])
    a.move(4, 16); a.addiu(5, 0, HIDE_FLAG); a.call(TEST_FLAG); a.r(0x2B, 2, 0, 2); a.sw(2, 21, H['prior'])
    a.li(8, STATE); a.lw(9, 8, S['hidden']); a.addiu(9, 9, 1); a.sw(9, 8, S['hidden'])
    a.label('have_row')
    a.branch(5, 30, 0, 'ticks_given'); a.li(30, LEASE_TICKS)
    a.label('ticks_given'); a.sw(30, 21, H['ticks'])
    a.move(4, 16); a.addiu(5, 0, HIDE_FLAG); a.call(SET_HELD)
    a.i(12, 8, 22, 1); a.branch(5, 8, 0, 'lines_done'); lines(a, 0)
    a.label('lines_done'); a.i(12, 8, 22, 2); a.branch(5, 8, 0, 'accepted')
    a.move(4, 19); a.addiu(5, 0, 3); a.addiu(6, 29, POS); a.call(NODE_POS)
    finite_point(a, 29, POS, 'accepted'); sound(a, POS, VANISH_SOUND)
    a.label('accepted'); bump(a, 'accepted'); a.jump('yes')
    return finish(a, VANISH_OUT, VANISH_IN)


def lines(a, kind):
    """Native vanish/appear lines for s3 (two global request slots; a busy module refuses quietly)."""
    a.lw(8, 28, GP_SHOTFX); a.branch(4, 8, 0, f'lines{kind}_done')
    a.move(4, 19); a.addiu(5, 0, kind); a.call(SHOTFX_START); a.branch(4, 2, 0, f'lines{kind}_done')
    # Remember the object id so stop_all can clear a request still pending.
    a.li(8, LINES); a.move(10, 0)
    a.label(f'lines{kind}_scan'); a.lw(9, 8); a.branch(4, 9, 19, f'lines{kind}_done')
    a.addiu(11, 0, -1); a.branch(5, 9, 11, f'lines{kind}_next'); a.sw(19, 8); a.jump(f'lines{kind}_done')
    a.label(f'lines{kind}_next'); a.addiu(8, 8, 4); a.addiu(10, 10, 1); a.addiu(9, 0, NLINES)
    a.branch(5, 10, 9, f'lines{kind}_scan')
    a.label(f'lines{kind}_done')


def vanish_in_code():
    """a0 actor, a1 bit0 no lines, bit1 play the vanish sound too. Shows the model (keeps a prior native hide)."""
    a = Assembler(VANISH_IN); tag.save(a); a.move(22, 5)
    resolve(a, 'no'); prepare(a)
    find_row(a, HIDE, HROW, NHIDE, 16, 21, 'have_row', prefix='hide'); a.jump('no')
    a.label('have_row'); a.lw(8, 21, H['prior']); a.branch(5, 8, 0, 'released')
    a.move(4, 16); a.addiu(5, 0, HIDE_FLAG); a.call(CLEAR_FLAG)
    a.label('released'); a.sw(0, 21, H['actor']); a.li(8, STATE); a.lw(9, 8, S['hidden'])
    a.addiu(9, 9, -1); a.sw(9, 8, S['hidden'])
    a.li(8, PAUSED); a.lw(8, 8); a.branch(5, 8, 0, 'accepted')
    a.i(12, 8, 22, 1); a.branch(5, 8, 0, 'lines_done'); lines(a, 1)
    a.label('lines_done'); a.i(12, 8, 22, 2); a.branch(4, 8, 0, 'accepted')
    a.move(4, 19); a.addiu(5, 0, 3); a.addiu(6, 29, POS); a.call(NODE_POS)
    finite_point(a, 29, POS, 'accepted'); sound(a, POS, VANISH_SOUND)
    a.label('accepted'); bump(a, 'accepted'); a.jump('yes')
    return finish(a, VANISH_IN, BURST)


# ------------------------------------------------------------------------------------------ burst / crash

def point_argument(a, pos_reg, node, fail):
    """POS = 16 bytes at pos_reg, or the actor's model node when pos_reg is 0; finite and bounded."""
    a.branch(4, pos_reg, 0, 'from_node')
    full.pointer(a, pos_reg, 16, fail); copy_point(a, pos_reg, 0, POS); a.jump('point_ready')
    a.label('from_node'); a.move(4, 19); a.addiu(5, 0, node); a.addiu(6, 29, POS); a.call(NODE_POS)
    a.li(8, bits(1.0)); a.sw(8, 29, POS+12)
    a.label('point_ready'); finite_point(a, 29, POS, fail)


def scale_argument(a, reg, default, fail):
    a.branch(5, reg, 0, 'scale_given'); a.li(reg, bits(default))
    a.label('scale_given'); a.li(9, 0x7F800000); a.r(0x24, 8, reg, 9); a.branch(4, 8, 9, fail)
    fp.mtc1(a, reg, 20); fp.fconst(a, 1, 0.0); fp.fop(a, 0x36, 0, 20, 1); a.branch(17, 8, 1, fail)
    fp.fconst(a, 1, 8.0); fp.fop(a, 0x34, 0, 1, 20); a.branch(17, 8, 1, fail)


def impact_ready(a, fail):
    """The battle's blast impact pool and its eight blast sets (impact ids 0..12) are live."""
    a.lw(8, 28, GP_IMPACT_LIST); full.pointer(a, 8, 24, fail, temp=9, test=10)
    a.lw(18, 28, GP_IMPACT); full.pointer(a, 18, IMPACT_SIZE, fail)
    for k in range(8):
        a.lw(10, 18, BLAST_SET+800*k); full.pointer(a, 10, 64, fail)


def blast(a, impact_id, scale_from, ratio, rise):
    """EftImpact_SpawnBlast(&arg, f12 scale, f13 rise); s7 |= accepted."""
    a.li(8, bits(0.0)); a.sw(8, 29, DIR); a.li(8, bits(-1.0)); a.sw(8, 29, DIR+4)
    a.sw(0, 29, DIR+8); a.sw(0, 29, DIR+12)
    if isinstance(impact_id, tuple): a.sw(impact_id[1], 29, ARG+0x20)
    else: a.addiu(8, 0, impact_id); a.sw(8, 29, ARG+0x20)
    a.sw(19, 29, ARG+0x24)
    a.sw(0, 29, ARG+0x28); a.sw(0, 29, ARG+0x2C)
    fp.fconst(a, 1, ratio); fp.fop(a, 2, 12, scale_from, 1); fp.fconst(a, 13, rise)
    a.addiu(4, 29, ARG); a.call(SPAWN_BLAST); a.r(0x25, 23, 23, 2)


def burst_code():
    """a0 owner actor (victim), a1 world point (16 bytes) or 0 = its torso node 17, a2 scale (float bits, 0 = 1.6),
    a3 flags (0 = energy set 2 | fire | ring): 1 energy burst, 2 rising fire cloud, 4 screen shock ring (view 0),
    8 ground dust ring under the owner, 16 explosion sound 71; bits 8..11: blast impact id 1..12 for the energy
    part instead of 0 (a review knob: the common pack's eight blast sets, see notes/FX.md). v0 = 1 when anything
    started."""
    a = Assembler(BURST); tag.save(a); a.move(22, 5); a.move(21, 6); a.move(30, 7)
    resolve(a, 'no'); not_paused(a, 'no')
    a.branch(5, 30, 0, 'flags_given'); a.addiu(30, 0, BURST_DEFAULT)
    a.label('flags_given'); a.r(2, 17, 0, 30, 8); a.i(12, 17, 17, 15); a.i(11, 8, 17, 13); a.branch(4, 8, 0, 'no')
    scale_argument(a, 21, BURST_SCALE, 'no')
    point_argument(a, 22, 17, 'no'); a.move(23, 0)
    a.i(12, 8, 30, ENERGY | FIRE); a.branch(4, 8, 0, 'ring')
    impact_ready(a, 'ring')
    a.i(12, 8, 30, ENERGY); a.branch(4, 8, 0, 'fire'); blast(a, ('r', 17), 20, 1.0, 0.0)
    # The impact task copies its argument; POS is rewritten only by the next spawn.
    a.label('fire'); a.i(12, 8, 30, FIRE); a.branch(4, 8, 0, 'ring'); blast(a, 1, 20, FIRE_RATIO, FIRE_RISE)
    a.label('ring'); a.i(12, 8, 30, RING); a.branch(4, 8, 0, 'ground')
    a.lw(8, 28, GP_SCREEN_RING); a.branch(4, 8, 0, 'ground')
    a.move(4, 0); a.addiu(5, 29, POS); fp.fconst(a, 12, RING_SECONDS)
    for reg, value in ((13, RING_RADIUS), (14, RING_WIDTH), (15, RING_SPEED)):
        fp.fconst(a, 1, value); fp.fop(a, 2, reg, 20, 1)
    fp.fconst(a, 16, RING_JITTER); a.call(SCREEN_RING); a.r(0x25, 23, 23, 2)
    a.label('ground'); a.i(12, 8, 30, GROUND); a.branch(4, 8, 0, 'sound')
    a.lw(8, 28, GP_DUST); a.branch(4, 8, 0, 'sound')
    copy_point(a, 16, 0xC0, GROUND_POS); finite_point(a, 29, GROUND_POS, 'sound')
    ground_ring(a)
    a.label('sound'); a.i(12, 8, 30, SOUND); a.branch(4, 8, 0, 'result')
    sound(a, POS, BURST_SOUND)
    a.label('result'); a.branch(4, 23, 0, 'no'); bump(a, 'accepted'); a.jump('yes')
    return finish(a, BURST, CRASH)


def ground_ring(a):
    """EftGndDust_SpawnLandingScaled(objId, &GROUND_POS, &UP, f12 bright 1, f13 scale f20); marks s7."""
    a.sw(0, 29, UP); a.li(8, bits(-1.0)); a.sw(8, 29, UP+4); a.sw(0, 29, UP+8); a.li(8, bits(1.0)); a.sw(8, 29, UP+12)
    a.move(4, 19); a.addiu(5, 29, GROUND_POS); a.addiu(6, 29, UP)
    fp.fconst(a, 12, 1.0); fp.fop(a, 6, 13, 20); a.call(DUST_LAND); a.addiu(23, 0, 1)


def crash_code():
    """a0 actor, a1 ground point (16 bytes) or 0 = the actor's own ground point (fighter +0xC0), a2 scale (float bits,
    0 = 1.0), a3 flags: 1 add the native dust burst at the actor, 2 heavy landing sound 0x25."""
    a = Assembler(CRASH); tag.save(a); a.move(22, 5); a.move(21, 6); a.move(30, 7)
    resolve(a, 'no'); not_paused(a, 'no'); scale_argument(a, 21, 1.0, 'no')
    a.lw(8, 28, GP_DUST); a.branch(4, 8, 0, 'no')
    a.branch(4, 22, 0, 'own_ground')
    full.pointer(a, 22, 16, 'no'); copy_point(a, 22, 0, GROUND_POS); a.jump('ground_ready')
    a.label('own_ground'); copy_point(a, 16, 0xC0, GROUND_POS)
    a.label('ground_ready'); finite_point(a, 29, GROUND_POS, 'no')
    a.move(23, 0); ground_ring(a)
    a.i(12, 8, 30, 1); a.branch(4, 8, 0, 'sound')
    a.move(4, 19); fp.fop(a, 6, 12, 20); fp.fconst(a, 13, 1.0); a.call(DUST_BURST)
    a.label('sound'); a.i(12, 8, 30, 2); a.branch(4, 8, 0, 'accepted')
    copy_point(a, 29, GROUND_POS, POS); sound(a, POS, CRASH_SOUND)
    a.label('accepted'); bump(a, 'accepted'); a.jump('yes')
    return finish(a, CRASH, VOICE_SHOUT)


# ------------------------------------------------------------------------------------------ voice

def voice_line(slot, part=0):
    return TECH_VOICE_BASE + 2*min(max(slot, 0), 4) + (part & 1)


def voice_shout_code():
    """a0 actor, a1 technique slot 0..4 (above 4 = 4, the ultimate), a2 part 0 first / 1 second line,
    a3 volume 1..127 (0 = 100). Never interrupts a playing character voice (both streams must be idle)."""
    a = Assembler(VOICE_SHOUT); tag.save(a); a.move(22, 5); a.move(23, 6); a.move(30, 7)
    resolve(a, 'no'); not_paused(a, 'no')
    a.li(21, extra_voice.CONTROL); a.lw(8, 21); a.li(9, extra_voice.MAGIC); a.branch(5, 8, 9, 'no')
    a.lw(8, 21, 4); a.lw(9, 28, GP_MANAGER); a.branch(5, 8, 9, 'no')
    a.lw(8, 21, 8); a.branch(5, 8, 20, 'no')
    a.li(8, extra_voice.PLAY_ENTRY); a.lw(9, 8); a.li(10, (2 << 26) | (extra_voice.PLAY >> 2)); a.branch(5, 9, 10, 'no')
    a.lw(9, 8, 4); a.branch(5, 9, 0, 'no')
    for channel in (4, 5):
        a.addiu(21, 0, channel); extra_voice.blockers(a, 21, 'no')
        a.move(4, 21); a.call(VOICE_IDLE); a.branch(4, 2, 0, 'no')
    a.i(11, 8, 22, 5); a.branch(5, 8, 0, 'slot_ok'); a.addiu(22, 0, 4)
    a.label('slot_ok'); a.r(0, 22, 0, 22, 1); a.i(12, 23, 23, 1); a.r(0x21, 22, 22, 23)
    a.addiu(22, 22, TECH_VOICE_BASE)
    a.branch(5, 30, 0, 'volume_given'); a.addiu(30, 0, 100)
    a.label('volume_given'); a.i(11, 8, 30, 128); a.branch(4, 8, 0, 'no')
    a.move(4, 18); a.lw(5, 17, 12); a.move(6, 22); a.move(7, 30); a.move(8, 0); a.call(VOICE)
    a.move(4, 17); a.addiu(5, 0, 2); a.move(6, 22); a.call(SUBSTATE)
    bump(a, 'accepted'); a.jump('yes')
    return finish(a, VOICE_SHOUT, STOP_ALL)


# ------------------------------------------------------------------------------------------ trail

def trail_code():
    """a0 actor: one batch of the game's own dash trails behind its body (EftSpdLine_SpawnBodyTrails, what the
    native fast-movement request 0xB calls every frame). The trails come from the shared speed-line pool (30 trails,
    40 streaks); a full pool just draws fewer. Visual only; the native function checks its own module."""
    a = Assembler(TRAIL); tag.save(a)
    resolve(a, 'no'); not_paused(a, 'no')
    a.move(4, 19); a.call(BODY_TRAILS); a.branch(4, 2, 0, 'no')
    bump(a, 'accepted'); a.jump('yes')
    return finish(a, TRAIL, TRAIL_END)


# ------------------------------------------------------------------------------------------ dash shell

def glow_ready(a, fail, prefix='glow'):
    """The battle's glow module is live and has a row for this fighter index (s2). t0..t2."""
    a.lw(8, 28, GP_GLOW); full.pointer(a, 8, 0x700, fail, temp=9, test=10)
    a.lw(9, 8); a.r(0x2B, 9, 18, 9); a.branch(4, 9, 0, fail)


def dash_on_code():
    """a0 actor: the game's own dash shell round the fighter in its form's colours (what a native dash and the
    rush approach show: EftGlow_Request start, the ordinary aura faded out under it, the powered-up colour mode,
    as BtlFx_UpdatePowerUpLook does for requests 4 / 5). It stays until dash_off or stop_all."""
    a = Assembler(DASH_ON); tag.save(a)
    resolve(a, 'no'); not_paused(a, 'no'); prepare(a); glow_ready(a, 'no')
    find_row(a, DASH, DROW, NDASH, 16, 21, 'have_row', 'new_row', 'dash')
    a.jump('no')
    a.label('new_row'); a.sw(16, 21, D['actor'])
    a.lw(8, 17, COLOR_BITS); a.r(2, 8, 0, 8, 6); a.i(12, 8, 8, 1); a.sw(8, 21, D['prior'])
    a.label('have_row'); a.sw(19, 21, D['obj']); a.sw(18, 21, D['index'])
    a.move(4, 18); a.move(5, 0); a.call(GLOW_REQUEST)
    a.lw(8, 28, GP_AURA); a.branch(4, 8, 0, 'mode'); a.move(4, 19); a.addiu(5, 0, 6); a.call(AURA_COMMAND)
    a.label('mode'); a.move(4, 17); a.addiu(5, 0, 6); a.addiu(6, 0, 1); a.call(COLOR_MODE)
    bump(a, 'accepted'); a.jump('yes')
    return finish(a, DASH_ON, DASH_OFF)


def dash_off_code():
    """a0 actor, a1 bit0 remove at once (else the native fade-out): ends the shell dash_on started; the ordinary aura
    fades back in and the colour mode returns to what it was."""
    a = Assembler(DASH_OFF); tag.save(a); a.move(22, 5)
    resolve(a, 'no'); prepare(a)
    find_row(a, DASH, DROW, NDASH, 16, 21, 'have_row', prefix='dash'); a.jump('no')
    a.label('have_row'); a.lw(23, 21, D['prior']); a.sw(0, 21, D['actor'])
    glow_ready(a, 'aura')
    a.i(12, 8, 22, 1); a.addiu(5, 0, 1); a.branch(4, 8, 0, 'request'); a.addiu(5, 0, 2)
    a.label('request'); a.move(4, 18); a.call(GLOW_REQUEST)
    a.label('aura'); a.lw(8, 28, GP_AURA); a.branch(4, 8, 0, 'mode'); a.move(4, 19); a.addiu(5, 0, 5); a.call(AURA_COMMAND)
    a.label('mode'); a.move(4, 17); a.addiu(5, 0, 6); a.move(6, 23); a.call(COLOR_MODE)
    bump(a, 'accepted'); a.jump('yes')
    return finish(a, DASH_OFF, FX2_END)


# ------------------------------------------------------------------------------------------ ki blast

def blast_code():
    """a0 shooter actor, a1 = model node | flight ticks << 8, a2 = target point (16 bytes): one ki blast of the
    fighter's own kind (its uncharged tap blast; the look, the flash at the hand and the trail come from its own
    effect pack) from that node to the point in that many ticks, as a picture only: EftKiBlast_Fire with canHit 0
    publishes no hit records, so it damages, deflects and explodes nothing; after its flight it plays its own end.
    Refused (v0 = 0) when the fighter's blast record is another kind of projectile (thrown object, bomb, disc) or
    the point is closer than one unit."""
    a = Assembler(BLAST); tag.save(a); a.move(22, 5); a.move(23, 6)
    resolve(a, 'no'); not_paused(a, 'no')
    full.pointer(a, 23, 16, 'no'); finite_point(a, 23, 0, 'no')
    a.i(12, 30, 22, 255); a.i(11, 8, 30, 59); a.branch(4, 8, 0, 'no')
    a.r(2, 22, 0, 22, 8); a.i(12, 22, 22, 255); a.i(11, 8, 22, 3); a.branch(5, 8, 0, 'no')
    a.lw(8, 28, GP_CHARFX); full.pointer(a, 8, 8, 'no', temp=9, test=10)
    a.lw(21, 17, KI_RECORDS); full.pointer(a, 21, 0x34, 'no')
    a.i(36, 18, 21, 2); a.i(11, 8, 18, 2); a.branch(4, 8, 0, 'no')          # record type: 0 or 1 only
    a.move(4, 19); a.addiu(5, 0, 1); a.branch(4, 18, 0, 'list'); a.addiu(5, 0, 2)
    a.label('list'); a.call(CHAR_LIST); a.branch(4, 2, 0, 'no')
    a.move(4, 19); a.move(5, 30); a.addiu(6, 29, POS); a.call(NODE_POS); finite_point(a, 29, POS, 'no')
    # f1..f3 = target - hand, f4 = its length
    for k in range(3):
        a.i(49, 1+k, 23, 4*k); a.i(49, 4, 29, POS+4*k); fp.fop(a, 1, 1+k, 1+k, 4)
    fp.fop(a, 2, 4, 1, 1); fp.fop(a, 2, 5, 2, 2); fp.fop(a, 0, 4, 4, 5); fp.fop(a, 2, 5, 3, 3); fp.fop(a, 0, 4, 4, 5)
    fp.fop(a, 4, 4, 4, 4)
    fp.fconst(a, 5, 1.0); fp.fop(a, 0x34, 0, 4, 5); a.branch(17, 8, 1, 'no')
    fp.fconst(a, 5, 4000.0); fp.fop(a, 0x34, 0, 5, 4); a.branch(17, 8, 1, 'no')
    # the launch block (EftRArg, 0x50 bytes; 8-byte aligned: the native copies it with 64-bit loads)
    for off in range(0, 0x50, 4): a.sw(0, 29, BARG+off)
    for k in range(3): fp.fop(a, 3, 5, 1+k, 4); a.i(57, 5, 29, BARG+4*k)
    a.li(8, bits(1.0)); a.sw(8, 29, BARG+12)
    a.i(41, 19, 29, BARG+0x10); a.i(41, 19, 29, BARG+0x12); a.i(41, 30, 29, BARG+0x14)
    a.i(33, 8, 17, 0xA24); a.i(41, 8, 29, BARG+0x16)
    a.i(40, 18, 29, BARG+0x1A); a.i(36, 8, 21, 3); a.i(40, 8, 29, BARG+0x1B)
    a.i(41, 22, 29, BARG+0x1C)
    # it stands for its first frame, then steps: the whole way in ticks - 1 steps
    a.addiu(8, 22, -1); fp.mtc1(a, 8, 5); fp.cvt_s_w(a, 5, 5); fp.fop(a, 3, 5, 4, 5); a.i(57, 5, 29, BARG+0x20)
    a.lw(8, 21, 0x28); a.sw(8, 29, BARG+0x28); a.lw(8, 21, 0x2C); a.sw(8, 29, BARG+0x2C)
    a.addiu(8, 0, 1); a.sw(8, 29, BARG+0x34)
    a.addiu(4, 29, BARG); a.call(BLAST_FIRE)
    bump(a, 'accepted'); a.jump('yes')
    return finish(a, BLAST, DASH_ON)


# ------------------------------------------------------------------------------------------ stop_all

def stop_all_code():
    """No arguments needed (a0 ignored). Ends every dash shell and lease (an 'on' aura fades out, the native update resumes next
    frame), shows every actor this module hid (a hide the actor already had stays), clears pending vanish-line
    requests it started. Blast impacts, dust and shock rings are short native one-shots that retire themselves
    (at most ~2 s). Always v0 = 1."""
    a = Assembler(STOP_ALL); tag.save(a)
    a.li(21, STATE); a.lw(8, 21, S['magic']); a.li(9, MAGIC); a.branch(5, 8, 9, 'yes')
    a.lw(8, 21, S['manager']); a.lw(9, 28, GP_MANAGER); a.branch(5, 8, 9, 'forget')
    # Dash shells: only a fighter that is still the same live one is touched.
    a.li(22, DASH); a.move(23, 0)
    a.label('dash_scan'); a.lw(16, 22, D['actor']); a.branch(4, 16, 0, 'dash_next')
    full.pointer(a, 16, 0x1600, 'dash_free')
    a.lw(19, 22, D['obj']); a.lw(8, 16, 12); a.branch(5, 8, 19, 'dash_free')
    a.lw(18, 16); a.lw(8, 22, D['index']); a.branch(5, 8, 18, 'dash_free')
    a.i(11, 9, 18, 32); a.branch(4, 9, 0, 'dash_free')
    a.r(0, 8, 0, 18, 2); a.li(9, core.POINTERS); a.r(0x21, 8, 8, 9); a.lw(8, 8); a.branch(5, 8, 16, 'dash_free')
    a.i(11, 9, 19, 12); a.branch(4, 9, 0, 'dash_free')
    a.r(0, 8, 0, 19, 2); a.li(9, core.MODELS); a.r(0x21, 8, 8, 9); a.lw(17, 8)
    full.pointer(a, 17, 0x1700, 'dash_free'); a.lw(8, 17, 16); a.branch(5, 8, 19, 'dash_free')
    glow_ready(a, 'dash_aura')
    a.move(4, 18); a.addiu(5, 0, 1); a.call(GLOW_REQUEST)
    a.label('dash_aura'); a.lw(8, 28, GP_AURA); a.branch(4, 8, 0, 'dash_mode')
    a.move(4, 19); a.addiu(5, 0, 5); a.call(AURA_COMMAND)
    a.label('dash_mode'); a.move(4, 17); a.addiu(5, 0, 6); a.lw(6, 22, D['prior']); a.call(COLOR_MODE)
    a.label('dash_free')
    for off in range(0, DROW, 4): a.sw(0, 22, off)
    a.label('dash_next'); a.addiu(22, 22, DROW); a.addiu(23, 23, 1); a.addiu(8, 0, NDASH); a.branch(5, 23, 8, 'dash_scan')
    # Aura leases.
    a.li(22, ROWS); a.move(23, 0)
    a.label('lease_scan'); a.lw(16, 22, L['actor']); a.branch(4, 16, 0, 'lease_next')
    a.lw(8, 22, L['charge']); a.branch(4, 8, 0, 'lease_aura')          # a charge effect the plan started ends
    a.lw(8, 28, GP_CHARGE_SLOT); a.branch(4, 8, 0, 'lease_aura')
    a.lw(4, 22, L['obj']); a.call(CHARGE_STOP)
    a.label('lease_aura'); a.lw(8, 28, GP_AURA); a.branch(4, 8, 0, 'lease_free')
    a.lw(19, 22, L['obj']); a.lw(8, 22, L['flare']); a.branch(4, 8, 0, 'lease_mode')
    a.move(4, 19); a.addiu(5, 0, 3); a.call(AURA_COMMAND)
    a.label('lease_mode'); a.lw(8, 22, L['mode']); a.addiu(9, 0, 1); a.branch(5, 8, 9, 'lease_free')
    a.move(4, 19); a.addiu(5, 0, 1); a.call(AURA_COMMAND)
    a.label('lease_free')
    for off in range(0, ROW, 4): a.sw(0, 22, off)
    a.label('lease_next'); a.addiu(22, 22, ROW); a.addiu(23, 23, 1); a.addiu(8, 0, NROWS); a.branch(5, 23, 8, 'lease_scan')
    # Hidden actors: only an actor that is still the same live fighter gets its flag cleared.
    a.li(22, HIDE); a.move(23, 0)
    a.label('hide_scan'); a.lw(16, 22, H['actor']); a.branch(4, 16, 0, 'hide_next')
    a.lw(8, 22, H['prior']); a.branch(5, 8, 0, 'hide_free')
    full.pointer(a, 16, 0x1600, 'hide_free')
    a.lw(8, 16, 12); a.lw(9, 22, H['obj']); a.branch(5, 8, 9, 'hide_free')
    a.lw(8, 16); a.i(11, 9, 8, 32); a.branch(4, 9, 0, 'hide_free')
    a.r(0, 8, 0, 8, 2); a.li(9, core.POINTERS); a.r(0x21, 8, 8, 9); a.lw(8, 8); a.branch(5, 8, 16, 'hide_free')
    a.move(4, 16); a.addiu(5, 0, HIDE_FLAG); a.call(CLEAR_FLAG)
    a.label('hide_free')
    for off in range(0, HROW, 4): a.sw(0, 22, off)
    a.label('hide_next'); a.addiu(22, 22, HROW); a.addiu(23, 23, 1); a.addiu(8, 0, NHIDE); a.branch(5, 23, 8, 'hide_scan')
    # Pending vanish-line requests of our object ids.
    a.lw(18, 28, GP_SHOTFX); a.branch(4, 18, 0, 'counts')
    full.pointer(a, 18, 0x60, 'counts'); a.lw(18, 18); full.pointer(a, 18, 0x20, 'counts')
    for slot in range(2):
        a.lw(8, 18, 16*slot+12); a.branch(4, 8, 0, f'req{slot}_done')
        a.lw(9, 18, 16*slot); a.li(10, LINES); a.move(11, 0)
        a.label(f'req{slot}_scan'); a.lw(12, 10); a.branch(4, 12, 9, f'req{slot}_clear')
        a.addiu(10, 10, 4); a.addiu(11, 11, 1); a.addiu(12, 0, NLINES); a.branch(5, 11, 12, f'req{slot}_scan')
        a.jump(f'req{slot}_done')
        a.label(f'req{slot}_clear'); a.sw(0, 18, 16*slot+12)
        a.label(f'req{slot}_done')
    a.label('counts'); a.li(21, STATE); a.sw(0, 21, S['leases']); a.sw(0, 21, S['hidden'])
    a.addiu(8, 0, -1)
    for i in range(NLINES): a.sw(8, 21, LINES-STATE+4*i)
    a.jump('yes')
    # Another battle's rows name objects that no longer exist: forget them without native calls.
    a.label('forget'); a.sw(0, 21, S['magic'])
    a.label('yes'); a.addiu(2, 0, 1)
    a.label('done'); tag.restore(a, result=2); a.jr()
    data = a.finish(); assert STOP_ALL+len(data) <= HOOK; return data


# ------------------------------------------------------------------------------------------ packaging

def call(a, verb, actor=None, a1=None, a2=None, a3=None):
    """Emit a call of a verb. Each argument: None (leave the register), an int register number given as ('r', n),
    or a constant (int, or float for float-bits parameters)."""
    for reg, value in ((4, actor), (5, a1), (6, a2), (7, a3)):
        if value is None: continue
        if isinstance(value, tuple) and value[0] == 'r': a.move(reg, value[1])
        elif isinstance(value, float): a.li(reg, bits(value))
        else: a.li(reg, value)
    a.call(VERBS[verb])


def pieces():
    result = [(AURA_ON, aura_on_code()), (AURA_OFF, aura_off_code()), (VANISH_OUT, vanish_out_code()),
              (VANISH_IN, vanish_in_code()), (BURST, burst_code()), (CRASH, crash_code()),
              (VOICE_SHOUT, voice_shout_code()), (STOP_ALL, stop_all_code()), (HOOK, hook_code()),
              *(((TRAIL, trail_code()),) if BODY_TRAILS is not None else ()),
              *(((BLAST, blast_code()),) if BLAST_FIRE is not None else ()),
              (DASH_ON, dash_on_code()), (DASH_OFF, dash_off_code()), (FUSED_FX, fused_fx_code()),
              (CHARGE_HOOK, charge_hook_code()), (STATE, bytes(STATE_END-STATE))]
    spans = sorted((p, p+len(b)) for p, b in result)
    assert all(end <= p for (_, end), (p, _) in zip(spans, spans[1:]))
    assert BASE <= spans[0][0] and spans[-1][1] <= END
    return result


def installation(native=None):
    """Blocks + the detour. native(address, length) -> bytes (the executable) verifies the hook site."""
    if native is not None:
        address, original, _ = hooks()[0]
        if native(address, len(original)) != original:
            raise ValueError('BtlFx_UpdateAura entry changed; the fx detour cannot be installed')
    return dict(blocks=pieces(), hooks=hooks(), verbs=dict(VERBS), state=STATE)
