# SPDX-License-Identifier: MIT
"""The hard-surface engine ends by itself, and its symmetry holds with a Loop stroke.

Three faults that the judge of the two cores measured on this one (engine/build/EJ/VERDICT.md), each with the test
that keeps it fixed. Every engine start here has a time limit: an engine that is still running after it is stopped
with SIGKILL (never with a signal that writes a crash report) and the test fails.

- `GluedVertices`: with vertices glued together the resampler never returned (12 of the judge's 40 meshes, which
  this file builds again with the judge's recipe). Its crease rules removed a vertex in which several fans of faces
  met, and the walks round such a vertex then went in circles.
- `SharpAngle`: `--sharp-angle 0` and `1.4` never returned (the open defect of CLAUDE.md): almost every edge was a
  hard edge, and the cover came back with a thousand times the quads asked for. At 1.6 to 2.6 degrees, with more than
  half of the edges hard, the engine ended, but only after a clean-up of tens of seconds.
- `SymmetryWithLoops`: with a Loop stroke the mirrored halves did not meet ("a boundary edge remains at the plane").

    tools/run-tests.sh engine/hard/test_engine_limits                  with the installed retopro-engine-hard

The engine is RETOPRO_TEST_ENGINE, which the runner sets to the installed `retopro-engine-hard` when the caller names
none; without it the tests are skipped. numpy only, no Blender.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor

import numpy as np

import assets

exchange = assets.core_module('exchange')

ENGINE = os.environ.get('RETOPRO_TEST_ENGINE', '')
LIMIT = 60                 # seconds for one engine start; a good run of these takes a second or two
JOBS = max(1, int(os.environ.get('RETOPRO_TEST_JOBS', '4')))
PLANE = ('--symmetry-plane', '1,0,0,0')
NEUTRAL = ('--adaptivity', '0.5', '--anisotropy', '0', '--sharp-angle', '80')


class Answer:
    """What one engine start gave: exit code (None: stopped at the time limit), report, result."""

    def __init__(self, code, folder, stderr):
        self.code, self.stderr = code, stderr
        self.report, self.co, self.faces = None, None, None
        report, out = os.path.join(folder, 'report.json'), os.path.join(folder, 'out.rpmesh')
        if code in (0, 5) and os.path.exists(report):
            with open(report, encoding='utf-8') as fh:
                self.report = json.load(fh)
        if code in (0, 5) and os.path.exists(out):
            co, corners, offsets = exchange.read_mesh(out)
            self.co = np.asarray(co)
            self.faces = [corners[offsets[i]:offsets[i + 1]] for i in range(len(offsets) - 1)]

    def warnings(self) -> list[str]:
        return [w['code'] for w in (self.report or {}).get('warnings', [])]

    def edge_uses(self) -> dict:
        uses: dict = {}
        for face in self.faces:
            n = len(face)
            for i in range(n):
                a, b = int(face[i]), int(face[(i + 1) % n])
                key = (min(a, b), max(a, b))
                uses[key] = uses.get(key, 0) + 1
        return uses

    def boundary_edges(self) -> int:
        return sum(1 for count in self.edge_uses().values() if count == 1)

    def crowded_edges(self) -> int:
        return sum(1 for count in self.edge_uses().values() if count > 2)


@unittest.skipUnless(ENGINE and os.path.exists(ENGINE), 'needs RETOPRO_TEST_ENGINE, the hard-surface engine')
class EngineCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = tempfile.mkdtemp(prefix='retopro-hard-limits-')
        cls.count = 0

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.root, ignore_errors=True)

    @classmethod
    def mesh(cls, name: str, co, tris) -> str:
        path = os.path.join(cls.root, name + '.rpmesh')
        if not os.path.exists(path):
            tris = np.asarray(tris, np.int32)
            exchange.write_mesh(path, np.asarray(co, np.float32), tris.reshape(-1),
                                np.arange(0, 3 * len(tris) + 1, 3, dtype=np.int32))
        return path

    @classmethod
    def run_engine(cls, name: str, mesh: str, options, strokes=None, limit: float = LIMIT) -> Answer:
        """One start with a time limit. An engine that does not end is stopped with SIGKILL and gives code None."""
        folder = os.path.join(cls.root, name)
        os.makedirs(folder, exist_ok=True)
        command = [ENGINE, '--input', mesh, '--output', os.path.join(folder, 'out.rpmesh'),
                   '--report', os.path.join(folder, 'report.json'), *map(str, options)]
        if strokes:
            guides = os.path.join(folder, 'guides.rpguides')
            exchange.write_guides(guides, strokes)
            command += ['--guides', guides]
        child = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                 env={**os.environ, 'VECLIB_MAXIMUM_THREADS': '1'})
        try:
            _, stderr = child.communicate(timeout=limit)
            code = child.returncode
        except subprocess.TimeoutExpired:
            child.kill()
            _, stderr = child.communicate()
            code = None
        return Answer(code, folder, stderr.decode('utf-8', 'replace')[-2000:])


def glued(index: int):
    """Mesh `index` of the judge's forty: 3 to 80 vertices of a good shape moved onto other vertices of it."""
    shapes = (('sphere3', lambda: assets.sphere(3)), ('blob4', lambda: assets.blob(4)), ('cube8', lambda: assets.cube(8)),
              ('blob5', lambda: assets.blob(5)), ('capsule', assets.capsule))
    rng = np.random.default_rng(7000 + index)
    label, make = shapes[index % len(shapes)]
    co, tris = make()
    co, tris = np.array(co, np.float64), np.array(tris, np.int64)
    target = np.arange(len(co))
    chosen = rng.choice(len(co), int(rng.integers(3, 80)), False)
    target[chosen] = rng.choice(len(co), len(chosen))
    quads = int(rng.choice([50, 150, 600, 2000]))
    return f'glued{index:02d}_{label}', co, target[tris], quads


class GluedVertices(EngineCase):
    def test_forty_meshes_end(self):
        """Each of the judge's forty meshes with glued vertices ends by itself with a result or an honest answer."""
        def one(index):
            name, co, tris, quads = glued(index)
            answer = self.run_engine(name, self.mesh(name, co, tris), ('--target-quads', quads))
            return name, quads, co, answer

        with ThreadPoolExecutor(JOBS) as pool:
            rows = list(pool.map(one, range(40)))
        answers: dict = {}
        for name, quads, co, answer in rows:
            with self.subTest(mesh=name, quads=quads):
                self.assertIsNotNone(answer.code, f'the engine did not end in {LIMIT} s and was stopped')
                self.assertIn(answer.code, (0, 1, 3, 5), answer.stderr)
                answers[answer.code] = answers.get(answer.code, 0) + 1
                if answer.code in (0, 5):
                    self.assertIsNotNone(answer.report, 'no report')
                    self.assertIsNotNone(answer.co, 'no result')
                    self.assertTrue(np.isfinite(answer.co).all(), 'the result has coordinates that are not numbers')
                    self.assertLess(float(np.abs(answer.co).max()), 3 * float(np.abs(co).max()), 'the result left the input')
                    for face in answer.faces:
                        self.assertLess(int(max(face)), len(answer.co))
                if answer.code == 5:
                    self.assertIn('low_coverage', answer.warnings(), 'incomplete without saying why')
        print(f'\n  glued vertices, exit codes of the forty: {dict(sorted(answers.items()))}')
        self.assertGreaterEqual(answers.get(0, 0) + answers.get(5, 0), 20, answers)


class SharpAngle(EngineCase):
    """The open defect "Engine does not finish at --sharp-angle 0": the 5120-triangle blob at 1000 quads."""

    def check(self, name, mesh, quads, angle):
        answer = self.run_engine(f'{name}_{angle}', mesh, ('--target-quads', quads, '--sharp-angle', angle))
        self.assertIsNotNone(answer.code, f'the engine did not end in {LIMIT} s at --sharp-angle {angle} and was stopped')
        self.assertEqual(answer.code, 0, answer.stderr)
        self.assertLessEqual(abs(len(answer.faces) / quads - 1), .15, f'{len(answer.faces)} faces for {quads}')
        self.assertEqual(answer.boundary_edges(), 0, 'a closed mesh came back open')
        self.assertEqual(answer.crowded_edges(), 0, 'edges with more than two faces')
        self.assertGreaterEqual(answer.report['coverage']['ratio'], .97)
        return answer

    def test_blob_at_small_angles(self):
        co, tris = assets.blob(level=4)
        self.assertEqual(len(tris), 5120)
        mesh = self.mesh('blob4', co, tris)
        for angle in ('0', '1.4', '1.6', '2', '2.6', '5', '20'):
            with self.subTest(angle=angle):
                self.check('blob', mesh, 1000, angle)

    def test_cube_at_small_angles(self):
        mesh = self.mesh('cube', *assets.cube())
        for angle in ('0', '1.4'):
            with self.subTest(angle=angle):
                self.check('cube', mesh, 2000, angle)


class SymmetryWithLoops(EngineCase):
    """Symmetry on the turned blob, plane 1,0,0,0: applied, watertight and an exact mirror, also with Loop strokes."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.blob = cls.mesh('blob', *assets.blob())

    def check(self, name, quads, strokes=None):
        answer = self.run_engine(name, self.blob, ('--target-quads', quads, *NEUTRAL, *PLANE), strokes)
        self.assertIsNotNone(answer.code, f'the engine did not end in {LIMIT} s and was stopped')
        self.assertEqual(answer.code, 0, answer.stderr)
        self.assertNotIn('symmetry_failed', answer.warnings(), answer.stderr)
        self.assertTrue(answer.report['symmetry']['applied'])
        self.assertNotIn('new_openings', answer.warnings())
        self.assertEqual(answer.boundary_edges(), 0, 'the halves do not meet, or a hole is left')
        self.assertEqual(answer.crowded_edges(), 0)
        keys = {tuple(row) for row in np.asarray(answer.co, np.float32).tolist()}
        self.assertTrue(all((-x if x != 0 else 0.0, y, z) in keys for x, y, z in keys), 'the vertices do not mirror exactly')
        return answer

    def test_one_ring_on_the_kept_side(self):
        """One closed Loop ring that never touches the plane was enough to lose symmetry (the judge: 4000 and 8000)."""
        ring = assets.blob_strokes('LOOP', radius_in_edges=5)[0]
        if ring.points[:, 0].mean() < 0:
            ring = assets.mirrored(ring)
        for quads in (2000, 4000, 8000):
            with self.subTest(quads=quads):
                answer = self.check(f'eye_{quads}', quads, [ring])
                self.assertEqual([s['status'] for s in answer.report['strokes']], ['followed'])

    def test_ring_across_the_plane(self):
        """The mouth ring crosses the plane; it is sent with its mirrored copy, as the addon does."""
        ring = assets.blob_strokes('LOOP', radius_in_edges=5)[2]
        for quads in (2000, 4000, 8000):
            with self.subTest(quads=quads):
                self.check(f'mouth_{quads}', quads, [ring, assets.mirrored(ring)])

    def test_all_rings_with_copies(self):
        rings = assets.blob_strokes('LOOP', radius_in_edges=5)
        for quads in (4000, 8000):
            with self.subTest(quads=quads):
                self.check(f'rings_{quads}', quads, rings + [assets.mirrored(r) for r in rings])

    def test_every_solve_of_the_fit_meets_at_the_plane(self):
        """The two eye rings with their copies at 1000 quads: the fourth solve of the fit, the one nearest to the count
        (1014 faces), had two rim vertices most of a quad edge inside the cut after the clean-up passes, so its halves
        did not meet ("a boundary edge remains at the plane") and the fit had to keep 1096 faces, 9.6% off (round
        three; `Symmetry.test_count_that_moves_in_steps` of tests/engine/test_acceptance.py is the same scene)."""
        rings = assets.blob_strokes('LOOP')[:2]
        strokes = [s for i, ring in enumerate(rings) for s in (ring, assets.mirrored(ring, new_id=10 + i))]
        answer = self.check('steps_1000', 1000, strokes)
        self.assertNotIn('a boundary edge remains at the plane', answer.stderr)
        self.assertLessEqual(abs(answer.report['fit']['error']), .08, answer.report['fit'])

    def test_without_strokes_at_low_counts(self):
        """The unguided blob at 1000 fell back too (ARCHITECTURE 12.4 asks for 1000, 3000 and 8000)."""
        for quads in (500, 1000, 3000, 8000):
            with self.subTest(quads=quads):
                self.check(f'plain_{quads}', quads)


if __name__ == '__main__':
    unittest.main()
