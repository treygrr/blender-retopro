# SPDX-License-Identifier: GPL-3.0-or-later
"""Step 1: picking the source, health check, fixed copy (ARCHITECTURE sections 7.2 and 9.1)."""
import json
import math
import time
from unittest import mock

import bpy
import numpy as np
from mathutils import Matrix, Vector

import assets
from harness import RetoProTest, addon_module, screen_text

HEALTH_KEYS = {'vertices', 'triangles', 'boundary_edges', 'holes', 'nonmanifold_edges', 'flipped_edges', 'islands',
               'small_islands', 'loose_vertices', 'degenerate', 'area', 'has_scale', 'has_shape_keys', 'ok'}
PROBLEMS = ('boundary_edges', 'holes', 'nonmanifold_edges', 'flipped_edges', 'small_islands', 'loose_vertices',
            'degenerate')


def volume(co, tris) -> float:
    p = co.astype(np.float64)[tris]
    return float(np.einsum('ij,ij->i', p[:, 0], np.cross(p[:, 1], p[:, 2])).sum() / 6)


def bounds(co) -> np.ndarray:
    return np.array([co.min(0), co.max(0)])


def fan_hole(edges: int):
    """A closed double cone with `edges` sides, without its top: one hole of that many edges."""
    angle = np.arange(edges) * 2 * math.pi / edges
    ring = np.stack([np.cos(angle), np.sin(angle), np.zeros(edges)], 1)
    co = np.vstack([ring, [(0, 0, -1)]])
    i = np.arange(edges)
    return co, np.stack([(i + 1) % edges, i, np.full(edges, edges)], 1)


class SourceTest(RetoProTest):
    def setUp(self):
        super().setUp()
        self.api = addon_module('source.api')
        self.step = addon_module('source.step').STEP

    @property
    def props(self):
        return self.settings.source

    def head(self, name='Head', level=3):
        return assets.to_object(name, *assets.blob(level))

    def fix(self, obj=None, method='AUTO', **settings):
        """Pick `obj`, run Fix and return the copy."""
        if obj is not None:
            self.pick_source(obj)
        self.props.fix_method = method
        for name, value in settings.items():
            setattr(self.props, name, value)
        self.assertEqual(bpy.ops.retopro.source_fix(), {'FINISHED'})
        return self.props.prepared

    def analyse(self, obj) -> dict:
        return addon_module('source.diagnose').analyse(*self.triangles(obj))

    def triangles(self, obj):
        return addon_module('core.mesh_bridge').world_triangles(self.ctx, obj)

    def select(self, *objects, active=None):
        bpy.ops.object.select_all(action='DESELECT')
        for obj in objects:
            obj.select_set(True)
        self.ctx.view_layer.objects.active = active

    def move_vertex(self, obj):
        obj.data.vertices[0].co.x += .1
        obj.data.update()

    def shown(self) -> str:
        return screen_text(self.draw_wizard())

    # -- picking ------------------------------------------------------------------------------------------------

    def test_lookup(self):
        self.assertIsNone(self.api.get_source(self.ctx))
        self.assertIsNone(self.api.get_engine_input(self.ctx))
        obj = self.head()
        with self.assert_source_untouched(obj):
            self.pick_source(obj)
            self.assertEqual(self.api.get_source(self.ctx), obj)
            self.assertEqual(self.api.get_engine_input(self.ctx), obj)
            self.assertEqual(self.api.prepared_state(self.ctx), '')
            self.assertEqual(self.api.source_key(self.ctx), '', 'nothing is known before the first refresh')
            key = self.api.source_key(self.ctx, refresh=True)
            self.assertTrue(key)
            self.assertEqual(self.api.source_key(self.ctx), key)
            self.assertEqual(self.api.input_key(self.ctx), key)

    def test_blocker(self):
        self.assertEqual(self.step.blocker(self.ctx), "Pick a high-res mesh")
        obj = self.head()
        self.pick_source(obj)
        self.assertEqual(self.step.blocker(self.ctx), "")
        self.delete_like_user(obj)
        self.assertIsNotNone(self.props.object, 'the pointer survives, which is the trap')
        self.assertIsNone(self.api.get_source(self.ctx))
        self.assertEqual(self.step.blocker(self.ctx), "The source was deleted. Pick a high-res mesh")
        self.step.enter(self.ctx)
        self.assertIn("The source was deleted", self.shown())
        empty = bpy.data.objects.new('Empty', bpy.data.meshes.new('Empty'))
        self.ctx.scene.collection.objects.link(empty)
        self.pick_source(empty)
        self.assertEqual(self.step.blocker(self.ctx), "The mesh has no faces")

    def test_blocker_counts_what_modifiers_make(self):
        obj = self.head()
        modifier = obj.modifiers.new('Mask', 'MASK')            # no vertex group: hides nothing yet
        group = obj.vertex_groups.new(name='Nothing')
        modifier.vertex_group = group.name                      # an empty group hides everything
        self.pick_source(obj)
        self.step.enter(self.ctx)
        self.assertEqual(self.step.blocker(self.ctx), "The mesh has no faces")
        obj.modifiers.remove(modifier)
        self.step.enter(self.ctx)
        self.assertEqual(self.step.blocker(self.ctx), "")

    def test_use_selected(self):
        a, b = self.head('A'), self.head('B')
        self.select(a, active=a)
        self.assertEqual(bpy.ops.retopro.source_use_selected(), {'FINISHED'})
        self.assertEqual(self.api.get_source(self.ctx), a)
        self.assertIsNone(self.api.health(self.ctx), 'like the object field: Check has its own button')
        self.assertTrue(self.api.source_key(self.ctx))
        self.select(b, active=a)                                # the selection counts, not a leftover active object
        bpy.ops.retopro.source_use_selected()
        self.assertEqual(self.api.get_source(self.ctx), b)

    def test_use_selected_refuses(self):
        source = self.head()
        self.select()
        with self.assertRaisesRegex(RuntimeError, "Select a mesh object"):
            bpy.ops.retopro.source_use_selected()
        self.assertEqual(self.runtime.message[0], 'ERROR')
        light = bpy.data.objects.new('Light', bpy.data.lights.new('Light', 'POINT'))
        self.ctx.scene.collection.objects.link(light)
        self.select(light, active=light)
        with self.assertRaisesRegex(RuntimeError, "Select a mesh object"):
            bpy.ops.retopro.source_use_selected()
        low = self.make_low(source, quads=100, uv=False)
        self.select(low, active=low)
        with self.assertRaisesRegex(RuntimeError, "made by RetoPro"):
            bpy.ops.retopro.source_use_selected()
        self.assertEqual(self.api.get_source(self.ctx), source)

    def test_object_field_offers_only_sources(self):
        source = self.head()
        poll = addon_module('source.props')._is_source
        self.assertTrue(poll(None, source))
        self.assertFalse(poll(None, self.make_low(source, quads=100, uv=False)))
        self.assertFalse(poll(None, self.fix(source)))
        self.delete_like_user(source)
        self.assertFalse(poll(None, source), 'the pointer keeps it in the file')

    def test_another_source_drops_the_copy(self):
        for by_operator in (False, True):
            with self.subTest(by_operator=by_operator):
                a, b = self.head('A'), self.head('B')
                copy = self.fix(a)
                name, mesh = copy.name, copy.data.name
                self.assertEqual(self.api.get_engine_input(self.ctx), copy)
                self.settings.wizard.furthest = 4
                if by_operator:
                    self.select(b, active=b)
                    bpy.ops.retopro.source_use_selected()
                else:
                    self.pick_source(b)
                    self.assertIsNone(self.api.health(self.ctx))
                self.assertEqual(self.api.get_engine_input(self.ctx), b)
                self.assertIsNone(self.props.prepared)
                self.assertNotIn(name, bpy.data.objects)
                self.assertNotIn(mesh, bpy.data.meshes)
                self.assertEqual(self.settings.wizard.furthest, 0)
                self.assertEqual(self.api.prepared_state(self.ctx), '')
                bpy.data.objects.remove(a)
                bpy.data.objects.remove(b)

    def test_same_source_again_changes_nothing(self):
        a = self.head('A')
        copy = self.fix(a)
        self.settings.wizard.furthest = 3
        self.pick_source(a)
        self.select(a, active=a)
        bpy.ops.retopro.source_use_selected()
        self.assertEqual(self.props.prepared, copy)
        self.assertEqual(self.settings.wizard.furthest, 3)
        self.assertIsNotNone(self.api.health(self.ctx))

    def test_preset_calls_generate_once(self):
        with mock.patch.object(addon_module('generate.api'), 'apply_preset') as apply_preset:
            self.props.preset = 'ORGANIC'
        apply_preset.assert_called_once()
        self.assertEqual(apply_preset.call_args.args[1], 'ORGANIC')

    # -- health -------------------------------------------------------------------------------------------------

    def test_dirty_is_diagnosed(self):
        obj = assets.to_object('Dirty', *assets.dirty())
        self.pick_source(obj)
        with self.assert_source_untouched(obj):
            self.assertEqual(bpy.ops.retopro.source_check(), {'FINISHED'})
        report = self.api.health(self.ctx)
        self.assertEqual(set(report), HEALTH_KEYS)
        self.assertEqual(self.props.health_key, self.api.source_key(self.ctx))
        self.assertGreaterEqual(report['holes'], 2)
        self.assertGreater(report['flipped_edges'], 0)
        self.assertGreater(report['nonmanifold_edges'], 0)
        self.assertEqual(report['degenerate'], 1)
        self.assertEqual(report['loose_vertices'], 2)
        self.assertEqual(report['islands'], 3, 'body, unwelded patch, small piece')
        self.assertEqual(report['small_islands'], 1)
        self.assertFalse(report['ok'] or report['has_scale'] or report['has_shape_keys'])

    def test_counts_on_known_shapes(self):
        for name, asset, expected in (
                ('Bowl', assets.bowl(), {'holes': 1, 'boundary_edges': 160, 'islands': 1, 'ok': False}),
                ('Eye', assets.eye_in_head(), {'holes': 0, 'islands': 2, 'small_islands': 0, 'ok': True}),
                ('Two', assets.two_spheres(), {'islands': 2, 'small_islands': 0, 'ok': True}),
                ('Hole', fan_hole(31), {'holes': 1, 'boundary_edges': 31, 'ok': False}),
                ('Single', (np.eye(3), np.array([[0, 1, 2]])), {'holes': 1, 'boundary_edges': 3, 'islands': 1})):
            with self.subTest(name):
                self.pick_source(assets.to_object(name, *asset))
                bpy.ops.retopro.source_check()
                report = self.api.health(self.ctx)
                self.assertEqual({key: report[key] for key in expected}, expected)
        self.assertAlmostEqual(report['area'], math.sqrt(3) / 2, places=5)

    def test_scale_and_shape_keys(self):
        obj = self.head()
        obj.shape_key_add(name='Basis')
        self.pick_source(obj)
        for scale, uneven in (((2, 2, 2), False), ((1, 1, 2), True), ((-1, -1, -1), True)):
            obj.scale = scale
            self.ctx.view_layer.update()
            bpy.ops.retopro.source_check()
            report = self.api.health(self.ctx)
            self.assertEqual(report['has_scale'], uneven, scale)
            self.assertTrue(report['has_shape_keys'])
            self.assertTrue(report['ok'])
        self.assertIn("Uneven or mirrored scale", self.shown())
        obj.scale = (1, 1, 0)
        self.ctx.view_layer.update()
        for operator in (bpy.ops.retopro.source_check, bpy.ops.retopro.source_fix):
            with self.assertRaisesRegex(RuntimeError, "scale of zero"):
                operator()

    def test_edit_invalidates_the_health(self):
        obj = self.head()
        self.pick_source(obj)
        self.assertIsNone(self.api.health(self.ctx))
        bpy.ops.retopro.source_check()
        self.assertIn("No problems found", self.shown())
        self.move_vertex(obj)
        self.api.source_key(self.ctx, refresh=True)
        self.assertIsNone(self.api.health(self.ctx))
        self.assertIn("Not checked yet", self.shown())

    def test_a_million_triangles_in_two_seconds(self):
        obj = assets.sculpt_object(n_tris=1_000_000)
        self.assertGreaterEqual(len(obj.data.polygons), 1_000_000)
        self.pick_source(obj)
        times = []
        for _ in range(3):                                      # the best of three: other programs run beside the tests
            self.move_vertex(obj)
            start = time.perf_counter()
            bpy.ops.retopro.source_check()
            times.append(time.perf_counter() - start)
        seconds = min(times)
        print(f"check of {len(obj.data.polygons):,} triangles: {seconds:.2f} s")
        self.assertLess(seconds, 2.0)
        start = time.perf_counter()
        for _ in range(100):
            self.step.blocker(self.ctx)
            self.api.triangle_count(self.ctx)
        self.assertLess((time.perf_counter() - start) / 100, .001, 'runs on every redraw')

    # -- fix ----------------------------------------------------------------------------------------------------

    def test_dirty_is_fixed(self):
        obj = assets.to_object('Dirty', *assets.dirty())
        before = self.triangles(obj)
        with self.assert_source_untouched(obj):
            for method, voxels in (('AUTO', True), ('VOXEL', True), ('CLEAN', False)):
                with self.subTest(method):
                    copy = self.fix(obj, method, voxel_resolution=100)
                    report = self.analyse(copy)
                    left = {key: report[key] for key in PROBLEMS if report[key]}
                    # Clean does not cut off the fin: that is the reason why Automatic goes on to voxels.
                    self.assertEqual(left, {} if voxels else {'boundary_edges': 2, 'nonmanifold_edges': 1})
                    self.assertEqual(report['islands'], 1)
                    self.assertAlmostEqual(report['area'], 4 * math.pi, delta=.25)
                    co, tris = self.triangles(copy)
                    self.assertAlmostEqual(volume(co, tris), 4 / 3 * math.pi, delta=.1)
                    info = self.api.fix_info(self.ctx)
                    self.assertEqual(info['method'], 'VOXEL' if voxels else 'CLEAN')
                    self.assertEqual(info['removed_pieces'], 1)
                    self.assertFalse(info['closed_openings'])
                    self.assertEqual(len([o for o in bpy.data.objects if o.retopro.role == 'PREPARED']), 1)
                    self.assertEqual(copy.name, 'Dirty_retopro_fixed')
                    self.assertEqual(copy.data.name, 'Dirty_retopro_fixed')
        self.assertEqual(len(before[1]), len(obj.data.polygons))
        self.assertEqual(sorted(m.name for m in bpy.data.meshes), ['Dirty', 'Dirty_retopro_fixed'], 'no leftovers')

    def test_the_copy(self):
        obj = self.head()
        obj.data.materials.append(bpy.data.materials.new('Skin'))
        obj.data.uv_layers.new(name='UVMap')
        group = bpy.data.collections.new('Sculpts')
        self.ctx.scene.collection.children.link(group)
        self.ctx.scene.collection.objects.unlink(obj)
        group.objects.link(obj)
        with self.assert_source_untouched(obj):
            copy = self.fix(obj)
        self.assertEqual((copy.retopro.role, copy.retopro.source, copy.parent), ('PREPARED', obj, obj))
        self.assertEqual(copy.matrix_basis, Matrix())
        self.assertEqual(copy.matrix_parent_inverse, Matrix())
        self.assertTrue(copy.hide_get() and copy.hide_render)
        self.assertFalse(obj.hide_get())
        self.assertEqual(len(copy.data.materials), 0)
        self.assertEqual(len(copy.data.uv_layers), 0)
        self.assertEqual(list(copy.users_collection), [group])
        key = self.api.source_key(self.ctx)
        self.assertEqual(copy['retopro_source_key'], key)
        self.assertEqual(copy['retopro_copy_key'],
                         addon_module('core.mesh_bridge').fingerprint(self.ctx, copy))
        self.assertEqual(self.api.input_key(self.ctx), f"{key}+{copy['retopro_copy_key']}")
        copy.hide_set(False)                                    # Alt-H
        self.step.enter(self.ctx)
        self.assertTrue(copy.hide_get())

    def test_clean_keeps_a_healthy_mesh(self):
        obj = self.head()
        co, tris = self.triangles(obj)
        new_co, new_tris = self.triangles(self.fix(obj, 'CLEAN'))
        self.assertEqual(new_co.shape, co.shape)
        self.assertEqual(new_tris.shape, tris.shape)
        np.testing.assert_allclose(new_co, co, atol=1e-5)

    def test_clean_details(self):
        co, tris = assets.sphere(3)
        soup = (co[tris].reshape(-1, 3), np.arange(tris.size).reshape(-1, 3))
        doubled = (np.vstack([soup[0]] * 2), np.arange(2 * tris.size).reshape(-1, 3))
        for name, asset, holes in (('Soup', soup, 0), ('Doubled', doubled, 0), ('Inside out', (co, tris[:, ::-1]), 0),
                                   ('Small hole', fan_hole(30), 0), ('Large hole', fan_hole(31), 1)):
            with self.subTest(name):
                copy = self.fix(assets.to_object(name, *asset), 'CLEAN')
                report = self.analyse(copy)
                self.assertEqual(report['holes'], holes)
                self.assertEqual(report['nonmanifold_edges'] + report['flipped_edges'], 0)
                self.assertEqual(report['islands'], 1)
                self.assertGreater(volume(*self.triangles(copy)), .5, 'faces outward')
                if name in ('Soup', 'Doubled', 'Inside out'):
                    self.assertEqual((report['vertices'], report['triangles']), (len(co), len(tris)))

    def test_open_surfaces_keep_their_side(self):
        co, tris = assets.bowl()
        mixed = tris.copy()
        mixed[:2000] = mixed[:2000, ::-1]
        for name, faces, expected in (('Outer', tris, tris), ('Inner', tris[:, ::-1], tris[:, ::-1]),
                                      ('Mixed', mixed, tris)):
            with self.subTest(name):
                copy = self.fix(assets.to_object(name, co, faces), 'CLEAN')
                self.assertEqual(self.analyse(copy)['flipped_edges'], 0)
                self.assertAlmostEqual(volume(*self.triangles(copy)), volume(co, expected), places=3)

    def test_small_pieces_can_stay(self):
        co, tris = assets.sphere(4)
        tooth, faces = assets.sphere(1)
        parts = [(co, tris)] + [(tooth * .03 + (2, i * .2, 0), faces) for i in range(5)]
        offsets = np.cumsum([0] + [len(p[0]) for p in parts])
        obj = assets.to_object('Teeth', np.vstack([p[0] for p in parts]),
                               np.vstack([p[1] + o for p, o in zip(parts, offsets)]))
        self.assertEqual(self.analyse(self.fix(obj))['islands'], 1)
        self.assertIn("5 small pieces left out", self.shown())
        self.assertEqual(self.analyse(self.fix(drop_small=False))['islands'], 6)
        self.assertNotIn("left out", self.shown())

    def test_voxels_close_openings_and_say_so(self):
        # The Remesh modifier deletes an open surface: the bowl became 48 triangles. So openings are closed first.
        obj = assets.to_object('Bowl', *assets.bowl())
        copy = self.fix(obj, 'VOXEL', voxel_resolution=100)
        report = self.analyse(copy)
        self.assertEqual(report['boundary_edges'] + report['nonmanifold_edges'], 0)
        self.assertGreater(report['area'], self.analyse(obj)['area'])
        np.testing.assert_allclose(bounds(self.triangles(copy)[0]), bounds(self.triangles(obj)[0]), atol=.05)
        self.assertTrue(self.api.fix_info(self.ctx)['closed_openings'])
        self.assertIn("all openings were closed", self.shown())

    def test_a_failed_fix_keeps_the_old_copy(self):
        co, tris = assets.sphere(3)                             # shells inside each other: voxels keep the outer one
        radii = np.arange(20, 9, -1) / 20
        obj = assets.to_object('Shells', np.vstack([co * r for r in radii]),
                               np.vstack([tris + i * len(co) for i in range(len(radii))]))
        copy = self.fix(obj, 'CLEAN')
        self.assertEqual(self.analyse(copy)['islands'], len(radii))
        objects, meshes = len(bpy.data.objects), len(bpy.data.meshes)
        with self.assertRaisesRegex(RuntimeError, "lose most of the surface"):
            self.fix(method='VOXEL')
        self.assertEqual(self.props.prepared, copy)
        self.assertEqual(self.api.prepared_state(self.ctx), 'OK')
        self.assertEqual((len(bpy.data.objects), len(bpy.data.meshes)), (objects, meshes), 'nothing is left behind')
        self.assertEqual(self.runtime.message[0], 'ERROR')
        self.assertIsNone(self.runtime.active)

    def test_coverage_finds_lost_parts(self):
        repair = addon_module('source.repair')
        co, tris = assets.sphere(5)
        self.assertEqual(repair._coverage(co, co + .01, .05), 1.0)
        self.assertAlmostEqual(repair._coverage(co, co[co[:, 2] > 0], .02), .5, delta=.05)

    def test_transforms_and_sizes(self):
        for name, matrix in (
                ('uneven', Matrix.LocRotScale(Vector((5, -3, 2)), Matrix.Rotation(.7, 3, 'X'), Vector((1, 2, .5)))),
                ('mirrored', Matrix.Diagonal((-1, 1, 1, 1))),
                ('tiny', Matrix.Scale(1e-3, 4)), ('huge', Matrix.Scale(1e3, 4))):
            for method in ('CLEAN', 'VOXEL'):
                with self.subTest(name, method=method):
                    obj = self.head(name)
                    obj.matrix_world = matrix
                    self.ctx.view_layer.update()
                    with self.assert_source_untouched(obj):
                        copy = self.fix(obj, method, voxel_resolution=80)
                    co, tris = self.triangles(copy)
                    want_co, want_tris = self.triangles(obj)
                    size = np.ptp(want_co, axis=0).max()
                    np.testing.assert_allclose(bounds(co), bounds(want_co), atol=.02 * size)
                    self.assertAlmostEqual(volume(co, tris) / volume(want_co, want_tris), 1, delta=.05)
                    if method == 'VOXEL':                       # voxels are cubes in the world, not in local space
                        edge = np.linalg.norm(co[tris[:, 0]] - co[tris[:, 1]], axis=1)
                        self.assertLess(edge.max(), 4 * size / 80)

    def test_fix_uses_the_modifiers(self):
        obj = self.head(level=2)
        obj.modifiers.new('Subdivision', 'SUBSURF').levels = 1
        self.pick_source(obj)
        self.step.enter(self.ctx)
        evaluated = obj.evaluated_get(self.ctx.evaluated_depsgraph_get()).data
        self.assertEqual(self.api.triangle_count(self.ctx), 2 * len(evaluated.polygons))
        with self.assert_source_untouched(obj):
            copy = self.fix(method='CLEAN')
        self.assertEqual(len(copy.data.polygons), len(evaluated.polygons))
        self.assertEqual(len(copy.modifiers), 0)

    def test_multires_level_is_restored(self):
        obj = assets.to_object('Multires', *assets.cube(4))
        self.ctx.view_layer.objects.active = obj
        modifier = obj.modifiers.new('Multires', 'MULTIRES')
        for _ in range(2):
            bpy.ops.object.multires_subdivide(modifier=modifier.name, mode='CATMULL_CLARK')
        modifier.levels = 1
        full = len(obj.data.loops) * 4 * 2                      # a quad per corner, times 4 per level, 2 triangles each
        self.pick_source(obj)
        with self.assert_source_untouched(obj):
            bpy.ops.retopro.source_check()
            self.assertEqual(self.api.health(self.ctx)['triangles'], full)
            copy = self.fix(method='CLEAN')
        self.assertEqual(modifier.levels, 1)
        self.assertEqual(self.analyse(copy)['triangles'], full)
        self.assertEqual(self.api.prepared_state(self.ctx, refresh=True), 'OK')

    def test_edit_makes_the_copy_stale(self):
        a = self.head('A')
        copy = self.fix(a)
        self.assertEqual(self.api.prepared_state(self.ctx, refresh=True), 'OK')
        self.move_vertex(a)
        self.assertEqual(self.api.prepared_state(self.ctx, refresh=True), 'STALE')
        self.assertEqual(self.api.get_engine_input(self.ctx), a)
        self.assertEqual(self.api.input_key(self.ctx), self.api.source_key(self.ctx))
        self.assertIn("The fixed copy is out of date. Fix again or discard it", self.shown())
        self.assertEqual(self.step.blocker(self.ctx), '')
        self.fix()
        self.assertEqual(self.api.prepared_state(self.ctx, refresh=True), 'OK')
        self.assertNotEqual(self.props.prepared, None)
        self.assertNotIn("out of date", self.shown())

    def test_copy_follows_the_source(self):
        a = self.head('A')
        a.location = (1, 2, 3)
        copy = self.fix(a)
        a.location, a.rotation_euler, a.scale = (4, 5, 6), (.1, .2, .3), (1, 2, 3)
        self.ctx.view_layer.update()
        self.assertEqual(self.api.prepared_state(self.ctx, refresh=True), 'OK')
        self.assertEqual(self.api.get_engine_input(self.ctx), copy)
        np.testing.assert_allclose(np.array(copy.matrix_world), np.array(a.matrix_world), atol=1e-6)
        np.testing.assert_allclose(bounds(self.triangles(copy)[0]), bounds(self.triangles(a)[0]), atol=1e-4)

    def test_use_and_discard(self):
        a = self.head('A')
        copy = self.fix(a)
        self.props.use_prepared = False
        self.assertEqual(self.api.prepared_state(self.ctx), '')
        self.assertEqual(self.api.get_engine_input(self.ctx), a)
        drawn = self.draw_wizard()
        self.assertIn('use_prepared', [d.what for d in drawn], 'else it could not be switched on again')
        self.fix()
        self.assertTrue(self.props.use_prepared)
        self.assertEqual(self.api.get_engine_input(self.ctx), self.props.prepared)
        self.assertEqual(bpy.ops.retopro.source_discard_fix(), {'FINISHED'})
        self.assertIsNone(self.props.prepared)
        self.assertEqual(self.api.get_engine_input(self.ctx), a)
        self.assertEqual([o.name for o in bpy.data.objects], ['A'])
        self.assertFalse(bpy.ops.retopro.source_discard_fix.poll())

    def test_a_deleted_copy_is_not_used(self):
        a = self.head('A')
        copy = self.fix(a)
        self.delete_like_user(copy)
        self.assertEqual(self.api.prepared_state(self.ctx, refresh=True), '')
        self.assertEqual(self.api.get_engine_input(self.ctx), a)
        self.draw_wizard()
        self.assertEqual(self.fix().name, 'A_retopro_fixed')

    def test_copies_of_the_user_are_safe(self):
        a = self.head('A')
        copy = self.fix(a)
        mine = copy.copy()                                      # Shift-D copies role and source as well
        mine.data = copy.data.copy()
        self.ctx.scene.collection.objects.link(mine)
        name = mine.name
        bpy.ops.retopro.source_discard_fix()
        self.assertIn(name, bpy.data.objects)
        self.assertEqual(self.api.get_engine_input(self.ctx), a)

    def test_save_and_reload(self):
        self.fix(assets.to_object('Dirty', *assets.dirty()), 'CLEAN')
        path = self.tmp('source.blend')
        bpy.ops.wm.save_as_mainfile(filepath=path)
        bpy.ops.wm.open_mainfile(filepath=path)
        self.assertEqual(self.api.source_key(self.ctx), '', 'not known yet, so the stored state is trusted')
        self.assertEqual(self.api.prepared_state(self.ctx), 'OK')
        self.assertIsNotNone(self.api.health(self.ctx))
        self.assertEqual(self.api.fix_info(self.ctx)['method'], 'CLEAN')
        self.step.enter(self.ctx)
        self.assertEqual(self.api.prepared_state(self.ctx), 'OK')
        self.assertIsNotNone(self.api.health(self.ctx))
        self.assertTrue(self.props.prepared.hide_get())

    # -- screen and operators -----------------------------------------------------------------------------------

    def test_screen(self):
        self.assertNotIn("Fix", self.shown())
        obj = assets.to_object('Dirty', *assets.dirty())
        self.pick_source(obj)
        self.assertIn("5,189 triangles", self.shown())
        bpy.ops.retopro.source_check()
        text = self.shown()
        for line in ("holes (52 open edges)", "9 non-manifold edges", "edges between flipped faces",
                     "1 small loose piece", "2 loose vertices",
                     "1 face without area", "3 separate pieces", "Fix closes holes of up to 30"):
            self.assertIn(line, text)
        what = [d.what for d in self.draw_wizard()]
        for name in ('object', 'retopro.source_use_selected', 'retopro.source_check', 'retopro.source_fix',
                     'fix_method', 'voxel_resolution', 'drop_small', 'preset'):
            self.assertIn(name, what)
        self.assertNotIn('retopro.source_discard_fix', what)
        self.props.fix_method = 'CLEAN'
        self.assertNotIn('voxel_resolution', [d.what for d in self.draw_wizard()])
        self.fix(method='CLEAN')
        self.assertIn('retopro.source_discard_fix', [d.what for d in self.draw_wizard()])
        self.assertIn("1 non-manifold edge is left. Try the Voxel method", self.shown())
        self.fix(method='AUTO')
        self.assertIn("triangles, voxels", self.shown())

    def test_operators_are_blocked(self):
        ops = bpy.ops.retopro
        self.assertFalse(ops.source_check.poll() or ops.source_fix.poll() or ops.source_discard_fix.poll())
        self.assertTrue(ops.source_use_selected.poll())
        obj = self.head()
        self.select(obj, active=obj)
        bpy.ops.object.mode_set(mode='SCULPT')
        self.assertEqual(ops.source_use_selected(), {'FINISHED'}, 'picking works while sculpting')
        self.assertEqual(self.api.get_source(self.ctx), obj)
        self.assertFalse(ops.source_check.poll() or ops.source_fix.poll())
        bpy.ops.object.mode_set(mode='OBJECT')
        self.assertTrue(ops.source_check.poll() and ops.source_fix.poll())
        with mock.patch.object(self.runtime, 'active', object()):
            for operator in (ops.source_check, ops.source_fix, ops.source_use_selected, ops.source_discard_fix):
                self.assertFalse(operator.poll())

    def test_undo_brings_the_copy_back(self):
        obj = self.head()
        self.pick_source(obj)
        bpy.ops.ed.undo_push(message='start')
        self.fix()
        bpy.ops.ed.undo_push(message='fixed')
        bpy.ops.retopro.source_discard_fix()
        bpy.ops.ed.undo_push(message='discarded')
        self.assertIsNone(self.props.prepared)
        bpy.ops.ed.undo()
        self.assertEqual(self.api.prepared_state(self.ctx, refresh=True), 'OK')
        bpy.ops.ed.undo()
        self.assertEqual(self.api.prepared_state(self.ctx, refresh=True), '')
        self.assertEqual(self.api.get_engine_input(self.ctx).name, 'Head')

    def test_source_outside_the_view_layer(self):
        obj = self.head()
        group = bpy.data.collections.new('Off')
        self.ctx.scene.collection.children.link(group)
        self.ctx.scene.collection.objects.unlink(obj)
        group.objects.link(obj)
        self.pick_source(obj)
        self.api.source_key(self.ctx, refresh=True)
        self.ctx.view_layer.layer_collection.children['Off'].exclude = True
        with self.assertRaisesRegex(RuntimeError, "not in the current view layer"):
            bpy.ops.retopro.source_check()
        self.assertEqual(self.api.source_key(self.ctx), '', 'an old key would be a lie')
        self.draw_wizard()

    def test_invalid_coordinates_are_not_healthy(self):
        co, tris = assets.sphere(3)
        for value in (np.nan, np.inf):
            broken = co.copy()
            broken[5] = value
            self.pick_source(assets.to_object('Broken', broken, tris))
            for operator in (bpy.ops.retopro.source_check, bpy.ops.retopro.source_fix):
                with self.subTest(value), self.assertRaisesRegex(RuntimeError, "invalid coordinates"):
                    operator()
            self.assertIsNone(self.api.health(self.ctx))
            self.assertIsNone(self.props.prepared)

    def test_refresh_without_a_copy(self):
        obj = self.head()
        self.pick_source(obj)
        key = self.api.source_key(self.ctx, refresh=True)
        self.move_vertex(obj)
        self.assertEqual(self.api.prepared_state(self.ctx, refresh=True), '')
        self.assertNotEqual(self.api.source_key(self.ctx), key, 'refresh looks at the source in any case')

    def test_first_collection_is_excluded(self):
        obj = self.head()
        self.ctx.scene.collection.objects.unlink(obj)
        for name in ('Off', 'On'):
            group = bpy.data.collections.new(name)
            self.ctx.scene.collection.children.link(group)
            group.objects.link(obj)
        self.ctx.view_layer.layer_collection.children['Off'].exclude = True
        copy = self.fix(obj)
        self.assertEqual(self.api.get_engine_input(self.ctx), copy)
        self.assertTrue(copy.hide_get())
        self.assertGreater(len(self.triangles(copy)[1]), 0, 'the engine can read it')

    def test_emptied_after_the_check(self):
        obj = self.head()
        self.pick_source(obj)
        bpy.ops.retopro.source_check()
        obj.data.clear_geometry()
        self.assertEqual(self.step.blocker(self.ctx), "The mesh has no faces")

    def test_enter_shows_only_the_source(self):
        obj = self.head()
        self.pick_source(obj)
        low = self.make_low(obj, quads=100, uv=False)
        guides = addon_module('guides.api').ensure(self.ctx)
        obj.hide_set(True)
        self.step.enter(self.ctx)
        self.assertEqual([o.hide_get() for o in (obj, low, guides)], [False, True, True])
        self.assertTrue(self.api.source_key(self.ctx))

    def test_faces_that_only_modifiers_make(self):
        me = bpy.data.meshes.new('Profile')
        me.from_pydata([(1, 0, 0), (1, 0, 1)], [(0, 1)], [])
        obj = bpy.data.objects.new('Profile', me)
        self.ctx.scene.collection.objects.link(obj)
        obj.modifiers.new('Screw', 'SCREW')
        self.pick_source(obj)
        self.assertEqual(self.step.blocker(self.ctx), '', 'not known yet, so it must not claim that there are none')
        self.assertNotIn("0 triangles", self.shown())
        self.pick_source(None)
        self.select(obj, active=obj)
        bpy.ops.retopro.source_use_selected()
        self.assertEqual(self.step.blocker(self.ctx), '')
        self.assertEqual(self.api.triangle_count(self.ctx), len(self.triangles(obj)[1]))

    def test_healthy_mesh_can_be_fixed_too(self):
        self.pick_source(assets.to_object('Eye', *assets.eye_in_head()))
        bpy.ops.retopro.source_check()
        self.assertTrue(self.api.health(self.ctx)['ok'])
        self.assertIn('retopro.source_fix', [d.what for d in self.draw_wizard()])

    def test_records_of_another_version(self):
        copy = self.fix(self.head())
        self.props.health_json = '{"holes": 2}'
        copy['retopro_fix'] = '{"triangles": 7}'
        text = self.shown()
        self.assertIn("2 holes", text)
        self.assertIn("7 triangles, cleaned", text)
        self.assertNotIn("missing", text)

    def test_report_survives_damaged_text(self):
        obj = self.head()
        copy = self.fix(obj)
        self.props.health_json = '{'
        copy['retopro_fix'] = json.dumps([1])
        self.assertIsNone(self.api.health(self.ctx))
        self.assertEqual(self.api.fix_info(self.ctx), {})
        self.draw_wizard()
