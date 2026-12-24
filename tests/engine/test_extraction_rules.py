# SPDX-License-Identifier: MIT
"""Both engines keep the corners of an open sheet, both halves of a model with a thin neck, and flat sides at plain
proportions.

Three faults that the second review found in the quad extraction, which the two guides cores share (findings HC2-1,
HC2-2 and HC2-3). They were fixed in the hard-surface core first and then in the organic one, and these tests run with
both (the project rule that a fix for both cores is made in both).

- `SheetCorners` (HC2-1): a cross point on a corner of the boundary has two edges in the quad graph and was dissolved
  like a point in the middle of a line. Every convex corner of an open sheet was cut off by about one quad, and with
  symmetry a rim had a notch one quad deep where it meets the cut. The teeth of a toothed opening are such corners.
- `JoinedParts` (HC2-2): of the groups of faces that the extraction left, only the largest was kept. Where a neck
  thinner than a quad is not extracted, a whole finished half of the model was thrown away (coverage 0.50, exit 5).
- `PlainProportions` (HC2-3): a flat side that lies half-way between two values of the grid of the position keys
  (every odd 64th of the half length does) got two keys for one crossing point, and filled with irregular vertices
  and triangles.

    tools/run-tests.sh engine/test_extraction_rules                    both installed engines
    tools/run-tests.sh engine/test_extraction_rules --core organic

The engine is RETOPRO_TEST_ENGINE, which the runner sets; without it the tests are skipped. Every engine start has a
time limit: an engine that passes it is stopped with SIGKILL, never with a signal that writes a crash report, and the
test fails. numpy only, no Blender.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
import assets  # noqa: E402

exchange = assets.core_module('exchange')

ENGINE = os.environ.get('RETOPRO_TEST_ENGINE', '')
HARD = os.environ.get('RETOPRO_TEST_CORE') == 'hard'               # the engine under test is retopro-engine-hard
LIMIT = 120                # seconds for one engine start; a good run of these takes a few seconds
# The Hard Surface preset (ARCHITECTURE 9.2): these shapes are sheets, tubes and boxes, and their corners and edges are
# what the tests ask about. The artist may send any mesh to either engine with any settings.
HARD_SURFACE = ('--adaptivity', '0.2', '--anisotropy', '0', '--sharp-angle', '60')
PLANE = ('--symmetry-plane', '1,0,0,0')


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

    def median_edge(self) -> float:
        return float(np.median([np.linalg.norm(self.co[a] - self.co[b]) for a, b in self.edge_uses()]))


@unittest.skipUnless(ENGINE and os.path.exists(ENGINE), 'needs RETOPRO_TEST_ENGINE')
class EngineCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = tempfile.mkdtemp(prefix='retopro-extraction-')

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
    def run_engine(cls, name: str, mesh: str, options, limit: float = LIMIT) -> Answer:
        """One start with a time limit. An engine that does not end is stopped with SIGKILL and gives code None."""
        folder = os.path.join(cls.root, name)
        os.makedirs(folder, exist_ok=True)
        command = [ENGINE, '--input', mesh, '--output', os.path.join(folder, 'out.rpmesh'),
                   '--report', os.path.join(folder, 'report.json'), *map(str, options)]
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


def toothed_sheet(radius: float, teeth: int, depth: float, cells: int = 160):
    """A curved sheet (a saddle, 2 x 2) with an opening whose rim has square teeth: `depth` is their share of the
    radius, inwards and outwards. The third review's scene."""
    line = np.linspace(-1.0, 1.0, cells + 1)
    x, y = np.meshgrid(line, line)
    co = np.stack([x.ravel(), y.ravel(), 0.15 * (x.ravel() ** 2 - y.ravel() ** 2)], 1)
    middle = (line[:-1] + line[1:]) / 2
    cx, cy = np.meshgrid(middle - 0.1, middle + 0.05)
    tooth = np.where((np.arctan2(cy, cx) * teeth / (2 * np.pi)) % 1 < 0.5, 1.0, -1.0)
    j, i = np.nonzero(np.hypot(cx, cy) >= radius * (1 + depth * tooth))
    a = j * (cells + 1) + i
    tris = np.stack([np.stack([a, a + 1, a + cells + 2], 1), np.stack([a, a + cells + 2, a + cells + 1], 1)], 1)
    used, tris = np.unique(tris, return_inverse=True)
    return co[used], tris.reshape(-1, 3)


SHEETS = (('hole', lambda: flat_sheet(40, lambda x, y: not (abs(x) < 0.4 and abs(y) < 0.4)),
           ((-1, -1, 0), (1, -1, 0), (1, 1, 0), (-1, 1, 0))),
          ('ell', lambda: flat_sheet(40, lambda x, y: not (x > 0 and y > 0)),
           ((-1, -1, 0), (1, -1, 0), (1, 0, 0), (0, 1, 0), (-1, 1, 0))))


class SheetCorners(EngineCase):
    def test_corners_of_flat_sheets(self):
        """A flat sheet with a square hole and an L-shaped sheet, Hard Surface preset: an output vertex on every convex
        corner of the outline (the nearest one was 0.7 to 1.0 quad edges away at 1500 and 5000 quads, and 0.23 to 0.73
        at 300), and no more irregular vertices than the hole's or the L's own corners ask for (3 to 5 before)."""
        for name, make, corners in SHEETS:
            mesh = self.mesh('sheet_' + name, *make())
            for quads in (300, 1500, 5000):
                with self.subTest(sheet=name, quads=quads):
                    answer = self.run_engine(f'sheet_{name}_{quads}', mesh, ['--target-quads', quads, *HARD_SURFACE])
                    self.assertEqual(answer.code, 0, answer.stderr)
                    edge = answer.median_edge()
                    miss = [float(np.linalg.norm(answer.co - np.array(corner, np.float64), axis=1).min()) / edge
                            for corner in corners]
                    self.assertLessEqual(max(miss), 0.1, f'corners are {[round(m, 2) for m in miss]} quad edges from the '
                                                         f'nearest vertex, {len(answer.faces)} faces')
                    self.assertLessEqual(answer.report['output']['irregular_vertices'], 1)

    def test_teeth_of_an_opening(self):
        """The teeth of a toothed opening are corners of the boundary too: the rim of the result follows them, their
        surface is there, and the report has nothing to warn of. [Third review. Organic core: the rim ran round
        outside the teeth, 137 and 168 boundary edges in all for 274 and 281 now, and their surface was missing:
        coverage 0.9897 at radius 0.22 / 900 quads and 0.9856 at 0.25 / 1000, both with `low_coverage`, 0.9930 at
        0.18 / 1200. Hard-surface core at 0.18 / 1200: the rim touched itself once between two teeth, and the wrapper
        called the piece that this ties off a new opening.]"""
        for radius, teeth, depth, quads in ((0.22, 18, 0.33, 900), (0.18, 16, 0.35, 1200), (0.25, 22, 0.30, 1000)):
            with self.subTest(radius=radius, teeth=teeth, quads=quads):
                mesh = self.mesh(f'teeth_{radius}_{teeth}', *toothed_sheet(radius, teeth, depth))
                answer = self.run_engine(f'teeth_{radius}_{teeth}_{quads}', mesh, ['--target-quads', quads])
                self.assertEqual(answer.code, 0, answer.stderr)
                self.assertEqual(answer.warnings(), [])
                self.assertEqual(answer.report['output']['boundary_loops'], 2)
                self.assertEqual(answer.report['output']['new_boundary_loops'], 0)
                # The teeth are 2% to 3% of the sheet; half of them were missing.
                self.assertGreaterEqual(answer.report['coverage']['ratio'], 0.995)

    def test_rims_of_an_open_tube_with_symmetry(self):
        """An open tube with symmetry across its axis: both rims are level where they meet the cut (one or two rim
        vertices at x = 0 lay 0.9 to 1.05 quad edges inside the tube at 300 to 5000 quads: a V notch in the middle of
        each rim, with symmetry applied and no warning)."""
        mesh = self.mesh('open_tube', *open_tube())
        for quads in (300, 600, 1500, 2500, 5000):
            with self.subTest(quads=quads):
                answer = self.run_engine(f'tube_{quads}', mesh, ['--target-quads', quads, *HARD_SURFACE, *PLANE])
                self.assertEqual(answer.code, 0, answer.stderr)
                self.assertTrue(answer.report['symmetry']['applied'], answer.warnings())
                rim = sorted({vertex for pair, count in answer.edge_uses().items() if count == 1 for vertex in pair})
                self.assertGreaterEqual(len(rim), 6, 'the tube came back closed')
                depth = (1.0 - np.abs(answer.co[rim, 2])) / answer.median_edge()
                worst = int(np.argmax(depth))
                self.assertLessEqual(float(depth[worst]), 0.3, f'a rim vertex at x = {answer.co[rim[worst], 0]:.3f} lies '
                                                               f'{depth[worst]:.2f} quad edges inside the end of the tube')


class JoinedParts(EngineCase):
    # Sharp edges at 60 degrees, and the engine's own default values.
    SETTINGS = (('sharp', ('--adaptivity', '0.2', '--sharp-angle', '60')), ('default', ()))
    # Organic core, sharp values, the thinner neck at 2000 quads: both spheres are there, but the surface is torn at
    # the neck (a hole of 68 edges; 106 before the fix), and the report says so. That is this core's open defect with
    # sharp edges on thin parts (CLAUDE.md, "Organic core does not keep sharp edges and tears thin plates"), not the
    # lost half of this finding. Everything else is asked of this run too. Take the entry out when it comes back closed.
    TORN = () if HARD else (('sharp', 0.015, 2000),)

    def test_two_spheres_on_a_thin_neck(self):
        """Two spheres joined by a neck of radius 0.03 or 0.015, 300 to 6000 quads: both spheres come back, closed.
        [Hard core, sharp values, the thinner neck: one sphere was gone at 600, 1000 and 3000 quads (exit 5, coverage
        0.50), and at 2000 and 6000 the count fit had been misled by a solve with one half and ended 86% and 67% over
        the count. Organic core, default values: one sphere gone at 0.03 / 300 and 0.015 / 1000, twice the count at
        0.015 / 300 and 0.015 / 2000; sharp values: gone at 0.015 / 300, 39% to 91% over the count in four runs.]"""
        for neck in (0.03, 0.015):
            mesh = self.mesh(f'dumbbell_{neck}', *dumbbell(neck))
            for name, settings in self.SETTINGS:
                for quads in (300, 600, 1000, 2000, 3000, 6000):
                    with self.subTest(neck=neck, settings=name, quads=quads):
                        answer = self.run_engine(f'dumbbell_{neck}_{name}_{quads}', mesh, ['--target-quads', quads, *settings])
                        self.assertEqual(answer.code, 0, f'{answer.warnings()} {answer.stderr}')
                        self.assertGreaterEqual(answer.report['coverage']['ratio'], 0.97)
                        height = np.array([answer.co[face, 2].mean() for face in answer.faces])
                        below, above = int((height < 0).sum()), int((height > 0).sum())
                        self.assertGreaterEqual(min(below, above), 0.3 * len(answer.faces), f'{below} and {above} faces')
                        if (name, neck, quads) in self.TORN:
                            self.assertGreater(answer.boundary_edges(), 0, 'closed now: take this run out of TORN')
                            self.assertIn('new_openings', answer.warnings())
                        else:
                            self.assertEqual(answer.boundary_edges(), 0)
                        self.assertLessEqual(abs(len(answer.faces) / quads - 1), 0.2, f'{len(answer.faces)} faces for {quads}')


class PlainProportions(EngineCase):
    def test_boxes_at_odd_sixty_fourths(self):
        """Boxes of 2 x 2 x 2h with h an odd 64th: h * 100000 ends in .5, half-way between two values of the grid of
        the position keys. They are as regular as a box beside them, one that is 0.05 / 64 higher.

        The hard-surface core keeps the edges of a box, so that is 8 irregular vertices and no triangle [at 8000 quads
        17/64 had 159 and 10, 33/64 74 and 2, 47/64 378 and 60, 31/64 657 and 168]. The organic core rounds the edges of
        every box with some irregular vertices and triangles (18 to 80 and 4 to 22 on the boxes beside these), so it
        is held to twice what the box beside has, and 8 more [17/64: 93 and 191 irregular vertices at 2000 and 8000
        quads against 32 and 75 beside it; 31/64: 130 and 712 against 26 and 43; 47/64: 76 and 357 against 18 and 32]."""
        options = ('--adaptivity', '0.2', '--sharp-angle', '60')
        for sixty_fourths in (17, 31, 33, 47):
            mesh = self.mesh(f'box_{sixty_fourths}', *assets.cube(40, (1, 1, sixty_fourths / 64)))
            beside = self.mesh(f'box_beside_{sixty_fourths}', *assets.cube(40, (1, 1, (sixty_fourths + 0.05) / 64)))
            for quads in (2000, 8000):
                with self.subTest(half_height=f'{sixty_fourths}/64', quads=quads):
                    answer = self.run_engine(f'box_{sixty_fourths}_{quads}', mesh, ['--target-quads', quads, *options])
                    self.assertEqual(answer.code, 0, answer.stderr)
                    output = answer.report['output']
                    if HARD:
                        self.assertLessEqual(output['irregular_vertices'], 12, f'{output["tris"]} triangles')
                        self.assertEqual(output['tris'], 0)
                        continue
                    other = self.run_engine(f'box_beside_{sixty_fourths}_{quads}', beside, ['--target-quads', quads, *options])
                    self.assertEqual(other.code, 0, other.stderr)
                    usual = other.report['output']
                    self.assertLessEqual(output['irregular_vertices'], 2 * usual['irregular_vertices'] + 8,
                                         f'{usual["irregular_vertices"]} on the box beside it')
                    self.assertLessEqual(output['tris'], 2 * usual['tris'] + 8, f'{usual["tris"]} on the box beside it')


if __name__ == '__main__':
    unittest.main()
