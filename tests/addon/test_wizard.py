# SPDX-License-Identifier: GPL-3.0-or-later
"""The wizard panel and the navigation between the steps (ARCHITECTURE section 7.1).

Drawing goes to the checking FakeLayout of the harness: unknown icons, properties, operators and arguments fail there,
and so does every write to `scene.retopro`. What the panel looks like, and real clicks, cannot be tested headless.
"""
import contextlib
import dataclasses
import io
import itertools
import os
import time
import types
from unittest import mock

import bpy
import numpy as np

import assets
import harness
from harness import RetoProTest, addon_module, screen_text

STEPS = ('SOURCE', 'GUIDES', 'GENERATE', 'UV', 'BAKE', 'DONE')
PACKAGES = dict(zip(STEPS, ('source', 'guides', 'generate', 'uv', 'bake', 'result')))


def boom(*_args):
    raise KeyError('boom')


class WizardTest(RetoProTest):
    def setUp(self):
        super().setUp()
        self.steps, self.wizard = addon_module('core.steps'), self.settings.wizard
        self.use_fake_engine()              # else opening Generate would start the installed engine

    # -- helpers --

    def finished_scene(self, maps=('NORMAL',)):
        """A source with retopo, UVs and a bake: every step is complete."""
        source = assets.to_object('Head', *assets.sphere(3))
        self.pick_source(source)
        low = self.make_low(source, 100)
        self.make_bake(low, maps)
        return source, low

    def change_step(self, step, **fields):
        """Replace functions of a StepDef until the end of the test."""
        module = addon_module(PACKAGES[step] + '.step')
        self.addCleanup(setattr, module, 'STEP', module.STEP)
        module.STEP = dataclasses.replace(module.STEP, **fields)

    def go(self, step, furthest=5):
        self.wizard.step, self.wizard.furthest = step, furthest

    def fake_job(self, **values):
        """A job that only exists for the panel."""
        job = types.SimpleNamespace(**{**dict(state='RUNNING', progress=.25, message='Solving', elapsed=7.9,
                                              cancel=lambda: None), **values})
        self.runtime.active = self.runtime.ActiveJob(job, 'generate', 'Generating retopology')
        self.addCleanup(setattr, self.runtime, 'active', None)
        return job

    def indicator(self, drawn):
        """The six buttons at the top."""
        buttons = [d for d in drawn if d.what == 'retopro.step_goto' and not d.text]
        self.assertEqual([b.props['step'] for b in buttons], list(STEPS))
        return buttons

    def only(self, drawn, what):
        found = [d for d in drawn if d.what == what]
        self.assertEqual(len(found), 1, what)
        return found[0]

    def quiet(self):
        """Hides the tracebacks that a test provokes."""
        return contextlib.redirect_stderr(io.StringIO())

    def draw_failing(self, error):
        """Draw a panel that has to raise, and return what was drawn before that."""
        log, original = [], harness.FakeLayout

        def layout(_log, *args):
            return original(log, *args)
        harness.FakeLayout = layout
        try:
            with self.assertRaises(error):
                self.draw_wizard()
        finally:
            harness.FakeLayout = original
        return harness.collect(log)

    # -- walking --

    def test_walks_forward_and_back(self):
        drawn = self.draw_wizard()
        self.assertIn('Pick a high-res mesh', screen_text(drawn))
        self.assertFalse(bpy.ops.retopro.step_next.poll(), 'Next is locked without a source')
        self.assertFalse(bpy.ops.retopro.step_back.poll(), 'there is nothing before the first step')
        self.finished_scene(('NORMAL', 'HEIGHT', 'AO', 'COLOR'))
        for i, step in enumerate(STEPS):
            self.assertEqual((self.wizard.step, self.wizard.furthest), (step, i))
            drawn = self.draw_wizard()
            self.assertIn(f'{i + 1}. {self.steps.steps()[i].title}', [d.text for d in drawn])
            self.assertEqual([b.args['depress'] for b in self.indicator(drawn)], [s == step for s in STEPS])
            self.only(drawn, 'retopro.step_back')
            if step != 'DONE':
                self.only(drawn, 'retopro.step_next')
                self.assertEqual(bpy.ops.retopro.step_next(), {'FINISHED'})
        self.assertNotIn('retopro.step_next', [d.what for d in drawn])
        self.assertFalse(bpy.ops.retopro.step_next.poll())
        for step in reversed(STEPS[:-1]):
            self.assertEqual(bpy.ops.retopro.step_back(), {'FINISHED'})
            self.assertEqual((self.wizard.step, self.wizard.furthest), (step, 5), 'going back forgets nothing')

    def test_locked_steps_say_why(self):
        source = assets.to_object('Head', *assets.sphere(3))
        self.pick_source(source)
        self.go('GENERATE', 2)
        self.assertIn('Generate a retopology first', screen_text(self.draw_wizard()))
        with self.assertRaisesRegex(RuntimeError, 'Generate a retopology first'):
            bpy.ops.retopro.step_next()
        low = self.make_low(source, 100, uv=False)
        self.assertEqual(bpy.ops.retopro.step_next(), {'FINISHED'})
        self.assertIn('The retopo mesh needs UVs', screen_text(self.draw_wizard()))
        self.assertFalse(bpy.ops.retopro.step_next.poll())
        self._smart_uv(low)
        self.assertEqual(bpy.ops.retopro.step_next(), {'FINISHED'})
        self.assertIn('Bake at least one map', screen_text(self.draw_wizard()))
        self.assertFalse(bpy.ops.retopro.step_next.poll())
        self.make_bake(low)
        self.assertEqual(bpy.ops.retopro.step_next(), {'FINISHED'})
        self.assertEqual(self.wizard.step, 'DONE')

    def test_every_combination_of_blockers(self):
        blocked = set()
        for step in STEPS:
            self.change_step(step, blocker=lambda _context, step=step: f'{step} is open' if step in blocked else '',
                             draw=lambda layout, _context: layout.label(text='content'))
        for flags in itertools.product((False, True), repeat=5):        # DONE never blocks
            blocked.clear()
            blocked.update(s for s, flag in zip(STEPS, flags) if flag)
            for furthest, (position, current) in itertools.product(range(6), enumerate(STEPS)):
                self.go(current, furthest)
                with self.subTest(blocked=blocked, furthest=furthest, current=current):
                    drawn = self.draw_wizard()
                    broken = [i for i in range(position) if flags[i]]
                    for i, (step, button) in enumerate(zip(STEPS, self.indicator(drawn))):
                        reachable = i <= furthest and not any(flags[:i])
                        complete = i < furthest and step not in blocked
                        self.assertEqual(self.steps.reachable(self.ctx, step), reachable)
                        self.assertEqual(self.steps.complete(self.ctx, step), complete)
                        self.assertEqual(button.enabled, reachable or i == position, step)
                        self.assertEqual(button.args['icon'],
                                         'CHECKMARK' if complete else self.steps.steps()[i].icon)
                    text = screen_text(drawn)
                    self.assertEqual('is no longer complete' in text, bool(broken))
                    if broken:
                        self.assertIn(f'Step {broken[0] + 1} (', text)
                        help_ = [d for d in drawn if d.what == 'retopro.step_goto' and d.text]
                        self.assertEqual(len(help_), 1)
                        self.assertTrue(help_[0].enabled)
                        self.assertTrue(self.steps.reachable(self.ctx, help_[0].props['step']), 'the button works')
                    elif current in blocked:
                        self.assertIn(f'{current} is open', text)
                    self.assertEqual(bpy.ops.retopro.step_next.poll(), current not in blocked and current != 'DONE')
                    self.assertEqual(bpy.ops.retopro.step_back.poll(), position > 0)

    def test_jumping(self):
        self.finished_scene()
        self.wizard.furthest = 4
        for step in ('BAKE', 'SOURCE', 'UV', 'GUIDES', 'GENERATE', 'BAKE'):
            self.assertEqual(bpy.ops.retopro.step_goto(step=step), {'FINISHED'})
            self.assertEqual((self.wizard.step, self.wizard.furthest), (step, 4))
            self.assertEqual(bpy.ops.retopro.step_goto(step=step), {'CANCELLED'}, 'already there')
        with contextlib.redirect_stdout(io.StringIO()) as console:
            self.assertEqual(bpy.ops.retopro.step_goto(step='DONE'), {'CANCELLED'}, 'not reached yet')
        self.assertIn('Use Next to get there', console.getvalue())
        self.assertEqual(self.wizard.step, 'BAKE')

    def test_hooks_run_in_order(self):
        calls = []
        self.finished_scene()
        for step in STEPS:
            def note(_context, name, step=step):
                calls.append((name, step, self.wizard.step))
            self.change_step(step, enter=lambda c, n=note: n(c, 'enter'), leave=lambda c, n=note: n(c, 'leave'),
                             stale=lambda c, n=note: n(c, 'stale') or '')
        bpy.ops.retopro.step_next()
        self.assertEqual(calls, [('leave', 'SOURCE', 'SOURCE'), ('enter', 'GUIDES', 'GUIDES'),
                                 ('stale', 'SOURCE', 'GUIDES'), ('stale', 'GUIDES', 'GUIDES')])
        calls.clear()
        self.assertEqual(bpy.ops.retopro.step_goto(step='BAKE'), {'CANCELLED'})
        self.assertEqual(calls, [], 'a refused jump leaves nothing')

    def test_every_button_redraws_the_viewports(self):
        self.finished_scene()
        for name, properties in (('step_next', {}), ('step_back', {}), ('step_goto', {'step': 'GUIDES'}),
                                 ('dismiss_message', {})):
            with self.subTest(name), mock.patch.object(self.runtime, 'tag_redraw') as redraw:
                self.assertEqual(getattr(bpy.ops.retopro, name)(**properties), {'FINISHED'})
                redraw.assert_called()

    def test_tooltips(self):
        self.finished_scene()
        describe = bpy.types.RETOPRO_OT_step_goto.description

        def tip(step):
            return describe(self.ctx, types.SimpleNamespace(step=step))
        self.go('GENERATE', 3)
        self.runtime.stale = {'UV': 'Seams changed'}
        self.assertEqual(tip('SOURCE'), '1. Source: Pick the high-res mesh')
        self.assertIn('Seams changed', tip('UV'))
        self.assertIn('Use Next', tip('BAKE'))
        self.delete_like_user(self.settings.source.object)
        self.assertIn('Complete step 1 first: The source was deleted', tip('UV'))

    # -- faults in the steps --

    def test_a_failing_hook_traps_nobody(self):
        self.finished_scene()
        error = addon_module('core.job').JobError

        def refuse(_context):
            raise error('The disk is full')
        self.change_step('SOURCE', leave=boom)
        self.change_step('GUIDES', enter=refuse, stale=boom)
        with self.quiet() as console, contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(bpy.ops.retopro.step_next(), {'FINISHED'})
        self.assertIn('KeyError', console.getvalue())
        self.assertNotIn('JobError', console.getvalue(), 'an expected problem needs no traceback')
        self.assertEqual((self.wizard.step, self.wizard.furthest), ('GUIDES', 1))
        level, text = self.runtime.message
        self.assertEqual(level, 'ERROR')
        self.assertIn("Leaving Source failed. Internal error: KeyError: 'boom'", text)
        self.assertIn('Opening Guides failed: The disk is full', text)
        shown = [d for d in self.draw_wizard() if d.alert]
        self.assertIn('The disk is full', screen_text(shown))
        self.assertEqual(bpy.ops.retopro.step_next(), {'FINISHED'})
        self.assertEqual(self.runtime.message, ('', ''), 'the next navigation clears it')

    def test_an_error_without_text_still_says_something(self):
        self.finished_scene()

        def silent(_context):
            raise ValueError
        self.change_step('GUIDES', enter=silent)
        with self.quiet() as console:
            self.assertEqual(bpy.ops.retopro.step_next(), {'FINISHED'})
        self.assertIn('Traceback', console.getvalue())
        self.assertIn('Internal error: ValueError', self.runtime.message[1])

    def test_a_failing_draw_keeps_the_navigation(self):
        self.finished_scene()

        def half(layout, _context):
            layout.label(text='first half')
            boom()
        self.change_step('UV', draw=half)
        self.go('UV')
        self.fake_job()
        drawn = self.draw_failing(KeyError)
        text = screen_text(drawn)
        self.assertIn('first half', text)
        self.assertIn('could not be drawn completely', text)
        for name in ('retopro.step_back', 'retopro.step_next', 'retopro.cancel_job'):
            self.only(drawn, name)

    def test_a_failing_blocker_locks_only_its_step(self):
        self.finished_scene()
        self.change_step('UV', blocker=boom)
        self.go('UV')
        drawn = self.draw_failing(KeyError)
        self.assertIn("could not be checked (KeyError: 'boom')", screen_text(drawn))
        self.assertEqual([b.enabled for b in self.indicator(drawn)], [True] * 4 + [False] * 2)
        self.assertFalse(bpy.ops.retopro.step_next.poll())
        self.assertEqual(bpy.ops.retopro.step_goto(step='BAKE'), {'CANCELLED'})
        self.assertEqual(bpy.ops.retopro.step_goto(step='GUIDES'), {'FINISHED'})
        self.go('UV')
        self.assertEqual(bpy.ops.retopro.step_back(), {'FINISHED'})

    # -- objects that disappear, results that are replaced --

    def test_deleted_source(self):
        source, _low = self.finished_scene()
        for step in STEPS:
            self.go(step)
            self.draw_wizard()
        self.delete_like_user(source)
        self.assertIsNotNone(self.settings.source.object, 'the pointer is still there')
        for i, step in enumerate(STEPS):
            self.go(step)
            drawn = self.draw_wizard()
            self.assertIn('The source was deleted. Pick a high-res mesh', screen_text(drawn))
            self.assertEqual([b.enabled for b in self.indicator(drawn)], [j in (0, i) for j in range(6)])
        self.assertEqual(bpy.ops.retopro.step_goto(step='GUIDES'), {'CANCELLED'})
        help_ = next(d for d in drawn if d.what == 'retopro.step_goto' and d.text)
        self.assertEqual((help_.text, help_.enabled), ('Go to Source', True))
        self.assertEqual(bpy.ops.retopro.step_goto(**help_.props), {'FINISHED'})
        self.assertFalse(bpy.ops.retopro.step_next.poll())

    def test_deleted_retopo(self):
        _source, low = self.finished_scene()
        self.go('BAKE')
        self.delete_like_user(low)
        drawn = self.draw_wizard()
        self.assertIn('Step 3 (Generate) is no longer complete: Generate a retopology first', screen_text(drawn))
        self.assertEqual([b.enabled for b in self.indicator(drawn)], [True, True, True, False, True, False])
        self.assertEqual(bpy.ops.retopro.step_goto(step='GENERATE'), {'FINISHED'})
        self.assertFalse(bpy.ops.retopro.step_next.poll())

    def test_invalidation(self):
        self.finished_scene()
        self.go('GENERATE')
        self.runtime.stale = {'UV': 'Old', 'BAKE': 'Old'}
        self.steps.invalidate_after(self.ctx, 'GENERATE')
        buttons = self.indicator(self.draw_wizard())
        self.assertEqual([b.enabled for b in buttons], [True] * 3 + [False] * 3)
        self.assertEqual([b.args['icon'] for b in buttons[:2]], ['CHECKMARK'] * 2)
        self.assertNotIn('ERROR', [b.args['icon'] for b in buttons])
        self.assertEqual(bpy.ops.retopro.step_goto(step='BAKE'), {'CANCELLED'})
        self.assertEqual(bpy.ops.retopro.step_next(), {'FINISHED'})
        self.assertEqual((self.wizard.step, self.wizard.furthest), ('UV', 3))

    def test_out_of_date_results(self):
        self.finished_scene()
        notice = 'Guides changed since this result. Regenerate to use them'
        self.change_step('GENERATE', stale=lambda _context: notice)
        self.go('GUIDES')
        self.assertEqual(bpy.ops.retopro.step_next(), {'FINISHED'})
        drawn = self.draw_wizard()
        self.assertIn(notice, screen_text(drawn))
        self.assertEqual([b.args['icon'] == 'ERROR' for b in self.indicator(drawn)], [s == 'GENERATE' for s in STEPS])
        self.assertEqual(bpy.ops.retopro.step_next(), {'FINISHED'}, 'Next stays unlocked')
        drawn = self.draw_wizard()
        self.assertNotIn(notice, screen_text(drawn), 'only on its own screen')
        self.assertEqual(self.indicator(drawn)[2].args['icon'], 'ERROR')

    def test_undo_takes_back_one_navigation(self):
        self.finished_scene()
        bpy.ops.ed.undo_push(message='start')
        bpy.ops.retopro.step_next('EXEC_DEFAULT', True)         # True: with an undo step, as a click makes one
        bpy.ops.retopro.step_next('EXEC_DEFAULT', True)
        self.assertEqual(self.settings.wizard.step, 'GENERATE')
        bpy.ops.ed.undo()
        self.assertEqual((self.settings.wizard.step, self.settings.wizard.furthest), ('GUIDES', 1))
        self.assertIn('2. Guides', screen_text(self.draw_wizard()))
        bpy.ops.ed.redo()
        self.assertEqual(self.settings.wizard.step, 'GENERATE')

    # -- messages --

    def test_messages(self):
        self.assertNotIn('retopro.dismiss_message', [d.what for d in self.draw_wizard()])
        long = 'The engine ended before it was done. ' * 6
        for level, red in (('INFO', False), ('WARNING', False), ('ERROR', True)):
            self.runtime.set_message(level, long)
            drawn = self.draw_wizard()
            lines = [d for d in drawn if d.call == 'label' and d.alert]
            self.assertIn(long.strip(), screen_text(drawn))
            self.assertEqual(bool(lines), red)
            self.assertLess(max(len(d.text) for d in drawn if d.call == 'label'), 80, 'long texts are wrapped')
            self.only(drawn, 'retopro.dismiss_message')
        self.assertEqual(bpy.ops.retopro.dismiss_message(), {'FINISHED'})
        self.assertNotIn('engine ended', screen_text(self.draw_wizard()))

    # -- jobs --

    def test_running_job(self):
        self.finished_scene()
        self.fake_job()
        for step in STEPS:
            self.go(step)
            drawn = self.draw_wizard()
            bar = next(d for d in drawn if d.call == 'progress')
            self.assertEqual((bar.text, bar.args['factor'], bar.enabled), ('Solving', .25, True))
            self.assertIn('Generating retopology (7 s)', [d.text for d in drawn])
            self.assertTrue(self.only(drawn, 'retopro.cancel_job').enabled)
            self.assertFalse(any(b.enabled for b in self.indicator(drawn)))
            content = [d for d in drawn if d.call == 'prop']
            self.assertFalse(any(d.enabled for d in content), 'the settings are locked')
            for name in ('step_next', 'step_back', 'step_goto'):
                self.assertFalse(getattr(bpy.ops.retopro, name).poll(), name)
        self.runtime.cancel_requested = True
        button = self.only(self.draw_wizard(), 'retopro.cancel_job')
        self.assertEqual((button.text, button.enabled), ('Cancelling', False))

    def job_operator(self):
        """A small operator on the job mixin that runs the fake engine."""
        client, job = addon_module('core.engine_client'), addon_module('core.job')
        exchange = addon_module('core.exchange')

        class RETOPRO_OT_test_wizard_job(addon_module('core.job_operator').JobOperator, bpy.types.Operator):
            bl_idname, bl_label = 'retopro.test_wizard_job', 'Test'
            bl_options = {'UNDO'}
            job_kind, job_label = 'generate', 'Testing'

            def job_start(self, context, workdir):
                co, tris = assets.sphere(1)
                paths = [os.path.join(workdir, n) for n in ('in.rpmesh', 'out.rpmesh', 'report.json')]
                exchange.write_mesh(paths[0], co, tris, np.arange(0, np.size(tris) + 1, 3))
                return job.JobSpec(client.engine_argv(*paths, None, {'target_quads': 200}), paths[2], paths[1],
                                   client.child_env(workdir))

            def job_finish(self, context, job_, workdir):
                return 'Finished well'
        bpy.utils.register_class(RETOPRO_OT_test_wizard_job)
        self.addCleanup(bpy.utils.unregister_class, RETOPRO_OT_test_wizard_job)
        return RETOPRO_OT_test_wizard_job

    def test_cancel_button_stops_a_slow_engine(self):
        self.pick_source(assets.to_object('Head', *assets.sphere(2)))
        self.go('GENERATE', 2)
        self.use_fake_engine('slow')
        seen = []

        def running(_op):
            return self.runtime.active.job.progress > .05

        def look(_op):
            drawn = self.draw_wizard()
            seen.append(next(d for d in drawn if d.call == 'progress').args['factor'])
            self.assertEqual(bpy.ops.retopro.cancel_job(), {'FINISHED'})
            self.assertFalse(self.only(self.draw_wizard(), 'retopro.cancel_job').enabled)
        self.assertEqual(self.run_modal(self.job_operator(), [running, look]), {'CANCELLED'})
        self.assertGreater(seen[0], .05)
        drawn = self.draw_wizard()
        self.assertNotIn('progress', [d.call for d in drawn])
        self.assertIn('Testing was cancelled', screen_text(drawn))
        self.assertTrue(bpy.ops.retopro.step_back.poll(), 'navigation is free again')

    def test_finished_job_waits_for_edit_mode_to_end(self):
        head = assets.to_object('Head', *assets.sphere(2))
        self.pick_source(head)
        self.go('GENERATE', 2)
        shown = []

        def edit(_op):
            self.ctx.view_layer.objects.active = head
            bpy.ops.object.mode_set(mode='EDIT')

        def waiting(_op):
            job = self.runtime.active.job
            return job.state == 'DONE' and job.message.startswith('Leave')

        def look(_op):
            drawn = self.draw_wizard()
            shown.append(screen_text(drawn))
            self.assertTrue(self.only(drawn, 'retopro.cancel_job').enabled)
            labels = [d.text for d in drawn if d.call == 'label']
            self.assertTrue(any(t.startswith('Leave Edit Mode') for t in labels), 'as text, not only in the bar')
        operator = self.job_operator()
        for ending, result in ((lambda _op: bpy.ops.object.mode_set(mode='OBJECT') and None, {'FINISHED'}),
                               (lambda _op: bpy.ops.retopro.cancel_job() and None, {'CANCELLED'})):
            self.assertEqual(self.run_modal(operator, [edit, waiting, look, ending]), result)
            if self.ctx.mode != 'OBJECT':
                bpy.ops.object.mode_set(mode='OBJECT')
        self.assertEqual(len(shown), 2)
        self.assertIn('Leave Edit Mode to receive the result', shown[0])

    def test_finished_job_waits_for_its_scene(self):
        self.pick_source(assets.to_object('Head', *assets.sphere(2)))
        window, first = self.ctx.window_manager.windows[0], self.ctx.scene
        other = bpy.data.scenes.new('Other')
        shown = []

        def leave(_op):
            window.scene = other

        def waiting(_op):
            job = self.runtime.active.job
            return job.state == 'DONE' and job.message.startswith('Go back')

        def look(_op):
            drawn = self.draw_wizard()
            shown.append(screen_text(drawn))
            self.assertTrue(self.only(drawn, 'retopro.cancel_job').enabled)
            self.assertFalse(bpy.ops.retopro.step_goto.poll(), 'no navigation in the other scene either')

        def back(_op):
            window.scene = first
        self.assertEqual(self.run_modal(self.job_operator(), [leave, waiting, look, back]), {'FINISHED'})
        self.assertIn(f'Go back to scene {first.name} to receive the result', shown[0])

    # -- the rules for draw --

    def test_draw_writes_nothing_and_is_fast(self):
        self.finished_scene(('NORMAL', 'HEIGHT', 'AO', 'COLOR'))
        path = self.tmp('wizard.blend')
        bpy.ops.wm.save_as_mainfile(filepath=path)
        bpy.ops.wm.open_mainfile(filepath=path)
        self.wizard = self.settings.wizard
        self.assertEqual(self.wizard.step, 'SOURCE')
        for step in STEPS:
            self.go(step)
            self.runtime.set_message('INFO', 'Hello')
            state = (dict(self.runtime.stale), self.runtime.message, self.runtime.active, self.runtime.drawing)
            objects = {o.name: (o.hide_get(), o.display_type, o.mode, o.retopro.bake_json) for o in bpy.data.objects}
            counts = {name: len(getattr(bpy.data, name)) for name in ('objects', 'meshes', 'materials', 'images')}
            self.draw_wizard()
            self.assertEqual(state, (dict(self.runtime.stale), self.runtime.message, self.runtime.active,
                                     self.runtime.drawing))
            self.assertEqual(objects, {o.name: (o.hide_get(), o.display_type, o.mode, o.retopro.bake_json)
                                       for o in bpy.data.objects})
            self.assertEqual(counts, {name: len(getattr(bpy.data, name)) for name in counts})
        # The wizard's own share: every question that one redraw asks. The budget of 2 ms is for everything; this
        # limit is loose for busy machines.
        status = addon_module('wizard.status')
        times = []
        for _ in range(50):
            begin = time.perf_counter()
            state = status.read(self.ctx)
            answers = [(state.reachable(i), state.complete(i)) for i in range(len(STEPS))]
            answers.append(state.blockers[state.position])
            times.append(time.perf_counter() - begin)
        self.assertEqual(len(answers), len(STEPS) + 1)
        self.assertLess(min(times), .002)

    def test_a_redraw_asks_no_more_blockers_than_it_shows(self):
        """While no retopo is linked, the blockers of the later steps each search the whole scene for one. A redraw
        must stop at the first step that is open, and still follow the rules of ARCHITECTURE 6.8."""
        source = assets.to_object('Head', *assets.sphere(3))
        self.pick_source(source)
        asked = []
        for step in STEPS:
            real = self.steps.steps()[STEPS.index(step)].blocker
            self.change_step(step, blocker=lambda context, step=step, real=real: asked.append(step) or real(context))
        for current, furthest, wanted in (('SOURCE', 0, ['SOURCE']), ('GUIDES', 1, ['SOURCE', 'GUIDES']),
                                          ('GENERATE', 2, ['SOURCE', 'GUIDES', 'GENERATE']),
                                          ('SOURCE', 2, ['SOURCE', 'GUIDES'])):
            self.go(current, furthest)
            asked.clear()
            drawn = self.draw_wizard()
            self.assertEqual(asked, wanted, 'each one once, and none after the first open step')
            self.assertEqual([b.enabled for b in self.indicator(drawn)], [i <= furthest for i in range(6)])
        self.go('GENERATE', 2)
        self.assertIn('Generate a retopology first', screen_text(self.draw_wizard()))
        # A later step that is asked for by name still gets the true reason.
        asked.clear()
        description = bpy.types.RETOPRO_OT_step_goto.description
        self.assertIn('Complete step 3 first: Generate a retopology first',
                      description(self.ctx, types.SimpleNamespace(step='BAKE')))
        self.assertEqual(asked, ['SOURCE', 'GUIDES', 'GENERATE'])
        # With everything complete all blockers that the indicator shows are asked, each one once.
        low = self.make_low(source, 100)
        self.make_bake(low)
        self.go('UV', 5)
        asked.clear()
        drawn = self.draw_wizard()
        self.assertEqual(sorted(asked), sorted(STEPS[:5]), 'the last step is never complete, so nobody asks it')
        self.assertEqual([b.args['icon'] for b in self.indicator(drawn)][:5], ['CHECKMARK'] * 5)
        # A step that is open before the current one does not hide the state of the steps behind it.
        self.delete_like_user(low)
        self.go('DONE', 5)
        asked.clear()
        drawn = self.draw_wizard()
        self.assertEqual(len(asked), len(set(asked)))
        self.assertIn('Step 3 (Generate) is no longer complete', screen_text(drawn))

    def test_state_is_saved_with_the_file(self):
        self.finished_scene()
        self.go('UV', 4)
        path = self.tmp('state.blend')
        bpy.ops.wm.save_as_mainfile(filepath=path)
        bpy.ops.wm.open_mainfile(filepath=path)
        self.assertEqual((self.settings.wizard.step, self.settings.wizard.furthest), ('UV', 4))
        self.assertIn('4. UVs', screen_text(self.draw_wizard()))
        self.assertEqual(bpy.ops.retopro.step_next(), {'FINISHED'})
