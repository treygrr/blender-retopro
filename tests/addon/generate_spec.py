# SPDX-License-Identifier: GPL-3.0-or-later
"""Specification tests for the Generate step, written from the documents alone and without looking at the package.

    PLAN   docs/PLAN.md            ARCH   docs/ARCHITECTURE.md            CONTRACT   docs/ENGINE_CONTRACT.md

The name does not start with test_, so the addon suite does not collect it. Run it with

    tools/run-tests.sh --own generate,workers/quadriflow_worker.py addon/generate_spec

A comment that starts with "AMBIGUOUS:" marks a test for which the documents leave more than one reading.
"""
from __future__ import annotations

import builtins
import contextlib
import io
import json
import math
import os
import re
import shutil
import subprocess
import threading
import time
import types
from unittest import mock

import bpy
import numpy as np
from mathutils import Euler, Matrix, Vector
from mathutils.bvhtree import BVHTree
from mathutils.kdtree import KDTree

import assets
import harness
from harness import FakeLayout, RetoProTest, addon_module, collect, screen_text

# -- texts of the documents ------------------------------------------------------------------------------------------

BLOCKER = "Generate a retopology first"                                                             # ARCH 7.2
GUIDES_CHANGED = "Guides changed since this result. Regenerate to use them"                         # ARCH 6.8
SOURCE_CHANGED = "The source or its fixed copy changed since this result"                           # ARCH 6.8
STALE_COPY = "The source changed after Fix. Fix again or discard the fixed copy"                    # ARCH 9.2
REPLACES = "This replaces the retopo, including your own UVs and edits"                             # ARCH 9.2
DELETED = "was deleted while the job was running"                                                   # ARCH 6.5
OFF_CENTRE = "A loop crosses the mirror plane off-centre"                                           # ARCH 8.4
# ARCH 9.2, "Engine that does not start". There are two engines since the owner's decision of 2026-12-23 (PLAN 1,
# "Guides core versions"), and the text names the one of the chosen Surface Type: these tests leave it at Organic.
MISSING = "This package has no Organic engine for your system. Reinstall RetoPro"
BLOCKED = "The system refused to start the Organic engine. See 'Engine blocked' in the user guide"
MISMATCH = "The Organic engine does not match this version of the addon. Reinstall RetoPro"

ENGINE_KINDS = ('FLOW', 'LOOP', 'DENSITY')
STYLES = {'WIRE': ('WIRE', True, False), 'SOLID': ('TEXTURED', False, True)}      # ARCH 6.1
TIME_LIMIT = 120.0                                                               # seconds for one blocking run
TOLERANCE = 1e-4                                                                  # ARCH 13, A4: share of the diagonal

# A stand-in for the engine that notes how it was started, keeps copies of its files, and can spoil its results. The
# work is done by tests/fake_engine.py. Arguments: folder for the notes, path of fake_engine.py, then the engine's own.
RECORDER = r'''
import json, os, shutil, struct, sys
sys.dont_write_bytecode = True
folder, fake_path, args = sys.argv[1], sys.argv[2], sys.argv[3:]
sys.path.insert(0, os.path.dirname(fake_path))
import fake_engine as fake

def merge(into, change):
    for key, value in change.items():
        if isinstance(value, dict) and isinstance(into.get(key), dict):
            merge(into[key], value)
        else:
            into[key] = value

if args != ['--version']:
    here = os.path.join(folder, 'run%03d' % len(os.listdir(folder)))
    os.makedirs(here)
    given = dict(zip(args[::2], args[1::2]))
    for option in ('--input', '--guides'):
        if os.path.isfile(given.get(option, '')):
            shutil.copy(given[option], os.path.join(here, option[2:]))
    with open(os.path.join(here, 'note.json'), 'w', encoding='utf-8') as fh:
        json.dump({'args': args, 'pid': os.getpid(), 'env': dict(os.environ)}, fh)
    change = json.loads(os.environ.get('RETOPRO_SPEC_CHANGE') or '{}')
    original = fake.write_file

    def write_file(path, data):
        kind = 'report' if path == given.get('--report') else 'output'
        if kind == 'report':
            report = json.loads(data)
            merge(report, change.get('merge', {}))
            for index, fields in change.get('strokes', {}).items():
                report['strokes'][int(index)].update(fields)
            data = json.dumps(report).encode('utf-8')
        how = change.get(kind)
        if how == 'missing':
            return
        if how == 'short':
            data = data[:80]
        elif how == 'index':
            data = data[:-4] + struct.pack('<I', 0x7fffff00)
        elif how == 'nan':
            data = data[:64] + struct.pack('<f', float('nan')) + data[68:]
        original(path, data)
        shutil.copy(path, os.path.join(here, kind))
    fake.write_file = write_file
code = fake.main(args)
sys.stderr.flush()
os._exit(code)
'''


def sample_report(**changes) -> dict:
    """The example of CONTRACT 7.1 and 7.2 without warnings, lost surface or strokes. `changes` replace whole keys."""
    report = {
        'schema': 1, 'tool': 'retopro-engine', 'version': '0.1.0', 'status': 'ok', 'warnings': [], 'seconds': 1.84,
        'input': {'vertices': 81922, 'triangles': 163840, 'used_triangles': 163838, 'welded_vertices': 0,
                  'removed_degenerate': 2, 'removed_duplicate': 0, 'reoriented': 0, 'nonmanifold_edges': 0,
                  'islands': 3, 'islands_skipped': 1, 'boundary_loops': 0, 'area': 12.61, 'diagonal': 3.47},
        'output': {'vertices': 4990, 'faces': 4988, 'quads': 4739, 'tris': 249, 'quad_ratio': .9501,
                   'irregular_vertices': 137, 'boundary_edges': 0, 'boundary_loops': 0, 'nonmanifold_edges': 0,
                   'islands': 2, 'area': 12.55, 'median_edge': .0503, 'split_ngons': 1},
        'fit': {'target': 5000, 'achieved': 4988, 'error': -.0024, 'within_tolerance': True,
                'solves': [{'working_triangles': 10120, 'scaling': .88, 'faces': 5230}]},
        'coverage': {'ratio': .998, 'threshold': .9, 'lost_islands': [], 'lost_patches': []},
        'symmetry': {'requested': False, 'applied': False, 'asymmetry': None},
        'strokes': [],
        'addon': {'guides_key': '', 'input_key': '', 'mesh_key': '', 'members': {}}}
    return {**report, **changes}


def stroke_entry(index: int, uid: int, kind: str = 'loop', status: str = 'followed', reason: str = '', **more) -> dict:
    """One entry of `strokes` in the report, CONTRACT 7.2."""
    return {'index': index, 'id': uid, 'type': kind, 'mirrored': False, 'status': status, 'reason': reason,
            'length': 1.21, 'length_in_edges': 24.1, 'flow_error_deg': 4.2, 'loop_coverage': .97,
            'size_requested': None, 'size_achieved': None, **more}


def plain(text: str) -> str:
    """One space between words, and no thousands separators: 4,100 and 4100 are the same text."""
    return re.sub(r'(?<=\d)[,\u2009\u202f](?=\d{3}(?!\d))', '', ' '.join(text.split()))


def diagonal(co: np.ndarray) -> float:
    return float(np.linalg.norm(np.ptp(co, axis=0)))


def apply(matrix: Matrix, co: np.ndarray) -> np.ndarray:
    m = np.array(matrix, np.float64)
    return np.asarray(co, np.float64) @ m[:3, :3].T + m[:3, 3]


def world_co(obj) -> np.ndarray:
    co = np.empty(3 * len(obj.data.vertices), np.float32)
    obj.data.vertices.foreach_get('co', co)
    return apply(obj.matrix_world, co.reshape(-1, 3))


def face_lists(obj) -> list[list[int]]:
    return [list(p.vertices) for p in obj.data.polygons]


def lists_of(corners, offsets) -> list[list[int]]:
    return [corners[a:b].tolist() for a, b in zip(offsets[:-1], offsets[1:])]


def signed_volume(co, faces) -> float:
    """Positive when the faces of a closed surface are counter-clockwise seen from outside (CONTRACT 3)."""
    co = np.asarray(co, np.float64) - np.asarray(co, np.float64).mean(0)
    tris = np.array([(f[0], f[i], f[i + 1]) for f in faces for i in range(1, len(f) - 1)])
    return float(np.einsum('ij,ij->i', co[tris[:, 0]], np.cross(co[tris[:, 1]], co[tris[:, 2]])).sum() / 6)


def nearest(points, others) -> np.ndarray:
    """Distance from each point to the closest of the others."""
    tree = KDTree(len(others))
    for i, p in enumerate(np.asarray(others).tolist()):
        tree.insert(p, i)
    tree.balance()
    return np.array([tree.find(p)[2] for p in np.asarray(points).tolist()])


def distance_to_surface(points, co, tris) -> np.ndarray:
    tree = BVHTree.FromPolygons(np.asarray(co).tolist(), np.asarray(tris).tolist(), all_triangles=True)
    return np.array([tree.find_nearest(p)[3] for p in np.asarray(points).tolist()])


def suggested_quads(area: float, radius: float) -> int:
    """ARCH 9.2: 16 * area / r^2, rounded up to two digits."""
    value = 16 * area / radius ** 2
    step = 10 ** (math.floor(math.log10(value)) - 1)
    return math.ceil(value / step - 1e-9) * step


POSES = {
    'rotated': Matrix.LocRotScale(Vector((3, -2, 1)), Euler((.4, -.7, 1.1)), None),
    'scaled': Matrix.LocRotScale(Vector((-1, 4, .5)), Euler((-.3, .5, 2.0)), Vector((2, .5, 1.3))),
    'mirrored': Matrix.LocRotScale(Vector((.5, 1, -2)), Euler((1.0, .2, -.6)), Vector((-1.5, 1, .7)))}


class Run:
    """What the recorder noted about one start of the engine."""

    def __init__(self, folder: str):
        with open(os.path.join(folder, 'note.json'), encoding='utf-8') as fh:
            note = json.load(fh)
        self.folder, self.args, self.pid, self.env = folder, note['args'], note['pid'], note['env']
        self.options = dict(zip(self.args[::2], self.args[1::2]))

    def path(self, name: str) -> str:
        return os.path.join(self.folder, name)

    def report(self) -> dict:
        with open(self.path('report'), encoding='utf-8') as fh:
            return json.load(fh)


class Guides:
    """Replaces the functions of guides/api.py that Generate uses (ARCH 9 allows exactly that)."""

    def __init__(self, test: 'GenerateSpec', strokes=(), keys=None):
        self.strokes = list(strokes)
        self.keys = keys or dict.fromkeys(assets.KINDS, 'a')
        self.existing: set[int] | None = None
        self.extracted: list[dict] = []
        self.adherence: list[dict] = []
        self.radii: dict[int, float] = {}
        self.off_centre = 0
        api = addon_module('guides.api')
        for name in ('extract', 'fingerprint', 'stroke_ids', 'show_adherence', 'loop_radii', 'has_strokes', 'counts',
                     'off_centre_loops'):
            test.replace(api, name, getattr(self, name))

    def extract(self, _context, *, kinds=assets.KINDS, spacing, mirror=None):
        self.extracted.append({'kinds': tuple(kinds), 'spacing': spacing, 'mirror': mirror})
        return [s for s in self.strokes if s.kind in kinds]

    def fingerprint(self, _context, kinds):
        return '+'.join(self.keys[k] for k in sorted(kinds))

    def stroke_ids(self, _context):
        return {i for s in self.strokes for i in s.member_ids or (s.id,)} if self.existing is None else self.existing

    def show_adherence(self, _context, status):
        self.adherence.append(dict(status))

    def loop_radii(self, _context):
        return dict(self.radii)

    def counts(self, _context):
        return {k: sum(s.kind == k for s in self.strokes) for k in assets.KINDS}

    def has_strokes(self, _context, kinds=assets.KINDS):
        return any(s.kind in kinds for s in self.strokes)

    def off_centre_loops(self, _context):
        return self.off_centre


class QuickLayout:
    """Accepts everything and records nothing, so that the time of a draw function is its own time."""

    def __getattr__(self, _name):
        return self

    def __setattr__(self, _name, _value):
        pass

    def __call__(self, *_args, **_kwargs):
        return self


class GenerateSpec(RetoProTest):
    """Helpers. The tests are in the classes below."""

    def setUp(self):
        super().setUp()
        os.environ.pop('RETOPRO_KEEP_JOBS', None)
        self.api = addon_module('generate.api')
        self.scene = addon_module('core.scene')
        self.bridge = addon_module('core.mesh_bridge')
        self.exchange = addon_module('core.exchange')
        self.client = addon_module('core.engine_client')
        self.source_api = addon_module('source.api')

    @property
    def props(self):
        return self.settings.generate

    @property
    def step(self):
        return addon_module('generate.step').STEP

    def replace(self, module, name: str, value) -> None:
        patch = mock.patch.object(module, name, value)
        patch.start()
        self.addCleanup(patch.stop)

    # -- scene --

    def head(self, name: str = 'Head', mesh=None, pose: Matrix | None = None):
        """A new object that is the wizard's source."""
        obj = assets.to_object(name, *(mesh or assets.blob(4)))
        if pose is not None:
            self.place(obj, pose)
        self.pick_source(obj)
        return obj

    def place(self, obj, matrix: Matrix) -> None:
        obj.matrix_world = matrix
        self.ctx.view_layer.update()

    def edit(self, obj) -> None:
        """Change the shape, as an artist would by sculpting."""
        obj.data.vertices[0].co.x += .05
        obj.data.update()
        self.ctx.view_layer.update()

    def fixed_copy(self, source, level: int = 3):
        """What Fix leaves behind (ARCH 9.1), with another triangle count than the source."""
        copy_ = assets.to_object(source.name + '_retopro_fixed', *assets.blob(level))
        copy_.parent = source
        copy_.retopro.role, copy_.retopro.source = 'PREPARED', source
        copy_['retopro_source_key'] = self.bridge.fingerprint(self.ctx, source)
        copy_['retopro_copy_key'] = self.bridge.fingerprint(self.ctx, copy_)
        self.settings.source.prepared = copy_
        self.ctx.view_layer.update()
        copy_.hide_set(True)
        return copy_

    def duplicate(self, obj, name: str):
        """Shift-D, which copies role and source as well (ARCH 4)."""
        other = obj.copy()
        other.data = obj.data.copy()
        other.name = name
        self.ctx.scene.collection.objects.link(other)
        self.ctx.view_layer.update()
        return other

    def low(self):
        return self.scene.find_low(self.ctx)

    def low_with(self, report: dict, partial: bool = False):
        """A finished retopo with this report, without running anything."""
        source = self.settings.source.object or self.head(mesh=assets.blob(3))
        low = self.low() or self.make_low(source, 300, uv=False)
        low.retopro.report_json, low.retopro.is_partial = json.dumps(report), partial
        return low

    def state(self, obj) -> dict:
        """Everything about a result that a run without success must leave alone."""
        return {**self._object_state(obj), 'uid': obj.session_uid, 'name': obj.name,
                'collections': sorted(c.name for c in obj.users_collection),
                'display': (obj.display_type, obj.show_in_front, obj.show_wire, obj.hide_get()),
                'retopro': harness.dump(obj.retopro)}

    def data_names(self) -> tuple[set, set]:
        return set(bpy.data.objects.keys()), set(bpy.data.meshes.keys())

    # -- engine --

    def record(self, mode: str = 'ok', **change) -> None:
        """Use the recorder in this mode of the fake engine. `change`: see RECORDER."""
        self.use_fake_engine(mode)
        script, self.notes = self.tmp('recorder.py'), self.tmp('runs')
        os.makedirs(self.notes, exist_ok=True)
        with open(script, 'w', encoding='utf-8') as fh:
            fh.write(RECORDER)
        self.replace_change(**change)
        self.set_engine([harness.python_executable(), script, self.notes, harness.FAKE_ENGINE])

    def replace_change(self, **change) -> None:
        patch = mock.patch.dict(os.environ, {'RETOPRO_SPEC_CHANGE': json.dumps(change)})
        patch.start()
        self.addCleanup(patch.stop)

    def set_engine(self, command: list[str]) -> tuple[str, str]:
        os.environ['RETOPRO_ENGINE_CMD'] = json.dumps(command)
        return self.client.probe_engine(force=True)

    def runs(self) -> list[Run]:
        return [Run(os.path.join(self.notes, name)) for name in sorted(os.listdir(self.notes))]

    # -- running --

    def run_generate(self) -> tuple[set, str]:
        """The blocking path. Returns the result and the error text. Never a traceback (ARCH 1, rule 8)."""
        console, error, late = io.StringIO(), '', []

        def stop():                                            # execute() blocks, so only another thread can end it
            active = self.runtime.active
            if active is not None:
                late.append(True)
                active.job.cancel()
        watchdog = threading.Timer(TIME_LIMIT, stop)
        watchdog.start()
        try:
            with contextlib.redirect_stderr(console):
                result = bpy.ops.retopro.generate()
        except RuntimeError as ex:
            result, error = {'CANCELLED'}, str(ex)
        finally:
            watchdog.cancel()
        self.assertFalse(late, f'the run was stopped because it took more than {TIME_LIMIT:.0f} s')
        self.assertNotIn('Traceback', console.getvalue() + error)
        self.assertNotIn('Internal error', error)
        return set(result), error

    def generate(self):
        """A run that has to succeed. Returns the retopo."""
        result, error = self.run_generate()
        self.assertEqual(result, {'FINISHED'}, error.strip() or 'retopro.generate did not finish')
        low = self.low()
        self.assertIsNotNone(low, 'there is no retopo after a run that finished')
        return low

    def refused(self, *texts: str) -> str:
        """A run that has to fail with these texts, also in the wizard's message."""
        result, error = self.run_generate()
        self.assertEqual(result, {'CANCELLED'})
        for text in texts:
            self.assertIn(text, plain(error))
            self.assertIn(text, plain(self.runtime.message[1]))
        self.assertEqual(self.runtime.message[0], 'ERROR')
        self.assertIsNone(self.runtime.active)
        return error

    def modal(self, events=(), **properties) -> set:
        """The interactive path with fake events."""
        self.assertTrue(callable(getattr(bpy.types.RETOPRO_OT_generate, 'invoke', None)),
                        'retopro.generate has no invoke(), so it would block Blender')
        console = io.StringIO()
        with contextlib.redirect_stderr(console):
            result = self.run_modal('retopro.generate', events, **properties)
        self.assertNotIn('Traceback', console.getvalue())
        self.assertNotIn('Internal error', self.reports)
        return result

    def working(self, _op) -> bool:
        """Event for `modal`: wait until the engine is at work."""
        return self.runtime.active is not None and self.runtime.active.job.progress > .05

    def assert_matches(self, low, run: Run, moved: Matrix | None = None) -> None:
        """The retopo is the engine's mesh within 1e-4 of the diagonal in world space. `moved` is how the source moved
        between the export and the import."""
        co, corners, offsets = self.exchange.read_mesh(run.path('output'))
        want, have = apply(moved or Matrix(), co), world_co(low)
        self.assertEqual((len(have), len(low.data.polygons)), (len(want), len(offsets) - 1))
        limit = TOLERANCE * diagonal(want)
        self.assertLess(nearest(want, have).max(), limit)
        self.assertLess(nearest(have, want).max(), limit)
        self.assertEqual(sorted(len(f) for f in face_lists(low)), sorted(np.diff(offsets).tolist()))
        self.assertGreater(signed_volume(have, face_lists(low)), 0, 'faces point inwards')

    def assert_rigid(self, low, source) -> None:
        """ARCH 6.4: the result has the source's location and rotation, and scale 1."""
        self.ctx.view_layer.update()
        want = np.array(self.bridge.rigid_matrix(source))
        self.assertLess(np.abs(np.array(low.matrix_world) - want).max(), 1e-5)
        self.assertLess(np.abs(np.array(low.matrix_world.to_scale()) - 1).max(), 1e-5)

    # -- screen --

    def enter(self) -> None:
        """Arrive on the screen: the `enter` hook runs, as in the wizard's navigation (ARCH 7.1)."""
        self.settings.wizard.step = 'GENERATE'
        self.settings.wizard.furthest = max(self.settings.wizard.furthest, 2)
        self.step.enter(self.ctx)

    def draw(self) -> list:
        """What the step itself draws, in a box like the panel's (ARCH 7.1)."""
        log: list = []
        self.step.draw(FakeLayout(log, None, False), self.ctx)
        return collect(log)

    def text(self, *, alert: bool | None = None) -> str:
        """The text on the screen; only the red part, or only the rest, with `alert`."""
        return plain(screen_text(d for d in self.draw() if alert is None or d.alert == alert))

    def extra_text(self, before: list, after: list) -> str:
        """Texts of `after` that `before` does not have."""
        known = {d.text for d in before}
        return plain(screen_text(d for d in after if d.text not in known))

    def buttons(self, drawn: list) -> list:
        return [d for d in drawn if d.call in ('operator', 'prop', 'prop_enum', 'operator_enum')]


# -- settings and presets --------------------------------------------------------------------------------------------

class SettingsTest(GenerateSpec):
    def test_table_of_settings(self):
        """ARCH 5.1, `.generate`: names, types, ranges and defaults."""
        rna = self.props.bl_rna.properties
        for name, kind, default, low, high in (
                ('target_quads', 'INT', 5000, 50, 1000000), ('adaptivity', 'FLOAT', .5, 0, 1),
                ('anisotropy', 'FLOAT', 0, 0, 1), ('guide_strength', 'FLOAT', .8, 0, 1)):
            with self.subTest(name):
                p = rna[name]
                self.assertEqual((p.type, p.hard_min, p.hard_max), (kind, low, high))
                self.assertAlmostEqual(p.default, default, 6)
                self.assertAlmostEqual(getattr(self.props, name), default, 6)
        self.assertEqual(rna['target_quads'].soft_max, 100000)
        self.assertEqual((rna['sharp_angle'].type, rna['sharp_angle'].subtype), ('FLOAT', 'ANGLE'))
        self.assertAlmostEqual(self.props.sharp_angle, math.radians(80), 5)
        self.assertEqual((rna['symmetry_x'].type, self.props.symmetry_x), ('BOOLEAN', False))
        self.assertEqual((rna['keep_openings'].type, self.props.keep_openings), ('BOOLEAN', True))
        for name, items in (('engine', ('NATIVE', 'QUADRIFLOW')), ('display', ('WIRE', 'SOLID', 'HIDDEN'))):
            with self.subTest(name):
                self.assertEqual([e.identifier for e in rna[name].enum_items], list(items))
                self.assertEqual(getattr(self.props, name), items[0])

    def test_sharp_angle_stays_in_the_engine_range(self):
        """CONTRACT 6.1: --sharp-angle is 0 to 180 degrees, so the setting must not go beyond."""
        for value, limit in ((-1.0, 0), (10.0, 180)):
            self.props.sharp_angle = value
            self.assertAlmostEqual(math.degrees(self.props.sharp_angle), limit, 3)

    def test_settings_are_saved_with_the_file(self):
        """ARCH 5.1: saved with the file."""
        values = {'engine': 'QUADRIFLOW', 'target_quads': 1234, 'adaptivity': .25, 'anisotropy': .75,
                  'sharp_angle': 1.25, 'guide_strength': .5, 'symmetry_x': True, 'keep_openings': False,
                  'display': 'SOLID'}
        for name, value in values.items():
            setattr(self.props, name, value)
        path = self.tmp('settings.blend')
        bpy.ops.wm.save_as_mainfile(filepath=path)
        bpy.ops.wm.read_homefile(use_factory_startup=True, use_empty=True)
        self.assertEqual(self.props.target_quads, 5000)
        bpy.ops.wm.open_mainfile(filepath=path)
        self.assertEqual({name: getattr(self.props, name) for name in values}, values)

    def test_operator(self):
        """ARCH 4, 6.5 and 7.3: `retopro.generate`, with UNDO but without REGISTER, and the hidden `confirmed`."""
        cls = getattr(bpy.types, 'RETOPRO_OT_generate', None)
        self.assertIsNotNone(cls)
        self.assertEqual(cls.bl_idname, 'retopro.generate')
        self.assertIn('UNDO', cls.bl_options)
        self.assertNotIn('REGISTER', cls.bl_options, 'the redo panel could start a blocking rerun')
        properties = bpy.ops.retopro.generate.get_rna_type().properties
        self.assertIn('confirmed', properties)
        self.assertTrue(properties['confirmed'].is_hidden)
        self.assertTrue(properties['confirmed'].is_skip_save)

    def test_step_definition(self):
        """ARCH 6.8: the package contributes one StepDef with the id GENERATE and all hooks."""
        self.assertIsInstance(self.step, addon_module('core.steps').StepDef)
        self.assertEqual(self.step.id, 'GENERATE')
        self.assertEqual(addon_module('core.steps').steps()[2], self.step)
        for name in ('draw', 'blocker', 'enter', 'leave', 'stale'):
            self.assertTrue(callable(getattr(self.step, name)), name)
        for name in ('label', 'title', 'hint'):
            self.assertTrue(getattr(self.step, name), name)


class PresetTest(GenerateSpec):
    TABLE = {'ORGANIC': (.7, .2, 90), 'HARD_SURFACE': (.2, 0, 60)}                # ARCH 9.2
    # ARCH 9.2 and PLAN 1, "Guides core versions": since the owner's decision of 2026-12-23 a preset also sets the
    # Surface Type, which is the fourth value of the table.
    PRESET_VALUES = ('surface_type', 'adaptivity', 'anisotropy', 'sharp_angle')

    def values(self) -> tuple:
        p = self.props
        return round(p.adaptivity, 5), round(p.anisotropy, 5), round(math.degrees(p.sharp_angle), 3)

    def others(self) -> dict:
        return {k: v for k, v in harness.dump(self.props).items() if k.strip('.') not in self.PRESET_VALUES}

    def test_values(self):
        """ARCH 9.2: apply_preset sets the four values of the table and touches nothing else."""
        self.props.target_quads, self.props.guide_strength, self.props.symmetry_x = 777, .3, True
        before = self.others()
        self.assertEqual(self.values(), (.5, 0, 80), 'neutral at the start')
        self.assertEqual(self.props.surface_type, 'ORGANIC', 'neutral at the start')
        for preset in ('ORGANIC', 'HARD_SURFACE', 'ORGANIC'):
            with self.subTest(preset):
                self.assertIsNone(self.api.apply_preset(self.ctx, preset))
                self.assertEqual(self.values(), self.TABLE[preset])
                self.assertEqual(self.props.surface_type, preset)
                self.assertEqual(self.others(), before)

    def test_custom_changes_nothing(self):
        """ARCH 9.2: apply_preset(context, 'CUSTOM') changes nothing."""
        self.props.adaptivity, self.props.anisotropy, self.props.sharp_angle = .33, .44, math.radians(123)
        before = harness.dump(self.props)
        self.api.apply_preset(self.ctx, 'CUSTOM')
        self.assertEqual(harness.dump(self.props), before)
        self.assertEqual(self.values(), (.33, .44, 123))

    def test_picking_a_preset(self):
        """ARCH 9.2 and PLAN 3 screen 1: the preset on the Source screen sets the values and stays chosen."""
        source = self.settings.source
        self.assertEqual(source.preset, 'CUSTOM')
        for preset in ('ORGANIC', 'HARD_SURFACE', 'ORGANIC'):
            with self.subTest(preset):
                source.preset = preset
                self.assertEqual(self.values(), self.TABLE[preset])
                self.assertEqual(source.preset, preset, 'writing the three values must not reset the preset')
        source.preset = 'CUSTOM'
        self.assertEqual(self.values(), self.TABLE['ORGANIC'], 'CUSTOM keeps the values')

    def test_editing_a_value_makes_the_preset_custom(self):
        """ARCH 9.2: editing one of the three settings sets source.preset to CUSTOM and keeps the other two."""
        for i, (name, value, shown) in enumerate((('adaptivity', .61, .61), ('anisotropy', .37, .37),
                                                  ('sharp_angle', math.radians(75), 75))):
            with self.subTest(name):
                self.settings.source.preset = 'ORGANIC'
                setattr(self.props, name, value)
                self.assertEqual(self.settings.source.preset, 'CUSTOM')
                expected = list(self.TABLE['ORGANIC'])
                expected[i] = shown
                self.assertEqual(self.values(), tuple(expected))
                self.settings.source.preset = 'HARD_SURFACE'
                self.assertEqual(self.settings.source.preset, 'HARD_SURFACE', 'the next preset works again')
                self.assertEqual(self.values(), self.TABLE['HARD_SURFACE'])

    def test_other_settings_keep_the_preset(self):
        """ARCH 9.2: only the three settings of the table belong to a preset."""
        self.settings.source.preset = 'ORGANIC'
        for name, value in (('target_quads', 900), ('guide_strength', .2), ('symmetry_x', True),
                            ('keep_openings', False), ('engine', 'QUADRIFLOW'), ('display', 'SOLID')):
            setattr(self.props, name, value)
            self.assertEqual(self.settings.source.preset, 'ORGANIC', name)
        self.assertEqual(self.values(), self.TABLE['ORGANIC'])


# -- what the engine is given ----------------------------------------------------------------------------------------

class CommandTest(GenerateSpec):
    def options(self, **values) -> dict:
        for name, value in values.items():
            setattr(self.props, name, value)
        self.generate()
        run = self.runs()[-1]
        self.assertEqual(len(run.args), 2 * len(run.options), 'an option was given twice or without a value')
        return run.options

    def test_every_setting(self):
        """ARCH 9.2 'Parameters', CONTRACT 6.1: each setting arrives as its option, the angle in degrees."""
        self.head()
        self.record()
        o = self.options()
        self.assertEqual((int(o['--target-quads']), int(o['--keep-openings'])), (5000, 1))
        for option, value in (('--adaptivity', .5), ('--anisotropy', 0), ('--sharp-angle', 80),
                              ('--guide-strength', .8)):
            self.assertAlmostEqual(float(o[option]), value, 4, option)
        self.assertNotIn('--symmetry-plane', o)
        o = self.options(target_quads=1234, adaptivity=.3, anisotropy=.25, sharp_angle=math.radians(72.5),
                         guide_strength=.6, keep_openings=False)
        self.assertEqual((o['--target-quads'], o['--keep-openings']), ('1234', '0'))
        for option, value in (('--adaptivity', .3), ('--anisotropy', .25), ('--sharp-angle', 72.5),
                              ('--guide-strength', .6)):
            self.assertAlmostEqual(float(o[option]), value, 4, option)

    def test_limits_are_accepted(self):
        """CONTRACT 6.1: every value that the settings allow lies in the range of its option."""
        self.head(mesh=assets.blob(3))
        self.record()
        for name, values in (('sharp_angle', (0, math.pi)), ('adaptivity', (0, 1)), ('anisotropy', (0, 1)),
                             ('guide_strength', (0, 1)), ('target_quads', (50, 20000))):
            for value in values:
                with self.subTest(name, value=value):
                    self.options(**{name: value})

    def test_symmetry_plane(self):
        """ARCH 6.1 and 9.2, CONTRACT 11: the source's local X = 0 plane in world space, normal towards local +X. The
        target counts both halves (CONTRACT 6.1)."""
        for name, pose in POSES.items():
            with self.subTest(name):
                source = self.head(name, pose=pose)
                self.record()
                o = self.options(symmetry_x=True, target_quads=700)
                plane = [float(x) for x in o['--symmetry-plane'].split(',')]
                normal = pose.to_3x3().col[0].normalized()
                self.assertLess(np.abs(np.array(plane[:3]) - np.array(normal)).max(), 1e-5)
                self.assertAlmostEqual(plane[3], normal.dot(pose.translation), 4)
                self.assertEqual(o['--target-quads'], '700')
                low = self.low()
                self.assertEqual(low.retopro.source, source)

    def test_symmetry_of_a_sheared_source(self):
        """ARCH 6.1: a sheared source cannot be mirrored. The user gets a reason, not a traceback."""
        self.record()
        parent = bpy.data.objects.new('Parent', None)
        self.ctx.scene.collection.objects.link(parent)
        parent.scale = (1, 3, 1)
        source = self.head()
        source.parent, source.rotation_euler = parent, (0, 0, .6)
        self.ctx.view_layer.update()
        self.props.symmetry_x = True
        self.assertTrue(self.refused().strip())
        self.assertEqual(self.runs(), [], 'the engine was started anyway')
        self.assertIsNone(self.low())
        self.props.symmetry_x = False
        self.generate()

    def test_files_and_environment(self):
        """CONTRACT 2 and 12: absolute paths in one job directory, the named files, the environment of a child."""
        self.head()
        self.record()
        self.generate()
        run = self.runs()[0]
        folder = os.path.dirname(run.options['--input'])
        for option, name in (('--input', 'in.rpmesh'), ('--output', 'out.rpmesh'), ('--report', 'report.json')):
            self.assertEqual(run.options[option], os.path.join(folder, name))
        self.assertTrue(os.path.isabs(folder))
        self.assertTrue(os.path.basename(folder).startswith('retopro_generate_'))
        self.assertEqual(os.path.realpath(os.path.dirname(folder)), os.path.realpath(bpy.app.tempdir))
        self.assertFalse(os.path.exists(folder), 'the job directory must be deleted when the job ends')
        self.assertEqual(run.env['VECLIB_MAXIMUM_THREADS'], '1')
        for name in ('RESOURCES', 'CONFIG', 'SCRIPTS', 'EXTENSIONS'):
            self.assertTrue(run.env[f'BLENDER_USER_{name}'].startswith(os.path.join(folder, 'profile')), name)

    def test_keeping_job_directories(self):
        """CONTRACT 2 and 12: RETOPRO_KEEP_JOBS=1 keeps the directory for debugging."""
        self.head()
        self.use_fake_engine()
        os.environ['RETOPRO_KEEP_JOBS'] = '1'
        self.addCleanup(lambda: [shutil.rmtree(os.path.join(bpy.app.tempdir, d)) for d in self.job_dirs()])
        self.generate()
        self.assertEqual(len(self.job_dirs()), 1)
        files = os.listdir(os.path.join(bpy.app.tempdir, self.job_dirs()[0]))
        self.assertLessEqual({'in.rpmesh', 'out.rpmesh', 'report.json'}, set(files))
        self.assertFalse([f for f in files if f.endswith('.part')])

    def test_input_mesh_is_in_world_space(self):
        """CONTRACT 3 and 4: world-space triangles, counter-clockwise from outside, also for a mirrored source."""
        self.record()
        for name, pose in POSES.items():
            with self.subTest(name):
                source = self.head(name, pose=pose)
                self.generate()
                co, corners, offsets = self.exchange.read_mesh(self.runs()[-1].path('input'))
                self.assertEqual(set(np.diff(offsets).tolist()), {3})
                self.assertEqual((len(co), len(offsets) - 1), (len(source.data.vertices), len(source.data.polygons)))
                self.assertLess(nearest(world_co(source), co).max(), TOLERANCE * diagonal(co))
                self.assertGreater(signed_volume(co, lists_of(corners, offsets)), 0, 'triangles point inwards')

    def test_modifiers_and_multires(self):
        """ARCH 6.4: the engine gets the evaluated mesh, Multires at its highest level. The source does not change."""
        self.record()
        source = self.head(mesh=assets.blob(2))
        source.modifiers.new('Subdivision', 'SUBSURF').levels = 1
        with self.assert_source_untouched(source):
            self.generate()
        _, _, offsets = self.exchange.read_mesh(self.runs()[-1].path('input'))
        self.assertEqual(len(offsets) - 1, 320 * 3 * 2, 'one subdivision: three quads for each triangle')
        source.modifiers.clear()
        source.modifiers.new('Multires', 'MULTIRES')
        self.ctx.view_layer.objects.active = source
        source.select_set(True)
        for _ in range(2):
            bpy.ops.object.multires_subdivide(modifier='Multires', mode='CATMULL_CLARK')
        source.modifiers['Multires'].levels = 1
        self.ctx.view_layer.update()
        with self.assert_source_untouched(source):
            self.generate()
        _, _, offsets = self.exchange.read_mesh(self.runs()[-1].path('input'))
        self.assertEqual(len(offsets) - 1, 320 * 3 * 4 * 2)

    def test_strokes_are_sent(self):
        """ARCH 9.2 job_start step 3: extract() for the three engine kinds with spacing 0.4 e; all strokes arrive."""
        source = self.head()
        self.record()
        strokes = assets.blob_strokes('LOOP', radius_in_edges=5) + assets.blob_strokes('DENSITY')
        strokes[3].id, strokes[3].member_ids = 4, (4,)
        seam = assets.blob_strokes('SEAM')[0]
        seam.id, seam.member_ids = 5, (5,)
        strokes.insert(1, assets.mirrored(strokes[0]))
        guides = Guides(self, [*strokes, seam])
        self.props.target_quads = 3000
        self.generate()
        area = self.exchange.surface_area(*self.bridge.world_triangles(self.ctx, source))
        self.assertEqual(len(guides.extracted), 1)
        call = guides.extracted[0]
        self.assertEqual(sorted(call['kinds']), sorted(ENGINE_KINDS))
        self.assertAlmostEqual(call['spacing'] / (.4 * self.exchange.nominal_edge(area, 3000)), 1, 3)
        run = self.runs()[0]
        self.assertEqual(os.path.basename(run.options['--guides']), 'guides.rpguides')
        sent = self.exchange.read_guides(run.path('guides'))
        self.assertEqual([(s.id, s.kind, s.closed, s.mirrored) for s in sent],
                         [(s.id, s.kind, s.closed, s.mirrored) for s in strokes])
        for have, want in zip(sent, strokes):
            np.testing.assert_array_equal(have.points, want.points)

    def test_no_guides_file_without_strokes(self):
        """CONTRACT 2: the guides file is written only when there are any strokes. Guides can be skipped (PLAN 3)."""
        self.head()
        self.record()
        Guides(self)
        self.generate()
        self.assertNotIn('--guides', self.runs()[0].options)

    def test_fixed_copy_is_used(self):
        """ARCH 9.1 and 9.2 step 2: the engine gets the fixed copy when it is up to date, and the source without it."""
        source = self.head()
        self.fixed_copy(source)
        self.record()

        def triangles():
            self.generate()
            return len(self.exchange.read_mesh(self.runs()[-1].path('input'))[2]) - 1
        self.assertEqual(triangles(), 1280)
        self.assertEqual(self.low().name, 'Head_retopo', 'the result belongs to the source, not to the copy')
        self.assertEqual(self.low().retopro.source, source)
        self.settings.source.use_prepared = False
        self.assertEqual(triangles(), 5120)

    def test_stale_fixed_copy_is_refused(self):
        """ARCH 9.1 and 9.2 step 1: neither the old shape nor the unfixed source is remeshed."""
        source = self.head()
        self.fixed_copy(source)
        self.record()
        self.edit(source)
        self.refused(STALE_COPY)
        self.assertEqual(self.runs(), [], 'the engine was started anyway')
        self.assertIsNone(self.low())
        self.settings.source.use_prepared = False
        self.generate()


# -- the result ------------------------------------------------------------------------------------------------------

class ResultTest(GenerateSpec):
    def test_new_object(self):
        """PLAN 3 screen 3; ARCH 4, 5.2, 6.1 and 9.2: a new `<name>_retopo`, linked, beside the source."""
        source = self.head('K\u00f6pfchen 1')
        first = bpy.data.collections.new('Sculpts')
        self.ctx.scene.collection.children.link(first)
        self.ctx.scene.collection.objects.unlink(source)
        first.objects.link(source)
        self.place(source, POSES['scaled'])
        self.record()
        low = self.generate()
        self.assertEqual((low.name, low.data.name), ('K\u00f6pfchen 1_retopo',) * 2)
        self.assertEqual((low.retopro.role, low.retopro.source), ('LOW', source))
        self.assertEqual([c.name for c in low.users_collection], ['Sculpts'])
        links = [(k.source, k.low) for k in self.settings.links]
        self.assertEqual(links, [(source, low)])
        self.assertFalse(low.retopro.is_partial)
        self.assert_matches(low, self.runs()[0])
        self.assert_rigid(low, source)
        smooth = np.zeros(len(low.data.polygons), bool)
        low.data.polygons.foreach_get('use_smooth', smooth)
        self.assertTrue(smooth.all(), 'the result is shaded smooth')
        self.assertEqual(self.runtime.message[0], 'INFO')
        self.assertTrue(self.runtime.message[1])

    def test_world_space_error(self):
        """ARCH 13, A4 'Verify': rotated, scaled and mirrored sources, error below 1e-4 of the diagonal."""
        self.record()
        for name, pose in POSES.items():
            with self.subTest(name):
                source = self.head(name, pose=pose)
                low = self.generate()
                self.assert_matches(low, self.runs()[-1])
                self.assert_rigid(low, source)

    def test_moved_between_two_runs(self):
        """ARCH 9.2 job_finish step 2: the result lies on the source, although source or retopo was moved in between."""
        source = self.head(pose=POSES['rotated'])
        self.record()
        low = self.generate()
        self.place(source, POSES['mirrored'])
        self.assertEqual(self.generate(), low)
        self.assert_matches(low, self.runs()[-1])
        self.assert_rigid(low, source)
        self.place(low, Matrix.Translation((5, 5, 5)) @ Matrix.Rotation(1, 4, 'Z') @ Matrix.Scale(3, 4))
        self.assertEqual(self.generate(), low)
        self.assert_matches(low, self.runs()[-1])
        self.assert_rigid(low, source)

    def test_source_moved_during_the_run(self):
        """ARCH 9.2 job_start step 4 and job_finish steps 1 and 2: the mesh is built with the matrix of the export and
        placed with the present one."""
        source = self.head(pose=POSES['rotated'])
        self.record()
        before = self.bridge.rigid_matrix(source).copy()
        move = Matrix.Translation((1, 2, 3)) @ Matrix.Rotation(.8, 4, 'Y')
        self.assertEqual(self.modal([lambda op: self.place(source, move @ source.matrix_world)]), {'FINISHED'})
        low = self.low()
        moved = self.bridge.rigid_matrix(source) @ before.inverted()
        self.assert_matches(low, self.runs()[0], moved)
        self.assert_rigid(low, source)

    def test_name_that_is_taken(self):
        """ARCH 4: objects are found by pointer, never by name. An object that is not linked belongs to the user."""
        mine = assets.to_object('Head_retopo', *assets.cube(2))
        self.head()
        self.record()
        before = self.state(mine)
        low = self.generate()
        self.assertNotEqual(low, mine)
        self.assertEqual(self.state(mine), before)

    def test_display(self):
        """PLAN 3 (wire overlay); ARCH 6.1 styles and 9.2 step 5: the result is drawn as `display` says, also when the
        setting changes afterwards."""
        self.head()
        self.record()

        def check(low, style):
            self.assertEqual(low.hide_get(), style == 'HIDDEN')
            if style != 'HIDDEN':
                self.assertEqual((low.display_type, low.show_in_front, low.show_wire), STYLES[style])
        low = self.generate()
        check(low, 'WIRE')
        for style in ('SOLID', 'HIDDEN', 'WIRE'):
            with self.subTest('changed afterwards', style=style):
                self.props.display = style
                check(low, style)
        for style in ('SOLID', 'HIDDEN', 'WIRE'):
            with self.subTest('set before the run', style=style):
                self.props.display = style
                check(self.generate(), style)

    def test_report_is_stored(self):
        """ARCH 5.2 and 9.2: report_json is the engine's report plus the key `addon` with six fields, and for a result
        of a RetoPro engine a seventh, `core`: which of the two engines made it (PLAN 1, "Guides core versions").
        `attributes` and `placement` came with the review (GEN-3, WIZ-3): what the import made, and where it lay."""
        source = self.head()
        self.record()
        guides = Guides(self, assets.blob_strokes('LOOP', radius_in_edges=5),
                        {'FLOW': 'f', 'LOOP': 'l', 'DENSITY': 'd', 'SEAM': 's'})
        low = self.generate()
        report = json.loads(low.retopro.report_json)
        addon = report.pop('addon', None)
        self.assertEqual(report, self.runs()[0].report())
        self.assertIsInstance(addon, dict)
        self.assertEqual(set(addon), {'guides_key', 'input_key', 'mesh_key', 'members', 'core', 'attributes',
                                      'placement'})
        self.assertEqual(addon['attributes'], sorted(a.name for a in low.data.attributes))
        self.assertEqual(addon['placement'], addon_module('core.scene').placement(source, low))
        self.assertEqual(addon['core'], 'organic', 'Surface Type was Organic')
        self.assertEqual(addon['guides_key'], guides.fingerprint(self.ctx, ENGINE_KINDS))
        self.assertTrue(addon['input_key'])
        self.assertEqual(addon['input_key'], self.source_api.input_key(self.ctx, refresh=True))
        self.assertEqual(addon['mesh_key'], self.bridge.fingerprint(self.ctx, low, evaluated=False))
        self.assertEqual(self.source_api.get_source(self.ctx), source)

    def test_later_steps_are_invalidated(self):
        """ARCH 6.8 and 9.2 step 6: `furthest` is 2 afterwards, whether it was higher or lower."""
        self.head()
        self.record()
        for before in (5, 3, 0):
            with self.subTest(before=before):
                self.settings.wizard.furthest = before
                self.runtime.stale = {'BAKE': 'old'}
                self.generate()
                self.assertEqual(self.settings.wizard.furthest, 2)
                self.assertNotIn('BAKE', self.runtime.stale)

    def test_next_unlocks(self):
        """PLAN 3 screen 3: Next unlocks once a result exists; ARCH 7.2: the blocker's text."""
        source = self.head()
        self.record()
        self.enter()
        self.assertEqual(self.step.blocker(self.ctx), BLOCKER)
        self.assertFalse(bpy.ops.retopro.step_next.poll())
        low = self.generate()
        self.assertEqual(self.step.blocker(self.ctx), '')
        self.assertEqual(bpy.ops.retopro.step_next(), {'FINISHED'})
        self.assertEqual(self.settings.wizard.step, 'UV')
        self.delete_like_user(low)
        self.assertEqual(self.step.blocker(self.ctx), BLOCKER, 'a deleted result is no result')
        self.assertEqual(self.source_api.get_source(self.ctx), source)

    def test_two_sources(self):
        """ARCH 5.1 `.links`: each source keeps its own result."""
        self.record()
        a = self.head('A')
        low_a = self.generate()
        before = self.state(low_a)
        b = self.head('B', mesh=assets.sphere(3))
        self.assertIsNone(self.api.report(self.ctx))
        self.assertEqual(self.step.blocker(self.ctx), BLOCKER)
        low_b = self.generate()
        self.assertNotEqual(low_a, low_b)
        self.assertEqual((low_b.name, low_b.retopro.source), ('B_retopo', b))
        self.assertEqual(self.state(low_a), before)
        self.pick_source(a)
        self.assertEqual(self.low(), low_a)

    def test_saved_with_the_file(self):
        """ARCH 5.2: report and partial flag live on the object, so they survive saving. Right after loading, the result
        is not called out of date (ARCH 6.8)."""
        self.head()
        self.record('partial')
        self.generate()
        report = self.api.report(self.ctx)
        path = self.tmp('result.blend')
        bpy.ops.wm.save_as_mainfile(filepath=path)
        bpy.ops.wm.open_mainfile(filepath=path)
        self.assertEqual(self.api.report(self.ctx), report)
        self.assertTrue(self.low().retopro.is_partial)
        self.assertEqual(self.step.blocker(self.ctx), '')
        self.enter()
        self.assertEqual(self.step.stale(self.ctx), '')


class RegenerateTest(GenerateSpec):
    def setUp(self):
        super().setUp()
        self.source = self.head()
        self.record()

    def test_replaces_the_mesh_and_keeps_the_object(self):
        """PLAN 3 (Regenerate replaces it); ARCH 9.2 step 2: object, name and collections stay, the mesh is new."""
        low = self.generate()
        uid, faces = low.session_uid, len(low.data.polygons)
        low.name = 'My low'
        shelf = bpy.data.collections.new('Shelf')
        self.ctx.scene.collection.children.link(shelf)
        shelf.objects.link(low)
        self.ctx.scene.collection.objects.unlink(low)
        self.props.target_quads = 800
        objects = len(bpy.data.objects)
        again = self.generate()
        self.assertEqual((again.session_uid, again.name), (uid, 'My low'))
        self.assertEqual([c.name for c in again.users_collection], ['Shelf'])
        self.assertEqual(len(bpy.data.objects), objects)
        self.assertLess(len(again.data.polygons), faces / 2)
        self.assert_matches(again, self.runs()[-1])

    def test_old_meshes_are_purged(self):
        """ARCH 9.2 step 3: the old mesh goes when nothing uses it, and stays when something does."""
        self.generate()
        meshes = len(bpy.data.meshes)
        for _ in range(3):
            low = self.generate()
        self.assertEqual(len(bpy.data.meshes), meshes)
        old = low.data
        sharing = bpy.data.objects.new('Sharing', old)       # Alt-D
        self.ctx.scene.collection.objects.link(sharing)
        digest = self.bridge.mesh_hash(sharing)
        low = self.generate()
        self.assertNotEqual(low.data, sharing.data)
        self.assertEqual(self.bridge.mesh_hash(sharing), digest)

    def test_later_records_are_cleared(self):
        """ARCH 9.2 step 3: preview modifier, UV record and bake record are gone. The user's modifier is not ours."""
        low = self.generate()
        self._smart_uv(low)
        self.make_bake(low)
        low.retopro.uv_json = '{"islands": 3}'
        low.modifiers.new('RetoPro Preview Subdivision', 'SUBSURF')
        low.modifiers.new('Mine', 'BEVEL')
        low = self.generate()
        r = low.retopro
        self.assertEqual((r.uv_layer, r.uv_origin, r.uv_json, r.bake_json), ('', 'NONE', '', ''))
        self.assertEqual(addon_module('uv.api').uv_layer(self.ctx), '')
        self.assertIsNone(addon_module('bake.api').last_bake(self.ctx))
        self.assertEqual([m.name for m in low.modifiers], ['Mine'])

    def test_a_duplicate_is_left_alone(self):
        """ARCH 4 and 13, A4 'Verify': a backup copy of the retopo, which carries the same role and source, is never
        written to, also when it sorts first and when the original was deleted."""
        low = self.generate()
        backup = self.duplicate(low, 'A backup')
        before = self.state(backup)
        self.props.target_quads = 700
        self.assertEqual(self.generate(), low)
        self.assertEqual(self.state(backup), before)
        self.delete_like_user(low)
        self.assertEqual(self.step.blocker(self.ctx), BLOCKER, 'a leftover copy is not adopted')
        new = self.generate()
        self.assertNotIn(new, (low, backup))
        self.assertEqual(self.state(backup), before)

    def test_partial_flag_is_reset(self):
        """ARCH 5.2 and 9.2 step 4: the flag belongs to the latest run."""
        self.record('partial')
        self.assertTrue(self.generate().retopro.is_partial)
        self.record('ok')
        self.assertFalse(self.generate().retopro.is_partial)


# -- everything that can go wrong ------------------------------------------------------------------------------------

class FailureTest(GenerateSpec):
    def finished_low(self):
        """A result with UVs, a bake and a user's modifier, and the wizard on the last step."""
        self.record()
        low = self.generate()
        self._smart_uv(low)
        self.make_bake(low)
        low.modifiers.new('Mine', 'BEVEL')
        self.settings.wizard.furthest = 5
        return low

    def test_without_a_result(self):
        """ARCH 9.2, CONTRACT 6.2: each fake mode that fails says why, and leaves no object, mesh or job behind."""
        self.head()
        for mode, text in (('error', 'No solve produced a face'), ('crash', 'crashed (SIGUSR1)'), ('no_done', ''),
                           ('no_start', BLOCKED), ('old_protocol', MISMATCH)):
            with self.subTest(mode):
                self.record(mode)
                before = self.data_names()
                self.assertTrue(self.refused(text).strip())
                self.assertTrue(self.runtime.message[1])
                self.assertEqual(self.data_names(), before)
                self.assertEqual(self.job_dirs(), [])
                self.assertEqual(self.step.blocker(self.ctx), BLOCKER)
                self.assertEqual(self.props.engine, 'NATIVE', 'the addon never switches engines by itself')
        self.record()
        self.generate()

    def test_the_old_result_survives(self):
        """ARCH 9.2: a failed run leaves the previous result untouched, UVs, bake and progress included."""
        self.head()
        low = self.finished_low()
        before, names = self.state(low), self.data_names()
        for mode in ('error', 'crash', 'no_done', 'no_start', 'old_protocol'):
            with self.subTest(mode):
                self.record(mode)
                self.refused()
                self.assertEqual(self.state(low), before)
                self.assertEqual(self.data_names(), names)
                self.assertEqual(self.settings.wizard.furthest, 5)

    def test_damaged_or_missing_files(self):
        """CONTRACT 4 and 6.2, ARCH 6.5: a run without a sound mesh and report is a failure with a clear text."""
        self.head()
        low = self.finished_low()
        before, names = self.state(low), self.data_names()
        for change in ({'output': 'missing'}, {'report': 'missing'}, {'output': 'short'}, {'output': 'index'},
                       {'output': 'nan'}):
            with self.subTest(**change):
                self.record('ok', **change)
                self.assertTrue(self.refused().strip())
                self.assertEqual(self.state(low), before)
                self.assertEqual(self.data_names(), names)

    def test_the_old_result_survives_a_cancel(self):
        """PLAN 3 (cancels with Esc); ARCH 6.5 and 9.2: Esc and the Cancel button stop the engine and change nothing."""
        self.head()
        low = self.finished_low()
        before, names = self.state(low), self.data_names()
        self.record('slow')
        for how in ('ESC', lambda op: bpy.ops.retopro.cancel_job() and None):
            self.assertEqual(self.modal([self.working, how]), {'CANCELLED'})
            self.assertIsNone(self.runtime.active)
            self.assertEqual(self.job_dirs(), [])
            self.assertEqual(self.state(low), before)
            self.assertEqual(self.data_names(), names)
            self.assertNotEqual(self.runtime.message[0], 'ERROR', 'a cancel is not an error')
            with self.assertRaises(ProcessLookupError, msg='the engine still runs'):
                os.kill(self.runs()[-1].pid, 0)

    def test_source_deleted_during_the_run(self):
        """ARCH 5.3, 6.5 and 13, A4 'Verify': the source deleted with X while the engine works."""
        source = self.head()
        self.record()
        low = self.generate()
        before = self.state(low)
        self.assertEqual(self.modal([lambda op: self.delete_like_user(source)]), {'CANCELLED'})
        self.assertIn(DELETED, plain(self.reports))
        self.assertIn(DELETED, plain(self.runtime.message[1]))
        self.assertEqual(self.state(low), before)

    def test_low_deleted_during_the_run(self):
        """ARCH 6.5, 9.2 and 13, A4 'Verify': the retopo deleted with X while the engine works."""
        # AMBIGUOUS: 6.5 says job_finish raises "... was deleted while the job was running" for every stored object that
        # is gone. 9.2 says that a new object is created when no low exists, and 5.3 that a deleted one does not exist.
        # Both are accepted here. What neither allows is a traceback, or writing to the deleted object.
        source = self.head()
        self.record()
        low = self.generate()
        digest = self.bridge.mesh_hash(low)
        result = self.modal([lambda op: self.delete_like_user(low)])
        self.assertEqual(self.bridge.mesh_hash(low), digest)
        self.assertFalse(self.scene.alive(self.ctx, low), 'the deleted object came back')
        if result == {'FINISHED'}:
            self.assertIsNotNone(self.low())
            self.assertEqual(self.low().retopro.source, source)
        else:
            self.assertEqual(result, {'CANCELLED'})
            self.assertIn(DELETED, plain(self.reports))
        self.assertIsNotNone(self.generate())

    def test_no_usable_source(self):
        """ARCH 1 rule 8 and 6.5: without a source, with a deleted one and with an empty one there is a reason, not a
        traceback, and the engine is not started."""
        # AMBIGUOUS: the documents name no text for these cases on the Generate screen, and leave open whether poll or
        # the run refuses. Any reason will do.
        self.record()

        def check():
            result, error = self.run_generate()
            self.assertEqual(result, {'CANCELLED'})
            self.assertTrue(error.strip(), 'the user is not told why')
            self.assertEqual(self.runs(), [])
        check()
        source = self.head()
        self.delete_like_user(source)
        check()
        self.head('Empty', mesh=(np.zeros((3, 3)), np.zeros((0, 3), int)))
        check()
        flat = self.head('Flat')
        flat.scale = (1, 0, 1)
        self.ctx.view_layer.update()
        check()

    def test_blocked_during_the_run(self):
        """ARCH 9.2 `job_failed`: when the engine passed the check but does not start, the BLOCKED text is shown and the
        engine is checked again."""
        self.head()
        self.use_fake_engine()
        self.assertEqual(self.client.engine_status()[0], 'OK')
        os.environ['RETOPRO_FAKE_MODE'] = 'no_start'
        self.refused(BLOCKED)
        self.assertEqual(self.client.engine_status()[0], 'BLOCKED')
        self.assertEqual(self.props.engine, 'NATIVE')

    def test_guides_that_cannot_be_read(self):
        """ARCH 6.5: an expected failure in another package shows its own text."""
        self.head()
        self.record()
        guides = Guides(self)
        error = addon_module('core.job').JobError('The guide strokes are broken')

        def extract(*_args, **_kwargs):
            raise error
        self.replace(addon_module('guides.api'), 'extract', extract)
        self.refused('The guide strokes are broken')
        self.assertEqual((self.runs(), guides.adherence), ([], []))

    def test_works_again_after_a_failure(self):
        """ARCH 6.5: no failure may block later jobs."""
        self.head()
        for mode in ('error', 'crash', 'no_start'):
            self.record(mode)
            self.refused()
            self.record()
            self.generate()


class InteractiveTest(GenerateSpec):
    def test_progress(self):
        """PLAN 3: Generate shows a progress bar and Blender stays responsive; ARCH 7.1: message, Cancel, and the
        settings are disabled meanwhile."""
        self.head()
        self.record('slow')
        os.environ['RETOPRO_FAKE_SECONDS'] = '1'
        seen = []

        def look(_op):
            active = self.runtime.active
            seen.append((active.kind, bool(active.label), bpy.ops.retopro.generate.poll()))
            drawn = self.draw_wizard()
            bars = [d for d in drawn if d.call == 'progress']
            self.assertEqual(len(bars), 1)
            self.assertIn(active.job.message, screen_text(drawn))
            self.assertTrue(0 < bars[0].args['factor'] < 1)
            self.assertIn('retopro.cancel_job', [d.what for d in drawn if d.enabled])
            self.assertFalse([d for d in drawn if d.what == 'target_quads' and d.enabled])
        self.enter()
        self.assertEqual(self.modal([self.working, 'MOUSEMOVE', ('A', 'PRESS'), look]), {'FINISHED'})
        self.assertEqual(seen, [('generate', True, False)])
        self.assert_matches(self.low(), self.runs()[0])

    def test_modal_and_blocking_give_the_same(self):
        """ARCH 6.5: `execute` and `invoke` are two ways to the same result."""
        self.head()
        self.record()
        self.assertEqual(self.modal(), {'FINISHED'})
        low = self.low()
        co, faces = world_co(low), face_lists(low)
        self.assertEqual(self.generate(), low)
        np.testing.assert_array_equal(world_co(low), co)
        self.assertEqual(face_lists(low), faces)

    def test_poll(self):
        """ARCH 6.5: blocked outside Object mode and while another job runs."""
        source = self.head()
        self.record()
        self.assertTrue(bpy.ops.retopro.generate.poll())
        self.ctx.view_layer.objects.active = source
        bpy.ops.object.mode_set(mode='EDIT')
        self.assertFalse(bpy.ops.retopro.generate.poll())
        bpy.ops.object.mode_set(mode='OBJECT')
        self.assertTrue(bpy.ops.retopro.generate.poll())

    def test_another_source_picked_during_the_run(self):
        """ARCH 9.2 job_finish step 1: the result goes to the source of the run, not to the current setting."""
        first = self.head('First')
        second = assets.to_object('Second', *assets.sphere(3))
        self.record()
        self.assertEqual(self.modal([lambda op: self.pick_source(second)]), {'FINISHED'})
        low = self.scene.find_low(self.ctx, first)
        self.assertIsNotNone(low)
        self.assertEqual((low.name, low.retopro.source), ('First_retopo', first))
        self.assertIsNone(self.scene.find_low(self.ctx, second))
        self.assertEqual(self.settings.source.object, second)
        # Again, now that both sources have a result: only that of the first one is replaced.
        low_of_second = self.generate()
        before = self.state(low_of_second)
        self.pick_source(first)
        old = self.bridge.mesh_hash(low)
        self.props.target_quads = 700
        self.assertEqual(self.modal([lambda op: self.pick_source(second)]), {'FINISHED'})
        self.assertEqual(self.scene.find_low(self.ctx, first), low)
        self.assertNotEqual(self.bridge.mesh_hash(low), old)
        self.assertEqual(self.state(low_of_second), before)

    def test_edit_mode_when_the_engine_is_ready(self):
        """ARCH 6.5 'Waiting for the user' and 14: mesh data assigned in Edit Mode is lost, so the result waits."""
        self.head()
        self.record()
        low = self.generate()
        old = self.bridge.mesh_hash(low)
        self.props.target_quads = 700

        def enter_edit(_op):
            self.ctx.view_layer.objects.active = low
            bpy.ops.object.mode_set(mode='EDIT')

        def waits(_op):
            job = self.runtime.active.job
            return job.state == 'DONE' and 'Leave Edit Mode to receive the result' in job.message

        def leave_edit(_op):
            bpy.ops.object.mode_set(mode='OBJECT')
            self.assertEqual(self.bridge.mesh_hash(low), old, 'nothing may be replaced in Edit Mode')
        self.assertEqual(self.modal([enter_edit, waits, 'TIMER', leave_edit]), {'FINISHED'})
        self.assert_matches(low, self.runs()[-1])


# -- asking before user work is lost ---------------------------------------------------------------------------------

class ConfirmTest(GenerateSpec):
    def setUp(self):
        super().setUp()
        self.source = self.head()
        self.record()

    def ask(self, **properties) -> list:
        """Press the button. Returns the questions, as (operator, message)."""
        cls, asked = addon_module('core.job_operator').RETOPRO_OT_confirm_job, []
        self.replace(cls, 'execute', lambda op, _context: asked.append((op.operator, op.message)) or {'CANCELLED'})
        starts = len(self.runs())
        result = self.modal(**properties)
        self.assertEqual(result, {'CANCELLED'} if asked else {'FINISHED'})
        self.assertEqual(len(self.runs()) - starts, 0 if asked else 1)
        return asked

    def test_nothing_to_lose(self):
        """ARCH 9.2 `job_confirm`: '' without a result, after an untouched Generate and after Auto Unwrap."""
        self.assertEqual(self.ask(), [])
        self.assertEqual(self.ask(), [])
        low = self.low()
        self._smart_uv(low)                                    # RetoProUV with uv_origin AUTO
        seams = low.data.attributes.new('retopro_auto_seam', 'BOOLEAN', 'EDGE')
        seams.data[3].value = True
        low.data.edges[3].use_seam = True
        self.assertEqual(self.ask(), [], 'our own seams and UVs are not the user\'s work')
        self.place(self.low(), Matrix.Translation((1, 0, 0)))
        self.assertEqual(self.ask(), [], 'moving is no edit: the fingerprint is in local space (ARCH 6.4)')

    def test_user_work(self):
        """ARCH 9.2 `job_confirm`: a user's UV map, a hand-marked seam and an edited mesh."""
        def uv_map(low):
            low.data.uv_layers.new(name='Mine')

        def seam(low):
            low.data.edges[0].use_seam = True
        for change in (uv_map, seam, self.edit):
            with self.subTest(change.__name__):
                low = self.generate()
                change(low)
                before = self.state(low)
                self.assertEqual(self.ask(), [('retopro.generate', REPLACES)])
                self.assertEqual(self.state(low), before, 'nothing happens before the user agrees')

    def test_after_the_answer(self):
        """ARCH 6.5: with `confirmed` the job starts without asking again, and `execute` never asks."""
        low = self.generate()
        self.edit(low)
        self.assertEqual(self.ask(confirmed=True), [])
        self.edit(low)
        self.generate()
        self.assertEqual(self.ask(), [], 'the edit is gone, so there is nothing left to lose')


# -- out of date -----------------------------------------------------------------------------------------------------

class StaleTest(GenerateSpec):
    def setUp(self):
        super().setUp()
        self.source = self.head()
        self.record()
        self.guides = Guides(self, assets.blob_strokes('LOOP', radius_in_edges=5))

    def test_no_result(self):
        """ARCH 6.8: '' when the step has no result yet, also for a result that was not made by Generate."""
        self.assertEqual(self.step.stale(self.ctx), '')
        self.make_low(self.source, 300, uv=False)
        self.assertEqual(self.step.stale(self.ctx), '')

    def test_guides(self):
        """ARCH 6.8 and 13, A4 'Verify': an added stroke makes the result stale, a new run clears it. Seams are not used
        by the engine (ARCH 11), so they do not count."""
        self.generate()
        self.assertEqual(self.step.stale(self.ctx), '')
        self.guides.keys['SEAM'] = 'b'
        self.assertEqual(self.step.stale(self.ctx), '')
        for kind in ENGINE_KINDS:
            with self.subTest(kind):
                self.guides.keys[kind] += '+'
                self.assertEqual(self.step.stale(self.ctx), GUIDES_CHANGED)
                self.generate()
                self.assertEqual(self.step.stale(self.ctx), '')

    def test_guides_changed_during_the_run(self):
        """ARCH 9.2: guides_key is taken in job_start, so a stroke drawn during the run is not in the result."""
        self.assertEqual(self.modal([lambda op: self.guides.keys.update(FLOW='new')]), {'FINISHED'})
        self.assertEqual(self.step.stale(self.ctx), GUIDES_CHANGED)

    def test_source(self):
        """ARCH 6.8 and 9.2: an edited source, and Fix or Discard Fix after the run. Moving the source is no change
        of the source; since the review (WIZ-3) it is a notice of its own when the retopo did not move with it, because
        the two no longer lie on each other. Moved together they give none."""
        low = self.generate()
        self.place(self.source, POSES['rotated'])
        self.assertIn('moved, turned or scaled on its own', self.step.stale(self.ctx))
        self.assertNotEqual(self.step.stale(self.ctx), SOURCE_CHANGED)
        self.place(low, addon_module('core.mesh_bridge').rigid_matrix(self.source))
        self.assertEqual(self.step.stale(self.ctx), '')
        self.edit(self.source)
        self.assertEqual(self.step.stale(self.ctx), SOURCE_CHANGED)
        self.generate()
        self.assertEqual(self.step.stale(self.ctx), '')
        self.fixed_copy(self.source)
        self.assertEqual(self.step.stale(self.ctx), SOURCE_CHANGED, 'after Fix')
        self.generate()
        self.assertEqual(self.step.stale(self.ctx), '')
        self.settings.source.use_prepared = False
        self.assertEqual(self.step.stale(self.ctx), SOURCE_CHANGED, 'without the fixed copy')

    def test_settings_are_no_reason(self):
        """ARCH 9.2: changed settings are on the same screen and give no notice."""
        self.generate()
        self.props.target_quads, self.props.symmetry_x, self.props.adaptivity = 900, True, .1
        self.assertEqual(self.step.stale(self.ctx), '')

    def test_wizard(self):
        """ARCH 6.8: the notice reaches the wizard, Next stays unlocked (PLAN 3), and a finished job refreshes it."""
        self.enter()
        self.generate()
        self.assertEqual(self.runtime.stale, {})
        self.guides.keys['LOOP'] = 'new'
        addon_module('core.steps').refresh_stale(self.ctx)
        self.assertEqual(self.runtime.stale, {'GENERATE': GUIDES_CHANGED})
        self.assertIn(GUIDES_CHANGED, plain(screen_text(self.draw_wizard())))
        self.assertTrue(bpy.ops.retopro.step_next.poll())
        self.generate()
        self.assertEqual(self.runtime.stale, {})


# -- the report ------------------------------------------------------------------------------------------------------

class ReportTest(GenerateSpec):
    def test_report(self):
        """ARCH 9.2 `report`: the parsed report of the current retopo, cached by its text; None without one."""
        self.assertIsNone(self.api.report(self.ctx))
        self.head(mesh=assets.blob(3))
        self.assertIsNone(self.api.report(self.ctx))
        low = self.low_with(sample_report())
        first = self.api.report(self.ctx)
        self.assertEqual(first, sample_report())
        self.assertIs(self.api.report(self.ctx), first)
        low.retopro.report_json = json.dumps(sample_report(seconds=9))
        self.assertEqual(self.api.report(self.ctx)['seconds'], 9)
        for text in ('', '{"half":', '[1, 2]'):
            low.retopro.report_json = text
            self.assertIsNone(self.api.report(self.ctx), text)
        self.delete_like_user(low)
        self.assertIsNone(self.api.report(self.ctx))

    def unfollowed(self, *entries, members=None, existing=None) -> list[dict]:
        guides = Guides(self)
        guides.existing = {e['id'] for e in entries} if existing is None else existing
        report = sample_report(strokes=list(entries))
        report['addon']['members'] = members or {}
        self.low_with(report)
        return sorted(self.api.unfollowed(self.ctx), key=lambda e: e['id'])

    def test_unfollowed(self):
        """ARCH 9.2 `unfollowed`: {id, kind, status, reason}; the kinds as in ARCH 4."""
        # AMBIGUOUS: the documents do not say whether `partly` and `ignored` belong to the list. The entries carry their
        # status, show_adherence tints `partly` as well (ARCH 8.4), and an ignored stroke was not followed either, so
        # both do here and in the tests below.
        self.assertEqual(self.unfollowed(
            stroke_entry(0, 1, 'loop', 'not_followed', 'too_few_quads'), stroke_entry(1, 2, 'flow'),
            stroke_entry(2, 3, 'flow', 'partly', 'conflict'),
            stroke_entry(3, 4, 'density', 'not_followed', 'unknown')), [
                {'id': 1, 'kind': 'LOOP', 'status': 'not_followed', 'reason': 'too_few_quads'},
                {'id': 3, 'kind': 'FLOW', 'status': 'partly', 'reason': 'conflict'},
                {'id': 4, 'kind': 'DENSITY', 'status': 'not_followed', 'reason': 'unknown'}])

    def test_worst_record_wins(self):
        """CONTRACT 7.2: records are grouped by id, the worst wins, `ignored` counts only when all are ignored."""
        other = ('ignored', 'other_side')
        self.assertEqual(self.unfollowed(
            stroke_entry(0, 1), stroke_entry(1, 1, 'loop', 'not_followed', 'conflict', mirrored=True),
            stroke_entry(2, 1, 'loop', 'partly', 'unknown'),
            stroke_entry(3, 2, 'flow', *other), stroke_entry(4, 2, 'flow', mirrored=True),
            stroke_entry(5, 3, 'flow', *other), stroke_entry(6, 3, 'flow', 'not_followed', 'off_surface')), [
                {'id': 1, 'kind': 'LOOP', 'status': 'not_followed', 'reason': 'conflict'},
                {'id': 3, 'kind': 'FLOW', 'status': 'not_followed', 'reason': 'off_surface'}])

    def test_members_and_deleted_strokes(self):
        """ARCH 9.2: `members` maps a report id to the joined strokes; only strokes that still exist are listed."""
        entries = (stroke_entry(0, 1, 'loop', 'not_followed', 'too_few_quads'),
                   stroke_entry(1, 5, 'flow', 'not_followed', 'unknown'))
        found = self.unfollowed(*entries, members={'1': [1, 4, 7]}, existing={1, 4, 9})
        self.assertEqual([(e['id'], e['kind'], e['reason']) for e in found],
                         [(1, 'LOOP', 'too_few_quads'), (4, 'LOOP', 'too_few_quads')])

    def test_nothing_unfollowed(self):
        """ARCH 9.2, CONTRACT 7.2: [] without a result, without strokes, and when all were followed."""
        self.assertEqual(self.api.unfollowed(self.ctx), [])
        self.assertEqual(self.unfollowed(), [])
        self.assertEqual(self.unfollowed(stroke_entry(0, 1), stroke_entry(1, 2, 'flow')), [])

    def joined(self) -> list:
        """Three loops; the first one is joined from the strokes 1 and 7 and has a mirrored copy."""
        strokes = assets.blob_strokes('LOOP', radius_in_edges=5)
        strokes[0].member_ids = (1, 7)
        strokes[2].member_ids = ()                             # allowed by the default of the field
        return [*strokes, assets.mirrored(strokes[0])]

    def test_statuses_reach_all_members(self):
        """ARCH 9.2 job_finish step 4 and 13, A4 'Verify': show_adherence gets the worst status per id, for every member
        of a joined stroke."""
        self.head()
        guides = Guides(self, self.joined())
        for worst, better in (('0', '3'), ('3', '0')):         # the stroke and its mirrored copy, in both orders
            with self.subTest(worst_record=worst):
                self.record('ok', strokes={worst: {'status': 'not_followed', 'reason': 'conflict'},
                                           better: {'status': 'partly', 'reason': 'unknown'},
                                           '1': {'status': 'partly', 'reason': 'unknown'}})
                guides.adherence.clear()
                self.generate()
                self.assertTrue(guides.adherence, 'show_adherence was not called')
                status = guides.adherence[-1]
                self.assertEqual((status.get(1), status.get(7), status.get(2)),
                                 ('not_followed', 'not_followed', 'partly'))
                self.assertIn(status.get(3), (None, 'followed'))
        low = self.low()
        self.assertIsNotNone(low)
        members = json.loads(low.retopro.report_json)['addon']['members']
        self.assertEqual(sorted(members['1']), [1, 7])
        self.assertEqual((members.get('2') or [2], members.get('3') or [3]), ([2], [3]))
        self.assertEqual({(e['id'], e['status']) for e in self.api.unfollowed(self.ctx)},
                         {(1, 'not_followed'), (7, 'not_followed'), (2, 'partly')})

    def test_a_good_run_clears_the_tint(self):
        """ARCH 9.2 job_finish step 4: after a run in which all strokes were followed, none is marked any more."""
        self.head()
        guides = Guides(self, self.joined())
        self.record('unfollowed')
        self.generate()
        self.assertEqual({guides.adherence[-1].get(i) for i in (1, 7, 2, 3)}, {'not_followed'})
        calls = len(guides.adherence)
        self.record('ok')
        self.generate()
        self.assertGreater(len(guides.adherence), calls)
        self.assertLessEqual(set(guides.adherence[-1].values()), {'followed'})
        self.assertEqual(self.api.unfollowed(self.ctx), [])


# -- the screen ------------------------------------------------------------------------------------------------------

class ScreenTest(GenerateSpec):
    def screen(self, report: dict | None = None, partial: bool = False) -> list:
        if report is not None:
            self.low_with(report, partial)
        self.enter()
        self.runtime.clear_message()
        return self.draw()

    def test_settings(self):
        """PLAN 3 screen 3: quad count, adaptive density, sharp-edge angle, symmetry, guide strength, keep openings, and
        the Generate button. ARCH 7.2: engine and anisotropy are under Advanced, which is closed."""
        self.head(mesh=assets.blob(3))
        self.use_fake_engine()
        drawn = self.screen()
        shown = [d.what for d in drawn if d.enabled]
        for name in ('target_quads', 'adaptivity', 'sharp_angle', 'symmetry_x', 'guide_strength', 'keep_openings',
                     'retopro.generate'):
            self.assertIn(name, shown)
        for name in ('engine', 'anisotropy'):
            self.assertNotIn(name, shown)
        # AMBIGUOUS: ARCH 5.1 lists no property for "Advanced (closed)". The harness allows no layout.panel() in a step,
        # so there has to be a switch with that text. Its name is not checked.
        switch = next((d for d in drawn if d.call == 'prop' and 'Advanced' in d.text), None)
        self.assertIsNotNone(switch, 'there is no Advanced switch')
        setattr(switch.args['data'], switch.args['property'], True)
        shown = [d.what for d in self.draw() if d.enabled]
        for name in ('engine', 'anisotropy', 'target_quads'):
            self.assertIn(name, shown)

    def test_statistics(self):
        """PLAN 3: quad count, percentage of quads and poles. Poles are `irregular_vertices` (CONTRACT 7.2)."""
        text = ' '.join(re.findall(r'[\w.%]+', plain(screen_text(self.screen(sample_report())))))
        self.assertRegex(text, r'\b4739\b')
        self.assertRegex(text, r'(?i)\bquads\b')
        self.assertRegex(text, r'\b137\b')
        self.assertRegex(text, r'(?i)\bpoles\b')
        shares = [float(x) for x in re.findall(r'(\d+(?:\.\d+)?) ?%', text)]
        self.assertTrue([x for x in shares if abs(x - 95.01) < .6], f'no percentage of quads in: {text}')

    def test_no_statistics_without_a_result(self):
        """PLAN 3: statistics belong to a result."""
        self.head(mesh=assets.blob(3))
        self.assertNotRegex(plain(screen_text(self.screen())), r'(?i)\d+ poles|poles:? \d+')

    def test_display_switch(self):
        """ARCH 5.1: `display` says how the result is drawn, so it is on the screen once there is one."""
        self.assertIn('display', [d.what for d in self.screen(sample_report())])

    def test_unfollowed_strokes(self):
        """PLAN 3 (which strokes were not followed); ARCH 7.2: grouped by type with the reason."""
        def show(*entries):
            guides = Guides(self)
            guides.existing = {e['id'] for e in entries}
            return self.screen(sample_report(strokes=list(entries)))
        clean = show(stroke_entry(0, 1), stroke_entry(1, 2, 'flow'))
        self.assertNotRegex(screen_text(clean), r'(?i)not (fully )?followed')
        small = [stroke_entry(i, i + 1, 'loop', 'not_followed', 'too_few_quads') for i in range(2)]
        flow = stroke_entry(2, 3, 'flow', 'not_followed', 'conflict')
        both = self.extra_text(clean, show(*small, flow))
        self.assertRegex(both, r'(?i)\bloops?\b')
        self.assertRegex(both, r'(?i)\bflow\b')
        self.assertRegex(both, r'\b2\b', 'two loops are one group')
        # The wording of the reasons is not documented, but another reason has to read differently.
        crossing = [dict(e, reason='conflict') for e in small]
        self.assertNotEqual(self.extra_text(clean, show(*small)), self.extra_text(clean, show(*crossing)))
        self.assertNotIn('too_few_quads', both, 'codes are for programs, not for artists')

    def test_partial_result(self):
        """ARCH 7.2 (red box), CONTRACT 8: imported, marked partial, never presented as a normal success."""
        self.head()
        self.use_fake_engine('partial')
        low = self.generate()
        self.assertTrue(low.retopro.is_partial)
        self.assertGreater(len(low.data.polygons), 0)
        self.assertEqual(self.runtime.message[0], 'ERROR')
        drawn = self.screen()
        red = screen_text(d for d in drawn if d.alert)
        self.assertRegex(red, r'(?i)missing|incomplete|partial|not covered|coverage')
        self.assertIn('box', [d.call for d in drawn])
        self.assertEqual(self.step.blocker(self.ctx), '', 'the artist may look at it and go on')

    def test_gaps(self):
        """ARCH 7.2 and 13, A4 'Verify'; CONTRACT 7.4: `gaps` shows the yellow box with number and size of the areas."""
        self.head()
        self.use_fake_engine('gaps')
        low = self.generate()
        self.assertFalse(low.retopro.is_partial)
        drawn = self.screen()
        # AMBIGUOUS: the documents give the text for two areas only (test_lost_areas), so one area may be worded freely.
        text = plain(screen_text(drawn))
        self.assertRegex(text, r'\b1 area')
        self.assertRegex(text, r'(?i)missing')
        self.assertRegex(text, r'\b1\.8 ?%')
        self.assertIn('box', [d.call for d in drawn])
        self.assertEqual(screen_text(d for d in drawn if d.alert), '', 'red is for partial results')

    def test_lost_areas(self):
        """ARCH 7.2: the example text of the yellow box, "2 areas of the source are missing (largest 1.8%)"."""
        patches = [{'center': [0, 0, 1], 'area_ratio': .018}, {'center': [0, 1, 0], 'area_ratio': .004}]
        text = plain(screen_text(self.screen(sample_report(
            warnings=[{'code': 'low_coverage', 'message': '2% of the source is not covered'}],
            coverage={'ratio': .975, 'threshold': .9, 'lost_islands': [], 'lost_patches': patches}))))
        self.assertIn('2 areas of the source are missing (largest 1.8%)', text)

    def test_low_coverage_without_a_patch(self):
        """CONTRACT 7.4: `low_coverage` must be shown in the result box, also when no patch is large enough to be
        listed."""
        clean = self.screen(sample_report())
        text = self.extra_text(clean, self.screen(sample_report(
            warnings=[{'code': 'low_coverage', 'message': '5% of the source is not covered'}],
            coverage={'ratio': .95, 'threshold': .9, 'lost_islands': [], 'lost_patches': []})))
        self.assertRegex(text, r'(?i)missing|cover')

    def test_new_openings(self):
        """ARCH 7.2: `new_openings` has a yellow box too."""
        clean = self.screen(sample_report())
        text = self.extra_text(clean, self.screen(sample_report(warnings=[
            {'code': 'new_openings', 'message': 'The result has openings that the source does not have'}])))
        self.assertRegex(text, r'(?i)opening|hole')

    def test_values_that_were_not_measured(self):
        """CONTRACT 6.1: readers must accept null for every value inside fit, coverage, symmetry and strokes."""
        entry = {k: None if k not in ('index', 'id', 'type', 'mirrored', 'status', 'reason') else v
                 for k, v in stroke_entry(0, 1, 'flow', 'ignored', 'unsupported').items()}
        report = sample_report(strokes=[entry], fit=dict.fromkeys(sample_report()['fit']),
                               coverage=dict.fromkeys(sample_report()['coverage']),
                               symmetry=dict.fromkeys(sample_report()['symmetry']),
                               warnings=[{'code': 'low_coverage', 'message': 'x'}])
        guides = Guides(self)
        guides.existing = {1}
        self.assertRegex(plain(screen_text(self.screen(report))), r'\b4739\b')
        self.assertEqual(self.api.unfollowed(self.ctx),
                         [{'id': 1, 'kind': 'FLOW', 'status': 'ignored', 'reason': 'unsupported'}])
        self.assertRegex(plain(screen_text(self.screen(sample_report(fit=None, symmetry=None)))), r'\b4739\b')

    def test_fixed_copy(self):
        """ARCH 7.2 and 9.1: the state of the fixed copy is shown before a run, and GENERATE says when it is stale."""
        source = self.head()
        self.use_fake_engine()
        without = self.screen()
        self.fixed_copy(source)
        self.assertRegex(self.extra_text(without, self.screen()), r'(?i)fixed copy')
        self.edit(source)
        text = self.extra_text(without, self.screen())
        self.assertRegex(text, r'(?i)fixed copy')
        self.assertRegex(text, r'(?i)out of date|changed')

    def test_mirror_without_symmetry(self):
        """ARCH 11 'Symmetry': a warning when mirror_x is on but symmetry_x is off."""
        # AMBIGUOUS: the text and the place are not given. The screen has to say something about it.
        self.head(mesh=assets.blob(3))
        self.use_fake_engine()
        Guides(self, assets.blob_strokes('LOOP', radius_in_edges=5))
        without = self.screen()
        self.settings.guides.mirror_x = True
        self.assertRegex(self.extra_text(without, self.screen()), r'(?i)mirror|symmetr')
        self.props.symmetry_x = True
        both = self.screen()
        self.settings.guides.mirror_x = False
        self.assertEqual(self.extra_text(self.screen(), both), '', 'no warning when both are on')

    def test_off_centre_loop(self):
        """ARCH 8.4 step 7: the GENERATE screen warns about a loop that crosses the mirror plane off-centre."""
        self.head(mesh=assets.blob(3))
        self.use_fake_engine()
        guides = Guides(self, assets.blob_strokes('LOOP', radius_in_edges=5))
        self.settings.guides.mirror_x = self.props.symmetry_x = True
        self.assertNotIn(OFF_CENTRE, plain(screen_text(self.screen())))
        guides.off_centre = 1
        self.assertIn(OFF_CENTRE, plain(screen_text(self.screen())))

    def test_enter(self):
        """ARCH 7.2: entering shows source, low and guides, with the style of `display`; leaving changes nothing."""
        source = self.head(mesh=assets.blob(3))
        self.use_fake_engine()
        low = self.make_low(source, 300, uv=False)
        guides = addon_module('guides.api').ensure(self.ctx)
        for style in ('WIRE', 'SOLID', 'HIDDEN'):
            with self.subTest(style):
                self.scene.set_stage(self.ctx, source=False, low=False, guides=False)
                self.props.display = style
                for obj in (source, guides, low):
                    obj.hide_set(True)
                self.enter()
                self.assertEqual((source.hide_get(), guides.hide_get(), low.hide_get()),
                                 (False, False, style == 'HIDDEN'))
                if style != 'HIDDEN':
                    self.assertEqual((low.display_type, low.show_in_front, low.show_wire), STYLES[style])
                before = self.state(low)
                self.step.leave(self.ctx)
                self.assertEqual(self.state(low), before)
                self.assertEqual((source.hide_get(), guides.hide_get()), (False, False))

    def test_enter_without_objects(self):
        """ARCH 5.3 and 6.1: missing and deleted objects are skipped, on entering and while drawing."""
        self.use_fake_engine()
        self.screen()
        source = self.head(mesh=assets.blob(3))
        low = self.make_low(source, 300, uv=False)
        self.screen()
        self.delete_like_user(low)
        self.screen()
        self.delete_like_user(source)
        self.screen()
        self.assertEqual(self.step.stale(self.ctx), '')
        self.assertEqual(self.step.blocker(self.ctx), BLOCKER)

    def test_drawing_writes_nothing(self):
        """ARCH 7.1: no writes to Blender data during draw, in any state of the screen."""
        source = self.head(mesh=assets.blob(3))
        Guides(self, assets.blob_strokes('LOOP', radius_in_edges=5)).radii = {1: .1}
        self.fixed_copy(source)
        missed = sample_report(strokes=[stroke_entry(0, 1, 'loop', 'not_followed', 'unknown')])
        for mode, report, partial in (('ok', None, False), ('no_start', sample_report(), False), ('ok', missed, True)):
            with self.subTest(mode, partial=partial):
                self.use_fake_engine(mode)
                self.screen(report, partial)
                objects = list(self.ctx.scene.objects)
                before, names = [self.state(o) for o in objects if o.type == 'MESH'], self.data_names()
                self.draw_wizard()                             # checks the settings itself
                self.assertEqual([self.state(o) for o in objects if o.type == 'MESH'], before)
                self.assertEqual(self.data_names(), names)

    def test_drawing_is_cheap(self):
        """ARCH 7.1: draw and blocker touch no files, start no process, compute no fingerprint, and take under 2 ms."""
        source = self.head(mesh=assets.sphere(6))
        guides = Guides(self, assets.blob_strokes('LOOP', radius_in_edges=5))
        guides.radii = {1: .01, 2: .02}
        self.fixed_copy(source)
        self.use_fake_engine('no_start')
        self.make_low(source, 6000, uv=False)
        missed = [stroke_entry(i, i, 'loop', 'not_followed', 'conflict') for i in range(1, 4)]
        self.screen(sample_report(strokes=missed))
        calls = []

        def watch(module, name):
            original = getattr(module, name)

            def watched(*args, **kwargs):
                calls.append(name)
                return original(*args, **kwargs)
            return mock.patch.object(module, name, watched)
        guides_api, uv_api = addon_module('guides.api'), addon_module('uv.api')
        with contextlib.ExitStack() as stack:
            for module, names in ((builtins, ('open',)), (os, ('stat', 'lstat', 'listdir', 'scandir', 'access')),
                                  (subprocess, ('Popen',)),
                                  (self.bridge, ('fingerprint', 'world_triangles', 'flatten')),
                                  (guides_api, ('fingerprint', 'loop_radii', 'extract')), (uv_api, ('has_user_work',))):
                for name in names:
                    stack.enter_context(watch(module, name))
            self.draw()
            self.step.blocker(self.ctx)
        self.assertEqual(calls, [])

        def fastest(function) -> float:                        # the best of many: the machine may be busy
            best = math.inf
            for _ in range(60):
                began = time.perf_counter()
                function()
                best = min(best, time.perf_counter() - began)
            return best * 1000
        self.assertLess(fastest(lambda: self.step.blocker(self.ctx)), 2)
        self.assertLess(fastest(lambda: self.step.draw(QuickLayout(), self.ctx)), 2)


class SmallLoopTest(GenerateSpec):
    """ARCH 9.2 "Loops that are too small": a warning before the run (PLAN 2: the UI must warn)."""
    PATTERN = r'(\d+) loops? (?:is|are) too small for (\d+) quads\. Use about (\d+), or paint density there'

    def setUp(self):
        super().setUp()
        self.use_fake_engine()
        self.guides = Guides(self, assets.blob_strokes('LOOP', radius_in_edges=5))

    def warning(self, quads: int) -> tuple[int, ...] | None:
        """(loops, quads, suggestion) on the screen, without entering it again: `draw` does the arithmetic."""
        self.props.target_quads = quads
        found = re.search(self.PATTERN, self.text())
        return tuple(map(int, found.groups())) if found else None

    def area(self) -> float:
        obj = self.source_api.get_engine_input(self.ctx)
        return self.exchange.surface_area(*self.bridge.world_triangles(self.ctx, obj))

    def test_blob_rings(self):
        """ARCH 13, A4 'Verify': the blob rings at 2000 (all three) and at 8000 (none)."""
        self.head(mesh=assets.blob(5))
        for i, stroke in enumerate(self.guides.strokes, 1):
            loop = np.vstack([stroke.points, stroke.points[:1]])
            self.guides.radii[i] = float(np.linalg.norm(np.diff(loop, axis=0), axis=1).sum() / (2 * math.pi))
        self.enter()
        self.assertEqual(self.warning(2000), (3, 2000, suggested_quads(self.area(), min(self.guides.radii.values()))))
        self.assertIsNone(self.warning(8000))
        self.props.target_quads = 2000
        self.assertIn('3 loops are too small for 2000 quads. Use about', self.text())

    def test_threshold_and_suggestion(self):
        """ARCH 9.2: small means a radius under 4 e, and the suggestion is 16 area / r^2 rounded up to two digits, so
        following it removes the warning."""
        self.head(mesh=assets.sphere(4))
        area = self.area()
        limit = 4 * self.exchange.nominal_edge(area, 2000)
        self.guides.radii = {1: limit * 1.01, 2: limit * .99, 3: limit * .7}
        self.enter()
        count, quads, suggestion = self.warning(2000) or (0, 0, 0)
        self.assertEqual((count, quads), (2, 2000))
        self.assertEqual(suggestion, suggested_quads(area, limit * .7))
        self.assertEqual(suggestion, 4100, 'the example of the text')
        self.assertIsNone(self.warning(suggestion))
        self.guides.radii = {1: limit * 1.01}
        self.enter()
        self.assertIsNone(self.warning(2000))

    def test_area_of_the_engine_input(self):
        """ARCH 9.2: the area is that of the engine input in world units: a scaled source, and a fixed copy."""
        source = self.head(mesh=assets.sphere(4), pose=Matrix.Scale(3, 4))
        self.guides.radii = {1: .5}
        self.enter()
        self.assertEqual((self.warning(2000) or (0, 0, 0))[2], suggested_quads(self.area(), .5))
        self.fixed_copy(source)
        self.enter()
        self.assertEqual(self.source_api.get_engine_input(self.ctx), self.settings.source.prepared)
        self.assertEqual((self.warning(2000) or (0, 0, 0))[2], suggested_quads(self.area(), .5))

    def test_no_loops(self):
        """ARCH 9.2: without closed loops there is nothing to warn about, also after they were removed."""
        self.head(mesh=assets.sphere(4))
        self.guides.radii = {1: .1}
        self.enter()
        self.assertIsNotNone(self.warning(2000))
        self.guides.radii = {}
        self.enter()
        self.assertIsNone(self.warning(2000))

    def test_a_loop_that_no_count_can_save(self):
        """ARCH 9.2 and 5.1: a loop whose suggestion would exceed the 1000000 quads of the setting."""
        # AMBIGUOUS: the documents do not cover this. A number that cannot be entered helps nobody, so only the first half
        # of the text is expected, and no suggestion above the limit.
        self.head(mesh=assets.sphere(4))
        self.guides.radii = {1: .01}
        self.enter()
        self.props.target_quads = 2000
        text = self.text()
        self.assertRegex(text, r'\b1 loops? (is|are) too small')
        self.assertLessEqual(max(int(n) for n in re.findall(r'\d+', text)), 1000000)


class EngineStatusTest(GenerateSpec):
    """ARCH 9.2 "Engine that does not start"."""

    def show(self, status: str) -> list:
        if status == 'MISSING':
            self.use_fake_engine()
            self.set_engine(['/nowhere/retopro-engine'])
        else:
            self.use_fake_engine({'OK': 'ok', 'BLOCKED': 'no_start', 'MISMATCH': 'old_protocol'}[status])
        self.assertEqual(self.client.engine_status()[0], status)
        self.enter()
        self.runtime.clear_message()
        return self.draw()

    def test_texts_and_buttons(self):
        """The text of each status and its buttons: Use QuadriFlow always, Try Again only for BLOCKED."""
        self.head(mesh=assets.blob(3))
        usual = screen_text(self.show('OK'))
        for text in (MISSING, BLOCKED, MISMATCH):
            self.assertNotIn(text, usual)
        self.assertNotIn('retopro.engine_check', [d.what for d in self.show('OK')])
        for status, text in (('MISSING', MISSING), ('BLOCKED', BLOCKED), ('MISMATCH', MISMATCH)):
            with self.subTest(status):
                drawn = self.show(status)
                self.assertIn(text, screen_text(drawn))
                buttons = [b for b in self.buttons(drawn) if b.enabled]
                self.assertTrue([b for b in buttons if 'Use QuadriFlow' in b.text], 'no button Use QuadriFlow')
                again = [b.text for b in buttons if b.what == 'retopro.engine_check']
                self.assertEqual(again, ['Try Again'] if status == 'BLOCKED' else [])

    def test_missing_says_that_guides_are_ignored(self):
        """ARCH 9.2, table: for MISSING the choice is "Use QuadriFlow (guides ignored)"."""
        # AMBIGUOUS: the words in brackets can be part of the button or a note beside it. Either will do.
        self.head(mesh=assets.blob(3))
        text = plain(screen_text(self.show('MISSING')))
        self.assertRegex(text, r'(?i)guides? (strokes )?(are )?ignored|ignores (your )?guide')

    def test_enter_probes_the_engine(self):
        """ARCH 6.7 and 7.2: in a new session the status is UNKNOWN until the screen is entered."""
        self.head(mesh=assets.blob(3))
        self.use_fake_engine('no_start')
        self.replace(self.client, '_status', ('UNKNOWN', ''))  # a new session; the frozen core has no function for it
        self.assertEqual(self.client.engine_status()[0], 'UNKNOWN')
        self.enter()
        self.assertEqual(self.client.engine_status()[0], 'BLOCKED')
        self.assertIn(BLOCKED, screen_text(self.draw()))

    def test_generate_is_refused(self):
        """ARCH 9.2 job_start step 1: anything but OK raises the text for that code."""
        self.head(mesh=assets.blob(3))
        for status, text in (('MISSING', MISSING), ('BLOCKED', BLOCKED), ('MISMATCH', MISMATCH)):
            with self.subTest(status):
                self.show(status)
                self.refused(text)
                self.assertEqual(self.props.engine, 'NATIVE')

    def test_try_again(self):
        """ARCH 6.7 and 9.2: after the user has allowed the engine, Try Again finds it."""
        self.head(mesh=assets.blob(3))
        self.show('BLOCKED')
        os.environ['RETOPRO_FAKE_MODE'] = 'ok'
        self.assertIn(BLOCKED, screen_text(self.draw()), 'drawing does not probe')
        bpy.ops.retopro.engine_check()
        self.assertNotIn(BLOCKED, screen_text(self.draw()))
        self.generate()

    def test_quadriflow_needs_no_engine(self):
        """ARCH 9.2: with QuadriFlow chosen, the state of the native engine does not matter."""
        self.head(mesh=assets.blob(3))
        self.props.engine = 'QUADRIFLOW'
        self.assertNotIn(MISSING, screen_text(self.show('MISSING')))
        self.props.target_quads = 300
        self.assertGreater(len(self.generate().data.polygons), 0)
        self.assertEqual(self.props.engine, 'QUADRIFLOW')


# -- standing rules --------------------------------------------------------------------------------------------------

class StandingRulesTest(GenerateSpec):
    def test_nothing_of_the_users_changes(self):
        """PLAN 3 screen 1 and PLAN 6: the original mesh and the preferences are never modified, whether a run succeeds,
        fails or is cancelled."""
        source = self.head(pose=POSES['scaled'])
        source.modifiers.new('Subdivision', 'SUBSURF').levels = 0
        source.data.materials.append(bpy.data.materials.new('Skin'))
        self.record()
        with self.assert_source_untouched(source), self.assert_preferences_untouched():
            self.enter()
            self.settings.source.preset = 'ORGANIC'
            self.props.symmetry_x = True
            self.generate()
            self.generate()
            for mode in ('error', 'partial', 'gaps', 'unfollowed'):
                self.record(mode)
                self.run_generate()
            self.record('slow')
            self.assertEqual(self.modal([self.working, 'ESC']), {'CANCELLED'})
            self.draw_wizard()
            self.step.leave(self.ctx)

    def test_other_objects_are_left_alone(self):
        """ARCH 4: an object that is not linked belongs to the user."""
        other = assets.to_object('Other', *assets.cube(3))
        other.select_set(True)
        self.head()
        before = self.state(other)
        self.record()
        self.generate()
        self.generate()
        self.assertEqual(self.state(other), before)

    def test_fixed_copy_is_left_alone(self):
        """ARCH 9.1: the fixed copy belongs to the Source step and stays hidden."""
        copy_ = self.fixed_copy(self.head())
        before = self.state(copy_)
        self.record()
        self.enter()
        self.generate()
        self.assertEqual(self.state(copy_), before)
        self.assertTrue(copy_.hide_get())


# -- the installed engine --------------------------------------------------------------------------------------------

class KeptJobs(GenerateSpec):
    """Reads the files of a job through RETOPRO_KEEP_JOBS (CONTRACT 2)."""

    def setUp(self):
        super().setUp()
        os.environ['RETOPRO_KEEP_JOBS'] = '1'
        self.addCleanup(self.forget_jobs)

    def forget_jobs(self) -> None:
        for name in self.job_dirs():
            shutil.rmtree(os.path.join(bpy.app.tempdir, name))

    def kept(self) -> types.SimpleNamespace:
        """Runs Generate and returns the retopo and the files of the job."""
        self.forget_jobs()
        low = self.generate()
        self.assertEqual(len(self.job_dirs()), 1)
        folder = os.path.join(bpy.app.tempdir, self.job_dirs()[0])
        job = None
        if os.path.isfile(os.path.join(folder, 'job.json')):
            with open(os.path.join(folder, 'job.json'), encoding='utf-8') as fh:
                job = json.load(fh)
        run = types.SimpleNamespace(path=lambda name: os.path.join(folder, {'output': 'out.rpmesh'}.get(name, name)))
        return types.SimpleNamespace(low=low, folder=folder, job=job, run=run)

    def assert_on_source(self, low, source, share: float) -> None:
        """The retopo lies on the source and covers its extent."""
        co, tris = self.bridge.world_triangles(self.ctx, source)
        have, size = world_co(low), diagonal(co)
        self.assertLess(np.median(distance_to_surface(have, co, tris)), share * size)
        self.assertLess(np.abs(have.min(0) - co.min(0)).max(), .1 * size)
        self.assertLess(np.abs(have.max(0) - co.max(0)).max(), .1 * size)
        self.assertGreater(signed_volume(have, face_lists(low)), 0, 'faces point inwards')


class RealEngineTest(KeptJobs):
    CORE = 'organic'                           # the engine under test; RealHardEngineTest runs the same with the other

    def use_real_engine(self, core: str | None = None) -> None:
        """The installed engine of this class's core, chosen as the artist chooses it: by Surface Type."""
        super().use_real_engine(core or self.CORE)
        self.props.surface_type = {'organic': 'ORGANIC', 'hard': 'HARD_SURFACE'}[core or self.CORE]

    def test_poses(self):
        """ARCH 13, A4 'Verify': the installed engine with rotated, scaled and mirrored sources, error below 1e-4 of the
        diagonal in world space."""
        self.use_real_engine()
        self.props.target_quads = 1000
        for name, pose in POSES.items():
            with self.subTest(name):
                source = self.head(name, mesh=assets.blob(5), pose=pose)
                with self.assert_source_untouched(source):
                    done = self.kept()
                self.assert_matches(done.low, done.run)
                self.assert_rigid(done.low, source)
                self.assert_on_source(done.low, source, .02)
                self.assertLessEqual({len(f) for f in face_lists(done.low)}, {3, 4})

    def test_moved_between_runs(self):
        """ARCH 13, A4 'Verify': also when the source or the retopo is moved between two runs."""
        self.use_real_engine()
        self.props.target_quads = 500
        source = self.head(mesh=assets.blob(4), pose=POSES['rotated'])
        low = self.kept().low
        self.place(source, POSES['scaled'])
        self.place(low, Matrix.Translation((9, 9, 9)))
        done = self.kept()
        self.assertEqual(done.low, low)
        self.assert_matches(low, done.run)
        self.assert_rigid(low, source)

    def test_strokes_and_an_engine_without_guides(self):
        """ARCH 13, A4 'Done' and CONTRACT 6.1: works with an engine that measures nothing and ignores strokes, and
        needs no change when the guided one arrives. There is one entry per record in either case."""
        self.use_real_engine()
        self.head(mesh=assets.blob(5))
        strokes = assets.blob_strokes('LOOP', radius_in_edges=5)
        guides = Guides(self, strokes)
        self.props.target_quads = 1000
        self.kept()
        report = self.api.report(self.ctx)
        self.assertEqual([e['id'] for e in report['strokes']], [s.id for s in strokes])
        self.assertTrue(guides.adherence)
        for entry in self.api.unfollowed(self.ctx):
            self.assertEqual(set(entry), {'id', 'kind', 'status', 'reason'})
            self.assertEqual(entry['kind'], 'LOOP')
        self.enter()
        self.assertRegex(self.text(), rf'\b{report["output"]["quads"]}\b')


class RealHardEngineTest(RealEngineTest):
    """PLAN 1, "Guides core versions": both engines ship, so what is asked of the installed engine is asked of each."""
    CORE = 'hard'


# -- QuadriFlow ------------------------------------------------------------------------------------------------------

class QuadriflowOperatorTest(KeptJobs):
    def setUp(self):
        super().setUp()
        self.props.engine, self.props.target_quads = 'QUADRIFLOW', 400

    def test_job_file(self):
        """CONTRACT 13.2: the job file, and how the settings get into it."""
        source = self.head(mesh=assets.blob(3), pose=POSES['rotated'])
        done = self.kept()
        job = done.job
        self.assertIsNotNone(job, 'there is no job.json')
        self.assertEqual((job['schema'], job['kind'], job['target_quads']), (1, 'quadriflow', 400))
        for key, name in (('input', 'in.rpmesh'), ('output', 'out.rpmesh'), ('report', 'report.json')):
            self.assertEqual(os.path.realpath(job[key]), os.path.realpath(os.path.join(done.folder, name)))
            self.assertTrue(os.path.isabs(job[key]))
        self.assertIsNone(job['symmetry_plane'])
        # AMBIGUOUS: no document says which settings fill preserve_boundary and preserve_sharp. keep_openings is the
        # obvious match for the first. For the second only the type is checked.
        self.assertIs(job['preserve_boundary'], True)
        self.assertIs(job['had_guides'], False)
        self.assertIsInstance(job['preserve_sharp'], bool)
        self.assertIsInstance(job['seed'], int)
        self.props.symmetry_x, self.props.keep_openings = True, False
        Guides(self, assets.blob_strokes('LOOP', radius_in_edges=5))
        job = self.kept().job
        np.testing.assert_allclose(job['symmetry_plane'], self.scene.symmetry_plane(source), atol=1e-5)
        self.assertIs(job['preserve_boundary'], False)
        self.assertIs(job['had_guides'], True)
        codes = [w['code'] for w in self.api.report(self.ctx)['warnings']]
        self.assertIn('guides_ignored', codes)

    def test_poses(self):
        """ARCH 13, A4 'Verify' and 6.4: the retopo lies on a rotated, scaled and mirrored source, with scale 1."""
        for name, pose in POSES.items():
            with self.subTest(name):
                source = self.head(name, mesh=assets.blob(4), pose=pose)
                with self.assert_source_untouched(source), self.assert_preferences_untouched():
                    done = self.kept()
                self.assertEqual(done.low.name, name + '_retopo')
                self.assert_matches(done.low, done.run)
                self.assert_rigid(done.low, source)
                self.assert_on_source(done.low, source, .02)
                self.assertEqual(self.api.report(self.ctx)['strokes'], [])
                self.assertIn('addon', self.api.report(self.ctx))

    def test_symmetry_on_a_rotated_source(self):
        """ARCH 13, A4 'Verify': QuadriFlow with symmetry on a rotated source mirrors across the source's local X."""
        source = self.head(mesh=assets.blob(4), pose=POSES['rotated'])
        self.props.symmetry_x = True
        low = self.kept().low
        local = apply(source.matrix_world.inverted(), world_co(low))
        self.assertLess(nearest(local * (-1, 1, 1), local).max(), 1e-3 * diagonal(local))
        self.assert_on_source(low, source, .02)

    def test_screen(self):
        """CONTRACT 7.2: the worker leaves null where it has nothing, and the screen copes with it."""
        self.head(mesh=assets.blob(3))
        self.use_fake_engine()
        low = self.kept().low
        self.enter()
        quads = sum(len(f) == 4 for f in face_lists(low))
        self.assertRegex(self.text(), rf'\b{quads}\b')

    def test_failure_and_cancel(self):
        """ARCH 9.2: a mesh that QuadriFlow refuses gives a text and keeps the old result; Esc stops it."""
        source = self.head(mesh=assets.blob(3))
        low = self.kept().low
        before = self.state(low)
        self.assertEqual(self.modal(['TIMER', 'ESC']), {'CANCELLED'})
        self.assertEqual(self.state(low), before)
        a, b = source.data.edges[0].vertices
        source.data.vertices[a].co = source.data.vertices[b].co
        source.data.update()
        self.ctx.view_layer.update()
        self.assertTrue(self.refused().strip())
        self.assertEqual(self.state(low), before)


class QuadriflowWorkerTest(GenerateSpec):
    """CONTRACT 13: the worker by itself, started exactly as section 13.1 says."""

    def work(self, mesh, **changes) -> types.SimpleNamespace:
        """Run the worker on (co, tris). `changes` go into the job file."""
        folder = self.tmp('job \u00fc')
        shutil.rmtree(folder, ignore_errors=True)
        os.makedirs(folder)
        paths = {'input': 'in.rpmesh', 'output': 'out.rpmesh', 'report': 'report.json'}
        paths = {key: os.path.join(folder, name) for key, name in paths.items()}
        if mesh is not None:
            co, tris = mesh
            self.exchange.write_mesh(paths['input'], co, tris, np.arange(0, np.size(tris) + 1, 3))
        job = {'schema': 1, 'kind': 'quadriflow', **paths, 'target_quads': 400, 'seed': 0, 'preserve_sharp': False,
               'preserve_boundary': True, 'symmetry_plane': None, 'had_guides': False, **changes}
        with open(os.path.join(folder, 'job.json'), 'w', encoding='utf-8') as fh:
            json.dump(job, fh)
        done = subprocess.run(self.client.worker_argv('quadriflow_worker.py', os.path.join(folder, 'job.json')),
                              stdin=subprocess.DEVNULL, capture_output=True, timeout=240,
                              env=self.client.child_env(folder))
        events = []
        for line in done.stdout.decode('utf-8', 'replace').splitlines():
            if line.startswith('{'):
                with contextlib.suppress(ValueError):
                    events.append(json.loads(line))
        result = types.SimpleNamespace(code=done.returncode, events=events, folder=folder, report=None, mesh=None,
                                       error=next((e for e in events if e['event'] == 'error'), {}))
        self.assertTrue(events and events[0]['event'] == 'start', 'the first event is start')
        self.assertEqual(events[0]['protocol'], 1)
        self.assertFalse([f for f in os.listdir(folder) if f.endswith('.part')])
        if os.path.isfile(paths['report']):
            with open(paths['report'], encoding='utf-8') as fh:
                result.report = json.load(fh)
        if os.path.isfile(paths['output']):
            result.mesh = self.exchange.read_mesh(paths['output'])
        return result

    def good(self, mesh, **changes) -> types.SimpleNamespace:
        """A run that has to succeed by CONTRACT 6.2."""
        result = self.work(mesh, **changes)
        self.assertEqual(result.code, 0, result.error.get('message', 'no error event'))
        self.assertEqual((result.events[-1]['event'], result.events[-1]['progress'], result.events[-1]['status']),
                         ('done', 1.0, 'ok'))
        self.assertIsNotNone(result.report)
        self.assertIsNotNone(result.mesh)
        return result

    def rejected(self, result, code: str, exit_code: int) -> None:
        """CONTRACT 7.4 and 8: the code, the exit code, a short message, and no result files."""
        self.assertEqual((result.error.get('code'), result.error.get('exit'), result.code),
                         (code, exit_code, exit_code))
        self.assertTrue(result.error['message'])
        self.assertNotIn('done', [e['event'] for e in result.events])
        self.assertIsNone(result.report)
        self.assertIsNone(result.mesh)

    def test_success(self):
        """CONTRACT 6.2, 7.1, 7.2 and 13.2: events, envelope, and an output block that fits the mesh."""
        co, tris = assets.blob(4)
        result = self.good((co, tris))
        steps = [e['progress'] for e in result.events if e['event'] == 'progress']
        self.assertTrue(steps)
        self.assertEqual(steps, sorted(steps))
        report = result.report
        self.assertLessEqual({'schema', 'tool', 'version', 'status', 'warnings', 'seconds', 'input', 'output', 'fit',
                              'coverage', 'symmetry', 'strokes'}, set(report))
        self.assertEqual((report['schema'], report['status'], report['strokes']), (1, 'ok', []))
        self.assertNotIn('guides_ignored', [w['code'] for w in report['warnings']])
        for event in result.events:
            self.assertLessEqual(len(event.get('message', '')), 60, 'CONTRACT 6.2: at most 60 characters')
        out_co, corners, offsets = result.mesh
        sizes = np.diff(offsets)
        self.assertLessEqual(set(sizes.tolist()), {3, 4})
        self.assertEqual((report['output']['vertices'], report['output']['faces'], report['output']['quads'],
                          report['output']['tris']),
                         (len(out_co), len(sizes), int((sizes == 4).sum()), int((sizes == 3).sum())))
        self.assertAlmostEqual(report['output']['quad_ratio'], (sizes == 4).mean(), 3)
        self.assertLess(np.median(distance_to_surface(out_co, co, tris)), .02 * diagonal(co))
        self.assertGreater(signed_volume(out_co, lists_of(corners, offsets)), 0, 'faces point inwards')
        # No document gives a tolerance for QuadriFlow's count. A factor of two only catches a target that is not used.
        self.assertTrue(200 < len(sizes) < 800, f'{len(sizes)} faces instead of 400')

    def test_guides_are_ignored_aloud(self):
        """CONTRACT 13.2: `had_guides` adds the warning `guides_ignored`, as an event and in the report."""
        result = self.good(assets.blob(3), had_guides=True)
        self.assertIn('guides_ignored', [w['code'] for w in result.report['warnings']])
        self.assertIn('guides_ignored', [e['code'] for e in result.events if e['event'] == 'warning'])

    def test_tiny_edges(self):
        """CONTRACT 13.2, ARCH 13 A4 'Verify': edges shorter than 1e-4 units work, and the size comes back."""
        co, tris = assets.blob(4)
        co = co * np.float32(1e-3)
        edges = np.linalg.norm(co[tris] - co[np.roll(tris, 1, 1)], axis=2)
        self.assertLess(edges.min(), 1e-4)
        out_co = self.good((co, tris)).mesh[0]
        self.assertLess(np.abs(np.ptp(out_co, axis=0) / np.ptp(co, axis=0) - 1).max(), .15)
        self.assertLess(np.median(distance_to_surface(out_co, co, tris)), .02 * diagonal(co))

    def test_symmetry(self):
        """CONTRACT 13.2: any plane works, because the worker moves it to local X = 0 and moves the result back."""
        co, tris = assets.blob(4)
        for name in ('rotated', 'mirrored'):
            with self.subTest(name):
                pose = Matrix.LocRotScale(*POSES[name].decompose()[:2], None)
                normal = np.array(pose.to_3x3().col[0])
                plane = [*normal.tolist(), float(normal @ np.array(pose.translation))]
                placed = apply(pose, co).astype(np.float32)
                out_co = self.good((placed, tris), symmetry_plane=plane).mesh[0].astype(np.float64)
                mirrored = out_co - 2 * (out_co @ normal - plane[3])[:, None] * normal
                self.assertLess(nearest(mirrored, out_co).max(), 1e-3 * diagonal(placed))
                self.assertLess(np.median(distance_to_surface(out_co, placed, tris)), .02 * diagonal(placed))

    def test_openings(self):
        """CONTRACT 13.2: `preserve_boundary` keeps the rim of the bowl where it is."""
        co, tris = assets.bowl(60, 40)
        out_co, corners, offsets = self.good((co, tris)).mesh
        edges = {}
        for face in lists_of(corners, offsets):
            for a, b in zip(face, face[1:] + face[:1]):
                edges[min(a, b), max(a, b)] = edges.get((min(a, b), max(a, b)), 0) + 1
        rim = sorted({v for edge, count in edges.items() if count == 1 for v in edge})
        self.assertTrue(rim, 'the opening was closed')
        self.assertLess(np.abs(out_co[rim, 2] - .6).max(), .1)

    def test_not_manifold(self):
        """CONTRACT 7.4 and 13.2: a mesh that QuadriFlow refuses and zero-length edges give `not_manifold`, exit 3."""
        co, tris = assets.blob(3)
        fin = np.vstack([co, co[tris[0, 0]] * 1.5]), np.vstack([tris, [tris[0, 0], tris[0, 1], len(co)]])
        co = co.copy()
        co[tris[0, 0]] = co[tris[0, 1]]
        for name, mesh in (('fin', fin), ('zero-length edge', (co, tris))):
            with self.subTest(name):
                result = self.work(mesh)
                self.rejected(result, 'not_manifold', 3)
                self.assertLessEqual(len(result.error['message']), 60)

    def test_bad_input_files(self):
        """CONTRACT 4, 7.4 and 8: a missing mesh file is `read_failed`, a damaged one `bad_mesh`."""
        self.rejected(self.work(None), 'read_failed', 4)
        damaged = self.tmp('damaged.rpmesh')
        with open(damaged, 'wb') as fh:
            fh.write(b'RPMF' + bytes(20))
        self.rejected(self.work(None, input=damaged), 'bad_mesh', 3)

    def test_bad_job(self):
        """CONTRACT 13.1: an unknown schema or kind exits 2."""
        for change in ({'schema': 2}, {'kind': 'bake'}):
            with self.subTest(**change):
                self.rejected(self.work(assets.blob(2), **change), 'usage', 2)
