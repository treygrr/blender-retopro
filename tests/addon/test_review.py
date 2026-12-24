# SPDX-License-Identifier: GPL-3.0-or-later
"""Regression tests for the findings of the review phase (PLAN section 5, step 5). Each test names its finding.

Each test asserts the behaviour that the review found missing and reproduced. The tests were written with the fixes.
Those for WIZ-1 to WIZ-9, GEN-1 to GEN-4, the vanished engine and UVB-1 to UVB-7 were also run against a scratch copy
of the addon with that fix taken back, where they fail; those for GEN-6, UVB-10 and PKG-5 were not checked that way. What needs a window (a real status
bar, a real click, a frozen program, a key press) is not covered: the tests check the state and the calls that lead to it.
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
import unittest.mock as mock

import bpy
import numpy as np

import assets
from harness import RetoProTest, addon_module, screen_text


def get(collection, name: str, width: int, dtype=np.float32) -> np.ndarray:
    values = np.empty(len(collection) * width, dtype)
    collection.foreach_get(name, values)
    return values.reshape(-1, width)


def arc(radius: float = 1.0, x: float | None = None, start: float = .3, stop: float = 1.2, count: int = 40):
    """Points on the unit sphere: an arc in the plane z = 0.2, or with `x` a line at that x on the front."""
    t = np.linspace(start, stop, count)
    if x is None:
        p = np.stack([np.cos(t), np.sin(t), .2 + 0 * t], 1)
    else:
        z = np.linspace(-.5, .5, count)
        p = np.stack([x + 0 * z, -np.sqrt(np.maximum(1 - x * x - z * z, 0)), z], 1)
    return radius * p / np.linalg.norm(p, axis=1, keepdims=True)


class ReviewBase(RetoProTest):
    def setUp(self):
        super().setUp()
        self.use_fake_engine()
        self.scene_core = addon_module('core.scene')
        self.source_api = addon_module('source.api')
        self.guides_api = addon_module('guides.api')
        self.steps = addon_module('core.steps')

    def source(self, name: str = 'Head', level: int = 3):
        obj = assets.to_object(name, *assets.sphere(level))
        self.pick_source(obj)
        self.ctx.view_layer.update()
        return obj

    def low(self):
        return self.scene_core.find_low(self.ctx)

    def generate(self):
        self.assertEqual(bpy.ops.retopro.generate(), {'FINISHED'})
        return self.low()

    def duplicate(self, obj, name: str):
        copy = obj.copy()
        copy.data = obj.data.copy()
        copy.name = name
        self.ctx.scene.collection.objects.link(copy)
        return copy

    def go(self, step: str, furthest: int = 5):
        self.settings.wizard.step, self.settings.wizard.furthest = step, furthest


# ---------------------------------------------------------------------------------------------------- wizard and source

class Wizard(ReviewBase):
    def test_wiz1_first_stroke_after_start_over_adopts_no_backup(self):
        """WIZ-1: Start Over with delete, a leftover duplicate, a new stroke: the duplicate is not the retopo."""
        source = self.source()
        backup = self.duplicate(self.generate(), 'MyBackup')
        shape = get(backup.data.vertices, 'co', 3).copy()
        self.assertEqual(bpy.ops.retopro.start_over(delete_results=True), {'FINISHED'})
        self.pick_source(source)
        self.assertIsNone(self.low())
        self.guides_api.add_stroke(self.ctx, 'FLOW', arc())
        self.assertIsNotNone(self.scene_core.find_guides(self.ctx), 'the stroke has linked the guides')
        self.assertIsNone(self.low(), 'linking the guides must not make the backup the current retopo')
        self.assertNotEqual(self.steps.steps()[2].blocker(self.ctx), '', 'there is no result yet')
        new = self.generate()
        self.assertNotEqual(new, backup)
        self.assertEqual(backup.name, 'MyBackup')
        np.testing.assert_array_equal(get(backup.data.vertices, 'co', 3), shape)
        # Once both are linked nothing is looked up by role any more, so the record can go.
        self.assertEqual(len(self.settings.cleared), 0)

    def multires(self):
        source = assets.to_object('Sculpted', *assets.sphere(2))
        self.ctx.view_layer.objects.active = source
        modifier = source.modifiers.new('Multires', 'MULTIRES')
        for _ in range(2):
            bpy.ops.object.multires_subdivide(modifier='Multires', mode='SIMPLE')
        modifier.levels = 0
        self.pick_source(source)
        return source, modifier

    def sculpt_top_level(self, source):
        """Change the shape on the highest level only, as sculpting there does."""
        shape = self.duplicate(source, 'shape')
        shape.modifiers.clear()
        fine = shape.modifiers.new('Fine', 'SUBSURF')
        fine.subdivision_type, fine.levels = 'SIMPLE', 2
        with self.ctx.temp_override(object=shape, active_object=shape):
            bpy.ops.object.modifier_apply(modifier='Fine')
        co = get(shape.data.vertices, 'co', 3)
        co *= 1 + .2 * np.sin(9 * co[:, :1])
        shape.data.vertices.foreach_set('co', co.ravel())
        shape.data.update()
        for obj in self.ctx.selected_objects:
            obj.select_set(False)
        shape.select_set(True)
        source.select_set(True)
        self.ctx.view_layer.objects.active = source
        modifier = source.modifiers['Multires']
        modifier.levels = modifier.total_levels                 # Blender reshapes the level that is shown
        self.assertEqual(bpy.ops.object.multires_reshape(modifier='Multires'), {'FINISHED'})
        modifier.levels = 0
        bpy.data.objects.remove(shape)

    def test_wiz2_multires_is_fingerprinted_as_the_engine_gets_it(self):
        """WIZ-2: a sculpt on a level that the viewport does not show is a change; the viewport level alone is none;
        and the count on the Source screen is the count of the shape that is checked."""
        source, modifier = self.multires()
        bridge = addon_module('core.mesh_bridge')
        key = self.source_api.source_key(self.ctx, refresh=True)
        self.assertEqual(modifier.levels, 0, 'the viewport level is put back')
        full = 320 * 3 * 4 * 2                                  # each triangle: 3 quads, each quad: 4 quads
        self.assertEqual(self.source_api.triangle_count(self.ctx), full, 'on pick: the count of the full sculpt')
        self.assertEqual(bpy.ops.retopro.source_check(), {'FINISHED'})
        self.assertEqual(self.source_api.health(self.ctx)['triangles'], full)
        self.assertEqual(self.source_api.triangle_count(self.ctx), full)

        before = bridge.world_triangles(self.ctx, source)[0]
        modifier.levels = 1                                     # only what the viewport shows
        self.assertEqual(self.source_api.source_key(self.ctx, refresh=True), key, 'the engine gets the same shape')
        self.assertIsNotNone(self.source_api.health(self.ctx))
        modifier.levels = 0

        self.sculpt_top_level(source)
        modifier.levels = 0
        after = bridge.world_triangles(self.ctx, source)[0]
        self.assertGreater(np.abs(after - before).max(), .05, 'the shape for the engine did change')
        self.assertNotEqual(self.source_api.source_key(self.ctx, refresh=True), key)
        self.assertIsNone(self.source_api.health(self.ctx), 'the health report is of another shape now')

    def test_wiz3_moving_one_object_alone_is_noticed(self):
        """WIZ-3: source and retopo are separate objects. Moving both together is nothing; one alone is a notice."""
        source = assets.to_object('Head', *assets.blob(3))
        self.pick_source(source)
        low = self.generate()
        stale = self.steps.steps()[2].stale
        self.assertEqual(stale(self.ctx), '')
        for change in (lambda: setattr(source.location, 'x', .5), lambda: setattr(source, 'scale', (1.5, 1.5, 1.5)),
                       lambda: setattr(low.location, 'z', .5), lambda: setattr(low.rotation_euler, 'z', .5)):
            with self.subTest():
                saved = [(o, o.matrix_world.copy()) for o in (source, low)]
                change()
                self.ctx.view_layer.update()
                self.assertIn('moved, turned or scaled', stale(self.ctx))
                self.steps.refresh_stale(self.ctx)
                self.assertIn('GENERATE', self.runtime.stale)
                for obj, matrix in saved:
                    obj.matrix_world = matrix
                self.ctx.view_layer.update()
                self.assertEqual(stale(self.ctx), '')
        # Both together, as an artist does to place the model in the scene: also turned and scaled around one point.
        from mathutils import Matrix
        together = Matrix.Translation((3, 1, 0)) @ Matrix.Rotation(.7, 4, 'Z') @ Matrix.Scale(2, 4)
        for obj in (source, low):
            obj.matrix_world = together @ obj.matrix_world
        self.ctx.view_layer.update()
        self.assertEqual(stale(self.ctx), '')
        # Applying the transform of the retopo changes its matrix but moves nothing.
        low.data.transform(low.matrix_world)
        low.matrix_world = Matrix.Identity(4)
        self.ctx.view_layer.update()
        self.assertEqual(stale(self.ctx), '')
        # Bake asks before it works on such a pair, and says nothing while they line up.
        operator = bpy.types.RETOPRO_OT_bake
        self.assertEqual(operator.job_confirm(None, self.ctx), '')
        source.location.x += 1
        self.ctx.view_layer.update()
        self.assertIn('maps would be wrong', operator.job_confirm(None, self.ctx))

    def test_wiz4_fixed_copy_of_another_scene_is_not_deleted(self):
        """WIZ-4: New Scene with Copy Settings points at the same fixed copy. Picking another mesh there, or Start
        Over, leaves scene A its copy; and a source of another scene is not called deleted."""
        for kind, action in (('EMPTY', 'pick'), ('EMPTY', 'start_over'), ('LINK_COPY', 'pick')):
            with self.subTest(kind=kind, action=action):
                bpy.ops.wm.read_homefile(use_factory_startup=True, use_empty=True)
                first = self.ctx.scene
                self.source()
                self.assertEqual(bpy.ops.retopro.source_fix(), {'FINISHED'})
                copy = first.retopro.source.prepared
                self.assertEqual(self.source_api.prepared_state(self.ctx, refresh=True), 'OK')
                bpy.ops.scene.new(type=kind)
                second = self.ctx.scene
                self.assertNotEqual(second, first)
                self.assertEqual(second.retopro.source.prepared, copy, 'the settings were copied')
                if kind == 'EMPTY':
                    text = addon_module('source.step').blocker(self.ctx)
                    self.assertEqual(text, 'The source is not in this scene. Pick a high-res mesh')
                if action == 'pick':
                    other = assets.to_object('Other', *assets.sphere(2))
                    second.retopro.source.object = other
                else:
                    self.assertEqual(bpy.ops.retopro.start_over(), {'FINISHED'})
                self.assertIsNone(second.retopro.source.prepared)
                self.ctx.window.scene = first
                self.assertEqual(first.retopro.source.prepared, copy, 'scene A still has its fixed copy')
                self.assertEqual(self.source_api.prepared_state(self.ctx, refresh=True), 'OK')
                self.assertEqual(self.source_api.get_engine_input(self.ctx), copy)
        # The scene that is the only one to point at a copy deletes it as before.
        bpy.ops.wm.read_homefile(use_factory_startup=True, use_empty=True)
        self.source()
        self.assertEqual(bpy.ops.retopro.source_fix(), {'FINISHED'})
        name = self.settings.source.prepared.name
        self.assertEqual(bpy.ops.retopro.source_discard_fix(), {'FINISHED'})
        self.assertNotIn(name, bpy.data.objects.keys())

    def test_wiz5_source_screen_sees_an_edit_without_navigation(self):
        """WIZ-5: faces deleted in Edit Mode: the screen no longer says 'No problems found' with the old count."""
        source = self.source()
        self.assertEqual(bpy.ops.retopro.source_check(), {'FINISHED'})
        self.assertEqual(bpy.ops.retopro.source_fix(), {'FINISHED'})
        self.go('SOURCE')
        text = screen_text(self.draw_wizard())
        self.assertIn('No problems found', text)
        self.assertIn('1,280 triangles', text)
        me = source.data
        keep = np.ones(len(me.polygons), bool)
        keep[:240] = False
        co, tris = get(me.vertices, 'co', 3), get(me.loops, 'vertex_index', 1, np.int32).reshape(-1, 3)[keep]
        me.clear_geometry()
        me.vertices.add(len(co))
        me.loops.add(tris.size)
        me.polygons.add(len(tris))
        me.vertices.foreach_set('co', co.ravel())
        me.loops.foreach_set('vertex_index', tris.ravel())
        me.polygons.foreach_set('loop_start', np.arange(0, tris.size, 3, dtype=np.int32))
        me.update(calc_edges=True)
        text = screen_text(self.draw_wizard())                  # drawn at once: no operator, no navigation
        self.assertNotIn('No problems found', text)
        self.assertIn('Not checked yet, or changed since the last check', text)
        self.assertIn('1,040 triangles', text)
        self.assertIn('The fixed copy is out of date', text)
        self.assertEqual(self.source_api.prepared_state(self.ctx), 'STALE')

    def test_wiz6_undo_refreshes_what_undo_does_not_restore(self):
        """WIZ-6: notices, source keys and viewport shading are session state. After undo they are read again."""
        self.assertIn(self.scene_core._on_undo, bpy.app.handlers.undo_post)
        self.assertIn(self.scene_core._on_undo, bpy.app.handlers.redo_post)
        self.source()
        self.generate()
        self.go('GENERATE', 2)
        self.guides_api.add_stroke(self.ctx, 'FLOW', arc())
        self.steps.refresh_stale(self.ctx)
        self.assertIn('Guides changed', self.runtime.stale.get('GENERATE', ''))
        # What Regenerate leaves behind, while undo has put the old result back: no notice, and keys of a later state.
        self.runtime.stale = {}
        self.source_api._keys[self.source_api.get_source(self.ctx).session_uid] = 'of the undone state'
        viewport = addon_module('core.viewport')
        with mock.patch.object(viewport, 'restore_shading') as restore:
            self.scene_core._on_undo(self.ctx.scene)
        self.assertIn('Guides changed', self.runtime.stale.get('GENERATE', ''), 'the notice is back')
        self.assertNotEqual(self.source_api.source_key(self.ctx), 'of the undone state')
        restore.assert_called_once()                            # the step is not UV or Done: no checker, no preview
        self.go('DONE')
        with mock.patch.object(viewport, 'restore_shading') as restore:
            self.scene_core._on_undo(self.ctx.scene)
        restore.assert_not_called()

    def test_wiz7_converted_source_is_not_a_source(self):
        """WIZ-7: Object > Convert keeps the object and the pointer. The panel draws and says what is wrong."""
        source = self.source()
        self.go('SOURCE', 0)
        with self.ctx.temp_override(active_object=source, object=source, selected_objects=[source],
                                    selected_editable_objects=[source]):
            self.assertEqual(bpy.ops.object.convert(target='POINTCLOUD'), {'FINISHED'})
        self.assertNotEqual(self.settings.source.object.type, 'MESH')
        self.assertIsNone(self.source_api.get_source(self.ctx))
        text = screen_text(self.draw_wizard())                  # raised AttributeError before
        self.assertIn('The source is no longer a mesh. Pick a high-res mesh', text)
        self.assertFalse(bpy.ops.retopro.generate.poll())

    def test_wiz8_status_text_is_cleared_where_the_job_started(self):
        """WIZ-8 and GEN-5: the text is kept per workspace, and the user may be in another one when the job ends."""
        operator = addon_module('core.job_operator')
        calls = []

        class Workspace:
            def __init__(self, name):
                self.name = name

            def status_text_set(self, text):
                calls.append((self.name, text))

        first, second = Workspace('Layout'), Workspace('Sculpting')
        current = [second]

        class Override:
            def __init__(self, workspace):
                self.workspace = workspace

            def __enter__(self):
                current.append(self.workspace)

            def __exit__(self, *_exc):
                current.pop()

        fake = mock.MagicMock()
        fake.context.temp_override = lambda workspace: Override(workspace)
        type(fake.context).workspace = property(lambda _self: current[-1])
        fake.data.workspaces.get = {'Layout': first, 'Sculpting': second}.get
        context = mock.MagicMock()
        context.workspace = second
        with mock.patch.object(operator, 'bpy', fake):
            operator.clear_status(context, 'Layout')
        self.assertEqual(calls, [('Sculpting', None), ('Layout', None)])
        # And the operator remembers where it started.
        self.source()
        seen = []
        with mock.patch.object(operator, 'clear_status', lambda context, name: seen.append(name)):
            self.assertEqual(self.run_modal('retopro.generate'), {'FINISHED'})
        self.assertEqual(seen, [self.ctx.workspace.name])

    def test_wiz9_same_source_again_keeps_progress(self):
        """WIZ-9: setting the object field to the object it holds forgets nothing, with or without a fixed copy."""
        source = self.source()
        self.generate()
        self.assertEqual(bpy.ops.retopro.source_check(), {'FINISHED'})
        self.settings.wizard.furthest = 5
        health = self.settings.source.health_json
        self.assertTrue(health)
        self.settings.source.object = source
        self.assertEqual((self.settings.wizard.furthest, self.settings.source.health_json), (5, health))
        other = assets.to_object('Other', *assets.sphere(2))
        self.settings.source.object = other                     # a real change still forgets
        self.assertEqual((self.settings.wizard.furthest, self.settings.source.health_json), (0, ''))


# ------------------------------------------------------------------------------------------------------------ generate

class Generate(ReviewBase):
    def extract(self, quads: int = 3000, kinds=('FLOW', 'LOOP', 'DENSITY')):
        exchange = addon_module('core.exchange')
        co, tris = addon_module('core.mesh_bridge').world_triangles(self.ctx, self.source_api.get_source(self.ctx))
        edge = exchange.nominal_edge(exchange.surface_area(co, tris), quads)
        return self.guides_api.extract(self.ctx, kinds=kinds, spacing=.4 * edge), edge

    def test_gen1_stroke_on_the_cut_side_near_the_plane_gets_its_copy(self):
        """GEN-1: with Symmetry X the engine keeps +X. A stroke close to the plane on -X needs its mirrored copy."""
        self.source(level=5)
        self.settings.generate.symmetry_x = True
        _strokes, edge = self.extract()
        # On -X a Density stroke always needs its copy, because the engine cuts it like any other. On +X the stroke
        # itself is kept, and a copy 1 edge beside it would only be cut away. A Flow line along the plane stays whole.
        cases = (('DENSITY', -.5, [-1, 1]), ('DENSITY', .5, [1]), ('DENSITY', -1.5, [-1, 1]), ('FLOW', -2.0, [-1, 1]),
                 ('FLOW', -.5, [-1]))
        for kind, offset, wanted in cases:
            with self.subTest(kind=kind, offset=offset):
                self.guides_api.clear(self.ctx, 'ALL')
                self.guides_api.add_stroke(self.ctx, kind, arc(x=offset * edge), density=.35)
                strokes, _edge = self.extract()
                sides = sorted(int(np.sign(s.points[:, 0].mean())) for s in strokes)
                self.assertEqual(sides, wanted)
                self.assertEqual([s.mirrored for s in strokes].count(True), len(wanted) - 1)
        # A Flow stroke that is mostly a centre line but leaves it somewhere: it is cut on -X, so it needs the copy.
        self.guides_api.clear(self.ctx, 'ALL')
        points = arc(x=-.6 * edge, count=80)
        points[30:50, 0] = -1.3 * edge
        points /= np.linalg.norm(points, axis=1, keepdims=True)
        self.guides_api.add_stroke(self.ctx, 'FLOW', points)
        strokes, _edge = self.extract()
        self.assertEqual(sorted(float(np.sign(s.points[:, 0].mean())) for s in strokes), [-1.0, 1.0])
        # Drawn on both sides: still no third copy.
        self.guides_api.add_stroke(self.ctx, 'FLOW', points * (-1, 1, 1))
        self.assertEqual(len(self.extract()[0]), 2)

    def test_gen2_stroke_off_the_surface_is_reported(self):
        """GEN-2: a stroke that the extraction drops never reaches the engine. The screen names it all the same."""
        self.source(level=4)
        api = addon_module('generate.api')
        kept = self.guides_api.add_stroke(self.ctx, 'FLOW', arc())
        lost = self.guides_api.add_stroke(self.ctx, 'LOOP', arc(radius=1.4, start=0, stop=6.2, count=60), closed=True)
        self.generate()
        stored = json.loads(self.low().retopro.report_json)['addon']
        self.assertEqual(stored.get('dropped'), {str(lost): ['LOOP', 'off_surface']})
        missed = api.unfollowed(self.ctx)
        self.assertIn({'id': lost, 'kind': 'LOOP', 'status': 'not_followed', 'reason': 'off_surface'}, missed)
        self.assertNotIn(kept, [entry['id'] for entry in missed if entry['reason'] == 'off_surface'])
        self.go('GENERATE', 2)
        self.assertIn('1 Loop stroke not followed: too far from the surface', screen_text(self.draw_wizard()))
        self.guides_api.clear(self.ctx, 'LOOP')                 # the stroke is gone, and so is its line
        self.assertNotIn(lost, [entry['id'] for entry in api.unfollowed(self.ctx)])

    def test_gen3_regenerate_asks_about_materials_and_attributes(self):
        """GEN-3: materials, paint, creases and sharp marks go with the mesh data, so Regenerate asks first."""
        self.source()
        confirm = bpy.types.RETOPRO_OT_generate.job_confirm

        def changes():
            yield 'material', lambda low: low.data.materials.append(bpy.data.materials.new('Skin'))
            yield 'paint', lambda low: low.data.color_attributes.new('paint', 'BYTE_COLOR', 'CORNER')
            yield 'crease', lambda low: low.data.attributes.new('crease_edge', 'FLOAT', 'EDGE')
            yield 'sharp edge', lambda low: low.data.attributes.new('sharp_edge', 'BOOLEAN', 'EDGE')
            yield 'custom', lambda low: low.data.attributes.new('my mask', 'FLOAT', 'POINT')
        for name, change in changes():
            with self.subTest(name):
                low = self.generate()
                self.assertEqual(confirm(None, self.ctx), '', 'an untouched result is replaced without a question')
                change(low)
                self.assertIn('replaces the retopo', confirm(None, self.ctx))
                self.assertEqual(bpy.ops.retopro.start_over(delete_results=True), {'FINISHED'})
                self.pick_source(bpy.data.objects['Head'])
        # What RetoPro adds itself is no reason to ask: its UV map, its seams, the checker and the preview material.
        low = self.generate()
        self.assertEqual(bpy.ops.retopro.uv_unwrap(), {'FINISHED'})
        self.settings.uv.show_checker = True
        self.assertEqual(confirm(None, self.ctx), '')

    def test_gen4_edits_during_a_run_are_kept(self):
        """GEN-4: the question about manual work is asked before the start. Work done while the job runs is kept."""
        self.source()
        low = self.generate()
        self.use_fake_engine('slow')
        moved = get(low.data.vertices, 'co', 3) + (.5, 0, 0)

        def edit(_op):
            if self.runtime.active.job.progress <= .05:
                return False
            low.data.vertices.foreach_set('co', moved.ravel())
            low.data.update()
        self.assertEqual(self.run_modal('retopro.generate', [edit]), {'FINISHED'})
        kept = bpy.data.objects.get(low.name + '_before')
        self.assertIsNotNone(kept, 'the edited mesh is still there')
        np.testing.assert_allclose(get(kept.data.vertices, 'co', 3), moved, atol=1e-6)
        self.assertEqual(kept.retopro.role, 'NONE', 'it is the artist\'s copy and never the current retopo')
        self.assertEqual(self.low(), low)
        self.assertLess(abs(get(low.data.vertices, 'co', 3)[:, 0].mean()), .1, 'the retopo has the new result')
        self.assertIn(f"kept as '{kept.name}'", self.runtime.message[1])
        # An untouched retopo is replaced as before, without a copy.
        self.use_fake_engine()
        count = len(bpy.data.objects)
        self.assertEqual(self.run_modal('retopro.generate', confirmed=True), {'FINISHED'})
        self.assertEqual(len(bpy.data.objects), count)

    def test_gen6_duplicate_test_does_not_grow_with_points_squared(self):
        """GEN-6: the test for mirrored copies uses a spatial index: same answers, and fast with many points."""
        import time
        curves = addon_module('guides.curves')
        rng = np.random.default_rng(1)
        points, others = rng.normal(size=(300, 3)), rng.normal(size=(400, 3))
        for distance in (.05, .2, .6):
            exact = (np.linalg.norm(points[:, None] - others[None], axis=2).min(1) <= distance).mean()
            self.assertAlmostEqual(curves.share_near(points, others, distance), exact)
            self.assertAlmostEqual(curves.Near(others).share(points, distance), exact)
        self.assertEqual(curves.share_near(points, np.empty((0, 3)), 1.0), 0.0)
        self.assertEqual(curves.Near(others).share(np.empty((0, 3)), 1.0), 0.0)
        many, more = rng.normal(size=(27000, 3)), rng.normal(size=(27000, 3))
        start = time.process_time()
        curves.Near(more).share(many, .01)                      # 24 s of CPU before; a fraction of a second now
        self.assertLess(time.process_time() - start, 5.0)

    def test_vanished_engine_says_what_to_do(self):
        """Verifier's minor point: the engine file disappears after it was checked once."""
        client = addon_module('core.engine_client')
        self.source()
        self.settings.generate.surface_type = 'HARD_SURFACE'
        self.assertEqual(client.engine_status('hard')[0], 'OK')
        os.environ.pop(client.OVERRIDES['hard'])                # the bundled one counts now, and this package has none
        with mock.patch.object(client, 'ROOT', self.tmp('package without engines')):
            with self.assertRaises(RuntimeError) as caught:
                bpy.ops.retopro.generate()
        self.assertIn('This package has no Hard Surface engine for your system. Reinstall RetoPro, or switch Surface '
                      'Type to Organic', str(caught.exception))
        self.assertIsNone(self.low())


# ---------------------------------------------------------------------------------------------------------- UV and bake

class UvAndBake(ReviewBase):
    def bakelib(self):
        folder = os.path.join(assets.addon_dir(), 'workers')
        with mock.patch.object(sys, 'path', [folder, *sys.path]):
            import _bootstrap  # noqa: F401
            import bakelib
        for name in ('_bootstrap', 'bakelib'):
            self.addCleanup(sys.modules.pop, name, None)
        return bakelib

    def test_uvb1_height_of_stacked_uvs_is_measured_from_the_baked_face(self):
        """UVB-1: two faces on the same UV area, 2 apart along their normal. Blender bakes the position of the last
        one, 0.1 above it; measured from the first one that would be 2.1."""
        bakelib = self.bakelib()
        square = np.array([[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]], float)
        co = np.concatenate([square, square + (0, 0, 2)])
        faces = np.array([[0, 1, 2], [0, 2, 3], [4, 5, 6], [4, 6, 7]])
        uv = np.array([[.1, .1], [.9, .1], [.9, .9], [.1, .9]])
        low = type('Surface', (), {})()
        low.co, low.tris = co, faces
        low.uv = np.concatenate([uv[[0, 1, 2]], uv[[0, 2, 3]]] * 2).reshape(-1, 3, 2)
        low.normals = np.tile((0.0, 0.0, 1.0), (4, 3, 1))
        size = 32
        x, y = np.meshgrid((np.arange(size) + .5) / size, (np.arange(size) + .5) / size)
        inside = (x > .1) & (x < .9) & (y > .1) & (y < .9)
        position = np.zeros((size, size, 3), np.float32)
        position[..., 0], position[..., 1] = (x - .1) / .8, (y - .1) / .8
        position[..., 2] = 2.1                                  # the source, 0.1 above the LAST face
        height, valid = bakelib.height_from_position(low, position, inside)
        self.assertGreater(valid.sum(), 500)
        np.testing.assert_allclose(height[valid], .1, atol=1e-5)

    def baked(self, name: str = 'Head'):
        source = assets.to_object(name, *assets.sphere(3))
        self.settings.source.object = source
        low = self.make_low(source, 100)
        self.settings.bake.output_dir = self.tmp('maps')
        manifest = self.make_bake(low)
        return source, low, manifest

    def test_uvb2_maps_of_a_renamed_or_copied_retopo_are_not_overwritten(self):
        """UVB-2: what counts are the files in the other object's manifest, wherever it is and whatever it is called."""
        ops = addon_module('bake.ops')
        JobError = addon_module('core.job').JobError
        source, low, _manifest = self.baked()
        folder = self.tmp('maps')
        ops._check_names(self.ctx, low, folder)                 # its own maps may be replaced
        backup = self.duplicate(low, 'Head_retopo.001')         # its manifest still names Head_retopo_normal.png
        with self.assertRaisesRegex(JobError, "The maps of 'Head_retopo.001' have the same file names"):
            ops._check_names(self.ctx, low, folder)
        backup.name = 'Head_v1'                                 # renamed to keep it
        with self.assertRaisesRegex(JobError, "The maps of 'Head_v1' have the same file names"):
            ops._check_names(self.ctx, low, folder)
        ops._check_names(self.ctx, low, self.tmp('other folder'))
        other = bpy.data.scenes.new('Second')                   # kept in another scene of the file
        self.ctx.scene.collection.objects.unlink(backup)
        other.collection.objects.link(backup)
        with self.assertRaisesRegex(JobError, "The maps of 'Head_v1' have the same file names"):
            ops._check_names(self.ctx, low, folder)
        # Through the operator: nothing is started, and the kept file is as it was.
        path = os.path.join(folder, 'Head_retopo_normal.png')
        before = open(path, 'rb').read()
        with self.assertRaises(RuntimeError) as caught:
            bpy.ops.retopro.bake()
        self.assertIn("The maps of 'Head_v1' have the same file names", str(caught.exception))
        self.assertEqual(open(path, 'rb').read(), before)
        backup.retopro.bake_json = ''                           # a copy without maps is in nobody's way
        ops._check_names(self.ctx, low, folder)

    def color_source(self, bakelib):
        co, tris = assets.sphere(2)
        return assets.to_object('Painted', co, tris, color=np.abs(co))

    def test_uvb3_paint_that_the_material_ignores_is_reported(self):
        """UVB-3: a painted mesh with a plain default material bakes one grey. The bake says why."""
        bakelib = self.bakelib()
        high = self.color_source(bakelib)
        plain = bpy.data.materials.new('Default')
        plain.use_nodes = True
        high.data.materials.append(plain)
        self.assertEqual(bakelib.prepare_color(high), ('EMIT', 'paint_unused'))
        # A material that reads the attribute is what the artist wants: no warning.
        high = self.color_source(bakelib)
        reads = bpy.data.materials.new('Painted')
        reads.use_nodes = True
        tree = reads.node_tree
        node = tree.nodes.new('ShaderNodeVertexColor')
        shader = next(n for n in tree.nodes if n.type == 'BSDF_PRINCIPLED')
        tree.links.new(node.outputs['Color'], shader.inputs['Base Color'])
        high.data.materials.append(reads)
        self.assertEqual(bakelib.prepare_color(high), ('EMIT', ''))
        worker = open(os.path.join(assets.addon_dir(), 'workers', 'bake_worker.py'), encoding='utf-8').read()
        self.assertIn("'paint_unused'", worker, 'the worker turns the code into a sentence')

    def test_uvb4_one_mixed_material_does_not_blacken_metal(self):
        """UVB-4: the DIFFUSE colour pass is black for metal. Each material is prepared for it by itself."""
        bakelib = self.bakelib()
        high = assets.to_object('Gold', *assets.sphere(2))
        gold = bpy.data.materials.new('Gold')
        gold.use_nodes = True
        shader = next(n for n in gold.node_tree.nodes if n.type == 'BSDF_PRINCIPLED')
        shader.inputs['Base Color'].default_value = (.8, .5, .1, 1)
        shader.inputs['Metallic'].default_value = 1.0
        mixed = bpy.data.materials.new('Mixed')
        mixed.use_nodes = True
        tree = mixed.node_tree
        inner = next(n for n in tree.nodes if n.type == 'BSDF_PRINCIPLED')
        inner.inputs['Metallic'].default_value = 1.0
        mix, output = tree.nodes.new('ShaderNodeMixShader'), tree.get_output_node('CYCLES')
        tree.links.new(inner.outputs[0], mix.inputs[1])
        tree.links.new(mix.outputs[0], output.inputs['Surface'])
        high.data.materials.append(gold)
        high.data.materials.append(mixed)
        self.assertEqual(bakelib.prepare_color(high), ('DIFFUSE', 'color_approximate'))
        surface = bakelib._feeding(gold.node_tree.get_output_node('CYCLES').inputs['Surface']).node
        self.assertEqual(surface.type, 'BSDF_DIFFUSE', 'the readable material shows its colour in the diffuse pass')
        np.testing.assert_allclose(surface.inputs['Color'].default_value[:3], (.8, .5, .1), atol=1e-6)
        self.assertEqual(inner.inputs['Metallic'].default_value, 0.0, 'and the other one is no longer metal')

    def test_uvb5_unwrap_again_keeps_a_map_that_was_edited_by_hand(self):
        """UVB-5: 'Your UV maps are kept' also holds for RetoProUV once the artist has moved its islands."""
        uv_api = addon_module('uv.api')
        source = self.source()
        low = self.generate()
        self.assertEqual(bpy.ops.retopro.uv_unwrap(), {'FINISHED'})
        self.assertEqual(bpy.ops.retopro.uv_unwrap(), {'FINISHED'})
        self.assertEqual([layer.name for layer in low.data.uv_layers], ['RetoProUV'], 'nothing to keep: no copy')
        self.assertFalse(uv_api.edited_by_hand(low))
        edited = get(low.data.uv_layers['RetoProUV'].uv, 'vector', 2) * .5 + .25
        low.data.uv_layers['RetoProUV'].uv.foreach_set('vector', edited.ravel())
        self.assertTrue(uv_api.edited_by_hand(low))
        self.assertEqual(bpy.ops.retopro.uv_unwrap(), {'FINISHED'})
        names = [layer.name for layer in low.data.uv_layers]
        self.assertEqual(names, ['RetoProUV', 'RetoProUV edited'])
        np.testing.assert_allclose(get(low.data.uv_layers['RetoProUV edited'].uv, 'vector', 2), edited, atol=1e-6)
        self.assertFalse(np.allclose(get(low.data.uv_layers['RetoProUV'].uv, 'vector', 2), edited, atol=1e-3))
        self.assertEqual((low.retopro.uv_layer, low.data.uv_layers.active.name), ('RetoProUV', 'RetoProUV'))
        # Use My UVs accepts an edited RetoProUV as the artist's map, and a later unwrap keeps that one too.
        low.data.uv_layers.remove(low.data.uv_layers['RetoProUV edited'])
        low.data.uv_layers['RetoProUV'].uv.foreach_set('vector', edited.ravel())
        self.assertEqual(bpy.ops.retopro.uv_use_existing(), {'FINISHED'})
        self.assertEqual((low.retopro.uv_layer, low.retopro.uv_origin), ('RetoProUV', 'USER'))
        self.assertEqual(bpy.ops.retopro.uv_unwrap(), {'FINISHED'})
        np.testing.assert_allclose(get(low.data.uv_layers['RetoProUV edited'].uv, 'vector', 2), edited, atol=1e-6)
        del source

    def test_uvb6_displacement_preview_knows_the_scale_at_the_bake(self):
        """UVB-6: the map holds world distances, and OBJECT space multiplies by the object's scale."""
        preview = addon_module('result.preview')
        source, low, manifest = self.baked()
        entries = self.make_bake(low, ('NORMAL', 'HEIGHT'))

        def scale_input(low_scale):
            stored = {**entries, **({'low_scale': low_scale} if low_scale else {})}
            low.retopro.bake_json = json.dumps(stored)
            self.settings.result.preview_mode = 'DISPLACEMENT'
            preview.apply(self.ctx)
            material = next(m for m in low.data.materials if m is not None)
            node = next(n for n in material.node_tree.nodes if n.type == 'DISPLACEMENT')
            self.assertEqual(node.space, 'OBJECT')
            return node.inputs['Scale'].default_value
        self.assertAlmostEqual(scale_input(None), 1.0)          # a manifest of an older version
        self.assertAlmostEqual(scale_input(1.0), 1.0)
        self.assertAlmostEqual(scale_input(2.0), .5)            # baked at scale 2: 0.1 in the map is 0.05 of its units
        del source, manifest

    def test_a_kept_height_map_keeps_the_scale_of_its_own_bake(self):
        """Height baked at scale 1, then both objects made twice as large and only Normal baked: the height map is
        still one of scale 1, and so must its preview be."""
        ops, preview = addon_module('bake.ops'), addon_module('result.preview')
        _source, low, _manifest = self.baked()
        for earlier, wanted in (({'low_scale': 1.0, 'low_even': True}, 1.0), ({'low_scale': 4.0}, .25), ({}, 1.0)):
            with self.subTest(earlier=earlier):
                manifest = {**self.make_bake(low, ('NORMAL', 'HEIGHT')), **earlier}
                base = {k: manifest[k] for k in ('low_key', 'source_key', 'uv_layer')}
                base.update(low_scale=2.0, low_even=False)
                new = {'NORMAL': manifest['maps']['NORMAL']}
                for _bake in range(2):                          # also when it is kept a second time
                    manifest = ops.merge(manifest, base, new, [], [], {})
                low.retopro.bake_json = json.dumps(manifest)
                self.settings.result.preview_mode = 'DISPLACEMENT'
                preview.apply(self.ctx)
                material = next(m for m in low.data.materials if m is not None)
                node = next(n for n in material.node_tree.nodes if n.type == 'DISPLACEMENT')
                self.assertEqual((node.space, node.inputs['Scale'].default_value), ('OBJECT', wanted))

    def test_uvb7_and_uvb10_manifest_keys(self):
        """UVB-7, UVB-10 and WIZ-3 for Bake: a bake records where the retopo lay, how it was shaded and the colours of
        the source; the notices and the maps that a later bake keeps follow them. Changed for AF2-2 of round two:
        finished maps do not go out of date when the retopo is moved, so the Bake step has no notice for that; the
        next bake still does not mix maps of two placements."""
        ops, step = addon_module('bake.ops'), addon_module('bake.step')
        bridge = addon_module('core.mesh_bridge')
        source, low, manifest = self.baked()
        source.data.color_attributes.new('Col', 'FLOAT_COLOR', 'POINT')
        manifest.update(placement=self.scene_core.placement(source, low), shading_key=bridge.shading_key(low.data),
                        color_key=bridge.color_key(source), low_scale=1.0)
        manifest['maps']['COLOR'] = dict(manifest['maps']['NORMAL'], type='COLOR')
        low.retopro.bake_json = json.dumps(manifest)
        self.source_api.source_key(self.ctx, refresh=True)
        self.assertEqual(step.stale(self.ctx), '')

        low.location.x = 3                                      # moved aside to compare, and not moved back
        self.ctx.view_layer.update()
        self.assertEqual(step.stale(self.ctx), '', 'AF2-2: finished maps live in the UV map')
        base = {k: manifest[k] for k in ('low_key', 'source_key', 'uv_layer', 'shading_key', 'color_key')}
        new = {'AO': dict(manifest['maps']['NORMAL'], type='AO')}
        merged = ops.merge(manifest, {**base, 'placement': self.scene_core.placement(source, low)}, new, [], [], {})
        self.assertEqual(list(merged['maps']), ['AO'], 'maps of another placement are not kept as valid')
        low.location.x = 0
        self.ctx.view_layer.update()
        self.assertEqual(step.stale(self.ctx), '')

        low.data.shade_flat()                                   # a tangent-space normal map fits only its normals
        self.assertIn('shading of the retopo', step.stale(self.ctx))
        merged = ops.merge(manifest, {**base, 'placement': manifest['placement'],
                                      'shading_key': bridge.shading_key(low.data)}, new, [], [], {})
        self.assertEqual(list(merged['maps']), ['AO'])
        low.data.shade_smooth()
        self.assertEqual(step.stale(self.ctx), '')

        get_color = source.data.color_attributes['Col'].data
        get_color.foreach_set('color', np.full(len(get_color) * 4, .25, np.float32))
        self.assertIn('colours of the source changed', step.stale(self.ctx))
        merged = ops.merge(manifest, {**base, 'placement': manifest['placement'],
                                      'color_key': bridge.color_key(source)}, new, [], [], {})
        self.assertEqual(list(merged['maps']), ['NORMAL', 'AO'], 'only the colour map is out of date')
        # Unchanged keys keep everything, and a manifest without the new keys is judged as before.
        merged = ops.merge(manifest, {**base, 'placement': manifest['placement']}, new, [], [], {})
        self.assertEqual(list(merged['maps']), ['NORMAL', 'AO', 'COLOR'])
        old = {k: v for k, v in manifest.items() if k not in ('placement', 'shading_key', 'color_key', 'low_scale')}
        self.assertEqual(list(ops.merge(old, base, new, [], [], {})['maps']), ['NORMAL', 'AO', 'COLOR'])

    def test_uvb7_a_bake_that_missed_the_source_keeps_the_earlier_maps(self):
        """UVB-7: nearly every ray missed. Such maps never replace good ones, and the message says why."""
        ops = addon_module('bake.ops')
        source, low, _manifest = self.baked()
        path = os.path.join(self.tmp('maps'), 'Head_retopo_normal.png')
        before = open(path, 'rb').read()
        work = self.tmp('work')
        os.makedirs(work)
        new = os.path.join(work, 'Head_retopo_normal.png')
        with open(new, 'wb') as fh:
            fh.write(b'worthless')
        entry = {'type': 'NORMAL', 'ok': True, 'file': new, 'width': 16, 'height': 16, 'colorspace': 'Non-Color'}

        def finish(miss):
            operator = mock.MagicMock()
            operator._low_uid, operator._source_uid = low.session_uid, source.session_uid
            operator._output_dir, operator._warnings = self.tmp('maps'), []
            operator._base = {'low_key': '', 'source_key': '', 'uv_layer': 'RetoProUV'}
            job = mock.MagicMock(report={'maps': [entry], 'cage': {}, 'miss_ratio': miss}, warnings=[], elapsed=3.0)
            return ops.RETOPRO_OT_bake.job_finish(operator, self.ctx, job, work)
        with self.assertRaisesRegex(addon_module('core.job').JobError,
                                    '97% of the map found no surface of the high-res mesh.*earlier maps were kept'):
            finish(.97)
        self.assertEqual(open(path, 'rb').read(), before)
        self.assertEqual(ops.MISS_LIMIT, .5)


# ------------------------------------------------------------------------------------------------------------- tools

class Tools(RetoProTest):
    def setUp(self):
        pass                                    # plain Python: no scene, no addon

    def load(self):
        path = os.path.join(os.path.dirname(assets.TESTS), 'tools', 'dev_install.py')
        spec = importlib.util.spec_from_file_location('dev_install_under_test', path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_pkg5_enable_without_a_shell(self):
        """PKG-5: Windows cannot start tools/blender-isolated.sh. There Blender is started directly, isolated the same
        way, and the printed start command is one that its shell understands."""
        from pathlib import Path
        tool = self.load()
        profile = Path('C:/rp') if os.name != 'posix' else Path('/tmp/rp profile')
        with mock.patch.dict(os.environ, {'BLENDER': 'C:/Blender/blender.exe'}):
            command, env = tool.enable_command(profile, posix=False)
            hint = tool.start_hint(profile, posix=False)
        self.assertEqual(command[:3], ['C:/Blender/blender.exe', '-b', '--factory-startup'])
        self.assertNotIn(str(tool.WRAPPER), command)
        for name in ('RESOURCES', 'CONFIG', 'SCRIPTS', 'EXTENSIONS'):
            self.assertEqual(env[f'BLENDER_USER_{name}'], str(profile / name.lower()))
            self.assertIn(f'set "BLENDER_USER_{name}={profile / name.lower()}"', hint)
        self.assertNotIn('\\\n', hint, 'no POSIX line continuation')
        self.assertIn('"C:/Blender/blender.exe"', hint)
        command, env = tool.enable_command(profile, posix=True)
        self.assertEqual(command[0], str(tool.WRAPPER))
        self.assertIn('BLENDER_USER_RESOURCES="', tool.start_hint(profile, posix=True))
        # A Blender that cannot be started is an ordinary message, not a traceback.
        with mock.patch.object(tool, 'link', lambda _profile: profile / 'x'), \
                mock.patch.object(tool.subprocess, 'run', side_effect=OSError(193, 'not a valid application')), \
                mock.patch.object(sys, 'argv', ['dev_install.py', '--profile', str(profile), '--enable']), \
                mock.patch('sys.stderr') as stderr, mock.patch('builtins.print'):
            self.assertEqual(tool.main(), 1)
        del stderr



class RealEngines(ReviewBase):
    """GEN-1 with the installed engines: what the artist gets, not only what the addon sends."""

    def run_density(self, core: str, side: float) -> tuple[list, list]:
        bpy.ops.wm.read_homefile(use_factory_startup=True, use_empty=True)
        self.use_real_engine(core)
        exchange, api = addon_module('core.exchange'), addon_module('generate.api')
        source = assets.to_object('Head', *assets.blob(5))
        self.pick_source(source)
        self.ctx.view_layer.update()
        props = self.settings.generate
        props.surface_type = 'HARD_SURFACE' if core == 'hard' else 'ORGANIC'
        props.symmetry_x, props.target_quads = True, 3000
        surface = self.guides_api._Surface(self.ctx, source)
        edge = exchange.nominal_edge(surface.area, 3000)
        points = surface.snap(arc(x=side * edge) * 1.2, 2.0)[0]
        points[:, 0] = side * edge                              # back to the wanted distance from the plane
        points = surface.snap(points, 2.0)[0]
        self.assertLess(np.abs(points[:, 0] - side * edge).max(), .3 * edge, 'the line runs where it should')
        stroke = self.guides_api.add_stroke(self.ctx, 'DENSITY', points, density=.35)
        self.assertEqual(bpy.ops.retopro.generate(), {'FINISHED'})
        report = api.report(self.ctx)
        records = [(entry.get('status'), entry.get('reason')) for entry in report['strokes'] if entry['id'] == stroke]
        return records, [entry for entry in api.unfollowed(self.ctx) if entry['id'] == stroke]

    def test_gen1_density_near_the_plane_on_the_cut_side_is_followed(self):
        for core in ('organic', 'hard'):
            with self.subTest(core=core):
                records, missed = self.run_density(core, -.5)
                self.assertIn('followed', [status for status, _reason in records], records)
                self.assertEqual(missed, [], 'the screen does not call the stroke ignored')


class RealUndo(ReviewBase):
    def shading(self) -> list[str]:
        return [area.spaces.active.shading.type for screen in bpy.data.screens for area in screen.areas
                if area.type == 'VIEW_3D']

    def test_wiz6_undo_from_done_puts_the_shading_back(self):
        """WIZ-6 with Blender's own undo: Next from Bake to Done switches the viewports to Material Preview, and
        undoing that step returns the wizard to Bake. The shading follows."""
        bpy.ops.wm.read_homefile(use_factory_startup=True)      # with screens, so that there are viewports
        source = assets.to_object('Head', *assets.sphere(3))
        self.pick_source(source)
        low = self.make_low(source, 100)
        self.settings.bake.output_dir = self.tmp('maps')
        self.make_bake(low)
        self.go('BAKE')
        before = self.shading()
        self.assertIn('SOLID', before)
        self.assertEqual(bpy.ops.ed.undo_push(message='at Bake'), {'FINISHED'})
        self.assertEqual(bpy.ops.retopro.step_next(), {'FINISHED'})
        self.assertEqual(self.settings.wizard.step, 'DONE')
        self.assertEqual(set(self.shading()), {'MATERIAL'})
        self.assertEqual(bpy.ops.ed.undo_push(message='at Done'), {'FINISHED'})
        self.assertEqual(bpy.ops.ed.undo(), {'FINISHED'})
        self.assertEqual(self.settings.wizard.step, 'BAKE', 'undo has put the step back')
        self.assertEqual(self.shading(), before, 'and the handler the shading')
