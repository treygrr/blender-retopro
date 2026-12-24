# SPDX-License-Identifier: GPL-3.0-or-later
"""Black-box tests of docs/ENGINE_CONTRACT.md, written from that text alone. "C4" in a docstring is contract section 4.

    tools/run-tests.sh engine/test_contract_spec                         everything, with both installed engines
    tools/run-tests.sh engine/test_contract_spec --core hard             one of them: organic or hard
    tools/run-tests.sh engine/test_contract_spec -k Protocol             what every engine can do, also the first one
    RETOPRO_TEST_ENGINE=$PWD/tests/fake_engine.py tools/run-tests.sh engine/test_contract_spec -k Protocol

The engine is an opaque program: RETOPRO_TEST_ENGINE, by default the installed one; a `.py` file is started with
Blender's Python. Classes named `Protocol*` must pass with every engine, whatever its `capabilities` say. Classes named
`Engine*` need the finished engine. They are never skipped: a missing capability is a failure here.

The readers and writers below are a second implementation of the two file formats, on purpose. Do not replace them by
core/exchange.py: ProtocolFormats shows that the two agree.
"""
from __future__ import annotations

import functools
import json
import math
import os
import shutil
import signal
import struct
import subprocess
import tempfile
import time
import unittest

import numpy as np

import assets
import harness

TIMEOUT = 180
CAPABILITIES = {'flow', 'loop', 'density', 'keep_openings', 'symmetry', 'fit'}
WARNINGS = set('''guides_unsupported keep_openings_unsupported symmetry_unsupported guides_ignored seam_ignored
    count_off_target low_coverage new_openings islands_lost islands_skipped nonmanifold_input nonmanifold_output
    strokes_not_followed symmetry_failed asymmetric_source opening_on_symmetry_plane sharp_edges_dropped'''.split())
REASONS = {'too_few_quads', 'conflict', 'off_surface', 'unsupported', 'disabled', 'other_side', 'unknown'}
FLOW, LOOP, DENSITY, SEAM = range(4)
TYPE_NAMES = ('flow', 'loop', 'density')
CLOSED, IN_EDGES, MIRRORED = 1, 2, 4
UP = (0., 0., 1.)


# -- file formats, from the tables of contract sections 4 and 5 ------------------------------------------------------

def mesh_bytes(co, faces, *, magic=b'RPMF', version=1, header_size=64, nv=None, nf=None, nc=None, offsets=None,
               tail=b'') -> bytes:
    """An .rpmesh file. `faces` is an (n, k) array or a list of index lists; keywords overwrite single fields."""
    co = np.asarray(co, '<f4').reshape(-1, 3)
    if isinstance(faces, np.ndarray):
        sizes, corners = np.full(len(faces), faces.shape[1]), faces.ravel()
    else:
        sizes, corners = np.array([len(f) for f in faces], int), np.array([i for f in faces for i in f], np.int64)
    if offsets is None:
        offsets = np.concatenate([[0], np.cumsum(sizes)])
    head = magic + struct.pack('<III', version, 0, header_size)
    head += struct.pack('<QQQ', len(co) if nv is None else nv, len(sizes) if nf is None else nf,
                        len(corners) if nc is None else nc)
    head = head.ljust(64, b'\0') + b'\xAA' * (header_size - 64)
    return (head + co.tobytes() + np.asarray(offsets).astype('<u4').tobytes() + corners.astype('<u4').tobytes() + tail)


class Mesh:
    """A parsed .rpmesh file with the measurements of contract section 7.2, computed independently of the engine."""

    def __init__(self, data: bytes):
        def u(form, at):
            return struct.unpack_from('<' + form, data, at)[0]
        if len(data) < 64 or data[:4] != b'RPMF' or u('I', 4) != 1:
            raise AssertionError('the output is not an .rpmesh file of version 1')
        start, nv, nf, nc = u('I', 12), u('Q', 16), u('Q', 24), u('Q', 32)
        self.header_size, self.expected_size = start, start + 12 * nv + 4 * (nf + 1) + 4 * nc
        if start < 64 or len(data) < self.expected_size:
            raise AssertionError('the output file is too short')
        self.size = len(data)
        self.co = np.frombuffer(data, '<f4', 3 * nv, start).reshape(-1, 3).astype(float)
        self.offsets = np.frombuffer(data, '<u4', nf + 1, start + 12 * nv).astype(np.int64)
        self.corners = np.frombuffer(data, '<u4', nc, start + 12 * nv + 4 * (nf + 1)).astype(np.int64)
        self.sizes = np.diff(self.offsets)

    def check(self) -> str:
        """'' or what is wrong with the structure of an output file."""
        n = len(self.co)
        if self.size != self.expected_size or self.header_size != 64:
            return 'wrong file size'
        if self.offsets[0] != 0 or self.offsets[-1] != len(self.corners) or not len(self.sizes):
            return 'wrong offsets or no faces'
        if not np.isin(self.sizes, (3, 4)).all():
            return f'faces with {sorted(set(self.sizes.tolist()))} corners'
        if self.corners.max() >= n:
            return 'an index is out of range'
        if not np.isfinite(self.co).all():
            return 'a coordinate is not finite'
        if (self.directed[:, 0] == self.directed[:, 1]).any():
            return 'an edge connects a vertex with itself'
        return ''

    @functools.cached_property
    def directed(self) -> np.ndarray:
        following = np.arange(len(self.corners)) + 1
        following[self.offsets[1:] - 1] = self.offsets[:-1]
        return np.stack([self.corners, self.corners[following]], 1)

    @functools.cached_property
    def _unique(self):
        return np.unique(np.sort(self.directed, 1), axis=0, return_counts=True)

    @property
    def edges(self) -> np.ndarray:
        return self._unique[0]

    @property
    def boundary(self) -> np.ndarray:
        return self.edges[self._unique[1] == 1]

    @property
    def nonmanifold(self) -> int:
        return int((self._unique[1] > 2).sum())

    @property
    def lengths(self) -> np.ndarray:
        return np.linalg.norm(self.co[self.edges[:, 0]] - self.co[self.edges[:, 1]], axis=1)

    @property
    def median_edge(self) -> float:
        return float(np.median(self.lengths))

    @property
    def tris(self) -> np.ndarray:
        first, quad = self.offsets[:-1], self.sizes == 4
        a = np.stack([self.corners[first + k] for k in range(3)], 1)
        q = first[quad]
        return np.vstack([a, np.stack([self.corners[q], self.corners[q + 2], self.corners[q + 3]], 1)])

    @property
    def irregular(self) -> int:
        valence = np.bincount(self.edges.ravel(), minlength=len(self.co))
        inner = np.bincount(self.corners, minlength=len(self.co)) > 0
        inner[self.boundary.ravel()] = False
        return int((inner & (valence != 4)).sum())

    @property
    def consistent(self) -> bool:
        """No two faces use an edge in the same direction."""
        return len(np.unique(self.directed, axis=0)) == len(self.directed)

    @property
    def islands(self) -> int:
        return count_groups(len(self.co), self.edges)

    @property
    def boundary_loops(self) -> int:
        return count_groups(len(self.co), self.boundary)


def count_groups(count: int, edges: np.ndarray) -> int:
    """Connected groups among the vertices that the edges use."""
    parent = list(range(count))

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    for a, b in edges.tolist():
        parent[root(a)] = root(b)
    return len({root(i) for i in np.unique(edges).tolist()})


def area(co, tris) -> float:
    p = np.asarray(co, float)[tris]
    return float(np.linalg.norm(np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]), axis=1).sum() / 2)


def volume(co, tris) -> float:
    p = np.asarray(co, float)
    p = (p - p.mean(0))[tris]
    return float(np.einsum('ij,ij', p[:, 0], np.cross(p[:, 1], p[:, 2])) / 6)


def diagonal(co) -> float:
    return float(np.linalg.norm(np.ptp(np.asarray(co, float), axis=0)))


def stroke(kind, points, normals=UP, *, id=1, flags=0, strength=1.0, radius=0.0, size=1.0, count=None, first=None):
    """One record with its points. `count` and `first` overwrite the honest values."""
    points = np.asarray(points, '<f4').reshape(-1, 3)
    return dict(kind=kind, points=points, normals=np.broadcast_to(np.asarray(normals, '<f4'), points.shape), id=id,
                flags=flags, strength=strength, radius=radius, size=size, count=count, first=first)


def guides_bytes(strokes, *, magic=b'RPGF', version=1, header_size=32, record_size=48, reserved=0, tail=b'') -> bytes:
    records, at = b'', 0
    for s in strokes:
        n = len(s['points'])
        r = struct.pack('<3I3f2I4I', s['id'], s['kind'], s['flags'], s['strength'], s['radius'], s['size'],
                        at if s['first'] is None else s['first'], n if s['count'] is None else s['count'],
                        *[reserved] * 4)
        records += r.ljust(record_size, b'\xAA')[:record_size]
        at += n
    head = magic + struct.pack('<7I', version, 0, header_size, len(strokes), at, record_size, reserved)
    head = head.ljust(header_size, b'\xAA')[:header_size]
    arrays = [np.concatenate([s[k] for s in strokes]).astype('<f4').tobytes() if strokes else b''
              for k in ('points', 'normals')]
    return head + records + b''.join(arrays) + tail


# -- shapes, built here so that nothing depends on the addon ---------------------------------------------------------

@functools.lru_cache(maxsize=None)
def ball(n: int = 40, spherical: bool = True) -> tuple[np.ndarray, np.ndarray]:
    """Cube of n x n cells per side, as quads, blown up to a unit sphere; exactly symmetric for even n."""
    grid = np.stack(np.meshgrid(np.arange(n), np.arange(n), indexing='ij'), -1).reshape(-1, 2)
    points = []
    for axis in range(3):
        for side in (0, n):
            for corner in ((0, 0), (1, 0), (1, 1), (0, 1))[::1 if side else -1]:
                p = np.empty((n * n, 3), np.int64)
                p[:, axis] = side
                p[:, (axis + 1) % 3], p[:, (axis + 2) % 3] = (grid + corner).T
                points.append(p)
    points = np.stack(points).reshape(6, 4, -1, 3).transpose(0, 2, 1, 3).reshape(-1, 3)
    unique, index = np.unique(points, axis=0, return_inverse=True)
    co = (2 * unique - n) / n
    if spherical:
        co = np.sin(co * math.pi / 4) / math.sin(math.pi / 4)       # more even cells
        co /= np.linalg.norm(co, axis=1, keepdims=True)
    return co, index.reshape(-1, 4)


def cut(quads: np.ndarray) -> np.ndarray:
    return np.concatenate([quads[:, [0, 1, 2]], quads[:, [0, 2, 3]]])


def sphere(n: int = 40):
    co, quads = ball(n)
    return co, cut(quads)


def box(n: int = 40):
    co, quads = ball(n, False)
    return co, cut(quads)


def bumpy(n: int = 60):
    """A lumpy closed shape, exactly symmetric in x."""
    co, tris = sphere(n)
    x, y, z = np.abs(co[:, 0]), co[:, 1], co[:, 2]
    r = 1 + .08 * np.sin(3 * z + 1) + .06 * np.cos(4 * x) + .05 * np.sin(4 * y)
    return co * r[:, None], tris


def revolve(r, z, nu: int, top: bool):
    """Surface around z from a profile that starts at the south pole; `top` says whether it ends in a pole, too."""
    r, z = np.asarray(r, float), np.asarray(z, float)
    rings = slice(1, -1 if top else None)
    turn = 2 * np.pi * np.arange(nu) / nu
    co = np.stack([np.outer(r[rings], np.cos(turn)), np.outer(r[rings], np.sin(turn)),
                   np.repeat(z[rings][:, None], nu, 1)], 2).reshape(-1, 3)
    rows, i = len(co) // nu, np.arange(nu)
    k, base = (i + 1) % nu, np.arange(rows - 1)[:, None] * nu
    quads = np.stack([base + i, base + k, base + k + nu, base + i + nu], -1).reshape(-1, 4)
    tris = [cut(quads), np.stack([k, i, np.full(nu, len(co))], 1)]
    co = np.vstack([co, [(0, 0, z[0])]])
    if top:
        tris.append(np.stack([(rows - 1) * nu + i, (rows - 1) * nu + k, np.full(nu, len(co))], 1))
        co = np.vstack([co, [(0, 0, z[-1])]])
    return co, np.concatenate(tris)


def capsule():
    """Radius 0.5 around z, straight for |z| < 1.5."""
    t = np.linspace(0, np.pi / 2, 25)
    r = np.concatenate([.5 * np.sin(t), np.full(119, .5), .5 * np.cos(t)])
    z = np.concatenate([-1.5 - .5 * np.cos(t), np.linspace(-1.5, 1.5, 121)[1:-1], 1.5 + .5 * np.sin(t)])
    r[0] = r[-1] = 0
    return revolve(r, z, 120, True)


def bowl():
    """Unit sphere without the cap above z = 0.6. The rim is a circle of radius 0.8."""
    t = np.linspace(np.pi, math.acos(.6), 80)
    return revolve(np.sin(t), np.cos(t), 128, False)


def sheet(nx: int, ny: int, x=(-1., 1.), y=(-1., 1.), z=0.):
    """Flat grid of quads in the plane z, facing up."""
    gx, gy = np.meshgrid(np.linspace(*x, nx + 1), np.linspace(*y, ny + 1), indexing='ij')
    co = np.stack([gx.ravel(), gy.ravel(), np.full(gx.size, z)], 1)
    i, j = (v.ravel() for v in np.meshgrid(np.arange(nx), np.arange(ny), indexing='ij'))
    a = i * (ny + 1) + j
    return co, np.stack([a, a + ny + 1, a + ny + 2, a + 1], 1)


def join(*parts):
    """Several (co, faces) as one mesh, without welding."""
    start = np.cumsum([0] + [len(co) for co, _ in parts])
    return np.vstack([co for co, _ in parts]), np.concatenate([f + s for (_, f), s in zip(parts, start)])


def flipped(mesh):
    return mesh[0], mesh[1][:, ::-1]


SHEET = sheet(80, 80)
SHEET = SHEET[0], cut(SHEET[1])                # flat input of 2 x 2 units
GRID = sheet(40, 40)                           # flat result with quads of 0.05
GRID_QUADS = 1600                              # so that the nominal quad edge is 0.05, too


def line(angle: float = 0., length: float = 1.6, centre=(0., 0., 0.), step: float = .0125) -> np.ndarray:
    """Straight stroke in the plane, turned by `angle` degrees from the x axis."""
    t = np.linspace(-length / 2, length / 2, max(2, round(length / step) + 1))[:, None]
    a = math.radians(angle)
    return t * (math.cos(a), math.sin(a), 0) + centre


def around(radius: float, z: float = 0., n: int = 240, start: float = 0., end: float = 360., rise: float = 0.):
    """Circle or helix around z: points and outward normals. A full turn does not repeat its first point."""
    t = np.radians(np.linspace(start, end, n, endpoint=end - start < 360))
    normal = np.stack([np.cos(t), np.sin(t), 0 * t], 1)
    return normal * radius + np.stack([0 * t, 0 * t, z + rise * (t - t.mean())], 1), normal


def distance_to(points, co, tris) -> np.ndarray:
    """Distance of each point to the nearest triangle, by brute force."""
    a, b, c = (np.asarray(co, float)[tris[:, k]] for k in range(3))
    n = np.cross(b - a, c - a)
    good = np.linalg.norm(n, axis=1) > 0
    a, b, c, n = a[good], b[good], c[good], n[good]
    n /= np.linalg.norm(n, axis=1, keepdims=True)
    out = []
    for p in np.asarray(points, float):
        best, inside = np.full(len(a), np.inf), np.ones(len(a), bool)
        for u, v in ((a, b), (b, c), (c, a)):
            e, d = v - u, p - u
            inside &= np.einsum('ij,ij->i', np.cross(e, d), n) >= 0
            s = np.clip(np.einsum('ij,ij->i', d, e) / np.maximum(np.einsum('ij,ij->i', e, e), 1e-300), 0, 1)
            best = np.minimum(best, np.linalg.norm(d - s[:, None] * e, axis=1))
        best[inside] = np.abs(np.einsum('ij,ij->i', p - a, n))[inside]
        out.append(best.min())
    return np.array(out)


def surface_samples(co, tris, count: int, seed: int = 7) -> np.ndarray:
    rng, p = np.random.default_rng(seed), np.asarray(co, float)[tris]
    weight = np.linalg.norm(np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]), axis=1)
    p = p[rng.choice(len(p), count, p=weight / weight.sum())]
    r, s = np.sqrt(rng.random((count, 1))), rng.random((count, 1))
    return (1 - r) * p[:, 0] + r * (1 - s) * p[:, 1] + r * s * p[:, 2]


# -- running the engine ----------------------------------------------------------------------------------------------

def no_constant(text):
    raise ValueError(f'{text} is not JSON')


class Run:
    """What one engine process left behind."""

    def __init__(self, code, stdout: bytes, stderr: bytes, seconds: float, folder: str):
        self.code, self.stdout, self.stderr, self.seconds, self.folder = code, stdout, stderr, seconds, folder
        self.lines, self.events = stdout.split(b'\n'), []
        for text in self.lines:
            try:
                event = json.loads(text.decode('utf-8'), parse_constant=no_constant) if text[:1] == b'{' else None
            except ValueError:
                event = None                   # log text by contract section 6.2
            if isinstance(event, dict) and 'event' in event:
                self.events.append(event)

    def of(self, name: str) -> list[dict]:
        return [e for e in self.events if e['event'] == name]

    @property
    def error(self) -> str:
        return ', '.join(f"{e.get('code')} ({e.get('message')})" for e in self.of('error'))

    @property
    def what(self) -> str:
        code = f'killed by {signal.Signals(-self.code).name}' if self.code < 0 else f'exit {self.code}'
        return f'{code}, error event: {self.error or "none"}'

    @functools.cached_property
    def mesh(self) -> Mesh:
        with open(os.path.join(self.folder, 'out.rpmesh'), 'rb') as fh:
            return Mesh(fh.read())

    @functools.cached_property
    def report(self) -> dict:
        with open(os.path.join(self.folder, 'report.json'), encoding='utf-8') as fh:
            return json.load(fh, parse_constant=no_constant)

    @property
    def warnings(self) -> list[str]:
        return [w['code'] for w in self.report['warnings']]


class ContractTest(unittest.TestCase):
    """A job folder per test, and assertions that every section shares."""

    def setUp(self):
        self.folder = os.path.realpath(tempfile.mkdtemp(prefix='retopro_contract_'))
        self.addCleanup(shutil.rmtree, self.folder, True)

    def path(self, name: str) -> str:
        return os.path.join(self.folder, name)

    def write(self, name: str, data: bytes) -> str:
        with open(self.path(name), 'wb') as fh:
            fh.write(data)
        return self.path(name)

    def read(self, name: str) -> bytes:
        self.assertTrue(os.path.isfile(self.path(name)), f'{name} was not written')
        with open(self.path(name), 'rb') as fh:
            return fh.read()

    def command(self) -> list[str]:
        path = harness.engine_binary()
        if path is None:
            self.fail('there is no engine: set RETOPRO_TEST_ENGINE or build one')
        return [harness.python_executable(), '-B', path] if path.endswith('.py') else [path]

    def standard(self, **replaced) -> list[str]:
        """--input, --output and --report; None leaves one out."""
        paths = dict(input=self.path('in.rpmesh'), output=self.path('out.rpmesh'), report=self.path('report.json'))
        paths.update(replaced)
        return [text for name, path in paths.items() if path is not None for text in ('--' + name, path)]

    def start(self, args, env=None, timeout=TIMEOUT) -> Run:
        """Run to the end with exactly these arguments."""
        began = time.monotonic()
        try:
            done = subprocess.run([*self.command(), *map(str, args)], stdin=subprocess.DEVNULL, capture_output=True,
                                  timeout=timeout, env={**os.environ, **(env or {})})
        except subprocess.TimeoutExpired:
            self.fail(f'the engine did not finish in {timeout} s')
        return Run(done.returncode, done.stdout, done.stderr, time.monotonic() - began, self.folder)

    def engine(self, mesh, *options, guides=None, env=None, timeout=TIMEOUT) -> Run:
        """Run with a mesh, (co, faces) or raw bytes, and perhaps strokes, a list or raw bytes."""
        self.write('in.rpmesh', mesh if isinstance(mesh, bytes) else mesh_bytes(*mesh))
        for name in ('out.rpmesh', 'report.json'):
            if os.path.exists(self.path(name)):
                os.remove(self.path(name))
        args = self.standard()
        if guides is not None:
            args += ['--guides', self.write('guides.rpguides',
                                            guides if isinstance(guides, bytes) else guides_bytes(guides))]
        return self.start([*args, *options], env, timeout)

    def solve(self, mesh, *options, code=0, **more) -> Run:
        """Like `engine`, for a job that must succeed."""
        run = self.engine(mesh, *options, **more)
        self.assertEqual(run.code, code, run.what)
        self.read('out.rpmesh')
        self.read('report.json')
        self.assertEqual(run.mesh.check(), '')
        return run

    def measure(self, source, result, guides=None, *options, code=0) -> Run:
        """Let the engine measure a result that this test has built."""
        path = self.write('result.rpmesh', mesh_bytes(*result))
        return self.solve(source, '--measure-only', path, '--target-quads', GRID_QUADS, *options, guides=guides,
                          code=code)

    def capabilities(self) -> list[str]:
        run = self.start(['--version'])
        self.assertEqual(run.code, 0, run.what)
        return json.loads(run.stdout)['capabilities']

    def value(self, report: dict, *path):
        """A report value that must have been measured."""
        value = report
        for key in path:
            self.assertIsNotNone(value, f'{path}: null before {key!r}')
            if isinstance(value, dict):
                self.assertIn(key, value, f'the report has no {path}')
            value = value[key]
        self.assertIsNotNone(value, f'the engine did not measure {path}')
        return value

    def entry(self, run: Run, index: int = 0) -> dict:
        strokes = run.report['strokes']
        self.assertGreater(len(strokes), index, 'a stroke has no entry in the report')
        self.assertNotEqual(strokes[index]['reason'], 'unsupported', 'the engine cannot use this stroke type')
        return strokes[index]

    def assert_stream(self, run: Run) -> None:
        """The rules of contract section 6.2 that hold for every run except --version."""
        self.assertTrue(run.events, f'no events at all: {run.what}')
        self.assertEqual(run.events[0]['event'], 'start', 'the first event is not start')
        self.assertEqual(len(run.of('start')), 1)
        self.assertEqual(run.stdout[-1:], b'\n', 'the last line has no newline')
        run.stdout.decode('utf-8')
        for text in run.lines:
            if text[:1] == b'{':
                json.loads(text, parse_constant=no_constant)
        for event in run.events:
            if 'message' in event:
                self.assertIsInstance(event['message'], str)
                self.assertLessEqual(len(event['message']), 60, event)
        last = 'done' if run.code in (0, 5) else 'error'
        self.assertEqual([e['event'] for e in run.events if e['event'] in ('done', 'error')], [last])
        self.assertEqual(run.events[-1]['event'], last, 'events follow the last one')

    def assert_failed(self, run: Run, exit_code: int, *codes: str) -> None:
        """A proper failure: exit code, one error event with one of these codes, no result (C6.2, C7.4, C8)."""
        self.assertEqual(run.code, exit_code, run.what)
        self.assert_stream(run)
        error = run.of('error')[0]
        self.assertIn(error['code'], codes, run.what)
        self.assertEqual(error['exit'], exit_code)
        self.assertTrue(error['message'])
        self.assert_no_result()

    def assert_no_result(self) -> None:
        left = {n for n in os.listdir(self.folder) if n in ('out.rpmesh', 'report.json')}
        self.assertFalse(left, 'a failed job left a result')

    def assert_near(self, value, wanted, tolerance, what='') -> None:
        self.assertLessEqual(abs(value - wanted), tolerance, f'{what}: {value} instead of {wanted}')


def cases(cls, name: str, check, table: dict) -> None:
    """One test per row, so that each rule fails on its own. `check(self, value)` does the work."""
    for row, (text, value) in table.items():
        def test(self, value=value):
            check(self, value)
        test.__doc__ = text
        test.__name__ = f'test_{name}_{row}'
        test.__qualname__ = f'{cls.__name__}.{test.__name__}'
        setattr(cls, test.__name__, test)


# == what every engine must do =======================================================================================

class ProtocolFormats(ContractTest):
    TRIANGLE = [(0, 0, 0), (1, 0, 0), (0, 1, 0)], [(0, 1, 2)]

    def test_mesh_vector(self):
        """C4, test vector: one triangle is these 120 bytes."""
        wanted = bytes.fromhex('52504D46 01000000 00000000 40000000 0300000000000000 0100000000000000 0300000000000000'
                               + '00' * 24 + '00000000' * 3 + '0000803F' + '00000000' * 3 + '0000803F' + '00000000'
                               + '00000000 03000000' + '00000000 01000000 02000000')
        self.assertEqual(len(wanted), 120)
        self.assertEqual(mesh_bytes(*self.TRIANGLE), wanted)

    def test_guides_vector(self):
        """C5: one stroke of two points is 128 bytes, laid out as in the two tables."""
        data = guides_bytes([stroke(DENSITY, [(1, 2, 3), (4, 5, 6)], id=7, flags=MIRRORED, strength=.5, radius=.25,
                                    size=2)])
        self.assertEqual(len(data), 128)
        self.assertEqual(data[:4], b'RPGF')
        self.assertEqual(struct.unpack_from('<7I', data, 4), (1, 0, 32, 1, 2, 48, 0))
        self.assertEqual(struct.unpack_from('<3I3f6I', data, 32), (7, 2, 4, .5, .25, 2, 0, 2, 0, 0, 0, 0))
        self.assertEqual(struct.unpack_from('<12f', data, 80), (1, 2, 3, 4, 5, 6, 0, 0, 1, 0, 0, 1))

    def test_agrees_with_the_addon(self):
        """C4 and C5: core/exchange.py writes the same bytes and reads ours."""
        exchange = assets.core_module('exchange')
        co, tris = sphere(4)
        exchange.write_mesh(self.path('theirs'), co, tris.ravel(), np.arange(len(tris) + 1) * 3)
        ours = mesh_bytes(co, tris)
        self.assertEqual(self.read('theirs'), ours)
        got, corners, offsets = exchange.read_mesh(self.write('ours', ours))
        np.testing.assert_array_equal(got, co.astype('f4'))
        np.testing.assert_array_equal(corners, tris.ravel())
        np.testing.assert_array_equal(offsets, np.arange(len(tris) + 1) * 3)

        points, normals = around(.5, n=9)
        ours = guides_bytes([stroke(LOOP, points, normals, id=3, flags=CLOSED | IN_EDGES, radius=5),
                             stroke(DENSITY, points[:4], normals[:4], id=9, flags=MIRRORED, strength=.5, radius=.2,
                                    size=.35)])
        strokes = exchange.read_guides(self.write('ours', ours))
        self.assertEqual([(s.id, s.kind, s.closed, s.mirrored, s.radius_in_edges, len(s.points)) for s in strokes],
                         [(3, 'LOOP', True, False, True, 9), (9, 'DENSITY', False, True, False, 4)])
        exchange.write_guides(self.path('theirs'), strokes)
        self.assertEqual(self.read('theirs'), ours)

    def test_vector_is_accepted(self):
        """C4: the test vector is well-formed, so whatever becomes of it, it is not a rejected input."""
        run = self.engine(mesh_bytes(*self.TRIANGLE), '--target-quads', 50)
        self.assertIn(run.code, (0, 1, 5), run.what)
        self.assert_stream(run)

    def test_longer_header_and_tail(self):
        """C4: a reader skips to header_size and ignores bytes after the last array."""
        plain = self.solve(sphere(16), '--target-quads', 300)
        wanted = self.read('out.rpmesh')
        self.solve(mesh_bytes(*sphere(16), header_size=128, tail=b'\xFF' * 33), '--target-quads', 300)
        self.assertEqual(self.read('out.rpmesh'), wanted)
        self.assertGreater(len(plain.mesh.sizes), 0)


class ProtocolVersion(ContractTest):
    def test_version(self):
        """C6.1 and C6.2: --version prints one JSON line, no events, and exits 0."""
        run = self.start(['--version'])
        self.assertEqual(run.code, 0, run.what)
        self.assertEqual(run.events, [])
        self.assertEqual(run.stdout.count(b'\n'), 1)
        data = json.loads(run.stdout)
        self.assertEqual((data['tool'], data['protocol']), ('retopro-engine', 1))
        self.assertRegex(data['version'], r'^\d+\.\d+\.\d+')
        self.assertLessEqual(set(data['capabilities']), CAPABILITIES)

    def test_start_says_the_same(self):
        """C6.2: `start` repeats tool, version, protocol and capabilities, and tells the pid."""
        version = json.loads(self.start(['--version']).stdout)
        process = subprocess.Popen(self.command(), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        event = json.loads(process.communicate(timeout=TIMEOUT)[0].splitlines()[0])
        self.assertEqual(event['event'], 'start')
        self.assertEqual({k: event[k] for k in version}, version)
        self.assertEqual(event['pid'], process.pid)


class ProtocolCommandLine(ContractTest):
    def reject(self, args):
        self.write('in.rpmesh', mesh_bytes(*sphere(8)))
        self.assert_failed(self.start(args(self) if callable(args) else [*self.standard(), *args]), 2, 'usage')

    def accept(self, args):
        """Without an input file a legal command line gets as far as `read_failed`, without a slow solve."""
        self.assert_failed(self.start([*self.standard(), *args]), 4, 'read_failed')

    def test_decimal_point_in_every_locale(self):
        """C6.1 and C7: numbers have a decimal point, on the command line and in the report."""
        env = dict(LC_ALL='de_DE.UTF-8', LANG='de_DE.UTF-8', LC_NUMERIC='de_DE.UTF-8')
        run = self.solve(sphere(16), '--target-quads', 300, '--min-coverage', '0.25', env=env)
        self.assertEqual(run.report['coverage']['threshold'], .25)
        self.assert_stream(run)

    def test_order_of_options_does_not_matter(self):
        """C6.1: options come in any order."""
        self.write('in.rpmesh', mesh_bytes(*sphere(16)))
        run = self.start(['--target-quads', '300', *self.standard()[::-1][1::-1], *self.standard(report=None)])
        self.assertEqual(run.code, 0, run.what)

    def test_spaces_and_other_alphabets_in_paths(self):
        """C2: paths may contain spaces and non-ASCII characters."""
        self.folder = os.path.join(self.folder, 'mein Ordner \u00e4\u00f6 \u30e2\u30c7\u30eb')
        os.mkdir(self.folder)
        run = self.solve(sphere(16), '--target-quads', 300)
        self.assert_stream(run)


cases(ProtocolCommandLine, 'usage', ProtocolCommandLine.reject, {
    'nothing': ('C6.2: `start` comes even before a usage error.', lambda self: []),
    'no_input': ('C6.1: --input is required.', lambda self: self.standard(input=None)),
    'no_output': ('C6.1: --output is required.', lambda self: self.standard(output=None)),
    'no_report': ('C6.1: --report is required.', lambda self: self.standard(report=None)),
    'unknown_option': ('C6.1: unknown options are usage errors.', ['--frobnicate', '1']),
    'positional': ('C6.1: so is a bare word.', ['mesh']),
    'missing_value': ('C6.1: every option takes a value.', ['--target-quads']),
    'equals_sign': ('C6.1: the value is a separate argument.', ['--target-quads=500']),
    'not_a_number': ('C6.1: values are numbers.', ['--adaptivity', 'high']),
    'half_a_number': ('C6.1: the whole value is a number.', ['--target-quads', '500x']),
    'comma': ('C6.1: numbers use a decimal point.', ['--adaptivity', '0,5']),
    'nan': ('C6.1: NaN is in no range.', ['--adaptivity', 'nan']),
    'infinite': ('C6.1: infinity is in no range.', ['--sharp-angle', 'inf']),
    'dump_dir': ('C6.1: --dump-dir is an existing directory.',
                 lambda self: [*self.standard(), '--dump-dir', self.path('missing')]),
    'plane_of_three': ('C6.1: the plane has four numbers.', ['--symmetry-plane', '1,0,0']),
    'plane_of_five': ('C6.1: the plane has four numbers.', ['--symmetry-plane', '1,0,0,0,0']),
    'plane_without_normal': ('C11: the normal has unit length.', ['--symmetry-plane', '0,0,0,0']),
    'plane_nan': ('C6.1: the plane is made of numbers.', ['--symmetry-plane', '1,0,0,nan'])})

RANGES = {'target-quads': (50, 1000000, 49, 1000001), 'adaptivity': (0, 1, -.01, 1.01),
          'anisotropy': (0, 1, -.01, 1.01), 'sharp-angle': (0, 180, -1, 180.5), 'guide-strength': (0, 1, -.01, 1.01),
          'keep-openings': (0, 1, -1, 2), 'fit-tolerance': (.01, .5, .009, .51), 'fit-iterations': (1, 8, 0, 9),
          'min-coverage': (0, 1, -.01, 1.01), 'threads': (0, 256, -1, 257)}
for option, (lowest, highest, below, above) in RANGES.items():
    row, text = option.replace('-', '_'), f'C6.1: the range of --{option} is {lowest} to {highest}'
    cases(ProtocolCommandLine, 'usage', ProtocolCommandLine.reject, {
        row + '_below': (text + '.', ['--' + option, below]), row + '_above': (text + '.', ['--' + option, above])})
    cases(ProtocolCommandLine, 'legal', ProtocolCommandLine.accept, {
        row + '_lowest': (text + ', inclusive.', ['--' + option, lowest]),
        row + '_highest': (text + ', inclusive.', ['--' + option, highest])})
cases(ProtocolCommandLine, 'legal', ProtocolCommandLine.accept, {
    'plane': ('C6.1: a plane in world space.', ['--symmetry-plane', '0.6,0.0,-0.8,2.5'])})


class ProtocolMeshFile(ContractTest):
    def reject(self, wanted):
        data, *codes = wanted
        self.assert_failed(self.engine(data() if callable(data) else data), 3, *codes)


_CO, _TRIS = sphere(6)
_N, _F = len(_CO), len(_TRIS)
_GOOD = mesh_bytes(_CO, _TRIS)


def _with(**fields) -> bytes:
    return mesh_bytes(_CO, _TRIS, **fields)


def _offsets(index: int, value: int) -> bytes:
    offsets = np.arange(_F + 1) * 3
    offsets[index] = value
    return _with(offsets=offsets)


def _corner(value: int) -> bytes:
    tris = _TRIS.copy()
    tris[5, 1] = value
    return mesh_bytes(_CO, tris)


def _coordinate(value: float, *extra) -> bytes:
    co = np.vstack([_CO, *extra])
    co[-1, 1] = value
    return mesh_bytes(co, _TRIS)


cases(ProtocolMeshFile, 'reject', ProtocolMeshFile.reject, {
    'empty_file': ('C4: too short. C7.4: content is never a read error.', (b'', 'bad_mesh')),
    'magic': ('C4: wrong magic.', (_with(magic=b'RPGF'), 'bad_mesh')),
    'version_0': ('C4: a version other than 1.', (_with(version=0), 'bad_mesh')),
    'version_2': ('C4: a version other than 1.', (_with(version=2), 'bad_mesh')),
    'header_size': ('C4: header_size below 64.', (_with(header_size=60), 'bad_mesh')),
    'header_size_0': ('C4: header_size below 64.', (_with(header_size=0), 'bad_mesh')),
    'header_only_half': ('C4: a file that is too short.', (_GOOD[:40], 'bad_mesh')),
    'one_byte_short': ('C4: a file that is too short.', (_GOOD[:-1], 'bad_mesh')),
    'arrays_missing': ('C4: a file that is too short.', (_GOOD[:64], 'bad_mesh')),
    'nv_2_31': ('C4: counts of 2^31 or more.', (_with(nv=2 ** 31), 'bad_mesh')),
    'nf_2_31': ('C4: counts of 2^31 or more.', (_with(nf=2 ** 31), 'bad_mesh')),
    'nc_2_31': ('C4: counts of 2^31 or more.', (_with(nc=2 ** 31), 'bad_mesh')),
    'nv_overflow': ('C4: 12 * nv must not wrap around 2^64.', (_with(nv=2 ** 62 + _N), 'bad_mesh')),
    'nf_overflow': ('C4: nf + 1 must not wrap around 2^64.', (_with(nf=2 ** 64 - 1), 'bad_mesh')),
    'offsets_start': ('C4: offsets that do not start at 0.', (_offsets(0, 1), 'bad_mesh')),
    'offsets_decrease': ('C4: offsets that decrease.', (_offsets(9, 3), 'bad_mesh')),
    'offsets_end_early': ('C4: offsets that do not end at nc.', (_offsets(-1, 3 * _F - 1), 'bad_mesh')),
    'offsets_end_late': ('C4: offsets that do not end at nc.', (_offsets(-1, 3 * _F + 1), 'bad_mesh')),
    'no_faces': ('C7.4: no usable triangle.', (mesh_bytes(_CO, []), 'no_faces')),
    'nothing_at_all': ('C7.4: no usable triangle.', (mesh_bytes([], []), 'no_faces')),
    'quad': ('C7.4: a face without exactly 3 corners.', (mesh_bytes(_CO, [*_TRIS.tolist(), [0, 1, 2, 3]]),
                                                         'not_triangles')),
    'two_corners': ('C7.4: a face without exactly 3 corners.', (mesh_bytes(_CO, [*_TRIS.tolist(), [0, 1]]),
                                                                'not_triangles')),
    'index_nv': ('C7.4: corner index out of range.', (_corner(_N), 'bad_index')),
    'index_max': ('C7.4: corner index out of range.', (_corner(2 ** 32 - 1), 'bad_index')),
    'nan': ('C7.4: NaN coordinate.', (_coordinate(math.nan), 'non_finite')),
    'infinite': ('C7.4: infinite coordinate.', (_coordinate(math.inf), 'non_finite')),
    'nan_in_a_loose_vertex': ('C7.4: NaN coordinate, whoever uses it.', (_coordinate(math.nan, [(0, 0, 0)]),
                                                                        'non_finite')),
    'flat_triangles': ('C7.4: a surface without area. Both codes describe it.',
                       (mesh_bytes([(0, 0, 0), (1, 0, 0), (2, 0, 0), (3, 0, 0)], [(0, 1, 2), (1, 2, 3)]),
                        'zero_area', 'no_faces')),
    'one_point': ('C7.4: a surface without area. Both codes describe it.',
                  (mesh_bytes([(1, 1, 1)] * 4, [(0, 1, 2), (1, 2, 3)]), 'zero_area', 'no_faces'))})


class ProtocolFiles(ContractTest):
    def test_missing_input(self):
        """C7.4: a file that cannot be opened is `read_failed`, exit 4."""
        self.assert_failed(self.start(self.standard()), 4, 'read_failed')

    def test_directory_as_input(self):
        """C7.4: a file that cannot be read is `read_failed`, exit 4."""
        self.assert_failed(self.start(self.standard(input=self.folder)), 4, 'read_failed')

    def test_output_folder_missing(self):
        """C7.4: a file that cannot be written is `write_failed`, exit 4."""
        self.write('in.rpmesh', mesh_bytes(*sphere(16)))
        run = self.start([*self.standard(output=self.path('missing/out.rpmesh')), '--target-quads', 300])
        self.assert_failed(run, 4, 'write_failed')

    def test_replaces_old_files(self):
        """C2: results replace existing files, stale .part files do no harm and none is left."""
        self.solve(sphere(16), '--target-quads', 300)
        wanted = self.read('out.rpmesh')
        for name in ('out.rpmesh', 'report.json', 'out.rpmesh.part', 'report.json.part'):
            self.write(name, b'old' * 200000)
        run = self.start([*self.standard(), '--target-quads', 300])
        self.assertEqual(run.code, 0, run.what)
        self.assertEqual(self.read('out.rpmesh'), wanted)
        self.assertEqual(run.report['schema'], 1)
        self.assertEqual(sorted(os.listdir(self.folder)), ['in.rpmesh', 'out.rpmesh', 'report.json'])

    def test_input_is_only_read(self):
        """C1: input files stay as they are."""
        self.solve(sphere(16), '--target-quads', 300, guides=[stroke(FLOW, *around(1, end=90))])
        self.assertEqual(self.read('in.rpmesh'), mesh_bytes(*sphere(16)))
        self.assertEqual(self.read('guides.rpguides'), guides_bytes([stroke(FLOW, *around(1, end=90))]))


INT, NUM, TEXT, FLAG = (int,), (int, float), (str,), (bool,)
SCHEMA = {
    'input': dict.fromkeys('''vertices triangles used_triangles welded_vertices removed_degenerate removed_duplicate
        reoriented nonmanifold_edges islands islands_skipped boundary_loops'''.split(), INT) | dict(
            area=NUM, diagonal=NUM),
    'output': dict.fromkeys('''vertices faces quads tris irregular_vertices boundary_edges boundary_loops
        new_boundary_loops nonmanifold_edges islands split_ngons'''.split(), INT) | dict(quad_ratio=NUM, area=NUM, median_edge=NUM),
    'fit': dict(target=INT, achieved=INT, error=NUM, within_tolerance=FLAG, solves=(list,)),
    'coverage': dict(ratio=NUM, threshold=NUM, lost_islands=(list,), lost_patches=(list,)),
    'symmetry': dict(requested=FLAG, applied=FLAG, asymmetry=NUM)}
STROKE = dict(index=INT, id=INT, type=TEXT, mirrored=FLAG, status=TEXT, reason=TEXT, length=NUM, length_in_edges=NUM,
              flow_error_deg=NUM, loop_coverage=NUM, size_requested=NUM, size_achieved=NUM)
LISTS = {('fit', 'solves'): dict(working_triangles=INT, scaling=NUM, faces=INT),
         ('coverage', 'lost_islands'): dict(center=(list,), area_ratio=NUM, coverage=NUM),
         ('coverage', 'lost_patches'): dict(center=(list,), area_ratio=NUM)}


class ReportTest(ContractTest):
    def assert_fields(self, data, fields, where, nulls):
        self.assertIsInstance(data, dict, where)
        self.assertEqual(sorted(set(fields) - set(data)), [], f'{where}: fields are missing')
        for name, types in fields.items():
            value = data[name]
            if value is None:
                self.assertTrue(nulls, f'{where}.{name} is null')
                continue
            self.assertTrue(isinstance(value, types) and (types is FLAG or not isinstance(value, bool)),
                            f'{where}.{name} is {value!r}')

    def assert_schema(self, run: Run, strokes: int, nulls: bool = True) -> None:
        """Every field of contract section 7. `nulls`: null is allowed where section 6.1 allows it."""
        report = run.report
        self.assert_fields(report, dict(schema=INT, tool=TEXT, version=TEXT, status=TEXT, warnings=(list,),
                                        seconds=NUM), 'report', False)
        self.assertEqual((report['schema'], report['tool']), (1, 'retopro-engine'))
        self.assertEqual(report['status'], {0: 'ok', 5: 'incomplete'}[run.code])
        self.assertGreaterEqual(report['seconds'], 0)
        for warning in report['warnings']:
            self.assert_fields(warning, dict(code=TEXT, message=TEXT), 'warning', False)
            self.assertIn(warning['code'], WARNINGS)
        for name, fields in SCHEMA.items():
            self.assertIn(name, report)
            self.assert_fields(report[name], fields, name, nulls and name not in ('input', 'output'))
        for (outer, inner), fields in LISTS.items():
            for item in report[outer][inner] or ():
                self.assert_fields(item, fields, inner, nulls)
                if 'center' in fields:
                    self.assertEqual(len(item['center']), 3)
            self.assertLessEqual(len(report[outer][inner] or ()), 20)
        self.assertEqual([s['index'] for s in report['strokes']], list(range(strokes)), 'one entry per record')
        for entry in report['strokes']:
            self.assert_fields(entry, STROKE, 'stroke', True)
            self.assertIn(entry['status'], ('followed', 'partly', 'not_followed', 'ignored'))
            self.assertIn(entry['reason'], {''} if entry['status'] == 'followed' else REASONS)


class ProtocolReport(ReportTest):
    def test_schema(self):
        """C7.1 and C7.2: every field is there with the right type; null only where C6.1 allows it."""
        run = self.solve(bumpy(30), '--target-quads', 1000)
        self.assert_schema(run, 0)
        self.assertEqual(run.report['strokes'], [])

    def test_version_matches(self):
        """C7.1: tool and version are those of the `start` event."""
        run = self.solve(sphere(16), '--target-quads', 300)
        self.assertEqual({k: run.report[k] for k in ('tool', 'version')},
                         {k: run.events[0][k] for k in ('tool', 'version')})

    def test_one_entry_per_record(self):
        """C5 and C7.2: strokes are in file order, with the ids and flags of the file; ids may repeat."""
        points, normals = around(1, end=90)
        full = around(1)
        run = self.solve(sphere(30), '--target-quads', 1000, guides=[
            stroke(LOOP, *full, id=40, flags=CLOSED | IN_EDGES, radius=5),
            stroke(FLOW, points, normals, id=7, flags=IN_EDGES, radius=5),
            stroke(FLOW, points * (-1, 1, 1), normals * (-1, 1, 1), id=7, flags=IN_EDGES | MIRRORED, radius=5),
            stroke(DENSITY, points, normals, id=4000000000, radius=.3, size=.5)])
        self.assert_schema(run, 4)
        self.assertEqual([(s['id'], s['type'], s['mirrored']) for s in run.report['strokes']],
                         [(40, 'loop', False), (7, 'flow', False), (7, 'flow', True), (4000000000, 'density', False)])

    def test_input_numbers(self):
        """C7.2: counts, area and diagonal of a clean input, in world units."""
        co, tris = join(bumpy(20), (sphere(10)[0] * .5 + (4, 0, 0), sphere(10)[1]))
        got = self.solve((co, tris), '--target-quads', 1000).report['input']
        self.assertEqual({k: got[k] for k in ('vertices', 'triangles', 'used_triangles', 'removed_degenerate',
                                              'nonmanifold_edges', 'islands', 'boundary_loops')},
                         dict(vertices=len(co), triangles=len(tris), used_triangles=len(tris), removed_degenerate=0,
                              nonmanifold_edges=0, islands=2, boundary_loops=0))
        self.assert_near(got['area'], area(co, tris), 1e-3 * area(co, tris), 'area')
        self.assert_near(got['diagonal'], diagonal(co), 1e-3 * diagonal(co), 'diagonal')

    def test_output_numbers(self):
        """C7.2: the report describes the mesh in the output file."""
        run = self.solve(bumpy(30), '--target-quads', 1500)
        mesh, got = run.mesh, run.report['output']
        quads = int((mesh.sizes == 4).sum())
        self.assertEqual(got, got | dict(
            vertices=len(mesh.co), faces=len(mesh.sizes), quads=quads, tris=len(mesh.sizes) - quads,
            irregular_vertices=mesh.irregular, boundary_edges=len(mesh.boundary), boundary_loops=mesh.boundary_loops,
            nonmanifold_edges=mesh.nonmanifold, islands=mesh.islands))
        self.assert_near(got['quad_ratio'], quads / len(mesh.sizes), 1e-4, 'quad_ratio')
        self.assert_near(got['median_edge'], mesh.median_edge, 1e-3 * mesh.median_edge, 'median_edge')
        self.assert_near(got['area'], area(mesh.co, mesh.tris), .01 * got['area'], 'area')

    def test_fit_numbers(self):
        """C7.2: achieved is the face count of the file, error is achieved / target - 1. C6.1: the solve limit."""
        run = self.solve(bumpy(30), '--target-quads', 1500, '--fit-tolerance', .05, '--fit-iterations', 3)
        fit, faces = run.report['fit'], len(run.mesh.sizes)
        self.assertEqual((fit['target'], fit['achieved']), (1500, faces))
        self.assert_near(fit['error'], faces / 1500 - 1, 1e-3, 'error')
        self.assertEqual(fit['within_tolerance'], abs(faces / 1500 - 1) <= .05)
        self.assertIn(len(fit['solves']), (1, 2, 3))
        self.assertEqual('count_off_target' in run.warnings, abs(faces / 1500 - 1) > .15)

    def test_missing_capabilities_are_announced(self):
        """C6.1: an engine without a capability still runs, warns, and calls such strokes ignored."""
        able = self.capabilities()
        points, normals = around(.7, -.71, end=90)
        normals = points / np.linalg.norm(points, axis=1, keepdims=True)
        strokes = [stroke(FLOW, points, normals), stroke(LOOP, points, normals), stroke(DENSITY, points, normals,
                                                                                       radius=.2, size=.5)]
        run = self.solve(bowl(), '--target-quads', 1000, '--symmetry-plane', '1,0,0,0', guides=strokes)
        warned = set(run.warnings)
        self.assertEqual('symmetry_unsupported' in warned, 'symmetry' not in able)
        self.assertEqual('keep_openings_unsupported' in warned, 'keep_openings' not in able)
        self.assertEqual('guides_unsupported' in warned, not {'flow', 'loop', 'density'} <= set(able))
        self.assertEqual(len(run.report['strokes']), 3)
        for name, entry in zip(TYPE_NAMES, run.report['strokes']):
            self.assertEqual((entry['status'], entry['reason']) == ('ignored', 'unsupported'), name not in able, entry)
        closed = self.solve(sphere(16), '--target-quads', 300)
        self.assertFalse([w for w in closed.warnings if w.endswith('_unsupported')], 'nothing was asked for')


class ProtocolEvents(ContractTest):
    def test_stream(self):
        """C6.2: start, progress that never decreases from 0 to 1, and done as the last event."""
        run = self.solve(bumpy(30), '--target-quads', 1000)
        self.assert_stream(run)
        values = [e['progress'] for e in run.of('progress')]
        self.assertGreater(len(values), 2)
        self.assertEqual(values, sorted(values), 'progress decreases')
        self.assertTrue(0 <= values[0] and values[-1] <= 1)
        self.assertTrue(all(e['message'] for e in run.of('progress')))
        done = run.events[-1]
        self.assertEqual((done['progress'], done['status']), (1, 'ok'))
        self.assertNotIn(b'"event"', run.stderr)

    def test_warnings_are_repeated(self):
        """C6.2: every warning event is in the report, and the other way round."""
        run = self.solve(bowl(), '--target-quads', 1000, '--symmetry-plane', '0,1,0,0.4',
                         guides=[stroke(SEAM, *around(1, end=90))])
        self.assert_stream(run)
        self.assertEqual([(e['code'], e['message']) for e in run.of('warning')],
                         [(w['code'], w['message']) for w in run.report['warnings']])

    def test_exit_and_status_agree(self):
        """C8: exit 5 is `incomplete` in `done` and in the report, exit 0 is `ok`; both write the files."""
        run = self.engine(bumpy(30), '--target-quads', 60, '--min-coverage', 1)
        self.assertIn(run.code, (0, 5), run.what)
        self.assert_stream(run)
        status = {0: 'ok', 5: 'incomplete'}[run.code]
        self.assertEqual((run.events[-1]['status'], run.report['status']), (status, status))
        self.assertEqual(run.mesh.check(), '')


class ProtocolLifetime(ContractTest):
    """Jobs that are long enough to be interrupted: 800000 triangles, or the slow mode of the fake engine."""

    def begin(self) -> subprocess.Popen:
        self.write('in.rpmesh', self.big())
        env = {**os.environ, 'RETOPRO_FAKE_MODE': 'slow', 'RETOPRO_FAKE_SECONDS': '8'}
        process = subprocess.Popen([*self.command(), *self.standard(), '--target-quads', '50000'],
                                   stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env)
        self.addCleanup(process.stdout.close)
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        return process

    @staticmethod
    @functools.lru_cache(maxsize=1)
    def big() -> bytes:
        return mesh_bytes(*sphere(260))

    def until(self, process, reached) -> dict:
        for text in process.stdout:
            event = json.loads(text) if text[:1] == b'{' else {}
            if reached(event):
                return event
        self.fail('the engine ended too early')

    def cancel(self, wanted):
        action, progress = wanted
        process = self.begin()
        self.until(process, lambda e: e.get('event') == 'progress' and e['progress'] >= progress)
        self.assertIsNone(process.poll(), 'the job ended before it could be cancelled')
        getattr(process, action)()
        code = process.wait(10)
        if os.name == 'posix':
            self.assertEqual(code, -(signal.SIGTERM if action == 'terminate' else signal.SIGKILL))
        self.assertLessEqual(set(os.listdir(self.folder)), {'in.rpmesh', 'out.rpmesh.part', 'report.json.part'})

    def test_lines_are_flushed(self):
        """C6.2: every line is flushed, so `start` and progress arrive while the job runs."""
        process = self.begin()
        self.assertEqual(self.until(process, lambda e: True)['event'], 'start')
        self.until(process, lambda e: e.get('event') == 'progress')
        self.assertIsNone(process.poll(), 'the first events came only at the end')

    def test_files_are_there_at_done(self):
        """C6.2: `done` comes after all files are in place. C6.2: about 20 repeated messages per second."""
        process, began, events = self.begin(), time.monotonic(), []
        self.until(process, lambda e: events.append(e) or e.get('event') == 'done')
        self.read('out.rpmesh')
        self.assertEqual(json.loads(self.read('report.json'))['status'], 'ok')
        seconds = time.monotonic() - began
        self.assertEqual(process.wait(10), 0)
        messages = [e['message'] for e in events if e.get('event') == 'progress']
        repeated = sum(a == b for a, b in zip(messages, messages[1:]))
        self.assertLessEqual(repeated, 25 * seconds + 5)

    def test_reader_goes_away(self):
        """C9: when nobody reads stdout any more, the engine ends at once and writes no result."""
        process = self.begin()
        self.until(process, lambda e: e.get('event') == 'start')
        process.stdout.close()
        code = process.wait(30)
        self.assertIn(code, (4, -getattr(signal, 'SIGPIPE', 4)))
        self.assertLessEqual(set(os.listdir(self.folder)), {'in.rpmesh', 'out.rpmesh.part', 'report.json.part'})


cases(ProtocolLifetime, 'cancel', ProtocolLifetime.cancel, {
    'early': ('C9: cancel is SIGTERM, without a handler; at most .part files are left.', ('terminate', 0)),
    'later': ('C9: the same in the middle of the work.', ('terminate', .3)),
    'kill': ('C9: kill() ends what terminate() did not.', ('kill', .3))})


class ProtocolDeterminism(ContractTest):
    def assert_same(self, *variants, guides=None):
        results = []
        for options, env in variants:
            self.solve(bumpy(40), '--target-quads', 1500, *options, env=env, guides=guides)
            results.append(self.read('out.rpmesh'))
        self.assertEqual([r == results[0] for r in results], [True] * len(results), 'the output files differ')

    def test_repeated_runs(self):
        """C12: the same job gives the same bytes."""
        self.assert_same(*[((), None)] * 4)

    def test_thread_counts(self):
        """C12: for any --threads value."""
        self.assert_same(*[(('--threads', n), None) for n in (0, 1, 2, 7, 64)])

    def test_accelerate_variable(self):
        """C12: the engine sets VECLIB_MAXIMUM_THREADS itself, whatever it inherits."""
        self.assert_same(((), {'VECLIB_MAXIMUM_THREADS': '1'}), ((), {'VECLIB_MAXIMUM_THREADS': '8'}))

    def test_log_variable(self):
        """C12: RETOPRO_ENGINE_LOG only changes stderr."""
        self.assert_same(((), None), ((), {'RETOPRO_ENGINE_LOG': '1'}))

    def test_with_guides(self):
        """C12: with strokes, too."""
        points, normals = around(1, end=120)
        strokes = [stroke(FLOW, points, normals), stroke(DENSITY, points * -1, normals * -1, radius=.3, size=.5)]
        self.assert_same(((), None), ((), None), (('--threads', 1), None), guides=strokes)


# == what the finished engine must do ================================================================================

class EngineCapabilities(ReportTest):
    def test_all_capabilities(self):
        """C6.1: the finished engine lists all six."""
        self.assertEqual(set(self.capabilities()), CAPABILITIES)

    def test_core_is_named(self):
        """C1, C6.1, C6.2, C7.1: `core` is organic, hard or custom; --version, `start` and the report agree, and the
        tool name is `retopro-engine` whichever core it is. RETOPRO_TEST_CORE is the core that the runner expects."""
        version = json.loads(self.start(['--version']).stdout)
        self.assertIn(version.get('core'), ('organic', 'hard', 'custom'))
        self.assertEqual(version['tool'], 'retopro-engine')
        expected = os.environ.get('RETOPRO_TEST_CORE')
        if expected:
            self.assertEqual(version['core'], expected)
        run = self.solve(sphere(16), '--target-quads', 300)
        self.assertEqual((run.events[0].get('core'), run.report.get('core')), (version['core'], version['core']))

    def test_everything_is_measured(self):
        """C7.2: no null outside of the stroke fields that do not apply."""
        ring = stroke(LOOP, *around(.5, .4), flags=CLOSED | IN_EDGES, radius=5)
        paint = stroke(DENSITY, *around(.5, -.9, start=-60, end=60), radius=.2, size=.5)
        run = self.solve(capsule(), '--target-quads', 3000, '--symmetry-plane', '1,0,0,0', guides=[ring, paint])
        self.assert_schema(run, 2, nulls=False)
        loop, density = run.report['strokes']
        for name in ('length', 'length_in_edges', 'flow_error_deg', 'loop_coverage'):
            self.assertIsNotNone(loop[name], name)
        for name in ('length', 'length_in_edges', 'size_requested', 'size_achieved'):
            self.assertIsNotNone(density[name], name)
        self.assertEqual((loop['size_requested'], loop['size_achieved']), (None, None))

    def test_report_that_cannot_be_written(self):
        """C8: exit 4 leaves neither output nor report, also when only the report cannot be written."""
        self.write('in.rpmesh', mesh_bytes(*sphere(16)))
        run = self.start([*self.standard(report=self.path('missing/report.json')), '--target-quads', 300])
        self.assert_failed(run, 4, 'write_failed')

    def test_dump_dir(self):
        """C6.1: --dump-dir writes working.obj and raw.obj."""
        os.mkdir(self.path('dump'))
        self.solve(sphere(16), '--target-quads', 300, '--dump-dir', self.path('dump'))
        self.assertEqual(sorted(os.listdir(self.path('dump'))), ['raw.obj', 'working.obj'])


class ProtocolGuidesFile(ContractTest):
    def reject(self, data):
        self.assert_failed(self.engine(sphere(16), '--target-quads', 300, guides=data), 3, 'bad_guides')

    def test_missing_file(self):
        """C7.4: guides that cannot be opened are `read_failed`, exit 4."""
        self.write('in.rpmesh', mesh_bytes(*sphere(16)))
        run = self.start([*self.standard(), '--guides', self.path('missing.rpguides')])
        self.assert_failed(run, 4, 'read_failed')


class EngineGuidesFile(ContractTest):
    """C5. The strokes lie on the flat sheet; a file that is accepted is only measured, which is quick."""

    def accept(self, data):
        run = self.measure(SHEET, GRID, data)
        self.assertEqual([s['status'] for s in run.report['strokes']], ['followed'])

    def test_seam(self):
        """C5: a SEAM record is skipped with `seam_ignored`, and the index still counts it."""
        run = self.measure(SHEET, GRID, [stroke(SEAM, line(), id=5), stroke(FLOW, line(), id=6)])
        self.assertIn('seam_ignored', run.warnings)
        self.assertEqual([(s['index'], s['id']) for s in run.report['strokes']], [(0, 5), (1, 6)])
        self.assertEqual([s['status'] for s in run.report['strokes']], ['ignored', 'followed'])

    def test_no_strokes(self):
        """C5: nothing forbids a file without strokes."""
        self.assertEqual(self.measure(SHEET, GRID, []).report['strokes'], [])


_LINE = line()


def _one(**fields) -> bytes:
    return guides_bytes([stroke(**{'kind': FLOW, 'points': _LINE, **fields})])


def _broken(what: str, value: float) -> bytes:
    s = stroke(FLOW, _LINE)
    s[what] = np.array(s[what])
    s[what][7, 2] = value
    return guides_bytes([s])


cases(ProtocolGuidesFile, 'reject', ProtocolGuidesFile.reject, {
    'empty_file': ('C5: a file that is too short.', b''),
    'magic': ('C5: wrong magic.', guides_bytes([stroke(FLOW, _LINE)], magic=b'RPMF')),
    'version': ('C5: wrong version.', guides_bytes([stroke(FLOW, _LINE)], version=2)),
    'header_size': ('C5: header_size below 32.', guides_bytes([stroke(FLOW, _LINE)], header_size=28)),
    'record_size': ('C5: record_size below 48.', guides_bytes([stroke(FLOW, _LINE)], record_size=44)),
    'half_a_header': ('C5: a file that is too short.', _one()[:20]),
    'one_byte_short': ('C5: a file that is too short.', _one()[:-1]),
    'points_beyond_the_end': ('C5: first_point + point_count above np.', _one(count=len(_LINE) + 1)),
    'first_beyond_the_end': ('C5: first_point + point_count above np.', _one(first=1)),
    'sum_overflows': ('C5: the sum must not wrap around 2^32.', _one(first=2 ** 32 - 2, count=4)),
    'one_point': ('C5: at least 2 points.', _one(count=1)),
    'no_points': ('C5: at least 2 points.', _one(count=0)),
    'closed_with_three': ('C5: at least 4 points when CLOSED.', _one(count=3, flags=CLOSED)),
    'nan_point': ('C5: a non-finite point.', _broken('points', math.nan)),
    'infinite_normal': ('C5: a non-finite normal.', _broken('normals', math.inf)),
    'nan_strength': ('C5: a non-finite strength.', _one(strength=math.nan)),
    'infinite_radius': ('C5: a non-finite radius.', _one(radius=math.inf)),
    'nan_size': ('C5: a non-finite size_multiplier, for every type.', _one(size=math.nan)),
    'negative_radius': ('C5: a negative radius.', _one(radius=-1)),
    'type_4': ('C5: a type above 3.', _one(kind=4)),
    'density_without_radius': ('C5: DENSITY with radius 0.', _one(kind=DENSITY, size=.5)),
    'second_record': ('C5: one bad record rejects the whole job.',
                      guides_bytes([stroke(FLOW, _LINE), stroke(FLOW, _LINE, radius=-1)]))})
cases(EngineGuidesFile, 'accept', EngineGuidesFile.accept, {
    'strength_above_1': ('C5: strength is clamped.', _one(strength=7)),
    'unknown_flags': ('C5: unknown flag bits are ignored.', _one(flags=0xFFFFFFF8)),
    'reserved_fields': ('C5: reserved fields are ignored.', guides_bytes([stroke(FLOW, _LINE)], reserved=77)),
    'tail': ('C5: bytes after the last array are ignored.', guides_bytes([stroke(FLOW, _LINE)], tail=b'\xFF' * 21)),
    'longer_header': ('C5: readers skip to header_size.', guides_bytes([stroke(FLOW, _LINE)], header_size=80)),
    'longer_records': ('C5: readers step by record_size.', guides_bytes([stroke(FLOW, _LINE)], record_size=64)),
    'unknown_normals': ('C5: (0,0,0) means unknown.', _one(normals=(0, 0, 0)))})


class EngineCleaning(ContractTest):
    def test_too_many_islands(self):
        """C7.4: more than 5000 loose parts are `too_many_islands`, exit 3."""
        at = np.stack(np.meshgrid(np.arange(100), np.arange(51)), -1).reshape(-1, 2)[:5001] * 2.
        co = np.zeros((5001, 3, 3))
        co[..., :2] = at[:, None] + np.array([(0, 0), (1, 0), (0, 1)])
        run = self.engine((co.reshape(-1, 3), np.arange(15003).reshape(-1, 3)), '--target-quads', 1000)
        self.assert_failed(run, 3, 'too_many_islands')

    def test_welding(self):
        """C7.4 counts islands after welding: a sphere of 5400 separate triangles is one closed surface."""
        co, tris = sphere(30)
        run = self.solve((co[tris].reshape(-1, 3), np.arange(tris.size).reshape(-1, 3)), '--target-quads', 1000)
        got = run.report['input']
        self.assertEqual((got['islands'], got['welded_vertices'], got['boundary_loops']), (1, tris.size - len(co), 0))
        self.assertEqual(len(run.mesh.boundary), 0)

    def test_bad_triangles(self):
        """C7.2: degenerate and duplicate triangles are removed and counted."""
        co, tris = sphere(30)
        run = self.solve((co, np.vstack([tris, [(5, 5, 6), (7, 8, 7)], tris[100:103]])), '--target-quads', 1000)
        got = run.report['input']
        self.assertEqual((got['triangles'], got['removed_degenerate'], got['removed_duplicate'],
                          got['used_triangles']), (len(tris) + 5, 2, 3, len(tris)))
        self.assertEqual(len(run.mesh.boundary), 0)

    def test_winding(self):
        """C3 and C7.2: flipped triangles are turned round and counted; the result faces outwards."""
        co, tris = sphere(30)
        tris = tris.copy()
        tris[::4] = tris[::4, ::-1]
        run = self.solve((co, tris), '--target-quads', 1000)
        self.assertEqual(run.report['input']['reoriented'], len(tris[::4]))
        self.assertGreater(volume(run.mesh.co, run.mesh.tris), 0)
        self.assertTrue(run.mesh.consistent)

    def test_fin(self):
        """C7.4: an edge with three faces gives `nonmanifold_input`, and the job still succeeds."""
        co, tris = sphere(30)
        run = self.solve((np.vstack([co, co[tris[0, 0]] * 1.05]), np.vstack([tris, [(*tris[0, :2], len(co))]])),
                         '--target-quads', 1000)
        self.assertGreaterEqual(run.report['input']['nonmanifold_edges'], 1)
        self.assertIn('nonmanifold_input', run.warnings)


class EngineUnits(ContractTest):
    def assert_on_unit_sphere(self, run: Run, scale: float, offset) -> None:
        """C3: the result lies where the input was; the tolerance is that of the coverage test, C7.3."""
        co = (run.mesh.co - offset) / scale
        limit = max(run.mesh.median_edge / scale, .01 * 12 ** .5)
        self.assertLess(np.abs(np.linalg.norm(co, axis=1) - 1).max(), limit)
        self.assertGreater(volume(co, run.mesh.tris), .97 * 4 / 3 * math.pi)
        self.assertEqual(len(run.mesh.boundary), 0)
        got = run.report
        self.assert_near(got['input']['diagonal'], scale * 12 ** .5, .01 * scale, 'diagonal')
        self.assert_near(got['input']['area'], 4 * math.pi * scale ** 2, .02 * 4 * math.pi * scale ** 2, 'input area')
        self.assert_near(got['output']['area'], 4 * math.pi * scale ** 2, .05 * 4 * math.pi * scale ** 2, 'area')
        self.assert_near(got['output']['median_edge'], run.mesh.median_edge, .01 * run.mesh.median_edge, 'edge')

    def in_place(self, wanted):
        scale, offset = wanted
        co, tris = sphere(40)
        run = self.solve((co * scale + offset, tris), '--target-quads', 2000)
        self.assert_on_unit_sphere(run, scale, offset)

    def test_scale_does_not_change_the_result(self):
        """C3: the engine normalises, so the face count is the same at every scale, within 5%."""
        co, tris = bumpy(40)
        counts = [len(self.solve((co * s, tris), '--target-quads', 2000).mesh.sizes) for s in (1, 1e-4, 1e4)]
        self.assertLess(max(counts) / min(counts), 1.05, counts)

    def test_measurements_do_not_depend_on_the_scale(self):
        """C3: radii and thresholds are converted, too; the report is in world units."""
        for scale in (1e-4, 1e4):
            with self.subTest(scale=scale):
                run = self.measure((SHEET[0] * scale, SHEET[1]), (GRID[0] * scale, GRID[1]),
                                   [stroke(FLOW, line(17.5) * scale, radius=.25 * scale)])
                got = self.entry(run)
                self.assertEqual(got['status'], 'partly')
                self.assert_near(self.value(got, 'flow_error_deg'), 17.5, .3, 'flow error')
                self.assert_near(self.value(got, 'length'), 1.6 * scale, .01 * scale, 'length')
                self.assert_near(self.value(run.report, 'output', 'median_edge'), .05 * scale, 1e-3 * scale, 'edge')


cases(EngineUnits, 'in_place', EngineUnits.in_place, {
    'scale_1': ('C3: output in the world space of the input.', (1., (0, 0, 0))),
    'scale_1e_4': ('C3: a sphere of 0.0001 units.', (1e-4, (0, 0, 0))),
    'scale_1e4': ('C3: a sphere of 10000 units.', (1e4, (0, 0, 0))),
    'off_centre': ('C3: far from the origin.', (1., (100, -50, 20))),
    'small_and_off_centre': ('C3: small and away from the origin.', (.01, (.3, .2, -.5)))})


class EngineCount(ContractTest):
    def count(self, wanted):
        shape, target = wanted
        run = self.solve(shape(), '--target-quads', target)
        faces = len(run.mesh.sizes)
        self.assertLessEqual(abs(faces / target - 1), .15, f'{faces} faces instead of {target}')
        self.assertNotIn('count_off_target', run.warnings)
        self.assertEqual((len(run.mesh.boundary), run.mesh.nonmanifold), (0, 0))
        self.assertGreater((run.mesh.sizes == 4).mean(), .9)

    def test_one_solve(self):
        """C6.1: --fit-iterations 1 means no fitting."""
        fit = self.solve(bumpy(), '--target-quads', 3000, '--fit-iterations', 1).report['fit']
        self.assertEqual(len(self.value(fit, 'solves')), 1)

    def test_fitting_reaches_the_tolerance(self):
        """C6.1: with 8 solves the count gets within --fit-tolerance on a simple shape."""
        run = self.solve(sphere(), '--target-quads', 5000, '--fit-iterations', 8, '--fit-tolerance', .05)
        self.assertLessEqual(abs(len(run.mesh.sizes) / 5000 - 1), .05)
        self.assertTrue(run.report['fit']['within_tolerance'])


cases(EngineCount, 'count', EngineCount.count, {
    f'{shape.__name__}_{target}': ('PLAN 6 and C7.4: at most 15% off on a closed mesh.', (shape, target))
    for shape in (sphere, box, capsule, bumpy) for target in (500, 2000, 8000)})


class EngineCoverage(ContractTest):
    def test_good_result(self):
        """C7.3: a result that covers everything says so, and an independent measurement agrees."""
        co, tris = bumpy()
        run = self.solve((co, tris), '--target-quads', 3000)
        self.assertGreaterEqual(self.value(run.report, 'coverage', 'ratio'), .97)
        self.assertEqual(self.value(run.report, 'coverage', 'lost_islands'), [])
        self.assertEqual(self.value(run.report, 'coverage', 'lost_patches'), [])
        self.assertNotIn('low_coverage', run.warnings)
        limit = max(run.mesh.median_edge, .01 * diagonal(co))
        far = distance_to(surface_samples(co, tris, 400), run.mesh.co, run.mesh.tris) > limit
        self.assertLess(far.mean(), .03)

    def test_complete_grid(self):
        """C6.1 and C7.3: --measure-only copies the result; full coverage is 1; fit and symmetry are null."""
        run = self.measure(SHEET, GRID)
        self.assertEqual(self.read('out.rpmesh'), self.read('result.rpmesh'))
        self.assertGreater(self.value(run.report, 'coverage', 'ratio'), .9999)
        self.assertEqual((run.report['coverage']['lost_islands'], run.report['coverage']['lost_patches']), ([], []))
        self.assertEqual((run.report['fit'], run.report['symmetry']), (None, None))
        self.assertEqual(run.warnings, [])

    def hole(self, cells: int):
        """The grid without `cells` x `cells` quads around (0.5, -0.4)."""
        co, quads = GRID
        away = np.abs(co[quads].mean(1)[:, :2] - (.5, -.4)).max(1)
        return co, quads[away > .025 * cells]

    def test_lost_patch(self):
        """C7.3 and C7.4: a hole of more than 1% is `low_coverage` with exit 0, and the patch has a place and a size."""
        run = self.measure(SHEET, self.hole(8))
        self.assertIn('low_coverage', run.warnings)
        # Samples closer than one edge to the rim of the 0.4 wide hole are covered: 0.3 x 0.3 of 4 remain.
        self.assert_near(self.value(run.report, 'coverage', 'ratio'), 1 - .09 / 4, .004, 'ratio')
        patches = self.value(run.report, 'coverage', 'lost_patches')
        self.assertEqual(len(patches), 1)
        self.assert_near(patches[0]['area_ratio'], .09 / 4, .004, 'area_ratio')
        np.testing.assert_allclose(patches[0]['center'], (.5, -.4, 0), atol=.03)

    def test_small_hole(self):
        """C7.3: a hole that no sample misses by more than an edge is not a lost patch."""
        run = self.measure(SHEET, self.hole(2))
        self.assertEqual(self.value(run.report, 'coverage', 'lost_patches'), [])
        self.assertNotIn('low_coverage', run.warnings)

    def test_patches_are_sorted(self):
        """C7.2: lost patches are separate areas, largest first."""
        co, quads = self.hole(8)
        away = np.abs(co[quads].mean(1)[:, :2] - (-.4, .5)).max(1)
        run = self.measure(SHEET, (co, quads[away > .025 * 12]))
        patches = self.value(run.report, 'coverage', 'lost_patches')
        self.assertEqual(len(patches), 2)
        np.testing.assert_allclose([p['center'] for p in patches], [(-.4, .5, 0), (.5, -.4, 0)], atol=.03)

    def third(self):
        co, quads = GRID
        return co, quads[co[quads].mean(1)[:, 0] < .35]

    def test_incomplete(self):
        """C7.3 and C8: below --min-coverage the job exits 5, writes everything, and says `incomplete`."""
        run = self.measure(SHEET, self.third(), code=5)
        self.assert_stream(run)
        self.assertEqual((run.report['status'], run.events[-1]['status']), ('incomplete', 'incomplete'))
        self.assert_near(self.value(run.report, 'coverage', 'ratio'), 1 - .6 / 2, .01, 'ratio')
        self.assertIn('low_coverage', run.warnings)

    def test_lower_limit(self):
        """C6.1 and C7.4: --min-coverage moves the limit of exit 5, not that of `low_coverage`."""
        run = self.measure(SHEET, self.third(), None, '--min-coverage', .5)
        self.assertEqual((run.report['status'], run.report['coverage']['threshold']), ('ok', .5))
        self.assertIn('low_coverage', run.warnings)

    def test_wrong_side(self):
        """C7.3: a face covers a sample only when it faces the same way."""
        run = self.measure(SHEET, flipped(GRID), code=5)
        self.assertLess(self.value(run.report, 'coverage', 'ratio'), .01)

    def test_lost_island(self):
        """C7.2 and C7.4: an input island without a result is in lost_islands, with `islands_lost`."""
        extra = sheet(20, 20, (1.5, 2), (0, .5))
        run = self.measure(join(SHEET, (extra[0], cut(extra[1]))), GRID)
        lost = self.value(run.report, 'coverage', 'lost_islands')
        self.assertEqual(len(lost), 1)
        self.assert_near(lost[0]['area_ratio'], .25 / 4.25, .002, 'area_ratio')
        self.assertEqual(lost[0]['coverage'], 0)
        np.testing.assert_allclose(lost[0]['center'], (1.75, .25, 0), atol=.03)
        self.assertIn('islands_lost', run.warnings)
        self.assertIn('low_coverage', run.warnings)
        self.assertEqual(run.report['input']['islands'], 2)

    def test_debris_does_not_vanish_silently(self):
        """C7.3: what was skipped as debris still counts. Many small balls beside a large one, few quads."""
        co, tris = sphere(6)
        balls = [(co * .02 + (1.5 + .1 * i, .1 * j, 0), tris) for i in range(10) for j in range(10)]
        shape = join(sphere(30), *balls)
        run = self.solve(shape, '--target-quads', 1000)
        islands, skipped = run.report['input']['islands'], run.report['input']['islands_skipped']
        self.assertEqual(islands, 101)
        self.assertEqual('islands_skipped' in run.warnings, skipped > 0)
        lost = self.value(run.report, 'coverage', 'lost_islands')
        self.assertGreaterEqual(len(lost), min(skipped, 20))
        far = distance_to(surface_samples(*shape, 1200), run.mesh.co, run.mesh.tris) > max(
            run.mesh.median_edge, .01 * diagonal(shape[0]))
        self.assert_near(self.value(run.report, 'coverage', 'ratio'), 1 - far.mean(), .03, 'ratio')


class EngineOpenings(ContractTest):
    def test_closed_stays_closed(self):
        """C10: accidental holes of a closed input are filled."""
        run = self.solve(bumpy(), '--target-quads', 3000)
        self.assertEqual(len(run.mesh.boundary), 0)
        self.assertNotIn('new_openings', run.warnings)

    def assert_rim(self, run: Run) -> None:
        mesh = run.mesh
        self.assertEqual((mesh.boundary_loops, run.report['output']['boundary_loops']), (1, 1))
        rim = mesh.co[np.unique(mesh.boundary)]
        self.assertLess(np.abs(rim[:, 2] - .6).max(), mesh.median_edge)
        self.assertLess(np.abs(np.hypot(rim[:, 0], rim[:, 1]) - .8).max(), mesh.median_edge)

    def test_keep_small_opening(self):
        """C10: with --keep-openings 1 a rim of about 35 edges stays open."""
        run = self.solve(bowl(), '--target-quads', 500, '--keep-openings', 1)
        self.assert_rim(run)
        self.assertLessEqual(len(run.mesh.boundary), 65)
        self.assertNotIn('new_openings', run.warnings)

    def test_keep_is_the_default(self):
        """C6.1: --keep-openings is 1 when it is not given."""
        self.assert_rim(self.solve(bowl(), '--target-quads', 500))

    def test_fill_small_opening(self):
        """C10: with --keep-openings 0 the same rim is filled."""
        run = self.solve(bowl(), '--target-quads', 500, '--keep-openings', 0)
        self.assertEqual(len(run.mesh.boundary), 0)

    def test_large_opening_is_never_filled(self):
        """C10: a rim of about 100 edges is above the limit of 65."""
        self.assert_rim(self.solve(bowl(), '--target-quads', 4000, '--keep-openings', 0))

    def test_new_openings(self):
        """C7.4: a hole in the result of a closed input is `new_openings`."""
        co, quads = ball(20)
        run = self.measure(sphere(40), (co, quads[1:]), None)
        self.assertIn('new_openings', run.warnings)
        self.assertEqual((run.report['output']['boundary_edges'], run.report['output']['boundary_loops']), (4, 1))
        self.assertNotIn('new_openings', self.measure(sphere(40), (co, quads)).warnings)

    def test_nonmanifold_output(self):
        """C7.4: an edge with three faces in the result is `nonmanifold_output`."""
        co, quads = GRID
        fin = np.array([[*quads[700][:2], len(co), len(co) + 1]])
        run = self.measure(SHEET, (np.vstack([co, co[quads[700][1::-1]] + (0, 0, .05)]), np.vstack([quads, fin])))
        self.assertEqual(run.report['output']['nonmanifold_edges'], 1)
        self.assertIn('nonmanifold_output', run.warnings)


class EngineSymmetry(ContractTest):
    PLANE = ('--symmetry-plane', '1,0,0,0')

    def assert_mirrored(self, run: Run, d: float = 0.) -> None:
        """C11: applied, both halves alike, joined without a gap."""
        self.assertEqual(run.report['symmetry']['requested'], True)
        self.assertTrue(run.report['symmetry']['applied'], run.warnings)
        self.assertNotIn('symmetry_failed', run.warnings)
        mesh, tolerance = run.mesh, 2e-6 * max(diagonal(run.mesh.co), abs(d))
        image = mesh.co * (-1, 1, 1) + (2 * d, 0, 0)
        for start in range(0, len(image), 500):
            gap = np.linalg.norm(image[start:start + 500, None] - mesh.co[None], axis=2).min(1)
            self.assertLessEqual(gap.max(), tolerance, 'a vertex has no mirror image')
        self.assertEqual((mesh.nonmanifold, mesh.consistent), (0, True))
        on_plane = np.abs(mesh.co[:, 0] - d) < .01 * mesh.median_edge
        self.assertGreater(on_plane.sum(), 7)
        np.testing.assert_array_equal(mesh.co[on_plane, 0], np.float32(d))
        flat = np.array([on_plane[mesh.corners[a:b]].all() for a, b in zip(mesh.offsets, mesh.offsets[1:])])
        self.assertFalse(flat.any(), 'the cut was filled')

    def applied(self, target: int):
        run = self.solve(bumpy(), '--target-quads', target, *self.PLANE)
        self.assert_mirrored(run)
        self.assertEqual(len(run.mesh.boundary), 0)
        self.assertGreater(volume(run.mesh.co, run.mesh.tris), 0)
        self.assertLessEqual(abs(len(run.mesh.sizes) / target - 1), .15, 'the count includes the mirrored half')
        self.assertLess(self.value(run.report, 'symmetry', 'asymmetry'), .001)
        self.assertNotIn('asymmetric_source', run.warnings)

    def test_plane_away_from_the_origin(self):
        """C11: the plane is n.p = d in world space."""
        co, tris = bumpy()
        self.assert_mirrored(self.solve((co + (2.5, 0, 0), tris), '--target-quads', 2000, '--symmetry-plane',
                                        '1,0,0,2.5'), 2.5)

    def test_not_requested(self):
        """C7.2: without a plane `requested` and `applied` are false."""
        got = self.solve(sphere(16), '--target-quads', 300).report['symmetry']
        self.assertEqual((got['requested'], got['applied']), (False, False))

    @staticmethod
    def lopsided(factor: float):
        """A sphere whose half at x > 0 is stretched."""
        co, tris = sphere(40)
        return np.where(co[:, :1] > 0, co * (factor, 1, 1), co), tris

    def test_kept_side(self):
        """C11: the side n.p >= d is kept. C7.4: asymmetry above 0.01 is `asymmetric_source`."""
        for normal, reach in (('1,0,0,0', 1.16), ('-1,0,0,0', 1.)):
            with self.subTest(normal=normal):
                run = self.solve(self.lopsided(1.16), '--target-quads', 300, '--symmetry-plane', normal)
                self.assert_mirrored(run)
                np.testing.assert_allclose((run.mesh.co[:, 0].min(), run.mesh.co[:, 0].max()), (-reach, reach),
                                           atol=.05)
                self.assertGreater(self.value(run.report, 'symmetry', 'asymmetry'), .01)
                self.assertIn('asymmetric_source', run.warnings)

    def test_fallback(self):
        """C11 step 6: a mirrored half that misses the other side is given up; the full surface is remeshed."""
        run = self.solve(self.lopsided(2.), '--target-quads', 2000, *self.PLANE)
        self.assertEqual((run.report['symmetry']['requested'], run.report['symmetry']['applied']), (True, False))
        self.assertIn('symmetry_failed', run.warnings)
        np.testing.assert_allclose((run.mesh.co[:, 0].min(), run.mesh.co[:, 0].max()), (-1, 2), atol=.05)
        self.assertGreaterEqual(self.value(run.report, 'coverage', 'ratio'), .97)

    def test_opening_across_the_plane(self):
        """C10 and C11: an opening that crosses the plane stays open, without a seam below it."""
        run = self.solve(bowl(), '--target-quads', 1000, *self.PLANE)
        self.assert_mirrored(run)
        self.assertEqual(run.mesh.boundary_loops, 1)
        rim = run.mesh.co[np.unique(run.mesh.boundary)]
        self.assertLess(np.abs(rim[:, 2] - .6).max(), run.mesh.median_edge)
        self.assertNotIn('opening_on_symmetry_plane', run.warnings)

    def test_opening_that_should_be_filled(self):
        """C11, known limit: with --keep-openings 0 it stays open and `opening_on_symmetry_plane` says so."""
        run = self.solve(bowl(), '--target-quads', 1000, '--keep-openings', 0, *self.PLANE)
        self.assertIn('opening_on_symmetry_plane', run.warnings)

    def helix(self, side: int):
        """A flow stroke on one side of the capsule: side -1 lies at x < 0, side 1 is its mirror image."""
        points, normals = around(.5, 0, 200, 110, 250, rise=.5)
        mirror = (-side, 1, 1)
        return points * mirror, normals * mirror

    def test_strokes_on_both_sides(self):
        """C7.3 and C11 step 2: the stroke on the dropped side is `other_side`; its mirrored copy counts."""
        run = self.solve(capsule(), '--target-quads', 4000, *self.PLANE, guides=[
            stroke(FLOW, *self.helix(-1), id=3, flags=IN_EDGES, radius=5),
            stroke(FLOW, *self.helix(1), id=3, flags=IN_EDGES | MIRRORED, radius=5)])
        self.assert_mirrored(run)
        dropped, copy = self.entry(run, 0), self.entry(run, 1)
        self.assertEqual((dropped['status'], dropped['reason']), ('ignored', 'other_side'))
        self.assertTrue(copy['mirrored'])
        self.assertIn(copy['status'], ('followed', 'partly'))

    def test_ring_across_the_plane(self):
        """C11 step 2: a closed ring that crosses the plane becomes an open stroke with both ends on it."""
        run = self.solve(capsule(), '--target-quads', 4000, *self.PLANE,
                         guides=[stroke(LOOP, *around(.5, .3), flags=CLOSED | IN_EDGES, radius=5)])
        self.assert_mirrored(run)
        self.assertEqual(self.entry(run)['status'], 'followed')

    def test_centre_line(self):
        """C11 step 2: a line on the plane is not cut; the cut is already an edge loop there."""
        z = np.linspace(-1.2, 1.2, 200)
        run = self.solve(capsule(), '--target-quads', 4000, *self.PLANE, guides=[
            stroke(LOOP, np.stack([0 * z, 0 * z + .5, z], 1), (0, 1, 0), flags=IN_EDGES, radius=5)])
        self.assert_mirrored(run)
        self.assertEqual(self.entry(run)['status'], 'followed')
        self.assertGreater(self.value(self.entry(run), 'loop_coverage'), .95)


cases(EngineSymmetry, 'applied', EngineSymmetry.applied, {
    'short_cut': ('C11 steps 3 and 4: the cut has fewer than 65 edges and must not be filled.', 500),
    'medium': ('C11: a watertight mesh with exact mirror images.', 3000),
    'long_cut': ('C11: a cut of more than 65 edges.', 8000)})


class EngineStrokeStatus(ContractTest):
    """C7.3 on results with known answers: a flat grid of 0.05 quads, measured with --measure-only."""

    def flow(self, wanted):
        angle, status = wanted
        got = self.entry(self.measure(SHEET, GRID, [stroke(FLOW, line(angle))]))
        self.assert_near(self.value(got, 'flow_error_deg'), min(angle, 90 - angle), .3, 'flow error')
        self.assertEqual(got['status'], status, got)

    def loop(self, wanted):
        """The stroke runs along a grid line up to x0; right of it the grid is moved by half a quad."""
        x0, coverage, status = wanted
        n = round((x0 + 1) / .05)
        result = GRID if n == 40 else join(sheet(n, 40, (-1, x0)), sheet(40 - n, 40, (x0, 1), (-1.025, .975)))
        run = self.measure(SHEET, result, [stroke(LOOP, line())])
        got = self.entry(run)
        self.assert_near(self.value(got, 'loop_coverage'), coverage, .03, 'loop coverage')
        self.assertEqual(got['status'], status, got)
        self.assertEqual('strokes_not_followed' in run.warnings, status == 'not_followed')

    def density(self, wanted):
        """Quads of `cell` within 0.3 of the stroke and of 0.05 elsewhere."""
        requested, cell, status = wanted
        rows, columns = round(.6 / cell), round(2 / cell)
        result = join(sheet(columns, rows, y=(-.3, .3)), sheet(40, 14, y=(.3, 1)), sheet(40, 14, y=(-1, -.3)))
        got = self.entry(self.measure(SHEET, result, [stroke(DENSITY, line(length=1.8), radius=.3, size=requested)]))
        self.assert_near(self.value(got, 'size_requested'), requested, 1e-6, 'size_requested')
        self.assert_near(self.value(got, 'size_achieved'), cell / .05, .01, 'size_achieved')
        self.assertEqual(got['status'], status, got)

    def test_density_without_a_comparison(self):
        """C7.3: null when a set has fewer than 8 edges, and null is `not_followed`."""
        got = self.entry(self.measure(SHEET, GRID, [stroke(DENSITY, line(), radius=3, size=.5)]))
        self.assertEqual((got['size_achieved'], got['status']), (None, 'not_followed'))

    def test_size_is_clamped(self):
        """C5: size_multiplier is clamped to 0.25 to 2; the clamped value is what was requested."""
        run = self.measure(SHEET, GRID, [stroke(DENSITY, line(), radius=.3, size=.01),
                                         stroke(DENSITY, line(), radius=.3, size=50)])
        self.assertEqual([self.value(self.entry(run, i), 'size_requested') for i in (0, 1)], [.25, 2])

    def test_lengths(self):
        """C7.2: length in world units and in edges."""
        got = self.entry(self.measure(SHEET, GRID, [stroke(FLOW, line())]))
        self.assert_near(self.value(got, 'length'), 1.6, .01, 'length')
        self.assert_near(self.value(got, 'length_in_edges'), 32, .3, 'length_in_edges')

    def test_closed_ring(self):
        """C7.3: closed strokes wrap around. A ring of a polar grid is followed."""
        def polar(rings, columns):
            co, quads = sheet(rings, columns, (.2, 1), (0, 2 * math.pi))
            co = np.stack([co[:, 0] * np.cos(co[:, 1]), co[:, 0] * np.sin(co[:, 1]), co[:, 2]], 1)
            j = np.arange(len(co))
            j[columns::columns + 1] -= columns                      # the last column is the first one
            keep, index = np.unique(j, return_inverse=True)
            return co[keep], index[quads]
        co, quads = polar(32, 150)
        points, _ = around(.6)
        run = self.measure((co, cut(quads)), polar(16, 75), [stroke(LOOP, points, flags=CLOSED)])
        got = self.entry(run)
        self.assertGreater(self.value(got, 'loop_coverage'), .97)
        self.assertLess(self.value(got, 'flow_error_deg'), 3)
        self.assert_near(self.value(got, 'length'), 1.2 * math.pi, .03, 'length')
        self.assertEqual(got['status'], 'followed')

    def test_each_record_on_its_own(self):
        """C7.3: an edge belongs to the nearest record, so neighbours do not mix."""
        run = self.measure(SHEET, GRID, [stroke(FLOW, line(0, 1.6, (0, .7, 0)), id=1),
                                         stroke(FLOW, line(22.5, .8), id=2), stroke(LOOP, line(0, 1.6, (0, -.7, 0)))])
        got = [self.value(self.entry(run, i), 'flow_error_deg') for i in range(3)]
        np.testing.assert_allclose(got, (0, 22.5, 0), atol=.3)
        self.assertEqual([s['status'] for s in run.report['strokes']], ['followed', 'not_followed', 'followed'])

    def side(self, normals):
        """Two sheets back to back; the lower one is turned by 30 degrees and larger."""
        lower = GRID[0] * 1.5 @ np.array([(.75 ** .5, .5, 0), (-.5, .75 ** .5, 0), (0, 0, 1)]) - (0, 0, .02)
        source = join(SHEET, flipped((SHEET[0] - (0, 0, .02), SHEET[1])))
        run = self.measure(source, join(GRID, flipped((lower, GRID[1]))),
                           [stroke(FLOW, line(centre=(0, 0, .001)), normals)])
        self.assert_near(self.value(self.entry(run), 'flow_error_deg'), 0, .3, 'flow error')

    def noisy(self, kind):
        """A shaky line on a perfect grid. FLOW is `followed`. The light filter of LOOP leaves about 0.1 edges of the
        noise, so against straight edges a coverage of 0.5 to 0.8 is right; EngineGuidance has the solved case."""
        rng = np.random.default_rng(3)
        points = line(step=.05 / 8)
        points[:, 1] += rng.normal(0, .27 * .05, len(points))
        got = self.entry(self.measure(SHEET, GRID, [stroke(kind, points)]))
        self.assertLess(self.value(got, 'flow_error_deg'), 10)
        if kind == FLOW:
            self.assertEqual(got['status'], 'followed', got)
        else:
            self.assertGreater(self.value(got, 'loop_coverage'), .5)

    def reason(self, wanted):
        strokes, status, reason = wanted
        got = self.entry(self.measure(SHEET, GRID, strokes))
        self.assertEqual((got['status'], got['reason']), (status, reason), got)

    def test_global_strength_zero(self):
        """C6.1: --guide-strength 0 ignores FLOW and LOOP strokes, not DENSITY."""
        run = self.measure(SHEET, GRID, [stroke(FLOW, line()), stroke(LOOP, line()),
                                         stroke(DENSITY, line(), radius=.3, size=1.0)], '--guide-strength', 0)
        self.assertEqual([self.entry(run, i)['status'] == 'ignored' for i in range(3)], [True, True, False])


cases(EngineStrokeStatus, 'flow', EngineStrokeStatus.flow, {
    str(angle).replace('.', '_'): (f'C7.3: a line at {angle} degrees to the grid is {status}.', (angle, status))
    for angle, status in ((0, 'followed'), (14, 'followed'), (16, 'partly'), (19, 'partly'), (21, 'not_followed'),
                          (22.5, 'not_followed'), (45, 'not_followed'), (80, 'followed'))})
cases(EngineStrokeStatus, 'loop', EngineStrokeStatus.loop, {
    'on_the_line': ('C7.3: coverage 1 is followed.', (1, 1, 'followed')),
    'nine_tenths': ('C7.3: coverage of at least 0.85 is followed.', (.65, .906, 'followed')),
    'three_quarters': ('C7.3: coverage of at least 0.60 is partly.', (.4, .75, 'partly')),
    'half': ('C7.3: coverage below 0.60 is not_followed.', (0, .5, 'not_followed')),
    'between_the_lines': ('C7.3: 0.5 edges away is not within 0.15.', (-.95, 0, 'not_followed'))})
cases(EngineStrokeStatus, 'density', EngineStrokeStatus.density, {
    'finer': ('C7.3: at most 1.35 x requested is followed.', (.5, .025, 'followed')),
    'nearly_finer': ('C7.3: at most 1.7 x requested is partly.', (.34, .025, 'partly')),
    'not_finer': ('C7.3: above 1.7 x requested is not_followed.', (.28, .025, 'not_followed')),
    'coarser': ('C7.3: at least 0.75 x requested is followed.', (2., .1, 'followed')),
    'nearly_coarser': ('C7.3: at least 0.6 x requested is partly.', (1.5, .05, 'partly')),
    'not_coarser': ('C7.3: below 0.6 x requested is not_followed.', (2., .05, 'not_followed'))})
cases(EngineStrokeStatus, 'side', EngineStrokeStatus.side, {
    'from_the_file': ('C7.3: edges on the back of a thin plate do not count.', UP),
    'from_the_input': ('C7.3: an unknown normal comes from the nearest input face.', (0, 0, 0))})
cases(EngineStrokeStatus, 'noisy', EngineStrokeStatus.noisy, {
    'flow': ('C7.3: noise of 0.27 edges, FLOW: the filtered stroke is measured.', FLOW),
    'loop': ('C7.3: noise of 0.27 edges, LOOP: tangents of the strong filter, positions of the light one.', LOOP)})
cases(EngineStrokeStatus, 'reason', EngineStrokeStatus.reason, {
    'disabled': ('C7.3: strength 0.', ([stroke(FLOW, line(), strength=0)], 'ignored', 'disabled')),
    'negative_strength': ('C5: strength is clamped to 0.',
                          ([stroke(FLOW, line(), strength=-2)], 'ignored', 'disabled')),
    'small_ring': ('C7.3: a ring with a radius of 3 edges.',
                   ([stroke(LOOP, around(.15, n=48)[0], flags=CLOSED)], 'not_followed', 'too_few_quads')),
    'short': ('C7.3: a stroke of 3 edges.', ([stroke(FLOW, line(22.5, .15))], 'not_followed', 'too_few_quads')),
    'conflict': ('C7.3: another stroke crosses at 45 degrees.',
                 ([stroke(FLOW, line(45)), stroke(FLOW, line())], 'not_followed', 'conflict')),
    'off_surface': ('C7.3: 10 edges above the surface.',
                    ([stroke(LOOP, line(centre=(0, 0, .5)))], 'not_followed', 'off_surface')),
    'unknown': ('C7.3: no other reason applies.',
                ([stroke(LOOP, line(centre=(0, .025, 0)))], 'not_followed', 'unknown'))})


class EngineGuidance(ContractTest):
    """C5 and C7.3 with real solves. The strokes are curves with a formula, so the results can be checked without the
    engine's own measurements."""
    TARGETS = 2000, 4000, 8000

    def helix(self):
        return around(.5, 0, 500, -150, 150, rise=.5)               # 45 degrees to the rings of the capsule

    @staticmethod
    def flow_error(mesh: Mesh, reach: float) -> float:
        """Mean angle between the helix and the edges near it, folded into 0 to 45 degrees."""
        a, b = mesh.co[mesh.edges[:, 0]], mesh.co[mesh.edges[:, 1]]
        middle, edge = (a + b) / 2, b - a
        turn = np.arctan2(middle[:, 1], middle[:, 0])
        near = (np.abs(middle[:, 2] - .5 * turn) < reach * 2 ** .5) & (np.abs(turn) < math.radians(140))
        turn, edge = turn[near], edge[near]
        across = edge[:, 1] * np.cos(turn) - edge[:, 0] * np.sin(turn)
        angle = np.degrees(np.arctan2(edge[:, 2], across)) - 45
        return float(np.average(np.abs((angle + 45) % 90 - 45), weights=np.linalg.norm(edge, axis=1)))

    def test_flow(self):
        """C5, C7.3 and PLAN 6: the median flow error is at most 12 degrees, and every run is followed."""
        errors = []
        for target in self.TARGETS:
            run = self.solve(capsule(), '--target-quads', target,
                             guides=[stroke(FLOW, *self.helix(), flags=IN_EDGES, radius=5)])
            got = self.entry(run)
            errors.append(self.value(got, 'flow_error_deg'))
            self.assertEqual(got['status'], 'followed', got)
            edge = math.sqrt(area(*capsule()) / target)
            self.assert_near(errors[-1], self.flow_error(run.mesh, 5 * edge), 3, 'the report against the file')
        self.assertLessEqual(np.median(errors), 12, errors)

    def test_automatic_radius(self):
        """C5: radius 0 is the same as 5 quad edges."""
        results = []
        for radius in (0, 5):
            self.solve(capsule(), '--target-quads', 3000,
                       guides=[stroke(FLOW, *self.helix(), flags=IN_EDGES, radius=radius)])
            results.append(self.read('out.rpmesh'))
        self.assertNotIn('unsupported', [s['reason'] for s in json.loads(self.read('report.json'))['strokes']])
        self.assertEqual(results[0], results[1])

    def test_loop(self):
        """C7.3 and PLAN 6: an edge loop lies on the ring; the median coverage is at least 0.90."""
        ratios = []
        for target in self.TARGETS:
            run = self.solve(capsule(), '--target-quads', target,
                             guides=[stroke(LOOP, *around(.5, .3), flags=CLOSED | IN_EDGES, radius=5)])
            got, mesh = self.entry(run), run.mesh
            ratios.append(self.value(got, 'loop_coverage'))
            self.assertEqual(got['status'], 'followed', got)
            a, b = mesh.co[mesh.edges[:, 0]], mesh.co[mesh.edges[:, 1]]
            on = (np.abs((a + b)[:, 2] / 2 - .3) < .15 * mesh.median_edge) & (
                np.abs((b - a)[:, 2]) < math.sin(math.radians(20)) * np.linalg.norm(b - a, axis=1))
            self.assert_near(ratios[-1], np.linalg.norm((b - a)[on], axis=1).sum() / math.pi, .1,
                             'the report against the file')
        self.assertGreaterEqual(np.median(ratios), .9, ratios)

    def test_hand_drawn(self):
        """C5 and C7.3: strokes with noise of 0.27 quad edges are filtered, and reported `followed`."""
        for kind in (FLOW, LOOP):
            with self.subTest(kind=TYPE_NAMES[kind]):
                turn, rng = np.linspace(-1.1, 1.1, 300), np.random.default_rng(5)
                up = .5 * np.sin(1.8 * turn)
                points = np.stack([np.cos(up) * np.cos(turn), np.cos(up) * np.sin(turn), np.sin(up)], 1)
                points += rng.normal(0, .27 * math.sqrt(4 * math.pi / 5000), points.shape)
                points /= np.linalg.norm(points, axis=1, keepdims=True)
                run = self.solve(sphere(60), '--target-quads', 5000,
                                 guides=[stroke(kind, points, points, flags=IN_EDGES, radius=5)])
                self.assertEqual(self.entry(run)['status'], 'followed', run.report['strokes'])

    def test_density(self):
        """C5 and C7.3: quads get smaller where the surface is painted, and the total stays."""
        points, normals = around(1, start=-50, end=50)
        run = self.solve(sphere(60), '--target-quads', 6000,
                         guides=[stroke(DENSITY, points, normals, radius=.4, size=.5)])
        got, mesh = self.entry(run), run.mesh
        self.assertEqual(got['status'], 'followed', got)
        middle = mesh.co[mesh.edges].mean(1)
        away = np.linalg.norm(middle[:, None] - points[None], axis=2).min(1)
        ratio = np.median(mesh.lengths[away < .28]) / np.median(mesh.lengths[away > .52])
        self.assertLess(ratio, .675)
        self.assert_near(self.value(got, 'size_achieved'), ratio, .03, 'the report against the file')
        self.assertLessEqual(abs(len(mesh.sizes) / 6000 - 1), .15)

    def test_strength_zero_has_no_effect(self):
        """C5 and C6.1: strength 0, of the stroke or of all, gives the result without guides."""
        self.solve(capsule(), '--target-quads', 2000)
        plain = self.read('out.rpmesh')
        for strength, options in ((0, ()), (1, ('--guide-strength', 0))):
            run = self.solve(capsule(), '--target-quads', 2000, *options,
                             guides=[stroke(FLOW, *self.helix(), strength=strength)])
            self.assertEqual((self.entry(run)['status'], self.entry(run)['reason']), ('ignored', 'disabled'))
            self.assertEqual(self.read('out.rpmesh'), plain)


del option, lowest, highest, below, above, row, text


if __name__ == '__main__':
    unittest.main()
