"""A created extra whose model has no face element (no eyes or mouth) is accepted.

BT4 Hirudegarn's second costume: native model init (24DB28) leaves the face pointer (+5732) null, exactly as for a
leader in that costume, and fighter creation stopped the setup with guest status 173 (TTM-MATCH-08 "A selected
fighter could not be created"). The emitted creation code runs here in the offline interpreter on a small
synthetic world; native calls are callbacks.
"""
import struct
import unittest

import selected_team_prepare as prepare
from native_map import A
from test_ai_shadow import GP
from test_team_prototype import CreationCpu

MANAGER, POOL, SOURCE_MODEL, SOURCE_ACTOR = 0x00900000, 0x00A00000, 0x00B00000, 0x00B10000
NATIVE_ROW, RESOURCE, COLLISION, AUX = 0x00B20000, 0x00B30000, 0x00B40000, 0x00B50000
PREVIOUS, CHARACTER, MODEL_ID = 0x00C00000, 195, 2
MODEL = 0x00D00000


def row():
    native = bytearray(164); struct.pack_into('<I', native, 0, CHARACTER)
    return dict(draw_nodes=60, collision=COLLISION, collision_size=16 + 464, resource=RESOURCE, character=CHARACTER,
                source_actor=SOURCE_ACTOR, physical_id=2, side=0, slot=0, x_offset=90.0, source_model=SOURCE_MODEL,
                source_resource=RESOURCE, source_character=CHARACTER, native_row_address=NATIVE_ROW,
                native_row_hex=bytes(native).hex(), resource_flags=1, resource_handle=2, file_ids=[11, 12, 13])


class FacelessCreationTests(unittest.TestCase):
    def run_creation(self, face):
        """face: 'own' (the private face node), 'none' (no face element) or 'foreign' (another node)."""
        r = row(); actors = [MANAGER + 0x1000, MANAGER + 0x1000 + 0x1600]
        code = prepare.create_code(PREVIOUS, [r], actors, MANAGER, POOL, [0, 1])
        ram = bytearray(0x8000000)
        w = lambda p, v: struct.pack_into('<I', ram, p, v & 0xFFFFFFFF)
        w(GP - 22364, MANAGER); w(GP - 22060, POOL); w(MANAGER + 4, actors[0])
        w(MANAGER + 8, AUX); w(MANAGER + 12, AUX + 0x100)
        for index, actor in enumerate(actors):
            w(actor, index); w(actor + 12, index); w(actor + 0x948, 11)
        w(SOURCE_MODEL + 20, RESOURCE); w(SOURCE_MODEL + 12, CHARACTER)
        ram[NATIVE_ROW:NATIVE_ROW + 164] = bytes.fromhex(r['native_row_hex'])
        w(RESOURCE + 48, 1); w(RESOURCE + 52, 2)
        for index, file_id in enumerate(r['file_ids']):
            w(RESOURCE + index * 16, 0x00B60000 + index * 0x1000); w(RESOURCE + index * 16 + 8, file_id)
        w(COLLISION + 16 + 464 - 464, 1)                     # one terminal collision block
        w(POOL + 397320, 400); w(POOL + 69128, 8)
        manifest = dict(blocks=[dict(address=prepare.CODE, data_hex=code.hex())])
        c = CreationCpu(manifest, ram)
        c.r[28] = GP
        c.callbacks[PREVIOUS] = lambda q: None
        cursor = [0x02000000]

        def allocate(q):
            size, align = q.r[4], q.r[5]
            cursor[0] = (cursor[0] + align - 1) & -align
            q.r[2] = cursor[0]; cursor[0] += size + 64
        c.callbacks[A(0x2554D8)] = allocate
        c.callbacks[A(0x2A9ACC)] = lambda q: q.write(q.r[4], bytes(q.r[6]))
        c.callbacks[A(0x113660)] = lambda q: q.r.__setitem__(2, prepare.PACKET_BYTES >> 2)
        c.callbacks[A(0x255CF0)] = lambda q: None

        def create(q):
            descriptor = q.u(prepare.HEADER + 20); allocation = q.u(descriptor + 4)
            for field, value in ((4, 1), (12, CHARACTER), (16, MODEL_ID), (20, RESOURCE), (5728, allocation)):
                q.w(MODEL + field, value)
            q.r[2] = MODEL_ID
        c.callbacks[A(0x249AB8)] = create
        c.callbacks[A(0x2499B0)] = lambda q: q.r.__setitem__(2, MODEL)

        def init(q):
            descriptor = prepare.DESCS[0]
            q.w(MODEL + 5736, q.u(descriptor + 48))
            q.w(MODEL + 5732, {'own': q.u(descriptor + 52), 'none': 0, 'foreign': 0x00E00000}[face])
        c.callbacks[A(0x24DB28)] = init
        for function in (prepare.REFRESH, A(0x1C3E60), A(0x1D7198), A(0x24C958), A(0x24CC88), A(0x24E3F8)):
            c.callbacks[function] = lambda q: None
        c.run(prepare.CODE)
        return c

    def test_model_without_a_face_element_is_created(self):
        c = self.run_creation('none')
        self.assertEqual(c.u(prepare.HEADER), 20)
        self.assertEqual(c.u(prepare.HEADER + 8), 1)
        self.assertEqual(c.u(MODEL + 5732), 0)
        self.assertEqual(c.u(prepare.DESCS[0] + 12), MODEL)

    def test_model_with_its_own_face_element_is_created_as_before(self):
        c = self.run_creation('own')
        self.assertEqual(c.u(prepare.HEADER), 20)

    def test_face_element_that_is_not_the_private_node_still_stops_creation(self):
        c = self.run_creation('foreign')
        self.assertEqual(c.u(prepare.HEADER), 173)


if __name__ == '__main__':
    unittest.main()
