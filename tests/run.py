# SPDX-License-Identifier: GPL-3.0-or-later
"""Test runner. Start it with tools/run-tests.sh, which gives Blender a fresh profile:

    tools/run-tests.sh [--own PATHS] SUITE [-k PATTERN] [--core organic|hard]

SUITE is unit, addon, engine, e2e, all, or one module such as addon/test_uv, addon/uv_spec or
engine/hard/test_core_guides. -k runs only tests whose name contains PATTERN (wildcards allowed). The exit code is 0
only when at least one test ran and none failed.

The engine suite runs once per guides core (PLAN section 1): `engine` is both halves, one after the other, and
`--core organic` or `--core hard` is one of them. See `core_environment` and `files_of`.
"""
from __future__ import annotations

import argparse
import contextlib
import glob
import importlib
import importlib.util
import os
import re
import sys
import traceback
import unittest

sys.dont_write_bytecode = True                 # many agents share this working tree
TESTS = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, TESTS)

SUITES = ('unit', 'addon', 'engine', 'e2e')
REPO = 'retopro_dev'
CORES = ('organic', 'hard')                    # the two guides cores; each has its own engine and core driver
ORGANIC_ONLY = ('test_core_guides',)           # tests/engine: the organic core's driver tests. The hard core's own
HARD = 'hard'                                  # ones are the files in tests/engine/hard/


def enable_addon() -> str:
    """Enable the addon under test without installing it. Returns '' or the reason why it failed.

    The repository only exists in this process. Never remove it with Blender's operators: that deletes the source."""
    import addon_utils
    import bpy

    import assets
    folder = assets.addon_dir()
    if os.path.basename(folder) != 'retopro' or not os.path.isfile(os.path.join(folder, '__init__.py')):
        return f'no addon in {folder}'
    prefs = bpy.context.preferences
    prefs.extensions.repos.new(name='RetoPro tests', module=REPO, custom_directory=os.path.dirname(folder))
    errors = []

    def failed(ex):
        traceback.print_exception(ex)
        errors.append(f'{type(ex).__name__}: {ex}')
    module = addon_utils.enable(assets.PACKAGE, default_set=True, handle_error=failed)
    prefs.is_dirty = False                     # our own changes; assert_preferences_untouched looks at it
    if module is None or errors:
        return '; '.join(errors) or 'Blender refused to enable the addon'
    print(f'Addon under test: {folder}')
    return ''


def broken(name: str, text: str) -> unittest.TestSuite:
    """A suite with one failing test, so that a file that does not load counts as a failure."""
    def runTest(self):
        self.fail(text)
    return unittest.TestSuite([type(name, (unittest.TestCase,), {'runTest': runTest})()])


def load(path: str, loader: unittest.TestLoader) -> unittest.TestSuite:
    folder, name = os.path.dirname(path), os.path.splitext(os.path.basename(path))[0]
    if folder not in sys.path:
        sys.path.insert(1, folder)             # helpers next to the tests, such as engine/guide_metrics.py
    try:
        return loader.loadTestsFromModule(importlib.import_module(name))
    except Exception:                          # noqa: BLE001 - any error in a test file is a failed test
        return broken(name, 'The test file does not load:\n' + traceback.format_exc())


def load_for_core(path: str, core: str, loader: unittest.TestLoader) -> unittest.TestSuite:
    """An engine test file as the module `<core>.<name>`, loaded while the environment names that core's programs.

    Both halves load the wrapper and contract files, so each half needs its own copy of the module, and the name says
    in every result line which core it was: `test_version (hard.test_cli.CommandLine.test_version)`.
    tests/engine/hard/ has helpers with the names of those in tests/engine/ (`guide_metrics`, and `core_scenes`): while
    one of its files loads, the folder comes first on the path and those names are free; afterwards they are given back."""
    folder, name = os.path.dirname(path), os.path.splitext(os.path.basename(path))[0]
    shared = os.path.join(TESTS, 'engine')
    if shared not in sys.path:
        sys.path.insert(1, shared)
    own = [os.path.splitext(n)[0] for n in os.listdir(folder) if n.endswith('.py')] if folder != shared else []
    kept = {n: sys.modules.pop(n) for n in own if n in sys.modules}
    if own:
        sys.path.insert(0, folder)
    full = f'{core}.{name}'
    try:
        spec = importlib.util.spec_from_file_location(full, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[full] = module             # unittest looks here for setUpModule and tearDownModule
        spec.loader.exec_module(module)
        return loader.loadTestsFromModule(module)
    except Exception:                          # noqa: BLE001 - any error in a test file is a failed test
        sys.modules.pop(full, None)
        return broken(f'{core}_{name}', f'The test file does not load ({core} core):\n' + traceback.format_exc())
    finally:
        if own:
            sys.path.remove(folder)
            for n in own:
                sys.modules.pop(n, None)
            sys.modules.update(kept)


def needs_addon(path: str) -> bool:
    """The unit and engine suites load core modules on their own, so that a broken package cannot stop them."""
    suite, name = os.path.split(os.path.relpath(path, TESTS))
    return suite in ('addon', 'e2e') or name in ('test_harness.py', 'test_core.py')


def files_of(request: str, core: str = '') -> list[str]:
    """Test files for `unit` or `addon/test_uv`; an empty list when there are none.

    A whole suite is its `test_*.py` files, written by the owner of each package, and its `*_spec.py` files, written
    from the documents alone by somebody who did not know the code.

    The engine suite has a half per core. `core` picks it: the organic half is tests/engine/ as a whole; the hard half
    is tests/engine/ without the organic core's driver tests (ORGANIC_ONLY), plus tests/engine/hard/. Without `core`
    (one engine named by the caller, see `main`) it is tests/engine/ as a whole. `engine/hard/test_core_guides` names
    a file of the hard core, and so does `engine/test_core_guides` with `--core hard`: a module name is looked up in
    the files of the half."""
    request = request.removeprefix('tests/').removesuffix('.py').strip('/')
    suite, _, module = request.partition('/')
    folders = [suite]
    if suite == 'engine':
        if module == HARD or module.startswith(HARD + '/'):
            folders, module = ([] if core == 'organic' else [f'engine/{HARD}']), module[len(HARD) + 1:]
        elif core == HARD:
            folders.append(f'engine/{HARD}')
    if suite not in SUITES or '/' in module:
        raise SystemExit(f'Unknown suite {request!r}. Use {", ".join(SUITES)}, all, or for example addon/test_uv')
    patterns = (module,) if module else ('test_*', '*_spec')
    found = sorted({path for folder in folders for pattern in patterns
                    for path in glob.glob(os.path.join(TESTS, folder, pattern + '.py'))})
    if core == HARD:
        found = [path for path in found if os.path.dirname(path) != os.path.join(TESTS, 'engine')
                 or os.path.splitext(os.path.basename(path))[0] not in ORGANIC_ONLY]
    return found


def program(core: str, name: str) -> str:
    """File name of a core's engine or driver: retopro-engine, retopro-engine-hard, core_driver, core_driver-hard."""
    return name + ('-hard' if core == HARD else '') + ('.exe' if sys.platform == 'win32' else '')


def core_environment(core: str) -> dict[str, str]:
    """What the engine tests of one core find in the environment.

    RETOPRO_TEST_CORE is the core's name. RETOPRO_TEST_ENGINE is its installed engine and RETOPRO_TEST_DRIVER its
    driver in engine/build/default, when that has been built (without it the driver tests are skipped, and the half
    says so); `driver_problem` checks that the two belong together. A caller who sets one of the two names the programs
    under test: then neither is filled in."""
    values = {'RETOPRO_TEST_CORE': core}
    if not (os.environ.get('RETOPRO_TEST_ENGINE') or os.environ.get('RETOPRO_TEST_DRIVER')):
        import assets
        folder = {'darwin': 'macos', 'win32': 'windows-x64'}.get(sys.platform, 'linux-x64')
        values['RETOPRO_TEST_ENGINE'] = os.path.join(assets.addon_dir(), 'bin', folder, program(core, 'retopro-engine'))
        driver = os.path.join(os.path.dirname(TESTS), 'engine', 'build', 'default', program(core, 'core_driver'))
        if os.path.isfile(driver):
            values['RETOPRO_TEST_DRIVER'] = driver
    return values


def core_stamp(path: str) -> str:
    """Hash of the core sources that a program was built from (engine/cmake/core.cmake), '' for one without it."""
    try:
        with open(path, 'rb') as fh:
            found = re.search(rb'retopro-core-sources:([0-9a-f]{64})', fh.read())
    except OSError:
        return ''
    return found[1].decode() if found else ''


def driver_problem(core: str, values: dict[str, str]) -> str:
    """Why the driver that `core_environment` chose says nothing about the engine it chose, or ''.

    The rows on Flow, Loop and Density are measured with the driver. One that was built from other core sources than the
    installed engine can pass them while the engine that ships would not. Programs that the caller named are his affair."""
    engine, driver = values.get('RETOPRO_TEST_ENGINE'), values.get('RETOPRO_TEST_DRIVER')
    if not engine or not driver or not os.path.isfile(engine):
        return ''
    stamps = core_stamp(engine), core_stamp(driver)
    if not any(stamps):
        print(f'\nNOTE: the {core} engine and driver do not say which core sources they are from (built before that was\n'
              'recorded), so this run cannot tell whether they belong together. Build both again.')
        return ''
    if stamps[0] == stamps[1]:
        return ''
    text = [stamp[:12] or 'not recorded' for stamp in stamps]
    return (f'The {core} driver was built from other core sources than the installed engine, so its results say nothing '
            f'about that engine.\n  engine: {engine} ({text[0]})\n  driver: {driver} ({text[1]})\n'
            f'Build both: tools/build-engine.sh build --core {core} --install')


@contextlib.contextmanager
def environment(values: dict[str, str]):
    """The process environment with `values`, put back afterwards."""
    before = {name: os.environ.get(name) for name in values}
    os.environ.update(values)
    try:
        yield
    finally:
        for name, value in before.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


class Result(unittest.TextTestResult):
    passed = 0

    def addSuccess(self, test):
        super().addSuccess(test)
        self.passed += 1


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog='run-tests.sh', description='RetoPro tests')
    parser.add_argument('suites', nargs='+', metavar='SUITE')
    parser.add_argument('-k', dest='pattern', action='append', help='only tests whose name contains this')
    parser.add_argument('--core', choices=CORES, default=os.environ.get('RETOPRO_TEST_CORE') or None,
                        help='engine tests: only this guides core (default: both, one after the other)')
    options = parser.parse_args(argv)
    if options.core not in (None, *CORES):
        raise SystemExit(f'RETOPRO_TEST_CORE must be one of {", ".join(CORES)}')

    named = os.environ.get('RETOPRO_TEST_ENGINE') or os.environ.get('RETOPRO_TEST_DRIVER')

    def cores_of(name: str) -> tuple[str, ...]:
        """The halves an engine request goes to. None: a caller who names an engine or a driver and no core tests
        that one program the old way, in one run with the files of tests/engine/ and nothing filled in."""
        if options.core:
            return (options.core,)
        if name == f'engine/{HARD}' or name.startswith(f'engine/{HARD}/'):
            return (HARD,)
        return () if named else CORES

    files = []
    halves: dict[str, list[str]] = {core: [] for core in CORES}
    for request in options.suites:
        for suite in SUITES if request == 'all' else (request,):
            name = suite.removeprefix('tests/').removesuffix('.py').strip('/')
            cores = cores_of(name) if name == 'engine' or name.startswith('engine/') else ()
            if cores:
                found = []
                for core in cores:
                    mine = files_of(suite, core)
                    halves[core] += [f for f in mine if f not in halves[core]]
                    found += mine
            else:
                found = files_of(suite)
                files += [f for f in found if f not in files]
            if not found:
                print(f'No test files for {suite}')
                if request != 'all':
                    return 1

    loader = unittest.TestLoader()
    if options.pattern:
        loader.testNamePatterns = [p if '*' in p else f'*{p}*' for p in options.pattern]
    tests = unittest.TestSuite()
    needs = [f for f in files if needs_addon(f)]
    if needs:
        problem = enable_addon()               # first, so that every suite sees the same modules
        if problem:
            tests.addTest(broken('EnableAddon', f'The addon cannot be enabled: {problem}'))
            files = [f for f in files if f not in needs]
    for path in files:
        tests.addTest(load(path, loader))
    runs = [('', {}, tests)] if tests.countTestCases() or not any(halves.values()) else []
    for core, chosen in halves.items():
        if chosen:
            values = core_environment(core)
            half = unittest.TestSuite()
            with environment(values):          # the files look for their programs while they load, too
                for path in chosen:
                    mine = load_for_core(path, core, loader)
                    if mine.countTestCases() and os.path.basename(path) == 'test_core_guides.py':     # uses the driver
                        problem = driver_problem(core, values)
                        if problem:
                            half.addTest(broken(f'{core}_DriverMatchesEngine', problem))
                    half.addTest(mine)
            runs.append((core, values, half))

    passed = bad = skipped = expected = 0
    lines = []
    for core, values, suite in runs:
        with environment(values):
            if core:
                print(f'\n===== Engine tests, {core} core =====')
                print(f'engine: {os.environ.get("RETOPRO_TEST_ENGINE") or "the installed one"}')
                print(f'driver: {os.environ.get("RETOPRO_TEST_DRIVER") or "none, so the driver tests are skipped"}')
                sys.stdout.flush()
            result = unittest.TextTestRunner(stream=sys.stdout, verbosity=2, resultclass=Result, durations=5).run(suite)
        failed = result.failures + result.errors
        count = len(failed) + len(result.unexpectedSuccesses)
        passed, bad, skipped = passed + result.passed, bad + count, skipped + len(result.skipped)
        expected += len(result.expectedFailures)
        if core:
            lines.append(f'RetoPro engine tests, {core} core: {result.passed} passed, {count} failed, '
                         f'{len(result.skipped)} skipped')
            lines += [f'  failed ({core}): {test.id()}' for test, _ in failed]
            lines += [f'  passed unexpectedly ({core}): {test.id()}' for test in result.unexpectedSuccesses]
    for line in lines:
        print(line)
    ran = passed + bad + expected
    print(f'RetoPro tests: {passed} passed, {bad} failed, {skipped} skipped')
    if not ran:
        print('No test ran')
    return 0 if ran and not bad else 1


if __name__ == '__main__':
    args = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else sys.argv[1:]
    try:
        code = main(args)
    except SystemExit as ex:                   # argparse and unknown suites
        if isinstance(ex.code, str):
            print(ex.code)
        code = ex.code if isinstance(ex.code, int) else 2
    sys.stdout.flush()
    sys.exit(code)
