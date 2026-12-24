# SPDX-License-Identifier: GPL-3.0-or-later
"""The engine's command line wrapper (ARCHITECTURE 10.5) against docs/ENGINE_CONTRACT.md: errors, cleaning, units,
count fitting, measuring, symmetry and fuzzed input.

    RETOPRO_TEST_ENGINE=$PWD/engine/build/E2/retopro-engine tools/run-tests.sh engine/test_cli

Also runs in plain Python with numpy. The engine is RETOPRO_TEST_ENGINE, or else the installed one.

Everything here must pass with the core snapshot of S1, which follows no stroke, closes openings and does not know the
symmetry cut. A test whose docstring says "needs live core" is skipped while the engine's `capabilities` lack what it
names. Most of the measuring is checked with `--measure-only` on meshes whose answer is known.
"""
from __future__ import annotations

import json
import math
import os
import signal
import struct
import subprocess
import sys
import tempfile
import unittest

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
import assets                                  # noqa: E402

TIMEOUT = 300
FLOW, LOOP, DENSITY, SEAM = range(4)
CLOSED, IN_EDGES, MIRRORED = 1, 2, 4
CAPABILITIES = ['flow', 'loop', 'density', 'keep_openings', 'symmetry', 'fit']
# Contract section 7.2: field -> keys that must be there, no more and no fewer.
FIELDS = {
    'input': 'vertices triangles used_triangles welded_vertices removed_degenerate removed_duplicate reoriented '
             'nonmanifold_edges islands islands_skipped boundary_loops area diagonal',
    'output': 'vertices faces quads tris quad_ratio irregular_vertices boundary_edges boundary_loops '
              'nonmanifold_edges islands area median_edge split_ngons',
    'fit': 'target achieved error within_tolerance solves', 'coverage': 'ratio threshold lost_islands lost_patches',
    'symmetry': 'requested applied asymmetry'}
STROKE = ('index id type mirrored status reason length length_in_edges flow_error_deg loop_coverage size_requested '
          'size_achieved')
REASONS = {'followed': {''}, 'partly': {'too_few_quads', 'conflict', 'off_surface', 'unknown'},
           'not_followed': {'too_few_quads', 'conflict', 'off_surface', 'unknown'},
           'ignored': {'too_few_quads', 'unsupported', 'disabled', 'other_side'}}
WARNINGS = set('''guides_unsupported keep_openings_unsupported symmetry_unsupported seam_ignored count_off_target
    low_coverage new_openings islands_lost islands_skipped nonmanifold_input nonmanifold_output strokes_not_followed
    symmetry_failed asymmetric_source opening_on_symmetry_plane'''.split())


def engine_binary() -> str | None:
    try:
        import harness
    except ImportError:                        # plain Python
        path = os.environ.get('RETOPRO_TEST_ENGINE')
        return os.path.abspath(path) if path and os.path.isfile(path) else None
    return harness.engine_binary()


# -- the two file formats, written here a second time so that broken files can be made -------------------------------

def mesh_file(co, faces, *, magic=b'RPMF', version=1, header_size=64, counts=None, offsets=None, cut=0,
              tail=b'') -> bytes:
    """An .rpmesh file from an (n, k) array or a list of index lists. Keywords replace single fields."""
    co = np.asarray(co, '<f4').reshape(-1, 3)
    if isinstance(faces, np.ndarray) and faces.ndim == 2:
        sizes, corners = np.full(len(faces), faces.shape[1]), faces.reshape(-1)
    else:
        sizes, corners = np.array([len(f) for f in faces], np.int64), np.array([i for f in faces for i in f], np.int64)
    if offsets is None:
        offsets = np.concatenate([[0], np.cumsum(sizes)])
    nv, nf, nc = counts or (len(co), len(sizes), len(corners))
    data = struct.pack('<4sIIIQQQ24x', magic, version, 0, header_size, nv, nf, nc) + bytes(max(0, header_size - 64))
    data += co.tobytes() + np.asarray(offsets, '<u4').tobytes() + np.asarray(corners, '<u4').tobytes() + tail
    return data[:len(data) - cut]


def stroke(kind: int, points, normals=(0., 0., 1.), **fields) -> dict:
    """A record of the guides file. DENSITY gets a radius, because 0 is an error there."""
    points = np.asarray(points, '<f4').reshape(-1, 3)
    out = dict(type=kind, points=points, normals=np.broadcast_to(np.asarray(normals, '<f4'), points.shape), id=1,
               flags=0, strength=1., radius=.3 if kind == DENSITY else 0., size=.5 if kind == DENSITY else 1.)
    out.update(fields)
    return out


def guides_file(strokes, *, magic=b'RPGF', version=1, header_size=32, record_size=48, points=None, cut=0,
                tail=b'') -> bytes:
    """An .rpguides file. `first`, `count` and `reserved` of a stroke and the keywords replace single fields."""
    records, total = b'', 0
    for s in strokes:
        records += struct.pack('<IIIfffII', s['id'], s['type'], s['flags'], s['strength'], s['radius'], s['size'],
                               s.get('first', total), s.get('count', len(s['points'])))
        records += s.get('reserved', bytes(16)) + bytes(max(0, record_size - 48))
        total += len(s['points'])
    head = struct.pack('<4s7I', magic, version, 0, header_size, len(strokes), total if points is None else points,
                       record_size, 0) + bytes(max(0, header_size - 32))
    body = b''.join(np.ascontiguousarray(s['points'], '<f4').tobytes() for s in strokes)
    body += b''.join(np.ascontiguousarray(s['normals'], '<f4').tobytes() for s in strokes)
    data = head + records + body + tail
    return data[:len(data) - cut]


def patched(data: bytes, offset: int, form: str, value) -> bytes:
    """The file with one field overwritten."""
    return data[:offset] + struct.pack(form, value) + data[offset + struct.calcsize(form):]


class Mesh:
    """An .rpmesh file as the engine wrote it, with the numbers that tests ask for."""

    def __init__(self, data: bytes):
        magic, version, flags, header, nv, nf, nc = struct.unpack_from('<4sIIIQQQ', data)
        assert (magic, version, flags, header) == (b'RPMF', 1, 0, 64), 'bad header of the output'
        assert len(data) == 64 + 12 * nv + 4 * (nf + 1) + 4 * nc, 'bad size of the output'
        self.co = np.frombuffer(data, '<f4', 3 * nv, 64).reshape(-1, 3)
        self.offsets = np.frombuffer(data, '<u4', nf + 1, 64 + 12 * nv).astype(np.int64)
        self.corners = np.frombuffer(data, '<u4', nc, 64 + 12 * nv + 4 * (nf + 1)).astype(np.int64)
        self.sizes = np.diff(self.offsets)
        following = np.arange(nc) + 1
        if nf:
            following[self.offsets[1:] - 1] = self.offsets[:-1]
        self.start, self.end = self.corners, self.corners[following % max(nc, 1)]
        low, high = np.minimum(self.start, self.end), np.maximum(self.start, self.end)
        self.edges, self.uses = np.unique(low * (nv + 1) + high, return_counts=True)
        self.directed = np.unique(self.start * (nv + 1) + self.end).size

    def problems(self) -> str:
        """'' for a file that obeys contract section 4 and has no broken face."""
        if len(self.offsets) and (self.offsets[0] != 0 or self.offsets[-1] != len(self.corners)):
            return 'offsets do not span the corners'
        if len(self.sizes) and not np.isin(self.sizes, (3, 4)).all():
            return 'a face has neither 3 nor 4 corners'
        if len(self.corners) and self.corners.max() >= len(self.co):
            return 'an index is out of range'
        if not np.isfinite(self.co).all():
            return 'a coordinate is not finite'
        if (self.start == self.end).any():
            return 'a face repeats a vertex'
        return ''

    @property
    def boundary(self) -> int:
        return int((self.uses == 1).sum())

    @property
    def nonmanifold(self) -> int:
        return int((self.uses > 2).sum())

    @property
    def consistent(self) -> bool:
        """No two faces run along an edge in the same direction."""
        return self.directed == len(self.corners)

    @property
    def unused(self) -> int:
        return len(self.co) - np.unique(self.corners).size

    @property
    def triangles(self) -> np.ndarray:
        first = self.offsets[:-1]
        fans = [np.stack([self.corners[first], self.corners[first + 1], self.corners[first + 2]], 1)]
        four = first[self.sizes == 4]
        fans.append(np.stack([self.corners[four], self.corners[four + 2], self.corners[four + 3]], 1))
        return np.concatenate(fans)

    @property
    def volume(self) -> float:
        p = self.co[self.triangles].astype(np.float64)
        return float(np.einsum('ij,ij->i', p[:, 0], np.cross(p[:, 1], p[:, 2])).sum() / 6)

    @property
    def median_edge(self) -> float:
        nv = len(self.co) + 1
        return float(np.median(np.linalg.norm(self.co[self.edges // nv] - self.co[self.edges % nv], axis=1)))


# -- shapes with known answers ---------------------------------------------------------------------------------------

def split(quads: np.ndarray) -> np.ndarray:
    """Two triangles per quad."""
    return np.concatenate([quads[:, [0, 1, 2]], quads[:, [0, 2, 3]]])


def turned(co, degrees: float) -> np.ndarray:
    """Around the z axis."""
    c, s = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
    return np.asarray(co, np.float64) @ np.array([(c, s, 0), (-s, c, 0), (0, 0, 1)])


def sheet(nx: int, ny: int, x=(-1., 1.), y=(-1., 1.)):
    """A flat grid of quads that faces +z."""
    gx, gy = np.meshgrid(np.linspace(*x, nx + 1), np.linspace(*y, ny + 1), indexing='ij')
    co = np.stack([gx.ravel(), gy.ravel(), np.zeros(gx.size)], 1)
    i, j = (v.ravel() for v in np.meshgrid(np.arange(nx), np.arange(ny), indexing='ij'))
    a = i * (ny + 1) + j
    return co, np.stack([a, a + ny + 1, a + ny + 2, a + 1], 1)


def join(*parts):
    """Several (co, faces) as one mesh, without welding."""
    start = np.cumsum([0] + [len(co) for co, _ in parts])
    return np.vstack([co for co, _ in parts]), np.concatenate([f + s for (_, f), s in zip(parts, start)])


def quad_sphere(n: int):
    """A cube of n x n quads per side, blown up to the unit sphere."""
    index, co, quads = {}, [], []
    for axis in range(3):
        for side in (0, n):
            for i in range(n):
                for j in range(n):
                    corners = []
                    for di, dj in ((0, 0), (1, 0), (1, 1), (0, 1)):
                        p = [0, 0, 0]
                        p[axis], p[(axis + 1) % 3], p[(axis + 2) % 3] = side, i + di, j + dj
                        corners.append(index.setdefault(tuple(p), len(index)))
                        if len(co) < len(index):
                            co.append(p)
                    quads.append(corners if side else corners[::-1])
    co = np.array(co, np.float64) / n * 2 - 1
    return co / np.linalg.norm(co, axis=1, keepdims=True), np.array(quads)


def line(angle: float = 0., length: float = 1.6, centre=(0., 0., 0.), step: float = .025) -> np.ndarray:
    """A straight stroke in the plane z = 0, turned by `angle` degrees from the x axis."""
    t = np.linspace(-length / 2, length / 2, max(2, round(length / step) + 1))[:, None]
    return t * (math.cos(math.radians(angle)), math.sin(math.radians(angle)), 0) + centre


def circle(radius: float, n: int = 240, start: float = 0., end: float = 360.) -> np.ndarray:
    """In the plane z = 0 around the origin. A full turn does not repeat its first point."""
    t = np.radians(np.linspace(start, end, n, endpoint=end - start < 360))
    return np.stack([radius * np.cos(t), radius * np.sin(t), 0 * t], 1)


SHEET = sheet(80, 80)
SHEET = SHEET[0], split(SHEET[1])              # the input of most measurements: 2 x 2 units
GRID = sheet(40, 40)                           # a result with quads of 0.05
GRID_QUADS = 1600                              # makes the nominal quad edge 0.05, too
EDGE = .05


# -- running ---------------------------------------------------------------------------------------------------------

class Run:
    def __init__(self, done: subprocess.CompletedProcess, folder: str):
        self.code, self.stdout, self.stderr, self.folder = done.returncode, done.stdout, done.stderr, folder
        self.events = [json.loads(text) for text in done.stdout.decode('utf-8').splitlines() if text.startswith('{')]
        self._mesh = self._report = None

    def of(self, name: str) -> list[dict]:
        return [e for e in self.events if e['event'] == name]

    @property
    def what(self) -> str:
        code = f'killed by {signal.Signals(-self.code).name}' if self.code < 0 else f'exit {self.code}'
        errors = ', '.join(f"{e['code']} ({e['message']})" for e in self.of('error'))
        return f'{code}; error: {errors or "none"}; stderr ends with {self.stderr[-300:]!r}'

    @property
    def report(self) -> dict:
        if self._report is None:
            with open(os.path.join(self.folder, 'report.json'), encoding='utf-8') as fh:
                self._report = json.load(fh, parse_constant=lambda text: 1 / 0)
        return self._report

    @property
    def mesh(self) -> Mesh:
        if self._mesh is None:
            with open(os.path.join(self.folder, 'out.rpmesh'), 'rb') as fh:
                self._mesh = Mesh(fh.read())
        return self._mesh

    @property
    def warnings(self) -> list[str]:
        return [w['code'] for w in self.report['warnings']]

    def entry(self, index: int = 0) -> dict:
        return self.report['strokes'][index]


class CliTest(unittest.TestCase):
    """A job folder per test, whose name has a space and a letter outside ASCII."""
    maxDiff = None
    _capabilities = None

    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix='rptest \u00e9 ')
        self.addCleanup(folder.cleanup)
        self.folder = os.path.realpath(folder.name)
        self.engine = engine_binary()
        if self.engine is None:
            self.fail('there is no engine: set RETOPRO_TEST_ENGINE or build and install one')

    def path(self, name: str) -> str:
        return os.path.join(self.folder, name)

    def put(self, name: str, data: bytes) -> str:
        with open(self.path(name), 'wb') as fh:
            fh.write(data)
        return self.path(name)

    @property
    def capabilities(self) -> list[str]:
        if CliTest._capabilities is None:
            done = subprocess.run([engine_binary(), '--version'], capture_output=True, timeout=TIMEOUT)
            CliTest._capabilities = json.loads(done.stdout)['capabilities']
        return CliTest._capabilities

    def need(self, *names: str) -> None:
        missing = [n for n in names if n not in self.capabilities]
        if missing:
            self.skipTest('needs live core: ' + ', '.join(missing))

    def launch(self, args, env=None) -> Run:
        """Run with exactly these arguments, and check what holds for every run (contract sections 2, 6.2 and 8)."""
        for name in ('out.rpmesh', 'report.json'):
            if os.path.exists(self.path(name)):
                os.remove(self.path(name))
        try:
            done = subprocess.run([self.engine, *map(str, args)], stdin=subprocess.DEVNULL, capture_output=True,
                                  timeout=TIMEOUT, env={**os.environ, **(env or {})})
        except subprocess.TimeoutExpired:
            self.fail(f'the engine did not finish in {TIMEOUT} s')
        run = Run(done, self.folder)
        self.assertGreaterEqual(run.code, 0, run.what)
        self.assertTrue(run.events, run.what)
        self.assertEqual(run.events[0]['event'], 'start', 'start is not the first event')
        self.assertEqual(set(run.events[0]), {'event', 'protocol', 'tool', 'version', 'pid', 'capabilities'})
        self.assertEqual(len(run.of('start')), 1)
        last = 'done' if run.code in (0, 5) else 'error'
        self.assertEqual([e['event'] for e in run.events if e['event'] in ('done', 'error')], [last], run.what)
        self.assertEqual(run.events[-1]['event'], last)
        values = [e['progress'] for e in run.of('progress')]
        self.assertEqual(values, sorted(values), 'progress went back')
        self.assertTrue(all(0 <= v <= 1 for v in values))
        for event in run.events:
            self.assertLessEqual(len(event.get('message', '')), 60, event)
        left = sorted(n for n in os.listdir(self.folder) if n.endswith('.part') or n in ('out.rpmesh', 'report.json'))
        if run.code in (0, 5):
            self.assertEqual(left, ['out.rpmesh', 'report.json'], run.what)
            status = 'ok' if run.code == 0 else 'incomplete'
            self.assertEqual((run.events[-1]['status'], run.report['status']), (status, status))
            self.assertEqual(run.events[-1]['progress'], 1.0)
            self.assertEqual(run.mesh.problems(), '')
            self.check_report(run)
        else:
            self.assertEqual(left, [], 'a failed job left files behind')
            error = run.events[-1]
            self.assertEqual(set(error), {'event', 'code', 'exit', 'message'})
            self.assertEqual(error['exit'], run.code)
            self.assertTrue(error['message'])
        return run

    def check_report(self, run: Run) -> None:
        """Shape of the report, and the numbers that can be counted in the output file (contract section 7)."""
        report, mesh = run.report, run.mesh
        self.assertEqual(set(report), {'schema', 'tool', 'version', 'status', 'warnings', 'seconds', 'input',
                                       'output', 'fit', 'coverage', 'symmetry', 'strokes'})
        self.assertEqual((report['schema'], report['tool']), (1, 'retopro-engine'))
        self.assertEqual(report['version'], run.events[0]['version'])
        self.assertEqual(report['warnings'], [{'code': e['code'], 'message': e['message']}
                                              for e in run.of('warning')])
        self.assertLessEqual({w['code'] for w in report['warnings']}, WARNINGS)
        for name, keys in FIELDS.items():
            if report[name] is not None:
                self.assertEqual(set(report[name]), set(keys.split()), name)
        output, coverage = report['output'], report['coverage']
        quads = int((mesh.sizes == 4).sum())
        self.assertEqual((output['vertices'], output['faces'], output['quads'], output['tris']),
                         (len(mesh.co), len(mesh.sizes), quads, len(mesh.sizes) - quads))
        self.assertAlmostEqual(output['quad_ratio'], quads / len(mesh.sizes), 6)
        self.assertEqual((output['boundary_edges'], output['nonmanifold_edges']), (mesh.boundary, mesh.nonmanifold))
        self.assertAlmostEqual(output['median_edge'], mesh.median_edge, delta=1e-5 * mesh.median_edge)
        self.assertTrue(0 <= coverage['ratio'] <= 1)
        self.assertEqual(report['status'] == 'incomplete', coverage['ratio'] < coverage['threshold'])
        self.assertLessEqual(len(coverage['lost_islands']), 20)
        self.assertLessEqual(len(coverage['lost_patches']), 20)
        sizes = [p['area_ratio'] for p in coverage['lost_patches']]
        self.assertEqual(sizes, sorted(sizes, reverse=True))
        self.assertTrue(all(s >= .002 for s in sizes))
        for index, entry in enumerate(report['strokes']):
            self.assertEqual(set(entry), set(STROKE.split()))
            self.assertEqual(entry['index'], index)
            self.assertIn(entry['reason'], REASONS[entry['status']], entry)
        if report['fit'] is not None:
            fit = report['fit']
            self.assertEqual(fit['achieved'], output['faces'])
            self.assertAlmostEqual(fit['error'], fit['achieved'] / fit['target'] - 1, 6)
            self.assertEqual('count_off_target' in run.warnings, abs(fit['error']) > .15)
            self.assertEqual(mesh.unused, 0, 'vertices without a face')

    def args(self, mesh, options=(), strokes=None, measure=None) -> list:
        self.put('in.rpmesh', mesh if isinstance(mesh, bytes) else mesh_file(*mesh))
        args = ['--input', self.path('in.rpmesh'), '--output', self.path('out.rpmesh'), '--report',
                self.path('report.json')]
        if strokes is not None:
            data = strokes if isinstance(strokes, bytes) else guides_file(strokes)
            args += ['--guides', self.put('guides.rpguides', data)]
        if measure is not None:
            args += ['--measure-only', self.put('result.rpmesh', mesh_file(*measure))]
        return args + list(options)

    def solve(self, mesh, *options, strokes=None, code=0, env=None) -> Run:
        run = self.launch(self.args(mesh, options, strokes), env)
        self.assertEqual(run.code, code, run.what)
        return run

    def measure(self, source, result, strokes=None, *options, code=0, quads=GRID_QUADS) -> Run:
        """Let the engine measure `result` against `source` and the strokes."""
        run = self.launch(self.args(source, ('--target-quads', quads, *options), strokes, result))
        self.assertEqual(run.code, code, run.what)
        return run

    def rejected(self, args, exit_code: int, code: str) -> Run:
        run = self.launch(args)
        self.assertEqual((run.code, run.events[-1]['code']), (exit_code, code), run.what)
        return run


# == command line and protocol =======================================================================================

class CommandLine(CliTest):
    def test_version(self):
        """C6.1: one JSON line, no events."""
        done = subprocess.run([self.engine, '--version'], capture_output=True, timeout=TIMEOUT)
        self.assertEqual(done.returncode, 0)
        lines = done.stdout.decode('utf-8').splitlines()
        self.assertEqual(len(lines), 1)
        version = json.loads(lines[0])
        self.assertEqual(set(version), {'tool', 'version', 'protocol', 'capabilities'})
        self.assertEqual((version['tool'], version['protocol']), ('retopro-engine', 1))
        self.assertIn('fit', version['capabilities'])
        self.assertEqual(version['capabilities'], [c for c in CAPABILITIES if c in version['capabilities']])

    def test_start_comes_before_a_usage_error(self):
        """C6.1 and C6.2: unknown options, missing values and values out of range are `usage`, after `start`."""
        self.put('in.rpmesh', mesh_file(*assets.sphere(2)))
        good = ['--input', self.path('in.rpmesh'), '--output', self.path('out.rpmesh'), '--report',
                self.path('report.json')]
        bad = [[], ['--help'], good[2:], good[:2] + good[4:], good[:4], [*good, '--frobnicate', '1'],
               [*good, '--target-quads'], [*good, 'in.rpmesh'], ['--input', '', *good[2:]], [*good, '--version'],
               [*good, '--dump-dir', self.path('missing')], [*good, '--symmetry-plane', '1,0,0'],
               [*good, '--symmetry-plane', '1,0,0,0,0'], [*good, '--symmetry-plane', '0,0,0,0'],
               [*good, '--symmetry-plane', '2,0,0,0'], [*good, '--symmetry-plane', 'a,b,c,d'],
               [*good, '--symmetry-plane', '1,0,0,nan']]
        for option, values in {
                '--target-quads': ('49', '1000001', '0', '-5', '5e3', '500.0', 'many', ''),
                '--adaptivity': ('-0.1', '1.01', '0,5', 'nan', 'inf', '0x1', ' .5'), '--anisotropy': ('2', '-1'),
                '--sharp-angle': ('-1', '180.5'), '--guide-strength': ('1.5', '-0.5'),
                '--keep-openings': ('2', '-1', 'yes', '0.5'), '--fit-tolerance': ('0.009', '0.51'),
                '--fit-iterations': ('0', '9', '2.5'), '--min-coverage': ('-0.1', '1.1'),
                '--threads': ('-1', '257', '1.5')}.items():
            bad += [[*good, option, value] for value in values]
        for args in bad:
            with self.subTest(args=args[len(good):] if args[:len(good)] == good else args):
                run = self.rejected(args, 2, 'usage')
                self.assertEqual([e['event'] for e in run.events], ['start', 'error'])

    def test_limits_are_inside_the_range(self):
        """C6.1: the ends of every range are valid values, in any order of the options."""
        low = ['--target-quads', 50, '--adaptivity', 0, '--anisotropy', 0, '--sharp-angle', 0, '--guide-strength', 0,
               '--keep-openings', 0, '--fit-tolerance', 0.01, '--fit-iterations', 1, '--min-coverage', 0,
               '--threads', 1]
        high = ['--threads', 256, '--min-coverage', 1, '--fit-iterations', 8, '--fit-tolerance', 0.5,
                '--keep-openings', 1, '--guide-strength', 1, '--sharp-angle', 180, '--anisotropy', 1,
                '--adaptivity', 1.0, '--target-quads', 1000000]
        self.solve(assets.sphere(3), *low)
        args = self.args(assets.sphere(1), ('--fit-iterations', 1))
        run = self.launch(high[:-2] + args + ['--target-quads', 60, '--symmetry-plane', '0,-1e0,0,+.25'])
        self.assertIn(run.code, (0, 5), run.what)
        self.assertTrue(run.report['symmetry']['requested'])
        # The upper end of the count is only parsed here: solving a million quads takes minutes.
        self.rejected([*high, '--input', self.path('missing.rpmesh'), '--output', self.path('out.rpmesh'),
                       '--report', self.path('report.json')], 4, 'read_failed')

    def test_events_and_bands(self):
        """C6.2 and C6.3: reading below 0.05, solving from 0.25 on, measuring from 0.95 on."""
        run = self.solve(assets.sphere(4), '--target-quads', 500)
        start = run.events[0]
        self.assertEqual((start['protocol'], start['tool']), (1, 'retopro-engine'))
        self.assertEqual(start['capabilities'], self.capabilities)
        self.assertIsInstance(start['pid'], int)
        progress = {e['message']: e['progress'] for e in reversed(run.of('progress'))}   # first value of each
        self.assertEqual(progress['Reading mesh'], 0)
        self.assertLess(progress['Cleaning mesh'], .05)
        self.assertEqual(progress['Building working mesh'], .05)
        self.assertEqual(progress['Remeshing'], .25)
        self.assertEqual(progress['Measuring result'], .95)
        self.assertLess(max(e['progress'] for e in run.of('progress')), 1)
        self.assertEqual(run.events[-1], {'event': 'done', 'progress': 1.0, 'message': 'Done', 'status': 'ok'})
        self.assertFalse(run.stdout.replace(b'\n{', b'\n').startswith(b'\n'), 'empty first line')
        self.assertTrue(all(line.startswith(b'{') for line in run.stdout.splitlines()), 'log text on stdout')

    def test_reader_that_goes_away(self):
        """C9: when nobody reads stdout any more the engine ends with SIGPIPE or exit 4, and writes no file."""
        args = self.args(assets.sphere(5), ('--target-quads', 20000))
        for ignore in (False, True):
            with self.subTest(sigpipe_ignored=ignore):
                # Python ignores SIGPIPE itself; with restore_signals off the engine inherits that and must notice
                # the failed write on its own.
                child = subprocess.Popen([self.engine, *map(str, args)], stdout=subprocess.PIPE,
                                         stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                                         restore_signals=not ignore)
                try:
                    self.assertEqual(json.loads(child.stdout.readline())['event'], 'start')
                    child.stdout.close()
                    code = child.wait(TIMEOUT)
                finally:
                    if child.poll() is None:
                        child.kill()
                        child.wait()
                self.assertIn(code, (4,) if ignore else (4, -signal.SIGPIPE))
                self.assertEqual([n for n in os.listdir(self.folder) if n in ('out.rpmesh', 'report.json')], [])

    def test_files(self):
        """C2: old results are replaced, the input is not touched, and nothing else appears in the folder."""
        self.put('out.rpmesh', b'old')
        self.put('report.json', b'old')
        source = mesh_file(*assets.sphere(3))
        run = self.launch(self.args(source, ('--target-quads', 200)))
        self.assertEqual(run.code, 0, run.what)
        self.assertEqual(sorted(os.listdir(self.folder)), ['in.rpmesh', 'out.rpmesh', 'report.json'])
        with open(self.path('in.rpmesh'), 'rb') as fh:
            self.assertEqual(fh.read(), source)
        self.assertGreater(run.report['seconds'], 0)

    def test_dump_dir(self):
        """C6.1: --dump-dir gets the working mesh and the core's result of the chosen solve, in world units."""
        os.mkdir(self.path('dump'))
        co, tris = assets.sphere(3)
        run = self.solve((co * 3 + (5, 0, 0), tris), '--target-quads', 200, '--dump-dir', self.path('dump'))
        self.assertEqual(sorted(os.listdir(self.path('dump'))), ['raw.obj', 'working.obj'])
        for name, faces in (('raw.obj', None), ('working.obj', run.report['fit']['solves'][-1]['working_triangles'])):
            with open(os.path.join(self.path('dump'), name), encoding='ascii') as fh:
                lines = fh.read().splitlines()
            points = np.array([text.split()[1:] for text in lines if text.startswith('v ')], float)
            self.assertLess(np.abs(np.linalg.norm(points - (5, 0, 0), axis=1) - 3).max(), .2, name)
            if faces is not None and len(run.report['fit']['solves']) == 1:
                self.assertEqual(sum(text.startswith('f ') for text in lines), faces)

    def test_same_bytes_every_time(self):
        """C12: the same job gives the same file and the same report, whatever --threads says."""
        ring = circle(.9, 120)[:, [0, 2, 1]]
        strokes = [stroke(LOOP, ring, ring, flags=CLOSED | IN_EDGES, radius=5), stroke(FLOW, ring[:40], ring[:40]),
                   stroke(DENSITY, ring[60:90], ring[60:90], radius=.3)]
        for name, mesh, job in (('plain', assets.blob(4), ('--target-quads', 600)),
                                ('mirrored, with strokes', assets.blob(5), ('--target-quads', 5000,
                                                                            '--symmetry-plane', '1,0,0,0')),
                                ('fallback', assets.dirty(), ('--target-quads', 300, '--symmetry-plane',
                                                              '0,0.6,0.8,0.1'))):
            guides = strokes if 'strokes' in name else None
            first = self.solve(mesh, *job, '--threads', 1, strokes=guides)
            with open(self.path('out.rpmesh'), 'rb') as fh:
                data = fh.read()
            report = {k: v for k, v in first.report.items() if k != 'seconds'}
            for options in (('--threads', 1), ('--threads', 0), ('--threads', 3)):
                with self.subTest(name, options=options):
                    run = self.solve(mesh, *job, *options, strokes=guides)
                    with open(self.path('out.rpmesh'), 'rb') as fh:
                        self.assertEqual(fh.read(), data)
                    self.assertEqual({k: v for k, v in run.report.items() if k != 'seconds'}, report)


# == rejected input ==================================================================================================

TRIANGLE = np.array([(0, 0, 0), (1, 0, 0), (0, 1, 0)], np.float32), np.array([(0, 1, 2)])
SQUARE = np.array([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)], np.float32), np.array([(0, 1, 2), (0, 2, 3)])
BIG = 1 << 31


def with_point(co, index: int, value) -> np.ndarray:
    co = np.array(co, np.float32)
    co[index] = value
    return co


class MeshErrors(CliTest):
    def reject(self, data: bytes, code: str) -> None:
        self.rejected(self.args(data, ('--target-quads', 50)), 3, code)

    def test_malformed_files(self):
        """C4: every reason for `bad_mesh`."""
        co, tris = SQUARE
        whole = mesh_file(co, tris)
        cases = {
            'empty file': b'', 'half a header': whole[:40], 'header only, counts say more': whole[:64],
            'wrong magic': mesh_file(co, tris, magic=b'RPMG'), 'guides magic': mesh_file(co, tris, magic=b'RPGF'),
            'version 0': mesh_file(co, tris, version=0), 'version 2': mesh_file(co, tris, version=2),
            'header_size 63': mesh_file(co, tris, header_size=63), 'header_size 0': mesh_file(co, tris, header_size=0),
            'header_size past the end': patched(whole, 12, '<I', 4096),
            'nv of 2^31': mesh_file(co, tris, counts=(BIG, 2, 6)), 'nf of 2^31': mesh_file(co, tris, counts=(4, BIG, 6)),
            'nc of 2^31': mesh_file(co, tris, counts=(4, 2, BIG)),
            'nv of 2^63': mesh_file(co, tris, counts=(1 << 63, 2, 6)),
            'one byte short': mesh_file(co, tris, cut=1), 'corners missing': mesh_file(co, tris, cut=24),
            'more vertices than there are': mesh_file(co, tris, counts=(5, 2, 6)),
            'more faces than there are': mesh_file(co, tris, counts=(4, 3, 6)),
            'more corners than there are': mesh_file(co, tris, counts=(4, 2, 7)),
            'offsets start at 1': mesh_file(co, tris, offsets=(1, 3, 6)),
            'offsets decrease': mesh_file(co, np.array([(0, 1, 2), (0, 2, 3), (0, 1, 3)]), offsets=(0, 6, 3, 9)),
            'offsets end before nc': mesh_file(co, tris, offsets=(0, 3, 5)),
            'offsets end after nc': mesh_file(co, tris, offsets=(0, 3, 7))}
        for name, data in cases.items():
            with self.subTest(name):
                self.reject(data, 'bad_mesh')

    def test_content(self):
        """C4 and C7.4: a well-formed file with unusable content has a code of its own."""
        co, tris = SQUARE
        flat = np.array([(0, 0, 0), (1, 0, 0), (2, 0, 0), (3, 0, 0)], np.float32)
        cases = {
            'a quad': (mesh_file(co, [(0, 1, 2, 3)]), 'not_triangles'),
            'two corners': (mesh_file(co, [(0, 1, 2), (0, 2)]), 'not_triangles'),
            'a face without corners': (mesh_file(co, [(0, 1, 2), ()]), 'not_triangles'),
            'index nv': (mesh_file(co, np.array([(0, 1, 2), (0, 2, 4)])), 'bad_index'),
            'index 2^32 - 1': (mesh_file(co, np.array([(0, 1, 2), (0, 2, 0xFFFFFFFF)])), 'bad_index'),
            'NaN': (mesh_file(with_point(co, 1, (0, math.nan, 0)), tris), 'non_finite'),
            'infinity': (mesh_file(with_point(co, 3, (-math.inf, 0, 0)), tris), 'non_finite'),
            'NaN in a vertex without a face': (mesh_file(np.vstack([co, [(math.nan,) * 3]]), tris), 'non_finite'),
            'no faces': (mesh_file(co, np.zeros((0, 3), int)), 'no_faces'),
            'no vertices and no faces': (mesh_file(np.zeros((0, 3)), np.zeros((0, 3), int)), 'no_faces'),
            'only repeated corners': (mesh_file(co, np.array([(0, 0, 1), (2, 2, 2)])), 'zero_area'),
            'all in one point': (mesh_file(np.ones((4, 3)), tris), 'zero_area'),
            'all on one line': (mesh_file(flat, tris), 'zero_area')}
        for name, (data, code) in cases.items():
            with self.subTest(name):
                self.reject(data, code)

    def test_longer_header_and_tail(self):
        """C4: readers skip to header_size and ignore what follows the last array."""
        co, tris = assets.sphere(3)
        plain = self.solve(mesh_file(co, tris), '--target-quads', 100)
        with open(self.path('out.rpmesh'), 'rb') as fh:
            data = fh.read()
        self.solve(mesh_file(co, tris, header_size=96, tail=b'more'), '--target-quads', 100)
        with open(self.path('out.rpmesh'), 'rb') as fh:
            self.assertEqual(fh.read(), data)
        self.assertEqual(plain.report['input']['triangles'], len(tris))

    def test_too_many_islands(self):
        """C7.4: more than 5000 loose parts after welding."""
        def parts(n):
            base = np.arange(n)[:, None, None] * (3, 0, 0) + TRIANGLE[0][None]
            return base.reshape(-1, 3), np.arange(3 * n).reshape(-1, 3)
        run = self.rejected(self.args(parts(5001), ('--target-quads', 50)), 3, 'too_many_islands')
        self.assertIn('5001', run.events[-1]['message'])
        # 5000 is allowed. All of them are debris at this count, which is a different answer.
        self.rejected(self.args(parts(5000), ('--target-quads', 50)), 3, 'no_faces')

    def test_files_that_cannot_be_read_or_written(self):
        """C7.4: `read_failed` and `write_failed` are about the file system, never about content."""
        good = self.args(assets.sphere(2), ('--target-quads', 50))
        os.mkdir(self.path('folder'))

        def replaced(option, value):
            return [value if i and good[i - 1] == option else a for i, a in enumerate(good)]
        guides = self.put('guides.rpguides', guides_file([stroke(FLOW, line())]))
        for name, args, code in (
                ('no input', replaced('--input', self.path('missing.rpmesh')), 'read_failed'),
                ('input is a folder', replaced('--input', self.path('folder')), 'read_failed'),
                ('no guides', [*good, '--guides', self.path('missing.rpguides')], 'read_failed'),
                ('guides are a folder', [*good, '--guides', self.path('folder')], 'read_failed'),
                ('nothing to measure', [*good, '--measure-only', self.path('missing.rpmesh')], 'read_failed'),
                ('no folder for the output', replaced('--output', self.path('missing/out.rpmesh')), 'write_failed'),
                ('no folder for the report', replaced('--report', self.path('missing/report.json')), 'write_failed'),
                ('output is a folder', replaced('--output', self.path('folder')), 'write_failed'),
                ('report is a folder', [*replaced('--report', self.path('folder')), '--guides', guides],
                 'write_failed')):
            with self.subTest(name):
                self.rejected(args, 4, code)
                self.assertEqual(os.listdir(self.path('folder')), [])

    def test_empty_result(self):
        """C7.4: a result without a face is `empty_result`, exit 1."""
        nothing = TRIANGLE[0], np.zeros((0, 3), int)
        self.rejected(self.args(SHEET, ('--target-quads', 50), measure=nothing), 1, 'empty_result')


class GuidesErrors(CliTest):
    POINTS = line(0, 1.6)

    def answer(self, data: bytes) -> Run:
        return self.launch(self.args(SHEET, ('--target-quads', GRID_QUADS), data, GRID))

    def test_malformed_files(self):
        """C5: every reason for `bad_guides`, which rejects the whole job."""
        p, nan, inf = self.POINTS, math.nan, math.inf
        one = [stroke(FLOW, p)]
        cases = {
            'empty file': b'', 'half a header': guides_file(one)[:20], 'records missing': guides_file(one)[:60],
            'wrong magic': guides_file(one, magic=b'RPMF'), 'version 0': guides_file(one, version=0),
            'version 2': guides_file(one, version=2), 'header_size 31': guides_file(one, header_size=31),
            'header_size past the end': patched(guides_file(one), 12, '<I', 1 << 20),
            'record_size 47': guides_file(one, record_size=47), 'record_size 0': guides_file(one, record_size=0),
            'one byte short': guides_file(one, cut=1), 'normals missing': guides_file(one, cut=12 * len(p)),
            'more points than there are': guides_file(one, points=len(p) + 1),
            'more strokes than there are': patched(guides_file(one), 16, '<I', 2),
            'points past np': guides_file([stroke(FLOW, p, first=1)]),
            'count past np': guides_file([stroke(FLOW, p, count=len(p) + 1)]),
            'first_point of 2^32 - 1': guides_file([stroke(FLOW, p, first=0xFFFFFFFF, count=2)]),
            'one point': guides_file([stroke(FLOW, p[:1])]), 'no points': guides_file([stroke(FLOW, p[:0])]),
            'closed with three points': guides_file([stroke(LOOP, circle(.5, 3), flags=CLOSED)]),
            'NaN point': guides_file([stroke(FLOW, with_point(p, 5, (nan, 0, 0)))]),
            'infinite point': guides_file([stroke(FLOW, with_point(p, 0, (0, 0, inf)))]),
            'NaN normal': guides_file([stroke(FLOW, p, with_point(p * 0, 3, (0, nan, 0)))]),
            'infinite normal': guides_file([stroke(FLOW, p, (0, -inf, 0))]),
            'NaN strength': guides_file([stroke(FLOW, p, strength=nan)]),
            'infinite strength': guides_file([stroke(FLOW, p, strength=inf)]),
            'NaN radius': guides_file([stroke(FLOW, p, radius=nan)]),
            'infinite radius': guides_file([stroke(FLOW, p, radius=inf)]),
            'negative radius': guides_file([stroke(FLOW, p, radius=-.1)]),
            'NaN size': guides_file([stroke(DENSITY, p, size=nan)]),
            'infinite size': guides_file([stroke(FLOW, p, size=-inf)]),
            'type 4': guides_file([stroke(4, p)]), 'type 2^32 - 1': guides_file([stroke(0xFFFFFFFF, p)]),
            'density with radius 0': guides_file([stroke(DENSITY, p, radius=0.)]),
            'the second record is bad': guides_file([stroke(FLOW, p), stroke(LOOP, p[:1])])}
        for name, data in cases.items():
            with self.subTest(name):
                run = self.answer(data)
                self.assertEqual((run.code, run.events[-1]['code']), (3, 'bad_guides'), run.what)

    def test_what_is_not_an_error(self):
        """C5: values are clamped; unknown flags, reserved fields, longer records and a tail are ignored."""
        p = self.POINTS
        plain = self.answer(guides_file([stroke(FLOW, p, id=7), stroke(DENSITY, p, id=9, size=.5)]))
        self.assertEqual(plain.code, 0, plain.what)
        odd = [stroke(FLOW, p, id=7, flags=0xFFF8, strength=7., reserved=b'\xff' * 16),
               stroke(DENSITY, p, id=9, size=.5, strength=1.)]
        run = self.answer(guides_file(odd, header_size=40, record_size=64, tail=b'tail'))
        self.assertEqual(run.code, 0, run.what)
        self.assertEqual(run.report['strokes'], plain.report['strokes'])
        clamped = self.answer(guides_file([stroke(DENSITY, p, size=9.), stroke(DENSITY, p, size=.01),
                                           stroke(FLOW, p, strength=-3.), stroke(DENSITY, p, size=-1.)]))
        self.assertEqual(clamped.code, 0, clamped.what)
        self.assertEqual([s['size_requested'] for s in clamped.report['strokes']], [2, .25, None, .25])
        self.assertEqual((clamped.entry(2)['status'], clamped.entry(2)['reason']), ('ignored', 'disabled'))

    def test_no_strokes(self):
        """C5: a file without records is the same as no file."""
        run = self.answer(guides_file([]))
        self.assertEqual((run.code, run.report['strokes']), (0, []))

    def test_seam(self):
        """C5: type 3 is skipped with `seam_ignored`; the other records keep their index."""
        run = self.answer(guides_file([stroke(SEAM, self.POINTS, id=4), stroke(FLOW, self.POINTS, id=5,
                                                                             flags=MIRRORED)]))
        self.assertEqual(run.code, 0, run.what)
        self.assertEqual(run.warnings.count('seam_ignored'), 1)
        seam, flow = run.report['strokes']
        self.assertEqual((seam['id'], seam['type'], seam['status'], seam['reason']),
                         (4, 'seam', 'ignored', 'unsupported'))
        self.assertEqual((seam['flow_error_deg'], seam['loop_coverage'], seam['size_achieved']), (None, None, None))
        self.assertEqual((flow['id'], flow['type'], flow['mirrored'], flow['status']), (5, 'flow', True, 'followed'))

    def test_guides_are_checked_before_remeshing(self):
        """C5: a bad guides file stops a real job, too."""
        run = self.launch(self.args(assets.sphere(2), ('--target-quads', 50), guides_file([stroke(9, self.POINTS)])))
        self.assertEqual((run.code, run.events[-1]['code']), (3, 'bad_guides'), run.what)
        self.assertEqual(run.of('progress')[-1]['progress'], 0, 'work was done before the guides were read')


# == cleaning, units, count ==========================================================================================

def flipped(tris: np.ndarray, share: float, seed: int = 1) -> tuple[np.ndarray, int]:
    tris = tris.copy()
    chosen = np.random.default_rng(seed).random(len(tris)) < share
    tris[chosen] = tris[chosen][:, ::-1]
    return tris, int(chosen.sum())


class Cleaning(CliTest):
    def closed_sphere(self, run: Run, target: int) -> None:
        output = run.report['output']
        self.assertEqual((output['boundary_edges'], output['nonmanifold_edges'], output['islands']), (0, 0, 1))
        self.assertTrue(run.mesh.consistent)
        self.assertGreater(run.mesh.volume, 3.9, 'the result is turned inside out or squashed')
        self.assertEqual(run.report['coverage']['ratio'], 1)
        self.assertLessEqual(abs(output['faces'] / target - 1), .15)

    def test_clean_input_is_left_alone(self):
        co, tris = assets.sphere(4)
        run = self.solve((co, tris), '--target-quads', 800)
        self.assertEqual(run.report['input'], {
            'vertices': len(co), 'triangles': len(tris), 'used_triangles': len(tris), 'welded_vertices': 0,
            'removed_degenerate': 0, 'removed_duplicate': 0, 'reoriented': 0, 'nonmanifold_edges': 0, 'islands': 1,
            'islands_skipped': 0, 'boundary_loops': 0, 'area': run.report['input']['area'],
            'diagonal': run.report['input']['diagonal']})
        self.assertAlmostEqual(run.report['input']['area'], assets._area(co, tris), 4)
        self.assertAlmostEqual(run.report['input']['diagonal'], 2 * math.sqrt(3), 5)
        self.assertEqual(run.warnings, [])
        self.closed_sphere(run, 800)

    def test_flipped_faces(self):
        """30% of the faces are turned over: the winding is repaired and the result is the same closed sphere."""
        co, tris = assets.sphere(4)
        turned_over, count = flipped(tris, .3)
        run = self.solve((co, turned_over), '--target-quads', 800)
        self.assertEqual(run.report['input']['reoriented'], count)
        self.closed_sphere(run, 800)
        self.assertEqual(run.warnings, [])

    def test_inside_out(self):
        """Signed volume decides: a sphere whose faces all look inward is turned."""
        co, tris = assets.sphere(4)
        run = self.solve((co, tris[:, ::-1]), '--target-quads', 800)
        self.assertEqual(run.report['input']['reoriented'], len(tris))
        self.closed_sphere(run, 800)

    def test_fin(self):
        """One triangle stands on an edge of the sphere: the edge has three faces, the fin is detached."""
        co, tris = assets.sphere(4)
        a, b = tris[0, 0], tris[0, 1]
        tip = (co[a] + co[b]) * .5 * 1.08
        run = self.solve((np.vstack([co, tip]), np.vstack([tris, [(a, b, len(co))]])), '--target-quads', 800)
        got = run.report['input']
        self.assertEqual((got['nonmanifold_edges'], got['islands'], got['islands_skipped'], got['reoriented']),
                         (1, 2, 1, 0))
        self.assertEqual(sorted(run.warnings), ['islands_skipped', 'nonmanifold_input'])
        self.closed_sphere(run, 800)

    def test_fins_and_flips_together(self):
        co, tris = assets.sphere(4)
        rng = np.random.default_rng(5)
        fins = [(tris[i, 0], tris[i, 1], len(co) + k) for k, i in enumerate(rng.choice(len(tris), 12, False))]
        tips = np.array([(co[a] + co[b]) * .5 * 1.05 for a, b, _ in fins])
        mixed, _ = flipped(np.vstack([tris, fins]), .3, 2)
        run = self.solve((np.vstack([co, tips]), mixed), '--target-quads', 800)
        self.assertEqual(run.report['input']['nonmanifold_edges'], 12)
        self.closed_sphere(run, 800)

    def test_welding(self):
        """Triangles that share no vertex are joined at 1e-6 of the diagonal."""
        co, tris = assets.sphere(4)
        rng = np.random.default_rng(3)
        soup = co[tris].reshape(-1, 3) + rng.uniform(-1, 1, (tris.size, 3)) * 1e-7
        run = self.solve((soup, np.arange(tris.size).reshape(-1, 3)), '--target-quads', 800)
        got = run.report['input']
        self.assertEqual((got['vertices'], got['welded_vertices'], got['islands'], got['boundary_loops']),
                         (tris.size, tris.size - len(co), 1, 0))
        self.closed_sphere(run, 800)
        # A gap of 1e-5 is not welded: every triangle stays alone.
        apart = co[tris].reshape(-1, 3) * (1 + np.repeat(np.arange(len(tris)), 3)[:, None] * 1e-5)
        run = self.launch(self.args((apart, np.arange(tris.size).reshape(-1, 3)), ('--target-quads', 800)))
        self.assertEqual((run.code, run.events[-1]['code']), (3, 'too_many_islands'), run.what)

    def test_degenerate_and_duplicate_triangles(self):
        co, tris = assets.sphere(4)
        extra = np.vstack([tris, tris[:7], tris[7:10, [1, 2, 0]], tris[10:12, ::-1],      # 12 copies
                           [(5, 5, 9), (3, 3, 3)],                                        # repeated corners
                           [(tris[0, 0], tris[0, 1], len(co))]])                          # a point on an edge
        middle = (co[tris[0, 0]] + co[tris[0, 1]]) / 2
        run = self.solve((np.vstack([co, middle]), extra), '--target-quads', 800)
        got = run.report['input']
        self.assertEqual((got['triangles'], got['removed_degenerate'], got['removed_duplicate']),
                         (len(extra), 3, 12))
        self.assertEqual((got['used_triangles'], got['nonmanifold_edges'], got['islands']), (len(tris), 0, 1))
        self.closed_sphere(run, 800)

    def test_debris(self):
        """A part smaller than 4 quads is left out, is said to be, and still counts as input."""
        co, tris = assets.sphere(4)
        small, small_tris = assets.sphere(1)
        speck = small * .02 + (1.5, 0, 0)
        run = self.solve(join((co, tris), (speck, small_tris)), '--target-quads', 800)
        got = run.report['input']
        self.assertEqual((got['islands'], got['islands_skipped'], got['used_triangles']),
                         (2, 1, len(tris) + len(small_tris)))
        self.assertAlmostEqual(got['diagonal'], float(np.linalg.norm((2.52, 2, 2))), 3)
        self.assertEqual(run.warnings, ['islands_skipped'])
        self.assertEqual(run.report['output']['islands'], 1)
        lost = run.report['coverage']['lost_islands']
        self.assertEqual(len(lost), 1)
        np.testing.assert_allclose(lost[0]['center'], (1.5, 0, 0), atol=.01)
        self.assertLess(lost[0]['area_ratio'], .001)
        self.assertEqual(lost[0]['coverage'], 0)

    def test_two_parts(self):
        """Both islands are remeshed; vertices without a face do not count for the size."""
        co, tris = assets.two_spheres()
        far = np.vstack([co, [(50, 50, 50)]])
        run = self.solve((far, tris), '--target-quads', 1500)
        self.assertEqual((run.report['input']['islands'], run.report['input']['islands_skipped']), (2, 0))
        self.assertAlmostEqual(run.report['input']['diagonal'], float(np.linalg.norm(co.max(0) - co.min(0))), 4)
        self.assertEqual(run.report['output']['islands'], 2)
        self.assertEqual(run.report['coverage']['lost_islands'], [])
        self.assertGreater(run.report['coverage']['ratio'], .99)


class Units(CliTest):
    def test_scale_and_place(self):
        """C3: the same shape at 1e-4, at 1e4 and far from the origin gives the same number of faces within 5%."""
        co, tris = assets.blob(4)
        base = self.solve((co, tris), '--target-quads', 1000).report
        for name, scale, offset in (('small', 1e-4, 0), ('large', 1e4, 0), ('far away', 1, 300),
                                    ('small and far', 1e-3, 1)):
            with self.subTest(name):
                moved = co.astype(np.float64) * scale + offset
                run = self.solve((moved, tris), '--target-quads', 1000)
                got = run.report
                self.assertLessEqual(abs(got['output']['faces'] / base['output']['faces'] - 1), .05)
                self.assertAlmostEqual(got['input']['area'] / base['input']['area'] / scale ** 2, 1, 2)
                self.assertAlmostEqual(got['input']['diagonal'] / base['input']['diagonal'] / scale, 1, 3)
                self.assertAlmostEqual(got['output']['median_edge'] / base['output']['median_edge'] / scale, 1, 1)
                self.assertGreater(got['coverage']['ratio'], .99)
                self.assertEqual(got['input']['welded_vertices'], 0)
                self.assertEqual((got['output']['boundary_edges'], got['output']['islands']), (0, 1))
                low, high = moved.min(0), moved.max(0)
                margin = .03 * (high - low).max()
                self.assertTrue((np.abs(run.mesh.co.min(0) - low) < margin).all(), 'the result is somewhere else')
                self.assertTrue((np.abs(run.mesh.co.max(0) - high) < margin).all(), 'the result is somewhere else')

    def test_measurements_do_not_depend_on_the_scale(self):
        """C3 and C7.3: radii in edges, lengths in edges and angles are the same at every size."""
        answers = []
        for scale in (1, 1e-4, 1e4):
            strokes = [stroke(FLOW, line(10) * scale, flags=IN_EDGES, radius=5),
                       stroke(LOOP, line(0, centre=(0, .5, 0)) * scale),
                       stroke(DENSITY, line(0, centre=(0, -.5, 0)) * scale, radius=.3 * scale)]
            run = self.measure((SHEET[0] * scale, SHEET[1]), (GRID[0] * scale, GRID[1]), strokes)
            answers.append([(s['status'], round(s['length_in_edges'], 2), s['flow_error_deg'] and
                             round(s['flow_error_deg'], 2), s['loop_coverage']) for s in run.report['strokes']])
            self.assertEqual(run.report['coverage']['ratio'], 1)
        self.assertEqual(answers[1], answers[0])
        self.assertEqual(answers[2], answers[0])


class Count(CliTest):
    def test_closed_shapes(self):
        """The number of faces is within 15% of the target on closed meshes, here after fitting."""
        for name, mesh, target in (('sphere', assets.sphere(5), 5000), ('cube', assets.cube(), 5000),
                                   ('blob', assets.blob(5), 5000), ('capsule', assets.capsule(), 5000),
                                   ('blob, few', assets.blob(5), 500), ('sphere, many', assets.sphere(5), 20000)):
            with self.subTest(name):
                run = self.solve(mesh, '--target-quads', target)
                fit = run.report['fit']
                self.assertLessEqual(abs(fit['error']), .15, fit)
                self.assertEqual(fit['target'], target)
                self.assertNotIn('count_off_target', run.warnings)
                self.assertEqual(fit['within_tolerance'], abs(fit['error']) <= .08)
                self.assertTrue(1 <= len(fit['solves']) <= 4)
                self.assertEqual(run.report['output']['boundary_edges'], 0)
                self.assertGreater(run.report['coverage']['ratio'], .99)

    def test_one_solve(self):
        """--fit-iterations 1: one solve at scaling 0.88 from a working mesh of about twice the count."""
        run = self.solve(assets.cube(), '--target-quads', 5000, '--fit-iterations', 1)
        fit = run.report['fit']
        self.assertEqual(len(fit['solves']), 1)
        self.assertEqual(fit['solves'][0]['scaling'], .88)
        self.assertEqual(fit['solves'][0]['faces'], fit['achieved'])
        self.assertLess(abs(fit['solves'][0]['working_triangles'] / 10000 - 1), .2)
        # The core alone misses the count on a cube by far more than 15%, and that is said.
        self.assertGreater(abs(fit['error']), .15)
        self.assertIn('count_off_target', run.warnings)
        self.assertFalse(fit['within_tolerance'])

    def test_fitting_steps(self):
        """ARCHITECTURE 10.5: the scaling follows sqrt(n / N); outside 0.6 to 1.6 the working mesh is rebuilt."""
        run = self.solve(assets.cube(), '--target-quads', 5000, '--fit-tolerance', .02, '--fit-iterations', 6)
        solves = run.report['fit']['solves']
        self.assertGreater(len(solves), 1)
        scaling, triangles, rebuilds = .88, solves[0]['working_triangles'], 0
        for before, after in zip(solves, solves[1:]):
            self.assertGreater(abs(before['faces'] / 5000 - 1), .02, 'a solve after a hit')
            scaling *= min(2., max(.5, math.sqrt(before['faces'] / 5000)))
            if (scaling < .6 or scaling > 1.6) and rebuilds < 2:
                scaling, rebuilds = .88, rebuilds + 1
                self.assertNotEqual(after['working_triangles'], triangles)
                triangles = after['working_triangles']
            else:
                self.assertEqual(after['working_triangles'], triangles)
            self.assertAlmostEqual(after['scaling'], scaling, 6)
        best = min(solves, key=lambda s: abs(math.log(s['faces'] / 5000)))
        self.assertEqual(run.report['fit']['achieved'], best['faces'])

    def test_tolerance_stops_the_fit(self):
        """A wide tolerance accepts the first solve that is inside it."""
        run = self.solve(assets.sphere(4), '--target-quads', 1000, '--fit-tolerance', .5)
        self.assertEqual(len(run.report['fit']['solves']), 1)
        self.assertTrue(run.report['fit']['within_tolerance'])

    def test_large_targets_get_two_solves(self):
        """ARCHITECTURE 10.5: above 50000 quads at most two solves."""
        run = self.solve(assets.cube(12), '--target-quads', 50001, '--fit-tolerance', .01, '--fit-iterations', 8)
        self.assertLessEqual(len(run.report['fit']['solves']), 2)


# == measuring a given mesh ==========================================================================================

class Measure(CliTest):
    def test_output_is_the_given_mesh(self):
        """C6.1: --measure-only copies the mesh; `fit` and `symmetry` are null."""
        co = np.vstack([GRID[0], [(9, 9, 9)]])                     # a vertex without a face stays
        run = self.measure(SHEET, (co, GRID[1]))
        self.assertEqual((run.report['fit'], run.report['symmetry']), (None, None))
        np.testing.assert_array_equal(run.mesh.co, co.astype(np.float32))
        np.testing.assert_array_equal(run.mesh.corners.reshape(-1, 4), GRID[1])
        self.assertEqual(run.report['output'], {
            'vertices': 41 * 41 + 1, 'faces': 1600, 'quads': 1600, 'tris': 0, 'quad_ratio': 1,
            'irregular_vertices': 0, 'boundary_edges': 160, 'boundary_loops': 1, 'nonmanifold_edges': 0, 'islands': 1,
            'area': run.report['output']['area'], 'median_edge': run.report['output']['median_edge'],
            'split_ngons': 0})
        self.assertAlmostEqual(run.report['output']['area'], 4, 5)
        self.assertAlmostEqual(run.report['output']['median_edge'], EDGE, 6)
        self.assertEqual(run.report['coverage'], {'ratio': 1, 'threshold': .9, 'lost_islands': [],
                                                  'lost_patches': []})
        self.assertEqual(run.warnings, [])
        self.assertEqual([e['progress'] for e in run.of('progress') if e['message'] == 'Measuring result'], [.95])

    def test_topology_numbers(self):
        """C7.2: poles, loops, islands and edges with three faces are counted."""
        co, quads = quad_sphere(8)
        source = quad_sphere(24)
        source = source[0], split(source[1])
        run = self.measure(source, (co, quads), quads=384)
        out = run.report['output']
        self.assertEqual((out['irregular_vertices'], out['boundary_edges'], out['islands'], out['tris']),
                         (8, 0, 1, 0))
        # Two faces removed that share no vertex, a loose triangle, and a fin on an edge.
        a, b = quads[100, 0], quads[100, 1]
        faces = [list(q) for q in np.delete(quads, (0, 200), 0)] + [[len(co), len(co) + 1, len(co) + 2],
                                                                    [a, b, len(co) + 3]]
        more = np.vstack([co, co[:3] * 1.5, [(co[a] + co[b]) * .6]])
        out = self.measure(source, (more, faces), quads=384).report['output']
        self.assertEqual((out['boundary_edges'], out['boundary_loops'], out['islands'], out['nonmanifold_edges'],
                          out['tris'], out['quads']), (8 + 3 + 2, 4, 2, 1, 2, 382))

    def test_polygons_are_split(self):
        """C4: faces of more than four corners become quads and at most one triangle."""
        co = np.array([(math.cos(t), math.sin(t), 0) for t in np.linspace(0, 2 * math.pi, 7, endpoint=False)])
        source = co, np.array([(0, i, i + 1) for i in range(1, 6)])
        for corners, faces in ((5, (4, 3)), (6, (4, 4)), (7, (4, 4, 3))):
            with self.subTest(corners=corners):
                run = self.measure((co[:corners], source[1][:corners - 2]), (co[:corners], [list(range(corners))]),
                                   None, '--min-coverage', 0, quads=50)
                self.assertEqual(tuple(sorted(run.mesh.sizes, reverse=True)), faces)
                self.assertEqual(run.report['output']['split_ngons'], 1)
                self.assertEqual((run.mesh.boundary, run.mesh.nonmanifold), (corners, 0))
                self.assertAlmostEqual(run.report['output']['area'], run.report['input']['area'], 5)

    def test_grid_lines(self):
        """A flat grid turned by 0, 22.5 and 45 degrees with strokes along its lines: exactly followed."""
        for degrees in (0, 22.5, 45):
            with self.subTest(degrees=degrees):
                source, result = (turned(SHEET[0], degrees), SHEET[1]), (turned(GRID[0], degrees), GRID[1])
                strokes = [stroke(FLOW, turned(line(0, centre=(0, .5, 0)), degrees)),
                           stroke(LOOP, turned(line(90, centre=(.25, 0, 0)), degrees)),
                           stroke(FLOW, turned(line(45, 1.), degrees), id=2)]
                run = self.measure(source, result, strokes)
                flow, loop, diagonal = run.report['strokes']
                self.assertEqual(run.report['coverage']['ratio'], 1)
                self.assertLess(flow['flow_error_deg'], .01)
                self.assertEqual((flow['status'], flow['loop_coverage']), ('followed', None))
                self.assertEqual((loop['status'], loop['loop_coverage']), ('followed', 1))
                self.assertLess(loop['flow_error_deg'], .01)
                self.assertAlmostEqual(diagonal['flow_error_deg'], 45, 2)
                self.assertEqual((diagonal['status'], diagonal['reason']), ('not_followed', 'conflict'))
                self.assertEqual(run.warnings, ['strokes_not_followed'])
                self.assertAlmostEqual(flow['length'], 1.6, 5)
                self.assertAlmostEqual(flow['length_in_edges'], 32, 3)

    def test_angles(self):
        """C7.3: the flow error is the angle to the grid, folded into 0 to 45; 15 and 20 degrees are the limits."""
        for degrees, status in ((0, 'followed'), (10, 'followed'), (14.5, 'followed'), (15.5, 'partly'),
                                (19.5, 'partly'), (20.5, 'not_followed'), (22.5, 'not_followed'),
                                (45, 'not_followed'), (60, 'not_followed'), (80, 'followed'), (90, 'followed')):
            with self.subTest(degrees=degrees):
                got = self.measure(SHEET, GRID, [stroke(FLOW, line(degrees))]).entry()
                self.assertAlmostEqual(got['flow_error_deg'], min(degrees % 90, 90 - degrees % 90), delta=.2)
                self.assertEqual(got['status'], status)
                self.assertEqual(got['reason'], '' if status == 'followed' else 'unknown')

    def test_hand_drawn_lines(self):
        """C7.3: with noise of 0.27 quad edges the filtered stroke is measured, and it is still `followed`."""
        rng = np.random.default_rng(11)
        for degrees in (0, 22.5, 45):
            with self.subTest(degrees=degrees):
                points = line(0, centre=(0, .5, 0))
                clean = self.measure((turned(SHEET[0], degrees), SHEET[1]), (turned(GRID[0], degrees), GRID[1]),
                                     [stroke(FLOW, turned(points, degrees))]).entry()
                shaky = points + rng.normal(0, .27 * EDGE, points.shape) * (1, 1, 0)
                # Against the raw points the direction is noise: about 37 degrees from point to point.
                steps = np.diff(shaky, axis=0)
                raw = np.degrees(np.abs(np.arctan2(steps[:, 1], steps[:, 0]))).mean()
                self.assertGreater(raw, 25)
                got = self.measure((turned(SHEET[0], degrees), SHEET[1]), (turned(GRID[0], degrees), GRID[1]),
                                   [stroke(FLOW, turned(shaky, degrees))]).entry()
                self.assertEqual(got['status'], 'followed', got)
                self.assertLess(got['flow_error_deg'], 12)
                self.assertLess(clean['flow_error_deg'], .01)

    def test_hand_drawn_loop(self):
        """C7.3: loop coverage uses positions of the light filter: one round of six passes at a quarter of an edge."""
        rng = np.random.default_rng(12)
        points = line(0, 1.6, step=EDGE / 2)
        points[1:-1] += rng.normal(0, .27 * EDGE, (len(points) - 2, 3)) * (0, 1, 0)
        points = points.astype(np.float32).astype(np.float64)

        def light(p):
            """The filter of the contract, written again here."""
            along = np.concatenate([[0], np.cumsum(np.linalg.norm(np.diff(p, axis=0), axis=1))])
            at = np.linspace(0, along[-1], max(2, math.ceil(along[-1] / (EDGE / 4))) + 1)
            p = np.stack([np.interp(at, along, p[:, k]) for k in range(3)], 1)
            for _ in range(6):
                p[1:-1] = .25 * p[:-2] + .5 * p[1:-1] + .25 * p[2:]
            return p

        def rows_along(curve):
            """A result whose rows are copies of the curve, with a vertex at every fourth sample."""
            curve = np.vstack([curve[:-1:4], curve[-1:]])
            rows = np.arange(-8, 9) * EDGE
            co = (curve[:, None, :] + rows[None, :, None] * (0, 1, 0)).reshape(-1, 3)
            i, j = (v.ravel() for v in np.meshgrid(np.arange(len(curve) - 1), np.arange(len(rows) - 1),
                                                   indexing='ij'))
            a = i * len(rows) + j
            return co, np.stack([a, a + len(rows), a + len(rows) + 1, a + 1], 1)
        result = rows_along(light(points))
        got = self.measure((result[0], split(result[1])), result, [stroke(LOOP, points)]).entry()
        self.assertGreater(got['loop_coverage'], .85, got)
        self.assertEqual(got['status'], 'followed')
        # Rows through the raw points are not where the stroke is looked for.
        result = rows_along(points)
        raw = self.measure((result[0], split(result[1])), result, [stroke(LOOP, points)]).entry()
        self.assertLess(raw['loop_coverage'], got['loop_coverage'] - .2)
        # Against straight lines the same stroke is off by what the light filter leaves of the noise.
        straight = self.measure(SHEET, GRID, [stroke(LOOP, points)]).entry()
        self.assertLess(straight['loop_coverage'], .9)
        self.assertLess(straight['flow_error_deg'], 8)

    def test_loop_coverage(self):
        """C7.3: an edge within 0.15 median edges and 20 degrees; 0.85 and 0.60 are the limits."""
        def stepped(x0):
            """Right of x0 the grid is moved up by half a quad, so the stroke on y = 0 has no edge there."""
            n = round((x0 + 1) / EDGE)
            return join(sheet(n, 40, (-1, x0)), sheet(40 - n, 40, (x0, 1), (-1.025, .975)))
        for x0, coverage, status in ((.65, .906, 'followed'), (.45, .78, 'partly'), (.2, .625, 'partly'),
                                     (.1, .5625, 'not_followed'), (-.5, .1875, 'not_followed')):
            with self.subTest(x0=x0):
                got = self.measure(SHEET, stepped(x0), [stroke(LOOP, line())]).entry()
                self.assertAlmostEqual(got['loop_coverage'], coverage, delta=.02)
                self.assertEqual(got['status'], status)
        for offset, covered in ((.1, True), (.2, False), (.5, False)):
            with self.subTest(offset=offset):
                got = self.measure(SHEET, GRID, [stroke(LOOP, line(centre=(0, offset * EDGE, 0)))]).entry()
                self.assertEqual(got['loop_coverage'], 1 if covered else 0)
        tilted = self.measure(SHEET, GRID, [stroke(LOOP, line(25, .5))]).entry()
        self.assertLess(tilted['loop_coverage'], .1, 'edges at 25 degrees to the stroke do not count')

    def test_closed_loop(self):
        """C7.3: closed strokes wrap around; a ring on a polar grid is covered all the way."""
        def polar(rings, columns):
            co, quads = sheet(rings, columns, (.2, 1), (0, 2 * math.pi))
            co = np.stack([co[:, 0] * np.cos(co[:, 1]), co[:, 0] * np.sin(co[:, 1]), co[:, 2]], 1)
            return co, quads
        fine = polar(32, 150)
        got = self.measure((fine[0], split(fine[1])), polar(16, 75),
                           [stroke(LOOP, circle(.6), flags=CLOSED)], quads=1200).entry()
        self.assertGreater(got['loop_coverage'], .97)
        self.assertLess(got['flow_error_deg'], 3)
        self.assertAlmostEqual(got['length'], 1.2 * math.pi, 2)
        self.assertEqual(got['status'], 'followed')

    def test_density(self):
        """C7.3: median edge near the stroke over the median far from every density stroke."""
        def painted(cell):
            """Quads of `cell` within 0.3 of the x axis and of 0.05 elsewhere."""
            return join(sheet(round(2 / cell), round(.6 / cell), y=(-.3, .3)), sheet(40, 14, y=(.3, 1)),
                        sheet(40, 14, y=(-1, -.3)))
        for size, cell, status in ((.5, .025, 'followed'), (.38, .025, 'followed'), (.34, .025, 'partly'),
                                   (.28, .025, 'not_followed'), (2., .1, 'followed'), (1.5, .05, 'partly'),
                                   (2., .05, 'not_followed'), (1.3, .05, 'followed')):
            with self.subTest(size=size, cell=cell):
                got = self.measure(SHEET, painted(cell), [stroke(DENSITY, line(length=1.8), size=size)]).entry()
                self.assertAlmostEqual(got['size_achieved'], cell / EDGE, 2)
                self.assertAlmostEqual(got['size_requested'], size, 6)
                self.assertEqual((got['status'], got['reason']), (status, '' if status == 'followed' else 'unknown'))
                self.assertEqual((got['flow_error_deg'], got['loop_coverage']), (None, None))
        # Nothing was asked for: followed, whatever is found.
        same = self.measure(SHEET, GRID, [stroke(DENSITY, line(), size=1.)]).entry()
        self.assertEqual((same['status'], same['size_requested']), ('followed', 1))
        # Paint everywhere leaves nothing to compare with.
        everywhere = self.measure(SHEET, GRID, [stroke(DENSITY, line(), radius=3., size=.5)]).entry()
        self.assertEqual((everywhere['size_achieved'], everywhere['status']), (None, 'not_followed'))
        # The second stroke is far from the first, but its paint does not count as unpainted surface.
        both = self.measure(SHEET, painted(.025), [stroke(DENSITY, line(length=1.8), size=.5),
                                                    stroke(DENSITY, line(centre=(0, .65, 0)), size=.5, id=2)])
        self.assertAlmostEqual(both.entry(0)['size_achieved'], .5, 2)
        self.assertAlmostEqual(both.entry(1)['size_achieved'], 1, 2)
        self.assertEqual(both.entry(1)['status'], 'not_followed')

    def test_radius(self):
        """C5: world units, or quad edges with bit 1; 0 is 5 quad edges. Edges beyond the radius do not count."""
        # Left of x = -0.2 the rows of the grid run at 45 degrees. A stroke along the y axis sees them from a radius
        # of 4 quad edges on: a share of 0 at 3 edges, 0.07 at 5 and 0.17 at 8, each worth 45 degrees.
        left = sheet(16, 40, (-1, -.2))
        left[0][:, 1] += left[0][:, 0] + .2
        result = join(sheet(24, 40, (-.2, 1)), left)
        source = result[0], split(result[1])
        for flags, radius, error in ((0, .15, 0), (IN_EDGES, 3, 0), (0, .25, 3.1), (IN_EDGES, 5, 3.1), (0, 0, 3.1),
                                     (IN_EDGES, 0, 3.1), (0, .4, 7.6), (IN_EDGES, 8, 7.6)):
            with self.subTest(flags=flags, radius=radius):
                got = self.measure(source, result, [stroke(FLOW, line(90, 1.), flags=flags, radius=radius)]).entry()
                self.assertAlmostEqual(got['flow_error_deg'], error, delta=.01 if error == 0 else .8)
        tiny = self.measure(SHEET, GRID, [stroke(FLOW, line(0, .3, (.012, .012, 0)), radius=.01)]).entry()
        self.assertEqual((tiny['flow_error_deg'], tiny['status']), (None, 'not_followed'))

    def test_each_record_is_measured_alone(self):
        """C7.3: an edge counts for the nearest record only."""
        run = self.measure(SHEET, GRID, [stroke(FLOW, line(0, 1.6, (0, .7, 0)), id=1),
                                         stroke(FLOW, line(22.5, .8), id=2),
                                         stroke(LOOP, line(0, 1.6, (0, -.7, 0)), id=3)])
        np.testing.assert_allclose([s['flow_error_deg'] for s in run.report['strokes']], (0, 22.5, 0), atol=.3)
        self.assertEqual([s['status'] for s in run.report['strokes']], ['followed', 'not_followed', 'followed'])
        self.assertEqual([s['id'] for s in run.report['strokes']], [1, 2, 3])

    def test_other_side_of_a_thin_part(self):
        """C7.3: edges whose normal looks away from the stroke's do not count; unknown normals come from the input."""
        back = turned(GRID[0] * 1.5, 30) - (0, 0, .02), GRID[1][:, ::-1]
        source = join(SHEET, (SHEET[0] - (0, 0, .02), SHEET[1][:, ::-1]))
        for name, normals, error in (('from the file', (0, 0, 1), 0), ('from the input', (0, 0, 0), 0),
                                     ('the back', (0, 0, -1), 30)):
            with self.subTest(name):
                centre = (0, 0, -.021 if name == 'the back' else .001)
                got = self.measure(source, join(GRID, back), [stroke(FLOW, line(centre=centre), normals)]).entry()
                self.assertAlmostEqual(got['flow_error_deg'], error, delta=.3)

    def test_reasons(self):
        """C7.3: why a stroke is not followed; the first reason in the contract's order wins."""
        ring = circle(.15, 48)
        cases = {
            'strength 0': ([stroke(FLOW, line(), strength=0)], 'ignored', 'disabled'),
            'strength 0, density': ([stroke(DENSITY, line(), strength=0)], 'ignored', 'disabled'),
            'short': ([stroke(FLOW, line(22.5, .15))], 'not_followed', 'too_few_quads'),
            'short but followed': ([stroke(FLOW, line(0, .15))], 'followed', ''),
            'small ring': ([stroke(LOOP, ring, flags=CLOSED)], 'not_followed', 'too_few_quads'),
            'crossing': ([stroke(FLOW, line(45)), stroke(FLOW, line())], 'not_followed', 'conflict'),
            'crossing a loop': ([stroke(LOOP, line(30)), stroke(FLOW, line())], 'not_followed', 'conflict'),
            'crossing at a right angle': ([stroke(LOOP, line(centre=(0, .025, 0))), stroke(FLOW, line(90))],
                                          'not_followed', 'unknown'),
            'short and crossing': ([stroke(FLOW, line(45, .15)), stroke(FLOW, line())], 'not_followed',
                                   'too_few_quads'),
            'above the surface': ([stroke(LOOP, line(centre=(0, 0, .5)))], 'not_followed', 'off_surface'),
            'crossing above the surface': ([stroke(FLOW, line(45, centre=(0, 0, .12))),
                                            stroke(FLOW, line(centre=(0, 0, .12)))], 'not_followed', 'conflict'),
            'between the lines': ([stroke(LOOP, line(centre=(0, .025, 0)))], 'not_followed', 'unknown')}
        for name, (strokes, status, reason) in cases.items():
            with self.subTest(name):
                run = self.measure(SHEET, GRID, strokes)
                self.assertEqual((run.entry()['status'], run.entry()['reason']), (status, reason), run.entry())
                self.assertEqual('strokes_not_followed' in run.warnings, status == 'not_followed')

    def test_global_strength(self):
        """C6.1: --guide-strength 0 switches FLOW and LOOP off, not DENSITY."""
        run = self.measure(SHEET, GRID, [stroke(FLOW, line()), stroke(LOOP, line()), stroke(DENSITY, line(), size=1.)],
                           '--guide-strength', 0)
        self.assertEqual([(s['status'], s['reason']) for s in run.report['strokes']],
                         [('ignored', 'disabled'), ('ignored', 'disabled'), ('followed', '')])

    def test_hole(self):
        """C7.3 and C7.4: a hole of 2% of the area is a lost patch with the right centre, and `low_coverage`."""
        co, quads = sheet(200, 200)
        centre = np.array((.35, -.45, 0))
        middle = co[quads].mean(1)
        hole = (np.abs(middle - centre)[:, :2] < .1414).all(1)                    # 0.2828^2 of 4 is 2%
        self.assertAlmostEqual(hole.sum() / len(quads), .02, 3)
        run = self.measure(SHEET, (co, quads[~hole]), quads=40000)
        coverage = run.report['coverage']
        self.assertEqual(run.warnings, ['low_coverage'])
        self.assertEqual((run.code, coverage['lost_islands']), (0, []))
        self.assertEqual(len(coverage['lost_patches']), 1)
        np.testing.assert_allclose(coverage['lost_patches'][0]['center'], centre, atol=.01)
        # A sample counts as covered up to max(median edge, 1% of the diagonal) from a face: 0.0283 here.
        expected = (.2828 - 2 * .01 * math.sqrt(8)) ** 2 / 4
        self.assertAlmostEqual(coverage['lost_patches'][0]['area_ratio'], expected, delta=.002)
        self.assertAlmostEqual(coverage['ratio'], 1 - expected, delta=.002)
        self.assertEqual(run.report['output']['boundary_loops'], 2)
        self.assertNotIn('new_openings', run.warnings, 'the input is open, too')

    def test_holes_small_and_many(self):
        """C7.3: patches below 0.2% are not listed; the others come largest first; 3% missing is still exit 0.
        Each hole loses 0.0283 at its rim to the distance within which a sample counts as covered."""
        co, quads = sheet(200, 200)
        middle = co[quads].mean(1)
        holes = {(-.5, -.5): .15, (.5, .5): .11, (.5, -.5): .085, (-.5, .5): .045}
        gone = np.zeros(len(quads), bool)
        for centre, half in holes.items():
            gone |= (np.abs(middle[:, :2] - centre) < half).all(1)
        run = self.measure(SHEET, (co, quads[~gone]), quads=40000)
        patches = run.report['coverage']['lost_patches']
        self.assertEqual(len(patches), 3, 'the hole of 0.09 leaves 0.033 squared, which is under 0.2%')
        np.testing.assert_allclose([p['center'][:2] for p in patches], list(holes)[:3], atol=.01)
        np.testing.assert_allclose([p['area_ratio'] for p in patches],
                                   [(2 * (h - .0283)) ** 2 / 4 for h in list(holes.values())[:3]], atol=.0015)
        self.assertEqual(run.warnings, ['low_coverage'])
        self.assertEqual(run.code, 0)
        self.assertAlmostEqual(run.report['coverage']['ratio'], .97, delta=.006)

    def test_incomplete(self):
        """C8: coverage below --min-coverage is exit 5 with both files written."""
        co, quads = sheet(40, 40)
        half = co[quads].mean(1)[:, 0] < .1                                       # 55% of the sheet
        run = self.measure(SHEET, (co, quads[half]), code=5)
        coverage = run.report['coverage']
        self.assertAlmostEqual(coverage['ratio'], .55 + EDGE / 2, delta=.01)
        self.assertEqual(run.report['status'], 'incomplete')
        self.assertIn('low_coverage', run.warnings)
        self.assertEqual(len(coverage['lost_patches']), 1)
        self.assertAlmostEqual(coverage['lost_patches'][0]['center'][0], .575, delta=.01)
        self.assertEqual(len(coverage['lost_islands']), 0, 'the island is covered by more than half')
        for limit, code in ((.5, 0), (.57, 0), (.58, 5), (1, 5)):
            with self.subTest(limit=limit):
                run = self.measure(SHEET, (co, quads[half]), None, '--min-coverage', limit, code=code)
                self.assertEqual(run.report['coverage']['threshold'], limit)

    def test_wrong_side(self):
        """C7.3: a face that looks the other way covers nothing."""
        run = self.measure(SHEET, (GRID[0], GRID[1][:, ::-1]), code=5)
        self.assertEqual(run.report['coverage']['ratio'], 0)
        self.assertEqual(len(run.report['coverage']['lost_islands']), 1)
        self.assertEqual(run.report['coverage']['lost_islands'][0]['area_ratio'], 1)
        self.assertIn('islands_lost', run.warnings)
        far = self.measure(SHEET, (GRID[0] + (0, 0, .1), GRID[1]), code=5)
        self.assertEqual(far.report['coverage']['ratio'], 0, 'two edges above the surface is not on it')
        near = self.measure(SHEET, (GRID[0] + (0, 0, .04), GRID[1]))
        self.assertEqual(near.report['coverage']['ratio'], 1)

    def test_lost_island(self):
        """C7.2: an input island that is covered by less than half is listed, largest first."""
        ball, ball_tris = assets.sphere(3)
        source = join((ball, ball_tris), (ball * .5 + (2, 0, 0), ball_tris), (ball * .3 + (0, 2, 0), ball_tris))
        co, quads = quad_sphere(10)
        run = self.measure(source, (co, quads), quads=600, code=5)
        lost = run.report['coverage']['lost_islands']
        self.assertEqual(len(lost), 2)
        np.testing.assert_allclose([i['center'] for i in lost], [(2, 0, 0), (0, 2, 0)], atol=.01)
        np.testing.assert_allclose([i['area_ratio'] for i in lost], [.25 / 1.34, .09 / 1.34], atol=.005)
        self.assertEqual([i['coverage'] for i in lost], [0, 0])
        self.assertIn('islands_lost', run.warnings)
        self.assertEqual(run.report['input']['islands'], 3)
        whole = self.measure(source, join((co, quads), (co * .5 + (2, 0, 0), quads), (co * .3 + (0, 2, 0), quads)),
                             quads=600)
        self.assertEqual((whole.report['coverage']['lost_islands'], whole.warnings), ([], []))

    def test_new_openings(self):
        """C7.4: the input is closed and the result is not."""
        source = assets.sphere(4)
        co, quads = quad_sphere(12)
        whole = self.measure(source, (co, quads), quads=864)
        self.assertEqual(whole.warnings, [])
        self.assertEqual(whole.report['coverage']['ratio'], 1)
        run = self.measure(source, (co, np.delete(quads, 100, 0)), quads=864)
        self.assertEqual(run.warnings, ['new_openings'])
        out = run.report['output']
        self.assertEqual((out['boundary_edges'], out['boundary_loops'], out['faces']), (4, 1, 863))
        self.assertEqual(run.report['coverage']['ratio'], 1, 'one face is within an edge of its neighbours')
        # An input with an opening of its own gets no such warning.
        bowl = self.measure(assets.bowl(), (co, np.delete(quads, 100, 0)), None, '--min-coverage', 0, quads=864)
        self.assertNotIn('new_openings', bowl.warnings)

    def test_nonmanifold_output(self):
        """C7.4: an edge of the result with three faces."""
        co = np.vstack([GRID[0], [(0, 0, .05), (.05, 0, .05)]])
        a = int(np.flatnonzero((np.abs(GRID[0] - (0, 0, 0)) < 1e-9).all(1))[0])
        b = int(np.flatnonzero((np.abs(GRID[0] - (.05, 0, 0)) < 1e-9).all(1))[0])
        faces = [list(q) for q in GRID[1]] + [[a, b, len(co) - 1, len(co) - 2]]
        run = self.measure(SHEET, (co, faces))
        self.assertEqual(run.report['output']['nonmanifold_edges'], 1)
        self.assertEqual(run.warnings, ['nonmanifold_output'])


# == symmetry ========================================================================================================

def half_and_half():
    """Right of x = 0 a straight grid, left of it one whose rows run at 45 degrees. Both have the line x = 0."""
    right = sheet(20, 40, (0, 1))
    left = sheet(20, 40, (-1, 0))
    left[0][:, 1] += left[0][:, 0]
    return join(right, left)


class SymmetryStrokes(CliTest):
    """Contract section 11 step 2, on a given mesh: the plane is only used to cut the strokes."""
    PLUS, MINUS = ('--symmetry-plane', '1,0,0,0'), ('--symmetry-plane', '-1,0,0,0')

    def setUp(self):
        super().setUp()
        self.result = half_and_half()
        self.source = self.result[0], split(self.result[1])

    def answer(self, strokes, *options) -> Run:
        return self.measure(self.source, self.result, strokes, *options)

    def test_kept_side_is_measured(self):
        """C7.3: only the part of a stroke on the kept side counts."""
        # With a radius of one quad edge only a few edges beyond the plane are in reach of the kept part.
        across = [stroke(FLOW, line(0, 1.2), flags=IN_EDGES, radius=1)]
        self.assertLess(self.answer(across, *self.PLUS).entry()['flow_error_deg'], 3)
        self.assertGreater(self.answer(across, *self.MINUS).entry()['flow_error_deg'], 20)
        both = self.answer(across).entry()['flow_error_deg']
        self.assertTrue(8 < both < 20, both)
        for options in (self.PLUS, self.MINUS, ()):
            got = self.answer(across, *options).entry()
            self.assertAlmostEqual(got['length'], 1.2, 5, 'the length is that of the record')
            self.assertEqual(self.answer(across, *options).report['symmetry'], None)

    def test_other_side(self):
        """C7.3: a stroke wholly on the dropped side is `ignored` with `other_side`."""
        strokes = [stroke(FLOW, line(0, .6, (-.5, .2, 0)), id=1), stroke(FLOW, line(0, .6, (.5, .2, 0)), id=2),
                   stroke(DENSITY, line(0, .6, (-.5, -.3, 0)), radius=.1, id=3)]
        plus, minus = self.answer(strokes, *self.PLUS), self.answer(strokes, *self.MINUS)
        self.assertEqual([(s['status'], s['reason']) for s in plus.report['strokes']],
                         [('ignored', 'other_side'), ('followed', ''), ('ignored', 'other_side')])
        self.assertEqual([(s['status'], s['reason']) for s in minus.report['strokes']][:2],
                         [('not_followed', 'unknown'), ('ignored', 'other_side')])
        self.assertNotEqual(minus.entry(2)['status'], 'ignored')
        self.assertEqual(plus.entry(0)['flow_error_deg'], None, 'nothing of it was measured')
        # Strength 0 is the earlier reason in the contract's order.
        off = self.answer([stroke(FLOW, line(0, .6, (-.5, .2, 0)), strength=0)], *self.PLUS).entry()
        self.assertEqual((off['status'], off['reason']), ('ignored', 'disabled'))

    def test_short_piece_is_dropped(self):
        """C11 step 2: a piece on the kept side that is shorter than one quad edge is dropped."""
        def reaching(x):
            return [stroke(FLOW, np.linspace((-.6, .2, 0), (x, .2, 0), 60))]
        got = self.answer(reaching(.8 * EDGE), *self.PLUS).entry()
        self.assertEqual((got['status'], got['reason'], got['flow_error_deg']), ('ignored', 'too_few_quads', None))
        got = self.answer(reaching(1.5 * EDGE), *self.PLUS).entry()
        self.assertNotEqual(got['status'], 'ignored')
        self.assertIsNotNone(got['flow_error_deg'])
        # Paint is an area: a short piece of it still counts.
        paint = [stroke(DENSITY, np.linspace((-.6, .2, 0), (.8 * EDGE, .2, 0), 60), radius=.1)]
        self.assertNotEqual(self.answer(paint, *self.PLUS).entry()['status'], 'ignored')

    def test_several_crossings(self):
        """C11 step 2: every part on the kept side counts, and a point exactly on the plane is on that side."""
        # Out along a grid line, back between two lines: half of what is kept has an edge under it.
        path = np.array([(.6, -.6, 0), (-.3, -.6, 0), (-.3, .025, 0), (.6, .025, 0)])
        along = np.concatenate([[0], np.cumsum(np.linalg.norm(np.diff(path, axis=0), axis=1))])
        at = np.linspace(0, along[-1], 200)
        points = np.stack([np.interp(at, along, path[:, k]) for k in range(3)], 1)
        got = self.answer([stroke(LOOP, points)], *self.PLUS).entry()
        self.assertAlmostEqual(got['loop_coverage'], .5, delta=.03)
        touching = np.array([(.4, -.5, 0), (0, -.25, 0), (.4, 0, 0), (0, .25, 0), (.4, .5, 0)])
        plus = self.answer([stroke(FLOW, touching)], *self.PLUS).entry()
        free = self.answer([stroke(FLOW, touching)]).entry()
        self.assertEqual(plus, free, 'a stroke that only touches the plane is not cut')
        minus = self.answer([stroke(FLOW, touching)], *self.MINUS).entry()
        self.assertEqual((minus['status'], minus['reason']), ('ignored', 'other_side'))

    def test_ring_across_the_plane(self):
        """C11 step 2: a closed ring that crosses the plane becomes an open stroke with both ends on it."""
        co, quads = sheet(16, 36, (.2, 1), (-math.pi / 2, math.pi / 2))
        fan = np.stack([co[:, 0] * np.cos(co[:, 1]), co[:, 0] * np.sin(co[:, 1]), co[:, 2]], 1), quads
        left = sheet(20, 40, (-1, 0))
        result = join(fan, left)
        source = result[0], split(result[1])
        ring = [stroke(LOOP, circle(.6), flags=CLOSED)]
        got = self.measure(source, result, ring, *self.PLUS, quads=1000).entry()
        self.assertGreater(got['loop_coverage'], .97)
        self.assertEqual(got['status'], 'followed')
        whole = self.measure(source, result, ring, quads=1000).entry()
        self.assertLess(whole['loop_coverage'], .6, 'half of the whole ring has no edge under it')
        self.assertAlmostEqual(got['length'], 1.2 * math.pi, 2)
        # A closed stroke that is wholly on the kept side stays closed.
        small = [stroke(LOOP, circle(.3) + (.6, 0, 0), flags=CLOSED)]
        kept = self.measure(source, result, small, *self.PLUS, quads=1000).entry()
        free = self.measure(source, result, small, quads=1000).entry()
        self.assertEqual({k: v for k, v in kept.items()}, {k: v for k, v in free.items()})

    def test_centre_line(self):
        """C11 step 2: a FLOW or LOOP stroke within one quad edge of the plane is not cut, on whichever side."""
        y = np.linspace(-.7, .7, 120)
        for name, x in (('on the plane', 0 * y), ('weaving', .004 * np.sin(40 * y)), ('just left', 0 * y - .004),
                        ('just right', 0 * y + .004)):
            for kind in (LOOP, FLOW):
                with self.subTest(name, kind=kind):
                    points = np.stack([x, y, 0 * y], 1)
                    got = self.answer([stroke(kind, points)], *self.PLUS).entry()
                    self.assertEqual((got['status'], got['reason']), ('followed', ''), got)
                    if kind == LOOP:
                        self.assertGreater(got['loop_coverage'], .97)
                    self.assertAlmostEqual(got['length_in_edges'], np.linalg.norm(np.diff(points, axis=0),
                                                                                   axis=1).sum() / EDGE, 1)
        # Two quad edges away it is an ordinary stroke of the other side.
        away = np.stack([0 * y - 2 * EDGE, y, 0 * y], 1)
        got = self.answer([stroke(LOOP, away)], *self.PLUS).entry()
        self.assertEqual((got['status'], got['reason']), ('ignored', 'other_side'))
        # Paint near the plane is cut like any other paint.
        paint = np.stack([0 * y - .004, y, 0 * y], 1)
        got = self.answer([stroke(DENSITY, paint, radius=.1)], *self.PLUS).entry()
        self.assertEqual((got['status'], got['reason']), ('ignored', 'other_side'))

    def test_plane_anywhere(self):
        """C11: the plane is n.p = d in world space; the side n.p >= d is kept."""
        shift = np.array((3., -2., .5))
        source, result = (self.source[0] + shift, self.source[1]), (self.result[0] + shift, self.result[1])
        strokes = [stroke(FLOW, line(0, .6, (-.5, .2, 0)) + shift, id=1),
                   stroke(FLOW, line(0, .6, (.5, .2, 0)) + shift, id=2)]
        for plane, ignored in (('1,0,0,3', 0), ('-1,0,0,-3', 1), ('1,0,0,2', None), ('1,0,0,4', (0, 1)),
                               ('0.6,0.8,0,0.36', 0), ('0,0,1,0.5', None), ('0,0,1,0.6', (0, 1))):
            with self.subTest(plane=plane):
                run = self.measure(source, result, strokes, '--symmetry-plane', plane)
                got = tuple(i for i, s in enumerate(run.report['strokes']) if s['reason'] == 'other_side')
                self.assertEqual(got, () if ignored is None else ignored if isinstance(ignored, tuple) else (ignored,))


class Symmetry(CliTest):
    PLANE = ('--symmetry-plane', '1,0,0,0')

    def assert_mirrored(self, run: Run, normal=(1., 0., 0.), d: float = 0.) -> None:
        """Applied, both halves alike, joined along vertices that lie on the plane, and closed there."""
        self.assertEqual(run.report['symmetry']['requested'], True)
        self.assertTrue(run.report['symmetry']['applied'], run.warnings)
        self.assertNotIn('symmetry_failed', run.warnings)
        mesh, normal = run.mesh, np.asarray(normal, np.float64)
        side = mesh.co.astype(np.float64) @ normal - d
        image = mesh.co - 2 * side[:, None] * normal
        size = np.linalg.norm(mesh.co.max(0) - mesh.co.min(0))
        exact = abs(normal).max() == 1 and d == 0
        if exact:                              # mirror images are the same numbers with another sign
            self.assertEqual({tuple(p) for p in image.astype(np.float32).tolist()},
                             {tuple(p) for p in mesh.co.tolist()})
        else:
            for start in range(0, len(image), 400):
                gap = np.linalg.norm(image[start:start + 400, None] - mesh.co[None], axis=2).min(1)
                self.assertLessEqual(gap.max(), 2e-6 * max(size, abs(d)), 'a vertex has no mirror image')
        on_plane = np.abs(side) < .01 * mesh.median_edge
        self.assertGreater(on_plane.sum(), 7)
        if exact:
            self.assertTrue((side[on_plane] == 0).all(), 'a vertex of the seam is not on the plane')
        flat = np.array([on_plane[mesh.corners[a:b]].all() for a, b in zip(mesh.offsets, mesh.offsets[1:])])
        self.assertFalse(flat.any(), 'a face lies in the plane')
        self.assertEqual((mesh.nonmanifold, mesh.consistent), (0, True))
        self.assertEqual(len(mesh.sizes) % 2, 0)
        self.assertEqual('symmetry_unsupported' in run.warnings, 'symmetry' not in self.capabilities)

    def test_long_cut(self):
        """C11: a cut of more than 65 edges stays open in every core, so the halves can be joined."""
        run = self.solve(assets.blob(5), '--target-quads', 5000, *self.PLANE)
        self.assert_mirrored(run)
        self.assertEqual((run.mesh.boundary, run.report['output']['islands']), (0, 1))
        self.assertGreater(run.mesh.volume, 3)
        self.assertLessEqual(abs(run.report['fit']['error']), .15, 'the count includes the mirrored half')
        self.assertLess(run.report['symmetry']['asymmetry'], .001)
        self.assertNotIn('asymmetric_source', run.warnings)
        self.assertGreater(run.report['coverage']['ratio'], .99)
        self.assertLess(abs(run.report['fit']['solves'][0]['working_triangles'] / 5000 - 1), .2,
                        'the half is solved for half the count')

    def test_short_cut(self):
        """C11 step 6: the snapshot closes a cut of 65 edges or fewer, which must end in the fallback. A core that
        knows the cut keeps it open."""
        run = self.solve(assets.blob(5), '--target-quads', 400, *self.PLANE)
        if 'symmetry' in self.capabilities:
            self.assert_mirrored(run)
        else:
            self.assertEqual(run.report['symmetry']['applied'], False)
            self.assertEqual([w for w in run.warnings if w.startswith('symmetry')],
                             ['symmetry_unsupported', 'symmetry_failed'])
            first, second = run.report['fit']['solves'][:2]
            self.assertLess(abs(first['working_triangles'] / 400 - 1), .3, 'the half was tried first')
            self.assertLess(abs(second['working_triangles'] / 800 - 1), .3, 'then the whole surface')
        self.assertEqual((run.mesh.boundary, run.mesh.nonmanifold, run.report['output']['islands']), (0, 0, 1))
        self.assertGreater(run.mesh.volume, 3)
        self.assertLessEqual(abs(run.report['fit']['error']), .15)
        self.assertGreater(run.report['coverage']['ratio'], .99)
        self.assertLess(run.report['symmetry']['asymmetry'], .001)

    def test_not_requested(self):
        run = self.solve(assets.sphere(3), '--target-quads', 200)
        self.assertEqual(run.report['symmetry'], {'requested': False, 'applied': False, 'asymmetry': None})

    def test_fallback_shares_the_solves(self):
        """C6.1: --fit-iterations is the number of solves of the job. The fallback gets what is left, and one solve
        in any case."""
        co, tris = assets.sphere(4)
        lopsided = np.where(co[:, :1] > 0, co * (2, 1, 1), co), tris
        for iterations, most in ((1, 2), (2, 2), (4, 4)):
            with self.subTest(iterations=iterations):
                run = self.solve(lopsided, '--target-quads', 1500, '--fit-tolerance', .01, '--fit-iterations',
                                 iterations, *self.PLANE)
                self.assertEqual(run.report['symmetry']['applied'], False)
                solves = run.report['fit']['solves']
                self.assertTrue(2 <= len(solves) <= most, solves)
                self.assertLess(solves[0]['working_triangles'], .75 * solves[1]['working_triangles'])
                self.assertEqual(run.report['fit']['achieved'], run.report['output']['faces'])
                np.testing.assert_allclose((run.mesh.co[:, 0].min(), run.mesh.co[:, 0].max()), (-1, 2), atol=.05)

    def test_plane_away_from_the_origin(self):
        """C11: any plane, here tilted and off the origin, through the middle of a sphere."""
        co, tris = assets.sphere(5)
        centre, normal = np.array((3., 1., -2.)), np.array((.6, .8, 0.))
        d = float(centre @ normal)
        run = self.solve((co + centre, tris), '--target-quads', 5000, '--symmetry-plane', f'0.6,0.8,0,{d!r}')
        self.assert_mirrored(run, normal, d)
        self.assertEqual(run.mesh.boundary, 0)
        self.assertLess(np.abs(np.linalg.norm(run.mesh.co - centre, axis=1) - 1).max(), .01)
        self.assertLess(run.report['symmetry']['asymmetry'], .001)

    def test_kept_side(self):
        """C11: the side n.p >= d is kept and mirrored."""
        co, tris = assets.sphere(5)
        lopsided = np.where(co[:, :1] > 0, co * (1.05, 1, 1), co)
        for plane, reach in (('1,0,0,0', 1.05), ('-1,0,0,0', 1.)):
            with self.subTest(plane=plane):
                run = self.solve((lopsided, tris), '--target-quads', 5000, '--symmetry-plane', plane)
                self.assert_mirrored(run, (float(plane.split(',')[0]), 0, 0))
                np.testing.assert_allclose((run.mesh.co[:, 0].min(), run.mesh.co[:, 0].max()), (-reach, reach),
                                           atol=.01)

    def test_asymmetry(self):
        """C7.2 and C7.4: mean distance of the mirrored input to the input over the diagonal; above 0.01 it is
        `asymmetric_source`. The mirrored half does not cover this source, so the whole surface is remeshed."""
        co, tris = assets.sphere(5)
        run = self.solve((co + (.3, 0, 0), tris), '--target-quads', 2000, *self.PLANE)
        rng = np.random.default_rng(1)
        p = rng.normal(size=(200000, 3))
        p = p / np.linalg.norm(p, axis=1, keepdims=True) + (.3, 0, 0)
        expected = np.abs(np.linalg.norm(p * (-1, 1, 1) - (.3, 0, 0), axis=1) - 1).mean() / (2 * math.sqrt(3))
        self.assertGreater(expected, .05)
        self.assertAlmostEqual(run.report['symmetry']['asymmetry'], expected, delta=.03 * expected)
        self.assertIn('asymmetric_source', run.warnings)
        self.assertEqual(run.report['symmetry']['applied'], False)
        self.assertIn('symmetry_failed', run.warnings)
        self.assertGreater(run.report['coverage']['ratio'], .99)
        np.testing.assert_allclose((run.mesh.co[:, 0].min(), run.mesh.co[:, 0].max()), (-.7, 1.3), atol=.01)

    def test_plane_beside_the_mesh(self):
        """A plane that does not touch the mesh: either all of it is mirrored away from itself, or nothing is left."""
        co, tris = assets.sphere(4)
        nothing = self.solve((co, tris), '--target-quads', 500, '--symmetry-plane', '1,0,0,5')
        self.assertEqual(nothing.report['symmetry']['applied'], False)
        self.assertIn('symmetry_failed', nothing.warnings)
        self.assertGreater(nothing.report['coverage']['ratio'], .99)
        self.assertEqual(nothing.mesh.boundary, 0)

    def test_opening_across_the_plane(self):
        """C10 and C11: an opening of the input that crosses the plane is no failed join, and with --keep-openings 0
        it is said that it stays open."""
        for keep, warned in ((1, False), (0, True)):
            with self.subTest(keep=keep):
                run = self.solve(assets.bowl(), '--target-quads', 3000, '--keep-openings', keep, *self.PLANE)
                self.assert_mirrored(run)
                self.assertEqual(run.report['output']['boundary_loops'], 1)
                self.assertEqual('opening_on_symmetry_plane' in run.warnings, warned)
                rim = run.mesh.co[np.unique(run.mesh.corners[np.isin(
                    np.minimum(run.mesh.start, run.mesh.end) * (len(run.mesh.co) + 1)
                    + np.maximum(run.mesh.start, run.mesh.end), run.mesh.edges[run.mesh.uses == 1])])]
                self.assertGreater(rim[:, 2].min(), .3, 'the cut was taken for an opening')

    def test_strokes_in_a_real_job(self):
        """C11 step 2 with a solve: the dropped side is `other_side` when the core can follow strokes at all, and
        `unsupported` comes first when it cannot."""
        points = circle(1., 80, 100, 170)[:, [0, 2, 1]] * (1, 1, 1)            # on the sphere, x < 0, in y = 0
        left = stroke(FLOW, points, points, id=3, flags=IN_EDGES, radius=5)
        right = stroke(FLOW, points * (-1, 1, 1), points * (-1, 1, 1), id=3, flags=IN_EDGES | MIRRORED, radius=5)
        run = self.solve(assets.sphere(5), '--target-quads', 5000, *self.PLANE, strokes=[left, right])
        self.assert_mirrored(run)
        dropped, copy = run.report['strokes']
        self.assertEqual(copy['mirrored'], True)
        if 'flow' in self.capabilities:
            self.assertEqual((dropped['status'], dropped['reason']), ('ignored', 'other_side'))
            self.assertNotEqual(copy['status'], 'ignored')
        else:
            self.assertEqual([(s['status'], s['reason']) for s in (dropped, copy)], [('ignored', 'unsupported')] * 2)
            self.assertIn('guides_unsupported', run.warnings)
        self.assertEqual(dropped['flow_error_deg'], None)
        self.assertIsNotNone(copy['flow_error_deg'], 'what the mesh does there is measured in any case')


# == what the linked core cannot do ==================================================================================

class MissingCapabilities(CliTest):
    def test_they_are_announced(self):
        """C6.1: the engine still runs, warns once per missing ability, and calls such strokes `ignored`."""
        points = circle(.8, 60, 0, 90) + (0, 0, -.6)
        strokes = [stroke(FLOW, points, points * (1, 1, 0)), stroke(LOOP, points, points * (1, 1, 0)),
                   stroke(DENSITY, points, points * (1, 1, 0), radius=.2)]
        run = self.solve(assets.bowl(), '--target-quads', 1000, strokes=strokes)
        able = self.capabilities
        self.assertEqual(run.warnings.count('guides_unsupported'), int(not {'flow', 'loop', 'density'} <= set(able)))
        self.assertEqual('keep_openings_unsupported' in run.warnings, 'keep_openings' not in able)
        for name, entry in zip(('flow', 'loop', 'density'), run.report['strokes']):
            self.assertEqual((entry['status'], entry['reason']) == ('ignored', 'unsupported'), name not in able)
        closed = self.solve(assets.sphere(3), '--target-quads', 200, '--keep-openings', 1)
        self.assertEqual([w for w in closed.warnings if w.endswith('_unsupported')], [], 'nothing was asked for')

    def test_flow_reaches_the_core(self):
        """needs live core: a FLOW stroke turns the edges of a sphere along itself."""
        self.need('flow')
        points = circle(1., 200, 20, 160)[:, [0, 2, 1]] @ np.array([(1, 0, 0), (0, .8, .6), (0, -.6, .8)])
        run = self.solve(assets.sphere(5), '--target-quads', 3000,
                         strokes=[stroke(FLOW, points, points, flags=IN_EDGES, radius=5)])
        self.assertEqual(run.entry()['status'], 'followed', run.entry())

    def test_loop_reaches_the_core(self):
        """needs live core: an edge loop lies on a LOOP ring."""
        self.need('loop')
        ring = circle(math.sqrt(.75)) + (0, 0, .5)
        run = self.solve(assets.sphere(5), '--target-quads', 3000,
                         strokes=[stroke(LOOP, ring, ring, flags=CLOSED | IN_EDGES, radius=5)])
        self.assertEqual(run.entry()['status'], 'followed', run.entry())

    def test_density_reaches_the_core(self):
        """needs live core: quads are smaller under paint."""
        self.need('density')
        points = circle(1., 60, 60, 120)[:, [0, 2, 1]]
        run = self.solve(assets.sphere(5), '--target-quads', 3000,
                         strokes=[stroke(DENSITY, points, points, radius=.35, size=.5)])
        self.assertLess(run.entry()['size_achieved'], .8, run.entry())

    def test_openings_are_kept(self):
        """needs live core: a rim of about 35 edges stays open with --keep-openings 1."""
        self.need('keep_openings')
        run = self.solve(assets.bowl(), '--target-quads', 500)
        self.assertEqual(run.report['output']['boundary_loops'], 1)
        self.assertNotIn('keep_openings_unsupported', run.warnings)


# == fuzzing =========================================================================================================

def damaged(index: int):
    """Mesh number `index` of 60: a shape with one kind of damage, a count and options. Always the same."""
    rng = np.random.default_rng(1000 + index)
    co, tris = (assets.sphere(3), assets.blob(4), assets.cube(8), assets.dirty())[index % 4]
    co, tris = np.array(co, np.float64), np.array(tris, np.int64)
    kind = index % 10
    if kind == 0:                              # spikes
        co += rng.normal(0, rng.choice([.005, .02, .08]), co.shape)
    elif kind == 1:                            # holes and random fins
        tris = np.delete(tris, rng.choice(len(tris), rng.integers(5, len(tris) // 8), False), 0)
        tris = np.vstack([tris, rng.integers(0, len(co), (rng.integers(5, 60), 3))])
    elif kind == 2:                            # flattened and stretched
        co[:, 2] = np.where(co[:, 2] < rng.choice([-.2, 0, .3]), 0, co[:, 2])
        co[:, 0] *= rng.choice([8, 100, 1e-3])
    elif kind == 3:                            # flips, copies, slivers
        tris, _ = flipped(tris, rng.uniform(.05, .6), index)
        tris = np.vstack([tris, tris[rng.choice(len(tris), 40)], tris[rng.choice(len(tris), 40)][:, [0, 0, 1]]])
    elif kind == 4:                            # vertices glued together
        target = np.arange(len(co))
        chosen = rng.choice(len(co), rng.integers(3, 80), False)
        target[chosen] = rng.choice(len(co), len(chosen))
        tris = target[tris]
    elif kind == 5:                            # tiny, huge or far away
        co = co * rng.choice([1e-7, 1e-3, 1e5, 1e9]) + rng.choice([0, 1, 1e4])
    elif kind == 6:                            # a soup of random triangles
        co = rng.uniform(-1, 1, (rng.integers(6, 400), 3))
        tris = rng.integers(0, len(co), (rng.integers(1, 800), 3))
    elif kind == 7:                            # many loose crumbs around the shape
        crumbs = rng.uniform(-2, 2, (rng.integers(20, 600), 1, 3)) + rng.normal(0, .01, (1, 3, 3))
        tris = np.vstack([tris, len(co) + np.arange(crumbs.shape[0] * 3).reshape(-1, 3)])
        co = np.vstack([co, crumbs.reshape(-1, 3)])
    elif kind == 8:                            # two copies in the same place, one of them moved a little
        tris = np.vstack([tris, tris[:, ::-1] + len(co)])
        co = np.vstack([co, co + rng.normal(0, rng.choice([0, 1e-7, .01]), co.shape)])
    else:                                      # a thin shell: the surface and itself turned inside out
        tris = np.vstack([tris, tris[rng.random(len(tris)) < .7][:, ::-1] + len(co)])
        co = np.vstack([co, co * .995])
    options = ['--target-quads', int(rng.choice([50, 150, 600])), '--fit-iterations', int(rng.integers(1, 4)),
               '--keep-openings', int(rng.integers(0, 2)), '--threads', int(rng.integers(0, 3))]
    if index % 3 == 0:
        normal = rng.normal(size=3)
        normal /= np.linalg.norm(normal)
        plane = ','.join(repr(float(v)) for v in (*normal, rng.uniform(-.3, .3) * np.abs(co).max()))
        options += ['--symmetry-plane', plane]
    return co, tris, options


class Fuzz(CliTest):
    def test_damaged_meshes(self):
        """60 damaged meshes: the engine answers every one with a result or a proper error, never with a crash."""
        answers = {}
        for index in range(60):
            co, tris, options = damaged(index)
            with self.subTest(index=index, options=options):
                run = self.launch(self.args((co, tris), options))
                self.assertIn(run.code, (0, 1, 3, 5), run.what)
                answers[run.code] = answers.get(run.code, 0) + 1
                if run.code in (0, 5):
                    self.assertEqual(run.report['input']['triangles'], len(tris))
                    span = max(float(np.abs(co).max()), 1e-30)
                    self.assertLess(float(np.abs(run.mesh.co).max()), 3 * span, 'the result left the input')
        self.assertGreater(answers.get(0, 0) + answers.get(5, 0), 30, answers)

    def test_damaged_guides(self):
        """Random damage to a guides file is `bad_guides` or a normal answer."""
        rng = np.random.default_rng(77)
        good = guides_file([stroke(FLOW, line(10)), stroke(LOOP, circle(.5), flags=CLOSED),
                            stroke(DENSITY, line(90, .8), id=2)])
        for index in range(60):
            data = bytearray(good)
            for _ in range(int(rng.integers(1, 5))):
                at = int(rng.integers(0, 32 + 3 * 48 + 24)) if index % 2 else int(rng.integers(0, len(data)))
                data[at] = int(rng.integers(0, 256))
            if index % 5 == 0:
                data = data[:int(rng.integers(0, len(data)))]
            with self.subTest(index=index):
                run = self.launch(self.args(SHEET, ('--target-quads', GRID_QUADS), bytes(data), GRID))
                self.assertIn(run.code, (0, 3, 5), run.what)
                if run.code == 3:
                    self.assertEqual(run.events[-1]['code'], 'bad_guides')

    def test_damaged_mesh_files(self):
        """Random damage to the header and the index arrays is a proper error or a normal answer."""
        rng = np.random.default_rng(78)
        co, tris = assets.sphere(2)
        good = mesh_file(co, tris)
        indices = 64 + 12 * len(co)
        for index in range(60):
            data = bytearray(good)
            for _ in range(int(rng.integers(1, 4))):
                at = int(rng.integers(0, 64)) if index % 3 == 0 else int(rng.integers(indices, len(data)))
                data[at] = int(rng.integers(0, 256))
            with self.subTest(index=index):
                run = self.launch(self.args(bytes(data), ('--target-quads', 60, '--fit-iterations', 1)))
                self.assertIn(run.code, (0, 3, 5), run.what)
                if run.code == 3:
                    self.assertIn(run.events[-1]['code'], ('bad_mesh', 'not_triangles', 'bad_index', 'no_faces'))


if __name__ == '__main__':
    unittest.main()
