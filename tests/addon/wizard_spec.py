# SPDX-License-Identifier: GPL-3.0-or-later
"""Specification tests for the wizard frame (work package A1), written from the documents alone.

    tools/run-tests.sh --own wizard addon/wizard_spec

"ARCH" is docs/ARCHITECTURE.md, "PLAN" is docs/PLAN.md. Most tests replace the six steps by stand-ins through each
package's public `step.STEP`, so that they check the wizard and not the content of the screens. Where the documents leave
something open, the reading that was chosen is marked "AMBIGUOUS:"."""
import contextlib
import dataclasses
import io
import itertools
import os
import subprocess
import time
import types
from unittest import mock

import bpy
import numpy as np

import assets
from harness import RetoProTest, addon_module, screen_text

IDS = ('SOURCE', 'GUIDES', 'GENERATE', 'UV', 'BAKE', 'DONE')
PACKAGES = dict(zip(IDS, ('source', 'guides', 'generate', 'uv', 'bake', 'result')))
WORDS = dict(zip(IDS, ('Alpha', 'Bravo', 'Charlie', 'Delta', 'Echo', 'Foxtrot')))
NAVIGATION = ('step_goto', 'step_next', 'step_back')
# AMBIGUOUS: ARCH 7.1 says "a warning icon" without a name. Every warning icon of Blender 5.3 is accepted.
WARNING_ICONS = {'ERROR', 'WARNING_LARGE', 'STATUS_WARNING', 'STATUS_WARNING_FILLED'}
GUIDES_CHANGED = 'Guides changed since this result. Regenerate to use them'


class _NullLayout:
    """Accepts everything and costs nothing, to time a draw function without the checks of the fake layout."""

    def __getattr__(self, name):
        return lambda *_args, **_kwargs: (self, self) if name in ('panel', 'panel_prop') else self


def job_operator_class():
    """A small job on the shared mixin, as Generate and Bake are (ARCH 6.5)."""
    mixin = addon_module('core.job_operator').JobOperator
    client, exchange = addon_module('core.engine_client'), addon_module('core.exchange')
    bridge, job_module = addon_module('core.mesh_bridge'), addon_module('core.job')

    class RETOPRO_OT_spec_job(mixin, bpy.types.Operator):
        bl_idname = 'retopro.spec_job'
        bl_label = 'Spec Job'
        bl_options = {'UNDO'}
        job_kind, job_label = 'generate', 'Spec job'

        def job_start(self, context, workdir):
            co, tris = bridge.world_triangles(context, context.scene.retopro.source.object)
            mesh, out, report = (os.path.join(workdir, n) for n in ('in.rpmesh', 'out.rpmesh', 'report.json'))
            exchange.write_mesh(mesh, co, tris, np.arange(0, tris.size + 1, 3))
            return job_module.JobSpec(client.engine_argv(mesh, out, report, None, {'target_quads': 200}), report, out,
                                      client.child_env(workdir))

        def job_finish(self, context, job, workdir):
            return 'Everything imported'
    return RETOPRO_OT_spec_job


class WizardSpec(RetoProTest):
    """Helpers. A screen is always drawn through `screen`, which also checks that drawing changes nothing."""

    def setUp(self):
        super().setUp()
        self.log = []                       # (hook, step, wizard.step, wizard.furthest) of the stand-in steps
        self.blocked = set()                # stand-in steps that are not complete
        self.notices = {}                   # stand-in step -> text of its `stale`
        self.said = ''                      # text of the error of the last `press`

    # -- steps --

    def replace_step(self, step_id, **fields):
        module = addon_module(PACKAGES[step_id] + '.step')
        self.addCleanup(setattr, module, 'STEP', module.STEP)
        module.STEP = dataclasses.replace(module.STEP, **fields)

    def stand_ins(self):
        """Six steps whose texts are one word each and whose hooks only write to `self.log`."""
        for step_id, word in WORDS.items():
            def hook(kind, i=step_id):
                def run(context):
                    wizard = context.scene.retopro.wizard
                    self.log.append((kind, i, wizard.step, wizard.furthest))
                    return self.notices.get(i, '') if kind == 'stale' else None
                return run
            self.replace_step(
                step_id, label=word, title=word + 'Title', hint=word + 'Hint',
                draw=lambda layout, _context, w=word: layout.label(text=w + 'Content'),
                blocker=lambda _context, i=step_id, w=word: w + 'Locked' if i in self.blocked else '',
                enter=hook('enter'), leave=hook('leave'), stale=hook('stale'))

    @property
    def wizard(self):
        return self.settings.wizard

    @property
    def at(self):
        return self.wizard.step, self.wizard.furthest

    def place(self, step_id, furthest=None):
        """Put the wizard into a state without navigating."""
        self.wizard.step = step_id
        self.wizard.furthest = IDS.index(step_id) if furthest is None else furthest
        self.log.clear()

    # -- operators --

    def press(self, name, **properties):
        """Run an operator as a button does. A refusal and an error report both count as CANCELLED."""
        self.said = ''
        try:
            result = getattr(bpy.ops.retopro, name)('EXEC_DEFAULT', **properties)
        except RuntimeError as ex:
            self.said, result = str(ex), {'CANCELLED'}
        self.assertNotIn('Traceback', self.said, f'{name} raised instead of reporting')
        return result

    def go(self, name, target, **properties):
        self.assertEqual(self.press(name, **properties), {'FINISHED'}, f'{name} {properties}: {self.said}')
        self.assertEqual(self.wizard.step, target)

    def refused(self, name, **properties):
        before, calls = self.at, len(self.log)
        self.assertEqual(self.press(name, **properties), {'CANCELLED'}, f'{name} {properties} was not refused')
        self.assertEqual(self.at, before, 'a refused navigation must not move')
        self.assertEqual(len(self.log), calls, 'a refused navigation must not call hooks')

    # -- screen --

    def state(self):
        """What drawing must leave alone, besides the settings that `draw_wizard` compares itself."""
        runtime, context = self.runtime, bpy.context
        active = context.view_layer.objects.active
        return {
            'data': [(p.identifier, len(getattr(bpy.data, p.identifier))) for p in bpy.data.bl_rna.properties
                     if p.type == 'COLLECTION'],
            'objects': [(o.name, o.hide_get(), o.select_get(), o.display_type, o.show_in_front, o.show_wire,
                         len(o.modifiers)) for o in context.scene.objects],
            'active': active and active.name, 'mode': context.mode,
            'runtime': (runtime.active, runtime.cancel_requested, runtime.message, runtime.drawing,
                        dict(runtime.stale))}

    def screen(self):
        before, calls = self.state(), len(self.log)
        items = self.draw_wizard()
        self.assertTrue(items, 'the panel is not shown')
        self.assertEqual(self.state(), before, 'drawing changed something')
        self.assertEqual(self.log[calls:], [], 'drawing must not call enter, leave or stale')
        return items

    def indicator(self, items):
        """The six buttons at the top, by step."""
        buttons = [i for i in items if i.what == 'retopro.step_goto'][:6]
        self.assertEqual([b.props.get('step') for b in buttons], list(IDS), 'six buttons, one per step, in order')
        return dict(zip(IDS, buttons))

    def below(self, items):
        """Everything after the step indicator."""
        self.indicator(items)
        places = [n for n, i in enumerate(items) if i.what == 'retopro.step_goto']
        return items[places[5] + 1:]

    def place_of(self, items, text):
        found = next((n for n, i in enumerate(items) if text in i.text), None)
        self.assertIsNotNone(found, f'{text!r} is not on the screen: {screen_text(items)}')
        return found

    @staticmethod
    def buttons(items, name):
        return [i for i in items if i.what == f'retopro.{name}']

    def usable(self, items, name):
        """Blender greys out a button when its layout is disabled or its operator's poll fails."""
        return any(b.enabled for b in self.buttons(items, name)) and getattr(bpy.ops.retopro, name).poll()

    # -- jobs --

    @contextlib.contextmanager
    def running_job(self, kind='generate', **fields):
        """A job as `core.runtime.active` describes it, without a process."""
        job = types.SimpleNamespace(**{**dict(
            state='RUNNING', progress=.42, message='Solving frame field', elapsed=37.2, warnings=[], capabilities=[],
            started=True, error='', error_code='', report=None, partial=False, log='', poll=lambda: False,
            cancel=lambda grace=.5: None, wait=lambda timeout=None: 'RUNNING'), **fields})
        self.runtime.active = self.runtime.ActiveJob(job, kind, 'Spec job')
        try:
            yield job
        finally:
            self.runtime.active = None


class Interface(WizardSpec):
    def test_one_panel_in_the_sidebar(self):
        """PLAN 3 and ARCH 7.1: one panel, RETOPRO_PT_wizard, 3D Viewport sidebar, category RetoPro."""
        cls = bpy.types.RETOPRO_PT_wizard
        self.assertEqual((cls.bl_space_type, cls.bl_region_type, cls.bl_category), ('VIEW_3D', 'UI', 'RetoPro'))
        self.assertEqual([n for n in dir(bpy.types) if n.startswith('RETOPRO_PT_')], ['RETOPRO_PT_wizard'])

    def test_settings(self):
        """ARCH 5.1 `.wizard`: `step` with the ids of section 4, default SOURCE; `furthest` 0 to 5, default 0."""
        group = addon_module('wizard.props').SettingsPG
        self.assertIsInstance(self.wizard, group)
        step, furthest = (self.wizard.bl_rna.properties[n] for n in ('step', 'furthest'))
        self.assertEqual((step.type, [e.identifier for e in step.enum_items], step.default), ('ENUM', list(IDS), 'SOURCE'))
        self.assertEqual((furthest.type, furthest.hard_min, furthest.hard_max, furthest.default), ('INT', 0, 5, 0))
        self.assertEqual(self.at, ('SOURCE', 0))

    def test_operators(self):
        """ARCH 7.3 and 4: step_goto(step), step_next, step_back, dismiss_message, in classes RETOPRO_OT_*."""
        for name, arguments in (('step_goto', {'step'}), ('step_next', set()), ('step_back', set()),
                                ('dismiss_message', set())):
            with self.subTest(name):
                self.assertTrue(hasattr(bpy.types, 'RETOPRO_OT_' + name))
                rna = getattr(bpy.ops.retopro, name).get_rna_type()
                self.assertEqual(set(rna.properties.keys()) - {'rna_type'}, arguments)
        step = bpy.ops.retopro.step_goto.get_rna_type().properties['step']
        self.assertEqual([e.identifier for e in step.enum_items], list(IDS))

    def test_registers_again(self):
        """ARCH 3.4: the package registers and unregisters its classes, also twice in a row."""
        addon = addon_module()
        for _ in range(2):
            addon.unregister()
            try:
                gone = not hasattr(bpy.types, 'RETOPRO_PT_wizard') and not hasattr(bpy.types, 'RETOPRO_OT_step_next')
            finally:
                addon.register()
            self.assertTrue(gone, 'classes were left registered')
        self.assertEqual(self.at, ('SOURCE', 0))
        self.screen()

    def test_saved_with_the_file(self):
        """ARCH 5.1 and 6.8: step and furthest are saved; notices are not, and come back at the next navigation."""
        self.stand_ins()
        self.notices['GENERATE'] = 'CharlieStale'
        self.place('BAKE')
        self.go('step_back', 'UV')
        self.assertEqual(self.runtime.stale, {'GENERATE': 'CharlieStale'})
        path = self.tmp('wizard.blend')
        bpy.ops.wm.save_as_mainfile(filepath=path)
        self.place('SOURCE', 0)
        bpy.ops.wm.open_mainfile(filepath=path)
        self.assertEqual(self.at, ('UV', 4))
        self.assertEqual(self.runtime.stale, {})
        self.assertNotIn(self.indicator(self.screen())['GENERATE'].args.get('icon'), WARNING_ICONS)
        self.go('step_back', 'GENERATE')
        self.assertIn('CharlieStale', screen_text(self.screen()))

    def test_each_scene_has_its_own_wizard(self):
        """PLAN 4 (settings on the Scene) and ARCH 5.1: another scene starts at the first step."""
        self.stand_ins()
        self.place('UV')
        window, first = bpy.context.window_manager.windows[0], bpy.context.scene
        window.scene = bpy.data.scenes.new('Other')
        self.assertEqual(self.at, ('SOURCE', 0))
        self.assertIn('AlphaTitle', screen_text(self.screen()))
        self.go('step_next', 'GUIDES')
        window.scene = first
        self.assertEqual(self.at, ('UV', 3))


class Screen(WizardSpec):
    def test_order_from_top_to_bottom(self):
        """ARCH 7.1, items 1 to 6: indicator, title and hint, notice, message, content, job, Back and Next."""
        self.stand_ins()
        self.place('GENERATE')
        self.runtime.stale = {'GENERATE': 'CharlieStale'}
        self.runtime.set_message('INFO', 'Notable')
        with self.running_job(message='Solving'):
            items = self.below(self.screen())
        order = [self.place_of(items, t) for t in ('CharlieTitle', 'CharlieHint', 'CharlieStale', 'Notable',
                                                   'CharlieContent', 'Solving')]
        order += [min(items.index(self.buttons(items, n)[0]) for n in ('step_back', 'step_next'))]
        self.assertEqual(order, sorted(order))
        self.assertEqual([i.what for i in items if i.call == 'operator'][-2:], ['retopro.step_back', 'retopro.step_next'])

    def test_one_screen_at_a_time(self):
        """PLAN 3 and ARCH 7.1, items 2 and 4: title, hint and content of the current step, of no other one."""
        self.stand_ins()
        for step_id in IDS:
            with self.subTest(step_id):
                self.place(step_id, 5)
                items = self.screen()
                for other, word in WORDS.items():
                    for part in ('Title', 'Hint', 'Content'):
                        found = any(word + part in i.text for i in self.below(items))
                        self.assertEqual(found, other == step_id, word + part)
                self.assertTrue(items[self.place_of(items, WORDS[step_id] + 'Content')].enabled)

    def test_titles_and_hints_of_the_real_steps(self):
        """ARCH 7.1, item 2, with the six steps of the packages."""
        for step in addon_module('core.steps').steps():
            with self.subTest(step.id):
                self.place(step.id, 5)
                text = screen_text(self.below(self.screen()))
                self.assertIn(step.title, text)
                self.assertIn(step.hint, text)

    def test_content_is_drawn_in_a_box(self):
        """ARCH 7.1, item 4: `step.draw(box, context)`. In a box Blender refuses a collapsible panel."""
        self.stand_ins()
        calls = []

        def draw(layout, context):
            calls.append(context.scene.name)
            with self.assertRaisesRegex(AssertionError, 'full width'):
                layout.panel('retopro_spec')
        self.replace_step('SOURCE', draw=draw)
        self.screen()
        self.assertEqual(calls, [bpy.context.scene.name], 'the content is drawn once')

    def test_indicator_for_all_combinations(self):
        """ARCH 7.1 item 1, 6.8 and 13 (A1, Verify): reachable and complete for every combination of blockers. Reachable is
        `i <= furthest` with all earlier blockers empty; complete is `i < furthest` with its own blocker empty."""
        self.stand_ins()
        for furthest, *blocked in itertools.product(range(6), *[(False, True)] * 6):
            self.blocked = {i for i, b in zip(IDS, blocked) if b}
            current = sum(blocked) % (furthest + 1)                  # every position gets its turn
            self.place(IDS[current], furthest)
            shown = self.indicator(self.screen())
            for i, step_id in enumerate(IDS):
                about = f'{step_id}, at {IDS[current]}, furthest {furthest}, blocked {sorted(self.blocked)}'
                button = shown[step_id]
                self.assertEqual(bool(button.args.get('depress')), i == current, 'pressed: ' + about)
                self.assertEqual(button.args.get('icon') == 'CHECKMARK', i < furthest and not blocked[i],
                                 'check mark: ' + about)
                # AMBIGUOUS: the current step is itself "unreachable" when an earlier one became incomplete. Whether its
                # own button is disabled then makes no difference to the user, so it is left out.
                if i != current:
                    self.assertEqual(button.enabled, i <= furthest and not any(blocked[:i]), 'enabled: ' + about)

    def test_step_goto_for_all_combinations(self):
        """ARCH 6.8 and 7.3: step_goto moves to exactly the reachable steps, also when a script calls it."""
        self.stand_ins()
        for furthest, *blocked in itertools.product(range(6), *[(False, True)] * 5):
            for i, step_id in enumerate(IDS):
                current = 0 if i else furthest
                if i == current:
                    continue
                self.blocked = {k for k, b in zip(IDS, blocked) if b}
                self.place(IDS[current], furthest)
                with self.subTest(step=step_id, furthest=furthest, blocked=sorted(self.blocked)):
                    if i <= furthest and not any(blocked[:i]):
                        self.go('step_goto', step_id, step=step_id)
                        self.assertEqual(self.wizard.furthest, furthest)
                    else:
                        self.refused('step_goto', step=step_id)

    def test_messages(self):
        """ARCH 7.1, item 3: `runtime.message`, red for errors only, with a dismiss button."""
        self.stand_ins()
        self.assertEqual(self.buttons(self.screen(), 'dismiss_message'), [], 'nothing to dismiss')
        for level in ('INFO', 'WARNING', 'ERROR'):
            with self.subTest(level):
                self.runtime.set_message(level, 'Notable')
                items = self.screen()
                self.assertEqual(items[self.place_of(items, 'Notable')].alert, level == 'ERROR')
                self.assertEqual(len(self.buttons(items, 'dismiss_message')), 1)
                self.assertTrue(self.usable(items, 'dismiss_message'))
                self.assertEqual(self.press('dismiss_message'), {'FINISHED'})
                self.assertEqual(self.runtime.message, ('', ''))
                self.assertNotIn('Notable', screen_text(self.screen()))
        self.assertEqual(self.at, ('SOURCE', 0))

    def test_long_message_is_readable(self):
        """ARCH 7.1, item 3 and rule 8 of section 1: a long message is shown whole, on every step."""
        text = ('The system refused to start the RetoPro engine. See Engine blocked in the user guide. ' * 4).strip()
        self.stand_ins()
        self.runtime.set_message('ERROR', text)
        for step_id in IDS:
            self.place(step_id)
            self.assertIn(text, screen_text(self.screen()))


class Gating(WizardSpec):
    def test_next_is_locked_by_the_current_step(self):
        """PLAN 3 and ARCH 7.1, item 6: Next is locked while the step has a blocker, whose text appears above it."""
        self.stand_ins()
        for i, step_id in enumerate(IDS[:-1]):
            with self.subTest(step_id):
                self.place(step_id)
                self.blocked = {step_id}
                items = self.screen()
                self.assertFalse(self.usable(items, 'step_next'))
                above = self.place_of(items, WORDS[step_id] + 'Locked')
                self.assertLess(above, items.index(self.buttons(items, 'step_next')[0]))
                self.refused('step_next')
                self.blocked = set()
                items = self.screen()
                self.assertTrue(self.usable(items, 'step_next'))
                self.assertNotIn('Locked', screen_text(items))
                self.go('step_next', IDS[i + 1])

    def test_next_needs_only_the_current_step(self):
        """ARCH 7.1, Navigation: "Next needs only an empty blocker of the current step"."""
        self.stand_ins()
        self.blocked = {'SOURCE', 'GENERATE', 'BAKE', 'DONE'}
        self.place('UV')
        self.assertTrue(self.usable(self.screen(), 'step_next'))
        self.go('step_next', 'BAKE')
        self.assertEqual(self.wizard.furthest, 4)

    def test_first_and_last_step(self):
        """PLAN 3: nothing lies before Source or behind Done."""
        self.stand_ins()
        self.assertFalse(self.usable(self.screen(), 'step_back'))
        self.refused('step_back')
        self.place('DONE')
        items = self.screen()
        self.assertFalse(self.usable(items, 'step_next'))
        self.assertTrue(self.usable(items, 'step_back'))
        self.refused('step_next')

    def test_back_always_works(self):
        """PLAN 3 and ARCH 7.1."""
        # AMBIGUOUS: the documents name no condition for Back except a running job, so no blocker may stop it.
        self.stand_ins()
        self.blocked = set(IDS)
        self.place('DONE')
        for step_id in reversed(IDS[:-1]):
            self.assertTrue(self.usable(self.screen(), 'step_back'))
            self.go('step_back', step_id)
        self.assertEqual(self.wizard.furthest, 5, 'going back keeps the furthest step')

    def test_an_earlier_step_became_incomplete(self):
        """ARCH 7.1, Navigation: the panel says which step it is and offers a button to go there."""
        self.stand_ins()
        self.place('BAKE')
        self.assertEqual(self.buttons(self.below(self.screen()), 'step_goto'), [], 'nothing is wrong yet')
        for blocked, first in (({'GENERATE'}, 'GENERATE'), ({'SOURCE'}, 'SOURCE'),
                               # AMBIGUOUS: with several, only the first one can be reached, so that is the one to offer.
                               ({'GENERATE', 'UV'}, 'GENERATE')):
            with self.subTest(blocked=sorted(blocked)):
                self.blocked = blocked
                self.place('BAKE')
                items = self.below(self.screen())
                self.assertIn(WORDS[first], screen_text(items))
                offered = [b for b in self.buttons(items, 'step_goto') if b.props.get('step') == first]
                self.assertTrue(offered and offered[0].enabled, 'no button to go there')
                self.go('step_goto', first, step=first)

    def test_the_whole_path_with_the_real_steps(self):
        """PLAN 3 and 6, ARCH 7.2: Next unlocks step by step, with the documented texts, there and back again. Nothing of
        the user's changes and no file is written."""
        def locked(text):
            items = self.screen()
            self.assertIn(text, screen_text(items))
            self.assertFalse(self.usable(items, 'step_next'))
            self.refused('step_next')
        empty = bpy.data.objects.new('Empty mesh', bpy.data.meshes.new('Empty mesh'))
        bpy.context.scene.collection.objects.link(empty)
        source = assets.to_object('Head', *assets.sphere(3))
        self.use_fake_engine()
        files = os.listdir(self.tmp())
        with self.assert_source_untouched(source), self.assert_preferences_untouched():
            locked('Pick a high-res mesh')
            self.pick_source(empty)
            locked('The mesh has no faces')
            self.pick_source(source)
            self.go('step_next', 'GUIDES')
            self.go('step_next', 'GENERATE')
            locked('Generate a retopology first')
            low = self.make_low(source, quads=200, uv=False)
            self.go('step_next', 'UV')
            self.assertEqual((source.hide_get(), low.hide_get()), (True, False), 'the enter hook of UV did not run')
            locked('The retopo mesh needs UVs')
            low.data.uv_layers.new(name='Mine')
            self.go('step_next', 'BAKE')
            self.assertFalse(source.hide_get(), 'the enter hook of BAKE did not run')
            locked('Bake at least one map')
            self.assertEqual(os.listdir(self.tmp()), files)
            self.make_bake(low)
            files = os.listdir(self.tmp())
            self.go('step_next', 'DONE')
            shown = self.indicator(self.screen())
            self.assertEqual([shown[i].args.get('icon') == 'CHECKMARK' for i in IDS], [True] * 5 + [False])
            for step_id in reversed(IDS[:-1]):
                self.go('step_back', step_id)
                self.screen()
            for step_id in ('DONE', 'GUIDES', 'BAKE', 'SOURCE', 'UV'):
                self.go('step_goto', step_id, step=step_id)
                self.assertTrue(all(b.enabled for b in self.indicator(self.screen()).values()))
            self.assertEqual(self.at, ('UV', 5))
            self.assertEqual(os.listdir(self.tmp()), files)

    def test_the_source_is_deleted_like_a_user_would(self):
        """ARCH 5.3, 7.1, 7.2 and 13 (A1, Verify): the documented text, a way back to Source, and Next locked there."""
        source = assets.to_object('Head', *assets.sphere(2))
        self.pick_source(source)
        self.go('step_next', 'GUIDES')
        self.go('step_next', 'GENERATE')
        self.delete_like_user(source)
        items = self.below(self.screen())
        offered = [b for b in self.buttons(items, 'step_goto') if b.props.get('step') == 'SOURCE']
        self.assertTrue(offered and offered[0].enabled)
        self.go('step_goto', 'SOURCE', step='SOURCE')
        items = self.screen()
        self.assertIn('The source was deleted. Pick a high-res mesh', screen_text(items))
        self.assertFalse(self.usable(items, 'step_next'))
        self.assertEqual([b.enabled for b in list(self.indicator(items).values())[1:]], [False] * 5)
        self.refused('step_goto', step='GENERATE')

    def test_the_retopo_is_deleted_like_a_user_would(self):
        """ARCH 5.3 and 7.1: at Bake without a retopo the panel points to Generate."""
        source = assets.to_object('Head', *assets.sphere(2))
        self.pick_source(source)
        low = self.make_low(source, quads=100)
        self.place('BAKE')
        self.assertEqual(self.buttons(self.below(self.screen()), 'step_goto'), [])
        self.delete_like_user(low)
        items = self.below(self.screen())
        self.assertIn('Generate', screen_text(items))
        offered = [b for b in self.buttons(items, 'step_goto') if b.props.get('step') == 'GENERATE']
        self.assertTrue(offered and offered[0].enabled)
        self.go('step_goto', 'GENERATE', step='GENERATE')
        self.assertFalse(self.usable(self.screen(), 'step_next'))


class Navigation(WizardSpec):
    def setUp(self):
        super().setUp()
        self.stand_ins()

    def test_order_of_the_hooks(self):
        """ARCH 7.1, Navigation: leave(current), set step, raise furthest, enter(new), refresh_stale."""
        self.go('step_next', 'GUIDES')
        self.assertEqual(self.log, [('leave', 'SOURCE', 'SOURCE', 0), ('enter', 'GUIDES', 'GUIDES', 1),
                                    ('stale', 'SOURCE', 'GUIDES', 1), ('stale', 'GUIDES', 'GUIDES', 1)])
        self.log.clear()
        self.go('step_back', 'SOURCE')
        self.assertEqual(self.log[:2], [('leave', 'GUIDES', 'GUIDES', 1), ('enter', 'SOURCE', 'SOURCE', 1)])
        self.place('BAKE')
        self.go('step_goto', 'GUIDES', step='GUIDES')
        self.assertEqual(self.log[:2], [('leave', 'BAKE', 'BAKE', 4), ('enter', 'GUIDES', 'GUIDES', 4)])
        self.assertEqual([entry[:2] for entry in self.log[2:]], [('stale', i) for i in IDS[:5]],
                         'all steps up to furthest are asked, in order')

    def test_jumping_back_and_forth(self):
        """PLAN 3 (completed steps are clickable) and ARCH 13 (A1, Verify): furthest only grows."""
        for step_id in IDS[1:4]:
            self.go('step_next', step_id)
        for name, target, furthest in (('step_goto', 'SOURCE', 3), ('step_goto', 'UV', 3), ('step_back', 'GENERATE', 3),
                                       ('step_goto', 'GUIDES', 3), ('step_next', 'GENERATE', 3), ('step_next', 'UV', 3),
                                       ('step_next', 'BAKE', 4), ('step_goto', 'SOURCE', 4)):
            self.go(name, target, **({'step': target} if name == 'step_goto' else {}))
            self.assertEqual(self.wizard.furthest, furthest)
        self.refused('step_goto', step='DONE')

    def test_going_to_the_current_step(self):
        """ARCH 7.3: the pressed button of the indicator does no harm."""
        # AMBIGUOUS: the documents do not say whether this runs the hooks. Only the position is checked.
        self.place('UV')
        self.press('step_goto', step='UV')
        self.assertEqual(self.at, ('UV', 3))

    def test_a_hook_that_fails_does_not_trap_the_user(self):
        """ARCH 7.1, Navigation: an exception in leave or enter is reported but never traps the user."""
        def fail(_context):
            raise RuntimeError('Kaboom')
        self.replace_step('GUIDES', leave=fail)
        self.replace_step('GENERATE', enter=fail)
        for name, start, target, properties in (
                ('step_next', 'GUIDES', 'GENERATE', {}), ('step_back', 'GUIDES', 'SOURCE', {}),
                ('step_goto', 'GUIDES', 'DONE', {'step': 'DONE'}), ('step_back', 'UV', 'GENERATE', {}),
                ('step_goto', 'BAKE', 'GENERATE', {'step': 'GENERATE'})):
            with self.subTest(name, start=start, target=target):
                self.runtime.clear_message()
                self.place(start, 5)
                with contextlib.redirect_stderr(io.StringIO()):          # an unexpected fault may print a traceback
                    self.press(name, **properties)
                self.assertEqual(self.wizard.step, target)
                # The other half of the navigation still takes place.
                hooks = [entry[:2] for entry in self.log]
                self.assertIn(('leave', start) if start != 'GUIDES' else ('enter', target) if target != 'GENERATE'
                              else ('stale', target), hooks)
                self.assertEqual([h for h in hooks if h[0] == 'stale'], [('stale', i) for i in IDS])
                # AMBIGUOUS: "reported" does not say where. The wizard shows errors through `runtime.message` (7.1, item 3).
                self.assertIn('Kaboom', self.runtime.message[1])
                self.assertIn(self.runtime.message[0], ('WARNING', 'ERROR'))
                self.assertIn('Kaboom', screen_text(self.screen()))

    def test_an_expected_failure_of_a_hook_has_no_traceback(self):
        """ARCH 1, rule 8, and 6.3 (JobError: "expected failure; str() is shown to the user")."""
        # AMBIGUOUS: 7.1 does not tell expected from unexpected exceptions in hooks. Rule 8 is applied as in 6.5.
        error = addon_module('core.job').JobError('The drawing cannot be finished')

        def fail(_context):
            raise error
        self.replace_step('GUIDES', leave=fail)
        self.place('GUIDES')
        console = io.StringIO()
        with contextlib.redirect_stderr(console), contextlib.redirect_stdout(console):
            self.press('step_next')
        self.assertEqual(self.wizard.step, 'GENERATE')
        self.assertIn('The drawing cannot be finished', screen_text(self.screen()))
        self.assertNotIn('Traceback', console.getvalue())

    def test_stale_that_fails_counts_as_nothing(self):
        """ARCH 6.8 and 13 (A1, Verify): a `stale` that raises counts as '' and does not stop the navigation."""
        def fail(_context):
            raise RuntimeError('Kaboom')
        self.replace_step('GUIDES', stale=fail)
        self.notices['GENERATE'] = 'CharlieStale'
        self.place('GUIDES', 2)
        with contextlib.redirect_stderr(io.StringIO()):
            self.go('step_next', 'GENERATE')
        self.assertEqual(self.runtime.stale, {'GENERATE': 'CharlieStale'})
        self.assertNotIn(self.indicator(self.screen())['GUIDES'].args.get('icon'), WARNING_ICONS)

    def test_a_message_of_enter_is_shown(self):
        """ARCH 7.2 and 9.5: `enter` of Bake and Done reports missing map files through `runtime.message`."""
        self.replace_step('DONE', enter=lambda _c: self.runtime.set_message('WARNING', 'Normal map file is missing'))
        self.runtime.set_message('INFO', 'Older')
        self.place('BAKE')
        self.go('step_next', 'DONE')
        self.assertEqual(self.runtime.message, ('WARNING', 'Normal map file is missing'))
        self.assertIn('Normal map file is missing', screen_text(self.screen()))

    def test_out_of_date_result(self):
        """PLAN 3 (Next unlocks once a result exists), ARCH 6.8, 7.1 and 13 (A1, Verify): after a change of the guides
        Generate gets the warning icon and its notice, and Next stays unlocked."""
        self.place('GENERATE')
        self.go('step_back', 'GUIDES')
        self.assertEqual(self.indicator(self.screen())['GUIDES'].args.get('icon'), 'CHECKMARK')
        self.notices['GENERATE'] = GUIDES_CHANGED                    # the artist draws one more stroke
        self.go('step_next', 'GENERATE')
        items = self.screen()
        self.assertIn(self.indicator(items)['GENERATE'].args.get('icon'), WARNING_ICONS)
        self.assertIn(GUIDES_CHANGED, screen_text(self.below(items)))
        self.assertTrue(self.usable(items, 'step_next'))
        self.go('step_next', 'UV')
        shown = self.indicator(self.screen())
        self.assertIn(shown['GENERATE'].args.get('icon'), WARNING_ICONS, 'the warning replaces the check mark')
        self.assertTrue(shown['GENERATE'].enabled)
        self.notices.clear()                                         # up to date again
        self.go('step_back', 'GENERATE')
        items = self.screen()
        self.assertNotIn(GUIDES_CHANGED, screen_text(items))
        self.assertEqual(self.indicator(items)['GENERATE'].args.get('icon'), 'CHECKMARK')

    def test_every_navigation_refreshes_the_notices(self):
        """ARCH 6.8: `refresh_stale` runs after every navigation, for the steps up to furthest."""
        for name, target, properties in (('step_next', 'BAKE', {}), ('step_back', 'GENERATE', {}),
                                         ('step_goto', 'SOURCE', {'step': 'SOURCE'})):
            with self.subTest(name):
                self.place('UV')
                self.runtime.stale = {'GUIDES': 'Outdated notice'}
                self.notices = {'UV': 'DeltaStale', 'DONE': 'never asked'}
                self.go(name, target, **properties)
                self.assertEqual(self.runtime.stale, {'UV': 'DeltaStale'})

    def test_invalidation(self):
        """ARCH 6.8 and 13 (A1, Verify): a new result locks the steps behind it until Next is pressed again."""
        steps = addon_module('core.steps')
        for step_id in IDS:
            i = IDS.index(step_id)
            with self.subTest(step_id):
                self.place(step_id, 5)
                steps.invalidate_after(bpy.context, step_id)
                shown = self.indicator(self.screen())
                self.assertEqual([shown[k].enabled for k in IDS if k != step_id],
                                 [n < i for n in range(6) if n != i])
                self.assertEqual([shown[k].args.get('icon') == 'CHECKMARK' for k in IDS], [n < i for n in range(6)])
                for later in IDS[i + 1:]:
                    self.refused('step_goto', step=later)
                if i < 5:
                    self.go('step_next', IDS[i + 1])
                    self.assertEqual(self.wizard.furthest, i + 1)

    def test_a_result_is_replaced_while_a_later_step_is_open(self):
        """ARCH 6.8: `invalidate_after` can put furthest before the open step. The screen draws, and one can go on."""
        self.place('BAKE')
        addon_module('core.steps').invalidate_after(bpy.context, 'SOURCE')
        self.assertEqual(self.at, ('BAKE', 0))
        self.assertTrue(self.indicator(self.screen())['BAKE'].args.get('depress'))
        self.go('step_goto', 'SOURCE', step='SOURCE')
        self.assertEqual(self.wizard.furthest, 0)
        self.go('step_next', 'GUIDES')
        self.assertEqual(self.wizard.furthest, 1)


class PickingAnotherSource(WizardSpec):
    def test_later_steps_are_locked(self):
        """ARCH 6.8 and 9.1: a new source has to go through the steps again."""
        first, second = (assets.to_object(n, *assets.sphere(2)) for n in ('First', 'Second'))
        self.pick_source(first)
        self.make_low(first, quads=100)
        self.place('SOURCE', 4)
        self.assertTrue(self.indicator(self.screen())['BAKE'].enabled)
        self.pick_source(second)
        self.assertEqual([b.enabled for b in list(self.indicator(self.screen()).values())[1:]], [False] * 5)
        self.refused('step_goto', step='GENERATE')
        self.go('step_next', 'GUIDES')


class Jobs(WizardSpec):
    def test_every_job_on_every_step(self):
        """ARCH 7.1, item 5, and PLAN 3: progress bar with the job's message, elapsed seconds and Cancel. The rest of
        the screen is disabled, and only the wizard draws the bar."""
        self.stand_ins()
        for step_id, kind in itertools.product(IDS, ('generate', 'bake')):
            with self.subTest(step_id, kind=kind), self.running_job(kind):
                self.place(step_id, 5)
                items = self.screen()
                bars = [i for i in items if i.call == 'progress']
                self.assertEqual(len(bars), 1)
                self.assertAlmostEqual(bars[0].args.get('factor'), .42, places=5)
                self.assertIn('Solving frame field', screen_text(items))
                self.assertRegex(screen_text(items), r'(?<!\d)37(?!\d)', 'elapsed seconds')
                self.assertEqual(len(self.buttons(items, 'cancel_job')), 1)
                self.assertTrue(self.usable(items, 'cancel_job'))
                self.assertFalse(items[self.place_of(items, WORDS[step_id] + 'Content')].enabled)
                for name in NAVIGATION:
                    self.assertFalse(self.usable(items, name), f'{name} is usable during a job')
        items = self.screen()
        self.assertEqual([i for i in items if i.call == 'progress'], [])
        self.assertEqual(self.buttons(items, 'cancel_job'), [])

    def test_progress_and_time_follow_the_job(self):
        """ARCH 7.1, item 5, for the first and the last moment of a job."""
        self.stand_ins()
        with self.running_job(progress=0.0, message='', elapsed=0.0) as job:
            for progress, message, elapsed in ((0.0, '', 0.0), (.5, 'Extracting quads', 8.9), (1.0, 'Writing', 59.0)):
                job.progress, job.message, job.elapsed = progress, message, elapsed
                items = self.screen()
                bar = next(i for i in items if i.call == 'progress')
                self.assertAlmostEqual(bar.args.get('factor'), progress, places=5)
                self.assertIn(message, screen_text(items))

    def test_no_navigation_during_a_job(self):
        """ARCH 7.1, Navigation: "No navigation while a job runs"."""
        self.stand_ins()
        self.place('GENERATE', 5)
        with self.running_job():
            self.refused('step_next')
            self.refused('step_back')
            for step_id in ('SOURCE', 'DONE'):
                self.refused('step_goto', step=step_id)
        self.go('step_next', 'UV')

    def test_the_way_back_is_closed_during_a_job(self):
        """ARCH 7.1: the button to an incomplete earlier step is navigation as well."""
        self.stand_ins()
        self.place('BAKE')
        self.blocked = {'GENERATE'}
        with self.running_job('bake'):
            items = self.screen()
            self.assertFalse(bpy.ops.retopro.step_goto.poll() and any(
                b.enabled for b in self.buttons(self.below(items), 'step_goto')))
            self.refused('step_goto', step='GENERATE')


class RealJob(WizardSpec):
    """The panel around a real child process, driven by stand-in events."""

    def setUp(self):
        super().setUp()
        os.environ.pop('RETOPRO_KEEP_JOBS', None)
        self.stand_ins()
        self.pick_source(assets.to_object('Head', *assets.sphere(2)))
        self.place('GENERATE')
        cls = job_operator_class()
        bpy.utils.register_class(cls)
        self.addCleanup(bpy.utils.unregister_class, cls)

    def is_running(self, _op):
        return self.runtime.active.job.progress > .05

    def after(self, level, text):
        """No job on the screen, its last word shown, and the wizard usable again."""
        items = self.screen()
        self.assertEqual([i for i in items if i.call == 'progress'] + self.buttons(items, 'cancel_job'), [])
        self.assertEqual(self.runtime.message[0], level)
        self.assertIn(text, screen_text(items))
        self.assertIn(self.runtime.message[1], screen_text(items))
        self.assertEqual(any(i.alert and text in i.text for i in items), level == 'ERROR')
        self.assertTrue(items[self.place_of(items, 'CharlieContent')].enabled)
        self.go('step_next', 'UV')

    def test_cancel_button_with_the_slow_engine(self):
        """ARCH 13 (A1, Verify) and PLAN 3: job display and Cancel with the slow fake engine; Esc does the same."""
        self.use_fake_engine('slow')
        for how in ('button', 'ESC'):
            with self.subTest(how):
                self.place('GENERATE')
                seen = []

                def look(_op):
                    items = self.screen()
                    job = self.runtime.active.job
                    bar = next(i for i in items if i.call == 'progress')
                    seen.append(bar.args['factor'])
                    self.assertAlmostEqual(bar.args['factor'], job.progress, places=5)
                    self.assertIn(job.message, screen_text(items))
                    self.assertTrue(self.usable(items, 'cancel_job'))
                    self.refused('step_next')
                    if how == 'button':
                        self.assertEqual(self.press('cancel_job'), {'FINISHED'})
                events = [self.is_running, look] + (['ESC'] if how == 'ESC' else [])
                self.assertEqual(self.run_modal('retopro.spec_job', events), {'CANCELLED'})
                self.assertEqual(len(seen), 1)
                self.assertIsNone(self.runtime.active)
                self.assertEqual(self.at, ('GENERATE', 2))
                self.after('INFO', 'cancelled')

    def test_a_finished_job_waits_for_object_mode(self):
        """ARCH 6.5 and 13 (A1, Verify): the panel shows the full bar, what to do, and Cancel, also in Edit Mode."""
        other = assets.to_object('Other', *assets.cube(2))

        def edit(_op):
            bpy.context.view_layer.objects.active = other
            bpy.ops.object.mode_set(mode='EDIT')

        def waiting(_op):
            job = self.runtime.active.job
            return job.state == 'DONE' and job.message.startswith('Leave')

        def look(_op):
            items = self.screen()
            self.assertEqual(next(i for i in items if i.call == 'progress').args['factor'], 1.0)
            self.assertIn('Leave Edit Mode to receive the result', screen_text(items))
            self.assertTrue(self.usable(items, 'cancel_job'))
            self.refused('step_next')
            self.refused('step_back')

        def back(_op):
            bpy.ops.object.mode_set(mode='OBJECT')
        self.use_fake_engine()
        self.assertEqual(self.run_modal('retopro.spec_job', [edit, waiting, look, back]), {'FINISHED'})
        self.after('INFO', 'Everything imported')
        self.place('GENERATE')

        def cancel(_op):
            self.press('cancel_job')
        self.assertEqual(self.run_modal('retopro.spec_job', [edit, waiting, cancel]), {'CANCELLED'})
        bpy.ops.object.mode_set(mode='OBJECT')
        self.after('INFO', 'cancelled')

    def test_a_failed_job(self):
        """PLAN 4 (a crash becomes an error message) and ARCH 7.1, item 3: red text, no traceback, wizard usable."""
        self.use_fake_engine('error')
        self.assertEqual(self.run_modal('retopro.spec_job'), {'CANCELLED'})
        self.assertNotIn('Traceback', self.runtime.message[1])
        self.after('ERROR', 'No solve')


class Drawing(WizardSpec):
    def around_draw(self, function):
        """Let `function(original, panel, context)` replace the panel's draw until the end of the test."""
        cls = bpy.types.RETOPRO_PT_wizard
        original = cls.draw
        patch = mock.patch.object(cls, 'draw', lambda panel, context: function(original, panel, context))
        patch.start()
        self.addCleanup(patch.stop)

    def scenes(self):
        """(name, function) for the states of the scene, each building on the one before."""
        def pick():
            self.source = assets.to_object('Head', *assets.sphere(3))
            self.pick_source(self.source)

        def generate():
            self.low = self.make_low(self.source, quads=200, uv=False)

        def edit():
            bpy.context.view_layer.objects.active = self.source
            bpy.ops.object.mode_set(mode='EDIT')

        def leave_and_delete():
            bpy.ops.object.mode_set(mode='OBJECT')
            self.delete_like_user(self.low)
        return (('nothing', lambda: None), ('source', pick), ('retopo', generate),
                ('UVs', lambda: self.low.data.uv_layers.new(name='Mine')), ('maps', lambda: self.make_bake(self.low)),
                ('Edit Mode', edit), ('retopo deleted', leave_and_delete),
                ('source deleted', lambda: self.delete_like_user(self.source)))

    def test_all_states_draw(self):
        """ARCH 13 (A1, Done): all states draw through the checking layout, and nothing is written during draw."""
        for name, prepare in self.scenes():
            prepare()
            for step_id, busy, level, stale in itertools.product(IDS, (False, True), ('', 'ERROR'), (False, True)):
                with self.subTest(name, step=step_id, job=busy, message=level, stale=stale):
                    self.place(step_id, 5)
                    self.runtime.message = (level, 'Notable' if level else '')
                    self.runtime.stale = {i: GUIDES_CHANGED for i in IDS} if stale else {}
                    with self.running_job() if busy else contextlib.nullcontext():
                        items = self.screen()
                    self.indicator(items)
                    self.assertTrue(self.buttons(items, 'step_back') or step_id == 'SOURCE')
                    self.assertTrue(self.buttons(items, 'step_next') or step_id == 'DONE')
                    self.assertEqual(GUIDES_CHANGED in screen_text(items), stale)

    def test_draw_touches_no_file_process_or_fingerprint(self):
        """ARCH 7.1: no file access (not even "does it exist"), no process start, no fingerprints during draw."""
        calls = []
        bridge, client = addon_module('core.mesh_bridge'), addon_module('core.engine_client')
        watched = [('builtins.open', open), *[(f'os.{n}', getattr(os, n)) for n in ('stat', 'listdir', 'scandir')],
                   *[(f'os.path.{n}', getattr(os.path, n)) for n in ('exists', 'isfile', 'isdir')],
                   ('subprocess.Popen', subprocess.Popen), (f'{bridge.__name__}.fingerprint', bridge.fingerprint),
                   (f'{client.__name__}.probe_engine', client.probe_engine)]

        def watch(original, panel, context):
            with contextlib.ExitStack() as stack:
                for name, function in watched:
                    def spy(*args, _name=name, _function=function, **kwargs):
                        calls.append((_name, args[:1]))
                        return _function(*args, **kwargs)
                    stack.enter_context(mock.patch(name, spy))
                original(panel, context)
        self.around_draw(watch)
        for name, prepare in self.scenes():
            prepare()
            for step_id in IDS:
                self.place(step_id, 5)
                self.screen()
                self.assertEqual(calls, [], f'{step_id} with {name}')

    def test_draw_takes_less_than_two_milliseconds(self):
        """ARCH 7.1: draw and blocker together stay under 2 ms, however large the sculpt is."""
        source = assets.to_object('Head', *assets.sphere(7))                 # 327680 triangles
        self.pick_source(source)
        self.make_bake(self.make_low(source, quads=2000))
        best = {}

        def measure(original, panel, context):
            panel.layout = _NullLayout()                                     # Blender's own cost is not ours
            began = time.perf_counter()
            original(panel, context)
            step = context.scene.retopro.wizard.step
            best[step] = min(best.get(step, 9), time.perf_counter() - began)
        self.around_draw(measure)
        for step_id in IDS:
            self.place(step_id, 5)
            for _ in range(20):                                              # the best run: other processes interfere
                self.draw_wizard()
        self.assertEqual(sorted(best), sorted(IDS))
        for step_id, seconds in best.items():
            self.assertLess(seconds, .002, step_id)
