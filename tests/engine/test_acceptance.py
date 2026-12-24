# SPDX-License-Identifier: GPL-3.0-or-later
"""Rows of the acceptance table (ARCHITECTURE 12.4) that need the whole engine: the core behind its wrapper.

    tools/run-tests.sh engine/test_acceptance                  both installed engines, one after the other
    tools/run-tests.sh engine/test_acceptance --core organic   the installed retopro-engine alone

The core's own rows (flow, loop, density, openings, in the full matrix of counts, presets and radii) are tested through
the core driver in test_core_guides.py, and the wrapper's rows that have a known answer (coverage, lost patches, bad
inputs, repeat runs) in test_cli.py. Here are the rows that only show with both together:

    Report against guide_metrics.py          ReportAgainstMetrics
    Face count, closed input, non-manifold   ClosedScenes (also coverage of good scenes)
    Symmetry on the turned blob              Symmetry.test_turned_blob
    Symmetry with a stroke mostly on the     Symmetry.test_stroke_mostly_on_the_other_side
      other side, sent with its copy
    Symmetry with Loop rings and copies,     Symmetry.test_rings_with_copies,
      half models (not rows of 12.4)           Symmetry.test_half_model_with_its_rim_in_the_plane
    eye_in_head through --fit-iterations 1   Islands.test_eyeball_is_not_moved_by_the_lid_ring
    1.3M triangles to 10000 quads            Speed.test_large_input

Files are written and read with the addon's own `core/exchange.py`, so the engine gets what the addon sends. Every
engine start has a time limit, after which the engine is killed (SIGKILL) and the test fails.

`thin_plate` is not among the closed scenes: a closed thin part with a sharp rim is hard-surface work (12.4), and the
organic core leaves holes in it at sharp angles of 80 degrees and below.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import types
import unittest

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
sys.path.insert(1, os.path.dirname(os.path.realpath(__file__)))
import assets                                  # noqa: E402
import guide_metrics                           # noqa: E402

TIMEOUT = 300


def addon_presets() -> dict:
    """The presets as the addon sends them: `_PRESETS` of generate/api.py, read from its text because the module
    needs Blender. So the values here cannot drift away from the addon's."""
    import ast
    import re
    with open(os.path.join(assets.ROOT, 'addon', 'retopro', 'generate', 'api.py'), encoding='utf-8') as fh:
        table = ast.literal_eval(re.search(r'^_PRESETS = (\{.*?^\})', fh.read(), re.S | re.M).group(1))
    return {name: tuple(float(v) for v in values[1:4]) for name, values in table.items()}


# adaptivity, anisotropy, sharp angle (ARCH 9.2). ORGANIC and HARD_SURFACE are the addon's.
PRESETS = {'neutral': (.5, 0., 80.), **addon_presets()}
assert PRESETS['ORGANIC'] == (.7, .2, 90.) and PRESETS['HARD_SURFACE'] == (.2, 0., 60.), PRESETS
HARD = os.environ.get('RETOPRO_TEST_CORE') == 'hard'               # the engine under test is retopro-engine-hard
PLANE = ('--symmetry-plane', '1,0,0,0')


def engine_binary() -> str | None:
    try:
        import harness
    except ImportError:                        # plain Python
        path = os.environ.get('RETOPRO_TEST_ENGINE')
        return os.path.abspath(path) if path and os.path.isfile(path) else None
    return harness.engine_binary()


class Run:
    """One finished job: exit code, report, and the result as (vertices, list of faces)."""

    def __init__(self, code: int, folder: str, seconds: float, stderr: bytes):
        self.code, self.seconds, self.stderr = code, seconds, stderr
        with open(os.path.join(folder, 'report.json'), encoding='utf-8') as fh:
            self.report = json.load(fh)
        co, corners, offsets = assets.core_module('exchange').read_mesh(os.path.join(folder, 'out.rpmesh'))
        self.co = np.asarray(co, np.float64)
        self.faces = [corners[a:b].tolist() for a, b in zip(offsets, offsets[1:])]
        self.warnings = [w['code'] for w in self.report['warnings']]
        self._result = None

    @property
    def result(self) -> guide_metrics.Result:
        if self._result is None:
            self._result = guide_metrics.Result(self.co, self.faces)
        return self._result


class AcceptanceTest(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        self.engine = engine_binary()
        if self.engine is None:
            self.fail('there is no engine: set RETOPRO_TEST_ENGINE or build and install one')

    def solve(self, mesh, target: int, strokes=None, *options, preset: str = 'neutral', code: int = 0) -> Run:
        """Run the engine as the addon does. Killed after TIMEOUT seconds."""
        exchange = assets.core_module('exchange')
        co, tris = mesh
        tris = np.asarray(tris, np.uint32)
        with tempfile.TemporaryDirectory(prefix='rpaccept ') as folder:
            folder = os.path.realpath(folder)
            exchange.write_mesh(os.path.join(folder, 'in.rpmesh'), np.asarray(co, np.float32), tris.reshape(-1),
                                np.arange(len(tris) + 1, dtype=np.uint32) * 3)
            adaptivity, anisotropy, sharp = PRESETS[preset]
            args = [self.engine, '--input', os.path.join(folder, 'in.rpmesh'), '--output',
                    os.path.join(folder, 'out.rpmesh'), '--report', os.path.join(folder, 'report.json'),
                    '--target-quads', target, '--adaptivity', adaptivity, '--anisotropy', anisotropy,
                    '--sharp-angle', sharp, *options]
            if strokes:
                exchange.write_guides(os.path.join(folder, 'guides.rpguides'), strokes)
                args += ['--guides', os.path.join(folder, 'guides.rpguides')]
            begin = time.perf_counter()
            try:
                done = subprocess.run([str(a) for a in args], stdin=subprocess.DEVNULL, capture_output=True,
                                      timeout=TIMEOUT, env={**os.environ, 'VECLIB_MAXIMUM_THREADS': '1'})
            except subprocess.TimeoutExpired:
                self.fail(f'the engine did not finish in {TIMEOUT} s')
            seconds = time.perf_counter() - begin
            self.assertEqual(done.returncode, code, done.stdout[-400:] + done.stderr[-400:])
            return Run(done.returncode, folder, seconds, done.stderr)

    def records(self, mesh, target: int, strokes) -> list:
        """The strokes as contract 7.3 measures them: radii in world units, filtered with the nominal quad edge."""
        co, tris = mesh
        h = guide_metrics.nominal_edge(guide_metrics.triangle_area(co, tris), target)
        world = [types.SimpleNamespace(kind=s.kind, closed=s.closed, points=s.points, normals=s.normals,
                                       size_multiplier=s.size_multiplier,
                                       radius=(s.radius or 5.) * h if s.radius_in_edges or not s.radius else s.radius)
                 for s in strokes]
        return guide_metrics.intended_strokes(world, h, source=(co, tris))


class ReportAgainstMetrics(AcceptanceTest):
    def test_flow_and_loop(self):
        """12.4: the report's flow error is within 0.5 degrees of guide_metrics.py, its loop coverage within 0.02."""
        scenes = (('capsule helix', assets.capsule, assets.capsule_strokes, 'FLOW'),
                  ('sphere S-curve', assets.sphere, assets.sphere_strokes, 'FLOW'),
                  ('capsule ring', assets.capsule, assets.capsule_strokes, 'LOOP'),
                  ('blob rings', assets.blob, assets.blob_strokes, 'LOOP'),
                  ('blob rings as flow', assets.blob, assets.blob_strokes, 'FLOW'))
        compared = 0
        for name, make, make_strokes, kind in scenes:
            mesh = make()
            for radius in (None, 5.):                              # the scene's world radius; 5 quad edges
                strokes = make_strokes(kind, radius_in_edges=radius, quads=4000)
                with self.subTest(name, kind=kind, radius=radius or 'world'):
                    run = self.solve(mesh, 4000, strokes)
                    records = self.records(mesh, 4000, strokes)
                    for index, entry in enumerate(run.report['strokes']):
                        flow = guide_metrics.flow_error(run.result, records, index)
                        self.assertEqual(entry['flow_error_deg'] is None, flow is None, entry)
                        if flow is not None:
                            self.assertAlmostEqual(entry['flow_error_deg'], flow, delta=.5, msg=entry)
                        if kind == 'LOOP':
                            loop = guide_metrics.loop_coverage(run.result, records, index)
                            self.assertEqual(entry['loop_coverage'] is None, loop is None, entry)
                            if loop is not None:
                                self.assertAlmostEqual(entry['loop_coverage'], loop, delta=.02, msg=entry)
                        compared += 1
        self.assertGreaterEqual(compared, 14)


class ClosedScenes(AcceptanceTest):
    SCENES = (('sphere', assets.sphere, assets.sphere_strokes, 'FLOW'),
              ('capsule', assets.capsule, assets.capsule_strokes, 'LOOP'),
              ('blob', assets.blob, assets.blob_strokes, 'LOOP'),
              ('cube', assets.cube, assets.cube_strokes, 'LOOP'),
              ('eye_in_head', assets.eye_in_head, assets.eye_in_head_strokes, 'LOOP'),
              ('two_spheres', assets.two_spheres, assets.two_spheres_strokes, 'DENSITY'))

    def check(self, run: Run, target: int, guided: bool) -> None:
        output, fit = run.report['output'], run.report['fit']
        self.assertLessEqual(abs(fit['error']), .15, fit)                               # face count
        self.assertNotIn('count_off_target', run.warnings)
        self.assertEqual(output['boundary_edges'], 0)                                   # closed input
        self.assertEqual(run.result.boundary_edges, 0)
        self.assertNotIn('new_openings', run.warnings)
        self.assertEqual(output['nonmanifold_edges'], run.result.nonmanifold_edges)     # non-manifold edges
        self.assertLessEqual(output['nonmanifold_edges'], 4 if guided else 0)
        self.assertEqual('nonmanifold_output' in run.warnings, output['nonmanifold_edges'] > 0)
        self.assertGreaterEqual(run.report['coverage']['ratio'], .97)                   # coverage
        self.assertNotIn('low_coverage', run.warnings)
        self.assertEqual(run.report['coverage']['lost_islands'], [])

    def test_unguided(self):
        """12.4: face count within 15%, no boundary edge, no `new_openings`, no non-manifold edge, coverage 0.97."""
        for name, make, _, _ in self.SCENES:
            mesh = make()
            for target, preset in ((2000, 'neutral'), (4000, 'neutral'), (8000, 'neutral'), (4000, 'ORGANIC')):
                with self.subTest(name, target=target, preset=preset):
                    self.check(self.solve(mesh, target, preset=preset), target, False)

    def test_guided(self):
        """12.4: the same with strokes of 5 quad edges, where at most 4 non-manifold edges are allowed and reported."""
        for name, make, make_strokes, kind in self.SCENES:
            mesh = make()
            for target, preset in ((4000, 'neutral'), (4000, 'ORGANIC')):
                with self.subTest(name, target=target, preset=preset):
                    strokes = make_strokes(kind, radius_in_edges=5., quads=target)
                    self.check(self.solve(mesh, target, strokes, preset=preset), target, True)


class HardSurfacePreset(AcceptanceTest):
    """The hard-surface engine with the settings that the addon sends with it: the Hard Surface preset (0.2, 0, 60).
    The other classes run it with the neutral and the Organic values only, which no artist uses with this engine."""
    SCENES = (('cube', assets.cube), ('thin_plate', assets.thin_plate))
    # PLAN section 7, "Quad count on hard-surface meshes": the owner has not yet decided whether the 15% limit
    # holds for this engine. Until then the misses that are known are named here, each with what was measured, and
    # must still carry the warning. A run that is not listed must be within the limit.
    # The cube with symmetry at 2000 was listed with 20% (solves 2904, 1664, 2400, 1664): since the fit goes half way
    # between two solves that have the target between them (ARCHITECTURE 10.5) it ends at 2088, 4.4% off.
    KNOWN_COUNT_MISSES = {}

    def setUp(self):
        super().setUp()
        if not HARD:
            self.skipTest('the Hard Surface preset belongs to the hard-surface engine (RETOPRO_TEST_CORE=hard)')

    def check(self, name: str, target: int, symmetry: bool) -> None:
        run = self.solve(dict(self.SCENES)[name](), target, None, *(PLANE if symmetry else ()), preset='HARD_SURFACE')
        output, error = run.report['output'], run.report['fit']['error']
        self.assertEqual((output['boundary_edges'], run.result.boundary_edges), (0, 0), 'not closed')
        self.assertNotIn('new_openings', run.warnings)
        self.assertEqual(output['nonmanifold_edges'], 0)
        self.assertGreaterEqual(run.report['coverage']['ratio'], .97)
        self.assertNotIn('low_coverage', run.warnings)
        if symmetry:
            self.assertEqual(run.report['symmetry']['applied'], True, run.warnings)
            co = run.co.astype(np.float32)
            self.assertEqual({tuple(p) for p in (co * np.float32((-1, 1, 1)) + 0).tolist()},
                             {tuple(p) for p in (co + 0).tolist()}, 'the vertex set is not its own mirror image')
        known = self.KNOWN_COUNT_MISSES.get((name, target, symmetry))
        if known is None or abs(error) <= .15:
            self.assertLessEqual(abs(error), .15, run.report['fit'])
            self.assertNotIn('count_off_target', run.warnings)
        else:
            print(f'    known count miss (PLAN section 7): {name} at {target}'
                  f'{" with symmetry" if symmetry else ""}: {error:+.2f}')
            self.assertIn('count_off_target', run.warnings)
            self.assertLessEqual(abs(error), known + .05, 'the known miss got worse')

    def test_closed_and_counted(self):
        """12.4 with the preset: closed, covered, no non-manifold edge, and the face count within 15%. 5000 is the
        count that the addon starts with (generate/props.py): there the thin plate came back with a hole of 78
        boundary edges and `new_openings`, because the solve beside the torn one was torn too and the fit had no
        third (4829 faces, then 5206). It now tries the other side of the first as well (ARCHITECTURE 10.5)."""
        for name, _ in self.SCENES:
            for target in (2000, 4000, 5000, 8000):
                with self.subTest(name, target=target):
                    self.check(name, target, False)

    def test_symmetry(self):
        """The same with the plane 1,0,0,0: applied, closed, the vertex set mirrors exactly."""
        for name, _ in self.SCENES:
            for target in (2000, 4000, 8000):
                with self.subTest(name, target=target):
                    self.check(name, target, True)


class Settings(AcceptanceTest):
    """Adaptivity, Anisotropy and Guide Strength reach the core and do what their names say. Range checks and the
    presets alone do not show that: an engine that replaced every --adaptivity by 0.5, every --anisotropy by 0 and
    every guide strength by 0.8 passed all other tests. Numbers at 3000 quads, organic / hard engine, 2026-12-24:
    spread of the edge lengths on the blob 0.19 / 0.19 at adaptivity 0 and 0.28 / 0.28 at 1; 90th percentile of the
    quad aspect on the blob 1.68 / 1.69 at anisotropy 0 and 1.87 / 1.96 at 1; flow error on the capsule 25.6 degrees
    at guide strength 0.1 and 5.3 / 5.2 at 1."""

    @staticmethod
    def edge_spread(run: Run) -> float:
        """Standard deviation of the edge lengths over their mean."""
        edges = run.result.edges
        lengths = np.linalg.norm(run.co[edges[:, 0]] - run.co[edges[:, 1]], axis=1)
        return float(lengths.std() / lengths.mean())

    @staticmethod
    def aspect(run: Run, percentile: float) -> float:
        """Longer over shorter side of the quads, each side as the mean of two opposite edges."""
        p = run.co[np.array([face for face in run.faces if len(face) == 4])]
        u = np.linalg.norm(p[:, 1] - p[:, 0], axis=1) + np.linalg.norm(p[:, 2] - p[:, 3], axis=1)
        v = np.linalg.norm(p[:, 2] - p[:, 1], axis=1) + np.linalg.norm(p[:, 3] - p[:, 0], axis=1)
        return float(np.percentile(np.maximum(u, v) / np.minimum(u, v), percentile))

    def test_adaptivity(self):
        """C6.1: "how strongly quads shrink on curved areas": the edge lengths spread more at 1 than at 0."""
        mesh = assets.blob()
        even, adaptive = (self.solve(mesh, 3000, None, '--adaptivity', value) for value in (0, 1))
        self.assertGreater(self.edge_spread(adaptive), self.edge_spread(even) + .04)

    def test_anisotropy(self):
        """C6.1: "stretch of quads along flat directions": the long quads get longer at 1."""
        mesh = assets.blob()
        square, stretched = (self.solve(mesh, 3000, None, '--anisotropy', value) for value in (0, 1))
        self.assertGreater(self.aspect(stretched, 90), self.aspect(square, 90) + .08)
        self.assertNotEqual(self.aspect(stretched, 50), self.aspect(square, 50))

    def test_guide_strength(self):
        """C6.1: "global strength of FLOW and LOOP strokes": a weak helix on the capsule is followed worse."""
        mesh = assets.capsule()
        strokes = assets.capsule_strokes('FLOW', radius_in_edges=5., quads=3000)
        weak, strong = (self.solve(mesh, 3000, strokes, '--guide-strength', value) for value in (.1, 1))
        errors = [[entry['flow_error_deg'] for entry in run.report['strokes']] for run in (weak, strong)]
        self.assertTrue(all(e is not None for row in errors for e in row), errors)
        self.assertGreater(np.mean(errors[0]), np.mean(errors[1]) + 5, errors)
        self.assertLessEqual(max(errors[1]), 12, 'the acceptance limit of the flow error at full strength')


class RingsOnRimsAndPaths(AcceptanceTest):
    """A Loop ring where the mesh already has a line: on an open rim, or on a ring that was drawn before. The organic
    core gave such a ring an edge path of its own, on the next row of vertices, and snapped that row onto the rim or
    onto the first path: squashed and folded faces along the loop, and no warning. Organic preset, radius 5 edges.
    Installed organic engine before the fix: tube, ring on the rim, 2000 quads: rim of 211 edges instead of 149 and
    10 folded faces; bowl at 5000: 258 instead of 128 and 107 folded; the same ring twice on the tube at 4000: 6
    folded faces, 23 triangles and 65 poles, where one ring gives none."""

    @staticmethod
    def tube(nu: int = 128, nv: int = 64, radius: float = .5):
        """Open at both ends, z from -1 to 1."""
        phi = 2 * np.pi * np.arange(nu) / nu
        co = np.stack([np.tile(radius * np.cos(phi), nv + 1), np.tile(radius * np.sin(phi), nv + 1),
                       np.repeat(np.linspace(-1, 1, nv + 1), nu)], 1)
        j, i = (x.ravel() for x in np.meshgrid(np.arange(nv), np.arange(nu), indexing='ij'))
        a, b = j * nu + i, j * nu + (i + 1) % nu
        return co, np.concatenate([np.stack([a, b, b + nu], 1), np.stack([a, b + nu, a + nu], 1)])

    @staticmethod
    def ring(z: float, radius: float, stroke_id: int = 1):
        phi = 2 * np.pi * np.arange(200) / 200
        points = np.stack([radius * np.cos(phi), radius * np.sin(phi), np.full(200, z)], 1)
        return assets.make_stroke(stroke_id, 'LOOP', points, points * (1, 1, 0) / radius, closed=True,
                                  radius_in_edges=5.)

    @staticmethod
    def folded(run: Run, outward) -> int:
        """Faces that look into the surface."""
        count = 0
        for face in run.faces:
            p = run.co[face]
            normal = np.cross(p[2] - p[0], p[3 % len(face)] - p[1]) if len(face) == 4 else np.cross(p[1] - p[0], p[2] - p[0])
            count += bool(normal @ outward(p.mean(0)) < 0)
        return count

    def test_ring_on_an_open_rim(self):
        radial = lambda c: c * (1, 1, 0)                           # noqa: E731
        scenes = (('tube, on the rim', self.tube(), self.ring(1., .5), radial),
                  ('tube, 0.001 inside', self.tube(), self.ring(.999, .5), radial),
                  ('bowl, on the rim', assets.bowl(), self.ring(.6, .8), lambda c: c))
        for name, mesh, ring, outward in scenes:
            for target in (2000, 5000):
                with self.subTest(name, target=target):
                    plain = self.solve(mesh, target, preset='ORGANIC')
                    run = self.solve(mesh, target, [ring], preset='ORGANIC')
                    self.assertEqual(self.folded(run, outward), 0, 'folded faces')
                    self.assertEqual(run.report['output']['boundary_loops'], plain.report['output']['boundary_loops'])
                    self.assertLessEqual(run.report['output']['boundary_edges'],
                                         1.15 * plain.report['output']['boundary_edges'], 'a ragged rim')
                    self.assertLessEqual(run.report['output']['tris'], plain.report['output']['tris'] + 2)
                    self.assertEqual(run.report['strokes'][0]['status'], 'followed', run.report['strokes'][0])
                    self.assertNotIn('new_openings', run.warnings)

    @staticmethod
    def socket(level: int, cut: float):
        """A unit icosphere without the faces of a cap: an opening with a jagged outline, as an eye socket cut into a
        sculpt has. Its edges point up to 60 degrees away from the outline and lie up to half a triangle beside it.
        Returns the mesh and a ring on the outline (the circle at height `cut` along the axis of the cap)."""
        co, tris = assets.sphere(level)
        axis = np.array((.3, -.5, .81))
        axis /= np.linalg.norm(axis)
        mesh = co, tris[co[tris].astype(np.float64).mean(1) @ axis < cut]
        u = np.cross(axis, (1, 0, 0))
        u /= np.linalg.norm(u)
        phi = 2 * np.pi * np.arange(200) / 200
        points = cut * axis + np.sqrt(1 - cut * cut) * (np.cos(phi)[:, None] * u + np.sin(phi)[:, None] * np.cross(axis, u))
        return mesh, assets.make_stroke(1, 'LOOP', points, points, closed=True, radius_in_edges=5.)

    def test_ring_on_a_jagged_rim(self):
        """The rim of the tube and of the bowl is even. On a jagged one the ring was served by the rim in pieces only,
        because the rule looked at single boundary edges, and the pieces between got edge paths: organic engine after
        the first fix, icosphere level 5 without the cap above 0.8, Organic preset, 5000 quads: a rim of 190 edges for
        64, 39 folded faces for 2, 144 faces under a tenth of the usual size for 2; level 6 above 0.9: 215 for 53, 50
        for 1. Now the ring changes nothing there: the rim is the line, however rough. The stroke is then followed
        as well as the rim follows it, and the report says so."""
        outward = lambda c: c                                      # noqa: E731
        for level, cut in ((5, .8), (5, .9), (5, .6), (6, .8), (6, .9), (6, .6)):
            with self.subTest(level=level, cut=cut):
                mesh, ring = self.socket(level, cut)
                plain = self.solve(mesh, 5000, preset='ORGANIC')
                run = self.solve(mesh, 5000, [ring], preset='ORGANIC')
                self.assertLessEqual(self.folded(run, outward), self.folded(plain, outward) + 2, 'folded faces')
                self.assertEqual(run.report['output']['boundary_loops'], plain.report['output']['boundary_loops'])
                self.assertLessEqual(run.report['output']['boundary_edges'],
                                     1.15 * plain.report['output']['boundary_edges'], 'a ragged rim')
                self.assertLessEqual(run.report['output']['tris'], plain.report['output']['tris'] + 2)
                self.assertNotIn('new_openings', run.warnings)
                entry = run.report['strokes'][0]
                self.assertNotEqual(entry['status'], 'ignored', entry)
                if entry['status'] == 'not_followed':
                    self.assertIn('strokes_not_followed', run.warnings)

    def test_ring_drawn_twice(self):
        mesh, radial = self.tube(), lambda c: c * (1, 1, 0)        # noqa: E731
        for name, second in (('the same ring', .1), ('a ring 0.004 beside it', .104)):
            for target in (2000, 4000, 8000):
                with self.subTest(name, target=target):
                    once = self.solve(mesh, target, [self.ring(.1, .5)], preset='ORGANIC')
                    run = self.solve(mesh, target, [self.ring(.1, .5), self.ring(second, .5, 2)], preset='ORGANIC')
                    self.assertEqual(self.folded(run, radial), 0, 'folded faces')
                    self.assertLessEqual(run.report['output']['tris'], once.report['output']['tris'] + 2)
                    self.assertLessEqual(run.report['output']['irregular_vertices'],
                                         once.report['output']['irregular_vertices'] + 4)
                    self.assertEqual(run.report['strokes'][0]['status'], 'followed', run.report['strokes'][0])
                    if second == .1:
                        self.assertEqual(run.report['strokes'][1]['status'], 'followed', run.report['strokes'][1])


class Symmetry(AcceptanceTest):
    def assert_mirrored(self, run: Run) -> None:
        self.assertEqual(run.report['symmetry']['applied'], True, run.warnings)
        self.assertNotIn('symmetry_failed', run.warnings)
        self.assertEqual((run.result.boundary_edges, run.result.nonmanifold_edges), (0, 0), 'not watertight')
        co = run.co.astype(np.float32)
        self.assertEqual({tuple(p) for p in (co * np.float32((-1, 1, 1)) + 0).tolist()},
                         {tuple(p) for p in (co + 0).tolist()}, 'the vertex set is not its own mirror image')

    def test_turned_blob(self):
        """12.4: plane 1,0,0,0 at 1000, 3000 and 8000: applied, watertight, the vertex set mirrors exactly."""
        mesh = assets.blob()
        for target in (1000, 3000, 8000):
            with self.subTest(target=target):
                run = self.solve(mesh, target, None, *PLANE)
                self.assert_mirrored(run)
                self.assertLessEqual(abs(run.report['fit']['error']), .15)
                self.assertGreaterEqual(run.report['coverage']['ratio'], .97)

    def test_count_that_moves_in_steps(self):
        """The fit went to and fro between two results when the count jumped between them: organic engine before,
        the blob's two eye rings with their copies at 1000 quads: solves 1116, 876, 1130, 876, result 1116 (11.6% off).
        Two solves that have the target between them now send the next one half way between their scalings: 1116,
        876, 1012."""
        mesh = assets.blob()
        rings = assets.blob_strokes('LOOP')[:2]
        strokes = [s for i, ring in enumerate(rings) for s in (ring, assets.mirrored(ring, new_id=10 + i))]
        run = self.solve(mesh, 1000, strokes, *PLANE)
        self.assert_mirrored(run)
        fit = run.report['fit']
        self.assertLessEqual(abs(fit['error']), .08, fit)
        scalings = sorted(s['scaling'] for s in fit['solves'])
        for low, high in zip(scalings, scalings[1:]):
            self.assertGreater(high / low, 1.004, f'two solves at nearly the same scaling: {fit}')

    @staticmethod
    def across(mesh, target: int):
        """A flow line across the forehead of the blob, from x = -0.8 L to 0.2 L: 80% of it on the dropped side."""
        co, _ = mesh
        direction = co / np.linalg.norm(co, axis=1, keepdims=True)
        radius = np.linalg.norm(co, axis=1)
        angle = np.radians(np.linspace(-48, 12, 160))              # around z, 0 looks along -y: the face
        wanted = np.stack([np.sin(angle) * np.cos(.45), -np.cos(angle) * np.cos(.45), np.full(len(angle), np.sin(.45))], 1)
        near = np.argsort(-(wanted @ direction.T), axis=1)[:, :12]
        points = wanted * radius[near].mean(1)[:, None]            # the blob is star-shaped: a point per direction
        return assets.make_stroke(1, 'FLOW', points, wanted, radius_in_edges=5.)

    def test_stroke_mostly_on_the_other_side(self):
        """12.4: a flow stroke that lies 80% on the negative side, sent with its mirrored copy: the copy is
        `followed` or `partly`."""
        mesh = assets.blob()
        for target in (1000, 4000):
            with self.subTest(target=target):
                stroke = self.across(mesh, target)
                share = float((stroke.points[:, 0] < 0).mean())
                self.assertTrue(.7 < share < .9, share)
                run = self.solve(mesh, target, [stroke, assets.mirrored(stroke)], *PLANE)
                self.assert_mirrored(run)
                copy = run.report['strokes'][1]
                self.assertTrue(copy['mirrored'])
                self.assertIn(copy['status'], ('followed', 'partly'), copy)


    def test_rings_with_copies(self):
        """The judge's run "rings+copies 4000": the three Loop rings of the blob, each sent with its mirrored copy.
        The half had a hole where the mouth ring meets the cut, and the engine gave up symmetry at once; the fit now
        solves the half once more at another scaling first (ARCHITECTURE 10.5)."""
        mesh = assets.blob()
        for target in (2000, 4000, 8000):
            with self.subTest(target=target):
                rings = assets.blob_strokes('LOOP', radius_in_edges=5., quads=target)
                strokes = [s for i, ring in enumerate(rings) for s in (ring, assets.mirrored(ring, 100 + i))]
                run = self.solve(mesh, target, strokes, *PLANE)
                self.assert_mirrored(run)
                self.assertLessEqual(abs(run.report['fit']['error']), .15)

    def test_open_bowl_with_a_ring(self):
        """An open mesh with symmetry: the cut meets the rim of the opening at two corners. The half lost such a
        corner (its nearest vertex stood one edge from the cut and half an edge below the rim), the join found a
        boundary edge left at the plane, and symmetry was given up: organic engine, the bowl with its ring, organic
        preset, at 4000 and 6000 quads (`symmetry_failed`, 4266 and 6207 faces), and with the ring's copy at 6000."""
        mesh = assets.bowl()
        for target in (2000, 3000, 4000, 5000, 6000, 8000):
            for copies in (False, True):
                if copies and target not in (4000, 6000):
                    continue
                with self.subTest(target=target, copies=copies):
                    ring = assets.bowl_strokes('LOOP', radius_in_edges=5)
                    strokes = ring + [assets.mirrored(s, 10 + i) for i, s in enumerate(ring)] if copies else ring
                    run = self.solve(mesh, target, strokes, *PLANE, preset='ORGANIC')
                    self.assertEqual(run.report['symmetry']['applied'], True, run.warnings)
                    self.assertNotIn('symmetry_failed', run.warnings)
                    self.assertNotIn('new_openings', run.warnings)
                    topology = run.report['output']
                    self.assertEqual((topology['boundary_loops'], topology['nonmanifold_edges']), (1, 0))
                    co = run.co.astype(np.float32)
                    self.assertEqual({tuple(p) for p in (co * np.float32((-1, 1, 1)) + 0).tolist()},
                                     {tuple(p) for p in (co + 0).tolist()}, 'the vertex set is not its own mirror image')
                    self.assertLessEqual(abs(run.report['fit']['error']), .15)

    def test_half_model_with_its_rim_in_the_plane(self):
        """Contract 11, step 6: half a model whose open rim lies in the plane is completed, and a hole of the half at
        the plane is no opening of the input: the result is closed there."""
        for name, targets in (('cube', (500, 1000, 2000, 4000)), ('capsule', (1000, 2000)), ('blob', (500, 1000))):
            co, tris = getattr(assets, name)()
            half = tris[(co[tris][:, :, 0] >= -1e-9).all(1)]
            self.assertTrue(0 < len(half) < len(tris))
            for target in targets:
                with self.subTest(name, target=target):
                    run = self.solve((co, half), target, None, *PLANE, preset='neutral')
                    self.assert_mirrored(run)
                    self.assertEqual(run.report['output']['islands'], 1)


class Islands(AcceptanceTest):
    def test_eyeball_is_not_moved_by_the_lid_ring(self):
        """12.4: `eye_in_head` with and without a ring on the lid, both with --fit-iterations 1: the output component
        nearest the eyeball centre has identical vertices and faces."""
        mesh, centre = assets.eye_in_head(), assets.eyeball_centre()
        for target in (2000, 4000):
            with self.subTest(target=target):
                plain = self.solve(mesh, target, None, '--fit-iterations', 1)
                ring = self.solve(mesh, target, assets.eye_in_head_strokes('LOOP', radius_in_edges=5., quads=target),
                                  '--fit-iterations', 1)
                self.assertEqual((len(plain.report['fit']['solves']), len(ring.report['fit']['solves'])), (1, 1))
                self.assertEqual(plain.report['output']['islands'], 2)
                (co_a, faces_a), (co_b, faces_b) = (r.result.component_nearest(centre) for r in (plain, ring))
                self.assertGreater(len(faces_a), 8)
                self.assertLess(len(faces_a), plain.report['output']['faces'] / 4, 'that is not the eyeball')
                np.testing.assert_array_equal(co_a, co_b)
                self.assertEqual(faces_a, faces_b)
                self.assertFalse(np.array_equal(plain.co, ring.co), 'the ring changed nothing at all')


class Speed(AcceptanceTest):
    def test_large_input(self):
        """12.4: 1.3 million triangles to 10000 quads in under 15 s, files included."""
        co, tris = assets.sphere(8)
        self.assertGreater(len(tris), 1_300_000)
        run = self.solve((co, tris), 10000)
        print(f'    {len(tris)} triangles to {run.report["output"]["faces"]} faces: {run.seconds:.1f} s '
              f'(engine {run.report["seconds"]:.1f} s)')
        self.assertLess(run.seconds, 15)
        self.assertLessEqual(abs(run.report['fit']['error']), .15)
        self.assertEqual(run.report['output']['boundary_edges'], 0)


if __name__ == '__main__':
    unittest.main()
