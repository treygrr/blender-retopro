# SPDX-License-Identifier: GPL-3.0-or-later
"""The frozen parts of the addon: every name of ARCHITECTURE sections 5 to 9, registration, core/ and the lookups
that all packages share. Needs the enabled addon; run.py takes care of it.

Everything here follows from the documents, not from the skeleton, so it must still pass with the finished packages."""
import contextlib
import dataclasses
import inspect
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
import unittest

import bpy
import numpy as np
from mathutils import Matrix, Vector

import assets
import harness
from harness import RetoProTest, addon_module

STEPS = ('SOURCE', 'GUIDES', 'GENERATE', 'UV', 'BAKE', 'DONE')
POSIX = os.name == 'posix'

# module -> functions with their arguments, as in the documents; a name without brackets only has to exist
INTERFACES = {
    'core.constants': 'KINDS',
    'core.runtime': 'ActiveJob active cancel_requested message drawing stale set_message(level,text) clear_message() '
                    'tag_redraw() reset()',
    'core.scene': 'settings(context) alive(context,obj) object_by_uid(context,uid) '
                  'set_link(context,source,*,low=None,guides=None) clear_links(context,source) '
                  'find_low(context,source=None) find_guides(context,source=None) remove_preview_modifier(low) '
                  'link_beside(context,obj,source) set_stage(context,*,source,low,guides,low_style=WIRE) '
                  'style_low(low,style) world_diagonal(obj) symmetry_plane(source)',
    'core.exchange': 'Stroke ExchangeError write_mesh(path,co,corners,offsets) read_mesh(path) '
                     'write_guides(path,strokes) read_guides(path) nominal_edge(area,quads) surface_area(co,tris)',
    'core.job': 'JobError JobSpec Job',
    'core.mesh_bridge': 'world_triangles(context,obj) flatten(context,obj,name) rigid_matrix(obj) '
                        'build_mesh(name,co_world,corners,offsets,matrix) mesh_hash(obj) '
                        'fingerprint(context,obj,*,evaluated=True,uv_layer=)',
    'core.job_operator': 'JobOperator',
    'core.worker_util': 'run(main,kind) Out WorkerFail',
    'core.engine_client': 'platform_dir() engine_file(core=organic) engine_command(core=organic) '
                          'probe_engine(force=False,core=None) engine_status(core=organic) '
                          'engine_available(core=organic) engine_info(core=organic) '
                          'engine_argv(inp,out,report,guides,params,core=organic) worker_argv(worker,job_path) '
                          'child_env(workdir)',
    'core.steps': 'StepDef steps() index(step_id) reachable(context,step_id) complete(context,step_id) '
                  'invalidate_after(context,step_id) refresh_stale(context)',
    'core.raster': 'rasterize(uv,width,height) dilate(image,mask,pixels) lerp(attr,tri,bary) normalize(v) '
                   'coverage_count(uv_tris,resolution)',
    'core.viewport': 'set_shading(context,**values) restore_shading(context)',
    'core.prefs': '',
    'source.api': 'get_source(context) get_engine_input(context) prepared_state(context,*,refresh=False) '
                  'source_key(context,*,refresh=False) input_key(context,*,refresh=False) health(context)',
    'guides.api': 'ensure(context) has_strokes(context,kinds=KINDS) counts(context) stroke_ids(context) '
                  'is_drawing(context) add_stroke(context,kind,points_world,*,closed=False,strength=1.0,influence=5.0,'
                  'density=0.5,radius_world=0.0) extract(context,*,kinds=KINDS,spacing,mirror=None) '
                  'fingerprint(context,kinds) loop_radii(context) off_centre_loops(context) '
                  'show_adherence(context,status) finish_drawing(context)',
    'generate.api': 'apply_preset(context,preset) report(context) unfollowed(context)',
    'uv.api': 'uv_layer(context) validate(low,layer) has_user_work(low)',
    'bake.api': 'last_bake(context) map_info(context,map_type) missing_files(context)',
    'result.api': ''}

METHODS = {
    ('core.job', 'Job'): '__init__(self,spec) poll(self) cancel(self,grace=0.5) wait(self,timeout=None)',
    ('core.job_operator', 'JobOperator'): 'job_blocker(context) job_confirm(self,context) '
    'job_start(self,context,workdir) job_finish(self,context,job,workdir) job_failed(self,context,job) '
    'execute(self,context) invoke(self,context,event) modal(self,context,event) cancel(self,context) poll(context)',
    ('core.worker_util', 'Out'): 'progress(self,value,message) warn(self,code,message) finish(self,fields,status=ok)'}

FIELDS = {
    ('core.job', 'JobSpec'): 'argv report output env',
    ('core.exchange', 'Stroke'): 'id kind closed mirrored strength radius radius_in_edges size_multiplier points normals '
                                 'member_ids',
    ('core.steps', 'StepDef'): 'id label title hint icon draw blocker enter leave stale'}

OPERATORS = {
    'cancel_job': '', 'confirm_job': 'operator message', 'engine_check': '', 'step_goto': 'step', 'step_next': '',
    'step_back': '', 'dismiss_message': '', 'source_use_selected': '', 'source_check': '', 'source_fix': '',
    'source_discard_fix': '', 'guides_draw': 'kind', 'guides_finish': '', 'guides_erase': '', 'guides_clear': 'kind',
    'generate': '', 'uv_unwrap': '', 'uv_use_existing': '', 'bake': '', 'result_preview': 'mode',
    'open_output_folder': '', 'start_over': 'delete_results'}

# group -> {property: default, or (default, minimum, maximum[, soft maximum]), or (default, {items})}
SETTINGS = {
    'wizard': {'step': ('SOURCE', set(STEPS)), 'furthest': (0, 0, 5)},
    'source': {'object': None, 'prepared': None, 'use_prepared': True, 'health_json': '', 'health_key': '',
               'preset': ('CUSTOM', {'CUSTOM', 'ORGANIC', 'HARD_SURFACE'}),
               'fix_method': ('AUTO', {'AUTO', 'CLEAN', 'VOXEL'}), 'voxel_resolution': (300, 50, 1000)},
    'guides': {'active_kind': ('FLOW', set(assets.KINDS)), 'mirror_x': False, 'strength': (1.0, 0, 1),
               'influence': (5.0, .5, 10), 'density': (.5, .25, 2, 1), 'density_radius': (.06, .01, .3),
               'show_flow': True, 'show_loop': True, 'show_density': True, 'show_seam': True, 'shadow_strength': 1.0,
               'shadow_influence': 5.0, 'shadow_density': .5, 'session_json': ''},
    'generate': {'engine': ('NATIVE', {'NATIVE', 'QUADRIFLOW'}),
                 'surface_type': ('ORGANIC', {'ORGANIC', 'HARD_SURFACE'}), 'target_quads': (5000, 50, 1000000, 100000),
                 'adaptivity': (.5, 0, 1), 'anisotropy': (0.0, 0, 1), 'sharp_angle': math.radians(80),
                 'guide_strength': (.8, 0, 1), 'symmetry_x': False, 'keep_openings': True,
                 'display': ('WIRE', {'WIRE', 'SOLID', 'HIDDEN'})},
    'uv': {'mode': ('AUTO', {'AUTO', 'EXISTING'}), 'use_seam_strokes': True, 'use_loop_seams': True,
           'orient_to_flow': True, 'seam_angle': math.radians(65), 'margin_px': (8, 0, 64), 'show_checker': False},
    'bake': {'use_normal': True, 'use_height': True, 'use_ao': False, 'use_color': False,
             'resolution': ('2048', {'1024', '2048', '4096', '8192'}), 'margin': (16, 0, 128),
             'cage_mode': ('AUTO', {'AUTO', 'MANUAL'}), 'cage_extrusion': 0.0, 'cage_ray_distance': 0.0,
             'output_dir': '//retopro_maps/', 'normal_format': ('PNG16', {'PNG16', 'PNG8', 'EXR32'}),
             'normal_convention': ('OPENGL', {'OPENGL', 'DIRECTX'}), 'height_format': ('EXR32', {'EXR32', 'PNG16'}),
             'ao_samples': (32, 1, 1024)},
    'result': {'preview_mode': ('NORMAL', {'NORMAL', 'DISPLACEMENT', 'PLAIN'}), 'use_color': True, 'use_ao': True,
               'displacement_levels': (4, 0, 6)}}
OBJECT = {'role': ('NONE', {'NONE', 'LOW', 'PREPARED', 'GUIDES'}), 'source': None, 'report_json': '',
          'is_partial': False, 'uv_layer': '', 'uv_origin': ('NONE', {'NONE', 'AUTO', 'USER'}), 'uv_json': '',
          'bake_json': ''}


def signature(function) -> str:
    out, star = [], False
    for p in inspect.signature(function).parameters.values():
        if p.kind == p.KEYWORD_ONLY and not star:
            out.append('*')
            star = True
        text = ('**' if p.kind == p.VAR_KEYWORD else '') + p.name
        if p.default is not p.empty:
            text += '=' + ('KINDS' if p.default == assets.KINDS else str(p.default))
        out.append(text)
    return ','.join(out)


def child_job(code: str = 'import time; time.sleep(60)'):
    job = addon_module('core.job')
    return job.Job(job.JobSpec([harness.python_executable(), '-c', code], 'none', None))


def press(name: str, **properties) -> set:
    return getattr(bpy.ops.retopro, name)(**properties)


class Interfaces(RetoProTest):
    def test_functions(self):
        for module, names in INTERFACES.items():
            loaded = addon_module(module)
            for name, _, arguments in re.findall(r'(\w+)(\(([^)]*)\))?', names):
                with self.subTest(f'{module}.{name}'):
                    self.assertTrue(hasattr(loaded, name))
                    if callable(getattr(loaded, name)) and f'{name}(' in names:
                        self.assertEqual(signature(getattr(loaded, name)), arguments)
        for (module, cls), names in METHODS.items():
            for name, arguments in re.findall(r'(\w+)\(([^)]*)\)', names):
                with self.subTest(f'{cls}.{name}'):
                    self.assertEqual(signature(getattr(getattr(addon_module(module), cls), name)), arguments)
        for (module, cls), names in FIELDS.items():
            self.assertEqual([f.name for f in dataclasses.fields(getattr(addon_module(module), cls))], names.split())

    def test_job_attributes(self):
        job = child_job()
        for name in ('state', 'progress', 'message', 'elapsed', 'warnings', 'capabilities', 'started', 'error',
                     'error_code', 'report', 'partial', 'log'):
            self.assertTrue(hasattr(job, name), name)
        job.cancel()
        fail = addon_module('core.worker_util').WorkerFail('usage', 2, 'Text')
        self.assertEqual((fail.code, fail.exit, fail.message), ('usage', 2, 'Text'))

    def test_packages(self):
        for name in ('wizard', 'source', 'guides', 'generate', 'uv', 'bake', 'result'):
            package, props = addon_module(name), addon_module(name + '.props')
            self.assertTrue(callable(package.register) and callable(package.unregister))
            self.assertIn(props.SettingsPG, props.CLASSES)
            self.assertTrue(addon_module(name + '.ops').CLASSES)
        steps = addon_module('core.steps')
        self.assertEqual(tuple(s.id for s in steps.steps()), STEPS)
        self.assertEqual([steps.index(s) for s in STEPS], list(range(6)))
        for name, step in zip(('source', 'guides', 'generate', 'uv', 'bake', 'result'), steps.steps()):
            self.assertIs(addon_module(name + '.step').STEP, step)
            self.assertIsInstance(step, steps.StepDef)

    def test_operators(self):
        for name, wanted in OPERATORS.items():
            with self.subTest(name):
                rna = getattr(bpy.ops.retopro, name).get_rna_type()
                self.assertLessEqual(set(wanted.split()), set(rna.properties.keys()))
                self.assertTrue(rna.description, 'every button needs a tooltip')
        kinds = {'guides_draw': set(assets.KINDS), 'guides_clear': {*assets.KINDS, 'ALL'}}
        for name, items in kinds.items():
            self.assertEqual({e.identifier for e in getattr(bpy.ops.retopro, name).get_rna_type()
                             .properties['kind'].enum_items}, items)

    def check_properties(self, group, table):
        for name, wanted in table.items():
            with self.subTest(f'{group.bl_rna.identifier}.{name}'):
                default, *limits = wanted if isinstance(wanted, tuple) else (wanted,)
                value, prop = getattr(group, name), group.bl_rna.properties[name]
                if isinstance(default, float):
                    self.assertAlmostEqual(value, default, places=6)
                else:
                    self.assertEqual(value, default)
                if limits and isinstance(limits[0], set):
                    self.assertEqual({e.identifier for e in prop.enum_items}, limits[0])
                elif limits:
                    found = [prop.hard_min, prop.hard_max, prop.soft_max][:len(limits)]
                    np.testing.assert_allclose(found, limits, rtol=1e-6)

    def test_settings(self):
        for name, table in SETTINGS.items():
            self.check_properties(getattr(self.settings, name), table)
        self.assertEqual(len(self.settings.links), 0)
        obj = bpy.data.objects.new('x', None)
        self.check_properties(obj.retopro, OBJECT)


class Registration(RetoProTest):
    def tearDown(self):
        if not hasattr(bpy.types.Scene, 'retopro'):      # a failure in between must not spoil the other tests
            self.enable()

    @staticmethod
    def enable():
        import addon_utils
        return addon_utils.enable(assets.PACKAGE)

    @staticmethod
    def disable():
        import addon_utils
        addon_utils.disable(assets.PACKAGE)

    def test_on_and_off_three_times(self):
        handlers = (bpy.app.handlers.load_pre, bpy.app.handlers.load_post)
        with_addon = [len(h) for h in handlers]
        for _ in range(3):
            self.disable()
            self.assertEqual([n for n in dir(bpy.types) if n.startswith('RETOPRO')], [])
            self.assertEqual(dir(bpy.ops.retopro), [])
            self.assertFalse(hasattr(bpy.types.Scene, 'retopro') or hasattr(bpy.types.Object, 'retopro'))
            self.assertEqual([len(h) for h in handlers], [n - 1 for n in with_addon])
            self.assertIsNotNone(self.enable())
            self.assertEqual([len(h) for h in handlers], with_addon)
            for step in STEPS:
                self.settings.wizard.step = step
                self.assertTrue(self.draw_wizard())

    def test_switching_off_stops_the_job(self):
        workdir = os.path.join(bpy.app.tempdir, 'retopro_test_off')
        os.makedirs(workdir)
        os.environ.pop('RETOPRO_KEEP_JOBS', None)
        job = child_job()
        self.runtime.active = self.runtime.ActiveJob(job, 'bake', 'Test', workdir)
        self.disable()
        self.assertEqual((job.state, os.path.exists(workdir)), ('CANCELLED', False))
        self.enable()
        self.assertIsNone(self.runtime.active)

    def test_a_package_that_fails_leaves_nothing_behind(self):
        import addon_utils
        self.disable()
        package = addon_module('uv')
        original, errors = package.register, []

        def register():
            raise KeyError('broken')
        package.register = register
        try:
            for _ in range(2):
                self.assertIsNone(addon_utils.enable(assets.PACKAGE, handle_error=errors.append))
                self.assertEqual([n for n in dir(bpy.types) if n.startswith('RETOPRO')], [])
        finally:
            package.register = original
        self.assertEqual([repr(e) for e in errors], ["KeyError('broken')"] * 2)
        self.assertIsNotNone(self.enable())


class Preferences(RetoProTest):
    def drawn(self):
        log = []
        cls = addon_module('core.prefs').RETOPRO_AP_preferences
        cls.draw(harness._PanelSelf(cls, harness.FakeLayout(log)), self.ctx)
        return harness.collect(log)

    def test_documents(self):
        client, prefs, folder = addon_module('core.engine_client'), addon_module('core.prefs'), self.tmp()
        names = ('THIRD_PARTY_NOTICES.txt', 'USER_GUIDE.txt')
        with replaced(client, 'ROOT', folder):
            for present in (names, names[:1], ()):
                for name in names:
                    path = os.path.join(folder, name)
                    if name in present:
                        open(path, 'w').close()
                    elif os.path.exists(path):
                        os.remove(path)
                prefs.unregister()
                prefs.register()                         # the only moment when it looks at the disk
                buttons = [d for d in self.drawn() if d.what == 'wm.path_open']
                self.assertEqual([(b.enabled, b.text) for b in buttons],
                                 [(True, 'Open') if n in present else (False, 'Not in this build') for n in names])
                self.assertEqual([b.props['filepath'] for b in buttons if b.enabled],
                                 [os.path.join(folder, n) for n in present])
        prefs.unregister()
        prefs.register()

    def test_engine_state(self):
        for mode, word in (('ok', 'retopro-engine 0.1.0'), ('no_start', 'ended'), ('old_protocol', 'protocol 0')):
            self.use_fake_engine(mode)
            self.assertEqual(press('engine_check'), {'FINISHED'})
            line = next(d for d in self.drawn() if d.call == 'label' and d.text.startswith('Engine'))
            self.assertIn(word, line.text)
            self.assertEqual(line.alert, mode != 'ok')

    def test_one_line_for_each_engine(self):
        """Both engines are shown, each with its own state, in the words of the Surface Type switch."""
        client = addon_module('core.engine_client')
        self.use_fake_engine()
        os.environ['RETOPRO_ENGINE_HARD_CMD'] = json.dumps([self.tmp('no engine here')])
        self.assertEqual(press('engine_check'), {'FINISHED'}, 'Check asks both')
        self.assertEqual((client.engine_status()[0], client.engine_status('hard')[0]), ('OK', 'MISSING'))
        drawn = self.drawn()
        lines = {d.text.partition(':')[0]: d for d in drawn if d.call == 'label' and d.text.startswith('Engine')}
        self.assertEqual(list(lines), ['Engine, Organic', 'Engine, Hard Surface'])
        self.assertEqual([d.alert for d in lines.values()], [False, True])
        self.assertIn('retopro-engine 0.1.0', lines['Engine, Organic'].text)
        self.assertEqual(len([d for d in drawn if d.what == 'retopro.engine_check']), 1, 'one button checks both')


@contextlib.contextmanager
def replaced(owner, name, value):
    old = getattr(owner, name)
    setattr(owner, name, value)
    try:
        yield
    finally:
        setattr(owner, name, old)


class BundledEngine(RetoProTest):
    """The engines in bin/ instead of RETOPRO_ENGINE_CMD, with shell scripts as the binaries."""
    VERSION = '{"tool":"retopro-engine","version":"9.9","protocol":1,"capabilities":["flow"]%s}'

    def setUp(self):
        super().setUp()
        self.client = addon_module('core.engine_client')
        self._engine_changed = True                      # so that the harness probes again afterwards
        for name in ('RETOPRO_ENGINE_CMD', 'RETOPRO_ENGINE_HARD_CMD'):
            os.environ.pop(name, None)
        old = self.client.ROOT
        self.client.ROOT = self.tmp('addon')
        self.addCleanup(setattr, self.client, 'ROOT', old)
        folder = os.path.join(self.client.ROOT, 'bin', self.client.platform_dir())
        suffix = '.exe' if sys.platform == 'win32' else ''
        self.path = os.path.join(folder, 'retopro-engine' + suffix)
        self.hard = os.path.join(folder, 'retopro-engine-hard' + suffix)
        os.makedirs(folder)

    def write(self, text, mode=0o755, path=None):
        path = path or self.path
        with open(path, 'w') as fh:
            fh.write(text)
        os.chmod(path, mode)

    def answer(self, core=None) -> str:
        """A script that answers --version as the engine with this core does; None: as one that names no core."""
        named = f',"core":"{core}"' if core else ''
        return f"#!/bin/sh\necho '{self.VERSION % named}'\n"

    def states(self) -> tuple:
        self.client.probe_engine(force=True)
        return self.client.engine_status()[0], self.client.engine_status('hard')[0]

    def test_missing(self):
        self.assertEqual(self.client.probe_engine(force=True)[0], 'MISSING')
        self.assertEqual((self.client.engine_available(), self.client.engine_info()), (False, {}))
        with self.assertRaises(addon_module('core.job').JobError):
            self.client.engine_command()
        for core in ('organic', 'hard'):
            self.assertEqual(self.client.engine_status(core)[0], 'MISSING')
            self.assertEqual((self.client.engine_available(core), self.client.engine_info(core)), (False, {}))
            with self.assertRaises(addon_module('core.job').JobError):
                self.client.engine_command(core)

    def test_file_names(self):
        suffix = '.exe' if sys.platform == 'win32' else ''
        self.assertEqual((self.client.engine_file(), self.client.engine_file('organic'), self.client.engine_file('hard')),
                         ('retopro-engine' + suffix, 'retopro-engine' + suffix, 'retopro-engine-hard' + suffix))
        self.write('')
        self.write('', path=self.hard)
        self.assertEqual((self.client.engine_command(), self.client.engine_command('hard')), ([self.path], [self.hard]))
        for call in (self.client.engine_file, self.client.engine_command, self.client.engine_status,
                     self.client.engine_info, self.client.engine_available):
            with self.assertRaises(ValueError):
                call('soft')
        with self.assertRaises(ValueError):
            self.client.probe_engine(core='soft')

    @unittest.skipUnless(POSIX, 'shell scripts')
    def test_both_engines(self):
        """One status for each engine. Without a core the organic one is meant, and probe_engine asks both."""
        self.write(self.answer('organic'))
        self.assertEqual(self.states(), ('OK', 'MISSING'), 'the organic engine does not stand in for the other')
        self.assertEqual((self.client.engine_available(), self.client.engine_available('hard')), (True, False))
        self.write(self.answer('hard'), path=self.hard)
        self.assertEqual(self.states(), ('OK', 'OK'))
        self.assertEqual((self.client.engine_info()['core'], self.client.engine_info('hard')['core']),
                         ('organic', 'hard'))
        self.assertEqual(self.client.engine_info(), self.client.engine_info('organic'))
        os.remove(self.path)
        self.assertEqual(self.states(), ('MISSING', 'OK'))
        self.assertEqual((self.client.engine_info(), self.client.engine_info('hard').get('core')), ({}, 'hard'))

    @unittest.skipUnless(POSIX, 'shell scripts')
    def test_one_engine_alone(self):
        """probe_engine(core=...) starts only that engine and returns its status."""
        self.write(self.answer('organic'))
        self.write(self.answer('hard'), path=self.hard)
        self.assertEqual(self.states(), ('OK', 'OK'))
        self.write('#!/bin/sh\nexit 3\n')
        self.write('#!/bin/sh\nexit 3\n', path=self.hard)
        self.assertEqual(self.client.probe_engine(force=True, core='hard')[0], 'BLOCKED')
        self.assertEqual((self.client.engine_status()[0], self.client.engine_status('hard')[0]), ('OK', 'BLOCKED'),
                         'the organic engine was not asked again')
        self.assertEqual(self.client.probe_engine(core='organic')[0], 'OK', 'remembered')
        self.assertEqual(self.client.probe_engine(force=True, core='organic')[0], 'BLOCKED')

    @unittest.skipUnless(POSIX, 'shell scripts')
    def test_wrong_core(self):
        """An engine that names another core than its file name promises is not used."""
        for organic, hard, expected in (
                ('hard', 'organic', ('WRONG_CORE', 'WRONG_CORE')),      # the two files were swapped
                ('organic', 'organic', ('OK', 'WRONG_CORE')),           # the organic engine was copied twice
                ('custom', 'hard', ('WRONG_CORE', 'OK')),               # a build of tools/build-engine.sh --core-root
                (None, 'hard', ('OK', 'OK')),                           # no core named: an engine from before there
                ('organic', None, ('OK', 'OK')),                        # were two; the contract (6.1) says that the
                (None, None, ('OK', 'OK'))):                            # file name is then all there is to go by
            with self.subTest(organic=organic, hard=hard):
                self.write(self.answer(organic))
                self.write(self.answer(hard), path=self.hard)
                self.assertEqual(self.states(), expected)
                for core, code in zip(('organic', 'hard'), expected):
                    self.assertEqual(self.client.engine_available(core), code == 'OK')
                    self.assertEqual(self.client.engine_info(core).get('version'), '9.9' if code == 'OK' else None)
                    self.assertTrue(self.client.engine_status(core)[1])
        self.write(self.answer('organic'), path=self.hard)
        self.assertEqual(self.states()[1], 'WRONG_CORE')
        self.assertIn('organic', self.client.engine_status('hard')[1], 'the text names the core that was found')

    @unittest.skipUnless(POSIX, 'shell scripts')
    def test_overrides(self):
        """RETOPRO_ENGINE_CMD replaces the organic engine and RETOPRO_ENGINE_HARD_CMD the other one. Both are checked
        like the files in bin/."""
        self.write(self.answer('hard'), path=self.hard)
        other = self.tmp('elsewhere')
        self.write(self.answer('organic'), path=other)
        os.environ['RETOPRO_ENGINE_CMD'] = json.dumps([other])
        self.assertEqual(self.states(), ('OK', 'OK'))
        self.assertEqual((self.client.engine_command(), self.client.engine_command('hard')), ([other], [self.hard]))
        os.environ['RETOPRO_ENGINE_HARD_CMD'] = json.dumps([other])
        self.assertEqual(self.states(), ('OK', 'WRONG_CORE'))
        self.assertEqual(self.client.engine_command('hard'), [other])
        os.environ['RETOPRO_ENGINE_HARD_CMD'] = 'not json'
        self.assertEqual(self.states(), ('OK', 'MISSING'))
        self.assertIn('RETOPRO_ENGINE_HARD_CMD', self.client.engine_status('hard')[1])
        with self.assertRaisesRegex(addon_module('core.job').JobError, 'RETOPRO_ENGINE_HARD_CMD'):
            self.client.engine_command('hard')

    @unittest.skipUnless(POSIX, 'shell scripts')
    def test_status(self):
        version = '{"tool":"retopro-engine","version":"9.9","protocol":%s,"capabilities":["flow"]}'
        for text, code in ((f"#!/bin/sh\necho '{version % 1}'\n", 'OK'), (f"#!/bin/sh\necho '{version % 2}'\n", 'MISMATCH'),
                           ('no program at all', 'BLOCKED'), ('#!/no/such/shell\n', 'BLOCKED'),
                           ('#!/bin/sh\nexit 3\n', 'BLOCKED'), ('#!/bin/sh\nkill -9 $$\n', 'BLOCKED'),
                           ('#!/bin/sh\n', 'BLOCKED')):
            with self.subTest(text):
                self.write(text)
                status = self.client.probe_engine(force=True)
                self.assertEqual(status[0], code)
                self.assertTrue(status[1])
                self.assertEqual(self.client.engine_status(), status)
                self.assertEqual(self.client.engine_info().get('version'), '9.9' if code == 'OK' else None)
        self.write(f"#!/bin/sh\necho '{version % 1}'\n")
        self.assertEqual(self.client.probe_engine()[0], 'BLOCKED', 'remembered until somebody asks again')
        self.assertEqual(self.client.probe_engine(force=True)[0], 'OK')

    @unittest.skipUnless(POSIX, 'shell scripts')
    def test_engine_that_hangs(self):
        self.write('#!/bin/sh\nexec sleep 30\n')
        with replaced(self.client, 'PROBE_TIMEOUT', .3):
            began = time.monotonic()
            self.assertEqual(self.client.probe_engine(force=True)[0], 'BLOCKED')
        self.assertLess(time.monotonic() - began, 5)

    @unittest.skipUnless(POSIX, 'no executable bit')
    def test_executable_bit(self):
        self.write('#!/bin/sh\n', 0o644)
        self.assertEqual(self.client.engine_command(), [self.path])
        self.assertTrue(os.access(self.path, os.X_OK), 'repaired')

    @unittest.skipUnless(POSIX, 'no executable bit')
    def test_read_only_folder(self):
        self.write('#!/bin/sh\n', 0o644)
        change = os.chmod

        def chmod(path, mode, **options):
            if path == self.path:
                raise PermissionError(1, 'Operation not permitted', path)
            change(path, mode, **options)
        with replaced(os, 'chmod', chmod):
            copy, = self.client.engine_command()
            self.assertNotEqual(copy, self.path)
            self.addCleanup(shutil.rmtree, os.path.dirname(copy), True)
            self.assertTrue(os.access(copy, os.X_OK))
            first = os.stat(copy).st_ino
            self.assertEqual((self.client.engine_command(), os.stat(copy).st_ino), ([copy], first), 'copied once')

    def test_command_lines(self):
        self.write('')
        got = self.client.engine_argv('i', 'o', 'r', 'g', {
            'target_quads': 5000, 'sharp_angle': 80.0, 'keep_openings': True, 'symmetry_plane': (1.0, 0.0, 0.0, -.5),
            'adaptivity': np.float32(.5), 'dump_dir': None})
        self.assertEqual(got[1:], ['--input', 'i', '--output', 'o', '--report', 'r', '--guides', 'g', '--target-quads',
                                   '5000', '--sharp-angle', '80.0', '--keep-openings', '1', '--symmetry-plane',
                                   '1.0,0.0,0.0,-0.5', '--adaptivity', '0.5'])
        self.assertNotIn('--guides', self.client.engine_argv('i', 'o', 'r', None, {}))
        self.write('', path=self.hard)
        self.assertEqual(self.client.engine_argv('i', 'o', 'r', None, {'target_quads': 50})[0], self.path)
        self.assertEqual(self.client.engine_argv('i', 'o', 'r', None, {'target_quads': 50}, 'hard'),
                         [self.hard, '--input', 'i', '--output', 'o', '--report', 'r', '--target-quads', '50'])
        got = self.client.worker_argv('bake_worker.py', '/job.json')
        self.assertEqual(got, [bpy.app.binary_path, '-b', '--factory-startup', '--python-exit-code', '6', '--python',
                               os.path.join(self.client.ROOT, 'workers', 'bake_worker.py'), '--', '/job.json'])
        folder = self.tmp('job')
        env = self.client.child_env(folder)
        self.assertEqual(env['VECLIB_MAXIMUM_THREADS'], '1')
        for name in ('RESOURCES', 'CONFIG', 'SCRIPTS', 'EXTENSIONS'):
            self.assertTrue(env[f'BLENDER_USER_{name}'].startswith(os.path.join(folder, 'profile')))
            self.assertTrue(os.path.isdir(env[f'BLENDER_USER_{name}']))


class Links(RetoProTest):
    def setUp(self):
        super().setUp()
        self.scene = addon_module('core.scene')
        self.head = assets.to_object('Head', *assets.sphere(2))
        self.pick_source(self.head)

    def low(self, name='Low', role='LOW'):
        data = bpy.data.grease_pencils.new(name) if role == 'GUIDES' else self.head.data.copy()
        obj = bpy.data.objects.new(name, data)
        self.scene.link_beside(self.ctx, obj, self.head)
        obj.retopro.role, obj.retopro.source = role, self.head
        return obj

    def test_copy_that_sorts_first(self):
        low = self.make_low(self.head, 100)
        for obj in self.ctx.selected_objects:
            obj.select_set(False)
        low.select_set(True)
        self.ctx.view_layer.objects.active = low
        self.assertEqual(bpy.ops.object.duplicate(), {'FINISHED'})
        copy = self.ctx.view_layer.objects.active
        copy.name = 'AAA'
        self.assertEqual((copy.retopro.role, copy.retopro.source), ('LOW', self.head), 'the trap')
        self.assertEqual(self.scene.find_low(self.ctx), low)
        path = self.tmp('scene.blend')
        name = low.name
        bpy.ops.wm.save_as_mainfile(filepath=path)
        bpy.ops.wm.open_mainfile(filepath=path)
        low = self.scene.find_low(self.ctx)
        self.assertEqual(low.name, name)
        self.delete_like_user(low)
        self.assertIsNone(self.scene.find_low(self.ctx))
        self.assertEqual(addon_module('core.steps').steps()[2].blocker(self.ctx), 'Generate a retopology first')

    def test_without_a_link_only_a_single_match_counts(self):
        first = self.low()
        self.assertEqual(self.scene.find_low(self.ctx), first)
        self.assertIsNone(self.scene.find_guides(self.ctx))
        second = self.low()
        self.assertIsNone(self.scene.find_low(self.ctx))
        self.scene.set_link(self.ctx, self.head, low=second)
        self.assertEqual(self.scene.find_low(self.ctx, self.head), second)

    def test_set_and_clear(self):
        low, guides = self.low(), self.low('Guides', 'GUIDES')
        self.scene.set_link(self.ctx, self.head, low=low)
        self.scene.set_link(self.ctx, self.head, guides=guides)
        self.assertEqual((self.scene.find_low(self.ctx), self.scene.find_guides(self.ctx)), (low, guides))
        self.assertEqual(len(self.settings.links), 1)
        self.scene.clear_links(self.ctx, self.head)
        self.assertEqual(len(self.settings.links), 0)
        other = assets.to_object('Other', *assets.cube(1))
        self.scene.set_link(self.ctx, self.head, low=low)
        self.delete_like_user(self.head)
        self.assertIsNone(self.scene.find_low(self.ctx))
        self.scene.set_link(self.ctx, other)
        self.assertEqual([i.source for i in self.settings.links], [other], 'links of deleted sources go')

    def test_alive(self):
        alive, by_uid = self.scene.alive, self.scene.object_by_uid
        uid = self.head.session_uid
        self.assertTrue(alive(self.ctx, self.head))
        self.assertEqual(by_uid(self.ctx, uid), self.head)
        self.assertFalse(alive(self.ctx, None))
        fresh = bpy.data.objects.new('Fresh', None)
        self.assertFalse(alive(self.ctx, fresh))
        self.ctx.scene.collection.objects.link(fresh)
        self.assertTrue(alive(self.ctx, fresh), 'also a moment after linking')
        self.delete_like_user(self.head)
        self.assertFalse(alive(self.ctx, self.head))
        self.assertIsNone(by_uid(self.ctx, uid))
        bpy.data.objects.remove(fresh)
        self.assertFalse(alive(self.ctx, fresh))

    def test_link_beside(self):
        group = bpy.data.collections.new('Group')
        self.ctx.scene.collection.children.link(group)
        group.objects.link(self.head)
        self.ctx.scene.collection.objects.unlink(self.head)
        self.assertEqual(list(self.low().users_collection), [group])
        loose = bpy.data.objects.new('Loose', None)
        obj = bpy.data.objects.new('x', None)
        self.scene.link_beside(self.ctx, obj, loose)
        self.assertEqual(list(obj.users_collection), [self.ctx.scene.collection])

    def test_link_beside_an_excluded_collection(self):
        """The source's first collection is switched off in the view layer and the source is seen through a second
        one: a new object must be usable all the same, or it could be neither shown nor read."""
        root = self.ctx.scene.collection
        off, on = bpy.data.collections.new('A off'), bpy.data.collections.new('B on')
        for group in (off, on):
            root.children.link(group)
            group.objects.link(self.head)
        root.objects.unlink(self.head)
        self.ctx.view_layer.layer_collection.children['A off'].exclude = True
        self.assertEqual(self.head.users_collection[0], off, 'the test needs the excluded one to come first')
        bridge = addon_module('core.mesh_bridge')
        self.assertTrue(bridge.in_view_layer(self.ctx, self.head))
        low = self.low()
        self.assertEqual(set(low.users_collection), {off, root})
        self.assertTrue(bridge.in_view_layer(self.ctx, low))
        self.scene.style_low(low, 'HIDDEN')
        self.assertTrue(low.hide_get())
        self.scene.link_beside(self.ctx, low, self.head)
        self.assertEqual(len(low.users_collection), 2, 'calling it twice links nothing twice')

    def test_a_converted_low_is_not_the_low(self):
        """Object > Convert keeps the object, its role and its link. Whoever asks for the low-res reads mesh data."""
        low = self.make_low(self.head, 100)
        self.assertEqual(self.scene.find_low(self.ctx), low)
        for obj in self.ctx.selected_objects:
            obj.select_set(False)
        low.select_set(True)
        self.ctx.view_layer.objects.active = low
        self.assertEqual(bpy.ops.object.convert(target='POINTCLOUD'), {'FINISHED'})
        self.assertEqual((low.type, low.retopro.role), ('POINTCLOUD', 'LOW'))
        self.assertTrue(self.scene.alive(self.ctx, low))
        self.assertIsNone(self.scene.find_low(self.ctx))
        self.assertEqual(addon_module('uv.api').uv_layer(self.ctx), '')
        self.assertIsNone(addon_module('bake.api').last_bake(self.ctx))
        self.wizard = self.settings.wizard
        for step in STEPS:
            self.wizard.step, self.wizard.furthest = step, 5
            self.assertTrue(self.draw_wizard(), step)
        # Nor is it adopted by its role when nothing is linked.
        self.scene.clear_links(self.ctx, self.head)
        self.settings.cleared.clear()
        self.assertIsNone(self.scene.find_low(self.ctx))
        mesh = self.low()
        self.assertEqual(self.scene.find_low(self.ctx), mesh, 'the one mesh with the role')

    def test_converted_guides_are_not_the_guides(self):
        """The same for the guide object: every user of it reads Grease Pencil layers."""
        api = addon_module('guides.api')
        ring = [(.6 * math.cos(a), .6 * math.sin(a), .8) for a in np.linspace(0, 2 * math.pi, 16, endpoint=False)]
        api.add_stroke(self.ctx, 'LOOP', ring, closed=True)
        guides = self.scene.find_guides(self.ctx)
        self.assertEqual((guides.type, api.counts(self.ctx)['LOOP']), ('GREASEPENCIL', 1))
        for obj in self.ctx.selected_objects:
            obj.select_set(False)
        guides.select_set(True)
        self.ctx.view_layer.objects.active = guides
        self.assertEqual(bpy.ops.object.convert(target='MESH'), {'FINISHED'})
        self.assertEqual((guides.type, guides.retopro.role), ('MESH', 'GUIDES'))
        self.assertIsNone(self.scene.find_guides(self.ctx))
        self.assertFalse(api.has_strokes(self.ctx))
        self.assertEqual(api.extract(self.ctx, spacing=.05), [])
        self.settings.wizard.step, self.settings.wizard.furthest = 'GUIDES', 1
        self.assertTrue(self.draw_wizard())
        api.add_stroke(self.ctx, 'FLOW', ring[:6])
        fresh = self.scene.find_guides(self.ctx)
        self.assertEqual(fresh.type, 'GREASEPENCIL')
        self.assertNotEqual(fresh, guides, 'the converted object is left to the user')
        self.assertEqual(api.counts(self.ctx)['FLOW'], 1)

    def test_stage_of_every_step(self):
        low = self.make_low(self.head, 100)
        guides = addon_module('guides.api').ensure(self.ctx)
        self.make_bake(low)
        wire, plain = ('WIRE', True, False), ('TEXTURED', False, False)
        self.use_fake_engine()
        for step, visible, style in zip(addon_module('core.steps').steps(),
                                        ((1, 0, 0), (1, 0, 1), (1, 1, 1), (0, 1, 0), (1, 1, 0), (0, 1, 0)),
                                        (None, None, wire, plain, wire, plain)):
            with self.subTest(step.id):
                step.enter(self.ctx)
                self.assertEqual(tuple(int(o.visible_get()) for o in (self.head, low, guides)), visible)
                if style:
                    self.assertEqual((low.display_type, low.show_in_front, low.show_wire), style)
                step.leave(self.ctx)

    def test_styles(self):
        low = self.make_low(self.head, 100)
        for style, wanted in (('WIRE', ('WIRE', True, False)), ('HIDDEN', None), ('SOLID', ('TEXTURED', False, True)),
                              ('PLAIN', ('TEXTURED', False, False))):
            self.scene.style_low(low, style)
            self.assertEqual(low.visible_get(), wanted is not None)
            if wanted:
                self.assertEqual((low.display_type, low.show_in_front, low.show_wire), wanted)
        self.settings.generate.display = 'HIDDEN'
        self.assertFalse(low.visible_get(), 'the setting works at once')
        low.modifiers.new('RetoPro Preview Subdivision', 'SUBSURF')
        for obj in (low, low, None):
            self.scene.remove_preview_modifier(obj)
        self.assertEqual(len(low.modifiers), 0)

    def test_missing_objects_are_skipped(self):
        low = self.make_low(self.head, 100)
        group = bpy.data.collections.new('Off')
        self.ctx.scene.collection.children.link(group)
        group.objects.link(low)
        self.ctx.scene.collection.objects.unlink(low)
        self.ctx.view_layer.layer_collection.children['Off'].exclude = True
        self.scene.set_stage(self.ctx, source=True, low=True, guides=True)
        self.scene.style_low(None, 'WIRE')
        self.ctx.view_layer.layer_collection.children['Off'].exclude = False
        self.delete_like_user(low)
        self.scene.set_stage(self.ctx, source=True, low=True, guides=True)
        self.scene.style_low(low, 'SOLID')

    def test_diagonal_and_plane(self):
        self.head.matrix_world = Matrix.LocRotScale((1, 2, 3), Matrix.Rotation(.5, 3, 'Z'), (-2, 3, 1))
        self.ctx.view_layer.update()
        size = np.ptp(assets.sphere(2)[0], axis=0) * (2, 3, 1)
        self.assertAlmostEqual(self.scene.world_diagonal(self.head), float(np.linalg.norm(size)), places=4)
        *normal, d = self.scene.symmetry_plane(self.head)
        self.assertAlmostEqual(Vector(normal).length, 1, places=6)
        self.assertAlmostEqual(Vector(normal).dot(self.head.matrix_world @ Vector((0, 5, 7))), d, places=4)
        self.assertGreater(Vector(normal).dot(self.head.matrix_world @ Vector((1, 0, 0))), d, 'towards local +X')
        parent = bpy.data.objects.new('Parent', None)
        self.ctx.scene.collection.objects.link(parent)
        parent.scale, self.head.parent = (1, 3, 1), parent
        self.ctx.view_layer.update()
        with self.assertRaises(ValueError):
            self.scene.symmetry_plane(self.head)


class Steps(RetoProTest):
    def setUp(self):
        super().setUp()
        self.steps, self.wizard = addon_module('core.steps'), self.settings.wizard
        self.head = assets.to_object('Head', *assets.sphere(3))
        self.pick_source(self.head)
        self.use_fake_engine()

    def test_source_deleted_between_the_steps(self):
        self.make_bake(self.make_low(self.head, 100))
        for step in STEPS:
            self.assertEqual(self.wizard.step, step)
            if step != 'DONE':
                press('step_next')
        self.delete_like_user(self.head)
        self.assertEqual(self.steps.steps()[0].blocker(self.ctx), 'The source was deleted. Pick a high-res mesh')
        for step in STEPS:
            self.wizard.step = step
            self.assertTrue(self.draw_wizard(), 'every screen still draws')
            self.assertEqual(self.steps.reachable(self.ctx, step), step == 'SOURCE')
        self.wizard.step = 'BAKE'
        self.assertEqual(press('step_goto', step='SOURCE'), {'FINISHED'})
        self.assertFalse(bpy.ops.retopro.step_next.poll())

    def test_reachable_and_complete(self):
        for furthest in range(6):
            self.wizard.furthest = furthest
            for i, step in enumerate(STEPS):
                self.assertEqual(self.steps.reachable(self.ctx, step), i <= min(furthest, 2), 'no low-res yet')
                self.assertEqual(self.steps.complete(self.ctx, step), i < min(furthest, 2))
        self.make_bake(self.make_low(self.head, 100))
        self.assertTrue(self.steps.reachable(self.ctx, 'DONE') and self.steps.complete(self.ctx, 'BAKE'))

    def test_invalidate_after(self):
        self.wizard.furthest = 5
        for step, left in (('UV', 3), ('BAKE', 3), ('GENERATE', 2), ('SOURCE', 0)):
            self.steps.invalidate_after(self.ctx, step)
            self.assertEqual(self.wizard.furthest, left)

    def test_stale(self):
        def broken(context):
            raise KeyError('x')
        module, uv = addon_module('generate.step'), addon_module('uv.step')
        old = dataclasses.replace(module.STEP, stale=lambda context: 'Old')
        with replaced(uv, 'STEP', dataclasses.replace(uv.STEP, stale=broken)), replaced(module, 'STEP', old):
            for furthest, wanted in ((1, {}), (2, {'GENERATE': 'Old'}), (3, {'GENERATE': 'Old'})):
                self.wizard.furthest = furthest
                self.steps.refresh_stale(self.ctx)
                self.assertEqual(self.runtime.stale, wanted)

    def test_stale_notices_belong_to_one_scene(self):
        """A second scene of the file has its own results: it must not show the notices of the first one."""
        module = addon_module('generate.step')
        first = self.ctx.scene
        self.assertEqual(self.runtime.stale_scene, 0)
        self.runtime.stale = {'UV': 'Set by hand'}
        self.assertEqual(self.runtime.stale_in(first), {'UV': 'Set by hand'}, 'not tied to a scene yet')
        with replaced(module, 'STEP', dataclasses.replace(module.STEP, stale=lambda context: 'Old')):
            self.wizard.furthest = 2
            self.steps.refresh_stale(self.ctx)
            self.assertEqual(self.runtime.stale_scene, first.session_uid)
            self.assertEqual(self.runtime.stale_in(first), {'GENERATE': 'Old'})
            second = bpy.data.scenes.new('Second')
            self.ctx.window.scene = second
            self.assertEqual(self.ctx.scene, second)
            self.assertEqual(self.runtime.stale_in(second), {})
            self.assertNotIn('Old', harness.screen_text(self.draw_wizard()))
            self.steps.invalidate_after(self.ctx, 'SOURCE')
            self.assertEqual(self.runtime.stale, {'GENERATE': 'Old'}, 'the other scene keeps its notices')
            self.ctx.window.scene = first
            self.assertEqual(self.runtime.stale_in(first), {'GENERATE': 'Old'})
            self.wizard.step = 'GENERATE'
            self.assertIn('Old', harness.screen_text(self.draw_wizard()))
            self.steps.invalidate_after(self.ctx, 'SOURCE')
            self.assertEqual(self.runtime.stale, {})
        self.runtime.reset()
        self.assertEqual((self.runtime.stale, self.runtime.stale_scene), ({}, 0))


class Bridge(RetoProTest):
    def setUp(self):
        super().setUp()
        self.bridge, self.error = addon_module('core.mesh_bridge'), addon_module('core.job').JobError

    def volume(self, co, tris):
        p = (co - co.mean(0)).astype(np.float64)[tris]
        return np.einsum('ij,ij->', p[:, 0], np.cross(p[:, 1], p[:, 2]))

    def test_round_trip(self):
        for scale in ((2, .5, 1), (-2, .5, 1)):
            head = assets.to_object('Head', *assets.blob(4))
            head.matrix_world = Matrix.LocRotScale((3, -2, 1), Matrix.Rotation(.7, 3, 'Y'), scale)
            self.ctx.view_layer.update()
            with self.assert_source_untouched(head):
                co, tris = self.bridge.world_triangles(self.ctx, head)
            self.assertEqual((co.dtype, tris.dtype, tris.shape[1]), (np.float32, np.int32, 3))
            self.assertGreater(self.volume(co, tris), 0)
            rigid = self.bridge.rigid_matrix(head)
            np.testing.assert_allclose(rigid.to_scale(), 1, atol=1e-6)
            self.assertGreater(rigid.determinant(), 0)
            for matrix in (rigid, head.matrix_world):
                me = self.bridge.build_mesh('Low', co, tris.ravel(), np.arange(0, tris.size + 1, 3), matrix)
                low = bpy.data.objects.new('Low', me)
                self.ctx.scene.collection.objects.link(low)
                low.matrix_world = matrix
                self.ctx.view_layer.update()
                again, faces = self.bridge.world_triangles(self.ctx, low)
                np.testing.assert_allclose(again, co, atol=3e-6)
                self.assertGreater(self.volume(again, faces), 0)

    def test_multires_is_read_at_its_top_level(self):
        bpy.ops.mesh.primitive_cube_add()
        cube = self.ctx.object
        modifier = cube.modifiers.new('m', 'MULTIRES')
        for _ in range(3):
            bpy.ops.object.multires_subdivide(modifier='m')
        modifier.levels = 1
        key = self.bridge.fingerprint(self.ctx, cube)
        self.assertEqual(len(self.bridge.world_triangles(self.ctx, cube)[1]), 6 * 64 * 2)
        flat = self.bridge.flatten(self.ctx, cube, 'Flat')
        self.assertEqual((flat.name, len(flat.polygons)), ('Flat', 6 * 64))
        self.assertEqual((modifier.levels, self.bridge.fingerprint(self.ctx, cube)), (1, key))

    def test_fingerprint(self):
        head = assets.to_object('Head', *assets.sphere(2))
        head.modifiers.new('s', 'SUBSURF').levels = 1

        def key(**options):
            return self.bridge.fingerprint(self.ctx, head, **options)
        evaluated, base = key(), key(evaluated=False)
        self.assertNotEqual(evaluated, base)
        head.location.x = 4
        head.hide_set(True)
        self.assertEqual(key(), evaluated, 'moving or hiding is no change of shape')
        head.hide_viewport = True
        self.assertEqual((key(), head.hide_viewport), (evaluated, True))
        layer = head.data.uv_layers.new(name='uv')
        with_uv = key(evaluated=False, uv_layer='uv')
        layer.uv[0].vector.x += .1
        self.assertNotEqual(key(evaluated=False, uv_layer='uv'), with_uv)
        self.assertEqual(key(evaluated=False), base)
        head.data.vertices[0].co.x += 1e-3
        head.data.update()
        self.assertNotEqual(key(evaluated=False), base)
        self.assertNotEqual(key(), evaluated)

    def test_refuses_what_it_cannot_read(self):
        head = assets.to_object('Head', *assets.sphere(1))
        for prepare, text in ((lambda: setattr(head, 'scale', (1, 0, 1)), 'zero'),
                              (lambda: setattr(head, 'scale', (1, 1, 1)) or self.edit(head), 'Object Mode')):
            prepare()
            self.ctx.view_layer.update()
            with self.assertRaisesRegex(self.error, text):
                self.bridge.world_triangles(self.ctx, head)
        bpy.ops.object.mode_set(mode='OBJECT')
        empty = assets.to_object('Empty', np.empty((0, 3)), np.empty((0, 3)))
        for read in (self.bridge.world_triangles, lambda c, o: self.bridge.flatten(c, o, 'x')):
            with self.assertRaisesRegex(self.error, 'no faces'):
                read(self.ctx, empty)
        self.pick_source(head)                           # as in the wizard: a pointer keeps the deleted object
        self.delete_like_user(head)
        with self.assertRaisesRegex(self.error, 'view layer'):
            self.bridge.world_triangles(self.ctx, head)

    def edit(self, obj):
        self.ctx.view_layer.objects.active = obj
        bpy.ops.object.mode_set(mode='EDIT')

    def test_refuses_a_damaged_result(self):
        co = np.zeros((3, 3))
        for points, corners, offsets in ((co, [0, 1, 3], [0, 3]), (co, [0, 1, -1], [0, 3]), (co, [0, 1], [0, 2]),
                                         (co, [0, 1, 2], [0, 2]), (co * np.nan, [0, 1, 2], [0, 3])):
            with self.assertRaises(self.error):
                self.bridge.build_mesh('x', points, corners, offsets, Matrix())


class Shading(RetoProTest):
    def test_set_and_restore(self):
        viewport = addon_module('core.viewport')
        views = [a.spaces.active.shading for s in bpy.data.screens for a in s.areas if a.type == 'VIEW_3D']
        self.assertTrue(views)

        def state():
            return [(v.type, v.color_type, tuple(v.single_color)) for v in views]
        old = state()
        viewport.set_shading(self.ctx, type='MATERIAL')
        viewport.set_shading(self.ctx, type='SOLID', color_type='TEXTURE')
        self.assertEqual({v.color_type for v in views}, {'TEXTURE'})
        for _ in range(2):
            viewport.restore_shading(self.ctx)
            self.assertEqual(state(), old)


class Lookups(RetoProTest):
    """What the packages tell each other, with real data."""

    def setUp(self):
        super().setUp()
        self.head = assets.to_object('Head', *assets.sphere(4))
        self.pick_source(self.head)

    def fixed_copy(self):
        api = addon_module('source.api')
        copy = assets.to_object('Fixed', *assets.sphere(2))
        copy.retopro.role, copy.retopro.source = 'PREPARED', self.head
        copy['retopro_source_key'], copy['retopro_copy_key'] = api.source_key(self.ctx, refresh=True), 'copy'
        self.settings.source.prepared = copy
        return copy

    def test_fixed_copy(self):
        api, props = addon_module('source.api'), self.settings.source
        before = api.input_key(self.ctx, refresh=True)
        copy = self.fixed_copy()
        self.assertEqual((api.prepared_state(self.ctx), api.get_engine_input(self.ctx)), ('OK', copy))
        self.assertNotEqual(api.input_key(self.ctx), before)
        props.use_prepared = False
        self.assertEqual((api.prepared_state(self.ctx), api.get_engine_input(self.ctx)), ('', self.head))
        self.assertEqual(api.input_key(self.ctx), before)
        props.use_prepared = True
        self.head.data.vertices[0].co.z += .1
        self.head.data.update()
        self.assertEqual(api.prepared_state(self.ctx), 'OK', 'not known before a refresh')
        self.assertEqual(api.prepared_state(self.ctx, refresh=True), 'STALE')
        self.assertEqual(api.get_engine_input(self.ctx), self.head)
        self.delete_like_user(copy)
        self.assertEqual(api.prepared_state(self.ctx), '')

    def test_another_source_drops_the_copy(self):
        api, props = addon_module('source.api'), self.settings.source
        copy = self.fixed_copy()
        self.settings.wizard.furthest = 4
        props.object = self.head
        self.assertEqual((props.prepared, self.settings.wizard.furthest), (copy, 4), 'the same source again')
        other = assets.to_object('Other', *assets.cube(2))
        props.object = other
        self.assertIsNone(props.prepared)
        self.assertNotIn('Fixed', bpy.data.objects)
        self.assertEqual((self.settings.wizard.furthest, api.get_engine_input(self.ctx)), (0, other))

    def test_health_belongs_to_the_mesh(self):
        api, props = addon_module('source.api'), self.settings.source
        self.assertIsNone(api.health(self.ctx))
        props.health_key, props.health_json = api.source_key(self.ctx, refresh=True), '{"holes": 1}'
        self.assertEqual(api.health(self.ctx), {'holes': 1})
        self.head.data.vertices[0].co.z += .1
        self.head.data.update()
        api.source_key(self.ctx, refresh=True)
        self.assertIsNone(api.health(self.ctx))

    def draw_strokes(self):
        """One stroke of each kind with Blender's own brush."""
        from bpy_extras.view3d_utils import location_3d_to_region_2d
        from mathutils import Euler
        guides = addon_module('guides.api').ensure(self.ctx)
        for obj in (self.head, guides):
            obj.select_set(True)
        self.ctx.view_layer.objects.active = guides
        with self.viewport() as view:
            view.region_3d.view_rotation = Euler((math.pi / 2, 0, 0)).to_quaternion()
            view.region_3d.view_location, view.region_3d.view_distance = (0, 0, 0), 6
            view.region_3d.update()
            bpy.ops.object.mode_set(mode='PAINT_GREASE_PENCIL')
            self.ctx.scene.tool_settings.gpencil_stroke_placement_view3d = 'SURFACE'
            stroke = []
            for i, x in enumerate(np.linspace(-.5, .5, 20)):
                mouse = tuple(location_3d_to_region_2d(view.region, view.region_3d, Vector((x, -1, 0))))
                stroke.append({'name': '', 'location': (0, 0, 0), 'mouse': mouse, 'mouse_event': mouse, 'pressure': 1.0,
                               'size': 20, 'x_tilt': 0, 'y_tilt': 0, 'time': i * .01, 'is_start': i == 0})
            for i in range(4):
                guides.active_material_index = i
                guides.data.layers.active = guides.data.layers[i]
                self.assertEqual(bpy.ops.grease_pencil.brush_stroke(stroke=stroke), {'FINISHED'})
        return guides

    def test_drawn_strokes(self):
        api = addon_module('guides.api')
        guides = self.draw_strokes()
        self.assertTrue(api.is_drawing(self.ctx))
        self.assertTrue(self.draw_wizard())
        self.assertEqual(api.counts(self.ctx), dict.fromkeys(assets.KINDS, 1))
        self.assertTrue(api.has_strokes(self.ctx, ('SEAM',)))
        self.assertEqual(api.stroke_ids(self.ctx), set(), 'not stamped yet')
        point = guides.matrix_world @ guides.data.layers['Flow'].frames[0].drawing.strokes[0].points[0].position
        self.assertAlmostEqual(point.length, 1, delta=.02, msg='on the surface')
        bpy.ops.object.mode_set(mode='OBJECT')
        self.assertFalse(api.is_drawing(self.ctx))
        self.settings.guides.session_json = '{}x'
        self.assertTrue(api.is_drawing(self.ctx), 'drawing was not finished before the file was saved')
        self.settings.guides.session_json = ''

    def test_guide_object(self):
        guides = addon_module('guides.api').ensure(self.ctx)
        self.assertEqual([layer.name for layer in guides.data.layers], ['Flow', 'Loop', 'Density', 'Seam'])
        self.assertEqual([m['retopro_guide_type'] for m in guides.data.materials], list(assets.KINDS))
        self.assertEqual([[f.frame_number for f in layer.frames] for layer in guides.data.layers], [[-100000]] * 4)
        self.assertEqual((guides.name, guides.hide_render, guides.matrix_local),
                         ('Head_retopro_guides', True, Matrix.Identity(4)))

    def test_unfollowed(self):
        low = self.make_low(self.head, 100)
        guides = addon_module('guides.api').ensure(self.ctx)
        drawing = guides.data.layers['Flow'].frames[0].drawing
        drawing.add_strokes([3] * 6)
        drawing.attributes.new('retopro_id', 'INT', 'CURVE').data.foreach_set('value', [1, 2, 3, 4, 5, 6])
        self.assertEqual(addon_module('guides.api').stroke_ids(self.ctx), {1, 2, 3, 4, 5, 6})
        records = [(1, 'followed', ''), (1, 'not_followed', 'conflict'), (2, 'ignored', 'other_side'),
                   (2, 'followed', ''), (3, 'partly', 'unknown'), (4, 'ignored', 'disabled'),
                   (9, 'not_followed', 'unknown')]
        low.retopro.report_json = json.dumps({
            'strokes': [{'id': i, 'type': 'loop', 'status': s, 'reason': r} for i, s, r in records],
            'addon': {'members': {'3': [3, 5]}}})
        got = [(e['id'], e['kind'], e['status'], e['reason']) for e in addon_module('generate.api').unfollowed(self.ctx)]
        self.assertEqual(sorted(got), [(1, 'LOOP', 'not_followed', 'conflict'), (3, 'LOOP', 'partly', 'unknown'),
                                       (4, 'LOOP', 'ignored', 'disabled'), (5, 'LOOP', 'partly', 'unknown')])

    def test_uv_state(self):
        api = addon_module('uv.api')
        self.assertEqual(api.uv_layer(self.ctx), '')
        low = self.make_low(self.head, 100)
        low.data.edges[3].use_seam = True
        self.assertTrue(api.has_user_work(low), 'a seam marked by hand')
        low.data.attributes.new('retopro_auto_seam', 'BOOLEAN', 'EDGE').data[3].value = True
        self.assertFalse(api.has_user_work(low), 'our own seam')
        mine = low.data.uv_layers.new(name='Mine')
        mine.active_render = True
        self.assertEqual(api.uv_layer(self.ctx), 'RetoProUV', 'the recorded map wins')
        self.assertTrue(api.has_user_work(low))
        low.retopro.uv_layer = 'Gone'
        self.assertEqual(api.uv_layer(self.ctx), 'Mine')

    def test_manual_cage(self):
        bake, low = self.settings.bake, self.make_low(self.head, 100)
        bake.cage_mode = 'MANUAL'
        diagonal = addon_module('core.scene').world_diagonal(self.head)
        np.testing.assert_allclose((bake.cage_extrusion, bake.cage_ray_distance), (.02 * diagonal, .04 * diagonal), 1e-5)
        bake.cage_mode, bake.cage_extrusion, bake.cage_ray_distance = 'AUTO', 0, 0
        cage = self.make_bake(low)['maps']['NORMAL']['cage']
        bake.cage_mode = 'MANUAL'
        np.testing.assert_allclose((bake.cage_extrusion, bake.cage_ray_distance),
                                   (cage['extrusion'], cage['ray_distance']), 1e-5)


WORKER = """
import os, sys
sys.path.insert(0, {workers!r})
import _bootstrap
from retopro.core import exchange, mesh_bridge, worker_util

def main(job, out):
    import bpy, numpy
    mode = job['mode']
    if mode == 'fail': raise worker_util.WorkerFail('not_manifold', 3, 'Not manifold')
    if mode == 'mesh': exchange.read_mesh(job['input'])
    if mode == 'boom': raise KeyError('boom')
    if mode == 'nothing': return
    out.progress(.5, 'Half'); out.progress(.2, 'Back')
    out.warn('guides_ignored', 'Guides are ignored')
    out.finish(dict(objects=len(bpy.data.objects), world=bpy.context.scene.world is None, nan=float('nan'),
                    number=numpy.float32(.5), operators=len(dir(bpy.ops.retopro)),
                    config=bpy.utils.user_resource('CONFIG')), 'incomplete' if mode == 'part' else 'ok')

worker_util.run(main, 'quadriflow')
"""


class Workers(RetoProTest):
    """core/worker_util.py in real child Blenders, started like Generate and Bake start them."""

    def start(self, mode, script=None, **changes):
        client, job = addon_module('core.engine_client'), addon_module('core.job')
        folder = self.tmp(mode + '-' + '-'.join(changes))
        os.makedirs(folder)
        report, path, mesh = (os.path.join(folder, n) for n in ('report.json', 'job.json', 'in.rpmesh'))
        with open(mesh, 'w') as fh:
            fh.write('not a mesh')
        with open(path, 'w', encoding='utf-8') as fh:
            json.dump({'schema': 1, 'kind': 'quadriflow', 'report': report, 'mode': mode, 'input': mesh, **changes}, fh)
        if script is None:
            script = self.tmp('worker.py')
            with open(script, 'w', encoding='utf-8') as fh:
                fh.write(WORKER.format(workers=os.path.join(client.ROOT, 'workers')))
        job = job.Job(job.JobSpec(client.worker_argv(script, path), report, None, client.child_env(folder)))
        self.addCleanup(job.cancel)
        self.assertNotEqual(job.wait(60), job.RUNNING)
        return job, folder

    def test_success(self):
        job, folder = self.start('ok')
        self.assertEqual(job.state, job.DONE, job.error + job.log)
        report = job.report
        self.assertEqual([report[k] for k in ('schema', 'tool', 'status', 'objects', 'world', 'nan', 'number', 'operators')],
                         [1, 'quadriflow-worker', 'ok', 0, True, None, .5, 0])
        self.assertTrue(os.path.realpath(report['config']).startswith(os.path.realpath(folder)),
                        "never the user's own settings")
        self.assertEqual([w['code'] for w in job.warnings], ['guides_ignored'])
        job, _ = self.start('part')
        self.assertEqual((job.state, job.partial), (job.DONE, True))

    def test_failures(self):
        for mode, changes, code in (('fail', {}, 'not_manifold'), ('mesh', {}, 'bad_mesh'), ('boom', {}, 'internal'),
                                    ('nothing', {}, 'internal'), ('ok', {'schema': 2}, 'usage'),
                                    ('ok', {'kind': 'bake'}, 'usage')):
            with self.subTest(mode=mode, **changes):
                job, _ = self.start(mode, **changes)
                self.assertEqual((job.state, job.error_code, job.started), (job.FAILED, code, True))
                self.assertTrue(job.error)

    def test_shipped_workers_start(self):
        for script in ('quadriflow_worker.py', 'bake_worker.py'):
            job, _ = self.start(script, script, kind='nonsense')
            self.assertEqual((job.state, job.error_code), (job.FAILED, 'usage'), job.log)


class DevInstall(unittest.TestCase):
    def call(self, *arguments):
        return subprocess.run([harness.python_executable(), '-B', os.path.join(assets.ROOT, 'tools', 'dev_install.py'),
                               *arguments], capture_output=True, text=True, timeout=60)

    def test_prints_only(self):
        done = self.call()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn('Nothing was changed', done.stdout)

    @unittest.skipUnless(POSIX, 'links need rights on Windows')
    def test_links_into_a_profile(self):
        import tempfile
        with tempfile.TemporaryDirectory(prefix='rptest \u00e9 ') as folder:
            for _ in range(2):
                done = self.call('--profile', folder)
                self.assertEqual(done.returncode, 0, done.stderr)
                link = os.path.join(folder, 'extensions', 'user_default', 'retopro')
                self.assertTrue(os.path.islink(link))
                self.assertTrue(os.path.samefile(link, os.path.join(assets.ROOT, 'addon', 'retopro')))
                self.assertIn('retopro-engine-hard', done.stdout, 'it says which of the two engines are there')

    def test_says_which_engines_are_there(self):
        """The addon needs one engine for each Surface Type. A missing one is named, with the command that builds it;
        it does not stop the installation, because much of the addon can be worked on without an engine."""
        import importlib.util
        import pathlib
        import tempfile
        spec = importlib.util.spec_from_file_location('dev_install', os.path.join(assets.ROOT, 'tools', 'dev_install.py'))
        tool = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(tool)
        suffix = '.exe' if sys.platform == 'win32' else ''
        with tempfile.TemporaryDirectory(prefix='rptest ') as folder:
            addon = pathlib.Path(folder, 'retopro')
            binaries = addon / 'bin' / tool.PLATFORM
            text = tool.engines(addon)
            self.assertEqual(text.count('MISSING'), 2)
            self.assertIn('--core organic --install', text)
            self.assertIn('--core hard --install', text)
            binaries.mkdir(parents=True)
            (binaries / ('retopro-engine' + suffix)).write_bytes(b'x')
            text = tool.engines(addon)
            lines = {line.split()[0]: line for line in text.splitlines() if line.startswith('  retopro-engine')}
            self.assertIn('found', lines['retopro-engine' + suffix])
            self.assertIn('MISSING', lines['retopro-engine-hard' + suffix])
            self.assertIn('Surface Type Hard Surface', text)
            self.assertIn('--core hard --install', text)
            self.assertNotIn('--core organic', text)
            (binaries / ('retopro-engine-hard' + suffix)).write_bytes(b'x')
            text = tool.engines(addon)
            self.assertEqual((text.count('found'), text.count('MISSING')), (2, 0))
            self.assertNotIn('build-engine', text)
        done = self.call()
        self.assertIn('retopro-engine-hard', done.stdout)


if __name__ == '__main__':
    unittest.main()
