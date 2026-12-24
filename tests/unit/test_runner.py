# SPDX-License-Identifier: GPL-3.0-or-later
"""The test runner's check of the core driver, and tools/build-engine.sh with stand-ins for cmake, ninja and Python."""
import contextlib
import importlib.util
import io
import os
import subprocess
import sys
import tempfile
import unittest

import assets

spec = importlib.util.spec_from_file_location('retopro_test_runner', os.path.join(assets.ROOT, 'tests', 'run.py'))
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)


class Folder(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix='rptest \u00e9 ')
        self.addCleanup(folder.cleanup)
        self.folder = os.path.realpath(folder.name)

    def write(self, name: str, data, mode: int = 0o644) -> str:
        path = os.path.join(self.folder, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'wb') as fh:
            fh.write(data if isinstance(data, bytes) else data.encode())
        os.chmod(path, mode)
        return path


class DriverMatchesEngine(Folder):
    """An engine and a driver with different cores inside are an error (ARCHITECTURE 12.1)."""

    def problem(self, engine: str, driver: str) -> str:
        def program(name, stamp):
            text = b'retopro-core-sources:' + stamp.encode() * 64 if stamp else b'an older program'
            return self.write(name, bytes(1000) + text + bytes(1000))
        return runner.driver_problem('hard', {'RETOPRO_TEST_ENGINE': program('engine', engine),
                                              'RETOPRO_TEST_DRIVER': program('driver', driver)})

    def test_same_sources(self):
        self.assertEqual(self.problem('a', 'a'), '')

    def test_other_sources(self):
        text = self.problem('a', 'b')
        self.assertIn('other core sources', text)
        self.assertIn('--core hard --install', text)

    def test_one_of_them_does_not_say(self):
        self.assertIn('not recorded', self.problem('a', ''))
        self.assertIn('not recorded', self.problem('', 'a'))

    def test_neither_says(self):
        """Programs from before the stamp: a note, not a failure."""
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(self.problem('', ''), '')
        self.assertIn('cannot tell', out.getvalue())

    def test_nothing_to_compare(self):
        self.assertEqual(runner.driver_problem('hard', {'RETOPRO_TEST_CORE': 'hard'}), '')
        engine = self.write('engine', b'')
        self.assertEqual(runner.driver_problem('hard', {'RETOPRO_TEST_ENGINE': engine}), '')


@unittest.skipIf(sys.platform == 'win32', 'the stand-ins are shell scripts')
class BuildScript(Folder):
    """tools/build-engine.sh after the project folder was moved."""

    def setUp(self):
        super().setUp()
        with open(os.path.join(assets.ROOT, 'tools', 'build-engine.sh'), 'rb') as fh:
            self.script = self.write('tools/build-engine.sh', fh.read(), 0o755)
        self.venv = 'engine/build/venv' + ('' if sys.platform == 'darwin' else '-linux-x64')
        # In front of the system's own tools, so that the test is the same with and without a system-wide cmake.
        for name in ('cmake', 'ninja'):
            self.write(f'path/{name}', '#!/bin/sh\nexit 126\n', 0o755)
        # `python3 -m venv --clear DIR` makes an environment whose pip "installs" a cmake and a ninja that run.
        self.write('path/python3', '''#!/bin/sh
[ "$1" = -c ] && exit 0
[ "$1 $2 $3" = "-m venv --clear" ] || exit 9
rm -rf "$4" && mkdir -p "$4/bin"
cat > "$4/bin/python" <<'END'
#!/bin/sh
bin=$(dirname "$0")
for name in cmake ninja; do printf '#!/bin/sh\\nexit 0\\n' > "$bin/$name"; chmod 755 "$bin/$name"; done
END
chmod 755 "$4/bin/python"
''', 0o755)

    def build(self, *options: str) -> str:
        done = subprocess.run(['bash', self.script, 'build', '--core', 'hard', *options], capture_output=True, text=True, timeout=60,
                              env={**os.environ, 'PATH': os.path.join(self.folder, 'path') + ':/usr/bin:/bin'})
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        return done.stdout

    def test_tools_that_are_there_but_do_not_run_are_replaced(self):
        for name in ('cmake', 'ninja', 'python'):
            self.write(f'{self.venv}/bin/{name}', '#!/the/folder/before/the/move/python\n', 0o755)
        self.assertIn('fetching cmake and ninja', self.build())
        self.assertNotIn('fetching', self.build(), 'the second build fetched them again')
        self.assertFalse(os.path.exists(os.path.join(self.folder, self.venv + '.lock')))

    def test_tree_of_another_place_is_started_again(self):
        tree = 'engine/build/default/cmake-cli-hard'
        here = os.path.join(self.folder, tree)
        for home, cache, kept in ((os.path.join(self.folder, 'engine'), here, True),
                                  ('/before/the/move/engine', '/before/the/move/' + tree, False)):
            with self.subTest(home=home):
                self.write(tree + '/CMakeCache.txt',
                           f'CMAKE_CACHEFILE_DIR:INTERNAL={cache}\nCMAKE_HOME_DIRECTORY:INTERNAL={home}\n')
                self.build()
                self.assertEqual(os.path.exists(os.path.join(here, 'CMakeCache.txt')), kept)


    def test_rounding_of_x86_64_is_a_switch(self):
        """--no-fma reaches cmake, and the default says so as well, because a CMake tree remembers the last answer."""
        self.write('path/cmake', '#!/bin/sh\necho cmake "$@"\n', 0o755)
        self.write('path/ninja', '#!/bin/sh\nexit 0\n', 0o755)
        self.assertIn('-DRETOPRO_FMA=ON', self.build())
        self.assertIn('-DRETOPRO_FMA=OFF', self.build('--no-fma'))


if __name__ == '__main__':
    unittest.main()
