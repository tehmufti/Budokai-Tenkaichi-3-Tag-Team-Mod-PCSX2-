"""Offline active ragdolls. A single pose is shared by all cameras.

Publish a complete input packet at the end of each battle update. Consume only
the immediately previous packet's reply, and only for the same actor, model,
skeleton and action. The EE never waits for an answer. No guest addresses from
the reply are dereferenced. All animation matrices are restored before frame
sync. Gameplay displacement uses the game's own impulse and action requests.
"""
import struct

from native_map import A, FLAG
from prototype import Assembler
import battle_mode_policy as policy
import fresh_team_combat as core
import team_participation as participation
import team_start_gate as start
from fusion_partner_lifecycle import pointer

# Above the 96 MiB heap, below the extended-memory probe at 0x060C9488.
CONTROL = 0x06010000
BEFORE, AFTER = CONTROL+0x1000, CONTROL+0x3000
INPUT, OUTPUT, SAVED = CONTROL+0x4000, CONTROL+0x30000, CONTROL+0x68000
END = CONTROL+0x98000
MAGIC, VERSION = 0x41524736, 6
TOKEN, FRAME, READY, REPLY = 16, 32, 36, 40
APPLIED, TIPS, RECEIVED, WRITTEN, EPOCH = 44, 48, 52, 56, 60
IN_SIZE, OUT_SIZE, HEADER, POSE = 0x4000, 0x5000, 0x140, 0x40
LIMIT = 121     # bobj+0xd6c .. bobj+0xf50
assert HEADER+LIMIT*112 <= IN_SIZE and POSE+LIMIT*128 <= OUT_SIZE
assert INPUT+10*IN_SIZE <= OUTPUT and OUTPUT+10*OUT_SIZE <= SAVED
assert SAVED+10*LIMIT*144 <= END < 0x060C9488
# The two call sites straddle both render paths, including the quad-view wrapper.
# The original delay slots (move s1,v0 and li a0,2) are left in place.
CHECK, SYNC = A(0x12BCD8)-0x2C, A(0x12BCD8)+8
SPLIT = A(0x12AB10)
SYNC_FUNC = 0x102060   # identical sync target on all four executables, checked before installing
IMPULSE = A(0x1DFDA8)-0x278
IMPULSE_PROLOGUE = bytes.fromhex('e0ffbd270000b0ff0800b1ff1800b4e71000bfff')
ONLINE, NET_MAGIC = 0x07B01000, 0x4E504631
KEY = 'active_ragdolls'


def call(address):
    return (3 << 26) | (address >> 2)


def words(*values):
    return struct.pack('<%dI' % len(values), *values)


def _copy(a, dst, doff, src, soff, n):
    for i in range(0,n,16):
        a.i(30, 8, src, soff+i)
        a.i(31, 8, dst, doff+i)


def _inc(a, offset):
    a.lw(8, 16, offset)
    a.addiu(8, 8, 1)
    a.sw(8, 16, offset)


def _actor_flag(a, flag, bit):
    field = FLAG(flag)
    a.i(36, 8, 21, 0x1085+(field>>3))
    a.i(36, 9, 21, 0x10ad+(field>>3))
    a.r(0x25, 8, 8, 9)
    a.i(12, 8, 8, 1 << (field & 7))
    a.branch(4, 8, 0, 'flag%d' % flag)
    a.i(13, 15, 15, bit)
    a.label('flag%d' % flag)


def _guard(a):
    # s0=control, s1=slot, s2=count, s3=input, s4=reply, s5=actor,
    # s6=model, s7=undo cursor. No helper runs when the option is off.
    a.li(16, CONTROL)
    a.sw(0, 16, READY)
    a.sw(0, 16, WRITTEN)
    a.lw(8, 16, TOKEN); a.branch(4, 8, 0, 'skip')
    a.lw(8, 16, 12); a.addiu(9, 0, 1); a.branch(5, 8, 9, 'skip')
    a.lw(8, 16); a.li(9, MAGIC); a.branch(5, 8, 9, 'skip')
    a.li(8, ONLINE); a.lw(8, 8); a.li(9, NET_MAGIC); a.branch(4, 8, 9, 'skip')
    core.gate(a, 'skip')
    a.move(18, 10)
    a.lw(8, 16, 4); a.lw(9, 28, -22364); a.branch(5, 8, 9, 'skip')
    a.lw(8, 16, 8); a.branch(5, 8, 18, 'skip')
    a.i(11, 8, 18, 11); a.branch(4, 8, 0, 'skip')
    a.li(8, start.CONTROL); a.lw(8, 8); a.branch(5, 8, 0, 'skip')
    a.li(8, A(0x333700)); a.lw(8, 8); a.branch(5, 8, 0, 'skip')
    a.li(8, A(0x3337C0)); a.lw(8, 8); a.addiu(9, 0, 1); a.branch(5, 8, 9, 'skip')
    a.li(8, A(0x2FEB38)); a.lw(11, 8); pointer(a, 11, 0x108, 'skip')
    a.lw(8, 11); a.addiu(9, 0, 3); a.branch(5, 8, 9, 'skip')
    a.li(8, A(0x3337B8)); a.lw(8, 8); a.i(12, 8, 8, 0xb800); a.branch(5, 8, 0, 'skip')
    import tag_team_rush as tag
    a.li(8, tag.CONTROL); a.lw(9, 8); a.li(10, tag.MAGIC); a.branch(5, 9, 10, 'no_tag')
    a.lw(8, 8, tag.C['active']); a.branch(5, 8, 0, 'skip')
    a.label('no_tag')
    a.li(8, A(0x3337B8)); a.lw(8, 8); a.i(12, 8, 8, 0x100)
    a.sw(8, 29, 0x20)
    a.li(8, participation.CONTROL)
    a.lw(9, 8, 4); a.lw(10, 16, 4); a.branch(5, 9, 10, 'skip')
    a.lw(9, 8, 8); a.branch(5, 9, 18, 'skip')
    a.lw(9, 8, 12); a.lw(10, 8, 16)
    a.r(0x27, 10, 10, 0); a.r(0x24, 9, 9, 10); a.sw(9, 29, 0x24)
    # A publish stamp always follows the payload. No stamp means no writes.
    a.sw(0, 29, 0x28); a.lw(8, 16, FRAME); a.lw(9, 16, REPLY)
    a.branch(4, 8, 0, 'no_response'); a.branch(5, 8, 9, 'no_response')
    a.sw(9, 29, 0x28); _inc(a, RECEIVED)
    a.label('no_response')


def _snapshot(a):
    a.sw(0, 19)
    a.addiu(8, 0, 1); a.r(4, 8, 17, 8)
    a.lw(9, 29, 0x24); a.r(0x24, 8, 8, 9); a.branch(4, 8, 0, 'next')
    a.r(0, 11, 0, 17, 2)
    a.li(8, core.POINTERS); a.r(0x21, 8, 8, 11); a.lw(21, 8)
    pointer(a, 21, 0x1600, 'next')
    a.i(12, 8, 21, 15); a.branch(5, 8, 0, 'next')
    a.lw(8, 21); a.branch(5, 8, 17, 'next')
    a.li(8, core.TABLE); a.r(0x21, 8, 8, 11); a.lw(8, 8); a.sw(8, 19, 32)
    a.lw(11, 21, 12); a.i(11, 8, 11, 12); a.branch(4, 8, 0, 'next')
    a.sw(11, 19, 16); a.r(0, 12, 0, 11, 2)
    a.li(8, core.MATRIX_ROWS); a.r(0x21, 8, 8, 12); a.lw(8, 8); a.sw(8, 19, 36)
    a.li(8, core.MODELS); a.r(0x21, 8, 8, 12); a.lw(22, 8)
    pointer(a, 22, 0x1670, 'next')
    a.i(12, 8, 22, 15); a.branch(5, 8, 0, 'next')
    a.lw(8, 22, 16); a.branch(5, 8, 11, 'next')
    a.lw(8, 22, 4); a.addiu(9, 0, 1); a.branch(5, 8, 9, 'next')
    a.lw(8, 22, 0x44); a.sw(8, 19, 8); a.sw(22, 19, 4)
    a.lw(8, 21, 0x994); a.i(11, 9, 8, 5); a.branch(4, 9, 0, 'next')
    a.r(0, 9, 0, 8, 7); a.r(0, 10, 0, 8, 5); a.r(0x21, 9, 9, 10)
    a.r(0, 10, 0, 8, 2); a.r(0x21, 9, 9, 10); a.r(0x21, 9, 9, 21)
    a.lw(8, 9, 0x9e4); a.branch(6, 8, 0, 'next'); a.sw(8, 19, 20)
    a.lw(8, 9, 0x9e8); a.sw(8, 19, 24)
    a.move(15, 0)
    for field,bit in ((0xf,1),(0x14,2),(0xbe,32),(7,64)):
        _actor_flag(a, field, bit)
    a.i(12, 8, 15, 64); a.branch(5, 8, 0, 'next')
    a.lw(8, 21, 0x954); a.addiu(9, 0, -1); a.branch(4, 8, 9, 'queue_empty')
    a.i(13, 15, 15, 4)
    a.label('queue_empty')
    a.lw(8, 21, 0x73c); a.i(12, 8, 8, 12); a.r(0, 8, 0, 8, 1)
    a.r(0x25, 15, 15, 8); a.sw(15, 19, 28)
    for dest,off in ((12,0x948),(40,0x94c),(44,0xfb0),(48,0x1320),(52,0xfbc),
                     (56,0xf40),(60,0xfcc),(64,0xfd8),(68,0xfdc)):
        a.lw(8, 21, off); a.sw(8, 19, dest)
    a.i(37, 8, 22, 0xb48); a.sw(8, 19, 72)
    a.lw(8, 22, 0xc78); a.sw(8, 19, 76)
    a.lw(8, 22, 0xa20); a.sw(8, 19, 80)
    a.i(12, 8, 17, 1)
    a.li(9, policy.CONTROL); a.lw(10, 9); a.li(11, policy.MAGIC)
    a.branch(5, 10, 11, 'team_done')
    a.lw(10, 9, 4); a.lw(11, 16, 4); a.branch(5, 10, 11, 'team_done')
    a.lw(10, 9, 12); a.addiu(11, 0, policy.FFA); a.branch(5, 10, 11, 'team_done')
    a.move(8, 17)
    a.li(9, policy.SQUAD); a.lw(10, 9); a.li(11, policy.SQUAD_MAGIC)
    a.branch(5, 10, 11, 'team_done'); a.lw(10, 9, 4); a.lw(11, 16, 4)
    a.branch(5, 10, 11, 'team_done'); a.r(0x21, 9, 9, 17)
    a.i(36, 8, 9, policy.SQUAD_FIELDS['team_of'])
    a.label('team_done'); a.sw(8, 19, 84)
    for dest,src,length in ((96,0x10,16),(112,0x80,16),(128,0xc0,32),(256,0xdd0,16)):
        _copy(a, 19, dest, 21, src, length)
    for dest,src,length in ((160,0x960,16),(176,0x950,16),(192,0x9a0,64)):
        _copy(a, 19, dest, 22, src, length)
    # Walk actual mesh records. Mesh ids are sparse and some costumes use an
    # id more than once. Preserve the pop count to reconstruct the hierarchy.
    a.lw(11, 19, 8); a.addiu(12, 19, HEADER); a.move(13, 0)
    a.label('bone')
    pointer(a, 11, 0x40, 'next')
    a.i(12, 8, 11, 15); a.branch(5, 8, 0, 'next')
    a.i(37, 14, 11, 10); a.i(11, 8, 14, LIMIT); a.branch(4, 8, 0, 'next')
    a.sw(14, 12, 0); a.i(37, 8, 11, 4); a.sw(8, 12, 4)
    a.r(0, 8, 0, 14, 2); a.r(0x21, 8, 8, 22); a.lw(15, 8, 0xd6c)
    pointer(a, 15, 0x90, 'next')
    a.i(12, 8, 15, 15); a.branch(5, 8, 0, 'next')
    a.lw(8, 15, 8); a.branch(5, 8, 14, 'next')
    a.sw(15, 12, 8)
    _copy(a, 12, 16, 11, 16, 16); _copy(a, 12, 32, 11, 48, 16)
    _copy(a, 12, 48, 15, 16, 64)
    a.addiu(13, 13, 1); a.i(37, 8, 11, 6); a.branch(5, 8, 0, 'end_bones')
    a.i(11, 8, 13, LIMIT); a.branch(4, 8, 0, 'next')
    a.lw(8, 11); a.i(11, 9, 8, 64); a.branch(5, 9, 0, 'next')
    a.r(0x21, 11, 11, 8); a.addiu(12, 12, 112); a.jump('bone')
    a.label('end_bones'); a.sw(13, 19, 88); a.sw(21, 19)


def _apply(a):
    a.lw(8, 29, 0x28); a.branch(4, 8, 0, 'next')
    # Guest values captured on this tick must match the identities echoed by
    # the host. Never apply an old handoff to a just-reloaded fighter.
    for cur,old in ((0,0),(4,4),(8,8),(12,12),(88,16),(72,20)):
        a.lw(8, 19, cur); a.lw(9, 20, old); a.branch(5, 8, 9, 'next')
    a.lw(8, 19, 40); a.lw(9, 20, 24); a.branch(5, 8, 9, 'next')
    # Check for relocation in addition to matching the skeleton. Warp hits,
    # fusion or scripted cinematics can move someone a full stage in one tick.
    for k in range(3):
        a.i(49, k, 21, 0x10+4*k); a.i(49, 3, 20, 32+4*k)
        a.emit(0x46000001 | (3<<16) | (k<<11) | (k<<6))  # sub.s fk,fk,f3
        a.emit(0x44080000 | (k<<11))  # mfc1 t0,fk
        a.r(0, 8, 0, 8, 1); a.li(9, 0x84400000)  # abs(delta) < 40
        a.r(0x2b, 8, 8, 9); a.branch(4, 8, 0, 'next')
    a.addiu(11, 19, HEADER); a.addiu(12, 20, POSE)
    a.lw(13, 19, 88)
    a.label('pose')
    # Source is exclusively the checked, current native node table. The output
    # contains just matrices, ordered the same as the model's own traversal.
    a.lw(14, 11, 8)
    a.sw(14, 23); _copy(a, 23, 16, 14, 16, 128)
    _copy(a, 14, 16, 12, 0, 128)
    for base in (0x40,0x80):
        for k in range(3):
            a.i(49, 3, 14, base+k*4)
            a.emit(0x46000000 | (k<<16) | (3<<11) | (3<<6))  # add.s f3,f3,fk
            a.i(57, 3, 14, base+k*4)
    a.addiu(23, 23, 144); a.addiu(11, 11, 112); a.addiu(12, 12, 128)
    a.addiu(13, 13, -1); a.branch(5, 13, 0, 'pose')
    _inc(a, APPLIED)
    # Never replace a pending action, affect an unsupported fighter, or
    # impart velocity while paused or in hit-stop.
    a.lw(8, 29, 0x20); a.branch(5, 8, 0, 'next')
    a.lw(8, 19, 48); a.branch(5, 8, 0, 'next')
    a.lw(8, 19, 28); a.i(12, 8, 8, 7); a.addiu(9, 0, 1); a.branch(5, 8, 9, 'next')
    a.lw(8, 21, 0x94c); a.addiu(9, 0, -1); a.branch(4, 8, 9, 'free')
    a.addiu(9, 0, 11); a.branch(5, 8, 9, 'next')
    a.label('free')
    a.lw(8, 20, 28); a.i(12, 8, 8, 1); a.branch(4, 8, 0, 'no_tip')
    a.lw(8, 21, 0x948)
    for act in (0xc0,0xc1,0xcb,0xcc,0xea,11,0x43):
        a.addiu(9, 0, act); a.branch(4, 8, 9, 'tip')
    a.jump('next')
    a.label('tip')
    a.move(4, 21); a.addiu(5, 0, 0xdb); a.call(A(0x1e0290))
    _inc(a, TIPS); a.jump('next')
    a.label('no_tip')
    a.lw(8, 20, 28); a.i(12, 8, 8, 2); a.branch(4, 8, 0, 'sound')
    a.lw(8, 21, 0x948)
    for act in (0xd8,0xdb,0xdc,0xdd,0xde,11,0x43):
        a.addiu(9, 0, act); a.branch(4, 8, 9, 'carry')
    a.jump('sound')
    a.label('carry')
    # Reject an invalid or extreme carry, including NaN. The native routine
    # keeps any stronger incoming knockback instead of summing velocities.
    for k in (0,2):
        a.lw(8, 20, 48+4*k); a.r(0, 8, 0, 8, 1); a.li(9, 0x82000000)
        a.r(0x2b, 8, 8, 9); a.branch(4, 8, 0, 'sound')
    a.lw(8, 20, 52); a.branch(5, 8, 0, 'sound')
    a.move(4, 21); a.addiu(5, 20, 48); a.call(IMPULSE)
    a.label('sound')
    import tag_rush_audio_queue as audio
    import tag_fx_verbs as fx
    a.lw(8, 20, 28); a.i(12, 8, 8, 4); a.branch(4, 8, 0, 'next')
    a.li(8, audio.STATE); a.lw(8, 8); a.li(9, audio.MAGIC); a.branch(5, 8, 9, 'next')
    _copy(a, 29, 0x30, 21, 0x10, 16)
    fx.sound(a, 0x30, fx.CRASH_SOUND)


def before():
    a=Assembler(BEFORE)
    a.addiu(29, 29, -0xd0)
    for j,reg in enumerate((*range(16,24),31)):
        a.i(31, reg, 29, 0x40+j*16)
    _guard(a)
    a.move(17, 0); a.li(19, INPUT); a.li(20, OUTPUT); a.li(23, SAVED)
    a.label('actor')
    _snapshot(a)
    _apply(a)
    a.label('next')
    a.addiu(17, 17, 1); a.addiu(19, 19, IN_SIZE); a.addiu(20, 20, OUT_SIZE)
    a.branch(5, 17, 18, 'actor')
    a.sw(23, 16, WRITTEN)
    # Polling the sequence counter is independent of vblank and fast-forward.
    # Leave a paused frame on the same output without advancing the simulation.
    a.lw(8, 29, 0x20); a.branch(5, 8, 0, 'exit')
    _inc(a, FRAME)
    a.sw(8, 16, READY); a.jump('exit')
    a.label('skip')
    a.lw(8, 16, FRAME); a.branch(4, 8, 0, 'exit')
    a.sw(0, 16, REPLY); a.sw(0, 16, FRAME); _inc(a, EPOCH)
    a.label('exit')
    for j,reg in enumerate((*range(16,24),31)):
        a.i(30, reg, 29, 0x40+j*16)
    a.addiu(29, 29, 0xd0); a.jump(SPLIT)
    code=a.finish()
    assert len(code)<=AFTER-BEFORE
    return code


def after():
    a=Assembler(AFTER)
    a.li(10, CONTROL); a.lw(11, 10, WRITTEN); a.sw(0, 10, WRITTEN)
    a.li(12, SAVED); a.li(8, SAVED+10*LIMIT*144); a.r(0x2b, 8, 8, 11)
    a.branch(5, 8, 0, 'done')
    a.label('undo')
    a.r(0x2b, 8, 12, 11); a.branch(4, 8, 0, 'done')
    a.addiu(11, 11, -144); a.lw(13, 11)
    pointer(a, 13, 0x90, 'undo')
    a.i(12, 8, 13, 15); a.branch(5, 8, 0, 'undo')
    _copy(a, 13, 16, 11, 16, 128)
    a.jump('undo')
    a.label('done'); a.jump(SYNC_FUNC)
    code=a.finish()
    assert len(code)<=INPUT-AFTER
    return code


def build_memory(ram, settings=None, source='<prepared>'):
    if not (settings or {}).get(KEY) or len(ram)!=0x8000000:
        return dict(blocks=[])
    u=lambda p:struct.unpack_from('<I',ram,p)[0]
    if u(ONLINE)==NET_MAGIC:
        return dict(blocks=[],skipped='Offline physics')
    return _build(ram,source)


@policy.matching_install
def _build(ram, source):
    u=lambda p:struct.unpack_from('<I',ram,p)[0]
    manager,count=u(core.ACTORS),u(core.MODE+4)
    if count not in policy.ACTOR_COUNTS or count>10 or ram[core.MODE:core.MODE+16]!=words(1,count,manager,count):
        return dict(blocks=[],skipped='No supported active team')
    code=[(BEFORE,before()),(AFTER,after()),(CHECK,words(call(BEFORE))),(SYNC,words(call(AFTER)))]
    header=words(MAGIC,manager,count,1)
    if ram[CONTROL:CONTROL+16]==header and all(ram[p:p+len(b)]==b for p,b in code):
        return dict(blocks=[],status='Active ragdolls installed')
    if (any(ram[CONTROL:END]) or ram[CHECK:CHECK+8]!=words(call(SPLIT),0x40882d)
        or ram[SYNC:SYNC+8]!=words(call(SYNC_FUNC),0x24040002)
        or ram[IMPULSE:IMPULSE+20]!=IMPULSE_PROLOGUE):
        return dict(blocks=[],skipped='Unknown render or movement layout')
    return dict(source=str(source),control=CONTROL,status='Active ragdolls',
                blocks=[dict(address=p,expected_hex=bytes(ram[p:p+len(b)]).hex(),data_hex=b.hex())
                        for p,b in [(CONTROL,header),*code]])



class Physics:
    """Same x64 solver as native. Lazy loading leaves default installs untouched."""
    def __init__(self, count, root=None):
        import ctypes as c
        import os
        from pathlib import Path
        self.n=count
        if not 2<=count<=10:
            raise ValueError('Invalid active ragdoll roster')
        root=Path(root) if root else Path(__file__).resolve().parents[1]/'physics'
        win=os.name=='nt'
        path=root/('windows' if win else 'linux')
        self.backend=c.CDLL(str(path/('mujoco.dll' if win else 'libmujoco.so.3.3.7')))
        self.lib=c.CDLL(str(path/('ImpactPhysics.dll' if win else 'libImpactPhysics.so')))
        self.solve=self.lib.ActiveRagdollEE
        self.solve.restype=c.c_int
        self.solve.argtypes=(c.c_uint,c.c_int,c.c_int,c.c_char_p,c.c_uint,c.c_void_p,c.c_uint,c.c_void_p)
        self.output=c.create_string_buffer(OUT_SIZE*count)
        self.metrics=(c.c_uint32*count)()

    def run(self, frame, packet):
        if len(packet)!=self.n*IN_SIZE:
            raise ValueError('Incomplete physics pose packet')
        mask=self.solve(VERSION,self.n,frame,bytes(packet),len(packet),self.output,len(self.output),self.metrics)
        if mask<0:
            raise RuntimeError('Physics library failed or belongs to another version')
        return mask


class Worker:
    """PINE authenticates the same owned EE mapping used for controller input.

    Only the fixed reply range and commit stamp are writable from this thread.
    The game publishes the input stamp last and clears it before resampling.
    """
    def __init__(self,box,header,engine):
        import threading
        self.box,self.header,self.engine=box,header,engine
        self.last=None
        self.ticks=0
        self.error=None
        self.stop=threading.Event()
        self.thread=threading.Thread(target=self._run,name='TTM offline physics',daemon=True)

    def _header(self):
        from controller_mailbox import MappingLost
        header=self.box.process.read(self.box.base+CONTROL,64)
        if header[:16]!=self.header or header[TOKEN:FRAME]!=self.box.token:
            raise MappingLost('Ragdoll match changed')
        return struct.unpack_from('<I',header,EPOCH)[0],struct.unpack_from('<I',header,READY)[0]

    def poll(self):
        epoch,stamp=self._header()
        if not stamp or (epoch,stamp)==self.last:
            return False
        packet=self.box.process.read(self.box.base+INPUT,IN_SIZE*self.engine.n)
        if self._header()!=(epoch,stamp) or self.stop.is_set():
            return False
        # Rematches, rewound saves and long fast-forward gaps start fresh.
        if self.last is None or epoch!=self.last[0] or not 1<=stamp-self.last[1]<=3:
            self.ticks=0
        self.last=(epoch,stamp)
        self.ticks+=1
        mask=self.engine.run(self.ticks,packet)
        if self.stop.is_set() or self._header()!=self.last:
            return True
        if mask:
            # Empty rows must be cleared too. Otherwise a prior actor's pose
            # can be consumed on the next hit to a different actor.
            self.box.write(OUTPUT,self.engine.output.raw)
            if self._header()!=self.last or self.stop.is_set():
                return True
            self.box.write(CONTROL+REPLY,words(stamp))
        return True

    def _run(self):
        try:
            while not self.stop.is_set():
                if not self.poll():
                    self.stop.wait(.002)
        except Exception as exc:
            self.error=exc
            self.stop.set()

    def close(self):
        self.stop.set()
        if self.thread.is_alive():
            self.thread.join()
        try:
            self.box.write(CONTROL+REPLY,words(0))
            self.box.write(CONTROL+TOKEN,bytes(16))
        except (OSError,RuntimeError,ValueError):
            pass  # detached or a different match is already running


def attach(p, pid, manager, count):
    import controller_mailbox as mailbox
    header=words(MAGIC,manager,count,1)
    if bytes(p.read(CONTROL,16))!=header:
        return None
    if p.read_u32(ONLINE)==NET_MAGIC:
        return None

    class Box(mailbox.Mailbox):
        TOKEN_ADDRESS=CONTROL+TOKEN
        WRITES={CONTROL+REPLY:4,OUTPUT:OUT_SIZE*count,CONTROL+TOKEN:16}

        @classmethod
        def identity(cls, reader):
            return {CONTROL:header,core.MODE:words(1,count,manager,count),
                    core.ACTORS:words(manager),CHECK:words(call(BEFORE)),SYNC:words(call(AFTER))}

    engine=Physics(count)
    box=Box.attach(p,pid)
    worker=Worker(box,header,engine)
    worker.thread.start()
    return worker


class Service:
    """Lifetime is owned by the launcher. Physics failure cannot stop a battle."""
    def __init__(self,pid,log):
        self.pid,self.log=pid,log
        self.capture=self.worker=None
        self.recheck=None

    def close(self):
        if self.worker is not None:
            self.worker.close()
        self.capture=self.worker=None
        self.recheck=None

    def update(self,p,capture,rewound=False):
        import controller_mailbox as mailbox
        if not self.pid:
            return
        if self.worker is not None and self.worker.error:
            error=self.worker.error
            self.close()
            if not isinstance(error,mailbox.MappingLost):
                self.log(f'Active ragdolls stopped. Using standard reactions. {error}')
                self.capture=capture
        import time
        retry=self.capture==capture and not rewound
        if retry and (self.recheck is None or time.monotonic()<self.recheck):
            return
        self.close()
        try:
            self.worker=attach(p,self.pid,capture[0],capture[1])
            # A restored state may publish its low-memory start gate just
            # before the high-memory physics packet. Check once more, then
            # stay dormant for a match prepared with the option disabled.
            if self.worker is None and not retry:
                self.recheck=time.monotonic()+.5
        except (mailbox.AttachPending,mailbox.MappingLost):
            return
        except (OSError,ValueError,RuntimeError,AttributeError,KeyError,ImportError) as exc:
            self.log(f'Active ragdolls unavailable. Using standard reactions. {exc}')
        if self.worker is not None:
            self.log('Active ragdolls enabled for this offline match.')
        self.capture=capture
