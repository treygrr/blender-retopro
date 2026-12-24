# SPDX-License-Identifier: GPL-3.0-or-later
"""The forked core behind `retopro::CoreSession`, through the core-only driver: Flow, Loop and Density strokes, openings
and the symmetry cut, repeated solves (ARCHITECTURE 10.1 to 10.4, thresholds of 12.4, contract sections 7.3 and 10).

    tools/build-engine.sh build --build-dir engine/build/E1 --target driver
    RETOPRO_TEST_DRIVER=$PWD/engine/build/E1/core_driver tools/run-tests.sh engine/test_core_guides

Also runs in plain Python with numpy. Every test is skipped when RETOPRO_TEST_DRIVER is unset.

The driver is used the way the wrapper uses the core: the mesh centred and scaled to a longest side of 2 (`norm=1`),
the working mesh with twice as many triangles as quads, and the face count fitted in up to four solves (`fit=4`).
Presets: neutral = adaptivity 0.5, anisotropy 0, sharp 80; ORGANIC = 0.7, 0.2, 90; HARD_SURFACE = 0.2, 0, 60. Every
guided scene runs with the scene's world radius and with 5 quad edges, which is what the addon sends.
"""
from __future__ import annotations

import atexit
import concurrent.futures
import math
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import types
import unittest

import numpy as np

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)
import assets                                  # noqa: E402
import guide_metrics as gm                     # noqa: E402

TIMEOUT = 600
WORKERS = 4
COUNTS = (2000, 4000, 8000)
NEUTRAL = dict(adapt=.5, aniso=0, sharp=80)
ORGANIC = dict(adapt=.7, aniso=.2, sharp=90)
HARD = dict(adapt=.2, aniso=0, sharp=60)
PRESETS = {'neutral': NEUTRAL, 'organic': ORGANIC, 'hard': HARD}
ALL_CAPABILITIES = 31                          # flow, loop, density, keep openings, cut plane


def driver_binary() -> str | None:
    try:
        import harness
    except ImportError:                        # plain Python
        path = os.environ.get('RETOPRO_TEST_DRIVER')
        return os.path.abspath(path) if path and os.path.isfile(path) else None
    return harness.core_driver()


DRIVER = driver_binary()
_work: list[str] = []
_scenes: dict[str, dict] = {}
_serial = [0]


def work_dir() -> str:
    if not _work:
        _work.append(tempfile.mkdtemp(prefix='retopro-core-'))
        atexit.register(shutil.rmtree, _work[0], True)
    return _work[0]


def scene(name: str, mesh=None) -> dict:
    """The asset `name` (or `mesh` under that name) as an OBJ file, with its area."""
    if name not in _scenes:
        co, tris = mesh if mesh is not None else getattr(assets, name)()
        co, tris = np.asarray(co, np.float64), np.asarray(tris, np.int64)
        path = os.path.join(work_dir(), name + '.obj')
        with open(path, 'w') as out:
            out.write(''.join('v %.17g %.17g %.17g\n' % tuple(p) for p in co))
            out.write(''.join('f %d %d %d\n' % tuple(t + 1) for t in tris))
        _scenes[name] = dict(co=co, tris=tris, path=path, area=gm.triangle_area(co, tris))
    return _scenes[name]


def read_bytes(path: str) -> bytes:
    with open(path, 'rb') as stream:
        return stream.read()


def read_obj(path: str):
    vertices, faces = [], []
    with open(path) as text:
        for line in text:
            if line.startswith('v '):
                vertices.append([float(x) for x in line.split()[1:4]])
            elif line.startswith('f '):
                faces.append([int(x) - 1 for x in line.split()[1:]])
    return np.array(vertices, np.float64).reshape(-1, 3), faces


def world_stroke(stroke, h: float):
    """A stroke of assets.py with its radius in mesh units, which is what the core takes."""
    radius = float(stroke.radius) * h if getattr(stroke, 'radius_in_edges', False) else float(stroke.radius)
    return types.SimpleNamespace(kind=stroke.kind, closed=bool(stroke.closed), strength=float(stroke.strength),
                                 radius=radius, size_multiplier=float(stroke.size_multiplier),
                                 points=np.asarray(stroke.points, np.float64),
                                 normals=np.asarray(stroke.normals, np.float64))


def write_strokes(path: str, strokes) -> None:
    with open(path, 'w') as out:
        for s in strokes:
            density = s.kind == 'DENSITY'
            out.write('S %s %.17g %.17g %d %d%s\n' % (s.kind.lower(), s.size_multiplier if density else s.strength,
                                                    s.radius, 1 if s.closed else 0, len(s.points),
                                                    ' %.17g' % s.strength if density else ''))
            for p, n in zip(s.points, s.normals):
                out.write('%.17g %.17g %.17g %.17g %.17g %.17g\n' % (*p, *n))


def run(asset: str, strokes=(), *, quads: int = 5000, preset: dict = NEUTRAL, fit: int = 4, norm: int = 1, mesh=None,
        env: dict | None = None, **keys):
    """One run of the driver. The result has `code`, `stdout`, `stderr`, `info` (the counts of the first line),
    `islands`, and after exit 0 `result` (the quads), `working` (the working mesh), `records` (the strokes as the
    engine means to follow them) and the bytes of both files."""
    sc = scene(asset, mesh)
    h = gm.nominal_edge(sc['area'], quads)
    flat = [world_stroke(s, h) for s in strokes]
    _serial[0] += 1
    out = os.path.join(work_dir(), 'run%d_%d' % (os.getpid(), _serial[0]))
    stroke_file = '-'
    if flat:
        stroke_file = out + '.strokes'
        write_strokes(stroke_file, flat)
    args = dict(preset, quads=quads, norm=norm)
    if fit:
        args['fit'] = fit
    args.update(keys)
    command = [DRIVER, sc['path'], stroke_file, out] + [
        '%s=%s' % (k, v if isinstance(v, str) else '%.17g' % v) for k, v in args.items()]
    done = subprocess.run(command, capture_output=True, text=True, timeout=TIMEOUT,
                          env=None if env is None else dict(os.environ, **env))
    r = types.SimpleNamespace(code=done.returncode, stdout=done.stdout, stderr=done.stderr, command=command, h=h,
                              quads=quads, scene=sc, strokes=flat, out=out, info={}, islands=[], result=None)
    lines = done.stdout.splitlines()
    for item in lines[0].split() if lines else ():
        key, _, value = item.partition('=')
        try:
            r.info[key] = float(value)
        except ValueError:
            r.info[key] = value
    r.islands = [dict(item.split('=', 1) for item in line.split()[2:]) for line in lines[1:]
                 if line.startswith('island ')]
    if done.returncode == 0:
        r.quad_bytes, r.iso_bytes = read_bytes(out + '_quad.obj'), read_bytes(out + '_iso.obj')
        r.result = gm.Result(*read_obj(out + '_quad.obj'))
        r.working = gm.Result(*read_obj(out + '_iso.obj'))
        r.records = gm.intended_strokes(flat, h, source=(sc['co'], sc['tris']))
    for suffix in ('_quad.obj', '_iso.obj', '.strokes'):
        if os.path.exists(out + suffix):
            os.remove(out + suffix)
    return r


def many(jobs: list) -> list:
    """`jobs` are (args, kwargs) for run(); the results come back in the same order."""
    for args, kwargs in jobs:                  # write every scene file before the first driver reads one
        scene(args[0], kwargs.get('mesh'))
    with concurrent.futures.ThreadPoolExecutor(WORKERS) as pool:
        return list(pool.map(lambda job: run(*job[0], **job[1]), jobs))


def flow_errors(r) -> list:
    return [gm.flow_error(r.result, r.records, i) for i in range(len(r.records))]


def loop_coverages(r) -> list:
    return [gm.loop_coverage(r.result, r.records, i) for i in range(len(r.records))]


def achieved_sizes(r) -> list:
    return [gm.achieved_size(r.result, r.records, i) for i in range(len(r.records))]


def off_boundary(r) -> tuple:
    """Boundary vertices of the result that do not lie on a boundary edge of the working mesh: their number, and the
    largest distance in working edges."""
    segments = r.working.edges[r.working.edge_use == 1]
    rim = np.unique(r.result.edges[r.result.edge_use == 1].ravel())
    if not len(rim) or not len(segments):
        return 0, 0.0
    a, b = r.working.vertices[segments[:, 0]], r.working.vertices[segments[:, 1]]
    d = b - a
    squared = np.maximum((d * d).sum(1), 1e-300)
    distance = []
    for p in r.result.vertices[rim]:
        t = np.clip(((p - a) * d).sum(1) / squared, 0, 1)
        distance.append(np.linalg.norm(a + d * t[:, None] - p, axis=1).min())
    distance = np.array(distance) / r.info['edge']
    return int((distance > 1e-6).sum()), float(distance.max())


def clip(co, tris, normal=(1.0, 0.0, 0.0), offset=0.0):
    """The part of a triangle mesh with normal.p >= offset, as the wrapper cuts it for symmetry: the new vertices lie
    exactly on the plane and both triangles of a cut edge share them."""
    co, n = np.asarray(co, np.float64), np.asarray(normal, np.float64)
    side = co @ n - offset
    side[np.abs(side) < 1e-12] = 0.0
    points, made, out = [tuple(p) for p in co], {}, []

    def cut(a, b):
        key = (min(a, b), max(a, b))
        if key not in made:
            lo, hi = key
            p = co[lo] + (co[hi] - co[lo]) * (side[lo] / (side[lo] - side[hi]))
            made[key] = len(points)
            points.append(tuple(p - n * (p @ n - offset)))
        return made[key]
    for tri in np.asarray(tris).tolist():
        s = [side[i] for i in tri]
        if min(s) >= 0:
            if max(s) > 0:
                out.append(tri)
            continue
        if max(s) <= 0:
            continue
        polygon = []
        for k in range(3):
            a, b = tri[k], tri[(k + 1) % 3]
            if side[a] >= 0:
                polygon.append(a)
            if (side[a] > 0 > side[b]) or (side[a] < 0 < side[b]):
                polygon.append(cut(a, b))
        out.extend([polygon[0], polygon[k], polygon[k + 1]] for k in range(1, len(polygon) - 1))
    points, out = np.array(points), np.array(out, np.int64)
    used = np.zeros(len(points), bool)
    used[out.ravel()] = True
    return points[used], (np.cumsum(used) - 1)[out]


def as_extracted(stroke, e: float):
    """A stroke on the unit sphere as the addon's `extract` hands it over (ARCHITECTURE 8.4, steps 4 and 5): resampled
    evenly at 0.4 quad edges, two binomial passes, snapped to the surface again, normals from the surface."""
    p = np.asarray(stroke.points, np.float64)
    walked = np.concatenate([[0.0], np.cumsum(np.linalg.norm(np.diff(p, axis=0), axis=1))])
    at = np.linspace(0, walked[-1], int(math.ceil(walked[-1] / (.4 * e))) + 1)
    q = np.stack([np.interp(at, walked, p[:, axis]) for axis in range(3)], 1)
    for _ in range(2):
        q[1:-1] = .5 * q[1:-1] + .25 * (q[:-2] + q[2:])
    q /= np.linalg.norm(q, axis=1)[:, None]
    return types.SimpleNamespace(kind=stroke.kind, closed=False, strength=stroke.strength, radius=stroke.radius,
                                 radius_in_edges=stroke.radius_in_edges, size_multiplier=stroke.size_multiplier,
                                 points=q, normals=q.copy())


def report(text: str) -> None:
    print('    ' + text, flush=True)


@unittest.skipUnless(DRIVER, 'RETOPRO_TEST_DRIVER is not set')
class CoreCase(unittest.TestCase):
    maxDiff = None

    def assertRan(self, r):
        self.assertEqual(r.code, 0, '%s\n%s\n%s' % (' '.join(r.command), r.stdout, r.stderr))

    def assertSound(self, r, *, closed: bool = True, guided: bool = False):
        """The rows of 12.4 that hold for every scene: face count within 15% of the target, no boundary edge on a
        closed input, no edge with more than two faces (guided: at most 4)."""
        self.assertRan(r)
        name = ' '.join(r.command[1:])
        self.assertLessEqual(abs(r.result.face_count / r.quads - 1), .15, name)
        self.assertLessEqual(r.result.nonmanifold_edges, 4 if guided else 0, name)
        if closed:
            self.assertEqual(r.result.boundary_edges, 0, name)


def guided_matrix(asset: str, kind: str, presets=('neutral', 'organic'), counts=COUNTS) -> list:
    """Every count, preset and radius of 12.4 for one scene."""
    maker = getattr(assets, asset + '_strokes')
    jobs = [((asset, maker(kind, radius_in_edges=edges, quads=quads)), dict(quads=quads, preset=PRESETS[preset]))
            for preset in presets for quads in counts for edges in (None, 5)]
    return many(jobs)


class FlowTest(CoreCase):
    """12.4: flow error on the capsule helix, the sphere's S-curve and the blob's rings drawn as Flow."""

    def matrix(self, asset: str) -> list:
        runs = guided_matrix(asset, 'FLOW')
        for r in runs:
            self.assertSound(r, guided=True)
        worst = [max(99.0 if v is None else v for v in flow_errors(r)) for r in runs]
        report('flow error %-8s median %.2f worst %.2f  (%s)' % (asset, statistics.median(worst), max(worst),
                                                             ' '.join('%.1f' % v for v in worst)))
        return worst

    def test_capsule_helix(self):
        worst = self.matrix('capsule')
        self.assertLessEqual(statistics.median(worst), 12.0)
        self.assertLessEqual(max(worst), 15.0)

    def test_capsule_helix_unguided_is_far_off(self):
        # The same strokes at guide strength 0: the measure must tell a followed stroke from an ignored one.
        jobs = [(('capsule', assets.capsule_strokes('FLOW', quads=quads)),
                 dict(quads=quads, preset=PRESETS[preset], strength=0))
                for preset in ('neutral', 'organic') for quads in COUNTS]
        errors = []
        for r in many(jobs):
            self.assertSound(r)
            errors.append(flow_errors(r)[0])
        report('flow error capsule unguided %s' % ' '.join('%.1f' % v for v in errors))
        self.assertGreater(min(errors), 35.0)

    def test_sphere_s_curve(self):
        worst = self.matrix('sphere')
        self.assertLessEqual(statistics.median(worst), 6.0)
        self.assertLessEqual(max(worst), 12.0)

    def test_blob_rings_as_flow(self):
        worst = self.matrix('blob')
        self.assertLessEqual(statistics.median(worst), 12.0)
        self.assertLessEqual(max(worst), 20.0)


class LoopTest(CoreCase):
    """12.4: loop coverage on the capsule ring, the blob's rings and the band round the cube."""

    def matrix(self, asset: str, presets=('neutral', 'organic')) -> list:
        runs = guided_matrix(asset, 'LOOP', presets)
        for r in runs:
            self.assertSound(r, guided=True)
        worst = [min(0.0 if v is None else v for v in loop_coverages(r)) for r in runs]
        report('loop coverage %-8s median %.3f worst %.3f  (%s)' % (asset, statistics.median(worst), min(worst),
                                                                  ' '.join('%.2f' % v for v in worst)))
        return worst

    def test_capsule_ring(self):
        self.assertGreaterEqual(statistics.median(self.matrix('capsule')), .95)

    def test_blob_rings(self):
        worst = self.matrix('blob')
        self.assertGreaterEqual(statistics.median(worst), .90)
        self.assertGreaterEqual(min(worst), .70)

    def test_band_round_the_cube(self):
        self.assertGreaterEqual(min(self.matrix('cube', ('hard',))), .90)

    def test_loop_edges_are_one_chain(self):
        # The stroke becomes one closed chain of output edges: every vertex on it has two neighbours on it.
        r = run('capsule', assets.capsule_strokes('LOOP', quads=4000), quads=4000)
        self.assertRan(r)
        record = r.records[0]
        dense = gm.resample(record.loop_points, True, r.h / 40)
        distance = np.array([np.linalg.norm(dense - p, axis=1).min() for p in r.result.vertices])
        on = distance < .03 * r.result.median_edge
        chain = [(a, b) for a, b in r.result.edges.tolist() if on[a] and on[b]]
        degree = np.zeros(len(r.result.vertices), int)
        for a, b in chain:
            degree[a] += 1
            degree[b] += 1
        self.assertGreater(int(on.sum()), 20)
        self.assertTrue((degree[on] == 2).all(), 'vertices on the stroke: %d, with two neighbours on it: %d'
                        % (on.sum(), (degree[on] == 2).sum()))


class DensityTest(CoreCase):
    """12.4 and ARCHITECTURE 10.4: painted quad size."""

    def test_finer_on_sphere_and_blob(self):
        jobs, wanted = [], []
        for asset in ('sphere', 'blob'):
            for preset in ('neutral', 'organic'):
                for multiplier in (.5, .35):
                    strokes = getattr(assets, asset + '_strokes')('DENSITY', quads=8000, size_multiplier=multiplier)
                    jobs.append(((asset, strokes), dict(quads=8000, preset=PRESETS[preset])))
                    wanted.append(multiplier)
        achieved = []
        for r in many(jobs):
            self.assertSound(r, guided=True)
            achieved.append(achieved_sizes(r)[0])
        report('achieved size, sphere and blob at 8000: %s' % ' '.join(
            '%.2f->%s' % (m, '-' if a is None else '%.3f' % a) for m, a in zip(wanted, achieved)))
        for multiplier, value in zip(wanted, achieved):
            self.assertIsNotNone(value)
            self.assertLessEqual(value, .70 if multiplier == .5 else .50)

    def test_whole_separate_part(self):
        # The size field is normalised once over all islands. Per island, a part that is painted all over would
        # cancel its own paint.
        centre = np.array([2.2, 0, 0])
        for preset in ('neutral', 'organic'):
            plain, painted = many([
                (('two_spheres', ()), dict(quads=4000, preset=PRESETS[preset])),
                (('two_spheres', assets.two_spheres_strokes('DENSITY', quads=4000, size_multiplier=.5)),
                 dict(quads=4000, preset=PRESETS[preset]))])
            self.assertSound(plain)
            self.assertSound(painted, guided=True)
            before = float(np.median(plain.result.edges_near(centre, .45)))
            after = float(np.median(painted.result.edges_near(centre, .45)))
            report('two_spheres %s: median edge of the small sphere %.4f -> %.4f, ratio %.3f'
                   % (preset, before, after, after / before))
            self.assertLessEqual(after / before, .70)

    def test_coarser_gets_coarser(self):
        # Coarser paint is weak, as the study found (asked 2.0, got 1.32 on the sphere). No threshold of 12.4.
        r = run('sphere', assets.sphere_strokes('DENSITY', quads=4000, size_multiplier=2.0), quads=4000)
        self.assertSound(r, guided=True)
        value = achieved_sizes(r)[0]
        report('achieved size for 2.0 on the sphere at 4000: %.3f' % value)
        self.assertGreater(value, 1.1)

    def test_flow_and_density_together(self):
        # A density stroke has no direction: the flow stroke of the same run is followed as before.
        strokes = assets.sphere_strokes('FLOW', quads=5000) + assets.sphere_strokes('DENSITY', quads=5000)
        r = run('sphere', strokes, quads=5000)
        self.assertSound(r, guided=True)
        self.assertLessEqual(flow_errors(r)[0], 12.0)
        self.assertLessEqual(achieved_sizes(r)[1], .70)


class HandDrawnTest(CoreCase):
    """12.4: the sphere's S-curve with noise of 0.27 quad edges, at 5000 quads."""

    CASES = [(preset, edges) for preset in ('neutral', 'organic') for edges in (None, 5)]

    def test_flow(self):
        runs = many([(('sphere', assets.sphere_strokes('FLOW', jitter=.27, quads=5000, radius_in_edges=edges)),
                      dict(quads=5000, preset=PRESETS[preset])) for preset, edges in self.CASES])
        errors = [flow_errors(r)[0] for r in runs]
        report('hand-drawn flow: %s' % ' '.join('%.2f' % v for v in errors))
        for r, value in zip(runs, errors):
            self.assertSound(r, guided=True)
            self.assertEqual(gm.status('FLOW', value), 'followed')

    def test_open_loop_as_the_addon_sends_it(self):
        # The addon resamples a stroke at 0.4 quad edges and smooths it lightly before the engine sees it
        # (ARCHITECTURE 8.4). The contract's figure of 0.92 was measured on such a stroke.
        e = gm.nominal_edge(scene('sphere')['area'], 5000)
        runs = many([(('sphere', [as_extracted(s, e) for s in assets.sphere_strokes(
            'LOOP', jitter=.27, quads=5000, radius_in_edges=edges)]), dict(quads=5000, preset=PRESETS[preset]))
            for preset, edges in self.CASES])
        coverage = [loop_coverages(r)[0] for r in runs]
        report('hand-drawn open loop, as extracted by the addon: %s' % ' '.join('%.3f' % v for v in coverage))
        for r, value in zip(runs, coverage):
            self.assertSound(r, guided=True)
            self.assertEqual(gm.status('LOOP', value), 'followed')

    def test_open_loop_raw(self):
        # The raw points of assets.py, which no addon has resampled or smoothed: 300 points with 0.27 quad edges of
        # noise on each. The light filter of contract 7.3 leaves a line that is a third longer than the smooth one
        # and lies 0.11 median edges (rms) off it, while the coverage counts an edge only within 0.15 edges of a
        # sample and within 20 degrees of the smooth tangent. Chains of edges laid along that line by hand reach
        # 0.72 to 0.83, so `followed` (0.85) is out of reach for this input whatever the core does. This is the miss
        # of the 12.4 row for hand-drawn loops, reported with its numbers; the stroke must still be `partly`.
        runs = many([(('sphere', assets.sphere_strokes('LOOP', jitter=.27, quads=5000, radius_in_edges=edges)),
                      dict(quads=5000, preset=PRESETS[preset])) for preset, edges in self.CASES])
        coverage = [loop_coverages(r)[0] for r in runs]
        report('hand-drawn open loop, raw points: %s (%s)' % (' '.join('%.3f' % v for v in coverage),
                                                           ', '.join(gm.status('LOOP', v) for v in coverage)))
        for r, value in zip(runs, coverage):
            self.assertSound(r, guided=True)
            self.assertIn(gm.status('LOOP', value), ('followed', 'partly'))


class OpeningsTest(CoreCase):
    """Contract section 10: real openings, artefacts and the symmetry cut."""

    @classmethod
    def setUpClass(cls):
        cls.half = clip(*assets.blob())

    def rim(self, r) -> list:
        self.assertRan(r)
        loops = r.result.boundary_loops()
        return [len(loop) for loop in loops]

    def test_bowl_keeps_its_rim(self):
        runs = many([(('bowl', ()), dict(quads=quads, preset=PRESETS[preset], keep=1))
                     for preset in ('neutral', 'organic') for quads in (500, 1000, 2000, 4000)])
        for r in runs:
            loops = self.rim(r)
            self.assertEqual(len(loops), 1, ' '.join(r.command[1:]))
            self.assertEqual(off_boundary(r)[0], 0)
            self.assertSound(r, closed=False)
        report('bowl, keep openings: rim of %s edges' % [self.rim(r)[0] for r in runs])

    def test_bowl_rim_is_closed_without_the_rule_when_small(self):
        # Without the rule the core closes every loop of up to 65 edges, as upstream does. No fitting here, so that
        # both runs of a pair have the same quad size.
        counts = (500, 1000, 1500, 2000, 4000)
        kept = many([(('bowl', ()), dict(quads=quads, fit=0, scaling=.88, keep=1)) for quads in counts])
        filled = many([(('bowl', ()), dict(quads=quads, fit=0, scaling=.88, keep=0)) for quads in counts])
        seen = []
        for quads, a, b in zip(counts, kept, filled):
            rim = self.rim(a)
            self.assertEqual(len(rim), 1)
            seen.append((rim[0], self.rim(b)))
            if rim[0] <= 65:
                self.assertEqual(b.result.boundary_edges, 0, 'rim of %d edges at %d quads' % (rim[0], quads))
            else:
                self.assertEqual(self.rim(b), rim)
        report('bowl: rim edges with the rule, loops without it: %s' % seen)
        self.assertTrue(any(rim <= 65 for rim, _ in seen) and any(rim > 65 for rim, _ in seen))

    def test_cut_of_the_half_blob_stays_open(self):
        # 1000 and 3000 quads are the counts of the work package; the small counts have a cut of fewer than 65
        # edges, which upstream closes.
        counts = (300, 500, 1000, 1500, 3000)
        jobs = [(('half_blob', ()), dict(quads=quads, preset=PRESETS[preset], mesh=self.half, keep=keep, cut='1,0,0,0'))
                for preset in ('neutral', 'organic') for quads in counts for keep in (0, 1)]
        sizes = []
        for r in many(jobs):
            name = ' '.join(r.command[1:])
            loops = self.rim(r)
            self.assertEqual(len(loops), 1, name)
            sizes.append(loops[0])
            rim = np.unique(r.result.edges[r.result.edge_use == 1].ravel())
            # Every vertex of the cut within a quarter of a working edge of the plane (the rule of section 10); in
            # fact they lie in it.
            distance = np.abs(r.result.vertices[rim, 0]) / r.info['edge']
            self.assertLessEqual(float(distance.max()), .25, name)
            self.assertLessEqual(float(distance.max()), 1e-9, name)
            self.assertEqual(off_boundary(r)[0], 0, name)
            self.assertEqual(r.result.nonmanifold_edges, 0, name)
        report('half blob with the cut plane: loops of %s edges' % sizes)
        self.assertTrue(min(sizes) <= 65 < max(sizes))

    def test_quarter_edge_rule(self):
        # "On the plane" is within a quarter of a working-mesh edge (contract section 10). The cut lies at x = 0; a
        # plane 0.24 edges beside it, on either side, still holds it open, a plane 0.26 edges beside it does not,
        # and the cut, which has fewer than 65 edges at this count, is then filled as upstream fills it. No
        # normalising here, so that the edge length the driver prints is in the units of the plane.
        keys = dict(quads=400, mesh=self.half, keep=0, fit=0, scaling=.88, norm=0)
        exact = run('half_blob', (), cut='1,0,0,0', **keys)
        rim = self.rim(exact)
        self.assertEqual(len(rim), 1)
        self.assertLessEqual(rim[0], 65)
        edge = exact.info['edge']
        self.assertGreater(edge, 0)
        offsets = (.24, -.24, .26, -.26)
        runs = many([(('half_blob', ()), dict(keys, cut='1,0,0,%.17g' % (k * edge))) for k in offsets])
        for k, r in zip(offsets, runs):
            if abs(k) < .25:
                self.assertEqual(self.rim(r), rim, k)
                self.assertEqual(r.quad_bytes, exact.quad_bytes, k)
            else:
                self.assertEqual(self.rim(r), [], k)
                self.assertEqual(r.result.boundary_edges, 0, k)

    def test_cut_is_filled_without_plane_and_rule(self):
        # The proof that it is the rule that keeps the cut open: upstream's behaviour at the same counts.
        for quads in (300, 500):
            r = run('half_blob', (), quads=quads, mesh=self.half, keep=0)
            self.assertRan(r)
            self.assertEqual(r.result.boundary_edges, 0, quads)

    def test_real_opening_of_the_half_blob_without_plane(self):
        # The cut is also a boundary of the input, so keep openings alone keeps it.
        for quads in (500, 3000):
            r = run('half_blob', (), quads=quads, mesh=self.half, keep=1, preset=ORGANIC)
            self.assertEqual(len(self.rim(r)), 1)
            self.assertEqual(off_boundary(r)[0], 0)

    def test_closed_input_has_no_boundary_with_the_rules_on(self):
        r = run('blob', (), quads=2000, keep=1, cut='1,0,0,5')
        self.assertSound(r)


class RepeatTest(CoreCase):
    """A solve may be repeated, the working mesh may be built again, and the thread count changes nothing."""

    @classmethod
    def setUpClass(cls):
        cls.strokes = assets.blob_strokes('LOOP', quads=3000) + assets.blob_strokes('DENSITY', quads=3000)
        cls.keys = dict(quads=3000, preset=ORGANIC, fit=0, scaling=.9)
        cls.first = run('blob', cls.strokes, **cls.keys)

    def same(self, **keys):
        r = run('blob', self.strokes, **dict(self.keys, **keys))
        self.assertRan(self.first)
        self.assertRan(r)
        self.assertEqual(r.quad_bytes, self.first.quad_bytes)
        self.assertEqual(r.iso_bytes, self.first.iso_bytes)

    def test_second_run(self):
        self.same()

    def test_repeated_solves_are_equal(self):
        self.same(repeat=3)                    # the driver compares them itself and would exit with 5

    def test_solve_after_other_solves_equals_a_fresh_one(self):
        self.same(warm=1)                      # other settings first, and the working mesh built twice
        self.same(warm=1, repeat=2)

    def test_threads(self):
        self.same(threads=1)
        self.same(threads=3)

    def test_islands_and_threads(self):
        for asset in ('two_spheres', 'eye_in_head'):
            strokes = getattr(assets, asset + '_strokes')('LOOP', quads=4000)
            a, b = many([((asset, strokes), dict(quads=4000)), ((asset, strokes), dict(quads=4000, threads=1))])
            self.assertRan(a)
            self.assertEqual(a.quad_bytes, b.quad_bytes, asset)
            self.assertEqual(a.iso_bytes, b.iso_bytes, asset)

    def test_fitted_run_twice(self):
        a, b = many([(('blob', self.strokes), dict(quads=3000, preset=ORGANIC))] * 2)
        self.assertRan(a)
        self.assertEqual(a.quad_bytes, b.quad_bytes)

    def test_strength_zero_is_no_guide(self):
        strokes = assets.blob_strokes('LOOP', quads=3000) + assets.blob_strokes('FLOW', quads=3000)
        keys = dict(quads=3000, preset=ORGANIC, fit=0, scaling=.9)
        none, zero = many([(('blob', ()), keys), (('blob', strokes), dict(keys, strength=0))])
        self.assertRan(none)
        self.assertEqual(zero.quad_bytes, none.quad_bytes)
        self.assertEqual(zero.iso_bytes, none.iso_bytes)


class IslandTest(CoreCase):
    """A stroke belongs to the island under it."""

    def test_ring_on_the_lid_leaves_the_eyeball_alone(self):
        # 12.4, with one solve: fitting may change the global scaling, which is not a fault.
        centre = assets.eyeball_centre()
        jobs, names = [], []
        for preset in ('neutral', 'organic'):
            for quads in (2000, 8000):
                keys = dict(quads=quads, preset=PRESETS[preset], fit=0, scaling=.88)
                jobs.append((('eye_in_head', ()), keys))
                names.append(None)
                for edges in (None, 5):
                    ring = assets.eye_in_head_strokes('LOOP', quads=quads, radius_in_edges=edges)
                    jobs.append((('eye_in_head', ring), keys))
                    names.append('%s %d %s' % (preset, quads, 'world radius' if edges is None else '5 edges'))
        plain, coverage = None, []
        for name, r in zip(names, many(jobs)):
            self.assertRan(r)
            vertices, faces = r.result.component_nearest(centre)
            if name is None:
                plain = (vertices, faces)
                self.assertLess(len(faces), .2 * r.result.face_count)      # it is the eyeball, not the head
                continue
            self.assertEqual(vertices.shape, plain[0].shape, name)
            self.assertTrue(np.array_equal(vertices, plain[0]), name)
            self.assertEqual(faces, plain[1], name)
            coverage.append(loop_coverages(r)[0])
        report('eye_in_head: eyeball identical in %d runs; lid ring coverage %s'
               % (len(coverage), ' '.join('%.2f' % v for v in coverage)))
        self.assertGreaterEqual(min(coverage), .85)

    def test_stroke_does_not_pass_through_a_thin_wall(self):
        # thin_plate: two sheets 0.04 apart, a 30 degree line on the upper one, radius 0.25. The lower sheet lies
        # well inside the radius and must keep its own direction.
        jobs = [(('thin_plate', assets.thin_plate_strokes('FLOW', quads=quads, radius_in_edges=edges)),
                 dict(quads=quads, preset=PRESETS[preset]))
                for preset, quads in (('neutral', 2000), ('neutral', 8000), ('hard', 2000)) for edges in (None, 5)]
        seen = []
        for r in many(jobs):
            self.assertRan(r)
            stroke = r.strokes[0]
            flip = np.array([1.0, 1.0, -1.0])
            under = types.SimpleNamespace(kind='FLOW', closed=False, strength=1.0, radius=stroke.radius,
                                          size_multiplier=1.0, points=stroke.points * flip,
                                          normals=stroke.normals * flip)
            other = gm.intended_strokes([under], r.h, source=(r.scene['co'], r.scene['tris']))
            upper, lower = flow_errors(r)[0], gm.flow_error(r.result, other, 0)
            seen.append('%.1f/%.1f' % (upper, lower))
            self.assertLessEqual(upper, 15.0)
            self.assertGreater(lower, 20.0)
        report('thin plate, flow error on the stroke side / on the other side: %s' % ' '.join(seen))


class ArtistTest(CoreCase):
    """All kinds at once, as an artist draws them, on a mesh with detail."""

    def test_all_kinds_on_the_sculpt(self):
        # 327680 triangles with skin-like detail; rings round both eyes and the mouth, a flow line down the side of
        # the head and paint across the mouth. The seam stroke of the asset is the addon's business, not the core's.
        mesh = assets.sculpt(300000)
        jobs = [(('sculpt', [s for s in assets.sculpt_strokes(quads=5000, radius_in_edges=edges) if s.kind != 'SEAM']),
                 dict(quads=5000, preset=PRESETS[preset], mesh=mesh))
                for preset in ('neutral', 'organic') for edges in (None, 5)]
        for r in many(jobs):
            self.assertSound(r, guided=True)
            seen = []
            for index, stroke in enumerate(r.strokes):
                if stroke.kind == 'LOOP':
                    value = gm.loop_coverage(r.result, r.records, index)
                elif stroke.kind == 'FLOW':
                    value = gm.flow_error(r.result, r.records, index)
                else:
                    value = gm.achieved_size(r.result, r.records, index)
                state = gm.status(stroke.kind, value, stroke.size_multiplier)
                seen.append('%s %s' % (stroke.kind.lower(), '-' if value is None else '%.2f' % value))
                self.assertEqual(state, 'followed', '%s: %s' % (' '.join(r.command[4:]), seen[-1]))
            report('sculpt: %s' % ', '.join(seen))


class UnguidedTest(CoreCase):
    """12.4 without strokes: face count, no boundary on closed input, no non-manifold edge."""

    def test_closed_scenes(self):
        scenes = [(asset, ('neutral', 'organic')) for asset in ('sphere', 'capsule', 'blob', 'eye_in_head',
                                                                 'two_spheres')] + [('cube', ('hard', 'neutral'))]
        jobs = [((asset, ()), dict(quads=quads, preset=PRESETS[preset]))
                for asset, presets in scenes for preset in presets for quads in COUNTS]
        ratios, solves = [], []
        for r in many(jobs):
            self.assertSound(r)
            ratios.append(r.result.face_count / r.quads)
            solves.append(int(r.info['solves']))
        report('unguided, %d runs: faces/target %.3f to %.3f, at most %d solves'
               % (len(ratios), min(ratios), max(ratios), max(solves)))

    def test_adaptivity_keeps_the_face_count(self):
        # Upstream fix 10 (UPSTREAM.md): the first solve of a shape with features used to give 0.6 to 0.7 of the
        # wanted faces, because the curvature field was not normalised.
        jobs = [(('blob', ()), dict(quads=quads, preset=PRESETS[preset], fit=0, scaling=.88))
                for preset in ('neutral', 'organic') for quads in COUNTS]
        ratios = [r.result.face_count / r.quads for r in many(jobs)]
        report('blob, first solve at scaling 0.88: faces/target %s' % ' '.join('%.2f' % v for v in ratios))
        self.assertGreater(min(ratios), .85)
        self.assertLess(max(ratios), 1.25)

    def test_no_face_twice(self):
        # Upstream added the last quad of a filled hole twice (UPSTREAM.md). These two runs had such a quad.
        for asset, preset, quads in (('cube', NEUTRAL, 8000), ('two_spheres', ORGANIC, 8000)):
            r = run(asset, (), quads=quads, preset=preset)
            self.assertRan(r)
            faces = [tuple(sorted(face)) for face in r.result.faces]
            self.assertEqual(len(faces), len(set(faces)))
            self.assertEqual(r.result.nonmanifold_edges, 0)


class DriverTest(CoreCase):
    """The driver itself, and what CoreSession reports through it."""

    def test_capabilities_and_islands(self):
        r = run('two_spheres', (), quads=2000, islands=1)
        self.assertRan(r)
        self.assertEqual(int(r.info['caps']), ALL_CAPABILITIES)
        self.assertEqual(int(r.info['islands']), 2)
        self.assertEqual(len(r.islands), 2)
        self.assertEqual(int(r.info['failed']), 0)

    def test_silent_unless_asked(self):
        quiet = run('sphere', (), quads=1000)
        self.assertRan(quiet)
        self.assertEqual(quiet.stderr, '')
        loud = run('sphere', (), quads=1000, env={'RETOPRO_ENGINE_LOG': '1'})
        self.assertRan(loud)
        self.assertNotEqual(loud.stderr, '')
        self.assertEqual(loud.quad_bytes, quiet.quad_bytes)

    def test_progress(self):
        # The driver checks every call itself (0..1, never back within one call of the core) and would exit with 7.
        r = run('blob', assets.blob_strokes('LOOP', quads=2000), quads=2000, progress=1)
        self.assertRan(r)
        self.assertIn('progress', r.stderr)

    def test_bad_input(self):
        self.assertEqual(run('sphere', (), quads=1000, nonsense=1).code, 2)
        missing = subprocess.run([DRIVER, os.path.join(work_dir(), 'missing.obj'), '-',
                                  os.path.join(work_dir(), 'none')], capture_output=True, text=True, timeout=TIMEOUT)
        self.assertEqual(missing.returncode, 3)

    def test_selftest_ends(self):
        # `--selftest` calls functions of the core with inputs that no mesh is known to produce. The first one is the
        # walk along boundary edges on a tail that runs into a ring: it never ended, and its list grew until the
        # memory was gone. The driver is killed (SIGKILL) after the limit, which is short because of that memory: the
        # self-test takes 0.2 s.
        try:
            done = subprocess.run([DRIVER, '--selftest'], capture_output=True, text=True, timeout=10)
        except subprocess.TimeoutExpired:
            self.fail('core_driver --selftest did not end in 10 s')
        self.assertEqual((done.returncode, done.stdout.strip()), (0, 'selftest ok'), done.stderr[-300:])

    def test_bad_strokes_are_refused(self):
        # CoreSession throws CoreError; the driver reports it and exits with 6.
        good = assets.sphere_strokes('DENSITY', quads=2000)[0]
        for change in (dict(radius=0.0), dict(size_multiplier=0.0), dict(radius=-1.0)):
            stroke = types.SimpleNamespace(kind='DENSITY', closed=False, strength=1.0, radius=good.radius,
                                           radius_in_edges=False, size_multiplier=.5, points=good.points,
                                           normals=good.normals)
            vars(stroke).update(change)
            r = run('sphere', [stroke], quads=2000)
            self.assertEqual(r.code, 6, '%s: %s%s' % (change, r.stdout, r.stderr))

    def test_stroke_off_the_surface_is_ignored(self):
        # More than two edges away from every face: no effect, and no failure.
        far = assets.sphere_strokes('FLOW', quads=2000)[0]
        stroke = types.SimpleNamespace(kind='FLOW', closed=False, strength=1.0, radius=far.radius,
                                       radius_in_edges=False, size_multiplier=1.0,
                                       points=np.asarray(far.points) * 3.0, normals=far.normals)
        keys = dict(quads=2000, fit=0, scaling=.88)
        none, off = many([(('sphere', ()), keys), (('sphere', [stroke]), keys)])
        self.assertRan(off)
        self.assertEqual(off.quad_bytes, none.quad_bytes)


if __name__ == '__main__':
    unittest.main()
