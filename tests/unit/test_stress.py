# SPDX-License-Identifier: GPL-3.0-or-later
"""The stress programs start the engine under the crash guard of run_corpus.py and with limits.

The engine is a stand-in that ends itself with SIGUSR1, which writes no crash report into the user's Library whether
the guard is there or not. With the guard the program leaves with 128 + signal and a backtrace; without it the signal
kills it."""
import contextlib
import io
import json
import os
import signal
import subprocess
import sys
import tempfile
import types
import unittest

import assets

STRESS = os.path.join(assets.ROOT, 'tests', 'stress')
STAND_IN = r'''
#include <signal.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>
int main(int count, char** words) {
    if (count == 2 && !strcmp(words[1], "--version")) { puts("{\"version\": \"0\"}"); return 0; }
    puts("{\"event\": \"start\"}");
    fflush(stdout);
    int quads = 0;
    for (int i = 1; i < count; ++i) if (!strcmp(words[i], "--target-quads")) sscanf(words[i + 1], "%d", &quads);
    if (quads == 500) raise(SIGUSR1);
    sleep(60);                                     /* the guard's own test, and the run that is stopped by the limit */
    return 0;
}
'''


@unittest.skipUnless(sys.platform == 'darwin', 'only macOS writes crash reports, and only there is a guard')
class CrashGuard(unittest.TestCase):
    def setUp(self):
        paths, modules = list(sys.path), set(sys.modules)
        self.addCleanup(lambda: [sys.modules.pop(name) for name in set(sys.modules) - modules])
        self.addCleanup(lambda: sys.path.__setitem__(slice(None), paths))      # both scripts add folders
        sys.path.insert(0, STRESS)
        folder = tempfile.TemporaryDirectory(prefix='rpstress ')
        self.addCleanup(folder.cleanup)
        self.folder = folder.name
        source, self.engine = os.path.join(self.folder, 'engine.c'), os.path.join(self.folder, 'engine')
        with open(source, 'w') as fh:
            fh.write(STAND_IN)
        built = subprocess.run(['/usr/bin/clang', '-o', self.engine, source], capture_output=True, text=True)
        self.assertEqual(built.returncode, 0, built.stderr)

    def test_a_guarded_script_becomes_the_program(self):
        """guarded.py, for the engine suite, which has no guard: the script passes the arguments on, and the program
        leaves with 128 + signal instead of dying of it."""
        out = os.path.join(self.folder, 'guarded')
        done = subprocess.run(['/usr/bin/python3', os.path.join(STRESS, 'guarded.py'), '--out', out, self.engine],
                              capture_output=True, text=True, timeout=120)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        run = subprocess.run([os.path.join(out, 'engine'), '--target-quads', '500'], capture_output=True, text=True,
                             timeout=60)
        self.assertEqual(run.returncode, 128 + signal.SIGUSR1)
        self.assertIn('crash guard: caught a signal', run.stderr)

    def test_guard_fits_both_kinds_of_engine(self):
        """macOS kills a program whose inserted library has only the other architecture, and writes a crash report. So
        the guard for the Intel half of an engine has to be there on Apple Silicon too. Looked at, not started."""
        import run_corpus
        out = os.path.join(self.folder, 'out')
        os.mkdir(out)
        guard = run_corpus.Engine(self.engine, out, types.SimpleNamespace(timeout=1, memory_limit=1)).guard
        kinds = subprocess.run(['/usr/bin/lipo', '-archs', guard], capture_output=True, text=True).stdout.split()
        self.assertEqual(sorted(kinds), ['arm64', 'x86_64'])

    def test_hard_surface_runs_the_engine_under_the_guard(self):
        import hard_surface
        result = os.path.join(self.folder, 'result.json')
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = hard_surface.main(['--engine', self.engine, '--scenes', 'cube', '--variants', 'fine', '--quads', '500,2000',
                                      '--timeout', '1', '--json', result])
        self.assertEqual(code, 1, out.getvalue())
        with open(result) as fh:
            data = json.load(fh)
        crashed, slow = data['runs']
        self.assertEqual(crashed['exit'], 128 + signal.SIGUSR1, crashed)
        self.assertIn('crash guard: caught a signal', crashed['error'])
        self.assertTrue(data['crash_guard'])
        self.assertIn('stopped at the limit of 1 s', slow['error'])
