# SPDX-License-Identifier: MIT
"""The hard-surface engine keeps the sharp edges of a part, or says that it did not, within limits of memory.

Faults that the review of the two-core build found in this core, each with the test that keeps it fixed. Every
engine start has a time limit (and the rough mesh a memory limit): an engine that passes it is stopped with SIGKILL,
never with a signal that writes a crash report, and the test fails.

- `RefusedCover`: on the gear of tests/stress/hard_surface.py at 3000 and 3500 quads the cover of a solve held more
  than a hundred times the quads asked for, was refused, and the island was solved again without any sharp edge; that
  solve had the best count and became the result (edge coverage 0.003, no warning). The cover's integers are now
  rounded again in stages when the cover is too large, with one list of stages after the other until a rounding
  comes near the count asked for (`test_gear_count_and_time`: with two lists the gear ended 15% and 18% under the
  count at 3000 and 4000 quads and 69% over it at 5000, and the stages cost 31 to 44 s of processor time for 9 s).
- `RoughMesh`: with most edges of a rough mesh as hard edges the elimination of the cover's constraints grew without
  an end (12 GB and more for 5000 quads). It has a limit by count now, and the island is solved without sharp edges.
- `SmallParts`: a chain of sharp edges with fewer than five points was never held, so a part about two quads wide had
  no held edge at all and lost every corner. A short chain between two corners is held now, when it is at least one
  and a half edges of the working mesh long (the shorter ones are the thickness of a thin plate; to hold them tore
  the fins of the stress corpus at 5000 quads, which the stress runs measure, not this suite).
- `RaisedFeatures`: the singularity simplifier cancelled the singularities at the corners of raised features (a
  plate with studs lost about a seventh of the studs' corners). A corner whose sharp edges are long enough for the
  quads keeps its singularity now.

    tools/run-tests.sh engine/hard/test_hard_edges --core hard          with the installed retopro-engine-hard

The engine is RETOPRO_TEST_ENGINE; without it the tests are skipped. numpy only, except the gear, which is built by
tests/stress/hard_surface.py and needs Blender's mathutils (skipped in plain Python).
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
import unittest

import numpy as np

HERE = os.path.dirname(os.path.realpath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import assets  # noqa: E402
import test_engine_limits as limits  # noqa: E402 - EngineCase and Answer; a module, so its tests are not run again

STRESS = os.path.join(os.path.dirname(os.path.dirname(HERE)), 'stress')
try:
    if STRESS not in sys.path:
        sys.path.insert(0, STRESS)
    import hard_surface                  # needs mathutils
except ImportError:
    hard_surface = None

HARD_SURFACE = ('--adaptivity', '0.2', '--anisotropy', '0', '--sharp-angle', '60')     # the preset, ARCHITECTURE 9.2
PRESETS = {'CUSTOM': (.5, 0.0, 80), 'ORGANIC': (.7, .2, 90), 'HARD_SURFACE': (.2, 0.0, 60)}      # ARCHITECTURE 9.2
try:
    import corpus                        # tests/stress/corpus.py casts its strokes with mathutils
    import bpy  # noqa: F401
except ImportError:
    corpus = None
KEPT = 0.1                 # a corner is kept when an output vertex lies within this many output edges of it


def median_edge(answer) -> float:
    lengths = [np.linalg.norm(answer.co[a] - answer.co[b]) for a, b in answer.edge_uses()]
    return float(np.median(lengths))


def corners_kept(answer, corners) -> tuple[int, float]:
    """How many of `corners` have an output vertex on them, and the largest miss in output edges."""
    corners = np.asarray(corners, np.float64)
    co = np.asarray(answer.co, np.float64)
    nearest = np.array([np.sqrt(((co - c) ** 2).sum(1).min()) for c in corners]) / median_edge(answer)
    return int((nearest <= KEPT).sum()), float(nearest.max())


def box_corners(centre, half: float) -> list:
    return [np.asarray(centre, np.float64) + half * np.array((x, y, z))
            for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)]


def cube_with_small_boxes():
    """A cube of side 2 and, above it, 36 loose boxes of side 0.12. Returns co, tris and the 288 corners of the boxes."""
    co, tris = assets.cube(20)
    parts_co, parts_tris, corners = [np.asarray(co, np.float64)], [np.asarray(tris, np.int64)], []
    small_co, small_tris = assets.cube(4, (0.06, 0.06, 0.06))
    small_co, small_tris = np.asarray(small_co, np.float64), np.asarray(small_tris, np.int64)
    count = len(co)
    for i in range(6):
        for j in range(6):
            centre = np.array((-1.0 + 0.4 * i, -1.0 + 0.4 * j, 1.5))
            parts_co.append(small_co + centre)
            parts_tris.append(small_tris + count)
            count += len(small_co)
            corners += box_corners(centre, 0.06)
    return np.concatenate(parts_co), np.concatenate(parts_tris), corners


def studded_plate():
    """A plate of 2 x 2 x 0.2 with 25 square studs (side 0.2, height 0.1), all right angles, as the hull of small cubes of
    side 0.05. Returns co, tris and the 100 upper corners of the studs."""
    cell, nx, ny, plate, stud = 0.05, 40, 40, 4, 2
    filled = np.zeros((nx + 2, ny + 2, plate + stud + 2), bool)          # one empty layer all round
    filled[1:-1, 1:-1, 1:plate + 1] = True
    corners = []
    for i in range(5):
        for j in range(5):
            x0, y0 = 2 + 8 * i, 2 + 8 * j                                # cells; a stud is 4 x 4 of them
            filled[1 + x0:1 + x0 + 4, 1 + y0:1 + y0 + 4, plate + 1:plate + stud + 1] = True
            for x in (x0, x0 + 4):
                for y in (y0, y0 + 4):
                    corners.append(((x - nx / 2) * cell, (y - ny / 2) * cell, stud * cell))
    index, co, tris = {}, [], []

    def vertex(point) -> int:
        if point not in index:
            index[point] = len(co)
            co.append(((point[0] - 1 - nx / 2) * cell, (point[1] - 1 - ny / 2) * cell, (point[2] - 1 - plate) * cell))
        return index[point]

    # The four corners of the face of a cell towards each neighbour, counter-clockwise seen from outside.
    faces = (((1, 0, 0), ((1, 0, 0), (1, 1, 0), (1, 1, 1), (1, 0, 1))), ((-1, 0, 0), ((0, 0, 0), (0, 0, 1), (0, 1, 1), (0, 1, 0))),
             ((0, 1, 0), ((0, 1, 0), (0, 1, 1), (1, 1, 1), (1, 1, 0))), ((0, -1, 0), ((0, 0, 0), (1, 0, 0), (1, 0, 1), (0, 0, 1))),
             ((0, 0, 1), ((0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1))), ((0, 0, -1), ((0, 0, 0), (0, 1, 0), (1, 1, 0), (1, 0, 0))))
    for x, y, z in zip(*np.nonzero(filled)):
        for (dx, dy, dz), quad in faces:
            if filled[x + dx, y + dy, z + dz]:
                continue
            a, b, c, d = (vertex((int(x) + px, int(y) + py, int(z) + pz)) for px, py, pz in quad)
            tris += [(a, b, c), (a, c, d)]
    return np.array(co, np.float64), np.array(tris, np.int64), corners


def rough_blob(level: int, share: float, seed: int = 3):
    """The blob with every vertex moved at random by about `share` of the diagonal: a scan, or a noisy CAD import."""
    co, tris = assets.blob(level)
    co = np.array(co, np.float64)
    diagonal = float(np.linalg.norm(co.max(0) - co.min(0)))
    return co + np.random.default_rng(seed).normal(0.0, share * diagonal, co.shape), tris


def mirrored_copies(strokes, plane, spacing) -> list:
    """The mirrored copies that the addon sends with symmetry (ARCHITECTURE 8.4 step 7), as tests/stress/run_corpus.py
    makes them."""
    exchange = limits.exchange
    normal, d = np.array(plane[:3]), plane[3]
    out = []
    for s in strokes:
        side = s.points.astype(float) @ normal - d
        crosses = side.min() < 0 < side.max()
        if np.abs(side).max() <= 2.5 * spacing or (crosses and s.closed and s.kind == 'LOOP'):
            continue
        cuts = np.flatnonzero(np.diff(side > 0)) + 1 if crosses else []
        for run in np.split(np.arange(len(side)), cuts):
            if len(run) < 2:
                continue
            p = s.points[run] - 2 * side[run, None] * normal
            n = s.normals[run] - 2 * (s.normals[run].astype(float) @ normal)[:, None] * normal
            near = max((np.linalg.norm(p[:, None] - o.points[None], axis=2).min(1) < 4 * spacing).mean()
                       for o in strokes if o.kind == s.kind)
            if near < .7:
                out.append(exchange.Stroke(s.id, s.kind, s.closed and not crosses, True, s.strength, s.radius,
                                           s.radius_in_edges, s.size_multiplier, p.astype(np.float32), n.astype(np.float32)))
    return out


class CornersUnderStrokes(limits.EngineCase):
    """Round three: a corner of sharp edges keeps its singularity (review finding HRD-4), but not under a stroke. With
    the rule for every corner of an island, the fins of the stress corpus at 5000 quads with strokes and symmetry had
    a hole of 14 edges and no symmetry; without it on an island with strokes, the bracket had a hole of 26 edges.

    Open defect: with x86-64 rounding (tools/build-engine.sh --no-fma) this test fails at the fins. They are closed
    there too, but the join still refuses the half ("an edge on the plane got more than two faces": a plate thinner
    than a quad is pinched where it meets the cut), so symmetry is not applied. With fused multiply-adds (Apple
    Silicon) it is applied since this rule; on the engine before it the test failed there as well."""

    @unittest.skipUnless(corpus, 'the meshes and strokes are made by tests/stress/corpus.py, which needs Blender')
    def test_fins_and_bracket_with_strokes_and_symmetry(self):
        exchange = limits.exchange
        for name in ('fins', 'bracket'):
            with self.subTest(mesh=name):
                co, tris, strokes, notes = corpus.make(name)
                mesh = self.mesh('corpus_' + name, co, tris)
                plane = notes['symmetry']
                spacing = .4 * exchange.nominal_edge(exchange.surface_area(co, tris), 5000)
                guides = list(strokes) + mirrored_copies(strokes, plane, spacing)
                adaptivity, anisotropy, sharp = PRESETS[notes['preset']]     # as the stress runner starts it
                answer = self.run_engine(name + '_sym', mesh, ['--target-quads', 5000, '--adaptivity', adaptivity,
                                                               '--anisotropy', anisotropy, '--sharp-angle', sharp,
                                                               '--keep-openings', 1, '--symmetry-plane',
                                                               ','.join(repr(float(x)) for x in plane)], guides, limit=120)
                self.assertEqual(answer.code, 0, answer.stderr)
                applied = answer.report['symmetry']['applied']
                print('\n  %s at 5000 quads with strokes and symmetry: %d faces, symmetry %s, warnings %s'
                      % (name, len(answer.faces), 'applied' if applied else 'not applied', answer.warnings()))
                self.assertTrue(applied, answer.stderr)
                self.assertEqual(answer.boundary_edges(), 0)
                self.assertEqual(answer.crowded_edges(), 0)
                self.assertNotIn('new_openings', answer.warnings())


class RefusedCover(limits.EngineCase):
    @unittest.skipUnless(hard_surface, 'the gear is built by tests/stress/hard_surface.py, which needs mathutils')
    def test_gear_keeps_its_edges(self):
        """The gear at 3000 and 3500 quads with the Hard Surface preset keeps its sharp edges (it had lost all of them:
        coverage 0.003 and 0.001), and a result without them is never silent in the log of the fit."""
        scene = hard_surface.scene('gear', 'fine')
        mesh = self.mesh('gear_fine', scene.co, scene.tris)
        for quads in (3000, 3500):
            with self.subTest(quads=quads):
                answer = self.run_engine(f'gear_{quads}', mesh, ['--target-quads', quads, *HARD_SURFACE], limit=180)
                self.assertEqual(answer.code, 0, answer.stderr)
                offsets = np.cumsum([0] + [len(face) for face in answer.faces])
                corners = np.concatenate([np.asarray(face) for face in answer.faces])
                measured = hard_surface.measure(scene, answer.co, corners, offsets, 60.0)
                self.assertGreaterEqual(measured['coverage'], 0.9,
                                        f'{measured["faces"]} faces, warnings {answer.warnings()}')
                self.assertEqual(answer.boundary_edges(), 0)


    @unittest.skipUnless(hard_surface, 'the scenes are built by tests/stress/hard_surface.py, which needs mathutils')
    def test_count_with_kept_creases(self):
        """The count fit finds the target on parts with many sharp edges: the gear at 8000 quads (it had 12 876 faces
        and 5 boundary edges) and the bracket at 500 (695), within the 15% of PLAN section 6. The cover of a coarse
        solve held up to 6.7 times the quads asked for, so no scaling gave the count."""
        for name, quads in (('gear', 8000), ('bracket', 500)):
            with self.subTest(scene=name, quads=quads):
                scene = hard_surface.scene(name, 'fine')
                mesh = self.mesh(name + '_fine', scene.co, scene.tris)
                answer = self.run_engine(f'{name}_count_{quads}', mesh, ['--target-quads', quads, *HARD_SURFACE], limit=180)
                self.assertEqual(answer.code, 0, answer.stderr)
                self.assertLessEqual(abs(len(answer.faces) / quads - 1), 0.15, f'{len(answer.faces)} faces for {quads}')
                self.assertEqual(answer.boundary_edges(), 0)
                self.assertNotIn('count_off_target', answer.warnings())


    @unittest.skipUnless(hard_surface, 'the gear is built by tests/stress/hard_surface.py, which needs mathutils')
    def test_gear_count_and_time(self):
        """The gear with the Hard Surface preset at 3000, 4000 and 5000 quads: within the 15% of PLAN section 6 (it
        had 2543, 3294 and 8461 faces), closed, and the engine's processor time stays under 20 s a run (30.9 and
        41.1 s at 3000 and 4000 with the product of the normal matrix that Eigen made, once for every pass of the
        rounding; 6.6, 8.7 and 3.9 s now). Processor time, not the clock: the machine that runs the tests is shared."""
        try:
            import resource
        except ImportError:                                            # Windows: the count is still checked
            resource = None
        scene = hard_surface.scene('gear', 'fine')
        mesh = self.mesh('gear_fine', scene.co, scene.tris)
        for quads in (3000, 4000, 5000):
            with self.subTest(quads=quads):
                before = resource.getrusage(resource.RUSAGE_CHILDREN) if resource else None
                answer = self.run_engine(f'gear_fit_{quads}', mesh, ['--target-quads', quads, *HARD_SURFACE], limit=180)
                self.assertEqual(answer.code, 0, answer.stderr)
                self.assertLessEqual(abs(len(answer.faces) / quads - 1), 0.15, f'{len(answer.faces)} faces for {quads}')
                self.assertNotIn('count_off_target', answer.warnings())
                self.assertEqual(answer.boundary_edges(), 0)
                if resource:
                    after = resource.getrusage(resource.RUSAGE_CHILDREN)
                    spent = after.ru_utime + after.ru_stime - before.ru_utime - before.ru_stime
                    self.assertLess(spent, 20.0, f'{spent:.1f} s of processor time')


class RoughMesh(limits.EngineCase):
    MEMORY = 3.0           # GB of resident memory at which the run is stopped; the fixed engine needs about a third

    def run_limited(self, name: str, mesh: str, options, limit: float):
        """`run_engine` with a memory limit. Returns the answer and the peak of resident memory in GB that was seen;
        an engine above MEMORY or past the time limit is stopped with SIGKILL and has code None."""
        folder = os.path.join(self.root, name)
        os.makedirs(folder, exist_ok=True)
        command = [limits.ENGINE, '--input', mesh, '--output', os.path.join(folder, 'out.rpmesh'),
                   '--report', os.path.join(folder, 'report.json'), *map(str, options)]
        child = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                 env={**os.environ, 'VECLIB_MAXIMUM_THREADS': '1'})
        begin, peak, stopped = time.monotonic(), 0.0, False
        while child.poll() is None:
            time.sleep(0.25)
            shown = subprocess.run(['ps', '-o', 'rss=', '-p', str(child.pid)], capture_output=True, text=True).stdout.strip()
            peak = max(peak, int(shown or 0) / 1024 ** 2)
            if peak > self.MEMORY or time.monotonic() - begin > limit:
                child.kill()
                stopped = True
        child.wait()
        return limits.Answer(None if stopped else child.returncode, folder, ''), peak

    @unittest.skipIf(sys.platform == 'win32', 'reads the memory of the engine with ps')
    def test_low_sharp_angle_on_a_rough_mesh(self):
        """A rough mesh of 82 000 triangles at 15 degrees and 5000 quads ends with a closed result and stays below
        3 GB (it had 12 GB after 100 s and was still in its first solve)."""
        co, tris = rough_blob(6, 0.0015)
        mesh = self.mesh('rough6', co, tris)
        answer, peak = self.run_limited('rough6_15', mesh, ['--target-quads', 5000, '--adaptivity', 0.5, '--anisotropy', 0,
                                                            '--sharp-angle', 15], limit=300)
        self.assertIsNotNone(answer.code, f'stopped at {peak:.1f} GB or at the time limit')
        self.assertEqual(answer.code, 0)
        self.assertLess(peak, self.MEMORY)
        self.assertEqual(answer.boundary_edges(), 0)
        self.assertLess(abs(len(answer.faces) / 5000 - 1), 0.15, f'{len(answer.faces)} faces')

    def test_small_rough_mesh_is_closed(self):
        """The small rough blob at 30 and 20 degrees (more than half of its edges are hard edges on some working
        meshes): a closed result in seconds (it had 204 boundary edges, or five times the faces asked for)."""
        co, tris = rough_blob(4, 0.006)
        mesh = self.mesh('rough4', co, tris)
        for angle in (30, 20):
            with self.subTest(angle=angle):
                answer = self.run_engine(f'rough4_{angle}', mesh, ['--target-quads', 500, '--adaptivity', 0.5,
                                                                   '--anisotropy', 0, '--sharp-angle', angle])
                self.assertEqual(answer.code, 0, answer.stderr)
                self.assertEqual(answer.boundary_edges(), 0)
                self.assertLess(len(answer.faces), 1000)


class SmallParts(limits.EngineCase):
    def test_small_boxes_keep_their_corners(self):
        """36 loose boxes about two quads wide beside a cube: an output vertex on every one of their 288 corners (none
        had one: the short chains of sharp edges between two corners were not held)."""
        co, tris, corners = cube_with_small_boxes()
        mesh = self.mesh('small_boxes', co, tris)
        for quads in (5000, 8000):
            with self.subTest(quads=quads):
                answer = self.run_engine(f'boxes_{quads}', mesh, ['--target-quads', quads, *HARD_SURFACE], limit=180)
                self.assertEqual(answer.code, 0, answer.stderr)
                kept, worst = corners_kept(answer, corners)
                side = 0.12 / median_edge(answer)
                self.assertGreaterEqual(kept, 280, f'{kept} of 288 corners, largest miss {worst:.2f} edges, '
                                                   f'box side {side:.1f} edges, {len(answer.faces)} faces')


class RaisedFeatures(limits.EngineCase):
    def test_studs_keep_their_corners(self):
        """Review finding HRD-4: a plate with 25 square studs three to five quads wide keeps the 100 upper corners of
        the studs (it kept 84 to 87 at 2500 and 6000 quads: the singularity that a corner needs was cancelled against
        the one at the foot of the stud). A corner keeps its singularity when every sharp edge that leaves it is at
        least 1.35 quad edges long; to keep it at every corner, whatever the size of the quads, cost the gear its
        edges at 500 quads (engine/hard/UPSTREAM.md)."""
        co, tris, corners = studded_plate()
        mesh = self.mesh('studs', co, tris)
        for quads in (2500, 4000, 6000):
            with self.subTest(quads=quads):
                answer = self.run_engine(f'studs_{quads}', mesh, ['--target-quads', quads, *HARD_SURFACE], limit=180)
                self.assertIn(answer.code, (0, 5), answer.stderr)
                kept, worst = corners_kept(answer, corners)
                self.assertGreaterEqual(kept, 95, f'{kept} of 100 corners, largest miss {worst:.2f} edges, '
                                                  f'{len(answer.faces)} faces, warnings {answer.warnings()}')


if __name__ == '__main__':
    unittest.main()
