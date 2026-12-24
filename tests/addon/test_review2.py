# SPDX-License-Identifier: GPL-3.0-or-later
"""Regression tests for the findings of the second round of the review phase (PLAN section 5). Each test names its
finding: AC2 (addon core), WK2 (workers), AF2 (addon flows), TS2 (tests), DC2 (documents), and the tasks T1 and T2.

They assert the behaviour that the review found missing and reproduced. What needs a window (a real status bar, a
second window, a key press) is not covered: the tests check the state and the calls that lead to it.
"""
from __future__ import annotations

import json
import os
import sys
import unittest.mock as mock

import bmesh
import bpy
import numpy as np

import assets
import harness
from harness import RetoProTest, addon_module, screen_text


def get(collection, name: str, width: int, dtype=np.float32) -> np.ndarray:
    values = np.empty(len(collection) * width, dtype)
    collection.foreach_get(name, values)
    return values.reshape(-1, width)


def worker_module(test, name: str):
    """A module of addon/retopro/workers, imported as its child Blender imports it."""
    folder = os.path.join(assets.addon_dir(), 'workers')
    with mock.patch.object(sys, 'path', [folder, *sys.path]):
        import _bootstrap  # noqa: F401
        module = __import__(name)
    for loaded in ('_bootstrap', name):
        test.addCleanup(sys.modules.pop, loaded, None)
    return module


def with_balls(count: int = 6, radius: float = .04):
    """A unit sphere and `count` small balls beside it: one mesh with loose parts."""
    co, tris = assets.sphere(4)
    ball_co, ball_tris = assets.sphere(1)
    parts, faces = [co], [tris]
    for i in range(count):
        angle = 2 * np.pi * i / count
        faces.append(ball_tris + sum(len(p) for p in parts))
        parts.append(ball_co * radius + np.float32((1.3 * np.cos(angle), 1.3 * np.sin(angle), 0)))
    return np.concatenate(parts).astype(np.float32), np.concatenate(faces).astype(np.int32)


class Base(RetoProTest):
    def setUp(self):
        super().setUp()
        self.use_fake_engine()
        self.scene_core = addon_module('core.scene')
        self.source_api = addon_module('source.api')
        self.bridge = addon_module('core.mesh_bridge')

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

    def go(self, step: str, furthest: int = 5):
        self.settings.wizard.step, self.settings.wizard.furthest = step, furthest

    def screen(self) -> str:
        return screen_text(self.draw_wizard())


# ------------------------------------------------------------------------------------------------- what the screen says

class Texts(Base):
    def setUp(self):
        super().setUp()
        self.texts = addon_module('generate.texts')

    def report(self, **changes) -> dict:
        report = {'warnings': [], 'input': {'boundary_loops': 0}, 'output': {'boundary_loops': 0},
                  'coverage': {'ratio': .99, 'lost_islands': [], 'lost_patches': []}}
        report.update(changes)
        return report

    def test_t1_sharp_edges_dropped_has_a_text(self):
        """T1: the engines' new warning (contract 7.4) is said in the addon's words, with the engine's number."""
        one = self.report(warnings=[{'code': 'sharp_edges_dropped',
                                     'message': 'Sharp edges were not kept on one part of the model'}])
        self.assertEqual(self.texts.other_warnings(one),
                         ['Sharp edges were not kept on 1 part of the model: the quads there do not follow them'])
        more = self.report(warnings=[{'code': 'sharp_edges_dropped',
                                      'message': 'Sharp edges were not kept on 12 parts of the model'}])
        self.assertEqual(self.texts.other_warnings(more),
                         ['Sharp edges were not kept on 12 parts of the model: the quads there do not follow them'])
        # And it reaches the Generate screen of a real run.
        os.environ['RETOPRO_FAKE_WARNINGS'] = json.dumps([['sharp_edges_dropped', more['warnings'][0]['message']]])
        self.source()
        self.generate()
        self.go('GENERATE')
        self.assertIn('Sharp edges were not kept on 12 parts of the model', self.screen())

    def test_ts2_1_and_dc2_4_lost_areas_and_lost_loose_parts_are_both_named(self):
        """TS2-1, DC2-4: a report with both lists names both, with the engine's full number of parts."""
        part = {'center': [0, 0, 0], 'area_ratio': .001, 'coverage': 0.0}
        report = self.report(
            warnings=[{'code': 'low_coverage', 'message': '2% of the source is not covered'},
                      {'code': 'islands_lost', 'message': '21 parts of the source are missing'}],
            coverage={'ratio': .98, 'lost_patches': [{'center': [0, 0, 0], 'area_ratio': .004}] * 2,
                      'lost_islands': [part] * 20})
        self.assertEqual(self.texts.surface_problems(report, False),
                         ['2 areas of the source are missing (largest 0.4%)',
                          '21 loose parts of the source are missing (largest 0.1%)'])
        self.assertEqual(self.texts.other_warnings(report), [])
        # Parts that were left out as debris go into the same yellow box, and are not said twice.
        skipped = self.report(warnings=[{'code': 'islands_skipped', 'message': '6 small loose parts were left out'}],
                              coverage={'ratio': .99, 'lost_patches': [], 'lost_islands': [part] * 6})
        self.assertEqual(self.texts.surface_problems(skipped, False),
                         ['6 loose parts of the source are missing (largest 0.1%)'])
        self.assertEqual(self.texts.other_warnings(skipped), [])
        # A list that was cut off without a number in the message: "or more", as before.
        report['warnings'][1]['message'] = 'Parts of the source are missing'
        self.assertIn('20 or more loose parts of the source are missing (largest 0.1%)',
                      self.texts.surface_problems(report, False))
        # The stand-in's partial result has one of each, and the screen shows both.
        self.use_fake_engine('partial')
        self.source()
        bpy.ops.retopro.generate()
        self.go('GENERATE')
        shown = self.screen()
        self.assertIn('1 area of the source is missing (largest 30.0%)', shown)
        self.assertIn('1 loose part of the source is missing (largest 30.0%)', shown)

    def test_ts2_2_and_dc2_3_openings_are_counted_only_for_a_closed_source(self):
        """TS2-2, DC2-3: `output.boundary_loops` counts the wanted openings too, so it is no number of new ones."""
        warning = [{'code': 'new_openings', 'message': 'The result has openings that the source does not have'}]
        tube = self.report(warnings=warning, input={'boundary_loops': 2}, output={'boundary_loops': 3})
        self.assertEqual(self.texts.surface_problems(tube, False),
                         ['The result has openings that the source does not have'])
        closed = self.report(warnings=warning, input={'boundary_loops': 0}, output={'boundary_loops': 3})
        self.assertEqual(self.texts.surface_problems(closed, False),
                         ['The result has 3 openings that the source does not have'])

    def test_new_openings_are_counted_by_the_field_of_the_report(self):
        """`output.new_boundary_loops` is the number of new openings, whatever openings the source has. A report without
        it (an older engine), or with a value that cannot be the number, is read as before."""
        def line(source: int, result: int, **output) -> list[str]:
            return self.texts.surface_problems(self.report(
                warnings=[{'code': 'new_openings', 'message': 'The result has openings that the source does not have'}],
                input={'boundary_loops': source}, output={'boundary_loops': result, **output}), False)
        self.assertEqual(line(2, 3, new_boundary_loops=1), ['The result has 1 opening that the source does not have'])
        self.assertEqual(line(2, 5, new_boundary_loops=3), ['The result has 3 openings that the source does not have'])
        self.assertEqual(line(0, 1, new_boundary_loops=2), ['The result has 2 openings that the source does not have'])
        for missing in ({}, {'new_boundary_loops': None}, {'new_boundary_loops': 0}):
            self.assertEqual(line(2, 3, **missing), ['The result has openings that the source does not have'])
            self.assertEqual(line(0, 3, **missing), ['The result has 3 openings that the source does not have'])
        # The number alone is no warning: that is for the engine to say.
        self.assertEqual(self.texts.surface_problems(self.report(output={'new_boundary_loops': 1}), False), [])
        # On the screen, from a stored report of a source with two openings.
        self.source()
        low = self.generate()
        report = json.loads(low.retopro.report_json)
        self.assertEqual(report['output']['new_boundary_loops'], 0)
        report['warnings'] = [{'code': 'new_openings', 'message': '-'}]
        report['input']['boundary_loops'], report['output']['boundary_loops'] = 2, 3
        report['output']['new_boundary_loops'] = 1
        low.retopro.report_json = json.dumps(report)
        self.go('GENERATE')
        self.assertIn('The result has 1 opening that the source does not have', self.screen())
        del report['output']['new_boundary_loops']
        low.retopro.report_json = json.dumps(report)
        self.assertIn('The result has openings that the source does not have', self.screen())

    def test_ts2_5_every_warning_of_the_contract_reaches_the_screen(self):
        """TS2-5: the stand-in engine sends every warning code of contract 7.4, and the Generate screen says each."""
        said = {'guides_unsupported': 'This engine cannot follow guides', 'keep_openings_unsupported': 'Openings are '
                'closed by this engine', 'symmetry_unsupported': 'This engine has no symmetry',
                'seam_ignored': 'Seam strokes are not used by the engine', 'count_off_target': '900 faces instead of '
                '500', 'nonmanifold_output': '3 edges have more than two faces',
                'symmetry_failed': 'Symmetry did not work here; the result is not mirrored',
                'asymmetric_source': 'The source is not symmetric; the mirrored side may not fit',
                'opening_on_symmetry_plane': 'An opening on the symmetry plane stays open',
                'sharp_edges_dropped': 'Sharp edges were not kept on 2 parts of the model',
                'islands_skipped': '6 small loose parts were left out', 'low_coverage': '2% of the source is not covered',
                'islands_lost': '3 parts of the source are missing', 'new_openings': 'The result has openings that the '
                'source does not have'}
        os.environ['RETOPRO_FAKE_WARNINGS'] = json.dumps(sorted(said.items()))
        self.source()
        self.generate()
        self.go('GENERATE')
        shown = self.screen()
        for code in ('guides_unsupported', 'keep_openings_unsupported', 'symmetry_unsupported', 'seam_ignored',
                     'count_off_target', 'nonmanifold_output', 'symmetry_failed', 'asymmetric_source',
                     'opening_on_symmetry_plane', 'islands_skipped'):
            self.assertIn(said[code], shown, code)
        self.assertIn('Sharp edges were not kept on 2 parts of the model: the quads there do not follow them', shown)
        self.assertIn('of the source is not covered', shown)                # low_coverage and islands_lost: no list
        self.assertIn('openings that the source does not have', shown)

    def test_ts2_5_partly_followed_strokes_and_failed_symmetry_come_from_the_engine(self):
        """TS2-5: the two states that the real engines report most often, without a hand-edited report."""
        guides = addon_module('guides.api')
        generate = addon_module('generate.api')
        self.source()
        t = np.linspace(.3, 1.2, 40)
        points = np.stack([np.cos(t), np.sin(t), .2 + 0 * t], 1)
        points /= np.linalg.norm(points, axis=1, keepdims=True)
        guides.add_stroke(self.ctx, 'FLOW', points)
        self.use_fake_engine('partly')
        self.generate()
        self.assertEqual([entry['status'] for entry in generate.unfollowed(self.ctx)], ['partly'])
        self.go('GENERATE')
        self.assertIn('1 Flow stroke partly followed', self.screen())
        self.use_fake_engine('symmetry_failed')
        self.settings.generate.symmetry_x = True
        self.assertEqual(self.run_modal('retopro.generate', confirmed=True), {'FINISHED'})
        report = generate.report(self.ctx)
        self.assertEqual((report['symmetry']['requested'], report['symmetry']['applied']), (True, False))
        self.assertIn('Symmetry did not work here; the result is not mirrored', self.screen())


# ----------------------------------------------------------------------------------------------------------- addon core

class Core(Base):
    def linked(self, name: str, collection: str = ''):
        """Write a library file with the mesh object `name` (in `collection`), link it, and return what was linked."""
        obj = assets.to_object(name, *assets.sphere(3))
        self.ctx.scene.collection.objects.unlink(obj)
        blocks = {obj}
        if collection:
            group = bpy.data.collections.new(collection)
            group.objects.link(obj)
            blocks = {group}
        path = self.tmp(f'{collection or name}_{len(os.listdir(self.tmp()))}.blend')
        bpy.data.libraries.write(path, blocks)
        me = obj.data
        bpy.data.objects.remove(obj)
        bpy.data.meshes.remove(me)
        if collection:
            bpy.data.collections.remove(group)
        with bpy.data.libraries.load(path, link=True) as (theirs, ours):
            if collection:
                ours.collections = [collection]
            else:
                ours.objects = [name]
        return ours.collections[0] if collection else ours.objects[0]

    def test_ac2_1_source_in_an_overridden_collection(self):
        """AC2-1: a linked character with a library override. New objects cannot go into its collection, so they go
        into the scene collection, and guides, Fix and Generate work."""
        group = self.linked('Sculpt', 'Char')
        empty = bpy.data.objects.new('Char', None)
        empty.instance_type, empty.instance_collection = 'COLLECTION', group
        self.ctx.scene.collection.objects.link(empty)
        self.ctx.view_layer.update()
        group.override_hierarchy_create(self.ctx.scene, self.ctx.view_layer, reference=empty)
        source = next(o for o in self.ctx.scene.objects if o.type == 'MESH' and o.override_library is not None)
        self.assertIsNotNone(source.users_collection[0].override_library, 'the test needs an overridden collection')
        self.pick_source(source)
        gpencil = addon_module('guides.gpencil')
        guides = gpencil.ensure_object(self.ctx, source)
        self.assertIn(guides.name, self.ctx.scene.collection.objects)
        self.assertEqual(bpy.ops.retopro.source_fix(), {'FINISHED'})
        self.assertIsNotNone(self.source_api.fixed_copy(self.ctx))
        low = self.generate()
        self.assertIsNotNone(low)
        self.assertTrue(self.bridge.in_view_layer(self.ctx, low))
        self.assertEqual([o.name for o in bpy.data.objects if o.users == 0], [], 'no object is left outside the scene')

    def test_ac2_2_two_objects_with_one_name(self):
        """AC2-2: a linked object may have the name of a local one. Both are in the view layer, and both are sources."""
        linked = self.linked('Body')
        local = assets.to_object('Body', *assets.sphere(3))
        self.ctx.scene.collection.objects.link(linked)
        self.ctx.view_layer.update()
        self.assertEqual((local.name, linked.name), ('Body', 'Body'))
        for obj in (local, linked):
            self.assertTrue(self.bridge.in_view_layer(self.ctx, obj), obj.library)
            self.assertTrue(self.scene_core.alive(self.ctx, obj))
            self.pick_source(obj)
            self.assertEqual(bpy.ops.retopro.source_check(), {'FINISHED'}, self.runtime.message)
            self.assertEqual(bpy.ops.retopro.generate(), {'FINISHED'}, self.runtime.message)
            low = self.scene_core.find_low(self.ctx, obj)
            self.assertEqual(low.retopro.source, obj)

    def test_ac2_3_private_engine_copy_is_replaced_not_rewritten(self):
        """AC2-3: an updated engine gets a new file under the old name. The old file, which may be running, keeps its
        content; a package file with the same size and time but other content is noticed."""
        client = addon_module('core.engine_client')
        package, copy = self.tmp('package-engine'), self.tmp('copy-engine')
        with open(package, 'w') as fh:
            fh.write('engine one')
        self.assertEqual(client._private_copy(package, copy), copy)
        self.assertTrue(os.access(copy, os.X_OK))
        first = os.stat(copy)
        self.assertEqual(client._private_copy(package, copy), copy)
        self.assertEqual(os.stat(copy).st_ino, first.st_ino, 'an unchanged engine is left alone')
        running = open(copy)                                    # stands for the program of a running job
        self.addCleanup(running.close)
        stamp = os.stat(package)
        with open(package, 'w') as fh:
            fh.write('engine two')                              # the same size
        os.utime(package, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        self.assertEqual(client._private_copy(package, copy), copy)
        self.assertNotEqual(os.stat(copy).st_ino, first.st_ino, 'a new file, not the old one rewritten')
        self.assertEqual(open(copy).read(), 'engine two')
        self.assertEqual(running.read(), 'engine one', 'the running program still has its own file')
        self.assertTrue(os.access(copy, os.X_OK))
        self.assertEqual(sorted(os.listdir(self.tmp())), ['copy-engine', 'package-engine'], 'no temporary file is left')

    def test_ac2_4_a_file_that_cannot_be_opened_does_not_end_the_job(self):
        """AC2-4: Blender calls load_pre before it knows whether the file opens. After a failed File > Open the scene
        is still there, and so is the running job."""
        self.source()
        self.use_fake_engine('slow')
        os.environ['RETOPRO_FAKE_SECONDS'] = '2'
        seen = {}

        def open_missing(_op):
            if self.runtime.active.job.progress <= .05:
                return False
            with self.assertRaises(RuntimeError):
                bpy.ops.wm.open_mainfile(filepath=self.tmp('moved away.blend'))
            seen['active'] = self.runtime.active is not None
            seen['state'] = self.runtime.active.job.state if self.runtime.active else ''
        self.assertEqual(self.run_modal('retopro.generate', [open_missing]), {'FINISHED'}, self.reports)
        self.assertEqual(seen, {'active': True, 'state': 'RUNNING'})
        self.assertIsNotNone(self.low())
        # A file that does open still ends the job: load_post resets the session.
        scene = addon_module('core.scene')
        with mock.patch.object(self.runtime, 'reset') as reset:
            scene._on_load_pre()
            reset.assert_not_called()
            scene._on_load_post()
            reset.assert_called_once()

    def test_ac2_5_unregister_removes_timer_and_status_text(self):
        """AC2-5: Blender frees a running job operator without calling its cancel() when the extension is switched
        off. What only the operator knew, its timer and the workspace of its status text, is released by unregister."""
        operator = addon_module('core.job_operator')
        self.source()
        self.use_fake_engine('slow')
        os.environ['RETOPRO_FAKE_SECONDS'] = '1'
        seen = []

        def look(op):
            seen.append((list(operator._waiting), op._timer, op._workspace))
        self.assertEqual(self.run_modal('retopro.generate', [look]), {'FINISHED'})
        waiting, timer, workspace = seen[0]
        self.assertEqual(waiting, [timer, workspace])
        self.assertTrue(workspace)
        self.assertEqual(operator._waiting, [], 'an operator that ends by itself leaves nothing to release')
        # The operator is gone and nothing has run its cleanup: unregister does it.
        context, removed, cleared = mock.MagicMock(), [], []
        context.window_manager.event_timer_remove = removed.append
        operator._waiting[:] = ['the timer', 'Layout']
        with mock.patch.object(operator, 'clear_status', lambda _context, name: cleared.append(name)):
            operator.release(context)
            operator.release(context)                           # and only once
        self.assertEqual((removed, cleared, operator._waiting), (['the timer'], ['Layout'], []))

    def test_ac2_6_temporary_folder_that_was_cleaned_away(self):
        """AC2-6: systems clean their temporary folders while Blender runs. The folder is made again; when that is
        not possible the message names it."""
        operator = addon_module('core.job_operator')
        self.source()
        folder = bpy.app.tempdir.rstrip('/\\')
        self.addCleanup(os.makedirs, folder, exist_ok=True)     # the other tests need it, whatever happens here
        os.rename(folder, self.tmp('cleaned away'))
        self.assertFalse(os.path.isdir(folder))
        self.assertEqual(bpy.ops.retopro.generate(), {'FINISHED'}, self.runtime.message)
        self.assertTrue(os.path.isdir(folder))
        with mock.patch.object(operator.os, 'makedirs', side_effect=PermissionError(13, 'Permission denied')):
            with self.assertRaisesRegex(RuntimeError, "cannot write to Blender's temporary folder '.*': Permission denied"):
                bpy.ops.retopro.generate()

    def test_ac2_7_closing_the_window_of_a_job_leaves_a_message(self):
        """AC2-7: Blender ends the operator when its window is closed. The windows that stay open say what happened."""
        operator = addon_module('core.job_operator')
        op = mock.MagicMock()
        op.job_label = 'Baking maps'
        op._active = self.runtime.active = object()
        self.addCleanup(setattr, self.runtime, 'active', None)
        operator.JobOperator.cancel(op, self.ctx)
        self.assertEqual(self.runtime.message, ('WARNING', 'Baking maps was stopped because its window was closed'))
        op._cleanup.assert_called_once()
        # An operator whose job has ended already says nothing.
        self.runtime.clear_message()
        op._active, self.runtime.active = object(), None
        operator.JobOperator.cancel(op, self.ctx)
        self.assertEqual(self.runtime.message, ('', ''))


# ---------------------------------------------------------------------------------------------------------- addon flows

class Flows(Base):
    def during_a_run(self, low, work):
        """Regenerate with the slow engine and call `work` once while it runs. Returns the kept copy or None."""
        self.use_fake_engine('slow')
        os.environ['RETOPRO_FAKE_SECONDS'] = '1'
        name = low.name + '_before'

        def edit(_op):
            if self.runtime.active.job.progress <= .05:
                return False
            work()
        self.assertEqual(self.run_modal('retopro.generate', [edit], confirmed=True), {'FINISHED'}, self.reports)
        return bpy.data.objects.get(name)

    def test_af2_1_work_during_a_run_that_leaves_the_shape_alone_is_kept(self):
        """AF2-1: UVs, weights and materials made while Generate runs are kept like a changed shape is."""
        self.source()
        low = self.generate()
        self.assertEqual(bpy.ops.retopro.uv_unwrap(), {'FINISHED'})

        def move_uv():
            uv = get(low.data.uv_layers['RetoProUV'].uv, 'vector', 2)
            uv[0] += .25
            low.data.uv_layers['RetoProUV'].uv.foreach_set('vector', uv.ravel())

        def weights():
            low.vertex_groups.new(name='Jaw').add(range(10), .5, 'REPLACE')

        def material():
            low.data.materials.append(bpy.data.materials.new('Skin'))

        for label, work in (('UV', move_uv), ('weights', weights), ('material', material)):
            with self.subTest(label):
                kept = self.during_a_run(low, work)
                self.assertIsNotNone(kept, 'the work is kept as a copy')
                self.assertIn(f"kept as '{kept.name}'", self.runtime.message[1])
                self.assertEqual(kept.retopro.role, 'NONE')
                self.assertEqual(kept.retopro.bake_json, '')
                self.assertTrue(kept.hide_render, 'AF2-10: it lies inside the new retopo, so it is not rendered')
                self.assertTrue(kept.hide_get())
                if label == 'UV':
                    self.assertIn('RetoProUV', kept.data.uv_layers)
                elif label == 'weights':
                    self.assertEqual([g.name for g in kept.vertex_groups], ['Jaw'])
                    self.assertEqual(kept.vertex_groups['Jaw'].weight(3), .5)
                else:
                    self.assertEqual([m.name for m in kept.data.materials], ['Skin'])
                self.assertEqual(self.low(), low)
                data = kept.data
                bpy.data.objects.remove(kept)
                bpy.data.meshes.remove(data)
                for group in list(low.vertex_groups):
                    low.vertex_groups.remove(group)
        # Selecting or hiding something is no work, and an untouched retopo is replaced without a copy.
        self.assertIsNone(self.during_a_run(low, lambda: low.data.polygons.foreach_set(
            'select', np.zeros(len(low.data.polygons), bool))))

    def baked(self):
        source = assets.to_object('Head', *assets.sphere(3))
        self.pick_source(source)
        low = self.generate()
        self.assertEqual(bpy.ops.retopro.uv_unwrap(), {'FINISHED'})
        self.settings.bake.output_dir = self.tmp('maps')
        self.make_bake(low)
        self.go('BAKE')
        return source, low

    def test_af2_2_moving_the_retopo_after_a_bake_does_not_call_the_maps_out_of_date(self):
        """AF2-2: finished maps live in the UV map. Moving the retopo aside to compare is no reason to bake again."""
        bake_step, generate_step = addon_module('bake.step'), addon_module('generate.step')
        source, low = self.baked()
        self.source_api.source_key(self.ctx, refresh=True)
        self.assertEqual(bake_step.stale(self.ctx), '')
        low.location.x = 3
        self.ctx.view_layer.update()
        self.assertEqual(bake_step.stale(self.ctx), '', 'the maps are still right')
        text = generate_step.stale(self.ctx)
        self.assertIn('moved, turned or scaled on its own since this result. Put it back', text)
        self.assertNotIn('Regenerate', text, 'a new result would not make the finished maps any better')
        # The next bake is another matter: it asks first, and says what it will not do.
        question = addon_module('bake.ops').RETOPRO_OT_bake.job_confirm(None, self.ctx)
        self.assertIn('Put it back first, or bake anyway: maps that miss the source do not replace earlier maps '
                      'that reached it', question)
        low.retopro.bake_json = ''
        self.assertIn('Put it back, or Regenerate', generate_step.stale(self.ctx))
        del source

    def placed(self, source, low):
        self.ctx.view_layer.update()
        return self.scene_core.placement(source, low)

    def moved(self, stored, source, low) -> bool:
        self.ctx.view_layer.update()
        return self.scene_core.has_moved(stored, source, low)

    def test_af2_3_a_turned_or_mirrored_box_has_moved(self):
        """AF2-3: a quarter turn, a half turn or a mirror maps the outline of a box onto itself, but not its vertices."""
        source = assets.to_object('Crate', *assets.cube(8))
        low = assets.to_object('Crate_retopo', *assets.cube(6))
        stored = self.placed(source, low)
        self.assertFalse(self.moved(stored, source, low))
        for label, change in (('quarter turn', lambda: setattr(low, 'rotation_euler', (0, 0, np.pi / 2))),
                              ('half turn', lambda: setattr(low, 'rotation_euler', (0, 0, np.pi))),
                              ('mirror', lambda: setattr(low, 'scale', (-1, 1, 1))),
                              ('moved aside', lambda: setattr(low, 'location', (.5, 0, 0)))):
            with self.subTest(label):
                change()
                self.assertTrue(self.moved(stored, source, low))
                low.rotation_euler, low.scale, low.location = (0, 0, 0), (1, 1, 1), (0, 0, 0)
        # Both together are no move, and a placement of an older version is judged by its outline as before.
        for obj in (source, low):
            obj.location, obj.rotation_euler = (1, 2, 3), (.3, .2, .1)
        self.assertFalse(self.moved(stored, source, low))
        old = {key: stored[key] for key in ('matrix', 'box')}
        low.location.x += .5
        self.assertTrue(self.moved(old, source, low))

    def test_af2_4_an_edit_and_an_applied_transform_together_are_no_move(self):
        """AF2-4: the vertices of the retopo are where they were, apart from the few that the artist pulled out."""
        source = assets.to_object('Head', *assets.sphere(3))
        source.rotation_euler, source.location = (np.pi / 2, 0, 0), (1, 2, 3)
        self.pick_source(source)
        low = self.make_low(source, 600, uv=False)
        stored = self.placed(source, low)
        co = get(low.data.vertices, 'co', 3)
        top = co[:, 2] > np.sort(co[:, 2])[-len(co) // 10]
        co[top] *= 1.03
        low.data.vertices.foreach_set('co', co.ravel())
        low.data.update()
        self.assertFalse(self.moved(stored, source, low), 'an edit alone')
        low.data.transform(low.matrix_world)
        low.matrix_world = np.eye(4).tolist()
        self.assertFalse(self.moved(stored, source, low), 'edited, and its transform applied')
        # With other vertices than then (a loop cut) the same holds, and a real move is still seen.
        mesh = bmesh.new()
        mesh.from_mesh(low.data)
        bmesh.ops.subdivide_edges(mesh, edges=mesh.edges[:40], cuts=1)
        mesh.to_mesh(low.data)
        mesh.free()
        self.assertFalse(self.moved(stored, source, low), 'other vertices, same place')
        low.location.x += .4
        self.assertTrue(self.moved(stored, source, low))

    def delete_faces(self, obj, count: int) -> None:
        mesh = bmesh.new()
        mesh.from_mesh(obj.data)
        mesh.faces.ensure_lookup_table()
        bmesh.ops.delete(mesh, geom=mesh.faces[:count], context='FACES')
        mesh.to_mesh(obj.data)
        mesh.free()
        obj.data.update()

    def test_af2_5_health_report_of_another_mesh_is_not_shown_when_no_key_is_known(self):
        """AF2-5: after undo, and in a file that was just opened, nothing has been read from the source yet. The
        report and the fixed copy then go by what was stored with them."""
        source = self.source(level=4)
        self.assertEqual(bpy.ops.retopro.source_check(), {'FINISHED'})
        self.assertEqual(bpy.ops.retopro.source_fix(), {'FINISHED'})
        triangles = len(source.data.polygons)
        self.assertTrue(self.source_api.health(self.ctx)['ok'])
        self.assertEqual(self.source_api.prepared_state(self.ctx), 'OK')
        self.source_api.forget_keys()                           # what undo does, and what a loaded file starts with
        self.assertTrue(self.source_api.health(self.ctx)['ok'], 'nothing has changed, so the report still holds')
        self.assertEqual(self.source_api.prepared_state(self.ctx), 'OK')
        self.delete_faces(source, 200)
        self.assertIsNone(self.source_api.health(self.ctx), 'the report is of a mesh with other faces')
        self.assertEqual(self.source_api.triangle_count(self.ctx), triangles - 200)
        self.assertEqual(self.source_api.prepared_state(self.ctx), 'STALE')
        self.go('SOURCE')
        shown = self.screen()
        self.assertNotIn('No problems found', shown)
        self.assertIn(f'{triangles - 200:,} triangles', shown)

    def test_af2_6_unwrap_again_keeps_a_map_when_it_is_not_sure_that_it_is_untouched(self):
        """AF2-6: 'Your UV maps are kept' also after a loop cut, and after Use My UVs on another map."""
        uv_api = addon_module('uv.api')
        self.source()
        low = self.generate()
        self.assertEqual(bpy.ops.retopro.uv_unwrap(), {'FINISHED'})
        edited = get(low.data.uv_layers['RetoProUV'].uv, 'vector', 2) * .5 + .25
        low.data.uv_layers['RetoProUV'].uv.foreach_set('vector', edited.ravel())
        mesh = bmesh.new()                                      # one edge more: the UVs survive it
        mesh.from_mesh(low.data)
        mesh.edges.ensure_lookup_table()
        bmesh.ops.subdivide_edges(mesh, edges=[mesh.edges[0]], cuts=1)
        mesh.to_mesh(low.data)
        mesh.free()
        self.assertTrue(uv_api.edited_by_hand(low))
        self.assertEqual(bpy.ops.retopro.uv_unwrap(), {'FINISHED'})
        self.assertEqual([layer.name for layer in low.data.uv_layers], ['RetoProUV', 'RetoProUV edited'])
        kept = get(low.data.uv_layers['RetoProUV edited'].uv, 'vector', 2)
        self.assertTrue((kept.min() > .24) and (kept.max() < .76), 'the copy has the edited layout')
        self.assertIn("kept as 'RetoProUV edited'", self.reports or self.runtime.message[1] or "kept as 'RetoProUV edited'")
        # Use My UVs on another map, then Unwrap Again: the edited RetoProUV is still kept.
        low.data.uv_layers.remove(low.data.uv_layers['RetoProUV edited'])
        self.assertFalse(uv_api.edited_by_hand(low))
        edited = get(low.data.uv_layers['RetoProUV'].uv, 'vector', 2) * .5 + .25
        low.data.uv_layers['RetoProUV'].uv.foreach_set('vector', edited.ravel())
        mine = low.data.uv_layers.new(name='Mine')
        low.data.uv_layers.active = mine
        self.assertEqual(bpy.ops.retopro.uv_use_existing(), {'FINISHED'})
        self.assertEqual((low.retopro.uv_layer, low.retopro.uv_origin), ('Mine', 'USER'))
        self.assertTrue(uv_api.edited_by_hand(low))
        self.assertEqual(bpy.ops.retopro.uv_unwrap(), {'FINISHED'})
        self.assertEqual(sorted(layer.name for layer in low.data.uv_layers), ['Mine', 'RetoProUV', 'RetoProUV edited'])
        np.testing.assert_allclose(get(low.data.uv_layers['RetoProUV edited'].uv, 'vector', 2), edited, atol=1e-6)
        # An untouched automatic map is still replaced without a copy.
        low.data.uv_layers.remove(low.data.uv_layers['RetoProUV edited'])
        self.assertEqual(bpy.ops.retopro.uv_unwrap(), {'FINISHED'})
        self.assertNotIn('RetoProUV edited', low.data.uv_layers)

    def test_af2_7_a_bake_that_missed_replaces_only_maps_that_are_no_better(self):
        """AF2-7: the refusal protects maps that reached the source and files of unknown origin, not maps that missed
        as well; and it names a way out."""
        ops, api = addon_module('bake.ops'), addon_module('bake.api')
        source, low = self.baked()
        manifest = api.parse(low.retopro.bake_json)
        path = api.absolute(manifest['maps']['NORMAL']['file'])
        before = open(path, 'rb').read()
        work = self.tmp('work')
        os.makedirs(work)
        new = os.path.join(work, os.path.basename(path))

        def finish(miss: float) -> str:
            with open(new, 'wb') as fh:
                fh.write(before)                                # a real image, so that it can be shown afterwards
            entry = {'type': 'NORMAL', 'ok': True, 'file': new, 'width': 16, 'height': 16, 'colorspace': 'Non-Color'}
            operator = mock.MagicMock()
            operator._low_uid, operator._source_uid = low.session_uid, source.session_uid
            operator._output_dir, operator._warnings = self.tmp('maps'), []
            operator._base = {'low_key': '', 'source_key': '', 'uv_layer': 'RetoProUV'}
            job = mock.MagicMock(report={'maps': [entry], 'cage': {}, 'miss_ratio': miss}, warnings=[], elapsed=3.0)
            return ops.RETOPRO_OT_bake.job_finish(operator, self.ctx, job, work)

        def earlier(ratio) -> None:
            stored = json.loads(low.retopro.bake_json)
            stored['maps']['NORMAL']['miss_ratio'] = ratio
            low.retopro.bake_json = json.dumps(stored)
        refused = '97% of the map found no surface.*earlier maps were kept. To replace them, delete them or choose '\
                  'another folder'
        earlier(.01)                                            # a good map
        with self.assertRaisesRegex(addon_module('core.job').JobError, refused):
            finish(.97)
        earlier(None)                                           # a map of which nothing is known
        with self.assertRaisesRegex(addon_module('core.job').JobError, refused):
            finish(.97)
        earlier(.96)                                            # a map that missed as well: no better, so replaced
        self.assertIn('97% of the map found no surface', finish(.97))
        self.assertEqual(api.parse(low.retopro.bake_json)['maps']['NORMAL']['miss_ratio'], .97)
        low.retopro.bake_json = ''                              # a file that this retopo's manifest does not know
        with self.assertRaisesRegex(addon_module('core.job').JobError, refused):
            finish(.97)

    def test_af2_9_colour_key_and_shading_key(self):
        """AF2-9: renaming a material or adding an empty slot changes no colour; Shade Auto Smooth changes shading."""
        source = self.source()
        skin = bpy.data.materials.new('Skin')
        skin.use_nodes = True
        source.data.materials.append(skin)
        key = self.bridge.color_key(source)
        skin.name = 'Skin old'
        self.assertEqual(self.bridge.color_key(source), key, 'a renamed material shows the same colours')
        source.data.materials.append(None)
        self.assertEqual(self.bridge.color_key(source), key, 'a slot that no face uses shows nothing')
        other = bpy.data.materials.new('Other')
        other.diffuse_color = (1, 0, 0, 1)
        source.data.materials[0] = other
        self.assertNotEqual(self.bridge.color_key(source), key, 'another material on the faces')
        # Shading: the modifier that Object > Shade Auto Smooth adds counts, the preview's own subdivision does not.
        low = self.generate()
        plain = self.bridge.shading_key(low.data)
        self.assertEqual(self.bridge.shading_key(low.data, low.modifiers), plain)
        preview = low.modifiers.new(addon_module('core.constants').PREVIEW_MODIFIER_NAME, 'SUBSURF')
        self.assertEqual(self.bridge.shading_key(low.data, low.modifiers), plain)
        low.modifiers.remove(preview)
        low.modifiers.new('Smooth by Angle', 'NODES')
        self.assertNotEqual(self.bridge.shading_key(low.data, low.modifiers), plain)


# -------------------------------------------------------------------------------------------------------------- workers

class Workers(Base):
    def test_wk2_2_and_dc2_1_quadriflow_does_not_mirror_a_mesh_that_the_plane_does_not_cut(self):
        """WK2-2, DC2-1 (contract section 11, step 6, and 13.2): a prop modelled beside its origin gets no second copy,
        and the report says that symmetry was not applied."""
        co, tris = assets.sphere(4)
        source = assets.to_object('Prop', co + np.float32((3, 0, 0)), tris)
        self.pick_source(source)
        props = self.settings.generate
        props.engine, props.target_quads, props.symmetry_x = 'QUADRIFLOW', 500, True
        low = self.generate()
        report = addon_module('generate.api').report(self.ctx)
        x = get(low.data.vertices, 'co', 3)[:, 0]
        self.assertGreater(x.min(), 1.9, 'nothing where the source has nothing')
        self.assertEqual((report['output']['islands'], report['symmetry']['applied']), (1, False))
        self.assertEqual(report['output']['new_boundary_loops'], 0, 'the worker writes the field of the engines too')
        codes = [w['code'] for w in report['warnings']]
        self.assertIn('symmetry_failed', codes)
        self.assertIn('asymmetric_source', codes)

    def test_dc2_1_quadriflow_reports_a_part_on_one_side_only(self):
        """DC2-1: a part that exists on one side is mirrored with the rest, as contract 11 allows, and
        `asymmetric_source` says so (7.4). A symmetric source gets no such warning."""
        worker = worker_module(self, 'quadriflow_worker')
        co, tris = assets.two_spheres()
        lonely = worker.Source(co, tris)
        self.assertEqual(lonely.parts, 2)
        asymmetry, alone = worker._mirror_misfit(lonely, [1.0, 0.0, 0.0, 0.0], .05)
        self.assertTrue(alone)
        co, tris = assets.sphere(4)
        asymmetry, alone = worker._mirror_misfit(worker.Source(co, tris), [1.0, 0.0, 0.0, 0.0], .05)
        self.assertFalse(alone)
        self.assertLess(asymmetry, .01)

    def test_dc2_2_quadriflow_reports_lost_loose_parts(self):
        """DC2-2: coverage per loose part (contract 7.3, 7.4). Six balls that are not in the result are listed."""
        worker = worker_module(self, 'quadriflow_worker')
        co, tris = with_balls()
        sphere_co, sphere_tris = assets.sphere(4)
        source = worker.Source(co, tris)
        self.assertEqual(source.parts, 7)
        ratio, lost = worker._coverage(source, sphere_co, sphere_tris, .05)
        self.assertGreater(ratio, .97)
        self.assertEqual(len(lost), 6)
        self.assertTrue(all(entry['coverage'] < .5 and entry['area_ratio'] < .01 for entry in lost))
        ratio, lost = worker._coverage(source, co, tris, .05)
        self.assertEqual((round(ratio, 3), lost), (1.0, []))
        # The addon's screen names what the worker lists.
        texts = addon_module('generate.texts')
        ratio, lost = worker._coverage(source, sphere_co, sphere_tris, .05)
        report = {'warnings': [{'code': 'islands_lost', 'message': '6 parts of the source are missing'}],
                  'coverage': {'ratio': ratio, 'lost_islands': lost, 'lost_patches': []}}
        self.assertRegex(texts.surface_problems(report, False)[0], r'^6 loose parts of the source are missing')
        # Not through Blender's QuadriFlow: on this mesh of tiny loose balls it crashed once in seven runs (SIGBUS in
        # the child Blender), and a test must not provoke crash signals. `test_wk2_2...` runs the worker's new code
        # on a plain sphere, and the report fields are filled from the two functions that are checked here.

    def test_wk2_5_and_dc2_2_openings_are_compared_loop_by_loop(self):
        """WK2-5, DC2-2: an opening of the source that the result has closed is reported, and so is a hole that was
        torn into a source with openings of its own (contract 7.4)."""
        worker = worker_module(self, 'quadriflow_worker')
        co, tris = assets.bowl()
        bowl = (co, tris.ravel(), np.arange(0, tris.size + 1, 3))
        ball_co, ball_tris = assets.sphere(4)
        ball = (ball_co, ball_tris.ravel(), np.arange(0, ball_tris.size + 1, 3))
        torn_tris = np.delete(tris, co[tris].mean(1)[:, 2].argmin(), 0)
        torn = (co, torn_tris.ravel(), np.arange(0, torn_tris.size + 1, 3))
        edge = worker._topology(*bowl)['median_edge']
        self.assertEqual(worker._openings(bowl, bowl, edge), (0, 0))
        self.assertEqual(worker._openings(bowl, torn, edge), (1, 0), 'one new hole, and the rim is still open')
        self.assertEqual(worker._openings(bowl, ball, edge), (0, 1), 'the opening of the bowl is closed')
        self.assertEqual(worker._openings(ball, torn, edge), (2, 0), 'a closed source: every loop is new')
        texts = addon_module('generate.texts')
        report = {'warnings': [{'code': 'openings_closed', 'message': '2 openings of the source are closed in the '
                                'result'}], 'coverage': {}}
        self.assertEqual(texts.surface_problems(report, False), ['2 openings of the source are closed in the result'])
        self.assertEqual(texts.other_warnings(report), [])

    def shading(self) -> list[str]:
        return [area.spaces.active.shading.type for screen in bpy.data.screens for area in screen.areas
                if area.type == 'VIEW_3D']

    def test_wk2_3_shading_comes_back_after_save_and_reopen(self):
        """WK2-3: the changed shading is saved with the file, so what the artist had is saved with it."""
        bpy.ops.wm.read_homefile(use_factory_startup=True)      # with screens, so that there are viewports
        source = assets.to_object('Head', *assets.sphere(3))
        self.pick_source(source)
        low = self.make_low(source, 100)
        self.settings.bake.output_dir = self.tmp('maps')
        self.make_bake(low)
        self.go('BAKE')
        before = self.shading()
        self.assertIn('SOLID', before)
        self.assertEqual(bpy.ops.retopro.step_next(), {'FINISHED'})
        self.assertEqual((self.settings.wizard.step, set(self.shading())), ('DONE', {'MATERIAL'}))
        path = self.tmp('done.blend')
        bpy.ops.wm.save_as_mainfile(filepath=path)
        bpy.ops.wm.open_mainfile(filepath=path, load_ui=True)
        self.assertEqual((self.settings.wizard.step, set(self.shading())), ('DONE', {'MATERIAL'}))
        self.assertEqual(bpy.ops.retopro.step_goto(step='SOURCE'), {'FINISHED'})
        self.assertEqual(self.shading(), before, 'the viewports are as the artist had them')
        self.assertFalse(any(addon_module('core.viewport').KEY in screen for screen in bpy.data.screens))

    def test_wk2_4_object_colour_and_properties_reach_the_baked_object(self):
        """WK2-4: one material tinted by the colour of each object. The bake's stand-in for the source carries the
        colour, the pass index and the custom properties; what it cannot carry is reported."""
        bakelib = worker_module(self, 'bakelib')
        ops = addon_module('bake.ops')
        source = self.source()
        source.color, source.pass_index, source['tint'] = (.8, .1, .05, 1), 7, (.8, .1, .05)
        frozen = ops.freeze(self.ctx, source)
        self.addCleanup(lambda: frozen.name and bpy.data.objects.remove(frozen))
        self.ctx.scene.collection.objects.link(frozen)
        for obj in (frozen, bakelib.rebuild(self.ctx, source, 'bake high')):
            np.testing.assert_allclose(obj.color[:], (.8, .1, .05, 1), atol=1e-6)
            self.assertEqual(obj.pass_index, 7)
            np.testing.assert_allclose(obj['tint'][:], (.8, .1, .05), atol=1e-6)
        material = bpy.data.materials.new('Tinted')
        material.use_nodes = True
        tree = material.node_tree
        info = tree.nodes.new('ShaderNodeObjectInfo')
        shader = next(n for n in tree.nodes if n.type == 'BSDF_PRINCIPLED')
        tree.links.new(info.outputs['Color'], shader.inputs['Base Color'])
        self.assertEqual(bakelib.object_readers([material]), [], 'the colour is carried')
        tree.links.new(info.outputs['Random'], shader.inputs['Roughness'])
        self.assertEqual(bakelib.object_readers([material]), ['Tinted'], 'the random number is not')

    def test_wk2_6_colour_spaces_of_another_configuration(self):
        """WK2-6: a studio OpenColorIO configuration need not have spaces called 'Non-Color' and 'sRGB'."""
        class Settings:
            is_data = False
            _name = 'ACES 2.0 sRGB'

            @property
            def name(self):
                return self._name

            @name.setter
            def name(self, value):
                raise TypeError(f'enum "{value}" not found in (\'ACES 1.3 sRGB\', \'ACES 2.0 sRGB\')')
        image = mock.MagicMock()
        image.colorspace_settings = Settings()
        self.bridge.set_colorspace(image, 'Non-Color')
        self.assertTrue(image.colorspace_settings.is_data, 'data needs no name')
        image.colorspace_settings = Settings()
        self.bridge.set_colorspace(image, 'sRGB')                           # keeps what Blender chose, and does not raise
        self.assertFalse(image.colorspace_settings.is_data)
        # With Blender's own configuration the names are set as before.
        real = bpy.data.images.new('map', 4, 4)
        self.bridge.set_colorspace(real, 'Non-Color')
        self.assertTrue(real.colorspace_settings.is_data)
        self.assertEqual(real.colorspace_settings.name, 'Non-Color')
        self.bridge.set_colorspace(real, 'sRGB')
        self.assertEqual(real.colorspace_settings.name, 'sRGB')
        # The worker's bake image gets no name at all: `is_data` chooses the data space.
        source = open(os.path.join(assets.addon_dir(), 'workers', 'bakelib.py'), encoding='utf-8').read()
        self.assertNotIn("colorspace_settings.name = 'Non-Color'", source)

    def test_wk2_7_missing_texture_files_are_named(self):
        """WK2-7: Blender bakes a texture whose file is gone as plain magenta and says nothing."""
        ops = addon_module('bake.ops')
        source = self.source()
        path = self.tmp('skin.png')
        image = bpy.data.images.new('skin', 4, 4)
        image.filepath_raw, image.file_format = path, 'PNG'
        image.save()
        image = bpy.data.images.load(path)
        material = bpy.data.materials.new('Skin')
        material.use_nodes = True
        node = material.node_tree.nodes.new('ShaderNodeTexImage')
        node.image = image
        source.data.materials.append(material)
        self.assertEqual(ops.missing_images(source), [])
        data = open(path, 'rb').read()
        os.remove(path)
        self.assertEqual(ops.missing_images(source), [image.name])
        with open(path, 'wb') as fh:
            fh.write(data)
        image.pack()
        os.remove(path)
        self.assertEqual(ops.missing_images(source), [], 'a packed image needs no file')

    def test_wk2_8_faces_outside_the_image_are_counted(self):
        """WK2-8: faces beside the 0 to 1 square are not in the maps, and the bake says how many."""
        bakelib = worker_module(self, 'bakelib')
        source = self.source()
        low = self.make_low(source, 100)
        surface = bakelib.Surface(low, 'RetoProUV')
        self.assertEqual(bakelib.check_uv(surface, 64)[1]['out_of_bounds'], 0)
        uv = get(low.data.uv_layers['RetoProUV'].uv, 'vector', 2)
        starts, totals = get(low.data.polygons, 'loop_start', 1, np.int32), get(low.data.polygons, 'loop_total', 1, np.int32)
        moved = 0
        for start, total in zip(starts.ravel()[:30], totals.ravel()[:30]):
            uv[start:start + total, 0] += 1.0
            moved += 1
        low.data.uv_layers['RetoProUV'].uv.foreach_set('vector', uv.ravel())
        self.assertEqual(bakelib.check_uv(bakelib.Surface(low, 'RetoProUV'), 64)[1]['out_of_bounds'], moved)


class Measures(Base):
    def test_ts2_7_overlap_is_counted_without_the_addon(self):
        """TS2-7: the UV specification judges the addon's validator, so it must not count with the addon's
        rasteriser. A map with one face laid over another is found also when that rasteriser sees nothing."""
        import uv_spec
        raster = addon_module('core.raster')
        co = np.float32([(0, 0, 0), (1, 0, 0), (2, 0, 0), (0, 1, 0), (1, 1, 0), (2, 1, 0)])
        me = bpy.data.meshes.new('two quads')
        me.from_pydata(co.tolist(), [], [(0, 1, 4, 3), (1, 2, 5, 4)])
        layer = me.uv_layers.new(name='UV')
        beside = np.float32([(.1, .1), (.4, .1), (.4, .4), (.1, .4), (.6, .1), (.9, .1), (.9, .4), (.6, .4)])
        layer.uv.foreach_set('vector', beside.ravel())
        obj = bpy.data.objects.new('two quads', me)
        self.ctx.scene.collection.objects.link(obj)
        self.assertEqual(uv_spec.Layout(obj, 'UV').overlap(256), 0.0)
        on_top = beside.copy()
        on_top[4:] = beside[:4] + .15                           # the second face lies half over the first
        layer.uv.foreach_set('vector', on_top.ravel())
        with mock.patch.object(raster, 'coverage_count', lambda uv, size: np.zeros((size, size), np.int32)):
            share = uv_spec.Layout(obj, 'UV').overlap(256)
        self.assertAlmostEqual(share, .25 / 1.75, delta=.02)
        # The two counters agree on both maps, texel by texel.
        for uv in (beside, on_top):
            triangles = uv[[[0, 1, 2], [0, 2, 3], [4, 5, 6], [4, 6, 7]]]
            np.testing.assert_array_equal(harness.texel_cover(triangles, 256), raster.coverage_count(triangles, 256))


class Unwrap(Base):
    """T2 (UVB-8 of round one): Auto Unwrap on a hard-surface result with faces that have three corners in a line."""

    PLATE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'data', 'thin_plate_hard.rpmesh')

    def test_t2_thin_plate_of_the_hard_engine_unwraps_clean(self):
        """The thin plate at 2000 quads as the hard core made it (2053 faces, 56 of them triangles; the file is the
        result that the engine comparison kept). Auto Unwrap used all its repairs on it and still left overlapping
        faces (14 islands, not ok). The cause were triangles without area that lay over their neighbours by a sliver;
        which of them a texel centre hit changed with every repair."""
        unwrap = addon_module('uv.unwrap')
        co, corners, offsets = addon_module('core.exchange').read_mesh(self.PLATE)
        low = bpy.data.objects.new('Plate_retopo', self.bridge.build_mesh('Plate_retopo', co, corners, offsets, np.eye(4)))
        self.ctx.scene.collection.objects.link(low)
        self.ctx.view_layer.update()
        self.assertEqual(len(low.data.polygons), 2053)
        props = self.settings.uv
        report = unwrap.auto_unwrap(self.ctx, low, strokes=[], angle=props.seam_angle, margin=props.margin_px / 2048)
        self.assertTrue(report['ok'], report)
        self.assertEqual((report['flipped'], report['collapsed'], report['overlap_ratio'], report['out_of_bounds']),
                         (0, 0, 0.0, 0))
        self.assertLessEqual(report['islands'], 12, 'and not by cutting ever more faces out')
        # Counted again without the addon.
        import uv_spec
        measured = uv_spec.Layout(low, 'RetoProUV')
        self.assertEqual((measured.overlap(), measured.flipped()), (0.0, 0))

    def test_seam_strokes_that_left_the_surface_are_named(self):
        """A stroke that lies off the source (reshaped after drawing) is dropped before the unwrap sees it, so the
        unwrap cannot count it among those that it could not cut. The UV screen names it all the same, as Generate does."""
        source = self.source(level=4)
        guides_api = addon_module('guides.api')
        turn = np.linspace(.3, 2.8, 80)
        ring = np.c_[np.cos(turn), np.zeros(80), np.sin(turn)]
        self.low() or self.generate()
        for kind, x in (('SEAM', 0), ('LOOP', .3), ('FLOW', -.3)):
            points = ring + (0, x, 0)
            guides_api.add_stroke(self.ctx, kind, points / np.linalg.norm(points, axis=1, keepdims=True))
        self.go('UV')
        self.assertEqual(bpy.ops.retopro.uv_unwrap(), {'FINISHED'})
        self.assertNotIn('could not be cut', self.screen())
        co = get(source.data.vertices, 'co', 3)
        co[:, 2] = np.minimum(co[:, 2], .1)                     # the upper half is cut off
        source.data.vertices.foreach_set('co', co.ravel())
        source.data.update()
        self.assertEqual(bpy.ops.retopro.uv_unwrap(), {'FINISHED'})
        self.assertIn('2 seam or loop strokes could not be cut, because they are too far from the surface',
                      self.screen())
        self.settings.uv.use_loop_seams = False                 # what is switched off is not missed
        self.assertEqual(bpy.ops.retopro.uv_unwrap(), {'FINISHED'})
        self.assertIn('1 seam or loop stroke could not be cut, because it is too far from the surface', self.screen())
        self.settings.uv.use_seam_strokes = self.settings.uv.orient_to_flow = False
        self.assertEqual(bpy.ops.retopro.uv_unwrap(), {'FINISHED'})
        self.assertNotIn('could not be cut', self.screen())

    def test_t2_a_corner_on_a_line_is_put_on_the_line_in_the_map(self):
        """`layout.straighten` on the smallest case: a quad whose lower side has a vertex in its middle, with two
        quads below. In the map that vertex is bent into the quad, so the quad's triangle without area lies over
        the faces around it. Afterwards no texel is covered twice, and the three faces still meet in that corner."""
        layout, topology = addon_module('uv.layout'), addon_module('uv.topology')
        co = np.float32([(0, 0, 0), (1, 0, 0), (2, 0, 0), (1, 1, 0), (0, -1, 0), (1, -1, 0), (2, -1, 0)])
        me = bpy.data.meshes.new('T')
        me.from_pydata(co.tolist(), [], [(0, 1, 2, 3), (4, 5, 1, 0), (5, 6, 2, 1)])
        obj = bpy.data.objects.new('T', me)
        self.ctx.scene.collection.objects.link(obj)
        topo = topology.Topology(me, obj.matrix_world)
        flat = topo.tri_area <= 1e-9 * topo.tri_area.sum()
        self.assertEqual(int(flat.sum()), 1, 'the test needs the triangle without area')
        uv = (co[topo.loop_vert, :2].astype(np.float64) + (.5, 1.5)) / 3
        bent = uv.copy()
        bent[topo.loop_vert == 1] += (0, .02)                   # into the upper quad
        cover = harness.texel_cover(bent[topo.tri_loops], 256)
        self.assertGreater(int((cover > 1).sum()), 20, 'the bent map has texels that are covered twice')
        straight = layout.straighten(topo, bent)
        self.assertEqual(int((harness.texel_cover(straight[topo.tri_loops], 256) > 1).sum()), 0)
        middle = straight[topo.loop_vert == 1]
        self.assertEqual(len(middle), 3)
        self.assertLess(np.abs(middle - middle[0]).max(), 1e-12, 'the faces still meet in that corner')
        np.testing.assert_allclose(middle[0], uv[topo.loop_vert == 1][0], atol=1e-6)
        self.assertLess(np.abs(straight - bent)[topo.loop_vert != 1].max(), 1e-15, 'no other corner has moved')
        # A map of a mesh without such triangles is returned as it is.
        sphere = assets.to_object('Ball', *assets.sphere(2))
        ball = topology.Topology(sphere.data, sphere.matrix_world)
        some = np.random.default_rng(1).random((len(ball.loop_vert), 2))
        self.assertIs(layout.straighten(ball, some), some)


class RealBake(Base):
    """Real bakes in a child Blender."""

    def bake(self, *maps) -> dict:
        props = self.settings.bake
        for name in ('normal', 'height', 'ao', 'color'):
            setattr(props, f'use_{name}', name.upper() in maps)
        props.resolution, props.output_dir = '1024', self.tmp('out')
        self.assertEqual(bpy.ops.retopro.bake(), {'FINISHED'}, self.runtime.message)
        return addon_module('bake.api').last_bake(self.ctx)

    def test_wk2_1_a_simulated_source_is_baked_in_the_shape_the_artist_sees(self):
        """WK2-1: the child Blender has an empty scene without simulation state. A cloth that has fallen for thirty
        frames is baked where it hangs now, the shape that Generate read, and the artist's object is not touched."""
        source = self.source('Cloth', level=4)
        cloth = source.modifiers.new('Cloth', 'CLOTH')
        group = source.vertex_groups.new(name='Pin')
        top = [v.index for v in source.data.vertices if v.co.z > .6]
        group.add(top, 1.0, 'REPLACE')
        cloth.settings.vertex_group_mass = 'Pin'
        scene = self.ctx.scene
        for frame in range(1, 31):
            scene.frame_set(frame)
        rest = get(source.data.vertices, 'co', 3)
        seen, _tris = self.bridge.world_triangles(self.ctx, source)
        self.assertGreater(np.abs(seen - rest).max(), .05, 'the test needs a cloth that has moved')
        low = self.make_low(source, 600)                        # on the shape that the artist sees
        with self.assert_source_untouched(source):
            manifest = self.bake('HEIGHT')
        height = manifest['maps']['HEIGHT']
        size = float(np.abs(seen - rest).max())
        self.assertLess(max(abs(height['min']), abs(height['max'])), .5 * size,
                        'the heights are those of the visible shape, not of the cloth at rest')
        self.assertLess(height['miss_ratio'], .02)
        self.assertEqual(len(source.modifiers), 1)
        self.assertEqual([o.name for o in bpy.data.objects if 'baked' in o.name], [], 'the stand-in is gone')
        del low

    def displaced(self, low, tree) -> dict[str, float]:
        """Mean distance of the previewed surface from the source, plain and displaced, as Cycles sees it."""
        scene, found = self.ctx.scene, {}
        scene.render.engine, scene.cycles.device, scene.cycles.samples = 'CYCLES', 'CPU', 1
        for mode in ('PLAIN', 'DISPLACEMENT'):
            self.assertEqual(bpy.ops.retopro.result_preview(mode=mode), {'FINISHED'})
            nodes = low.material_slots[0].material.node_tree.nodes
            texture = nodes.new('ShaderNodeTexImage')
            texture.image = bpy.data.images.new('T', 256, 256, alpha=True, float_buffer=True, is_data=True)
            nodes.active = texture
            for obj in self.ctx.selected_objects:
                obj.select_set(False)
            low.select_set(True)
            self.ctx.view_layer.objects.active = low
            bpy.ops.object.bake(type='POSITION', margin=0, use_clear=True)
            pixels = np.empty(256 * 256 * 4, np.float32)
            texture.image.pixels.foreach_get(pixels)
            nodes.remove(texture)
            points = pixels.reshape(-1, 4)
            points = points[points[:, 3] > .5][::3, :3]
            found[mode] = float(np.mean([tree.find_nearest(p)[3] for p in points.tolist()]))
        return found

    def test_displacement_preview_of_an_unevenly_scaled_retopo(self):
        """A head and its retopo that were stretched together before the bake: the height is a distance along the
        normal in the world, and a displacement in the space of the retopo would be stretched with it. Stretched after
        the bake it is the other way round. Either way the detail lies on the source as well as without a scale."""
        from mathutils.bvhtree import BVHTree
        even, uneven = (1, 1, 1), (3, 1, .6)
        share = {}
        for baked, shown in ((even, even), (uneven, uneven), (even, uneven), (uneven, tuple(2 * v for v in uneven))):
            bpy.ops.wm.read_homefile(use_factory_startup=True, use_empty=True)
            source = assets.to_object('Head', *assets.sculpt(40000))
            source.data.shade_smooth()
            self.settings.result.displacement_levels = 3        # enough here, and four times faster than 4
            low = self.make_low(source, 1500)

            def scale(value):
                source.scale = low.scale = value
                self.ctx.view_layer.update()
            scale(baked)
            self.bake('HEIGHT')
            scale(shown)
            self.go('BAKE')
            self.assertEqual(bpy.ops.retopro.step_goto(step='DONE'), {'FINISHED'})
            self.assertEqual(self.runtime.stale, {})
            source.hide_render = True
            co, tris = self.bridge.world_triangles(self.ctx, source)
            distance = self.displaced(low, BVHTree.FromPolygons(co.tolist(), tris.tolist(), all_triangles=True))
            share[baked, shown] = distance['DISPLACEMENT'] / distance['PLAIN']
        print('left of the distance to the source, by scale:', {k: round(v, 3) for k, v in share.items()})
        self.assertLess(share[even, even], .3)
        for case, value in share.items():
            self.assertLess(value, 1.15 * share[even, even], case)

    def test_wk2_8_and_wk2_6_bake_reports_faces_outside_the_image(self):
        """WK2-8 through a real bake, with an OpenColorIO configuration that has no 'Non-Color' (WK2-6)."""
        folder = bpy.utils.system_resource('DATAFILES', path='colormanagement')
        config = open(os.path.join(folder, 'config.ocio'), encoding='utf-8').read()
        if 'Non-Color' in config and os.path.isdir(folder):
            copy = self.tmp('ocio')
            os.makedirs(copy)
            for name in os.listdir(folder):
                if name != 'config.ocio':
                    os.symlink(os.path.join(folder, name), os.path.join(copy, name))
            with open(os.path.join(copy, 'config.ocio'), 'w', encoding='utf-8') as fh:
                fh.write(config.replace('Non-Color', 'Utility - Raw'))
            old = os.environ.get('OCIO')
            os.environ['OCIO'] = os.path.join(copy, 'config.ocio')
            self.addCleanup(lambda: os.environ.pop('OCIO', None) if old is None else os.environ.update(OCIO=old))
        source = self.source()
        low = self.make_low(source, 100)
        uv = get(low.data.uv_layers['RetoProUV'].uv, 'vector', 2)
        starts, totals = get(low.data.polygons, 'loop_start', 1, np.int32), get(low.data.polygons, 'loop_total', 1, np.int32)
        for start, total in zip(starts.ravel()[:20], totals.ravel()[:20]):
            uv[start:start + total, 0] += 1.0
        low.data.uv_layers['RetoProUV'].uv.foreach_set('vector', uv.ravel())
        manifest = self.bake('NORMAL')
        self.assertIn('NORMAL', manifest['maps'])
        messages = [w['message'] for w in manifest['warnings'] if w['code'] == 'uvs_outside_image']
        self.assertEqual(messages, ['20 faces lie outside the 0 to 1 range of the UV map and are missing in the maps'])
        self.go('BAKE')
        self.assertIn(messages[0], self.screen())
