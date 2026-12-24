# SPDX-License-Identifier: GPL-3.0-or-later
"""The package as a user gets it (ARCHITECTURE section 12.5, "the installed zip running step 4").

tools/build_extension.py builds the zip from the addon and the two engines under test. Blender installs it into an
empty profile of its own, and a second Blender with that profile runs Generate through the operators
(installed_run.py): once with Surface Type Organic, which is step 4 of the full path, and once with the Hard Surface
preset. The engines that run are the ones unpacked from the zip.
"""
from __future__ import annotations

import filecmp
import json
import os
import subprocess
import sys
import tempfile
import tomllib
import unittest
import zipfile

import bpy

import assets
import harness

TOOL = os.path.join(assets.ROOT, 'tools', 'build_extension.py')
WRAPPER = os.path.join(assets.ROOT, 'tools', 'blender-isolated.sh')
SCRIPT = os.path.join(assets.TESTS, 'e2e', 'installed_run.py')
PLATFORM = {'darwin': 'macos', 'win32': 'windows-x64'}.get(sys.platform, 'linux-x64')
# What a test may have set for the addon of the test Blender. The installed one must find its own engines.
NOT_PASSED_ON = ('RETOPRO_ENGINE_CMD', 'RETOPRO_ENGINE_HARD_CMD', 'RETOPRO_FAKE_MODE', 'RETOPRO_FAKE_SECONDS',
                 'RETOPRO_FAKE_STDERR', 'RETOPRO_KEEP_JOBS', 'RETOPRO_TEST_ADDON')


class InstalledZip(unittest.TestCase):
    """Built and installed once for all tests of the class."""
    maxDiff = None
    problem = ''

    @classmethod
    def setUpClass(cls) -> None:
        cls.engines = {core: harness.engine_binary(core) for core in ('organic', 'hard')}
        if not all(cls.engines.values()):
            raise unittest.SkipTest('the two engines are not installed for this platform')
        if not os.path.isfile(WRAPPER) or sys.platform == 'win32':
            raise unittest.SkipTest('needs tools/blender-isolated.sh')
        folder = tempfile.TemporaryDirectory(prefix='rpzip \u00e9 ')     # a space and a non-ASCII letter on purpose
        cls.addClassCleanup(folder.cleanup)
        cls.folder = os.path.realpath(folder.name)
        cls.profile = os.path.join(cls.folder, 'profile')
        cls.installed = os.path.join(cls.profile, 'extensions', 'user_default', 'retopro')
        cls.results: dict[str, dict] = {}

        cls.build = subprocess.run(
            [harness.python_executable(), TOOL, '--platform', PLATFORM, '--engine', cls.engines['organic'],
             '--engine-hard', cls.engines['hard'], '--out', os.path.join(cls.folder, 'dist'),
             '--addon', assets.addon_dir(), '--blender', bpy.app.binary_path],
            capture_output=True, text=True, timeout=300)
        made = os.listdir(os.path.join(cls.folder, 'dist')) if cls.build.returncode == 0 else []
        cls.zip = os.path.join(cls.folder, 'dist', made[0]) if len(made) == 1 else ''
        if not cls.zip:
            cls.problem = f'the package was not built:\n{cls.build.stdout}{cls.build.stderr}'
            return
        cls.install = cls.blender('--command', 'extension', 'install-file', '-r', 'user_default', cls.zip)
        if not os.path.isfile(os.path.join(cls.installed, 'blender_manifest.toml')):
            cls.problem = f'Blender did not install the package:\n{cls.install.stdout}{cls.install.stderr}'

    @classmethod
    def blender(cls, *args: str, timeout: float = 300) -> subprocess.CompletedProcess:
        """Another Blender in the profile of this class. One that does not end is killed, and that is a failure."""
        env = {k: v for k, v in os.environ.items() if k not in NOT_PASSED_ON}
        env.update(BLENDER=bpy.app.binary_path, RETOPRO_BLENDER_PROFILE=cls.profile)
        return subprocess.run([WRAPPER, *args], capture_output=True, text=True, timeout=timeout, env=env)

    def setUp(self) -> None:
        if self.problem:
            self.fail(self.problem)

    def run_installed(self, mode: str) -> dict:
        """One run of installed_run.py in the profile with the installed addon. What it wrote."""
        if mode not in self.results:
            path = os.path.join(self.folder, f'{mode}.json')
            done = self.blender('--python', SCRIPT, '--', mode, path, timeout=900)
            said = done.stdout[-3000:] + done.stderr[-3000:]
            self.assertTrue(os.path.isfile(path), f'the run wrote no result:\n{said}')
            with open(path, encoding='utf-8') as fh:
                self.results[mode] = json.load(fh)
        out = self.results[mode]
        self.assertNotIn('error', out, out.get('error'))
        self.assertTrue(out['enabled'], 'the installed addon cannot be enabled')
        # The addon is the installed one, not the one of the project.
        self.assertTrue(os.path.samefile(out['folder'], self.installed), out['folder'])
        self.assertTrue(out['file'].startswith(self.installed + os.sep), out['file'])
        return out

    def check_run(self, out: dict, core: str, label: str) -> dict:
        """What both runs must show. Returns the engine's report."""
        binary = os.path.join(self.installed, 'bin', PLATFORM, os.path.basename(self.engines[core]))
        # The engine is the installed one, and the engine of this Surface Type is the one that ran.
        self.assertEqual((out['status'][0], out['executable'], out['core_of']), ('OK', True, core), out['status'])
        self.assertEqual(out['info'].get('core'), core)
        self.assertEqual(out['command'], [binary])
        self.assertEqual(out['steps'], [['FINISHED']] * 4)
        self.assertEqual((out['step'], out['health']['ok']), ('GENERATE', True))
        self.assertEqual(out['result'], ['FINISHED'], out['message'])
        self.assertEqual(len(out['started']), 1)
        self.assertEqual(out['started'][0][0], binary)
        self.assertTrue(filecmp.cmp(binary, self.engines[core], shallow=False), 'not the engine that was packed')
        self.assertNotEqual(out['message'][0], 'ERROR', out['message'])
        self.assertTrue(out['has_low'] and out['next_open'])
        self.assertTrue(out['source_unchanged'] and out['source_in_place'], 'the source was changed')
        self.assertEqual((out['job_running'], out['job_folders'], out['stale']), (False, [], {}))

        report, counted = out['report'], out['counted']
        self.assertEqual((report['tool'], report['status'], report.get('core'), report['addon'].get('core')),
                         ('retopro-engine', 'ok', core, core))
        self.assertEqual(out['made_by'], f"Made by the {label} engine")
        for name in ('vertices', 'faces', 'quads', 'tris', 'boundary_edges', 'nonmanifold_edges'):
            self.assertEqual(report['output'][name], counted[name], f'the report is wrong about {name}')
        self.assertTrue(out['statistics'] and out['statistics'][0].startswith(f"{counted['quads']:,} quads"))
        codes = {w['code'] for w in report.get('warnings') or ()}
        self.assertLessEqual(abs(counted['faces'] / 5000 - 1), .15)
        self.assertGreaterEqual(report['coverage']['ratio'], .97)
        self.assertEqual(codes & {'low_coverage', 'symmetry_failed'}, set())
        print(f"\nE2E installed {label}: {counted['faces']} faces for 5000, coverage {report['coverage']['ratio']}, "
              f"boundary edges {counted['boundary_edges']}, strokes {out['worst']}, sharp {out.get('sharp')}, "
              f"warnings {sorted(codes)}")
        return report

    def test_package(self):
        """The zip validates and holds both engines as programs, and Blender unpacks them unchanged."""
        self.assertEqual(self.build.returncode, 0, self.build.stdout + self.build.stderr)
        with open(os.path.join(assets.addon_dir(), 'blender_manifest.toml'), 'rb') as fh:
            version = tomllib.load(fh)['version']
        self.assertEqual(os.path.basename(self.zip), f'retopro-{version}-{PLATFORM}.zip')
        done = self.blender('--command', 'extension', 'validate', self.zip)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertNotIn('rror', done.stdout + done.stderr)
        names = {core: f'bin/{PLATFORM}/{os.path.basename(path)}' for core, path in self.engines.items()}
        self.assertNotEqual(names['organic'], names['hard'])
        with zipfile.ZipFile(self.zip) as archive:
            self.assertIsNone(archive.testzip())
            self.assertEqual(sorted(n for n in archive.namelist() if n.startswith('bin/') and not n.endswith('/')),
                             sorted(names.values()), 'both engines and nothing else')
            for core, name in names.items():
                with open(self.engines[core], 'rb') as fh:
                    self.assertEqual(archive.read(name), fh.read(), f'{name} is not the {core} engine')
                self.assertTrue(archive.getinfo(name).external_attr >> 16 & 0o111, f'{name} is not executable')
        # Blender unpacks them unchanged. It may drop the right to run them, which the addon gives back when it first
        # asks an engine (ARCHITECTURE 6.7); the two generate tests show that it does.
        for core, name in names.items():
            path = os.path.join(self.installed, *name.split('/'))
            self.assertTrue(filecmp.cmp(path, self.engines[core], shallow=False), f'{path} is not the {core} engine')
        # The repository of the project is not what was installed.
        self.assertFalse(os.path.samefile(self.installed, assets.addon_dir()))
        self.assertEqual(os.listdir(os.path.join(self.profile, 'extensions', 'user_default')).count('retopro'), 1)

    def test_organic_generate(self):
        """Step 4 of the full path: the sculpt with the artist's strokes, 5000 quads with symmetry."""
        out = self.run_installed('organic')
        report = self.check_run(out, 'organic', 'Organic')
        self.assertEqual(out['surface_type'], 'ORGANIC')
        self.assertEqual(out['counts'], {'FLOW': 1, 'LOOP': 3, 'DENSITY': 1, 'SEAM': 1})
        self.assertTrue(report['symmetry']['applied'], report['symmetry'])
        self.assertEqual(out['unmirrored'], 0, 'the two halves are not mirror images')
        self.assertIn('--symmetry-plane', out['started'][0])
        kinds, worst = out['kinds'], out['worst']
        self.assertEqual(sorted(worst), sorted(i for i in kinds if kinds[i] != 'SEAM'))
        rings = [worst[i] for i in kinds if kinds[i] == 'LOOP']
        flow = [worst[i] for i in kinds if kinds[i] == 'FLOW']
        self.assertGreaterEqual(rings.count('followed'), 2, worst)
        self.assertIn(flow[0], ('followed', 'partly'), worst)

    def test_hard_surface_generate(self):
        """The Hard Surface preset on the bracket: made by the hard engine, with its sharp edges kept."""
        out = self.run_installed('hard')
        report = self.check_run(out, 'hard', 'Hard Surface')
        self.assertEqual((out['surface_type'], sum(out['counts'].values())), ('HARD_SURFACE', 0))
        self.assertFalse(report['symmetry']['requested'])
        self.assertEqual((out['counted']['boundary_edges'], out['counted']['nonmanifold_edges']), (0, 0))
        self.assertEqual(os.path.basename(out['started'][0][0]), os.path.basename(self.engines['hard']))
        sharp = out['sharp']
        self.assertGreaterEqual(sharp['coverage'], .95, 'sharp edges of the part have no edge of the result on them')
        self.assertLessEqual(sharp['dist_median'], .08)
        self.assertLessEqual(sharp['dist_p95'], .20)
        self.assertEqual(sharp['misses'], [], 'thresholds of tests/stress/hard_surface.py')

    def test_workers(self):
        """The two child Blenders of the installed addon, on a small head: Generate with QuadriFlow, Auto Unwrap, a
        bake of all four maps and the preview. Neither RetoPro engine is started."""
        out = self.run_installed('workers')
        self.assertEqual(out['done'], dict.fromkeys(
            ('use_selected', 'to_guides', 'to_generate', 'generate', 'to_uv', 'unwrap', 'to_bake', 'bake', 'to_done',
             'preview'), ['FINISHED']), out['message'])
        self.assertEqual(out['step'], 'DONE')
        self.assertNotEqual(out['message'][0], 'ERROR', out['message'])
        self.assertTrue(out['source_unchanged'] and out['source_in_place'], 'the source was changed')
        self.assertEqual((out['job_running'], out['job_folders']), (False, []))
        # Both jobs were child Blenders that ran a worker of the installed folder.
        scripts = [[a for a in argv if a.endswith('.py')] for argv in out['started']]
        self.assertEqual(scripts, [[os.path.join(self.installed, 'workers', name)]
                                   for name in ('quadriflow_worker.py', 'bake_worker.py')])
        for argv in out['started']:
            self.assertTrue(os.path.samefile(argv[0], bpy.app.binary_path), argv[0])
        report, counted = out['report'], out['counted']
        self.assertEqual((report['tool'], report['status']), ('quadriflow-worker', 'ok'))
        self.assertNotIn('core', report['addon'])
        self.assertEqual((counted['faces'], counted['quads']), (report['output']['faces'], report['output']['quads']))
        self.assertLess(abs(counted['faces'] / 1000 - 1), .5)
        self.assertGreaterEqual(report['coverage']['ratio'], .9)
        self.assertEqual((out['uv']['flipped'], out['uv']['overlap_ratio'], out['uv']['ok']), (0, 0, True))
        manifest = out['manifest']
        self.assertEqual((list(manifest['maps']), manifest['failed']), (['NORMAL', 'HEIGHT', 'AO', 'COLOR'], []))
        depths = {'NORMAL': ('uint16', 3), 'HEIGHT': ('float', 1), 'AO': ('uint8', 1), 'COLOR': ('uint8', 3)}
        for kind, (depth, channels) in depths.items():
            found = out['maps'][kind]
            self.assertEqual(os.path.dirname(found['file']), os.path.join(self.folder, 'maps'))
            self.assertTrue(os.path.isfile(found['file']), found['file'])
            self.assertEqual((found['depth'], found['shape'], found['finite']), (depth, [1024, 1024, channels], True))
            self.assertGreater(found['range'], 0, f'{kind} is one flat colour')
            self.assertLess(manifest['maps'][kind]['miss_ratio'], .02)
        print(f"\nE2E installed workers: QuadriFlow {counted['faces']} faces for 1000, coverage "
              f"{report['coverage']['ratio']}; UV islands {out['uv']['islands']}; maps "
              f"{ {k: round(v['range'], 3) for k, v in out['maps'].items()} } (range of values)")
