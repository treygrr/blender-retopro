# SPDX-License-Identifier: MIT
"""The hard-surface engine keeps the corners of an open sheet, both halves of a model with a thin neck, and flat sides
at plain proportions; and it does not repeat a cover solve that was given up.

Four faults that the second review found in the extraction of this core (and of the organic one), each with the test
that keeps it fixed. Every engine start has a time limit: an engine that passes it is stopped with SIGKILL, never with
a signal that writes a crash report, and the test fails.

- `SheetCorners` (finding HC2-1): a cross point on a corner of the boundary has two edges in the quad graph and was
  dissolved like a point in the middle of a line. Every convex corner of an open sheet was cut off by about one quad,
  and with symmetry a rim had a notch one quad deep where it meets the cut.
- `JoinedParts` (finding HC2-2): of the groups of faces that the extraction left, only the largest was kept. Where a
  neck thinner than a quad is not extracted, a whole finished half of the model was thrown away (coverage 0.50).
- `PlainProportions` (finding HC2-3): a flat side that lies half-way between two values of the grid of the position
  keys (every odd 64th of the half length does) got two keys for one crossing point, and filled with irregular
  vertices and triangles.
- `RememberedOverflow` (finding HC2-4): a cover solve that was given up for its hard edges was tried again in every
  solve of the count fit, on the same working mesh, before the island was solved without sharp edges.

    tools/run-tests.sh engine/hard/test_extraction --core hard          with the installed retopro-engine-hard

The engine is RETOPRO_TEST_ENGINE; without it the tests are skipped. numpy only, no Blender.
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

HARD_SURFACE = ('--adaptivity', '0.2', '--anisotropy', '0', '--sharp-angle', '60')     # the preset, ARCHITECTURE 9.2
PLANE = ('--symmetry-plane', '1,0,0,0')


def median_edge(answer) -> float:
    return float(np.median([np.linalg.norm(answer.co[a] - answer.co[b]) for a, b in answer.edge_uses()]))


def flat_sheet(cells: int, keep):
    """The square from -1 to 1 at z = 0 in `cells` x `cells` cells of two triangles, without the cells whose centre
    `keep(x, y)` refuses."""
    xs = np.linspace(-1.0, 1.0, cells + 1)
    co = np.array([(x, y, 0.0) for y in xs for x in xs])
    tris = []
    for j in range(cells):
        for i in range(cells):
            if not keep((xs[i] + xs[i + 1]) / 2, (xs[j] + xs[j + 1]) / 2):
                continue
            a = j * (cells + 1) + i
            tris += [(a, a + 1, a + cells + 2), (a, a + cells + 2, a + cells + 1)]
    used, inverse = np.unique(np.array(tris), return_inverse=True)
    return co[used], inverse.reshape(-1, 3)


def open_tube(radius: float = 0.4, around: int = 96, rows: int = 60):
    """A tube along z from -1 to 1, open at both ends."""
    angles = np.arange(around) * 2 * np.pi / around
    co = np.array([(radius * np.cos(t), radius * np.sin(t), z) for z in np.linspace(-1.0, 1.0, rows + 1) for t in angles])
    tris = []
    for j in range(rows):
        for i in range(around):
            p, q = j * around + i, j * around + (i + 1) % around
            tris += [(p, q, q + around), (p, q + around, p + around)]
    return co, np.array(tris)


def dumbbell(neck: float, length: float = 0.15, around: int = 96, radius: float = 0.5):
    """Two spheres of `radius` on the z axis, joined by a neck of radius `neck`: one closed surface of revolution."""
    centre = length / 2 + np.sqrt(radius * radius - neck * neck)
    profile = [(radius * np.sin(t), -centre + radius * np.cos(t)) for t in np.linspace(np.pi, np.arcsin(neck / radius), 70)[1:]]
    profile += [(neck, z) for z in np.linspace(-length / 2, length / 2, max(2, int(length / 0.01)) + 1)[1:-1]]
    profile += [(r, -z) for r, z in profile[:69]][::-1]
    angles = np.arange(around) * 2 * np.pi / around
    co = [(r * np.cos(t), r * np.sin(t), z) for r, z in profile for t in angles]
    tris, rings = [], len(profile)
    for j in range(rings - 1):
        for i in range(around):
            p, q = j * around + i, j * around + (i + 1) % around
            tris += [(p, q, q + around), (p, q + around, p + around)]
    pole = len(co)
    co += [(0.0, 0.0, -centre - radius), (0.0, 0.0, centre + radius)]
    for i in range(around):
        tris += [(pole, (i + 1) % around, i), (pole + 1, (rings - 1) * around + i, (rings - 1) * around + (i + 1) % around)]
    return np.array(co), np.array(tris)


class SheetCorners(limits.EngineCase):
    def test_corners_of_flat_sheets(self):
        """A flat sheet with a square hole and an L-shaped sheet, Hard Surface preset: an output vertex on every convex
        corner of the outline (the nearest one was 0.7 to 1.0 quad edges away at 1500 and 5000 quads, and 0.23 to 0.73
        at 300), and no more irregular vertices than the hole's or the L's own corners ask for (3 to 5 before)."""
        scenes = (('hole', flat_sheet(40, lambda x, y: not (abs(x) < 0.4 and abs(y) < 0.4)),
                   ((-1, -1, 0), (1, -1, 0), (1, 1, 0), (-1, 1, 0))),
                  ('ell', flat_sheet(40, lambda x, y: not (x > 0 and y > 0)),
                   ((-1, -1, 0), (1, -1, 0), (1, 0, 0), (0, 1, 0), (-1, 1, 0))))
        for name, (co, tris), corners in scenes:
            mesh = self.mesh('sheet_' + name, co, tris)
            for quads in (300, 1500, 5000):
                with self.subTest(sheet=name, quads=quads):
                    answer = self.run_engine(f'sheet_{name}_{quads}', mesh, ['--target-quads', quads, *HARD_SURFACE])
                    self.assertEqual(answer.code, 0, answer.stderr)
                    edge = median_edge(answer)
                    miss = [float(np.linalg.norm(answer.co - np.array(corner, np.float64), axis=1).min()) / edge
                            for corner in corners]
                    self.assertLessEqual(max(miss), 0.1, f'corners are {[round(m, 2) for m in miss]} quad edges from the '
                                                         f'nearest vertex, {len(answer.faces)} faces')
                    self.assertLessEqual(answer.report['output']['irregular_vertices'], 1)

    def test_rims_of_an_open_tube_with_symmetry(self):
        """An open tube with symmetry across its axis: both rims are level where they meet the cut (one or two rim
        vertices at x = 0 lay 0.9 to 1.05 quad edges inside the tube at 300 to 5000 quads: a V notch in the middle of
        each rim, with symmetry applied and no warning)."""
        co, tris = open_tube()
        mesh = self.mesh('open_tube', co, tris)
        for quads in (300, 600, 1500, 2500, 5000):
            with self.subTest(quads=quads):
                answer = self.run_engine(f'tube_{quads}', mesh, ['--target-quads', quads, *HARD_SURFACE, *PLANE])
                self.assertEqual(answer.code, 0, answer.stderr)
                self.assertTrue(answer.report['symmetry']['applied'], answer.warnings())
                rim = sorted({vertex for pair, count in answer.edge_uses().items() if count == 1 for vertex in pair})
                self.assertGreaterEqual(len(rim), 6, 'the tube came back closed')
                depth = (1.0 - np.abs(answer.co[rim, 2])) / median_edge(answer)
                worst = int(np.argmax(depth))
                self.assertLessEqual(float(depth[worst]), 0.3, f'a rim vertex at x = {answer.co[rim[worst], 0]:.3f} lies '
                                                               f'{depth[worst]:.2f} quad edges inside the end of the tube')


class JoinedParts(limits.EngineCase):
    def test_two_spheres_on_a_thin_neck(self):
        """Two spheres joined by a neck of radius 0.03 or 0.015, 300 to 6000 quads: both spheres come back, closed (with
        the thinner neck one sphere was gone at 600, 1000 and 3000 quads: exit 5, coverage 0.50; and at 2000 and 6000
        the count fit had been misled by a solve with one half and ended 86% and 67% over the count)."""
        for neck in (0.03, 0.015):
            co, tris = dumbbell(neck)
            mesh = self.mesh(f'dumbbell_{neck}', co, tris)
            for quads in (300, 600, 1000, 2000, 3000, 6000):
                with self.subTest(neck=neck, quads=quads):
                    answer = self.run_engine(f'dumbbell_{neck}_{quads}', mesh,
                                             ['--target-quads', quads, '--adaptivity', '0.2', '--sharp-angle', '60'])
                    self.assertEqual(answer.code, 0, f'{answer.warnings()} {answer.stderr}')
                    self.assertGreaterEqual(answer.report['coverage']['ratio'], 0.97)
                    height = np.array([answer.co[face, 2].mean() for face in answer.faces])
                    below, above = int((height < 0).sum()), int((height > 0).sum())
                    self.assertGreaterEqual(min(below, above), 0.3 * len(answer.faces), f'{below} and {above} faces')
                    self.assertEqual(answer.boundary_edges(), 0)
                    self.assertLessEqual(abs(len(answer.faces) / quads - 1), 0.2, f'{len(answer.faces)} faces for {quads}')


class PlainProportions(limits.EngineCase):
    def test_boxes_at_odd_sixty_fourths(self):
        """Boxes of 2 x 2 x 2h with h an odd 64th: h * 100000 ends in .5, half-way between two values of the grid of
        the position keys. They are as regular as a box beside them (8 irregular vertices, no triangle; at 8000 quads
        17/64 had 159 and 10, 33/64 74 and 2, 47/64 378 and 60, 31/64 657 and 168)."""
        for sixty_fourths in (17, 31, 33, 47):
            mesh = self.mesh(f'box_{sixty_fourths}', *assets.cube(40, (1, 1, sixty_fourths / 64)))
            for quads in (2000, 8000):
                with self.subTest(half_height=f'{sixty_fourths}/64', quads=quads):
                    answer = self.run_engine(f'box_{sixty_fourths}_{quads}', mesh,
                                             ['--target-quads', quads, '--adaptivity', '0.2', '--sharp-angle', '60'])
                    self.assertEqual(answer.code, 0, answer.stderr)
                    output = answer.report['output']
                    self.assertLessEqual(output['irregular_vertices'], 12, f'{output["tris"]} triangles')
                    self.assertEqual(output['tris'], 0)


class RememberedOverflow(limits.EngineCase):
    LIMIT, MEMORY = 240, 4.0           # seconds and GB at which the run is stopped with SIGKILL

    @unittest.skipIf(sys.platform == 'win32', 'reads the memory of the engine with ps')
    def test_a_solve_that_was_given_up_is_tried_once(self):
        """A rough mesh of 82 000 triangles at 15 degrees and 5000 quads: the count fit solves the same working mesh
        two times or more, and the elimination that is given up for its hard edges (4 to 5 s) runs in the first of
        these solves only. The report says that the sharp edges were not kept."""
        co, tris = assets.blob(6)
        co = np.array(co, np.float64)
        diagonal = float(np.linalg.norm(co.max(0) - co.min(0)))
        co += np.random.default_rng(1).normal(0.0, 0.0015 * diagonal, co.shape)
        mesh = self.mesh('rough6_seed1', co, tris)
        folder = os.path.join(self.root, 'rough6_overflow')
        os.makedirs(folder, exist_ok=True)
        log = os.path.join(folder, 'log.txt')
        command = [limits.ENGINE, '--input', mesh, '--output', os.path.join(folder, 'out.rpmesh'),
                   '--report', os.path.join(folder, 'report.json'), '--target-quads', '5000', '--sharp-angle', '15']
        with open(log, 'wb') as err:
            child = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=err,
                                     env={**os.environ, 'VECLIB_MAXIMUM_THREADS': '1', 'RETOPRO_ENGINE_LOG': '1'})
            begin, stopped = time.monotonic(), False
            while child.poll() is None:
                time.sleep(0.25)
                shown = subprocess.run(['ps', '-o', 'rss=', '-p', str(child.pid)], capture_output=True, text=True).stdout.strip()
                if int(shown or 0) / 1024 ** 2 > self.MEMORY or time.monotonic() - begin > self.LIMIT:
                    child.kill()
                    stopped = True
            child.wait()
        self.assertFalse(stopped, 'stopped at the limit of time or memory')
        answer = limits.Answer(child.returncode, folder, '')
        self.assertEqual(answer.code, 0)
        with open(log, encoding='utf-8', errors='replace') as fh:
            lines = fh.read().splitlines()
        given_up = sum('the cover solve was given up after' in line for line in lines)
        without = sum('solved without its sharp edges' in line for line in lines)
        self.assertGreaterEqual(without, 2, 'the count fit made one solve only: this mesh no longer shows the fault')
        self.assertEqual(given_up, 1, f'{without} solves, and the elimination was given up in {given_up} of them')
        self.assertIn('sharp_edges_dropped', answer.warnings())
        self.assertEqual(answer.boundary_edges(), 0)


if __name__ == '__main__':
    unittest.main()
