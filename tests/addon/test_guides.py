# SPDX-License-Identifier: GPL-3.0-or-later
"""Guide strokes: Blender's own brush, stamping, sessions, extraction, joining and mirroring.

The brush runs through `bpy.ops.grease_pencil.brush_stroke` with synthetic samples, which includes the projection onto
the surface. Mouse, tablet and what the screen shows are not covered.
"""
import json
import math

import bpy
import numpy as np
from mathutils import Matrix, Quaternion, Vector

import assets
from harness import RetoProTest, addon_module, screen_text

SPACING = .02


def arc(first, last, radius=.5, z=.3, count=90, centre=(0, 0)):
    """Part of a horizontal circle, angles in degrees."""
    t = np.radians(np.linspace(first, last, count))
    return np.c_[centre[0] + radius * np.cos(t), centre[1] + radius * np.sin(t), np.full(count, float(z))]


def ring_xz(x, z=0.0, radius=.3, y=-1.0, count=120):
    """A ring that looks along -y, to be projected onto a unit sphere."""
    t = np.linspace(0, 2 * np.pi, count, endpoint=False)
    p = np.c_[x + radius * np.cos(t), np.zeros(count), z + radius * np.sin(t)]
    p[:, 1] = y * np.sqrt(np.maximum(1 - p[:, 0] ** 2 - p[:, 2] ** 2, 0))
    return p


def on_sphere(points):
    p = np.asarray(points, float)
    return p / np.linalg.norm(p, axis=1, keepdims=True)


def length(stroke):
    p = np.asarray(stroke.points, float)
    p = np.vstack([p, p[:1]]) if stroke.closed else p
    return float(np.linalg.norm(np.diff(p, axis=0), axis=1).sum())


class GuidesTest(RetoProTest):
    def setUp(self):
        super().setUp()
        if self.skipped():
            return
        self.api, self.gp = addon_module('guides.api'), addon_module('guides.gpencil')
        self.curves, self.exchange = addon_module('guides.curves'), addon_module('core.exchange')
        self.scene = addon_module('core.scene')

    def skipped(self):
        return assets.PACKAGE not in __import__('sys').modules

    # -- helpers --

    def source(self, mesh='sphere', name='Head', matrix=None):
        co, tris = {'sphere': lambda: assets.sphere(5), 'capsule': assets.capsule, 'blob': lambda: assets.blob(5)}[mesh]()
        obj = assets.to_object(name, co, tris)
        if matrix is not None:
            obj.matrix_world = matrix
        self.ctx.view_layer.update()
        self.pick_source(obj)
        return obj

    def look(self, view, target=(0, 0, 0), angle=0.0, tilt=80.0, distance=8.0, frame=None):
        """Aim the viewport. `angle` turns it around z; 0 looks along +y at the front."""
        turn = Quaternion((0, 0, 1), math.radians(angle)) @ Quaternion((1, 0, 0), math.radians(tilt))
        view.region_3d.view_perspective = 'PERSP'
        view.region_3d.view_location = target
        view.region_3d.view_distance = distance
        view.region_3d.view_rotation = (frame @ turn) if frame is not None else turn
        view.region_3d.update()

    def pixel(self, view, point):
        from bpy_extras.view3d_utils import location_3d_to_region_2d
        return location_3d_to_region_2d(view.region, view.region_3d, Vector(point))

    def brush(self, pixels, pressure=1.0, **options):
        samples = [dict(name='', location=(0, 0, 0), mouse=tuple(p), mouse_event=tuple(p), pressure=pressure, size=10,
                        is_start=i == 0, time=i * .01, x_tilt=0, y_tilt=0) for i, p in enumerate(pixels)]
        self.assertEqual(bpy.ops.grease_pencil.brush_stroke('EXEC_DEFAULT', stroke=samples, **options), {'FINISHED'})

    def line(self, view, first, last, count=50, **options):
        """A straight stroke, given by offsets in pixels from the middle of the source."""
        c = self.pixel(view, self.settings.source.object.matrix_world.translation)
        self.brush([(c.x + a, c.y + b) for a, b in np.linspace(first, last, count)], **options)

    def trace(self, view, points, **options):
        self.brush([self.pixel(view, p) for p in points], **options)

    def tool_state(self):
        """Everything that drawing changes and must put back."""
        tools = self.ctx.scene.tool_settings
        reference = tools.gpencil_paint.brush_asset_reference
        layer = self.ctx.view_layer
        state = {path: self.gp._get(self.ctx, path) for path in (*self.gp._DRAW_SETTINGS, self.gp._OFFSET)}
        state.update(brush=reference.relative_asset_identifier, tool=self.gp._tool_id(self.ctx) or 'builtin.brush',
                     mode=self.ctx.mode, active=layer.objects.active and layer.objects.active.name,
                     selected=sorted(o.name for o in self.ctx.selected_objects))
        return state

    def user_settings(self):
        """Values that differ from both Blender's defaults and ours."""
        tools = self.ctx.scene.tool_settings
        tools.gpencil_stroke_placement_view3d = 'CURSOR'
        tools.use_keyframe_insert_auto = tools.use_gpencil_automerge_strokes = True
        tools.gpencil_surface_offset = .25
        tools.gpencil_paint.color_mode = 'VERTEXCOLOR'
        tools.gpencil_sculpt.lock_axis = 'AXIS_X'

    def extract(self, **options):
        return self.api.extract(self.ctx, **{'spacing': SPACING, **options})

    def stored(self, kinds=assets.KINDS):
        return self.gp.read_strokes(self.scene.find_guides(self.ctx), kinds)

    def surface_distance(self, obj, points):
        inverse = obj.matrix_world.inverted()
        worst = 0.0
        for p in np.asarray(points, float):
            hit = obj.closest_point_on_mesh(inverse @ Vector(p))
            worst = max(worst, (obj.matrix_world @ hit[1] - Vector(p)).length)
        return worst

    # -- object and lookups --

    def test_guide_object(self):
        source = self.source()
        self.assertFalse(self.api.has_strokes(self.ctx))
        self.assertIsNone(self.scene.find_guides(self.ctx))
        guides = self.api.ensure(self.ctx)
        self.assertEqual(self.api.ensure(self.ctx), guides, 'created once')
        self.assertEqual(self.scene.find_guides(self.ctx), guides)
        self.assertEqual((guides.type, guides.parent, guides.retopro.role), ('GREASEPENCIL', source, 'GUIDES'))
        self.assertTrue(guides.hide_render)
        self.assertEqual(self.api.counts(self.ctx), dict.fromkeys(assets.KINDS, 0))
        self.assertEqual(self.api.stroke_ids(self.ctx), set())
        self.assertFalse(self.api.is_drawing(self.ctx))
        self.assertEqual(self.extract(), [])
        self.assertEqual(self.api.fingerprint(self.ctx, assets.KINDS), '')
        self.api.finish_drawing(self.ctx)

    def test_without_source(self):
        with self.assertRaises(addon_module('core.job').JobError):
            self.api.ensure(self.ctx)
        self.assertEqual((self.extract(), self.api.loop_radii(self.ctx), self.api.off_centre_loops(self.ctx)), ([], {}, 0))
        self.api.show_adherence(self.ctx, {1: 'partly'})
        self.api.finish_drawing(self.ctx)
        self.assertFalse(bpy.ops.retopro.guides_draw.poll())

    def test_deleted_guides_are_made_again(self):
        self.source()
        self.api.add_stroke(self.ctx, 'FLOW', on_sphere(arc(0, 90, 1)))
        self.delete_like_user(self.scene.find_guides(self.ctx))
        self.assertFalse(self.api.has_strokes(self.ctx))
        self.assertEqual(self.extract(), [])
        self.api.add_stroke(self.ctx, 'LOOP', on_sphere(arc(0, 90, 1)))
        self.assertEqual(self.api.counts(self.ctx), {'FLOW': 0, 'LOOP': 1, 'DENSITY': 0, 'SEAM': 0})

    # -- add_stroke and extract --

    def test_add_and_extract(self):
        matrix = Matrix.Translation((3, -1, 2)) @ Matrix.Rotation(.6, 4, 'Z') @ Matrix.Diagonal((2, 1.5, 2, 1))
        source = self.source(matrix=matrix)
        def world(p):
            return np.array([matrix @ Vector(q) for q in p])
        with self.assert_source_untouched(source):
            flow = self.api.add_stroke(self.ctx, 'FLOW', world(on_sphere(arc(10, 80, 1))), strength=.4, influence=3)
            loop = self.api.add_stroke(self.ctx, 'LOOP', world(ring_xz(0)), closed=True)
            dense = self.api.add_stroke(self.ctx, 'DENSITY', world(on_sphere(arc(100, 160, 1))), density=.35,
                                        radius_world=.3)
            seam = self.api.add_stroke(self.ctx, 'SEAM', world(on_sphere(arc(200, 260, 1))))
            self.assertEqual((flow, loop, dense, seam), (1, 2, 3, 4))
            self.assertEqual(self.api.stroke_ids(self.ctx), {1, 2, 3, 4})
            strokes = self.extract(spacing=.05)
        self.assertEqual([(s.id, s.kind, s.closed, s.mirrored, s.member_ids) for s in strokes], [
            (1, 'FLOW', False, False, (1,)), (2, 'LOOP', True, False, (2,)), (3, 'DENSITY', False, False, (3,)),
            (4, 'SEAM', False, False, (4,))])
        a, b, c, d = strokes
        self.assertAlmostEqual(a.strength, .4, 6)
        self.assertEqual((a.radius, a.radius_in_edges, a.size_multiplier), (3, True, 1))
        self.assertEqual((b.radius, b.radius_in_edges, b.strength), (5, True, 1))
        self.assertEqual((c.radius_in_edges, c.strength), (False, 1))
        self.assertAlmostEqual(c.radius, .3, 5)
        self.assertAlmostEqual(c.size_multiplier, .35, 6)
        self.assertEqual((d.radius, d.radius_in_edges, d.size_multiplier), (0, False, 1))
        for s in strokes:
            self.assertEqual((s.points.dtype, s.normals.dtype), (np.float32, np.float32))
            self.assertLess(self.surface_distance(source, s.points), 1e-4)
            np.testing.assert_allclose(np.linalg.norm(s.normals, axis=1), 1, atol=1e-5)
            self.assertGreater(((s.points - np.array(matrix.translation)) * s.normals).sum(1).min(), 0, 'outward')
            gaps = np.linalg.norm(np.diff(s.points, axis=0), axis=1)
            self.assertLess(gaps.max(), .06)
            self.assertGreater(gaps.min(), .04)
        # guides file: unchanged
        path = self.tmp('g.rpguides')
        self.assertEqual(self.exchange.write_guides(path, strokes), 3)
        for s, r in zip(strokes, self.exchange.read_guides(path), strict=False):
            for name in ('id', 'kind', 'closed', 'mirrored', 'strength', 'radius', 'radius_in_edges', 'size_multiplier'):
                self.assertEqual(getattr(s, name), getattr(r, name), name)
            np.testing.assert_array_equal(s.points, r.points)
            np.testing.assert_array_equal(s.normals, r.normals)

    def test_kinds_hidden_layers_and_frames(self):
        self.source()
        for i, kind in enumerate(assets.KINDS):
            self.api.add_stroke(self.ctx, kind, on_sphere(arc(80 * i, 80 * i + 50, 1)))
        self.settings.guides.show_flow = self.settings.guides.show_seam = False
        guides = self.scene.find_guides(self.ctx)
        self.assertEqual([layer.hide for layer in guides.data.layers], [True, False, False, True])
        for frame in (-5, 0, 50):
            self.ctx.scene.frame_set(frame)
            self.assertEqual([s.kind for s in self.extract()], list(assets.KINDS))
        self.assertEqual([s.kind for s in self.extract(kinds=('SEAM', 'FLOW'))], ['FLOW', 'SEAM'])
        self.assertTrue(self.api.has_strokes(self.ctx, ('SEAM',)))

    def test_mirrored_object_keeps_normals_outward(self):
        self.source(matrix=Matrix.Diagonal((-1, 1, 1, 1)))
        self.api.add_stroke(self.ctx, 'FLOW', on_sphere(arc(0, 90, 1)))
        s, = self.extract()
        self.assertGreater((s.points * s.normals).sum(1).min(), .9)

    def test_few_and_single_points(self):
        self.source()
        self.api.add_stroke(self.ctx, 'FLOW', [(1, 0, 0), (0, 1, 0)])            # a chord through the sphere
        self.api.add_stroke(self.ctx, 'DENSITY', [(0, 0, 1)], radius_world=.2)    # one click
        self.api.add_stroke(self.ctx, 'LOOP', [(0, 0, -1), (.001, 0, -1)])        # an accident
        flow, dab = self.extract()
        self.assertAlmostEqual(length(flow), math.pi / 2, 1)
        self.assertEqual((dab.kind, dab.closed), ('DENSITY', False))
        self.assertGreaterEqual(len(dab.points), 2)
        self.assertLess(np.linalg.norm(dab.points - (0, 0, 1), axis=1).max(), .05)
        for bad in ([], [(math.nan, 0, 0)] * 3):
            with self.assertRaises(ValueError):
                self.api.add_stroke(self.ctx, 'FLOW', bad)
        with self.assertRaises(ValueError):
            self.extract(spacing=0)

    def test_run_off_the_surface_is_cut(self):
        self.source()
        p = on_sphere(arc(0, 120, 1))
        p[40:50] *= 1.5
        self.api.add_stroke(self.ctx, 'FLOW', p)
        strokes = self.extract()
        self.assertEqual([(s.id, s.closed) for s in strokes], [(1, False)] * 2)
        ring = ring_xz(0, radius=.5)
        ring[:12] *= 1.4                                # a closed one opens there, and nowhere else
        self.api.add_stroke(self.ctx, 'SEAM', ring, closed=True)
        seam = self.extract(kinds=('SEAM',))
        self.assertEqual(len(seam), 1)

    def test_moves_with_the_source(self):
        source = self.source()
        self.api.add_stroke(self.ctx, 'FLOW', on_sphere(arc(0, 90, 1)))
        before, key = self.extract()[0], self.api.fingerprint(self.ctx, ('FLOW',))
        source.location = (5, 0, 0)
        after = self.extract()[0]
        np.testing.assert_allclose(after.points, before.points + (5, 0, 0), atol=1e-4)
        self.assertEqual(self.api.fingerprint(self.ctx, ('FLOW',)), key)

    # -- fingerprint, adherence, stamping --

    def test_fingerprint(self):
        self.source()
        key = lambda *kinds: self.api.fingerprint(self.ctx, kinds or assets.KINDS)
        self.settings.guides.mirror_x = True
        self.assertEqual(key(), '')
        self.settings.guides.mirror_x = False
        self.api.add_stroke(self.ctx, 'FLOW', on_sphere(arc(0, 90, 1)))
        first = key()
        self.assertTrue(first)
        self.assertEqual(key('SEAM'), '')
        self.extract()
        self.api.show_adherence(self.ctx, {1: 'not_followed'})
        self.settings.guides.strength = .3              # for new strokes only
        self.assertEqual(key(), first)
        self.settings.guides.mirror_x = True
        self.assertNotEqual(key(), first)
        self.settings.guides.mirror_x = False
        self.api.add_stroke(self.ctx, 'SEAM', on_sphere(arc(0, 90, 1)))
        self.assertEqual(key('FLOW'), first)
        self.assertNotEqual(key(), first)
        path = self.tmp('f.blend')
        bpy.ops.wm.save_as_mainfile(filepath=path)
        bpy.ops.wm.open_mainfile(filepath=path)
        self.assertEqual(key('FLOW'), first)

    def test_adherence(self):
        self.source()
        for i in range(3):
            self.api.add_stroke(self.ctx, 'FLOW', on_sphere(arc(90 * i, 90 * i + 60, 1, count=10)))
        guides = self.scene.find_guides(self.ctx)
        drawing = guides.data.layers['Flow'].frames[0].drawing
        def colors():
            return [tuple(round(c, 3) for c in guides.data.materials[s.material_index].grease_pencil.color)
                    for s in drawing.strokes]
        self.api.show_adherence(self.ctx, {})
        self.assertEqual(len(guides.data.materials), 4)
        blue, half, magenta = (0, .55, 1, 1), (.5, .275, .9, 1), (1, 0, .8, 1)
        self.assertEqual(colors(), [blue] * 3)
        self.api.show_adherence(self.ctx, {1: 'followed', 2: 'partly', 3: 'not_followed', 9: 'partly'})
        self.assertEqual(colors(), [blue, half, magenta])
        self.assertEqual(self.api.counts(self.ctx)['FLOW'], 3, 'they are still flow strokes')
        self.assertEqual([s.kind for s in self.extract()], ['FLOW'] * 3)
        self.settings.guides.active_kind = 'LOOP'
        self.settings.guides.active_kind = 'FLOW'
        self.assertEqual(guides.active_material_index, 0, 'new strokes are blue')
        self.api.show_adherence(self.ctx, {1: 'not_followed'})
        self.assertEqual(colors(), [magenta, blue, blue])
        self.api.show_adherence(self.ctx, {})
        self.assertEqual(colors(), [blue] * 3)

    def test_stamp(self):
        self.source()
        guides = self.api.ensure(self.ctx)
        drawing = guides.data.layers['Flow'].frames[0].drawing
        self.api.add_stroke(self.ctx, 'FLOW', on_sphere(arc(0, 60, 1, count=5)), strength=.2)
        drawing.add_strokes([3, 3])                     # as the brush does: no id, all values 0
        for s in drawing.strokes[1:]:
            for i, p in enumerate(s.points):
                p.position = on_sphere(arc(100, 140, 1, count=3))[i]
        self.gp.stamp(guides, .7, 4, .5)
        ids = drawing.attributes['retopro_id'].data
        self.assertEqual([i.value for i in ids], [1, 2, 3])
        ids[2].value = 1                                # a copy of the first
        drawing.attributes['retopro_strength'].data[2].value = .2
        self.gp.stamp(guides, .9, 9, .9)
        self.assertEqual([i.value for i in ids], [1, 2, 4])
        self.assertEqual([round(s.strength, 4) for s in self.stored()], [.2, .7, .2])
        self.assertEqual([s.influence for s in self.stored()], [5, 4, 4])
        self.assertEqual(self.api.add_stroke(self.ctx, 'SEAM', on_sphere(arc(0, 60, 1))), 5)

    # -- joining --

    def joined(self, mesh, *parts, kind='LOOP', **options):
        self.source(mesh)
        for p in parts:
            self.api.add_stroke(self.ctx, kind, p)
        return self.extract(kinds=(kind,), **options)

    def assert_ring(self, strokes, ids, total=math.pi):
        self.assertEqual([(s.closed, s.member_ids, s.id) for s in strokes], [(True, ids, ids[0])])
        self.assertAlmostEqual(length(strokes[0]), total, delta=.03 * total)
        self.assertGreaterEqual(len(strokes[0].points), 24)

    def test_join_halves_with_gaps(self):
        self.assert_ring(self.joined('capsule', arc(18, 162), arc(198, 342)), (1, 2))

    def test_join_noisy_halves_in_opposite_directions(self):
        noise = np.random.default_rng(0).normal(0, .004, (2, 90))
        first, second = arc(5, 175), arc(355, 185, z=.32)
        first[:, 2] += noise[0]
        second[:, 2] += noise[1]
        self.assert_ring(self.joined('capsule', first, second), (1, 2))

    def test_join_overlapping_halves(self):
        self.assert_ring(self.joined('capsule', arc(-10, 190), arc(170, 370, z=.32), kind='SEAM'), (1, 2))

    def test_join_thirds(self):
        self.assert_ring(self.joined('capsule', arc(0, 130), arc(235, 125), arc(240, 352)), (1, 2, 3))

    def test_join_takes_values_of_the_longest(self):
        self.source('capsule')
        self.api.add_stroke(self.ctx, 'LOOP', arc(10, 150), strength=.25, influence=2)
        self.api.add_stroke(self.ctx, 'LOOP', arc(170, 350), strength=.5, influence=4)
        s, = self.extract()
        self.assertEqual((s.id, s.member_ids, s.strength, s.radius), (1, (1, 2), .5, 4))

    def test_single_sloppy_rings_close(self):
        for first, last in ((0, 345), (0, 359.9), (0, 385)):
            with self.subTest(last=last):
                self.setUp_scene()
                self.assert_ring(self.joined('capsule', arc(first, last)), (1,))

    def setUp_scene(self):
        bpy.ops.wm.read_homefile(use_factory_startup=True, use_empty=True)

    def test_stay_apart(self):
        x = np.linspace(-.2, .2, 40)
        def front(x, z):
            return on_sphere(np.c_[x, -np.ones(len(x)), z])
        brow = np.linspace(.08, .3, 40)
        cases = {
            'nested arcs': ('capsule', [arc(20, 160, z=0), arc(20, 160, z=.07)]),
            'two brows': ('sphere', [front(brow, .05 * np.sin(np.linspace(0, 3, 40))),
                                     front(-brow, .05 * np.sin(np.linspace(0, 3, 40)))]),
            'eye lines side by side': ('sphere', [front(-.25 + .15 * np.cos(np.linspace(.2, 2.94, 40)),
                                                        .15 * np.sin(np.linspace(.2, 2.94, 40))),
                                                  front(.25 + .15 * np.cos(np.linspace(.2, 2.94, 40)),
                                                        .15 * np.sin(np.linspace(.2, 2.94, 40)))]),
            'lips with sharp corners': ('sphere', [front(x, .06 * (1 - (x / .2) ** 2)),
                                                   front(x, -.06 * (1 - (x / .2) ** 2))]),
            'eyelids seen from the side': ('sphere', [front(x, .1 + 0 * x), front(x, -.1 + 0 * x)]),
            'a C shape': ('capsule', [arc(0, 270)]),
        }
        for name, (mesh, parts) in cases.items():
            with self.subTest(name):
                self.setUp_scene()
                strokes = self.joined(mesh, *parts)
                self.assertEqual([(s.closed, s.member_ids) for s in strokes],
                                 [(False, (i + 1,)) for i in range(len(parts))])

    def test_full_lips_join(self):
        x = np.linspace(-.2, .2, 40)
        lip = lambda k: on_sphere(np.c_[x, -np.ones(40), k * (1 - (x / .2) ** 2)])
        s, = self.joined('sphere', lip(.2), lip(-.2))
        self.assertEqual((s.closed, s.member_ids), (True, (1, 2)))

    def test_two_wrists_give_two_rings(self):
        """Without a surface: four halves around two parallel limbs."""
        Line = self.curves.Line
        lines = [Line(self.curves.resample(arc(a, b, .2, centre=(x, 0)), SPACING), ids=(i,), longest=1.0)
                 for i, (a, b, x) in enumerate(((0, 180, 0), (180, 360, 0), (0, 180, 1), (180, 360, 1)), 1)]
        result = self.curves.join(lines, SPACING, 4.24, .25)
        self.assertEqual([(line.ids, line.closed) for line in result], [((1, 2), True), ((3, 4), True)])

    def test_flow_and_other_kinds_do_not_join(self):
        self.source('capsule')
        for kind, part in (('FLOW', arc(18, 162)), ('FLOW', arc(198, 342)), ('LOOP', arc(18, 162, z=0)),
                           ('SEAM', arc(198, 342, z=0))):
            self.api.add_stroke(self.ctx, kind, part)
        self.assertEqual([(s.kind, s.closed) for s in self.extract()],
                         [('FLOW', False), ('FLOW', False), ('LOOP', False), ('SEAM', False)])

    # -- the Ring Close Gap --

    def halves(self, gap, tilt=0.0):
        """Two halves of a great circle of the unit sphere. `gap` between their ends is a share of the diagonal."""
        short = math.degrees(math.asin(gap * math.sqrt(12) / 2))
        turn = np.array(Matrix.Rotation(math.radians(tilt), 3, 'Y'))
        return [arc(first + short, first + 180 - short, 1, 0) @ turn.T for first in (0, 180)]

    def groups(self, **options):
        return [(s.closed, s.member_ids) for s in self.extract(kinds=('LOOP', 'SEAM'), **options)]

    def test_ring_gap_property(self):
        rna = self.settings.guides.bl_rna.properties['ring_gap']
        self.assertEqual((rna.name, rna.type), ('Ring Close Gap', 'FLOAT'))
        for name, value in dict(default=.25, hard_min=0, hard_max=1, soft_min=.05, soft_max=.5).items():
            self.assertAlmostEqual(getattr(rna, name), value, 6, name)
        self.assertAlmostEqual(self.settings.guides.ring_gap, .25, 6)

    def test_ring_gap_limits_the_gap(self):
        apart, ring = [(False, (1,)), (False, (2,))], [(True, (1, 2))]
        for gap, setting, expected in ((.2, None, ring), (.2, .1, apart), (.09, .1, ring), (.11, .1, apart),
                                       (.24, None, ring), (.26, None, apart), (.07, .05, apart)):
            for kind in ('LOOP', 'SEAM'):
                with self.subTest(gap=gap, setting=setting, kind=kind):
                    self.setUp_scene()
                    if setting is not None:
                        self.settings.guides.ring_gap = setting
                    self.joined('sphere', *self.halves(gap), kind=kind)
                    self.assertEqual(self.groups(), expected)

    def test_ring_gap_keeps_the_limit_by_length(self):
        """Ends 45 degrees short leave a gap of 0.71 and strokes of 0.79, so 0.6 of the length is 0.47."""
        self.settings.guides.ring_gap = 1
        self.assertEqual(len(self.joined('capsule', arc(45, 135), arc(225, 315))), 2)

    def test_ring_gap_zero_joins_nothing(self):
        x = np.linspace(-.2, .2, 40)
        lip = lambda k: on_sphere(np.c_[x, -np.ones(40), k * (1 - (x / .2) ** 2)])
        for name, mesh, parts in (('gaps', 'capsule', [arc(18, 162), arc(198, 342)]),
                                  ('touching', 'capsule', [arc(1, 179), arc(181, 359)]),
                                  ('overlap', 'capsule', [arc(-10, 190), arc(170, 370, z=.32)]),
                                  ('same ends', 'sphere', [lip(.2), lip(-.2)])):
            with self.subTest(name):
                self.setUp_scene()
                self.assertEqual(len(self.joined(mesh, *parts)), 1, 'joined at the default')
                self.settings.guides.ring_gap = 0
                self.assertEqual(self.groups(), [(False, (1,)), (False, (2,))])

    def test_ring_gap_zero_still_closes_one_stroke(self):
        self.settings.guides.ring_gap = 0
        self.assert_ring(self.joined('capsule', arc(0, 345)), (1,))
        self.setUp_scene()
        self.settings.guides.ring_gap = 0
        t = np.radians(np.linspace(-88, 88, 80))
        self.joined('sphere', on_sphere(np.c_[.4 * np.cos(t), np.full(80, -1.), .4 * np.sin(t)]))
        self.assertEqual(self.groups(mirror=True), [(True, (1,))], 'with its own mirrored copy')

    def test_ring_gap_changes_the_fingerprint(self):
        self.source()
        key = lambda *kinds: self.api.fingerprint(self.ctx, kinds)
        self.api.add_stroke(self.ctx, 'FLOW', on_sphere(arc(0, 90, 1)))
        flow = key('FLOW', 'LOOP', 'DENSITY')
        self.settings.guides.ring_gap = .1
        self.assertEqual(key('FLOW', 'LOOP', 'DENSITY'), flow, 'nothing here can be joined')
        for kind in ('LOOP', 'SEAM'):
            self.api.add_stroke(self.ctx, kind, on_sphere(arc(100, 190, 1)))
            seen = set()
            for value in (.1, .25, 0):
                self.settings.guides.ring_gap = value
                seen.add(key(kind))
            self.assertEqual(len(seen), 3)
            self.settings.guides.ring_gap = .1
            self.assertIn(key(kind), seen, 'the same value gives the same key again')
        self.assertEqual(key('FLOW'), flow)

    def test_ring_gap_reaches_radii_and_the_off_centre_count(self):
        self.source()
        self.settings.guides.mirror_x = True
        for part in self.halves(.2, tilt=30):
            self.api.add_stroke(self.ctx, 'LOOP', part)
        self.api.update_off_centre(self.ctx)
        self.assertEqual((list(self.api.loop_radii(self.ctx)), self.api.off_centre_loops(self.ctx)), ([1], 1))
        timers = bpy.app.timers
        for value, expected in ((.1, ([], 0)), (.25, ([1], 1))):
            self.settings.guides.ring_gap = value
            self.assertTrue(timers.is_registered(self.api._count_later))
            self.api._count_later()                     # no event loop here
            self.assertEqual(self.api.off_centre_loops(self.ctx), expected[1])
            self.assertEqual(list(self.api.loop_radii(self.ctx)), expected[0])
        self.api.cancel_count()
        self.assertFalse(timers.is_registered(self.api._count_later))

    # -- mirroring --

    def test_mirror_crossing_flow(self):
        """80% of the line is at negative x, yet all of it arrives at positive x."""
        source = self.source()
        t = np.linspace(0, 1, 200)
        self.api.add_stroke(self.ctx, 'FLOW', on_sphere(np.c_[-.8 + t, np.full(200, -1.), .6 * t]))
        plain, = self.extract()
        self.assertFalse(plain.mirrored)
        self.settings.guides.mirror_x = True
        strokes = self.extract()
        np.testing.assert_array_equal(strokes[0].points, plain.points, 'the original is not split')
        self.assertTrue(all(s.mirrored and s.id == 1 and s.member_ids == (1,) for s in strokes[1:]))
        def positive(s):
            p = s.points[s.points[:, 0] >= 0]
            return float(np.linalg.norm(np.diff(p, axis=0), axis=1).sum()) if len(p) > 1 else 0
        self.assertAlmostEqual(sum(map(positive, strokes)), length(plain), delta=.06)
        self.assertEqual(len(self.extract(mirror=False)), 1)
        self.settings.guides.mirror_x = False
        self.settings.generate.symmetry_x = True
        self.assertEqual(len(self.extract()), len(strokes), 'the symmetry of Generate mirrors as well')
        for s in strokes:
            self.assertLess(self.surface_distance(source, s.points), 1e-4)

    def test_mirror_leaves_out_duplicates(self):
        self.source()
        self.settings.guides.mirror_x = True
        t = np.linspace(-.6, .6, 80)
        self.api.add_stroke(self.ctx, 'LOOP', ring_xz(.01, radius=.4), closed=True)          # centred, nearly
        self.api.add_stroke(self.ctx, 'SEAM', on_sphere(np.c_[.03 * np.sin(20 * t), np.ones(80), t]))   # centre line
        self.api.add_stroke(self.ctx, 'FLOW', on_sphere(np.c_[t, np.zeros(80), np.ones(80)]))           # symmetric
        self.assertEqual([(s.kind, s.closed, s.mirrored) for s in self.extract()],
                         [('FLOW', False, False), ('LOOP', True, False), ('SEAM', False, False)])
        self.assertEqual(self.api.off_centre_loops(self.ctx), 0)

    def test_mirror_of_density_covers_all_that_was_painted(self):
        """Painted on both sides, but further on one: the rest needs its mirrored copy too, or with symmetry the engine
        would cut it away unseen. Overlapping paint is no conflict, so for Density only a full duplicate is left out;
        two Flow lines beside each other would fight, so there the copy is still left out."""
        self.source()
        self.settings.generate.symmetry_x = True
        long, short = np.linspace(-.6, .6, 120), np.linspace(-.6, .3, 90)
        for kind, wanted in (('DENSITY', 3), ('FLOW', 2)):
            self.api.clear(self.ctx, 'ALL')
            self.api.add_stroke(self.ctx, kind, on_sphere(np.c_[np.full(120, -.4), -np.ones(120), long]))
            self.api.add_stroke(self.ctx, kind, on_sphere(np.c_[np.full(90, .4), -np.ones(90), short]))
            strokes = self.extract()
            self.assertEqual(len(strokes), wanted, kind)
            if kind == 'DENSITY':
                kept = np.concatenate([s.points for s in strokes if s.points[:, 0].mean() > 0])
                painted = strokes[0].points * (-1, 1, 1)
                self.assertLess(np.linalg.norm(painted[:, None] - kept[None], axis=2).min(1).max(), SPACING)
        self.api.clear(self.ctx, 'ALL')                         # the same on both sides: still no copies
        for x in (-.4, .4):
            self.api.add_stroke(self.ctx, 'DENSITY', on_sphere(np.c_[np.full(120, x), -np.ones(120), long]))
        self.assertEqual(len(self.extract()), 2)

    def test_mirror_eyes(self):
        self.source()
        self.settings.guides.mirror_x = True
        self.api.add_stroke(self.ctx, 'LOOP', ring_xz(.4, radius=.15), closed=True)
        one, two = self.extract()
        self.assertEqual((one.closed, two.closed, two.mirrored), (True, True, True))
        np.testing.assert_allclose(two.points.mean(0), one.points.mean(0) * (-1, 1, 1), atol=.005)
        self.api.add_stroke(self.ctx, 'LOOP', ring_xz(-.41, radius=.155), closed=True)        # the other one by hand
        self.assertEqual([(s.id, s.mirrored) for s in self.extract()], [(1, False), (2, False)])

    def test_mirror_half_ring_becomes_a_ring(self):
        self.source()
        self.settings.guides.mirror_x = True
        t = np.radians(np.linspace(-88, 88, 80))
        half = on_sphere(np.c_[.4 * np.cos(t), np.full(80, -1.), .4 * np.sin(t)])
        self.api.add_stroke(self.ctx, 'LOOP', half)
        s, = self.extract()
        self.assertEqual((s.closed, s.mirrored, s.member_ids), (True, False, (1,)))
        self.assertAlmostEqual(float(s.points[:, 0].min()), -float(s.points[:, 0].max()), 2)
        self.assertEqual(self.api.off_centre_loops(self.ctx), 0)
        self.assertEqual(list(self.api.loop_radii(self.ctx)), [1])

    def test_off_centre_loop(self):
        self.source()
        self.api.add_stroke(self.ctx, 'LOOP', ring_xz(.15), closed=True)
        self.api.update_off_centre(self.ctx)
        self.assertEqual(self.api.off_centre_loops(self.ctx), 0, 'nothing is mirrored')
        self.settings.guides.mirror_x = True
        self.assertEqual(self.api.off_centre_loops(self.ctx), 1)
        self.assertEqual([s.mirrored for s in self.extract()], [False], 'no second ring')
        self.settings.wizard.step, self.settings.wizard.furthest = 'GUIDES', 1
        self.assertIn('A loop crosses the mirror plane off-centre', screen_text(self.draw_wizard()))
        self.api.clear(self.ctx, 'LOOP')
        self.assertEqual(self.api.off_centre_loops(self.ctx), 0)

    def test_mirror_uses_the_axis_of_the_source(self):
        matrix = Matrix.Translation((3, 1, 0)) @ Matrix.Rotation(math.radians(90), 4, 'Z')
        self.source(matrix=matrix)
        local = ring_xz(.4, radius=.15)
        self.api.add_stroke(self.ctx, 'LOOP', [matrix @ Vector(p) for p in local], closed=True)
        self.settings.guides.mirror_x = True
        copy = self.extract()[1]
        centre = matrix.inverted() @ Vector(copy.points.mean(0).tolist())
        self.assertAlmostEqual(centre.x, -.4, 1)

    def test_loop_radii(self):
        self.source('capsule')
        self.api.add_stroke(self.ctx, 'LOOP', arc(18, 162))
        self.api.add_stroke(self.ctx, 'LOOP', arc(198, 342))
        self.api.add_stroke(self.ctx, 'LOOP', arc(0, 90, z=-.6))
        radii = self.api.loop_radii(self.ctx)
        self.assertEqual(list(radii), [1])
        self.assertAlmostEqual(radii[1], .5, 1)

    # -- Blender's brush --

    def test_draw_all_kinds_with_the_brush(self):
        matrix = Matrix.Translation((3, -1, 2)) @ Matrix.Rotation(.6, 4, 'Z') @ Matrix.Diagonal((2, 1.5, 2, 1))
        source = self.source('blob', matrix=matrix)
        diagonal = self.scene.world_diagonal(source)
        with self.assert_source_untouched(source), self.assert_preferences_untouched(), self.viewport() as view:
            self.look(view, matrix.translation, frame=matrix.to_quaternion())
            for i, kind in enumerate(assets.KINDS):
                self.assertEqual(bpy.ops.retopro.guides_draw(kind=kind), {'FINISHED'})
                self.assertEqual((self.ctx.mode, self.settings.guides.active_kind), ('PAINT_GREASE_PENCIL', kind))
                self.line(view, (-60, 70 - 40 * i), (60, 70 - 40 * i), pressure=.2 + .2 * i)
            self.assertTrue(self.api.is_drawing(self.ctx))
            self.assertEqual(self.api.counts(self.ctx), dict.fromkeys(assets.KINDS, 1))
            self.assertEqual(bpy.ops.retopro.guides_finish(), {'FINISHED'})
        self.assertFalse(self.api.is_drawing(self.ctx))
        self.assertEqual(self.api.stroke_ids(self.ctx), {1, 2, 3, 4})
        guides = self.scene.find_guides(self.ctx)
        for layer in guides.data.layers:
            stroke, = layer.frames[0].drawing.strokes
            self.assertFalse(stroke.hide_stroke, 'visible')
            self.assertGreater(len(stroke.points), 40)
            self.assertAlmostEqual(min(p.opacity for p in stroke.points), 1, 5, 'pressure does not count')
        for s in self.stored():
            width = .06 if s.kind == 'DENSITY' else .006
            self.assertAlmostEqual(s.radius / diagonal, width, delta=.05 * width, msg=s.kind)
            self.assertLess(self.surface_distance(source, s.points), .02 * diagonal)
        strokes = self.extract(spacing=.05)
        self.assertEqual([s.kind for s in strokes], list(assets.KINDS))
        self.assertAlmostEqual(strokes[2].radius / diagonal, .06, delta=.003)

    def test_stamping_while_drawing(self):
        self.source()
        with self.viewport() as view:
            self.look(view)
            bpy.ops.retopro.guides_draw(kind='FLOW')
            self.line(view, (-60, 60), (60, 60))
            self.settings.guides.strength = .4
            self.line(view, (-60, 30), (60, 30))
            self.settings.guides.influence = 2
            self.line(view, (-60, 0), (60, 0))
            self.settings.guides.active_kind = 'DENSITY'
            self.line(view, (-60, -30), (60, -30))
            self.settings.guides.density = .25
            self.settings.guides.density_radius = .1
            self.line(view, (-60, -60), (60, -60))
            bpy.ops.retopro.guides_finish()
        self.assertEqual([(s.kind, round(s.strength, 4), s.influence, s.density) for s in self.stored()], [
            ('FLOW', 1, 5, .5), ('FLOW', .4, 5, .5), ('FLOW', .4, 2, .5), ('DENSITY', 1, 2, .5), ('DENSITY', 1, 2, .25)])
        radii = [s.radius for s in self.stored(('DENSITY',))]
        self.assertAlmostEqual(radii[1] / radii[0], .1 / .06, 1)

    def test_occluder_and_silhouette(self):
        source = self.source()
        with self.viewport() as view:
            self.look(view)
            bpy.ops.mesh.primitive_plane_add(size=6, location=(0, -4, .7),
                                             rotation=view.region_3d.view_rotation.to_euler())
            bpy.ops.retopro.guides_draw(kind='FLOW')
            self.line(view, (-60, 20), (60, 20))
            self.line(view, (0, -20), (500, -20))           # far beyond the edge
            bpy.ops.retopro.guides_finish()
        first, second = self.stored()
        self.assertLess(self.surface_distance(source, first.points), .05, 'the plane in front does not catch it')
        self.assertGreater(self.surface_distance(source, second.points), .5)
        strokes = self.extract()
        self.assertEqual({s.id for s in strokes}, {1, 2})
        for s in strokes:
            self.assertLess(np.linalg.norm(np.diff(s.points, axis=0), axis=1).max(), .04)

    def test_erase(self):
        self.source()
        with self.viewport() as view:
            self.look(view)
            bpy.ops.retopro.guides_draw(kind='FLOW')
            self.settings.guides.strength = .3
            self.line(view, (-180, 0), (180, 0), count=100)
            bpy.ops.retopro.guides_erase()
            self.assertTrue(self.api.is_erasing(self.ctx))
            self.line(view, (0, -80), (0, 80))
            self.assertEqual(len(self.stored()), 2, 'cut in two')
            self.settings.wizard.step, self.settings.wizard.furthest = 'GUIDES', 1
            self.assertIn('also cuts strokes that are hidden', screen_text(self.draw_wizard()))
            bpy.ops.retopro.guides_erase()
            self.assertFalse(self.api.is_erasing(self.ctx))
            self.assertEqual(self.ctx.tool_settings.gpencil_paint.brush.name, 'RetoPro Marker')
            self.line(view, (-100, -80), (-100, 80), brush_toggle='ERASE')        # Ctrl-drag
            self.assertEqual(len(self.stored()), 3)
            bpy.ops.retopro.guides_finish()
        self.assertEqual(len(self.api.stroke_ids(self.ctx)), 3, 'every piece has its own id')
        self.assertEqual({round(s.strength, 4) for s in self.stored()}, {.3})

    def test_clear(self):
        self.source()
        for kind in ('FLOW', 'LOOP', 'LOOP'):
            self.api.add_stroke(self.ctx, kind, on_sphere(arc(0, 90, 1)))
        self.assertEqual(bpy.ops.retopro.guides_clear(kind='LOOP'), {'FINISHED'})
        self.assertEqual(self.api.counts(self.ctx), {'FLOW': 1, 'LOOP': 0, 'DENSITY': 0, 'SEAM': 0})
        with self.viewport():
            bpy.ops.retopro.guides_draw(kind='FLOW')
            bpy.ops.retopro.guides_finish()
            self.assertIn('RetoPro Marker', bpy.data.brushes)
            bpy.ops.retopro.guides_clear()
        self.assertFalse(self.api.has_strokes(self.ctx))
        self.assertNotIn('RetoPro Marker', bpy.data.brushes)
        self.assertEqual(self.api.add_stroke(self.ctx, 'FLOW', on_sphere(arc(0, 90, 1))), 4, 'ids are not used twice')

    def test_two_views_of_a_limb_give_one_ring(self):
        """At several zoom levels. On a limb below about 200 pixels Blender's brush ends so far before the silhouette
        that the gap can be above a tenth of the diagonal."""
        for distance, end in ((12, 88), (8, 80), (5, 88), (3, 80), (2, 80)):
            with self.subTest(distance=distance):
                self.setUp_scene()
                self.source('capsule')
                with self.viewport() as view:
                    bpy.ops.retopro.guides_draw(kind='LOOP')
                    for angle in (0, 180):
                        self.look(view, angle=angle, tilt=90, distance=distance)
                        self.trace(view, arc(-end + angle - 90, end + angle - 90, z=.3, count=60))
                    bpy.ops.retopro.guides_finish()
                strokes = self.extract()
                self.assertEqual([(s.closed, s.member_ids) for s in strokes], [(True, (1, 2))])
                self.assertAlmostEqual(length(strokes[0]), math.pi, delta=.1)
                self.assertLess(np.ptp(strokes[0].points[:, 2]), .1)

    def test_a_source_that_cannot_be_drawn_on(self):
        """The strokes would miss the surface, and Blender would say nothing."""
        for case, text in (('locked', 'cannot be selected'), ('hidden', 'hidden by its collection'),
                           ('excluded', 'not in the current view layer')):
            with self.subTest(case):
                self.setUp_scene()
                source = self.source()
                folder = bpy.data.collections.new('Folder')
                root = self.ctx.scene.collection
                root.children.link(folder)
                folder.objects.link(source)
                root.objects.unlink(source)
                source.hide_select = case == 'locked'
                self.ctx.view_layer.layer_collection.children['Folder'].hide_viewport = case == 'hidden'
                self.ctx.view_layer.layer_collection.children['Folder'].exclude = case == 'excluded'
                self.ctx.view_layer.update()
                with self.viewport():
                    before = self.tool_state()
                    with self.assertRaisesRegex(RuntimeError, text):
                        bpy.ops.retopro.guides_draw(kind='FLOW')
                    self.assertEqual(self.runtime.message[0], 'ERROR')
                    self.assertIn(text, self.runtime.message[1])
                    self.assert_restored(before)

    # -- sessions --

    def begin(self, view, kind='FLOW'):
        """The user's own settings, an active object in Sculpt Mode, then Draw."""
        source = self.source()
        self.user_settings()
        self.ctx.view_layer.objects.active = source
        source.select_set(True)
        self.look(view)
        before = self.tool_state()
        self.assertEqual(bpy.ops.retopro.guides_draw(kind=kind), {'FINISHED'})
        self.assertNotEqual(self.tool_state(), before)
        self.assertTrue(self.api.ready_to_draw(self.ctx))
        self.assertEqual(json.loads(self.settings.guides.session_json), self.runtime.drawing)
        return before

    def assert_restored(self, before):
        self.assertEqual(self.tool_state(), before)
        self.assertFalse(self.api.is_drawing(self.ctx))
        self.assertEqual((self.runtime.drawing, self.settings.guides.session_json), (None, ''))
        self.assertNotIn('RetoPro Temporary', bpy.data.grease_pencils)

    def test_finish_restores(self):
        with self.viewport() as view, self.assert_preferences_untouched():
            before = self.begin(view)
            self.line(view, (-60, 0), (60, 0))
            bpy.ops.retopro.guides_draw(kind='DENSITY')             # does not record our own settings as the user's
            bpy.ops.retopro.guides_erase()
            self.api.finish_drawing(self.ctx)
            self.assert_restored(before)
            self.api.finish_drawing(self.ctx)
            self.assert_restored(before)

    def test_finish_restores_sculpt_mode_and_brush(self):
        with self.viewport() as view:
            guides = bpy.data.objects.new('Mine', bpy.data.grease_pencils.new('Mine'))
            self.ctx.scene.collection.objects.link(guides)
            self.ctx.view_layer.objects.active = guides
            bpy.ops.object.mode_set(mode='PAINT_GREASE_PENCIL')
            bpy.ops.brush.asset_activate(asset_library_type='ESSENTIALS', relative_asset_identifier=
                                         'brushes/essentials_brushes-gp_draw.blend/Brush/Ink Pen')
            bpy.ops.object.mode_set(mode='OBJECT')
            source = self.source()
            self.ctx.view_layer.objects.active = source
            bpy.ops.object.mode_set(mode='SCULPT')
            before = self.tool_state()
            self.assertIn('Ink Pen', before['brush'])
            bpy.ops.retopro.guides_draw(kind='LOOP')
            self.line(view, (-60, 0), (60, 0))
            self.api.finish_drawing(self.ctx)
            self.assert_restored(before)
            self.assertEqual(source.mode, 'SCULPT')

    def test_finish_after_leaving_by_hand(self):
        with self.viewport() as view:
            before = self.begin(view)
            self.line(view, (-60, 0), (60, 0))
            bpy.ops.object.mode_set(mode='OBJECT')
            self.assertTrue(self.api.is_drawing(self.ctx))
            self.assertFalse(self.api.ready_to_draw(self.ctx))
            self.api.finish_drawing(self.ctx)
            self.assert_restored(before)
            self.assertEqual(self.api.stroke_ids(self.ctx), {1})

    def test_finish_after_moving_on_by_hand(self):
        with self.viewport() as view:
            before = self.begin(view)
            bpy.ops.object.mode_set(mode='OBJECT')
            bpy.ops.mesh.primitive_cube_add()
            bpy.ops.object.mode_set(mode='EDIT')
            self.api.finish_drawing(self.ctx)
            after = self.tool_state()
            self.assertEqual((after['mode'], after['active'], after['selected']), ('EDIT_MESH', 'Cube', ['Cube']))
            self.assertEqual({k: after[k] for k in self.gp._DRAW_SETTINGS}, {k: before[k] for k in self.gp._DRAW_SETTINGS})
            self.assertFalse(self.api.is_drawing(self.ctx))

    def test_finish_after_deleting_the_guides(self):
        with self.viewport() as view:
            before = self.begin(view)
            bpy.ops.object.mode_set(mode='OBJECT')
            self.delete_like_user(self.scene.find_guides(self.ctx))
            self.api.finish_drawing(self.ctx)
            after = self.tool_state()
            for key in (*self.gp._DRAW_SETTINGS, 'brush', 'mode'):
                self.assertEqual(after[key], before[key], key)

    def test_finish_when_the_source_is_gone(self):
        """Taken out of the scene in the Outliner, which works in draw mode as well."""
        with self.viewport() as view:
            self.source(name='Other')
            before = {**self.begin(view), 'active': None, 'selected': []}
            self.line(view, (-60, 0), (60, 0))
            self.ctx.scene.collection.objects.unlink(self.settings.source.object)
            self.api.finish_drawing(self.ctx)
            self.assert_restored(before)

    def test_another_source_while_drawing(self):
        for draw_on in (False, True):
            self.setUp_scene()
            with self.subTest(draw_on=draw_on), self.viewport() as view:
                second = self.source(name='Second')
                before = self.begin(view)
                self.line(view, (-60, 0), (60, 0))
                first = self.settings.source.object
                self.settings.source.object = second
                if draw_on:
                    bpy.ops.retopro.guides_draw(kind='FLOW')
                    self.assertEqual(self.ctx.view_layer.objects.active, self.scene.find_guides(self.ctx, second))
                self.api.finish_drawing(self.ctx)
                self.assert_restored(before)
                self.assertEqual(self.gp.count_strokes(self.scene.find_guides(self.ctx, first))['FLOW'], 1)

    def test_finish_after_reload_while_drawing(self):
        path = self.tmp('drawing.blend')
        with self.viewport() as view:
            before = self.begin(view, 'LOOP')
            self.line(view, (-60, 0), (60, 0))
            bpy.ops.wm.save_as_mainfile(filepath=path)
        bpy.ops.wm.open_mainfile(filepath=path)
        self.assertIsNone(self.runtime.drawing)
        self.assertTrue(self.api.is_drawing(self.ctx))
        with self.viewport() as view:
            self.assertEqual(self.ctx.mode, 'PAINT_GREASE_PENCIL')
            self.line(view, (-60, 30), (60, 30))
            self.api.finish_drawing(self.ctx)
            self.assert_restored(before)
        self.assertEqual([s.kind for s in self.extract()], ['LOOP', 'LOOP'])

    def test_save_and_reload(self):
        self.source()
        self.settings.guides.mirror_x = True
        self.api.add_stroke(self.ctx, 'FLOW', on_sphere(arc(-60, 40, 1)), strength=.3)
        self.api.add_stroke(self.ctx, 'DENSITY', on_sphere(arc(100, 130, 1)), density=.4)
        before = self.extract()
        path = self.tmp('saved.blend')
        bpy.ops.wm.save_as_mainfile(filepath=path)
        bpy.ops.wm.open_mainfile(filepath=path)
        after = self.extract()
        self.assertEqual(len(before), len(after))
        for a, b in zip(before, after):
            self.assertEqual((a.id, a.kind, a.strength, a.radius, a.size_multiplier, a.mirrored),
                             (b.id, b.kind, b.strength, b.radius, b.size_multiplier, b.mirrored))
            np.testing.assert_array_equal(a.points, b.points)

    def test_undo(self):
        self.ctx.preferences.edit.use_global_undo = True
        with self.viewport() as view:
            source = self.source()
            self.user_settings()
            self.ctx.view_layer.objects.active = source
            before = self.tool_state()
            bpy.ops.ed.undo_push(message='before')
            bpy.ops.retopro.guides_draw(kind='FLOW')
            bpy.ops.ed.undo_push(message='draw')
            self.look(view)
            for y in (0, 30):
                self.line(view, (-60, y), (60, y))
                bpy.ops.ed.undo_push(message='stroke')
            self.assertEqual(self.api.counts(self.ctx)['FLOW'], 2)
            bpy.ops.ed.undo()
            self.assertEqual((self.api.counts(self.ctx)['FLOW'], self.ctx.mode), (1, 'PAINT_GREASE_PENCIL'))
            self.assertTrue(self.api.ready_to_draw(self.ctx))
            bpy.ops.ed.undo()
            bpy.ops.ed.undo()                               # past the start of drawing
            self.assertEqual((self.ctx.mode, self.settings.guides.session_json), ('OBJECT', ''))
            self.assertTrue(self.api.is_drawing(self.ctx), 'the tool settings are still ours')
            self.api.finish_drawing(self.ctx)
            self.assert_restored(before)

    def test_undo_of_finish_can_be_continued(self):
        self.ctx.preferences.edit.use_global_undo = True
        with self.viewport() as view:
            before = self.begin(view)
            bpy.ops.ed.undo_push(message='draw')
            self.line(view, (-60, 0), (60, 0))
            bpy.ops.ed.undo_push(message='stroke')
            bpy.ops.retopro.guides_finish()
            bpy.ops.ed.undo_push(message='finish')
            bpy.ops.ed.undo()
            self.assertEqual(self.ctx.mode, 'PAINT_GREASE_PENCIL')
            self.assertTrue(self.api.is_drawing(self.ctx))
            self.assertFalse(self.api.ready_to_draw(self.ctx))
            self.settings.wizard.step, self.settings.wizard.furthest = 'GUIDES', 1
            self.assertIn('Drawing was interrupted', screen_text(self.draw_wizard()))
            bpy.ops.retopro.guides_draw(kind='FLOW')
            self.assertTrue(self.api.ready_to_draw(self.ctx))
            self.api.finish_drawing(self.ctx)
            self.assert_restored(before)

    def test_undo_of_a_setting(self):
        """Undo takes the stamp and the setting back together, so the stroke still gets the value it was drawn with."""
        self.ctx.preferences.edit.use_global_undo = True
        with self.viewport() as view:
            self.source()
            self.look(view)
            bpy.ops.retopro.guides_draw(kind='FLOW')
            self.line(view, (-60, 0), (60, 0))
            bpy.ops.ed.undo_push(message='stroke')
            self.settings.guides.strength = .4
            bpy.ops.ed.undo_push(message='strength')
            self.assertEqual(self.api.stroke_ids(self.ctx), {1})
            bpy.ops.ed.undo()
            self.assertEqual((self.api.stroke_ids(self.ctx), self.settings.guides.strength), (set(), 1))
            self.settings.guides.strength = .7
            self.api.finish_drawing(self.ctx)
        self.assertEqual([s.strength for s in self.stored()], [1])

    def test_other_scene(self):
        with self.viewport() as view:
            before = self.begin(view)
            first = self.ctx.scene
            bpy.ops.object.mode_set(mode='OBJECT')
            self.ctx.window.scene = bpy.data.scenes.new('Other')
            self.assertFalse(self.api.is_drawing(self.ctx))
            self.api.finish_drawing(self.ctx)
            self.assertIsNotNone(self.runtime.drawing)
            self.ctx.window.scene = first
            self.api.finish_drawing(self.ctx)
            self.assert_restored(before)

    def test_local_view(self):
        source = self.source()
        with self.viewport() as view:
            self.look(view)
            self.ctx.view_layer.objects.active = source
            source.select_set(True)
            bpy.ops.view3d.localview(frame_selected=False)
            self.assertIsNotNone(view.space.local_view)
            bpy.ops.retopro.guides_draw(kind='FLOW')
            self.line(view, (-60, 0), (60, 0))
            self.assertEqual(self.api.counts(self.ctx)['FLOW'], 1)
            self.api.finish_drawing(self.ctx)
            self.assertEqual(self.ctx.view_layer.objects.active, source)
            bpy.ops.view3d.localview(frame_selected=False)

    # -- the wizard's screen --

    def test_step(self):
        self.source()
        self.assertEqual(bpy.ops.retopro.step_next(), {'FINISHED'})
        self.assertEqual(self.settings.wizard.step, 'GUIDES')
        for kind in assets.KINDS:
            self.settings.guides.active_kind = kind
            drawn = self.draw_wizard()
            names = {d.what for d in drawn}
            self.assertEqual('strength' in names, kind in ('FLOW', 'LOOP'))
            self.assertEqual('density_radius' in names, kind == 'DENSITY')
            self.assertEqual('ring_gap' in names, kind in ('LOOP', 'SEAM'))
            self.assertEqual('draw the back half' in screen_text(drawn), kind in ('LOOP', 'SEAM'))
            self.assertIn('retopro.guides_draw', names)
        with self.viewport() as view:
            self.look(view)
            self.settings.guides.show_seam = False
            bpy.ops.retopro.guides_draw(kind='SEAM')
            self.assertTrue(self.settings.guides.show_seam, 'a hidden layer cannot be drawn on')
            self.line(view, (-60, 0), (60, 0))
            names = {d.what for d in self.draw_wizard()}
            self.assertIn('retopro.guides_finish', names)
            self.assertNotIn('retopro.guides_draw', names)
            self.assertEqual(bpy.ops.retopro.step_next(), {'FINISHED'})
        self.assertEqual((self.settings.wizard.step, self.ctx.mode), ('GENERATE', 'OBJECT'))
        self.assertFalse(self.api.is_drawing(self.ctx))
        self.assertEqual(self.api.stroke_ids(self.ctx), {1})
