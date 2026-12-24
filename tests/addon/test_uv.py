# SPDX-License-Identifier: GPL-3.0-or-later
"""Screen 4: seams, unwrapping, orientation, Use My UVs and the checker (ARCHITECTURE section 9.3)."""
import json
import math
import subprocess
import time
from unittest import mock

import bpy
import numpy as np
from mathutils import Matrix

import assets
from harness import RetoProTest, addon_module, engine_binary, screen_text

UV = 'RetoProUV'
AUTO_SEAM = 'retopro_auto_seam'


def torus(rings: int = 60, sides: int = 24, tube: float = .35):
    """Quads of a torus: (co, corners, offsets)."""
    i, j = (x.ravel() for x in np.meshgrid(np.arange(rings), np.arange(sides), indexing='ij'))
    a, b = 2 * np.pi * i / rings, 2 * np.pi * j / sides
    r = 1 + tube * np.cos(b)
    co = np.stack([r * np.cos(a), r * np.sin(a), tube * np.sin(b)], 1).astype(np.float32)
    k, m = (i + 1) % rings, (j + 1) % sides
    faces = np.stack([i * sides + j, k * sides + j, k * sides + m, i * sides + m], 1).astype(np.int32)
    return co, faces.ravel(), np.arange(0, faces.size + 1, 4, dtype=np.int32)


def grid(n: int = 8):
    """A flat n x n grid of unit size in the XY plane: (co, corners, offsets)."""
    y, x = np.meshgrid(np.arange(n + 1), np.arange(n + 1), indexing='ij')
    co = np.stack([x.ravel() / n, y.ravel() / n, 0 * x.ravel()], 1).astype(np.float32)
    j, i = (v.ravel() for v in np.meshgrid(np.arange(n), np.arange(n), indexing='ij'))
    q = i + j * (n + 1)
    faces = np.stack([q, q + 1, q + n + 2, q + n + 1], 1).astype(np.int32)
    return co, faces.ravel(), np.arange(0, faces.size + 1, 4, dtype=np.int32)


def sheet(n: int = 12, thickness: float = .02):
    """A closed unit square of n x n quads per side, much thinner than a quad: (co, corners, offsets)."""
    co, corners, _ = grid(n)
    top = corners.reshape(-1, 4)
    count, m = len(co), n + 1
    rim = np.concatenate([np.arange(n), np.arange(n) * m + n, n * m + np.arange(n, 0, -1), np.arange(n, 0, -1) * m])
    after = np.roll(rim, -1)
    faces = np.concatenate([top, top[:, ::-1] + count, np.stack([rim + count, after + count, after, rim], 1)])
    half = np.float32((0, 0, thickness / 2))
    return np.vstack([co + half, co - half]), faces.ravel().astype(np.int32), \
        np.arange(0, faces.size + 1, 4, dtype=np.int32)


def gear(teeth: int = 24, around: int = 240, across: int = 10):
    """A toothed ring with sharp edges, as hard-surface models have: (co, corners, offsets)."""
    side = np.linspace(0, 1, across, endpoint=False)
    one, none = np.ones(across), np.zeros(across)
    radial, z = np.concatenate([none, side, one, 1 - side]), np.concatenate([1 - side, none, side, one])
    i, j = (x.ravel() for x in np.meshgrid(np.arange(around), np.arange(4 * across), indexing='ij'))
    a = 2 * np.pi * i / around
    outer = np.where((i * teeth * 2 // around) % 2, 1.2, 1.0)
    r = .5 + radial[j] * (outer - .5)
    co = np.stack([r * np.cos(a), r * np.sin(a), .4 * z[j]], 1).astype(np.float32)
    k, m = (i + 1) % around, (j + 1) % (4 * across)
    n = 4 * across
    faces = np.stack([i * n + j, k * n + j, k * n + m, i * n + m], 1).astype(np.int32)
    return co, faces.ravel(), np.arange(0, faces.size + 1, 4, dtype=np.int32)


def read(collection, name, width=1, dtype=np.float32):
    values = np.empty(len(collection) * width, dtype)
    collection.foreach_get(name, values)
    return values if width == 1 else values.reshape(-1, width)


def map_of(low, name=UV):
    return read(low.data.uv_layers[name].uv, 'vector', 2)


def world(low):
    m = np.array(low.matrix_world)
    return read(low.data.vertices, 'co', 3).astype(np.float64) @ m[:3, :3].T + m[:3, 3]


def seam_segments(low):
    """End points of all seam edges in world space, and the mean edge length."""
    co, ends = world(low), read(low.data.edges, 'vertices', 2, np.int32)
    length = np.linalg.norm(co[ends[:, 0]] - co[ends[:, 1]], axis=1)
    return co[ends[read(low.data.edges, 'use_seam', 1, bool)]], float(length.mean())


def distance_to(points, segments):
    """Distance of every point to the nearest segment."""
    a, d = segments[:, 0], segments[:, 1] - segments[:, 0]
    out = np.empty(len(points))
    for i, p in enumerate(points):
        t = np.clip(((p - a) * d).sum(1) / np.maximum((d * d).sum(1), 1e-30), 0, 1)
        out[i] = np.linalg.norm(p - a - d * t[:, None], axis=1).min()
    return out


class UvTest(RetoProTest):
    def setUp(self):
        super().setUp()
        self.api = addon_module('uv.api')
        self.guides = addon_module('guides.api')
        self.strokes, self.key = [], 'k1'
        for name, function in (('extract', self._extract), ('fingerprint', lambda context, kinds: self.key)):
            patch = mock.patch.object(self.guides, name, function)
            patch.start()
            self.addCleanup(patch.stop)

    def _extract(self, context, *, kinds, spacing, mirror=None):
        self.assertGreater(spacing, 0)
        return [s for s in self.strokes if s.kind in kinds]

    # -- meshes --

    def low_of(self, source, co, corners, offsets):
        """A linked low-res from world-space arrays, as A4 makes it."""
        bridge, scene = addon_module('core.mesh_bridge'), addon_module('core.scene')
        if self.settings.source.object != source:
            self.pick_source(source)
        matrix = bridge.rigid_matrix(source)
        me = bridge.build_mesh(source.name + '_retopo', co, corners, offsets, matrix)
        low = bpy.data.objects.new(me.name, me)
        scene.link_beside(self.ctx, low, source)
        low.matrix_world = matrix
        low.retopro.role, low.retopro.source = 'LOW', source
        scene.set_link(self.ctx, source, low=low)
        self.ctx.view_layer.update()
        return low

    def engine_low(self, name, quads=4000, matrix=None, mesh=None):
        """The low-res that the installed engine makes of an asset. Skips the test when there is no engine."""
        binary = engine_binary()
        if binary is None:
            self.skipTest('no engine is installed for this platform')
        exchange, bridge = addon_module('core.exchange'), addon_module('core.mesh_bridge')
        source = assets.to_object(name, *(mesh or getattr(assets, name)()))
        if matrix is not None:
            source.matrix_world = matrix
            self.ctx.view_layer.update()
        co, tris = bridge.world_triangles(self.ctx, source)
        paths = [self.tmp(f) for f in ('in.rpmesh', 'out.rpmesh', 'report.json')]
        exchange.write_mesh(paths[0], co, tris.ravel(), np.arange(0, tris.size + 1, 3))
        done = subprocess.run([binary, '--input', paths[0], '--output', paths[1], '--report', paths[2],
                               '--target-quads', str(quads)], capture_output=True)
        self.assertIn(done.returncode, (0, 5), done.stdout[-500:])
        return self.low_of(source, *exchange.read_mesh(paths[1]))

    def blob_low(self, quads=1500):
        return self.make_low(assets.to_object('Head', *assets.blob(4)), quads, uv=False)

    def unwrap(self):
        self.assertEqual(bpy.ops.retopro.uv_unwrap(), {'FINISHED'})
        return self.api.report(self.ctx)

    def assert_clean(self, low, layer=UV):
        found = self.api.validate(low, layer)
        self.assertTrue(found['ok'], found)
        self.assertEqual((found['flipped'], found['collapsed'], found['overlap_ratio'], found['out_of_bounds']),
                         (0, 0, 0, 0), found)
        return found

    # -- lookups --

    def test_uv_layer_lookup(self):
        api = self.api
        source = assets.to_object('Head', *assets.blob(3))
        low = self.make_low(source, 500, uv=False)
        self.assertEqual(api.uv_layer(self.ctx), '')
        self.assertFalse(api.has_user_work(low))
        low.data.uv_layers.new(name='Mine').active_render = True
        self.assertEqual(api.uv_layer(self.ctx), 'Mine', 'UVs made by hand unlock the step')
        self.assertTrue(api.has_user_work(low))
        low = self.make_low(source, 500)
        self.assertEqual(api.uv_layer(self.ctx), UV)
        self.assertFalse(api.has_user_work(low))

    def test_validate_measures_known_maps(self):
        low = self.low_of(assets.to_object('Plate', *assets.thin_plate(4)), *grid(8))
        corners = read(low.data.loops, 'vertex_index', 1, np.int32)
        flat = read(low.data.vertices, 'co', 3)[corners, :2]

        def check(uv, **expected):
            layer = low.data.uv_layers.get('Test') or low.data.uv_layers.new(name='Test')
            layer.uv.foreach_set('vector', uv.astype(np.float32).ravel())
            found = self.api.validate(low, 'Test')
            for key, value in expected.items():
                self.assertAlmostEqual(found[key], value, delta=.002, msg=f'{key}: {found}')
        check(flat, islands=1, flipped=0, overlap_ratio=0, out_of_bounds=0, stretch=1, ok=True)
        check(flat * (1, .5), stretch=1.25 ** .5, ok=True)
        check(flat * (-1, 1) + (1, 0), islands=1, flipped=64, overlap_ratio=0, ok=False)
        check(flat + (.5, 0), out_of_bounds=32, ok=False)
        check(flat * 0 + .5, collapsed=64, ok=False)
        moved = flat * .5
        moved[:32 * 4] += (.5, .5)                          # the lower half of the grid, moved away: two islands
        check(moved, islands=2, overlap_ratio=0, ok=True)
        moved = flat * .5
        moved[:32 * 4, 1] += .25                            # and moved onto the upper half
        check(moved, islands=2, overlap_ratio=1, ok=False)
        with self.assertRaises(ValueError):
            self.api.validate(low, 'Missing')

    # -- unwrapping --

    def test_all_shapes_unwrap_clean(self):
        turned = Matrix.LocRotScale((3, -2, 1), Matrix.Rotation(.7, 3, 'X') @ Matrix.Rotation(.4, 3, 'Z'), (1, 1, 1))
        for name in ('sphere', 'capsule', 'blob', 'cube', 'bowl', 'eye_in_head', 'two_spheres', 'thin_plate'):
            for kinds in ((), ('SEAM', 'FLOW')):
                with self.subTest(name, kinds=kinds):
                    self.strokes = [s for kind in kinds for s in getattr(assets, name + '_strokes')(kind)]
                    low = self.engine_low(name, 3000, matrix=None if kinds else turned)
                    self.unwrap()
                    found = self.assert_clean(low)
                    self.assertLess(found['stretch'], 1.05)
                    self.assertLess(found['islands'], 40)
                    self.assertEqual((low.retopro.uv_layer, low.retopro.uv_origin), (UV, 'AUTO'))

    def test_torus_and_every_chart_is_a_disk(self):
        low = self.low_of(assets.to_object('Ring', *assets.sphere(3)), *torus())
        seams, topology = addon_module('uv.seams'), addon_module('uv.topology')
        topo = topology.Topology(low.data, low.matrix_world)
        none = np.zeros(topo.edge_count, bool)
        self.assertEqual(seams.euler(topo, none)[1].tolist(), [0], 'a torus has one handle')
        for angle in (30, 65, 120, 180):
            _, value = seams.euler(topo, seams.auto_seams(topo, none, math.radians(angle)))
            self.assertTrue((value == 1).all(), (angle, value))
            with self.subTest(angle):
                self.settings.uv.seam_angle = math.radians(angle)
                self.unwrap()
                self.assert_clean(low)

    def test_outlines_are_straightened(self):
        """Growing leaves tongues. Straightening must shorten the seams and respect the forced ones."""
        seams, topology = addon_module('uv.seams'), addon_module('uv.topology')
        low = self.blob_low(3000)
        topo = topology.Topology(low.data, low.matrix_world)
        forced, _ = seams.forced_seams(topo, assets.blob_strokes('SEAM'))
        angle = math.radians(65)
        straight = seams.auto_seams(topo, forced, angle)
        with mock.patch.object(seams, '_smooth', lambda topo, forced, label, angle: label):
            grown = seams.auto_seams(topo, forced, angle)
        self.assertTrue(straight[forced].all())
        lengths = [topo.edge_length[seam & ~forced].sum() for seam in (straight, grown)]
        print('length of the automatic seams, straightened and not:', lengths)
        self.assertLess(lengths[0], .97 * lengths[1])

    def test_closed_surface_without_a_seam_is_cut(self):
        low = self.blob_low()
        self.settings.uv.seam_angle = math.pi
        self.unwrap()
        self.assert_clean(low)

    def test_crumpled_mesh_ends_clean(self):
        """Noise of half an edge: the first attempts have overlaps or flips, so the repairs have to run."""
        low = self.blob_low(1000)
        co = read(low.data.vertices, 'co', 3)
        _, edge = seam_segments(low)
        co += np.random.default_rng(2).normal(0, .35 * edge, co.shape).astype(np.float32)
        low.data.vertices.foreach_set('co', co.ravel())
        low.data.update()
        report = self.unwrap()
        self.assertGreater(report['repairs'], 0, report)
        self.assert_clean(low)
        self.settings.wizard.step, self.settings.wizard.furthest = 'UV', 3
        self.assertIn('Extra seams were added', screen_text(self.draw_wizard()))

    def test_last_resorts(self):
        """Smart UV Project and unfolding, when cutting out bad faces is not tried."""
        low = self.blob_low(600)
        co = read(low.data.vertices, 'co', 3)
        co += np.random.default_rng(4).normal(0, .5 * seam_segments(low)[1], co.shape).astype(np.float32)
        low.data.vertices.foreach_set('co', co.ravel())
        low.data.update()
        with mock.patch.object(addon_module('uv.unwrap'), 'ATTEMPTS', 0):
            report = self.unwrap()
        self.assertGreater(report['projected_islands'], 0)
        self.assert_clean(low)
        self.settings.wizard.step, self.settings.wizard.furthest = 'UV', 3
        self.assertIn('went through Smart UV Project', ' '.join(screen_text(self.draw_wizard()).split()))

    def test_one_runaway_chart_does_not_crush_the_others(self):
        """MINIMUM_STRETCH can turn a chart with tiny edges into a needle. Blender scales all charts together, so the
        others shrink to nothing, and the whole mesh used to end in Smart UV Project without the artist's seams."""
        work, layout = addon_module('uv.unwrap')._Work, addon_module('uv.layout')
        low = self.blob_low()
        self.strokes = assets.blob_strokes('SEAM')
        self.unwrap()
        clean = read(low.data.edges, 'use_seam', 1, bool)
        original, calls = work._unwrap, []

        def runaway(this, faces, method):
            original(this, faces, method)
            culprit = this.chart == this.chart[0]
            calls.append((method, bool(faces[culprit].any())))
            if calls[-1] == ('MINIMUM_STRETCH', True):
                uv, corner = this.uv, culprit[this.topo.loop_face]
                uv[~corner] *= 1e-9
                uv[corner] *= (1e-7, 1)
                self.assertEqual(layout.diverged(this.topo, uv, this.chart), this.chart[0])
                this.uv = uv
        with mock.patch.object(work, '_unwrap', runaway):
            report = self.unwrap()
        self.assertEqual(calls[:3], [('MINIMUM_STRETCH', True), ('MINIMUM_STRETCH', False), ('CONFORMAL', True)])
        self.assert_clean(low)
        self.assertEqual(report['projected_islands'], 0)
        self.assert_cut(low, self.strokes)
        self.assertTrue(read(low.data.edges, 'use_seam', 1, bool)[clean].mean() > .95, 'the other seams stay')

    def test_healthy_charts_are_not_taken_for_runaways(self):
        layout, topology = addon_module('uv.layout'), addon_module('uv.topology')
        for shape in (torus(), gear(), grid()):
            low = self.low_of(assets.to_object('Shape', *assets.sphere(2)), *shape)
            self.unwrap()
            topo = topology.Topology(low.data, low.matrix_world)
            uv = map_of(low).astype(np.float64)
            self.assertEqual(layout.diverged(topo, uv, layout.islands(topo, uv)[0]), -1)

    def test_unfold(self):
        layout, topology = addon_module('uv.layout'), addon_module('uv.topology')
        co = np.float32([(0, 0, 0), (1, 0, 0), (.1, .1, .02), (0, 1, 0), (1, 0, 1), (.9, .1, .9)])
        low = self.low_of(assets.to_object('Plate', *assets.thin_plate(4)), co,
                          np.int32([0, 1, 2, 3, 1, 4, 5, 2]), np.int32([0, 4, 8]))
        topo = topology.Topology(low.data, low.matrix_world)
        uv = layout.unfold(topo, np.random.default_rng(1).random((8, 2)), np.ones(2, bool))
        t = uv[topo.tri_loops]
        a, b = t[:, 1] - t[:, 0], t[:, 2] - t[:, 0]
        area = (a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]) / 2
        self.assertTrue((area > 0).all())
        np.testing.assert_allclose(area / area.sum(), topo.tri_area / topo.tri_area.sum(), atol=1e-6)

    def test_size_of_the_model_does_not_matter(self):
        counts = set()
        for scale in (1e-3, 1, 1e3):
            source = assets.to_object('Head', *assets.blob(4))
            source.scale = (scale,) * 3
            self.settings.source.object = None
            low = self.make_low(source, 1000, uv=False)
            counts.add(self.unwrap()['islands'])
            self.assert_clean(low)
        self.assertEqual(len(counts), 1, counts)

    def test_non_manifold_low(self):
        co, corners, offsets = grid(6)
        co = np.vstack([co, [(.5, .5, .4), (.5, 4 / 6, .4)]]).astype(np.float32)
        fin = [3 * 7 + 3, 4 * 7 + 3, len(co) - 1, len(co) - 2]
        low = self.low_of(assets.to_object('Plate', *assets.thin_plate(4)), co,
                          np.append(corners, fin).astype(np.int32),
                          np.append(offsets, offsets[-1] + 4).astype(np.int32))
        self.unwrap()
        self.assert_clean(low)

    def test_ten_thousand_quads_in_fifteen_seconds(self):
        low = self.engine_low('sculpt', 11500, mesh=assets.sculpt(80000))
        self.strokes = assets.sculpt_strokes()
        self.assertGreater(len(low.data.polygons), 9000)
        start = time.perf_counter()
        report = self.unwrap()
        seconds = time.perf_counter() - start
        print(f'\n{len(low.data.polygons)} faces unwrapped in {seconds:.1f} s: {report}')
        self.assert_clean(low)
        self.assertLess(seconds, 15)

    def test_many_islands_in_fifteen_seconds(self):
        """The time goes into packing when a model has many sharp edges and so many islands."""
        low = self.low_of(assets.to_object('Gear', *assets.thin_plate(4)), *gear(around=240, across=11))
        self.assertGreater(len(low.data.polygons), 10000)
        start = time.perf_counter()
        report = self.unwrap()
        seconds = time.perf_counter() - start
        print(f'\n{len(low.data.polygons)} faces of a gear unwrapped in {seconds:.1f} s: {report}')
        self.assertGreater(report['islands'], 30)
        self.assert_clean(low)
        self.assertLess(seconds, 15)

    def test_margin_is_met_in_few_tries(self):
        """`pack` must end with the margin that was asked for, without the slow search if possible."""
        unwrap, topology, layout = (addon_module('uv.' + n) for n in ('unwrap', 'topology', 'layout'))
        low = self.low_of(assets.to_object('Gear', *assets.thin_plate(4)), *gear(around=96, across=3))
        self.unwrap()
        topo = topology.Topology(low.data, low.matrix_world)
        start = map_of(low)
        island = layout.islands(topo, start.astype(np.float64))[0][topo.loop_face]
        original = unwrap._Work._pack

        def border(uv):
            """Smallest distance to the edge of the map: the packer keeps the margin there as well."""
            return min(uv.min(), 1 - uv.max())
        for pixels in (0, 2, 8, 64):
            methods = []

            def pack(work, **options):
                methods.append(options['margin_method'])
                original(work, **options)
            with self.subTest(pixels), mock.patch.object(unwrap._Work, '_pack', pack), \
                    unwrap._work_object(self.ctx, topo, low.data) as work:
                work.uv = start
                work.pack(pixels / 2048, True)
                uv = work.uv
                self.assertEqual(set(methods), {'ADD'})
                self.assertLessEqual(len(methods), 3)
                self.assertFalse(layout.measure(topo, uv).crossed)
                self.assertGreaterEqual(border(uv) * 2048, pixels - .1)
                self.assertLessEqual(border(uv) * 2048, 1.1 * pixels + 1)
                self.assertEqual(len(np.unique(island)), layout.measure(topo, uv).report['islands'])
        with mock.patch.object(unwrap, 'PACK_TRIES', 1), unwrap._work_object(self.ctx, topo, low.data) as work:
            work.uv = start
            work.pack(8 / 2048, True)                       # the search of Blender takes over
            self.assertGreaterEqual(border(work.uv) * 2048, 7.9)

    def test_islands_that_still_touch_are_packed_as_boxes(self):
        low = self.blob_low(600)
        work, shapes = addon_module('uv.unwrap')._Work, []
        original = work.pack

        def pack(this, margin, rotate, shape='CONCAVE'):
            shapes.append(shape)
            original(this, margin, rotate, shape)
            if shape == 'CONCAVE':                              # all islands on top of each other
                this.uv = addon_module('uv.layout').orient(this.topo, this.uv, [])[0]
        with mock.patch.object(work, 'pack', pack):
            self.unwrap()
        self.assertEqual(shapes, ['CONCAVE', 'AABB'])
        self.assert_clean(low)

    def test_margin(self):
        low = self.blob_low(600)
        for margin in (0, 64):
            self.settings.uv.margin_px = margin
            self.unwrap()
            self.assert_clean(low)

    # -- strokes --

    def assert_cut(self, low, strokes, share=1.0):
        segments, edge = seam_segments(low)
        for stroke in strokes:
            near = distance_to(stroke.points, segments) <= edge
            self.assertGreaterEqual(near.mean(), share, f'{stroke.kind} {stroke.id}')

    def test_strokes_become_seams(self):
        for name, kind in (('capsule', 'SEAM'), ('blob', 'LOOP'), ('sphere', 'SEAM'), ('cube', 'SEAM'),
                           ('bowl', 'LOOP')):
            with self.subTest(name):
                self.strokes = getattr(assets, name + '_strokes')(kind)
                low = self.engine_low(name, 3000)
                self.assertEqual(self.unwrap()['missed_strokes'], 0)
                self.assert_cut(low, self.strokes)
                self.assert_clean(low)
                # The ring must separate: no island lies on both sides.
                seams, topology = addon_module('uv.seams'), addon_module('uv.topology')
                topo = topology.Topology(low.data, low.matrix_world)
                forced, _ = seams.forced_seams(topo, self.strokes)
                degree = np.bincount(topo.edge_vert[forced].ravel())
                self.assertTrue((degree[degree > 0] >= 2).all(), 'the seam of a ring has a loose end')
                self.assertGreater(topo.charts(forced).max(), 0, 'the ring is not closed')

    def test_open_seam_down_the_back(self):
        self.strokes = [s for s in assets.sculpt_strokes() if s.kind == 'SEAM']
        low = self.engine_low('blob', 3000)
        self.unwrap()
        self.assert_cut(low, self.strokes)

    def test_switches_leave_strokes_out(self):
        low = self.blob_low()
        self.strokes = assets.blob_strokes('LOOP')
        self.unwrap()
        with_loops = read(low.data.edges, 'use_seam', 1, bool)
        self.assert_cut(low, self.strokes)
        self.settings.uv.use_loop_seams = False
        self.unwrap()
        self.assertFalse(np.array_equal(with_loops, read(low.data.edges, 'use_seam', 1, bool)))
        self.settings.uv.use_seam_strokes = self.settings.uv.orient_to_flow = False
        with mock.patch.object(self.guides, 'extract', side_effect=AssertionError('no strokes are wanted')):
            self.unwrap()

    def test_seam_stays_on_its_side_of_a_thin_plate(self):
        seams, topology = addon_module('uv.seams'), addon_module('uv.topology')
        low = self.engine_low('thin_plate', 3000)
        topo = topology.Topology(low.data, low.matrix_world)
        forced, missed = seams.forced_seams(topo, assets.thin_plate_strokes('SEAM'))
        self.assertEqual(missed, 0)
        ends = np.unique(topo.edge_vert[forced])
        self.assertGreater(len(ends), 20)
        self.assertGreater(world(low)[ends, 2].min(), 0)

    def test_stroke_nearer_to_the_back_of_a_thin_part(self):
        """The low-res lies a little off the source, so on a thin part the wrong side can be the nearer one. The normals
        of the stroke decide."""
        x = np.linspace(.1, .9, 60)
        points = np.stack([x, 0 * x + .5, 0 * x - .009], 1).astype(np.float32)
        for up, mirror in ((1, 1), (-1, 1), (1, -1)):
            normals = np.tile(np.float32((0, 0, up)), (60, 1))
            seam, flow = (assets.make_stroke(i, kind, points * (mirror, 1, up), normals, closed=False)
                          for i, kind in enumerate(('SEAM', 'FLOW'), 1))
            low = self.low_of(assets.to_object('Sheet', *assets.thin_plate(4)), *sheet())
            low.scale.x = mirror                                # the artist mirrored the object: its normals turn over
            self.ctx.view_layer.update()
            topo = addon_module('uv.topology').Topology(low.data, low.matrix_world)
            forced, missed = addon_module('uv.seams').forced_seams(topo, [seam])
            self.assertEqual(missed, 0)
            self.assertGreaterEqual(forced.sum(), 8)
            self.assertTrue((world(low)[np.unique(topo.edge_vert[forced]), 2] * up > 0).all(), 'seam on the back')
            triangles, _ = addon_module('uv.layout')._flow_segments(topo, [flow])
            self.assertGreater(len(triangles), 50)
            self.assertTrue((topo.tri_normal[triangles, 2] * up * mirror > .9).all(), 'flow on the back')

    def test_stroke_far_away_is_reported(self):
        low = self.blob_low()
        stroke = assets.blob_strokes('SEAM')[0]
        stroke.points = stroke.points + np.float32((9, 0, 0))
        self.strokes = [stroke]
        self.assertEqual(self.unwrap()['missed_strokes'], 1)
        self.assert_clean(low)

    def test_flow_stroke_makes_its_island_vertical(self):
        layout, topology = addon_module('uv.layout'), addon_module('uv.topology')
        cases = [('sphere', assets.sphere_strokes('FLOW')), ('capsule', assets.capsule_strokes('FLOW')),
                 ('blob', [s for s in assets.sculpt_strokes() if s.kind == 'FLOW']),
                 ('cube', assets.cube_strokes('FLOW'))]
        for name, strokes in cases:
            with self.subTest(name):
                self.strokes = strokes
                low = self.engine_low(name, 3000)
                self.assertGreater(self.unwrap()['oriented'], 0)
                topo, uv = topology.Topology(low.data, low.matrix_world), map_of(low).astype(np.float64)
                island, _ = layout.islands(topo, uv)
                # Independent of the unwrapper's own mapping: move each stroke piece into the map by barycentrics.
                tree = addon_module('uv.layout').BVHTree.FromPolygons(topo.co.tolist(),
                                                                     topo.loop_vert[topo.tri_loops].tolist())
                sums = {}
                points = topo.to_unit(strokes[0].points)
                for a, b in zip(points, points[1:]):
                    tri = tree.find_nearest(((a + b) / 2).tolist())[2]
                    p, t = topo.tri_co[tri], uv[topo.tri_loops[tri]]
                    solve = np.linalg.lstsq(np.stack([p[1] - p[0], p[2] - p[0]], 1), b - a, rcond=None)[0]
                    d = solve @ np.stack([t[1] - t[0], t[2] - t[0]])
                    angle, weight = 2 * math.atan2(d[1], d[0]), float(np.linalg.norm(b - a))
                    sums[island[topo.tri_face[tri]]] = sums.get(island[topo.tri_face[tri]], 0) \
                        + weight * np.exp(1j * angle)
                for value in sums.values():
                    off = abs((math.degrees(np.angle(value)) / 2 - 90 + 90) % 180 - 90)
                    self.assertLess(off, 10)
                # World +Z points up in the islands that follow the stroke.
                if name == 'blob':
                    for i in sums:
                        corner = island[topo.loop_face] == i
                        z, v = topo.co[topo.loop_vert[corner], 2], uv[corner, 1]
                        self.assertGreater(np.corrcoef(z, v)[0, 1], .5)

    # -- what belongs to the artist --

    def test_user_maps_seams_and_selection_survive(self):
        low = self.blob_low(600)
        me = low.data
        mine = me.uv_layers.new(name='Mine')
        mine.uv.foreach_set('vector', np.random.default_rng(1).random(len(me.loops) * 2, np.float32))
        before = map_of(low, 'Mine')
        hand = np.zeros(len(me.edges), bool)
        hand[[3, 50, 51, 400]] = True
        me.edges.foreach_set('use_seam', hand)
        picked = np.arange(len(me.polygons)) % 3 == 0
        me.polygons.foreach_set('select', picked)
        hidden = np.arange(len(me.polygons)) % 7 == 0
        me.polygons.foreach_set('hide', hidden)
        material = bpy.data.materials.new('Skin')
        me.materials.append(material)
        other, third = (assets.to_object(n, *assets.sphere(2)) for n in ('Other', 'Third'))
        other.select_set(True)
        third.select_set(True)
        self.ctx.view_layer.objects.active = third
        objects, meshes = set(bpy.data.objects), set(bpy.data.meshes)
        settings = self.ctx.scene.tool_settings

        def tool_state():
            return settings.use_uv_select_sync, settings.uv_select_mode, *settings.mesh_select_mode
        tools = tool_state()
        for _ in range(2):                                  # the second run removes the seams of the first one
            self.unwrap()
            self.assert_clean(low)
            seams = read(me.edges, 'use_seam', 1, bool)
            automatic = read(me.attributes[AUTO_SEAM].data, 'value', 1, bool)
            self.assertTrue(seams[hand].all())
            np.testing.assert_array_equal(seams & ~automatic, hand)
        np.testing.assert_array_equal(map_of(low, 'Mine'), before)
        self.assertEqual([layer.name for layer in me.uv_layers], ['Mine', UV])
        np.testing.assert_array_equal(read(me.polygons, 'select', 1, bool), picked)
        np.testing.assert_array_equal(read(me.polygons, 'hide', 1, bool), hidden)
        self.assertEqual(me.materials[:], [material])
        self.assertEqual((set(bpy.data.objects), set(bpy.data.meshes)), (objects, meshes), 'something was left behind')
        self.assertEqual(set(self.ctx.selected_objects), {other, third})
        self.assertEqual(self.ctx.view_layer.objects.active, third)
        self.assertEqual(self.ctx.mode, 'OBJECT')
        self.assertEqual(tools, tool_state())
        self.assertTrue(self.api.has_user_work(low))

    def test_works_from_a_viewport_with_uv_sync_on_and_off(self):
        low = self.blob_low(600)
        for sync in (True, False):
            for select_mode in ((True, False, False), (False, False, True)):
                self.ctx.scene.tool_settings.use_uv_select_sync = sync
                self.ctx.scene.tool_settings.mesh_select_mode = select_mode
                low.hide_set(True)
                with self.viewport():
                    self.unwrap()
                self.assert_clean(low)

    def test_works_in_local_view(self):
        """The temporary copy is not part of the local view, but it must be unwrapped all the same."""
        low = self.blob_low(600)
        low.select_set(True)
        self.ctx.view_layer.objects.active = low
        with self.viewport():
            space = self.ctx.space_data
            self.assertEqual(bpy.ops.view3d.localview(frame_selected=False), {'FINISHED'})
            self.assertIsNotNone(space.local_view)
            try:
                self.unwrap()
            finally:
                bpy.ops.view3d.localview(frame_selected=False)
        self.assert_clean(low)

    def test_subset_unwrap_leaves_the_others_alone(self):
        unwrap, topology = addon_module('uv.unwrap'), addon_module('uv.topology')
        low = self.blob_low(600)
        self.unwrap()
        topo = topology.Topology(low.data, low.matrix_world)
        for sync in (True, False):
            self.ctx.scene.tool_settings.use_uv_select_sync = sync
            with unwrap._work_object(self.ctx, topo, low.data) as work:
                start = map_of(low) * .25
                work.uv = start
                faces = np.arange(topo.face_count) < 100
                with work._editing(faces):
                    bpy.ops.uv.smart_project()
                moved = (np.abs(work.uv - start).max(1) > 1e-6)
            self.assertFalse(moved[~faces[topo.loop_face]].any(), f'sync {sync}')
            self.assertGreater(moved.mean(), .05)

    def test_eight_maps(self):
        low = self.blob_low(300)
        for i in range(8):
            self.assertIsNotNone(low.data.uv_layers.new(name=f'Map {i}'))
        with self.assertRaisesRegex(RuntimeError, '8 UV maps'):
            bpy.ops.retopro.uv_unwrap()
        self.assertEqual(len(low.data.uv_layers), 8)
        self.assertEqual(self.runtime.message[0], 'ERROR')
        low.data.uv_layers['Map 3'].name = UV
        self.unwrap()
        self.assert_clean(low)

    def test_failure_keeps_the_previous_result(self):
        low = self.blob_low(600)
        self.unwrap()
        state = map_of(low), read(low.data.edges, 'use_seam', 1, bool), low.retopro.uv_json
        objects = set(bpy.data.objects)
        work = addon_module('uv.unwrap')._Work
        with mock.patch.object(work, 'pack', side_effect=RuntimeError('boom')):
            with self.assertRaisesRegex(RuntimeError, 'Internal error: boom'):
                bpy.ops.retopro.uv_unwrap()
        np.testing.assert_array_equal(state[0], map_of(low))
        np.testing.assert_array_equal(state[1], read(low.data.edges, 'use_seam', 1, bool))
        self.assertEqual(state[2], low.retopro.uv_json)
        self.assertEqual(set(bpy.data.objects), objects)
        self.assertEqual(self.ctx.mode, 'OBJECT')

    def test_failure_leaves_no_copy_of_an_edited_map(self):
        """A map that was edited by hand is copied before the unwrap. When that fails nothing was replaced, so the copy
        must go again: every further try would leave one more, until there is no room for a UV map."""
        low = self.blob_low(600)
        self.unwrap()
        low.data.uv_layers.new(name='Mine')
        edited = map_of(low) * .5 + .25
        low.data.uv_layers[UV].uv.foreach_set('vector', edited.ravel())
        for active, render in ((UV, UV), ('Mine', UV), (UV, 'Mine'), ('Mine', 'Mine')):
            low.data.uv_layers.active = low.data.uv_layers[active]
            low.data.uv_layers[render].active_render = True
            with mock.patch.object(addon_module('uv.unwrap')._Work, 'pack', side_effect=RuntimeError('boom')):
                with self.assertRaisesRegex(RuntimeError, 'Internal error: boom'):
                    bpy.ops.retopro.uv_unwrap()
            layers = low.data.uv_layers
            self.assertEqual([layer.name for layer in layers], [UV, 'Mine'])
            self.assertEqual((layers.active.name, next(la.name for la in layers if la.active_render)), (active, render))
            np.testing.assert_array_equal(map_of(low), edited)
        self.assertTrue(self.api.edited_by_hand(low))
        self.unwrap()                                           # and a run that works still keeps the edited map
        self.assertEqual([layer.name for layer in low.data.uv_layers], [UV, 'Mine', UV + ' edited'])
        np.testing.assert_array_equal(map_of(low, UV + ' edited'), edited)

    def test_has_user_work(self):
        low = self.blob_low(600)
        self.unwrap()
        self.assertFalse(self.api.has_user_work(low), 'after an untouched Auto Unwrap')
        uv = map_of(low)
        low.data.uv_layers[UV].uv.foreach_set('vector', (uv * .5).ravel())
        self.assertTrue(self.api.has_user_work(low), 'the artist moved the islands of our map')
        self.unwrap()
        # Since the review (UVB-5) Unwrap Again keeps the edited map under another name, so the work is still there.
        self.assertEqual([layer.name for layer in low.data.uv_layers], [UV, UV + ' edited'])
        self.assertTrue(self.api.has_user_work(low))
        low.data.uv_layers.remove(low.data.uv_layers[UV + ' edited'])
        self.assertFalse(self.api.has_user_work(low))
        free = int(np.flatnonzero(~read(low.data.edges, 'use_seam', 1, bool))[0])
        low.data.edges[free].use_seam = True
        self.assertTrue(self.api.has_user_work(low))

    # -- Use My UVs --

    def test_use_my_uvs(self):
        low = self.blob_low(600)
        with self.assertRaisesRegex(RuntimeError, 'no UV map of your own'):
            bpy.ops.retopro.uv_use_existing()
        self.unwrap()
        with self.assertRaisesRegex(RuntimeError, 'no UV map of your own'):
            bpy.ops.retopro.uv_use_existing()
        self.assertEqual(self.api.uv_layer(self.ctx), UV)
        me = low.data
        uv = map_of(low)
        for name in ('First', 'Second'):
            me.uv_layers.new(name=name).uv.foreach_set('vector', uv.ravel())
        me.uv_layers['Second'].active_render = True
        me.uv_layers.active = me.uv_layers[UV]
        low.retopro.bake_json = '{"maps": {}}'
        self.assertEqual(bpy.ops.retopro.uv_use_existing(), {'FINISHED'})
        self.assertEqual((self.api.uv_layer(self.ctx), low.retopro.uv_origin), ('Second', 'USER'))
        self.assertEqual(low.retopro.bake_json, '')
        self.assertTrue(self.api.report(self.ctx)['ok'])
        me.uv_layers.active = me.uv_layers['First']
        bpy.ops.retopro.uv_use_existing()
        self.assertEqual(self.api.uv_layer(self.ctx), 'First')
        low.retopro.bake_json = 'kept'
        bpy.ops.retopro.uv_use_existing()
        self.assertEqual(low.retopro.bake_json, 'kept', 'nothing changed, so the bake is still good')

    def test_overlaps_in_my_uvs_do_not_block(self):
        low = self.blob_low(600)
        low.data.uv_layers.new(name='Mine')                 # Blender's default: every face covers the whole map
        self.assertEqual(bpy.ops.retopro.uv_use_existing(), {'FINISHED'})
        step = addon_module('uv.step')
        self.assertEqual(step.blocker(self.ctx), '')
        self.assertFalse(self.api.report(self.ctx)['ok'])
        self.settings.wizard.step, self.settings.wizard.furthest = 'UV', 3
        self.assertIn('overlaps', screen_text(self.draw_wizard()))

    # -- the step --

    def test_stale(self):
        steps = addon_module('core.steps')
        low = self.blob_low(600)
        self.settings.wizard.step, self.settings.wizard.furthest = 'UV', 4
        self.unwrap()
        self.assertEqual(self.settings.wizard.furthest, 3)
        self.assertNotIn('UV', self.runtime.stale)
        self.key = 'k2'
        steps.refresh_stale(self.ctx)
        self.assertEqual(self.runtime.stale['UV'], "Seams changed since the unwrap. Unwrap again to use them")
        self.assertEqual(addon_module('uv.step').blocker(self.ctx), '', 'Next stays unlocked')
        self.unwrap()
        self.assertNotIn('UV', self.runtime.stale)
        self.key = 'k3'
        low.data.uv_layers.new(name='Mine')
        low.data.uv_layers.active = low.data.uv_layers['Mine']
        bpy.ops.retopro.uv_use_existing()
        self.assertNotIn('UV', self.runtime.stale, 'seams do not matter for UVs of the user')

    def test_new_strokes_are_stamped_before_the_key_is_taken(self):
        """`extract` gives new strokes their ids and values, which changes the fingerprint (ARCHITECTURE 8.3)."""
        self.blob_low(600)

        def extract(context, **options):
            self.key = 'stamped'
            return []
        with mock.patch.object(self.guides, 'extract', extract):
            self.unwrap()
        self.assertEqual(addon_module('uv.step').stale(self.ctx), '')

    def test_stale_without_a_recorded_key(self):
        self.make_low(assets.to_object('Head', *assets.blob(3)), 300)
        self.assertEqual(addon_module('uv.step').stale(self.ctx), '')

    def test_enter_measures_edited_maps(self):
        step = addon_module('uv.step')
        low = self.blob_low(600)
        low.data.uv_layers.new(name='Mine')
        step.enter(self.ctx)
        self.assertGreater(self.api.report(self.ctx)['overlap_ratio'], .9)
        self.assertEqual(low.retopro.uv_origin, 'NONE')
        low.data.uv_layers.remove(low.data.uv_layers['Mine'])
        self.unwrap()
        before = self.api.report(self.ctx)
        step.enter(self.ctx)
        self.assertEqual(self.api.report(self.ctx), before)
        low.data.uv_layers[UV].uv.foreach_set('vector', (map_of(low) + 1).ravel())
        step.enter(self.ctx)
        self.assertGreater(self.api.report(self.ctx)['out_of_bounds'], 0)
        self.assertTrue(self.api.has_user_work(low), 'measuring does not make the edit ours')
        self.assertEqual(self.api.report(self.ctx)['seams_key'], self.key)

    def test_draw_in_all_states(self):
        self.settings.wizard.step, self.settings.wizard.furthest = 'UV', 3
        source = assets.to_object('Head', *assets.blob(4))
        self.pick_source(source)
        self.draw_wizard()                                  # no low-res yet
        low = self.make_low(source, 600, uv=False)
        for mode in ('AUTO', 'EXISTING'):
            self.settings.uv.mode = mode
            items = self.draw_wizard()
            self.assertIn('needs UVs', screen_text(items))
            self.assertFalse(next(i for i in items if i.what == 'show_checker').enabled)
        self.unwrap()
        for mode in ('AUTO', 'EXISTING'):
            self.settings.uv.mode = mode
            items = self.draw_wizard()
            self.assertIn('UV map to bake: ' + UV, screen_text(items))
            self.assertRegex(screen_text(items), r'\d+ islands, stretch \d')
            self.assertTrue(next(i for i in items if i.what == 'show_checker').enabled)
        for text in ('', 'not json', '[]', json.dumps({'layer': UV}),
                     json.dumps({'layer': UV, 'flipped': 1, 'overlap_ratio': 1e-6, 'missed_strokes': 1})):
            low.retopro.uv_json = text
            self.draw_wizard()
        self.assertIn('1 face mirrored', screen_text(self.draw_wizard()))
        self.assertIn('0.1% of the used area overlaps', screen_text(self.draw_wizard()))

    def test_poll(self):
        poll = bpy.ops.retopro.uv_unwrap.poll
        self.assertFalse(poll())
        low = self.blob_low(300)
        self.assertTrue(poll())
        self.ctx.view_layer.objects.active = low
        bpy.ops.object.mode_set(mode='EDIT')
        self.assertFalse(poll())
        self.settings.wizard.step, self.settings.wizard.furthest = 'UV', 3
        addon_module('uv.step').enter(self.ctx)             # navigation is possible in Edit Mode
        self.draw_wizard()
        bpy.ops.object.mode_set(mode='OBJECT')
        self.delete_like_user(low)
        self.assertFalse(poll())

    # -- checker --

    def slots(self, low):
        return [(s.link, s.material) for s in low.material_slots], low.data.materials[:]

    def test_checker_puts_the_slots_back(self):
        low = self.blob_low(600)
        self.settings.uv.show_checker = True                # no UVs yet: nothing happens
        self.assertEqual(self.slots(low), ([], []))
        self.settings.uv.show_checker = False
        self.unwrap()
        skin, cloth, special = (bpy.data.materials.new(n) for n in ('Skin', 'Cloth', 'Special'))
        for setup in ('none', 'mixed'):
            with self.subTest(setup):
                if setup == 'mixed':
                    for material in (skin, cloth, None):
                        low.data.materials.append(material)
                    low.material_slots[1].link = 'OBJECT'
                    low.material_slots[1].material = special
                    low.material_slots[2].link = 'OBJECT'
                    low.material_slots[2].material = skin
                    low.material_slots[2].link = 'DATA'     # an object material that is not shown
                before = self.slots(low)
                shading = [s.shading.type for s in self._spaces()]
                self.settings.uv.show_checker = True
                self.assertTrue(low.material_slots)
                for slot in low.material_slots:
                    self.assertEqual(slot.material.name, 'RetoPro Checker')
                self.assertEqual({s.shading.type for s in self._spaces()}, {'MATERIAL'})
                uv_node = next(n for n in low.material_slots[0].material.node_tree.nodes if n.type == 'UVMAP')
                self.assertEqual(uv_node.uv_map, UV)
                self.unwrap()                               # while it is on
                addon_module('uv.step').leave(self.ctx)
                self.assertFalse(self.settings.uv.show_checker)
                self.assertEqual(self.slots(low), before)
                self.assertEqual([s.shading.type for s in self._spaces()], shading)
                self.assertNotIn('RetoPro Checker', bpy.data.materials)
                self.assertNotIn('RetoPro Checker', bpy.data.images)
                if setup == 'mixed':
                    low.material_slots[2].link = 'OBJECT'
                    self.assertEqual(low.material_slots[2].material, skin)

    @staticmethod
    def _spaces():
        return [a.spaces.active for s in bpy.data.screens for a in s.areas if a.type == 'VIEW_3D']

    def test_checker_follows_the_map_and_survives_a_reload(self):
        low = self.blob_low(600)
        self.unwrap()
        low.data.materials.append(bpy.data.materials.new('Skin'))
        self.settings.uv.show_checker = True
        low.data.uv_layers.new(name='Mine')
        low.data.uv_layers.active = low.data.uv_layers['Mine']
        bpy.ops.retopro.uv_use_existing()
        nodes = low.material_slots[0].material.node_tree.nodes
        self.assertEqual(next(n for n in nodes if n.type == 'UVMAP').uv_map, 'Mine')
        path, name = self.tmp('checker.blend'), low.name
        bpy.ops.wm.save_as_mainfile(filepath=path)
        bpy.ops.wm.open_mainfile(filepath=path)
        low = bpy.data.objects[name]
        self.assertEqual(low.material_slots[0].material.name, 'RetoPro Checker')
        addon_module('uv.step').leave(self.ctx)
        self.assertEqual([(s.link, s.material.name) for s in low.material_slots], [('DATA', 'Skin')])

    def test_leave_restores_the_shading_after_an_undo(self):
        """Undo switches the checker off together with the materials, but it does not know about the viewports."""
        self.blob_low(300)
        before = [s.shading.type for s in self._spaces()]
        addon_module('core.viewport').set_shading(self.ctx, type='MATERIAL')
        self.assertNotEqual(before, [s.shading.type for s in self._spaces()])
        self.assertFalse(self.settings.uv.show_checker)
        addon_module('uv.step').leave(self.ctx)
        self.assertEqual(before, [s.shading.type for s in self._spaces()])

    def test_checker_after_the_low_was_deleted(self):
        low = self.blob_low(300)
        self.unwrap()
        self.settings.uv.show_checker = True
        self.delete_like_user(low)
        addon_module('uv.step').leave(self.ctx)
        self.assertIsNone(self.settings.uv.checker_low)
        self.assertEqual(len(self.settings.uv.checker_slots), 0)
