# SPDX-License-Identifier: GPL-3.0-or-later
"""Independent specification tests for the packaging part (work package A8), written from the documents alone.

    tools/run-tests.sh addon/packaging_spec

The name does not start with test_ on purpose: the addon suite does not pick this file up.

Two kinds of build are used:

- the release: the repository's own tool, licences and guide, with the addon under test (RETOPRO_TEST_ADDON);
- a checkout: a small temporary copy of the repository, in which a test may remove or add files. Legal files and a guide
  that do not exist yet are replaced by placeholders there, so that these tests look at the tool alone.

Nothing is ever built from the live folder directly, and every child Blender gets its own temporary profile."""
import ast
import hashlib
import json
import os
import re
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import tomllib
import types
import zipfile

import bpy

import assets
import harness
from harness import RetoProTest, addon_module

ROOT = assets.ROOT
TOOL = os.path.join(ROOT, 'tools', 'build_extension.py')
ISOLATED = os.path.join(ROOT, 'tools', 'blender-isolated.sh')
GUIDE = os.path.join(ROOT, 'docs', 'USER_GUIDE.md')
README = os.path.join(ROOT, 'README.md')
AUDIT = os.path.join(ROOT, 'docs', 'research', 'license-audit.md')

# ARCHITECTURE 3.5 and 13 (A8): --platform -> engine file in the package, `platforms` of its manifest
PLATFORMS = {
    'macos': ('bin/macos/retopro-engine', ['macos-arm64', 'macos-x64']),
    'windows-x64': ('bin/windows-x64/retopro-engine.exe', ['windows-x64']),
    'linux-x64': ('bin/linux-x64/retopro-engine', ['linux-x64']),
}
HERE = {'darwin': 'macos', 'win32': 'windows-x64'}.get(sys.platform, 'linux-x64')
# ARCHITECTURE 3.5 and PLAN 1, "Guides core versions": since the owner's decision of 2026-12-23 every package holds two
# engines. PLATFORMS has the organic one; this is the hard-surface one beside it.
HARD = {
    'macos': 'bin/macos/retopro-engine-hard',
    'windows-x64': 'bin/windows-x64/retopro-engine-hard.exe',
    'linux-x64': 'bin/linux-x64/retopro-engine-hard',
}

# vendored component -> its licence text in the repository, as copied from upstream
COMPONENTS = {
    'AutoRemesher': 'engine/LICENSE',
    'Eigen': 'engine/third_party/eigen/COPYING.MPL2',
    'isotropicremesher': 'engine/third_party/isotropicremesher/LICENSE',
    'meshoptimizer': 'engine/third_party/meshoptimizer/LICENSE.md',
    'oneTBB': 'engine/third_party/onetbb/LICENSE.txt',
}
LEGAL = ('LICENSE', 'THIRD_PARTY_NOTICES.txt', 'licenses')

# ARCHITECTURE 7.3, all under `retopro.`
OPERATORS = ('cancel_job', 'confirm_job', 'engine_check', 'step_goto', 'step_next', 'step_back', 'dismiss_message',
             'source_use_selected', 'source_check', 'source_fix', 'source_discard_fix', 'guides_draw', 'guides_finish',
             'guides_erase', 'guides_clear', 'generate', 'uv_unwrap', 'uv_use_existing', 'bake', 'result_preview',
             'open_output_folder', 'start_over')

# Runs in a second Blender, whose profile holds nothing but the installed zip.
PROBE = '''
import importlib, json, os, sys, traceback
import addon_utils, bpy
sys.dont_write_bytecode = True
tests, operators = sys.argv[sys.argv.index('--') + 1:]
out = {}
try:
    name = 'bl_ext.user_default.retopro'
    errors = []
    module = addon_utils.enable(name, default_set=True, handle_error=lambda ex: errors.append(repr(ex)))
    out['enabled'], out['errors'] = module is not None, errors
    missing = []
    for op in operators.split(','):
        try:
            getattr(bpy.ops.retopro, op).get_rna_type()
        except Exception:
            missing.append(op)
    out['missing_operators'] = missing
    if module is not None:
        out['folder'] = os.path.dirname(os.path.realpath(module.__file__))
        client = importlib.import_module(name + '.core.engine_client')
        out['probe'] = list(client.probe_engine(force=True))
        out['available'], out['info'] = client.engine_available(), client.engine_info()
        out['command'] = client.engine_command()
        out['hard'] = {'probe': list(client.engine_status('hard')), 'available': client.engine_available('hard'),
                       'info': client.engine_info('hard'), 'command': client.engine_command('hard')}
        sys.path.insert(0, tests)
        import harness
        log = []
        cls = type(bpy.context.preferences.addons[name].preferences)
        cls.draw(harness._PanelSelf(cls, harness.FakeLayout(log)), bpy.context)
        out['buttons'] = [[d.enabled, d.text, d.props.get('filepath', '')] for d in harness.collect(log)
                          if d.what == 'wm.path_open']
except Exception:
    out['exception'] = traceback.format_exc()
print('\\nPROBE ' + json.dumps(out))
'''

_shared: dict = {}             # results that several tests look at; each is made once
_folders: list[str] = []


def tearDownModule() -> None:
    for folder in _folders:
        shutil.rmtree(folder, ignore_errors=True)
    _folders.clear()
    _shared.clear()


def shared_folder() -> str:
    _folders.append(tempfile.mkdtemp(prefix='rp-packaging-'))
    return _folders[-1]


# -- small helpers ---------------------------------------------------------------------------------------------------

def read(path: str) -> str:
    with open(path, encoding='utf-8') as fh:
        return fh.read()


def write(path: str, data: str | bytes) -> str:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'wb') as fh:
        fh.write(data.encode() if isinstance(data, str) else data)
    return path


def snapshot(folder: str) -> dict[str, str]:
    """Every file below `folder` with a hash of its content; links are followed."""
    out = {}
    for base, _dirs, names in os.walk(folder, followlinks=True):
        for name in names:
            path = os.path.join(base, name)
            with open(path, 'rb') as fh:
                out[os.path.relpath(path, folder).replace(os.sep, '/')] = hashlib.sha256(fh.read()).hexdigest()
    return out


def words(text: str) -> str:
    """Lower-case words with single spaces, so that line breaks, comment signs and punctuation do not matter."""
    return ' '.join(re.findall(r'[a-z0-9]+', text.lower()))


def flat(text: str) -> str:
    """One line, without Markdown emphasis."""
    return re.sub(r'\s+', ' ', re.sub(r'[*_`>]', '', text))


def sections(text: str) -> list[tuple[str, str]]:
    """(heading, everything below it up to the next heading of the same or a higher level) of a Markdown text."""
    found = [(m.start(), m.end(), len(m[1]), m[2].strip()) for m in re.finditer(r'^(#{1,6})\s+(.+)$', text, re.M)]
    out = []
    for i, (_start, end, level, title) in enumerate(found):
        stop = next((s for s, _e, other, _t in found[i + 1:] if other <= level), len(text))
        out.append((title.strip('#* '), text[end:stop]))
    return out


def audit_notices() -> dict[str, list[str]]:
    """The notices of license-audit.md section 8: heading -> its paragraphs as `words`.

    Preprocessor lines and lead-ins that end with a colon are not part of a notice."""
    chapter = read(AUDIT).split('\n## 8.')[1]
    out = {}
    for title, block in re.findall(r'^### (.+?)\n```\n(.*?)^```', chapter, re.M | re.S):
        lines = [re.sub(r'^[\s/*]+|\s*\*+/\s*$', '', line) for line in block.splitlines() if not line.startswith('#')]
        paragraphs = [p.strip() for p in re.split(r'\n\s*\n', '\n'.join(lines))]
        out[title] = [words(p) for p in paragraphs if len(words(p).split()) > 3 and not p.endswith(':')]
    return out


def dummy_engine(platform: str) -> bytes:
    """A file that looks like a program for `platform` but cannot run, as when Windows is packed on a Mac. The documents
    do not say that the tool looks into the engine; it may, so the headers are right (both architectures on macOS)."""
    if platform == 'macos':
        slices = [(0x0100000c, 0), (0x01000007, 3)]                  # arm64, x86_64
        data = struct.pack('>2I', 0xcafebabe, len(slices))
        for i, (cpu, sub) in enumerate(slices):
            data += struct.pack('>5I', cpu, sub, (i + 1) << 14, 1 << 14, 14)
        for i, (cpu, sub) in enumerate(slices):
            data = data.ljust((i + 1) << 14, b'\0') + struct.pack('<8I', 0xfeedfacf, cpu, sub, 2, 0, 0, 0, 0)
        data = data.ljust((len(slices) + 1) << 14, b'\0')
    elif platform == 'windows-x64':
        data = b'MZ'.ljust(60, b'\0') + struct.pack('<I', 64) + b'PE\0\0' \
            + struct.pack('<2H3I2H', 0x8664, 0, 0, 0, 0, 240, 0x22) + struct.pack('<H', 0x20b).ljust(240, b'\0')
    else:
        data = b'\x7fELF\2\1\1'.ljust(16, b'\0') + struct.pack('<2HI3QI6H', 2, 62, 1, 0, 0, 0, 0, 64, 56, 0, 64, 0, 0)
    return data.ljust(1024, b'\0') + b'dummy engine for ' + platform.encode()


def dummy_hard_engine(platform: str) -> bytes:
    """The same for the hard-surface engine: another program for the same system."""
    return dummy_engine(platform) + b', hard-surface core'


class Run(types.SimpleNamespace):
    """A finished command: code, text (stdout and stderr), out (folder), zips (paths)."""


class PackagingTest(RetoProTest):
    # -- things that may not exist yet --

    def existing(self, path: str) -> str:
        self.assertTrue(os.path.exists(path), f'{os.path.relpath(path, ROOT)} does not exist')
        return path

    def engine(self) -> str:
        """A real engine for this system: RETOPRO_TEST_ENGINE, the one of the addon under test, or the installed one."""
        path = harness.engine_binary('organic') or os.path.join(ROOT, 'addon', 'retopro',
                                                                *PLATFORMS[HERE][0].split('/'))
        self.assertTrue(os.path.isfile(path), 'no engine for this system: tools/build-engine.sh build --install')
        return path

    def hard_engine(self) -> str:
        """The real hard-surface engine for this system, which every package needs beside the organic one."""
        path = harness.engine_binary('hard') or os.path.join(ROOT, 'addon', 'retopro', *HARD[HERE].split('/'))
        self.assertTrue(os.path.isfile(path),
                        'no hard-surface engine for this system: tools/build-engine.sh build --install')
        return path

    # -- running --

    def run_command(self, argv: list[str], *, cwd: str, profile: str, **env) -> Run:
        """Run a child with a profile of its own. BLENDER_USER_* still point at the profile of this test run, so a
        Blender that is started without blender-isolated.sh would be noticed and could not reach the user's files."""
        full = {k: v for k, v in os.environ.items() if not k.startswith(('RETOPRO_ENGINE', 'RETOPRO_FAKE'))}
        full.update(RETOPRO_BLENDER_PROFILE=profile, BLENDER=bpy.app.binary_path)
        full.update(env)
        full = {k: v for k, v in full.items() if v is not None}
        try:
            done = subprocess.run(argv, cwd=cwd, env=full, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, timeout=300)
        except subprocess.TimeoutExpired:
            self.fail(f'{argv} did not end within 300 s')
        return Run(code=done.returncode, text=done.stdout.decode('utf-8', 'replace'))

    def blender(self, *args: str, profile: str, cwd: str = ROOT) -> Run:
        return self.run_command(['/bin/sh', ISOLATED, *args], cwd=cwd, profile=profile)

    def run_tool(self, *args: str, root: str = ROOT, out: str = '', profile: str = '', **env) -> Run:
        """tools/build_extension.py of the checkout `root`. -S hides site-packages, so only the standard library is left."""
        tool = self.existing(os.path.join(root, 'tools', 'build_extension.py'))
        run = self.run_command([harness.python_executable(), '-B', '-S', tool, *args], cwd=root,
                               profile=profile or self.tmp('profile'), **env)
        run.out = out
        run.zips = sorted(os.path.join(out, n) for n in os.listdir(out) if n.endswith('.zip')) \
            if out and os.path.isdir(out) else []
        return run

    def assert_built(self, run: Run, name: str) -> str:
        self.assertEqual(run.code, 0, f'the build failed:\n{run.text}')
        self.assertEqual([os.path.basename(z) for z in run.zips], [name], run.text)
        return run.zips[0]

    def assert_refused(self, run: Run, *mentions: str) -> None:
        """A failure that a person can read: exit code, a message that names the problem, no traceback, no zip."""
        self.assertNotEqual(run.code, 0, f'the build must fail:\n{run.text}')
        self.assertNotIn('Traceback', run.text)
        self.assertEqual(run.zips, [], 'a failed build must not leave a zip')
        for mention in mentions:
            self.assertRegex(run.text, f'(?i){mention}', 'the message must name what is wrong')

    # -- a small copy of the repository --

    def checkout(self) -> str:
        """Tools, addon and guide in a temporary folder, with placeholders for everything A8 has yet to write."""
        self.existing(TOOL)
        root = tempfile.mkdtemp(prefix='checkout ', dir=self.tmp())
        os.mkdir(os.path.join(root, 'tools'))
        for name in os.listdir(os.path.join(ROOT, 'tools')):
            if name.endswith(('.py', '.sh')):
                shutil.copy2(os.path.join(ROOT, 'tools', name), os.path.join(root, 'tools', name))
        addon = os.path.join(root, 'addon', 'retopro')
        shutil.copytree(assets.addon_dir(), addon, ignore=shutil.ignore_patterns('bin', '__pycache__', '.DS_Store'))
        for name in ('LICENSE', 'THIRD_PARTY_NOTICES.txt'):
            if not os.path.isfile(os.path.join(addon, name)):
                write(os.path.join(addon, name), f'placeholder for {name}\n')
        for name in () if os.path.isdir(os.path.join(addon, 'licenses')) else COMPONENTS:
            write(os.path.join(addon, 'licenses', f'{name}.txt'), f'placeholder for {name}\n')
        write(os.path.join(root, 'docs', 'USER_GUIDE.md'), '# RetoPro guide of this checkout\n\nCaf\u00e9\n')
        for name in ('README.md', 'LICENSE'):
            source = os.path.join(ROOT, name)
            write(os.path.join(root, name), read(source) if os.path.isfile(source) else 'placeholder\n')
        os.mkdir(os.path.join(root, 'out'))
        return root

    def build(self, root: str, platform: str = HERE, *extra: str, engine: str = '', out: str = '', **env) -> Run:
        """Build in a checkout. The engine is a dummy: packing must not depend on being able to run it. The
        hard-surface engine is a second dummy next to it, where the tool looks for it when it is not named."""
        out = out or os.path.join(root, 'out')
        own = not engine
        engine = engine or write(os.path.join(root, 'built', os.path.basename(PLATFORMS[platform][0])),
                                 dummy_engine(platform))
        hard = os.path.join(os.path.dirname(engine), os.path.basename(HARD[platform]))
        if own or (os.path.isfile(engine) and not os.path.exists(hard)):
            write(hard, dummy_hard_engine(platform))
        return self.run_tool('--platform', platform, '--engine', engine, '--out', out, *extra, root=root, out=out,
                             **env)

    def zip_name(self, addon: str, platform: str) -> str:
        with open(os.path.join(addon, 'blender_manifest.toml'), 'rb') as fh:
            return f'retopro-{tomllib.load(fh)["version"]}-{platform}.zip'

    def edit_manifest(self, addon: str, pattern: str, replacement: str) -> None:
        path = os.path.join(addon, 'blender_manifest.toml')
        text, count = re.subn(pattern, replacement, read(path), count=1, flags=re.M)
        self.assertEqual(count, 1, f'the manifest has no line {pattern}')
        write(path, text)

    def files_in(self, path: str) -> dict[str, bytes]:
        """Path inside the package -> content. A folder around everything is accepted and removed."""
        with zipfile.ZipFile(path) as archive:
            self.assertIsNone(archive.testzip(), 'the zip is damaged')
            files = {i.filename: archive.read(i) for i in archive.infolist() if not i.is_dir()}
        manifest = [n for n in files if n.rpartition('/')[2] == 'blender_manifest.toml']
        self.assertEqual(len(manifest), 1, 'a package has exactly one manifest')
        prefix = manifest[0].removesuffix('blender_manifest.toml')
        self.assertEqual([n for n in files if not n.startswith(prefix)], [], 'files outside the package folder')
        return {n.removeprefix(prefix): data for n, data in files.items()}

    # -- the release --

    def release(self) -> tuple[str, dict[str, bytes]]:
        """The zip for this system from the real files, and its content. Built once."""
        if 'release' not in _shared:
            self.existing(TOOL)
            folder = shared_folder()
            out, addon = os.path.join(folder, 'out'), os.path.join(folder, 'addon', 'retopro')
            os.mkdir(out)
            shutil.copytree(assets.addon_dir(), addon,
                            ignore=shutil.ignore_patterns('bin', '__pycache__', '.DS_Store'))
            run = self.run_tool('--platform', HERE, '--engine', self.engine(), '--engine-hard', self.hard_engine(),
                                '--out', out, '--addon', addon, out=out, profile=os.path.join(folder, 'profile'))
            _shared['release'] = run, self.zip_name(addon, HERE)
        path = self.assert_built(*_shared['release'])
        return path, self.files_in(path)

    def installed(self) -> dict:
        """What a second Blender finds after the release was installed into its empty profile. Done once."""
        path, _files = self.release()
        if 'installed' not in _shared:
            folder = shared_folder()
            profile = os.path.join(folder, 'profile')
            script = write(os.path.join(folder, 'probe.py'), PROBE)
            # The exit code says nothing: the installer returns 0 on failure (extension-arch.md).
            install = self.blender('--command', 'extension', 'install-file', '-r', 'user_default', '-e', path,
                                   profile=profile)
            probe = self.blender('--python-exit-code', '1', '--python', script, '--', assets.TESTS,
                                 ','.join(OPERATORS), profile=profile)
            line = next((x for x in probe.text.splitlines() if x.startswith('PROBE ')), 'PROBE null')
            _shared['installed'] = json.loads(line[6:]), profile, f'{install.text}\n{probe.text}'
        result, _profile, text = _shared['installed']
        self.assertIsNotNone(result, f'the second Blender gave no answer:\n{text}')
        self.assertNotIn('exception', result, result.get('exception'))
        self.assertTrue(result['enabled'], f'the installed extension cannot be enabled:\n{text}')
        self.assertEqual(result['errors'], [])
        return result


class Manifest(PackagingTest):
    def manifest(self) -> dict:
        with open(os.path.join(assets.addon_dir(), 'blender_manifest.toml'), 'rb') as fh:
            return tomllib.load(fh)

    def test_identity(self):
        """PLAN header (Blender 5.3+), ARCHITECTURE 12.2 (package name `retopro`): what the extension says it is."""
        manifest = self.manifest()
        self.assertEqual((manifest['id'], manifest['name'], manifest['type']), ('retopro', 'RetoPro', 'add-on'))
        self.assertRegex(manifest['version'], r'^\d+\.\d+\.\d+$')
        self.assertRegex(manifest['blender_version_min'], r'^\d+\.\d+\.\d+$')
        self.assertGreaterEqual([int(n) for n in manifest['blender_version_min'].split('.')], [5, 3, 0])

    def test_licence(self):
        """PLAN section 1, ARCHITECTURE 13 A8: the manifest lists only SPDX:GPL-3.0-or-later."""
        self.assertEqual(self.manifest()['license'], ['SPDX:GPL-3.0-or-later'])

    def test_copyright_format(self):
        """license-audit section 5: copyright entries are "YEAR Name" or "YEAR-YEAR Name"."""
        entries = self.manifest()['copyright']
        self.assertTrue(entries)
        for entry in entries:
            self.assertRegex(entry, r'^\d{4}(-\d{4})? \S')

    def test_text_lengths(self):
        """ARCHITECTURE 13 A8, Verify: tagline and permission text are at most 64 characters."""
        manifest = self.manifest()
        self.assertTrue(manifest['tagline'].strip())
        self.assertLessEqual(len(manifest['tagline']), 64)
        self.assertIn('files', manifest['permissions'], 'RetoPro reads and writes files')
        for name, text in manifest['permissions'].items():
            with self.subTest(permission=name):
                self.assertTrue(text.strip())
                self.assertLessEqual(len(text), 64)


class Preferences(PackagingTest):
    def draw(self) -> list[harness.Drawn]:
        log: list = []
        cls = type(bpy.context.preferences.addons[assets.PACKAGE].preferences)
        cls.draw(harness._PanelSelf(cls, harness.FakeLayout(log)), self.ctx)
        return harness.collect(log)

    def check(self) -> None:
        try:
            bpy.ops.retopro.engine_check()
        except RuntimeError as ex:             # an error report; what must not come is a traceback
            self.assertNotIn('Traceback', str(ex))

    def test_no_settings(self):
        """ARCHITECTURE 6.11: AddonPreferences with no settings."""
        rna = bpy.context.preferences.addons[assets.PACKAGE].preferences.bl_rna
        self.assertEqual({p.identifier for p in rna.properties} - {'rna_type', 'bl_idname'}, set())

    def test_platform_and_engine(self):
        """ARCHITECTURE 6.11: platform, engine version and status, and a Check button (`retopro.engine_check`)."""
        self.use_fake_engine('ok')
        self.check()
        drawn = self.draw()
        text = harness.screen_text(drawn)
        self.assertIn(addon_module('core.engine_client').platform_dir(), text)
        self.assertIn(addon_module('core.engine_client').engine_info()['version'], text)
        self.assertEqual([d.enabled for d in drawn if d.what == 'retopro.engine_check'], [True])

    def test_check_button_shows_a_bad_engine(self):
        """ARCHITECTURE 6.7 and 6.11: Check asks the engine again; the panel then shows the new status."""
        client = addon_module('core.engine_client')
        self.use_fake_engine('ok')
        good = harness.screen_text(self.draw())
        os.environ['RETOPRO_FAKE_MODE'] = 'old_protocol'     # undone by the harness
        self.assertEqual(harness.screen_text(self.draw()), good, 'draw uses the cached status only')
        self.check()
        self.assertEqual(client.engine_status()[0], 'MISMATCH')
        self.assertNotEqual(harness.screen_text(self.draw()), good)

    def test_documents(self):
        """ARCHITECTURE 6.11: two buttons open the notices and the guide in the addon folder through wm.path_open; one
        whose file is missing is disabled and says "Not in this build"."""
        buttons = [d for d in self.draw() if d.what == 'wm.path_open']
        self.assertEqual(len(buttons), 2)
        folder = os.path.realpath(assets.addon_dir())
        for button, name in zip(buttons, ('THIRD_PARTY_NOTICES.txt', 'USER_GUIDE.txt')):
            path = os.path.join(folder, name)
            with self.subTest(document=name):
                self.assertEqual(button.enabled, os.path.isfile(path))
                if button.enabled:
                    self.assertEqual(os.path.realpath(button.props['filepath']), path)
                else:
                    self.assertEqual(button.text, 'Not in this build')

    def test_preferences_untouched(self):
        """PLAN section 6: Blender's preferences are never modified, neither by looking at ours nor by Check."""
        self.use_fake_engine('ok')
        with self.assert_preferences_untouched():
            self.draw()
            self.check()
            self.draw()


class LegalFiles(PackagingTest):
    def legal(self, name: str) -> str:
        return self.existing(os.path.join(assets.addon_dir(), name))

    def notices(self) -> str:
        return read(self.legal('THIRD_PARTY_NOTICES.txt'))

    def assert_gpl3(self, path: str) -> None:
        text = words(read(self.existing(path)))
        for part in ('GNU GENERAL PUBLIC LICENSE Version 3, 29 June 2007', '0. Definitions.', '1. Source Code.',
                     '6. Conveying Non-Source Forms.', '15. Disclaimer of Warranty.',
                     '17. Interpretation of Sections 15 and 16.', 'END OF TERMS AND CONDITIONS'):
            self.assertIn(words(part), text, f'{path} is not the full GPL 3 text')
        self.assertGreater(len(text), 30000, f'{path} is shorter than the GPL 3 text')

    def test_gpl_in_addon(self):
        """license-audit section 7: LICENSE is the full GPL-3.0 text."""
        self.assert_gpl3(os.path.join(assets.addon_dir(), 'LICENSE'))

    def test_gpl_in_repository(self):
        """PLAN section 1 and ARCHITECTURE 3.2: the repository has the GPL text as LICENSE too."""
        self.assert_gpl3(os.path.join(ROOT, 'LICENSE'))

    def test_one_licence_file_per_component(self):
        """ARCHITECTURE 13 A8, Verify: one file in licenses/ for each vendored component."""
        # AMBIGUOUS: license-audit section 7 asks for two files named after licences (MPL-2.0.txt, Apache-2.0.txt),
        # ARCHITECTURE, which wins, for one per component without naming them. So a file is recognised by its text,
        # the one that upstream ships, and not by its name.
        folder = self.legal('licenses')
        texts = {name: words(read(os.path.join(folder, name))) for name in os.listdir(folder)
                 if not name.startswith('.')}
        owner: dict[str, str] = {}
        for component, source in COMPONENTS.items():
            with self.subTest(component=component):
                wanted = words(read(self.existing(os.path.join(ROOT, source))))
                found = [n for n, text in texts.items() if wanted in text and n not in owner]
                self.assertTrue(found, f'no file in licenses/ has the text of {source}')
                owner[found[0]] = component

    def test_notices_of_the_audit(self):
        """license-audit section 8: every notice copied from the tree is in THIRD_PARTY_NOTICES.txt."""
        text = words(self.notices())
        wanted = audit_notices()
        self.assertEqual(len(wanted), 12, 'the audit lists twelve notices: the ten of the study, and the two for '
                                          'AlignedBox.h and PNPOLY that were found later')
        for title, paragraphs in wanted.items():
            with self.subTest(notice=title):
                self.assertTrue(paragraphs)
                self.assertEqual([p for p in paragraphs if p not in text], [])

    def test_eigen_source(self):
        """ARCHITECTURE 13 A8, license-audit section 8: the notices say where Eigen's source is (MPL-2.0, 3.2)."""
        text = self.notices()
        for part in ('Eigen 5.0.1', 'MPL-2.0', 'https://gitlab.com/libeigen/eigen'):
            self.assertIn(part, text)

    def test_tbb_version(self):
        """ARCHITECTURE 13 A8: the TBB notice is for oneTBB 2023.3.0 under Apache-2.0, not for the old TBB."""
        text = self.notices()
        self.assertRegex(text, r'oneTBB\W+(version\s+)?2023\.3\.0')
        self.assertRegex(text, r'(?s)oneTBB.{0,300}Apache|Apache.{0,300}oneTBB')
        self.assertNotIn('2005-2016', text, 'these years belong to the TBB of the audit, which is not shipped')

    def test_no_stale_acknowledgements(self):
        """ARCHITECTURE 13 A8, license-audit section 6: ACKNOWLEDGEMENTS.html names GPL parts we do not have."""
        found = [n for n in snapshot(assets.addon_dir()) if 'acknowledgements' in n.lower()]
        self.assertEqual(found, [])


class Documents(PackagingTest):
    LIMITS = {
        'not an anatomy generator': r'(?i)anatom',
        'loops need a radius of 3 to 4 quads': r'(?i)\b(3|three) ?(to|or|-|\u2013) ?(4|four)\b[^.]{0,40}quads?|'
                                               r'quads?[^.]{0,40}\b(3|three) ?(to|or|-|\u2013) ?(4|four)\b',
        'coarser density is experimental': r'(?i)coarser.{0,200}experimental|experimental.{0,200}coarser',
        'macOS builds may be unsigned': r'(?i)macos.{0,400}(signed|signing|notari[sz])|'
                                        r'(signed|signing|notari[sz]).{0,400}macos',
    }

    def assert_limits(self, text: str) -> None:
        for limit, pattern in self.LIMITS.items():
            with self.subTest(limit=limit):
                self.assertRegex(flat(text), pattern)

    def test_guide_limits(self):
        """ARCHITECTURE 13 A8, PLAN section 2: the user guide is honest about the known limits."""
        self.assert_limits(read(self.existing(GUIDE)))

    def test_readme_limits(self):
        """ARCHITECTURE 13 A8, PLAN section 2: so is the README."""
        # AMBIGUOUS: "README and user guide for artists, honest about the limits": read as both of them, because many
        # people only see the README.
        self.assert_limits(read(self.existing(README)))

    def test_guide_engine_blocked(self):
        """ARCHITECTURE 9.2 and 13 A8: the message of a blocked engine points to the section "Engine blocked"."""
        found = [body for title, body in sections(read(self.existing(GUIDE))) if 'Engine blocked' in title]
        self.assertEqual(len(found), 1, 'one section with this title')
        body = flat(found[0])
        for part in ('Gatekeeper', 'SmartScreen', 'Try Again'):
            self.assertIn(part, body)
        self.assertRegex(body, r'(?i)\ballow', 'it has to say how the engine is allowed')

    def test_guide_rings_in_two_halves(self):
        """ARCHITECTURE 7.2 and 13 A8: one section explains how to draw rings around limbs in two halves."""
        found = [title for title, body in sections(read(self.existing(GUIDE)))
                 if re.search(r'(?i)\bhal(f|ves)\b', title + body) and re.search(r'(?i)\blimbs?\b', title + body)
                 and re.search(r'(?i)\brings?\b', title + body) and re.search(r'(?i)\bview\b', title + body)]
        self.assertTrue(found)

    def test_guide_covers_every_screen(self):
        """PLAN section 3: the guide explains the six screens and the four markers."""
        text = flat(read(self.existing(GUIDE)))
        titles = ' | '.join(title for title, _body in sections(read(GUIDE)))
        for screen in ('Source', 'Guides', 'Generate', 'UV', 'Bake', 'Done'):
            with self.subTest(screen=screen):
                self.assertIn(screen, titles)
        for word in ('Flow', 'Loop', 'Density', 'Seam', 'Organic', 'Hard Surface', 'Auto Unwrap', 'Use My UVs',
                     'Start Over', 'Esc'):
            with self.subTest(word=word):
                self.assertIn(word, text)

    def test_readme_basics(self):
        """PLAN section 1 (public release): what it needs, how to install the zip, and the licence."""
        text = flat(read(self.existing(README)))
        for pattern in (r'Blender 5\.3', r'(?i)\binstall', r'(?i)\.zip|\bzip\b', r'GPL|General Public License',
                        'AutoRemesher'):
            with self.subTest(pattern=pattern):
                self.assertRegex(text, pattern)

    def test_untested_platforms(self):
        """PLAN sections 2 and 6: Windows and Linux have not been run, and one of the two documents says so."""
        text = flat(read(self.existing(README)) + '\n' + read(self.existing(GUIDE)))
        self.assertRegex(text, r'(?i)(windows|linux)[^.]{0,200}(untested|not (yet )?(been )?(tested|run|tried))|'
                               r'(untested|not (yet )?(been )?(tested|run|tried))[^.]{0,200}(windows|linux)|'
                               r'tested only (on|with) macos|only (been )?tested (on|with) macos')


class ToolCommandLine(PackagingTest):
    def test_documented_options(self):
        """ARCHITECTURE 13 A8: --platform, --engine, --out, --addon, --blender; runs on the standard library alone.
        ARCHITECTURE 3.5: --engine-hard for the second engine."""
        run = self.run_tool('--help')
        self.assertEqual(run.code, 0, run.text)
        for option in ('--platform', '--engine', '--engine-hard', '--out', '--addon', '--blender', *PLATFORMS):
            self.assertIn(option, run.text)

    def test_header_and_imports(self):
        """ARCHITECTURE 1 rules 8 and 9, 13 A8: SPDX line first; standard library only."""
        text = read(self.existing(TOOL))
        lines = [line for line in text.splitlines() if not line.startswith('#!')]
        self.assertEqual(lines[0], '# SPDX-License-Identifier: GPL-3.0-or-later')
        used = set()
        for node in ast.walk(ast.parse(text)):
            if isinstance(node, ast.Import):
                used |= {alias.name.partition('.')[0] for alias in node.names}
            elif isinstance(node, ast.ImportFrom) and not node.level:
                used.add(node.module.partition('.')[0])
        self.assertEqual(sorted(used - set(sys.stdlib_module_names)), [])

    def test_missing_arguments(self):
        """ARCHITECTURE 13 A8: platform, engine and output folder are required."""
        root = self.checkout()
        out = os.path.join(root, 'out')
        engine = write(os.path.join(root, 'built', 'retopro-engine'), dummy_engine(HERE))
        given = {'--platform': HERE, '--engine': engine, '--out': out}
        for option in given:
            with self.subTest(missing=option):
                rest = [part for pair in given.items() if pair[0] != option for part in pair]
                self.assert_refused(self.run_tool(*rest, root=root, out=out), option)

    def test_unknown_platform(self):
        """ARCHITECTURE 13 A8: only macos, windows-x64 and linux-x64."""
        root = self.checkout()
        out = os.path.join(root, 'out')
        engine = write(os.path.join(root, 'built', 'retopro-engine'), dummy_engine(HERE))
        self.assert_refused(self.run_tool('--platform', 'beos', '--engine', engine, '--out', out, root=root, out=out),
                            'beos')

    def test_missing_engine_file(self):
        """ARCHITECTURE 1 rule 8: an engine path that does not exist gives a clear message."""
        root = self.checkout()
        self.assert_refused(self.build(root, engine=os.path.join(root, 'nowhere', 'retopro-engine')), 'nowhere')

    def test_missing_addon_folder(self):
        """ARCHITECTURE 1 rule 8: so does an addon folder that does not exist."""
        root = self.checkout()
        self.assert_refused(self.build(root, HERE, '--addon', os.path.join(root, 'nothing', 'retopro')), 'nothing')

    def test_missing_legal_files(self):
        """ARCHITECTURE 13 A8: fails when LICENSE, THIRD_PARTY_NOTICES.txt or licenses/ is missing."""
        for name in LEGAL:
            with self.subTest(missing=name):
                root = self.checkout()
                path = os.path.join(root, 'addon', 'retopro', name)
                shutil.rmtree(path) if os.path.isdir(path) else os.remove(path)
                self.assert_refused(self.build(root), re.escape(name))

    def test_missing_guide(self):
        """ARCHITECTURE 13 A8: fails when the user guide is missing."""
        root = self.checkout()
        os.remove(os.path.join(root, 'docs', 'USER_GUIDE.md'))
        self.assert_refused(self.build(root), 'user.?guide')

    def test_invalid_manifest(self):
        """ARCHITECTURE 13 A8: runs `extension validate`; a tagline of 65 characters is refused there."""
        root = self.checkout()
        self.edit_manifest(os.path.join(root, 'addon', 'retopro'), r'^tagline *=.*$', f'tagline = "{"x" * 65}"')
        self.assert_refused(self.build(root), 'tagline')

    def test_runs_blender_isolated(self):
        """ARCHITECTURE 1 rule 3, 13 A8: `extension validate` and `extension build` run through blender-isolated.sh,
        with the Blender of --blender and never with the user's profile."""
        root = self.checkout()
        log = os.path.join(root, 'log.txt')
        wrapper = write(os.path.join(root, 'my-blender'),
                        '#!/bin/sh\nfor v in RESOURCES CONFIG SCRIPTS EXTENSIONS; do\n'
                        f'  eval "echo \\"PATH \\$BLENDER_USER_$v\\"" >> "{log}"\ndone\n'
                        f'echo "ARGS $*" >> "{log}"\nexec "{bpy.app.binary_path}" "$@"\n')
        os.chmod(wrapper, 0o755)
        self.assert_built(self.build(root, HERE, '--blender', wrapper),
                          self.zip_name(os.path.join(root, 'addon', 'retopro'), HERE))
        self.assertTrue(os.path.isfile(log), 'the Blender of --blender was not used')
        lines = read(log).splitlines()
        calls = [line for line in lines if line.startswith('ARGS ')]
        for command in ('extension validate', 'extension build'):
            self.assertTrue(any(command in call for call in calls), f'{command} was not run: {calls}')
        for call in calls:
            self.assertIn('--factory-startup', call)
        # AMBIGUOUS: the documents do not say which profile the tool uses. Either RETOPRO_BLENDER_PROFILE or one of its
        # own is fine, but not the one it was started with: then the script was not used and it could be the user's.
        started_with = {os.environ.get('BLENDER_USER_' + n) for n in ('RESOURCES', 'CONFIG', 'SCRIPTS', 'EXTENSIONS')}
        for line in lines:
            if line.startswith('PATH '):
                self.assertTrue(line[5:], 'BLENDER_USER_* was not set')
                self.assertNotIn(line[5:], started_with, 'not through blender-isolated.sh')
                self.assertNotIn('Application Support/Blender', line)
                self.assertNotIn(os.path.expanduser('~/.config/blender'), line)

    def test_without_blender(self):
        """ARCHITECTURE 13 A8 and E4: Blender's checks run "when it is available"; CI may have no Blender."""
        # AMBIGUOUS: the documents do not say what "it" is (the script or Blender) nor what happens otherwise. Read as:
        # without the script the zip is made all the same, because E4 calls the tool per platform and uploads the zips.
        # A Blender that was named but does not exist is another matter: refusing that is fine, and not tested.
        root = self.checkout()
        os.remove(os.path.join(root, 'tools', 'blender-isolated.sh'))
        run = self.build(root, BLENDER=None)
        self.assertNotIn('Traceback', run.text)
        path = self.assert_built(run, self.zip_name(os.path.join(root, 'addon', 'retopro'), HERE))
        files = self.files_in(path)
        for name in ('__init__.py', 'LICENSE', 'THIRD_PARTY_NOTICES.txt', 'USER_GUIDE.txt', PLATFORMS[HERE][0],
                     HARD[HERE]):
            self.assertIn(name, files)


class ToolOutput(PackagingTest):
    def test_every_platform(self):
        """ARCHITECTURE 3.5 and 13 A8: zip name, one engine folder with the two given engines, `platforms`, no other
        change to the manifest."""
        root = self.checkout()
        addon = os.path.join(root, 'addon', 'retopro')
        for platform, (engine, names) in PLATFORMS.items():
            with self.subTest(platform=platform):
                out = os.path.join(root, 'out-' + platform)
                os.mkdir(out)
                files = self.files_in(self.assert_built(self.build(root, platform, out=out),
                                                        self.zip_name(addon, platform)))
                self.assertEqual({n: d for n, d in files.items() if n.startswith('bin/')},
                                 {engine: dummy_engine(platform), HARD[platform]: dummy_hard_engine(platform)})
                built = tomllib.loads(files['blender_manifest.toml'].decode())
                self.assertEqual(sorted(built.pop('platforms')), names)
                with open(os.path.join(addon, 'blender_manifest.toml'), 'rb') as fh:
                    source = tomllib.load(fh)
                source.pop('platforms', None)
                self.assertEqual(built, source)

    def test_version_comes_from_the_manifest(self):
        """ARCHITECTURE 13 A8: the name is retopro-<version>-<platform>.zip; --addon is by default addon/retopro."""
        root = self.checkout()
        self.edit_manifest(os.path.join(root, 'addon', 'retopro'), r'^version *=.*$', 'version = "7.8.9"')
        path = self.assert_built(self.build(root), f'retopro-7.8.9-{HERE}.zip')
        self.assertEqual(tomllib.loads(self.files_in(path)['blender_manifest.toml'].decode())['version'], '7.8.9')

    def test_addon_option(self):
        """ARCHITECTURE 13 A8: --addon DIR is packed instead of addon/retopro."""
        root = self.checkout()
        other = os.path.join(root, 'elsewhere', 'retopro')
        shutil.copytree(os.path.join(root, 'addon', 'retopro'), other)
        write(os.path.join(other, 'core', 'marker_of_the_other.py'), '# here\n')
        path = self.assert_built(self.build(root, HERE, '--addon', other), self.zip_name(other, HERE))
        self.assertIn('core/marker_of_the_other.py', self.files_in(path))

    def test_guide_is_copied(self):
        """ARCHITECTURE 6.11 and 13 A8: docs/USER_GUIDE.md becomes USER_GUIDE.txt in the package."""
        root = self.checkout()
        path = self.assert_built(self.build(root), self.zip_name(os.path.join(root, 'addon', 'retopro'), HERE))
        self.assertEqual(self.files_in(path)['USER_GUIDE.txt'].decode().splitlines(),
                         read(os.path.join(root, 'docs', 'USER_GUIDE.md')).splitlines())

    def test_leaves_out(self):
        """ARCHITECTURE 13 A8: no tests, caches or other platforms' binaries; an old engine is replaced."""
        root = self.checkout()
        addon = os.path.join(root, 'addon', 'retopro')
        for name in ('bin/macos/retopro-engine', 'bin/windows-x64/retopro-engine.exe', 'bin/linux-x64/retopro-engine',
                     *HARD.values()):
            write(os.path.join(addon, name), b'old engine')
        for name in ('tests/test_x.py', '__pycache__/__init__.cpython-313.pyc', 'core/__pycache__/x.cpython-313.pyc',
                     '.DS_Store', 'core/.DS_Store'):
            write(os.path.join(addon, name), b'junk')
        files = self.files_in(self.assert_built(self.build(root), self.zip_name(addon, HERE)))
        self.assertEqual({n: d for n, d in files.items() if n.startswith('bin/')},
                         {PLATFORMS[HERE][0]: dummy_engine(HERE), HARD[HERE]: dummy_hard_engine(HERE)})
        self.assertEqual([n for n in files if re.search(r'(^|/)(tests|__pycache__)/|\.pyc$|\.DS_Store$', n)], [])

    def test_source_folder_untouched(self):
        """ARCHITECTURE 13 A8: the tool works on a staging copy; addon, guide and engine stay as they are, also when
        `bin` is the link that run-tests.sh --own makes (12.1)."""
        root = self.checkout()
        addon = os.path.join(root, 'addon', 'retopro')
        real = os.path.join(root, 'live-bin')
        write(os.path.join(real, HERE, os.path.basename(PLATFORMS[HERE][0])), b'installed engine')
        os.symlink(real, os.path.join(addon, 'bin'), target_is_directory=True)
        new = write(os.path.join(root, 'built', os.path.basename(PLATFORMS[HERE][0])), dummy_engine(HERE) + b' new')
        self.build(root, engine=new)
        before = {part: snapshot(os.path.join(root, part)) for part in ('addon', 'docs', 'live-bin', 'built', 'tools')}
        run = self.build(root, engine=new)
        # AMBIGUOUS: this was the second build into the same folder. Nothing says that it may, but releases are rebuilt.
        files = self.files_in(self.assert_built(run, self.zip_name(addon, HERE)))
        self.assertTrue(files[PLATFORMS[HERE][0]].endswith(b' new'), 'the installed engine was packed')
        self.assertEqual({part: snapshot(os.path.join(root, part)) for part in before}, before)
        self.assertNotIn('retopro/USER_GUIDE.txt', before['addon'], 'the guide belongs in the staging folder only')
        self.assertEqual(before['live-bin'], {f'{HERE}/{os.path.basename(PLATFORMS[HERE][0])}':
                                              hashlib.sha256(b'installed engine').hexdigest()})

    def test_new_output_folder(self):
        """ARCHITECTURE 13 A8, --out DIR."""
        # AMBIGUOUS: nothing says that the folder may be missing. `dist/` is ignored by git (3.2), so a clean checkout
        # has none, and the tool is expected to create it.
        root = self.checkout()
        out = os.path.join(root, 'dist', 'macos build')
        self.assert_built(self.build(root, out=out), self.zip_name(os.path.join(root, 'addon', 'retopro'), HERE))


class Release(PackagingTest):
    def test_content(self):
        """ARCHITECTURE 13 A8, Verify and Done; PLAN section 6: what the zip of the real files holds."""
        _path, files = self.release()
        for name in ('__init__.py', 'blender_manifest.toml', 'LICENSE', 'THIRD_PARTY_NOTICES.txt', 'USER_GUIDE.txt'):
            self.assertIn(name, files)
            self.assertTrue(files[name].strip(), f'{name} is empty')
        self.assertGreaterEqual(len([n for n in files if n.startswith('licenses/')]), len(COMPONENTS))
        self.assertEqual({n.split('/')[1] for n in files if n.startswith('bin/')}, {HERE})
        unwanted = r'(?i)(^|/)(tests|__pycache__|\.git)/|\.pyc$|\.DS_Store$|acknowledgements|\.blend1?$'
        self.assertEqual([n for n in files if re.search(unwanted, n)], [])

    def test_all_modules_are_packed(self):
        """ARCHITECTURE 13 A8: the addon is copied; no Python file of it is lost."""
        _path, files = self.release()
        source = {n for n in snapshot(assets.addon_dir())
                  if n.endswith('.py') and not re.search(r'(^|/)(tests|__pycache__|bin)/', n)}
        self.assertEqual(source - set(files), set())

    def test_engine_is_the_given_one(self):
        """ARCHITECTURE 3.5: the engine lies where the addon looks for it."""
        _path, files = self.release()
        with open(self.engine(), 'rb') as fh:
            self.assertTrue(files[PLATFORMS[HERE][0]] == fh.read(), 'another engine was packed')
        with open(self.hard_engine(), 'rb') as fh:
            self.assertTrue(files[HARD[HERE]] == fh.read(), 'another hard-surface engine was packed')

    def test_legal_files_are_the_real_ones(self):
        """license-audit section 7: the legal files are shipped unchanged, and the guide is docs/USER_GUIDE.md."""
        _path, files = self.release()
        source = snapshot(assets.addon_dir())
        legal = {n: h for n, h in source.items() if n in LEGAL or n.startswith('licenses/') and '/.' not in n}
        self.assertEqual({n: hashlib.sha256(files.get(n, b'')).hexdigest() for n in legal}, legal)
        self.assertEqual(files['USER_GUIDE.txt'].decode().splitlines(), read(GUIDE).splitlines())

    def test_validates(self):
        """PLAN section 6: the extension zip validates, asked independently of the tool."""
        path, _files = self.release()
        run = self.blender('--command', 'extension', 'validate', path, profile=self.tmp('profile'))
        self.assertEqual(run.code, 0, run.text)
        self.assertNotIn('ERROR', run.text)

    def test_installs(self):
        """ARCHITECTURE 13 A8, Verify: installs into an isolated profile. The operators prove it, because the installer
        returns 0 on failure."""
        result = self.installed()
        self.assertEqual(result['missing_operators'], [])
        profile = os.path.realpath(_shared['installed'][1])
        self.assertTrue(result['folder'].startswith(profile + os.sep), result['folder'])

    def test_engine_starts_after_installation(self):
        """ARCHITECTURE 6.7 and 13 A8, Verify: probe_engine gives OK although the installer drops the executable bit."""
        result = self.installed()
        self.assertEqual(result['probe'][0], 'OK', result['probe'])
        self.assertTrue(result['available'])
        self.assertEqual((result['info']['tool'], result['info']['protocol']), ('retopro-engine', 1))
        self.assertEqual([os.path.realpath(p) for p in result['command']],
                         [os.path.join(result['folder'], *PLATFORMS[HERE][0].split('/'))])
        self.assertTrue(os.stat(result['command'][0]).st_mode & stat.S_IXUSR)

    def test_hard_engine_starts_after_installation(self):
        """ARCHITECTURE 3.5 and 6.7: the second engine of the package starts too, and it is the hard-surface one."""
        hard = self.installed()['hard']
        self.assertEqual(hard['probe'][0], 'OK', hard['probe'])
        self.assertTrue(hard['available'])
        self.assertEqual((hard['info'].get('core'), hard['info']['protocol']), ('hard', 1))
        self.assertEqual([os.path.realpath(p) for p in hard['command']],
                         [os.path.join(self.installed()['folder'], *HARD[HERE].split('/'))])
        self.assertTrue(os.stat(hard['command'][0]).st_mode & stat.S_IXUSR)

    def test_notices_reachable_after_installation(self):
        """ARCHITECTURE 6.11, license-audit section 7: end users reach notices and guide from the preferences."""
        result = self.installed()
        self.assertEqual([(enabled, os.path.basename(path)) for enabled, _text, path in result['buttons']],
                         [(True, 'THIRD_PARTY_NOTICES.txt'), (True, 'USER_GUIDE.txt')])
        for _enabled, _text, path in result['buttons']:
            self.assertEqual(os.path.dirname(os.path.realpath(path)), result['folder'])
            self.assertTrue(read(path).strip())
