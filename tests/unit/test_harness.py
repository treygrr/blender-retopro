# SPDX-License-Identifier: GPL-3.0-or-later
"""The harness itself, and core/job_operator.py driven through it by a small test operator.

Unlike the other unit tests this file needs the enabled addon; run.py takes care of it."""
import json
import os
import unittest
from unittest import mock

import bpy
import numpy as np

import assets
import harness
from harness import RetoProTest, addon_module, screen_text


def operator_class():
    """A job operator like Generate, on the fake engine; built late because its mixin comes from the addon."""
    mixin = addon_module('core.job_operator').JobOperator
    client, scene = addon_module('core.engine_client'), addon_module('core.scene')
    exchange, job = addon_module('core.exchange'), addon_module('core.job')

    class RETOPRO_OT_test_job(mixin, bpy.types.Operator):
        bl_idname = 'retopro.test_job'
        bl_label = 'Test Job'
        bl_options = {'UNDO'}
        job_kind, job_label = 'generate', 'Testing'
        raises, question, finished = '', '', 0           # set by the tests

        def job_confirm(self, context):
            return type(self).question

        def job_start(self, context, workdir):
            if type(self).raises == 'start':
                raise RuntimeError('start failed')
            source = context.scene.retopro.source.object
            self.uid = source.session_uid
            co, tris = addon_module('core.mesh_bridge').world_triangles(context, source)
            paths = [os.path.join(workdir, n) for n in ('in.rpmesh', 'out.rpmesh', 'report.json')]
            exchange.write_mesh(paths[0], co, tris, np.arange(0, tris.size + 1, 3))
            return job.JobSpec(client.engine_argv(*paths, None, {'target_quads': 200}), paths[2], paths[1],
                               client.child_env(workdir))

        def job_finish(self, context, job_, workdir):
            if type(self).raises == 'finish':
                raise RuntimeError('finish failed')
            if scene.object_by_uid(context, self.uid) is None:
                raise job.JobError('Head was deleted while the job was running')
            type(self).finished += 1
            return 'Finished well'

        def job_failed(self, context, job_):
            if type(self).raises == 'failed':
                raise RuntimeError('failed failed')
            return ''
    return RETOPRO_OT_test_job


class JobOperatorTest(RetoProTest):
    def setUp(self):
        super().setUp()
        os.environ.pop('RETOPRO_KEEP_JOBS', None)        # these tests are about removing them
        self.source = assets.to_object('Head', *assets.sphere(2))
        self.pick_source(self.source)
        self.use_fake_engine()
        self.cls = operator_class()
        bpy.utils.register_class(self.cls)
        self.addCleanup(bpy.utils.unregister_class, self.cls)

    def running(self, op):
        """Event function: wait until the child has started."""
        return self.runtime.active.job.progress > .05

    def test_blocking(self):
        self.assertEqual(bpy.ops.retopro.test_job(), {'FINISHED'})
        self.assertEqual((self.cls.finished, self.runtime.message), (1, ('INFO', 'Finished well')))

    def test_modal(self):
        seen = []

        def look(op):
            active = self.runtime.active
            seen.append((active.kind, active.label, bpy.ops.retopro.test_job.poll(),
                         [d.call for d in self.draw_wizard() if d.call == 'progress']))
        self.assertEqual(self.run_modal('retopro.test_job', ['MOUSEMOVE', 'TIMER', look]), {'FINISHED'})
        self.assertEqual(seen, [('generate', 'Testing', False, ['progress'])])
        self.assertEqual(self.cls.finished, 1)
        self.assertNotIn('execute', self.cls.__dict__, 'run_modal has put everything back')

    def test_cancel(self):
        self.use_fake_engine('slow')
        for how in ('ESC', lambda op: bpy.ops.retopro.cancel_job() and None):
            self.assertEqual(self.run_modal(self.cls, [self.running, how]), {'CANCELLED'})
            self.assertIsNone(self.runtime.active)
        self.assertEqual(self.cls.finished, 0)

    def test_failures_leave_nothing_behind(self):
        for raises, mode, text in (('start', 'ok', 'start failed'), ('finish', 'ok', 'finish failed'),
                                   ('failed', 'error', 'failed failed'), ('', 'error', 'No solve produced a face'),
                                   ('', 'crash', 'crashed'), ('', 'no_done', ''), ('', 'no_start', '')):
            with self.subTest(raises=raises, mode=mode):
                self.use_fake_engine(mode)
                self.cls.raises = raises
                self.assertEqual(self.run_modal(self.cls), {'CANCELLED'})
                self.assertIn(text, self.reports)
                with self.assertRaisesRegex(RuntimeError, text):
                    bpy.ops.retopro.test_job()
                self.assertEqual(self.runtime.message[0], 'ERROR')
                self.assertIsNone(self.runtime.active)
                self.assertEqual(self.job_dirs(), [])
        self.cls.raises = ''
        self.use_fake_engine()
        self.assertEqual(self.run_modal(self.cls), {'FINISHED'})

    def test_source_deleted_during_the_job(self):
        self.assertEqual(self.run_modal(self.cls, [lambda op: self.delete_like_user(self.source)]), {'CANCELLED'})
        self.assertIn('was deleted', self.reports)
        self.assertIn('The source was deleted. Pick a high-res mesh', screen_text(self.draw_wizard()))

    def finished_waiting(self, op):
        job = self.runtime.active.job
        return job.state == 'DONE' and job.message.startswith(('Leave', 'Go back'))

    def test_waits_for_the_user(self):
        other = assets.to_object('Other', *assets.cube(2))
        first = bpy.context.scene

        def edit(op):
            bpy.context.view_layer.objects.active = other
            bpy.ops.object.mode_set(mode='EDIT')

        def switch(op):
            bpy.context.window.scene = bpy.data.scenes.new('Second')

        def back(op):
            self.assertEqual(self.cls.finished, 0)
            if bpy.context.mode != 'OBJECT':
                bpy.ops.object.mode_set(mode='OBJECT')
            bpy.context.window.scene = first
        for leave in (edit, switch):
            self.cls.finished = 0
            self.assertEqual(self.run_modal(self.cls, [leave, self.finished_waiting, 'TIMER', back]), {'FINISHED'})
            self.assertEqual(self.cls.finished, 1)
        self.cls.finished = 0
        for leave in (edit, switch):
            self.assertEqual(self.run_modal(self.cls, [leave, self.finished_waiting, 'ESC']), {'CANCELLED'})
            self.assertEqual((self.cls.finished, self.runtime.active, self.job_dirs()), (0, None, []))
            if bpy.context.mode != 'OBJECT':
                bpy.ops.object.mode_set(mode='OBJECT')
            bpy.context.window.scene = first

    def test_asks_first(self):
        self.cls.question = 'This replaces the retopo'
        module, calls = addon_module('core.job_operator'), []
        cls = module.RETOPRO_OT_confirm_job
        original = cls.execute                           # background Blender turns INVOKE_DEFAULT into execute()
        cls.execute = lambda op, context: calls.append((op.operator, op.message)) or {'CANCELLED'}
        try:
            self.assertEqual(self.run_modal(self.cls), {'CANCELLED'})
        finally:
            cls.execute = original
        self.assertEqual(calls, [('retopro.test_job', 'This replaces the retopo')])
        self.assertEqual(self.cls.finished, 0)
        # The user agrees: exactly these arguments start the job, and it does not ask again.
        self.assertEqual(bpy.ops.retopro.confirm_job(operator=calls[0][0], message=calls[0][1]), {'FINISHED'})
        self.assertEqual(self.cls.finished, 1)
        self.assertEqual(bpy.ops.retopro.confirm_job(operator='wm.save_mainfile', message=''), {'CANCELLED'})
        self.cls.finished = 0
        self.assertEqual(self.run_modal(self.cls, confirmed=True), {'FINISHED'})
        self.assertEqual(bpy.ops.retopro.test_job(), {'FINISHED'}, 'execute never asks')

    def test_run_modal_reports_mistakes(self):
        with self.assertRaisesRegex(AssertionError, 'still running'):
            self.use_fake_engine('slow')
            self.run_modal(self.cls, timeout=.3)
        with self.assertRaisesRegex(ZeroDivisionError, 'division'):
            self.run_modal(self.cls, [lambda op: 1 / 0])
        self.settings.wizard.step = 'DONE'
        with self.assertRaisesRegex(RuntimeError, 'poll'):
            self.run_modal('retopro.step_next')

    def test_timer_events_need_a_timer(self):
        """TST-1: run_modal used to send timer events to any operator. A job operator that had lost its timer, and
        with it everything that keeps it alive in a real window, passed every modal test."""
        job_operator = addon_module('core.job_operator')
        seen = []

        class RETOPRO_OT_test_no_timer(bpy.types.Operator):
            bl_idname = 'retopro.test_no_timer'
            bl_label = 'No Timer'

            def invoke(self, context, event):
                context.window_manager.modal_handler_add(self)
                return {'RUNNING_MODAL'}

            def modal(self, context, event):
                seen.append(event.type)
                return {'FINISHED'} if event.type == 'TIMER' else {'PASS_THROUGH'}

            def execute(self, context):
                return {'FINISHED'}
        bpy.utils.register_class(RETOPRO_OT_test_no_timer)
        self.addCleanup(bpy.utils.unregister_class, RETOPRO_OT_test_no_timer)
        for events in ([], ['TIMER'], [lambda op: False]):
            with self.assertRaisesRegex(AssertionError, 'has no timer'):
                self.run_modal('retopro.test_no_timer', events)
        self.assertEqual(seen, [], 'no timer event reached an operator without a timer')
        # The mutant of the review: the job operator without the line that adds its timer.
        self.use_fake_engine('slow')
        real = job_operator.JobOperator.invoke

        def without_timer(op, context, event):
            proxy = harness._Proxy(context, window_manager=harness._Proxy(
                context.window_manager, event_timer_add=lambda *args, **kwargs: None))
            return real(op, proxy, event)
        with mock.patch.object(job_operator.JobOperator, 'invoke', without_timer):
            with self.assertRaisesRegex(AssertionError, 'has no timer'):
                self.run_modal(self.cls)
        self.assertIsNone(self.runtime.active)
        # And the real one has a timer that ticks often enough to show progress, in the window of the context.
        self.assertTrue(0 < job_operator.TICK <= 1)
        self.use_fake_engine()
        self.assertEqual(self.run_modal(self.cls), {'FINISHED'})

    def test_progress_is_redrawn(self):
        """TST-1: while the job runs, every change of its progress asks the viewports to redraw. Without that the
        progress bar stands still although the job goes on."""
        self.use_fake_engine('slow')
        runtime, shown = self.runtime, []

        def redraw():
            if runtime.active is not None:
                shown.append(runtime.active.job.progress)
        with mock.patch.object(runtime, 'tag_redraw', redraw):
            self.assertEqual(self.run_modal(self.cls), {'FINISHED'})
        self.assertGreater(len(set(shown)), 2, f'the progress was drawn as it changed: {shown}')
        self.assertEqual(shown, sorted(shown))

    def test_loading_a_file_stops_the_job(self):
        self.use_fake_engine('slow')
        path = self.tmp('scene.blend')
        bpy.ops.wm.save_as_mainfile(filepath=path)
        for _ in range(2):                               # handlers that are not persistent work only once
            workdir = os.path.join(bpy.app.tempdir, 'retopro_test_x')
            os.makedirs(workdir)
            job = addon_module('core.job').Job(addon_module('core.job').JobSpec(
                [harness.python_executable(), '-c', 'import time; time.sleep(60)'], 'x', None))
            self.runtime.active = self.runtime.ActiveJob(job, 'generate', 'Test', workdir)
            self.runtime.set_message('INFO', 'old')
            bpy.ops.wm.open_mainfile(filepath=path)
            self.assertEqual((self.runtime.active, self.runtime.message, job.state), (None, ('', ''), 'CANCELLED'))
            self.assertFalse(os.path.exists(workdir))


class EngineStatus(RetoProTest):
    def test_status_codes(self):
        client = addon_module('core.engine_client')
        for mode, code in (('ok', 'OK'), ('no_start', 'BLOCKED'), ('old_protocol', 'MISMATCH'), ('error', 'OK')):
            self.use_fake_engine(mode)
            self.assertEqual(client.engine_status()[0], code)
            self.assertEqual(client.engine_available(), code == 'OK')
        plain = self.tmp('plain')
        with open(plain, 'w') as fh:
            fh.write('text')
        for path, code in ((self.tmp('nothing'), 'MISSING'), (plain, 'BLOCKED')):
            os.environ['RETOPRO_ENGINE_CMD'] = json.dumps([path])
            self.assertEqual(client.probe_engine(force=True)[0], code)

    def test_fake_engines_stand_in_for_both(self):
        """There are two engines, one per guides core. use_fake_engine replaces both, each naming its core, and a
        failure mode is the mode of both."""
        client = addon_module('core.engine_client')
        self.use_fake_engine()
        for core in ('organic', 'hard'):
            self.assertEqual(client.engine_status(core)[0], 'OK')
            self.assertEqual(client.engine_info(core)['core'], core)
            self.assertIn(core, client.engine_command(core))
        self.assertNotEqual(client.engine_command('organic'), client.engine_command('hard'))
        self.use_fake_engine('no_start')
        self.assertEqual([client.engine_status(core)[0] for core in ('organic', 'hard')], ['BLOCKED', 'BLOCKED'])

    def test_engine_binary(self):
        """engine_binary() is RETOPRO_TEST_ENGINE or the installed organic engine, as before there were two.
        engine_binary(core) never gives the engine of another core: RETOPRO_TEST_ENGINE stands for the core that
        RETOPRO_TEST_CORE names (tests/run.py sets both for the engine suite), and for the organic one without it."""
        named = self.tmp('some engine')
        with open(named, 'w') as fh:
            fh.write('x')
        installed = {}
        with mock.patch.dict(os.environ):
            os.environ.pop('RETOPRO_TEST_ENGINE', None)
            os.environ.pop('RETOPRO_TEST_CORE', None)
            for core, file in (('organic', 'retopro-engine'), ('hard', 'retopro-engine-hard')):
                installed[core] = harness.engine_binary(core)
                if installed[core] is not None:
                    self.assertEqual(os.path.splitext(os.path.basename(installed[core]))[0], file)
            self.assertEqual(harness.engine_binary(), installed['organic'])
            os.environ['RETOPRO_TEST_ENGINE'] = named
            self.assertEqual(harness.engine_binary(), named)
            self.assertEqual((harness.engine_binary('organic'), harness.engine_binary('hard')),
                             (named, installed['hard']))
            os.environ['RETOPRO_TEST_CORE'] = 'hard'
            self.assertEqual(harness.engine_binary(), named)
            self.assertEqual((harness.engine_binary('organic'), harness.engine_binary('hard')),
                             (installed['organic'], named))
            os.environ['RETOPRO_TEST_ENGINE'] = self.tmp('nothing')
            self.assertIsNone(harness.engine_binary())
            self.assertIsNone(harness.engine_binary('hard'))

    def test_real_engine(self):
        self.use_real_engine()
        self.assertEqual(addon_module('core.engine_client').engine_info()['tool'], 'retopro-engine')

    def test_real_hard_engine(self):
        self.use_real_engine('hard')
        client = addon_module('core.engine_client')
        self.assertEqual(client.engine_status('hard')[0], 'OK')
        self.assertEqual(client.engine_info('hard').get('core', 'hard'), 'hard')


class Layout(RetoProTest):
    def rejected(self, pattern, function):
        with self.assertRaisesRegex(AssertionError, pattern):
            function(harness.FakeLayout([]))

    def test_rejects_what_blender_rejects(self):
        source = self.settings.source
        self.rejected('no function', lambda x: x.lable(text='a'))
        self.rejected('no argument', lambda x: x.label(txt='a'))
        self.rejected('without a name', lambda x: x.label('a'))
        self.rejected('does not accept', lambda x: x.label(text=5))
        self.rejected('does not accept', lambda x: x.label(text='a', icon='NO_SUCH_ICON'))
        self.rejected('no operator', lambda x: x.operator('retopro.nothing'))
        self.rejected('no property', lambda x: setattr(x.operator('retopro.step_goto'), 'stop', 'UV'))
        self.rejected('does not accept', lambda x: setattr(x.operator('retopro.step_goto'), 'step', 'NOWHERE'))
        self.rejected('has no', lambda x: x.prop(source, 'nothing'))
        self.rejected('does not accept', lambda x: x.prop(None, 'preset'))
        self.rejected('does not accept', lambda x: x.prop_enum(source, 'preset', 'SOFT'))
        self.rejected('missing', lambda x: x.prop(source))
        self.rejected('no writable', lambda x: setattr(x, 'enable', False))
        self.rejected('does not accept', lambda x: setattr(x, 'enabled', 'no'))
        self.rejected('outside', lambda x: x.progress(factor=1.5))
        self.rejected('no menu', lambda x: x.menu('RETOPRO_MT_nothing'))
        self.rejected('full width', lambda x: x.box().panel('retopro_x'))
        self.rejected('full width', lambda x: x.column().panel_prop(self.settings.generate, 'show_advanced'))
        harness.FakeLayout([]).panel('retopro_x')[1].panel('retopro_y')

    def test_records(self):
        log = []
        layout = harness.FakeLayout(log)
        row = layout.box().row(align=True)
        row.label(text='Hello', icon='INFO')
        row.enabled = False                              # after the call: Blender disables the whole row
        layout.operator('retopro.step_goto', text='Go').step = 'UV'
        header, body = layout.panel('retopro_x', default_closed=True)
        body.alert = True
        body.prop(self.settings.source, 'preset')
        drawn = {d.call: d for d in harness.collect(log)}
        self.assertEqual(drawn['label'][:4], ('label', 'Hello', False, 'Hello'))
        self.assertEqual((drawn['operator'].what, drawn['operator'].enabled, drawn['operator'].props),
                         ('retopro.step_goto', True, {'step': 'UV'}))
        self.assertTrue(drawn['prop'].alert and not drawn['operator'].alert)

    def test_a_panel_that_writes_is_caught(self):
        cls = bpy.types.RETOPRO_PT_wizard
        original = cls.draw

        def draw(panel, context):
            original(panel, context)
            context.scene.retopro.wizard.furthest = 3
        cls.draw = draw
        try:
            with self.assertRaisesRegex(AssertionError, 'furthest'):
                self.draw_wizard()
        finally:
            cls.draw = original


class Guards(RetoProTest):
    def test_source_changes_are_noticed(self):
        obj = assets.to_object('Head', *assets.sphere(2), color=np.zeros((162, 3)))
        obj.modifiers.new('Bevel', 'BEVEL')
        obj.data.materials.append(bpy.data.materials.new('Skin'))

        def move(): obj.location.x = 1; bpy.context.view_layer.update()
        def edit(): obj.data.vertices[0].co.x += 1e-4
        def paint(): obj.data.color_attributes['Col'].data[3].color = (1, 0, 0, 1)
        def modify(): obj.modifiers['Bevel'].width = .5
        def material(): obj.material_slots[0].material = None
        for change in (move, edit, paint, modify, material):
            with self.subTest(change.__name__), self.assertRaisesRegex(AssertionError, 'was changed'):
                with self.assert_source_untouched(obj):
                    change()
        with self.assert_source_untouched(obj):
            path = self.tmp('file.blend')
            bpy.ops.wm.save_as_mainfile(filepath=path)
            bpy.ops.wm.open_mainfile(filepath=path)

    def test_source_changes_outside_the_base_mesh_are_noticed(self):
        """TS2-4: the guard reads the object itself. Each of these went unnoticed while it asked only the addon's
        hash of the base mesh, the transform, the modifiers and the list of nodes."""
        obj = assets.to_object('Head', *assets.sphere(2))
        obj.data.uv_layers.new(name='A')
        obj.data.uv_layers.new(name='B')
        material = bpy.data.materials.new('Skin')
        material.use_nodes = True
        tree = material.node_tree
        ramp, texture = tree.nodes.new('ShaderNodeValToRGB'), tree.nodes.new('ShaderNodeTexImage')
        texture.image = image = bpy.data.images.new('skin', 4, 4)
        obj.data.materials.append(material)
        other = bpy.data.collections.new('Other')
        self.ctx.scene.collection.children.link(other)
        self.ctx.view_layer.update()

        def pixels(): image.pixels.foreach_set(np.full(64, .25, np.float32))
        def colour_ramp(): ramp.color_ramp.elements[0].position = .3
        def node_image(): texture.image = None
        def active_uv(): obj.data.uv_layers.active = obj.data.uv_layers['B']
        def render_uv(): obj.data.uv_layers['B'].active_render = True
        def constraint(): obj.constraints.new('COPY_LOCATION')
        def custom_property(): obj['note'] = 'mine'
        def hide_render(): obj.hide_render = True
        def hide_viewport(): obj.hide_viewport = True
        def display(): obj.display_type = 'WIRE'
        def collection(): other.objects.link(obj)
        for change in (pixels, colour_ramp, node_image, active_uv, render_uv, constraint, custom_property,
                       hide_render, hide_viewport, display, collection):
            with self.subTest(change.__name__), self.assertRaisesRegex(AssertionError, 'was changed'):
                with self.assert_source_untouched(obj):
                    change()
        with self.assert_source_untouched(obj):                # reading twice finds nothing, and the eye icon is
            self.ctx.view_layer.update()                       # the wizard's to use (UV and Done hide the source)
            obj.hide_set(True)

    def test_lost_sculpt_detail_is_noticed(self):
        """TS2-4: a Multires sculpt shown at level 0. Its detail on the highest level is part of the source."""
        obj = assets.to_object('Sculpted', *assets.sphere(2))
        self.ctx.view_layer.objects.active = obj
        modifier = obj.modifiers.new('Multires', 'MULTIRES')
        for _ in range(2):
            bpy.ops.object.multires_subdivide(modifier='Multires', mode='SIMPLE')
        modifier.levels = 0
        self.ctx.view_layer.update()

        def reshape():
            shape = obj.copy()
            shape.data = obj.data.copy()
            self.ctx.scene.collection.objects.link(shape)
            shape.modifiers.clear()
            fine = shape.modifiers.new('Fine', 'SUBSURF')
            fine.subdivision_type, fine.levels = 'SIMPLE', 2
            with self.ctx.temp_override(object=shape, active_object=shape):
                bpy.ops.object.modifier_apply(modifier='Fine')
            co = np.empty(3 * len(shape.data.vertices), np.float32)
            shape.data.vertices.foreach_get('co', co)
            shape.data.vertices.foreach_set('co', co * 1.3)
            shape.data.update()
            for selected in self.ctx.selected_objects:
                selected.select_set(False)
            shape.select_set(True)
            obj.select_set(True)
            self.ctx.view_layer.objects.active = obj
            modifier.levels = modifier.total_levels             # Blender reshapes the level that is shown
            self.assertEqual(bpy.ops.object.multires_reshape(modifier='Multires'), {'FINISHED'})
            modifier.levels = 0
            data = shape.data
            bpy.data.objects.remove(shape)
            bpy.data.meshes.remove(data)
            obj.select_set(False)
        with self.assert_source_untouched(obj):
            self.assertEqual(modifier.levels, 0, 'reading the full shape leaves the shown level alone')
        with self.assertRaisesRegex(AssertionError, 'full shape'):
            with self.assert_source_untouched(obj):
                reshape()

    def test_preference_changes_are_noticed(self):
        preferences = bpy.context.preferences
        with self.assert_preferences_untouched():
            self.make_low(assets.to_object('Head', *assets.sphere(2)), 100)
        old = preferences.inputs.drag_threshold

        def change(): preferences.inputs.drag_threshold = old + 1
        def mark(): preferences.is_dirty = True
        def write():
            with open(os.path.join(bpy.utils.user_resource('CONFIG', create=True), 'userpref.blend'), 'w') as fh:
                fh.write('x')
        try:
            for action, text in ((change, 'drag_threshold'), (mark, 'marked'), (write, 'written')):
                with self.subTest(action.__name__), self.assertRaisesRegex(AssertionError, text):
                    with self.assert_preferences_untouched():
                        action()
                preferences.inputs.drag_threshold = old
        finally:
            preferences.is_dirty = False
            os.remove(os.path.join(bpy.utils.user_resource('CONFIG'), 'userpref.blend'))

    def test_leftovers_fail_the_test(self):
        class Inner(RetoProTest):
            def runTest(self):
                os.environ.pop('RETOPRO_KEEP_JOBS', None)
                os.mkdir(os.path.join(bpy.app.tempdir, 'retopro_generate_x'))
        result = unittest.TestResult()
        Inner().run(result)
        self.assertEqual(len(result.failures), 1)
        self.assertIn('job directories', result.failures[0][1])
        self.assertFalse(os.path.exists(os.path.join(bpy.app.tempdir, 'retopro_generate_x')))


class Content(RetoProTest):
    def test_clean_scene(self):
        self.assertEqual(len(bpy.data.objects), 0)
        self.assertIsNone(self.settings.source.object)

    def test_viewport(self):
        import gpu
        with self.viewport() as view:
            self.assertEqual(bpy.context.area.type, 'VIEW_3D')
            self.assertEqual(bpy.context.region.type, 'WINDOW')
            self.assertGreater(view.region.width, 100)
            self.assertTrue(gpu.platform.renderer_get())

    def test_delete_like_user(self):
        a, b = (assets.to_object(n, *assets.cube(1)) for n in 'AB')
        b.select_set(True)
        bpy.context.view_layer.objects.active = b
        self.pick_source(a)
        a.hide_set(True)
        self.delete_like_user(a)
        self.assertEqual(list(bpy.context.scene.objects), [b])
        self.assertEqual(self.settings.source.object, a, 'a pointer keeps it')
        self.assertTrue(b.select_get() and bpy.context.view_layer.objects.active == b)
        self.assertFalse(addon_module('core.scene').alive(self.ctx, a))

    def test_make_low(self):
        from mathutils import Matrix
        bridge, scene = addon_module('core.mesh_bridge'), addon_module('core.scene')
        for quads in (500, 2000):
            source = assets.to_object(f'Head{quads}', *assets.blob(4))
            source.matrix_world = Matrix.LocRotScale((3, -2, 1), Matrix.Rotation(.7, 3, 'Y'), (-2, .5, 1))
            low = self.make_low(source, quads)
            self.assertEqual((low.retopro.role, low.retopro.source, low.name),
                             ('LOW', source, source.name + '_retopo'))
            self.assertEqual(scene.find_low(self.ctx, source), low)
            np.testing.assert_allclose(low.scale, 1, atol=1e-6)
            self.assertEqual({len(p.vertices) for p in low.data.polygons}, {4})
            self.assertLess(abs(len(low.data.polygons) / quads - 1), .15)
            self.assertEqual([(u.name, u.active_render) for u in low.data.uv_layers], [('RetoProUV', True)])
            uv = np.empty(2 * len(low.data.loops), np.float32)
            low.data.uv_layers[0].uv.foreach_get('vector', uv)
            self.assertTrue(uv.min() >= 0 and uv.max() <= 1 and np.ptp(uv) > .5)
            (co, tris), (big, _) = bridge.world_triangles(self.ctx, low), bridge.world_triangles(self.ctx, source)
            distance = np.sqrt(((co[:, None] - big[None]) ** 2).sum(2)).min(1)
            self.assertLess(distance.max(), .1)
            p = co.astype(np.float64)[tris] - co.mean(0)
            self.assertGreater(np.einsum('ij,ij->', p[:, 0], np.cross(p[:, 1], p[:, 2])), 0, 'outward, also mirrored')
        self.assertEqual(self.settings.source.object.name, 'Head500', 'an existing choice is kept')
        self.assertEqual(self.ctx.mode, 'OBJECT')
        self.assertEqual(len(self.make_low(source, 500, uv=False).data.uv_layers), 0)

    def test_low_is_found_by_link_not_by_name(self):
        source = assets.to_object('Head', *assets.sphere(2))
        low = self.make_low(source, 100)
        copy = low.copy()
        bpy.context.scene.collection.objects.link(copy)
        copy.name = 'A first in the list'
        scene = addon_module('core.scene')
        self.assertEqual(scene.find_low(self.ctx), low)
        self.delete_like_user(low)
        self.assertIsNone(scene.find_low(self.ctx), 'the backup copy is not adopted')

    def test_make_bake(self):
        low = self.make_low(assets.to_object('H\u00e9ad 1', *assets.blob(3)), 500)
        manifest = self.make_bake(low, ('NORMAL', 'HEIGHT', 'AO', 'COLOR'))
        bake = addon_module('bake.api')
        self.assertEqual(json.loads(low.retopro.bake_json), manifest)
        with open(self.tmp('maps/H_ad_1_retopo_bake.json'), encoding='utf-8') as fh:
            self.assertEqual(json.load(fh), manifest)
        self.assertEqual(manifest['uv_layer'], 'RetoProUV')
        self.assertEqual(manifest['low_key'], addon_module('core.mesh_bridge').fingerprint(
            self.ctx, low, evaluated=False, uv_layer='RetoProUV'))
        import OpenImageIO as oiio
        for kind, channels, depth in (('NORMAL', 3, 'uint16'), ('HEIGHT', 1, 'float'), ('AO', 1, 'uint8'),
                                      ('COLOR', 3, 'uint8')):
            entry = bake.map_info(self.ctx, kind)
            image = bpy.data.images[entry['image']]
            self.assertEqual((tuple(image.size), image.colorspace_settings.name), ((16, 16), entry['colorspace']))
            spec = oiio.ImageInput.open(entry['file']).spec()
            self.assertEqual((spec.width, spec.nchannels, str(spec.format)), (16, channels, depth))
            self.assertGreater(np.ptp(np.array(image.pixels[:])[::4]), .001)

    def test_sculpt_object(self):
        obj = assets.sculpt_object(n_tris=5000)
        co = np.empty(3 * len(obj.data.vertices), np.float32)
        obj.data.vertices.foreach_get('co', co)
        color = np.empty(4 * len(obj.data.vertices), np.float32)
        obj.data.color_attributes['Col'].data.foreach_get('color', color)
        np.testing.assert_allclose(color.reshape(-1, 4)[:, :3], .5 + .4 * np.sin(4 * co.reshape(-1, 3)), atol=1e-6)

    def test_dirty_object_keeps_its_defects(self):
        co, tris = assets.dirty()
        obj = assets.to_object('Dirty', co, tris)
        self.assertEqual((len(obj.data.vertices), len(obj.data.polygons)), (len(co), len(tris)))
