# SPDX-License-Identifier: GPL-3.0-or-later
"""The test meshes and strokes themselves. Also runs in plain Python with numpy:  python tests/unit/test_assets.py"""
import os
import sys
import unittest

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
import assets                                  # noqa: E402

CLOSED = ('sphere', 'capsule', 'blob', 'cube', 'eye_in_head', 'two_spheres', 'thin_plate', 'sculpt')
TURNED = ('blob', 'eye_in_head', 'sculpt')
ISLANDS = {'eye_in_head': 2, 'two_spheres': 2}
MIRROR = np.float32((-1, 1, 1))


def rows(a) -> np.ndarray:
    return a[np.lexsort(np.asarray(a).T)]


def edges(tris, count):
    """(undirected edges, faces per edge, highest number of uses in one direction)"""
    e = np.concatenate([tris[:, [0, 1]], tris[:, [1, 2]], tris[:, [2, 0]]]).astype(np.int64)
    keys, n = np.unique(e.min(1) * count + e.max(1), return_counts=True)
    return np.stack([keys // count, keys % count], 1), n, np.unique(e @ (count, 1), return_counts=True)[1].max()


def islands(tris, count) -> int:
    label, e = np.arange(count), edges(tris, count)[0]
    while True:
        low = np.minimum(label[e[:, 0]], label[e[:, 1]])
        new = label.copy()
        np.minimum.at(new, e[:, 0], low)
        np.minimum.at(new, e[:, 1], low)
        new = new[new]
        if np.array_equal(new, label):
            return len(np.unique(label[np.unique(tris)]))
        label = new


def closest(co, tris, points):
    """Distance to the surface and the normal there, by brute force over the 12 triangles with the nearest centres."""
    p = co.astype(np.float64)[tris]
    centre, normal = p.mean(1), assets._unit(np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]))
    distance, normals = [], []
    for q in points.astype(np.float64):
        near = np.argpartition(((centre - q) ** 2).sum(1), 12)[:12]
        a, b, c = p[near].transpose(1, 0, 2)
        u, v, w = b - a, c - a, q - a
        uu, uv, vv, wu, wv = ((x * y).sum(1) for x, y in ((u, u), (u, v), (v, v), (w, u), (w, v)))
        det = uu * vv - uv * uv
        s, t = np.clip((vv * wu - uv * wv) / det, 0, 1), np.clip((uu * wv - uv * wu) / det, 0, 1)
        over = np.maximum(s + t, 1)
        d = np.linalg.norm(a + (s / over)[:, None] * u + (t / over)[:, None] * v - q, axis=1)
        distance.append(d.min())
        normals.append(normal[near[d.argmin()]])
    return np.array(distance), np.array(normals)


class Meshes(unittest.TestCase):
    def mesh(self, name):
        return assets.sculpt(80000) if name == 'sculpt' else getattr(assets, name)()

    def test_closed_shapes(self):
        for name in CLOSED:
            with self.subTest(name):
                co, tris = self.mesh(name)
                self.assertEqual((co.dtype, tris.dtype, co.shape[1], tris.shape[1]), (np.float32, np.int32, 3, 3))
                np.testing.assert_array_equal(np.unique(tris), np.arange(len(co)))
                _, faces, one_way = edges(tris, len(co))
                self.assertTrue((faces == 2).all(), 'closed and manifold')
                self.assertEqual(one_way, 1, 'neighbours have the same winding')
                p = co.astype(np.float64)[tris]
                self.assertGreater(np.einsum('ij,ij->', p[:, 0], np.cross(p[:, 1], p[:, 2])), 0,
                                   "normals point outward")
                self.assertGreater(np.linalg.norm(np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]), axis=1).min(), 0)
                self.assertEqual(islands(tris, len(co)), ISLANDS.get(name, 1))

    def test_turned_shapes_are_exactly_symmetric_in_x(self):
        for name in TURNED:
            with self.subTest(name):
                co, tris = self.mesh(name)
                self.assertEqual(len(np.unique(co, axis=0)), len(co))
                other = co * MIRROR + 0.0
                np.testing.assert_array_equal(rows(co), rows(other))              # bit by bit, in float32
                partner = np.empty(len(co), np.int64)
                partner[np.lexsort(co.T)] = np.lexsort(other.T)
                np.testing.assert_array_equal(rows(np.sort(tris, 1)), rows(np.sort(partner[tris], 1)))
                self.assertGreater((co[:, 0] == 0).sum(), 50, 'there are vertices on the plane')

    def test_the_face_looks_along_minus_y(self):
        co, _ = assets.blob()
        nose = co[np.abs(co[:, 2]) < .1]
        self.assertGreater(-nose[:, 1].min(), nose[:, 1].max() + .1)

    def test_bowl_has_one_opening(self):
        co, tris = assets.bowl()
        e, faces, one_way = edges(tris, len(co))
        rim = e[faces == 1]
        self.assertEqual((faces.max(), one_way, islands(tris, len(co))), (2, 1, 1))
        np.testing.assert_allclose(co[np.unique(rim), 2], .6, atol=1e-6)
        self.assertAlmostEqual(float(np.linalg.norm(co[rim[:, 0]] - co[rim[:, 1]], axis=1).sum()), 2 * np.pi * .8,
                               delta=.01)

    def test_dirty_has_the_defects_it_promises(self):
        co, tris = assets.dirty()
        e, faces, one_way = edges(tris, len(co))
        self.assertGreater(faces.max(), 2, 'non-manifold')
        self.assertGreater(one_way, 1, 'flipped or repeated')
        self.assertEqual(len(co) - len(np.unique(tris)), 2, 'loose vertices')
        self.assertEqual(len(tris) - len(np.unique(np.sort(tris, 1), axis=0)), 3, 'repeated triangles')
        p = co.astype(np.float64)[tris]
        area = np.linalg.norm(np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]), axis=1)
        self.assertEqual((area < 1e-12).sum(), 1, 'zero-area triangle')
        self.assertLess(len(np.unique(co, axis=0)), len(co), 'unwelded')
        # After welding and removing the extra faces only two holes and the fin are open.
        welded, index = np.unique(co, axis=0, return_inverse=True)
        t = np.unique(np.sort(index.ravel()[tris[area > 1e-12]], 1), axis=0)
        e, faces, _ = edges(t, len(welded))
        self.assertEqual(islands(t, len(welded)), 2)
        self.assertEqual((faces == 3).sum(), 1)
        rim = e[faces == 1]
        rim = rim[np.linalg.norm(welded[rim], axis=2).max(1) < 1.01]              # without the fin's two free edges
        degree = np.bincount(rim.ravel())
        self.assertEqual(set(degree[degree > 0]), {2}, 'the holes are simple loops')
        self.assertLessEqual(len(rim), 6 + 18)
        self.assertGreaterEqual(len(rim), 6 + 3)

    def test_sculpt(self):
        for wanted in (1000, 80000, 90000):
            co, tris = assets.sculpt(wanted)
            self.assertGreaterEqual(len(tris), wanted)
            self.assertLess(len(tris), 5 * wanted)
        # Same base mesh, so the vertices correspond: the detail is at most 0.5% of the diagonal and not flat.
        smooth, detailed = assets.blob()[0], assets.sculpt(81920)[0]
        moved = np.linalg.norm(detailed - smooth, axis=1) / np.linalg.norm(np.ptp(smooth, axis=0))
        self.assertAlmostEqual(moved.max(), .005, delta=1e-4)
        self.assertGreater(moved.mean(), .0005)
        color = assets.sculpt_color(detailed)
        np.testing.assert_allclose(color, .5 + .4 * np.sin(4 * detailed), atol=1e-6)

    def test_same_every_time(self):
        for name in ('blob', 'sculpt', 'dirty'):
            np.testing.assert_array_equal(self.mesh(name)[0], self.mesh(name)[0])


class Strokes(unittest.TestCase):
    NAMES = CLOSED[:-1] + ('bowl',)

    def test_on_the_surface_with_its_normals(self):
        for name in self.NAMES:
            co, tris = getattr(assets, name)()
            for kind in assets.KINDS:
                for jitter in (0, .27):
                    with self.subTest(name, kind=kind, jitter=jitter):
                        for s in getattr(assets, name + '_strokes')(kind, jitter=jitter):
                            pick = slice(None, None, 9)
                            distance, normals = closest(co, tris, s.points[pick])
                            self.assertLess(distance.max(), 2e-3)
                            np.testing.assert_allclose(np.linalg.norm(s.normals, axis=1), 1, atol=1e-6)
                            on_edge = name in ('cube', 'thin_plate')              # a corner has two normals
                            agree = (s.normals[pick] * normals).sum(1)
                            self.assertGreater(np.median(agree) if on_edge else agree.min(), .97)

    def test_obey_the_contract(self):
        for name in self.NAMES + ('dirty', 'sculpt'):
            for kind in ((),) if name == 'sculpt' else tuple((k,) for k in assets.KINDS):
                for edges_radius in (None, 5):
                    strokes = getattr(assets, name + '_strokes')(*kind, radius_in_edges=edges_radius)
                    self.assertEqual([s.id for s in strokes], list(range(1, len(strokes) + 1)))
                    for s in strokes:
                        self.assertIn(s.kind, kind or assets.KINDS)
                        self.assertEqual((s.points.dtype, s.points.shape), (np.float32, s.normals.shape))
                        self.assertGreaterEqual(len(s.points), 24 if s.closed else 2)
                        self.assertGreater(np.linalg.norm(np.diff(s.points, axis=0), axis=1).min(), 0)
                        if s.closed:
                            gap = np.linalg.norm(s.points[0] - s.points[-1])
                            step = np.linalg.norm(np.diff(s.points, axis=0), axis=1)
                            self.assertTrue(0 < gap < 3 * step.max(), 'the first point is not repeated')
                        in_edges = edges_radius is not None and s.kind in ('FLOW', 'LOOP')
                        self.assertEqual(s.radius_in_edges, in_edges)
                        self.assertEqual(s.radius == 0, s.kind == 'SEAM')
                        if in_edges:
                            self.assertEqual(s.radius, 5)
                        self.assertEqual(s.size_multiplier, .5 if s.kind == 'DENSITY' else 1)

    def test_jitter(self):
        smooth, rough = (assets.sphere_strokes('LOOP', jitter=j)[0] for j in (0, .27))
        again = assets.sphere_strokes('LOOP', jitter=.27)[0]
        np.testing.assert_array_equal(rough.points, again.points)
        self.assertEqual(len(rough.points), 300)
        lon = np.linspace(-1.1, 1.1, 300)
        ideal = assets._lonlat(lon, .5 * np.sin(1.8 * lon))
        edge = np.sqrt(4 * np.pi / 5000)
        per_axis = np.sqrt(((rough.points - ideal) ** 2).sum(1).mean() / 2) / edge
        self.assertAlmostEqual(per_axis, .27, delta=.03)
        finer = assets.sphere_strokes('LOOP', jitter=.27, quads=20000)[0]
        self.assertAlmostEqual(np.abs(finer.points - ideal).mean() / np.abs(rough.points - ideal).mean(), .5, delta=.01)
        self.assertEqual(len(smooth.points), 200)

    def test_blob_rings_are_symmetric(self):
        left, right, mouth = assets.blob_strokes()
        self.assertGreater(left.points[:, 0].min(), 0)
        self.assertLess(right.points[:, 0].max(), 0)
        for a, b in ((left, right), (mouth, mouth)):
            d = np.linalg.norm(a.points[:, None] * MIRROR - b.points[None], axis=2)
            self.assertLess(d.min(1).max(), 5e-3)
        self.assertLess(mouth.points[:, 2].max(), left.points[:, 2].min())

    def test_sculpt_strokes(self):
        strokes = assets.sculpt_strokes()
        self.assertEqual([s.kind for s in strokes], ['LOOP'] * 3 + ['FLOW', 'DENSITY', 'SEAM'])
        self.assertEqual([s.closed for s in strokes], [True] * 3 + [False] * 3)
        flow, density, seam = strokes[3:]
        self.assertGreater(flow.points[:, 0].min(), .4)
        self.assertGreater(flow.points[0, 2], .5)
        self.assertLess(flow.points[-1, 2], -.4)
        self.assertEqual(density.size_multiplier, .5)
        np.testing.assert_allclose(density.points[:, 0], -density.points[::-1, 0], atol=1e-6)
        self.assertAlmostEqual(float(density.points[20, 0]), 0, places=6)
        self.assertTrue((seam.points[:, 0] == 0).all())
        self.assertGreater(seam.points[:, 1].min(), -.05, 'at the back')
        self.assertGreater(seam.points[0, 2], 1)
        self.assertLess(seam.points[-1, 2], -1)
        co, tris = assets.sculpt(80000)
        limit = .0055 * np.linalg.norm(np.ptp(co, axis=0))
        for s in strokes:
            self.assertLess(closest(co, tris, s.points[::7])[0].max(), limit)

    def test_two_spheres_paint_covers_only_the_small_one(self):
        co, _ = assets.two_spheres()
        paint, = assets.two_spheres_strokes()
        d = np.sqrt(((co[::5, None].astype(np.float64) - paint.points[None]) ** 2).sum(2)).min(1)
        small = co[::5, 0] > 1.5
        self.assertLess(d[small].max(), .8 * paint.radius)
        self.assertGreater(d[~small].min(), 1.2 * paint.radius)

    def test_mirrored(self):
        s = assets.sculpt_strokes()[3]
        m = assets.mirrored(s)
        self.assertTrue(m.mirrored)
        self.assertEqual((m.id, m.kind, m.radius), (s.id, s.kind, s.radius))
        np.testing.assert_array_equal(m.points, s.points * MIRROR)
        np.testing.assert_array_equal(assets.mirrored(m).normals, s.normals)

    def test_unknown_kind(self):
        with self.assertRaises(ValueError):
            assets.blob_strokes('FLOWS')


if __name__ == '__main__':
    unittest.main()
