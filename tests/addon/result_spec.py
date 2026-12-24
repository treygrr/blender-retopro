# SPDX-License-Identifier: GPL-3.0-or-later
"""Independent specification tests for the "result" package, screen 6 (work package A7).

    tools/run-tests.sh --own result addon/result_spec

Written from the documents alone (PLAN sections 3 and 6, ARCHITECTURE sections 4 to 7, 9.5, 9.6 and 13), without looking at
the implementation. The name does not start with test_ on purpose: the addon suite does not pick this file up. A comment
that starts with "AMBIGUOUS:" marks a reading that the documents do not settle."""
from __future__ import annotations

import contextlib
import itertools
import json
import os
import re
import statistics
import subprocess
import time
import types
import urllib.parse
import webbrowser
from unittest import mock

import bpy
import numpy as np

import assets
import harness
from harness import RetoProTest, addon_module, screen_text

MODES = ('NORMAL', 'DISPLACEMENT', 'PLAIN')
KINDS = ('NORMAL', 'HEIGHT', 'AO', 'COLOR')
WORDS = {'NORMAL': r'normal', 'HEIGHT': r'height', 'AO': r'\bao\b|ambient occlusion', 'COLOR': r'colou?r'}
MODIFIER = 'RetoPro Preview Subdivision'       # ARCHITECTURE section 4
MATERIAL_KEY = 'retopro_preview'               # ARCHITECTURE section 4
FACE_LIMIT = 2_000_000                         # ARCHITECTURE section 9.6


# -- reading a node tree ---------------------------------------------------------------------------------------------

def upstream(socket) -> list:
    """All nodes whose output reaches this input."""
    found, todo = [], [socket]
    while todo:
        for link in todo.pop().links:
            if link.is_muted or not link.is_valid or link.from_node in found:
                continue
            found.append(link.from_node)
            todo.extend(link.from_node.inputs)
    return found


def path_of(image) -> str:
    return os.path.realpath(bpy.path.abspath(image.filepath, library=image.library))


def multiplies(node) -> bool:
    if node.type in ('MIX', 'MIX_RGB'):
        factor = next(s for s in node.inputs if s.enabled and s.name in ('Factor', 'Fac'))
        return node.blend_type == 'MULTIPLY' and (factor.is_linked or factor.default_value == 1.0)
    return node.type in ('VECT_MATH', 'MATH') and node.operation == 'MULTIPLY'


def write_image(path: str, pixels: np.ndarray, depth: str = 'float') -> None:
    """`pixels` (height, width, channels), first row at the bottom as in Blender."""
    import OpenImageIO as oiio
    out = oiio.ImageOutput.create(path)
    spec = oiio.ImageSpec(pixels.shape[1], pixels.shape[0], pixels.shape[2], depth)
    if not (out and out.open(path, spec) and out.write_image(np.ascontiguousarray(pixels[::-1], np.float32))
            and out.close()):
        raise OSError(f'cannot write {path}')


class _Through:
    """Reads through to `target`, except for the given replacements."""

    def __init__(self, target, **replaced):
        self.__dict__.update(replaced, _target=target)

    def __getattr__(self, name):
        return getattr(self._target, name)


class _NullLayout:
    """A layout that costs next to nothing, for measuring draw()."""

    def __getattr__(self, name):
        return self

    def __call__(self, *args, **kwargs):
        return self

    def __setattr__(self, name, value):
        pass


# -- base ------------------------------------------------------------------------------------------------------------

class ResultTest(RetoProTest):
    """A small source with a finished retopo, on the way to screen 6."""

    def setUp(self):
        super().setUp()
        self.scene_api = addon_module('core.scene')
        self.bake_api = addon_module('bake.api')
        self.STEP = addon_module('result.step').STEP
        # A fault that stacks modifiers or ignores the limit multiplies the faces by 4^level each time, until Blender
        # aborts for lack of memory. Low levels turn that into a failed test. LevelTest sets its own.
        self.settings.result.displacement_levels = 1

    # -- scene --

    def small(self, name: str = 'Head', quads: int = 150, pick: bool = True):
        """(source, low): a sphere of 1280 triangles and its retopo."""
        source = assets.to_object(name, *assets.sphere(3))
        if pick:
            self.pick_source(source)
        return source, self.make_low(source, quads)

    def finished(self, maps=KINDS):
        source, low = self.small()
        self.make_bake(low, maps)
        return source, low

    def grid_low(self, columns: int, rows: int):
        """A retopo with exactly columns * rows quads: the documented level limit is about exact numbers."""
        source = assets.to_object('Plate', *assets.cube(2))
        self.pick_source(source)
        x, y = np.meshgrid(np.linspace(-1, 1, columns + 1), np.linspace(-1, 1, rows + 1))
        co = np.stack([x.ravel(), y.ravel(), np.ones(x.size)], 1).astype(np.float32)
        i, j = (a.ravel() for a in np.meshgrid(np.arange(columns), np.arange(rows)))
        a = i + j * (columns + 1)
        corners = np.stack([a, a + 1, a + columns + 2, a + columns + 1], 1).ravel().astype(np.int32)
        bridge = addon_module('core.mesh_bridge')
        me = bridge.build_mesh('Plate_retopo', co, corners, np.arange(0, corners.size + 1, 4, dtype=np.int32),
                               bridge.rigid_matrix(source))
        me.uv_layers.new(name='RetoProUV').data.foreach_set('uv', (co[corners, :2] / 2 + .5).ravel())
        low = bpy.data.objects.new(me.name, me)
        self.scene_api.link_beside(self.ctx, low, source)
        low.retopro.role, low.retopro.source = 'LOW', source
        low.retopro.uv_layer, low.retopro.uv_origin = 'RetoProUV', 'AUTO'
        self.scene_api.set_link(self.ctx, source, low=low)
        self.assertEqual(len(low.data.polygons), columns * rows)
        return low

    def edit_manifest(self, low, change) -> None:
        """What another bake would leave behind: `change` gets the manifest and modifies it."""
        manifest = json.loads(low.retopro.bake_json)
        change(manifest)
        low.retopro.bake_json = json.dumps(manifest)

    def keep_maps(self, low, kinds) -> None:
        full = self.full_manifest
        low.retopro.bake_json = json.dumps({**full, 'maps': {k: full['maps'][k] for k in kinds}}) if kinds else ''

    @staticmethod
    def duplicate(obj, name: str):
        """Shift-D: copies `role` and `source` as well. The name sorts first, to catch lookups by name or role."""
        copy = obj.copy()
        copy.data = obj.data.copy()
        copy.name = name
        bpy.context.scene.collection.objects.link(copy)
        return copy

    def exists(self, name: str) -> bool:
        return name in self.ctx.scene.objects

    # -- navigation and operators --

    def enter(self) -> None:
        wizard = self.settings.wizard
        wizard.step, wizard.furthest = 'DONE', 5
        self.STEP.enter(self.ctx)

    def attempt(self, operator, **properties) -> tuple[set, str]:
        """Run an operator that may refuse. An expected failure is a message, never a traceback (ARCHITECTURE 1.8)."""
        try:
            return set(operator(**properties)), ''
        except RuntimeError as ex:
            self.assertNotIn('Traceback', str(ex))
            self.assertNotIn('Internal error', str(ex))
            return {'CANCELLED'}, str(ex)

    def preview(self, mode: str) -> None:
        """Switch the mode by the property and the operator together, whichever of them the package listens to."""
        self.settings.result.preview_mode = mode
        result, text = self.attempt(bpy.ops.retopro.result_preview, mode=mode)
        self.assertEqual(result, {'FINISHED'}, f'retopro.result_preview(mode={mode!r}) did not work: {text}')

    # -- what the preview shows --

    def material(self, low):
        return next((s.material for s in low.material_slots if s.material and MATERIAL_KEY in s.material), None)

    def effects(self, low) -> types.SimpleNamespace:
        """What the preview of `low` shows, read from the links of its material."""
        material = self.material(low)
        self.assertIsNotNone(material, f'{low.name} has no preview material')
        output = material.node_tree.get_output_node('ALL')
        self.assertIsNotNone(output, 'the preview material has no output node')
        surface = upstream(output.inputs['Surface'])
        shader = next((n for n in surface if n.type == 'BSDF_PRINCIPLED'), None)
        self.assertIsNotNone(shader, 'no Principled shader reaches the output')
        by_path = {os.path.realpath(self.bake_api.map_info(self.ctx, k)['file']): k
                   for k in (self.bake_api.last_bake(self.ctx) or {'maps': ()})['maps']}

        def kinds(socket):
            return {by_path.get(path_of(n.image), n.image.name) for n in upstream(socket)
                    if n.type == 'TEX_IMAGE' and n.image}
        return types.SimpleNamespace(
            material=material, output=output, shader=shader,
            base=kinds(shader.inputs['Base Color']), normal=kinds(shader.inputs['Normal']),
            has_normal=shader.inputs['Normal'].is_linked,
            displacement=kinds(output.inputs['Displacement']), has_displacement=output.inputs['Displacement'].is_linked,
            modifiers=[m for m in low.modifiers if m.name.startswith(MODIFIER)])

    def node(self, socket, kind: str):
        found = [n for n in upstream(socket) if n.type == kind]
        self.assertEqual(len(found), 1, f'{kind} nodes before {socket.name}')
        return found[0]

    def object_state(self, low) -> dict[str, str]:
        """Everything on the object that is not the preview."""
        state = {
            'name': low.name, 'data': low.data.name, 'parent': repr(low.parent),
            'matrix': repr([tuple(r) for r in low.matrix_world]),
            'mesh': addon_module('core.mesh_bridge').mesh_hash(low),
            'uv': repr([(u.name, u.active, u.active_render) for u in low.data.uv_layers]),
            'groups': repr([g.name for g in low.vertex_groups]),
            'collections': repr([c.name for c in low.users_collection]),
            'display': repr((low.display_type, low.show_in_front, low.show_wire, low.hide_get(), low.hide_render)),
            'modifiers': repr([(m.name, m.type) for m in low.modifiers if m.name != MODIFIER])}
        for modifier in low.modifiers:
            if modifier.name != MODIFIER:
                state.update(harness.dump(modifier, path=modifier.name, depth=2,
                                          skip=lambda p, _: p.endswith(('.execution_time', '.is_active'))))
        state.update(harness.dump(low.retopro, path='retopro'))
        return state

    @staticmethod
    def shadings() -> list[str]:
        return [a.spaces.active.shading.type for s in bpy.data.screens for a in s.areas if a.type == 'VIEW_3D']


# -- interface -------------------------------------------------------------------------------------------------------

class InterfaceTest(ResultTest):
    def test_settings_table(self):
        """ARCHITECTURE 5.1, table `.result`: names, types, defaults, ranges."""
        rna = self.settings.result.bl_rna.properties
        self.assertEqual([i.identifier for i in rna['preview_mode'].enum_items], list(MODES))
        self.assertEqual(rna['preview_mode'].default, 'NORMAL')
        for name in ('use_color', 'use_ao'):
            self.assertEqual((rna[name].type, rna[name].default), ('BOOLEAN', True), name)
        levels = rna['displacement_levels']
        self.assertEqual((levels.type, levels.default, levels.hard_min, levels.hard_max), ('INT', 4, 0, 6))

    def test_settings_class_is_exported(self):
        """ARCHITECTURE 5.1: the PropertyGroup of each table is exported by props.py as `SettingsPG`."""
        self.assertTrue(issubclass(addon_module('result.props').SettingsPG, bpy.types.PropertyGroup))
        self.assertIsInstance(self.settings.result, addon_module('result.props').SettingsPG)

    def test_operators(self):
        """ARCHITECTURE 7.3 and section 4: `result_preview(mode)`, `open_output_folder`, `start_over(delete_results=False)`,
        classes named RETOPRO_OT_*."""
        for name in ('result_preview', 'open_output_folder', 'start_over'):
            self.assertTrue(hasattr(bpy.types, f'RETOPRO_OT_{name}'), name)
        mode = bpy.ops.retopro.result_preview.get_rna_type().properties['mode']
        self.assertEqual({i.identifier for i in mode.enum_items}, set(MODES))
        flag = bpy.ops.retopro.start_over.get_rna_type().properties['delete_results']
        self.assertEqual((flag.type, flag.default), ('BOOLEAN', False))

    def test_step_definition(self):
        """ARCHITECTURE 6.8: `step.STEP` is the sixth StepDef, with id DONE."""
        steps = addon_module('core.steps')
        self.assertIsInstance(self.STEP, steps.StepDef)
        self.assertIs(steps.steps()[5], self.STEP)
        self.assertEqual((self.STEP.id, steps.index('DONE')), ('DONE', 5))
        self.assertTrue(self.STEP.label and self.STEP.title and self.STEP.hint)

    def test_blocker_and_stale_are_always_empty(self):
        """ARCHITECTURE 7.2 (blocker of DONE: empty) and 6.8 (stale of "the others": always '')."""
        def check(situation):
            self.assertEqual((self.STEP.blocker(self.ctx), self.STEP.stale(self.ctx)), ('', ''), situation)
        check('nothing picked')
        source, low = self.finished()
        check('finished')
        low.data.vertices[0].co.x += .5
        source.data.vertices[0].co.x += .5
        self.edit_manifest(low, lambda m: m.update(low_key='old', source_key='old'))
        check('the bake is out of date')
        self.delete_like_user(low)
        check('low deleted')
        self.delete_like_user(source)
        check('source deleted')


# -- the screen ------------------------------------------------------------------------------------------------------

class ScreenTest(ResultTest):
    def items(self) -> list:
        """The content of the step itself, without the frame of the wizard."""
        log: list = []
        window = self.ctx.window_manager.windows[0]
        area = next(a for a in window.screen.areas if a.type == 'VIEW_3D')
        region = next(r for r in area.regions if r.type == 'UI')
        with bpy.context.temp_override(window=window, area=area, region=region):
            self.STEP.draw(harness.FakeLayout(log), bpy.context)
        return harness.collect(log)

    def test_controls_of_the_screen(self):
        """PLAN 3, screen 6, and ARCHITECTURE 7.2 DONE: mode switch, open output folder, Start Over."""
        self.finished()
        self.enter()
        items = self.draw_wizard()
        offered = {i.props.get('mode') for i in items if i.what == 'retopro.result_preview'}
        offered |= {i.args.get('value') for i in items if i.call == 'prop_enum' and i.what == 'preview_mode'}
        if any(i.call == 'prop' and i.what == 'preview_mode' for i in items):
            offered |= set(MODES)
        self.assertLessEqual(set(MODES), offered, 'modes that can be chosen')
        for operator in ('retopro.open_output_folder', 'retopro.start_over'):
            self.assertTrue([i for i in items if i.what == operator and i.enabled], operator)
        self.assertIn('Start Over', screen_text(items))
        self.assertRegex(screen_text(items), r'Open (Output )?Folder')

    def test_map_list(self):
        """ARCHITECTURE 7.2 DONE: "map list". Every finished map is named."""
        _source, low = self.small()
        self.make_bake(low)
        self.full_manifest = self.make_bake(low, KINDS)
        self.enter()
        for kinds in (KINDS, ('NORMAL',), ('AO', 'COLOR')):
            self.keep_maps(low, kinds)
            text = screen_text(i for i in self.items() if i.what not in ('preview_mode', 'retopro.result_preview'))
            for kind in kinds:
                self.assertRegex(text.lower(), WORDS[kind], f'{kind} of {kinds}')

    def test_draws_in_every_state(self):
        """ARCHITECTURE 7.1: the panel draws whatever has happened to the objects, the maps and the folder."""
        self.settings.wizard.step, self.settings.wizard.furthest = 'DONE', 5
        self.draw_wizard()
        source, low = self.finished()
        self.enter()
        for mode in MODES:
            self.settings.result.preview_mode = mode
            self.assertIn('Start Over', screen_text(self.draw_wizard()), mode)
        for name in os.listdir(self.tmp('maps')):
            os.remove(self.tmp(os.path.join('maps', name)))
        os.rmdir(self.tmp('maps'))
        self.assertIn('Start Over', screen_text(self.draw_wizard()), 'the output folder is gone')
        low.retopro.bake_json = '{"schema": 1, "maps"'
        self.assertIn('Start Over', screen_text(self.draw_wizard()), 'the manifest is damaged')
        self.delete_like_user(low)
        self.assertIn('Start Over', screen_text(self.draw_wizard()), 'the low was deleted')
        self.delete_like_user(source)
        self.assertIn('Start Over', screen_text(self.draw_wizard()), 'the source was deleted')

    def test_draw_writes_nothing(self):
        """ARCHITECTURE 7.1: no writes to Blender data in draw or blocker, whatever mode is chosen."""
        _source, low = self.finished()
        self.enter()

        def state():
            return (self.object_state(low), [m.name for m in low.modifiers], self.shadings(), self.runtime.message,
                    {name: len(getattr(bpy.data, name)) for name in ('materials', 'images', 'objects', 'meshes')},
                    [(m.name, len(m.node_tree.nodes), len(m.node_tree.links)) for m in bpy.data.materials if m.node_tree])
        for mode in MODES:
            self.settings.result.preview_mode = mode
            before = state()
            self.draw_wizard()
            self.STEP.blocker(self.ctx)
            self.assertEqual(state(), before, mode)

    def test_draw_touches_no_files(self):
        """ARCHITECTURE 7.1: "no file access (not even 'does it exist'), no process start, no fingerprints"."""
        self.finished()
        self.enter()
        touched, folder = [], self.tmp()

        def watch(name, real):
            def call(path='.', *args, **kwargs):
                if isinstance(path, (str, bytes)) and os.fsdecode(path).startswith(folder):
                    touched.append((name, path))
                return real(path, *args, **kwargs)
            return call
        bridge = addon_module('core.mesh_bridge')
        with contextlib.ExitStack() as stack:
            for target, name in ((os, 'stat'), (os, 'lstat'), (os, 'listdir'), (os, 'scandir'), (os, 'access')):
                stack.enter_context(mock.patch.object(target, name, watch(name, getattr(target, name))))
            stack.enter_context(mock.patch('builtins.open', watch('open', open)))
            process = stack.enter_context(mock.patch.object(subprocess, 'Popen'))
            fingerprint = stack.enter_context(mock.patch.object(bridge, 'fingerprint', return_value=''))
            for mode in MODES:
                self.settings.result.preview_mode = mode
                touched.clear()                # changing the mode may work, drawing may not
                fingerprint.reset_mock()
                self.items()
                self.STEP.blocker(self.ctx)
                self.assertEqual(touched, [], mode)
                fingerprint.assert_not_called()
            process.assert_not_called()

    def test_draw_is_fast(self):
        """ARCHITECTURE 7.1: draw and blocker take under 2 ms, also for a retopo of 100000 quads."""
        low = self.grid_low(250, 400)
        self.make_bake(low, KINDS)
        self.settings.wizard.step = 'DONE'
        layout, times = _NullLayout(), []
        for _ in range(50):
            start = time.perf_counter()
            self.STEP.draw(layout, self.ctx)
            self.STEP.blocker(self.ctx)
            times.append(time.perf_counter() - start)
        self.assertLess(statistics.median(times), .002)

    def test_mode_switch_as_the_user_does_it(self):
        """PLAN 3, screen 6: "preview material with a mode switch". Uses only what the screen offers."""
        # AMBIGUOUS: the documents do not say whether the property alone switches the preview or a button must follow. Both
        # pass: the property is set when it is drawn, then the button is pressed when there is one.
        _source, low = self.finished()
        self.enter()
        for mode in ('DISPLACEMENT', 'PLAIN', 'NORMAL'):
            if any(i.call in ('prop', 'prop_enum') and i.what == 'preview_mode' for i in self.draw_wizard()):
                self.settings.result.preview_mode = mode
            buttons = [i for i in self.draw_wizard() if i.what == 'retopro.result_preview' and i.enabled]
            button = next((b for b in buttons if b.props.get('mode', 'NORMAL') == mode), None)
            if button is not None:
                self.attempt(bpy.ops.retopro.result_preview, **button.props)
            seen = self.effects(low)
            self.assertEqual((seen.has_normal, seen.has_displacement), (mode == 'NORMAL', mode == 'DISPLACEMENT'), mode)

    def test_level_is_shown(self):
        """ARCHITECTURE 9.6: the level that is really used is limited, "and the screen shows it"."""
        for size, level in (((50, 100), 4), ((250, 400), 2)):      # one more than allowed is wanted
            with self.subTest(quads=size[0] * size[1]):
                low = self.grid_low(*size)
                self.make_bake(low, ('HEIGHT',))
                self.settings.result.displacement_levels = level + 1
                self.enter()
                self.preview('DISPLACEMENT')
                shown = ' | '.join(i.text for i in self.items())
                self.assertRegex(shown, rf'(?<![\w.,]){level}(?![\w.,]\d)', f'level {level} is not on the screen')
                self.STEP.leave(self.ctx)


# -- entering and leaving --------------------------------------------------------------------------------------------

class EnterLeaveTest(ResultTest):
    def test_enter_shows_only_the_low(self):
        """ARCHITECTURE 7.2 DONE, `enter`: "low only, PLAIN"; 6.1, table of styles."""
        source, low = self.finished()
        guides = addon_module('guides.api').ensure(self.ctx)
        low.hide_set(True)
        self.enter()
        self.assertEqual((source.hide_get(), low.hide_get(), guides.hide_get()), (True, False, True))
        self.assertEqual((low.display_type, low.show_in_front, low.show_wire), ('TEXTURED', False, False))

    def test_enter_builds_the_preview(self):
        """ARCHITECTURE 7.2 DONE, `enter`: "build the preview"; section 4: material `<low>_preview`, custom property
        `retopro_preview`."""
        _source, low = self.finished()
        self.enter()
        seen = self.effects(low)
        self.assertEqual(seen.material.name, 'Head_retopo_preview')
        self.assertEqual(seen.normal, {'NORMAL'})
        used = {low.material_slots[p.material_index].material for p in low.data.polygons}
        self.assertEqual(used, {seen.material}, 'materials on the faces')

    def test_enter_makes_the_material_visible(self):
        """ARCHITECTURE 6.10 and 7.2: the preview changes the shading of the viewports, `leave` restores it."""
        # AMBIGUOUS: no document names the shading. In Solid shading a node material is invisible, so the preview needs
        # Material Preview or Rendered.
        self.finished()
        self.enter()
        self.assertLessEqual(set(self.shadings()), {'MATERIAL', 'RENDERED'})

    def test_leave_restores_the_shading(self):
        """ARCHITECTURE 7.2 DONE, `leave`: "restore shading"; 6.10: "Both must restore in `leave`"."""
        self.finished()
        for s in bpy.data.screens:
            for area in s.areas:
                if area.type == 'VIEW_3D':
                    area.spaces.active.shading.type = 'WIREFRAME'
        before = self.shadings()
        for mode in MODES:
            self.settings.result.preview_mode = mode
            self.enter()
            self.attempt(bpy.ops.retopro.result_preview, mode=mode)
            self.STEP.leave(self.ctx)
            self.assertEqual(self.shadings(), before, mode)

    def test_leaving_removes_the_modifier_and_coming_back_restores_it(self):
        """ARCHITECTURE 9.6 and 13 A7 Verify: leaving DONE in DISPLACEMENT mode leaves no RetoPro modifier, coming back
        restores it, the material stays on the object."""
        _source, low = self.finished()
        self.enter()
        self.preview('DISPLACEMENT')
        self.assertEqual(len(self.effects(low).modifiers), 1)
        material = self.material(low)
        for _ in range(2):
            self.STEP.leave(self.ctx)
            self.assertEqual([m.name for m in low.modifiers], [])
            self.assertEqual(self.material(low), material)
            self.enter()
            seen = self.effects(low)
            self.assertEqual((len(seen.modifiers), seen.has_displacement, seen.material), (1, True, material))

    def test_through_the_wizard(self):
        """ARCHITECTURE 7.1 navigation with 9.6: Back and Next around DONE in DISPLACEMENT mode; BAKE shows wires."""
        _source, low = self.finished()
        wizard = self.settings.wizard
        wizard.step, wizard.furthest = 'BAKE', 4
        self.assertEqual(bpy.ops.retopro.step_next(), {'FINISHED'})
        self.assertEqual((wizard.step, self.runtime.message), ('DONE', ('', '')))
        self.preview('DISPLACEMENT')
        self.assertEqual(bpy.ops.retopro.step_back(), {'FINISHED'})
        self.assertEqual((wizard.step, len(low.modifiers), low.display_type), ('BAKE', 0, 'WIRE'))
        self.assertEqual(bpy.ops.retopro.step_next(), {'FINISHED'})
        self.assertEqual(len(self.effects(low).modifiers), 1)
        self.assertEqual(low.display_type, 'TEXTURED')

    def test_modifier_after_save_and_reload(self):
        """ARCHITECTURE 9.6 with 5.1: the settings are saved with the file, so leaving works after a reload as well."""
        self.finished()
        self.enter()
        self.preview('DISPLACEMENT')
        path = self.tmp('scene.blend')
        bpy.ops.wm.save_as_mainfile(filepath=path)
        bpy.ops.wm.open_mainfile(filepath=path)
        low = self.scene_api.find_low(self.ctx)
        self.assertEqual(len(self.effects(low).modifiers), 1)
        self.STEP.leave(self.ctx)
        self.assertEqual(len(low.modifiers), 0)
        self.enter()
        self.assertEqual(len(self.effects(low).modifiers), 1)
        self.assertEqual(len([m for m in bpy.data.materials if MATERIAL_KEY in m]), 1)

    def test_missing_files_are_reported(self):
        """ARCHITECTURE 9.5 and 7.2: a map file that is gone sets `runtime.message`, for example "Normal map file is
        missing", and does not lock Done; the other maps still show."""
        _source, low = self.finished()
        self.enter()
        self.assertEqual(self.runtime.message, ('', ''), 'nothing is missing yet')
        for kinds in (('NORMAL',), ('NORMAL', 'HEIGHT')):
            for kind in kinds:
                path = self.bake_api.map_info(self.ctx, kind)['file']
                if os.path.exists(path):
                    os.remove(path)
            self.STEP.leave(self.ctx)
            self.runtime.clear_message()
            self.enter()
            level, text = self.runtime.message
            self.assertIn(level, ('WARNING', 'ERROR'))
            self.assertIn('missing', text.lower())
            for kind in KINDS:
                (self.assertRegex if kind in kinds else self.assertNotRegex)(text.lower(), WORDS[kind])
            self.assertEqual(self.STEP.blocker(self.ctx), '')
            self.assertEqual(self.effects(low).base, {'COLOR', 'AO'})

    def test_missing_file_is_reported_through_the_wizard(self):
        """ARCHITECTURE 9.5 with 7.1: the message survives the navigation and is on the screen."""
        self.finished()
        os.remove(self.bake_api.map_info(self.ctx, 'AO')['file'])
        self.settings.wizard.step, self.settings.wizard.furthest = 'BAKE', 4
        self.assertEqual(bpy.ops.retopro.step_next(), {'FINISHED'})
        self.assertRegex(screen_text(self.draw_wizard()).lower(), rf'({WORDS["AO"]}).*missing')

    def test_missing_file_and_image(self):
        """ARCHITECTURE 9.5 with 13 A7 Done: neither the file nor the image in Blender is left. No exception."""
        _source, low = self.finished()
        entry = self.bake_api.map_info(self.ctx, 'NORMAL')
        bpy.data.images.remove(bpy.data.images[entry['image']])
        os.remove(entry['file'])
        for mode in MODES:
            self.settings.result.preview_mode = mode
            self.enter()
            self.attempt(bpy.ops.retopro.result_preview, mode=mode)
            self.assertIn('COLOR', self.effects(low).base)
            self.STEP.leave(self.ctx)

    def test_hooks_without_objects(self):
        """ARCHITECTURE 5.3 and 1.8: `enter`, `leave` and the preview raise nothing when objects are missing or deleted."""
        def visit(situation):
            materials = len(bpy.data.materials)
            for mode in MODES:
                self.settings.result.preview_mode = mode
                self.enter()
                self.attempt(bpy.ops.retopro.result_preview, mode=mode)
                self.STEP.leave(self.ctx)
            self.assertEqual(len(bpy.data.materials), materials, situation)
        visit('nothing picked')
        source, low = self.finished()
        self.enter()
        self.delete_like_user(low)
        visit('low deleted while its preview was shown')
        self.delete_like_user(source)
        visit('source deleted')


# -- preview material ------------------------------------------------------------------------------------------------

class PreviewTest(ResultTest):
    def test_normal_mode(self):
        """ARCHITECTURE 9.6 NORMAL: Non-Color image -> Normal Map (tangent, uv_map, convention) -> Principled."""
        _source, low = self.finished()
        self.enter()
        self.preview('NORMAL')
        seen = self.effects(low)
        self.assertEqual(seen.normal, {'NORMAL'})
        node = self.node(seen.shader.inputs['Normal'], 'NORMAL_MAP')
        self.assertEqual((node.space, node.uv_map, node.convention), ('TANGENT', 'RetoProUV', 'OPENGL'))
        image = self.node(node.inputs['Color'], 'TEX_IMAGE').image
        self.assertEqual(image.colorspace_settings.name, 'Non-Color')
        self.assertFalse(seen.has_displacement)
        self.assertEqual(seen.modifiers, [])

    def test_convention_from_the_manifest(self):
        """ARCHITECTURE 9.6 NORMAL: "`convention` from the manifest"; contract 13.3."""
        _source, low = self.finished()
        self.enter()
        for convention in ('DIRECTX', 'OPENGL'):
            self.edit_manifest(low, lambda m: m['maps']['NORMAL'].update(convention=convention))
            self.preview('NORMAL')
            node = self.node(self.effects(low).shader.inputs['Normal'], 'NORMAL_MAP')
            self.assertEqual(node.convention, convention)

    def test_displacement_mode(self):
        """ARCHITECTURE 9.6 DISPLACEMENT: Displacement node, `displacement_method`, SIMPLE subdivision, normal unlinked."""
        _source, low = self.finished()
        self.enter()
        self.preview('DISPLACEMENT')
        seen = self.effects(low)
        self.assertEqual(seen.displacement, {'HEIGHT'})
        self.assertFalse(seen.has_normal, 'the normal map must be unlinked')
        self.assertEqual(seen.material.displacement_method, 'DISPLACEMENT')
        self.assertEqual([(m.name, m.type, m.subdivision_type) for m in seen.modifiers], [(MODIFIER, 'SUBSURF', 'SIMPLE')])
        self.assertTrue(seen.modifiers[0].show_viewport)

    def test_height_scale_from_the_manifest(self):
        """ARCHITECTURE 9.6 DISPLACEMENT with contract 13.3: midlevel and scale always come from the manifest."""
        _source, low = self.finished()
        self.enter()
        for midlevel, scale in ((0.0, 1.0), (0.5, 0.25)):
            self.edit_manifest(low, lambda m: m['maps']['HEIGHT'].update(midlevel=midlevel, scale=scale))
            self.preview('DISPLACEMENT')
            node = self.node(self.effects(low).output.inputs['Displacement'], 'DISPLACEMENT')
            self.assertAlmostEqual(node.inputs['Midlevel'].default_value, midlevel, places=6)
            self.assertAlmostEqual(node.inputs['Scale'].default_value, scale, places=6)

    def test_plain_mode(self):
        """ARCHITECTURE 9.6 PLAIN: colour only, neither effect, no modifier."""
        _source, low = self.finished()
        self.enter()
        self.preview('DISPLACEMENT')
        self.preview('PLAIN')
        seen = self.effects(low)
        self.assertEqual((seen.has_normal, seen.has_displacement, seen.modifiers), (False, False, []))
        self.assertIn('COLOR', seen.base)

    def test_never_both_effects(self):
        """PLAN 3 screen 6: "normal map or displacement, not both at once"; ARCHITECTURE 13 A7 Verify. All orders."""
        _source, low = self.finished()
        self.enter()
        for order in itertools.permutations(MODES):
            for mode in order:
                self.preview(mode)
                seen = self.effects(low)
                self.assertEqual((seen.has_normal, seen.has_displacement, len(seen.modifiers)),
                                 (mode == 'NORMAL', mode == 'DISPLACEMENT', int(mode == 'DISPLACEMENT')),
                                 f'{mode} in {order}')

    def test_operator_remembers_the_mode(self):
        """ARCHITECTURE 7.3 and 5.1: `result_preview(mode)` alone is enough for scripts, and the mode is kept in
        `preview_mode`, from which `enter` rebuilds it (9.6)."""
        # AMBIGUOUS: no sentence says that the operator writes `preview_mode`. Without that, coming back to DONE could not
        # restore the mode that was chosen with it.
        _source, low = self.finished()
        self.enter()
        for mode in ('DISPLACEMENT', 'PLAIN', 'NORMAL'):
            result, text = self.attempt(bpy.ops.retopro.result_preview, mode=mode)
            self.assertEqual((result, text), ({'FINISHED'}, ''))
            self.assertEqual(self.settings.result.preview_mode, mode)
            seen = self.effects(low)
            self.assertEqual((seen.has_normal, seen.has_displacement), (mode == 'NORMAL', mode == 'DISPLACEMENT'))

    def test_ao_multiplies_the_base_colour(self):
        """ARCHITECTURE 9.6: "AO multiplies the base colour"."""
        _source, low = self.finished()
        self.enter()
        for mode in ('NORMAL', 'DISPLACEMENT'):
            self.preview(mode)
            seen = self.effects(low)
            self.assertEqual(seen.base, {'COLOR', 'AO'}, mode)
            self.assertTrue(any(multiplies(n) for n in upstream(seen.shader.inputs['Base Color'])), mode)

    def test_ao_in_plain_mode(self):
        """ARCHITECTURE 9.6: "PLAIN: colour only. AO multiplies the base colour"; 5.1: `use_ao` uses the map when it exists."""
        # AMBIGUOUS: "colour only" may also exclude AO. Read here as "no normal and no displacement", because the sentence
        # about AO follows in the same item and `use_ao` has no exception for a mode.
        _source, low = self.finished()
        self.enter()
        self.preview('PLAIN')
        self.assertEqual(self.effects(low).base, {'COLOR', 'AO'})

    def test_colour_and_ao_can_be_switched_off(self):
        """ARCHITECTURE 5.1: `use_color`, `use_ao`: "use the map when it exists"."""
        _source, low = self.finished()
        self.enter()
        for color, ao in itertools.product((True, False), repeat=2):
            self.settings.result.use_color, self.settings.result.use_ao = color, ao
            self.preview('NORMAL')
            wanted = {k for k, on in (('COLOR', color), ('AO', ao)) if on}
            self.assertEqual(self.effects(low).base, wanted)

    def test_colour_spaces(self):
        """Contract 13.3: `sRGB` for COLOR and `Non-Color` for the rest."""
        self.finished()
        self.enter()
        self.preview('NORMAL')
        self.preview('DISPLACEMENT')
        low = self.scene_api.find_low(self.ctx)
        self.effects(low)
        for kind in KINDS:
            entry = self.bake_api.map_info(self.ctx, kind)
            spaces = {i.colorspace_settings.name for i in bpy.data.images if path_of(i) == os.path.realpath(entry['file'])}
            self.assertEqual(spaces, {'sRGB' if kind == 'COLOR' else 'Non-Color'}, kind)

    def test_every_subset_of_maps(self):
        """ARCHITECTURE 13 A7 Done: "all modes work with any subset of maps"."""
        # AMBIGUOUS: what DISPLACEMENT means without a height map is not said. Read as: the preview is built from the maps
        # that exist, without displacement and still without the normal map. The modifier is not checked in that case.
        _source, low = self.small()
        self.full_manifest = self.make_bake(low, KINDS)
        self.settings.result.displacement_levels = 0    # many switches, see setUp
        self.enter()
        wrong = []
        for count in range(1, 5):
            for kinds in itertools.combinations(KINDS, count):
                self.keep_maps(low, kinds)
                for mode in MODES:
                    self.preview(mode)
                    seen = self.effects(low)
                    have = seen.has_normal, seen.has_displacement, seen.base - {'AO'}
                    want = (mode == 'NORMAL' and 'NORMAL' in kinds, mode == 'DISPLACEMENT' and 'HEIGHT' in kinds,
                            {'COLOR'} & set(kinds))
                    if have != want or (mode != 'PLAIN' and ('AO' in seen.base) != ('AO' in kinds)):
                        wrong.append(f'{mode} with {kinds}: normal, displacement, base = {have}, {seen.base}')
        self.assertEqual(wrong, [])

    def test_no_maps_at_all(self):
        """ARCHITECTURE 13 A7 Done, the empty subset: no exception, no effect."""
        _source, low = self.small()
        for mode in MODES:
            self.settings.result.preview_mode = mode
            self.enter()
            self.attempt(bpy.ops.retopro.result_preview, mode=mode)
            if self.material(low) is not None:
                seen = self.effects(low)
                self.assertEqual((seen.has_normal, seen.has_displacement, seen.base), (False, False, set()), mode)
            self.STEP.leave(self.ctx)
            self.assertEqual(len(low.modifiers), 0)

    def test_switching_leaves_nothing_behind(self):
        """ARCHITECTURE 13 A7 Verify: "switching ten times leaves no extra nodes, modifiers or materials"."""
        _source, low = self.finished()
        self.enter()

        def count():
            seen = self.effects(low)
            return (len(seen.material.node_tree.nodes), len(seen.material.node_tree.links), len(low.modifiers),
                    len(low.material_slots), len(bpy.data.materials), len(bpy.data.images), len(bpy.data.node_groups))
        first = {}
        for mode in MODES * 2:                 # the second round, so that nodes made on first use are counted
            self.preview(mode)
            first[mode] = count()
        for i in range(10):
            mode = MODES[i % 3]
            self.preview(mode)
            self.assertEqual(count(), first[mode], f'switch {i + 1}, {mode}')
        for _ in range(3):
            self.STEP.leave(self.ctx)
            self.enter()
        self.assertEqual(count(), first[mode], 'after leaving and entering')

    def test_switching_touches_nothing_else(self):
        """ARCHITECTURE 9.6: switching "adds or removes our modifier and touches nothing else on the object"."""
        source, low = self.finished()
        for kind, name in (('SUBSURF', 'Subdivision'), ('SOLIDIFY', 'Mine')):
            low.modifiers.new(name, kind)
        low.vertex_groups.new(name='Mine')
        low.data.uv_layers.new(name='Mine')
        with self.assert_source_untouched(source):
            self.enter()
            before = self.object_state(low)
            for mode in (*MODES, 'DISPLACEMENT', 'NORMAL'):
                self.preview(mode)
                self.assertEqual(self.object_state(low), before, mode)
            self.preview('DISPLACEMENT')
            self.STEP.leave(self.ctx)
        self.assertEqual([m.name for m in low.modifiers], ['Subdivision', 'Mine'])

    def test_preview_uses_the_baked_uv_map(self):
        """ARCHITECTURE 9.6 (`uv_map` set) and 9.5 (`uv_layer` of the manifest): the maps are read with the UV map that
        they were baked with, also when another one is active."""
        # AMBIGUOUS: 9.6 names the UV map only for the Normal Map node. The image textures need it just as much.
        _source, low = self.small()
        low.data.uv_layers.new(name='Mine').active_render = True
        self.make_bake(low, KINDS)             # reads retopro.uv_layer, which is RetoProUV
        self.enter()
        for mode in ('NORMAL', 'DISPLACEMENT'):
            self.preview(mode)
            seen = self.effects(low)
            textures = [n for n in seen.material.node_tree.nodes if n.type == 'TEX_IMAGE' and n.outputs[0].is_linked]
            self.assertTrue(textures)
            for texture in textures:
                names = {getattr(n, 'uv_map', '') or getattr(n, 'attribute_name', '')
                         for n in upstream(texture.inputs['Vector'])} - {''}
                if not names:
                    names = {u.name for u in low.data.uv_layers if u.active_render}
                self.assertEqual(names, {'RetoProUV'}, f'{texture.image.name} in {mode}')
            if mode == 'NORMAL':
                self.assertEqual(self.node(seen.shader.inputs['Normal'], 'NORMAL_MAP').uv_map, 'RetoProUV')

    def test_follows_a_new_bake(self):
        """ARCHITECTURE 9.5 merging: a map that is baked later appears, one that is dropped disappears."""
        _source, low = self.small()
        self.full_manifest = self.make_bake(low, KINDS)
        self.keep_maps(low, ('NORMAL',))
        self.enter()
        self.assertEqual((self.effects(low).normal, self.effects(low).base), ({'NORMAL'}, set()))
        self.STEP.leave(self.ctx)
        self.keep_maps(low, ('NORMAL', 'COLOR'))
        self.enter()
        self.assertEqual((self.effects(low).normal, self.effects(low).base), ({'NORMAL'}, {'COLOR'}))
        self.STEP.leave(self.ctx)
        self.keep_maps(low, ('COLOR',))
        self.enter()
        self.assertEqual((self.effects(low).has_normal, self.effects(low).base), (False, {'COLOR'}))

    def test_images_are_found_by_file(self):
        """ARCHITECTURE section 4: names are never used for finding things. The image was renamed, or removed from the
        file, and another one has its name: the preview still shows the baked file."""
        _source, low = self.finished()
        path = os.path.realpath(self.bake_api.map_info(self.ctx, 'NORMAL')['file'])
        name = self.bake_api.map_info(self.ctx, 'NORMAL')['image']
        bpy.data.images[name].name = 'Renamed by the artist'
        other = bpy.data.images.new(name, 4, 4)
        self.assertEqual(other.name, name)
        self.enter()
        self.preview('NORMAL')
        self.assertEqual(self.effects(low).normal, {'NORMAL'})
        for image in [i for i in bpy.data.images if i != other and path_of(i) == path]:
            bpy.data.images.remove(image)
        self.preview('NORMAL')
        self.assertEqual(self.effects(low).normal, {'NORMAL'})

    def test_relative_paths(self):
        """ARCHITECTURE 9.5: `file` starts with // when the output folder does."""
        _source, low = self.finished()
        bpy.ops.wm.save_as_mainfile(filepath=self.tmp('scene.blend'))
        low = self.scene_api.find_low(self.ctx)
        self.edit_manifest(low, lambda m: [e.update(file='//maps/' + os.path.basename(e['file']))
                                           for e in m['maps'].values()])
        for image in list(bpy.data.images):
            bpy.data.images.remove(image)
        self.enter()
        self.assertEqual(self.runtime.message, ('', ''))
        self.assertEqual((self.effects(low).normal, self.effects(low).base), ({'NORMAL'}, {'COLOR', 'AO'}))

    def test_material_is_found_by_its_property(self):
        """ARCHITECTURE section 4: the preview material is found by `retopro_preview`, never by name. A material of the
        artist that has our name is left alone, and renaming ours does not make a second one."""
        mine = bpy.data.materials.new('Head_retopo_preview')
        nodes = [n.name for n in mine.node_tree.nodes]
        _source, low = self.finished()
        self.enter()
        ours = self.effects(low).material
        self.assertNotEqual(ours, mine)
        ours.name = 'Renamed by the artist'
        self.preview('DISPLACEMENT')
        self.preview('NORMAL')
        self.assertEqual(self.effects(low).material, ours)
        self.assertEqual(len(bpy.data.materials), 2)
        self.assertEqual(([n.name for n in mine.node_tree.nodes], MATERIAL_KEY in mine), (nodes, False))

    def test_nodes_are_found_by_type(self):
        """ARCHITECTURE 9.6: "Find nodes by `type`, never by name": renamed nodes do no harm."""
        _source, low = self.finished()
        self.enter()
        for i, node in enumerate(self.effects(low).material.node_tree.nodes):
            node.name = node.label = f'Knoten {i}'
        for mode in ('DISPLACEMENT', 'NORMAL'):
            self.preview(mode)
            seen = self.effects(low)
            self.assertEqual((seen.has_normal, seen.has_displacement), (mode == 'NORMAL', mode == 'DISPLACEMENT'))

    def test_two_retopos_have_their_own_material(self):
        """ARCHITECTURE section 4 (`<low>_preview`) and 9.6 ("the material stays on the object"): the preview of a second
        retopo does not change the first."""
        _source, first = self.finished()
        self.enter()
        material = self.effects(first).material
        images = {n.image.name for n in material.node_tree.nodes if n.type == 'TEX_IMAGE' and n.image}
        self.STEP.leave(self.ctx)
        second_source, second = self.small('Hand', pick=False)
        self.pick_source(second_source)
        self.make_bake(second, KINDS)
        self.enter()
        self.assertEqual(self.effects(second).normal, {'NORMAL'})
        self.assertNotEqual(self.material(second), material)
        self.assertEqual(self.material(first), material)
        self.assertEqual({n.image.name for n in material.node_tree.nodes if n.type == 'TEX_IMAGE' and n.image}, images)

    def test_only_the_linked_low_is_written(self):
        """ARCHITECTURE section 4: "An object that is not linked belongs to the user: never write to it"."""
        source, low = self.finished()
        copy = self.duplicate(low, 'AAA backup')
        before = self.object_state(copy)
        self.enter()
        self.preview('DISPLACEMENT')
        self.assertEqual(len(self.effects(low).modifiers), 1)
        self.assertEqual(self.object_state(copy), before)
        self.assertEqual((len(copy.modifiers), len(copy.material_slots), len(source.material_slots)), (0, 0, 0))

    def test_material_of_the_artist_survives(self):
        """ARCHITECTURE 9.6 "touches nothing else": a material that was on the low is not edited and not deleted."""
        _source, low = self.finished()
        mine = bpy.data.materials.new('Skin')
        low.data.materials.append(mine)
        before = [(n.name, n.type) for n in mine.node_tree.nodes], len(mine.node_tree.links)
        self.enter()
        self.preview('DISPLACEMENT')
        self.assertIn('Skin', bpy.data.materials)
        self.assertEqual(([(n.name, n.type) for n in mine.node_tree.nodes], len(mine.node_tree.links)), before)


# -- subdivision level -----------------------------------------------------------------------------------------------

class LevelTest(ResultTest):
    def level(self, size: tuple[int, int], wanted: int) -> tuple[int, int]:
        low = self.grid_low(*size)
        self.make_bake(low, ('HEIGHT',))
        self.settings.result.displacement_levels = wanted
        self.enter()
        self.preview('DISPLACEMENT')
        seen = self.effects(low)
        self.assertEqual(seen.displacement, {'HEIGHT'})
        found = [(m.levels, m.render_levels) for m in seen.modifiers] or [(0, 0)]
        self.STEP.leave(self.ctx)
        return found[0]

    def check(self, size, wanted, expected):
        self.assertLessEqual(size[0] * size[1] * 4 ** expected, FACE_LIMIT)
        # AMBIGUOUS: "the level used" is taken for both the viewport and the render level: a render with more would break
        # the limit, one with less would look different.
        self.assertEqual(self.level(size, wanted), (expected, expected),
                         f'{size[0] * size[1]} quads, {wanted} levels wanted')

    def test_5000_quads(self):
        """ARCHITECTURE 9.6: 4 levels for 5000 quads, also when 5 are wanted."""
        self.check((50, 100), 4, 4)
        self.check((50, 100), 5, 4)

    def test_100000_quads(self):
        """ARCHITECTURE 9.6: 2 levels for 100000 quads."""
        self.check((250, 400), 3, 2)

    def test_wanted_level_is_the_upper_limit(self):
        """ARCHITECTURE 9.6: "the largest one up to `displacement_levels`"."""
        for wanted in (0, 1, 3):
            self.check((10, 10), wanted, wanted)
        self.check((10, 10), 6, 6)

    def test_exactly_two_million_faces(self):
        """ARCHITECTURE 9.6: `quads * 4^level` is at most 2,000,000: 125000 quads get 2 levels, 125250 get 1."""
        self.check((250, 500), 3, 2)
        self.check((250, 501), 2, 1)


# -- rendering -------------------------------------------------------------------------------------------------------

class RenderTest(ResultTest):
    """Cycles on the CPU at 128 pixels."""

    def studio(self, reach: float) -> None:
        scene = self.ctx.scene
        camera = bpy.data.objects.new('Camera', bpy.data.cameras.new('Camera'))
        camera.data.type, camera.data.ortho_scale = 'ORTHO', 2 * reach
        camera.location, camera.rotation_euler = (0, -10, 0), (np.pi / 2, 0, 0)
        sun = bpy.data.objects.new('Sun', bpy.data.lights.new('Sun', 'SUN'))
        sun.data.energy, sun.rotation_euler = 3, (.9, .6, .3)
        for obj in (camera, sun):
            scene.collection.objects.link(obj)
        scene.camera = camera
        scene.render.engine = 'CYCLES'
        scene.cycles.device, scene.cycles.samples, scene.cycles.use_denoising = 'CPU', 16, False
        scene.render.resolution_x = scene.render.resolution_y = 128
        scene.render.resolution_percentage = 100
        scene.render.film_transparent = True
        scene.render.image_settings.file_format = 'OPEN_EXR'
        scene.render.image_settings.color_mode = 'RGBA'
        self.rendered = 0

    def render(self, visible) -> np.ndarray:
        """(128, 128, 4), linear, of one object."""
        for obj in self.ctx.scene.objects:
            if obj.type == 'MESH':
                obj.hide_render = obj != visible
        self.rendered += 1
        path = self.tmp(f'render{self.rendered}.exr')
        self.ctx.scene.render.filepath = path
        bpy.ops.render.render(write_still=True)
        image = bpy.data.images.load(path)
        pixels = np.empty(len(image.pixels), np.float32)
        image.pixels.foreach_get(pixels)
        bpy.data.images.remove(image)
        return pixels.reshape(128, 128, 4)

    def replace_map(self, kind: str, pixels: np.ndarray, depth: str = 'float') -> None:
        entry = self.bake_api.map_info(self.ctx, kind)
        write_image(entry['file'], pixels, depth)
        bpy.data.images[entry['image']].reload()

    def bake_normal(self, source, low, size: int = 512) -> np.ndarray:
        """A real tangent-space normal map, OpenGL, baked here and now."""
        image = bpy.data.images.new('bake', size, size, float_buffer=True)
        image.colorspace_settings.name = 'Non-Color'
        material = bpy.data.materials.new('bake')
        node = material.node_tree.nodes.new('ShaderNodeTexImage')
        node.image = image
        material.node_tree.nodes.active = node
        low.data.materials.append(material)
        for obj in self.ctx.scene.objects:
            obj.select_set(obj in (source, low))
        self.ctx.view_layer.objects.active = low
        diagonal = float(np.linalg.norm(source.dimensions))
        bpy.ops.object.bake(type='NORMAL', use_selected_to_active=True, cage_extrusion=.03 * diagonal,
                            max_ray_distance=.08 * diagonal, margin=8, normal_space='TANGENT')
        pixels = np.empty(size * size * 4, np.float32)
        image.pixels.foreach_get(pixels)
        low.data.materials.clear()
        bpy.data.materials.remove(material)
        bpy.data.images.remove(image)
        return pixels.reshape(size, size, 4)[..., :3]

    def test_normal_map_brings_the_low_closer_to_the_high(self):
        """ARCHITECTURE 13 A7 Verify: "rendered comparison of low, NORMAL and high at low resolution"."""
        source = assets.sculpt_object('Sculpt', 80000)
        source.data.shade_smooth()
        self.pick_source(source)
        low = self.make_low(source, 2000)
        self.make_bake(low, ('NORMAL',))
        self.studio(1.5)
        self.replace_map('NORMAL', self.bake_normal(source, low), 'uint16')
        self.enter()
        self.assertIsNotNone(self.material(low), 'no preview to render')
        high = self.render(source)
        images = {}
        for mode in ('PLAIN', 'NORMAL'):
            self.preview(mode)
            images[mode] = self.render(low)
        mask = np.min([i[..., 3] for i in (high, *images.values())], 0) > .99
        self.assertGreater(mask.mean(), .2, 'the camera does not see the head')
        wanted, error = high[..., :3].mean(2)[mask], {}
        for mode, image in images.items():
            # The documents do not fix the base colour without a colour map, so brightness and offset are fitted.
            have = np.stack([image[..., :3].mean(2)[mask], np.ones(mask.sum())], 1)
            fit = np.linalg.lstsq(have, wanted, rcond=None)[0]
            error[mode] = float(np.sqrt(((have @ fit - wanted) ** 2).mean()))
        print(f'difference to the high: {error}')
        self.assertLess(error['NORMAL'], error['PLAIN'])

    def test_displacement_moves_the_surface_by_the_height(self):
        """ARCHITECTURE 9.6 and contract 13.3: `(value - midlevel) * scale` world units outwards, for the EXR and the PNG16
        convention. A unit sphere with a constant height of 0.2 covers 1.44 times the area."""
        _source, low = self.small(quads=600)
        self.make_bake(low, ('HEIGHT',))
        self.studio(1.5)
        self.enter()
        self.preview('PLAIN')
        plain = self.render(low)[..., 3].sum()
        self.assertGreater(plain, 1000)
        for value, midlevel, scale in ((.2, 0.0, 1.0), (1.0, .5, .4)):
            self.replace_map('HEIGHT', np.full((16, 16, 1), value, np.float32))
            self.edit_manifest(low, lambda m: m['maps']['HEIGHT'].update(midlevel=midlevel, scale=scale))
            self.preview('DISPLACEMENT')
            self.assertAlmostEqual(self.render(low)[..., 3].sum() / plain, 1.44, delta=.03,
                                   msg=f'midlevel {midlevel}, scale {scale}')


# -- open folder -----------------------------------------------------------------------------------------------------

class OpenFolderTest(ResultTest):
    @contextlib.contextmanager
    def no_desktop(self):
        """Catches every way to open a folder, so that nothing appears on the screen of whoever runs the tests. Yields
        the list of opened folders."""
        opened: list[str] = []

        def note(path):
            path = urllib.parse.unquote(path.removeprefix('file://')) if path.startswith('file://') else path
            path = os.path.realpath(bpy.path.abspath(path))
            if os.path.exists(path):
                opened.append(path if os.path.isdir(path) else os.path.dirname(path))
                return True
            return False

        class Popen:
            returncode, pid, stdout, stderr = 0, 0, None, None

            def __init__(self, args, *_, **__):
                note(args if isinstance(args, str) else os.fsdecode(args[-1]))

            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

            def communicate(self, *_, **__):
                return None, None

            def wait(self, *_, **__):
                return 0

            poll = wait

        def path_open(operator, _context):
            if note(operator.filepath):
                return {'FINISHED'}
            operator.report({'ERROR'}, 'File not found')
            return {'CANCELLED'}
        with mock.patch.object(bpy.types.WM_OT_path_open, 'execute', path_open), \
                mock.patch.object(subprocess, 'Popen', Popen), mock.patch.object(webbrowser, 'open', note), \
                mock.patch.object(os, 'system', lambda command: 0), \
                mock.patch.object(os, 'startfile', note, create=True):
            yield opened

    def test_opens_the_folder_of_the_maps(self):
        """PLAN 3 screen 6: "open output folder"; ARCHITECTURE 7.3: works through bpy.ops in background mode."""
        # AMBIGUOUS: 12.5 item 7 skips Open Folder in background, but 7.3 wants all operators to work there. The call that
        # opens the folder is replaced here, so nothing keeps the operator from making it.
        self.finished()
        self.settings.bake.output_dir = self.tmp('maps')
        self.enter()
        with self.no_desktop() as opened:
            result, text = self.attempt(bpy.ops.retopro.open_output_folder)
        self.assertEqual((result, text), ({'FINISHED'}, ''))
        self.assertEqual(opened, [os.path.realpath(self.tmp('maps'))])

    def test_opens_where_the_maps_are_and_not_where_the_next_go(self):
        """ARCHITECTURE 9.5: `map_info` gives the file of a map as an absolute path, also for // paths."""
        # AMBIGUOUS: "output folder" could mean the present `bake.output_dir`. Read as the folder of the finished maps,
        # because the setting can change after the bake and this is the screen of the result.
        _source, low = self.finished()
        os.mkdir(self.tmp('later'))
        self.settings.bake.output_dir = self.tmp('later')
        bpy.ops.wm.save_as_mainfile(filepath=self.tmp('scene.blend'))
        low = self.scene_api.find_low(self.ctx)
        self.edit_manifest(low, lambda m: [e.update(file='//maps/' + os.path.basename(e['file']))
                                           for e in m['maps'].values()])
        self.enter()
        with self.no_desktop() as opened:
            self.attempt(bpy.ops.retopro.open_output_folder)
        self.assertEqual(opened, [os.path.realpath(self.tmp('maps'))])

    def test_folder_is_gone(self):
        """ARCHITECTURE 1.8: a clear message and no traceback when the folder was deleted."""
        self.finished()
        self.settings.bake.output_dir = self.tmp('maps')
        self.enter()
        for name in os.listdir(self.tmp('maps')):
            os.remove(self.tmp(os.path.join('maps', name)))
        os.rmdir(self.tmp('maps'))
        with self.no_desktop() as opened:
            result, _text = self.attempt(bpy.ops.retopro.open_output_folder)
        self.assertEqual((result, opened), ({'CANCELLED'}, []))
        self.assertFalse(os.path.exists(self.tmp('maps')), 'the folder must not be created again')

    def test_nothing_was_baked(self):
        """ARCHITECTURE 1.8: no traceback without a retopo or without maps."""
        self.settings.bake.output_dir = self.tmp('nowhere')
        with self.no_desktop() as opened:
            self.assertEqual(self.attempt(bpy.ops.retopro.open_output_folder)[0], {'CANCELLED'})
            self.small()
            self.assertEqual(self.attempt(bpy.ops.retopro.open_output_folder)[0], {'CANCELLED'})
        self.assertEqual(opened, [])


# -- start over ------------------------------------------------------------------------------------------------------

class StartOverTest(ResultTest):
    def setUp(self):
        super().setUp()
        self.source, self.low = self.finished()
        self.guides = addon_module('guides.api').ensure(self.ctx)
        self.names = self.source.name, self.low.name, self.guides.name
        self.files = self.map_files()
        self.enter()

    def map_files(self) -> dict[str, bytes]:
        found = {}
        for name in sorted(os.listdir(self.tmp('maps'))):
            with open(self.tmp(os.path.join('maps', name)), 'rb') as fh:
                found[name] = fh.read()
        return found

    def fixed_copy(self) -> str:
        copy = self.duplicate(self.source, 'Head_retopro_fixed')
        copy.retopro.role, copy.retopro.source = 'PREPARED', self.source
        copy.hide_set(True)
        self.settings.source.prepared = copy
        self.settings.source.health_json, self.settings.source.health_key = '{"holes": 0}', 'key'
        return copy.name

    def start_over(self, **properties) -> None:
        result, text = self.attempt(bpy.ops.retopro.start_over, **properties)
        self.assertEqual(result, {'FINISHED'}, f'Start Over did not work: {text}')

    def assert_at_the_start(self) -> None:
        settings = self.settings
        self.assertIsNone(settings.source.object)
        self.assertEqual((settings.wizard.step, settings.wizard.furthest), ('SOURCE', 0))
        self.assertEqual(self.runtime.message, ('', ''))

    def assert_source_usable(self) -> None:
        source = self.ctx.scene.objects[self.names[0]]
        self.assertEqual((source.hide_get(), source.visible_get(), source.hide_select), (False, True, False))
        source.select_set(True)
        self.assertTrue(source.select_get(), 'the source cannot be selected')

    def test_keeps_the_results_by_default(self):
        """PLAN 3 screen 6 and ARCHITECTURE 9.6 Start Over: retopo, guides and files stay; the source is visible, the low
        `SOLID`, the guides hidden; the wizard is at the start."""
        self.runtime.set_message('WARNING', 'old')
        with self.assert_source_untouched(self.source):
            self.start_over()
        self.assert_at_the_start()
        self.assert_source_usable()
        self.assertEqual([self.exists(n) for n in self.names], [True] * 3)
        self.assertEqual((self.low.hide_get(), self.guides.hide_get()), (False, True))
        self.assertEqual((self.low.display_type, self.low.show_in_front, self.low.show_wire), ('TEXTURED', False, True))
        self.assertEqual(self.map_files(), self.files)

    def test_links_stay_by_default(self):
        """ARCHITECTURE 9.6 Start Over, step 3: `clear_links` belongs to `delete_results`. Picking the source again finds
        its retopo, guides and maps."""
        self.start_over()
        self.assert_at_the_start()
        self.pick_source(self.source)
        self.assertEqual(self.scene_api.find_low(self.ctx), self.low)
        self.assertEqual(self.scene_api.find_guides(self.ctx), self.guides)
        self.assertEqual(set(self.bake_api.last_bake(self.ctx)['maps']), set(KINDS))

    def test_delete_results(self):
        """ARCHITECTURE 9.6 Start Over, step 3: the linked low and guides are deleted and the links cleared; never the
        source, never files."""
        with self.assert_source_untouched(self.source):
            self.start_over(delete_results=True)
        self.assert_at_the_start()
        self.assert_source_usable()
        self.assertEqual([self.exists(n) for n in self.names], [True, False, False])
        self.assertEqual(self.map_files(), self.files)
        self.assertEqual([k for k in self.settings.links if k.source == self.source], [])
        self.pick_source(self.source)
        self.assertIsNone(self.scene_api.find_low(self.ctx))
        self.assertIsNone(self.scene_api.find_guides(self.ctx))

    def test_copies_survive_delete_results(self):
        """ARCHITECTURE 13 A7 Verify and section 4: a duplicated low (and guides) is the user's: it is neither deleted nor
        changed, and not adopted afterwards."""
        low_copy = self.duplicate(self.low, 'AAA backup')
        guides_copy = self.duplicate(self.guides, 'AAA strokes')
        before = self.object_state(low_copy)
        self.start_over(delete_results=True)
        self.assertEqual([self.exists(n) for n in self.names], [True, False, False])
        self.assertTrue(self.exists('AAA backup') and self.exists('AAA strokes'))
        self.assertEqual(self.object_state(low_copy), before)
        self.assertEqual(guides_copy.retopro.role, 'GUIDES')
        self.pick_source(self.source)
        self.assertIsNone(self.scene_api.find_low(self.ctx))

    def test_fixed_copy_always_goes(self):
        """ARCHITECTURE 9.6 Start Over: "The fixed copy is temporary and always goes", with the health data."""
        for delete in (False, True):
            with self.subTest(delete_results=delete):
                name = self.fixed_copy()
                self.start_over(delete_results=delete)
                self.assertFalse(self.exists(name))
                source = self.settings.source
                self.assertEqual((source.prepared, source.health_json, source.health_key), (None, '', ''))
                self.assert_source_usable()
                self.pick_source(self.source)
                self.enter()

    def test_from_the_displacement_preview(self):
        """ARCHITECTURE 9.6 Start Over, step 1: `leave` of DONE runs: no RetoPro modifier, the shading restored."""
        self.STEP.leave(self.ctx)
        before = self.shadings()
        self.enter()
        self.preview('DISPLACEMENT')
        self.assertEqual(len(self.effects(self.low).modifiers), 1)
        self.start_over()
        self.assertEqual(len(self.low.modifiers), 0)
        self.assertEqual(self.shadings(), before)
        self.assertIsNotNone(self.material(self.low), 'the material stays on the object')

    def test_runs_leave_of_the_current_step_first(self):
        """ARCHITECTURE 9.6 Start Over, step 1: "the `leave` hook of the current step", while the source is still set."""
        import dataclasses
        module, seen = addon_module('uv.step'), []

        def leave(context):
            settings = context.scene.retopro
            seen.append((settings.wizard.step, settings.source.object == self.source, self.exists(self.names[1])))
        self.STEP.leave(self.ctx)
        self.settings.wizard.step = 'UV'
        with mock.patch.object(module, 'STEP', dataclasses.replace(module.STEP, leave=leave)):
            self.start_over(delete_results=True)
        self.assertEqual(seen, [('UV', True, True)])
        self.assert_at_the_start()

    def test_objects_that_are_already_gone(self):
        """ARCHITECTURE 5.3: Start Over works after the user has deleted the low, then the source."""
        self.delete_like_user(self.low)
        self.start_over(delete_results=True)
        self.assert_at_the_start()
        self.assertEqual([self.exists(n) for n in self.names], [True, False, False])
        self.pick_source(self.source)
        self.enter()
        self.delete_like_user(self.source)
        self.start_over(delete_results=True)
        self.assert_at_the_start()
        self.assertFalse(self.exists(self.names[0]))

    def test_with_nothing_picked(self):
        """ARCHITECTURE 9.6 Start Over without a source: goes to the start and touches no object."""
        self.pick_source(None)
        self.enter()
        self.start_over(delete_results=True)
        self.assert_at_the_start()
        self.assertEqual([self.exists(n) for n in self.names], [True] * 3)

    def test_another_source_afterwards(self):
        """ARCHITECTURE 9.6: after Start Over the next mesh starts fresh, and the results of the first are left alone."""
        self.start_over()
        self.assert_at_the_start()
        other = assets.to_object('Hand', *assets.sphere(2))
        self.pick_source(other)
        self.assertIsNone(self.scene_api.find_low(self.ctx))
        self.assertIsNone(self.bake_api.last_bake(self.ctx))
        self.assertEqual(self.scene_api.find_low(self.ctx, self.source), self.low)

    def test_other_sources_are_not_touched(self):
        """ARCHITECTURE section 4: `delete_results` is about the current source; the results of another one stay."""
        other, other_low = self.small('Hand', pick=False)
        self.start_over(delete_results=True)
        self.assertEqual([self.exists(n) for n in self.names], [True, False, False])
        self.assertTrue(self.exists('Hand') and self.exists('Hand_retopo'))
        self.assertEqual(self.scene_api.find_low(self.ctx, other), other_low)

    def test_not_while_a_job_runs(self):
        """ARCHITECTURE 7.1: "No navigation while a job runs"."""
        job = types.SimpleNamespace(state='RUNNING', progress=.5, message='', elapsed=1.0, cancel=lambda *_: None)
        self.runtime.active = self.runtime.ActiveJob(job=job, kind='bake', label='Baking')
        try:
            result, _text = self.attempt(bpy.ops.retopro.start_over, delete_results=True)
        finally:
            self.runtime.active = None
        self.assertEqual(result, {'CANCELLED'})
        self.assertEqual(self.settings.wizard.step, 'DONE')
        self.assertEqual(self.settings.source.object, self.source)
        self.assertEqual([self.exists(n) for n in self.names], [True] * 3)

    def test_invoke_asks_with_a_checkbox(self):
        """ARCHITECTURE 7.2 DONE and 9.6: Start Over opens a confirmation with the checkbox "Delete retopo and guides",
        off, and does nothing before the answer."""
        cls = bpy.types.RETOPRO_OT_start_over
        self.assertTrue(callable(getattr(cls, 'invoke', None)), 'the button must ask first: there is no invoke()')
        asked, drawn, failure = [], [], []

        def dialog(operator, *_args, **_kwargs):
            asked.append(operator.delete_results)
            if not callable(getattr(cls, 'draw', None)):        # Blender draws all properties that are not hidden
                flag = operator.properties.bl_rna.properties['delete_results']
                drawn.extend([] if flag.is_hidden else [flag.name])
                return {'RUNNING_MODAL'}
            log: list = []
            stand_in = _Through(operator, layout=harness.FakeLayout(log), bl_rna=operator.properties.bl_rna)
            cls.draw(stand_in, bpy.context)
            drawn.extend(i.text for i in harness.collect(log) if i.what == 'delete_results')
            return {'RUNNING_MODAL'}

        def execute(operator, context):        # background Blender calls execute() instead of invoke()
            manager = _Through(context.window_manager, invoke_props_dialog=dialog, invoke_props_popup=dialog)
            try:
                operator.invoke(_Through(context, window_manager=manager), harness.event('LEFTMOUSE'))
            except Exception as ex:            # noqa: BLE001 - raised again below
                failure.append(ex)
            return {'CANCELLED'}
        with mock.patch.object(cls, 'execute', execute):
            self.attempt(bpy.ops.retopro.start_over)
        if failure:
            raise failure[0]
        self.assertEqual(asked, [False], 'one dialog, with the checkbox off')
        self.assertEqual(drawn, ['Delete retopo and guides'])
        self.assertEqual((self.settings.wizard.step, self.settings.source.object), ('DONE', self.source))
        self.assertEqual([self.exists(n) for n in self.names], [True] * 3)


# -- standing rules --------------------------------------------------------------------------------------------------

class StandingRulesTest(ResultTest):
    def test_source_and_preferences(self):
        """PLAN 6: "The user's original mesh and Blender preferences are never modified", over the whole screen."""
        source = assets.sculpt_object('Sculpt', 5000)
        skin = bpy.data.materials.new('Skin')
        source.data.materials.append(skin)
        source.modifiers.new('Mine', 'SMOOTH')
        source.location, source.rotation_euler, source.scale = (1, 2, 3), (.3, .2, .1), (1.5, 1, .5)
        self.pick_source(source)
        low = self.make_low(source, 150)
        self.make_bake(low, KINDS)
        with self.assert_source_untouched(source), self.assert_preferences_untouched():
            self.enter()
            for mode in MODES:
                self.preview(mode)
                self.draw_wizard()
            self.STEP.leave(self.ctx)
            self.enter()
            self.assertEqual(self.attempt(bpy.ops.retopro.start_over, delete_results=True)[0], {'FINISHED'})

    def test_maps_are_never_written(self):
        """ARCHITECTURE 9.6: files are never deleted, and the preview only reads them."""
        self.finished()
        folder = self.tmp('maps')

        def files():
            return {e.name: (e.stat().st_size, e.stat().st_mtime_ns) for e in os.scandir(folder)}
        before = files()
        self.enter()
        for mode in MODES:
            self.preview(mode)
        self.STEP.leave(self.ctx)
        self.attempt(bpy.ops.retopro.start_over, delete_results=True)
        self.assertEqual(files(), before)
