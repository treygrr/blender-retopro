# SPDX-License-Identifier: MIT
"""Flow, Loop, Density, openings and the cut plane in the core, measured through the driver.

The limits are those of ARCHITECTURE section 12.4 that the driver can show, measured as ENGINE_CONTRACT section 7.3
defines them (`guide_metrics.py`), and the checks of work package E1 (ARCHITECTURE section 13). A limit that is
missed fails with its number; the figures of a run are printed at the end.

This is the hard-surface core's own file (engine/hard): a copy of engine/variants/E1b/tests/engine/test_core_guides.py,
with only this paragraph changed. Its helpers `core_scenes.py` and `guide_metrics.py` are next to it; the files of the
same names one folder up belong to the organic core. The runner keeps the two apart (tests/run.py, load_for_core).

    tools/build-engine.sh build --core hard --target driver          engine/build/default/core_driver-hard
    tools/run-tests.sh engine/hard/test_core_guides                  with that driver

Skipped without RETOPRO_TEST_DRIVER (the path of `core_driver-hard`), which the runner sets to the driver above when
the caller names none. Alone:

    RETOPRO_TEST_DRIVER=.../core_driver-hard python test_core_guides.py -v [Class[.test]]

RETOPRO_TEST_JOBS: driver runs at the same time (default 4). RETOPRO_TEST_FAST=1 leaves out the 1.3M triangle run.
numpy only, no Blender.
"""
from __future__ import annotations

import collections
import hashlib
import math
import os
import statistics
import subprocess
import sys
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor

import numpy as np

HERE = os.path.dirname(os.path.realpath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import core_scenes as cs  # noqa: E402
import guide_metrics as gm  # noqa: E402

COUNTS = (2000, 4000, 8000)
RADII = (None, 5.0)     # the radius of the scene, and 5 quad edges
GUIDED_PRESETS = ('neutral', 'ORGANIC')     # ARCHITECTURE 12.4: guided runs with both
CLOSED = ('sphere', 'capsule', 'blob', 'cube', 'thin_plate', 'eye_in_head', 'two_spheres')

Spec = collections.namedtuple('Spec', 'name kind quads edges preset jitter multiplier args guided',
                              defaults=(None, 'neutral', 0.0, .5, (), True))

_scenes = None
_cache = {}
_lock = threading.Lock()
_figures = []


def scenes() -> cs.Scenes:
    global _scenes
    if _scenes is None:
        _scenes = cs.Scenes(os.environ.get('RETOPRO_TEST_KEEP') or None)
    return _scenes


def tearDownModule():
    if _figures:
        width = max(len(name) for name, _, _ in _figures)
        print('\nMeasured (%d driver runs):' % len(_cache))
        for name, value, limit in _figures:
            print('  %-*s  %-34s %s' % (width, name, value, limit))
    if _scenes is not None:
        _scenes.close()


def figure(name: str, value: str, limit: str = '') -> None:
    _figures.append((name, value, limit))


def run(spec: Spec) -> cs.Result:
    with _lock:
        if spec in _cache:
            return _cache[spec]
    strokes = []
    if spec.kind != 'NONE':
        strokes = scenes().asset_strokes(spec.name, spec.kind, spec.quads, spec.edges, spec.jitter, spec.multiplier)
    result = scenes().run(spec.name, strokes if spec.guided else [], spec.quads, spec.preset, spec.args)
    if not spec.guided:
        cs.measure(result, strokes, result.nominal_edge)
    with _lock:
        _cache.setdefault(spec, result)
        return _cache[spec]


def fetch(specs) -> list:
    """The results of many runs, made side by side."""
    specs = list(specs)
    with ThreadPoolExecutor(max(1, int(os.environ.get('RETOPRO_TEST_JOBS', '4')))) as pool:
        return list(pool.map(run, specs))


def matrix(name: str, kind: str, preset: str = 'neutral') -> list:
    return [Spec(name, kind, quads, edges, preset) for quads in COUNTS for edges in RADII]


def by_radius(specs, results, pick, worst) -> str:
    """The median and the worst value for the radius of the scene and for 5 quad edges, apart."""
    parts = []
    for edges, label in ((None, 'scene radius'), (5.0, '5 edges')):
        values = [v for s, r in zip(specs, results) if s.edges == edges for v in pick(r)]
        parts.append('%s %.2f / %.2f' % (label, statistics.median(values), worst(values)))
    return '; '.join(parts)


def half_blob() -> str:
    co, tris = scenes().geometry('blob')
    scenes().mesh('half_blob', *cs.clip_half(co, tris))
    return 'half_blob'


def md5(path: str) -> str:
    with open(path, 'rb') as handle:
        return hashlib.md5(handle.read()).hexdigest()


def needs_driver(cls):
    return unittest.skipUnless(cs.driver(), 'RETOPRO_TEST_DRIVER does not name the core driver')(cls)


class Base(unittest.TestCase):
    def good(self, results):
        for r in results:
            self.assertEqual(r.returncode, 0, r.stderr[-600:])
            self.assertTrue(r.ok and r.mesh is not None, r.stdout[-300:])
        return results


@needs_driver
class Flow(Base):
    def check(self, name, label, median, worst):
        failures = []
        for preset in GUIDED_PRESETS:
            specs = matrix(name, 'FLOW', preset)
            results = self.good(fetch(specs))
            values = [v for r in results for v in r.flow]
            self.assertNotIn(None, values, '%s: a stroke without edges to measure' % label)
            figure('flow error, %s, %s' % (label, preset), 'median %.2f worst %.2f (%s)' % (statistics.median(values), max(values),
                   by_radius(specs, results, lambda r: r.flow, max)), 'at most %g and %g degrees' % (median, worst))
            if statistics.median(values) > median or max(values) > worst:
                failures.append('%s: median %.2f worst %.2f' % (preset, statistics.median(values), max(values)))
        self.assertEqual(failures, [])

    def test_capsule_helix(self):
        self.check('capsule', 'capsule helix', 12, 15)

    def test_capsule_helix_unguided(self):
        for preset in GUIDED_PRESETS:
            values = [r.flow[0] for r in self.good(fetch(Spec('capsule', 'FLOW', q, preset=preset, guided=False) for q in COUNTS))]
            figure('flow error, capsule helix unguided, ' + preset, ' '.join('%.1f' % v for v in values), 'above 35 degrees')
            self.assertGreater(min(values), 35, values)

    def test_sphere_s_curve(self):
        self.check('sphere', 'sphere S-curve', 6, 12)

    def test_blob_rings_as_flow(self):
        self.check('blob', 'blob rings as Flow', 12, 20)

    def test_thin_plate_one_side(self):
        """A stroke on the upper side of a plate that is thinner than a quad is followed there, and it does not go
        through the plate: the side below lies inside the radius and gets nothing from it (the normals oppose).

        With the rim not sharp (sharp=120) the side below stays as it is without the stroke. With the rim sharp it
        is kept as two loops of edges one quad apart, every line of quads that crosses it goes on below, and so the
        lines below lean with those above, by less. That is a property of a sharp rim, not of the stroke; the figure
        is printed, and only the side with the stroke has a limit."""
        for quads in (2000, 5000):
            for args, rim in ((('sharp=120',), 'rim not sharp'), ((), 'rim sharp')):
                guided, plain = self.good(fetch([Spec('thin_plate', 'FLOW', quads, args=args),
                                                 Spec('thin_plate', 'FLOW', quads, args=args, guided=False)]))
                stroke = guided.strokes[0]
                below = cs.Stroke('FLOW', stroke.points * (1, 1, -1), stroke.normals * (1, 1, -1), False, stroke.radius)
                under = gm.flow_errors(guided.mesh, [below], guided.nominal_edge)[0]
                under_plain = gm.flow_errors(plain.mesh, [below], plain.nominal_edge)[0]
                figure('thin_plate %d, stroke above, %s' % (quads, rim), 'above %.1f, below %.1f (without the stroke %.1f, %.1f)'
                       % (guided.flow[0], under, plain.flow[0], under_plain),
                       'above at most 15' + ('' if args else '; below is reported') + (', below as without' if args else ''))
                self.assertLessEqual(guided.flow[0], 15)
                self.assertEqual(guided.mesh.boundary_edges, 0)
                self.assertEqual(guided.mesh.non_manifold_edges, 0)
                if args:
                    self.assertGreaterEqual(under, min(20.0, under_plain - 5.0))
                else:
                    self.assertGreater(under, guided.flow[0])


@needs_driver
class Loop(Base):
    def values(self, name, label, limit, preset):
        specs = matrix(name, 'LOOP', preset)
        results = self.good(fetch(specs))
        values = [v or 0.0 for r in results for v in r.loop]
        figure('loop coverage, %s, %s' % (label, preset), 'median %.3f worst %.3f (%s)' % (statistics.median(values), min(values),
               by_radius(specs, results, lambda r: [v or 0.0 for v in r.loop], min)), limit)
        return values

    def test_capsule_ring(self):
        medians = {preset: statistics.median(self.values('capsule', 'capsule ring', 'median at least 0.95', preset))
                   for preset in GUIDED_PRESETS}
        self.assertGreaterEqual(min(medians.values()), .95, medians)

    def test_blob_rings(self):
        found = {preset: self.values('blob', 'blob rings', 'median at least 0.90, worst 0.70', preset) for preset in GUIDED_PRESETS}
        self.assertGreaterEqual(min(statistics.median(v) for v in found.values()), .90, found)
        self.assertGreaterEqual(min(min(v) for v in found.values()), .70, found)

    def test_cube_band_hard_surface(self):
        values = self.values('cube', 'cube band', 'at least 0.90', 'HARD_SURFACE')
        self.assertGreaterEqual(min(values), .90, values)

    def test_blob_rings_as_loops_also_flow(self):
        """A loop is a Flow stroke too: the edges around it follow it."""
        for preset in GUIDED_PRESETS:
            values = [v for r in self.good(fetch(matrix('blob', 'LOOP', preset))) for v in r.flow if v is not None]
            figure('flow error of the blob rings as Loop, ' + preset, 'median %.2f worst %.2f' % (statistics.median(values), max(values)),
                   'at most 12 and 20')
            self.assertLessEqual(statistics.median(values), 12, values)
            self.assertLessEqual(max(values), 20, values)

    def test_eye_in_head_other_island(self):
        """A ring on the lid, with the eyeball inside its radius: the eyeball, another island, comes out the same."""
        centre = cs.assets().eyeball_centre()
        for quads in (2000, 5000):
            ringed, plain = self.good(fetch([Spec('eye_in_head', 'LOOP', quads), Spec('eye_in_head', 'NONE', quads)]))
            (v0, f0), (v1, f1) = cs.component_nearest(plain.mesh, centre), cs.component_nearest(ringed.mesh, centre)
            figure('eye_in_head %d, lid ring' % quads, 'coverage %.2f, eyeball of %d faces' % (ringed.loop[0] or 0, len(f0)),
                   'eyeball identical')
            self.assertEqual(v0.shape, v1.shape)
            self.assertTrue(np.array_equal(v0, v1) and f0 == f1, 'the eyeball changed with the ring on the lid')


@needs_driver
class Density(Base):
    def test_finer_on_sphere_and_blob(self):
        cases = [(preset, multiplier, limit, name) for preset in GUIDED_PRESETS for multiplier, limit in ((.5, .70), (.35, .50))
                 for name in ('sphere', 'blob')]
        results = self.good(fetch(Spec(name, 'DENSITY', 8000, preset=preset, multiplier=multiplier) for preset, multiplier, _, name in cases))
        failures = []
        for (preset, multiplier, limit, name), r in zip(cases, results):
            figure('density %g on %s at 8000, %s' % (multiplier, name, preset), 'achieved %.3f, %d faces' % (r.size[0] or 9, r.faces),
                   'at most %.2f' % limit)
            if r.size[0] is None or r.size[0] > limit:
                failures.append((preset, multiplier, name, r.size[0]))
        self.assertEqual(failures, [])

    def test_paint_moves_quads(self):
        """Paint does not add quads: the count stays near the one without paint."""
        for name in ('sphere', 'blob'):
            plain = self.good(fetch([Spec(name, 'NONE', 8000)]))[0]
            for multiplier in (.5, .35):
                painted = self.good(fetch([Spec(name, 'DENSITY', 8000, multiplier=multiplier)]))[0]
                figure('faces with density %g on %s' % (multiplier, name), '%d against %d without' % (painted.faces, plain.faces), 'within 15%')
                self.assertLess(abs(painted.faces - plain.faces), .15 * plain.faces)

    def test_two_spheres_small_one_painted(self):
        small_centre, small_radius = np.array([2.2, 0, 0]), .3

        def median_edge(result):
            mesh = result.mesh
            near = np.linalg.norm(mesh.edge_midpoints - small_centre, axis=1) < 1.5 * small_radius
            return float(np.median(mesh.edge_lengths[near]))

        for preset in GUIDED_PRESETS:
            painted, plain = self.good(fetch([Spec('two_spheres', 'DENSITY', 4000, preset=preset, multiplier=.5),
                                              Spec('two_spheres', 'NONE', 4000, preset=preset)]))
            ratio = median_edge(painted) / median_edge(plain)
            figure('two_spheres at 4000, small one painted 0.5, ' + preset, 'median edge %.3f of the unpainted one, %d faces against %d'
                   % (ratio, painted.faces, plain.faces), 'at most 0.70')
            self.assertLessEqual(ratio, .70)

    def test_coarser_is_reported(self):
        """Toward coarser is experimental (ARCHITECTURE 10.4): the figures are shown, and only the direction is held."""
        for name in ('sphere', 'blob'):
            r = self.good(fetch([Spec(name, 'DENSITY', 8000, multiplier=2.0)]))[0]
            figure('density 2 on %s at 8000' % name, 'achieved %.3f (%s)' % (r.size[0] or 0, gm.status('DENSITY', r.size[0], 2.0)), 'above 1')
            self.assertGreater(r.size[0] or 0, 1.0)


@needs_driver
class HandDrawn(Base):
    def test_jittered_s_curve(self):
        states = []
        for preset in GUIDED_PRESETS:
            flow, loop = self.good(fetch([Spec('sphere', 'FLOW', 5000, preset=preset, jitter=.27),
                                          Spec('sphere', 'LOOP', 5000, preset=preset, jitter=.27)]))
            figure('sphere S-curve at 5000, jitter 0.27, FLOW, ' + preset, 'flow error %.2f' % flow.flow[0], 'followed: at most 15')
            figure('sphere S-curve at 5000, jitter 0.27, open LOOP, ' + preset, 'coverage %.3f' % (loop.loop[0] or 0), 'followed: at least 0.85')
            states += [gm.status('FLOW', flow.flow[0]), gm.status('LOOP', loop.loop[0])]
        self.assertEqual(states, ['followed'] * len(states))


@needs_driver
class Openings(Base):
    def test_closed_input_stays_closed(self):
        specs = [Spec(name, kind, 2000) for name in CLOSED for kind in ('NONE', 'FLOW', 'LOOP', 'DENSITY')]
        worst = max(r.mesh.boundary_edges for r in self.good(fetch(specs)))
        figure('closed inputs, with and without strokes', '%d runs, most boundary edges %d' % (len(specs), worst), '0')
        self.assertEqual(worst, 0)

    def test_thin_plate_holes_round_the_rim(self):
        """A hole that goes round the rim of the plate (thinner than a quad) was left open, or half open, because
        every quad that could close it has another vertex of the hole "inside" when seen along its normal. Whether a
        count was hit depended on the last bit of the arithmetic: with fused multiply-adds (Apple Silicon) the plate
        had 5 to 12 boundary edges at 3200, 5400, 6800 and 7300 quads and 6 with the Hard Surface preset at 6250;
        without them (x86-64) at 2000, 3400, 4300, 4500 and 7000 (round three, finding CI2-1). Counts whose hole is
        longer than 65 edges, which the contract leaves open (5900, 7750, 7800, 7900), are not in the list."""
        counts = (2000, 3200, 3400, 4100, 4300, 4500, 5400, 6300, 6800, 6900, 7000, 7100, 7300, 7400)
        specs = [Spec('thin_plate', 'NONE', quads) for quads in counts] + [Spec('thin_plate', 'NONE', 6250, preset='HARD_SURFACE')]
        results = self.good(fetch(specs))
        open_edges = {'%s %d' % (s.preset, s.quads): r.mesh.boundary_edges for s, r in zip(specs, results) if r.mesh.boundary_edges}
        crowded = sum(r.mesh.non_manifold_edges for r in results)
        figure('thin plate at %d counts' % len(specs), 'boundary edges %s, non-manifold edges %d' % (open_edges or 0, crowded), '0')
        self.assertEqual(open_edges, {})
        self.assertEqual(crowded, 0)

    def test_bowl_keep_openings(self):
        for quads in (1000, 4000):
            kept, filled = self.good(fetch([Spec('bowl', 'NONE', quads, args=('keep=1',)), Spec('bowl', 'NONE', quads, args=('keep=0',))]))
            rim = kept.mesh.boundary_edges
            figure('bowl at %d' % quads, 'rim of %d edges kept; with keep 0: %d boundary edges' % (rim, filled.mesh.boundary_edges),
                   'open; closed when at most 65')
            self.assertGreater(rim, 0)
            self.assertEqual(filled.mesh.boundary_edges, 0 if rim <= 65 else rim)

    def test_half_blob_cut_stays_open(self):
        """The cut of a symmetric solve is never closed, also where an opening of its size would be (keep 0)."""
        name = half_blob()
        for quads in (1000, 3000, 8000):
            cut, free = self.good(fetch([Spec(name, 'NONE', quads, args=('keep=0', 'cut=1,0,0,0')), Spec(name, 'NONE', quads, args=('keep=0',))]))
            border = cs.boundary_edges(cut.mesh)
            off = max(abs(float(cut.mesh.vertices[v][0])) for e in border for v in e) if border else 0.0
            figure('half blob at %d, keep 0, cut plane' % quads, 'cut of %d edges open, farthest %.2g working edges from the plane; '
                   'without the plane %d boundary edges' % (len(border), off / cut.working_edge, free.mesh.boundary_edges), 'open, within 0.25')
            self.assertGreater(len(border), 0)
            self.assertLessEqual(off, .25 * cut.working_edge)
            self.assertEqual(cut.mesh.non_manifold_edges, 0)
            if len(border) <= 65:
                self.assertEqual(free.mesh.boundary_edges, 0, 'without the cut plane an opening of this size is closed')


@needs_driver
class MirroredStroke(Base):
    def stroke(self, tilt, quads, edges):
        """A flow stroke across the forehead of the blob, 80% of it on the negative side of x = 0, and its mirrored
        copy, as the addon sends them with symmetry on. With a tilt it crosses the plane at an angle."""
        a = cs.assets()
        t = np.linspace(-.8, .2, 200)
        line = a._bumps(a._unit(np.stack([1 + 0 * t, t, .75 + tilt * t], 1)))       # the study's frame, turned by _build
        made = a._build('blob', a._on_blob, [('FLOW', line, False, .3)], turn=True, radius_in_edges=edges, quads=quads)[0]
        nominal = math.sqrt(scenes().mesh('blob')[1] / quads)
        return [cs.from_asset(made, nominal), cs.from_asset(a.mirrored(made, 2), nominal)]

    def test_copy_is_followed_on_the_half(self):
        """The half that is solved holds a fifth of the stroke and four fifths of its copy (ARCHITECTURE 12.4:
        the copy is `followed` or `partly`)."""
        name = half_blob()
        for tilt, label in ((0.0, 'square to the plane'), (.5, 'at an angle to the plane')):
            for quads in (2000, 8000):          # of the whole blob: the half gets half of them
                for edges in RADII:
                    strokes = self.stroke(tilt, quads, edges)
                    negative = float((strokes[0].points[:, 0] < 0).mean())
                    self.assertGreater(negative, .7)
                    r = scenes().run(name, strokes, quads // 2, 'neutral', ('keep=0', 'cut=1,0,0,0'))
                    self.good([r])
                    plain = scenes().run(name, [], quads // 2, 'neutral', ('keep=0', 'cut=1,0,0,0'))
                    unguided = gm.flow_errors(plain.mesh, strokes, r.nominal_edge)[1]
                    figure('half blob at %d, stroke %s, %s' % (quads // 2, label, 'scene radius' if edges is None else '5 edges'),
                           'copy %.1f (%s), stroke %s; without strokes %.1f; cut of %d edges, %d non-manifold'
                           % (r.flow[1], gm.status('FLOW', r.flow[1]), 'no edges' if r.flow[0] is None else '%.1f' % r.flow[0],
                              unguided, r.mesh.boundary_edges, r.mesh.non_manifold_edges), 'copy followed or partly')
                    self.assertIn(gm.status('FLOW', r.flow[1]), ('followed', 'partly'))
                    self.assertGreater(r.mesh.boundary_edges, 0)
                    self.assertEqual(r.mesh.non_manifold_edges, 0)


@needs_driver
class Repeatable(Base):
    CASES = (('blob', 'LOOP'), ('capsule', 'FLOW'), ('sphere', 'DENSITY'), ('eye_in_head', 'LOOP'), ('cube', 'NONE'))

    def drive(self, tag, name, strokes_path, arguments):
        out = os.path.join(scenes().directory, tag)
        obj, _ = scenes().mesh(name)
        done = subprocess.run([cs.driver(), obj, strokes_path or '-', out] + list(arguments), capture_output=True, text=True, timeout=900)
        self.assertEqual(done.returncode, 0, done.stderr[-600:])
        return md5(out + '_quad.obj')

    def one(self, case):
        name, kind = case
        quads = 3000
        strokes_path = None
        if kind != 'NONE':
            strokes_path = os.path.join(scenes().directory, 'repeat_%s.strokes' % name)
            cs.write_strokes(strokes_path, scenes().asset_strokes(name, kind, quads))
        base = ['quads=%d' % quads, 'adapt=0.5', 'aniso=0', 'sharp=80']
        tag = 'repeat_%s_' % name
        fresh = {s: self.drive(tag + 'fresh' + s, name, strokes_path, base + ['scaling=' + s]) for s in ('0.8', '1.0', '1.3')}
        return {
            'solves 1.3, 0.8, 1.0 against a fresh 1.0': self.drive(tag + 'a', name, strokes_path, base + ['solves=1.3,0.8,1.0']) == fresh['1.0'],
            'solves 1.0, 1.3, 0.8 against a fresh 0.8': self.drive(tag + 'b', name, strokes_path, base + ['solves=1.0,1.3,0.8']) == fresh['0.8'],
            'working mesh built twice': self.drive(tag + 'c', name, strokes_path, base + ['rebuild=1']) == fresh['1.0'],
            'second run': self.drive(tag + 'd', name, strokes_path, base + ['scaling=1.0']) == fresh['1.0'],
            'one thread': self.drive(tag + 'e', name, strokes_path, base + ['threads=1']) == fresh['1.0'],
            'two threads': self.drive(tag + 'f', name, strokes_path, base + ['threads=2']) == fresh['1.0'],
            'five threads': self.drive(tag + 'g', name, strokes_path, base + ['threads=5']) == fresh['1.0'],
        }

    def test_repeated_solves_and_runs_give_identical_bytes(self):
        with ThreadPoolExecutor(max(1, int(os.environ.get('RETOPRO_TEST_JOBS', '4')))) as pool:
            results = list(pool.map(self.one, self.CASES))
        bad = ['%s %s: %s' % (case[0], case[1], what) for case, result in zip(self.CASES, results) for what, same in result.items() if not same]
        figure('repeated solves, rebuilt working mesh, second run, 1, 2 and 5 threads', '%d comparisons on %d scenes, %d differ'
               % (sum(len(r) for r in results), len(self.CASES), len(bad)), 'identical bytes')
        self.assertEqual(bad, [])


@needs_driver
class Sound(Base):
    def test_unguided_is_manifold_and_closed(self):
        specs = [Spec(name, 'NONE', quads) for name in CLOSED + ('bowl',) for quads in (1000, 2000, 4000, 8000)]
        specs += [Spec(name, 'NONE', quads, preset=preset) for name in ('cube', 'thin_plate', 'blob')
                  for preset in ('HARD_SURFACE', 'ORGANIC') for quads in (2000, 5000)]
        results = self.good(fetch(specs))
        total = sum(r.mesh.non_manifold_edges for r in results)
        open_edges = sum(r.mesh.boundary_edges for r, s in zip(results, specs) if s.name != 'bowl')
        ratios = [r.faces / s.quads for r, s in zip(results, specs)]
        quads = sum(r.quads for r in results) / sum(r.faces for r in results)
        figure('non-manifold edges, unguided', '%d in %d runs' % (total, len(specs)), '0')
        figure('boundary edges of closed inputs, unguided', '%d in %d runs' % (open_edges, sum(s.name != 'bowl' for s in specs)), '0')
        figure('faces over the count asked for, unguided', 'median %.2f, from %.2f to %.2f; %.2f%% of the faces are quads'
               % (statistics.median(ratios), min(ratios), max(ratios), 100 * quads))
        self.assertEqual(total, 0)
        self.assertEqual(open_edges, 0)

    def test_sharp_edges_of_a_cube_are_kept(self):
        """The edges and corners of a box are edges and vertices of the result."""
        for preset in ('HARD_SURFACE', 'neutral'):
            for quads in (2000, 5000):
                r = self.good(fetch([Spec('cube', 'NONE', quads, preset=preset)]))[0]
                median, share, corner = cs.box_sharpness(r.mesh, (1, 1, 1))
                figure('cube %s at %d, its 12 edges' % (preset, quads), 'median %.3f edges from an output edge, %.0f%% within 0.05, corners %.3f, %d non-quads'
                       % (median, 100 * share, corner, r.faces - r.quads), 'at least 95% within 0.05, corners within 0.05')
                self.assertGreaterEqual(share, .95)
                self.assertLessEqual(corner, .05)

    def test_guided_has_at_most_four_non_manifold_edges(self):
        specs = [s for name in ('capsule', 'sphere', 'blob') for s in matrix(name, 'FLOW')]
        specs += [s for name in ('capsule', 'blob') for s in matrix(name, 'LOOP')] + matrix('cube', 'LOOP', 'HARD_SURFACE')
        specs += [Spec(name, 'DENSITY', 8000, multiplier=m) for name in ('sphere', 'blob') for m in (.5, .35, 2.0)]
        worst = max(r.mesh.non_manifold_edges for r in self.good(fetch(specs)))
        figure('non-manifold edges, guided', 'most in one of %d runs: %d' % (len(specs), worst), 'at most 4')
        self.assertLessEqual(worst, 4)

    def test_capabilities(self):
        r = self.good(fetch([Spec('sphere', 'NONE', 2000)]))[0]
        self.assertIn('capabilities=31', r.stdout)     # flow, loop, density, keep openings, cut plane

    def test_quiet_without_engine_log(self):
        """Text for every vertex or hole comes only with RETOPRO_ENGINE_LOG=1 (ENGINE_CONTRACT section 12)."""
        r = self.good(fetch([Spec('blob', 'LOOP', 2000)]))[0]
        figure('stderr of a guided run without RETOPRO_ENGINE_LOG', '%d lines' % len(r.stderr.splitlines()), '0')
        self.assertEqual(r.stderr.strip(), '')

    @unittest.skipIf(os.environ.get('RETOPRO_TEST_FAST') == '1', 'RETOPRO_TEST_FAST=1')
    def test_large_sculpt_in_time(self):
        co, tris = cs.assets().sculpt(1300000)
        scenes().mesh('sculpt_large', co, tris)
        r = self.good([run(Spec('sculpt_large', 'NONE', 10000))])[0]
        core = r.build_seconds + r.solve_seconds
        figure('%d triangles to 10000 quads' % len(tris), 'core %.1f s (working mesh %.1f, solve %.1f), driver with files %.1f s, %d faces'
               % (core, r.build_seconds, r.solve_seconds, r.seconds, r.faces), 'under 15 s')
        self.assertLess(core, 15.0)


@needs_driver
class IslandFaults(Base):
    """One island that fails does not take the others with it, and says what happened (round three). No input is
    known that makes the resampler or the extraction fail by itself, so the core has a switch for tests:
    RETOPRO_CORE_FAULT=<step>:<island> (engine/hard/src/AutoRemesher/autoremesher.cpp, injectedFault). Before, the
    answer of IsotropicRemesher::remesh() was dropped, and an exception in the resampling or the extraction of one
    island ended the whole run."""

    def faulty(self, fault):
        r = scenes().run('two_spheres', [], 2000, 'neutral', (), env={'RETOPRO_CORE_FAULT': fault})
        self.assertEqual(r.returncode, 0, 'exit %s: %s' % (r.returncode, r.stderr[-400:]))
        lines = [line for line in r.stdout.splitlines() if line.startswith('island ')]
        self.assertEqual(len(lines), 2, r.stdout)
        self.assertEqual(len(r.islands), 2, r.stdout)
        return r, lines

    def test_a_failed_resampling_is_said(self):
        plain, lines = self.faulty('none:0')
        self.assertTrue(all('resampled' not in line for line in lines), lines)
        for fault, text in (('resample:1', 'could not be resampled: solved on the input triangles'),
                            ('resample-throw:1', 'could not be resampled (injected fault): solved on the input triangles'),
                            ('resample:0', 'could not be resampled: solved on the input triangles')):
            with self.subTest(fault):
                r, lines = self.faulty(fault)
                index = int(fault[-1])
                self.assertIn(text, lines[index])
                self.assertNotIn('resampled', lines[1 - index])
                # The other island is the one of the run without a fault, and this one still has a mesh.
                self.assertEqual(r.islands[1 - index]['output_faces'], plain.islands[1 - index]['output_faces'])
                self.assertEqual(r.islands[index]['failed'], 0, lines[index])
                self.assertGreater(r.islands[index]['output_faces'], 0)
                self.assertEqual(r.mesh.non_manifold_edges, 0)

    def test_an_exception_in_the_extraction_ends_one_island(self):
        plain, _ = self.faulty('none:0')
        for index in (0, 1):
            with self.subTest(island=index):
                r, lines = self.faulty('extract-throw:%d' % index)
                self.assertEqual(r.islands[index]['failed'], 1, lines[index])
                self.assertEqual(r.islands[index]['output_faces'], 0)
                self.assertIn('quad extraction failed: injected fault', lines[index])
                self.assertEqual(r.islands[1 - index]['failed'], 0)
                self.assertEqual(r.islands[1 - index]['output_faces'], plain.islands[1 - index]['output_faces'])
                self.assertEqual(len(r.mesh.faces), plain.islands[1 - index]['output_faces'])


class Guarded(Base):
    """Driver runs on input that a driver older than the test dies of. On macOS a crash signal writes a crash report
    into the user's Library, so there the driver runs under the crash guard of tests/stress/run_corpus.py (a library
    that turns the signal into exit code 128 + signal), and the tests are skipped when the guard cannot be built or
    does not answer."""

    LIMIT = 40.0

    @classmethod
    def setUpClass(cls):
        cls.env = {}
        if sys.platform != 'darwin':
            return
        import shutil
        import signal
        import tempfile
        cls.folder = tempfile.mkdtemp(prefix='retopro-guard-')
        cls.addClassCleanup(shutil.rmtree, cls.folder, True)
        stress = os.path.join(os.path.dirname(os.path.dirname(HERE)), 'stress', 'run_corpus.py')
        with open(stress, encoding='utf-8') as handle:
            text = handle.read()
        begin = text.index("GUARD_SOURCE = r'''") + len("GUARD_SOURCE = r'''")
        source, library = os.path.join(cls.folder, 'guard.c'), os.path.join(cls.folder, 'guard.dylib')
        with open(source, 'w') as handle:
            handle.write(text[begin:text.index("'''", begin)])
        # Both architectures: a guard for arm64 alone makes dyld end an x86_64 driver, which writes a crash report.
        built = subprocess.run(['/usr/bin/clang', '-arch', 'arm64', '-arch', 'x86_64', '-O1', '-dynamiclib', '-o', library,
                                source], capture_output=True)
        if built.returncode:
            raise unittest.SkipTest('the crash guard cannot be built, and without it these runs are not started')
        cls.env = {'DYLD_INSERT_LIBRARIES': library}
        # The guard answers SIGUSR1 like a crash signal: proof that it is loaded into this driver.
        obj, _ = scenes().mesh('guard_proof', *cs.assets().sphere(7))
        child = subprocess.Popen([cs.driver(), obj, '-', os.path.join(cls.folder, 'proof'), 'quads=20000'],
                                 env={**os.environ, **cls.env}, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            child.wait(1.0)
        except subprocess.TimeoutExpired:
            child.send_signal(signal.SIGUSR1)
        try:
            child.wait(30)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()
        if child.returncode != 128 + signal.SIGUSR1:
            raise unittest.SkipTest('the crash guard does not answer in the driver (exit %s)' % child.returncode)

    def driver(self, tag: str, strokes, arguments=(), mesh='sphere5'):
        obj, _ = scenes().mesh('sphere5', *cs.assets().sphere(5)) if mesh == 'sphere5' else scenes().mesh(mesh)
        out = os.path.join(scenes().directory, 'extreme_' + tag)
        path = None
        if strokes:
            path = out + '.strokes'
            cs.write_strokes(path, strokes)
        try:
            return cs.run_driver(obj, path, out, ['quads=1000', *arguments], env=self.env, timeout=self.LIMIT)
        except subprocess.TimeoutExpired:
            self.fail('%s: the driver did not end within %g s' % (tag, self.LIMIT))


@needs_driver
class ExtremeStrokes(Guarded):
    """Stroke data that no drawing gives is refused where strokes enter the core (CoreSession): the driver with a Loop
    or Flow stroke from x = 3e38 to -3e38 and a radius of 3e38 died of SIGSEGV, and with points at 1e6 it did not end
    within 40 s (sphere of level 5, 1000 quads). The wrapper cuts the radius, but the core has to be safe alone."""

    def test_strokes_from_the_end_of_the_world(self):
        """Refused strokes do nothing: the result is byte for byte the one without strokes."""
        with open(self.good([self.driver('none', [])])[0].out + '_quad.obj', 'rb') as handle:
            plain = handle.read()
        far = [(3e38, 0, 0), (-3e38, 0, 0)]
        away = [(1e6, 0, 0), (-1e6, 0, 0)]
        ring = [(math.cos(a), math.sin(a), 0.0) for a in np.linspace(0, 2 * math.pi, 80, endpoint=False)]
        # The driver's stroke file holds no infinity; its `radius=` argument does (atof), for Loop and Flow strokes.
        cases = [('loop_3e38', cs.Stroke('LOOP', far, radius=3e38), ()), ('flow_3e38', cs.Stroke('FLOW', far, radius=3e38), ()),
                 ('loop_1e6', cs.Stroke('LOOP', away, radius=3e38), ()), ('flow_1e6', cs.Stroke('FLOW', away, radius=3e38), ()),
                 ('density_3e38', cs.Stroke('DENSITY', far, radius=3e38, size_multiplier=.5), ()),
                 ('loop_radius_inf', cs.Stroke('LOOP', ring, ring, True, radius=1.0), ('radius=inf',)),
                 ('flow_radius_inf', cs.Stroke('FLOW', ring[:30], ring[:30], False, radius=1.0), ('radius=inf',))]
        for tag, stroke, arguments in cases:
            with self.subTest(tag):
                r = self.driver(tag, [stroke], arguments)
                self.assertEqual(r.returncode, 0, 'exit %s: %s' % (r.returncode, r.stderr[-400:]))
                with open(r.out + '_quad.obj', 'rb') as handle:
                    self.assertEqual(handle.read(), plain, 'a refused stroke changed the result')

    def test_an_absurd_radius_is_cut(self):
        """A ring on the surface with a radius of 3e38 is followed like the same ring with a radius of 1000 (the size
        that the wrapper cuts at: 500 times the longest side of the mesh)."""
        ring = [(math.cos(a), math.sin(a), 0.0) for a in np.linspace(0, 2 * math.pi, 80, endpoint=False)]
        results = [self.good([self.driver(tag, [cs.Stroke('LOOP', ring, ring, True, radius=radius)])])[0]
                   for tag, radius in (('ring_1000', 1000.0), ('ring_3e38', 3e38))]
        with open(results[0].out + '_quad.obj', 'rb') as first, open(results[1].out + '_quad.obj', 'rb') as second:
            self.assertEqual(first.read(), second.read())


@needs_driver
class DamagedInput(Guarded):
    def test_a_triangle_twice_is_quiet(self):
        """A mesh that holds one triangle twice: the resampler wrote "Found repeated halfedge" on stderr for each of
        its edges, with or without RETOPRO_ENGINE_LOG=1 (ENGINE_CONTRACT section 12: text only with the variable)."""
        co, tris = cs.assets().sphere(4)
        tris = np.asarray(tris)
        scenes().mesh('sphere_twice', co, np.vstack([tris, tris[:1]]))
        r = self.driver('twice', [], mesh='sphere_twice')
        self.assertIn(r.returncode, (0, 1), 'exit %s: %s' % (r.returncode, r.stderr[-400:]))
        self.assertNotIn('Found repeated halfedge', r.stderr)


if __name__ == '__main__':
    unittest.main()
