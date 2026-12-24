# SPDX-License-Identifier: GPL-3.0-or-later
"""core/exchange.py against the byte layouts of ENGINE_CONTRACT sections 3 to 5."""
import math
import os
import struct
import tempfile
import unittest

import numpy as np

import assets

exchange = assets.core_module('exchange')

# The test vector of contract section 4, written out by hand.
TRIANGLE = bytes.fromhex(
    '52504D46 01000000 00000000 40000000'
    '0300000000000000 0100000000000000 0300000000000000' + '00' * 24 +
    '000000000000000000000000' '0000803F0000000000000000' '000000000000803F00000000'
    '0000000003000000' '000000000100000002000000')
# One open FLOW stroke of two points: id 7, radius 5 quad edges, strength 1.
STROKE = bytes.fromhex(
    '52504746 01000000 00000000 20000000 01000000 02000000 30000000 00000000'
    '07000000 00000000 02000000 0000803F 0000A040 0000803F 00000000 02000000' + '00' * 16 +
    '000000000000000000000000' '0000803F0000004000004040'
    '00000000000000000000803F' '00000000000000000000803F')


def patched(data: bytes, offset: int, form: str, *values) -> bytes:
    out = bytearray(data)
    struct.pack_into('<' + form, out, offset, *values)
    return bytes(out)


def stroke(kind='FLOW', n=3, **changes):
    values = dict(id=1, kind=kind, closed=False, mirrored=False, strength=1.0, radius=5.0, radius_in_edges=True,
                  size_multiplier=1.0, points=np.arange(3 * n, dtype=np.float32).reshape(-1, 3),
                  normals=np.tile(np.float32((0, 0, 1)), (n, 1)))
    return exchange.Stroke(**{**values, **changes})


class FileTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix='rptest \u00e9 ')
        self.addCleanup(folder.cleanup)
        self.folder = folder.name

    def path(self, data: bytes | None = None) -> str:
        path = os.path.join(self.folder, 'file.bin')
        if data is not None:
            with open(path, 'wb') as fh:
                fh.write(data)
        return path

    def content(self) -> bytes:
        with open(self.path(), 'rb') as fh:
            return fh.read()

    def assert_rejected(self, read, code, data, why):
        with self.subTest(why), self.assertRaises(exchange.ExchangeError) as caught:
            read(self.path(data))
        if hasattr(caught, 'exception'):
            self.assertEqual(caught.exception.code, code)
            self.assertIsInstance(caught.exception, ValueError)
            self.assertTrue(str(caught.exception))


class MeshFile(FileTest):
    def test_contract_vector(self):
        self.assertEqual(len(TRIANGLE), 120)
        exchange.write_mesh(self.path(), [(0, 0, 0), (1, 0, 0), (0, 1, 0)], [0, 1, 2], [0, 3])
        self.assertEqual(self.content(), TRIANGLE)
        co, corners, offsets = exchange.read_mesh(self.path(TRIANGLE))
        np.testing.assert_array_equal(co, np.float32([(0, 0, 0), (1, 0, 0), (0, 1, 0)]))
        np.testing.assert_array_equal(corners, [0, 1, 2])
        np.testing.assert_array_equal(offsets, [0, 3])
        self.assertEqual((co.dtype, corners.dtype, offsets.dtype), (np.float32, np.int32, np.int32))

    def test_round_trip_is_exact(self):
        rng = np.random.default_rng(1)
        co = (rng.normal(size=(50, 3)) * 1e3).astype(np.float32)
        sizes = rng.integers(3, 5, 40)
        offsets = np.concatenate([[0], np.cumsum(sizes)])
        corners = rng.integers(0, 50, offsets[-1])
        exchange.write_mesh(self.path(), co, corners, offsets)
        self.assertEqual(os.path.getsize(self.path()), 64 + 12 * 50 + 4 * 41 + 4 * len(corners))
        for got, wanted in zip(exchange.read_mesh(self.path()), (co, corners, offsets)):
            np.testing.assert_array_equal(got, wanted)
        self.assertEqual(os.listdir(self.folder), ['file.bin'], 'a .part file was left')

    def test_accepts_arrays_of_other_types_and_order(self):
        co = np.asfortranarray(np.array([(0, 0, 0), (1, 0, 0), (0, 1, 0)], np.float64))
        exchange.write_mesh(self.path(), co, np.array([[0, 1, 2]], np.int64), range(0, 4, 3))
        self.assertEqual(self.content(), TRIANGLE)

    def test_empty_mesh(self):
        exchange.write_mesh(self.path(), np.empty((0, 3)), np.empty(0, int), [0])
        co, corners, offsets = exchange.read_mesh(self.path())
        self.assertEqual((co.shape, corners.shape, offsets.tolist()), ((0, 3), (0,), [0]))

    def test_replaces_an_existing_file(self):
        self.path(b'old' * 100)
        exchange.write_mesh(self.path(), [(0, 0, 0), (1, 0, 0), (0, 1, 0)], [0, 1, 2], [0, 3])
        self.assertEqual(self.content(), TRIANGLE)

    def test_reader_skips_to_header_size_and_ignores_the_rest(self):
        longer = patched(TRIANGLE, 12, 'I', 80)
        data = longer[:64] + b'\xff' * 16 + longer[64:] + b'more arrays of a later version'
        co, corners, offsets = exchange.read_mesh(self.path(data))
        self.assertEqual((co[1].tolist(), corners.tolist(), offsets.tolist()), ([1, 0, 0], [0, 1, 2], [0, 3]))

    def test_unknown_flags_are_accepted(self):
        exchange.read_mesh(self.path(patched(TRIANGLE, 8, 'I', 0xFFFFFFFF)))

    def test_rejects(self):
        for why, data in {
                'empty file': b'', 'wrong magic': b'RPGF' + TRIANGLE[4:], 'short header': TRIANGLE[:40],
                'version 0': patched(TRIANGLE, 4, 'I', 0), 'version 2': patched(TRIANGLE, 4, 'I', 2),
                'header_size 60': patched(TRIANGLE, 12, 'I', 60), 'one byte short': TRIANGLE[:-1],
                'header_size too large for the file': patched(TRIANGLE, 12, 'I', 68),
                'nv 2^31': patched(TRIANGLE, 16, 'Q', 2 ** 31), 'nf 2^31': patched(TRIANGLE, 24, 'Q', 2 ** 31),
                'nc 2^31': patched(TRIANGLE, 32, 'Q', 2 ** 31), 'nv 2^64 - 1': patched(TRIANGLE, 16, 'Q', 2 ** 64 - 1),
                'offsets start at 1': patched(TRIANGLE, 100, 'I', 1),
                'offsets end early': patched(TRIANGLE, 104, 'I', 2),
                'offsets end late': patched(TRIANGLE, 104, 'I', 4)}.items():
            self.assert_rejected(exchange.read_mesh, 'bad_mesh', data, why)

    def test_rejects_decreasing_offsets(self):
        exchange.write_mesh(self.path(), np.zeros((3, 3)), [0, 1, 2] * 2, [0, 3, 6])
        self.assert_rejected(exchange.read_mesh, 'bad_mesh', patched(self.content(), 104, 'I', 7), 'decreasing')

    def test_missing_file_is_an_os_error(self):
        with self.assertRaises(OSError):
            exchange.read_mesh(os.path.join(self.folder, 'nothing'))


class GuidesFile(FileTest):
    def test_two_point_stroke_bytes(self):
        self.assertEqual(len(STROKE), 128)
        s = stroke(id=7, points=np.float32([(0, 0, 0), (1, 2, 3)]), normals=np.float32([(0, 0, 1)] * 2))
        self.assertEqual(exchange.write_guides(self.path(), [s]), 1)
        self.assertEqual(self.content(), STROKE)

    def test_round_trip(self):
        rng = np.random.default_rng(2)

        def random(n):
            normals = rng.normal(size=(n, 3))
            return dict(points=rng.normal(size=(n, 3)).astype(np.float32),
                        normals=(normals / np.linalg.norm(normals, axis=1, keepdims=True)).astype(np.float32))
        strokes = [stroke('FLOW', strength=.25, **random(2)),
                   stroke('LOOP', id=2, closed=True, mirrored=True, **random(24)),
                   stroke('DENSITY', id=2 ** 31, radius=.125, radius_in_edges=False, size_multiplier=.5, **random(7))]
        self.assertEqual(exchange.write_guides(self.path(), strokes), 3)
        self.assertEqual(os.path.getsize(self.path()), 32 + 48 * 3 + 24 * 33)
        for got, wanted in zip(exchange.read_guides(self.path()), strokes, strict=True):
            for name in ('id', 'kind', 'closed', 'mirrored', 'strength', 'radius', 'radius_in_edges',
                         'size_multiplier'):
                self.assertEqual(getattr(got, name), getattr(wanted, name), name)
            np.testing.assert_array_equal(got.points, wanted.points)
            np.testing.assert_array_equal(got.normals, wanted.normals)
            self.assertEqual((got.points.dtype, got.normals.dtype), (np.float32, np.float32))

    def test_flag_bits_and_type_codes(self):
        for kind, code in (('FLOW', 0), ('LOOP', 1), ('DENSITY', 2)):
            for bit, name in ((1, 'closed'), (2, 'radius_in_edges'), (4, 'mirrored')):
                s = stroke(kind, 4, radius_in_edges=False)
                setattr(s, name, True)
                exchange.write_guides(self.path(), [s])
                self.assertEqual(struct.unpack_from('<II', self.content(), 36), (code, bit), (kind, name))

    def test_seams_are_not_written(self):
        strokes = [stroke('SEAM', radius=0.0), stroke('LOOP', id=5), stroke('SEAM', radius=0.0)]
        self.assertEqual(exchange.write_guides(self.path(), strokes), 1)
        self.assertEqual([s.id for s in exchange.read_guides(self.path())], [5])
        self.assertEqual(exchange.write_guides(self.path(), strokes[:1]), 0)
        self.assertEqual(exchange.read_guides(self.path()), [])
        self.assertEqual(os.path.getsize(self.path()), 32)

    def test_every_asset_stroke_survives(self):
        for name in ('sphere', 'capsule', 'blob', 'cube', 'bowl', 'eye_in_head', 'two_spheres', 'thin_plate', 'sculpt'):
            strokes = getattr(assets, name + '_strokes')(radius_in_edges=5)
            wanted = [s for s in strokes if s.kind != 'SEAM']
            self.assertEqual(exchange.write_guides(self.path(), strokes), len(wanted), name)
            for got, s in zip(exchange.read_guides(self.path()), wanted, strict=True):
                np.testing.assert_array_equal(got.points, s.points)

    def test_accepted_oddities(self):
        def read(data):
            return exchange.read_guides(self.path(data))[0]
        self.assertEqual(read(patched(STROKE, 44, 'f', 7.0)).strength, 1.0)
        self.assertEqual(read(patched(STROKE, 44, 'f', -7.0)).strength, 0.0)
        self.assertEqual(read(patched(STROKE, 52, 'f', 9.0)).size_multiplier, 2.0)
        self.assertEqual(read(patched(STROKE, 52, 'f', 0.01)).size_multiplier, 0.25)
        self.assertTrue(read(patched(STROKE, 40, 'I', 0xFFFFFFFA)).radius_in_edges)        # unknown flag bits
        read(patched(STROKE, 64, '4I', 1, 2, 3, 4))                                        # reserved fields
        read(STROKE + b'more')
        read(patched(STROKE, 36, 'I', 3))                                                  # a reserved SEAM record
        wide = patched(patched(STROKE, 12, 'I', 40), 24, 'I', 52)
        s = read(wide[:32] + b'\xff' * 8 + wide[32:80] + b'\xff' * 4 + wide[80:])
        self.assertEqual((s.id, s.points.tolist()), (7, [[0, 0, 0], [1, 2, 3]]))

    def test_rejects(self):
        nan, inf = math.nan, math.inf
        for why, data in {
                'empty file': b'', 'wrong magic': b'RPMF' + STROKE[4:], 'short header': STROKE[:20],
                'version 2': patched(STROKE, 4, 'I', 2), 'header_size 28': patched(STROKE, 12, 'I', 28),
                'record_size 44': patched(STROKE, 24, 'I', 44), 'one byte short': STROKE[:-1],
                'more strokes than bytes': patched(STROKE, 16, 'I', 2 ** 32 - 1),
                'more points than bytes': patched(STROKE, 20, 'I', 2 ** 32 - 1),
                'points outside': patched(STROKE, 56, 'I', 1),
                'first_point wraps': patched(STROKE, 56, 'I', 2 ** 32 - 1),
                'one point': patched(STROKE, 60, 'I', 1), 'closed with 2 points': patched(STROKE, 40, 'I', 3),
                'type 4': patched(STROKE, 36, 'I', 4), 'nan point': patched(STROKE, 80, 'f', nan),
                'inf normal': patched(STROKE, 104, 'f', inf), 'nan strength': patched(STROKE, 44, 'f', nan),
                'inf radius': patched(STROKE, 48, 'f', inf), 'negative radius': patched(STROKE, 48, 'f', -1),
                'nan size': patched(STROKE, 52, 'f', nan),
                'density with radius 0': patched(patched(STROKE, 36, 'I', 2), 48, 'f', 0)}.items():
            self.assert_rejected(exchange.read_guides, 'bad_guides', data, why)


class Sizes(unittest.TestCase):
    def test_surface_area(self):
        self.assertAlmostEqual(exchange.surface_area(*assets.cube(4)), 24, places=5)
        self.assertAlmostEqual(exchange.surface_area(*assets.sphere()), 4 * math.pi, delta=.01)

    def test_nominal_edge(self):
        self.assertAlmostEqual(exchange.nominal_edge(24.0, 600), .2)


if __name__ == '__main__':
    unittest.main()
