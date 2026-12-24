# SPDX-License-Identifier: GPL-3.0-or-later
"""tests/fake_engine.py against ENGINE_CONTRACT.md. Also runs in plain Python with numpy."""
import json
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

exchange = assets.core_module('exchange')
ENGINE = os.path.join(assets.TESTS, 'fake_engine.py')
CAPABILITIES = ['flow', 'loop', 'density', 'keep_openings', 'symmetry', 'fit']
# Contract section 7: field -> keys that must be there, no more and no fewer.
FIELDS = {
    'input': 'vertices triangles used_triangles welded_vertices removed_degenerate removed_duplicate reoriented '
             'nonmanifold_edges islands islands_skipped boundary_loops area diagonal',
    'output': 'vertices faces quads tris quad_ratio irregular_vertices boundary_edges boundary_loops '
              'new_boundary_loops nonmanifold_edges islands area median_edge split_ngons',
    'fit': 'target achieved error within_tolerance solves', 'coverage': 'ratio threshold lost_islands lost_patches',
    'symmetry': 'requested applied asymmetry'}
STROKE = ('index id type mirrored status reason length length_in_edges flow_error_deg loop_coverage size_requested '
          'size_achieved')
REASONS = {'too_few_quads', 'conflict', 'off_surface', 'unsupported', 'disabled', 'other_side', 'unknown'}


def python() -> str:
    try:
        from harness import python_executable
    except ImportError:                        # plain Python
        return sys.executable
    return python_executable()


class FakeEngine(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix='rptest \u00e9 ')
        self.addCleanup(folder.cleanup)
        self.folder = folder.name

    def path(self, name):
        return os.path.join(self.folder, name)

    def put(self, name, data: bytes) -> str:
        with open(self.path(name), 'wb') as fh:
            fh.write(data)
        return self.path(name)

    def launch(self, argv, mode='ok', **env):
        env = {**os.environ, 'RETOPRO_FAKE_MODE': mode, **env}
        return subprocess.run([python(), ENGINE, *argv], capture_output=True, env=env, timeout=60)

    def run_engine(self, mode='ok', mesh=None, strokes=None, options=(), mesh_file=None, guides_file=None, **env):
        """(exit code, events, report or None); checks the protocol of section 6.2 on the way."""
        if mesh_file is None:
            co, tris = mesh or assets.sphere(3)
            mesh_file = self.path('in.rpmesh')
            exchange.write_mesh(mesh_file, co, tris, np.arange(0, tris.size + 1, 3))
        argv = ['--input', mesh_file, '--output', self.path('out.rpmesh'), '--report', self.path('report.json')]
        if strokes is not None:
            guides_file = self.path('guides.rpguides')
            exchange.write_guides(guides_file, strokes)
        if guides_file:
            argv += ['--guides', guides_file]
        for name in ('out.rpmesh', 'report.json'):
            if os.path.exists(self.path(name)):
                os.remove(self.path(name))
        done = self.launch(argv + [str(o) for o in options], mode, **env)
        self.assertNotIn(b'Traceback', done.stderr)
        events = [json.loads(line) for line in done.stdout.decode('utf-8').splitlines() if line.startswith('{')]
        if mode != 'no_start':
            self.assertEqual(events[0]['event'], 'start')
            self.assertEqual(set(events[0]), {'event', 'protocol', 'tool', 'version', 'pid', 'capabilities'})
        values = [e['progress'] for e in events if e['event'] == 'progress']
        self.assertEqual(values, sorted(values))
        for e in events:
            self.assertLessEqual(len(e.get('message', '')), 60)
        written = done.returncode in (0, 5)
        self.assertEqual(os.path.exists(self.path('out.rpmesh')), written)
        self.assertEqual(os.path.exists(self.path('report.json')), written)
        self.assertEqual([n for n in os.listdir(self.folder) if n.endswith('.part')], [])
        report = None
        if written:
            with open(self.path('report.json'), encoding='utf-8') as fh:
                report = json.load(fh, parse_constant=lambda name: self.fail(f'{name} in the report'))
        return done.returncode, events, report

    def check_report(self, report, events, measured=False):
        self.assertEqual(set(report), {'schema', 'tool', 'version', 'status', 'warnings', 'seconds', 'input', 'output',
                                       'fit', 'coverage', 'symmetry', 'strokes'})
        self.assertEqual((report['schema'], report['tool']), (1, 'retopro-engine'))
        self.assertEqual(report['warnings'], [{'code': e['code'], 'message': e['message']} for e in events
                                              if e['event'] == 'warning'])
        for name, keys in FIELDS.items():
            if measured and name in ('fit', 'symmetry'):
                self.assertIsNone(report[name])
            else:
                self.assertEqual(set(report[name]), set(keys.split()), name)
        for s in report['strokes']:
            self.assertEqual(set(s), set(STROKE.split()))
            self.assert_status(s)

    def assert_status(self, s):
        """The table at the end of contract section 7.3."""
        self.assertIn(s['status'], ('followed', 'partly', 'not_followed', 'ignored'))
        self.assertTrue(s['reason'] == '' if s['status'] == 'followed' else s['reason'] in REASONS)
        if s['status'] == 'ignored':
            return
        if s['type'] == 'density':
            asked, got = s['size_requested'], s['size_achieved']
            good = got is not None and (got <= 1.35 * asked if asked < 1 else got >= .75 * asked)
            half = got is not None and (got <= 1.7 * asked if asked < 1 else got >= .6 * asked)
        elif s['type'] == 'loop':
            good, half = s['loop_coverage'] >= .85, s['loop_coverage'] >= .6
        else:
            good, half = s['flow_error_deg'] <= 15, s['flow_error_deg'] <= 20
        self.assertEqual(s['status'], 'followed' if good else 'partly' if half else 'not_followed')

    def check_mesh(self, report, target=None):
        co, corners, offsets = exchange.read_mesh(self.path('out.rpmesh'))
        sizes, out = np.diff(offsets), report['output']
        self.assertEqual((len(co), len(sizes)), (out['vertices'], out['faces']))
        self.assertEqual((int((sizes == 4).sum()), int((sizes == 3).sum())), (out['quads'], out['tris']))
        self.assertTrue(np.isin(sizes, (3, 4)).all() and np.isfinite(co).all())
        np.testing.assert_array_equal(np.unique(corners), np.arange(len(co)))
        following = np.arange(len(corners)) + 1
        following[offsets[1:] - 1] = offsets[:-1]
        a, b = corners.astype(np.int64), corners[following].astype(np.int64)
        directed = np.unique(a * len(co) + b, return_counts=True)[1]
        undirected = np.unique(np.minimum(a, b) * len(co) + np.maximum(a, b), return_counts=True)[1]
        self.assertEqual((directed.max(), set(undirected.tolist())), (1, {2}), 'closed, manifold, one winding')
        first = np.repeat(corners[offsets[:-1]], sizes)
        p = co.astype(np.float64)
        self.assertGreater(np.einsum('ij,ij->', p[first] - p.mean(0), np.cross(p[a] - p.mean(0), p[b] - p.mean(0))), 0)
        if target:
            self.assertLess(abs(len(sizes) / target - 1), .15)
        return co, corners, offsets

    def codes(self, report):
        return [w['code'] for w in report['warnings']]

    # -- command line --

    def test_version(self):
        for mode, protocol in (('ok', 1), ('partial', 1), ('error', 1), ('crash', 1), ('old_protocol', 0)):
            done = self.launch(['--version'], mode)
            self.assertEqual(done.returncode, 0)
            self.assertEqual(done.stdout.count(b'\n'), 1)
            self.assertEqual(json.loads(done.stdout), {'tool': 'retopro-engine', 'version': '0.1.0',
                                                       'protocol': protocol, 'capabilities': CAPABILITIES})
        done = self.launch(['--version'], 'no_start')
        self.assertNotEqual(done.returncode, 0)
        self.assertEqual(done.stdout, b'')

    def test_fake_core(self):
        """There are two real engines, and each names its guides core in --version, in the start event and in the
        report (contract 6.1, 6.2, 7.1). `--fake-core NAME` makes this one say NAME in the same three places, so that
        two of them can stand in for the pair. Without it no core is named, as with an engine from before."""
        co, tris = assets.sphere(2)
        mesh = self.path('in.rpmesh')
        exchange.write_mesh(mesh, co, tris, np.arange(0, tris.size + 1, 3))
        job = ['--input', mesh, '--output', self.path('out.rpmesh'), '--report', self.path('report.json'),
               '--target-quads', '200']
        for name in ('organic', 'hard', 'custom'):
            with self.subTest(name):
                done = self.launch(['--fake-core', name, '--version'])
                self.assertEqual(done.returncode, 0)
                self.assertEqual(json.loads(done.stdout), {'tool': 'retopro-engine', 'version': '0.1.0', 'protocol': 1,
                                                           'capabilities': CAPABILITIES, 'core': name})
                done = self.launch(['--fake-core', name, *job])
                self.assertEqual(done.returncode, 0, done.stderr)
                events = [json.loads(line) for line in done.stdout.decode('utf-8').splitlines() if line.startswith('{')]
                self.assertEqual((events[0]['event'], events[0]['core']), ('start', name))
                with open(self.path('report.json'), encoding='utf-8') as fh:
                    self.assertEqual(json.load(fh)['core'], name)
        # Only as the first argument: anywhere else it is an option that no engine has.
        done = self.launch([*job, '--fake-core', 'hard'])
        self.assertEqual(done.returncode, 2)
        # A failing mode fails as before, whatever core is named.
        self.assertNotEqual(self.launch(['--fake-core', 'hard', '--version'], 'no_start').returncode, 0)
        self.assertEqual(json.loads(self.launch(['--fake-core', 'hard', '--version'], 'old_protocol').stdout)['protocol'], 0)

    def test_usage_errors(self):
        for options in (['--nonsense', 1], ['--target-quads'], ['--target-quads', 49], ['--target-quads', 1000001],
                        ['--target-quads', '5e3'], ['--adaptivity', 1.1], ['--adaptivity', 'nan'],
                        ['--anisotropy', -.1], ['--sharp-angle', 181], ['--guide-strength', 'x'],
                        ['--keep-openings', 2], ['--symmetry-plane', '1,0,0'], ['--symmetry-plane', '2,0,0,0'],
                        ['--fit-tolerance', .6], ['--fit-iterations', 0], ['--min-coverage', 2], ['--threads', 257],
                        ['--dump-dir', self.path('nothing')], ['stray']):
            with self.subTest(options):
                code, events, _ = self.run_engine(options=options)
                self.assertEqual(code, 2)
                self.assertEqual([e['event'] for e in events], ['start', 'error'])
                self.assertEqual((events[1]['code'], events[1]['exit']), ('usage', 2))
        done = self.launch([])
        self.assertEqual(done.returncode, 2)

    def test_a_result_file_is_never_an_input_file(self):
        """TS2-6, contract 6.1: a file that is written, or its .part name, must not be a file that is read."""
        co, tris = assets.sphere(2)
        mesh = self.path('a.rpmesh')
        exchange.write_mesh(mesh, co, tris, np.arange(0, tris.size + 1, 3))
        exchange.write_mesh(mesh + '.part', co, tris, np.arange(0, tris.size + 1, 3))
        before = open(mesh, 'rb').read()
        other, report = self.path('out.rpmesh'), self.path('report.json')
        os.mkdir(self.path('sub'))
        spelled = os.path.join(self.folder, 'sub', '..', 'a.rpmesh')
        for argv in (['--input', mesh, '--output', mesh, '--report', report],
                     ['--input', mesh, '--output', spelled, '--report', report],
                     ['--input', mesh, '--output', other, '--report', mesh],
                     ['--input', mesh + '.part', '--output', mesh, '--report', report],
                     ['--input', mesh, '--output', other, '--report', report, '--measure-only', other],
                     ['--input', mesh, '--output', other, '--report', other]):
            with self.subTest(argv[1:]):
                done = self.launch(argv)
                events = [json.loads(line) for line in done.stdout.decode('utf-8').splitlines() if line[:1] == '{']
                self.assertEqual((done.returncode, events[-1]['event'], events[-1]['code']), (2, 'error', 'usage'))
                self.assertIn('names the same file as', events[-1]['message'])
                self.assertEqual(open(mesh, 'rb').read(), before, 'no file is touched')
                self.assertFalse(os.path.exists(other) or os.path.exists(report))

    def test_all_options_are_accepted(self):
        code, _, _ = self.run_engine(options=[
            '--target-quads', 700, '--adaptivity', 0, '--anisotropy', 1, '--sharp-angle', 180, '--guide-strength', 1,
            '--keep-openings', 0, '--symmetry-plane', '-1,0,0,0.0', '--fit-tolerance', .5, '--fit-iterations', 8,
            '--min-coverage', 0, '--threads', 256, '--dump-dir', self.folder])
        self.assertEqual(code, 0)

    # -- modes --

    def test_ok_with_every_stroke_type(self):
        strokes = assets.sculpt_strokes(radius_in_edges=5)
        strokes.append(assets.mirrored(strokes[3]))
        code, events, report = self.run_engine(mesh=assets.blob(4), strokes=strokes, options=['--target-quads', 3000])
        self.assertEqual(code, 0)
        self.assertEqual(events[-1], {'event': 'done', 'progress': 1.0, 'message': 'Done', 'status': 'ok'})
        self.check_report(report, events)
        self.check_mesh(report, 3000)
        written = [s for s in strokes if s.kind != 'SEAM']
        self.assertEqual([(s['index'], s['id'], s['type'], s['mirrored'], s['status']) for s in report['strokes']],
                         [(i, s.id, s.kind.lower(), s.mirrored, 'followed') for i, s in enumerate(written)])
        self.assertEqual((report['status'], report['warnings']), ('ok', []))

    def test_result_fits_the_bounding_box(self):
        co, tris = assets.capsule()
        for target in (50, 400, 5000, 30000):
            code, _, report = self.run_engine(mesh=(co + (3, -7, 11), tris), options=['--target-quads', target])
            self.assertEqual(code, 0)
            out = self.check_mesh(report, target)[0]
            np.testing.assert_allclose(out.min(0), co.min(0) + (3, -7, 11), atol=.05 if target < 1000 else .01)
            np.testing.assert_allclose(out.max(0), co.max(0) + (3, -7, 11), atol=.05 if target < 1000 else .01)

    def test_symmetry(self):
        code, _, report = self.run_engine(mesh=assets.blob(4), options=['--symmetry-plane', '1,0,0,0'])
        self.assertEqual((code, report['symmetry']), (0, {'requested': True, 'applied': True, 'asymmetry': 0.0}))
        co = self.check_mesh(report, 5000)[0]
        a, b = (np.unique(x + 0.0, axis=0) for x in (co, co * np.float32((-1, 1, 1))))
        np.testing.assert_array_equal(a, b)
        # any other plane
        n, d = np.array([.6, 0, .8]), .3
        _, _, report = self.run_engine(options=['--symmetry-plane', '0.6,0,0.8,0.3'])
        co = self.check_mesh(report)[0].astype(np.float64)
        other = co - 2 * (co @ n - d)[:, None] * n
        self.assertLess(np.sqrt(((co[::7, None] - other[None]) ** 2).sum(2)).min(1).max(), 1e-5)

    def test_symmetry_that_is_not_applied(self):
        """TS2-5: the real engines often answer a symmetric job with a result that is not mirrored."""
        code, events, report = self.run_engine('symmetry_failed', mesh=assets.blob(4),
                                               options=['--symmetry-plane', '1,0,0,0'])
        self.check_report(report, events)
        self.assertEqual((code, report['symmetry']['requested'], report['symmetry']['applied']), (0, True, False))
        self.assertEqual(self.codes(report), ['symmetry_failed'])
        # Contract section 11, step 6: a mesh that the plane does not cut is not mirrored into a second copy.
        co, tris = assets.sphere(3)
        code, events, report = self.run_engine(mesh=(co + np.float32((3, 0, 0)), tris),
                                               options=['--symmetry-plane', '1,0,0,0'])
        self.check_report(report, events)
        self.assertEqual((code, report['symmetry']['applied']), (0, False))
        self.assertEqual(self.codes(report), ['symmetry_failed', 'asymmetric_source'])
        out = self.check_mesh(report)[0]
        self.assertGreater(out[:, 0].min(), 1.9, 'one sphere where the source is, and nothing on the other side')
        self.assertEqual(report['output']['islands'], 1)

    def test_partly(self):
        """TS2-5: strokes that are followed half way, with numbers that agree with the status (contract 7.3)."""
        strokes = assets.sculpt_strokes() + assets.sphere_strokes('DENSITY', size_multiplier=1.5)
        code, events, report = self.run_engine('partly', strokes=strokes)
        self.assertEqual((code, self.codes(report)), (0, []))
        self.check_report(report, events)
        self.assertEqual({s['status'] for s in report['strokes']}, {'partly'})

    def test_extra_warnings(self):
        extra = [['sharp_edges_dropped', 'Sharp edges were not kept on 2 parts of the model']]
        code, events, report = self.run_engine(RETOPRO_FAKE_WARNINGS=json.dumps(extra))
        self.check_report(report, events)
        self.assertEqual((code, report['warnings']), (0, [{'code': extra[0][0], 'message': extra[0][1]}]))

    def test_symmetry_drops_strokes_of_the_other_side(self):
        strokes = assets.sculpt_strokes()
        strokes.append(assets.mirrored(strokes[3]))
        _, events, report = self.run_engine(mesh=assets.blob(4), strokes=strokes,
                                            options=['--symmetry-plane', '1,0,0,0'])
        self.check_report(report, events)
        self.assertEqual([s['reason'] for s in report['strokes']],
                         ['', 'other_side', '', '', '', 'other_side'])

    def test_partial(self):
        code, events, report = self.run_engine('partial', strokes=assets.sphere_strokes())
        self.assertEqual((code, events[-1]['event'], events[-1]['status']), (5, 'done', 'incomplete'))
        self.check_report(report, events)
        self.check_mesh(report)
        self.assertEqual(report['status'], 'incomplete')
        self.assertLess(report['coverage']['ratio'], report['coverage']['threshold'])
        self.assertTrue(report['coverage']['lost_islands'] and report['coverage']['lost_patches'])
        self.assertIn('low_coverage', self.codes(report))

    def test_gaps(self):
        code, events, report = self.run_engine('gaps')
        self.assertEqual((code, events[-1]['status'], self.codes(report)), (0, 'ok', ['low_coverage']))
        self.check_report(report, events)
        patch, = report['coverage']['lost_patches']
        self.assertGreater(patch['area_ratio'], .01)
        self.assertEqual(len(patch['center']), 3)

    def test_unfollowed(self):
        strokes = assets.sculpt_strokes() + assets.sphere_strokes('DENSITY', size_multiplier=1.5)
        code, events, report = self.run_engine('unfollowed', strokes=strokes)
        self.assertEqual((code, self.codes(report)), (0, ['strokes_not_followed']))
        self.check_report(report, events)
        self.assertEqual({s['status'] for s in report['strokes']}, {'not_followed'})
        self.assertEqual(len(report['strokes']), 6)

    def test_error(self):
        code, events, _ = self.run_engine('error')
        self.assertEqual((code, events[-1]['event'], events[-1]['code'], events[-1]['exit']),
                         (1, 'error', 'empty_result', 1))
        self.assertTrue(events[-1]['message'])

    @unittest.skipIf(os.name == 'nt', 'no signals')
    def test_crash_and_no_start(self):
        code, events, _ = self.run_engine('crash')
        self.assertEqual((code, events[-1]['event']), (-signal.SIGUSR1, 'progress'))
        code, events, _ = self.run_engine('no_start')
        self.assertEqual((code, events), (-9, []))

    def test_no_done(self):
        code, events, report = self.run_engine('no_done')
        self.assertEqual(code, 0)
        self.assertNotIn('done', [e['event'] for e in events])
        self.check_report(report, events)

    def test_old_protocol(self):
        self.assertNotEqual(self.run_engine('old_protocol')[1][0]['protocol'], 1)

    def test_slow(self):
        code, events, report = self.run_engine('slow', RETOPRO_FAKE_SECONDS='0.8')
        self.assertEqual(code, 0)
        self.assertGreater(report['seconds'], .7)
        self.assertGreater(len(events), 50)

    def test_unknown_mode(self):
        self.assertEqual(self.run_engine('nonsense')[0], 2)

    def test_stderr_lines(self):
        done = self.launch(['--input', 'x', '--output', 'y', '--report', 'z'], RETOPRO_FAKE_STDERR='3000')
        self.assertEqual(done.stderr.count(b'\n'), 3000)
        self.assertEqual(done.returncode, 4)

    # -- input --

    def mesh_error(self, data: bytes):
        code, events, _ = self.run_engine(mesh_file=self.put('bad.rpmesh', data))
        self.assertEqual((events[-1]['event'], events[-1]['exit']), ('error', code))
        return code, events[-1]['code']

    def test_bad_meshes(self):
        good = self.path('good')
        exchange.write_mesh(good, [(0, 0, 0), (1, 0, 0), (0, 1, 0), (1, 1, 0)], [0, 1, 2, 1, 3, 2], [0, 3, 6])
        with open(good, 'rb') as fh:
            data = fh.read()

        def patched(offset, form, *values):
            out = bytearray(data)
            struct.pack_into(form, out, offset, *values)
            return bytes(out)
        self.assertEqual(self.mesh_error(b''), (3, 'bad_mesh'))
        self.assertEqual(self.mesh_error(b'XXXX' + data[4:]), (3, 'bad_mesh'))
        self.assertEqual(self.mesh_error(data[:-1]), (3, 'bad_mesh'))
        self.assertEqual(self.mesh_error(patched(4, '<I', 2)), (3, 'bad_mesh'))
        self.assertEqual(self.mesh_error(patched(16, '<Q', 2 ** 31)), (3, 'bad_mesh'))
        self.assertEqual(self.mesh_error(patched(112, '<I', 7)), (3, 'bad_mesh'))
        self.assertEqual(self.mesh_error(patched(116, '<I', 4)), (3, 'not_triangles'))
        self.assertEqual(self.mesh_error(patched(len(data) - 4, '<I', 4)), (3, 'bad_index'))
        self.assertEqual(self.mesh_error(patched(64, '<f', float('nan'))), (3, 'non_finite'))
        exchange.write_mesh(good, np.zeros((3, 3)), [0, 1, 2], [0, 3])
        with open(good, 'rb') as fh:
            self.assertEqual(self.mesh_error(fh.read()), (3, 'zero_area'))
        exchange.write_mesh(good, np.zeros((3, 3)), [], [0])
        with open(good, 'rb') as fh:
            self.assertEqual(self.mesh_error(fh.read()), (3, 'no_faces'))

    def test_files_that_cannot_be_used(self):
        code, events, _ = self.run_engine(mesh_file=self.path('missing.rpmesh'))
        self.assertEqual((code, events[-1]['code']), (4, 'read_failed'))
        code, events, _ = self.run_engine(options=['--output', os.path.join(self.folder, 'no', 'folder')])
        self.assertEqual((code, events[-1]['code']), (4, 'write_failed'))

    def test_guides_file(self):
        code, events, _ = self.run_engine(guides_file=self.put('bad.rpguides', b'RPGF'))
        self.assertEqual((code, events[-1]['code']), (3, 'bad_guides'))
        # A SEAM record is skipped with a warning; strength 0 and an unused radius are fine.
        record = struct.pack('<3I3f2I16x', 9, 3, 0, 1, 0, 1, 0, 2) + struct.pack('<3I3f2I16x', 10, 0, 4, 0, 0, 1, 0, 2)
        data = struct.pack('<4s7I', b'RPGF', 1, 0, 32, 2, 2, 48, 0) + record + struct.pack('<12f', *range(12))
        code, events, report = self.run_engine(guides_file=self.put('seam.rpguides', data))
        self.assertEqual((code, self.codes(report)), (0, ['seam_ignored']))
        self.check_report(report, events)
        self.assertEqual([(s['id'], s['type'], s['mirrored'], s['status'], s['reason']) for s in report['strokes']],
                         [(9, 'seam', False, 'ignored', 'unsupported'), (10, 'flow', True, 'ignored', 'disabled')])

    def test_global_strength_zero(self):
        _, _, report = self.run_engine(strokes=assets.sphere_strokes() + assets.sphere_strokes('DENSITY'),
                                       options=['--guide-strength', 0])
        self.assertEqual([s['status'] for s in report['strokes']], ['ignored', 'followed'])

    def test_input_statistics(self):
        co, tris = assets.dirty()
        _, events, report = self.run_engine(mesh=(co, tris))
        self.check_report(report, events)
        self.assertEqual((report['input']['vertices'], report['input']['triangles']), (len(co), len(tris)))
        self.assertGreater(report['input']['nonmanifold_edges'], 0)
        self.assertIn('nonmanifold_input', self.codes(report))
        _, _, report = self.run_engine(mesh=assets.bowl())
        self.assertEqual((report['input']['boundary_loops'], report['input']['islands']), (1, 1))
        self.assertAlmostEqual(report['input']['area'], 2 * np.pi * 1.6, delta=.02)
        _, _, report = self.run_engine(mesh=assets.two_spheres())
        self.assertEqual((report['input']['boundary_loops'], report['input']['islands']), (0, 2))

    def test_measure_only(self):
        co, tris = assets.bowl()
        exchange.write_mesh(self.path('result'), co, tris, np.arange(0, tris.size + 1, 3))
        code, events, report = self.run_engine(options=['--measure-only', self.path('result')])
        self.assertEqual(code, 0)
        self.check_report(report, events, measured=True)
        self.assertEqual((report['output']['faces'], report['output']['boundary_loops']), (len(tris), 1))
        self.assertEqual(report['output']['new_boundary_loops'], 1)
        self.assertIn('new_openings', self.codes(report))

    def test_new_openings_of_a_source_with_openings(self):
        """TS2-5, contract 7.4: an input with openings of its own gets the warning for holes elsewhere, and only then."""
        co, tris = assets.bowl()
        offsets = np.arange(0, tris.size + 1, 3)
        exchange.write_mesh(self.path('in.rpmesh'), co, tris, offsets)
        exchange.write_mesh(self.path('same'), co, tris, offsets)
        lowest = co[tris].mean(1)[:, 2].argmin()                # a face at the bottom, far from the rim
        torn = np.delete(tris, lowest, 0)
        exchange.write_mesh(self.path('torn'), co, torn, np.arange(0, torn.size + 1, 3))
        _, _, report = self.run_engine(mesh_file=self.path('in.rpmesh'), options=['--measure-only', self.path('same')])
        self.assertEqual((report['input']['boundary_loops'], report['output']['boundary_loops']), (1, 1))
        self.assertEqual(report['output']['new_boundary_loops'], 0)
        self.assertNotIn('new_openings', self.codes(report))
        _, _, report = self.run_engine(mesh_file=self.path('in.rpmesh'), options=['--measure-only', self.path('torn')])
        self.assertEqual((report['input']['boundary_loops'], report['output']['boundary_loops']), (1, 2))
        self.assertEqual(report['output']['new_boundary_loops'], 1)
        self.assertIn('new_openings', self.codes(report))

    @unittest.skipIf(os.name == 'nt', 'POSIX pipes')
    def test_ends_when_nobody_reads(self):
        exchange.write_mesh(self.path('in'), *[(a := assets.sphere(2))[0], a[1], np.arange(0, a[1].size + 1, 3)])
        process = subprocess.Popen(
            [python(), ENGINE, '--input', self.path('in'), '--output', self.path('out'), '--report', self.path('r')],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            env={**os.environ, 'RETOPRO_FAKE_MODE': 'slow', 'RETOPRO_FAKE_SECONDS': '30'})
        process.stdout.readline()
        process.stdout.close()
        self.assertEqual(process.wait(10), 4)
        self.assertFalse(os.path.exists(self.path('out')))


if __name__ == '__main__':
    unittest.main()
