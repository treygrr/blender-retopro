# SPDX-License-Identifier: GPL-3.0-or-later
"""Generate (A4): presets, the operator with the fake and the real engine, the QuadriFlow worker, the screen."""
from __future__ import annotations

import builtins
import contextlib
import dataclasses
import importlib
import json
import math
import os
import shutil
import stat
import subprocess
import sys
import time
from unittest import mock

import assets
import bpy
import numpy as np
from harness import RetoProTest, addon_module, python_executable, screen_text
from mathutils import Matrix
from mathutils.bvhtree import BVHTree

KINDS = ('FLOW', 'LOOP', 'DENSITY')


def world_co(obj) -> np.ndarray:
    bpy.context.view_layer.update()
    co = np.empty(len(obj.data.vertices) * 3, np.float32)
    obj.data.vertices.foreach_get('co', co)
    m = np.array(obj.matrix_world, np.float64)
    return co.reshape(-1, 3) @ m[:3, :3].T + m[:3, 3]


def edge_uses(me) -> np.ndarray:
    corners = np.empty(len(me.loops), np.int32)
    me.loops.foreach_get('edge_index', corners)
    return np.bincount(corners, minlength=len(me.edges))


def signed_volume(co: np.ndarray, me) -> float:
    me.calc_loop_triangles()
    tris = np.empty(len(me.loop_triangles) * 3, np.int32)
    me.loop_triangles.foreach_get('vertices', tris)
    p = (co - co.mean(0))[tris.reshape(-1, 3)]
    return float(np.einsum('ij,ij->i', p[:, 0], np.cross(p[:, 1], p[:, 2])).sum()) / 6


class GenerateBase(RetoProTest):
    def setUp(self) -> None:
        super().setUp()
        self.api = addon_module('generate.api')
        self.step = addon_module('generate.step')
        self.texts = addon_module('generate.texts')
        self.guides_api = addon_module('guides.api')
        self.source_api = addon_module('source.api')
        self.bridge = addon_module('core.mesh_bridge')
        self.scene = addon_module('core.scene')
        self.client = addon_module('core.engine_client')
        self.steps = addon_module('core.steps')

    @property
    def props(self):
        return self.settings.generate

    def source(self, level: int = 3, name: str = 'Head'):
        obj = assets.to_object(name, *assets.blob(level))
        self.pick_source(obj)
        return obj

    def low(self):
        return self.scene.find_low(self.ctx)

    def patch(self, module, name: str, value):
        patcher = mock.patch.object(module, name, value)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def with_strokes(self, strokes, ids=None) -> mock.Mock:
        """Let the guides package answer as if these strokes had been drawn."""
        kinds = {s.kind for s in strokes}
        ids = {i for s in strokes for i in s.member_ids or (s.id,)} if ids is None else ids
        self.patch(self.guides_api, 'has_strokes', lambda context, wanted=(): bool(kinds & set(wanted)))
        self.patch(self.guides_api, 'stroke_ids', lambda context: ids)
        self.patch(self.guides_api, 'fingerprint', lambda context, wanted: f'{len(strokes)} strokes')
        self.patch(self.guides_api, 'extract', mock.Mock(return_value=list(strokes)))
        return self.patch(self.guides_api, 'show_adherence', mock.Mock())

    def capture_command(self) -> list:
        """Collect the command of every job. The job itself runs."""
        commands: list = []
        job_operator = addon_module('core.job_operator')
        real = job_operator.Job

        def start(spec):
            commands.append(spec)
            return real(spec)
        self.patch(job_operator, 'Job', start)
        job_operator.Job.DONE, job_operator.Job.FAILED, job_operator.Job.RUNNING = real.DONE, real.FAILED, real.RUNNING
        return commands

    @contextlib.contextmanager
    def kept_job(self):
        """Keep the job directory. Yields a list that then holds the files of the job by name."""
        files: dict = {}
        os.environ['RETOPRO_KEEP_JOBS'] = '1'
        try:
            yield files
            for name in self.job_dirs():
                folder = os.path.join(bpy.app.tempdir, name)
                files.update({f: os.path.join(folder, f) for f in os.listdir(folder)})
            exchange = addon_module('core.exchange')
            files['mesh'] = exchange.read_mesh(files['out.rpmesh'])
            if 'guides.rpguides' in files:
                files['strokes'] = exchange.read_guides(files['guides.rpguides'])
        finally:
            os.environ.pop('RETOPRO_KEEP_JOBS', None)
            for name in self.job_dirs():
                shutil.rmtree(os.path.join(bpy.app.tempdir, name), ignore_errors=True)

    def generate_fails(self) -> str:
        with self.assertRaises(RuntimeError) as caught:
            bpy.ops.retopro.generate()
        self.assertIsNone(self.runtime.active)
        self.assertEqual(self.runtime.message[0], 'ERROR')
        self.assertNotIn('Internal error', self.runtime.message[1], 'expected failures have their own words')
        return self.runtime.message[1] if self.runtime.message[1] in str(caught.exception) else str(caught.exception)

    def show_generate(self) -> str:
        """Draw the wizard on this step and return all its text."""
        self.settings.wizard.step = 'GENERATE'
        self.settings.wizard.furthest = max(2, self.settings.wizard.furthest)
        self.drawn = self.draw_wizard()
        return screen_text(self.drawn)

    def operators(self) -> list[str]:
        return [d.what for d in self.drawn if d.call == 'operator']


class PresetTest(GenerateBase):
    def values(self) -> tuple:
        return (round(self.props.adaptivity, 4), round(self.props.anisotropy, 4),
                round(math.degrees(self.props.sharp_angle), 3))

    def test_values(self):
        self.assertEqual(self.values(), (.5, 0, 80))
        self.assertEqual(self.props.surface_type, 'ORGANIC', 'the neutral start')
        self.settings.source.preset = 'ORGANIC'
        self.assertEqual(self.values(), (.7, .2, 90))
        self.assertEqual(self.settings.source.preset, 'ORGANIC')
        self.settings.source.preset = 'HARD_SURFACE'
        self.assertEqual(self.values(), (.2, 0, 60))

    def test_surface_type_follows_the_preset(self):
        """Each preset chooses its engine together with its other values; Custom leaves the choice alone."""
        source = self.settings.source
        for preset in ('HARD_SURFACE', 'ORGANIC', 'HARD_SURFACE'):
            source.preset = preset
            self.assertEqual((self.props.surface_type, source.preset), (preset, preset))
        source.preset = 'CUSTOM'
        self.assertEqual(self.props.surface_type, 'HARD_SURFACE', 'Custom changes nothing')
        self.api.apply_preset(self.ctx, 'ORGANIC')
        self.assertEqual(self.props.surface_type, 'ORGANIC')
        self.assertFalse(self.api._syncing)

    def test_flipping_the_switch_makes_it_custom(self):
        source = self.settings.source
        source.preset = 'ORGANIC'
        self.props.surface_type = 'HARD_SURFACE'
        self.assertEqual(source.preset, 'CUSTOM')
        self.assertEqual(self.values(), (.7, .2, 90), 'the other values of the preset stay')
        self.assertEqual(self.props.surface_type, 'HARD_SURFACE')
        source.preset = 'HARD_SURFACE'
        self.props.surface_type = 'ORGANIC'
        self.assertEqual((source.preset, self.props.surface_type), ('CUSTOM', 'ORGANIC'))
        self.assertEqual(self.values(), (.2, 0, 60))
        source.preset = 'ORGANIC'
        self.props.adaptivity = .1                      # another value of the preset: the switch stays
        self.assertEqual((source.preset, self.props.surface_type), ('CUSTOM', 'ORGANIC'))
        self.assertFalse(self.api._syncing)

    def test_nothing_else_is_touched(self):
        self.props.target_quads, self.props.guide_strength = 1234, .3
        self.props.symmetry_x, self.props.keep_openings = True, False
        self.api.apply_preset(self.ctx, 'ORGANIC')
        self.assertEqual((self.props.target_quads, round(self.props.guide_strength, 4), self.props.symmetry_x,
                          self.props.keep_openings), (1234, .3, True, False))

    def test_custom_changes_nothing(self):
        self.settings.source.preset = 'ORGANIC'
        self.api.apply_preset(self.ctx, 'CUSTOM')
        self.assertEqual(self.values(), (.7, .2, 90))
        self.settings.source.preset = 'CUSTOM'
        self.assertEqual(self.values(), (.7, .2, 90))

    def test_editing_a_value_makes_it_custom(self):
        for name, value in (('adaptivity', .33), ('anisotropy', .44), ('sharp_angle', 1.0)):
            self.settings.source.preset = 'ORGANIC'
            setattr(self.props, name, value)
            self.assertEqual(self.settings.source.preset, 'CUSTOM', name)
            self.assertAlmostEqual(getattr(self.props, name), value, places=5)
        self.settings.source.preset = 'HARD_SURFACE'
        self.props.target_quads = 777
        self.assertEqual(self.settings.source.preset, 'HARD_SURFACE')
        self.assertFalse(self.api._syncing)


class CommandTest(GenerateBase):
    def options(self) -> dict:
        commands = self.capture_command()
        bpy.ops.retopro.generate()
        argv = commands[-1].argv
        start = argv.index('--input')
        return dict(zip(argv[start::2], argv[start + 1::2]))

    def test_defaults_and_every_setting(self):
        self.use_fake_engine()
        self.source()
        options = self.options()
        self.assertEqual({k: float(options[k]) for k in ('--target-quads', '--adaptivity', '--anisotropy',
                                                         '--sharp-angle', '--guide-strength', '--keep-openings')},
                         {'--target-quads': 5000, '--adaptivity': .5, '--anisotropy': 0, '--sharp-angle': 80,
                          '--guide-strength': .8, '--keep-openings': 1})
        self.assertNotIn('--symmetry-plane', options)
        self.assertNotIn('--guides', options)
        self.props.target_quads, self.props.adaptivity, self.props.anisotropy = 700, .25, .75
        self.props.sharp_angle, self.props.guide_strength = math.radians(33), .4
        self.props.keep_openings, self.props.symmetry_x = False, True
        options = self.options()
        self.assertEqual({k: float(options[k]) for k in ('--target-quads', '--adaptivity', '--anisotropy',
                                                         '--sharp-angle', '--guide-strength', '--keep-openings')},
                         {'--target-quads': 700, '--adaptivity': .25, '--anisotropy': .75, '--sharp-angle': 33,
                          '--guide-strength': .4, '--keep-openings': 0})
        self.assertEqual([float(x) for x in options['--symmetry-plane'].split(',')], [1, 0, 0, 0])

    def test_180_degrees_is_accepted(self):
        self.use_fake_engine()
        self.source()
        self.props.sharp_angle = math.pi
        self.assertEqual(float(self.options()['--sharp-angle']), 180)

    def test_symmetry_plane_follows_the_source(self):
        self.use_fake_engine()
        source = self.source()
        source.matrix_world = Matrix.Translation((3, 4, 5)) @ Matrix.Rotation(math.pi / 2, 4, 'Z')
        self.props.symmetry_x = True
        plane = [float(x) for x in self.options()['--symmetry-plane'].split(',')]
        np.testing.assert_allclose(plane, [0, 1, 0, 4], atol=1e-6)

    def test_strokes_are_written(self):
        self.use_fake_engine()
        source = self.source()
        strokes = assets.blob_strokes('LOOP', radius_in_edges=5)
        strokes += [dataclasses.replace(s, id=9, member_ids=(9,)) for s in assets.blob_strokes('DENSITY')]
        self.with_strokes(strokes)
        with self.kept_job() as files:
            bpy.ops.retopro.generate()
        self.assertEqual([(s.id, s.kind) for s in files['strokes']], [(1, 'LOOP'), (2, 'LOOP'), (3, 'LOOP'),
                                                                      (9, 'DENSITY')])
        call = self.guides_api.extract.call_args
        self.assertEqual(call.kwargs['kinds'], KINDS)
        area = addon_module('core.exchange').surface_area(*self.bridge.world_triangles(self.ctx, source))
        self.assertAlmostEqual(call.kwargs['spacing'], .4 * math.sqrt(area / 5000), places=6)


class FakeEngineTest(GenerateBase):
    def test_result_object(self):
        self.use_fake_engine()
        source = self.source()
        collection = bpy.data.collections.new('Characters')
        self.ctx.scene.collection.children.link(collection)
        collection.objects.link(source)
        self.ctx.scene.collection.objects.unlink(source)
        with self.assert_source_untouched(source):
            self.assertEqual(bpy.ops.retopro.generate(), {'FINISHED'})
        low = self.low()
        self.assertEqual((low.name, low.data.name), ('Head_retopo', 'Head_retopo'))
        self.assertEqual((low.retopro.role, low.retopro.source), ('LOW', source))
        self.assertEqual(low.users_collection[:], (collection,))
        self.assertEqual((low.display_type, low.show_in_front), ('WIRE', True))
        self.assertTrue(all(p.use_smooth for p in low.data.polygons))
        self.assertFalse(low.retopro.is_partial)
        report = self.api.report(self.ctx)
        self.assertEqual(report['output']['faces'], len(low.data.polygons))
        # `attributes` and `placement` came with the review (GEN-3, WIZ-3), see ARCHITECTURE 9.2.
        self.assertEqual(set(report['addon']), {'guides_key', 'input_key', 'mesh_key', 'members', 'core', 'attributes',
                                                'placement'})
        self.assertEqual(report['addon']['core'], 'organic')
        self.assertEqual(self.settings.wizard.furthest, 2)
        self.assertEqual(self.runtime.message[0], 'INFO')
        self.assertIn('quads', self.runtime.message[1])
        text = self.show_generate()
        self.assertIn(f"{report['output']['quads']:,} quads", text)
        self.assertIn('% of all faces', text)
        self.assertIn('poles', text)
        self.assertIn('Regenerate', text)
        self.assertEqual(self.step.blocker(self.ctx), '')

    def test_display(self):
        self.use_fake_engine()
        self.source()
        self.props.display = 'SOLID'
        bpy.ops.retopro.generate()
        low = self.low()
        self.assertEqual((low.display_type, low.show_wire), ('TEXTURED', True))
        self.props.display = 'HIDDEN'
        self.assertTrue(low.hide_get())
        bpy.ops.retopro.generate()
        self.assertTrue(low.hide_get())
        self.step.enter(self.ctx)
        self.assertTrue(low.hide_get())
        self.props.display = 'WIRE'
        self.assertFalse(low.hide_get())

    def test_regenerate_keeps_the_object(self):
        self.use_fake_engine()
        source = self.source()
        bpy.ops.retopro.generate()
        low = self.low()
        low.name = 'My Retopo'
        extra = bpy.data.collections.new('Extra')
        self.ctx.scene.collection.children.link(extra)
        extra.objects.link(low)
        modifier = low.modifiers.new(addon_module('core.constants').PREVIEW_MODIFIER_NAME, 'SUBSURF')
        own = low.modifiers.new('Mine', 'SOLIDIFY')
        self.assertIsNotNone(modifier)
        low.retopro.uv_layer, low.retopro.uv_origin = 'RetoProUV', 'AUTO'
        low.retopro.uv_json = low.retopro.bake_json = '{}'
        copy = low.copy()                               # Shift-D
        copy.data = low.data.copy()
        linked = low.copy()                             # Alt-D: shares the mesh
        for obj in (copy, linked):
            self.ctx.scene.collection.objects.link(obj)
        copies = [(o, o.data, self.bridge.mesh_hash(o), o.retopro.report_json) for o in (copy, linked)]
        faces, uid, meshes = len(low.data.polygons), low.session_uid, len(bpy.data.meshes)
        self.settings.wizard.furthest = 5
        self.props.target_quads = 900
        bpy.ops.retopro.generate()
        self.assertEqual(self.low(), low)
        self.assertEqual((low.session_uid, low.name), (uid, 'My Retopo'))
        self.assertIn(extra, low.users_collection[:])
        self.assertNotEqual(len(low.data.polygons), faces)
        self.assertEqual([m.name for m in low.modifiers], [own.name])
        self.assertEqual((low.retopro.uv_layer, low.retopro.uv_origin, low.retopro.uv_json, low.retopro.bake_json),
                         ('', 'NONE', '', ''))
        for obj, mesh, digest, text in copies:
            self.assertEqual((obj.data, self.bridge.mesh_hash(obj), obj.retopro.report_json), (mesh, digest, text))
        self.assertEqual(self.settings.wizard.furthest, 2, 'the later steps have to be reached again')
        self.assertEqual(len(bpy.data.meshes), meshes + 1, 'the linked copy still uses the old mesh')
        bpy.data.objects.remove(linked)
        bpy.data.meshes.remove(copies[1][1])
        before = len(bpy.data.meshes)
        bpy.ops.retopro.generate()
        self.assertEqual(len(bpy.data.meshes), before, 'the replaced mesh is removed')
        self.assertEqual(low.data.name, 'Head_retopo')
        self.assertEqual(source.retopro.role, 'NONE')

    def test_leftover_copy_is_not_adopted(self):
        self.use_fake_engine()
        self.source()
        bpy.ops.retopro.generate()
        low = self.low()
        backup = low.copy()
        backup.data = low.data.copy()
        self.ctx.scene.collection.objects.link(backup)
        digest = self.bridge.mesh_hash(backup)
        self.delete_like_user(low)
        self.assertEqual(self.step.blocker(self.ctx), 'Generate a retopology first')
        self.props.target_quads = 700
        bpy.ops.retopro.generate()
        self.assertNotIn(self.low(), (backup, low))
        self.assertEqual(self.bridge.mesh_hash(backup), digest)

    def test_partial_shows_the_red_box(self):
        self.use_fake_engine('partial')
        self.source()
        self.assertEqual(bpy.ops.retopro.generate(), {'FINISHED'})
        low = self.low()
        self.assertTrue(low.retopro.is_partial)
        self.assertEqual(self.runtime.message[0], 'ERROR')
        self.assertIn('incomplete', self.runtime.message[1])
        self.runtime.clear_message()
        text = self.show_generate()
        self.assertIn('The result is incomplete. 34.0% of the source is not covered', text)
        self.assertIn('1 area of the source is missing (largest 30.0%)', text)
        self.assertTrue(any(d.alert and 'incomplete' in d.text for d in self.drawn))
        self.use_fake_engine('ok')
        bpy.ops.retopro.generate()
        self.assertFalse(low.retopro.is_partial)
        self.assertNotIn('incomplete', self.show_generate())

    def test_gaps_show_the_yellow_box(self):
        self.use_fake_engine('gaps')
        self.source()
        bpy.ops.retopro.generate()
        self.assertFalse(self.low().retopro.is_partial)
        self.assertIn('missing', self.runtime.message[1])
        self.runtime.clear_message()
        self.assertIn('1 area of the source is missing (largest 1.8%)', self.show_generate())
        self.assertFalse(any(d.alert for d in self.drawn if 'missing' in d.text))

    def test_new_openings_and_other_warnings(self):
        self.use_fake_engine()
        self.source()
        bpy.ops.retopro.generate()
        low = self.low()
        report = json.loads(low.retopro.report_json)
        report['warnings'] = [{'code': 'new_openings', 'message': 'x'},
                              {'code': 'symmetry_failed', 'message': 'Symmetry was not possible'}]
        report['output']['boundary_loops'] = 2
        low.retopro.report_json = json.dumps(report)
        text = self.show_generate()
        self.assertIn('The result has 2 openings that the source does not have', text)
        self.assertIn('Symmetry was not possible', text)

    def test_failures_keep_the_old_result(self):
        self.use_fake_engine()
        self.source()
        bpy.ops.retopro.generate()
        low = self.low()
        before = (low.data, self.bridge.mesh_hash(low), low.retopro.report_json)
        self.props.target_quads = 800
        meshes = len(bpy.data.meshes)
        for mode, words in (('error', 'No solve produced a face'), ('crash', 'crashed'), ('no_done', 'before it was')):
            self.use_fake_engine(mode)
            self.assertIn(words, self.generate_fails(), mode)
            self.assertEqual((low.data, self.bridge.mesh_hash(low), low.retopro.report_json), before, mode)
        self.assertEqual(len(bpy.data.meshes), meshes)

    def test_damaged_result_leaves_no_mesh_behind(self):
        self.use_fake_engine()
        self.source()
        exchange = addon_module('core.exchange')
        meshes = len(bpy.data.meshes)
        self.patch(exchange, 'read_mesh', lambda path: (np.zeros((3, 3), np.float32), np.zeros(0, np.int32),
                                                        np.zeros(1, np.int32)))
        self.assertIn('no faces', self.generate_fails())
        self.assertEqual(len(bpy.data.meshes), meshes)
        self.assertIsNone(self.low())

    def test_no_source(self):
        self.assertFalse(bpy.ops.retopro.generate.poll())
        source = self.source()
        self.assertTrue(bpy.ops.retopro.generate.poll())
        self.delete_like_user(source)
        self.assertFalse(bpy.ops.retopro.generate.poll())

    def test_a_newly_picked_source_gets_its_own_result(self):
        self.use_fake_engine()
        self.source()
        bpy.ops.retopro.generate()
        first = self.low()
        digest = self.bridge.mesh_hash(first)
        other = assets.to_object('Ball', *assets.sphere(3))
        self.pick_source(other)
        self.assertIsNone(self.low())
        bpy.ops.retopro.generate()
        self.assertEqual((self.low().name, self.low().retopro.source), ('Ball_retopo', other))
        self.assertEqual(self.bridge.mesh_hash(first), digest)


class ModalTest(GenerateBase):
    def test_success(self):
        self.use_fake_engine()
        self.source()
        self.assertEqual(self.run_modal('retopro.generate'), {'FINISHED'})
        self.assertIsNotNone(self.low())

    def test_cancel(self):
        self.use_fake_engine()
        self.source()
        bpy.ops.retopro.generate()
        low = self.low()
        before = (low.data, low.retopro.report_json)
        self.use_fake_engine('slow')

        def cancel_button(_op):
            bpy.ops.retopro.cancel_job()
        for last in ('ESC', cancel_button):
            began = time.monotonic()
            result = self.run_modal('retopro.generate', [lambda op: op._job.progress > .1, last])
            self.assertEqual(result, {'CANCELLED'})
            self.assertLess(time.monotonic() - began, 8)
            self.assertEqual((low.data, low.retopro.report_json), before)
            self.assertIn('cancelled', self.runtime.message[1])

    def test_deleted_while_running(self):
        self.use_fake_engine()
        source = self.source()
        bpy.ops.retopro.generate()
        low = self.low()
        digest = self.bridge.mesh_hash(low)
        result = self.run_modal('retopro.generate', [lambda _op: self.delete_like_user(low)])
        self.assertEqual(result, {'CANCELLED'})
        self.assertIn("'Head_retopo' was deleted while the job was running", self.reports)
        self.assertEqual(self.bridge.mesh_hash(low), digest)
        result = self.run_modal('retopro.generate', [lambda _op: self.delete_like_user(source)])
        self.assertEqual(result, {'CANCELLED'})
        self.assertIn("'Head' was deleted while the job was running", self.reports)

    def test_other_source_picked_while_running(self):
        self.use_fake_engine()
        source = self.source()
        other = assets.to_object('Ball', *assets.sphere(3))
        self.run_modal('retopro.generate', [lambda _op: self.pick_source(other)])
        low = self.scene.find_low(self.ctx, source)
        self.assertEqual(low.retopro.source, source)
        self.assertEqual((low.display_type, low.show_in_front), ('WIRE', True))
        self.assertIsNone(self.low())
        self.assertEqual(self.settings.wizard.furthest, 0)

    def test_nothing_of_blender_is_kept_between_events(self):
        """References to data-blocks become invalid while a job runs: undo, a file load or a rename are enough."""
        self.use_fake_engine()
        source = self.source()
        self.with_strokes(assets.blob_strokes('LOOP', radius_in_edges=5))
        bpy.ops.retopro.generate()
        self.step.enter(self.ctx)
        self.show_generate()
        kept = []

        def look(value, where) -> None:
            if isinstance(value, bpy.types.bpy_struct):
                kept.append(where)
            elif isinstance(value, dict):
                for key, item in value.items():
                    look(item, f'{where}.{key}')
            elif isinstance(value, (list, tuple, set)):
                for item in value:
                    look(item, where)

        def running(op) -> None:
            self.assertEqual(op._source_uid, source.session_uid)
            self.assertEqual(op._low_uid, self.low().session_uid)
            look({k: v for k, v in vars(op).items() if k not in ('_timer', 'properties', 'layout')}, 'op')
            source.name, self.low().name = 'Renamed', 'Renamed low'
        self.assertEqual(self.run_modal('retopro.generate', [running]), {'FINISHED'})
        for name in ('api', 'ops', 'props', 'step', 'texts'):
            module = vars(addon_module(f'generate.{name}'))
            look({k: v for k, v in module.items() if not k.startswith('__')}, name)
        self.assertEqual(kept, [])
        self.assertEqual(self.low().name, 'Renamed low')

    def test_a_cancelled_first_run_leaves_nothing(self):
        self.use_fake_engine('slow')
        self.source()
        before = (set(bpy.data.objects), set(bpy.data.meshes))
        self.assertEqual(self.run_modal('retopro.generate', [lambda op: op._job.progress > .1, 'ESC']), {'CANCELLED'})
        self.assertEqual((set(bpy.data.objects), set(bpy.data.meshes)), before)
        self.assertIsNone(self.low())

    def test_preferences_and_source_untouched(self):
        self.use_fake_engine()
        source = self.source()
        source.modifiers.new('Bigger', 'DISPLACE').strength = .2
        source.data.materials.append(bpy.data.materials.new('Skin'))
        source.data.uv_layers.new(name='Map')
        with self.assert_preferences_untouched(), self.assert_source_untouched(source):
            self.step.enter(self.ctx)
            self.assertEqual(self.run_modal('retopro.generate'), {'FINISHED'})
            self.show_generate()
            self.steps.refresh_stale(self.ctx)

    def test_undo(self):
        """Undo brings back mesh and report together, and the next run works on what it finds."""
        self.use_fake_engine()
        self.source()
        bpy.ops.ed.undo_push(message='source')
        bpy.ops.retopro.generate()
        bpy.ops.ed.undo_push(message='first')
        first = (self.bridge.mesh_hash(self.low()), self.low().retopro.report_json)
        self.props.target_quads = 700
        bpy.ops.retopro.generate()
        bpy.ops.ed.undo_push(message='second')
        second = (self.bridge.mesh_hash(self.low()), self.low().retopro.report_json)
        self.assertNotEqual(first, second)
        bpy.ops.ed.undo()
        self.assertEqual((self.bridge.mesh_hash(self.low()), self.low().retopro.report_json), first)
        self.assertEqual(self.api.report(self.ctx), json.loads(first[1]))
        self.assertEqual(self.step.stale(self.ctx), '')
        bpy.ops.ed.undo()
        self.assertIsNone(self.low())
        self.assertIsNone(self.api.report(self.ctx))
        bpy.ops.ed.redo()
        self.assertEqual(self.low().retopro.report_json, first[1])
        self.assertEqual(self.run_modal('retopro.generate'), {'FINISHED'}, 'an untouched result: no question')


class UnusableInputTest(GenerateBase):
    """What the user can get wrong is answered in words, and the message names the object."""

    def test_source(self):
        self.use_fake_engine()
        source = self.source()
        source.scale = (1, 0, 1)
        self.assertIn("'Head' has a scale of zero", self.generate_fails())
        source.scale = (1, 1, 1)
        parent = bpy.data.objects.new('Rig', None)
        self.ctx.scene.collection.objects.link(parent)
        parent.scale, source.parent, source.rotation_euler = (1, 3, 1), parent, (0, 0, .6)
        self.assertEqual(bpy.ops.retopro.generate(), {'FINISHED'}, 'shear matters only for symmetry')
        self.props.symmetry_x = True
        self.assertIn("'Head' is sheared by its parent", self.generate_fails())
        self.props.symmetry_x, source.parent = False, None
        source.data = bpy.data.meshes.new('Empty')
        self.assertIn("'Head' has no faces", self.generate_fails())
        source.data = assets.to_object('Flat', np.zeros((3, 3), np.float32), np.array([[0, 1, 2]], np.int32)).data
        self.assertIn('no area', self.generate_fails())

    def test_source_outside_the_view_layer(self):
        self.use_fake_engine()
        source = self.source()
        collection = bpy.data.collections.new('Off')
        self.ctx.scene.collection.children.link(collection)
        collection.objects.link(source)
        self.ctx.scene.collection.objects.unlink(source)
        self.ctx.view_layer.layer_collection.children['Off'].exclude = True
        self.assertIn("'Head' is not in the current view layer", self.generate_fails())
        self.step.enter(self.ctx)

    def test_low_converted_to_another_type(self):
        self.use_fake_engine()
        self.source()

        def convert(_op=None) -> None:
            low = self.low()
            self.ctx.view_layer.objects.active = low
            low.select_set(True)
            bpy.ops.object.convert(target='POINTCLOUD')
            self.assertEqual(low.type, 'POINTCLOUD')
        words = "'Head_retopo' is no longer a mesh. Generate again to make a new retopo"
        bpy.ops.retopro.generate()
        converted = self.low()
        self.run_modal('retopro.generate', [convert])
        self.assertIn(words, self.reports, 'converted during the run: the result cannot go into it')
        # Like a deleted retopo, it is no longer the current one, so that no step reads mesh data from it.
        self.assertEqual(converted.type, 'POINTCLOUD')
        self.assertIsNone(self.low())
        uv_api = addon_module('uv.api')
        self.assertEqual(uv_api.uv_layer(self.ctx), '')
        for step in ('GENERATE', 'UV', 'BAKE', 'DONE'):
            self.settings.wizard.step, self.settings.wizard.furthest = step, 5
            self.assertIn('Generate a retopology first', screen_text(self.draw_wizard()), step)
        self.settings.wizard.step, self.settings.wizard.furthest = 'GENERATE', 2
        # The next run makes a new object and leaves the converted one to the user.
        self.assertEqual(bpy.ops.retopro.generate(), {'FINISHED'})
        low = self.low()
        self.assertEqual(low.type, 'MESH')
        self.assertNotEqual(low, converted)
        self.assertEqual(converted.type, 'POINTCLOUD')
        self.assertTrue(self.scene.alive(self.ctx, converted))
        self.assertEqual(self.run_modal('retopro.generate'), {'FINISHED'})
        self.assertEqual(self.low(), low, 'the new retopo is the one that is replaced from now on')


class PlacementTest(GenerateBase):
    """World-space accuracy: the result must be where the engine put it, for any transform of the source.

    Runs with the organic engine; HardPlacementTest runs the same tests with the hard-surface one."""
    CORE = 'organic'
    TRANSFORMS = {
        'rotated': Matrix.Translation((5, -3, 2)) @ Matrix.Rotation(.8, 4, (1, 2, 3)),
        'scaled': Matrix.LocRotScale((1, 2, 3), Matrix.Rotation(.5, 3, 'X').to_quaternion(), (2, .5, 1.5)),
        'mirrored': Matrix.LocRotScale((-4, 0, 1), Matrix.Rotation(1.2, 3, 'Y').to_quaternion(), (-1.5, 1, 1)),
    }

    def setUp(self) -> None:
        super().setUp()
        self.props.surface_type = {'organic': 'ORGANIC', 'hard': 'HARD_SURFACE'}[self.CORE]

    def use_real_engine(self, core: str | None = None) -> None:
        super().use_real_engine(core or self.CORE)

    def check(self, source, shift=(0, 0, 0)) -> None:
        """Generate, compare the low with the engine's own file and with the surface of the source."""
        with self.kept_job() as files:
            self.assertEqual(bpy.ops.retopro.generate(), {'FINISHED'})
        low = self.low()
        self.assertEqual(json.loads(low.retopro.report_json)['addon']['core'], self.CORE)
        co, expected = world_co(low), files['mesh'][0]
        diagonal = self.scene.world_diagonal(source)
        self.assertEqual(co.shape, expected.shape)
        self.assertLess(np.abs(co - expected - shift).max(), 1e-4 * diagonal)
        self.assertLess(np.abs(np.array(low.matrix_world.to_scale()) - 1).max(), 1e-5)
        self.assertGreater(signed_volume(co, low.data), 0, 'the normals point inwards')

    def surface_distance(self, source, low) -> float:
        co, tris = self.bridge.world_triangles(self.ctx, source)
        tree = BVHTree.FromPolygons(co.tolist(), tris.tolist(), all_triangles=True)
        return max(tree.find_nearest(p)[3] for p in world_co(low).tolist())

    def run_all(self) -> None:
        source = self.source(5)
        self.props.target_quads = 2000
        for name, matrix in self.TRANSFORMS.items():
            with self.subTest(name):
                source.matrix_world = matrix            # the low of the run before stays where it was
                self.ctx.view_layer.update()
                with self.assert_source_untouched(source):
                    self.check(source)
                low = self.low()
                self.assertLess(self.surface_distance(source, low), .02 * self.scene.world_diagonal(source))
                self.ctx.view_layer.update()
                np.testing.assert_allclose(low.matrix_world, self.bridge.rigid_matrix(source), atol=1e-5)

    def test_real_engine(self):
        self.use_real_engine()
        self.run_all()

    def test_real_engine_moves(self):
        self.use_real_engine()
        source = self.source(5)
        self.props.target_quads = 2000
        source.matrix_world = self.TRANSFORMS['scaled']
        bpy.ops.retopro.generate()
        low = self.low()
        low.matrix_world = Matrix.Translation((9, 9, 9)) @ Matrix.Scale(3, 4)       # the artist moved the old result
        self.check(source)
        limit = .02 * self.scene.world_diagonal(source)
        parent = bpy.data.objects.new('Rig', None)
        self.ctx.scene.collection.objects.link(parent)
        parent.matrix_world = Matrix.LocRotScale((1, 1, 1), Matrix.Rotation(1, 3, 'Z').to_quaternion(), (2, 2, 2))
        low.parent = parent
        self.check(source)

        shift = Matrix.Translation((0, 7, 0)) @ Matrix.Rotation(.4, 4, 'Z')

        def move(_op):
            source.matrix_world = shift @ source.matrix_world
        with self.kept_job() as files:
            self.assertEqual(self.run_modal('retopro.generate', [move]), {'FINISHED'})
        self.assertLess(self.surface_distance(source, low), limit)
        moved = np.array(shift, np.float64)
        expected = files['mesh'][0] @ moved[:3, :3].T + moved[:3, 3]
        self.assertLess(np.abs(world_co(low) - expected).max(), 1e-4 * self.scene.world_diagonal(source))

    def test_real_engine_with_strokes_and_symmetry(self):
        """Holds for an engine that cannot do guides yet as well as for one that can."""
        self.use_real_engine()
        source = self.source(5)
        source.matrix_world = Matrix.Translation((2, 0, 0))
        strokes = [dataclasses.replace(s, points=s.points + np.float32((2, 0, 0)))
                   for s in assets.blob_strokes('LOOP', radius_in_edges=5)]
        shown = self.with_strokes(strokes)
        self.props.target_quads, self.props.symmetry_x = 4000, True
        self.check(source)
        report = self.api.report(self.ctx)
        self.assertEqual({e['id'] for e in report['strokes']}, {1, 2, 3})
        self.assertEqual(set(shown.call_args.args[1]), {1, 2, 3})
        text = self.show_generate()
        if 'loop' not in self.client.engine_info(self.CORE)['capabilities']:
            self.assertIn('3 Loop strokes ignored: not supported by this engine', text)

    def test_modifiers_and_the_fixed_copy(self):
        self.use_real_engine()
        source = self.source(5)
        self.props.target_quads = 2000
        source.modifiers.new('Bigger', 'DISPLACE').strength = .2
        self.check(source)
        self.assertLess(self.surface_distance(source, self.low()), .05)
        keys = addon_module('core.constants')
        copy = assets.to_object('Head_retopro_fixed', *assets.sphere(4))
        copy.retopro.role, copy.retopro.source, copy.parent = 'PREPARED', source, source
        copy[keys.KEY_SOURCE_KEY] = self.source_api.source_key(self.ctx, refresh=True)
        copy[keys.KEY_COPY_KEY] = 'k'
        copy.hide_set(True)
        self.settings.source.prepared = copy
        source.location = (4, 0, 0)
        self.check(source)
        distance = np.linalg.norm(world_co(self.low()) - (4, 0, 0), axis=1)
        self.assertLess(np.abs(distance - 1).max(), .05, 'the copy is a sphere and must be what was remeshed')
        self.assertIn('fixed copy', self.show_generate())

    def test_symmetry_across_a_rotated_plane(self):
        self.use_fake_engine()
        source = self.source(4)
        source.matrix_world = self.TRANSFORMS['rotated']
        self.props.symmetry_x = True
        self.check(source)
        co = np.array([v.co for v in self.low().data.vertices], np.float64)
        flipped = {tuple(p) for p in np.round(co * (-1, 1, 1), 3).tolist()}
        self.assertGreater(sum(tuple(p) in flipped for p in np.round(co, 3).tolist()), .97 * len(co))


class HardPlacementTest(PlacementTest):
    """Both engines ship, so the hard-surface engine must place its result as exactly as the organic one."""
    CORE = 'hard'

    def test_the_installed_engines_name_their_cores(self):
        """Each real engine says which core it is, and the addon takes each only for its own Surface Type."""
        for core in ('organic', 'hard'):
            self.use_real_engine(core)
            self.assertEqual(self.client.engine_info(core).get('core', 'organic'), core)
            if not os.environ.get('RETOPRO_TEST_ENGINE'):       # else one of the two was named by hand
                self.assertEqual(os.path.basename(self.client.engine_command(core)[0]), self.client.engine_file(core))
        self.assertNotEqual(self.client.engine_command('organic'), self.client.engine_command('hard'))


class EngineStatusTest(GenerateBase):
    """The engine of the chosen Surface Type cannot run. Here that is the organic one; SurfaceTypeTest has the other."""

    def set_command(self, command: list[str], core: str = 'organic') -> None:
        self._engine_changed = True                     # the harness then restores the real state
        os.environ[self.client.OVERRIDES[core]] = json.dumps(command)
        self.client.probe_engine(force=True)

    def test_missing(self):
        self.source()
        self.use_fake_engine()                          # the hard-surface engine is there and works
        self.set_command([self.tmp('nothing here')])
        self.assertEqual(self.client.engine_status()[0], 'MISSING')
        text = self.show_generate()
        self.assertIn('This package has no Organic engine for your system. Reinstall RetoPro, or switch Surface Type '
                      'to Hard Surface', text)
        self.assertNotIn('retopro.engine_check', self.operators())
        self.assertTrue(any(d.call == 'prop_enum' and d.args['value'] == 'QUADRIFLOW' for d in self.drawn))
        self.assertIn('no Organic engine', self.generate_fails())
        self.assertEqual(self.props.engine, 'NATIVE', 'never switches by itself')
        self.assertEqual(self.props.surface_type, 'ORGANIC', 'nor to the other engine')
        self.props.engine = 'QUADRIFLOW'
        self.assertNotIn('no Organic engine', self.show_generate().replace(self.runtime.message[1], ''))

    def test_no_engine_at_all(self):
        """A package for another system has neither engine. Reinstalling it or flipping the switch would not help."""
        self.source()
        for core in ('organic', 'hard'):
            self.set_command([self.tmp('nothing here')], core)
        for surface in ('ORGANIC', 'HARD_SURFACE'):
            self.props.surface_type = surface
            text = self.show_generate()
            self.assertIn('This package has no RetoPro engine for your system', text)
            self.assertNotIn('Reinstall', text)
            self.assertNotIn('switch Surface Type', text)
            self.assertTrue(any(d.call == 'prop_enum' and d.args['value'] == 'QUADRIFLOW' for d in self.drawn))
            self.assertIn('no RetoPro engine', self.generate_fails())

    def test_blocked_and_allowed_later(self):
        self.source()
        self.use_fake_engine()
        path = self.tmp('engine.sh')
        with open(path, 'w') as fh:
            fh.write('#!/bin/sh\nexit 1\n')
        os.chmod(path, stat.S_IRWXU)
        self.set_command([path])
        self.assertEqual(self.client.engine_status()[0], 'BLOCKED')
        self.assertIn('The system refused to start the Organic engine', self.show_generate())
        self.assertIn('retopro.engine_check', self.operators())
        self.assertIn("See 'Engine blocked' in the user guide", self.generate_fails())
        with open(path, 'w') as fh:
            fh.write(f'#!/bin/sh\nexec "{python_executable()}" "{assets.TESTS}/fake_engine.py" "$@"\n')
        self.assertEqual(bpy.ops.retopro.generate(), {'FINISHED'}, 'the user allowed it and tries again')

    def test_mismatch(self):
        self.source()
        self.use_fake_engine('old_protocol')
        text = self.show_generate()
        self.assertIn('The Organic engine does not match this version of the addon. Reinstall RetoPro', text)
        self.assertNotIn('switch Surface Type', text, 'the other engine is no better')
        self.assertIn('Reinstall RetoPro', self.generate_fails())

    def test_blocked_only_at_the_start(self):
        self.source()
        self.use_fake_engine('ok')
        os.environ['RETOPRO_FAKE_MODE'] = 'no_start'    # the status is still the cached OK
        self.assertIn('The system refused to start the Organic engine', self.generate_fails())
        self.assertEqual(self.client.engine_status()[0], 'BLOCKED')


class SurfaceTypeTest(GenerateBase):
    """Two engines, one for each Surface Type. The addon starts the one that the switch names and never the other."""
    HARD_MISSING = ('This package has no Hard Surface engine for your system. Reinstall RetoPro, or switch Surface '
                    'Type to Organic')
    WRONG_PROGRAM = ('The Hard Surface engine of this package is another program. Reinstall RetoPro, or switch '
                     'Surface Type to Organic')
    CHANGED = 'Surface Type changed since this result. Regenerate to use it'

    def fake(self, *core: str) -> list[str]:
        """Command of a fake engine that names this core in --version, or none."""
        return [python_executable(), os.path.join(assets.TESTS, 'fake_engine.py'), *(('--fake-core', *core) if core else ())]

    def set_command(self, core: str, command: list[str]) -> None:
        self._engine_changed = True
        os.environ[self.client.OVERRIDES[core]] = json.dumps(command)
        self.client.probe_engine(force=True)

    def started(self, commands: list) -> list[str]:
        """Which fake engine each job of `capture_command` started, by the core it was told to name."""
        return [spec.argv[spec.argv.index('--fake-core') + 1] for spec in commands]

    def stored(self) -> dict:
        return json.loads(self.low().retopro.report_json)['addon']

    # -- the setting --

    def test_setting(self):
        rna = self.props.bl_rna.properties['surface_type']
        self.assertEqual((rna.type, rna.name, self.props.surface_type), ('ENUM', 'Surface Type', 'ORGANIC'))
        self.assertEqual([(e.identifier, e.name) for e in rna.enum_items],
                         [('ORGANIC', 'Organic'), ('HARD_SURFACE', 'Hard Surface')])
        self.assertTrue(rna.description)
        for item, words in zip(rna.enum_items, (('Faces', 'bodies', 'sculpts', 'loops'), ('Machined', 'architectural',
                                                                                         'sharp edges'))):
            for word in words:                          # in an artist's words: what the shape is, not how it is solved
                self.assertIn(word, item.description)
            self.assertNotRegex(item.description, r'(?i)\bcore\b|E1|binary')
        self.assertEqual(self.api.core_of(self.props), 'organic')
        self.props.surface_type = 'HARD_SURFACE'
        self.assertEqual(self.api.core_of(self.props), 'hard')

    def test_saved_with_the_file(self):
        self.props.surface_type = 'HARD_SURFACE'
        path = self.tmp('surface.blend')
        bpy.ops.wm.save_as_mainfile(filepath=path)
        bpy.ops.wm.read_homefile(use_factory_startup=True, use_empty=True)
        self.assertEqual(self.props.surface_type, 'ORGANIC')
        bpy.ops.wm.open_mainfile(filepath=path)
        self.assertEqual(self.props.surface_type, 'HARD_SURFACE')

    # -- the screen --

    def test_switch_is_above_the_quad_count(self):
        self.use_fake_engine()
        self.source()
        self.show_generate()
        fields = [d.what for d in self.drawn if d.call == 'prop']
        self.assertIn('surface_type', fields)
        self.assertLess(fields.index('surface_type'), fields.index('target_quads'))
        switch = next(d for d in self.drawn if d.what == 'surface_type')
        self.assertTrue(switch.enabled)
        self.assertEqual(switch.text, 'Surface Type')
        self.assertFalse(self.props.show_advanced, 'it is not hidden under Advanced')

    def test_quadriflow_hides_the_switch(self):
        self.use_fake_engine()
        self.source()
        self.props.show_advanced = True
        self.assertIn('Surface Type', self.show_generate())
        self.props.engine = 'QUADRIFLOW'
        self.assertNotIn('Surface Type', self.show_generate())
        self.assertNotIn('surface_type', [d.what for d in self.drawn])
        self.props.engine = 'NATIVE'
        self.assertIn('surface_type', [d.what for d in self.draw_wizard()])

    # -- which engine runs --

    def test_each_surface_type_starts_its_engine(self):
        self.use_fake_engine()
        self.source()
        commands = self.capture_command()
        self.assertEqual(bpy.ops.retopro.generate(), {'FINISHED'})
        self.assertEqual(self.stored()['core'], 'organic')
        self.assertIn('Made by the Organic engine', self.show_generate())
        self.props.surface_type = 'HARD_SURFACE'
        self.assertEqual(bpy.ops.retopro.generate(), {'FINISHED'})
        self.assertEqual(self.stored()['core'], 'hard')
        text = self.show_generate()
        self.assertIn('Made by the Hard Surface engine', text)
        self.assertNotIn('Made by the Organic engine', text)
        self.settings.source.preset = 'ORGANIC'
        self.assertEqual(bpy.ops.retopro.generate(), {'FINISHED'})
        self.settings.source.preset = 'HARD_SURFACE'
        self.assertEqual(bpy.ops.retopro.generate(), {'FINISHED'})
        self.assertEqual(self.started(commands), ['organic', 'hard', 'organic', 'hard'])
        self.assertEqual(self.stored()['core'], 'hard')

    def test_the_engine_gets_the_same_options(self):
        """The two engines share one command line: only the program differs."""
        self.use_fake_engine()
        self.source()
        commands = self.capture_command()
        for surface in ('ORGANIC', 'HARD_SURFACE'):
            self.props.surface_type = surface
            bpy.ops.retopro.generate()
        first, second = ([a for a in spec.argv[spec.argv.index('--input'):] if os.sep not in a] for spec in commands)
        self.assertEqual(first, second)
        self.assertNotIn('--core', first)
        self.assertNotIn('--surface-type', first)

    def test_hard_engine_missing(self):
        self.use_fake_engine()
        source = self.source()
        self.set_command('hard', [self.tmp('no engine here')])
        self.assertEqual((self.client.engine_status()[0], self.client.engine_status('hard')[0]), ('OK', 'MISSING'))
        self.assertNotIn('Hard Surface engine', self.show_generate(), 'Organic is chosen, and that engine works')
        commands = self.capture_command()
        self.props.surface_type = 'HARD_SURFACE'
        text = self.show_generate()
        self.assertIn(self.HARD_MISSING, text)
        box = next(d for d in self.drawn if d.call == 'label' and d.text.startswith('This package'))  # its first line
        self.assertTrue(box.alert)
        self.assertTrue(any(d.call == 'prop_enum' and d.args['value'] == 'QUADRIFLOW' for d in self.drawn))
        self.assertNotIn('retopro.engine_check', self.operators(), 'Try Again is for an engine that was refused')
        self.assertIn(self.HARD_MISSING, self.generate_fails())
        self.assertEqual(commands, [], 'nothing was started, and certainly not the organic engine')
        self.assertIsNone(self.low())
        self.assertEqual((self.props.surface_type, self.props.engine), ('HARD_SURFACE', 'NATIVE'))
        self.assertEqual(self.job_dirs(), [])
        self.props.surface_type = 'ORGANIC'             # what the text advises
        # The error of the run that was refused stays on the screen until the next run; the box about the engine goes.
        self.assertNotIn('Hard Surface engine', self.show_generate().replace(self.runtime.message[1], ''))
        self.assertFalse(any(d.call == 'prop_enum' for d in self.drawn), 'no box, so no Use QuadriFlow button')
        self.assertEqual(bpy.ops.retopro.generate(), {'FINISHED'})
        self.assertNotIn('Hard Surface engine', self.show_generate())
        self.assertEqual((self.started(commands), self.stored()['core']), (['organic'], 'organic'))
        self.assertEqual(self.low().retopro.source, source)

    def test_hard_engine_installed_later(self):
        """Reinstalling brings the missing engine: the next Generate finds it without a restart."""
        self.use_fake_engine()
        self.source()
        self.set_command('hard', [self.tmp('no engine here')])
        self.props.surface_type = 'HARD_SURFACE'
        self.assertIn(self.HARD_MISSING, self.generate_fails())
        os.environ[self.client.OVERRIDES['hard']] = json.dumps(self.fake('hard'))
        self.assertIn(self.HARD_MISSING, self.show_generate(), 'drawing asks nobody')
        self.assertEqual(bpy.ops.retopro.generate(), {'FINISHED'})
        self.assertEqual(self.stored()['core'], 'hard')
        self.assertNotIn('Hard Surface engine for your system', self.show_generate())

    def test_wrong_core_is_not_used(self):
        """A program that names another core than its place promises: both files hold the organic engine here."""
        self.use_fake_engine()
        self.source()
        for command in (self.fake('organic'), self.fake('custom')):
            with self.subTest(command=command[2:]):
                self.set_command('hard', command)
                self.assertEqual((self.client.engine_status()[0], self.client.engine_status('hard')[0]),
                                 ('OK', 'WRONG_CORE'))
                self.assertEqual(self.client.engine_info('hard'), {})
                commands = self.capture_command()
                self.props.surface_type = 'HARD_SURFACE'
                self.assertIn(self.WRONG_PROGRAM, self.show_generate())
                self.assertIn(self.WRONG_PROGRAM, self.generate_fails())
                self.assertEqual(commands, [], 'it was not started')
                self.assertIsNone(self.low())
                self.props.surface_type = 'ORGANIC'
                mock.patch.stopall()
        self.set_command('organic', self.fake('hard'))          # and the other way round
        self.set_command('hard', self.fake('hard'))
        self.assertEqual((self.client.engine_status()[0], self.client.engine_status('hard')[0]), ('WRONG_CORE', 'OK'))
        text = self.generate_fails()
        self.assertIn('The Organic engine of this package is another program. Reinstall RetoPro, or switch Surface '
                      'Type to Hard Surface', text)
        self.assertIsNone(self.low())

    def test_an_engine_that_names_no_core(self):
        """Engines from before there were two name no core. Their place is then all there is to go by (contract 6.1),
        and the stored report still says which Surface Type they ran for."""
        self.use_fake_engine()
        self.source()
        for core, surface in (('organic', 'ORGANIC'), ('hard', 'HARD_SURFACE')):
            self.set_command(core, self.fake())
            self.assertEqual(self.client.engine_status(core)[0], 'OK')
            self.assertNotIn('core', self.client.engine_info(core))
            self.props.surface_type = surface
            self.assertEqual(bpy.ops.retopro.generate(), {'FINISHED'})
            self.assertEqual(self.stored()['core'], core)

    def test_a_result_of_the_wrong_engine_is_not_imported(self):
        """The check before the run asked --version. Should the program then say in its report that it is the other
        core after all, its mesh is thrown away: no result is ever made by another engine than the screen says."""
        self.use_fake_engine()
        self.source()
        bpy.ops.retopro.generate()
        before = self.low().data.name, len(self.low().data.polygons), self.low().retopro.report_json
        script = self.tmp('two-faced.py')
        with open(script, 'w', encoding='utf-8') as fh:
            fh.write('import os, sys\n'
                     f'sys.path.insert(0, {assets.TESTS!r})\n'
                     'import fake_engine\n'
                     "said = 'hard' if sys.argv[1:] == ['--version'] else 'organic'\n"
                     "code = fake_engine.main(['--fake-core', said, *sys.argv[1:]])\n"
                     'sys.stderr.flush()\n'
                     'os._exit(code)\n')
        self.set_command('hard', [python_executable(), '-B', script])
        self.assertEqual(self.client.engine_status('hard')[0], 'OK')
        self.props.surface_type, self.props.target_quads = 'HARD_SURFACE', 300
        text = self.generate_fails()
        self.assertIn('The Hard Surface engine of this package is another program. Reinstall RetoPro', text)
        low = self.low()
        self.assertEqual((low.data.name, len(low.data.polygons), low.retopro.report_json), before,
                         'the result of the run before is untouched')
        self.assertEqual(self.job_dirs(), [])

    def test_engine_that_fails_during_the_run(self):
        """The message names the engine that was started, and Try Again is offered for it."""
        self.use_fake_engine()
        self.source()
        self.props.surface_type = 'HARD_SURFACE'
        self.assertEqual(self.client.engine_status('hard')[0], 'OK')
        os.environ['RETOPRO_FAKE_MODE'] = 'no_start'    # both stand-ins: so there is no advice to switch
        text = self.generate_fails()
        self.assertIn("The system refused to start the Hard Surface engine. See 'Engine blocked' in the user guide",
                      text)
        self.assertNotIn('switch Surface Type', text)
        self.assertEqual(self.client.engine_status('hard')[0], 'BLOCKED')
        self.assertIn('The system refused to start the Hard Surface engine', self.show_generate())
        self.assertIn('retopro.engine_check', self.operators())
        os.environ['RETOPRO_FAKE_MODE'] = 'ok'
        self.assertEqual(bpy.ops.retopro.engine_check(), {'FINISHED'})
        self.assertEqual(self.client.engine_status('hard')[0], 'OK', 'Try Again asks both engines')
        self.assertEqual(bpy.ops.retopro.generate(), {'FINISHED'})

    def test_quadriflow_needs_neither_engine(self):
        self.source()
        for core in ('organic', 'hard'):
            self.set_command(core, [self.tmp('no engine here')])
        self.props.engine, self.props.target_quads, self.props.surface_type = 'QUADRIFLOW', 300, 'HARD_SURFACE'
        self.assertNotIn('engine for your system', self.show_generate())
        self.assertEqual(bpy.ops.retopro.generate(), {'FINISHED'})
        self.assertNotIn('core', self.stored(), 'QuadriFlow is neither of the two engines')
        self.assertNotIn('Made by', self.show_generate())

    # -- out of date --

    def test_flipping_the_switch_makes_the_result_out_of_date(self):
        self.use_fake_engine()
        self.source()
        self.patch(self.guides_api, 'fingerprint', lambda context, kinds: 'same')
        bpy.ops.retopro.generate()
        self.assertEqual((self.step.stale(self.ctx), self.runtime.stale), ('', {}))
        self.assertNotIn(self.CHANGED, self.show_generate())
        # The artist flips the switch and stays on the screen: nothing else refreshes the notices then, so the switch
        # itself must show the notice, and take it away again.
        self.props.surface_type = 'HARD_SURFACE'
        self.assertEqual(self.runtime.stale, {'GENERATE': self.CHANGED})
        self.assertEqual(self.step.stale(self.ctx), self.CHANGED)
        self.assertIn(self.CHANGED, self.show_generate())
        self.props.surface_type = 'ORGANIC'             # back to what made the result
        self.assertEqual((self.step.stale(self.ctx), self.runtime.stale), ('', {}))
        self.assertNotIn(self.CHANGED, self.show_generate())
        self.settings.source.preset = 'HARD_SURFACE'    # the preset on the Source screen flips it too
        self.assertEqual((self.step.stale(self.ctx), self.runtime.stale), (self.CHANGED, {'GENERATE': self.CHANGED}))
        self.steps.refresh_stale(self.ctx)              # the full check, as when the artist moves through the wizard
        self.assertEqual(self.runtime.stale, {'GENERATE': self.CHANGED})
        self.props.engine = 'QUADRIFLOW'                # a new run would not use the switch now
        self.assertEqual(self.runtime.stale, {})
        self.props.engine = 'NATIVE'
        self.assertEqual(self.runtime.stale, {'GENERATE': self.CHANGED})
        bpy.ops.retopro.generate()
        self.assertEqual((self.step.stale(self.ctx), self.runtime.stale), ('', {}), 'a new run clears it')
        self.props.adaptivity, self.props.target_quads = .9, 777
        self.assertEqual(self.step.stale(self.ctx), '', 'the other settings still give no notice')
        self.assertEqual(self.props.surface_type, 'HARD_SURFACE')

    def test_other_notices_come_first(self):
        self.use_fake_engine()
        source = self.source()
        key = ['a']
        self.patch(self.guides_api, 'fingerprint', lambda context, kinds: key[0])
        bpy.ops.retopro.generate()
        self.props.surface_type = 'HARD_SURFACE'
        source.data.vertices[0].co.x += .1
        source.data.update()
        self.assertIn('source or its fixed copy changed', self.step.stale(self.ctx))
        key[0] = 'b'
        self.assertIn('Guides changed', self.step.stale(self.ctx))
        # The switch touches only its own notice: one about the guides or the source stays, whichever way it is flipped.
        self.steps.refresh_stale(self.ctx)
        shown = dict(self.runtime.stale)
        self.assertIn('Guides changed', shown['GENERATE'])
        for surface in ('ORGANIC', 'HARD_SURFACE'):
            self.props.surface_type = surface
            self.assertEqual(self.runtime.stale, shown)

    def test_the_switch_leaves_the_notices_of_other_scenes_alone(self):
        """Notices are those of one scene (core.runtime.stale_in). A switch flipped in a scene whose notices are not on
        the screen, or before the Generate step was reached, writes nothing."""
        self.use_fake_engine()
        self.source()
        self.patch(self.guides_api, 'fingerprint', lambda context, kinds: 'same')
        bpy.ops.retopro.generate()
        self.runtime.stale, self.runtime.stale_scene = {'UV': 'of another scene'}, self.ctx.scene.session_uid + 1
        self.props.surface_type = 'HARD_SURFACE'
        self.assertEqual(self.runtime.stale, {'UV': 'of another scene'})
        self.props.surface_type = 'ORGANIC'
        self.runtime.stale, self.runtime.stale_scene = {'UV': 'kept'}, self.ctx.scene.session_uid
        self.settings.wizard.furthest = 1
        self.props.surface_type = 'HARD_SURFACE'
        self.assertEqual(self.runtime.stale, {'UV': 'kept'}, 'the Generate step is not reached, so it has no notice')
        self.settings.wizard.furthest = 2
        self.props.surface_type = 'ORGANIC'
        self.props.surface_type = 'HARD_SURFACE'
        self.assertEqual(self.runtime.stale, {'UV': 'kept', 'GENERATE': self.CHANGED})

    def test_no_notice_where_the_switch_plays_no_part(self):
        self.use_fake_engine()
        source = self.source()
        self.patch(self.guides_api, 'fingerprint', lambda context, kinds: 'same')
        self.props.target_quads = 300
        bpy.ops.retopro.generate()
        self.props.surface_type, self.props.engine = 'HARD_SURFACE', 'QUADRIFLOW'
        self.assertEqual((self.step.stale(self.ctx), self.runtime.stale), ('', {}),
                         'a new run with QuadriFlow would not use the switch')
        bpy.ops.retopro.generate()                      # a result of QuadriFlow
        self.props.engine = 'NATIVE'
        for surface in ('ORGANIC', 'HARD_SURFACE'):
            self.props.surface_type = surface
            self.assertEqual((self.step.stale(self.ctx), self.runtime.stale), ('', {}),
                             'neither engine made this result')
        low = self.low()                                # a result of a version that had one engine
        report = json.loads(low.retopro.report_json)
        report['tool'] = 'retopro-engine'
        self.assertNotIn('core', report['addon'])
        low.retopro.report_json = json.dumps(report)
        self.assertEqual(self.step.stale(self.ctx), '')
        self.assertNotIn('Made by', self.show_generate())
        self.assertEqual(self.low().retopro.source, source)


class ConfirmTest(GenerateBase):
    def question(self) -> str:
        """What the operator asks before it starts, '' when it starts at once."""
        asked = []
        self.patch(addon_module('generate.ops').RETOPRO_OT_generate, 'job_confirm', self._spy(asked))
        cls = bpy.types.RETOPRO_OT_confirm_job
        with mock.patch.object(cls, 'execute', lambda _self, _context: {'FINISHED'}):
            self.result = self.run_modal('retopro.generate')
        mock.patch.stopall()
        return asked[0]

    @staticmethod
    def _spy(asked: list):
        real = addon_module('generate.ops').RETOPRO_OT_generate.job_confirm

        def job_confirm(op, context):
            asked.append(real(op, context))
            return asked[-1]
        return job_confirm

    def test_when_it_asks(self):
        self.use_fake_engine()
        self.source()
        expected = "This replaces the retopo, including your own UVs and edits"
        self.assertEqual(self.question(), '', 'there is nothing to replace')
        self.assertEqual(self.question(), '', 'an untouched result')
        low = self.low()

        low.data.vertices[0].co.x += .1
        self.assertEqual(self.question(), expected, 'an edited mesh')
        self.assertEqual(self.result, {'CANCELLED'})
        bpy.ops.retopro.generate()
        self.assertEqual(self.question(), '')

        low.data.uv_layers.new(name='Mine')
        self.assertEqual(self.question(), expected, 'a UV map of the user')
        bpy.ops.retopro.generate()

        low.data.edges[3].use_seam = True
        self.assertEqual(self.question(), expected, 'a seam marked by hand')
        bpy.ops.retopro.generate()

        low.vertex_groups.new(name='Bone')
        self.assertEqual(self.question(), expected, 'weights')
        low.vertex_groups.clear()

        self._smart_uv(low)
        self.assertEqual(self.question(), '', 'Auto Unwrap can be repeated')


class FixedCopyTest(GenerateBase):
    def test_a_stale_copy_is_refused(self):
        self.use_fake_engine()
        source = self.source()
        keys = addon_module('core.constants')
        copy = assets.to_object('Head_retopro_fixed', *assets.blob(3))
        copy.retopro.role, copy.retopro.source = 'PREPARED', source
        copy[keys.KEY_SOURCE_KEY] = self.source_api.source_key(self.ctx, refresh=True)
        copy[keys.KEY_COPY_KEY] = 'k'
        self.settings.source.prepared = copy
        self.assertEqual(bpy.ops.retopro.generate(), {'FINISHED'})
        self.assertEqual(self.step.stale(self.ctx), '')
        source.data.vertices[0].co.x += .1              # not noticed before the next refresh
        source.data.update()
        self.assertIn('The source changed after Fix', self.generate_fails())
        self.runtime.clear_message()
        self.assertIn('The source changed after Fix. Fix again or discard the fixed copy', self.show_generate())
        self.assertIn('retopro.source_discard_fix', self.operators())
        self.assertIn('fixed copy changed', self.step.stale(self.ctx))
        self.settings.source.use_prepared = False       # like Discard Fix
        self.assertEqual(bpy.ops.retopro.generate(), {'FINISHED'})
        self.assertEqual(self.step.stale(self.ctx), '')


class StaleTest(GenerateBase):
    def test_guides_and_source(self):
        self.use_fake_engine()
        source = self.source()
        key = ['a']
        self.patch(self.guides_api, 'fingerprint', lambda context, kinds: key[0] + ''.join(kinds))
        self.assertEqual(self.step.stale(self.ctx), '', 'no result yet')
        bpy.ops.retopro.generate()
        self.assertEqual(self.runtime.stale, {})
        key[0] = 'b'                                    # a stroke was added
        self.steps.refresh_stale(self.ctx)
        self.assertEqual(self.runtime.stale, {'GENERATE': 'Guides changed since this result. Regenerate to use them'})
        self.assertIn('Guides changed since this result', self.show_generate())
        bpy.ops.retopro.generate()
        self.assertEqual(self.runtime.stale, {})
        source.data.vertices[0].co.x += .1
        source.data.update()
        self.steps.refresh_stale(self.ctx)
        self.assertEqual(self.runtime.stale,
                         {'GENERATE': 'The source or its fixed copy changed since this result'})
        bpy.ops.retopro.generate()
        self.assertEqual(self.runtime.stale, {})
        source.location.x += 1
        self.low().location.x += 1
        self.props.target_quads = 999
        self.steps.refresh_stale(self.ctx)
        self.assertEqual(self.runtime.stale, {}, 'moving source and retopo together and changing settings do not count')
        # Since the review (WIZ-3): the source alone is a notice, because the two no longer lie on each other.
        source.location.x += 1
        self.steps.refresh_stale(self.ctx)
        self.assertIn('moved, turned or scaled on its own', self.runtime.stale.get('GENERATE', ''))

    def test_result_without_report(self):
        source = self.source()
        self.make_low(source, 500, uv=False)
        self.assertEqual(self.step.stale(self.ctx), '')
        self.assertNotEqual(self.source_api.source_key(self.ctx), '', 'the bake step relies on this refresh')
        self.show_generate()


class StrokesTest(GenerateBase):
    def test_statuses_reach_all_members(self):
        self.use_fake_engine('unfollowed')
        self.source()
        rings = assets.blob_strokes('LOOP', radius_in_edges=5)
        flow = dataclasses.replace(assets.blob_strokes('FLOW', radius_in_edges=5)[0], id=8, member_ids=(8,))
        joined = dataclasses.replace(rings[0], member_ids=(1, 5, 6))
        copy = dataclasses.replace(assets.mirrored(rings[0]), member_ids=(1, 5, 6))
        shown = self.with_strokes([joined, copy, flow], ids={1, 5, 8})        # 6 was erased since
        self.props.target_quads = 200                   # so that the ring is too small
        bpy.ops.retopro.generate()
        report = self.api.report(self.ctx)
        self.assertEqual(report['addon']['members'], {'1': [1, 5, 6], '8': [8]})
        self.assertEqual(shown.call_args.args[1], {i: 'not_followed' for i in (1, 5, 6, 8)})
        missed = self.api.unfollowed(self.ctx)
        self.assertEqual(sorted((m['id'], m['kind'], m['status']) for m in missed),
                         [(1, 'LOOP', 'not_followed'), (5, 'LOOP', 'not_followed'), (8, 'FLOW', 'not_followed')])
        text = self.show_generate()
        self.assertIn('2 Loop strokes not followed: too few quads there', text)
        self.assertIn('1 Flow stroke not followed', text)

    def test_the_worst_record_wins(self):
        def entry(stroke_id, status, reason=''):
            return {'id': stroke_id, 'type': 'loop', 'status': status, 'reason': reason}
        source = self.source()
        low = self.make_low(source, 500, uv=False)
        self.with_strokes(assets.blob_strokes('LOOP'), ids={1, 2, 3, 4})
        low.retopro.report_json = json.dumps({'strokes': [
            entry(1, 'ignored', 'other_side'), entry(1, 'followed'),
            entry(2, 'followed'), entry(2, 'not_followed', 'conflict'), entry(2, 'partly'),
            entry(3, 'ignored', 'disabled'), entry(3, 'ignored', 'disabled'), entry(4, None), entry(None, None)]})
        self.assertEqual([(m['id'], m['status'], m['reason']) for m in self.api.unfollowed(self.ctx)],
                         [(2, 'not_followed', 'conflict'), (3, 'ignored', 'disabled'), (4, 'ignored', '')])

    def test_reports_with_null_everywhere(self):
        source = self.source()
        low = self.make_low(source, 500, uv=False)
        for report in ({'strokes': None, 'coverage': None, 'output': None, 'warnings': None},
                       {'output': {'quads': None, 'quad_ratio': None, 'irregular_vertices': None},
                        'coverage': {'ratio': None, 'lost_islands': None, 'lost_patches': None},
                        'warnings': [{'code': 'low_coverage', 'message': 'x'}, {'code': 'new_openings'}]}):
            low.retopro.report_json = json.dumps(report)
            for partial in (False, True):
                low.retopro.is_partial = partial
                self.show_generate()
                self.assertTrue(self.texts.summary(report, partial))
        low.retopro.report_json = 'not json'
        self.assertIsNone(self.api.report(self.ctx))
        self.show_generate()


class LoopWarningTest(GenerateBase):
    def test_small_loops(self):
        source = self.source(5)
        rings = assets.blob_strokes('LOOP')

        def length(points):
            return float(np.linalg.norm(points - np.roll(points, 1, 0), axis=1).sum())
        radii = {s.id: length(s.points) / (2 * math.pi) for s in rings}
        self.with_strokes(rings)
        self.patch(self.guides_api, 'loop_radii', lambda context: radii)
        self.use_fake_engine()
        self.step.enter(self.ctx)
        self.props.target_quads = 2000
        text = self.show_generate()
        self.assertIn('3 loops are too small for 2000 quads. Use about ', text)
        self.assertIn(', or paint density there', text)
        wanted = int(text.split('Use about ')[1].split(',')[0])
        area = addon_module('core.exchange').surface_area(*self.bridge.world_triangles(self.ctx, source))
        exact = 16 * area / min(radii.values()) ** 2
        self.assertTrue(exact <= wanted <= 1.1 * exact, (exact, wanted))
        for quads in (wanted, 8000):
            self.props.target_quads = quads
            self.assertNotIn('too small', self.show_generate())
        self.props.target_quads = 2000
        self.props.engine = 'QUADRIFLOW'
        self.assertNotIn('too small', self.show_generate())
        self.assertIn('QuadriFlow ignores your guide strokes', self.show_generate())
        self.props.engine = 'NATIVE'
        self.pick_source(assets.to_object('Other', *assets.sphere(3)))
        self.assertNotIn('too small', self.show_generate(), 'the numbers belong to the first source')

    def test_wording(self):
        warn = self.texts.small_loops
        self.assertEqual(warn(4.0, [], 100), '')
        self.assertEqual(warn(4.0, [.126, .5, .15], 2000),
                         '2 loops are too small for 2000 quads. Use about 4100, or paint density there')
        self.assertEqual(warn(4.0, [.126], 2000),
                         '1 loop is too small for 2000 quads. Use about 4100, or paint density there')
        self.assertEqual(warn(4.0, [.001], 2000), '1 loop is too small for 2000 quads. Paint density there')

    def test_mirror_hints(self):
        self.source()
        self.with_strokes(assets.blob_strokes('LOOP'))
        self.patch(self.guides_api, 'off_centre_loops', lambda context: 1)
        self.settings.guides.mirror_x = True
        text = self.show_generate()
        self.assertIn('A loop crosses the mirror plane off-centre', text)
        self.assertIn('Turn on Symmetry X for that', text)
        self.props.symmetry_x = True
        self.assertNotIn('Turn on Symmetry X for that', self.show_generate())


class ScreenTest(GenerateBase):
    def test_first_visit(self):
        self.use_fake_engine()
        self.source()
        text = self.show_generate()
        for label in ('Quads', 'Adaptive Density', 'Sharp Edges', 'Symmetry X', 'Guide Strength', 'Keep Openings'):
            self.assertIn(label, text)
        self.assertNotIn('Engine', text)
        self.assertIn('Generate a retopology first', text)
        self.props.show_advanced = True
        text = self.show_generate()
        self.assertIn('Engine', text)
        self.assertIn('Stretch', text)

    def test_enter(self):
        self.use_fake_engine()
        source = self.source()
        low = self.make_low(source, 500, uv=False)
        self.scene.style_low(low, 'PLAIN')
        source.hide_set(True)
        self.patch(self.client, '_status', ('UNKNOWN', ''))
        self.step.enter(self.ctx)
        self.assertEqual(self.client.engine_status()[0], 'OK', 'the engine is asked on the first visit')
        self.assertEqual((source.hide_get(), low.hide_get(), low.display_type), (False, False, 'WIRE'))
        low.hide_set(True)
        self.step.enter(self.ctx)
        self.assertFalse(low.hide_get())

    def test_draw_reads_no_files_and_no_meshes(self):
        source = self.source()
        self.with_strokes(assets.blob_strokes('LOOP', radius_in_edges=5))
        self.patch(self.guides_api, 'loop_radii', lambda context: {1: .15})
        self.use_fake_engine('unfollowed')
        bpy.ops.retopro.generate()
        self.step.enter(self.ctx)
        self.assertIsNotNone(source)

        def forbidden(name):
            def call(*_args, **_kwargs):
                raise AssertionError(f'{name} was called while drawing')
            return call
        targets = [(builtins, 'open'), (os, 'stat'), (os, 'access'), (os, 'listdir'), (os.path, 'exists'),
                   (os.path, 'isfile'), (subprocess, 'Popen'), (subprocess, 'run'), (self.client, 'probe_engine'),
                   (self.client, 'engine_command'), (self.bridge, 'fingerprint'), (self.bridge, 'world_triangles'),
                   (self.guides_api, 'extract'), (self.guides_api, 'loop_radii'), (self.guides_api, 'fingerprint')]
        for code in ('OK', 'UNKNOWN', 'MISSING', 'BLOCKED', 'MISMATCH'):
            for engine in ('NATIVE', 'QUADRIFLOW'):
                self.props.engine = engine
                with contextlib.ExitStack() as stack:
                    stack.enter_context(mock.patch.object(self.client, '_status', (code, '')))
                    for module, name in targets:
                        stack.enter_context(mock.patch.object(module, name, forbidden(name)))
                    text = self.show_generate()
                self.assertEqual('too small' in text, engine == 'NATIVE')

    def test_draw_is_fast(self):
        self.use_fake_engine('unfollowed')
        self.source(5)
        self.with_strokes(assets.blob_strokes('LOOP', radius_in_edges=5))
        self.props.target_quads = 20000
        bpy.ops.retopro.generate()

        class Layout:                                   # costs nothing, unlike the checking one
            def __getattr__(self, name):
                return lambda *args, **kwargs: self
        with self.viewport():
            self.step.draw(Layout(), self.ctx)
            began = time.perf_counter()
            for _ in range(50):
                self.step.draw(Layout(), self.ctx)
                self.step.blocker(self.ctx)
            self.assertLess((time.perf_counter() - began) / 50, .002)


class QuadriFlowTest(GenerateBase):
    """The real QuadriFlow in a child Blender. Its results are not repeatable, so only ranges are checked."""

    def setUp(self) -> None:
        super().setUp()
        self.props.engine, self.props.target_quads = 'QUADRIFLOW', 1500

    def check_closed(self, low) -> None:
        self.assertEqual(set(edge_uses(low.data).tolist()), {2}, 'the result must be watertight')
        self.assertTrue(500 < len(low.data.polygons) < 2500, len(low.data.polygons))

    def test_plain_with_guides_drawn(self):
        source = self.source(5)
        self.with_strokes(assets.blob_strokes('LOOP'))
        with self.assert_source_untouched(source), self.kept_job() as files:
            self.assertEqual(bpy.ops.retopro.generate(), {'FINISHED'})
        low = self.low()
        self.check_closed(low)
        self.assertLess(np.abs(world_co(low) - files['mesh'][0]).max(), 1e-5)
        self.assertGreater(signed_volume(world_co(low), low.data), 0)
        self.assertFalse(low.retopro.is_partial)
        report = self.api.report(self.ctx)
        self.assertEqual((report['tool'], report['strokes'], report['addon']['members']), ('quadriflow-worker', [], {}))
        self.assertGreater(report['coverage']['ratio'], .97)
        self.assertEqual(report['output']['faces'], len(low.data.polygons))
        self.assertEqual(report['output']['quad_ratio'], 1)
        self.assertIn('QuadriFlow ignores guide strokes', self.show_generate())
        self.patch(self.guides_api, 'fingerprint', lambda context, kinds: 'changed')
        self.assertEqual(self.step.stale(self.ctx), '', 'the guides had no part in this result')

    def test_job_file(self):
        self.source(4)
        job = {}
        for keep, angle, preserve_sharp in ((True, 80, False), (False, 60, True)):
            self.props.keep_openings, self.props.sharp_angle = keep, math.radians(angle)
            with self.kept_job() as files:
                bpy.ops.retopro.generate()
                name = self.job_dirs()[0]
                with open(os.path.join(bpy.app.tempdir, name, 'job.json'), encoding='utf-8') as fh:
                    job = json.load(fh)
            self.assertIn('job.json', files)
            self.assertEqual({k: job[k] for k in ('schema', 'kind', 'target_quads', 'seed', 'preserve_sharp',
                                                  'preserve_boundary', 'symmetry_plane', 'had_guides')},
                             {'schema': 1, 'kind': 'quadriflow', 'target_quads': 1500, 'seed': 0,
                              'preserve_sharp': preserve_sharp, 'preserve_boundary': keep, 'symmetry_plane': None,
                              'had_guides': False})

    def test_tiny_edges(self):
        co, tris = assets.blob(5)
        a, b = tris[100][:2]
        co = co.copy()
        co[b] = co[a] + (co[b] - co[a]) * np.float32(5e-4)
        self.pick_source(assets.to_object('Tiny', co, tris))
        self.assertLess(np.linalg.norm(co[a] - co[b]), 1e-4)
        self.assertEqual(bpy.ops.retopro.generate(), {'FINISHED'})
        self.check_closed(self.low())
        small = self.settings.source.object
        small.scale = (.001,) * 3                       # a model in millimetres
        self.assertEqual(bpy.ops.retopro.generate(), {'FINISHED'})
        self.check_closed(self.low())

    def test_symmetry_on_a_rotated_source(self):
        source = self.source(5)
        source.matrix_world = PlacementTest.TRANSFORMS['rotated']
        self.props.symmetry_x = True
        bpy.ops.retopro.generate()
        low = self.low()
        self.check_closed(low)
        self.assertTrue(self.api.report(self.ctx)['symmetry']['applied'])
        co = np.array([v.co for v in low.data.vertices])            # local X = 0 is the plane
        mirrored = co * (-1, 1, 1)
        worst = max(np.linalg.norm(co - p, axis=1).min() for p in mirrored)
        self.assertLess(worst, 2e-5)
        points, tris = self.bridge.world_triangles(self.ctx, source)
        tree = BVHTree.FromPolygons(points.tolist(), tris.tolist(), all_triangles=True)
        self.assertLess(max(tree.find_nearest(p)[3] for p in world_co(low).tolist()),
                        .02 * self.scene.world_diagonal(source), 'the result must lie on the source')
        self.assertGreater(signed_volume(world_co(low), low.data), 0)
        self.assertGreater((np.abs(co[:, 0]) < 1e-5).sum(), 10, 'an edge loop runs along the plane')

    def test_the_positive_side_is_kept(self):
        co, tris = assets.blob(5)
        co = co.copy()
        co[co[:, 0] > 0, 0] *= 1.05
        self.pick_source(assets.to_object('Wide', co, tris))
        self.props.symmetry_x = True
        bpy.ops.retopro.generate()
        self.assertTrue(self.api.report(self.ctx)['symmetry']['applied'])
        self.assertAlmostEqual(world_co(self.low())[:, 0].min(), -co[:, 0].max(), delta=.01)

    def test_very_uneven_source_falls_back(self):
        co, tris = assets.blob(5)
        co = co.copy()
        co[co[:, 0] > 0, 0] *= 1.5
        self.pick_source(assets.to_object('Uneven', co, tris))
        self.props.symmetry_x = True
        bpy.ops.retopro.generate()
        report = self.api.report(self.ctx)
        self.assertFalse(report['symmetry']['applied'])
        self.assertIn('The result is not symmetric', self.show_generate())
        self.check_closed(self.low())

    def test_openings(self):
        self.pick_source(assets.to_object('Bowl', *assets.bowl()))
        co = assets.bowl()[0]
        middle = co[(np.abs(co[:, 0]) < .02) & (co[:, 2] < .5)]         # beside the plane, below the rim
        for symmetric, quads in ((False, 1500), (True, 600), (True, 1500)):
            self.props.symmetry_x, self.props.target_quads = symmetric, quads
            bpy.ops.retopro.generate()
            report, low = self.api.report(self.ctx), self.low()
            with self.subTest(symmetric=symmetric, quads=quads):
                self.assertEqual(report['output']['boundary_loops'], 1)
                self.assertGreater(report['coverage']['ratio'], .97)
                # The halves can leave a slit five quads deep, which opens into the rim: still one opening.
                tree = BVHTree.FromPolygons(world_co(low).tolist(), [list(p.vertices) for p in low.data.polygons])
                gap = max(tree.find_nearest(p)[3] for p in middle.tolist())
                self.assertLess(gap, 2 * report['output']['median_edge'])
                if quads == 600:
                    self.assertEqual(report['symmetry']['applied'], symmetric)
                failed = 'symmetry_failed' in {w['code'] for w in report['warnings']}
                self.assertEqual(failed, symmetric and not report['symmetry']['applied'])

    def test_bad_meshes(self):
        self.source(3)
        self.props.engine = 'NATIVE'
        self.use_fake_engine()
        bpy.ops.retopro.generate()                      # an earlier result, which has to survive
        low, digest = self.low(), self.bridge.mesh_hash(self.low())
        self.props.engine = 'QUADRIFLOW'
        source = self.settings.source.object
        good = source.data
        co, tris = assets.blob(3)
        flipped = tris.copy()
        flipped[:40] = flipped[:40, ::-1]
        doubled = np.concatenate([tris, [[tris[0][0], tris[0][1], 200]]])
        flat = co.copy()
        flat[tris[0][1]] = flat[tris[0][0]]
        for name, args, words in (('flipped', (co, flipped), 'turned around'),
                                  ('nonmanifold', (co, doubled), 'more than two faces'),
                                  ('zero edge', (flat, tris), 'without length')):
            with self.subTest(name):
                other = assets.to_object(name, *args)
                source.data = other.data
                self.assertIn(words, self.generate_fails())
                self.assertEqual(self.bridge.mesh_hash(low), digest)
        source.data = good

    def test_cancel(self):
        self.pick_source(assets.to_object('Dense', *assets.sculpt(300000)))
        self.props.target_quads = 50000
        began = [0.0]

        def solving(op):
            return op._job.message.startswith('Solving')

        def note(_op):
            began[0] = time.monotonic()
        self.assertEqual(self.run_modal('retopro.generate', [solving, note, 'ESC']), {'CANCELLED'})
        self.assertLess(time.monotonic() - began[0], 2)
        self.assertIsNone(self.low())

    def test_bad_job_file(self):
        self.source(3)
        path = self.tmp('job.json')
        for job in ({'schema': 2, 'kind': 'quadriflow', 'report': 'x'},
                    {'schema': 1, 'kind': 'quadriflow', 'report': self.tmp('report.json'), 'input': 'a', 'output': 'b',
                     'target_quads': 0}):
            with open(path, 'w', encoding='utf-8') as fh:
                json.dump(job, fh)
            done = subprocess.run(self.client.worker_argv('quadriflow_worker.py', path), capture_output=True,
                                  env=self.client.child_env(self.tmp()))
            self.assertEqual(done.returncode, 2)


class QuadriFlowWorkerTest(GenerateBase):
    """Parts of the worker that a good source never reaches. They run here, without a child Blender."""

    def setUp(self) -> None:
        super().setUp()
        known, folder = set(sys.modules), os.path.join(assets.addon_dir(), 'workers')
        sys.path.insert(0, folder)
        try:
            self.worker = importlib.import_module('quadriflow_worker')
        finally:
            sys.path.remove(folder)

        def forget() -> None:
            for name in set(sys.modules) - known:
                if name.partition('.')[0] in ('retopro', 'quadriflow_worker', '_bootstrap'):
                    del sys.modules[name]
        self.addCleanup(forget)

    @staticmethod
    def grid(keep=lambda centre: True) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """A flat sheet from -1 to 1 with quads of 0.1. `keep` decides by the centre of a quad."""
        x, y = np.meshgrid(np.linspace(-1, 1, 21), np.linspace(-1, 1, 21), indexing='ij')
        co = np.stack([x.ravel(), y.ravel(), np.zeros(x.size)], 1)
        i, j = (k.ravel() for k in np.meshgrid(np.arange(20), np.arange(20), indexing='ij'))
        quads = np.stack([i * 21 + j, (i + 1) * 21 + j, (i + 1) * 21 + j + 1, i * 21 + j + 1], 1)
        quads = quads[[bool(keep(c)) for c in co[quads].mean(1)]]
        return co, quads.ravel().astype(np.int32), np.arange(0, quads.size + 1, 4, dtype=np.int32)

    def test_open_seam(self):
        check = self.worker._has_open_seam
        sheet = self.grid()
        ball, tris = assets.sphere(3)
        closed = (ball.astype(np.float64), tris.ravel(), np.arange(0, tris.size + 1, 3))
        self.assertFalse(check(sheet, sheet), 'the border of the source')
        self.assertFalse(check(closed, closed))
        self.assertTrue(check(sheet, closed), 'a closed source must stay closed')
        co, corners, offsets = sheet                    # part the sheet along x = 0, between y = -0.5 and 0.5
        middle = np.flatnonzero((np.abs(co[:, 0]) < 1e-9) & (np.abs(co[:, 1]) < .45))
        twin = np.arange(len(co))
        twin[middle] = len(co) + np.arange(len(middle))
        right = np.repeat(co[corners.reshape(-1, 4)].mean(1)[:, 0] > 0, 4)
        crack = np.concatenate([co, co[middle]]), np.where(right, twin[corners], corners).astype(np.int32), offsets
        self.assertTrue(check(crack, sheet))
        self.assertFalse(check(crack, crack), 'the source has the same crack')
        notch = self.grid(lambda c: abs(c[0]) > .1 or c[1] < .8)
        self.assertFalse(check(notch, sheet), 'a rim that is a little rounded')
        slit = self.grid(lambda c: abs(c[0]) > .1 or c[1] < .5)
        self.assertTrue(check(slit, sheet), 'it opens into the rim, so there is still one opening')
        two = self.grid(lambda c: abs(abs(c[0]) - .5) > .1 or abs(c[1]) > .1)
        one = self.grid(lambda c: abs(c[0] - .5) > .1 or abs(c[1]) > .1)
        self.assertFalse(check(two, one), 'an opening of the kept side is there twice')

    def test_lost_surface_is_reported(self):
        co, tris = assets.blob(4)
        path = self.tmp('in.rpmesh')
        offsets = np.arange(0, tris.size + 1, 3, dtype=np.int32)
        addon_module('core.exchange').write_mesh(path, co, tris, offsets)
        for limit, status, codes in ((-.55, 'ok', {'low_coverage', 'new_openings'}),
                                     (0, 'incomplete', {'low_coverage', 'new_openings'}), (-9, 'ok', set())):
            low = co[:, 2].min() if limit == -9 else (np.quantile(co[:, 2], .06) if limit else 0.0)
            kept = tris[co[tris][:, :, 2].min(1) >= low]

            def solve(local, _corners, _offsets, _job, _symmetric, kept=kept):
                return local, kept.ravel(), np.arange(0, kept.size + 1, 3, dtype=np.int32)
            with self.subTest(status=status, codes=codes), mock.patch.object(self.worker, '_solve', solve):
                out = mock.Mock()
                self.worker.main({'input': path, 'output': self.tmp('out.rpmesh'), 'target_quads': len(kept)}, out)
                fields, given = out.finish.call_args.args
                self.assertEqual((given, {c.args[0] for c in out.warn.call_args_list}), (status, codes))
                share = np.linalg.norm(np.cross(co[kept[:, 1]] - co[kept[:, 0]], co[kept[:, 2]] - co[kept[:, 0]]),
                                       axis=1).sum() / 2 / fields['input']['area']
                self.assertAlmostEqual(fields['coverage']['ratio'], share, delta=.05)


class LiveGuidesTest(GenerateBase):
    """The way of real strokes through the guides package. Needs the finished one: --own generate,...,guides."""

    def test_strokes_drawn_in_two_halves(self):
        source = self.source(5)
        source.matrix_world = PlacementTest.TRANSFORMS['mirrored']
        self.ctx.view_layer.update()
        m = np.array(source.matrix_world)
        rings = [s.points @ m[:3, :3].T + m[:3, 3] for s in assets.blob_strokes('LOOP')]
        half = len(rings[0]) // 2
        ids = [self.guides_api.add_stroke(self.ctx, 'LOOP', part)
               for part in (rings[0][:half + 1], np.concatenate([rings[0][half:], rings[0][:1]]))]
        if not all(ids):
            self.skipTest('the guides package is a stub')
        ids += [self.guides_api.add_stroke(self.ctx, 'LOOP', ring, closed=True) for ring in rings[1:]]
        self.use_fake_engine('unfollowed')
        self.props.target_quads = 2000
        self.step.enter(self.ctx)
        self.assertIn('3 loops are too small for 2000 quads', self.show_generate())
        bpy.ops.retopro.generate()
        self.assertEqual(self.api.report(self.ctx)['addon']['members'],
                         {str(ids[0]): ids[:2], str(ids[2]): [ids[2]], str(ids[3]): [ids[3]]})
        self.assertEqual({m['id'] for m in self.api.unfollowed(self.ctx)}, set(ids))
        self.assertIn('4 Loop strokes not followed: too few quads there', self.show_generate())
        self.assertEqual(self.step.stale(self.ctx), '', 'tinting the strokes is no change')
        self.guides_api.add_stroke(self.ctx, 'FLOW', rings[1][:20])
        self.assertIn('Guides changed since this result', self.step.stale(self.ctx))
        bpy.ops.retopro.generate()
        self.assertEqual(self.step.stale(self.ctx), '')
        self.guides_api.add_stroke(self.ctx, 'SEAM', rings[2][:20])
        self.assertEqual(self.step.stale(self.ctx), '', 'Seam strokes are for the UVs')
