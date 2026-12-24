# SPDX-License-Identifier: MIT
"""Runs the hard-surface core's driver (`engine/hard/dev/core_driver.cpp`) on the scenes of `tests/assets.py` and measures the result
with `guide_metrics.py`. Used by `test_core_guides.py`, and by hand:

    python core_scenes.py capsule FLOW quads=2000 radius_edges=5 preset=neutral [driver key=value ...]

The driver is named by RETOPRO_TEST_DRIVER. numpy only, no Blender.
"""
from __future__ import annotations

import importlib.util
import json
import math
import os
import subprocess
import threading
import sys
import tempfile
import time

import numpy as np

HERE = os.path.dirname(os.path.realpath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import guide_metrics as gm  # noqa: E402

# adaptivity, anisotropy, sharp angle: ARCHITECTURE section 9.2; `neutral` is what section 12.4 measures with
PRESETS = {'neutral': (.5, 0.0, 80.0), 'ORGANIC': (.7, .2, 90.0), 'HARD_SURFACE': (.2, 0.0, 60.0)}


def repository_root() -> str:
    """The first directory above this file that holds tests/assets.py and the addon."""
    path = HERE
    while True:
        if os.path.isfile(os.path.join(path, 'tests', 'assets.py')) and os.path.isdir(os.path.join(path, 'addon', 'retopro')):
            return path
        parent = os.path.dirname(path)
        if parent == path:
            raise RuntimeError('tests/assets.py was not found above ' + HERE)
        path = parent


_assets = None


def assets():
    global _assets
    if _assets is None:
        path = os.path.join(repository_root(), 'tests', 'assets.py')
        spec = importlib.util.spec_from_file_location('retopro_test_assets', path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        _assets = module
    return _assets


def driver() -> str | None:
    path = os.environ.get('RETOPRO_TEST_DRIVER')
    return path if path and os.path.isfile(path) else None


def area(co, tris) -> float:
    co = np.asarray(co, np.float64)
    tris = np.asarray(tris)
    return float(np.linalg.norm(np.cross(co[tris[:, 1]] - co[tris[:, 0]], co[tris[:, 2]] - co[tris[:, 0]]), axis=1).sum() / 2)


def write_obj(path: str, co, faces) -> None:
    with open(path, 'w') as handle:
        for p in np.asarray(co, np.float64):
            handle.write('v %.9g %.9g %.9g\n' % tuple(p))
        for f in faces:
            handle.write('f ' + ' '.join(str(int(i) + 1) for i in f) + '\n')


def clip_half(co, tris):
    """The part of a triangle mesh with x >= 0, as the wrapper cuts it for symmetry. Triangles across the plane are
    cut and the new points lie on it exactly; a vertex on the plane stays, so that no edge of zero length appears."""
    co = np.asarray(co, np.float64)
    out_v = [tuple(p) for p in co]
    index = {}
    out_f = []

    def cut(a, b):
        key = (min(a, b), max(a, b))
        if key not in index:
            pa, pb = co[key[0]], co[key[1]]
            p = pa + (pb - pa) * (pa[0] / (pa[0] - pb[0]))
            index[key] = len(out_v)
            out_v.append((0.0, float(p[1]), float(p[2])))
        return index[key]

    for t in np.asarray(tris):
        side = [0 if co[v][0] == 0 else (1 if co[v][0] > 0 else -1) for v in t]
        if min(side) >= 0:
            if max(side) > 0:
                out_f.append(tuple(int(v) for v in t))
            continue
        if max(side) <= 0:
            continue
        poly = []
        for i in range(3):
            a, b = int(t[i]), int(t[(i + 1) % 3])
            if side[i] >= 0:
                poly.append(a)
            if side[i] * side[(i + 1) % 3] < 0:
                poly.append(cut(a, b))
        for i in range(1, len(poly) - 1):
            out_f.append((poly[0], poly[i], poly[i + 1]))
    used = sorted({v for f in out_f for v in f})
    remap = {v: i for i, v in enumerate(used)}
    return np.array([out_v[v] for v in used]), np.array([[remap[v] for v in f] for f in out_f])


def boundary_edges(mesh) -> list:
    """The edges of a `guide_metrics.Mesh` with one face, as vertex pairs."""
    count = {}
    for f in mesh.faces:
        for i in range(len(f)):
            a, b = int(f[i]), int(f[(i + 1) % len(f)])
            key = (min(a, b), max(a, b))
            count[key] = count.get(key, 0) + 1
    return [e for e, c in count.items() if c == 1]


def component_nearest(mesh, point):
    """(vertices, faces) of the connected part of a mesh whose centre is nearest to a point; the faces index the
    returned vertices, which keep their order."""
    parent = list(range(len(mesh.vertices)))

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    for a, b in mesh.edges:
        ra, rb = find(int(a)), find(int(b))
        if ra != rb:
            parent[ra] = rb
    root = np.array([find(i) for i in range(len(mesh.vertices))])
    best = None
    for r in np.unique(root):
        idx = np.flatnonzero(root == r)
        d = float(np.linalg.norm(mesh.vertices[idx].mean(0) - np.asarray(point, np.float64)))
        if best is None or d < best[0]:
            best = (d, idx)
    idx = best[1]
    inside = set(idx.tolist())
    faces = [tuple(int(np.searchsorted(idx, v)) for v in f) for f in mesh.faces if int(f[0]) in inside]
    return mesh.vertices[idx], faces


def box_sharpness(mesh, half) -> tuple:
    """How well a mesh keeps the 12 edges and 8 corners of the box with these half sizes: (median distance from
    points on the box edges to the nearest output edge that runs along them, the share of those points within 0.05,
    the largest distance from a corner to the nearest vertex), distances in median output edges."""
    half = np.asarray(half, np.float64)
    samples, directions = [], []
    for axis in range(3):
        for s1 in (-1, 1):
            for s2 in (-1, 1):
                t = np.linspace(-.9, .9, 60) * half[axis]
                p = np.zeros((len(t), 3))
                p[:, axis] = t
                p[:, (axis + 1) % 3] = s1 * half[(axis + 1) % 3]
                p[:, (axis + 2) % 3] = s2 * half[(axis + 2) % 3]
                d = np.zeros(3)
                d[axis] = 1
                samples.append(p)
                directions.append(np.tile(d, (len(t), 1)))
    samples, directions = np.vstack(samples), np.vstack(directions)
    a = mesh.vertices[mesh.edges[:, 0]]
    d = mesh.edge_vectors
    dd = np.maximum((d * d).sum(1), 1e-300)
    unit = d / np.sqrt(dd)[:, None]
    out = np.empty(len(samples))
    for i in range(0, len(samples), 256):
        part = samples[i:i + 256]
        t = np.clip(((part[:, None, :] - a[None]) * d[None]).sum(2) / dd[None], 0, 1)
        distance = np.linalg.norm(part[:, None, :] - (a[None] + t[..., None] * d[None]), axis=2)
        along = np.abs((directions[i:i + 256, None, :] * unit[None]).sum(2)) >= math.cos(math.radians(30))
        out[i:i + 256] = np.where(along, distance, 1e9).min(1)
    out /= mesh.median_edge
    corners = np.array([[x * half[0], y * half[1], z * half[2]] for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)])
    corner = np.linalg.norm(corners[:, None, :] - mesh.vertices[None], axis=2).min(1) / mesh.median_edge
    return float(np.median(out)), float((out <= .05).mean()), float(corner.max())


class Stroke:
    """A stroke in the units of the mesh, as the core gets it."""

    def __init__(self, kind, points, normals=None, closed=False, radius=0.0, strength=1.0, size_multiplier=1.0):
        self.kind = kind.upper()
        self.points = np.asarray(points, np.float64).reshape(-1, 3)
        self.normals = np.zeros_like(self.points) if normals is None else np.asarray(normals, np.float64).reshape(-1, 3)
        self.closed = bool(closed)
        self.radius = float(radius)
        self.strength = float(strength)
        self.size_multiplier = float(size_multiplier)


def from_asset(stroke, nominal_edge: float) -> Stroke:
    """`core.exchange.Stroke` of tests/assets.py to a stroke in mesh units."""
    radius = float(stroke.radius) * (nominal_edge if stroke.radius_in_edges else 1.0)
    return Stroke(stroke.kind, stroke.points, stroke.normals, stroke.closed, radius, stroke.strength, stroke.size_multiplier)


def write_strokes(path: str, strokes) -> None:
    """The text format of the driver: S records, then the normals as N records."""
    with open(path, 'w') as handle:
        for s in strokes:
            weight = s.size_multiplier if s.kind == 'DENSITY' else s.strength
            handle.write('S %s %.9g %.9g %d %d\n' % (s.kind.lower(), weight, s.radius, 1 if s.closed else 0, len(s.points)))
            for p in s.points:
                handle.write('%.9g %.9g %.9g\n' % tuple(p))
        for i, s in enumerate(strokes):
            handle.write('N %d %d\n' % (i, len(s.normals)))
            for n in s.normals:
                handle.write('%.9g %.9g %.9g\n' % tuple(n))


class Result:
    def __init__(self):
        self.ok = False
        self.returncode = None
        self.stdout = ''
        self.stderr = ''
        self.seconds = 0.0          # the whole driver run, with reading and writing
        self.build_seconds = 0.0    # the working mesh
        self.solve_seconds = 0.0    # all solves of the run
        self.faces = 0
        self.quads = 0
        self.working_triangles = 0
        self.working_edge = 0.0
        self.singular = 0
        self.islands = []
        self.mesh = None
        self.strokes = []
        self.nominal_edge = 0.0
        self.flow = []
        self.loop = []
        self.size = []
        self.out = ''

    def summary(self) -> dict:
        def r(x, digits=3):
            return None if x is None else round(float(x), digits)
        return {'ok': self.ok, 'faces': self.faces, 'singular': self.singular, 'seconds': round(self.seconds, 2),
                'flow': [r(x, 2) for x in self.flow], 'loop': [r(x) for x in self.loop], 'size': [r(x) for x in self.size],
                'boundary': None if self.mesh is None else self.mesh.boundary_edges,
                'non_manifold': None if self.mesh is None else self.mesh.non_manifold_edges,
                'working_triangles': self.working_triangles}


def run_driver(obj: str, strokes_path: str | None, out: str, arguments, env=None, timeout: float = 900.0) -> Result:
    result = Result()
    result.out = out
    command = [driver(), obj, strokes_path or '-', out] + list(arguments)
    environment = dict(os.environ)
    environment.pop('RETOPRO_ENGINE_LOG', None)
    environment.update(env or {})
    start = time.time()
    done = subprocess.run(command, capture_output=True, text=True, timeout=timeout, env=environment)
    result.seconds = time.time() - start
    result.returncode, result.stdout, result.stderr = done.returncode, done.stdout, done.stderr
    for line in done.stdout.splitlines():
        if line.startswith('ok='):
            fields = dict(item.split('=', 1) for item in line.split())
            result.ok = fields.get('ok') == '1'
            result.faces = int(fields.get('faces', 0))
            result.quads = int(fields.get('quads', 0))
            result.working_triangles = int(fields.get('iso_tris', 0))
            result.working_edge = float(fields.get('working_edge', 0))
            result.singular = int(fields.get('singular', 0))
        elif line.startswith('island '):
            fields = dict(item.split('=', 1) for item in line.split() if '=' in item)
            result.islands.append({k: float(v) if '.' in v else int(v) for k, v in fields.items()})
        elif line.startswith('times:'):
            fields = dict(item.split('=', 1) for item in line.split() if '=' in item)
            result.build_seconds = float(fields.get('build_ms', 0)) / 1000
            result.solve_seconds = float(fields.get('solve_ms', 0)) / 1000
    if done.returncode == 0 and os.path.isfile(out + '_quad.obj'):
        result.mesh = gm.read_obj(out + '_quad.obj')
    return result


def measure(result: Result, strokes, nominal_edge: float) -> Result:
    result.strokes = list(strokes)
    result.nominal_edge = nominal_edge
    n = len(result.strokes)
    result.flow, result.loop, result.size = [None] * n, [None] * n, [None] * n
    if result.mesh is None or not n:
        return result
    result.flow = gm.flow_errors(result.mesh, result.strokes, nominal_edge)
    result.loop = [gm.loop_coverage(result.mesh, s, nominal_edge) if s.kind == 'LOOP' else None for s in result.strokes]
    result.size = gm.achieved_sizes(result.mesh, result.strokes)
    return result


class Scenes:
    """Writes scenes and strokes to a directory, runs the driver on them and measures."""

    def __init__(self, directory: str | None = None):
        self._lock = threading.Lock()
        self._temporary = None
        if directory is None:
            self._temporary = tempfile.TemporaryDirectory(prefix='retopro-core-')
            directory = self._temporary.name
        os.makedirs(directory, exist_ok=True)
        self.directory = directory
        self._meshes = {}
        self._count = 0

    def close(self) -> None:
        if self._temporary is not None:
            self._temporary.cleanup()
            self._temporary = None

    def mesh(self, name: str, co=None, tris=None):
        """(obj path, area) of an asset of tests/assets.py, or of the given mesh under that name."""
        with self._lock:    # runs may come from several threads, and a scene is written once
            if name not in self._meshes:
                if co is None:
                    co, tris = getattr(assets(), name)()
                path = os.path.join(self.directory, name + '.obj')
                write_obj(path + '.part', co, tris)
                os.replace(path + '.part', path)
                self._meshes[name] = (path, area(co, tris), np.asarray(co, np.float64), np.asarray(tris))
            return self._meshes[name][0], self._meshes[name][1]

    def geometry(self, name: str):
        self.mesh(name)
        return self._meshes[name][2], self._meshes[name][3]

    def asset_strokes(self, name: str, kind: str, quads: int, radius_in_edges=None, jitter: float = 0.0,
                      size_multiplier: float = .5, strength: float = 1.0):
        _, surface = self.mesh(name)
        nominal = math.sqrt(surface / quads)
        options = {'radius_in_edges': radius_in_edges, 'quads': quads, 'size_multiplier': size_multiplier}
        if jitter:
            options['jitter'] = jitter
        made = getattr(assets(), name + '_strokes')(kind, **options)
        strokes = [from_asset(s, nominal) for s in made]
        for s in strokes:
            s.strength = strength
        return strokes

    def run(self, name: str, strokes=(), quads: int = 2000, preset: str = 'neutral', arguments=(), tag: str | None = None,
            env=None) -> Result:
        obj, surface = self.mesh(name)
        with self._lock:
            self._count += 1
            out = os.path.join(self.directory, tag or '%s_%d' % (name, self._count))
        strokes = list(strokes)
        strokes_path = None
        if strokes:
            strokes_path = out + '.strokes'
            write_strokes(strokes_path, strokes)
        adaptivity, anisotropy, sharp = PRESETS[preset]
        base = ['quads=%d' % quads, 'adapt=%g' % adaptivity, 'aniso=%g' % anisotropy, 'sharp=%g' % sharp]
        result = run_driver(obj, strokes_path, out, base + list(arguments), env=env)
        return measure(result, strokes, math.sqrt(surface / quads))


def main(argv) -> int:
    if len(argv) < 2 or driver() is None:
        print(__doc__)
        return 2
    name, kind = argv[0], argv[1].upper()
    options = {'quads': '2000', 'preset': 'neutral', 'radius_edges': '', 'jitter': '0', 'multiplier': '.5', 'dir': ''}
    passed = []
    for item in argv[2:]:
        key, _, value = item.partition('=')
        if key in options:
            options[key] = value
        else:
            passed.append(item)
    scenes = Scenes(options['dir'] or None)
    quads = int(options['quads'])
    strokes = []
    if kind != 'NONE':
        strokes = scenes.asset_strokes(name, kind, quads, float(options['radius_edges']) if options['radius_edges'] else None,
                                       float(options['jitter']), float(options['multiplier']))
    result = scenes.run(name, strokes, quads, options['preset'], passed)
    print(json.dumps(result.summary()))
    if result.returncode != 0:
        sys.stderr.write(result.stderr[-2000:])
    if not options['dir']:
        scenes.close()
    return 0 if result.ok else 1


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
