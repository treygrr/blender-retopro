# SPDX-License-Identifier: GPL-3.0-or-later
"""The manifest, the legal files, the user guide, and the zip that tools/build_extension.py makes of them."""
import contextlib
import importlib.util
import io
import json
import os
import pathlib
import re
import shutil
import struct
import subprocess
import sys
import tomllib
import unittest
import zipfile

import bpy

import assets
import harness
from harness import RetoProTest

TOOL = os.path.join(assets.ROOT, 'tools', 'build_extension.py')
WRAPPER = os.path.join(assets.ROOT, 'tools', 'blender-isolated.sh')
THIRD_PARTY = os.path.join(assets.ROOT, 'engine', 'third_party')
COMPONENTS = ('AutoRemesher', 'Eigen', 'isotropicremesher', 'meshoptimizer', 'oneTBB')
# The two engines of a package: the organic one, then the hard-surface one.
ENGINES = {'macos': ('retopro-engine', 'retopro-engine-hard'),
           'windows-x64': ('retopro-engine.exe', 'retopro-engine-hard.exe'),
           'linux-x64': ('retopro-engine', 'retopro-engine-hard')}
BLENDER_PLATFORMS = {'macos': ['macos-arm64', 'macos-x64'], 'windows-x64': ['windows-x64'], 'linux-x64': ['linux-x64']}

# Runs in another Blender, in the profile into which the zip was installed.
AFTER_INSTALL = r'''
import importlib, json, os, sys
import addon_utils, bpy
name = 'bl_ext.user_default.retopro'
module = addon_utils.enable(name, default_set=True)
out = {'enabled': module is not None}
if module is not None:
    client = importlib.import_module(name + '.core.engine_client')
    prefs = importlib.import_module(name + '.core.prefs')
    binary = os.path.join(client.ROOT, 'bin', client.platform_dir(), 'retopro-engine')
    out.update(folder=client.ROOT, operator=hasattr(bpy.types, 'RETOPRO_OT_generate'),
               executable_before=os.access(binary, os.X_OK), status=client.probe_engine(), info=client.engine_info(),
               executable_after=os.access(binary, os.X_OK), documents=sorted(prefs._found),
               status_hard=client.engine_status('hard'), info_hard=client.engine_info('hard'),
               command_hard=client.engine_command('hard'),
               executable_hard=os.access(binary + '-hard', os.X_OK))
    addon_utils.disable(name)
    out['operator_after_disable'] = hasattr(bpy.types, 'RETOPRO_OT_generate')
with open(sys.argv[sys.argv.index('--') + 1], 'w', encoding='utf-8') as fh:
    json.dump(out, fh)
'''


def load_tool():
    spec = importlib.util.spec_from_file_location('build_extension', TOOL)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def read(*path: str) -> str:
    with open(os.path.join(*path), encoding='utf-8') as fh:
        return fh.read()


def words(text: str) -> str:
    """Without line breaks, comment signs and indentation, to compare texts that are wrapped differently."""
    return ' '.join(re.sub(r'^(\s*(//|/\*|\*/|\*))+', ' ', text, flags=re.MULTILINE).split())


def header(kind: str) -> bytes:
    """The first bytes of an executable, enough for a look at its type. It cannot run."""
    if kind == 'windows-x64':
        return b'MZ'.ljust(60, b'\0') + struct.pack('<I', 64) + b'PE\0\0' + struct.pack('<H', 0x8664) + bytes(64)
    if kind == 'linux-x64':
        return b'\x7fELF\x02\x01\x01'.ljust(16, b'\0') + struct.pack('<HH', 2, 62) + bytes(64)
    if kind == 'linux-arm64':
        return b'\x7fELF\x02\x01\x01'.ljust(16, b'\0') + struct.pack('<HH', 2, 183) + bytes(64)
    if kind == 'universal':
        return struct.pack('>IIIIIIIIIIII', 0xCAFEBABE, 2, 0x01000007, 3, 4096, 9, 12, 0x0100000C, 0, 8192, 9, 14)
    cpu = {'macos-x64': 0x01000007, 'macos-arm64': 0x0100000C}[kind]
    return b'\xcf\xfa\xed\xfe' + struct.pack('<I', cpu) + bytes(64)


class PackagingTest(RetoProTest):
    def write(self, name: str, content: bytes | str) -> str:
        path = self.tmp(name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'wb') as fh:
            fh.write(content.encode() if isinstance(content, str) else content)
        return path

    def blender(self, *args: str, profile: str) -> subprocess.CompletedProcess:
        return subprocess.run([WRAPPER, *args], capture_output=True, text=True, timeout=180,
                              env={**os.environ, 'BLENDER': bpy.app.binary_path,
                                   'RETOPRO_BLENDER_PROFILE': self.tmp(profile)})

    def hard_engine(self, engine: str) -> str:
        """A stand-in for the hard-surface engine that goes with this organic one: the same kind of program, but not
        the same file. Its path, whether it could be written or not."""
        name = os.path.join('hard engine', os.path.basename(engine))    # always in the folder of this test
        if os.path.isfile(engine):
            with open(engine, 'rb') as fh:
                return self.write(name, fh.read() + b'the hard-surface engine')
        return self.tmp(name)

    def tool(self, platform: str, engine: str, *, hard: str | None = '', addon: str | None = None, out: str = 'dist'):
        """Run the tool as a command. `hard` is the hard-surface engine: by default a stand-in that fits `engine`,
        and with None the tool is left to find it."""
        if hard == '':
            hard = self.hard_engine(engine)
        return subprocess.run(
            [harness.python_executable(), TOOL, '--platform', platform, '--engine', engine, '--out', self.tmp(out),
             *(('--engine-hard', hard) if hard else ()),
             '--addon', addon or assets.addon_dir(), '--blender', bpy.app.binary_path],
            capture_output=True, text=True, timeout=180)

    def built(self, done, platform: str, out: str = 'dist') -> str:
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        version = tomllib.loads(read(assets.addon_dir(), 'blender_manifest.toml'))['version']
        path = os.path.join(self.tmp(out), f'retopro-{version}-{platform}.zip')
        self.assertEqual(os.listdir(self.tmp(out)), [os.path.basename(path)])
        return path

    def installs(self, path: str, profile: str) -> bool:
        """Whether Blender really unpacks this zip into an empty profile. Its exit code does not tell."""
        self.blender('--command', 'extension', 'install-file', '-r', 'user_default', path, profile=profile)
        return os.path.isfile(self.tmp(f'{profile}/extensions/user_default/retopro/blender_manifest.toml'))

    def for_this_mac(self, path: str) -> str:
        """A copy of the zip in which only the `platforms` of the manifest differ."""
        copy = self.tmp('changed.zip')
        with zipfile.ZipFile(path) as old, zipfile.ZipFile(copy, 'w') as new:
            for name in old.namelist():
                data = old.read(name)
                if name == 'blender_manifest.toml':
                    text = load_tool().set_platforms(data.decode(), tuple(BLENDER_PLATFORMS['macos']))
                    self.assertNotEqual(text, data.decode())
                    data = text.encode()
                new.writestr(name, data)
        return copy

    def addon_copy(self, name: str = 'copy') -> str:
        return shutil.copytree(assets.addon_dir(), self.tmp(name), ignore=shutil.ignore_patterns('bin', '__pycache__'))

    def check_contents(self, path: str, platform: str) -> None:
        with zipfile.ZipFile(path) as archive:
            self.assertIsNone(archive.testzip())
            names = [n for n in archive.namelist() if not n.endswith('/')]
            manifest = tomllib.loads(archive.read('blender_manifest.toml').decode())
            guide = archive.read('USER_GUIDE.txt').decode()
        self.assertEqual(len(names), len(set(names)))
        for name in ('__init__.py', 'LICENSE', 'THIRD_PARTY_NOTICES.txt', 'core/constants.py', 'wizard/panel.py',
                     'workers/bake_worker.py', 'workers/_bootstrap.py'):
            self.assertIn(name, names)
        self.assertEqual(sorted(n for n in names if n.startswith('licenses/')),
                         [f'licenses/{c}.txt' for c in COMPONENTS])
        self.assertEqual(sorted(n for n in names if n.startswith('bin/')),
                         sorted(f'bin/{platform}/{name}' for name in ENGINES[platform]), 'both engines and nothing else')
        self.assertEqual(manifest['platforms'], BLENDER_PLATFORMS[platform])
        self.assertEqual(guide, read(assets.ROOT, 'docs', 'USER_GUIDE.md'))
        for name in names:
            self.assertNotRegex(name, r'(^|/)(\.|__pycache__|tests/)|\.pyc$|ACKNOWLEDGEMENTS')
        # Nothing of the addon was left out.
        expected = {p.relative_to(assets.addon_dir()).as_posix() for p in pathlib.Path(assets.addon_dir()).rglob('*.py')}
        self.assertEqual({n for n in names if n.endswith('.py')}, expected)

    # -- manifest and documents --

    def test_manifest_is_valid(self):
        folder = self.addon_copy()
        manifest = tomllib.loads(read(folder, 'blender_manifest.toml'))
        self.assertEqual((manifest['id'], manifest['type']), ('retopro', 'add-on'))
        self.assertGreaterEqual(tuple(map(int, manifest['blender_version_min'].split('.'))), (5, 3, 0))
        self.assertEqual(manifest['license'], ['SPDX:GPL-3.0-or-later'])
        self.assertTrue(manifest['permissions'])
        for text in (manifest['tagline'], *manifest['permissions'].values()):
            self.assertLessEqual(len(text), 64, text)
            self.assertNotEqual(text[-1], '.')
        done = self.blender('--command', 'extension', 'validate', folder, profile='profile')
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertNotIn('rror', done.stdout + done.stderr)

    def test_licence_files(self):
        folder = assets.addon_dir()
        licence = read(folder, 'LICENSE')
        self.assertIn('GNU GENERAL PUBLIC LICENSE\n                       Version 3, 29 June 2007', licence)
        self.assertIn('END OF TERMS AND CONDITIONS', licence)
        self.assertEqual(licence, read(assets.ROOT, 'LICENSE'))
        self.assertEqual(sorted(os.listdir(os.path.join(folder, 'licenses'))), [f'{c}.txt' for c in COMPONENTS])
        notices = read(folder, 'THIRD_PARTY_NOTICES.txt')
        for component in COMPONENTS:
            self.assertIn(f'licenses/{component}.txt', notices)
        self.assertIn('https://gitlab.com/libeigen/eigen', notices)
        self.assertIn('2023.3.0', notices)
        self.assertNotIn('2005-2016 Intel', notices)       # the TBB that upstream vendors, not the one we ship

    def test_notices_cover_both_engines(self):
        """A package has two engines with two cores. The notices say so, name where the changes of each core are
        listed, and hold every licence text of the hard-surface core's own copies of third-party code."""
        notices = read(assets.addon_dir(), 'THIRD_PARTY_NOTICES.txt')
        for part in ('retopro-engine-hard', 'engine/UPSTREAM.md', 'engine/hard/UPSTREAM.md'):
            self.assertIn(part, notices)
        self.assertIn('Both contain code by other authors', words(notices))
        hard = os.path.join(assets.ROOT, 'engine', 'hard')
        if not os.path.isdir(hard):
            self.skipTest('the sources of the hard-surface core are not here')
        for name in ('UPSTREAM.md', os.path.join('hard', 'UPSTREAM.md')):
            self.assertTrue(os.path.isfile(os.path.join(assets.ROOT, 'engine', name)), name)
        # The hard-surface core is a second fork of the same AutoRemesher commit, under the same terms.
        self.assertEqual(words(read(hard, 'LICENSE')), words(read(assets.ROOT, 'engine', 'LICENSE')))
        self.assertIn('1068b15b6297fe530ff4f86a403e1b1365be322e', read(hard, 'UPSTREAM.md'))
        self.assertIn('1068b15b6297fe530ff4f86a403e1b1365be322e', notices)
        folded = words(notices)
        self.assertIn(words(read(hard, 'LICENSE')), folded)
        # Whatever third-party code the core keeps for itself is a component that the notices list.
        own = sorted(os.listdir(os.path.join(hard, 'third_party')))
        known = {c.lower(): c for c in COMPONENTS}
        self.assertEqual([n for n in own if n.lower() not in known], [])
        for name in own:
            folder = os.path.join(hard, 'third_party', name)
            for file in sorted(os.listdir(folder)):
                if file.upper().startswith(('LICENSE', 'COPYING')):
                    text = words(read(folder, file))
                    self.assertIn(text, words(read(assets.addon_dir(), 'licenses', known[name.lower()] + '.txt')),
                                  f'{name}/{file}')
        text = words(read(hard, 'third_party', 'isotropicremesher', 'vector2.h'))
        first, last = 'Vector2::isInPolygon contains', 'OTHER DEALINGS IN THE SOFTWARE.'
        start = text.index(first)
        self.assertIn(words(text[start:text.index(last, start) + len(last)]), folded)

    def test_licence_texts_are_those_of_the_vendored_code(self):
        """Fails when a component is updated and its licence text here is not."""
        if not os.path.isdir(THIRD_PARTY):
            self.skipTest('the engine sources are not here')
        folder = assets.addon_dir()
        notices = words(read(folder, 'THIRD_PARTY_NOTICES.txt'))
        for component, *files in (('AutoRemesher', '../LICENSE'), ('isotropicremesher', 'isotropicremesher/LICENSE'),
                                  ('meshoptimizer', 'meshoptimizer/LICENSE.md'),
                                  ('Eigen', 'eigen/COPYING.MPL2', 'eigen/COPYING.APACHE', 'eigen/COPYING.BSD'),
                                  ('oneTBB', 'onetbb/LICENSE.txt', 'onetbb/third-party-programs.txt')):
            shipped = words(read(folder, 'licenses', component + '.txt'))
            for name in files:
                original = words(read(THIRD_PARTY, name))
                self.assertIn(original, shipped, name)
                if component not in ('Eigen', 'oneTBB'):   # these two are too long and only referred to
                    self.assertIn(original, notices, name)
        # Notices inside single source files: (file, first words, last words)
        eigen = 'eigen/Eigen/src/'
        for name, first, last in (
                (eigen + 'OrderingMethods/Eigen_Colamd.h', 'The authors of the code itself', 'www.suitesparse.com'),
                (eigen + 'Core/util/MKL_support.h', 'Copyright (c) 2011, Intel', 'POSSIBILITY OF SUCH DAMAGE.'),
                (eigen + 'Core/arch/Default/Half.h', 'Copyright (c) Fabian', 'POSSIBILITY OF SUCH DAMAGE.'),
                (eigen + 'Core/arch/Default/BFloat16.h', 'Copyright 2017', 'limitations under the License.'),
                (eigen + 'Geometry/AlignedBox.h', 'Function void Eigen::AlignedBox::transform',
                 'POSSIBILITY OF SUCH DAMAGE.'),
                (eigen + 'LU/arch/InverseSize4.h', 'Copyright (c) 2001 Intel Corporation. Permission',
                 'legal information.'),
                (eigen + 'SparseLU/SparseLU_Memory.h', 'Copyright (c) 1994', 'above copyright notice.'),
                ('isotropicremesher/vector2.h', 'Vector2::isInPolygon contains', 'OTHER DEALINGS IN THE SOFTWARE.')):
            text = words(read(THIRD_PARTY, name))
            start = text.index(first)
            notice = text[start:text.index(last, start) + len(last)]
            self.assertIn(words(notice), notices, name)

    def test_no_notice_of_eigen_is_forgotten(self):
        """Every header of Eigen with terms besides the MPL is named in the notices, unless the engine cannot use it."""
        if not os.path.isdir(THIRD_PARTY):
            self.skipTest('the engine sources are not here')
        source = pathlib.Path(THIRD_PARTY, 'eigen', 'Eigen')
        terms = re.compile(r'Redistribution and use in source|Permission is (hereby )?granted|Apache License')
        # Bindings to Intel MKL, BLAS and LAPACK libraries, which the engine does not switch on.
        unused = re.compile(r'(_LAPACKE|_BLAS|Assign_MKL|lapacke|PardisoSupport)\.h$')
        found = {p.relative_to(source.parent).as_posix() for p in source.rglob('*')
                 if p.is_file() and terms.search(p.read_text(encoding='utf-8')) and not unused.search(p.name)}
        self.assertGreater(len(found), 10)
        notices = read(assets.addon_dir(), 'THIRD_PARTY_NOTICES.txt')
        self.assertIn('Eigen/src/SparseLU/*.h', notices)
        self.assertEqual([n for n in sorted(found) if n not in notices and not n.startswith('Eigen/src/SparseLU/')], [])

    def test_versions_are_those_of_the_vendored_code(self):
        if not os.path.isdir(THIRD_PARTY):
            self.skipTest('the engine sources are not here')
        notices = read(assets.addon_dir(), 'THIRD_PARTY_NOTICES.txt')
        tbb = read(THIRD_PARTY, 'onetbb/include/oneapi/tbb/version.h')
        tbb = '.'.join(re.search(rf'#define TBB_VERSION_{part} (\d+)', tbb)[1] for part in ('MAJOR', 'MINOR', 'PATCH'))
        eigen = re.search(r'EIGEN_VERSION_STRING "([\d.]+)"', read(THIRD_PARTY, 'eigen/Eigen/Version'))[1]
        mesh = read(THIRD_PARTY, 'meshoptimizer/src/meshoptimizer.h')
        mesh = re.search(r'MESHOPTIMIZER_VERSION \d+ /\* ([\d.]+)', mesh)[1]
        for name, version in (('oneTBB', tbb), ('Eigen', eigen), ('meshoptimizer', mesh)):
            self.assertRegex(notices, rf'(?m)^  {name} +{re.escape(version)} ')

    def test_readme_links(self):
        links = re.findall(r'\]\((?!https?://)([^)#]+)', read(assets.ROOT, 'README.md'))
        self.assertGreater(len(links), 2)
        self.assertEqual([link for link in links if not os.path.exists(os.path.join(assets.ROOT, link))], [])

    def test_user_guide(self):
        guide = read(assets.ROOT, 'docs', 'USER_GUIDE.md')
        headings = ' | '.join(re.findall(r'^##+ (.*)$', guide, flags=re.MULTILINE))
        self.assertIn('Engine blocked', headings)           # the message of the Generate step names this section
        self.assertIn('two halves', headings)
        blocked = guide.split('Engine blocked\n', 2)[-1].split('\n## ')[0]
        for text in ('Gatekeeper', 'Open Anyway', 'SmartScreen', 'Run anyway', 'Try Again', 'QuadriFlow'):
            self.assertIn(text, blocked)
        for text in ('not an anatomy generator', 'Loops are not guaranteed', '3 to 4 quads', 'coarser is experimental'):
            self.assertIn(text, guide)
        self.assertNotRegex(guide, r'\]\((?!https://)')     # it is shipped alone: no links into the repository

    # -- the tool --

    def test_zip_installs_and_the_engine_starts(self):
        engine, hard = harness.engine_binary('organic'), harness.engine_binary('hard')
        if engine is None or hard is None or sys.platform != 'darwin':
            self.skipTest('needs both installed macOS engines')
        path = self.built(self.tool('macos', engine, hard=hard), 'macos')
        self.check_contents(path, 'macos')
        with zipfile.ZipFile(path) as archive:
            for name, source in zip(ENGINES['macos'], (engine, hard)):
                with open(source, 'rb') as fh:
                    self.assertTrue(archive.read(f'bin/macos/{name}') == fh.read(), f'{name} is not {source}')

        installed = self.blender('--command', 'extension', 'install-file', '-r', 'user_default', '-e', path,
                                 profile='user')
        script = self.write('after_install.py', AFTER_INSTALL)
        started = self.blender('--python-exit-code', '1', '--python', script, '--', self.tmp('result.json'),
                               profile='user')
        text = installed.stdout + installed.stderr + started.stdout + started.stderr
        self.assertEqual(started.returncode, 0, text)
        self.assertNotIn('Traceback', text)
        result = json.loads(read(self.tmp('result.json')))
        self.assertTrue(result['enabled'], text)
        self.assertTrue(os.path.samefile(result['folder'], self.tmp('user/extensions/user_default/retopro')))
        self.assertTrue(result['operator'])                 # the installer returns 0 even when it fails
        self.assertEqual(result['status'][0], 'OK', result['status'])
        self.assertEqual(result['info']['tool'], 'retopro-engine')
        self.assertTrue(result['executable_after'])
        # The hard-surface engine of the package starts too, and each is the core that its name promises.
        self.assertEqual(result['status_hard'][0], 'OK', result['status_hard'])
        self.assertEqual((result['info'].get('core', 'organic'), result['info_hard'].get('core')), ('organic', 'hard'))
        self.assertTrue(os.path.samefile(result['command_hard'][0],
                                         self.tmp('user/extensions/user_default/retopro/bin/macos/retopro-engine-hard')))
        self.assertTrue(result['executable_hard'])
        self.assertEqual(result['documents'], ['THIRD_PARTY_NOTICES.txt', 'USER_GUIDE.txt'])
        self.assertFalse(result['operator_after_disable'])

    def test_other_platforms(self):
        for platform in ('windows-x64', 'linux-x64'):
            with self.subTest(platform):
                engine = self.write(f'{platform}/engine', header(platform))
                path = self.built(self.tool(platform, engine, out='out ' + platform), platform, 'out ' + platform)
                self.check_contents(path, platform)
                # Blender refuses it here, so nobody installs the wrong package without noticing. The same files with
                # another `platforms` are accepted, so the platform is the reason. Its message cannot be used for that:
                # Blender does not always print it.
                if sys.platform == 'darwin':
                    self.assertFalse(self.installs(path, 'other ' + platform))
                    self.assertTrue(self.installs(self.for_this_mac(path), 'same ' + platform))

    def test_without_blender_the_zip_is_the_same(self):
        engine = self.write('engine', header('universal'))
        with_blender = self.built(self.tool('macos', engine), 'macos')
        output = io.StringIO()
        with contextlib.redirect_stderr(output):
            alone = load_tool().build('macos', engine, self.tmp('alone'), assets.addon_dir(), None,
                                      self.hard_engine(engine))
        self.assertIn('has not validated', output.getvalue())
        self.assertNotIn('does not run on', output.getvalue())
        self.check_contents(alone, 'macos')
        contents = []
        for path in (with_blender, alone):
            with zipfile.ZipFile(path) as archive:
                contents.append({n: archive.read(n) for n in archive.namelist()})
        self.assertEqual(contents[0].keys(), contents[1].keys())
        self.assertEqual(contents[0], contents[1])
        done = self.blender('--command', 'extension', 'validate', str(alone), profile='profile')
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_without_the_wrapper_blender_is_not_started(self):
        """Blender would use the settings of the person who builds."""
        tool = load_tool()
        tool.WRAPPER = pathlib.Path(self.tmp('no_wrapper.sh'))
        self.assertIsNone(tool.find_blender(None))
        with self.assertRaisesRegex(tool.BuildError, 'no_wrapper'):
            tool.find_blender(bpy.app.binary_path)
        self.assertIsNotNone(load_tool().find_blender(bpy.app.binary_path))

    def test_unreadable_manifest_is_reported(self):
        self.addon_copy()
        self.write('copy/blender_manifest.toml', b'id = "\xff\xfe"\n')
        done = self.tool('macos', self.write('engine', header('universal')), addon=self.tmp('copy'))
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertNotIn('Traceback', done.stderr)
        self.assertFalse(os.path.exists(self.tmp('dist')))

    def test_junk_stays_out(self):
        addon = self.addon_copy()
        for name in ('tests/test_x.py', '__pycache__/a.pyc', 'core/__pycache__/b.pyc', '.DS_Store', 'core/.hidden',
                     'old.zip', 'bin/linux-x64/retopro-engine', 'bin/macos/leftover', 'USER_GUIDE.txt'):
            self.write('copy/' + name, 'junk')
        path = self.built(self.tool('macos', self.write('engine', header('universal')), addon=addon), 'macos')
        self.check_contents(path, 'macos')

    def test_missing_files_stop_the_build(self):
        engine = self.write('engine', header('universal'))
        for name in ('LICENSE', 'THIRD_PARTY_NOTICES.txt', 'licenses', 'licenses/Eigen.txt', 'blender_manifest.toml'):
            with self.subTest(name):
                shutil.rmtree(self.tmp('copy'), ignore_errors=True)
                target = os.path.join(self.addon_copy(), name)
                shutil.rmtree(target) if os.path.isdir(target) else os.remove(target)
                done = self.tool('macos', engine, addon=self.tmp('copy'))
                self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
                self.assertIn('addon' if name.startswith('blender') else name, done.stderr)
                self.assertNotIn('Traceback', done.stderr)
                self.assertFalse(os.path.exists(self.tmp('dist')))
        tool = load_tool()
        tool.GUIDE = pathlib.Path(self.tmp('no_guide.md'))
        with self.assertRaisesRegex(tool.BuildError, 'USER_GUIDE'):
            tool.build('macos', engine, self.tmp('dist'), assets.addon_dir(), None, self.hard_engine(engine))
        self.assertFalse(os.path.exists(self.tmp('dist')))

    def test_a_manifest_that_blender_rejects_stops_the_build(self):
        addon = self.addon_copy()
        path = os.path.join(addon, 'blender_manifest.toml')
        text = re.sub(r'(?m)^tagline = .*$', f'tagline = "{"x" * 65}"', read(path))
        with open(path, 'w', encoding='utf-8') as fh:
            fh.write(text)
        done = self.tool('macos', self.write('engine', header('universal')), addon=addon)
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertIn('tagline', done.stderr)
        self.assertFalse(os.path.exists(self.tmp('dist')))

    def test_wrong_engines_are_refused(self):
        tool = load_tool()
        for kind, found in (('universal', {'macos-arm64', 'macos-x64'}), ('macos-arm64', {'macos-arm64'}),
                            ('macos-x64', {'macos-x64'}), ('windows-x64', {'windows-x64'}),
                            ('linux-x64', {'linux-x64'}), ('linux-arm64', set())):
            self.assertEqual(tool.engine_platforms(self.write('engine', header(kind))), found, kind)
        for content in (b'', b'MZ', b'#!/bin/sh\n', b'\x7fELF', b'\xca\xfe\xba\xbe'):
            self.assertEqual(tool.engine_platforms(self.write('engine', content)), set(), content)
        for platform, kind in (('macos', 'linux-x64'), ('windows-x64', 'macos-arm64'), ('linux-x64', 'linux-arm64')):
            done = self.tool(platform, self.write('engine', header(kind)))
            self.assertEqual(done.returncode, 1)
            self.assertIn('cannot go into', done.stderr)
        self.assertIn('There is no engine', self.tool('macos', self.tmp('nothing')).stderr)
        # One architecture is enough for a local build, but it must not go unnoticed.
        done = self.tool('macos', self.write('engine', header('macos-arm64')))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn('does not run on macos-x64', done.stderr)

    # -- two engines --

    def refused(self, done, *mentions: str) -> None:
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertNotIn('Traceback', done.stderr)
        for mention in mentions:
            self.assertIn(mention, done.stderr)
        self.assertFalse(os.path.exists(self.tmp('dist')), 'a build that failed left something behind')

    def test_both_engines_are_packed(self):
        """Each platform's package holds the organic and the hard-surface engine under the names the addon looks for."""
        for platform, kind in (('macos', 'universal'), ('windows-x64', 'windows-x64'), ('linux-x64', 'linux-x64')):
            with self.subTest(platform):
                engine = self.write(f'{platform}/built/organic', header(kind) + b'organic')
                hard = self.write(f'{platform}/elsewhere/hard', header(kind) + b'hard')
                out = 'out ' + platform
                path = self.built(self.tool(platform, engine, hard=hard, out=out), platform, out)
                self.check_contents(path, platform)
                with zipfile.ZipFile(path) as archive:
                    for name, content in zip(ENGINES[platform], (b'organic', b'hard')):
                        self.assertEqual(archive.read(f'bin/{platform}/{name}'), header(kind) + content, name)

    def test_hard_engine_is_found_next_to_the_organic_one(self):
        """tools/build-engine.sh puts both into one folder, so --engine alone is enough there."""
        for platform, kind in (('macos', 'universal'), ('windows-x64', 'windows-x64')):
            with self.subTest(platform):
                organic, hard = ENGINES[platform]
                engine = self.write(f'{platform}/bin/{organic}', header(kind) + b'organic')
                self.write(f'{platform}/bin/{hard}', header(kind) + b'hard')
                out = 'out ' + platform
                path = self.built(self.tool(platform, engine, hard=None, out=out), platform, out)
                self.check_contents(path, platform)
                with zipfile.ZipFile(path) as archive:
                    self.assertTrue(archive.read(f'bin/{platform}/{hard}').endswith(b'hard'))

    def test_a_missing_engine_stops_the_build(self):
        engine = self.write('built/retopro-engine', header('universal'))
        # Not next to the organic one, and not named.
        self.refused(self.tool('macos', engine, hard=None), 'hard-surface engine',
                     os.path.join(self.tmp('built'), 'retopro-engine-hard'), '--engine-hard')
        # Named, but not there.
        self.refused(self.tool('macos', engine, hard=self.tmp('nowhere/retopro-engine-hard')), 'hard-surface engine',
                     'nowhere')
        # The organic one is missing although the other one is there.
        hard = self.write('other/retopro-engine-hard', header('universal') + b'hard')
        self.refused(self.tool('macos', self.tmp('other/retopro-engine'), hard=hard), 'There is no engine at')
        self.refused(self.tool('macos', self.tmp('other/retopro-engine'), hard=None), 'There is no engine at')
        tool = load_tool()
        with self.assertRaisesRegex(tool.BuildError, 'hard-surface engine'):
            tool.build('macos', engine, self.tmp('dist'), assets.addon_dir(), None)
        self.assertFalse(os.path.exists(self.tmp('dist')))

    def test_wrong_hard_engines_are_refused(self):
        engine = self.write('built/retopro-engine', header('universal'))
        # For another system.
        done = self.tool('macos', engine, hard=self.write('linux/retopro-engine-hard', header('linux-x64')))
        self.refused(done, 'cannot go into', 'linux')
        # Not a program.
        self.refused(self.tool('macos', engine, hard=self.write('text/retopro-engine-hard', 'hello')), 'cannot go into')
        # The organic engine twice: the addon would refuse the second one as the wrong program.
        self.refused(self.tool('macos', engine, hard=engine), 'same program')
        copy = self.write('copy/retopro-engine-hard', header('universal'))
        self.refused(self.tool('macos', engine, hard=copy), 'same program', 'retopro-engine-hard')

    def test_tool_names_follow_the_addon(self):
        """The names in the package are the ones that core/engine_client.py looks for."""
        tool, client = load_tool(), harness.addon_module('core.engine_client')
        here = client.platform_dir()
        self.assertEqual([tool.engine_name(here, core) for core in ('organic', 'hard')],
                         [client.engine_file('organic'), client.engine_file('hard')])
        self.assertEqual({platform: tuple(tool.engine_name(platform, core) for core in ('organic', 'hard'))
                          for platform in ENGINES}, ENGINES)


if __name__ == '__main__':
    unittest.main()
